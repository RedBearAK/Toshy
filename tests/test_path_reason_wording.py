#!/usr/bin/env python3
"""
tests/test_path_reason_wording.py

Checks what the install's closing says when '~/.local/bin' is not in PATH of the session
that runs the installer: the terminal commands step records the 'path' reason only then,
and its line says to open a new terminal window, with logging out (or a reboot) as the
fallback; on SteamOS one more line says that a logout leads to Game Mode. With
'~/.local/bin' in PATH no reason is recorded and the closing has no such line. The line is
checked under the reboot banner (ALERT) and as a note (NOTE), alone and with other reasons.
When no startup file of the user's shell got the PATH lines, the closing points to the line to
add by hand instead; that case runs the real script on a scratch home.

The terminal commands step runs with the Toshy folder pointed at a scratch folder whose
'scripts/toshy-bincommands-setup.sh' is a stand-in that records the PATH state it was
given and exits 0; nothing is written to the real home. print(), sys.stdout and the
distro ID are replaced while a case runs and put back afterwards.

'setup_toshy.py' is imported as 'tests/test_steamos_install_route.py' does it: the
environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261228'

import io
import os
import sys
import shutil
import builtins
import tempfile

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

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
BY_HAND_LINES = ["ALERT: '~/.local/bin' was not added to PATH for your shell. Add the",
                "line shown above, under 'Installing Toshy terminal commands', then",
                'open a new terminal window.']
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
        scripts_dir = os.path.join(make_program_dir(os.path.join(self.scratch, 'toshy')), 'scripts')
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


def _reasons_with_real_script(shell, files):
    """The reasons recorded, and the closing's lines, when the step runs the real script for
    a login shell on a scratch home. 'files' maps a startup file's name to its mode."""
    with _Run('nixos', local_bin_in_path=False) as run:
        script_path = os.path.join(installer.program_folder(installer.cnfg.toshy_dir_path),
                                    'scripts', 'toshy-bincommands-setup.sh')
        shutil.copy(os.path.join(SHIPPED_DIR, 'scripts', 'toshy-bincommands-setup.sh'), script_path)
        home = os.path.join(run.scratch, 'home')
        os.mkdir(home)
        for name, mode in files.items():
            with open(os.path.join(home, name), 'w', encoding='utf-8') as startup_file:
                startup_file.write(f'# {name}\n')
            os.chmod(os.path.join(home, name), mode)
        saved_environ = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update({'HOME': home, 'USER': 'pathtest', 'PATH': '/usr/bin:/bin',
                                'TMPDIR': run.scratch, 'SHELL': shell})
            installer.install_bin_commands()
        finally:
            os.environ.clear()
            os.environ.update(saved_environ)
        run.taken()
        installer.show_reboot_reason_lines('==')
        return installer.cnfg.reboot_reasons, run.taken()


def test_line_to_add_by_hand():
    """With every startup file of the shell read-only, or none that the script creates (fish),
    the closing asks for the line; with one of them written it has the usual lines."""
    all_read_only = {'.bashrc': 0o444, '.profile': 0o444, '.bash_profile': 0o444}
    cases = [
        ('/usr/bin/bash',   all_read_only,                          'path_by_hand', BY_HAND_LINES),
        ('/usr/bin/bash',   {**all_read_only, '.bashrc': 0o644},    'path',         PATH_LINES),
        ('/usr/bin/zsh',    all_read_only,                          'path',         PATH_LINES),
        ('/usr/bin/fish',   {},                                     'path_by_hand', BY_HAND_LINES),
    ]
    for shell, files, reason, lines in cases:
        reasons, shown = _reasons_with_real_script(shell, files)
        assert reasons == [reason], (shell, files, reasons)
        assert shown == _with_border(lines), (shell, files, shown)
    return True


def test_path_lines_fit_the_banner():
    for line in PATH_LINES + BY_HAND_LINES + [STEAMOS_LINE]:
        assert len(f'==  >>  {line}') <= 80, line
    assert 'Log out and back in' not in ' '.join(PATH_LINES)
    return True


def main():
    tests = [
        test_path_missing_on_an_ordinary_distro,
        test_path_missing_on_steamos_adds_the_game_mode_line,
        test_path_present_gives_no_line,
        test_line_to_add_by_hand,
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
