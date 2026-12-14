#!/usr/bin/env python3
"""
tests/test_bincommands_rc_files.py

Tests for what 'scripts/toshy-bincommands-setup.sh' says and writes about the shell files:
once the first section has added its block to every file that lacked one, the second
section has nothing to do and prints nothing; a file that cannot be written is named and
not counted as added; no message tells the user to remove a PATH line.

Each test runs the script with a scratch HOME and a fixed PATH, the way the installer does.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import shutil
import tempfile
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BINCOMMANDS_SCRIPT = os.path.join(REPO_DIR, 'scripts', 'toshy-bincommands-setup.sh')
ADDED_BLOCK_LINES = ['# Add ~/.local/bin to PATH', '# Add ~/.local/bin to PATH if not already present']
TOSHY_BLOCK = ('\n# Add ~/.local/bin to PATH\n'
                'if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" != *":${HOME}/.local/bin:"* ]]; '
                'then\n    PATH="${HOME}/.local/bin:${PATH}"\nfi\n')
OWN_LINE = 'export PATH="${HOME}/.local/bin:${PATH}"\n'


def _run_script(home: str, path_state: 'str | None', answers: str = '') -> str:
    env = {'HOME': home, 'USER': 'rcfiletest', 'PATH': '/usr/bin:/bin'}
    if path_state is not None:
        env['TOSHY_INSTALLER_PATH_STATE'] = path_state
    result = subprocess.run(['bash', BINCOMMANDS_SCRIPT], env=env, input=answers,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, timeout=60)
    assert result.returncode == 0, result.stdout
    return result.stdout


def _blocks(home: str, name: str) -> int:
    path = os.path.join(home, name)
    if not os.path.isfile(path):
        return 0
    with open(path) as file:
        lines = file.read().splitlines()
    return sum(1 for line in lines if line in ADDED_BLOCK_LINES)


def _write(home: str, name: str, text: str):
    path = os.path.join(home, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as file:
        file.write(text)


def test_no_removal_advice():
    """No run tells the user to remove a PATH line, whatever the shell files hold and
    whatever the answers: Toshy's blocks are guarded, and a user's own line is what a
    non-login shell needs."""
    cases = [
        ('fresh HOME',              {},                                         'fix',  ''),
        ('own line in .bashrc',     {'.bashrc': OWN_LINE},                      'fix',  ''),
        ('own line and a block',    {'.bashrc': OWN_LINE + TOSHY_BLOCK},        'fix',  ''),
        ('declined, own line',      {'.bashrc': OWN_LINE},                      None,   'n\nn\nn\n'),
        ('declined first, then yes', {'.bashrc': '# mine\n' + TOSHY_BLOCK,
                                        '.zshrc': OWN_LINE},                    None,   'n\ny\ny\n'),
        ('several rc files',        {'.bashrc': '', '.zshrc': '# zsh\n',
                                        '.config/fish/config.fish': ''},        'fix',  ''),
    ]
    for label, files, path_state, answers in cases:
        home = tempfile.mkdtemp(prefix='toshy-rcfile-advice-test-')
        try:
            for name, text in files.items():
                _write(home, name, text)
            output = _run_script(home, path_state, answers)
            assert 'Consider removing' not in output, (label, output)
            assert 'Note: Found' not in output, (label, output)
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return True


def test_second_section_quiet_after_full_add():
    """When the first section adds its block to every file that needs one, the second
    section adds nothing and prints nothing; a second run finds everything configured."""
    home = tempfile.mkdtemp(prefix='toshy-rcfile-full-add-test-')
    try:
        _write(home, '.zshrc', '# zsh settings\n')
        output = _run_script(home, 'fix')
        assert 'Added ~/.local/bin to PATH in 5 shell file(s)' in output, output
        assert 'Added PATH modification to' not in output, output
        for name in ['.profile', '.bash_profile', '.bashrc', '.zshrc', '.zprofile']:
            assert _blocks(home, name) == 1, (name, output)
        output = _run_script(home, 'fix')
        assert 'PATH is already configured in shell files' in output, output
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return True


def test_unwritable_file_named():
    """A shell file that cannot be written (here a folder at its name, so the test holds as
    any user) is named in a message and not counted; the other files get their block."""
    home = tempfile.mkdtemp(prefix='toshy-rcfile-unwritable-test-')
    try:
        os.mkdir(os.path.join(home, '.bashrc'))
        _write(home, '.profile', '# profile\n')
        output = _run_script(home, 'fix')
        bashrc = os.path.join(home, '.bashrc')
        assert f"Could not add ~/.local/bin to PATH in '{bashrc}'" in output, output
        assert 'Added ~/.local/bin to PATH in 3 shell file(s)' in output, output
        for name in ['.profile', '.bash_profile', '.zprofile']:
            assert _blocks(home, name) == 1, (name, output)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return True


def test_unwritable_profile_in_second_section():
    """The second section (run by hand, first question declined) names a profile file it
    cannot write instead of reporting it as modified."""
    home = tempfile.mkdtemp(prefix='toshy-rcfile-second-unwritable-test-')
    try:
        os.mkdir(os.path.join(home, '.bash_profile'))
        output = _run_script(home, None, 'n\ny\ny\n')
        assert 'Added PATH modification to ~/.profile' in output, output
        assert 'Could not add ~/.local/bin to PATH in ~/.bash_profile' in output, output
        assert 'Added PATH modification to ~/.bash_profile' not in output, output
        assert _blocks(home, '.profile') == 1, output
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return True


def main():
    test_fns = [
        test_no_removal_advice,
        test_second_section_quiet_after_full_add,
        test_unwritable_file_named,
        test_unwritable_profile_in_second_section,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
