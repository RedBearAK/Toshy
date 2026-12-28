#!/usr/bin/env python3
"""
tests/test_bincommands_rc_files.py

Tests for what 'scripts/toshy-bincommands-setup.sh' does with the shell startup files. The
script recognises only its own block (start marker, body, end marker, compared as fixed
strings), never a PATH line the user wrote: a file without the block gets it once; a block
written by an earlier version is replaced in place; a block changed by hand is left alone
and reported; a file that cannot be written is named once with the reason; when no file
could be written the user is told the line to add. No message tells the user to remove a
line. The sh block is POSIX, so dash and bash both run it; those shells are started on the
written files to check that the folder ends up on PATH once.

Each test runs the script with a scratch HOME and a fixed PATH, the way the installer does.
The HOMEs sit in a folder of fixed name holding 'fish', 'profile' and '.bashrc', so what
the script does may not depend on the rest of a file's path, nor on TMPDIR's name.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import re
import sys
import time
import signal
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

BINCOMMANDS_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-bincommands-setup.sh')
BLOCK_START = '# >>> Toshy: add ~/.local/bin to PATH >>>'
BLOCK_END = '# <<< Toshy: add ~/.local/bin to PATH <<<'
SH_BLOCK = '\n'.join([
    BLOCK_START,
    'if [ -d "${HOME}/.local/bin" ]; then',
    '    case ":${PATH}:" in',
    '        *":${HOME}/.local/bin:"*) ;;',
    '        *) PATH="${HOME}/.local/bin:${PATH}"; export PATH ;;',
    '    esac',
    'fi',
    BLOCK_END])
FISH_BLOCK = '\n'.join([
    BLOCK_START,
    'if test -d "$HOME/.local/bin"',
    '    contains -- "$HOME/.local/bin" $PATH',
    '    or set -gx PATH "$HOME/.local/bin" $PATH',
    'end',
    BLOCK_END])
# Blocks earlier versions of the script wrote
OLD_SH_BLOCK_1 = '\n'.join([
    '# Add ~/.local/bin to PATH if not already present',
    'if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" != *":${HOME}/.local/bin:"* ]]; then',
    '    PATH="${HOME}/.local/bin:${PATH}"',
    'fi'])
OLD_SH_BLOCK_2 = OLD_SH_BLOCK_1.replace(' if not already present', '')
OLD_FISH_BLOCK_1 = '\n'.join([
    '# Add ~/.local/bin to PATH',
    'if test -d "$HOME/.local/bin"',
    '    fish_add_path $HOME/.local/bin',
    'end'])
# An unreleased earlier form of the current fish block (it made a global fish_user_paths)
OLD_FISH_BLOCK_2 = '\n'.join([
    BLOCK_START,
    'if test -d "$HOME/.local/bin"',
    '    if type -q fish_add_path',
    '        fish_add_path -g "$HOME/.local/bin"',
    '    else if not contains -- "$HOME/.local/bin" $PATH',
    '        set -gx PATH "$HOME/.local/bin" $PATH',
    '    end',
    'end',
    BLOCK_END])
FISH_FILE = os.path.join('.config', 'fish', 'config.fish')
# Startup files the tests create before a run (the script writes each one that exists)
ALWAYS_FILES = ['.profile', '.bash_profile', '.bashrc', '.zprofile']
# Startup files the script creates when they are missing
CREATED_FILES = ['.profile', '.bashrc', '.zprofile']
HOME_NAMES = ['plainhome', 'my home (v1)+[x].d^', 'starfish', 'profile-user']
MANUAL_LINE = 'export PATH="$HOME/.local/bin:$PATH"'


class _Parent:
    """A scratch folder of fixed name, holding 'fish', 'profile' and '.bashrc', for HOMEs"""
    def __enter__(self):
        self.top = tempfile.mkdtemp()
        self.path = os.path.join(self.top, 'starfish-profile.bashrc')
        os.mkdir(self.path)
        return self

    def home(self, name: str = 'plainhome') -> str:
        home = os.path.join(self.path, name)
        os.makedirs(home)
        return home

    def __exit__(self, *exc_info):
        for root, folders, files in os.walk(self.top):
            for entry in folders + files:
                path = os.path.join(root, entry)
                if not os.path.islink(path):
                    os.chmod(path, 0o755)
        shutil.rmtree(self.top, ignore_errors=True)


def _run_script(home: str, path_state: 'str | None' = 'fix', answers: str = '',
                file_limit_blocks: 'int | None' = None, timeout: int = 120,
                first_path: str = '') -> str:
    """Runs the script for HOME 'home'. With 'file_limit_blocks', the script runs under
    'ulimit -f' (in 1024-byte blocks) with SIGXFSZ ignored, so a write that crosses the limit
    stops partway and fails with EFBIG, the way a write to a full disk stops with ENOSPC:
    both reach the script as a failed redirection after part of the text was written."""
    env = {'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash', 'PATH': first_path + '/usr/bin:/bin',
            'TMPDIR': os.path.join(os.path.dirname(home), 'tmp')}
    os.makedirs(env['TMPDIR'], exist_ok=True)
    if path_state is not None:
        env['TOSHY_INSTALLER_PATH_STATE'] = path_state
    command = ['bash', BINCOMMANDS_SCRIPT]
    if file_limit_blocks is not None:
        command = ['bash', '-c', 'trap "" XFSZ; ulimit -f ' + str(file_limit_blocks)
                    + ' && exec bash "$0"', BINCOMMANDS_SCRIPT]
    result = subprocess.run(command, env=env, input=answers,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, timeout=timeout)
    assert result.returncode == 0, result.stdout
    return result.stdout.split('refresh executable hash table.', 1)[-1]


def _read(home: str, name: str) -> str:
    with open(os.path.join(home, name), newline='') as file:
        return file.read()


def _write(home: str, name: str, text: str):
    path = os.path.join(home, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='') as file:
        file.write(text)


def _blocks(home: str, name: str) -> int:
    if not os.path.isfile(os.path.join(home, name)):
        return 0
    return _read(home, name).count(BLOCK_START)


def _path_entries(home: str, command: list) -> int:
    """How many times the shell command ends up with ~/.local/bin on PATH"""
    result = subprocess.run(command, env={'HOME': home, 'PATH': '/usr/bin:/bin'},
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, universal_newlines=True, timeout=60,
                            cwd=home)
    folder = os.path.join(home, '.local', 'bin')
    return result.stdout.strip().split(':').count(folder)


def _shell_commands(name: str) -> list:
    """Commands that read the startup file 'name' in the shells that use it, then print
    PATH (sourced, so the system profile cannot put the folder on PATH first)"""
    source = '. "$HOME/' + name + '"; printf %s "$PATH"'
    shells = {'.profile': ['dash', 'bash'], '.bash_profile': ['bash'], '.bashrc': ['bash'],
                '.zprofile': ['dash', 'bash']}.get(name, [])
    return [[shell, '-c', source] for shell in shells if shutil.which(shell)]


def test_no_removal_advice():
    """No run tells the user to remove a PATH line, whatever the files hold and whatever
    the answers."""
    cases = [
        ('fresh',               {},                                             'fix',  ''),
        ('own-line',            {'.bashrc': MANUAL_LINE + '\n'},               'fix',  ''),
        ('old-block',           {'.bashrc': '# mine\n\n' + OLD_SH_BLOCK_2 + '\n'}, 'fix', ''),
        ('declined-own-line',   {'.bashrc': 'PATH=~/.local/bin:$PATH\n'},      None,   'n\nn\nn\n'),
        ('declined-then-yes',   {'.zshrc': 'path=(~/.local/bin $path)\n'},     None,   'n\ny\ny\n'),
    ]
    with _Parent() as parent:
        for label, files, path_state, answers in cases:
            home = parent.home(label)
            for name, text in files.items():
                _write(home, name, text)
            output = _run_script(home, path_state, answers)
            assert 'Consider removing' not in output, (label, output)
            assert 'Note: Found' not in output, (label, output)
    return True


def test_user_lines_never_count():
    """A user's own PATH line, however it is written, is not taken as the entry: the file
    gets one block, a second run adds none, and the block's syntax goes by the file's own
    name (HOMEs named 'starfish' and 'profile-user' in a folder named like the files)."""
    rows = [
        ('.bashrc',     MANUAL_LINE),
        ('.bashrc',     'PATH="${HOME}/.local/bin${PATH:+:${PATH}}"'),
        ('.bashrc',     BLOCK_START + ' (a comment of my own)'),
        ('.profile',    'PATH=$PATH:~/.local/bin'),
        ('.profile',    'PATH="$HOME/.local/bin:$PATH" command -v ls >/dev/null'),
        ('.profile',    "alias lbp='PATH=$HOME/.local/bin:$PATH'"),
        ('.zshrc',      'path=(~/.local/bin $path)'),
        ('.zshrc',      'typeset -U path; path+=("$HOME/.local/bin")'),
        ('.zshrc',      '# Add ~/.local/bin to PATH\nexport PATH=$HOME/.local/bin:$PATH'),
        (FISH_FILE,     'fish_add_path ~/.local/bin'),
        (FISH_FILE,     'set -gx PATH $HOME/.local/bin $PATH'),
        (FISH_FILE,     'if status is-interactive; fish_add_path -g $HOME/.local/bin; end'),
    ]
    with _Parent() as parent:
        for number, (name, line) in enumerate(rows):
            home = parent.home(HOME_NAMES[number % len(HOME_NAMES)] + '-' + str(number))
            _write(home, name, '# startup file\n' + line + '\n')
            output = _run_script(home)
            path = os.path.join(home, name)
            assert "Added the Toshy PATH block to '" + path + "'" in output, (name, line, output)
            expected = FISH_BLOCK if name == FISH_FILE else SH_BLOCK
            assert _read(home, name) == '# startup file\n' + line + '\n\n' + expected + '\n', \
                (name, _read(home, name))
            output = _run_script(home)
            assert 'PATH is already configured in shell files' in output, (name, output)
            assert 'changed by hand' not in output, (name, output)
            assert _blocks(home, name) == 1 + line.count(BLOCK_START), (name, line, output)
    return True


def test_folder_on_path_once():
    """After one run and after two, every startup file the script writes puts ~/.local/bin
    on PATH exactly once in each shell that reads it, also when the file already has the
    user's own line, for HOMEs with spaces, brackets and other odd characters."""
    own_lines = ['', MANUAL_LINE + '\n', 'PATH=$PATH:~/.local/bin\n']
    with _Parent() as parent:
        for number, home_name in enumerate(HOME_NAMES):
            own_line = own_lines[number % len(own_lines)]
            home = parent.home(home_name)
            for name in ALWAYS_FILES:
                _write(home, name, '# ' + name + '\n' + own_line)
            for run in [1, 2]:
                _run_script(home)
                for name in ALWAYS_FILES:
                    assert _blocks(home, name) == 1, (home_name, name, run)
                    for command in _shell_commands(name):
                        count = _path_entries(home, command)
                        assert count == 1, (home_name, name, run, command[0], count)
    return True


