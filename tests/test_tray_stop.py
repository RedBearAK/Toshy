#!/usr/bin/env python3
"""
tests/test_tray_stop.py

Stopping the tray icon app. The uninstall stops this user's own, in each form in which a version of
Toshy has started it, and no other program that has the file's name on its command line. "Remove
Icon from Tray" ends the program itself, without a command that looks for processes.

The pattern is taken from a whole uninstall in a scratch home with a recording 'pkill', and given to
the real 'pgrep' (it only reads) with stand-in processes that run in that home.
"""
__version__ = '20261226'

import os
import ast
import sys
import time
import types
import shutil
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
from tests.test_config_stop_start_shell import Processes, write_program     # noqa: E402
from tests.test_uninstall_again import ScratchSystem, run_uninstall     # noqa: E402

WAITER = 'sleep 30\nexit 0\n'


def _launch(procs, args, cwd):
    """Start a shell that waits, with 'args' as its command line: args[1] is the script it runs"""
    proc = subprocess.Popen(args, executable='/bin/sh', cwd=cwd, env=procs.env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    procs.started.append(proc)
    return proc.pid


def _command_line(pid):
    with open(f'/proc/{pid}/cmdline', encoding='utf-8') as cmdline_file:
        return cmdline_file.read().rstrip('\0').replace('\0', ' ')


def test_the_uninstall_stops_each_form_of_the_tray_and_no_bystander():
    pgrep, tail, grep = (shutil.which(name) for name in ('pgrep', 'tail', 'grep'))
    assert pgrep and tail and grep, (pgrep, tail, grep)
    system = ScratchSystem()
    procs = Processes({'PATH': '/usr/bin:/bin', 'HOME': system.home, 'LANG': 'C.UTF-8'})
    try:
        system.install()
        _output, errors, exit_code, crash = run_uninstall(system)
        assert (errors, exit_code, crash) == ([], 0, None)
        calls = [call for call in system.calls() if 'toshy_tray' in call]
        start = f'pkill -u {os.getuid()} -f '
        assert len(calls) == 1 and calls[0].startswith(start), calls
        pattern = calls[0][len(start):]

        now = f'{system.toshy}/app/toshy_tray.py'
        before = f'{system.toshy}/toshy_tray.py'                # before the 'app' folder
        another = f'{system.root}/another/.config/toshy/app/toshy_tray.py'
        tool = f'{system.root}/tools/kate'
        for path in (now, before, another, now + '.orig', tool):
            write_program(path, WAITER)
        venv = f'{system.toshy}/.venv/bin/python'
        wanted = [
            [venv, now],
            [f'{system.home}/.local/state/toshy/runtime/bin/python', now],      # a runtime link
            ['/nix/store/0c4x-toshy-runtime/bin/python', now],
            [venv, before],
            ['/nix/store/9k2v-python3-3.13-env/bin/python', before],
            ['python3', before],                # also the file run by its '#!/usr/bin/env python3'
            ['/usr/bin/python3', before],
            ['/run/current-system/sw/bin/python3', before],     # '$(which python3)' on NixOS
        ]
        bystanders = [
            ['kate', tool, now],
            ['/usr/bin/python3', tool, before],                 # an editor written in Python
            [venv, now + '.orig'],
            [venv, now, '--other'],
            [venv, another],
        ]
        wanted_pids = {_launch(procs, args, system.root) for args in wanted}
        other_pids = {_launch(procs, args, system.root) for args in bystanders}
        other_pids.add(procs.launch([tail, '-f', now], system.root))
        # 'grep' reads a pipe that stays open
        reader = subprocess.Popen([grep, 'toshy_tray.py', '-', now], stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, start_new_session=True)
        procs.started.append(reader)
        other_pids.add(reader.pid)
        time.sleep(0.7)
        ended = [proc.args for proc in procs.started if proc.poll() is not None]
        assert ended == [], ended
        result = subprocess.run([pgrep, '-u', str(os.getuid()), '-f', pattern],
                                capture_output=True, text=True, timeout=10)
        found = {int(word) for word in result.stdout.split()} & (wanted_pids | other_pids)
        assert found == wanted_pids, ([_command_line(pid) for pid in found ^ wanted_pids], result.stderr)
    finally:
        procs.close()
        system.close()


def test_remove_icon_ends_the_program_itself():
    """The function has only the lockfile and the main loop to work with here: a command, or anything
    else it would use, is a NameError"""
    with open(os.path.join(SHIPPED_DIR, 'toshy_tray.py'), encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read())
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    done = []
    scope = {'process_mgr': types.SimpleNamespace(remove_lockfile=lambda: done.append('lockfile')),
             'loop': types.SimpleNamespace(quit=lambda: done.append('loop'))}
    exec(compile(ast.Module([functions['fn_remove_tray_icon']], []), 'toshy_tray.py', 'exec'), scope)
    scope['fn_remove_tray_icon'](None)
    assert done == ['lockfile', 'loop'], done
    # Nothing in main() keeps the program going after its main loop
    assert ast.unparse(functions['main'].body[-1]) == 'loop.run()'

# End of file #
