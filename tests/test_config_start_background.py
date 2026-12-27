#!/usr/bin/env python3
"""
tests/test_config_start_background.py

'toshy-config-start' typed in a terminal starts Toshy apart from that terminal. The script runs
for real, typed into an interactive bash on a pseudo terminal, in the scratch home of
'test_config_start_notice_script.py': a keymapper stand-in that writes without end, and a 'pkill'
that only records. The terminal then ends in one of several ways.

  - The keymapper goes on writing to the log after the terminal is gone, is in a session of its
    own, has nothing open on the terminal and does not ignore SIGHUP; no 'nohup.out' is left.
  - The same with 'toshy-config-restart', and without a 'setsid' command.
  - '--foreground' keeps the keymapper in the terminal, which ends it.
  - The exit status and the text say whether the keymapper got ready.
  - The log is replaced at each start, and is where XDG_STATE_HOME says.
"""
__version__ = '20261226'

import os
import re
import pty
import sys
import time
import select
import shutil
import signal

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
from test_config_start_notice_script import Home, alive, read_text, write_program     # noqa: E402

SCRIPTS_BIN = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
RUNNING = 'Toshy is running, and keeps running when this terminal is closed.'
SIGHUP_BIT = 1 << (signal.SIGHUP - 1)


class Terminal:
    """An interactive bash on a pseudo terminal, as in a terminal window."""

    def __init__(self, home):
        self.home = home
        self.shown = ''
        self.pid, self.master = pty.fork()
        if self.pid == 0:
            os.chdir(home.root)
            os.execve('/bin/bash', ['bash', '--norc', '--noprofile', '-i'],
                      dict(home.env, TERM='dumb', PS1='prompt> '))
        self.tty = os.ptsname(self.master)

    def type(self, text):
        os.write(self.master, text.encode())

    def wait_for(self, pattern, limit=30):
        """The match of the regular expression 'pattern' in what the terminal shows"""
        deadline = time.monotonic() + limit
        while not re.search(pattern, self.shown):
            assert time.monotonic() < deadline, f'no {pattern!r} in {limit} s: {self.shown}'
            if select.select([self.master], [], [], 0.1)[0]:
                self.shown += os.read(self.master, 65536).decode('utf-8', 'replace')
        return re.search(pattern, self.shown)

    def close(self):
        """What a terminal program does when its window or tab is closed"""
        if self.master is not None:
            os.close(self.master)
            self.master = None

    def end(self):
        self.close()
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(self.pid, 0)


class Scene(Home):
    def __init__(self, root, plan=None):
        super().__init__(root, keymapper_plan=plan or {'write': True}, with_runner=False)
        for name in ('toshy-config-start', 'toshy-config-restart'):
            os.symlink(os.path.join(SCRIPTS_BIN, f'{name}.sh'),
                       os.path.join(self.home, '.local', 'bin', name))
        write_program(os.path.join(self.home, '.local', 'bin', 'toshy-config-stop'), '#!/bin/sh\n')
        self.env['PATH'] = f"{self.home}/.local/bin:{self.env['PATH']}"
        self.env['TMPDIR'] = self.root
        self.log = os.path.join(self.home, '.local', 'state', 'toshy', 'config-start.log')
        self.output_path = self.log
        self.terminal = Terminal(self)

    def run(self, command):
        """Type it, wait for its end, and return (exit status, what the terminal showed)"""
        self.terminal.type(f'{command}; echo "status=$?="\n')
        # The echoed command line has '$?' where the output has digits
        status = self.terminal.wait_for('status=([0-9]+)=').group(1)
        shown, self.terminal.shown = self.terminal.shown.replace('\r', ''), ''
        return int(status), shown

    def assert_writes_on(self, pid):
        before = self.progress()
        time.sleep(1)
        assert alive(pid) and self.progress() > before, self.report()

    def finish(self):
        started = self.started()
        if started and alive(started['pid']):
            os.kill(started['pid'], signal.SIGKILL)
        self.terminal.end()


@pytest.fixture
def make_scene(tmp_path):
    scenes = []

    def make(plan=None):
        scenes.append(Scene(tmp_path / f'scene-{len(scenes)}', plan))
        return scenes[-1]
    yield make
    for scene in scenes:
        scene.finish()


@pytest.mark.parametrize('command, ending', [
    ('toshy-config-start', 'close'), ('toshy-config-start', 'exit'),
    ('toshy-config-start', 'kill'), ('toshy-config-restart', 'close'),
    ('toshy-config-start >/dev/null', 'close')])
