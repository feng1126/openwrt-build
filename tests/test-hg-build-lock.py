"""Run the actual prelude to verify previous-build replacement and logger FDs."""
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
if [[ ${HG_TEST_MODE:-hold} == once ]]; then exit 0; fi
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
            probe = subprocess.run(['flock', '-n', str(lock), 'true'])
            assert probe.returncode != 0
            second = subprocess.run(['bash', str(script)],
                                    env={**env, 'HG_TEST_MODE': 'once'},
                                    cwd=root, capture_output=True, text=True, timeout=10)
            assert second.returncode == 0, second
            assert 'Cleaning HG previous build:' in second.stdout
            first.wait(timeout=5)
        finally:
            try:
                os.killpg(first.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if first.poll() is None:
                first.wait(timeout=5)
        # Legacy metadata and relative script arguments remain identifiable
        # after the old controller changes cwd away from its script directory.
        (root / 'ready').unlink()
        script.write_text(prelude + '\ncd "$work"\nprintf ready > "$HG_TEST_READY"\nsleep 30\n')
        legacy = subprocess.Popen(['bash', './build.sh'], cwd=root, env=env,
                                  stdout=output, stderr=subprocess.STDOUT,
                                  start_new_session=True)
        try:
            wait_file(root / 'ready')
            lock.write_text(f'pid={legacy.pid} host=test started=legacy\n')
            script.write_text(prelude + '\nexit 0\n')
            replaced = subprocess.run(['bash', str(script)], cwd=root,
                                      env=env, capture_output=True, text=True, timeout=10)
            assert replaced.returncode == 0, replaced
            legacy.wait(timeout=5)
        finally:
            try:
                os.killpg(legacy.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if legacy.poll() is None:
                legacy.wait(timeout=5)
        # Preserve the lock file: an idle lock is reusable without unlinking it.
        subprocess.run(['flock', '-n', str(lock), 'true'], check=True)
        (root / 'ready').unlink()
        script.write_text(prelude + '''
sleep 30 9>&- &
printf '%s' "$!" > "$HG_TEST_SLEEPER"
exit 0
''')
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

print('PASS: live and legacy previous builds replaced, changed cwd handled, idle lock reused, tee cannot retain the lock')
