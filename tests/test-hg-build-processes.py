"""Exercise real lock inheritance, orphan recovery and build-exit cleanup."""
from pathlib import Path
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
source = (repo / 'build.sh').read_text()
# Keep the actual acquisition, logging and exit/signal traps; no OpenWrt build.
prelude = source[:source.index('if [[ "$clean_build" == 1 ]]; then')]
before_traps = prelude[:prelude.index("trap 'echo \"Build failed at line")]


def wait_file(path, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and path.stat().st_size:
            return
        time.sleep(0.02)
    raise AssertionError(f'Timed out waiting for {path}')


def running(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(') ', 1)[1].split()[0] != 'Z'
    except FileNotFoundError:
        return False


with tempfile.TemporaryDirectory(prefix='hg-build-processes-') as directory:
    root = Path(directory)
    (root / 'scripts').mkdir()
    shutil.copy2(repo / 'scripts/hg-build-processes.py', root / 'scripts')
    work = root / 'openwrt'
    (work / 'target/linux/airoha').mkdir(parents=True)
    (work / 'target/linux/airoha/Makefile').touch()
    subprocess.run(['git', 'init', '-q', str(work)], check=True)
    subprocess.run(['git', '-C', str(work), '-c', 'user.name=Test',
                    '-c', 'user.email=test@example.invalid', 'commit',
                    '--allow-empty', '-qm', 'fixture'], check=True)
    script = root / 'build.sh'
    lock = work / '.hg-build-cache/build.lock'
    sleeper = root / 'sleeper.py'
    sleeper.write_text('''import os,signal,time
from pathlib import Path
if os.environ.get('HG_TEST_IGNORE_TERM') == '1':
 signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path(os.environ['HG_TEST_CHILD']).write_text(str(os.getpid()))
time.sleep(60)
''')
    env = {**os.environ, 'OPENWRT_DIR': str(work), 'HG_JOBS': '1',
           'HG_TEST_CHILD': str(root / 'child')}
    processes = []
    child_pids = []
    output = (root / 'output').open('w')

    def launch(body, *, traps=True, extra=None):
        script.write_text((prelude if traps else before_traps) + body)
        p = subprocess.Popen(['bash', str(script)], cwd=root,
                             env={**env, **(extra or {})}, stdout=output,
                             stderr=subprocess.STDOUT, start_new_session=True)
        processes.append(p)
        return p

    try:
        # Leave an orphan with the real inherited flock, as after an old build
        # controller exited without cleaning up its background commands.
        orphan = launch('python3 "$HG_TEST_SLEEPER" &\nexit 0\n', traps=False,
                        extra={'HG_TEST_SLEEPER': str(sleeper), 'HG_TEST_IGNORE_TERM': '1'})
        wait_file(root / 'child')
        child = int((root / 'child').read_text())
        child_pids.append(child)
        assert orphan.wait(timeout=5) == 0 and running(child)
        inode = lock.stat().st_ino
        # Another process can open this very inode without inheriting the
        # flock. It must survive cleanup even with a stale/reused recorded PID.
        unrelated = subprocess.Popen([sys.executable, '-c',
            'import os,time;os.open(os.environ["HG_TEST_LOCK"],os.O_RDONLY);time.sleep(60)'],
            cwd=root, env={**env, 'HG_TEST_LOCK': str(lock)})
        processes.append(unrelated)
        old = json.loads(lock.read_text())
        old.update(pid=unrelated.pid, start=0)
        lock.write_text(json.dumps(old) + '\n')
        recovery = launch('printf recovered > "$HG_TEST_RECOVERED"\n',
                          extra={'HG_TEST_RECOVERED': str(root / 'recovered')})
        assert recovery.wait(timeout=10) == 0
        assert not running(child) and running(unrelated.pid)
        assert (root / 'recovered').read_text() == 'recovered'
        assert lock.stat().st_ino == inode  # Never delete/recreate the lock.
        subprocess.run(['flock', '-n', str(lock), 'true'], check=True)

        # A manually held lock with an unverified live launcher is active,
        # even if the previous metadata still names an exited controller.
        external = subprocess.Popen(['flock', str(lock), 'sh', '-c',
            'printf ready > "$HG_TEST_EXTERNAL"; sleep 60'], cwd=root,
            env={**env, 'HG_TEST_EXTERNAL': str(root / 'external')},
            stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        processes.append(external)
        wait_file(root / 'external')
        blocked = launch('exit 0\n')
        assert blocked.wait(timeout=5) == 1 and external.poll() is None
        os.killpg(external.pid, signal.SIGTERM)
        external.wait(timeout=5)

        # A failed build drains its remaining child, preserving the original
        # failure status rather than turning it into a successful build.
        (root / 'child').unlink()
        failed = launch('python3 "$HG_TEST_SLEEPER" &\nwhile [[ ! -s "$HG_TEST_CHILD" ]]; do sleep 0.02; done\nexit 7\n',
                        extra={'HG_TEST_SLEEPER': str(sleeper)})
        wait_file(root / 'child')
        child = int((root / 'child').read_text()); child_pids.append(child)
        assert failed.wait(timeout=10) == 7 and not running(child)
        subprocess.run(['flock', '-n', str(lock), 'true'], check=True)

        # TERM interrupts the real command wrapper; cleanup must stop the live child
        # and return 143 rather than leaving it behind holding fd 9.
        (root / 'child').unlink()
        interrupted = launch('hg_build_run python3 "$HG_TEST_SLEEPER"\n',
                             extra={'HG_TEST_SLEEPER': str(sleeper)})
        wait_file(root / 'child')
        child = int((root / 'child').read_text()); child_pids.append(child)
        interrupted.send_signal(signal.SIGTERM)
        assert interrupted.wait(timeout=10) == 143 and not running(child)
        subprocess.run(['flock', '-n', str(lock), 'true'], check=True)
    finally:
        for p in processes:
            try:
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=5)
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for pid in child_pids:
            if running(pid):
                os.kill(pid, signal.SIGKILL)
        output.close()

print('PASS: orphan recovery, TERM/KILL grace, stale PID safety, unrelated open FD preserved, unchanged lock inode, failure and TERM exit cleanup')
