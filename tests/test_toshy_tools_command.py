#!/usr/bin/env python3
"""
tests/test_toshy_tools_command.py

Tests for 'scripts/bin/toshy-tools.sh', the menu of Toshy's checks and reports. A copy of the
script runs in a scratch folder with stand-in tools, started through a symlink from another
folder, the way the command in '~/.local/bin' is; no real tool runs. The menu itself is
driven through a pseudo-terminal.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import pty
import sys
import time
import select
import shutil
import signal
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

BIN_DIR = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
SCRIPT_PATH = os.path.join(BIN_DIR, 'toshy-tools.sh')
MENU_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-command-menu.sh')

ENV_TOOL = '#!/bin/sh\necho "env tool: $# [$1] [$2]"\nexit 7\n'
DUMP_TOOL = '#!/bin/sh\necho "dump tool"\n'
WAITING_TOOL = '#!/bin/sh\nstty -echo\necho "log tool waits"\nsleep 30\necho "log tool went on"\n'


def _table_rows() -> 'list[tuple[str, str]]':
    """(name, file) for each row of the table in the script."""
    with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
        table_text = script_file.read().split('\nTOOLS=(\n', 1)[1].split('\n)\n', 1)[0]
    rows = [line.strip().strip('"') for line in table_text.splitlines()]
    return [tuple(part.strip() for part in row.split('|')[:2])
            for row in rows if not row.startswith('=')]


class _Scratch:
    """The command in a scratch install: 'env', 'services-log' and 'env-dump' are stand-ins,
    'devices' is not executable, and the files of the other tools are missing."""

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-tools-command-')
        bin_dir = os.path.join(self.root, 'moved install', 'scripts', 'bin')
        self.start_dir = os.path.join(self.root, 'start')
        os.makedirs(bin_dir)
        os.makedirs(self.start_dir)
        shutil.copy2(SCRIPT_PATH, bin_dir)
        shutil.copy2(MENU_PATH, os.path.join(bin_dir, '..'))
        self._write(os.path.join(bin_dir, 'toshy-env.sh'), ENV_TOOL)
        self._write(os.path.join(bin_dir, 'toshy-services-log.sh'), WAITING_TOOL)
        self._write(os.path.join(bin_dir, '..', 'toshy-env-dump.sh'), DUMP_TOOL)
        self._write(os.path.join(bin_dir, 'toshy-devices.sh'), DUMP_TOOL, mode=0o644)
        # A stray file of the same name in the folder the command is typed in
        self._write(os.path.join(self.start_dir, 'toshy-env.sh'), '#!/bin/sh\necho stray\n')
        self.command = os.path.join(self.root, 'toshy-tools')
        os.symlink(os.path.join(bin_dir, 'toshy-tools.sh'), self.command)
        return self

    def __exit__(self, *_exc_info):
        shutil.rmtree(self.root, ignore_errors=True)

    @staticmethod
    def _write(file_path: str, text: str, mode: int = 0o755):
        with open(file_path, 'w', encoding='utf-8') as tool_file:
            tool_file.write(text)
        os.chmod(file_path, mode)

    def run(self, *args: str) -> 'subprocess.CompletedProcess':
        return subprocess.run([self.command, *args], cwd=self.start_dir, timeout=20,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)


class _Menu:
    """The menu in a pseudo-terminal of its own."""

    def __init__(self, scratch: '_Scratch', **more_env):
        self.pid, self.terminal = pty.fork()
        if self.pid == 0:
            try:
                os.chdir(scratch.start_dir)
                os.environ['TERM'] = 'xterm'
                os.environ.pop('STY', None)
                os.environ.update(more_env)
                os.execv(scratch.command, [scratch.command])
            finally:
                os._exit(99)
        self.seen = ''

    def expect(self, text: str) -> str:
        """Read until 'text' has come; returns what came up to and with it."""
        deadline = time.monotonic() + 20
        while text not in self.seen:
            ready = select.select([self.terminal], [], [], max(0, deadline - time.monotonic()))[0]
            assert ready, f"no '{text}' within 20 s after: {self.seen!r}"
            try:
                chunk = os.read(self.terminal, 4096)
            except OSError:     # the menu has ended
                chunk = b''
            assert chunk, f"the menu ended without '{text}': {self.seen!r}"
            self.seen += chunk.decode(errors='replace')
        before, self.seen = self.seen.split(text, 1)
        return before + text

    def send(self, text: str):
        if text == '\x03':
            time.sleep(0.1)     # bash notes a Ctrl+C only once it waits for input, just after the prompt
        os.write(self.terminal, text.encode())

    def exit_status(self) -> int:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            done_pid, wait_status = os.waitpid(self.pid, os.WNOHANG)
            if done_pid:
                self.pid = 0
                return os.WEXITSTATUS(wait_status) if os.WIFEXITED(wait_status) else -1
            time.sleep(0.05)
        raise AssertionError('the menu is still running')

    def close(self):
        if self.pid:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        os.close(self.terminal)


PROMPT = "'q' to quit: "
RETURN_PROMPT = 'return to the menu: '


def test_every_row_has_its_file():
    rows = _table_rows()
    assert len(rows) > 5, rows
    assert len({name for name, _file in rows}) == len(rows), rows
    for name, file_name in rows:
        file_path = os.path.join(BIN_DIR, file_name)
        assert os.path.isfile(file_path) and os.access(file_path, os.X_OK), (name, file_path)
    return True


def test_list_and_no_terminal():
    """Without a terminal the command prints the list and ends, as with '--list'."""
    with _Scratch() as scratch:
        listed = scratch.run('--list')
        bare = scratch.run()
    assert (listed.returncode, bare.returncode) == (0, 0), (listed, bare)
    assert bare.stdout == listed.stdout
    for name, _file in _table_rows():
        assert f' {name} ' in listed.stdout, (name, listed.stdout)
    return True


def test_direct_run():
    with _Scratch() as scratch:
        for wanted in ('env', 'toshy-env', '1'):
            result = scratch.run(wanted, 'two words', '--flag')
            assert result.returncode == 7, (wanted, result)
            assert result.stdout == 'env tool: 2 [two words] [--flag]\n', (wanted, result)
        assert scratch.run('env-dump').stdout == 'dump tool\n'
    return True


def test_tools_that_cannot_run():
    with _Scratch() as scratch:
        for wanted, status, named in (('versions', 127, 'toshy-versions.sh'),
                                      ('devices', 126, 'toshy-devices.sh'),
                                      ('no-such-tool', 2, 'no-such-tool'),
                                      ('--no-such-option', 2, '--no-such-option')):
            result = scratch.run(wanted)
            assert result.returncode == status, (wanted, result)
            assert named in result.stderr, (wanted, result)
    return True


def test_menu_runs_tools_and_returns():
    with _Scratch() as scratch:
        menu = _Menu(scratch)
        try:
            menu.expect(PROMPT)
            menu.send('versions\n')                 # missing: named, and asked again
            assert 'toshy-versions.sh' in menu.expect(PROMPT)
            menu.send('1\n')
            assert 'env tool: 0' in menu.expect(RETURN_PROMPT)
            menu.send('x')
            menu.expect(PROMPT)

            menu.send('services-log\n')
            menu.expect('log tool waits')
            menu.send('\x03')                       # Ctrl+C ends the tool, not the menu
            assert 'log tool went on' not in menu.expect(RETURN_PROMPT)
            menu.send(' ')
            menu.expect(PROMPT)
            menu.send('env-dump\n')                 # typed text is shown again
            assert 'env-dump' in menu.expect('dump tool')
            menu.expect(RETURN_PROMPT)
            menu.send('\x1b[A')                     # an arrow key is one key press
            menu.expect(PROMPT)
            menu.send('q\n')
            assert menu.exit_status() == 0
        finally:
            menu.close()
    return True


def test_menu_has_a_screen_of_its_own():
    """The list is on the second screen, a tool's output on the normal one, also at every end."""
    enter, leave = '\x1b[?1049h', '\x1b[?1049l'
    with _Scratch() as scratch:
        for ending in ('q\n', '\x03', '\x04'):
            menu = _Menu(scratch)
            try:
                assert enter in menu.expect('Toshy checks')
                menu.expect(PROMPT)
                menu.send('nothing\n')
                assert leave not in menu.expect(PROMPT)
                menu.send('1\n')
                menu.expect(leave)
                assert enter not in menu.expect(RETURN_PROMPT)
                menu.send(' ')
                menu.expect(enter)
                menu.expect(PROMPT)
                menu.send(ending)
                menu.expect(leave)
                menu.exit_status()
            finally:
                menu.close()
    return True