def test_crlf_and_no_final_newline():
    """A file without a final newline gets its last line ended before the block, so that
    line stays whole; a CRLF file gets the block with plain line ends; bash and dash still
    read both and find the folder on PATH once. Shell files that do not exist and are not
    always written (.zshrc, config.fish) are not created, whatever the folder is called."""
    with _Parent() as parent:
        home = parent.home('profile-user')
        _write(home, '.profile', '# profile\nexport EDITOR=vi')
        _write(home, '.bashrc', '# bashrc\r\nalias ll="ls -l"\r\n')
        _run_script(home)
        assert _read(home, '.profile') == '# profile\nexport EDITOR=vi\n' + SH_BLOCK + '\n'
        assert _read(home, '.bashrc') == ('# bashrc\r\nalias ll="ls -l"\r\n\n'
                                            + SH_BLOCK + '\n')
        for name in ['.profile', '.bashrc']:
            for command in _shell_commands(name):
                assert _path_entries(home, command) == 1, (name, command[0])
        output = _run_script(home)
        assert 'PATH is already configured in shell files' in output, output
        for name in ['.zshrc', FISH_FILE]:
            assert not os.path.lexists(os.path.join(home, name)), name
    return True


def test_old_blocks_updated_in_place():
    """Each block an earlier version wrote is replaced by the current block at the same
    place; the text around it, the permissions and a symlink stay; the run names the file,
    and a second run has nothing to update."""
    cases = [
        ('.profile',    OLD_SH_BLOCK_1,     SH_BLOCK,       0o640,  False),
        ('.bashrc',     OLD_SH_BLOCK_2,     SH_BLOCK,       0o600,  True),
        ('.zshrc',      OLD_SH_BLOCK_2,     SH_BLOCK,       0o644,  False),
        (FISH_FILE,     OLD_FISH_BLOCK_1,   FISH_BLOCK,     0o604,  True),
        (FISH_FILE,     OLD_FISH_BLOCK_2,   FISH_BLOCK,     0o640,  False),
    ]
    with _Parent() as parent:
        for number, (name, old_block, new_block, mode, via_link) in enumerate(cases):
            home = parent.home(HOME_NAMES[number % len(HOME_NAMES)] + '-old-' + str(number))
            before = '# mine, before\nexport EDITOR=vi\n\n'
            after = '\nalias ll="ls -l"\n'
            path = os.path.join(home, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            target = path
            if via_link:
                target = os.path.join(home, 'dotfiles', 'real-' + os.path.basename(name))
                os.makedirs(os.path.dirname(target))
                os.symlink(target, path)
            with open(target, 'w') as file:
                file.write(before + old_block + after)
            os.chmod(target, mode)
            output = _run_script(home)
            assert "Updated the Toshy PATH block in '" + path + "'" in output, (name, output)
            assert _read(home, name) == before + new_block + after, (name, _read(home, name))
            assert os.path.islink(path) is via_link, name
            assert (os.stat(target).st_mode & 0o777) == mode, (name, oct(os.stat(target).st_mode))
            leftovers = _leftovers(os.path.dirname(path)) + _leftovers(os.path.dirname(target))
            assert leftovers == [], (name, leftovers)
            output = _run_script(home)
            assert 'Updated' not in output, (name, output)
            assert _read(home, name) == before + new_block + after, name
    return True


def test_many_old_blocks_noticed():
    """A file with more than 50 old blocks (each takes a few dozen milliseconds to replace)
    gets a notice before the work starts, with the count; 50 get none. Either way the
    first becomes the current block and the others are removed."""
    old = [OLD_SH_BLOCK_1, OLD_SH_BLOCK_2, OLD_SH_BLOCK_1 + '\n# between']
    with _Parent() as parent:
        for count in [50, 51]:
            home = parent.home('many-' + str(count))
            pieces = ['# line ' + str(index) + '\n' + old[index % 3] + '\n'
                        for index in range(count - 1)] + ['# last, irregular\n' + OLD_SH_BLOCK_2]
            _write(home, '.bashrc', '\n'.join(pieces) + '\n')
            output = _run_script(home, timeout=300)
            notice = "Replacing " + str(count) + " old Toshy PATH blocks in '" + \
                os.path.join(home, '.bashrc') + "'..."
            assert (notice in output) is (count > 50), (count, output)
            assert _blocks(home, '.bashrc') == 1, count
            assert _read(home, '.bashrc').count('# line ') == count - 1, count
            assert all(block not in _read(home, '.bashrc') for block in old), count
    return True


def test_hand_edited_block_left():
    """A current block whose marker is there but whose lines were changed is left alone,
    reported once, and counts as present. An old block that is not whole is not ours to
    judge (its first line is an ordinary comment): the file gets the current block."""
    edited = [SH_BLOCK.replace('export PATH ;;', 'export PATH; echo hi ;;'),
                SH_BLOCK.replace(BLOCK_END, '') + '\n# after',
                '# mine\n' + BLOCK_END]
    with _Parent() as parent:
        for number, text in enumerate(edited):
            home = parent.home('edited-' + str(number))
            _write(home, '.bashrc', '# mine\n' + text + '\n')
            output = _run_script(home)
            path = os.path.join(home, '.bashrc')
            message = "The Toshy block in '" + path + "' was changed by hand; leaving it"
            assert output.count(message) == 1, (number, output)
            assert _read(home, '.bashrc') == '# mine\n' + text + '\n', number
        home = parent.home('old-not-whole')
        old_edited = OLD_SH_BLOCK_2.replace('[ -d ', '[ -e ')
        _write(home, '.bashrc', old_edited + '\n')
        output = _run_script(home)
        assert 'changed by hand' not in output, output
        assert _read(home, '.bashrc') == old_edited + '\n\n' + SH_BLOCK + '\n'
    return True


def _cannot_write_lines(output: str, path: str) -> list:
    return [line for line in output.splitlines() if "'" + path + "'" in line]


def test_write_failures_named_once():
    """Each kind of file that cannot be written is named once per run with the reason from
    the failed write (and what it is, for a folder or a link into a missing folder); a file
    that cannot be read is named and left as it is, never appended to blindly; a link
    whose folder exists is written through; when nothing could be written, the line to add
    by hand is shown. Each case runs twice."""
    if os.geteuid() == 0:
        print('SKIP test_write_failures_named_once: root ignores file permissions')
        return True

    def read_only(home):
        _write(home, '.bashrc', '# read-only\n')
        os.chmod(os.path.join(home, '.bashrc'), 0o444)

    def folder(home):
        os.mkdir(os.path.join(home, '.profile'))

    def dangling_without_folder(home):
        os.symlink(os.path.join(home, 'gone', 'bashrc'), os.path.join(home, '.bashrc'))

    cases = [
        ('read-only',               read_only,                  '.bashrc',  'it is read-only; left as it was'),
        ('folder',                  folder,                     '.profile', '(it is a folder)'),
        ('dangling-without-folder', dangling_without_folder,    '.bashrc',
                                        'whose folder does not exist'),
    ]
    with _Parent() as parent:
        for label, setup, name, part in cases:
            home = parent.home(label)
            setup(home)
            path = os.path.join(home, name)
            for run in [1, 2]:
                output = _run_script(home)
                lines = _cannot_write_lines(output, path)
                assert len(lines) == 1, (label, run, output)
                assert lines[0].startswith("Could not write '" + path + "': "), (label, output)
                assert part in lines[0], (label, lines[0])
                assert MANUAL_LINE not in output, (label, output)
        home = parent.home('write-only')
        _write(home, '.bashrc', '# write-only\n')
        os.chmod(os.path.join(home, '.bashrc'), 0o200)
        path = os.path.join(home, '.bashrc')
        for run in [1, 2]:
            output = _run_script(home)
            lines = _cannot_write_lines(output, path)
            assert lines == ["Could not read '" + path + "': Permission denied; leaving it"], \
                (run, output)
            assert os.path.getsize(path) == len('# write-only\n'), run
        home = parent.home('old-block-folder-read-only')
        _write(home, '.bash_profile', '# mine\n\n' + OLD_SH_BLOCK_2 + '\n')
        os.chmod(home, 0o555)
        output = _run_script(home)
        bash_profile = os.path.join(home, '.bash_profile')
        assert ("Could not write '" + bash_profile + "': the folder '" + home + "' is not "
                "writable, which replacing the file needs; left as it was") in output, output
        assert _read(home, '.bash_profile') == '# mine\n\n' + OLD_SH_BLOCK_2 + '\n'
        os.chmod(home, 0o755)
        home = parent.home('dangling-with-folder')
        os.mkdir(os.path.join(home, 'dotfiles'))
        os.symlink(os.path.join(home, 'dotfiles', 'bashrc'), os.path.join(home, '.bashrc'))
        for run in [1, 2]:
            _run_script(home)
            assert os.path.islink(os.path.join(home, '.bashrc')), run
            assert _blocks(home, os.path.join('dotfiles', 'bashrc')) == 1, run
        home = parent.home('all-read-only')
        for name in ALWAYS_FILES:
            _write(home, name, '# ' + name + '\n')
            os.chmod(os.path.join(home, name), 0o444)
        os.chmod(home, 0o555)
        for run in [1, 2]:
            output = _run_script(home)
            assert output.count('Could not write') == len(ALWAYS_FILES), (run, output)
            assert MANUAL_LINE in output, (run, output)
    return True


def test_failure_named_once_with_second_section():
    """Run by hand with the first question declined, the second section asks about each
    profile file and adds the block; one it cannot write is named once."""
    with _Parent() as parent:
        home = parent.home()
        os.mkdir(os.path.join(home, '.bash_profile'))
        output = _run_script(home, None, 'n\ny\ny\n')
        profile = os.path.join(home, '.profile')
        assert "Added the Toshy PATH block to '" + profile + "'" in output, output
        assert output.count("'" + os.path.join(home, '.bash_profile') + "'") == 1, output
        assert _blocks(home, '.profile') == 1, output
    return True


def test_failures_not_repeated_by_second_section():
    """With 'fix', a profile file that cannot be written is named once: the second section
    does not run after the first has dealt with the files."""
    with _Parent() as parent:
        home = parent.home()
        os.mkdir(os.path.join(home, '.profile'))
        output = _run_script(home)
        assert output.count("'" + os.path.join(home, '.profile') + "'") == 1, output
        assert 'Skipped modifying' not in output, output
    return True


def test_large_file_checked_quickly():
    """An 8 MB startup file of near misses (lines like parts of the blocks, never a whole
    marker line), with one line of about 1 MB and one with bytes that are not UTF-8, is
    checked and given its block once, within a generous limit, the rest kept byte for byte."""
    pieces = [BLOCK_START + 'x', 'if [ -d "${HOME}/.local/bin" ]; then', '    case ":${PATH}:" in',
                MANUAL_LINE, '# Add ~/.local/bin to PATH', ' ' + BLOCK_END]
    lines = []
    size = 0
    index = 0
    while size < 8 * 1024 * 1024:
        line = 'fi' if index % 97 == 41 else pieces[index % len(pieces)]
        lines.append(line)
        size += len(line) + 1
        index += 1
    long_line = 'PATH=' + ':'.join(pieces[index % 5] for index in range(40000))
    lines.insert(len(lines) // 3, long_line)
    data = ('\n'.join(lines) + '\n').encode()
    data = data.replace(b'\n' + MANUAL_LINE.encode() + b'\n',
                        b'\n\xff\xfe ' + MANUAL_LINE.encode() + b'\n', 1)
    with _Parent() as parent:
        home = parent.home('my home (v1)+[x].d^')
        with open(os.path.join(home, '.bashrc'), 'wb') as file:
            file.write(data)
        start = time.monotonic()
        output = _run_script(home)
        elapsed = time.monotonic() - start
        assert elapsed < 60, elapsed
        assert "Added the Toshy PATH block to '" + os.path.join(home, '.bashrc') + "'" in output
        with open(os.path.join(home, '.bashrc'), 'rb') as file:
            assert file.read() == data + b'\n' + SH_BLOCK.encode() + b'\n'

        assert 'PATH is already configured' in _run_script(home)
    return True


def _script_tag(variable: str) -> str:
    """A name tag the script sets ('TEMP_TAG' or 'KEPT_TAG'), read from the script itself so
    the tests cannot drift from the names it really makes"""
    with open(BINCOMMANDS_SCRIPT) as file:
        found = re.findall(r"^" + variable + r"='([^']+)'$", file.read(), re.MULTILINE)
    assert len(found) == 1, (variable, found)
    return found[0]


TEMP_TAG = _script_tag('TEMP_TAG')
KEPT_TAG = _script_tag('KEPT_TAG')


def _leftovers(folder: str) -> list:
    """Every file of the script's own in 'folder' (temporary or kept names, by the script's
    own tags); the one check behind each "nothing is left" assertion"""
    if not os.path.isdir(folder):
        return []
    return sorted(entry for entry in os.listdir(folder)
                    if '.' + TEMP_TAG + '.' in entry or '.' + KEPT_TAG + '.' in entry)


def _filler(size: int) -> str:
    """User text of 'size' bytes in irregular lines"""
    words = ['# alias', 'export EDITOR=vi', '# a longer comment line here', 'set -o vi',
                '# x', 'umask 022']
    text = ''
    index = 0
    while len(text) < size:
        text += words[(index * 7 + index // 5) % len(words)] + '\n'
        index += 1
    return text[:size - 1] + '\n'


def test_nul_bytes_left():
    """A file holding a NUL byte and an old block is never rewritten, before or after the
    block: the run says why, twice alike. One with no Toshy text gets the block appended,
    as any file does (appending reads nothing but the file's end)."""
    with _Parent() as parent:
        home = parent.home('nul-append')
        path = os.path.join(home, '.bashrc')
        text = b'export EDITOR=vi\x00\n\xff\xfe invalid\n'
        with open(path, 'wb') as file:
            file.write(text)
        _run_script(home)
        with open(path, 'rb') as file:
            assert file.read() == text + b'\n' + SH_BLOCK.encode() + b'\n'
        for number, text in enumerate([b'a\x00b\n\n' + OLD_SH_BLOCK_2.encode() + b'\n',
                                        OLD_SH_BLOCK_1.encode() + b'\n# x\n\x00\n']):
            home = parent.home('nul-' + str(number))
            path = os.path.join(home, '.bashrc')
            with open(path, 'wb') as file:
                file.write(text)
            for run in [1, 2]:
                output = _run_script(home)
                assert ("'" + path + "' holds NUL bytes and Toshy PATH text, so it is not a text "
                        "file the script can safely change; leaving it") in output, (number, run, output)
                with open(path, 'rb') as file:
                    assert file.read() == text, (number, run)
    return True


def test_special_paths_skipped():
    """A named pipe, or a link to a device, is named with its type and left alone; it is
    never opened, so the run does not wait on the pipe."""
    with _Parent() as parent:
        home = parent.home()
        os.mkfifo(os.path.join(home, '.bashrc'))
        os.symlink('/dev/null', os.path.join(home, '.profile'))
        for run in [1, 2]:
            output = _run_script(home, timeout=30)
            for name, kind in [('.bashrc', 'a named pipe'), ('.profile', 'a character device')]:
                message = "'" + os.path.join(home, name) + "' is " + kind + ", not a regular file; leaving it"
                assert output.count(message) == 1, (run, name, output)
            assert 'Added the Toshy PATH block to' in output if run == 1 else True, output
        assert os.path.islink(os.path.join(home, '.profile'))
    return True


def test_old_blocks_across_kinds():
    """The old fish block, which an earlier version wrote into sh files when the HOME path
    held 'fish', is replaced by the sh block there; an old sh block in config.fish is
    replaced by the fish block."""
    with _Parent() as parent:
        home = parent.home('starfish')
        _write(home, '.bashrc', '# mine\n\n' + OLD_FISH_BLOCK_1 + '\n')
        _write(home, '.zprofile', OLD_FISH_BLOCK_1 + '\nexport EDITOR=vi\n')
        _write(home, FISH_FILE, '# fish\n\n' + OLD_SH_BLOCK_1 + '\n')
        output = _run_script(home)
        for name in ['.bashrc', '.zprofile', FISH_FILE]:
            assert "Updated the Toshy PATH block in '" + os.path.join(home, name) + "'" in output
        assert _read(home, '.bashrc') == '# mine\n\n' + SH_BLOCK + '\n'
        assert _read(home, '.zprofile') == SH_BLOCK + '\nexport EDITOR=vi\n'
        assert _read(home, FISH_FILE) == '# fish\n\n' + FISH_BLOCK + '\n'
    return True


def test_bash_login_files():
    """.bash_profile and .bash_login are written only when they exist, so the file a bash
    login shell reads (the first of .bash_profile, .bash_login and .profile) stays the same;
    .profile is created when missing. Sourcing the file bash reads puts the folder on PATH
    once."""
    order = ['.bash_profile', '.bash_login', '.profile']
    combinations = [[], ['.profile'], ['.bash_login'], ['.bash_profile'],
                    ['.bash_login', '.profile'], ['.bash_profile', '.profile'],
                    ['.bash_profile', '.bash_login'], order]
    with _Parent() as parent:
        for number, present in enumerate(combinations):
            home = parent.home('login-' + str(number))
            for name in present:
                _write(home, name, '# ' + name + ' of the user\n')
            read_before = [name for name in order if name in present][:1]
            _run_script(home)
            exist_after = [name for name in order if os.path.exists(os.path.join(home, name))]
            assert set(exist_after) == set(present) | {'.profile'}, (present, exist_after)
            read_after = exist_after[0]
            assert read_before in ([], [read_after]), (present, read_after)
            command = ['bash', '-c', '. "$HOME/' + read_after + '"; printf %s "$PATH"']
            assert _path_entries(home, command) == 1, (present, read_after)
            for name in present:
                assert _blocks(home, name) == 1, (present, name)
    return True


def _stand_ins(parent_path: str, script: str) -> str:
    """A folder of stand-ins for cp, cat, tail, dd, mv, ln and ls: the one named in
    TOSHY_TEST_PAUSE_AT writes a mark file and waits, so the test can stop the run there;
    the one named in TOSHY_TEST_CHANGE_AT first appends a line to TOSHY_TEST_CHANGE_FILE (a
    second program writing the file meanwhile). The shell lines in 'script' (with TOOL for
    the tool's name) run first, for every call; then the script's trial of 'mv --exchange'
    on its own two files runs the real tool, as does everything else."""
    folder = os.path.join(parent_path, 'stand-ins-' + str(len(os.listdir(parent_path))))
    os.makedirs(folder)
    for tool in ['cp', 'cat', 'tail', 'dd', 'mv', 'ln', 'ls']:
        with open(os.path.join(folder, tool), 'w') as file:
            file.write('#!/bin/sh\n'
                        + script.replace('TOOL', tool) +
                        'case "$*" in *.' + TEMP_TAG + '.probe.*)\n'
                        '    exec /usr/bin/env PATH=/usr/bin:/bin ' + tool + ' "$@" ;; esac\n'
                        'if [ "${TOSHY_TEST_PAUSE_AT:-}" = "' + tool + '" ]; then\n'
                        '    : > "${TOSHY_TEST_MARK}"; sleep 60\n'
                        'fi\n'
                        'if [ "${TOSHY_TEST_CHANGE_AT:-}" = "' + tool + '" ] &&\n'
                        '        [ ! -e "${TOSHY_TEST_CHANGE_FILE}-changed" ]; then\n'
                        '    case "$*" in *"${TOSHY_TEST_CHANGE_FILE}"*)\n'
                        '        : > "${TOSHY_TEST_CHANGE_FILE}-changed"\n'
                        '        echo "# written by another program" >> "${TOSHY_TEST_CHANGE_FILE}" ;;\n'
                        '    esac\n'
                        'fi\n'
                        'exec /usr/bin/env -u TOSHY_TEST_PAUSE_AT PATH=/usr/bin:/bin ' + tool + ' "$@"\n')
        os.chmod(os.path.join(folder, tool), 0o755)
    return folder + ':'


# A stand-in 'mv' snippet for _stand_ins() that rejects '--exchange' the way an mv without
# it does (busybox, BSD, coreutils before 9.5), so the script takes its other path
NO_EXCHANGE = ('if [ "TOOL" = mv ]; then\n'
                '    case " $* " in *" --exchange "*)\n'
                '        echo "mv: unrecognized option \'--exchange\'" >&2; exit 1 ;; esac\n'
                'fi\n')
# The two ways the script replaces a file: (name, stand-in snippet)
REPLACE_PATHS = [('exchange', ''), ('rename', NO_EXCHANGE)]


def _exchange_on_host() -> bool:
    """Whether this system's mv has a working --exchange (the exchange path is tested only
    where it exists)"""
    folder = tempfile.mkdtemp()
    try:
        for name in ['one', 'two']:
            with open(os.path.join(folder, name), 'w') as file:
                file.write(name)
        result = subprocess.run(['mv', '--exchange', '--no-target-directory', '--',
                                    os.path.join(folder, 'one'), os.path.join(folder, 'two')],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(os.path.join(folder, 'one')) as file:
            return result.returncode == 0 and file.read() == 'two'
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _run_until_mark(home: str, first_path: str, pause_at: str, signal_number: int) -> bool:
    """Runs the script until the stand-in 'pause_at' is reached, then sends the signal to
    the whole run; returns whether the mark was reached"""
    mark = os.path.join(os.path.dirname(home), 'mark-' + pause_at)
    if os.path.exists(mark):
        os.remove(mark)
    tmp = os.path.join(os.path.dirname(home), 'tmp')
    os.makedirs(tmp, exist_ok=True)
    env = {'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash', 'PATH': first_path + '/usr/bin:/bin',
            'TMPDIR': tmp, 'TOSHY_INSTALLER_PATH_STATE': 'fix',
            'TOSHY_TEST_PAUSE_AT': pause_at, 'TOSHY_TEST_MARK': mark}
    process = subprocess.Popen(['bash', BINCOMMANDS_SCRIPT], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    deadline = time.monotonic() + 30
    while not os.path.exists(mark) and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    reached = os.path.exists(mark)
    try:
        os.killpg(process.pid, signal_number)
    except ProcessLookupError:
        pass
    process.communicate(timeout=30)
    return reached


def _temp_files(home: str) -> list:
    return sorted(entry for entry in os.listdir(home) if '.' + TEMP_TAG + '.' in entry)


def test_stopped_at_each_stage():
    """A run killed (SIGKILL) or stopped (SIGTERM) at each stage of a write leaves the file
    byte for byte as it was: just before the append (a file with no block), or, replacing an
    old block, copying it, building the new text, flushing, or just before the rename (on the rename path too, which holds a second name for the old file there). After
    SIGKILL the next run removes the temporary files left behind and adds or updates the
    block; after SIGTERM nothing is left behind. A later run finds one block."""
    rows = [
        ('cp',   signal.SIGKILL, _filler(300) + OLD_SH_BLOCK_2 + '\n'),
        ('dd',   signal.SIGKILL, _filler(250) + 'export EDITOR=vi'),
        ('tail', signal.SIGKILL, _filler(200) + '\n' + OLD_SH_BLOCK_2 + '\n' + _filler(90)),
        ('dd',   signal.SIGTERM, _filler(310)),
        ('mv',   signal.SIGKILL, '# crlf\r\n' + _filler(120) + '\n' + OLD_SH_BLOCK_1 + '\n'),
        ('mv',   signal.SIGTERM, OLD_SH_BLOCK_1 + '\n' + _filler(280)),
        ('dd',   signal.SIGKILL, '# old fish\n\n' + OLD_FISH_BLOCK_1 + '\n# end\n'),
    ]
    # Just before the rename, the rename path also holds a second name for the old file
    rows = [row + ('',) for row in rows] + [
        ('mv',   signal.SIGKILL, _filler(150) + '\n' + OLD_SH_BLOCK_2 + '\n', NO_EXCHANGE),
        ('mv',   signal.SIGTERM, OLD_SH_BLOCK_1 + '\n' + _filler(260), NO_EXCHANGE),
    ]
    with _Parent() as parent:
        for number, (stage, signal_number, text, snippet) in enumerate(rows):
            home = parent.home('stage-' + str(number))
            for name in CREATED_FILES:
                _write(home, name, text)
            stand_ins = _stand_ins(parent.path, snippet)
            assert _run_until_mark(home, stand_ins, stage, signal_number), (number, stage)
            assert _read(home, '.profile') == text, (number, stage)
            left = _temp_files(home)
            if signal_number == signal.SIGTERM:
                assert left == [], (number, left)
            output = _run_script(home)
            for entry in left:
                assert ("Removed '" + os.path.join(home, entry) + "', left by an earlier run "
                        "that was stopped") in output, (number, entry, output)
            assert _leftovers(home) == [], (number, _temp_files(home))
            for name in CREATED_FILES:
                assert _blocks(home, name) == 1, (number, name)
                assert '[[' not in _read(home, name), (number, name)
            assert 'PATH is already configured' in _run_script(home), number
    return True


def test_size_limit_leaves_file():
    """When the new text cannot be written in full (here 'ulimit -f', as on a full disk),
    the file is left byte for byte as it was, no temporary file stays, and a later run with
    room adds the block."""
    with _Parent() as parent:
        home = parent.home('profile-user')
        user_text = _filler(1000)
        _write(home, '.bashrc', user_text)
        output = _run_script(home, file_limit_blocks=1)
        path = os.path.join(home, '.bashrc')
        lines = _cannot_write_lines(output, path)
        assert lines == ["Could not write '" + path + "': File too large; left as it was"], output
        assert _read(home, '.bashrc') == user_text
        assert _leftovers(home) == [], _temp_files(home)
        output = _run_script(home)
        assert "Added the Toshy PATH block to '" + path + "'" in output, output
        assert _read(home, '.bashrc') == user_text + '\n' + SH_BLOCK + '\n'
    return True


def test_concurrent_change_detected():
    """A file another program writes while the script replaces its old block (here between
    building the new text and the rename) is left with that program's change, and the run
    says so; a later run replaces the block. A file created by another program while the script
    makes it is not overwritten."""
    with _Parent() as parent:
        for number, (stage, text) in enumerate([('dd', _filler(210) + OLD_SH_BLOCK_1 + '\n'),
                                                 ('dd', OLD_SH_BLOCK_2 + '\n' + _filler(70)),
                                                 ('cp', '# mine\n' + OLD_SH_BLOCK_2 + '\n' + _filler(150))]):
            home = parent.home('concurrent-' + str(number))
            _write(home, '.bashrc', text)
            path = os.path.join(home, '.bashrc')
            stand_ins = _stand_ins(parent.path, '')
            env_change = 'TOSHY_TEST_CHANGE_AT=' + stage + ' TOSHY_TEST_CHANGE_FILE=' + path
            output = subprocess.run(
                ['env'] + env_change.split() + ['bash', BINCOMMANDS_SCRIPT],
                env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                        'PATH': stand_ins + '/usr/bin:/bin',
                        'TOSHY_INSTALLER_PATH_STATE': 'fix',
                        'TMPDIR': os.path.join(parent.path, 'tmp')},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                timeout=120).stdout
            changed = text + '# written by another program\n'
            if stage == 'cp':
                # The change came before the copy: the copy is what gets the block
                assert _read(home, '.bashrc').endswith('# written by another program\n'), (number, output)
                assert _blocks(home, '.bashrc') == 1, (number, output)
                continue
            assert ("Could not write '" + path + "': it changed while the script was working "
                    "on it; left as it was") in output, (number, output)
            assert _read(home, '.bashrc') == changed, number
            assert _leftovers(home) == [], number
            _run_script(home)
            after = _read(home, '.bashrc')
            assert '# written by another program\n' in after, (number, after)
            assert _blocks(home, '.bashrc') == 1 and '[[' not in after, number
        home = parent.home('created-meanwhile')
        path = os.path.join(home, '.bashrc')
        output = subprocess.run(
            ['env', 'TOSHY_TEST_CHANGE_AT=ln', 'TOSHY_TEST_CHANGE_FILE=' + path,
                'bash', BINCOMMANDS_SCRIPT],
            env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                    'PATH': _stand_ins(parent.path, '') + '/usr/bin:/bin',
                    'TOSHY_INSTALLER_PATH_STATE': 'fix', 'TMPDIR': os.path.join(parent.path, 'tmp')},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
            timeout=120).stdout
        assert ("Could not write '" + path + "': it was created by something else while the "
                "script was working; left as it was") in output, output
        assert _read(home, '.bashrc') == '# written by another program\n'
        assert _leftovers(home) == []
    return True


def test_change_at_rename_caught():
    """Another program writes into the file at the moment the new text replaces it (a
    stand-in 'mv' writes first, then runs). With an exchange, the old file comes back under
    the temporary name; with a rename, the script holds it under a second name. Either way
    the run names the file, keeps the old file under a name the next run does not clear, and
    exits with status 3. On the rename path without hard links the change is lost unseen
    (that one moment is not watched). A run stopped just before the rename leaves no second
    name behind."""
    paths = REPLACE_PATHS if _exchange_on_host() else REPLACE_PATHS[1:]
    cases = [('update-end', _filler(190) + OLD_SH_BLOCK_2 + '\n', 'Updated the Toshy PATH block in'),
             ('update', '# mine\n' + OLD_SH_BLOCK_1 + '\n' + _filler(60),
                'Updated the Toshy PATH block in')]
    with _Parent() as parent:
        for (path_kind, snippet), (name, text, verb) in [(path, case) for path in paths
                                                            for case in cases]:
            name = path_kind + '-' + name
            home = parent.home('rename-' + name)
            _write(home, '.bashrc', text)
            path = os.path.join(home, '.bashrc')
            result = subprocess.run(
                ['env', 'TOSHY_TEST_CHANGE_AT=mv', 'TOSHY_TEST_CHANGE_FILE=' + path,
                    'bash', BINCOMMANDS_SCRIPT],
                env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                        'PATH': _stand_ins(parent.path, snippet) + '/usr/bin:/bin',
                        'TOSHY_INSTALLER_PATH_STATE': 'fix',
                        'TMPDIR': os.path.join(parent.path, 'tmp')},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                timeout=120)
            output = result.stdout
            kept = [entry for entry in os.listdir(home) if '.' + KEPT_TAG + '.' in entry]
            assert result.returncode == 3, (name, output)
            assert len(kept) == 1, (name, os.listdir(home))
            kept_path = os.path.join(home, kept[0])
            assert ("Another program changed '" + path + "' while the script was replacing "
                    "it") in output, (name, output)
            assert "is kept as '" + kept_path + "'; compare the two" in output, (name, output)
            assert verb + " '" + path + "', which needs a look (see above)" in output, output
            assert ("Needs a look: '" + path + "' (another program changed it while it was "
                    "replaced)") in output, (name, output)
            assert _read(home, kept[0]) == text + '# written by another program\n', name
            assert _blocks(home, '.bashrc') == 1, name
            assert 'written by another program' not in _read(home, '.bashrc'), name
            assert os.stat(path).st_nlink == 1 and os.stat(kept_path).st_nlink == 1, name
            assert _leftovers(home) == kept, name
            # The next run finds the block and leaves the kept file alone
            output = _run_script(home)
            assert os.path.exists(kept_path) and 'Removed' not in output, (name, output)
        # Without hard links: the rename goes ahead and the change is not seen
        home = parent.home('rename-no-links')
        text = _filler(170) + OLD_SH_BLOCK_2 + '\n'
        _write(home, '.bashrc', text)
        for name in ['.profile', '.zprofile']:
            _write(home, name, SH_BLOCK + '\n')
        path = os.path.join(home, '.bashrc')
        result = subprocess.run(
            ['env', 'TOSHY_TEST_CHANGE_AT=mv', 'TOSHY_TEST_CHANGE_FILE=' + path,
                'bash', BINCOMMANDS_SCRIPT],
            env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                    'PATH': _stand_ins(parent.path, NO_EXCHANGE
                                        + 'if [ "TOOL" = ln ]; then exit 1; fi\n')
                            + '/usr/bin:/bin',
                    'TOSHY_INSTALLER_PATH_STATE': 'fix', 'TMPDIR': os.path.join(parent.path, 'tmp')},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
            timeout=120)
        assert result.returncode == 0, result.stdout
        assert "Updated the Toshy PATH block in '" + path + "'\n" in result.stdout, result.stdout
        assert 'written by another program' not in _read(home, '.bashrc')
        assert _leftovers(home) == []
        # Stopped just before the replacement: no second name is left on either path
        for path_kind, snippet in paths:
            home = parent.home('rename-stopped-' + path_kind)
            text = _filler(130) + OLD_SH_BLOCK_1 + '\n'
            _write(home, '.bashrc', text)
            assert _run_until_mark(home, _stand_ins(parent.path, snippet), 'mv', signal.SIGTERM)
            path = os.path.join(home, '.bashrc')
            assert _read(home, '.bashrc') == text, path_kind
            assert os.stat(path).st_nlink == 1, path_kind
            assert _leftovers(home) == [], path_kind
    return True


def test_names_leading_to_one_file():
    """Listed names that lead to one file (a symbolic link in either direction, a chain of
    names, a link to a missing file, a hard link) make one file to the script: it is checked
    and written once, with one block, the user's bytes kept, and each further name is
    reported as the same file as the first listed one. A fish config and a POSIX shell file
    that lead to one file are refused with a line naming both. Every run exits with 0."""
    before = '# mine, first\nexport EDITOR=vi\n\n'
    after = '\nalias ll="ls -l"\n'
    old_text = before + OLD_SH_BLOCK_2 + after
    cases = [
        # (link name, target name): the link is a symbolic link to the target
        ('.zprofile', '.profile'), ('.profile', '.zprofile'),
        ('.bash_profile', '.profile'), ('.profile', '.bash_profile'),
        ('.bash_login', '.profile'), ('.zshrc', '.bashrc'), ('.bashrc', '.zshrc'),
    ]
    order = ['.profile', '.bash_profile', '.bash_login', '.bashrc', '.zshrc', '.zprofile']
    with _Parent() as parent:
        for number, (link, target) in enumerate(cases):
            home = parent.home('same-' + str(number))
            _write(home, target, old_text)
            os.symlink(target, os.path.join(home, link))
            output = _run_script(home)
            first, second = sorted([link, target], key=order.index)
            assert ("'" + os.path.join(home, second) + "' is the same file as '"
                    + os.path.join(home, first) + "'") in output, (link, target, output)
            assert 'Could not' not in output and 'changed while' not in output, output
            assert _read(home, target) == before + SH_BLOCK + after, (link, target)
            assert os.path.islink(os.path.join(home, link)), (link, target)
            assert _leftovers(home) == [], (link, target)
            assert 'is the same file' not in _run_script(home), (link, target)
        # Three names for one file, one of them through a chain of two links
        home = parent.home('same-three')
        _write(home, '.profile', old_text)
        os.symlink('.profile', os.path.join(home, '.bash_profile'))
        os.symlink('.bash_profile', os.path.join(home, '.zprofile'))
        output = _run_script(home)
        for name in ['.bash_profile', '.zprofile']:
            assert ("'" + os.path.join(home, name) + "' is the same file as '"
                    + os.path.join(home, '.profile') + "'") in output, output
        assert output.count("Updated the Toshy PATH block in '") == 1, output
        assert _read(home, '.profile') == before + SH_BLOCK + after
        # A link to a missing file, both names created when missing: made once, through it
        home = parent.home('same-dangling')
        os.symlink('.profile', os.path.join(home, '.zprofile'))
        output = _run_script(home)
        assert ("'" + os.path.join(home, '.zprofile') + "' is the same file as '"
                + os.path.join(home, '.profile') + "'") in output, output
        assert _blocks(home, '.profile') == 1 and os.path.islink(os.path.join(home, '.zprofile'))
        # A hard link between two listed names: both names get the new file, still linked,
        # on each way of replacing a file (an exchange where this system has one, a rename)
        for path_kind, snippet in (REPLACE_PATHS if _exchange_on_host() else REPLACE_PATHS[1:]):
            home = parent.home('same-hard-' + path_kind)
            _write(home, '.bashrc', old_text)
            os.link(os.path.join(home, '.bashrc'), os.path.join(home, '.zshrc'))
            output = _run_script(home, first_path=_stand_ins(parent.path, snippet))
            assert ("'" + os.path.join(home, '.zshrc') + "' is the same file as '"
                    + os.path.join(home, '.bashrc') + "'") in output, (path_kind, output)
            assert _read(home, '.bashrc') == before + SH_BLOCK + after, path_kind
            assert _read(home, '.zshrc') == before + SH_BLOCK + after, path_kind
            assert os.path.samefile(os.path.join(home, '.bashrc'), os.path.join(home, '.zshrc'))
            assert os.stat(os.path.join(home, '.bashrc')).st_nlink == 2, path_kind
            assert _leftovers(home) == [], path_kind
        # A fish config and a POSIX shell file that are one file: refused, left as it was
        home = parent.home('same-mixed')
        _write(home, '.bashrc', old_text)
        os.makedirs(os.path.join(home, '.config', 'fish'))
        os.symlink(os.path.join(home, '.bashrc'), os.path.join(home, FISH_FILE))
        output = _run_script(home)
        assert ("'" + os.path.join(home, '.bashrc') + "' and '" + os.path.join(home, FISH_FILE)
                + "' lead to one file, '" + os.path.join(home, '.bashrc') + "', which cannot "
                "hold both a fish block and a POSIX shell block; leaving it") in output, output
        assert _read(home, '.bashrc') == old_text
    return True


def test_dangling_links_follow_create_rule():
    """A link whose target is missing is a missing file to the shells, so the rule for
    missing files decides: .bash_profile and .bash_login as such links are not created
    through (bash -l keeps reading .profile), while .bashrc is created through its link."""
    with _Parent() as parent:
        home = parent.home('dangling')
        _write(home, '.profile', 'export TOSHY_PROFILE_READ=yes\n')
        os.makedirs(os.path.join(home, 'dotfiles'))
        for name in ['.bash_profile', '.bash_login', '.bashrc']:
            os.symlink(os.path.join('dotfiles', name[1:]), os.path.join(home, name))
        output = _run_script(home)
        assert not os.path.exists(os.path.join(home, 'dotfiles', 'bash_profile')), output
        assert not os.path.exists(os.path.join(home, 'dotfiles', 'bash_login')), output
        assert _blocks(home, '.bashrc') == 1 and os.path.islink(os.path.join(home, '.bashrc'))
        assert _blocks(home, '.profile') == 1, output
        result = subprocess.run(['bash', '-l', '-c', 'echo "${TOSHY_PROFILE_READ:-no}"'],
                                env={'HOME': home, 'PATH': '/usr/bin:/bin', 'TERM': 'dumb'},
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                universal_newlines=True, timeout=30)
        assert result.stdout.strip().splitlines()[-1] == 'yes', result.stdout
    return True


def _rename_save(path: str, once: str) -> str:
    """Shell lines that save 'path' the way editors and dotfile managers do (a new file with
    one more line, renamed over it), once"""
    return ('if [ ! -e "' + once + '" ]; then\n'
            '    : > "' + once + '"\n'
            '    /usr/bin/cp -p "' + path + '" "' + path + '.editor-tmp"\n'
            '    echo "# saved by an editor" >> "' + path + '.editor-tmp"\n'
            '    /usr/bin/mv -f "' + path + '.editor-tmp" "' + path + '"\n'
            'fi\n')


def _run_with(home: str, first_path: str) -> 'subprocess.CompletedProcess':
    return subprocess.run(['bash', BINCOMMANDS_SCRIPT],
                            env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                                    'PATH': first_path + '/usr/bin:/bin',
                                    'TOSHY_INSTALLER_PATH_STATE': 'fix',
                                    'TMPDIR': os.path.join(os.path.dirname(home), 'tmp')},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, timeout=120)


def test_rename_save_at_replacement():
    """Another program saves the file by renaming its own new file over it just before the
    script replaces it. With an exchange, its version comes back under the temporary name and
    is kept and named, with status 3. Without one, a save before the last check (here with
    the same bytes, so only the test that the name still leads to the checked file sees it)
    is refused with the file left as the program saved it; a save between that test and the
    rename is the moment the rename path cannot see: the program's version is replaced. That
    last case is asserted as it is, so that a change to it is deliberate. An mv whose
    exchange fails after the probe passed leaves the file as it was."""
    text = _filler(170) + OLD_SH_BLOCK_2 + '\n'
    saved = text + '# saved by an editor\n'
    updated = _filler(170) + SH_BLOCK + '\n'
    with _Parent() as parent:
        if _exchange_on_host():
            home = parent.home('save-exchange')
            _write(home, '.bashrc', text)
            path = os.path.join(home, '.bashrc')
            script = ('if [ "TOOL" = mv ]; then case "$*" in *"--exchange "*" ' + path
                        + '")\n' + _rename_save(path, path + '-once') + ';; esac; fi\n')
            result = _run_with(home, _stand_ins(parent.path, script))
            kept = [entry for entry in os.listdir(home) if '.' + KEPT_TAG + '.' in entry]
            assert result.returncode == 3, result.stdout
            assert len(kept) == 1 and _read(home, kept[0]) == saved, (kept, result.stdout)
            assert _read(home, '.bashrc') == updated
            assert ("is kept as '" + os.path.join(home, kept[0]) + "'") in result.stdout
            assert _temp_files(home) == []
            # The exchange fails after the probe passed: refused, nothing lost
            home = parent.home('save-exchange-fails')
            _write(home, '.bashrc', text)
            path = os.path.join(home, '.bashrc')
            script = ('if [ "TOOL" = mv ]; then case "$*" in *"--exchange "*" ' + path
                        + '")\n    echo "mv: cannot exchange: Operation not supported" >&2;'
                        ' exit 1 ;; esac; fi\n')
            result = _run_with(home, _stand_ins(parent.path, script))
            assert result.returncode == 0, result.stdout
            assert ("Could not write '" + path + "': Operation not supported; left as it was"
                    in result.stdout), result.stdout
            assert _read(home, '.bashrc') == text and _leftovers(home) == []
        # Rename path, saved by rename with the same bytes once the second name is made:
        # the content check passes, and the test that the name still leads to the file
        # checked refuses
        home = parent.home('save-before-test')
        _write(home, '.bashrc', text)
        path = os.path.join(home, '.bashrc')
        inode = os.stat(path).st_ino
        script = (NO_EXCHANGE + 'if [ "TOOL" = ln ]; then case "$*" in "-- ' + path + ' "*)\n'
                    '    /usr/bin/ln "$@"; status=$?\n'
                    '    /usr/bin/cp -p "' + path + '" "' + path + '.editor-tmp"\n'
                    '    /usr/bin/mv -f "' + path + '.editor-tmp" "' + path + '"\n'
                    '    exit "${status}" ;; esac; fi\n')
        result = _run_with(home, _stand_ins(parent.path, script))
        assert result.returncode == 0, result.stdout
        assert ("Could not write '" + path + "': it changed while the script was working on "
                "it; left as it was") in result.stdout, result.stdout
        assert _read(home, '.bashrc') == text and os.stat(path).st_ino != inode
        assert _leftovers(home) == []
        # Rename path, saved between the name test and the rename: not seen (the window)
        home = parent.home('save-in-window')
        _write(home, '.bashrc', text)
        path = os.path.join(home, '.bashrc')
        script = (NO_EXCHANGE + 'if [ "TOOL" = mv ]; then case "$*" in "-f -- "*" ' + path + '")\n'
                    + _rename_save(path, path + '-once') + ';; esac; fi\n')
        result = _run_with(home, _stand_ins(parent.path, script))
        assert os.path.exists(path + '-once'), result.stdout
        assert result.returncode == 0, result.stdout
        assert "Updated the Toshy PATH block in '" + path + "'\n" in result.stdout, result.stdout
        assert _read(home, '.bashrc') == updated
        assert _leftovers(home) == []
    return True


def test_replacement_not_possible():
    """When renaming a new file over the old one would change something the user set up,
    the file is named with the reason and left byte for byte as it was: more than one hard
    link, a folder that is not writable, a read-only file, or a copy that cannot be given the
    same mode (here a stand-in 'cp' that drops it). The line to add by hand is shown when no
    file has the block."""
    if os.geteuid() == 0:
        print('SKIP test_replacement_not_possible: root ignores file permissions')
        return True
    with _Parent() as parent:
        text = _filler(140) + OLD_SH_BLOCK_2 + '\n'

        def hard_links(home):
            os.link(os.path.join(home, '.bashrc'), os.path.join(home, 'bashrc-other-name'))
            return ['it has 2 hard links (a new file would split it from its other names); left as it was'], ''

        def folder_read_only(home):
            os.chmod(home, 0o555)
            return ["the folder '" + home + "' is not writable, which replacing the file needs; left as it was"], ''

        def read_only(home):
            os.chmod(os.path.join(home, '.bashrc'), 0o444)
            return ['it is read-only; left as it was'], ''

        def mode_dropped(home):
            os.chmod(os.path.join(home, '.bashrc'), 0o604)
            script = 'case "$1" in -p) shift ;; esac\n'
            return (['a new file could not be given its mode, owner and group; left as it was'],
                    _stand_ins(parent.path, script))

        for label, setup in [('hard-links', hard_links), ('folder-read-only', folder_read_only),
                                ('read-only', read_only), ('mode-dropped', mode_dropped)]:
            home = parent.home(label)
            for name in CREATED_FILES:
                _write(home, name, text)
            if label != 'folder-read-only':
                for name in ['.profile', '.zprofile']:
                    os.chmod(os.path.join(home, name), 0o444)
            parts, first_path = setup(home)
            path = os.path.join(home, '.bashrc')
            for run in [1, 2]:
                output = _run_script(home, first_path=first_path)
                lines = [line for line in _cannot_write_lines(output, path)
                            if line.startswith('Could not')]
                assert len(lines) == 1, (label, run, output)
                assert lines[0] == "Could not write '" + path + "': " + parts[0], (label, lines)
                assert "The old Toshy PATH block in '" + path + "' was left as it is" in output
                assert _read(home, '.bashrc') == text, (label, run)
                assert MANUAL_LINE in output, (label, run, output)
            os.chmod(home, 0o755)
        # The same setups with no block in the file: the block is appended in place, so the
        # file keeps its links, its mode and its inode
        for label, setup in [('hard-links', hard_links), ('folder-read-only', folder_read_only),
                                ('mode-dropped', mode_dropped)]:
            home = parent.home('append-' + label)
            _write(home, '.bashrc', _filler(140))
            parts, first_path = setup(home)
            path = os.path.join(home, '.bashrc')
            before = os.stat(path)
            output = _run_script(home, first_path=first_path)
            assert "Added the Toshy PATH block to '" + path + "'" in output, (label, output)
            after = os.stat(path)
            assert (after.st_ino, after.st_nlink, after.st_mode) == \
                (before.st_ino, before.st_nlink, before.st_mode), label
            assert _read(home, '.bashrc') == _filler(140) + '\n' + SH_BLOCK + '\n', label
            os.chmod(home, 0o755)
    return True


def test_link_to_other_owners_file():
    """A startup file that is a link to a file owned by another user (here root's
    /etc/hostname) is named with the reason and left alone: a new file would change its
    owner. Skipped when that file is not root's or the test runs as root."""
    target = '/etc/hostname'
    if (os.geteuid() == 0 or not os.path.isfile(target) or os.path.islink(target)
            or os.stat(target).st_uid != 0):
        print('SKIP test_link_to_other_owners_file: needs a root-owned ' + target
                + ' and a test run as another user')
        return True
    with open(target, 'rb') as file:
        before = file.read()
    with _Parent() as parent:
        home = parent.home()
        os.symlink(target, os.path.join(home, '.bashrc'))
        path = os.path.join(home, '.bashrc')
        for run in [1, 2]:
            output = _run_script(home)
            assert _cannot_write_lines(output, path) == [
                "Could not write '" + path + "': it is owned by another user and not writable "
                "by you; left as it was"], (run, output)
            assert os.path.islink(path) and _leftovers(home) == [], run
        with open(target, 'rb') as file:
            assert file.read() == before
    return True


def test_mode_group_and_links_kept():
    """The new file carries the old one's mode and group; a link (relative, absolute, a
    chain of two, or into another filesystem) stays a link and its target gets the block."""
    with _Parent() as parent:
        for number, mode in enumerate([0o600, 0o640, 0o644, 0o664]):
            home = parent.home('mode-' + str(number))
            _write(home, '.bashrc', _filler(100 + number * 13))
            os.chmod(os.path.join(home, '.bashrc'), mode)
            before = os.stat(os.path.join(home, '.bashrc'))
            _run_script(home)
            after = os.stat(os.path.join(home, '.bashrc'))
            assert (after.st_mode & 0o7777, after.st_gid, after.st_uid) == \
                (mode, before.st_gid, before.st_uid), (oct(mode), oct(after.st_mode))
            assert _blocks(home, '.bashrc') == 1
        other_filesystem = [folder for folder in ['/dev/shm', '/run/user/' + str(os.getuid())]
                            if os.path.isdir(folder) and os.access(folder, os.W_OK)
                            and os.stat(folder).st_dev != os.stat(parent.path).st_dev]
        shapes = ['relative', 'absolute', 'chain', 'old-through-link']
        if other_filesystem:
            shapes.append('other-filesystem')
        for shape in shapes:
            home = parent.home('link-' + shape)
            dots = os.path.join(home, 'dotfiles')
            os.makedirs(dots)
            target = os.path.join(dots, 'bashrc')
            if shape == 'other-filesystem':
                dots = tempfile.mkdtemp(prefix='toshy-rcfile-other-fs-', dir=other_filesystem[0])
                target = os.path.join(dots, 'bashrc')
            text = '# ' + shape + '\n' + (OLD_SH_BLOCK_2 + '\n' if shape == 'old-through-link' else '')
            with open(target, 'w') as file:
                file.write(text)
            link = os.path.join(home, '.bashrc')
            if shape == 'relative':
                os.symlink(os.path.join('dotfiles', 'bashrc'), link)
            elif shape == 'chain':
                os.symlink(target, os.path.join(home, 'middle-link'))
                os.symlink('middle-link', link)
            else:
                os.symlink(target, link)
            try:
                for run in [1, 2]:
                    _run_script(home)
                    assert os.path.islink(link), (shape, run)
                    with open(target) as file:
                        content = file.read()
                    assert content.count(BLOCK_START) == 1, (shape, run)
                    assert '[[' not in content, shape
                    assert _leftovers(dots) == []
            finally:
                if shape == 'other-filesystem':
                    shutil.rmtree(dots, ignore_errors=True)
    return True


def test_stale_temp_files_removed():
    """A temporary file a stopped run left beside a startup file is removed by the next
    run, which says so; a link, a folder or a name of another shape is left alone. An empty
    kept-name file (a run stopped between making the name and moving the kept file there)
    is removed too; a kept file with content is the user's and stays."""
    with _Parent() as parent:
        home = parent.home()
        _write(home, '.bashrc', '# mine\n')
        _write(home, '.bashrc.toshy-path.QxW7kp', 'partial')
        _write(home, '.profile.toshy-path.aB3dEf', '')
        os.symlink('/etc/hostname', os.path.join(home, '.bashrc.toshy-path.LinkAb'))
        os.mkdir(os.path.join(home, '.bashrc.toshy-path.Folder'))
        _write(home, '.bashrc.toshy-path.TooLong7', 'x')
        _write(home, '.bashrc.toshy-path.keep', 'x')
        _write(home, '.bashrc.toshy-path.probe.Trial4', 'one')
        _write(home, '.bashrc.' + KEPT_TAG + '.EmptyQ', '')
        _write(home, '.bashrc.' + KEPT_TAG + '.FullRw', '# their version\n')
        output = _run_script(home)
        assert output.count("Removed '" + os.path.join(home, '.bashrc.' + KEPT_TAG + '.EmptyQ')
                            + "', an empty file left by an earlier run") == 1, output
        assert _leftovers(home) == ['.bashrc.toshy-kept.FullRw', '.bashrc.toshy-path.Folder',
                                    '.bashrc.toshy-path.LinkAb', '.bashrc.toshy-path.TooLong7',
                                    '.bashrc.toshy-path.keep'], _leftovers(home)
        for name in ['.bashrc.toshy-path.QxW7kp', '.profile.toshy-path.aB3dEf',
                        '.bashrc.toshy-path.probe.Trial4']:
            assert output.count("Removed '" + os.path.join(home, name) + "'") == 1, (name, output)
        assert _temp_files(home) == ['.bashrc.toshy-path.Folder', '.bashrc.toshy-path.LinkAb',
                                        '.bashrc.toshy-path.TooLong7', '.bashrc.toshy-path.keep']
    return True


# The text base's append left in a .bashrc on a full disk (from a run on a full tmpfs):
# an old block cut off, running to the end of the file
BASE_CUT_OFF = ('\n# Add ~/.local/bin to PATH\n'
                'if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" != *":${HOME}/.loca')

# A user's own block (from a review): its first line is an old block's first line, and
# the 'if' line is the start of an old block's second line
USER_BLOCK = ('# Add ~/.local/bin to PATH\n'
              'if [ -d "${HOME}/.local/bin" ]\n'
              'then\n'
              '    PATH="${HOME}/.local/bin:${PATH}"\n'
              'fi\n')


def test_cut_off_block_repaired():
    """A block starting with the current start marker, cut off partway at the end of a file
    (what a short append leaves), is removed, exactly that tail, and the whole block added;
    dash then reads the file without a word. The start of an old block, at the end or with
    other text after it, is not taken for Toshy's: the file gets the block like any other
    and keeps every line of its own."""
    with _Parent() as parent:
        user_text = _filler(160)
        cases = [('current-cut', user_text + '\n' + SH_BLOCK[:150], user_text + '\n'),
                 ('lines-cut', user_text + '\n' + '\n'.join(SH_BLOCK.split('\n')[:3]) + '\n',
                    user_text + '\n')]
        for label, text, kept in cases:
            home = parent.home(label)
            _write(home, '.profile', text)
            path = os.path.join(home, '.profile')
            output = _run_script(home)
            line = kept.count('\n') + 1
            assert ("Removed the Toshy PATH block cut off partway at the end of '" + path
                    + "' (from line " + str(line) + "), left by a write that was cut short"
                    in output), (label, output)
            assert _read(home, '.profile') == kept + '\n' + SH_BLOCK + '\n', label
            result = subprocess.run(['dash', '-c', '. "$HOME/.profile"; echo "$PATH"'],
                                    env={'HOME': home, 'PATH': '/usr/bin:/bin'},
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    universal_newlines=True)
            assert result.stderr == '' and result.stdout.startswith(home + '/.local/bin:'), \
                (label, result)
            assert 'Removed' not in _run_script(home), label
        user_cases = [('base-cut', user_text + BASE_CUT_OFF + '\n'),
                      ('base-cut-then-text', user_text + BASE_CUT_OFF + '\n# more of mine\n'),
                      ('user-block', '# my settings\n' + USER_BLOCK + 'alias ll="ls -l"\n'),
                      ('own-comment', user_text + '# Add ~/.local/bin to PATH\n')]
        for label, text in user_cases:
            home = parent.home(label)
            _write(home, '.profile', text)
            output = _run_script(home)
            assert 'Removed' not in output and 'cut off' not in output, (label, output)
            assert 'Needs a look' not in output, (label, output)
            assert _read(home, '.profile') == text + '\n' + SH_BLOCK + '\n', (label, output)
            assert 'Added' not in _run_script(home), label
            assert _read(home, '.profile') == text + '\n' + SH_BLOCK + '\n', label
        result = subprocess.run(['dash', '-c', '. "$HOME/.profile"; echo "$PATH"'],
                                env={'HOME': home, 'PATH': '/usr/bin:/bin'},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True)
        assert result.stderr == '' and result.stdout.startswith(home + '/.local/bin:'), result
    return True


def test_path_good_replaces_old_blocks():
    """With ~/.local/bin already on PATH (the installer's 'good', or PATH itself when run by
    hand) no block is added anywhere, but an old block is replaced, with one line per file;
    dash then reads .profile without a word. No blocks, or the current one: nothing written,
    nothing said beyond what was said before."""
    with _Parent() as parent:
        home = parent.home('good-old')
        text = '# mine\n' + OLD_SH_BLOCK_2 + '\n'
        _write(home, '.profile', text)
        _write(home, '.bashrc', '# no block\n')
        output = _run_script(home, path_state='good')
        path = os.path.join(home, '.profile')
        assert output.strip() == "Updated the Toshy PATH block in '" + path + "'", output
        assert _read(home, '.profile') == '# mine\n' + SH_BLOCK + '\n'
        assert _read(home, '.bashrc') == '# no block\n'
        assert not os.path.exists(os.path.join(home, '.zprofile'))
        result = subprocess.run(['dash', '-c', '. "$HOME/.profile"'], env={'HOME': home,
                                    'PATH': '/usr/bin:/bin'}, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True)
        assert result.stderr == '' and result.returncode == 0, result
        for label, content in [('good-none', '# no block\n'),
                                ('good-current', '# mine\n' + SH_BLOCK + '\n')]:
            home = parent.home(label)
            _write(home, '.profile', content)
            output = _run_script(home, path_state='good')
            assert output.strip() == '', (label, output)
            assert _read(home, '.profile') == content
            assert sorted(os.listdir(home)) == ['.local', '.profile'], label
        # Run by hand with the folder on PATH: the line said before, and the update
        home = parent.home('by-hand-old')
        _write(home, '.profile', text)
        result = subprocess.run(['bash', BINCOMMANDS_SCRIPT], env={
                                    'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                                    'PATH': home + '/.local/bin:/usr/bin:/bin',
                                    'TMPDIR': os.path.join(parent.path, 'tmp')},
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)
        output = result.stdout.split('refresh executable hash table.', 1)[-1]
        assert output.strip() == (home + "/.local/bin is already in PATH\nUpdated the Toshy "
                                    "PATH block in '" + os.path.join(home, '.profile') + "'"), output
    return True


def _tool_folder(parent_path: str, hidden: str) -> str:
    """A folder of links to every program in /usr/bin and /bin except 'hidden'"""
    folder = os.path.join(parent_path, 'tools-without-' + hidden)
    os.makedirs(folder)
    for source in ['/usr/bin', '/bin']:
        for name in os.listdir(source):
            target = os.path.join(folder, name)
            if name != hidden and not os.path.lexists(target):
                os.symlink(os.path.join(source, name), target)
    return folder


def test_missing_tool_named():
    """With each tool the script lists hidden from PATH in turn: a tool only replacing needs
    leaves files that need an append or a new file done, and the file with an old block
    named with the tool and its old block left; any other tool leaves every file named with
    it, unchanged. No other reason is given."""
    tools = _script_array('SCRIPT_TOOLS')
    replace_only = _script_array('TOOLS_ONLY_TO_REPLACE')
    bash = shutil.which('bash')
    with _Parent() as parent:
        for tool in tools:
            home = parent.home('without-' + tool)
            old_text = '# mine\n' + OLD_SH_BLOCK_2 + '\n'
            _write(home, '.profile', old_text)
            _write(home, '.bashrc', '# no block\n')
            tool_folder = _tool_folder(parent.path, tool)
            result = subprocess.run([bash, BINCOMMANDS_SCRIPT], env={
                                        'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                                        'PATH': tool_folder,
                                        'TOSHY_INSTALLER_PATH_STATE': 'fix',
                                        'TMPDIR': os.path.join(parent.path, 'tmp')},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, timeout=120)
            output = result.stdout
            profile = os.path.join(home, '.profile')
            for false_reason in ['did not start', 'did not end', 'Could not read',
                                    'changed while', 'did not check out']:
                assert false_reason not in output, (tool, output)
            assert _read(home, '.profile') == old_text, (tool, output)
            if tool in replace_only:
                assert ("Could not check the Toshy PATH text in '" + profile + "': that needs '"
                        + tool + "', not installed; the file was left as it is (an old block in "
                        "it stays as it is)") in output, (tool, output)
                assert _read(home, '.bashrc') == '# no block\n\n' + SH_BLOCK + '\n', tool
                assert _blocks(home, '.zprofile') == 1, tool
                # A second run: the files with the current start marker count as done,
                # without a word; with the folder on PATH only the old block is named
                for path_state in ['fix', 'good']:
                    result = subprocess.run([bash, BINCOMMANDS_SCRIPT], env={
                                                'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                                                'PATH': tool_folder,
                                                'TOSHY_INSTALLER_PATH_STATE': path_state,
                                                'TMPDIR': os.path.join(parent.path, 'tmp')},
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            universal_newlines=True, timeout=120)
                    lines = [line for line in result.stdout.split('\n')
                                if 'Could not' in line or 'could be changed' in line]
                    assert len(lines) == 1 and "'" + profile + "'" in lines[0] \
                        and "'" + tool + "'" in lines[0], (tool, path_state, result.stdout)
                    assert _read(home, '.bashrc') == '# no block\n\n' + SH_BLOCK + '\n', tool
            else:
                for name in ['.profile', '.bashrc']:
                    assert ("Could not write '" + os.path.join(home, name) + "': '" + tool
                            + "' not installed") in output, (tool, name, output)
                assert _read(home, '.bashrc') == '# no block\n', tool
    return True


def _script_array(name: str) -> list:
    """The words of array 'name' as the script defines it"""
    with open(BINCOMMANDS_SCRIPT) as file:
        text = file.read()
    start = text.index('\n' + name + '=(') + len(name) + 3
    return text[start:text.index(')', start)].split()


def test_tool_list_matches_calls():
    """The script's list of tools is the set of programs it runs: every program is run
    through a logging stand-in while the script adds a block, creates a file, replaces an
    old block through a link and checks a file with Toshy text (cat only where the
    exchange is tried and works)."""
    bash = shutil.which('bash')
    with _Parent() as parent:
        folder = os.path.join(parent.path, 'logging-tools')
        os.makedirs(folder)
        log = os.path.join(parent.path, 'tool-log')
        for source in ['/usr/bin', '/bin']:
            for name in os.listdir(source):
                target = os.path.join(folder, name)
                if os.path.lexists(target) or not name.replace('-', '').replace('_', '').replace('.', '').isalnum():
                    continue
                with open(target, 'w') as file:
                    file.write('#!/bin/sh\necho "' + name + '" >> "' + log + '"\nexec "'
                                + os.path.join(source, name) + '" "$@"\n')
                os.chmod(target, 0o755)
        home = parent.home()
        os.makedirs(os.path.join(home, 'dotfiles'))
        _write(home, os.path.join('dotfiles', 'profile'), '# mine\n' + OLD_SH_BLOCK_2 + '\n')
        os.symlink(os.path.join('dotfiles', 'profile'), os.path.join(home, '.profile'))
        _write(home, '.bashrc', '# no block\n')
        _write(home, '.zshrc', '# Add ~/.local/bin to PATH\n')
        result = subprocess.run([bash, BINCOMMANDS_SCRIPT], env={
                                    'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash', 'PATH': folder,
                                    'TOSHY_INSTALLER_PATH_STATE': 'fix',
                                    'TMPDIR': os.path.join(parent.path, 'tmp')},
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, timeout=120)
        assert result.returncode == 0, result.stdout
        with open(log) as file:
            called = set(file.read().split())
        expected = set(_script_array('SCRIPT_TOOLS'))
        if not _exchange_on_host():
            expected.discard('cat')
        assert called == expected, (sorted(called - expected), sorted(expected - called))
    return True


def test_append_cut_short_at_every_offset():
    """Under a file size limit that falls at each byte of the appended text in turn, the
    file ends byte for byte as it was (the part written cut off again, the reason named) or
    with the whole block, never with part of it."""
    full = '\n' + SH_BLOCK + '\n'
    limit = 4096
    with _Parent() as parent:
        for room in range(0, len(full) + 2):
            home = parent.home('room-' + str(room))
            for name in ['.profile', '.zprofile']:
                _write(home, name, SH_BLOCK + '\n')
            text = _filler(limit - room - 40)
            text += '#' * (limit - room - len(text) - 1) + '\n'
            _write(home, '.bashrc', text)
            output = _run_script(home, file_limit_blocks=limit // 1024)
            after = _read(home, '.bashrc')
            if room >= len(full):
                assert after == text + full, room
            else:
                assert after == text, (room, output)
                assert ("Could not write '" + os.path.join(home, '.bashrc') + "': File too "
                        "large; left as it was") in output, (room, output)
    return True


def test_append_keeps_the_file():
    """An append keeps everything about the file: its inode, owner, group, mode, hard links,
    extended attributes and ACL (where the file system has them), and a descriptor another
    program opened before the run still writes into the file."""
    with _Parent() as parent:
        home = parent.home()
        path = os.path.join(home, '.bashrc')
        _write(home, '.bashrc', '# mine\n')
        os.chmod(path, 0o640)
        os.link(path, os.path.join(home, 'other-name'))
        has_xattr = True
        try:
            os.setxattr(path, 'user.toshy_test', b'kept')
        except OSError:
            has_xattr = False
        has_acl = shutil.which('setfacl') is not None and subprocess.run(
            ['setfacl', '-m', 'u:' + str(os.getuid()) + ':rw', path],
            stderr=subprocess.DEVNULL).returncode == 0
        acl_before = subprocess.run(['getfacl', '-c', path], stdout=subprocess.PIPE,
                                    universal_newlines=True).stdout if has_acl else ''
        before = os.stat(path)
        with open(path, 'a') as held:
            output = _run_script(home)
            held.write('# written later through a descriptor opened before the run\n')
        assert "Added the Toshy PATH block to '" + path + "'" in output, output
        after = os.stat(path)
        assert (after.st_ino, after.st_uid, after.st_gid, after.st_mode, after.st_nlink) == \
            (before.st_ino, before.st_uid, before.st_gid, before.st_mode, before.st_nlink)
        if has_xattr:
            assert os.getxattr(path, 'user.toshy_test') == b'kept'
        if has_acl:
            assert subprocess.run(['getfacl', '-c', path], stdout=subprocess.PIPE,
                                    universal_newlines=True).stdout == acl_before
        assert _read(home, '.bashrc') == ('# mine\n\n' + SH_BLOCK + '\n# written later through '
                                            'a descriptor opened before the run\n')
        assert _read(home, 'other-name') == _read(home, '.bashrc')
        print('test_append_keeps_the_file: xattr ' + str(has_xattr) + ', ACL ' + str(has_acl))
    return True


def test_replace_refused_for_group():
    """Replacing an old block where the new file could not get the file's group (a stand-in
    'ls' shows the copy with another group, as for a group the user is not in): refused, the
    group named, the old block left, and the line to use by hand shown for that file."""
    import grp
    with _Parent() as parent:
        home = parent.home()
        text = '# mine\n' + OLD_SH_BLOCK_2 + '\n'
        for name in CREATED_FILES:
            _write(home, name, SH_BLOCK + '\n')
        _write(home, '.bashrc', text)
        path = os.path.join(home, '.bashrc')
        script = ('if [ "TOOL" = ls ] && [ "$1" = "-ln" ]; then case "$*" in *toshy-path*)\n'
                    '    /usr/bin/ls "$@" | /usr/bin/awk \'{ $4 = 99999; print }\'; exit ;; esac; fi\n')
        output = _run_script(home, first_path=_stand_ins(parent.path, script))
        group = grp.getgrgid(os.stat(path).st_gid).gr_name
        assert ("Could not update the Toshy PATH block in '" + path + "': a new file could not "
                "be given its group, '" + group + "' (you are not in it); left as it was"
                in output), output
        assert "The old Toshy PATH block in '" + path + "' was left as it is" in output
        assert MANUAL_LINE in output
        assert _read(home, '.bashrc') == text
    return True


def test_append_checked_and_cut_back():
    """The append counts only when the file is its old bytes followed by exactly the block.
    Stand-in 'dd' programs act at the append (any other 'dd' runs the real one):
    - writes part of the text and fails as a full disk does: the part is cut off again, the
      file is byte for byte as it was, the reason is named, and a later run adds the block;
    - writes part of the text, and the cut-back does not take: named for a look with the
      line where the cut-off text starts (status 3);
    - another program appends a line first: never cut back, named for a look (status 3),
      its line kept;
    - a short write whose bytes are not the start of the text (another program's line):
      never cut back, named for a look, the line kept;
    - writes the text with one byte changed: never cut back, named for a look."""
    with _Parent() as parent:
        text = _filler(120) + 'export EDITOR=vi\n'
        full = '\n' + SH_BLOCK + '\n'
        append_call = 'if [ "TOOL" = dd ] && [ "$1" = "bs=' + str(len(full)) + '" ]; then\n'
        cases = [
            ('short-write', append_call + '    /usr/bin/head -c 57\n'
                '    echo "dd: error writing \'standard output\': No space left on device" >&2\n'
                '    exit 1\nfi\n', 0),
            ('cut-back-fails', append_call + '    /usr/bin/head -c 57\n'
                '    echo "dd: error writing \'standard output\': No space left on device" >&2\n'
                '    exit 1\nfi\n'
                'if [ "TOOL" = dd ] && [ "$1" = "if=/dev/null" ] && [ "$3" = "bs=1" ]; then exit 1; fi\n', 3),
            ('appended-first', append_call + '    echo "# appended by another program"\nfi\n', 3),
            ('foreign-short', append_call + '    echo "# other"\n'
                '    echo "dd: error writing \'standard output\': No space left on device" >&2\n'
                '    exit 1\nfi\n', 3),
            ('changed-byte', append_call + '    /usr/bin/sed "s/PATH/PATx/" | exec /usr/bin/dd "$@"\nfi\n', 3),
        ]
        for label, script, status in cases:
            home = parent.home(label)
            for name in CREATED_FILES:
                _write(home, name, text)
            path = os.path.join(home, '.bashrc')
            result = subprocess.run(['bash', BINCOMMANDS_SCRIPT],
                                    env={'HOME': home, 'USER': 'rcfiletest', 'SHELL': '/bin/bash',
                                            'PATH': _stand_ins(parent.path, script) + '/usr/bin:/bin',
                                            'TOSHY_INSTALLER_PATH_STATE': 'fix',
                                            'TMPDIR': os.path.join(parent.path, 'tmp')},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, timeout=120)
            output = result.stdout
            assert result.returncode == status, (label, output)
            assert "Added the Toshy PATH block to '" + path + "'" not in output, (label, output)
            if label == 'short-write':
                assert ("Could not write '" + path + "': No space left on device; left as it was"
                        in output), output
                assert _read(home, '.bashrc') == text
                assert "Added the Toshy PATH block to '" + path + "'" in _run_script(home)
                assert _read(home, '.bashrc') == text + full
            elif label == 'cut-back-fails':
                lines = text.count('\n')
                assert ("and the part written could not be removed: delete everything after its "
                        "first " + str(len(text)) + " bytes (from line " + str(lines + 1)) in output, output
                assert "Needs a look: '" + path + "' (a cut-off Toshy PATH block is at its end)" in output
                assert _read(home, '.bashrc') == text + full[:57]
            elif label == 'foreign-short':
                assert _read(home, '.bashrc') == text + '# other\n', output
                assert "Needs a look: '" + path + "' (another program wrote to it" in output
            elif label == 'appended-first':
                assert ("Another program wrote to '" + path + "' while the Toshy PATH block was "
                        "being added") in output, output
                assert _read(home, '.bashrc') == text + '# appended by another program\n' + full
                assert "Needs a look: '" + path + "' (another program wrote to it" in output
            else:
                assert _read(home, '.bashrc') == text + '\n'.join(
                    line.replace('PATH', 'PATx', 1) for line in full.split('\n')), label
    return True

def test_wrong_block_or_stretch_refused():
    """The checks around an old block: a stand-in 'tail' that reads one byte too late on a chosen call (the copy of the text
    before an old block, the read-back of the new block, the copy of the text after it).
    Each new text is refused before the rename, and the file is left byte for byte. Last, a
    stand-in 'mv' that renames nothing is caught by the size check after the rename."""
    with _Parent() as parent:
        # Calls of 'tail' on our files during one update: the copy of the text before the
        # block is the first, the read-back of the new block the fifth, and the copy of the
        # text after it the sixth (the checks between them run the real 'tail')
        for call_name, call_number in [('before-stretch', 1), ('new-block', 5),
                                        ('after-stretch', 6)]:
            home = parent.home('starfish-' + call_name)
            text = '# mine, before\nexport EDITOR=vi\n\n' + OLD_SH_BLOCK_2 + '\nalias ll="ls -l"\n'
            _write(home, '.zshrc', text)
            # The files made when missing already hold the block, so only .zshrc is written
            for name in ['.profile', '.bashrc', '.zprofile']:
                _write(home, name, SH_BLOCK + '\n')
            counter = os.path.join(parent.path, 'tail-calls-' + call_name)
            script = ('if [ "TOOL" = tail ]; then\n'
                        '    case "$*" in *toshy-path*)\n'
                        "        echo >> '" + counter + "'\n"
                        "        if [ \"$(/usr/bin/wc -l < '" + counter + "')\" -eq "
                        + str(call_number) + ' ]; then\n'
                        '            from="${2#+}"; shift 2\n'
                        '            exec /usr/bin/tail -c +$((from + 1)) "$@"\n'
                        '        fi ;;\n'
                        '    esac\n'
                        'fi\n')
            output = _run_script(home, first_path=_stand_ins(parent.path, script))
            path = os.path.join(home, '.zshrc')
            assert ("Could not update the Toshy PATH block in '" + path + "': the new text "
                    "did not check out; left as it was") in output, (call_name, output)
            assert _read(home, '.zshrc') == text, call_name
            assert _leftovers(home) == [], call_name
            assert os.path.exists(counter), call_name
        # A stand-in 'mv' that says it renamed the new text but did nothing: the size check
        # after the rename names the file instead of reporting it as added
        home = parent.home('starfish-mv')
        text = _filler(140) + OLD_SH_BLOCK_2 + '\n'
        _write(home, '.bashrc', text)
        script = ('if [ "TOOL" = mv ]; then\n'
                    '    case "$*" in *toshy-path*) exit 0 ;; esac\n'
                    'fi\n')
        output = _run_script(home, first_path=_stand_ins(parent.path, script))
        path = os.path.join(home, '.bashrc')
        assert ("Could not confirm the Toshy PATH block in '" + path + "' after writing it"
                in output), output
        assert "Updated the Toshy PATH block in '" + path not in output, output
        assert _read(home, '.bashrc') == text
        assert _leftovers(home) == []
    return True


def main():
    test_fns = [
        test_no_removal_advice,
        test_user_lines_never_count,
        test_folder_on_path_once,
        test_crlf_and_no_final_newline,
        test_old_blocks_updated_in_place,
        test_many_old_blocks_noticed,
        test_hand_edited_block_left,
        test_write_failures_named_once,
        test_failure_named_once_with_second_section,
        test_failures_not_repeated_by_second_section,
        test_large_file_checked_quickly,
        test_nul_bytes_left,
        test_special_paths_skipped,
        test_old_blocks_across_kinds,
        test_bash_login_files,
        test_stopped_at_each_stage,
        test_size_limit_leaves_file,
        test_concurrent_change_detected,
        test_change_at_rename_caught,
        test_rename_save_at_replacement,
        test_names_leading_to_one_file,
        test_dangling_links_follow_create_rule,
        test_replacement_not_possible,
        test_link_to_other_owners_file,
        test_mode_group_and_links_kept,
        test_stale_temp_files_removed,
        test_append_checked_and_cut_back,
        test_cut_off_block_repaired,
        test_path_good_replaces_old_blocks,
        test_missing_tool_named,
        test_tool_list_matches_calls,
        test_append_cut_short_at_every_offset,
        test_append_keeps_the_file,
        test_replace_refused_for_group,
        test_wrong_block_or_stretch_refused,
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
