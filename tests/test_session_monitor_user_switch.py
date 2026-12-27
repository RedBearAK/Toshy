#!/usr/bin/env python3
"""
tests/test_session_monitor_user_switch.py

'scripts/toshy-session-monitor-no-systemd.py' and the switching of users: which virtual terminal
belongs to the session, and what happens when another one is in front and when it is back. Real
processes in a scratch session ('tests/session_monitor_standins.py'); the terminal in front is
named in a scratch file.

  - Another screen in front stops the keymapper; back in front, the start command runs once.
  - A keymapper that the user stopped is not started again, and a logout meanwhile ends all.
  - A short look at another screen, the one of a suspend and a file that cannot be read do nothing.
  - A terminal that was never seen in front is not believed, unless the last monitor saw it.
  - An X server's terminal is only taken when its command line and its controlling terminal agree.
  - 'toshy-config-start' passes the terminal on, shows no splash then, and lets nothing inherit it.
"""
__version__ = '20261227'

import os
import sys
import time
import types
import tempfile
import importlib.util

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.session_monitor_standins import MONITOR_NAME, MONITOR_PATH, Session, wait_until   # noqa: E402
from tests.test_config_start_notice_script import Home, read_text
from tests.test_session_monitor_no_systemd import NOTING_MONITOR, start_config
from tests.test_stop_earlier import place, start_own_and_decoys     # noqa: F401 (a fixture)


@pytest.fixture
def session():
    with tempfile.TemporaryDirectory(prefix='s') as folder:
        scratch = Session(folder)
        scratch.show_screen('tty7')
        scratch.start_command()
        try:
            yield scratch
        finally:
            scratch.close()


