#!/usr/bin/env python3
"""
tests/test_session_monitor_no_systemd.py

'scripts/toshy-session-monitor-no-systemd.py' and a logout: it ends the keymapper it was started
for when the display server of the session ends, and does nothing in every other case. Real
processes in a scratch session ('tests/session_monitor_standins.py').

  - A logout, on Wayland and on X11, also with a keymapper that ignores SIGTERM.
  - A live session, a keymapper stopped by the user, another process with a keymapper's name.
  - Whatever cannot be found out for certain, and a system with systemd: nothing is signalled.
  - 'toshy-config-start' starts it, but not under systemd; the stop scripts find it and no look-alike.
"""
__version__ = '20261227'

import os
import sys
import time
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
from tests.session_monitor_standins import MONITOR_NAME, Session
from tests.test_config_start_notice_script import Home, read_text, write_program
from tests.test_stop_earlier import place, start_own_and_decoys     # noqa: F401 (a fixture)

BIN_DIR = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
WATCHING = 'the display server is process'


@pytest.fixture
def session():
    # Not 'tmp_path': the name of a socket has room for 107 characters only
    with tempfile.TemporaryDirectory(prefix='s') as folder:
        scratch = Session(folder)
        try:
            yield scratch
        finally:
            scratch.close()


@pytest.mark.parametrize('display, socket_name', [
    (None, None), (':0', 'X0'), (':12.0', 'X12'), ('unix:3', 'X3')],
    ids=['wayland', 'x11', 'x11-screen', 'x11-unix'])
def test_a_logout_ends_the_keymapper_and_the_monitor(session, display, socket_name):
    path = None
    if display:
        session.env.pop('WAYLAND_DISPLAY')
        session.env['DISPLAY'] = display
        path = os.path.join(session.x11, socket_name)
    server = session.display_server(path)
    keymapper, other = session.keymapper(), session.keymapper()
    monitor = session.monitor(keymapper)
    session.wait_for_log(WATCHING)
    time.sleep(0.5)
    assert keymapper.poll() is None and monitor.poll() is None, session.log()
    server.kill()
    assert monitor.wait(timeout=10) == 0
    assert keymapper.wait(timeout=1) == -15, session.log()
    assert other.poll() is None
    assert 'logout, the display server has ended: stopping the keymapper' in session.log()


def test_a_keymapper_that_ignores_the_stop_is_killed(session):
    server, keymapper = session.display_server(), session.keymapper('--stubborn')
    monitor = session.monitor(keymapper)
    session.wait_for_log(WATCHING)
    server.terminate()
    assert monitor.wait(timeout=10) == 0
    assert keymapper.wait(timeout=1) == -9 and 'SIGKILL' in session.log()


def test_a_keymapper_stopped_by_the_user_ends_the_monitor(session):
    server, keymapper, other = session.display_server(), session.keymapper(), session.keymapper()
    monitor = session.monitor(keymapper)
    session.wait_for_log(WATCHING)
    keymapper.terminate()
    keymapper.wait(timeout=5)
    assert monitor.wait(timeout=10) == 0
    assert 'stopped or replaced' in session.log() and 'stopping the keymapper' not in session.log()
    assert server.poll() is None and other.poll() is None


@pytest.mark.parametrize('changes, reason', [
    ({'WAYLAND_DISPLAY': ''}, 'no display server of this machine is named'),
    ({'WAYLAND_DISPLAY': '', 'DISPLAY': 'localhost:10.0'}, 'no display server of this machine is named'),
    ({'WAYLAND_DISPLAY': '', 'DISPLAY': ':twelve'}, 'no display server of this machine is named'),
    ({'WAYLAND_DISPLAY': 'wayland-7', 'DISPLAY': ':0'}, 'no display server answers'),
    ({'XDG_RUNTIME_DIR': ''}, 'XDG_RUNTIME_DIR is not set')],
    ids=['no-display', 'ssh-forwarded', 'odd-display', 'stale-wayland', 'no-runtime-dir'])
def test_an_unknown_display_server_leaves_the_keymapper_alone(session, changes, reason):
    session.display_server()
    session.display_server(os.path.join(session.x11, 'X0'))
    session.env.update(changes)
    keymapper = session.keymapper()
    monitor = session.monitor(keymapper)
    assert monitor.wait(timeout=10) == 1
    assert reason in session.log() and keymapper.poll() is None, session.log()


def test_the_x_server_of_a_wayland_session_is_not_taken_for_its_display_server(session):
    session.env.update(WAYLAND_DISPLAY='', DISPLAY=':0')
    session.display_server(os.path.join(session.x11, 'X0'), '/usr/bin/Xwayland')
    keymapper = session.keymapper()
    assert session.monitor(keymapper).wait(timeout=10) == 1
    assert 'belongs to a Wayland session' in session.log() and keymapper.poll() is None


