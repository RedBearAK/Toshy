#!/usr/bin/env python3
"""
tests/test_status_kwin_window_wait.py

'toshy-services-status' says WAITING while the running KWin D-Bus service has no window from Toshy's
KWin script. The command runs whole in a 'GateWorld' ('tests/session_env_standins.py'), with stand-ins
for 'systemctl' and 'ps'. 'busctl' is a stand-in too, except in the last test: there the real one asks
the real service on a private bus (the bench of 'tests/test_kwin_load_by_path.py').
"""
__version__ = '20261226'

import os
import sys
import json
import shutil
import subprocess

import pytest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR                                 # noqa: E402
from tests.session_env_standins import GateWorld, step                      # noqa: E402
from tests.test_companion_stop_signal import child_python, private_bus      # noqa: E402,F401 (fixtures)
from tests.test_kwin_load_by_path import bench                              # noqa: E402,F401 (fixture)

STATUS_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-services-status.sh')
KWIN_UNIT = 'toshy-kwin-dbus.service'
SERVICE_PID = '4711'
QUESTION = ['--user', '--auto-start=no', 'call', 'org.toshy.Plasma', '/org/toshy/Plasma',
            'org.toshy.Plasma', 'GetActiveWindow']

# 'ps -p 1' is asked for the init system, 'ps -o etimes=' for the age of the service's process
PS_STANDIN = ('#!/bin/sh\n'
              'case "$*" in\n'
              '    "-p 1 -o comm=") echo systemd ;;\n'
              f'    "-o etimes= -p {SERVICE_PID}") cat "$GATE_WORLD/age" ;;\n'
              '    *) exit 1 ;;\n'
              'esac\n')
BUSCTL_STANDIN = ('#!/bin/sh\n'
                  'printf "%s\\n" "$@" > "$GATE_WORLD/busctl.log"\n'
                  'cat "$GATE_WORLD/reply"\n'
                  'exit "$(cat "$GATE_WORLD/reply-status")"\n')
HANGING_BUSCTL = '#!/bin/sh\nexec sleep 60\n'


def reply(caption, resource_class, has_window):
    """The service's answer as 'busctl call' prints it"""
    return (f'a{{sv}} 4 "caption" s "{caption}" "resource_class" s "{resource_class}" '
            f'"resource_name" s "{resource_class}" "has_window" b {has_window}\n')


NO_WINDOW = reply('NO_DATA', 'NO_DATA', 'false')


def _tool(world, name, text):
    tool_path = world.path('bin', name)
    with open(tool_path, 'w', encoding='utf-8') as tool_file:
        tool_file.write(text)
    os.chmod(tool_path, 0o755)


def _status(age='     3725\n', active='active', answer=NO_WINDOW, answer_status=0, busctl=BUSCTL_STANDIN,
            extra_env=None):
    """Run the command. Returns its WAITING lines and the arguments 'busctl' got (None: not asked)."""
    with GateWorld([step(0, [])]) as world:
        _tool(world, 'ps', PS_STANDIN)
        if busctl is not None:
            _tool(world, 'busctl', busctl)
        for name, text in (('age', age), ('reply', answer), ('reply-status', str(answer_status))):
            with open(world.path(name), 'w', encoding='utf-8') as answer_file:
                answer_file.write(text)
        world.set_answers({'list-unit-files': ['', 0],
                           f'is-active {KWIN_UNIT}': [f'{active}\n', 0 if active == 'active' else 3],
                           f'show -p MainPID {KWIN_UNIT}': [f'MainPID={SERVICE_PID}\n', 0]})
        proc = subprocess.run(['bash', STATUS_SCRIPT], env=world.env(extra_env, clock=False),
                              capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        assert proc.returncode == 0 and proc.stderr == '', (proc.stdout, proc.stderr)
        assert ['status', KWIN_UNIT] in world.calls() and 'toshy-services-enable' in proc.stdout
        asked = None
        if os.path.exists(world.path('busctl.log')):
            with open(world.path('busctl.log'), encoding='utf-8') as log_file:
                asked = log_file.read().splitlines()
    return [line for line in proc.stdout.splitlines() if 'WAITING' in line], asked


def _is_the_line(lines):
    return (len(lines) == 1 and lines[0].startswith("WAITING: Toshy's KWin script has not reported a window")
            and KWIN_UNIT in lines[0] and 'focus another window' in lines[0]
            and 'toshy-services-restart' in lines[0] and 'toshy-services-log' in lines[0])


def test_line_while_no_window_was_reported():
    lines, asked = _status()
    assert _is_the_line(lines), lines
    assert asked == QUESTION, asked     # '--auto-start=no': asking never starts a service


@pytest.mark.parametrize('age, said', [('0\n', False), ('      8\n', False), ('     29\n', False),
                                       ('     30\n', True), ('  90061\n', True), ('', False),
                                       ('ELAPSED\n', False)])
def test_young_service_is_not_reported(age, said):
    lines, asked = _status(age=age)
    assert _is_the_line(lines) if said else lines == [], (age, lines)
    assert (asked is not None) is said, (age, asked)


@pytest.mark.parametrize('active', ['inactive', 'activating', 'failed', 'deactivating'])
def test_service_that_is_not_active_is_not_asked(active):
    assert _status(active=active) == ([], None)


@pytest.mark.parametrize('answer, answer_status', [
    (reply('notes.txt - Kate', 'org.kde.kate', 'true'), 0),
    (reply(r'x \"has_window\" b false', 'org.kde.konsole', 'true'), 0),     # in a window's title
    ('a{sv} 3 "caption" s "NO_DATA" "resource_class" s "NO_DATA" "resource_name" s "NO_DATA"\n', 0),
    ('', 1)], ids=['window', 'title-like-the-entry', 'older-service', 'no-answer'])
def test_no_line_without_a_clear_no(answer, answer_status):
    assert _status(answer=answer, answer_status=answer_status) == ([], QUESTION)


def test_hanging_service_does_not_hold_up_the_command():
    assert _status(busctl=HANGING_BUSCTL) == ([], None)     # the run has a limit of 30 s


@pytest.mark.skipif(shutil.which('busctl', path='/usr/bin:/bin') is None, reason="needs 'busctl'")
def test_real_busctl_and_service(bench):                                    # noqa: F811
    def lines():
        return _status(busctl=None, extra_env={
            'DBUS_SESSION_BUS_ADDRESS': bench.env['DBUS_SESSION_BUS_ADDRESS']})[0]

    assert lines() == []        # nobody owns the service's name
    kwin = bench.kwin(window=False)
    service = bench.start_service()
    service.wait_for('waiting for its first report')
    assert _is_the_line(lines()), lines()
    for caption in ('notes.txt', 'x "has_window" b false', ''):
        code = ('import sys, json, dbus; dbus.SessionBus().call_blocking("org.toshy.Plasma", '
                '"/org/toshy/Plasma", "org.toshy.Plasma", "NotifyActiveWindow", "sss", '
                'json.loads(sys.argv[1]), timeout=5)')
        subprocess.run([bench.python, '-I', '-B', '-c', code, json.dumps([caption, 'kate', 'kate'])],
                       env=bench.env, cwd=str(bench.tmp_path), check=True, timeout=20)
        assert lines() == [], caption
    kwin.close()                # the service forgets the window of a KWin that ended
    service.wait_for('has no owner any more')
    assert _is_the_line(lines()), lines()

# End of file #