def test_toshy_runs_on_when_the_terminal_ends(make_scene, command, ending):
    scene = make_scene()
    status, shown = scene.run(command)
    assert status == 0 and (RUNNING in shown) == ('/dev/null' not in command), shown
    pid = scene.started()['pid']
    assert os.getsid(pid) == pid != scene.terminal.pid
    for fd_name in ('0', '1', '2'):
        assert os.readlink(f'/proc/{pid}/fd/{fd_name}') == (
            '/dev/null' if fd_name == '0' else scene.log)
    ignored = [line for line in read_text(f'/proc/{pid}/status').splitlines()
               if line.startswith('SigIgn:')][0]
    assert not int(ignored.split()[1], 16) & SIGHUP_BIT, ignored

    if ending == 'exit':
        scene.terminal.type('exit\n')
        time.sleep(0.5)
    elif ending == 'kill':
        os.kill(scene.terminal.pid, signal.SIGKILL)
    scene.terminal.close()
    scene.assert_writes_on(pid)
    assert not [names for _, _, names in os.walk(scene.root) if 'nohup.out' in names]


def leave_out_setsid(scene):
    """Have the terminal find the tools the script uses, but no 'setsid'"""
    tools = os.path.join(scene.root, 'tools')
    os.makedirs(tools)
    for name in ('bash', 'cat', 'dirname', 'basename', 'env', 'grep', 'mkdir', 'mktemp', 'nohup',
                 'readlink', 'rm', 'sh', 'tail'):
        os.symlink(shutil.which(name), os.path.join(tools, name))
    scene.terminal.type(f'PATH="{scene.home}/.local/bin:{scene.bin}:{tools}"\n')


def test_toshy_runs_on_without_a_setsid_command(make_scene):
    scene = make_scene()
    leave_out_setsid(scene)
    status, shown = scene.run('command -v setsid; toshy-config-start')
    assert status == 0 and RUNNING in shown and '/setsid' not in shown, shown
    pid = scene.started()['pid']
    assert os.getsid(pid) == scene.terminal.pid
    scene.terminal.close()
    scene.assert_writes_on(pid)


@pytest.mark.parametrize('setsid_found', [True, False])
def test_the_terminal_can_be_closed_during_the_wait(make_scene, setsid_found):
    scene = make_scene({'exit_after': 20})      # not ready before that
    if not setsid_found:
        leave_out_setsid(scene)
    scene.terminal.type('toshy-config-start\n')
    scene.wait_for(scene.started, 'keymapper start')
    pid = scene.started()['pid']
    assert (os.getsid(pid) == pid) == setsid_found
    scene.terminal.close()
    time.sleep(1)
    assert alive(pid), scene.report()


def test_the_foreground_option_keeps_it_in_the_terminal(make_scene):
    scene = make_scene()
    scene.terminal.type('toshy-config-start --foreground\n')
    scene.terminal.wait_for('Ready to process input.')
    pid = scene.started()['pid']
    assert os.readlink(f'/proc/{pid}/fd/1') == scene.terminal.tty
    assert not os.path.exists(scene.log)
    scene.terminal.close()
    scene.wait_for(lambda: not alive(pid), 'end of the keymapper', limit=10)


def test_a_keymapper_that_ends_gives_its_status_and_the_log(make_scene):
    scene = make_scene({'exit_after': 0.6})
    status, shown = scene.run('toshy-config-start')
    assert status == 1 and RUNNING not in shown, shown
    assert '(EE) the config could not be loaded (stand-in)' in shown, shown


def test_ctrl_c_ends_the_wait_and_not_toshy(make_scene):
    # Not ready for long: the stand-in says so only after 'exit_after'
    scene = make_scene({'exit_after': 20})
    scene.terminal.type('toshy-config-start; echo "status=$?="\n')
    scene.wait_for(scene.started, 'keymapper start')
    scene.terminal.type('\x03')
    scene.terminal.wait_for('To stop Toshy: toshy-config-stop')
    time.sleep(0.5)
    assert alive(scene.started()['pid']), scene.report()


def test_the_log_is_replaced_and_follows_the_state_folder(make_scene):
    scene = make_scene({})
    os.makedirs(os.path.dirname(scene.log))
    write_program(scene.log, 'from an earlier start\n', executable=False)
    assert scene.run('toshy-config-start')[0] == 0
    text = read_text(scene.log)
    assert 'earlier' not in text and 'Ready to process input.' in text, text
    assert os.stat(scene.log).st_mode & 0o777 == 0o600
    os.kill(scene.started()['pid'], signal.SIGKILL)

    other = os.path.join(scene.root, 'state of mine')
    status, shown = scene.run(f'XDG_STATE_HOME="{other}" toshy-config-start')
    other_log = os.path.join(other, 'toshy', 'config-start.log')
    assert status == 0 and 'Ready to process input.' in read_text(other_log), shown
    os.kill(scene.started()['pid'], signal.SIGKILL)

    # A state folder that cannot be made: the log goes to a temporary file, and Toshy starts
    write_program(os.path.join(scene.root, 'a-file'), '', executable=False)
    status, shown = scene.run(f'XDG_STATE_HOME="{scene.root}/a-file" toshy-config-start')
    assert status == 0 and f"go to '{scene.root}/tmp." in shown, shown


def test_an_unknown_option_starts_nothing(make_scene):
    scene = make_scene()
    status, shown = scene.run('toshy-config-start --verbose')
    assert status == 2 and 'Usage: toshy-config-start' in shown, shown
    assert scene.started() is None and not os.path.exists(scene.log)


# End of file #
