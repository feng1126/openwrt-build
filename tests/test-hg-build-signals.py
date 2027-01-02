"""Check compatibility signal delivery revalidates identity before numeric kill."""
from pathlib import Path
import errno
import importlib.util
import signal
from unittest import mock

path = Path(__file__).resolve().parents[1] / 'scripts/hg-build-processes.py'
spec = importlib.util.spec_from_file_location('hg_processes', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
proc = {'pid': 12345, 'start': 123, 'uid': 1000, 'cwd': Path('/build')}


def fallback_case(snapshots, expected):
    with mock.patch.object(module.os, 'pidfd_open', create=True,
                           side_effect=OSError(errno.ENOSYS, 'fixture')), \
         mock.patch.object(module, 'process', side_effect=snapshots), \
         mock.patch.object(module, 'holds_lock', return_value=True), \
         mock.patch.object(module.os, 'kill') as kill:
        target = module.SignalTarget(proc['pid'])
        try:
            assert target.send(proc, (1, 2), signal.SIGTERM) == expected
            if expected:
                kill.assert_called_once_with(proc['pid'], signal.SIGTERM)
            else:
                kill.assert_not_called()
        finally:
            target.close()


# Stable identity is necessary at both the preliminary and final check.
fallback_case([proc] * 4, True)
for field, changed in [('start', 124), ('uid', 2000), ('cwd', Path('/other'))]:
    fallback_case([proc, proc, proc, {**proc, field: changed}], False)
fallback_case([proc, proc, proc, None], False)

with mock.patch.object(module.os, 'pidfd_open', create=True,
                       side_effect=OSError(errno.ENOSYS, 'fixture')), \
     mock.patch.object(module, 'process', return_value=proc), \
     mock.patch.object(module, 'holds_lock', return_value=False), \
     mock.patch.object(module.os, 'kill') as kill:
    target = module.SignalTarget(proc['pid'])
    assert not target.send(proc, (1, 2), signal.SIGKILL)
    kill.assert_not_called()
    target.close()

print('PASS: compatibility signals require stable PID/start/uid/cwd and actual flock; changed/reused targets are skipped')
