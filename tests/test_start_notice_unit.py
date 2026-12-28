#!/usr/bin/env python3
"""
tests/test_start_notice_unit.py

The start notice's unit, its launcher and its place among the other Toshy units:

  - the unit: Type=notify with NotifyAccess=main (the poke waits for READY=1, and only the
    main process sets the status text), the gamescope start condition of its siblings, the
    launcher as ExecStart, a restart on failure but not for the runtime's status 79, and no
    [Install] section (it is not enabled for login);
  - the launcher ('scripts/tshysvc-start-notice'): its first command ignores SIGUSR1, and the
    ignored signal reaches the service's Python through the runtime helper and 'exec' (a
    stream of SIGUSR1 during a slow runtime check does not end it); Python is started by path
    with '-I' from '/', so a decoy 'json.py' in the folder the launcher was started from is not
    loaded;
  - the unit is copied by both setup scripts, stopped and removed (not disabled) by the remove
    script, stopped by 'toshy-services-stop' and by the session monitor where it stops the
    other units, shown by 'toshy-services-status', and listed by 'toshy-versions'; it is in no
    enable or disable list.
"""
__version__ = '20261224'

import os
import re
import sys
import time
import signal
import subprocess
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines

UNIT_PATH = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-start-notice.service')
LAUNCHER_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-start-notice')
UNIT_NAME = 'toshy-start-notice.service'


def _read(*parts):
    with open(os.path.join(SHIPPED_DIR, *parts), encoding='utf-8') as read_file:
        return read_file.read()


