#!/usr/bin/env python3
"""Content snapshots for the generated HG source tree, never for build outputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time

ROOTS = ('target/linux/airoha', 'package', 'feeds', 'scripts/download.pl',
         'scripts/projectsmirrors.json', 'feeds.conf.default', '.config')


def fingerprint(path):
    info = path.lstat()
    mode = stat.S_IMODE(info.st_mode)
    if path.is_symlink():
        return ['link', os.readlink(path), mode, info.st_mtime_ns]
    return ['file', hashlib.sha256(path.read_bytes()).hexdigest(), mode, info.st_mtime_ns]


def snapshot(tree):
    result = {}
    for name in ROOTS:
        path = tree / name
        if not path.exists() and not path.is_symlink():
            continue
        if not path.is_dir() or path.is_symlink():
            result[name] = fingerprint(path)
            continue
        for base, directories, files in os.walk(path, followlinks=False):
            directories[:] = sorted(d for d in directories if d not in ('.git', '__pycache__'))
            for name in list(directories):
                p = Path(base) / name
                if p.is_symlink():
                    files.append(name)
                    directories.remove(name)
            for name in sorted(files):
                p = Path(base) / name
                result[p.relative_to(tree).as_posix()] = fingerprint(p)
    return result


def save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True) + '\n')
    temporary.replace(path)


def load(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def same(left, right):
    return left is not None and right is not None and left[:3] == right[:3]


def managed_core(name):
    return (name.startswith('target/linux/airoha/') or
            (name.startswith('package/') and
             not name.startswith(('package/custom/', 'package/feeds/'))))


def recipe(tree, name):
    """Map a source path to the topmost package recipe, including feed symlinks."""
    parts = Path(name).parts
    if not parts or parts[0] not in ('package', 'feeds'):
        return None
    start = 2 if parts[0] == 'feeds' else 1
    for end in range(start + 1, len(parts)):
        directory = Path(*parts[:end])
        if not (tree / directory / 'Makefile').is_file():
            continue
        if parts[0] == 'package':
            return directory.as_posix()
        installed = Path('package/feeds') / parts[1] / directory.name
        return installed.as_posix() if (tree / installed).exists() else None
    return None


def begin(tree, state):
    before = snapshot(tree)
    save(state / 'before.json', before)
    save(state / 'synced-packages.json', [])
    previous = load(state / 'prepared.json', {})
    # Remove only previously recorded generated core files. Packages are mirrored
    # separately, and feed repositories retain ownership of their source files.
    tracked = set(subprocess.check_output(
        ['git', 'ls-files', '-z'], cwd=tree).decode().split('\0'))
    for name in previous.get('generated', []):
        if not managed_core(name) or name in tracked or '..' in Path(name).parts:
            raise SystemExit('Unsafe generated-source entry: ' + name)
        path = tree / name
        if path.is_file() or path.is_symlink():
            path.unlink()


def prune_packages(tree, state):
    previous = load(state / 'prepared.json', {})
    current = set(load(state / 'synced-packages.json', []))
    for name in set(previous.get('managed_packages', [])) - current:
        if not name or Path(name).name != name or name in ('.', '..'):
            raise SystemExit('Unsafe generated-package entry: ' + name)
        target = tree / 'package/custom' / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
        print('Removed retired generated package: ' + name)


def finish(tree, state):
    before = load(state / 'before.json', {})
    previous = load(state / 'prepared.json')
    current = snapshot(tree)
    baseline = previous['files'] if previous else before
    changed = {name for name in current.keys() | baseline.keys()
               if not same(current.get(name), baseline.get(name))}
    # Reapplying identical source patches must not invalidate otherwise reusable
    # objects. Changed content gets a fresh mtime even if its source archive is old.
    now = time.time_ns()
    for name, entry in current.items():
        path = tree / name
        mtime = before[name][3] if same(entry, before.get(name)) else now
        os.utime(path, ns=(mtime, mtime), follow_symlinks=False)
        entry[3] = mtime
    targets = {target + '/clean' for name in changed
               if (target := recipe(tree, name))}
    kernel_changed = any(name.startswith('target/linux/airoha/') for name in changed)
    old_config = baseline.get('.config')
    # OpenWrt also tracks .config dependencies; explicitly regenerate the kernel
    # when its configuration changes, without deleting the compiler/toolchain.
    if old_config and not same(current.get('.config'), old_config):
        old_kernel = previous.get('kernel_config', '') if previous else None
        if old_kernel is None or old_kernel != kernel_config(tree):
            kernel_changed = True
    if not previous:
        # One-time migration from the old script: its existing stamps were not
        # content-verified. Reuse tools, but reprepare vendor packages and kernel.
        kernel_changed = True
        custom = tree / 'package/custom'
        if custom.exists():
            targets.update(p.parent.relative_to(tree).as_posix() + '/clean'
                           for p in custom.glob('*/Makefile'))
        targets.add('package/network/utils/iwinfo/clean')
    if kernel_changed:
        targets.add('target/linux/clean')
    if not (tree / 'build_dir').exists():
        targets.clear()
    tracked = set(subprocess.check_output(
        ['git', 'ls-files', '-z'], cwd=tree).decode().split('\0'))
    generated = sorted(name for name in current if managed_core(name) and name not in tracked)
    save(state / 'pending.json', {'files': current, 'generated': generated,
                                'kernel_config': kernel_config(tree),
                                'managed_packages': load(state / 'synced-packages.json', [])})
    # Never pass paths discovered inside source files through shell evaluation.
    (state / 'clean-targets').write_text(''.join(t + '\n' for t in sorted(targets)))
    print(f'Incremental check: {len(changed)} changed source files, '
          f'{len(targets)} clean targets; toolchain and ccache retained')


def kernel_config(tree):
    path = tree / '.config'
    return '\n'.join(line for line in path.read_text().splitlines()
                     if line.startswith(('CONFIG_KERNEL_', '# CONFIG_KERNEL_',
                                         'CONFIG_TARGET_', '# CONFIG_TARGET_')))


def sync_package(source, target):
    """Exact mirror that preserves unchanged files, modes and mtimes."""
    if not (source / 'Makefile').is_file():
        raise SystemExit('Missing custom package: ' + str(source))
    sync_directory(source, target)


def sync_directory(source, target):
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        target.unlink()
    target.mkdir(parents=True, exist_ok=True)
    names = {p.name for p in source.iterdir()}
    for old in target.iterdir():
        if old.name not in names:
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old)
            else:
                old.unlink()
    for item in source.iterdir():
        if item.is_dir() and not item.is_symlink():
            sync_directory(item, target / item.name)
        else:
            sync_file(item, target / item.name)
    shutil.copymode(source, target)


def sync_file(source, target):
    if (target.is_symlink() or target.is_file()) and same(fingerprint(source), fingerprint(target)):
        return
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)
    elif target.exists() or target.is_symlink():
        target.unlink()
    if source.is_symlink():
        target.symlink_to(os.readlink(source))
    else:
        shutil.copy2(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('begin', 'finish', 'commit', 'sync', 'prune'))
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path, nargs='?')
    args = parser.parse_args()
    if args.command == 'sync':
        if args.target is None:
            parser.error('sync requires a target')
        sync_package(args.source, args.target)
        target = args.target.absolute()
        if target.parent.name == 'custom' and target.parent.parent.name == 'package':
            state = target.parent.parent.parent / '.hg-build-cache'
            if state.is_dir():
                copied = set(load(state / 'synced-packages.json', []))
                copied.add(target.name)
                save(state / 'synced-packages.json', sorted(copied))
        return
    tree = args.source.resolve()
    state = tree / '.hg-build-cache'
    state.mkdir(exist_ok=True)
    if args.command == 'begin':
        begin(tree, state)
    elif args.command == 'finish':
        finish(tree, state)
    elif args.command == 'prune':
        prune_packages(tree, state)
    else:
        (state / 'pending.json').replace(state / 'prepared.json')


if __name__ == '__main__':
    main()