@pytest.fixture
def monitor():
    spec = importlib.util.spec_from_file_location('session_monitor', MONITOR_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def watched(session, *more_words, server_words=('vt7',)):
    """A session that is being watched: its display server, keymapper and monitor."""
    server = session.display_server(None, 'Xorg', *server_words)
    keymapper = session.keymapper()
    watcher = session.monitor(keymapper, *more_words)
    session.wait_for_log('in front now is')
    time.sleep(0.2)
    return server, keymapper, watcher


def test_another_screen_stops_the_keymapper_and_the_return_starts_it_once(session):
    session.env['PATH'] = '/opt/toshy/bin:/usr/bin:/opt/toshy/bin:/bin:/usr/bin'
    server, keymapper, watcher = watched(session)
    session.show_screen('tty8')
    assert keymapper.wait(timeout=10) == -15
    assert "'tty8' is in front and not 'tty7': stopping the keymapper" in session.log()
    session.show_screen('tty2')
    time.sleep(1)
    assert watcher.poll() is None and session.starts() == [], session.log()
    session.show_screen('tty7')
    assert watcher.wait(timeout=10) == 0
    wait_until(session.starts, 'the start command')
    time.sleep(0.3)
    assert session.starts() == ['--background tty7 /opt/toshy/bin:/usr/bin:/bin'], session.log()
    assert "back in front on 'tty7': starting the keymapper" in session.log()
    assert server.poll() is None


def test_a_keymapper_stopped_by_the_user_is_not_started_again(session):
    _server, keymapper, watcher = watched(session)
    keymapper.terminate()
    assert watcher.wait(timeout=10) == 0
    session.show_screen('tty2')
    session.show_screen('tty7')
    time.sleep(1)
    assert session.starts() == [] and 'stopped or replaced' in session.log()


def test_a_logout_while_another_screen_is_in_front(session):
    server, keymapper, watcher = watched(session)
    session.show_screen('tty8')
    keymapper.wait(timeout=10)
    server.kill()
    assert watcher.wait(timeout=10) == 0
    session.show_screen('tty7')
    time.sleep(0.8)
    assert session.starts() == [] and 'the session is over' in session.log()


@pytest.mark.parametrize('screens', [('tty3', 'tty7', 'tty8', 'tty7', 'tty3', 'tty7'), ('tty63',), ('',),
                                     ('ttyS0 tty0', 'tty7', 'tty63'), None],
                         ids=['short', 'suspend', 'empty', 'odd', 'gone'])
def test_what_is_no_lasting_switch_stops_nothing(session, screens):
    session.changes['AWAY_SECS'] = 0.6
    _server, keymapper, watcher = watched(session)
    if screens is None:
        # What a read error looks like for the open file: nothing in it
        os.truncate(session.changes['ACTIVE_SCREEN_PATH'], 0)
    for name in screens or ():
        session.show_screen(name)
        time.sleep(0.15)
    time.sleep(0 if screens and len(screens) > 3 else 1)
    assert keymapper.poll() is None and watcher.poll() is None, session.log()


def test_a_start_command_that_cannot_run_is_tried_again_and_no_storm(session):
    session.changes['START_AGAIN_SECS'] = 0.7
    os.remove(session.start_command())
    _server, keymapper, watcher = watched(session)
    session.show_screen('tty8')
    keymapper.wait(timeout=10)
    session.show_screen('tty7')
    session.wait_for_log('could not be run', count=2)
    assert session.log().count('could not be run') == 2
    session.start_command()
    assert watcher.wait(timeout=10) == 0
    wait_until(session.starts, 'the start command')
    assert len(session.starts()) == 1


def test_a_screen_never_seen_in_front_is_not_believed(session):
    session.show_screen('tty2')
    _server, keymapper, _watcher = watched(session)
    time.sleep(1)
    assert keymapper.poll() is None, session.log()
    session.show_screen('tty7')
    time.sleep(0.3)
    session.show_screen('tty2')
    assert keymapper.wait(timeout=10) == -15


@pytest.mark.parametrize('seen, stops', [('tty7', True), ('tty9', False)])
def test_what_the_last_monitor_saw_counts(session, seen, stops):
    session.show_screen('tty2')
    _server, keymapper, _watcher = watched(session, f'--screen={seen}')
    time.sleep(1)
    assert (keymapper.poll() is not None) is stops, session.log()


def test_without_a_certain_screen_only_a_logout_counts(session):
    server, keymapper, watcher = watched_logout_only(session)
    session.show_screen('tty2')
    time.sleep(1)
    assert keymapper.poll() is None, session.log()
    server.kill()
    assert watcher.wait(timeout=10) == 0 and keymapper.wait(timeout=1) == -15


def watched_logout_only(session):
    server = session.display_server(None, 'Xorg', 'vt7', '-sharevts')
    keymapper = session.keymapper()
    watcher = session.monitor(keymapper)
    session.wait_for_log('only a logout is watched for')
    return server, keymapper, watcher


@pytest.mark.parametrize('words, controlling, screen', [
    ('/usr/lib/Xorg :0 -seat seat0 -auth /run/x vt7 -novtswitch', 'tty7', 'tty7'),
    ('/usr/lib/Xorg :0 vt8', '', 'tty8'),
    ('/usr/lib/Xorg -nolisten tcp -auth /run/x', 'tty7', 'tty7'),
    ('labwc', 'tty1', 'tty1'),
    ('/usr/lib/Xorg :0 vt2 -keeptty', 'tty1', 'tty2'),
    ('/usr/lib/Xorg :0 -keeptty', 'tty1', None),
    ('/usr/lib/Xorg :0 vt7', 'tty1', None),
    ('/usr/lib/Xorg :0 vt7 vt9', 'tty7', None),
    ('/usr/lib/Xorg :1 -seat seat-usb', 'tty7', None),
    ('/usr/lib/Xorg :1 -seat seat0 vt8 -sharevts', 'tty8', None),
    ('Xephyr :5', '', None),
    ('compositor vterm vt', '', None)])
def test_the_screen_of_a_display_server(monitor, monkeypatch, words, controlling, screen):
    monkeypatch.setattr(monitor, 'controlling_screen', lambda pid: controlling)
    server = types.SimpleNamespace(pid=77, words=words.split())
    if screen:
        assert monitor.screen_of(server) == screen
    else:
        with pytest.raises(monitor.Unsure):
            monitor.screen_of(server)


def test_a_session_of_another_seat_has_no_screen(monitor, monkeypatch):
    monkeypatch.setattr(monitor, 'controlling_screen', lambda pid: 'tty1')
    monkeypatch.setenv('XDG_SEAT', 'seat1')
    with pytest.raises(monitor.Unsure):
        monitor.screen_of(types.SimpleNamespace(pid=77, words=['labwc']))


def test_the_controlling_terminal_is_read_from_the_kernel(monitor):
    """A process without a terminal has none; what a terminal's number means is fixed in the kernel."""
    assert monitor.controlling_screen(1) == ''
    for minor, name in ((7, 'tty7'), (0, ''), (64, '')):
        device = os.makedev(4, minor)
        stat = f'77 (X) org) S 1 77 77 {device} 77 4194560'
        monitor.open = lambda *_args, text=stat, **_options: _Text(text)
        assert monitor.controlling_screen(77) == name


class _Text:
    def __init__(self, text):
        self.read = text.encode

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


# -- the start script --

@pytest.mark.parametrize('value, screen', [('tty7', 'tty7'), ('tty7 --pid=1', None), ('', None)])
def test_the_start_script_passes_the_return_on(tmp_path, monkeypatch, value, screen):
    home = Home(tmp_path)
    home.env['TOSHY_SESSION_RETURN'] = value
    try:
        start_config(home, 'runit', monkeypatch, NOTING_MONITOR)
        note = os.path.join(home.root, 'monitor.json')
        home.wait_for(lambda: read_text(note).endswith('}'), 'the monitor')
        assert (f', "--screen={screen}"]' in read_text(note)) is bool(screen), read_text(note)
        with open(f"/proc/{home.started()['pid']}/environ", 'rb') as environ_file:
            assert b'TOSHY_SESSION_RETURN' not in environ_file.read()
        time.sleep(1)
        assert bool(home.window_log()) is not bool(screen), home.report()
    finally:
        home.close()


def test_the_stop_finds_a_monitor_with_a_screen(place):       # noqa: F811
    own, _decoys = start_own_and_decoys(place, 'scripts/' + MONITOR_NAME, ['-I', '-u'],
                                        ['--pid=4127', '--screen=tty7'])
    found = place.found(place.stop_with_helper('toshy_stop_session_monitor'))
    assert found == own, (own - found, found - own)


# End of file #
