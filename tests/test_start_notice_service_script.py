#!/usr/bin/env python3
"""
tests/test_start_notice_service_script.py

The start notice's place in 'scripts/tshysvc-config', the start script of every systemd
install: its block starts 'toshy-start-notice.service' and pokes it, in the background. The
real script is run against stand-ins, as it is and with its start notice block cut out (the
script as it was before the notice). The keymapper (a stand-in that records its arguments,
environment and start time) must start with the same arguments and environment, and no later,
in each case:

  - 'systemctl' answering: 'start' first, then the poke ('kill --kill-who=main
    --signal=SIGUSR1') of the unit, nothing else;
  - 'start' failing: no poke, and a line that says why;
  - 'systemctl' hanging: the start is not held up, and the block ends by itself at its time
    limit, with a line naming the status.

A start that ends before the keymapper's exec is poked too, so the notice service follows it
and says that it did not start: the runtime check's exit 79, an empty session type and a
missing keymapper each end the script with their status after the start and the poke.
"""
__version__ = '20261222'

import os
import sys
import json
import time
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines

SERVICE_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
BLOCK_START = "# The start notice ('toshy-start-notice.service')"
BLOCK_END = '( start_notice_poke </dev/null & )\n\n'
UNIT_NAME = 'toshy-start-notice.service'

KEYMAPPER_STANDIN = r'''#!{python}
import os, sys, json, time
log_dir = os.environ['STANDIN_LOG']
with open(os.path.join(log_dir, 'keymapper.json'), 'w', encoding='utf-8') as log_file:
    json.dump({{'time': time.time(), 'args': sys.argv[1:], 'env': dict(os.environ),
               'pid': os.getpid()}}, log_file)
'''

# 'systemctl': logs its arguments; the mode file says 'ok', 'fail-start' or 'hang'.
SYSTEMCTL_STANDIN = r'''#!{python}
import os, sys, json, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, 'systemctl.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(sys.argv[1:]) + '\n')
mode = open(os.path.join(here, 'mode'), encoding='utf-8').read().strip()
if mode == 'hang':
    time.sleep(60)
if mode == 'fail-start' and 'start' in sys.argv:
    print('Failed to start toshy-start-notice.service: Unit toshy-start-notice.service not '
          'found.', file=sys.stderr)
    sys.exit(5)
'''


def _write(path, text, executable=False):
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)


def _without_block(script_text):
    start = script_text.index(BLOCK_START)
    end = script_text.index(BLOCK_END, start) + len(BLOCK_END)
    return script_text[:start] + script_text[end:]


