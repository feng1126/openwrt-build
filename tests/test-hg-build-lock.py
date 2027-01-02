"""Run the actual build prelude to verify exclusivity and logger FD ownership."""
from pathlib import Path
import json
import os
import signal
import shutil
import subprocess
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
source = (repo / 'build.sh').read_text()
prelude = source[:source.index("trap 'echo \"Build failed at line")]

with tempfile.TemporaryDirectory(prefix='hg-build-lock-') as directory:
    root = Path(directory)
    work = root / 'openwrt'
    (work / 'target/linux/airoha').mkdir(parents=True)
    (work / 'target/linux/airoha/Makefile').touch()
    subprocess.run(['git', 'init', '-q', str(work)], check=True)
    subprocess.run(['git', '-C', str(work), '-c', 'user.name=Test',
                    '-c', 'user.email=test@example.invalid', 'commit',
                    '--allow-empty', '-qm', 'fixture'], check=True)
    script = root / 'build.sh'
    (root / 'scripts').mkdir()
    shutil.copy2(repo / 'scripts/hg-build-processes.py', root / 'scripts')
    script.write_text(prelude + '''
printf ready > "$HG_TEST_READY"
if [[ ${HG_TEST_MODE:-hold} == logger ]]; then
  sleep 30 9>&- &
  printf '%s' "$!" > "$HG_TEST_SLEEPER"
  exit 0
fi
sleep 30
''')
    env = {**os.environ, 'OPENWRT_DIR': str(work), 'HG_JOBS': '1',
           'HG_TEST_READY': str(root / 'ready'),
           'HG_TEST_SLEEPER': str(root / 'sleeper')}
    lock = work / '.hg-build-cache/build.lock'

    def wait_file(path):
        for _ in range(100):
            if path.exists() and path.stat().st_size:
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out waiting for {path}')

    with (root / 'output').open('w') as output:
        first = subprocess.Popen(['bash', str(script)], env=env, cwd=root, stdout=output,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        try:
            wait_file(root / 'ready')
            owner = lock.read_text()
            assert json.loads(owner)['pid'] == first.pid
            second = subprocess.run(['bash', str(script)], env=env,
                                    cwd=root, capture_output=True, text=True, timeout=5)
            assert second.returncode == 1
            assert 'Another HG build' in second.stderr and 'Recorded owner:' in second.stderr
            assert lock.read_text() == owner  # A failed acquisition cannot erase metadata.
            probe = subprocess.run(['flock', '-n', str(lock), 'true'])
            assert probe.returncode != 0
            # Also preserve a live controller from the previous plain-text
            # metadata format; its actual script/ancestry must be inspected.
            lock.write_text(f'pid={first.pid} host=test started=legacy\n')
            legacy = subprocess.run(['bash', str(script)], env=env, cwd=root,
                                    capture_output=True, text=True, timeout=5)
            assert legacy.returncode == 1 and first.poll() is None
            assert 'still running' in legacy.stderr
        finally:
            os.killpg(first.pid, signal.SIGTERM)
            first.wait(timeout=5)
        # Preserve the lock file: an idle lock is reusable without unlinking it.
        subprocess.run(['flock', '-n', str(lock), 'true'], check=True)
        (root / 'ready').unlink()
        logger = subprocess.Popen(['bash', str(script)], env={**env, 'HG_TEST_MODE': 'logger'}, cwd=root,
                                  stdout=output, stderr=subprocess.STDOUT,
                                  start_new_session=True)
        try:
            wait_file(root / 'sleeper')
            logger.wait(timeout=5)
            # Its background writer keeps tee alive, but neither holds fd 9.
            subprocess.run(['flock', '-n', str(lock), 'true'], check=True, timeout=5)
        finally:
            try:
                os.killpg(logger.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if logger.poll() is None:
                logger.wait(timeout=5)

print('PASS: live builds excluded, owner record preserved, idle locks reused, tee cannot retain the build lock')
