#!/usr/bin/env python3
"""
tests/test_bincommands_path_advice.py

Tests for the advice 'scripts/toshy-bincommands-setup.sh' ends with after it tried to change
the shell startup files. The line to add by hand is shown, in the syntax of the user's login
shell ($SHELL), when no file which that shell reads has the Toshy block; "Restart your
terminal" is shown only when one has it. The files a dotfile manager owns are read-only
links into a store folder here. Where a verdict is about bash, a real bash is started on the
same HOME to check that ~/.local/bin is on PATH, or is not.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261227'

import os
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

BINCOMMANDS_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-bincommands-setup.sh')
BLOCK_START = '# >>> Toshy: add ~/.local/bin to PATH >>>'
FISH_FILE = os.path.join('.config', 'fish', 'config.fish')
SH_LINE = '    export PATH="$HOME/.local/bin:$PATH"\n'
FISH_LINE = '    set -gx PATH "$HOME/.local/bin" $PATH\n'
RESTART = 'Restart your terminal or source your shell RC file'
# Every sh file starts with this, so a system profile that already put ~/.local/bin on PATH
# (openSUSE's does) cannot answer for the block
RESET_PATH = 'PATH=/usr/bin:/bin\n'


class _Home:
    """A scratch HOME. 'managed' files are links to read-only files in a read-only store
    folder, 'plain' ones ordinary files; both hold RESET_PATH and any text given."""
    def __init__(self, managed: 'dict[str, str]', plain: 'dict[str, str] | None' = None):
        self.managed = managed
        self.plain = plain or {}

    def __enter__(self):
        self.top = tempfile.mkdtemp()
        self.path = os.path.join(self.top, 'home')
        self.store = os.path.join(self.top, 'store')
        os.mkdir(self.path)
        os.mkdir(self.store)
        for number, (name, text) in enumerate(self.managed.items()):
            target = os.path.join(self.store, f'{number}-{os.path.basename(name)}')
            self._write(target, name, text)
            os.chmod(target, 0o444)
            link = os.path.join(self.path, name)
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(target, link)
        for name, text in self.plain.items():
            self._write(os.path.join(self.path, name), name, text)
        os.chmod(self.store, 0o555)
        return self

    def _write(self, path: str, name: str, text: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as file:
            file.write(('' if name == FISH_FILE else RESET_PATH) + text)

    def __exit__(self, *exc_info):
        os.chmod(self.store, 0o755)
        shutil.rmtree(self.top, ignore_errors=True)

    def run(self, shell: str, path_state: 'str | None' = 'fix', answers: str = '') -> str:
        """The script's output after the list of commands"""
        env = {'HOME': self.path, 'USER': 'advicetest', 'PATH': '/usr/bin:/bin',
                'TMPDIR': self.top, 'SHELL': shell}
        if path_state is not None:
            env['TOSHY_INSTALLER_PATH_STATE'] = path_state
        result = subprocess.run(['bash', BINCOMMANDS_SCRIPT], env=env, input=answers,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, timeout=120)
        assert result.returncode == 0, result.stdout
        return result.stdout.split('refresh executable hash table.', 1)[-1]

    def has_block(self, name: str) -> bool:
        path = os.path.join(self.path, name)
        if not os.path.isfile(path):
            return False
        with open(path) as file:
            return BLOCK_START in file.read()

    def bash_finds_folder(self, option: str) -> bool:
        """Whether a real bash started with 'option' ('-i' interactive, '-l' login) on this
        HOME has ~/.local/bin on PATH"""
        result = subprocess.run(['bash', option, '-c', 'printf "PATH is %s\\n" "$PATH"'],
                                env={'HOME': self.path, 'PATH': '/usr/bin:/bin', 'TERM': 'dumb'},
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, universal_newlines=True,
                                timeout=60, cwd=self.path, start_new_session=True)
        last_line = result.stdout.splitlines()[-1]
        assert last_line.startswith('PATH is '), result.stdout
        entries = last_line[len('PATH is '):].split(':')
        return os.path.join(self.path, '.local', 'bin') in entries