def _run_script(root, script_path, mode, runtime_status=0, session_type='wayland',
                keymapper=True):
    home = os.path.join(root, 'home')
    local_bin = os.path.join(home, '.local', 'bin')
    scripts_dir = os.path.join(make_program_dir(os.path.join(home, '.config', 'toshy')), 'scripts')
    tools = os.path.join(root, 'tools')
    runtime = os.path.join(root, 'runtime')
    log_dir = os.path.join(root, 'log')
    for folder in (local_bin, tools, runtime, log_dir):
        os.makedirs(folder, exist_ok=True)
    if keymapper:
        _write(os.path.join(local_bin, 'xwaykeyz'),
               KEYMAPPER_STANDIN.format(python=sys.executable), executable=True)
    for tool_name in ('pkill', 'xhost'):
        _write(os.path.join(local_bin, tool_name), '#!/bin/sh\nexit 1\n', executable=True)
    _write(os.path.join(tools, 'systemctl'), SYSTEMCTL_STANDIN.format(python=sys.executable),
           executable=True)
    _write(os.path.join(tools, 'mode'), mode)
    runtime_helper = folder_lines() + f'export TOSHY_PYTHON="{sys.executable}"\n'
    if runtime_status:
        runtime_helper = f'echo "Toshy runtime error: stand-in"\nreturn {runtime_status}\n'
    _write(os.path.join(scripts_dir, 'toshy-runtime-env.sh'), runtime_helper)
    _write(os.path.join(runtime, 'toshy-service-config.start'), '')
    env = {'HOME': home, 'PATH': f'{tools}:/usr/bin:/bin', 'XDG_RUNTIME_DIR': runtime,
           'XDG_SESSION_TYPE': session_type, 'STANDIN_LOG': log_dir, 'LANG': 'C.UTF-8'}
    began = time.time()
    proc = subprocess.Popen(['bash', script_path], env=env, cwd=root, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # The pipe stays open until the background block has ended too.
    output, _ = proc.communicate(timeout=60)
    ended = time.time()
    try:
        with open(os.path.join(log_dir, 'keymapper.json'), encoding='utf-8') as log_file:
            keymapper = json.load(log_file)
    except FileNotFoundError:
        keymapper = {'time': ended, 'args': [], 'env': {}, 'pid': 0}
    try:
        with open(os.path.join(tools, 'systemctl.log'), encoding='utf-8') as log_file:
            calls = [json.loads(line) for line in log_file]
    except FileNotFoundError:
        calls = []
    # Each run has its own scratch root; it is written '<root>' for the comparison.
    args = [arg.replace(root, '<root>') for arg in keymapper['args']]
    env = {name: value.replace(root, '<root>') for name, value in keymapper['env'].items()}
    return dict(output=output.decode('utf-8', 'replace'), start=keymapper['time'] - began,
                args=args, env=env, ended=ended - began, calls=calls,
                same_process=keymapper['pid'] == proc.pid, status=proc.returncode)


def _compare(tmp_path, mode, runs):
    """Run both scripts 'runs' times each, one after the other; returns (before, after)."""
    with open(SERVICE_SCRIPT, encoding='utf-8') as script_file:
        script_text = script_file.read()
    before_text = _without_block(script_text)
    assert 'toshy-start-notice' not in before_text and 'start_notice' not in before_text
    results = {'before': [], 'after': []}
    for number in range(runs):
        for kind in ('before', 'after'):
            root = str(tmp_path / f'{kind}-{mode}-{number}')
            os.makedirs(root)
            script_path = SERVICE_SCRIPT
            if kind == 'before':
                script_path = os.path.join(root, 'tshysvc-config-before')
                _write(script_path, before_text)
            results[kind].append(_run_script(root, script_path, mode))
    return results['before'], results['after']


def _check_same_start(before, after):
    for result in before + after:
        assert result['same_process'] and result['status'] == 0, result['output']
    assert all(result['args'] == before[0]['args'] for result in after)
    assert before[0]['args'] == ['-w', '-c', '<root>/home/.config/toshy/toshy_config.py']
    for result_before, result_after in zip(before, after):
        assert result_before['env'] == result_after['env']
    # Started no later: the slowest start with the block against the slowest without.
    slowest_before = max(result['start'] for result in before)
    slowest_after = max(result['start'] for result in after)
    assert slowest_after < slowest_before + 0.5, (slowest_before, slowest_after)


def test_a_start_that_ends_before_the_keymapper_is_poked(tmp_path):
    """The runtime check failing (79), an empty session type and a missing keymapper end the
    script before the keymapper's exec, with their own status, after the start notice unit
    was started and poked."""
    cases = (('runtime', dict(runtime_status=1), 79, 'Toshy runtime error'),
             ('no-session-type', dict(session_type=''), 1, 'XDG_SESSION_TYPE not set'),
             ('no-keymapper', dict(keymapper=False), 1, 'cannot be loaded until'))
    for label, options, status, said in cases:
        root = str(tmp_path / label)
        os.makedirs(root)
        result = _run_script(root, SERVICE_SCRIPT, 'ok', **options)
        assert result['status'] == status and said in result['output'], (label, result)
        assert result['args'] == [], (label, result)
        assert result['calls'] == [
            ['--user', 'start', UNIT_NAME],
            ['--user', 'kill', '--kill-who=main', '--signal=SIGUSR1', UNIT_NAME]], (label, result)


def test_start_then_poke(tmp_path):
    before, after = _compare(tmp_path, 'ok', runs=3)
    _check_same_start(before, after)
    for result in after:
        assert result['calls'] == [
            ['--user', 'start', UNIT_NAME],
            ['--user', 'kill', '--kill-who=main', '--signal=SIGUSR1', UNIT_NAME]], result
        assert 'Toshy start notice' not in result['output'], result['output']
    assert all(result['calls'] == [] for result in before)


def test_start_failing_means_no_poke(tmp_path):
    before, after = _compare(tmp_path, 'fail-start', runs=1)
    _check_same_start(before, after)
    assert after[0]['calls'] == [['--user', 'start', UNIT_NAME]]
    assert (f"Toshy start notice: '{UNIT_NAME}' could not be started (status 5, 124 when "
            f"it took over 20 s: 'Failed to start") in after[0]['output'], after[0]['output']


def test_hanging_systemctl_does_not_delay_the_start(tmp_path):
    before, after = _compare(tmp_path, 'hang', runs=1)
    _check_same_start(before, after)
    result = after[0]
    assert result['calls'] == [['--user', 'start', UNIT_NAME]]
    # The block gave up on the hanging 'start' at its own limit (20 s, then 2 s).
    assert 19 < result['ended'] < 30, result['ended']
    assert 'could not be started (status 124' in result['output'], result['output']

# End of File #
