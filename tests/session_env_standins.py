#!/usr/bin/env python3
"""
tests/session_env_standins.py

Stand-ins for the tests of the session environment gate's waiter ('scripts/tshysvc-session-env')
and of its consumers. Everything lives in one temporary folder of the test's own ('GateWorld'),
removed by its exact path afterwards; no real 'systemctl' is reached.

The waiter is run with its test clock ('TOSHY_SESSION_ENV_TEST_CLOCK', which it honours only
with 'TOSHY_SESSION_ENV_TEST_ONLY' set to TEST_ONLY_WORD): a file holding the time in hundredths
of a second, which the waiter reads instead of '/proc/uptime' and moves forward instead of
pausing. The stand-in 'systemctl' reads the same clock and answers
'show-environment' from a timeline of steps: each step starts at a time (hundredths, counted
from the clock's start) and gives the environment lines, the sockets that exist in the world's
runtime folder and X socket folder, plain files and links there, and whether the call fails.
The stand-in makes the runtime folder match the step at each call, so a socket appears or
goes away at the step's time; '@RUNTIME@' in an environment line stands for that folder.
"""
__version__ = '20261223'

import os
import sys
import json
import shutil
import tempfile
import subprocess

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

WAITER_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-session-env')
# The word in 'TOSHY_SESSION_ENV_TEST_ONLY' without which the waiter ignores its test clock and
# its X socket folder variable.
TEST_ONLY_WORD = 'yes-in-a-test'

# The stand-in 'systemctl': 'show-environment' from the timeline; any other call is logged
# and answered from 'answers.json' (argument string -> [stdout, status]), else status 1.
SYSTEMCTL_STANDIN = r'''#!{python} -IS
import os, sys, json, stat, socket
world = os.environ['GATE_WORLD']
args = [word for word in sys.argv[1:] if word != '--user']
with open(os.path.join(world, 'systemctl.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(args) + '\n')
if args != ['show-environment']:
    answers = {{}}
    answers_path = os.path.join(world, 'answers.json')
    if os.path.exists(answers_path):
        with open(answers_path, encoding='utf-8') as answers_file:
            answers = json.load(answers_file)
    out, status = answers.get(' '.join(args), ['', 1])
    sys.stdout.write(out)
    sys.exit(status)
with open(os.path.join(world, 'timeline.json'), encoding='utf-8') as timeline_file:
    timeline = json.load(timeline_file)
with open(os.path.join(world, 'clock'), encoding='utf-8') as clock_file:
    now = int(clock_file.read().split()[0]) - timeline['clock_start']
step = timeline['steps'][0]
for candidate in timeline['steps']:
    if candidate['at'] <= now:
        step = candidate
folders = {{'run': os.path.join(world, 'runtime'), 'x11': os.path.join(world, 'x11')}}
managed = timeline['managed']
wanted = {{}}
for kind in ('sockets', 'plain', 'links'):
    for entry in step.get(kind, []):
        wanted[entry if kind != 'links' else entry[0]] = (kind, entry)
for name in managed:
    folder_key, _, base = name.partition(':')
    path = os.path.join(folders[folder_key], base)
    want = wanted.get(name)
    exists = os.path.lexists(path)
    kind, entry = want if want is not None else (None, None)
    if exists:
        mode = os.lstat(path).st_mode
        right_kind = ((kind == 'sockets' and stat.S_ISSOCK(mode))
                      or (kind == 'plain' and stat.S_ISREG(mode))
                      or (kind == 'links' and stat.S_ISLNK(mode)))
        if right_kind:
            continue
        os.remove(path)
    if want is None:
        continue
    if kind == 'sockets':
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        sock.close()
    elif kind == 'plain':
        with open(path, 'w') as plain_file:
            plain_file.write('not a socket')
    else:
        os.symlink(entry[1], path)
if step.get('fail'):
    sys.stderr.write('Failed to connect to bus: No medium found\n')
    sys.exit(1)
sys.stdout.write(''.join(line.replace('@RUNTIME@', folders['run']) + '\n'
                         for line in step['env']))
'''


