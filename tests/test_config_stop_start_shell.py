#!/usr/bin/env python3
"""
tests/test_config_stop_start_shell.py

'toshy-config-stop' ('scripts/bin/toshy-config-stop.sh') stops a 'toshy-config-start' shell
that is still in its pause before it becomes the keymapper. Its pattern is checked with the
real 'pgrep -u <uid> -f' (it only reads) against stand-in processes started in the test's own
folder: the shapes in which the start shell really runs are found, bystanders that only name
the file are not. The stop script itself runs with a recording 'pkill' first on PATH, so the
order and the arguments of its stops are pinned. Nothing outside the scratch folder is
started, stopped or written; the stand-ins are killed by their own process groups.
"""
__version__ = '20261226'

import os
import re
import sys
import json
import time
import shutil
import signal
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, program_dir     # noqa: E402

STOP_SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-config-stop.sh')

# A 'pkill' line of the stop script whose pattern names 'toshy-config-start' (the splash
# runner's line, 'toshy-config-start-notice', is another stop).
START_SHELL_LINE = re.compile(r'''^pkill -u "\$UID" -f (['"])([^'"]*toshy-config-start'''
                              r'''(?!-notice)[^'"]*)\1$''', re.MULTILINE)

# A start shell stand-in: a bash script that waits, as the real one does before its 'exec'.
SHELL_WAITER = '#!/usr/bin/env bash\nsleep 30\nexit 0\n'
SHELL_WAITER_BIN_BASH = '#!/bin/bash\nsleep 30\nexit 0\n'

# A program that has a file open (an editor): it waits with the path among its arguments.
EDITOR_STANDIN = '#!{python}\nimport time\ntime.sleep(30)\n'

# Records each call's arguments as one JSON line.
RECORDER = '''#!{python}
import os, sys, json
with open({log!r}, 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + '\\n')
'''


def write_program(path, text, executable=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)


def start_shell_pattern():
    """The pattern of the stop script's line for the start shell."""
    with open(STOP_SCRIPT_PATH, encoding='utf-8') as script_file:
        found = START_SHELL_LINE.findall(script_file.read())
    assert len(found) == 1, found
    return found[0][1]


def parent_of(pid):
    with open(f'/proc/{pid}/stat', encoding='utf-8') as stat_file:
        return int(stat_file.read().rpartition(')')[2].split()[1])


class Processes:
    """Stand-in processes, each in a session of its own, killed by group at the end."""

    def __init__(self, env):
        self.env = env
        self.started = []

    def launch(self, args, cwd):
        proc = subprocess.Popen(args, cwd=cwd, env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        self.started.append(proc)
        return proc.pid

    def close(self):
        for proc in self.started:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)


