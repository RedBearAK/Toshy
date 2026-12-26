#!/usr/bin/env python3
"""
tests/test_kickstart_monitor_gate_waits.py

The login kickstart ('scripts/toshy-login-kickstart.sh', run whole against the stand-ins of
'tests/session_env_standins.py') when the session environment gate still waits and the config
service's start is queued behind it. The kickstart leaves early then, before its check of the
session monitor; a monitor that is enabled but not running (inactive or failed) is started
without blocking first, with one line, so it does not stay down for that login. An active or
activating monitor is left alone, and a monitor that is not enabled stops the kickstart
before anything is done, as before.
"""
__version__ = '20261224'

import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.session_env_standins import GateWorld, step                       # noqa: E402
from tests.test_session_env_consumers import (_kickstart_world, _run_kickstart,  # noqa: E402
                                              _changing, COMPANIONS)

SESSMON_UNIT = 'toshy-session-monitor.service'
MONITOR_START = ['start', '--no-block', SESSMON_UNIT]
MONITOR_LINE = (f"Toshy login kickstart: the session monitor ('{SESSMON_UNIT}') is not running; "
                "starting it without waiting for it.")
GATE_WORDS = "the session environment gate ('toshy-session-env.service') still waits"

# (label, monitor state, monitor enabled, config job, started)
CASES = [
    ('inactive', 'inactive', True, '1897', True),
    ('active', 'active', True, '1898', False),
    ('failed', 'failed', True, '2203', True),
    ('activating', 'activating', True, '1899', False),
    ('not enabled', 'inactive', False, '1900', False),
]


def test_kickstart_starts_a_stopped_monitor_while_the_gate_waits():
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    for label, sessmon, enabled, job, started in CASES:
        extra = {}
        if not enabled:
            extra[f'is-enabled {SESSMON_UNIT}'] = ['disabled\n', 1]
        with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
            _kickstart_world(world, companions, gate_active='activating', sessmon=sessmon,
                             config_job=job, extra=extra)
            proc, calls, restarts = _run_kickstart(world)
        lines = proc.stdout.splitlines()
        assert proc.returncode == 0, (label, proc.stdout, proc.stderr)
        assert restarts == 0, (label, proc.stdout)
        assert _changing(calls) == ([MONITOR_START] if started else []), (label, calls)
        assert (MONITOR_LINE in lines) is started, (label, proc.stdout)
        assert (GATE_WORDS in proc.stdout) is enabled, (label, proc.stdout)
        if started:
            assert lines.index(MONITOR_LINE) > [index for index, line in enumerate(lines)
                                                if GATE_WORDS in line][0], (label, lines)

# End of file #
