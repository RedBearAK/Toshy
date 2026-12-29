#!/usr/bin/env python3
"""
tests/test_session_env_units.py

The session environment gate's unit file and its place in the other units and scripts:

  - 'toshy-session-env.service': a oneshot that stays active, stops when unneeded, has no
    [Install] section and no start time limit, counts the waiter's soft-ready status as success,
    and runs the waiter and the start condition from the install folder;
  - the four window context D-Bus services, the config service and the start notice want the
    gate and are ordered after it; the session monitor is not; the four and the config
    service are ordered after 'default.target', so that neither 'default.target' nor the
    session monitor waits for the gate; each old check in the units is still there;
  - the setup scripts copy the unit, the remove script stops and removes it, the stop
    command and the session monitor stop it, the versions report lists its script.
"""
__version__ = '20261224'

import os
import re
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

UNIT_DIR = os.path.join(SHIPPED_DIR, 'systemd-user-service-units')
GATE_UNIT = 'toshy-session-env.service'
GATED_UNITS = ('toshy-cosmic-dbus.service', 'toshy-kwin-dbus.service', 'toshy-polo-dbus.service',
               'toshy-wlroots-dbus.service', 'toshy-config.service', 'toshy-start-notice.service')


def _unit_sections(unit_name):
    """{section: {key: [values]}} of a unit file, comments left out."""
    sections = {}
    current = None
    with open(os.path.join(UNIT_DIR, unit_name), encoding='utf-8') as unit_file:
        for raw_line in unit_file:
            line = raw_line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('[') and line.endswith(']'):
                current = sections.setdefault(line[1:-1], {})
                continue
            key, sep, value = line.partition('=')
            assert sep and current is not None, (unit_name, line)
            current.setdefault(key, []).append(value)
    return sections


def _read(*parts):
    with open(os.path.join(SHIPPED_DIR, *parts), encoding='utf-8') as text_file:
        return text_file.read()


