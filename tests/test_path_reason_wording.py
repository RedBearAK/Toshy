#!/usr/bin/env python3
"""
tests/test_path_reason_wording.py

Checks what the install's closing says when '~/.local/bin' is not in PATH of the session
that runs the installer: the terminal commands step records the 'path' reason only then,
and its line says to open a new terminal window, with logging out (or a reboot) as the
fallback; on SteamOS one more line says that a logout leads to Game Mode. With
'~/.local/bin' in PATH no reason is recorded and the closing has no such line. The line is
checked under the reboot banner (ALERT) and as a note (NOTE), alone and with other reasons.

The terminal commands step runs with the Toshy folder pointed at a scratch folder whose
'scripts/toshy-bincommands-setup.sh' is a stand-in that records the PATH state it was
given and exits 0; nothing is written to the real home. print(), sys.stdout and the
distro ID are replaced while a case runs and put back afterwards.

'setup_toshy.py' is imported as 'tests/test_steamos_install_route.py' does it: the logger is
stubbed first, and the environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261223'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.info = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
_fake_logger.FLUSH = False
sys.modules['toshy_common.logger'] = _fake_logger

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix


PATH_LINES = ["ALERT: '~/.local/bin' is not in PATH in this session. Open a new",
                'terminal window for the Toshy terminal commands to be found. If they',
                'are still not found there, log out and back in (or reboot).']
STEAMOS_LINE = "On SteamOS a logout leads to Game Mode; 'Switch to Desktop' comes back."
STEP_LINE = ('(Takes effect in a new terminal window; for other programs, after logging out '
                'and back in.)')


class _Run:
    """Fresh settings, the distro ID given, sys.stdout and print() captured, the Toshy folder
    in a scratch folder with a stand-in bincommands script, and '~/.local/bin' in PATH or not."""

    def __init__(self, distro_id, local_bin_in_path):
        self.distro_id = distro_id
        self.local_bin_in_path = local_bin_in_path

    def __enter__(self):
        self.scratch = tempfile.mkdtemp(prefix='toshy-path-reason-')
        scripts_dir = os.path.join(self.scratch, 'toshy', 'scripts')
        os.makedirs(scripts_dir)
        self.state_file = os.path.join(self.scratch, 'path-state')
        standin_path = os.path.join(scripts_dir, 'toshy-bincommands-setup.sh')
        with open(standin_path, 'w', encoding='utf-8') as standin_file:
            standin_file.write('#!/bin/sh\nprintf "%s" "$TOSHY_INSTALLER_PATH_STATE" > '
                                f"'{self.state_file}'\nexit 0\n")
        os.chmod(standin_path, 0o755)
        self.saved_cnfg = getattr(installer, 'cnfg', None)
        self.saved = (installer.env_ctx, installer.home_local_bin_in_path, builtins.print,
                        installer.print, sys.stdout, installer.error, installer.warn)
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.toshy_dir_path = os.path.join(self.scratch, 'toshy')
        installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=self.distro_id)
        installer.home_local_bin_in_path = self.local_bin_in_path
        self.out = io.StringIO()
        sys.stdout = self.out
        builtins.print = lambda *args, **kwargs: self.out.write(
            ' '.join(str(arg) for arg in args) + '\n')
        installer.print = builtins.print
        installer.error = lambda message='', *args, **kwargs: self.out.write(f'(EE) {message}\n')
        installer.warn = lambda message='', *args, **kwargs: self.out.write(f'(WW) {message}\n')
        return self

    def taken(self):
        """What was printed since the last call, as lines."""
        text = self.out.getvalue()
        self.out.seek(0)
        self.out.truncate()
        return text.splitlines()

    def given_state(self):
        with open(self.state_file, 'r', encoding='utf-8') as state_file:
            return state_file.read()

    def __exit__(self, *exc_info):
        (installer.env_ctx, installer.home_local_bin_in_path, builtins.print,
            installer.print, sys.stdout, installer.error, installer.warn) = self.saved
        if self.saved_cnfg is None:
            del installer.cnfg
        else:
            installer.cnfg = self.saved_cnfg
        shutil.rmtree(self.scratch, ignore_errors=True)
        return False


def _with_border(lines):
    return [f'==  >>  {line}' for line in lines]


def _as_notes(lines):
    return [line.replace('ALERT: ', 'NOTE: ', 1) for line in lines]


def test_path_missing_on_an_ordinary_distro():
    for distro_id in ('arch', 'fedora', 'opensuse-tumbleweed'):
        with _Run(distro_id, local_bin_in_path=False) as run:
            installer.install_bin_commands()
            step_lines = run.taken()
            assert STEP_LINE in step_lines, step_lines
            assert run.given_state() == 'fix'
            assert installer.cnfg.reboot_reasons == ['path'], installer.cnfg.reboot_reasons
            installer.show_reason_notes('==')
            assert run.taken() == _with_border(_as_notes(PATH_LINES))
            installer.show_reboot_reason_lines('==')
            assert run.taken() == _with_border(PATH_LINES)
    return True


def test_path_missing_on_steamos_adds_the_game_mode_line():
    with _Run('steamos', local_bin_in_path=False) as run:
        installer.install_bin_commands()
        run.taken()
        installer.show_reason_notes('==')
        assert run.taken() == _with_border(_as_notes(PATH_LINES) + [STEAMOS_LINE])
        # Under the banner with the permissions reason and Polo, out of their usual order,
        # and a repeated 'path': the SteamOS line once, right after the PATH lines
        installer.cnfg.reboot_reasons = ['polo', 'path', 'group', 'path']
        installer.show_reboot_reason_lines('==')
        polo_lines = list(installer.reboot_reason_lines['polo'])
        expected = polo_lines + PATH_LINES + [STEAMOS_LINE] + [installer.permissions_reboot_line[0]]
        assert run.taken() == _with_border(expected)
    return True


def test_path_present_gives_no_line():
    for distro_id in ('steamos', 'ubuntu', 'arch'):
        with _Run(distro_id, local_bin_in_path=True) as run:
            installer.install_bin_commands()
            step_lines = run.taken()
            assert STEP_LINE not in step_lines, step_lines
            assert run.given_state() == 'good'
            assert installer.cnfg.reboot_reasons == [], installer.cnfg.reboot_reasons
            installer.show_reason_notes('==')
            assert run.taken() == []
            # Another reason alone does not bring the PATH or SteamOS line along
            installer.cnfg.reboot_reasons = ['cinnamon']
            installer.show_reason_notes('==')
            shown = run.taken()
            assert all('PATH' not in line and 'SteamOS' not in line for line in shown), shown
    return True


def test_path_lines_fit_the_banner():
    for line in PATH_LINES + [STEAMOS_LINE]:
        assert len(f'==  >>  {line}') <= 80, line
    assert 'Log out and back in' not in ' '.join(PATH_LINES)
    return True


def main():
    tests = [
        test_path_missing_on_an_ordinary_distro,
        test_path_missing_on_steamos_adds_the_game_mode_line,
        test_path_present_gives_no_line,
        test_path_lines_fit_the_banner,
    ]
    score = 0
    for test_func in tests:
        try:
            if test_func():
                score += 1
                print(f'PASS: {test_func.__name__}')
        except AssertionError as assert_err:
            print(f'FAIL: {test_func.__name__}: {assert_err}')
    print(f'{score}/{len(tests)} passed')
    return 0 if score == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