def test_a_process_that_is_no_keymapper_is_never_held(session):
    session.display_server()
    editor = session.keymapper(name='xwaykeyz-notes')
    ended = session.keymapper()
    ended.kill()
    ended.wait(timeout=5)
    for process in (editor, ended):
        assert session.monitor(process).wait(timeout=10) == 1
    assert "is not this user's keymapper" in session.log() and editor.poll() is None


@pytest.mark.parametrize('how', ['folder', 'name'])
def test_with_systemd_it_does_nothing(session, how):
    if how == 'folder':
        os.mkdir(session.changes['SYSTEMD_RUN_DIR'])
    else:
        session.write('init-name', 'systemd\n')
    server, keymapper = session.display_server(), session.keymapper()
    assert session.monitor(keymapper).wait(timeout=10) == 0
    server.kill()
    time.sleep(0.5)
    assert keymapper.poll() is None and 'systemd is in charge' in session.log()


def test_a_long_log_is_put_aside(session):
    session.changes['LOG_BYTES_MAX'] = 300
    session.env['WAYLAND_DISPLAY'] = 'none'
    for _ in range(2):
        assert session.monitor(session.keymapper()).wait(timeout=10) == 1
    old = read_text(session.log_path + '.old')
    assert old.count('not monitoring') + session.log().count('not monitoring') == 2, (old, session.log())
    assert session.log().count('not monitoring') == 1


# -- the scripts that start and stop it --

def start_config(home, init_name, monkeypatch, monitor_text):
    """Run 'toshy-config-start' in the scratch home 'home', with the init system's name 'init_name'."""
    monitor = os.path.join(home.toshy, 'app', 'scripts', MONITOR_NAME)
    write_program(monitor, monitor_text, executable=False)
    text = read_text(os.path.join(BIN_DIR, 'toshy-config-start.sh'))
    assert text.count('/proc/1/comm') == 4
    comm_path = os.path.join(home.root, 'init-name')
    write_program(comm_path, init_name + '\n', False)
    script = os.path.join(home.toshy, 'app', 'scripts', 'bin', 'toshy-config-start.sh')
    write_program(script, text.replace('/proc/1/comm', comm_path))
    helper = 'toshy-stop-earlier.sh'
    write_program(os.path.join(home.toshy, 'app', 'scripts', helper),
                  read_text(os.path.join(SHIPPED_DIR, 'scripts', helper)), False)
    monkeypatch.setattr('tests.test_config_start_notice_script.SCRIPT_PATH', script)
    home.start()
    home.wait_for(home.started, 'keymapper start')
    return monitor


NOTING_MONITOR = '''import os, sys, json
with open(os.path.join(os.environ['STANDIN_ROOT'], 'monitor.json'), 'w') as note:
    json.dump({'words': sys.orig_argv, 'folder': os.getcwd()}, note)
'''


def test_the_start_script_starts_it_for_the_keymapper(tmp_path, monkeypatch):
    home = Home(tmp_path, with_runner=False)
    try:
        monitor = start_config(home, 'runit', monkeypatch, NOTING_MONITOR)
        note = os.path.join(home.root, 'monitor.json')
        home.wait_for(lambda: read_text(note).endswith('}'), 'the monitor')
        assert read_text(note) == ('{"words": ["%s", "-I", "-u", "%s", "--pid=%d"], "folder": "/"}'
                                   % (sys.executable, monitor, home.started()['pid']))
    finally:
        home.close()


def test_the_start_script_leaves_it_out_under_systemd(tmp_path, monkeypatch):
    home = Home(tmp_path, with_runner=False)
    try:
        start_config(home, 'systemd', monkeypatch, NOTING_MONITOR)
        time.sleep(1)
        assert not os.path.exists(os.path.join(home.root, 'monitor.json'))
    finally:
        home.close()


def test_the_stop_finds_the_monitor_and_no_look_alike(place):       # noqa: F811
    own, _decoys = start_own_and_decoys(place, 'scripts/' + MONITOR_NAME, ['-I', '-u'], ['--pid=4127'])
    stop = place.stop_with_helper('toshy_stop_session_monitor')
    found = place.found(stop)
    assert found == own, (stop, own - found, found - own)


@pytest.mark.parametrize('name', ['toshy-config-start.sh', 'toshy-config-start-verbose.sh',
                                  'toshy-config-stop.sh'])
def test_every_stop_of_the_keymapper_stops_the_monitor_first(name):
    lines = read_text(os.path.join(BIN_DIR, name)).splitlines()
    assert lines.count('toshy_stop_session_monitor') == 1
    first_stop = min(index for index, line in enumerate(lines) if line.startswith('pkill '))
    assert lines.index('toshy_stop_session_monitor') < first_stop


# End of file #