def test_gate_unit_values():
    sections = _unit_sections(GATE_UNIT)
    assert set(sections) == {'Unit', 'Service'}, sections.keys()
    assert sections['Unit']['StopWhenUnneeded'] == ['yes'], sections
    service = sections['Service']
    expected = {
        'Type': ['oneshot'], 'RemainAfterExit': ['yes'], 'TimeoutStartSec': ['infinity'],
        'SuccessExitStatus': ['3 4'], 'SyslogIdentifier': ['toshy-session-env'],
        'ExecStart': ['%h/.config/toshy/app/scripts/tshysvc-session-env'],
        'ExecCondition': ['%h/.config/toshy/app/scripts/tshysvc-session-check'],
    }
    for key, values in expected.items():
        assert service.get(key) == values, (key, service.get(key))
    for key in ('Restart', 'StartLimitBurst', 'Wants', 'After', 'Requires', 'BindsTo'):
        assert key not in service and key not in sections['Unit'], key
    waiter_text = _read('scripts', 'tshysvc-session-env')
    assert re.search(r'^SOFT_READY_STATUS=3$', waiter_text, re.M), 'status differs from the unit'
    assert os.access(os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-session-env'), os.X_OK)


def test_units_want_and_follow_the_gate():
    for unit_name in GATED_UNITS:
        unit = _unit_sections(unit_name)['Unit']
        wants = ' '.join(unit.get('Wants', [])).split()
        after = ' '.join(unit.get('After', [])).split()
        assert wants.count(GATE_UNIT) == 1 and after.count(GATE_UNIT) == 1, (unit_name, unit)
    for unit_name in GATED_UNITS[:5]:
        unit_after = ' '.join(_unit_sections(unit_name)['Unit']['After']).split()
        assert unit_after == ['default.target', GATE_UNIT], (unit_name, unit_after)
    sessmon = _unit_sections('toshy-session-monitor.service')['Unit']
    assert GATE_UNIT not in ' '.join(sessmon.get('Wants', []) + sessmon.get('After', [])), sessmon


def test_default_target_never_waits_for_the_gate():
    """A target is ordered after each unit it wants unless that unit is ordered after the target
    itself (systemd.target(5), default dependencies). So every unit that 'default.target' wants
    and that waits for the gate, directly or through another unit, must be ordered after
    'default.target'; otherwise 'default.target', and with it the user manager's start-up and
    the session monitor, would wait while the gate waits."""
    unit_names = sorted(name for name in os.listdir(UNIT_DIR) if name.endswith('.service'))
    ordered_after = {}
    wanted_by_default = set()
    for unit_name in unit_names:
        sections = _unit_sections(unit_name)
        ordered_after[unit_name] = set(' '.join(sections.get('Unit', {}).get('After', [])).split())
        if 'default.target' in ' '.join(sections.get('Install', {}).get('WantedBy', [])).split():
            wanted_by_default.add(unit_name)

    def behind_gate(unit_name, seen=()):
        if unit_name == GATE_UNIT:
            return True
        return any(behind_gate(other, seen + (unit_name,))
                   for other in ordered_after.get(unit_name, ()) if other not in seen)

    assert {'toshy-config.service', 'toshy-session-monitor.service'} <= wanted_by_default
    gated = [name for name in sorted(wanted_by_default) if behind_gate(name)]
    assert len(gated) == 5, gated
    for unit_name in gated:
        assert 'default.target' in ordered_after[unit_name], unit_name


def test_old_checks_stay_behind_the_gate():
    """Each companion still has its empty-session-type check, now with its canary line; the
    config service still runs its start check; the restart settings are unchanged."""
    for unit_name in GATED_UNITS[:4]:
        service = _unit_sections(unit_name)['Service']
        pre = service.get('ExecStartPre', [])
        assert len(pre) == 1 and 'if [ -z "$XDG_SESSION_TYPE" ]' in pre[0] \
            and 'sleep 3; exit 1; fi' in pre[0] and 'Toshy start canary' in pre[0], pre
        assert service['Restart'] == ['on-failure'] and service['RestartSec'] == ['5'], service
    config = _unit_sections('toshy-config.service')['Service']
    assert config['ExecStartPre'] == ['%h/.config/toshy/app/scripts/toshy-service-config-execstartpre.sh']
    assert config['Restart'] == ['always'] and config['RestartPreventExitStatus'] == ['78 79']


def test_scripts_handle_the_gate_unit():
    setup_text = _read('scripts', 'bin', 'toshy-systemd-setup.sh')
    assert f'cp -f "$SYSD_UNIT_PATH/{GATE_UNIT}"' in setup_text, 'setup does not copy it'
    assert f'"{GATE_UNIT}"' not in setup_text.split('service_names=(')[1].split(')')[0], \
        'the gate is static: never enabled'
    debug_text = _read('scripts', 'bin', 'toshy-systemd-setup-debug.sh')
    assert f'GATE_UNIT_FILE="{GATE_UNIT}"' in debug_text
    assert 'cp -f "$SYSD_UNIT_PATH/$GATE_UNIT_FILE"' in debug_text
    remove_text = _read('scripts', 'bin', 'toshy-systemd-remove.sh')
    assert f'gate_unit="{GATE_UNIT}"' in remove_text
    assert 'systemctl --user stop "$gate_unit"' in remove_text
    assert 'rm -f "$USER_SYSD_PATH/$gate_unit"' in remove_text
    assert f'systemctl --user stop {GATE_UNIT}' in _read('scripts', 'bin', 'toshy-services-stop.sh')
    sessmon_text = _read('scripts', 'tshysvc-sessmon')
    assert sessmon_text.count(f'systemctl --user stop {GATE_UNIT}') == 1, 'sessmon stops'
    stop_body = sessmon_text.split('stop_toshy_services() {', 1)[1].split('\n}\n', 1)[0]
    assert f'systemctl --user stop {GATE_UNIT}' in stop_body, 'the gate in the stop function'
    start_body = sessmon_text.split('start_toshy_services() {', 1)[1].split('\n}\n', 1)[0]
    restarts = [line.strip() for line in start_body.splitlines()
                if line.strip().startswith('systemctl --user restart')]
    assert len(restarts) == 5 and all('restart --no-block toshy-' in line for line in restarts), \
        restarts
    assert start_body.index('systemctl --user reset-failed') < start_body.index(restarts[0])
    versions_text = _read('scripts', 'toshy_versions.py')
    assert "'scripts', 'tshysvc-session-env')" in versions_text
    assert '("SysD Svc: Session Env Gate",  session_env_path)' in versions_text
    service_manager_text = _read('toshy_common', 'service_manager.py')
    enable_and_disable = service_manager_text[service_manager_text.index('def enable_services('):]
    assert 'services_to_disable = [' in enable_and_disable
    assert GATE_UNIT not in enable_and_disable, 'a static unit is in no enable list'

# End of file #
