#!/usr/bin/env python3
"""
tests/test_apps_from_terminal.py

'toshy-tray' and 'toshy-gui' typed in a terminal start the app apart from that terminal. The
launchers run for real, typed into an interactive bash on a pseudo terminal, in a scratch home
with a stand-in for the Python interpreter that notes how it was started.

  - The app runs on after the terminal is gone, in a session of its own, with nothing open on the
    terminal and without ignoring SIGHUP; also without a 'setsid' command.
  - '--foreground', at any place among the arguments, keeps it in the terminal, where Ctrl+C
    reaches it. Neither option gets to the app, whose command line stays the one that
    'process_manager.py' and the installer know.
  - An app that ends early shows its messages and gives its exit status.
  - Without a terminal or a display, or with only a text console, the launcher becomes the app.
"""
__version__ = '20261227'

import os
import pty
import sys
import json
import time
import select
import shutil
import signal
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines               # noqa: E402

SCRIPTS = os.path.join(SHIPPED_DIR, 'scripts')
RUNNING = 'It has started, and keeps running when this terminal is closed.'

# Notes its process and arguments, says something, then by its plan ends or runs on for a while
PYTHON_STANDIN = r'''#!{python} -I
import os, sys, json, time, signal
root = {root!r}
signal.signal(signal.SIGINT, lambda *_: (os.write(1, b'closed by Ctrl+C\n'), os._exit(0)))
with open(root + '/plan.json') as plan_file:
    plan = json.load(plan_file)
with open(root + '/started.new', 'w') as note:
    json.dump({{'pid': os.getpid(), 'args': sys.argv[1:], 'cwd': os.getcwd(),
               'token': os.environ.get('XDG_ACTIVATION_TOKEN')}}, note)
os.replace(root + '/started.new', root + '/started.json')
print('a message', flush=True)
if 'exit_after' in plan:
    time.sleep(plan['exit_after'])
    print('cannot open the display (stand-in)', file=sys.stderr)
    sys.exit(plan['status'])
time.sleep(60)
'''


