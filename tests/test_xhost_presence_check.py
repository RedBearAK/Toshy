#!/usr/bin/env python3
"""
tests/test_xhost_presence_check.py

The X11 'xhost +local:' step of the three keymapper start scripts ('toshy-config-start',
'toshy-config-start-verbose' and the config service's 'tshysvc-config') is guarded by a test
for the presence of 'xhost' ('command -v xhost'). The old guard, 'command xhost', ran 'xhost'
with no arguments instead, and skipped the step when that bare run failed.

Each script runs for real under '/bin/bash' in the test's own folder, with a PATH given
outright that holds only recording stand-ins ('xhost', 'pkill', 'sleep', 'nohup', 'xset', the
keymapper), in an X11 and in a Wayland session, with:

  - an 'xhost' that answers: no bare run; on X11 one 'xhost +local:', on Wayland none;
  - no 'xhost' on PATH: the step is skipped, the keymapper starts, no error names 'xhost';
  - an 'xhost' that fails when run bare (as the real one does when it cannot reach the
    display): still no bare run, and on X11 'xhost +local:' is run. The old guard skipped the
    step here; running it is intended, as 'xhost +local:' then reports its own failure and
    the script goes on to the keymapper.

Nothing outside the test's folder is started or written.
"""
__version__ = '20261224'

import os
import sys
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines

START_SCRIPTS = {
    'toshy-config-start': os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-config-start.sh'),
    'toshy-config-start-verbose': os.path.join(SHIPPED_DIR, 'scripts', 'bin',
                                               'toshy-config-start-verbose.sh'),
    'tshysvc-config': os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config'),
}

# Each call of 'xhost' is one line: its arguments in brackets ('[]' for a bare run).
XHOST_ANSWERS = '''#!/bin/sh
printf '[%s]\\n' "$*" >> "{root}/xhost.calls"
exit 0
'''

XHOST_FAILS_BARE = '''#!/bin/sh
printf '[%s]\\n' "$*" >> "{root}/xhost.calls"
if [ "$#" -eq 0 ]; then
    echo 'xhost:  unable to open display ":7" (stand-in)' >&2
    exit 1
fi
exit 0
'''

KEYMAPPER = '''#!/bin/sh
printf '%s\\n' "xwaykeyz $*" >> "{root}/keymapper.calls"
exit 0
'''

DOES_NOTHING = '#!/bin/sh\nexit 0\n'

RUNTIME_ENV = '''# stand-in for the runtime helper (sourced)
export PATH="{keymapper_bin}:$PATH"
'''


def write_program(path, text, executable=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as program_file:
        program_file.write(text)
    if executable:
        os.chmod(path, 0o755)


def read_lines(path):
    try:
        with open(path, encoding='utf-8') as text_file:
            return text_file.read().splitlines()
    except FileNotFoundError:
        return []


def run_start_script(root, script_name, session_type, xhost_kind):
    """Run one start script in 'root' with the stand-ins; returns the finished process and
    the recorded 'xhost' calls."""
    root = str(root)
    home = os.path.join(root, 'home')
    tools = os.path.join(root, 'tools')
    keymapper_bin = os.path.join(root, 'keymapper-bin')
    for name in ('pkill', 'sleep', 'nohup', 'xset'):
        write_program(os.path.join(tools, name), DOES_NOTHING)
    if xhost_kind == 'answers':
        write_program(os.path.join(tools, 'xhost'), XHOST_ANSWERS.format(root=root))
    elif xhost_kind == 'fails-bare':
        write_program(os.path.join(tools, 'xhost'), XHOST_FAILS_BARE.format(root=root))
    else:
        assert xhost_kind == 'absent', xhost_kind
    write_program(os.path.join(keymapper_bin, 'xwaykeyz'), KEYMAPPER.format(root=root))
    write_program(os.path.join(home, '.local', 'bin', 'toshy-services-stop'), DOES_NOTHING)
    toshy = os.path.join(home, '.config', 'toshy')
    write_program(os.path.join(make_program_dir(toshy), 'scripts', 'toshy-runtime-env.sh'),
                  folder_lines() + RUNTIME_ENV.format(keymapper_bin=keymapper_bin), executable=False)
    write_program(os.path.join(toshy, 'toshy_config.py'), '# stand-in\n', executable=False)
    env = {'PATH': tools, 'HOME': home, 'USER': 'toshytester', 'LANG': 'C.UTF-8',
           'XDG_SESSION_TYPE': session_type, 'DISPLAY': ':7',
           'DBUS_SESSION_BUS_ADDRESS': f'unix:path={root}/no-bus'}
    if session_type == 'wayland':
        env['WAYLAND_DISPLAY'] = 'wayland-standin'
    result = subprocess.run(['/bin/bash', START_SCRIPTS[script_name]], env=env, cwd=root,
                            stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=60)
    keymapper_calls = read_lines(os.path.join(root, 'keymapper.calls'))
    assert len(keymapper_calls) == 1 and keymapper_calls[0].startswith('xwaykeyz '), \
        (keymapper_calls, result)
    assert result.returncode == 0, result
    return result, read_lines(os.path.join(root, 'xhost.calls'))


@pytest.mark.parametrize('session_type', ['x11', 'wayland'])
@pytest.mark.parametrize('script_name', sorted(START_SCRIPTS))
def test_xhost_present_is_not_run_bare(tmp_path, script_name, session_type):
    result, calls = run_start_script(tmp_path, script_name, session_type, 'answers')
    expected = ['[+local:]'] if session_type == 'x11' else []
    assert calls == expected, (calls, result)


@pytest.mark.parametrize('session_type', ['x11', 'wayland'])
@pytest.mark.parametrize('script_name', sorted(START_SCRIPTS))
def test_xhost_absent_skips_the_step(tmp_path, script_name, session_type):
    result, calls = run_start_script(tmp_path, script_name, session_type, 'absent')
    assert calls == [], calls
    assert 'xhost' not in result.stdout + result.stderr, result


@pytest.mark.parametrize('session_type', ['x11', 'wayland'])
@pytest.mark.parametrize('script_name', sorted(START_SCRIPTS))
def test_xhost_failing_bare_still_gets_the_step_on_x11(tmp_path, script_name, session_type):
    result, calls = run_start_script(tmp_path, script_name, session_type, 'fails-bare')
    expected = ['[+local:]'] if session_type == 'x11' else []
    assert calls == expected, (calls, result)
    assert 'unable to open display' not in result.stdout + result.stderr, result


def test_the_guards_are_presence_tests():
    """Each script has one 'xhost' guard and it is 'command -v xhost'."""
    for name, path in START_SCRIPTS.items():
        with open(path, encoding='utf-8') as script_file:
            lines = [line.strip() for line in script_file if 'xhost' in line
                     and line.strip().startswith('if ')]
        assert lines == ['if command -v xhost &> /dev/null; then'], (name, lines)


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))

# End of File #
