#!/usr/bin/env python3
"""
tests/test_kickstart_failed_config.py

The login kickstart ('scripts/toshy-login-kickstart.sh', run whole against the stand-ins of
'tests/session_env_standins.py') and a config service that is 'failed' at login. A lingering
user manager keeps such a unit failed into the next login, and the session monitor restarts
only what it stopped itself. The kickstart resets it and starts it without blocking, with one
line naming its result and exit status, when it is loaded, enabled, failed
and has no job queued; statuses 78 and 79 included (the unit's own checks decide again). It
leaves an inactive or active one, one that is not enabled, and one with a job queued. The
gate's state is read before anything is started, and the companions are reset first.
"""
__version__ = '20261224'

import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR     # noqa: E402

from tests.session_env_standins import GateWorld, step                       # noqa: E402
from tests.test_session_env_consumers import (_kickstart_world, _run_kickstart,  # noqa: E402
                                              _changing, KDE_ENV, GATE_UNIT,
                                              MIXED_COMPANIONS)

CONFIG_UNIT = 'toshy-config.service'
CONFIG_PROPS_KEY = ('show -p LoadState -p ActiveState -p Result -p ExecMainStatus '
                    f'-p UnitFileState {CONFIG_UNIT}')
REVIVE_CALLS = [['reset-failed', CONFIG_UNIT], ['start', '--no-block', CONFIG_UNIT]]
ALL_COMPANIONS_ACTIVE = {unit: ('loaded', 'active', 'success', 'enabled')
                         for unit in MIXED_COMPANIONS}


def _config_props(load, active, result, status, file_state):
    return [f'LoadState={load}\nActiveState={active}\nResult={result}\n'
            f'ExecMainStatus={status}\nUnitFileState={file_state}\n', 0]


# (label, config props, config job, revived, words of the revive line)
CASES = [
    ("failed, result 'signal'", _config_props('loaded', 'failed', 'signal', 9, 'enabled'),
        '', True, "(result 'signal', status '9')"),
    ('failed with status 78', _config_props('loaded', 'failed', 'exit-code', 78, 'enabled'),
        '', True, "(result 'exit-code', status '78')"),
    ('failed with status 79', _config_props('loaded', 'failed', 'exit-code', 79, 'enabled'),
        '', True, "(result 'exit-code', status '79')"),
    ('failed at its start limit', _config_props('loaded', 'failed', 'start-limit-hit', 1,
                                                'enabled'), '', True,
        "(result 'start-limit-hit', status '1')"),
    ('failed, a job already queued', _config_props('loaded', 'failed', 'signal', 9, 'enabled'),
        '2207', False, ''),
    ('failed, not enabled', _config_props('loaded', 'failed', 'exit-code', 1, 'disabled'),
        '', False, ''),
    ('failed, unit file gone', _config_props('not-found', 'failed', 'exit-code', 1, 'enabled'),
        '', False, ''),
    ('inactive (a stop by hand)', _config_props('loaded', 'inactive', 'success', 0, 'enabled'),
        '', False, ''),
    ('active', _config_props('loaded', 'active', 'success', 0, 'enabled'), '', False, ''),
    ('hostile state value', ['LoadState=loaded\nActiveState=failed;touch x\nResult=signal\n'
                             'ExecMainStatus=9\nUnitFileState=enabled\n', 0], '', False, ''),
    ('no answer', ['', 1], '', False, ''),
]


def test_kickstart_revives_only_a_failed_enabled_config():
    """Each config state: the reset and start without blocking only for a loaded, enabled,
    failed config service with no job queued, one line naming its result and
    status; nothing for the others. The gate is looked at before, and no restart command."""
    for label, props, job, revived, words in CASES:
        with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
            _kickstart_world(world, ALL_COMPANIONS_ACTIVE, config_job=job,
                             extra={CONFIG_PROPS_KEY: props})
            proc, calls, restarts = _run_kickstart(world)
        changing = _changing(calls)
        assert proc.returncode == 0, (label, proc.stdout, proc.stderr)
        assert changing == (REVIVE_CALLS if revived else []), (label, changing)
        revive_lines = [line for line in proc.stdout.splitlines()
                        if "' is failed (result" in line]
        if revived:
            assert revive_lines == [
                f"Toshy login kickstart: '{CONFIG_UNIT}' is failed {words}; resetting it and "
                "starting it."], (label, proc.stdout)
            assert calls.index(['is-active', GATE_UNIT]) < calls.index(REVIVE_CALLS[0]), \
                (label, calls)
        else:
            assert revive_lines == [], (label, proc.stdout)
        assert restarts == 0, (label, restarts)