def _directives(text):
    """{section: [(key, value), ...]} of a unit file, comments left out."""
    sections, current = {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = line[1:-1]
            sections[current] = []
        else:
            key, _, value = line.partition('=')
            sections[current].append((key, value))
    return sections


def test_the_unit():
    sections = _directives(_read('systemd-user-service-units', UNIT_NAME))
    assert set(sections) == {'Unit', 'Service'}
    service = dict(sections['Service'])
    assert service['Type'] == 'notify' and service['NotifyAccess'] == 'main'
    assert service['ExecStart'] == '%h/.config/toshy/app/scripts/tshysvc-start-notice'
    assert service['Restart'] == 'on-failure' and service['RestartPreventExitStatus'] == '79'
    sibling = dict(_directives(_read('systemd-user-service-units',
                                     'toshy-kwin-dbus.service'))['Service'])
    assert service['ExecCondition'] == sibling['ExecCondition']
    assert len([key for key, _ in sections['Service'] if key == 'ExecStart']) == 1


SLOW_RUNTIME_ENV = '''
touch "{marker}"
sleep 1.5
export TOSHY_PYTHON="{python}"
'''

PROBE = '''
import os, sys, signal
print('usr1=' + ('ignored' if signal.getsignal(signal.SIGUSR1) == signal.SIG_IGN else 'other'))
print('cwd=' + os.getcwd())
print('flags=' + str(sys.flags.isolated))
import json
print('json=' + json.__file__)
'''


def test_the_launcher_ignores_pokes_until_the_service_runs(tmp_path):
    """SIGUSR1 sent again and again while the runtime helper runs does not end the launcher,
    and the service's Python starts with it ignored, isolated, from '/'."""
    lines = _read('scripts', 'tshysvc-start-notice').splitlines()
    commands = [line for line in lines if line.strip() and not line.startswith('#')]
    assert commands[0] == "trap '' USR1", commands[:2]
    assert commands[-1] == ('exec "${TOSHY_PYTHON}" -I -u '
                            '"${TOSHY_PROGRAM_FOLDER}/scripts/toshy-start-notice.py"')
    home = tmp_path / 'home'
    scripts = Path(make_program_dir(home / '.config' / 'toshy')) / 'scripts'
    marker = tmp_path / 'helper-running'
    (scripts / 'toshy-runtime-env.sh').write_text(
        folder_lines() + SLOW_RUNTIME_ENV.format(marker=marker, python=sys.executable))
    (scripts / 'toshy-start-notice.py').write_text(PROBE)
    decoys = tmp_path / 'decoys'
    decoys.mkdir()
    (decoys / 'json.py').write_text('raise SystemExit("the decoy json.py was loaded")\n')
    proc = subprocess.Popen(['bash', LAUNCHER_PATH], cwd=str(decoys), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env={'HOME': str(home), 'PATH': '/usr/bin:/bin'})
    try:
        deadline = time.monotonic() + 10
        while not marker.exists():
            assert time.monotonic() < deadline and proc.poll() is None
            time.sleep(0.01)
        sent = 0
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                proc.send_signal(signal.SIGUSR1)
                sent += 1
            except ProcessLookupError:
                break
            time.sleep(0.02)
        output = proc.communicate(timeout=10)[0].decode()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
    assert proc.returncode == 0 and sent > 20, (proc.returncode, sent, output)
    assert 'usr1=ignored' in output and 'cwd=/\n' in output and 'flags=1' in output, output
    assert 'decoys' not in output.split('json=')[1], output


def test_the_unit_in_every_list():
    setup = _read('scripts', 'bin', 'toshy-systemd-setup.sh')
    assert f'cp -f "$SYSD_UNIT_PATH/{UNIT_NAME}"' in setup
    setup_block = setup[setup.index('service_names=('):]
    assert UNIT_NAME not in setup_block[:setup_block.index(')')]     # never enabled
    debug = _read('scripts', 'bin', 'toshy-systemd-setup-debug.sh')
    assert f'NOTICE_UNIT_FILE="{UNIT_NAME}"' in debug
    assert 'cp -f "$SYSD_UNIT_PATH/$NOTICE_UNIT_FILE"' in debug
    remove = _read('scripts', 'bin', 'toshy-systemd-remove.sh')
    notice_block = remove[remove.index(f'notice_unit="{UNIT_NAME}"'):]
    notice_block = notice_block[:notice_block.index('\nfi\n') + 4]
    assert 'systemctl --user stop "$notice_unit"' in notice_block
    assert 'rm -f "$USER_SYSD_PATH/$notice_unit"' in notice_block
    assert 'disable' not in notice_block
    stop = _read('scripts', 'bin', 'toshy-services-stop.sh')
    assert stop.index(f'systemctl --user stop {UNIT_NAME}') > \
        stop.index('systemctl --user stop toshy-config.service')
    assert f'systemctl --user status {UNIT_NAME}' in \
        _read('scripts', 'bin', 'toshy-services-status.sh')
    sessmon = _read('scripts', 'tshysvc-sessmon')
    stop_function = sessmon[sessmon.index('stop_toshy_services() {'):]
    stop_function = stop_function[:stop_function.index('\n}\n')]
    assert f'systemctl --user stop {UNIT_NAME}' in stop_function
    # A full logout stops through that function, and the monitor does not stop itself.
    logout = sessmon[sessmon.index('    if ! session_shown; then\n        stop_config_without_session\n'):]
    logout = logout[:logout.index('\n    fi\n')]
    assert "wait_for_login_session 'left'" in logout
    no_session_stop = sessmon[sessmon.index('stop_config_without_session() {'):]
    no_session_stop = no_session_stop[:no_session_stop.index('\n}\n')]
    assert 'stop_toshy_services "' in no_session_stop
    assert 'toshy-session-monitor.service' not in sessmon
    versions = _read('scripts', 'toshy_versions.py')
    assert "'scripts', 'tshysvc-start-notice')" in versions
    assert "'scripts', 'toshy-start-notice.py')" in versions
    for listing in (_read('toshy_common', 'service_manager.py'),
                    _read('scripts', 'bin', 'toshy-services-enable.sh'),
                    _read('scripts', 'bin', 'toshy-services-disable.sh')):
        assert UNIT_NAME not in listing
    # 'toshy-services-log' takes every Toshy unit file 'list-unit-files' shows (static ones too).
    assert re.search(r'list-unit-files \|\s*grep -i toshy',
                     _read('scripts', 'bin', 'toshy-services-log.sh'))

# End of File #
