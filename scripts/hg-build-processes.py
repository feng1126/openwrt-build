#!/usr/bin/env python3
"""Own the HG build lock and reap verified descendants left by a dead build.

Linux /proc fdinfo ties a candidate to the actual flock open file description,
not merely a matching command name or an open lock file. pidfds prevent signals
from reaching a reused PID. Never unlink the lock, and never replace a live build.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import sys
import time


def process(pid):
    try:
        path = Path('/proc') / str(pid)
        fields = (path / 'stat').read_text().rsplit(') ', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return {'pid': pid, 'ppid': int(fields[1]), 'start': int(fields[19]),
                'uid': path.stat().st_uid,
                'cwd': (path / 'cwd').resolve(strict=True),
                'args': (path / 'cmdline').read_bytes().split(b'\0')[:-1]}
    except (OSError, ValueError, IndexError):
        return None


def holds_lock(pid, identity):
    try:
        for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
            try:
                stat = fd.stat()
                if (stat.st_dev, stat.st_ino) != identity:
                    continue
                info = (fd.parent.parent / 'fdinfo' / fd.name).read_text()
                if re.search(r'^lock:\s+\S+\s+FLOCK\s+ADVISORY\s+WRITE\s', info, re.M):
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def holders(identity, excluded):
    result = []
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal() or int(path.name) in excluded:
            continue
        pid = int(path.name)
        proc = process(pid)
        if proc and holds_lock(pid, identity):
            result.append(proc)
    return result


def below(path, root):
    return path == root or root in path.parents


def controller(proc, script):
    if not proc:
        return False
    for argument in proc['args'][1:]:
        try:
            name = Path(os.fsdecode(argument))
            if name.name != script.name:
                continue
            if not name.is_absolute():
                name = proc['cwd'] / name
            if name.resolve() == script:
                return True
        except (OSError, ValueError):
            pass
    return False


def record(fd, work, owner, boot, namespace):
    proc = process(owner)
    if not proc:
        raise RuntimeError('Build controller disappeared before recording lock ownership')
    metadata = {'pid': owner, 'start': proc['start'], 'boot': boot,
                'namespace': namespace, 'work': str(work)}
    os.ftruncate(fd, 0)
    os.write(fd, (json.dumps(metadata) + '\n').encode())


def stop_residuals(identity, excluded, work, repo, owner, boot, namespace, drain):
    script = repo / 'build.sh'
    lock = work / '.hg-build-cache/build.lock'
    try:
        metadata = json.loads(lock.read_text())
    except (OSError, ValueError):
        metadata = None
    known = isinstance(metadata, dict) and (
        metadata.get('boot') == boot and metadata.get('namespace') == namespace and
        metadata.get('work') == str(work))
    recorded = process(metadata.get('pid', -1)) if known else None
    if not drain and recorded and recorded['start'] == metadata.get('start'):
        raise RuntimeError(f"Existing build controller {recorded['pid']} is still running; leaving it intact")
    if drain and (not known or not recorded or recorded['pid'] != owner or
                  recorded['start'] != metadata.get('start')):
        raise RuntimeError('Exit cleanup cannot verify this build controller')
    deadline = time.monotonic() + 3
    signalled = set()
    while True:
        candidates = holders(identity, excluded)
        if not candidates:
            return
        if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
            raise RuntimeError('Automatic cleanup requires Linux pidfd support; no process was signalled')
        # Validate the entire batch before sending any signal. A matching name
        # alone, or just an open FD on the inode, is never sufficient.
        candidate_pids = {proc['pid'] for proc in candidates}
        for proc in candidates:
            if proc['pid'] <= 1 or proc['uid'] != os.geteuid() or not (
                    below(proc['cwd'], work) or below(proc['cwd'], repo)):
                raise RuntimeError(f"Cannot establish build scope for lock holder {proc['pid']}; leaving it intact")
            if not drain and not known:
                ancestor = proc
                visited = set()
                while ancestor and ancestor['pid'] not in excluded and ancestor['pid'] not in visited:
                    visited.add(ancestor['pid'])
                    if controller(ancestor, script):
                        raise RuntimeError(f"Existing build controller {ancestor['pid']} is still running; leaving it intact")
                    ancestor = process(ancestor['ppid']) if ancestor['ppid'] > 1 else None
            # Orphan roots must be adopted by init/a known subreaper, rather
            # than belonging to a live shell or another manual lock wrapper.
            # Exit cleanup can also verify children of its current controller.
            if not drain:
                parent = process(proc['ppid'])
                if parent and parent['pid'] not in candidate_pids:
                    command = Path(os.fsdecode(parent['args'][0])).name if parent['args'] else ''
                    if parent['pid'] != 1 and command not in ('systemd', 'tini', 'dumb-init', 'docker-init'):
                        raise RuntimeError('Lock holder has an unverified live parent; manual inspection required')
        force = time.monotonic() >= deadline
        for proc in candidates:
            key = (proc['pid'], proc['start'])
            if key in signalled and not force:
                continue
            try:
                fd = os.pidfd_open(proc['pid'])
            except ProcessLookupError:
                continue
            try:
                current = process(proc['pid'])
                if not current or current['start'] != proc['start'] or not holds_lock(proc['pid'], identity):
                    continue
                action = signal.SIGKILL if force else signal.SIGTERM
                print(f'Cleaning HG residual: pid={proc["pid"]} signal={action.name}', flush=True)
                signal.pidfd_send_signal(fd, action)
                signalled.add(key)
            except ProcessLookupError:
                pass
            finally:
                os.close(fd)
        if time.monotonic() > deadline + 2:
            raise RuntimeError('Build descendants did not stop; refusing to start another build')
        time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('acquire', 'drain'))
    parser.add_argument('work', type=Path)
    parser.add_argument('repo', type=Path)
    parser.add_argument('owner', type=int)
    args = parser.parse_args()
    work, repo = args.work.resolve(), args.repo.resolve()
    lock = work / '.hg-build-cache/build.lock'
    stat = os.fstat(9)
    actual = lock.stat()
    identity = (stat.st_dev, stat.st_ino)
    if identity != (actual.st_dev, actual.st_ino) or args.owner != os.getppid():
        raise RuntimeError('Unexpected lock FD or build controller')
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    namespace = os.readlink('/proc/self/ns/pid')
    excluded = {os.getpid(), args.owner}
    if args.action == 'drain':
        stop_residuals(identity, excluded, work, repo, args.owner, boot, namespace, True)
        return
    # Serialize acquisition AND owner publication. A competing recovery must
    # never inspect a newly acquired lock with the previous owner's metadata.
    with (work / '.hg-build-cache/recovery.lock').open('a') as recovery:
        try:
            fcntl.flock(recovery, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another invocation is already checking residual build processes')
        try:
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stop_residuals(identity, excluded, work, repo, args.owner, boot, namespace, False)
            try:
                fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('The build lock remains occupied; no new build was started')
        record(9, work, args.owner, boot, namespace)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError) as error:
        print(f'HG build process check: {error}', file=sys.stderr)
        sys.exit(1)