def _assert_advice(output: str, line: str, file_name: str, shell_name: str):
    """The advice is there once, for this shell and file, and no other advice is"""
    other_line = SH_LINE if line == FISH_LINE else FISH_LINE
    assert output.count(line) == 1 and other_line not in output, output
    assert f"your shell ('{shell_name}')" in output, output
    assert f"add this line to '~/{file_name}'" in output, output
    assert RESTART not in output, output


def _assert_no_advice(output: str):
    assert SH_LINE not in output and FISH_LINE not in output, output
    assert 'add this line' not in output, output


def test_bash_files_all_managed():
    """All three bash files are read-only links: each is named, .zprofile is created, and
    the line for ~/.bashrc is shown, on a second run too. A real bash does not have the
    folder on PATH, and has it once the line shown is in .bashrc."""
    with _Home({'.bashrc': '', '.profile': '# profile\n', '.bash_profile': '# login\n'}) as home:
        for run in [1, 2]:
            output = home.run('/run/current-system/sw/bin/bash')
            assert output.count('Could not write') == 3, (run, output)
            assert home.has_block('.zprofile'), (run, output)
            _assert_advice(output, SH_LINE, '.bashrc', 'bash')
        assert not home.bash_finds_folder('-i') and not home.bash_finds_folder('-l')
        os.unlink(os.path.join(home.path, '.bashrc'))
        with open(os.path.join(home.path, '.bashrc'), 'w') as file:
            file.write(RESET_PATH + SH_LINE)
        assert home.bash_finds_folder('-i')
    return True


def test_bash_covered_by_a_login_file():
    """Only .bashrc is read-only: the first login file that exists gets the block and bash
    reads it, so the output is the usual one. A login bash has the folder on PATH."""
    cases = [
        ('.profile',        {'.profile': '# profile\n'}),
        ('.bash_login',     {'.profile': '# profile\n', '.bash_login': '# login\n'}),
        ('.bash_profile',   {'.bash_profile': '', '.bash_login': '# login\n'}),
    ]
    for name, plain in cases:
        with _Home({'.bashrc': '# interactive\n'}, plain) as home:
            output = home.run('/bin/bash')
            assert output.count('Could not write') == 1, (name, output)
            assert home.has_block(name), (name, output)
            _assert_no_advice(output)
            assert RESTART in output, (name, output)
            assert home.bash_finds_folder('-l'), name
    return True


def test_bash_profile_hides_profile():
    """.bashrc and .bash_profile are read-only and .profile gets the block, which a login
    bash does not read as .bash_profile exists: the line is shown. The same with .bash_login
    in its place."""
    for name in ['.bash_profile', '.bash_login']:
        with _Home({'.bashrc': '# interactive\n', name: ''}, {'.profile': '# own\n'}) as home:
            output = home.run('/usr/bin/bash')
            assert home.has_block('.profile'), (name, output)
            _assert_advice(output, SH_LINE, '.bashrc', 'bash')
            assert not home.bash_finds_folder('-l') and not home.bash_finds_folder('-i'), name
    return True


def test_dangling_bash_profile_hides_nothing():
    """A .bash_profile link to a missing file is no file for bash, which goes on to
    .profile: covered."""
    with _Home({'.bashrc': '# interactive\n'}, {'.profile': '# own\n'}) as home:
        os.symlink('no-such-file', os.path.join(home.path, '.bash_profile'))
        output = home.run('/bin/bash')
        _assert_no_advice(output)
        assert RESTART in output, output
        assert home.bash_finds_folder('-l')
    return True


def test_block_already_in_managed_file():
    """A block already in a read-only .bashrc counts, whole or changed by hand, also when it
    is reached through .bash_profile leading to the same file."""
    with _Home({}) as fresh:
        fresh.run('/bin/bash')
        with open(os.path.join(fresh.path, '.bashrc')) as file:
            block = file.read()
    edited = block.replace('export PATH', 'export PATH EDITED')
    assert edited != block
    for label, text in [('whole', block), ('edited', edited)]:
        with _Home({'.bashrc': text, '.profile': ''}) as home:
            os.symlink('.bashrc', os.path.join(home.path, '.bash_profile'))
            output = home.run('/bin/bash')
            assert output.count('Could not write') == 1, (label, output)
            assert ('changed by hand' in output) is (label == 'edited'), (label, output)
            _assert_no_advice(output)
            assert RESTART in output, (label, output)
            assert home.bash_finds_folder('-i'), label
    return True