def read_text(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as text_file:
            return text_file.read()
    except OSError:
        return ''


def alive(pid):
    state = read_text(f'/proc/{pid}/stat').rpartition(')')[2].split()[:1]
    return bool(state) and state[0] not in ('Z', 'X')


def wait_until(check, what, limit=20):
    deadline = time.monotonic() + limit
    while not check():
        assert time.monotonic() < deadline, f'no {what} in {limit} s'
        time.sleep(0.05)


class Scene:
    """A scratch home with the two commands, and a bash on a pseudo terminal"""

    def __init__(self, root, plan):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.local_bin = os.path.join(self.home, '.local', 'bin')
        self.program = make_program_dir(os.path.join(self.home, '.config', 'toshy'))
        self.logs = os.path.join(self.home, '.local', 'state', 'toshy')
        os.makedirs(self.local_bin)
        self.python = os.path.join(self.root, 'runtime', 'bin', 'python')
        os.makedirs(os.path.dirname(self.python))
        self.write('plan.json', json.dumps(plan))
        self.write(self.python, PYTHON_STANDIN.format(python=sys.executable, root=self.root))
        os.chmod(self.python, 0o755)
        real_functions = read_text(os.path.join(SCRIPTS, 'toshy-runtime-env.sh'))
        functions = [name + real_functions.partition('\n' + name)[2].partition('\n}\n')[0] + '\n}\n'
                     for name in ('toshy_prepend_pythonpath() {', 'toshy_leave_start_folder() {')]
        self.write(os.path.join(self.program, 'scripts', 'toshy-runtime-env.sh'),
                   folder_lines() + ''.join(functions) + f'export TOSHY_PYTHON="{self.python}"\n')
        for name in ('toshy-tray', 'toshy-gui'):
            os.symlink(os.path.join(SCRIPTS, 'bin', f'{name}.sh'), os.path.join(self.local_bin, name))
        self.env = {'PATH': f'{self.local_bin}:/usr/bin:/bin', 'HOME': self.home, 'TERM': 'dumb',
                    'USER': 'toshytester', 'LANG': 'C.UTF-8', 'PS1': 'prompt> ', 'TMPDIR': self.root,
                    'WAYLAND_DISPLAY': 'wayland-standin', 'XDG_ACTIVATION_TOKEN': 'token-standin'}
        self.pids = []
        self.shown = ''
        self.shell, self.master = pty.fork()
        if self.shell == 0:
            os.chdir(self.root)
            os.execve('/bin/bash', ['bash', '--norc', '--noprofile', '-i'], self.env)
        self.tty = os.ptsname(self.master)

    def write(self, name, text):
        with open(os.path.join(self.root, name), 'w', encoding='utf-8') as new_file:
            new_file.write(text)

    def started(self):
        """What the app noted, once it is there"""
        path = os.path.join(self.root, 'started.json')
        wait_until(lambda: os.path.exists(path), 'start of the app')
        note = json.loads(read_text(path))
        self.pids.append(note['pid'])
        return note

    def type(self, text):
        os.write(self.master, text.encode())

    def wait_for(self, text, limit=20):
        deadline = time.monotonic() + limit
        while text not in self.shown.replace('\r', ''):
            assert time.monotonic() < deadline, f'no {text!r} in {limit} s: {self.shown}'
            if select.select([self.master], [], [], 0.1)[0]:
                self.shown += os.read(self.master, 65536).decode('utf-8', 'replace')

    def run(self, command):
        """Type it, wait for its end, and return (exit status, what the terminal showed)"""
        self.type(f'{command}; echo "status=$?="\n')
        self.wait_for('\nstatus=')
        self.wait_for('=\n')
        shown, self.shown = self.shown.replace('\r', ''), ''
        return int(shown.rpartition('\nstatus=')[2].split('=')[0]), shown

    def close_terminal(self):
        if self.master is not None:
            os.close(self.master)
            self.master = None

    def finish(self):
        self.close_terminal()
        for pid in [self.shell] + self.pids:
            if pid == self.shell or alive(pid):
                os.kill(pid, signal.SIGKILL)
        os.waitpid(self.shell, 0)


@pytest.fixture
def make_scene(tmp_path):
    scenes = []

    def make(**plan):
        root = tmp_path / f'scene-{len(scenes)}'
        root.mkdir()
        scenes.append(Scene(root, plan))
        return scenes[-1]
    yield make
    for scene in scenes:
        scene.finish()


def app_arguments(scene, command):
    """The arguments the interpreter should get for 'command': the forms 'process_manager.py' and
    the installer look for, with neither of the launcher's own options"""
    name, *options = command.replace('>/dev/null', '').split()
    options = [option for option in options if option not in ('--foreground', '--background')]
    if name == 'toshy-tray':
        return [os.path.join(scene.program, 'toshy_tray.py')] + options
    return ['-m', 'toshy_gui'] + options


@pytest.mark.parametrize('command', [
    'toshy-tray', 'toshy-gui', 'toshy-gui --verbose --background --tk', 'toshy-tray >/dev/null'])
def test_the_app_runs_on_when_the_terminal_is_closed(make_scene, command):
    scene = make_scene()
    status, shown = scene.run(command)
    assert status == 0 and (RUNNING in shown) == ('/dev/null' not in command), shown
    note = scene.started()
    pid = note['pid']
    assert note['args'] == app_arguments(scene, command)
    assert note['cwd'] == ('/' if 'toshy-gui' in command else scene.root)
    assert note['token'] == 'token-standin'
    log = os.path.join(scene.logs, 'tray.log' if 'tray' in command else 'gui.log')
    assert [os.readlink(f'/proc/{pid}/fd/{fd}') for fd in (0, 1, 2)] == ['/dev/null', log, log]
    assert 'a message' in read_text(log) and os.stat(log).st_mode & 0o777 == 0o600
    assert os.getsid(pid) == pid
    ignored = read_text(f'/proc/{pid}/status').partition('SigIgn:')[2].split()[0]
    assert not int(ignored, 16) & 1 << (signal.SIGHUP - 1), ignored
    scene.close_terminal()
    time.sleep(1)
    assert alive(pid)


def test_the_app_runs_on_without_a_setsid_command(make_scene):
    scene = make_scene()
    tools = os.path.join(scene.root, 'tools')
    os.makedirs(tools)
    for name in ('bash', 'env', 'mkdir', 'mktemp', 'readlink', 'rm', 'sleep', 'tail'):
        os.symlink(shutil.which(name), os.path.join(tools, name))
    scene.type(f'PATH="{scene.local_bin}:{tools}"\n')
    status, shown = scene.run('command -v setsid; toshy-tray')
    assert status == 0 and RUNNING in shown and '/setsid' not in shown, shown
    pid = scene.started()['pid']
    assert os.getsid(pid) == scene.shell
    # A second start, with the terminal closed while it is watched: only then SIGHUP gets to the app
    os.remove(os.path.join(scene.root, 'started.json'))
    scene.type('toshy-gui\n')
    second_pid = scene.started()['pid']
    scene.close_terminal()
    time.sleep(1)
    assert alive(pid) and alive(second_pid)


@pytest.mark.parametrize('command', [
    'toshy-tray --foreground', 'toshy-gui --foreground', 'toshy-gui --tk --foreground --verbose'])
def test_the_foreground_option_keeps_it_in_the_terminal(make_scene, command):
    scene = make_scene()
    scene.type(f'{command}; echo "status=$?="\n')
    scene.wait_for('a message')
    note = scene.started()
    assert note['args'] == app_arguments(scene, command)
    assert os.readlink(f"/proc/{note['pid']}/fd/1") == scene.tty
    assert not os.path.exists(scene.logs)
    scene.type('\x03')
    scene.wait_for('closed by Ctrl+C')
    scene.wait_for('status=0=')     # The terminal may show its '^C' late, right before this


@pytest.mark.parametrize('command, delay, app_status', [
    ('toshy-gui', 0, 1), ('toshy-tray', 1.2, 139), ('toshy-gui --tk', 0.4, 0)])
def test_an_app_that_ends_early_says_why(make_scene, command, delay, app_status):
    scene = make_scene(exit_after=delay, status=app_status)
    status, shown = scene.run(command)
    assert status == app_status and RUNNING not in shown, shown
    assert f'(exit status {app_status})' in shown, shown
    assert 'cannot open the display (stand-in)' in shown, shown


def test_a_missing_runtime_is_said_in_the_terminal(make_scene):
    scene = make_scene()
    scene.write(os.path.join(scene.program, 'scripts', 'toshy-runtime-env.sh'),
                'echo "no usable Python runtime (stand-in)" >&2; return 1\n')
    for command in ('toshy-tray', 'toshy-gui', 'toshy-gui --foreground'):
        status, shown = scene.run(command)
        assert status == 1 and 'no usable Python runtime (stand-in)' in shown, shown
    assert not os.path.exists(scene.logs)


def test_ctrl_c_while_watching_leaves_the_app_running(make_scene):
    scene = make_scene()
    scene.type('toshy-tray\n')
    pid = scene.started()['pid']
    scene.type('\x03')
    scene.wait_for('The app keeps running.')
    time.sleep(0.5)
    assert alive(pid)


def test_the_log_is_replaced_and_its_folder_may_be_unusable(make_scene):
    scene = make_scene(exit_after=0, status=3)
    os.makedirs(scene.logs)
    scene.write(os.path.join(scene.logs, 'gui.log'), 'from an earlier start\n')
    status, shown = scene.run('toshy-gui')
    assert status == 3 and 'earlier start' not in shown, shown
    assert 'earlier start' not in read_text(os.path.join(scene.logs, 'gui.log'))
    scene.write('a-file', '')
    status, shown = scene.run(f'XDG_STATE_HOME="{scene.root}/a-file" toshy-gui')
    assert status == 3 and f"go to '{scene.root}/tmp." in shown and '(stand-in)' in shown, shown


def test_the_help_and_a_wrong_tray_option_start_nothing(make_scene):
    scene = make_scene()
    for command, wanted in (('toshy-tray --help', 0), ('toshy-tray --tk', 2)):
        status, shown = scene.run(command)
        assert status == wanted and '--foreground' in shown, shown
    assert not os.path.exists(os.path.join(scene.root, 'started.json'))
    # The help of 'toshy-gui' comes from the app, so it has to stay in the terminal
    scene.type('toshy-gui --help\n')
    scene.wait_for('a message')
    note = scene.started()
    assert note['args'] == ['-m', 'toshy_gui', '--help']
    assert os.readlink(f"/proc/{note['pid']}/fd/1") == scene.tty


def test_without_a_terminal_the_launcher_becomes_the_app(make_scene):
    scene = make_scene()
    for name in ('toshy-tray', 'toshy-gui'):
        with subprocess.Popen([os.path.join(scene.local_bin, name)], env=scene.env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True) as launcher:
            assert scene.started()['pid'] == launcher.pid
            launcher.kill()
        os.remove(os.path.join(scene.root, 'started.json'))
    assert not os.path.exists(scene.logs)


def test_without_a_display_the_launcher_becomes_the_app(make_scene):
    """The real apps take longer to fail then than the launcher watches them"""
    scene = make_scene(exit_after=3.5, status=4)
    status, shown = scene.run('unset WAYLAND_DISPLAY; toshy-tray')
    assert status == 4 and 'cannot open the display (stand-in)' in shown, shown
    assert RUNNING not in shown and not os.path.exists(scene.logs)
    status, shown = scene.run('DISPLAY=:7 toshy-tray')
    assert RUNNING in shown, shown


def test_a_text_console_does_not_count_as_a_terminal(make_scene):
    """No test can open a real '/dev/tty1', so 'readlink' answers as if the terminal were one"""
    scene = make_scene()
    scene.write('readlink', '#!/bin/sh\ncase "$1" in\n    /proc/*/fd/*) echo "$CONSOLE" ;;\n'
                            '    *) exec /usr/bin/readlink "$@" ;;\nesac\n')
    os.chmod(os.path.join(scene.root, 'readlink'), 0o755)
    for console, stays in (('/dev/tty1', True), ('/dev/tty12', True), ('/dev/console', True),
                           ('/dev/pts/7', False)):
        scene.type(f'CONSOLE={console} PATH="{scene.root}:$PATH" toshy-tray\n')
        note = scene.started()
        assert (os.getsid(note['pid']) == scene.shell) == stays, console
        if stays:
            scene.type('\x03')
            wait_until(lambda: not alive(note['pid']), 'end of the app')
        os.remove(os.path.join(scene.root, 'started.json'))


# End of file #
