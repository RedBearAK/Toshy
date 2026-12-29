#!/usr/bin/env python3
"""
tests/test_session_monitor_without_pidfd.py

'scripts/toshy-session-monitor-no-systemd.py' where there is no pidfd, as on CentOS 7 (Python 3.8
has no os.pidfd_open(), and Linux 3.10 no such system call): the logout, the switching of users and
the processes that must be left alone, by the same cases as with a pidfd. The monitor that runs is
a copy whose 'os' has the function taken away, or has it fail as an old kernel makes it.
"""
__version__ = '20261229'

import os
import sys
import tempfile
import importlib.util

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
from tests.session_monitor_standins import MONITOR_NAME, MONITOR_PATH
from tests.test_config_start_notice_script import read_text, write_program
from tests.test_session_monitor_user_switch import session      # noqa: F401 (a fixture)
# Collected here again, and run with the monitor of this file
from tests.test_session_monitor_no_systemd import (     # noqa: F401
    WATCHING,
    test_a_keymapper_stopped_by_the_user_ends_the_monitor,
    test_a_keymapper_that_ignores_the_stop_is_killed,
    test_a_logout_ends_the_keymapper_and_the_monitor,
    test_a_process_that_is_no_keymapper_is_never_held)
from tests.test_session_monitor_user_switch import (    # noqa: F401
    test_a_logout_while_another_screen_is_in_front,
    test_another_screen_stops_the_keymapper_and_the_return_starts_it_once)

FIRST_USE = "\nTOSHY_DIR = "
NO_PIDFD = {
    'old-python': "\nif hasattr(os, 'pidfd_open'):\n    del os.pidfd_open\n",
    'old-kernel': "\ndef _no_such_call(pid):\n    raise OSError(errno.ENOSYS, 'Function not implemented')\n"
                  "os.pidfd_open = _no_such_call\n",
}


@pytest.fixture(autouse=True, params=list(NO_PIDFD))
def monitor_path(request, monkeypatch):
    with tempfile.TemporaryDirectory(prefix='m') as folder:
        path = os.path.join(folder, 'scripts', MONITOR_NAME)
        text = read_text(MONITOR_PATH)
        assert text.count(FIRST_USE) == 1
        write_program(path, text.replace(FIRST_USE, NO_PIDFD[request.param] + FIRST_USE), False)
        os.symlink(os.path.join(SHIPPED_DIR, 'toshy_common'), os.path.join(folder, 'toshy_common'))
        monkeypatch.setattr('tests.session_monitor_standins.MONITOR_PATH', path)
        yield path


def test_a_logout_is_seen_long_before_the_longest_wait(session):    # noqa: F811
    """No event tells of the end of a process here: the monitor has to look by itself."""
    session.changes['LOOK_AGAIN_SECS'] = 30
    server, keymapper = session.display_server(), session.keymapper()
    monitor = session.monitor(keymapper)
    session.wait_for_log(WATCHING)
    server.kill()
    assert monitor.wait(timeout=8) == 0, session.log()
    assert keymapper.wait(timeout=1) == -15, session.log()


def test_a_process_that_has_ended_gets_no_signal(session, monitor_path, monkeypatch):    # noqa: F811
    had_pidfd = getattr(os, 'pidfd_open', None)
    if had_pidfd:
        monkeypatch.setattr(os, 'pidfd_open', had_pidfd)      # put back what the copy takes away
    spec = importlib.util.spec_from_file_location('monitor_without_pidfd', monitor_path)
    monitor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(monitor)
    keymapper = session.keymapper()
    held = monitor.Process(keymapper.pid)
    assert held.handle is None and not held.ended()
    signals = []
    monkeypatch.setattr(monitor.os, 'kill', lambda pid, signum: signals.append((pid, signum)))
    held.send(15)
    assert signals == [(keymapper.pid, 15)]
    monkeypatch.undo()
    keymapper.kill()
    assert held.ended(5)                # still a zombie: nobody has waited for it
    keymapper.wait(timeout=5)
    assert held.ended()
    monkeypatch.setattr(monitor.os, 'kill', lambda pid, signum: signals.append('late'))
    held.send(15)
    assert signals == [(keymapper.pid, 15)]
    with pytest.raises(monitor.Unsure):
        monitor.Process(keymapper.pid)


if __name__ == '__main__':
    sys.exit(pytest.main([os.path.abspath(__file__), '-v']))

# End of file #