def test_the_pattern_finds_the_start_shell_and_no_bystander(tmp_path):
    """Found: the command run by its link (as by name from a terminal, through 'nohup', and as the child of an interactive shell that found it on
    PATH), the script by absolute path (also with '/bin/bash' named), by './', by a relative
    folder and bare, and with either option. Not found: an editor with the script open, a reader ('tail -f') of it, an
    'sh -c' and a 'bash -c' string that name it (the second as an ssh session runs a remote
    command), copies with a suffix, the name inside longer words, the stop script, and a bash
    script that has the command's path as an argument."""
    pgrep = shutil.which('pgrep')
    assert pgrep, 'pgrep is needed for this test'
    nohup = shutil.which('nohup')
    tail = shutil.which('tail')
    assert nohup and tail, (nohup, tail)
    pattern = start_shell_pattern()
    root = str(tmp_path)
    home = os.path.join(root, 'home')
    local_bin = os.path.join(home, '.local', 'bin')
    toshy_bin = os.path.join(program_dir(os.path.join(home, '.config', 'toshy')), 'scripts', 'bin')
    start_script = os.path.join(toshy_bin, 'toshy-config-start.sh')
    start_link = os.path.join(local_bin, 'toshy-config-start')
    write_program(start_script, SHELL_WAITER)
    os.makedirs(local_bin)
    os.symlink(start_script, start_link)
    decoy_scripts = {}
    for name in ('toshy-config-start.sh.orig', 'toshy-config-start-verbose.sh',
                 'mytoshy-config-start', 'toshy-config-starter', 'wrapper.sh'):
        decoy_scripts[name] = os.path.join(root, 'decoys', name)
        write_program(decoy_scripts[name], SHELL_WAITER)
    stop_link = os.path.join(local_bin, 'toshy-config-stop')
    write_program(stop_link, SHELL_WAITER)
    editor = os.path.join(root, 'tools', 'kwrite')
    write_program(editor, EDITOR_STANDIN.format(python=sys.executable))
    env = {'PATH': f'{local_bin}:/usr/bin:/bin', 'HOME': home, 'LANG': 'C.UTF-8'}
    procs = Processes(env)
    try:
        wanted = {
            procs.launch([start_link], root),
            procs.launch([nohup, start_link], root),
            procs.launch(['bash', start_script], root),
            procs.launch(['/bin/bash', start_script], home),
            procs.launch(['bash', './toshy-config-start.sh'], toshy_bin),
            procs.launch(['bash', 'bin/toshy-config-start.sh'], os.path.dirname(toshy_bin)),
            procs.launch(['bash', 'toshy-config-start.sh'], toshy_bin),
            procs.launch([start_link, '--background'], root),
            procs.launch(['/bin/bash', start_script, '--foreground'], root),
        }
        typed_in = procs.launch(['bash', '-c', 'toshy-config-start; exit 0'], home)
        decoys = {
            procs.launch([editor, start_script], root),
            procs.launch([tail, '-f', start_script], root),
            procs.launch(['/bin/sh', '-c', f'sleep 30; : {start_link}'], root),
            procs.launch(['bash', '-c', f'sleep 30; {stop_link}; : toshy-config-start'], root),
            procs.launch(['bash', '-c', f'sleep 30; : bash {start_script}'], root),
            procs.launch(['bash', decoy_scripts['toshy-config-start.sh.orig']], root),
            procs.launch(['bash', decoy_scripts['toshy-config-start-verbose.sh']], root),
            procs.launch(['bash', decoy_scripts['mytoshy-config-start']], root),
            procs.launch(['bash', decoy_scripts['toshy-config-starter']], root),
            procs.launch(['bash', start_script, '--help'], root),
            procs.launch(['bash', stop_link], root),
            procs.launch(['bash', decoy_scripts['wrapper.sh'], start_link], root),
            typed_in,
        }
        time.sleep(0.7)
        result = subprocess.run([pgrep, '-u', str(os.getuid()), '-f', pattern],
                                capture_output=True, text=True, timeout=10)
        listed = {int(word) for word in result.stdout.split()}
        typed_children = {pid for pid in listed if parent_of(pid) == typed_in}
        assert len(typed_children) == 1, (typed_children, result)
        wanted |= typed_children
        found = listed & (wanted | decoys)
        assert found == wanted, (sorted(found - wanted), sorted(wanted - found), pattern)
    finally:
        procs.close()


def test_the_pattern_finds_a_start_shell_by_a_bin_bash_shebang(tmp_path):
    """A start script whose shebang names '/bin/bash' (an older copy, or one edited by hand),
    run by its path: its command line starts with '/bin/bash'."""
    pgrep = shutil.which('pgrep')
    assert pgrep, 'pgrep is needed for this test'
    script = os.path.join(str(tmp_path), 'scripts', 'bin', 'toshy-config-start.sh')
    write_program(script, SHELL_WAITER_BIN_BASH)
    procs = Processes({'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'LANG': 'C.UTF-8'})
    try:
        wanted = procs.launch([script], str(tmp_path))
        time.sleep(0.5)
        result = subprocess.run([pgrep, '-u', str(os.getuid()), '-f', start_shell_pattern()],
                                capture_output=True, text=True, timeout=10)
        assert wanted in {int(word) for word in result.stdout.split()}, result
    finally:
        procs.close()


def test_the_stop_script_stops_in_order_with_these_arguments(tmp_path):
    """The splash runner first, then the session monitor, then the start shell (by this user's
    processes and the pattern above), then the keymappers as before."""
    root = str(tmp_path)
    recorder_bin = os.path.join(root, 'recorder-bin')
    log_path = os.path.join(root, 'calls.log')
    write_program(os.path.join(recorder_bin, 'pkill'),
                  RECORDER.format(python=sys.executable, log=log_path))
    home = os.path.join(root, 'home')
    os.makedirs(home)
    env = {'PATH': f'{recorder_bin}:/usr/bin:/bin', 'HOME': home, 'USER': 'toshytester',
           'LANG': 'C.UTF-8'}
    result = subprocess.run(['/bin/bash', STOP_SCRIPT_PATH], env=env, cwd=root,
                            stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=30)
    assert result.returncode == 0, result
    with open(log_path, encoding='utf-8') as log_file:
        calls = [json.loads(line) for line in log_file]
    uid = str(os.getuid())
    assert calls[0][:4] == ['pkill', '-u', uid, '-f'], calls
    assert calls[0][4].endswith(r'scripts/toshy-config-start-notice\.py --pid=[0-9]+$'), calls
    assert calls[1][:4] == ['pkill', '-u', uid, '-f'], calls
    assert r'scripts/toshy-session-monitor-no-systemd\.py --pid=[0-9]+' in calls[1][4], calls
    assert calls[2:] == [
        ['pkill', '-u', uid, '-f', start_shell_pattern()],
        ['pkill', '-f', '/bin/keyszer'],
        ['pkill', '-f', '/bin/xwaykeyz'],
    ], calls

# End of file #