def test_zsh_and_fish():
    """zsh reads the .zprofile the script creates, so a read-only .zshrc alone needs no
    advice; with both read-only the line is shown. fish reads config.fish only: its own line
    is shown although the sh files got the block."""
    with _Home({'.zshrc': '# zsh\n'}) as home:
        output = home.run('/usr/bin/zsh')
        assert output.count('Could not write') == 1 and home.has_block('.zprofile'), output
        _assert_no_advice(output)
        assert RESTART in output, output
    with _Home({'.zshrc': '# zsh\n', '.zprofile': ''}) as home:
        output = home.run('/usr/bin/zsh')
        assert home.has_block('.bashrc'), output
        _assert_advice(output, SH_LINE, '.zshrc', 'zsh')
    with _Home({FISH_FILE: '# fish\n'}) as home:
        output = home.run('/usr/bin/fish')
        assert home.has_block('.profile') and home.has_block('.bashrc'), output
        _assert_advice(output, FISH_LINE, FISH_FILE, 'fish')
    return True


def test_other_shell_goes_by_profile():
    """A shell the script does not know is taken to read .profile."""
    with _Home({'.profile': '# profile\n'}) as home:
        output = home.run('/usr/bin/ksh93')
        assert home.has_block('.bashrc'), output
        _assert_advice(output, SH_LINE, '.profile', 'ksh93')
    with _Home({'.bashrc': '# interactive\n'}) as home:
        output = home.run('/usr/bin/ksh93')
        _assert_no_advice(output)
        assert RESTART in output, output
    return True


def test_nothing_refused():
    """With every file writable bash, zsh and an unknown shell get the usual restart advice
    and no line; fish has no config.fish here, which the script does not create, so it gets
    its line. A second run says PATH is configured, and declining changes and advises
    nothing."""
    for shell in ['bash', 'zsh', 'dash', 'fish']:
        with _Home({}, {'.bashrc': '# interactive\n'}) as home:
            output = home.run('/bin/' + shell, None, 'n\nn\n')
            assert not home.has_block('.bashrc'), (shell, output)
            _assert_no_advice(output)
            assert RESTART not in output, (shell, output)
            output = home.run('/bin/' + shell)
            if shell == 'fish':
                _assert_advice(output, FISH_LINE, FISH_FILE, shell)
            else:
                _assert_no_advice(output)
                assert RESTART in output, (shell, output)
            output = home.run('/bin/' + shell)
            assert 'PATH is already configured in shell files' in output, (shell, output)
            _assert_no_advice(output)
    return True


def test_second_section():
    """Run by hand: the first question declined, then yes to a read-only .profile. A bash
    user gets the line; a user whose .bashrc has the block already does not."""
    with _Home({'.profile': '# profile\n'}) as home:
        output = home.run('/bin/bash', None, 'n\ny\n')
        assert output.count('Could not write') == 1, output
        _assert_advice(output, SH_LINE, '.bashrc', 'bash')
        os.unlink(os.path.join(home.path, '.profile'))
        home.run('/bin/bash')
        os.unlink(os.path.join(home.path, '.profile'))
        os.symlink(os.path.join(home.store, '0-.profile'), os.path.join(home.path, '.profile'))
        output = home.run('/bin/bash', None, 'n\ny\n')
        assert output.count('Could not write') == 1, output
        _assert_no_advice(output)
    return True


def main() -> int:
    test_fns = [
        test_bash_files_all_managed,
        test_bash_covered_by_a_login_file,
        test_bash_profile_hides_profile,
        test_dangling_bash_profile_hides_nothing,
        test_block_already_in_managed_file,
        test_zsh_and_fish,
        test_other_shell_goes_by_profile,
        test_nothing_refused,
        test_second_section,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err!a}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