class GateWorld:
    """A folder with 'bin/systemctl' (the stand-in), 'runtime/' (XDG_RUNTIME_DIR), 'x11/' (the
    X socket folder), 'home/', the clock file and the timeline. Use in a 'with' block."""

    def __init__(self, steps, clock_start=731177):
        self.steps = steps
        self.clock_start = clock_start

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy_test_session_env_')
        for name in ('bin', 'runtime', 'x11', 'home'):
            os.makedirs(os.path.join(self.root, name))
        os.chmod(os.path.join(self.root, 'runtime'), 0o700)
        standin_path = os.path.join(self.root, 'bin', 'systemctl')
        with open(standin_path, 'w', encoding='utf-8') as standin_file:
            standin_file.write(SYSTEMCTL_STANDIN.format(python=sys.executable))
        os.chmod(standin_path, 0o755)
        managed = set()
        for step in self.steps:
            for kind in ('sockets', 'plain'):
                managed.update(step.get(kind, []))
            managed.update(entry[0] for entry in step.get('links', []))
        with open(os.path.join(self.root, 'timeline.json'), 'w', encoding='utf-8') as tl_file:
            json.dump({'clock_start': self.clock_start, 'steps': self.steps,
                       'managed': sorted(managed)}, tl_file)
        self.set_clock(self.clock_start)
        return self

    def __exit__(self, *exc_info):
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def set_clock(self, value):
        with open(self.path('clock'), 'w', encoding='utf-8') as clock_file:
            clock_file.write(f'{value}\n')

    def set_answers(self, answers):
        with open(self.path('answers.json'), 'w', encoding='utf-8') as answers_file:
            json.dump(answers, answers_file)

    def env(self, extra=None, clock=True):
        environ = {
            'PATH': f"{self.path('bin')}:/usr/bin:/bin",
            'HOME': self.path('home'),
            'XDG_RUNTIME_DIR': self.path('runtime'),
            'TOSHY_SESSION_ENV_X11_DIR': self.path('x11'),
            'TOSHY_SESSION_ENV_TEST_ONLY': TEST_ONLY_WORD,
            'GATE_WORLD': self.root,
            'LANG': 'C.UTF-8',
        }
        if clock:
            environ['TOSHY_SESSION_ENV_TEST_CLOCK'] = self.path('clock')
        environ.update(extra or {})
        return environ

    def run_waiter(self, args=(), timeout=120):
        """Run the waiter; returns (status, stdout lines, stderr)."""
        proc = subprocess.run(['bash', WAITER_PATH, *args], env=self.env(),
                              capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
        return proc.returncode, proc.stdout.splitlines(), proc.stderr

    def calls(self):
        log_path = self.path('systemctl.log')
        if not os.path.exists(log_path):
            return []
        with open(log_path, encoding='utf-8') as log_file:
            return [json.loads(line) for line in log_file if line.strip()]


def stat_owner_standin(world, owners):
    """A 'stat' first on the world's PATH: for 'stat -c %u -- <path>' of a path named in
    'owners' ('x11:X5' or 'run:<name>' -> uid) it prints that owner; anything else goes to the
    real 'stat'. The waiter asks 'stat' for the owner of an X socket."""
    table = {}
    for name, owner in owners.items():
        folder_key, _, base = name.partition(':')
        folder = world.path('runtime' if folder_key == 'run' else 'x11')
        table[os.path.join(folder, base)] = owner
    with open(world.path('stat-owners.json'), 'w', encoding='utf-8') as table_file:
        json.dump(table, table_file)
    real_stat = shutil.which('stat', path='/usr/bin:/bin') or '/usr/bin/stat'
    standin_path = world.path('bin', 'stat')
    with open(standin_path, 'w', encoding='utf-8') as standin_file:
        standin_file.write(
            f'#!{sys.executable} -IS\n'
            'import os, sys, json\n'
            f'table = json.load(open({world.path("stat-owners.json")!r}))\n'
            'args = sys.argv[1:]\n'
            "if args[:3] == ['-c', '%u', '--'] and len(args) == 4 and args[3] in table:\n"
            '    print(table[args[3]]); sys.exit(0)\n'
            f"os.execv({real_stat!r}, ['stat'] + args)\n")
    os.chmod(standin_path, 0o755)


def step(at_secs, env, sockets=(), plain=(), links=(), fail=False):
    """A timeline step at 'at_secs' seconds. Socket and file names are 'run:<name>' (the
    runtime folder) or 'x11:<name>' (the X socket folder); links are (name, target)."""
    return {'at': int(round(at_secs * 100)), 'env': list(env), 'sockets': list(sockets),
            'plain': list(plain), 'links': [list(link) for link in links], 'fail': fail}

# End of file #
