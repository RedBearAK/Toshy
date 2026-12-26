#!/usr/bin/env python3
"""
tests/test_kickstart_marker_lines.py

The login kickstart's lines for a gamescope refusal marker ('scripts/toshy-login-kickstart.sh',
run whole against the stand-ins of 'tests/session_env_standins.py'), in the state a GNOME guest
showed: a stale, empty marker (made by hand), Toshy's start queued behind the waiting session
environment gate before the login, and the gate letting it through within a second of the
login, before the kickstart's first look (it pauses 5 s first). The kickstart then finds the
gate done, the session monitor running and the config service active or activating: it
removes the marker and says the config service was already started, naming the queued start
among the ways, and that the marker held no time (not "refused at ''"). The same holds for the
line of a start still queued behind the gate, and a marker with a time still shows it.
"""
__version__ = '20261224'

import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.session_env_standins import GateWorld, step                       # noqa: E402
from tests.test_session_env_consumers import (_kickstart_world, _run_kickstart,  # noqa: E402
                                              _changing, KDE_ENV, COMPANIONS)

RUNNING_LINE = ("Toshy login kickstart: the config service was already started in this desktop "
                "session (by a start queued behind the session environment gate, by the session "
                "monitor, or by hand) after a gamescope session kept it from starting ({when}); "
                "removed the refusal marker.")
QUEUED_LINE = ("Toshy login kickstart: the start of Toshy for this desktop session, after a "
               "gamescope session kept it from starting ({when}), is queued behind the session "
               "environment gate ('toshy-session-env.service').")
NO_TIME = 'its refusal marker held no time'
ACTIVE_COMPANIONS = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}


def _run(marker_text, gate_active, config_active, config_job=''):
    with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        _kickstart_world(world, ACTIVE_COMPANIONS, gate_active=gate_active, sessmon='active',
                         config_active=config_active, config_job=config_job, extra={
                             'show -p ActiveState -p ExecMainStatus toshy-config.service':
                                 [f'ActiveState={config_active}\nExecMainStatus=0\n', 0]})
        marker_path = world.path('runtime', 'toshy-gamescope-refusal')
        with open(marker_path, 'w', encoding='utf-8') as marker_file:
            marker_file.write(marker_text)
        proc, calls, restarts = _run_kickstart(world)
        marker_left = os.path.exists(marker_path)
    return proc, calls, restarts, marker_left


def test_guest_state_says_already_started():
    """The guest's state: gate done, config active or activating, an empty marker. Two lines
    only (the version and the running line), the marker gone, nothing started."""
    for config_active in ('active', 'activating'):
        proc, calls, restarts, marker_left = _run('', 'active', config_active)
        lines = proc.stdout.splitlines()
        assert lines[1:] == [RUNNING_LINE.format(when=NO_TIME)], (config_active, lines)
        assert lines[0].startswith('Toshy login kickstart ('), lines
        assert _changing(calls) == [] and restarts == 0, (config_active, calls)
        assert not marker_left, config_active
        assert "refused at ''" not in proc.stdout, proc.stdout


def test_marker_time_in_each_line():
    """A marker with a time shows it; an empty one, or one with no digits, says it held no
    time: for the running line and for the line of a start still queued behind the gate."""
    for marker_text, when in (('1766543210\n', "refused at '1766543210'"), ('', NO_TIME),
                              ('not a time\n', NO_TIME)):
        proc, _, _, marker_left = _run(marker_text, 'active', 'active')
        assert RUNNING_LINE.format(when=when) in proc.stdout.splitlines(), proc.stdout
        assert not marker_left
        proc, _, _, marker_left = _run(marker_text, 'activating', 'inactive', config_job='4127')
        assert QUEUED_LINE.format(when=when) in proc.stdout.splitlines(), proc.stdout
        assert not marker_left

# End of file #
