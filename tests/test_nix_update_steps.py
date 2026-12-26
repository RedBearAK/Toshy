#!/usr/bin/env python3
"""
tests/test_nix_update_steps.py

Checks the update steps that 'scripts/bin/toshy-reinstall.sh' prints on the Nix route outside
NixOS (a Home Manager runtime link is there): the heading (an error only when the link is not
a link with a usable python), the Toshy folder the steps use ('~/toshy' when it is a git
checkout of Toshy or nothing is there, else the first usable '~/toshy-checkout' folder), the
spelling of the flake update for the Nix version, the revision file the block reads, and that
the printed block, pasted as it is into a shell, runs its commands in order and stops at the
first one that fails, so a later command never runs on the wrong tree.

Each case runs a copy of the script in which '/etc/os-release' names a scratch file (the
script has no override for it; the test fails if the path moves), with HOME, XDG_STATE_HOME
and PATH pointed into the case's scratch folder. The printed block is then run by bash (and by
dash and zsh where they are installed) in that scratch home, with stand-ins first on PATH for
nix, git and home-manager and a stand-in 'setup_toshy.py' in the Toshy folder: each records
its call, the case says which one fails, the stand-in 'home-manager switch' moves the runtime
link to a new runtime whose revision file names the new revision, and the stand-in git clone
makes a folder with a '.git' and a stand-in 'setup_toshy.py'.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261224'

import os
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR     # noqa: E402

REINSTALL_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-reinstall.sh')
OS_RELEASE_PATH = '/etc/os-release'

NEW_REV = 'c4f7b2347f3b0a94ee9cd8da39893849ad924873'
OLD_REV = 'edb0ca5e2915373ec539c216d09c17b9e26e97c2'

BLOCK_INTRO = 'To update, run the commands below.'
LOCAL_CHANGES_TEXT = ('If git refuses the checkout because of local changes in the Toshy folder,\n'
                      "commit or stash them ('git stash') and run the commands again.\n")
NEW_UPDATE_LINE = '    nix flake update toshy --refresh --flake ~/.config/home-manager &&'
OLD_UPDATE_LINE = '    nix flake lock --update-input toshy --refresh ~/.config/home-manager &&'
DEFAULT_REV_WORD = '~/.local/state/toshy/runtime/share/toshy/source-revision'

# os-release contents of distros on this route, varied per case; one without an ID line.
OS_RELEASES = (
    'NAME="SteamOS"\nID=steamos\nID_LIKE=arch\nVERSION_ID=3.9.10\n',
    'NAME="Fedora Linux"\nID=fedora\nVARIANT_ID=kinoite\n',
    'NAME="Some image without an ID line"\n',
    'ID="opensuse-aeon"\nID_LIKE="opensuse suse"\n',
)

STAND_IN_GIT = r'''#!/bin/sh
echo "git $*" >> "$TEST_CALL_LOG"
if [ "$1" = -C ]; then shift 2; fi
case "$1" in
    fetch)    [ "$TEST_FAIL_AT" = fetch ] && { echo "fatal: stand-in fetch failure" >&2; exit 128; }
              exit 0 ;;
    clone)    [ "$TEST_FAIL_AT" = clone ] && { echo "fatal: stand-in clone failure" >&2; exit 128; }
              if [ -e "$3" ]; then
                  echo "fatal: destination path '$3' already exists" >&2; exit 128
              fi
              mkdir -p "$3/.git" && printf '#!/bin/sh\necho "setup $*" >> "$TEST_CALL_LOG"\n' > "$3/setup_toshy.py" \
                  && chmod +x "$3/setup_toshy.py"
              exit $? ;;
    checkout) [ "$TEST_FAIL_AT" = checkout ] && { echo "error: stand-in checkout failure" >&2; exit 1; }
              case "$3" in
                  [0-9a-f]*) [ "${#3}" -eq 40 ] && { echo "checked-out $3" >> "$TEST_CALL_LOG"; exit 0; } ;;
              esac
              echo "fatal: not a commit: '$3'" >&2; exit 128 ;;
esac
exit 2
'''

STAND_IN_NIX = r'''#!/bin/sh
if [ "$1" = --version ]; then
    [ -n "$TEST_NIX_VERSION" ] && printf '%s\n' "$TEST_NIX_VERSION"
    exit 0
fi
echo "nix $*" >> "$TEST_CALL_LOG"
[ "$TEST_FAIL_AT" = nix ] && { echo "error: stand-in nix failure" >&2; exit 1; }
exit 0
'''

STAND_IN_HOME_MANAGER = r'''#!/bin/sh
echo "home-manager $*" >> "$TEST_CALL_LOG"
[ "$TEST_FAIL_AT" = switch ] && { echo "error: stand-in switch failure" >&2; exit 1; }
[ "$TEST_SWITCH_RUNTIME" = none ] || ln -sfn "$TEST_SWITCH_RUNTIME" "$TEST_RUNTIME_LINK"
exit 0
'''

SETUP_STAND_IN = '#!/bin/sh\necho "setup $*" >> "$TEST_CALL_LOG"\n'


def _write_file(file_path, file_text, mode=0o644):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'w') as out_file:
        out_file.write(file_text)
    os.chmod(file_path, mode)


class _Scratch:
    """A scratch home with a runtime link, stand-in tools and a copy of the script."""

    def __init__(self, os_release_idx=0, state_home_kind='unset', nix_version='nix (Nix) 2.31.2'):
        self.os_release_idx = os_release_idx
        self.state_home_kind = state_home_kind
        self.nix_version = nix_version

    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix='toshy-update-steps-')
        self.home = os.path.join(self.path, 'home')
        self.bin = os.path.join(self.path, 'stand-in-bin')
        self.call_log = os.path.join(self.path, 'calls.log')
        os.makedirs(self.home)
        self.state_home = None
        if self.state_home_kind == 'moved':
            self.state_home = os.path.join(self.path, 'state home with space')
            self.link = os.path.join(self.state_home, 'toshy', 'runtime')
        else:
            self.link = os.path.join(self.home, '.local', 'state', 'toshy', 'runtime')
        self.old_runtime = self.runtime('old-toshy-runtime', OLD_REV)
        self.new_runtime = self.runtime('new-toshy-runtime', NEW_REV)
        os.makedirs(os.path.dirname(self.link))
        os.symlink(self.old_runtime, self.link)
        for tool_name, tool_text in (('git', STAND_IN_GIT), ('nix', STAND_IN_NIX),
                                     ('home-manager', STAND_IN_HOME_MANAGER)):
            _write_file(os.path.join(self.bin, tool_name), tool_text, 0o755)
        with open(REINSTALL_PATH) as script_file:
            script_text = script_file.read()
        assert script_text.count(OS_RELEASE_PATH) == 2, (
            f'expected 2 mentions of {OS_RELEASE_PATH!r} in the script: update this test')
        self.os_release = os.path.join(self.path, 'os-release')
        _write_file(self.os_release, OS_RELEASES[self.os_release_idx % len(OS_RELEASES)])
        self.script = os.path.join(self.path, 'toshy-reinstall-copy.sh')
        _write_file(self.script, script_text.replace(OS_RELEASE_PATH, self.os_release), 0o755)
        return self

    def __exit__(self, *exc_info):
        shutil.rmtree(self.path, ignore_errors=True)
        return False

    def runtime(self, store_name, rev_text):
        runtime_dir = os.path.join(self.path, 'nix', 'store', store_name)
        _write_file(os.path.join(runtime_dir, 'bin', 'python'), '#!/bin/sh\nexit 0\n', 0o755)
        if rev_text is not None:
            _write_file(os.path.join(runtime_dir, 'share', 'toshy', 'source-revision'), rev_text)
        return runtime_dir

    def reading_runtime(self, store_name, rev_bytes):
        """A runtime whose 'bin/python' is this Python, so the script can read its revision
        file, which holds rev_bytes (None: no file). Becomes the one the link leads to."""
        runtime_dir = os.path.join(self.path, 'nix', 'store', store_name)
        os.makedirs(os.path.join(runtime_dir, 'bin'))
        os.symlink(sys.executable, os.path.join(runtime_dir, 'bin', 'python'))
        if rev_bytes is not None:
            rev_path = os.path.join(runtime_dir, 'share', 'toshy', 'source-revision')
            os.makedirs(os.path.dirname(rev_path))
            with open(rev_path, 'wb') as rev_file:
                rev_file.write(rev_bytes)
        os.remove(self.link)
        os.symlink(runtime_dir, self.link)
        self.old_runtime = runtime_dir
        return runtime_dir

    def checkout(self, folder_name):
        folder_path = os.path.join(self.home, folder_name)
        os.makedirs(os.path.join(folder_path, '.git'))
        _write_file(os.path.join(folder_path, 'setup_toshy.py'), SETUP_STAND_IN, 0o755)
        return folder_path

    def env(self, **extra_values):
        env_values = {'HOME': self.home, 'PATH': f'{self.bin}:/usr/bin:/bin', 'LANG': 'C',
                      'TEST_CALL_LOG': self.call_log, 'TEST_NIX_VERSION': self.nix_version,
                      'TEST_RUNTIME_LINK': self.link, 'TEST_SWITCH_RUNTIME': self.new_runtime,
                      'TEST_FAIL_AT': ''}
        if self.state_home is not None:
            env_values['XDG_STATE_HOME'] = self.state_home
        env_values.update(extra_values)
        return env_values

    def print_steps(self):
        """Run the script copy; returns (exit status, output). The script must not call any
        stand-in but 'nix --version' (which logs nothing)."""
        proc = subprocess.run(['bash', self.script], env=self.env(), cwd=self.home, input='y\n',
                              capture_output=True, text=True, timeout=30)
        assert self.calls() == [], f'the script called tools: {self.calls()}'
        return proc.returncode, proc.stdout

    def calls(self):
        if not os.path.exists(self.call_log):
            return []
        with open(self.call_log) as log_file:
            return log_file.read().splitlines()

    def run_block(self, shell_path, block_text, **extra_values):
        if os.path.exists(self.call_log):
            os.remove(self.call_log)
        os.remove(self.link)
        os.symlink(self.old_runtime, self.link)
        proc = subprocess.run([shell_path], input=block_text + '\n', env=self.env(**extra_values),
                              cwd=self.home, capture_output=True, text=True, timeout=30)
        return proc, self.calls()


def _block_lines(output_text):
    """The indented lines of the block after the intro paragraph, as printed."""
    output_lines = output_text.splitlines()
    intro_idx = next(line_idx for line_idx, line in enumerate(output_lines)
                     if line.startswith(BLOCK_INTRO))
    start_idx = next(line_idx for line_idx in range(intro_idx, len(output_lines))
                     if output_lines[line_idx].startswith('    '))
    end_idx = output_lines.index('', start_idx)
    return output_lines[start_idx:end_idx]


def _expected_block(update_line, folder_word, folder_action, rev_word=DEFAULT_REV_WORD):
    if folder_action == 'fetch':
        folder_line = f'    git -C {folder_word} fetch origin &&'
    else:
        folder_line = f'    git clone https://github.com/RedBearAK/toshy.git {folder_word} &&'
    return [update_line, folder_line, '    home-manager switch &&', f'    cd {folder_word} &&',
            f'    git checkout --detach "$(cat {rev_word})" &&', '    ./setup_toshy.py nix-install']


def _shells():
    """bash always; dash and zsh (without its startup files) when installed."""
    shell_lst = [shutil.which('bash')]
    if shutil.which('dash'):
        shell_lst.append(shutil.which('dash'))
    return [shell_path for shell_path in shell_lst if shell_path]


# ---- What is printed ----

def test_steps_per_folder_state():
    """'~/toshy' a checkout, absent, a file, a folder that is not a checkout, a dangling
    link; '~/toshy-checkout' a checkout already; a gap after a taken one."""

    def checkout_at_toshy(scratch):
        scratch.checkout('toshy')

    def file_at_toshy(scratch):
        _write_file(os.path.join(scratch.home, 'toshy'), 'not a folder\n')

    def plain_folder_at_toshy(scratch):
        _write_file(os.path.join(scratch.home, 'toshy', 'README.md'), 'unpacked by hand\n')

    def dangling_link_at_toshy(scratch):
        os.symlink(os.path.join(scratch.path, 'gone'), os.path.join(scratch.home, 'toshy'))

    def earlier_checkout_folder(scratch):
        file_at_toshy(scratch)
        scratch.checkout('toshy-checkout')

    def gap_after_taken(scratch):
        plain_folder_at_toshy(scratch)
        _write_file(os.path.join(scratch.home, 'toshy-checkout'), 'a file\n')
        _write_file(os.path.join(scratch.home, 'toshy-checkout-2', '.git', 'HEAD'), 'no setup\n')

    cases = [
        ('checkout at ~/toshy', checkout_at_toshy, '~/toshy', 'fetch'),
        ('nothing at ~/toshy', lambda scratch: None, '~/toshy', 'clone'),
        ('a file at ~/toshy', file_at_toshy, '~/toshy-checkout', 'clone'),
        ('a plain folder at ~/toshy', plain_folder_at_toshy, '~/toshy-checkout', 'clone'),
        ('a dangling link at ~/toshy', dangling_link_at_toshy, '~/toshy-checkout', 'clone'),
        ('~/toshy-checkout from an earlier update', earlier_checkout_folder, '~/toshy-checkout',
         'fetch'),
        ('two taken, a checkout without setup_toshy.py', gap_after_taken, '~/toshy-checkout-3',
         'clone'),
    ]
    for case_idx, (label, build_fn, folder_word, folder_action) in enumerate(cases):
        with _Scratch(os_release_idx=case_idx) as scratch:
            build_fn(scratch)
            exit_status, output_text = scratch.print_steps()
            assert exit_status == 1, (label, exit_status)
            assert _block_lines(output_text) == _expected_block(
                NEW_UPDATE_LINE, folder_word, folder_action), (label, output_text)
            other_text = "There is something at '~/toshy' that is not a git checkout of Toshy"
            assert (other_text in output_text) == (folder_word != '~/toshy'), (label, output_text)
            assert 'ERROR' not in output_text, (label, output_text)
            assert f"Found a Toshy runtime link at '{scratch.link}'" in output_text, label
            assert 'The switch and \'nix-install\' belong together' in output_text, label
            assert ('    ./setup_toshy.py nix-install\n\n' + LOCAL_CHANGES_TEXT) in output_text, (
                label, output_text)
            assert "'./setup_toshy.py install-user-files' instead of 'nix-install'" in output_text
            assert 'git clone https://github.com/RedBearAK/toshy.git\n' not in output_text, label
            assert 'nix flake metadata' not in output_text, label
    return True


def test_every_folder_taken():
    with _Scratch(os_release_idx=2) as scratch:
        _write_file(os.path.join(scratch.home, 'toshy'), 'a file\n')
        for number_word in [''] + [f'-{folder_number}' for folder_number in range(2, 21)]:
            _write_file(os.path.join(scratch.home, f'toshy-checkout{number_word}', 'notes.txt'),
                        'taken\n')
        exit_status, output_text = scratch.print_steps()
        assert exit_status == 1 and BLOCK_INTRO not in output_text, output_text
        assert "are all\ntaken by something that is not a git checkout of Toshy" in output_text
        assert 'home-manager switch &&' not in output_text, output_text
    return True


def test_nix_version_spellings():
    """2.19 and later: the new spelling alone; before 2.19: the old one in the block; an
    unknown version: the new one in the block and the old one in a note after it."""
    cases = [
        ('nix (Nix) 2.31.2', NEW_UPDATE_LINE, False),
        ('nix (Nix) 2.19.0', NEW_UPDATE_LINE, False),
        ('nix (Nix) 2.18.1', OLD_UPDATE_LINE, False),
        ('', NEW_UPDATE_LINE, True),
        ('nix (Lix, like Nix) 2.91.1', NEW_UPDATE_LINE, True),
    ]
    for case_idx, (version_text, update_line, note_expected) in enumerate(cases):
        with _Scratch(os_release_idx=case_idx + 1, nix_version=version_text) as scratch:
            scratch.checkout('toshy')
            _, output_text = scratch.print_steps()
            assert _block_lines(output_text) == _expected_block(update_line, '~/toshy', 'fetch'), (
                version_text, output_text)
            note_text = f'With Nix before 2.19, the first command is spelled:\n{OLD_UPDATE_LINE}\n'
            assert (note_text in output_text) == note_expected, (version_text, output_text)
    return True


def test_revision_file_under_moved_state_home():
    with _Scratch(os_release_idx=3, state_home_kind='moved') as scratch:
        exit_status, output_text = scratch.print_steps()
        rev_path = os.path.join(scratch.link, 'share', 'toshy', 'source-revision')
        quoted_word = subprocess.run(['bash', '-c', 'printf %q "$1"', 'quote', rev_path],
                                     capture_output=True, text=True, timeout=10).stdout
        assert _block_lines(output_text) == _expected_block(NEW_UPDATE_LINE, '~/toshy', 'clone',
                                                            quoted_word), output_text
    return True


def test_error_heading_only_for_a_real_error():
    """A dangling link, a link without python, a real folder: 'ERROR:' heading, same steps."""

    def dangling(scratch):
        os.remove(scratch.link)
        os.symlink(os.path.join(scratch.path, 'collected'), scratch.link)

    def no_python(scratch):
        os.remove(os.path.join(scratch.old_runtime, 'bin', 'python'))

    def real_folder(scratch):
        os.remove(scratch.link)
        _write_file(os.path.join(scratch.link, 'bin', 'python'), '#!/bin/sh\n', 0o755)

    for case_idx, (build_fn, heading_text) in enumerate([
            (dangling, 'ERROR: Found a Toshy runtime link at '),
            (no_python, 'ERROR: Found a Toshy runtime link at '),
            (real_folder, 'ERROR: Found a Toshy runtime folder at ')]):
        with _Scratch(os_release_idx=case_idx) as scratch:
            build_fn(scratch)
            exit_status, output_text = scratch.print_steps()
            assert exit_status == 1 and heading_text in output_text, output_text
            assert _block_lines(output_text) == _expected_block(NEW_UPDATE_LINE, '~/toshy',
                                                                'clone'), output_text
    return True


NO_REVISION_TEXT = 'This runtime was built from a Toshy source that records no revision'


def _no_revision_lines(output_text):
    """The indented command lines of the text for a runtime without a revision."""
    output_lines = output_text.splitlines()
    intro_idx = next(line_idx for line_idx, line in enumerate(output_lines)
                     if line.startswith(NO_REVISION_TEXT))
    start_idx = next(line_idx for line_idx in range(intro_idx, len(output_lines))
                     if output_lines[line_idx].startswith('    '))
    return output_lines[start_idx:output_lines.index('', start_idx)]


def test_runtime_without_a_revision():
    """A current runtime whose file says "unknown" (a 'path:' input, uncommitted changes):
    the update and the switch, then 'nix-install' from that source's own folder, with no
    checkout line and no folder search. A runtime that names a commit, one without the
    file and one with a malformed file get the block."""
    unknown_cases = [
        (b'unknown', 'nix (Nix) 2.31.2', NEW_UPDATE_LINE, False, None),
        (b'unknown\n', 'nix (Nix) 2.18.1', OLD_UPDATE_LINE, False, 'checkout'),
        (b'unknown\r\n', 'nix (Nix) 2.24.9', NEW_UPDATE_LINE, False, 'file'),
        (b'unknown', '', NEW_UPDATE_LINE, True, 'checkout'),
    ]
    for case_idx, (rev_bytes, nix_version, update_line, note_expected,
                   toshy_state) in enumerate(unknown_cases):
        with _Scratch(os_release_idx=case_idx, nix_version=nix_version) as scratch:
            scratch.reading_runtime(f'pathinput{case_idx}-toshy-runtime', rev_bytes)
            if toshy_state == 'checkout':
                scratch.checkout('toshy')
            elif toshy_state == 'file':
                _write_file(os.path.join(scratch.home, 'toshy'), 'not a folder\n')
            exit_status, output_text = scratch.print_steps()
            label = (rev_bytes, nix_version, toshy_state)
            assert exit_status == 1 and NO_REVISION_TEXT in output_text, (label, output_text)
            assert _no_revision_lines(output_text) == [update_line, '    home-manager switch'], (
                label, output_text)
            flat_text = ' '.join(output_text.split())
            assert ("Then run './setup_toshy.py nix-install' from that source's own folder"
                    in flat_text), (label, output_text)
            assert "'./setup_toshy.py install-user-files' there instead" in flat_text, label
            for absent_text in (BLOCK_INTRO, 'git checkout', 'source-revision', 'git clone',
                                'fetch origin', "There is something at '~/toshy'", 'ERROR',
                                'If git refuses the checkout', "'git stash'"):
                assert absent_text not in output_text, (label, absent_text, output_text)
            note_text = f'With Nix before 2.19, the first command is spelled:\n{OLD_UPDATE_LINE}\n'
            assert (note_text in output_text) == note_expected, (label, output_text)
            assert 'To use the normal install instead' in output_text, label
            # The two commands, pasted: in order, and the switch only after the update.
            block_text = '\n'.join(_no_revision_lines(output_text))
            for shell_path in _shells():
                proc, calls = scratch.run_block(shell_path, block_text)
                assert len(calls) == 2 and calls[1] == 'home-manager switch', (shell_path, calls)
                assert proc.returncode == 0, (shell_path, proc.stderr)
                proc, calls = scratch.run_block(shell_path, block_text, TEST_FAIL_AT='nix')
                assert len(calls) == 1 and proc.returncode != 0, (shell_path, calls)
    other_cases = [
        ('a commit', NEW_REV.encode() + b'\n'),
        ('no file', None),
        ('malformed', b'unknown-ish\n'),
    ]
    for case_idx, (label, rev_bytes) in enumerate(other_cases):
        with _Scratch(os_release_idx=case_idx + 1) as scratch:
            scratch.reading_runtime(f'other{case_idx}-toshy-runtime', rev_bytes)
            scratch.checkout('toshy')
            exit_status, output_text = scratch.print_steps()
            assert exit_status == 1 and NO_REVISION_TEXT not in output_text, (label, output_text)
            assert _block_lines(output_text) == _expected_block(NEW_UPDATE_LINE, '~/toshy',
                                                                'fetch'), (label, output_text)
    return True


# ---- The printed block, pasted into a shell ----

def _printed_block(scratch):
    _, output_text = scratch.print_steps()
    return '\n'.join(_block_lines(output_text))


def test_block_runs_in_order_when_all_succeed():
    for case_idx, folder_state in enumerate(('fetch', 'clone', 'fetch')):
        with _Scratch(os_release_idx=case_idx) as scratch:
            if folder_state == 'fetch':
                scratch.checkout('toshy')
            block_text = _printed_block(scratch)
            for shell_path in _shells():
                if folder_state == 'clone' and os.path.exists(os.path.join(scratch.home, 'toshy')):
                    shutil.rmtree(os.path.join(scratch.home, 'toshy'))
                proc, calls = scratch.run_block(shell_path, block_text)
                folder_call = (f'git -C {scratch.home}/toshy fetch origin' if folder_state == 'fetch'
                               else f'git clone https://github.com/RedBearAK/toshy.git '
                                    f'{scratch.home}/toshy')
                assert calls == [
                    'nix flake update toshy --refresh --flake ' f'{scratch.home}/.config/home-manager',
                    folder_call, 'home-manager switch', f'git checkout --detach {NEW_REV}',
                    f'checked-out {NEW_REV}', 'setup nix-install'], (shell_path, calls, proc.stderr)
                assert proc.returncode == 0, (shell_path, proc.stderr)
    return True


def test_block_stops_at_the_first_failure():
    """Each command failing in turn: nothing after it runs. Also the clone over an existing
    '~/toshy' that the old steps ran into, and a switch that leaves a runtime without a
    revision file (the checkout gets no revision and fails)."""
    failure_cases = [
        ('nix', 1),
        ('fetch', 2),
        ('switch', 3),
        ('checkout', 4),
    ]
    with _Scratch(os_release_idx=1) as scratch:
        scratch.checkout('toshy')
        block_text = _printed_block(scratch)
        for shell_path in _shells():
            for fail_at, calls_before_stop in failure_cases:
                proc, calls = scratch.run_block(shell_path, block_text, TEST_FAIL_AT=fail_at)
                assert len(calls) == calls_before_stop, (shell_path, fail_at, calls)
                assert 'setup nix-install' not in calls and proc.returncode != 0, (fail_at, calls)
            no_rev_runtime = scratch.runtime('devbuild-toshy-runtime', None)
            proc, calls = scratch.run_block(shell_path, block_text,
                                            TEST_SWITCH_RUNTIME=no_rev_runtime)
            assert calls[-1] == 'git checkout --detach ' and 'setup nix-install' not in calls, calls
            unknown_runtime = scratch.runtime('pathinput-toshy-runtime', 'unknown')
            proc, calls = scratch.run_block(shell_path, block_text,
                                            TEST_SWITCH_RUNTIME=unknown_runtime)
            assert calls[-1] == 'git checkout --detach unknown', calls
            assert 'setup nix-install' not in calls, calls
            # A switch that did nothing leaves the old runtime: the block checks out its
            # revision, so the folder and the runtime still match.
            proc, calls = scratch.run_block(shell_path, block_text, TEST_SWITCH_RUNTIME='none')
            assert f'checked-out {OLD_REV}' in calls and calls[-1] == 'setup nix-install', calls
    with _Scratch(os_release_idx=2) as scratch:
        block_text = _printed_block(scratch)
        # A '~/toshy' made between the print and the paste: the clone fails, nothing else runs.
        _write_file(os.path.join(scratch.home, 'toshy', 'setup_toshy.py'), SETUP_STAND_IN, 0o755)
        proc, calls = scratch.run_block(shutil.which('bash'), block_text)
        assert len(calls) == 2 and calls[1].startswith('git clone '), calls
        assert proc.returncode != 0 and 'already exists' in proc.stderr, proc.stderr
    return True


def test_block_under_zsh_when_installed():
    zsh_path = shutil.which('zsh')
    if zsh_path is None:
        skip_msg = 'SKIPPED: zsh is not installed; the block was checked under bash and dash only'
        print(skip_msg, file=sys.stderr)
        if 'pytest' in sys.modules:
            sys.modules['pytest'].skip(skip_msg)
        return True
    with _Scratch(os_release_idx=3) as scratch:
        scratch.checkout('toshy')
        block_text = _printed_block(scratch)
        wrapper_path = os.path.join(scratch.path, 'zsh-no-rc')
        _write_file(wrapper_path, f'#!/bin/sh\nexec {zsh_path} -f "$@"\n', 0o755)
        proc, calls = scratch.run_block(wrapper_path, block_text)
        assert calls[-1] == 'setup nix-install' and proc.returncode == 0, (calls, proc.stderr)
        proc, calls = scratch.run_block(wrapper_path, block_text, TEST_FAIL_AT='switch')
        assert calls[-1] == 'home-manager switch' and proc.returncode != 0, calls
    return True


def test_readmes_show_the_printed_block():
    """The block that 'nix/README.md' and 'README.md' show is the one the script prints for a
    checkout at '~/toshy', a current Nix and the default runtime link."""
    with _Scratch(os_release_idx=0) as scratch:
        scratch.checkout('toshy')
        printed_lines = [line[4:] for line in _block_lines(scratch.print_steps()[1])]
    for readme_path in (os.path.join(REPO_DIR, 'nix', 'README.md'),
                        os.path.join(REPO_DIR, 'README.md')):
        with open(readme_path, encoding='utf-8') as readme_file:
            readme_text = readme_file.read()
        assert '\n'.join(printed_lines) + '\n```' in readme_text, (readme_path, printed_lines)
    return True


def main():
    test_fns = [
        test_steps_per_folder_state,
        test_every_folder_taken,
        test_nix_version_spellings,
        test_revision_file_under_moved_state_home,
        test_error_heading_only_for_a_real_error,
        test_runtime_without_a_revision,
        test_block_runs_in_order_when_all_succeed,
        test_block_stops_at_the_first_failure,
        test_block_under_zsh_when_installed,
        test_readmes_show_the_printed_block,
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