def test_menu_clears_nothing_without_a_second_screen():
    with _Scratch() as scratch:
        for more_env in ({'TERM': 'dumb'}, {'TERM': 'linux'}, {'STY': '1234.pts-0.host'}):
            menu = _Menu(scratch, **more_env)
            try:
                shown = menu.expect(PROMPT)
                menu.send('q\n')
                assert menu.exit_status() == 0
                assert '\x1b[2J' not in shown and '\x1b[?1049h' not in shown, more_env
            finally:
                menu.close()
    return True


def test_menu_leaves_on_ctrl_c_and_end_of_input():
    with _Scratch() as scratch:
        for key, status in (('\x03', 130), ('\x04', 0)):
            menu = _Menu(scratch)
            try:
                menu.expect(PROMPT)
                menu.send(key)
                assert menu.exit_status() == status, repr(key)
            finally:
                menu.close()
    return True


def main() -> int:
    test_fns = [
        test_every_row_has_its_file,
        test_list_and_no_terminal,
        test_direct_run,
        test_tools_that_cannot_run,
        test_menu_runs_tools_and_returns,
        test_menu_has_a_screen_of_its_own,
        test_menu_clears_nothing_without_a_second_screen,
        test_menu_leaves_on_ctrl_c_and_end_of_input,
    ]
    passed_cnt = 0
    for test_fn in test_fns:
        try:
            passed_cnt += bool(test_fn())
        except AssertionError as test_err:
            print(f'FAILED: {test_fn.__name__}: {test_err}')
    print(f'{passed_cnt} of {len(test_fns)} passed')
    return 0 if passed_cnt == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
