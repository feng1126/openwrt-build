#!/usr/bin/env python3
"""Own the HG build lock and stop verified processes of the previous build.

Linux /proc fdinfo ties a candidate to the actual flock open file description,
not merely a matching command name or an open lock file. Prefer pidfds; older
runtimes use checked PID signalling. Never unlink the lock or stop other trees.
"""
import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import sys
import time


_compat_notice_sent = False


def pidfd_syscall(number, *args):
    """Use the kernel API even when an older Python lacks pidfd wrappers."""
    import ctypes
    import platform
    # These Linux ABIs use the generic pidfd syscall numbers. Unknown ABIs
    # take the checked /proc compatibility path instead of guessing a number.
    if platform.machine().lower() not in ('x86_64', 'amd64', 'aarch64', 'arm64',
                                          'i386', 'i686', 'riscv64'):
        raise OSError(errno.ENOSYS, 'No pidfd syscall mapping for this ABI')
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(ctypes.c_long(number), *args)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


class SignalTarget:
    """Hold a stable pidfd where possible; revalidate immediately before kill."""
    unsupported = (errno.ENOSYS, errno.EPERM, errno.EACCES)

    def __init__(self, pid):
        import ctypes
        self.fd = None
        try:
            if hasattr(os, 'pidfd_open'):
                self.fd = os.pidfd_open(pid)
            else:
                self.fd = pidfd_syscall(434, ctypes.c_int(pid), ctypes.c_uint(0))
        except OSError as error:
            if error.errno not in self.unsupported:
                raise

    @staticmethod
    def current(proc, identity):
        current = process(proc['pid'])
        if not current or any(current[key] != proc[key] for key in ('start', 'uid', 'cwd')):
            return False
        if not holds_lock(proc['pid'], identity):
            return False
        # Keep the last check next to signal delivery, especially on kernels
        # without pidfd. This fallback cannot provide pidfd's atomic guarantee.
        current = process(proc['pid'])
        return bool(current and all(current[key] == proc[key] for key in ('start', 'uid', 'cwd')))

    def send(self, proc, identity, action):
        import ctypes
        global _compat_notice_sent
        if not self.current(proc, identity):
            return False
        if self.fd is not None:
            try:
                if hasattr(signal, 'pidfd_send_signal'):
                    signal.pidfd_send_signal(self.fd, action)
                else:
                    pidfd_syscall(424, ctypes.c_int(self.fd), ctypes.c_int(action),
                                  ctypes.c_void_p(), ctypes.c_uint(0))
                return True
            except OSError as error:
                if error.errno not in self.unsupported:
                    raise
        if not _compat_notice_sent:
            print('HG cleanup compatibility: pidfd unavailable; checking PID identity and lock before signalling', flush=True)
            _compat_notice_sent = True
        if not self.current(proc, identity):
            return False
        os.kill(proc['pid'], action)
        return True

    def close(self):
        if self.fd is not None:
            os.close(self.fd)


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
    # bash may have changed cwd since resolving './build.sh'. Its open script
    # FD also identifies the old script after git pull replaced that inode.
    try:
        target = os.readlink('/proc/{}/fd/255'.format(proc['pid']))
        if target.endswith(' (deleted)'):
            target = target[:-10]
        if Path(target).resolve() == script:
            return True
    except OSError:
        pass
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
    if drain and (not known or not recorded or recorded['pid'] != owner or
                  recorded['start'] != metadata.get('start')):
        raise RuntimeError('Exit cleanup cannot verify this build controller')
    deadline = None
    signalled = set()
    while True:
        candidates = holders(identity, excluded)
        if not candidates:
            return
        # Validate the entire batch before sending any signal. A matching name
        # alone, or just an open FD on the inode, is never sufficient.
        candidate_pids = {proc['pid'] for proc in candidates}
        controllers = {proc['pid'] for proc in candidates if controller(proc, script)}
        if recorded and recorded['start'] == metadata.get('start') and recorded['pid'] in candidate_pids:
            controllers.add(recorded['pid'])
        for proc in candidates:
            if proc['pid'] <= 1 or proc['uid'] != os.geteuid() or not (
                    below(proc['cwd'], work) or below(proc['cwd'], repo)):
                raise RuntimeError(f"Cannot establish build scope for lock holder {proc['pid']}; leaving it intact")
            # Orphan roots must be adopted by init/a known subreaper, rather
            # than belonging to a live shell or another manual lock wrapper.
            # Exit cleanup can also verify children of its current controller.
            if not drain and proc['pid'] not in controllers:
                parent = process(proc['ppid'])
                if parent and parent['pid'] not in candidate_pids:
                    command = Path(os.fsdecode(parent['args'][0])).name if parent['args'] else ''
                    if parent['pid'] != 1 and command not in ('systemd', 'tini', 'dumb-init', 'docker-init'):
                        raise RuntimeError('Lock holder has an unverified live parent; manual inspection required')
        if deadline is None:
            deadline = time.monotonic() + 3
        force = time.monotonic() >= deadline
        # Stop verified controllers first so they cannot keep launching work.
        candidates.sort(key=lambda proc: (proc['pid'] not in controllers, proc['pid']))
        for proc in candidates:
            key = (proc['pid'], proc['start'])
            if key in signalled and not force:
                continue
            try:
                target = SignalTarget(proc['pid'])
            except ProcessLookupError:
                continue
            try:
                action = signal.SIGKILL if force else signal.SIGTERM
                if target.send(proc, identity, action):
                    print(f'Cleaning HG previous build: pid={proc["pid"]} signal={action.name}', flush=True)
                    signalled.add(key)
            except ProcessLookupError:
                pass
            finally:
                target.close()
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