def test_kickstart_resets_companions_before_the_config():
    """Failed companions and a failed config: the companions first (as the session monitor
    starts them), then the config, all without blocking, after the look at the gate."""
    with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        _kickstart_world(world, MIXED_COMPANIONS, extra={
            CONFIG_PROPS_KEY: _config_props('loaded', 'failed', 'signal', 9, 'enabled')})
        proc, calls, _ = _run_kickstart(world)
    changing = _changing(calls)
    assert changing == [['reset-failed', 'toshy-kwin-dbus.service'],
                        ['start', '--no-block', 'toshy-kwin-dbus.service'],
                        ['reset-failed', 'toshy-wlroots-dbus.service'],
                        ['start', '--no-block', 'toshy-wlroots-dbus.service']] + REVIVE_CALLS, \
        changing
    assert calls.index(['is-active', GATE_UNIT]) < calls.index(changing[0]), calls


def test_kickstart_revived_config_with_a_refusal_marker():
    """A failed config revived while a gamescope refusal marker is there: the window context
    services are started as for a skipped config, the marker goes, and the line says that
    Toshy was started (not that it was already running)."""
    with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
        companions = {unit: ('loaded', 'inactive', 'success', 'enabled')
                      for unit in MIXED_COMPANIONS}
        _kickstart_world(world, companions, config_active='active', extra={
            CONFIG_PROPS_KEY: _config_props('loaded', 'failed', 'exit-code', 1, 'enabled')})
        marker_path = world.path('runtime', 'toshy-gamescope-refusal')
        with open(marker_path, 'w', encoding='utf-8') as marker_file:
            marker_file.write('1766312345\n')
        proc, calls, _ = _run_kickstart(world)
        marker_left = os.path.exists(marker_path)
    changing = _changing(calls)
    assert changing[:2] == REVIVE_CALLS, changing
    assert changing[2:] == [['start', unit] for unit in MIXED_COMPANIONS] + \
        [['start', CONFIG_UNIT]], changing
    assert not marker_left
    assert "started Toshy for this desktop session after a gamescope session kept it from " \
        "starting (refused at '1766312345')" in proc.stdout, proc.stdout
    assert 'already started' not in proc.stdout, proc.stdout


# Hostile text in the result or exit status of a failed, enabled config service: (label,
# Result, ExecMainStatus, the result and status the line shows, fragments that must not show).
HOSTILE_VALUES = [
    ('a semicolon command in the result', 'exit-code;touch "$GATE_WORLD/hostile-ran"', '78',
        "(result '(unreadable)', status '78')", ['touch', 'hostile-ran', 'exit-code;']),
    ('a quote and a command substitution in the status', 'exit-code',
        "79'$(touch hostile-quote)'", "(result 'exit-code', status '(unreadable)')",
        ['hostile-quote', '$(', "79'"]),
    ('a terminal escape in the result, an over-long status', '\x1b]0;owned\x07signal',
        '7' * 55, "(result '(unreadable)', status '(unreadable)')", ['\x1b', 'owned', '7' * 41]),
    ('an over-long result of allowed characters', 'start-limit-hit' + '-x' * 15, '1',
        "(result '(unreadable)', status '1')", ['start-limit-hit-x']),
]


def test_kickstart_hides_hostile_result_and_status():
    """A failed, enabled config service whose result or exit status holds text that is not a
    plain word (a command, a quote, a terminal escape, more than 40 characters): it is still
    reset and started, the line shows '(unreadable)' in its place, and none of that text
    reaches the output or a 'systemctl' command line."""
    for label, result, status, shown, fragments in HOSTILE_VALUES:
        props = [f'LoadState=loaded\nActiveState=failed\nResult={result}\n'
                 f'ExecMainStatus={status}\nUnitFileState=enabled\n', 0]
        with GateWorld([step(0, KDE_ENV, sockets=['run:wayland-0'])]) as world:
            _kickstart_world(world, ALL_COMPANIONS_ACTIVE, extra={CONFIG_PROPS_KEY: props})
            proc, calls, restarts = _run_kickstart(world)
            ran = [name for name in ('hostile-ran', 'hostile-quote')
                   if os.path.exists(world.path(name))
                   or os.path.exists(os.path.join(REPO_DIR, name))]
        output = proc.stdout + proc.stderr
        assert proc.returncode == 0, (label, output)
        assert _changing(calls) == REVIVE_CALLS, (label, calls)
        assert (f"Toshy login kickstart: '{CONFIG_UNIT}' is failed {shown}; resetting it and "
                "starting it.") in proc.stdout.splitlines(), (label, output)
        for fragment in fragments:
            assert fragment not in output, (label, fragment, output)
            for call in calls:
                assert not any(fragment in word for word in call), (label, fragment, call)
        assert ran == [], (label, ran)
        assert restarts == 0, (label, restarts)

# End of file #
