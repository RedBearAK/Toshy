#!/usr/bin/env python3
"""
tests/test_nix_install_revision_check.py

Checks the revision gate of "nix-install" and "install-user-files" in 'setup_toshy.py'
(check_runtime_revision()): before anything is changed, the Toshy revision the runtime was
built from (its 'share/toshy/source-revision' file, written by 'nix/toshy-runtime.nix') is
compared with the commit of the Toshy folder the installer runs from (git HEAD). When both are
known and differ, the command stops, changes nothing, and names both revisions, the runtime and
the commands that bring the folder to the runtime's revision; '--allow-revision-mismatch' turns
the stop into a warning and a line in the closing message. When one side is not known (no git,
a downloaded folder, a runtime without the file, "unknown", a malformed or unreadable file, a
runtime or file outside the Nix store) it says so in one line and goes on. A checkout with
uncommitted changes at the runtime's commit passes.

Every case builds its own scratch folder: a stand-in Nix store (the installer's nix_store_dir
points at it), runtimes in it with a stand-in 'bin/python' and a revision file of the case's
content, a home with the Home Manager link (through a 'home-manager-files' folder, as Home
Manager makes it), and Toshy folders that are real git repositories made with the real git in
the scratch folder (HOME and the git configuration pointed there). The installer's
this_file_dir and this_file_path point at the case's Toshy folder. The steps after the gate,
the environment detection, error(), warn() and safe_shutdown()'s elevation are replaced, so no
case changes anything outside its scratch folder.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261224'

import io
import os
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases

installer = link_cases.installer

# Full commit hashes: the runtime's, an older one, and a SHA-256 one.
RUNTIME_REV = 'c4f7b2347f3b0a94ee9cd8da39893849ad924873'
OLDER_REV = 'edb0ca5e2915373ec539c216d09c17b9e26e97c2'
SHA256_REV = '5b0c2e7f9a1d3c4b6e8f0a2c4e6b8d0f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e0b'

# Steps after the gate; reaching one means the gate let the run through.
STEPS_AFTER_GATE = ('dot_Xmodmap_warning', 'ask_user_files_questions',
                    'ask_barebones_question_early', 'ask_admin_capability',
                    'elevate_privileges', 'install_user_files_steps', 'backup_toshy_config',
                    'install_toshy_files')

NOT_COMPARED_TEXT = 'Revisions not compared: '
REFUSAL_TEXT = 'ERROR: The Toshy runtime and this Toshy folder come from different revisions.'
LOCAL_CHANGES_TEXT = (
    'If git refuses the checkout because of local changes in this folder, commit or\n'
    "stash them ('git stash') and run the commands again.\n")


class _Reached(Exception):
    """Raised by a stubbed step after the gate, to stop the run there."""


class _Scratch:
    """A scratch folder with a stand-in Nix store, a home and room for Toshy folders."""

    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix='toshy-revision-check-')
        self.store = os.path.join(self.path, 'nix', 'store')
        self.home = os.path.join(self.path, 'home')
        os.makedirs(self.store)
        os.makedirs(self.home)
        self.saved = {attr_name: getattr(installer, attr_name)
                      for attr_name in ('nix_store_dir', 'this_file_dir', 'this_file_path',
                                        'tree_revision_timeout_s')}
        installer.nix_store_dir = self.store
        return self

    def __exit__(self, *exc_info):
        for attr_name, attr_value in self.saved.items():
            setattr(installer, attr_name, attr_value)
        for dir_path, dir_names, _file_names in os.walk(self.path):
            for dir_name in dir_names:
                entry_path = os.path.join(dir_path, dir_name)
                if not os.path.islink(entry_path):
                    os.chmod(entry_path, 0o755)
        shutil.rmtree(self.path, ignore_errors=True)
        return False

    def runtime(self, store_name, rev_content=None, rev_kind='file'):
        """A runtime folder in the store with a stand-in 'bin/python' and a revision file:
        rev_kind 'file' (rev_content bytes), 'none' (no file), 'fifo', 'folder',
        'outside-link' (a link to a file outside the store holding rev_content),
        'inside-link' (a link to another store file holding rev_content), 'unreadable'."""
        runtime_dir = os.path.join(self.store, store_name)
        link_cases._make_python(runtime_dir)
        rev_dir = os.path.join(runtime_dir, 'share', 'toshy')
        os.makedirs(rev_dir)
        rev_path = os.path.join(rev_dir, 'source-revision')
        if rev_kind in ('file', 'unreadable'):
            with open(rev_path, 'wb') as rev_file:
                rev_file.write(rev_content)
            if rev_kind == 'unreadable':
                os.chmod(rev_path, 0o000)
        elif rev_kind == 'fifo':
            os.mkfifo(rev_path)
        elif rev_kind == 'folder':
            os.makedirs(rev_path)
        elif rev_kind in ('outside-link', 'inside-link'):
            target_parent = self.path if rev_kind == 'outside-link' else self.store
            target_path = os.path.join(target_parent, f'{store_name}-elsewhere-revision')
            with open(target_path, 'wb') as target_file:
                target_file.write(rev_content)
            os.symlink(target_path, rev_path)
        return runtime_dir

    def hm_link(self, runtime_dir, generation_name='k9kq-home-manager-files'):
        """The Home Manager link at the default place, through a 'home-manager-files' folder
        in the store, as on a real install. Returns the link's path."""
        files_link = os.path.join(self.store, generation_name, '.local', 'state', 'toshy',
                                  'runtime')
        os.makedirs(os.path.dirname(files_link), exist_ok=True)
        if not os.path.lexists(files_link):
            os.symlink(runtime_dir, files_link)
        link_path = os.path.join(self.home, '.local', 'state', 'toshy', 'runtime')
        os.makedirs(os.path.dirname(link_path), exist_ok=True)
        os.symlink(files_link, link_path)
        return link_path

    def git_env(self):
        return {'HOME': self.home, 'PATH': '/usr/bin:/bin', 'LANG': 'C',
                'GIT_CONFIG_GLOBAL': os.path.join(self.path, 'gitconfig'),
                'GIT_CONFIG_NOSYSTEM': '1'}

    def git(self, folder_path, *git_args):
        result = subprocess.run(['git', '-C', folder_path, '-c', 'user.name=Revision Test',
                                 '-c', 'user.email=revision-test@example.invalid', *git_args],
                                env=self.git_env(), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30, check=True)
        return result.stdout.strip()

    def toshy_folder(self, folder_name, commit_count=1, git_repo=True):
        """A Toshy folder with a 'setup_toshy.py', a git repository with commit_count
        commits unless git_repo is False. Points the installer's this_file_dir at it.
        Returns (folder path, HEAD commit or None)."""
        folder_path = os.path.join(self.path, folder_name)
        os.makedirs(folder_path)
        with open(os.path.join(folder_path, 'setup_toshy.py'), 'w') as setup_file:
            setup_file.write('# stand-in\n')
        head_rev = None
        if git_repo:
            self.git(folder_path, 'init', '-q')
            for commit_idx in range(commit_count):
                with open(os.path.join(folder_path, 'notes.txt'), 'a') as notes_file:
                    notes_file.write(f'line {commit_idx} of {folder_name}\n')
                self.git(folder_path, 'add', '-A')
                self.git(folder_path, 'commit', '-q', '-m', f'change {commit_idx}')
            head_rev = self.git(folder_path, 'rev-parse', 'HEAD')
        installer.this_file_dir = os.path.realpath(folder_path)
        installer.this_file_path = os.path.join(installer.this_file_dir, 'setup_toshy.py')
        return folder_path, head_rev


def _run_gate(scratch, runtime_dir, command_name='nix-install', allow=False, distro_id=None,
              given_options=None):
    """check_runtime_revision() on runtime_dir with output captured, with the detected
    distro distro_id (None: not detected yet) and the options given_options. Returns (output
    text, exited, the closing message's line or '')."""
    saved = {attr_name: getattr(installer, attr_name) for attr_name in ('error', 'warn',
                                                                        'env_ctx')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    saved_streams = (sys.stdout, sys.stderr)
    out_stream = io.StringIO()
    exited = False
    try:
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = None
        installer.cnfg.command_name = command_name
        installer.cnfg.allow_revision_mismatch = True if allow else None
        if allow:
            installer.cnfg.given_options = [('--allow-revision-mismatch', None)]
        if given_options is not None:
            installer.cnfg.given_options = list(given_options)
        if distro_id is not None:
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=distro_id)
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        installer.warn = lambda *args, **kwargs: print('(WW)', *args)
        sys.stdout = sys.stderr = out_stream
        try:
            installer.check_runtime_revision(runtime_dir)
        except SystemExit as exit_err:
            exited = True
            assert exit_err.code == 1, exit_err.code
        closing_stream = io.StringIO()
        sys.stdout = closing_stream
        installer.show_revision_mismatch_line('==')
    finally:
        sys.stdout, sys.stderr = saved_streams
        for attr_name, attr_value in saved.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
    return out_stream.getvalue(), exited, closing_stream.getvalue()


def _assert_not_compared(label, output_text, exited, closing_text, reason_text):
    assert not exited, f'{label}: stopped; {output_text!r}'
    assert NOT_COMPARED_TEXT in output_text, f'{label}: no "not compared" line; {output_text!r}'
    flat_text = ' '.join(output_text.split())
    assert reason_text in flat_text, f'{label}: reason {reason_text!r} missing; {output_text!r}'
    assert REFUSAL_TEXT not in output_text and closing_text == '', (label, output_text)
    # One line of reason (wrapped at most onto a few lines), after the section heading.
    reason_part = output_text[output_text.index(NOT_COMPARED_TEXT):]
    assert reason_part.strip().endswith('.') and reason_part.count('\n') <= 4, (
        label, output_text)


# ---- runtime_source_revision(): the runtime's file ----

def test_runtime_file_values_that_name_a_commit():
    """A full hash, with no line end, LF, CRLF or CR, SHA-1 or SHA-256, is read as it is."""
    with _Scratch() as scratch:
        for case_idx, (rev_content, expected_rev) in enumerate([
                (RUNTIME_REV.encode(), RUNTIME_REV),
                (OLDER_REV.encode() + b'\n', OLDER_REV),
                (SHA256_REV.encode() + b'\r\n', SHA256_REV),
                (RUNTIME_REV.encode() + b'\r', RUNTIME_REV)]):
            runtime_dir = scratch.runtime(f'abc{case_idx}-toshy-runtime-main', rev_content)
            assert installer.runtime_source_revision(runtime_dir) == ('rev', expected_rev), (
                rev_content, installer.runtime_source_revision(runtime_dir))
        # Through the two links Home Manager makes.
        link_path = scratch.hm_link(scratch.runtime('linked-toshy-runtime', RUNTIME_REV.encode()))
        assert installer.runtime_source_revision(link_path) == ('rev', RUNTIME_REV)
        # A link inside the store to a store file is followed.
        inside_dir = scratch.runtime('inside-toshy-runtime', OLDER_REV.encode() + b'\n',
                                     rev_kind='inside-link')
        assert installer.runtime_source_revision(inside_dir) == ('rev', OLDER_REV)
    return True


def test_runtime_file_values_that_name_none():
    """Malformed, missing, "unknown", unreadable and out-of-store values give 'unknown' with
    a reason, never a revision."""
    malformed_contents = [
        RUNTIME_REV[:39].encode(),                          # 39 characters
        RUNTIME_REV.encode() + b'0',                        # 41 characters
        RUNTIME_REV[:20].encode() + b'g' + RUNTIME_REV[21:].encode(),     # not hex
        RUNTIME_REV.upper().encode(),                       # upper case
        RUNTIME_REV.encode() + b' extra words\n',           # trailing text
        b'',                                                # empty
        b' ' + OLDER_REV.encode(),                          # leading space
        RUNTIME_REV.encode() + b'\n\n',                     # two line ends
        SHA256_REV[:63].encode(),                           # 63 characters
        b'unknown-ish\n',
        b'\xff' * 101,                                      # past the read limit, not text
    ]
    with _Scratch() as scratch:
        for case_idx, rev_content in enumerate(malformed_contents):
            runtime_dir = scratch.runtime(f'bad{case_idx}-toshy-runtime', rev_content)
            word, detail = installer.runtime_source_revision(runtime_dir)
            assert (word, detail) == ('unknown', "the runtime's revision file holds no commit "
                                                 'hash'), (rev_content, word, detail)
        for unknown_content in (b'unknown', b'unknown\n', b'unknown\r\n'):
            runtime_dir = scratch.runtime(f'dev{len(unknown_content)}-toshy-runtime',
                                          unknown_content)
            word, detail = installer.runtime_source_revision(runtime_dir)
            assert word == 'unknown' and 'without a commit' in detail, (unknown_content, detail)
        cases = [
            (scratch.runtime('old-toshy-runtime', rev_kind='none'), 'records no revision'),
            (scratch.runtime('fifo-toshy-runtime', rev_kind='fifo'), 'not a regular file'),
            (scratch.runtime('folder-toshy-runtime', rev_kind='folder'), 'not a regular file'),
            (scratch.runtime('away-toshy-runtime', RUNTIME_REV.encode(),
                             rev_kind='outside-link'), 'leads out of the Nix store'),
        ]
        if os.geteuid() != 0:
            cases.append((scratch.runtime('locked-toshy-runtime', RUNTIME_REV.encode(),
                                          rev_kind='unreadable'), 'could not be opened'))
        outside_dir = os.path.join(scratch.path, 'dev-build')
        link_cases._make_python(outside_dir)
        os.makedirs(os.path.join(outside_dir, 'share', 'toshy'))
        with open(os.path.join(outside_dir, 'share', 'toshy', 'source-revision'), 'w') as rev_file:
            rev_file.write(RUNTIME_REV)
        cases.append((outside_dir, 'is not in the Nix store'))
        # A store path that only starts like the store ('/nix/store-other') is outside it.
        lookalike_dir = scratch.store + '-other'
        link_cases._make_python(lookalike_dir)
        cases.append((lookalike_dir, 'is not in the Nix store'))
        for runtime_dir, reason_text in cases:
            word, detail = installer.runtime_source_revision(runtime_dir)
            assert word == 'unknown' and reason_text in detail, (runtime_dir, word, detail)
    return True


# ---- tree_source_revision(): this folder's commit ----

def test_tree_revision_cases():
    with _Scratch() as scratch:
        folder_path, head_rev = scratch.toshy_folder('toshy', commit_count=3)
        assert installer.tree_source_revision() == ('rev', head_rev)
        # Uncommitted changes and an untracked file: still HEAD.
        with open(os.path.join(folder_path, 'notes.txt'), 'a') as notes_file:
            notes_file.write('uncommitted\n')
        with open(os.path.join(folder_path, 'untracked.txt'), 'w') as extra_file:
            extra_file.write('new\n')
        assert installer.tree_source_revision() == ('rev', head_rev)
        # GIT_DIR in the environment, naming another repository, is ignored.
        other_path, other_rev = scratch.toshy_folder('other-repo', commit_count=2)
        installer.this_file_dir = os.path.realpath(folder_path)
        saved_environ = dict(os.environ)
        try:
            os.environ['GIT_DIR'] = os.path.join(other_path, '.git')
            os.environ['GIT_WORK_TREE'] = other_path
            assert installer.tree_source_revision() == ('rev', head_rev)
        finally:
            os.environ.clear()
            os.environ.update(saved_environ)
        assert other_rev != head_rev
        # A downloaded folder (no '.git').
        scratch.toshy_folder('Downloads-toshy', git_repo=False)
        word, detail = installer.tree_source_revision()
        assert word == 'unknown' and 'is not a git checkout' in detail, detail
        # A folder inside another repository's tree, without its own '.git' file: not a
        # checkout of its own; with an empty '.git' folder: git finds no commit for it.
        nested_path = os.path.join(folder_path, 'unpacked', 'toshy')
        os.makedirs(nested_path)
        installer.this_file_dir = nested_path
        word, detail = installer.tree_source_revision()
        assert word == 'unknown' and 'is not a git checkout' in detail, detail
        os.makedirs(os.path.join(nested_path, '.git'))
        word, detail = installer.tree_source_revision()
        assert word == 'unknown' and ('not the top' in detail or 'no commit' in detail), detail
        # A repository with no commit yet.
        empty_path, _ = scratch.toshy_folder('fresh-init', git_repo=False)
        scratch.git(empty_path, 'init', '-q')
        word, detail = installer.tree_source_revision()
        assert word == 'unknown' and 'found no commit' in detail, detail
    return True


def _with_stand_in_git(scratch, git_script):
    """Run tree_source_revision() with PATH holding only a stand-in git of git_script."""
    stand_in_bin = os.path.join(scratch.path, 'stand-in-bin')
    os.makedirs(stand_in_bin, exist_ok=True)
    git_path = os.path.join(stand_in_bin, 'git')
    with open(git_path, 'w') as git_file:
        git_file.write('#!/bin/sh\n' + git_script)
    os.chmod(git_path, 0o755)
    saved_path = os.environ.get('PATH')
    try:
        os.environ['PATH'] = stand_in_bin
        return installer.tree_source_revision()
    finally:
        os.environ['PATH'] = saved_path


def test_tree_revision_odd_git_answers():
    """No git, a git that hangs, one that names another top folder, and ones that print a
    hash of the wrong shape: each gives 'unknown' and a reason."""
    with _Scratch() as scratch:
        folder_path, _ = scratch.toshy_folder('toshy')
        real_dir = installer.this_file_dir
        empty_bin = os.path.join(scratch.path, 'empty-bin')
        os.makedirs(empty_bin)
        saved_path = os.environ.get('PATH')
        try:
            os.environ['PATH'] = empty_bin
            word, detail = installer.tree_source_revision()
        finally:
            os.environ['PATH'] = saved_path
        assert (word, detail) == ('unknown', "'git' was not found on the installer's search "
                                             'path'), detail
        installer.tree_revision_timeout_s = 1
        word, detail = _with_stand_in_git(scratch, f"exec '{shutil.which('sleep')}' 20\n")
        assert word == 'unknown' and 'no answer within 1 s' in detail, detail
        for git_script, reason_text in [
                (f"echo '{scratch.path}'\necho {RUNTIME_REV}\n", 'not the top'),
                (f"echo '{real_dir}'\necho {RUNTIME_REV[:39]}\n", 'no full commit hash'),
                (f"echo '{real_dir}'\necho {RUNTIME_REV}0\n", 'no full commit hash'),
                (f"echo '{real_dir}'\necho {RUNTIME_REV.upper()}\n", 'no full commit hash'),
                (f"echo '{real_dir}'\necho {RUNTIME_REV}\necho {OLDER_REV}\n", 'unexpected shape'),
                (f"echo '{real_dir}'\n", 'unexpected shape'),
                ("echo 'relative/top'\n" f'echo {RUNTIME_REV}\n', 'not the top'),
                ('echo fatal >&2\nexit 128\n', 'exit status 128')]:
            word, detail = _with_stand_in_git(scratch, git_script)
            assert word == 'unknown' and reason_text in detail, (git_script, detail)
        word, detail = _with_stand_in_git(scratch, f"echo '{real_dir}'\necho {RUNTIME_REV}\n")
        assert (word, detail) == ('rev', RUNTIME_REV), detail
        assert os.path.isdir(folder_path)
    return True


# ---- check_runtime_revision(): the gate ----

def test_gate_matching_revisions_pass():
    """Same commit: one line naming it, no stop. Also with uncommitted changes, with the link
    through Home Manager's folder, and for "install-user-files"."""
    with _Scratch() as scratch:
        folder_path, head_rev = scratch.toshy_folder('toshy', commit_count=2)
        cases = [
            ('plain', scratch.runtime('aaa-toshy-runtime-main', head_rev.encode()), 'nix-install'),
            ('line end', scratch.runtime('bbb-toshy-runtime-dev_beta',
                                         head_rev.encode() + b'\n'), 'install-user-files'),
            ('through the link', scratch.hm_link(scratch.runtime('ccc-toshy-runtime',
                                                                 head_rev.encode())),
             'nix-install'),
        ]
        for label, runtime_dir, command_name in cases:
            output_text, exited, closing_text = _run_gate(scratch, runtime_dir, command_name)
            assert not exited and closing_text == '', (label, output_text)
            assert f"both at Toshy revision '{head_rev[:12]}'." in output_text, (label, output_text)
            assert REFUSAL_TEXT not in output_text and NOT_COMPARED_TEXT not in output_text
        with open(os.path.join(folder_path, 'notes.txt'), 'w') as notes_file:
            notes_file.write('edited, not committed\n')
        output_text, exited, _ = _run_gate(scratch, cases[0][1])
        assert not exited and f"'{head_rev[:12]}'" in output_text, output_text
    return True


def test_gate_differing_revisions_stop():
    """Different commits: stop with exit 1, both revisions shortened to 12 and quoted, the
    runtime link and its target, the commands with the full hash, the override's name."""
    with _Scratch() as scratch:
        folder_path, head_rev = scratch.toshy_folder('toshy', commit_count=1)
        cases = [
            ('older folder', RUNTIME_REV.encode(), RUNTIME_REV, 'nix-install'),
            ('sha-256 runtime', SHA256_REV.encode() + b'\n', SHA256_REV, 'install-user-files'),
            ('the folder one commit ahead', None, None, 'nix-install'),
        ]
        for case_idx, (label, rev_content, runtime_rev, command_name) in enumerate(cases):
            if rev_content is None:
                runtime_rev = head_rev
                rev_content = head_rev.encode()
                scratch.git(folder_path, 'commit', '-q', '--allow-empty', '-m', 'ahead')
            tree_rev = scratch.git(folder_path, 'rev-parse', 'HEAD')
            runtime_dir = scratch.runtime(f'diff{case_idx}-toshy-runtime', rev_content)
            link_path = scratch.hm_link(runtime_dir, f'gen{case_idx}-home-manager-files')
            before = os.listdir(scratch.home)
            output_text, exited, closing_text = _run_gate(scratch, link_path, command_name)
            assert exited and REFUSAL_TEXT in output_text, (label, output_text)
            assert 'Nothing was changed.' in output_text, (label, output_text)
            assert f"Runtime:      '{runtime_rev[:12]}', '{link_path}'" in output_text, (
                label, output_text)
            assert f"(leads to '{runtime_dir}')" in output_text, (label, output_text)
            assert (f"This folder:  '{tree_rev[:12]}', '{installer.this_file_dir}'"
                    in output_text), (label, output_text)
            expected_block = (f'    cd {installer.shell_word(installer.this_file_dir)} &&\n'
                              '    git fetch origin &&\n'
                              f'    git checkout --detach {runtime_rev} &&\n'
                              f'    {installer.this_file_word()} {command_name}\n')
            assert (expected_block + '\n' + LOCAL_CHANGES_TEXT) in output_text, (
                label, output_text)
            assert "'--allow-revision-mismatch'" in output_text, (label, output_text)
            readme_word = installer.message_path(os.path.join(installer.this_file_dir, 'nix',
                                                              'README.md'))
            assert ('follow the section "Updating or switching branch" of:\n\n'
                    f'    {readme_word}\n') in output_text, (label, output_text)
            assert 'toshy-reinstall' not in output_text, (label, output_text)
            assert closing_text == '', (label, closing_text)
            assert os.listdir(scratch.home) == before
            os.remove(os.path.join(scratch.home, '.local', 'state', 'toshy', 'runtime'))
    return True


def test_gate_override_warns_and_records():
    with _Scratch() as scratch:
        _, head_rev = scratch.toshy_folder('toshy', commit_count=2)
        for case_idx, (rev_content, command_name) in enumerate([
                (OLDER_REV.encode(), 'nix-install'),
                (RUNTIME_REV.encode() + b'\r\n', 'install-user-files'),
                (SHA256_REV.encode(), 'nix-install')]):
            runtime_dir = scratch.runtime(f'over{case_idx}-toshy-runtime', rev_content)
            runtime_rev = rev_content.strip().decode()
            output_text, exited, closing_text = _run_gate(scratch, runtime_dir, command_name,
                                                          allow=True)
            assert not exited and REFUSAL_TEXT not in output_text, output_text
            assert (f"(WW) WARNING: The runtime is at Toshy revision '{runtime_rev[:12]}', "
                    f"this folder at '{head_rev[:12]}'.") in output_text, output_text
            assert closing_text == (f"==  >>  Runtime revision '{runtime_rev[:12]}', user files "
                                    f"of revision '{head_rev[:12]}' (allowed by option).\n"), (
                closing_text)
        # The option with matching revisions: no warning, no closing line.
        runtime_dir = scratch.runtime('same-toshy-runtime', head_rev.encode())
        output_text, exited, closing_text = _run_gate(scratch, runtime_dir, allow=True)
        assert not exited and '(WW)' not in output_text and closing_text == '', output_text
    return True


def test_gate_unknown_sides_go_on():
    """One side not known: one line saying what was not compared, then the run goes on."""
    with _Scratch() as scratch:
        scratch.toshy_folder('toshy')
        runtime_cases = [
            (scratch.runtime('none-toshy-runtime', rev_kind='none'), 'records no revision'),
            (scratch.runtime('unk-toshy-runtime', b'unknown'), 'without a commit'),
            (scratch.runtime('short-toshy-runtime', RUNTIME_REV[:39].encode()),
             'holds no commit hash'),
            (scratch.runtime('long-toshy-runtime', RUNTIME_REV.encode() + b'a'),
             'holds no commit hash'),
            (scratch.runtime('empty-toshy-runtime', b''), 'holds no commit hash'),
            (scratch.runtime('out-toshy-runtime', RUNTIME_REV.encode(), rev_kind='outside-link'),
             'leads out of the Nix store'),
        ]
        if os.geteuid() != 0:
            runtime_cases.append((scratch.runtime('closed-toshy-runtime', RUNTIME_REV.encode(),
                                                  rev_kind='unreadable'), 'could not be opened'))
        for runtime_dir, reason_text in runtime_cases:
            output_text, exited, closing_text = _run_gate(scratch, runtime_dir)
            _assert_not_compared(runtime_dir, output_text, exited, closing_text, reason_text)
        # A downloaded folder with a runtime that names a commit.
        scratch.toshy_folder('toshy-from-download', git_repo=False)
        runtime_dir = scratch.runtime('known-toshy-runtime', RUNTIME_REV.encode())
        output_text, exited, closing_text = _run_gate(scratch, runtime_dir, allow=True)
        _assert_not_compared('download', output_text, exited, closing_text, 'is not a git checkout')
        # No git on PATH.
        scratch.toshy_folder('toshy-again')
        saved_path = os.environ.get('PATH')
        empty_bin = os.path.join(scratch.path, 'no-git-bin')
        os.makedirs(empty_bin)
        try:
            os.environ['PATH'] = empty_bin
            output_text, exited, closing_text = _run_gate(scratch, runtime_dir,
                                                          'install-user-files')
        finally:
            os.environ['PATH'] = saved_path
        _assert_not_compared('no git', output_text, exited, closing_text,
                             "'git' was not found on the installer's search path")
    return True


# ---- The two commands: the gate comes before anything is changed ----

def _run_sequence(scratch, command_name, runtime_dir, allow=False, distro_id='steamos'):
    """Run the command's sequence on the scratch home with every step after the gate
    stubbed and the environment detection naming distro_id. Returns (output text, steps
    reached, exited)."""
    stubbed_names = ('home_dir', 'error', 'warn', 'get_environment_info', 'env_ctx',
                     *STEPS_AFTER_GATE)
    saved_attrs = {attr_name: getattr(installer, attr_name) for attr_name in stubbed_names}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    saved_environ = dict(os.environ)
    saved_streams = (sys.stdout, sys.stderr)
    out_stream = io.StringIO()
    steps_reached = []
    exited = False
    try:
        installer.home_dir = scratch.home
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.priv_elev_cmd = None
        installer.cnfg.toshy_dir_path = os.path.join(scratch.home, '.config', 'toshy')
        installer.cnfg.prep_only = False
        installer.cnfg.command_name = command_name
        installer.cnfg.nix_install = command_name == 'nix-install'
        installer.cnfg.allow_revision_mismatch = True if allow else None
        installer.error = lambda *args, **kwargs: print('(EE)', *args)
        installer.warn = lambda *args, **kwargs: print('(WW)', *args)

        def stand_in_environment_info():
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=distro_id)
        installer.get_environment_info = stand_in_environment_info
        for step_name in STEPS_AFTER_GATE:
            def stand_in_step(*args, step_name=step_name, **kwargs):
                steps_reached.append(step_name)
                raise _Reached(step_name)
            setattr(installer, step_name, stand_in_step)
        for env_name in ('XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(env_name, None)
        if command_name == 'install-user-files':
            os.environ['TOSHY_RUNTIME_DIR'] = runtime_dir
        else:
            scratch.hm_link(runtime_dir, f'{os.path.basename(runtime_dir)}-home-manager-files')
        sys.stdout = sys.stderr = out_stream
        sequence_fn = (installer.run_nix_install_sequence if command_name == 'nix-install'
                       else installer.run_user_files_sequence)
        try:
            sequence_fn(installer.cnfg)
        except SystemExit:
            exited = True
        except _Reached:
            pass
    finally:
        sys.stdout, sys.stderr = saved_streams
        os.environ.clear()
        os.environ.update(saved_environ)
        for attr_name, attr_value in saved_attrs.items():
            setattr(installer, attr_name, attr_value)
        installer.cnfg = saved_cnfg
        default_link = os.path.join(scratch.home, '.local', 'state', 'toshy', 'runtime')
        if os.path.islink(default_link):
            os.remove(default_link)
    return out_stream.getvalue(), steps_reached, exited


def test_sequences_stop_before_their_first_step():
    with _Scratch() as scratch:
        _, head_rev = scratch.toshy_folder('toshy', commit_count=2)
        for case_idx, command_name in enumerate(('nix-install', 'install-user-files',
                                                 'nix-install')):
            differing_dir = scratch.runtime(f'seq{case_idx}-toshy-runtime',
                                            (OLDER_REV, RUNTIME_REV, SHA256_REV)[case_idx].encode())
            output_text, steps_reached, exited = _run_sequence(scratch, command_name,
                                                               differing_dir)
            assert exited and steps_reached == [] and REFUSAL_TEXT in output_text, (
                command_name, steps_reached, output_text)
            assert not os.path.exists(os.path.join(scratch.home, '.config')), command_name
            output_text, steps_reached, exited = _run_sequence(scratch, command_name,
                                                               differing_dir, allow=True)
            assert not exited and steps_reached == ['dot_Xmodmap_warning'], (
                command_name, steps_reached, output_text)
            matching_dir = scratch.runtime(f'seqmatch{case_idx}-toshy-runtime',
                                           head_rev.encode())
            output_text, steps_reached, exited = _run_sequence(scratch, command_name,
                                                               matching_dir)
            assert not exited and steps_reached == ['dot_Xmodmap_warning'], (
                command_name, steps_reached, output_text)
            assert f"both at Toshy revision '{head_rev[:12]}'" in output_text, output_text
    return True


def test_gate_advice_per_distro():
    """The refusal's last command and the README section it names: on NixOS,
    "install-user-files" through 'nix/install-user-files.sh' with the options carried over
    and the "Upgrading" section; elsewhere, and before the distro is detected, the command
    that ran and "Updating or switching branch". The README is the folder's own, by its full
    path; 'toshy-reinstall' is not named."""
    cases = [
        ('install-user-files', 'nixos', [('--barebones-config', None)], 'toshy', 'wrapper',
         'Upgrading'),
        ('install-user-files', 'nixos', [], 'toshy folder with spaces', 'wrapper', 'Upgrading'),
        ('install-user-files', 'fedora', [('--fancy-pants', None)], 'toshy', 'script',
         'Updating or switching branch'),
        ('nix-install', 'steamos', [('--barebones-config', None),
                                    ('--remove-cosmic-compose-key', 'no')], 'toshy-checkout',
         'script', 'Updating or switching branch'),
        ('install-user-files', None, [], 'toshy', 'script', 'Updating or switching branch'),
        ('install-user-files', 'nixos', [('--remove-cosmic-compose-key', 'yes'),
                                         ('--fancy-pants', None)], 'toshy-checkout-2',
         'wrapper', 'Upgrading'),
    ]
    with _Scratch() as scratch:
        for case_idx, (command_name, distro_id, given_options, folder_name, command_kind,
                       section_name) in enumerate(cases):
            scratch.toshy_folder(f'{folder_name}-{case_idx}', commit_count=1 + case_idx % 2)
            runtime_dir = scratch.runtime(f'distro{case_idx}-toshy-runtime',
                                          (OLDER_REV, SHA256_REV, RUNTIME_REV)[case_idx % 3]
                                          .encode())
            output_text, exited, _ = _run_gate(scratch, runtime_dir, command_name,
                                               distro_id=distro_id, given_options=given_options)
            label = (command_name, distro_id, given_options)
            assert exited and REFUSAL_TEXT in output_text, (label, output_text)
            options_text = ''.join(
                ' ' + (option_name if option_value is None else f'{option_name}={option_value}')
                for option_name, option_value in given_options)
            if command_kind == 'wrapper':
                wrapper_path = os.path.join(installer.this_file_dir, 'nix', 'install-user-files.sh')
                last_line = f'    bash {installer.shell_word(wrapper_path)}{options_text}\n'
                assert 'setup_toshy.py install-user-files' not in output_text, (label, output_text)
            else:
                last_line = f'    {installer.this_file_word()} {command_name}{options_text}\n'
                assert 'install-user-files.sh' not in output_text, (label, output_text)
            assert 'git checkout --detach ' in output_text and (
                ' &&\n' + last_line) in output_text, (label, last_line, output_text)
            assert (last_line + '\n' + LOCAL_CHANGES_TEXT) in output_text, (label, output_text)
            readme_word = installer.message_path(os.path.join(installer.this_file_dir, 'nix',
                                                              'README.md'))
            assert (f'follow the section "{section_name}" of:\n\n    {readme_word}\n'
                    in output_text), (label, output_text)
            assert 'toshy-reinstall' not in output_text, (label, output_text)
    return True


def test_wrapper_passes_options_through():
    """'nix/install-user-files.sh' hands every argument to the installer, so the option the
    refusal carries over ('--allow-revision-mismatch' among them) reaches it."""
    wrapper_path = os.path.join(REPO_DIR, 'nix', 'install-user-files.sh')
    with open(wrapper_path) as wrapper_file:
        wrapper_text = wrapper_file.read()
    assert ('exec "${runtime_dir}/bin/python" "$setup_script" install-user-files "$@"'
            in wrapper_text), 'the wrapper no longer passes its arguments through'
    return True


def test_user_files_sequence_on_nixos_names_the_wrapper():
    """Through run_user_files_sequence(): the distro is detected before the gate, so on NixOS
    the refusal names the wrapper; on another distro the script; matching revisions pass."""
    with _Scratch() as scratch:
        _, head_rev = scratch.toshy_folder('toshy', commit_count=2)
        wrapper_word = installer.shell_word(os.path.join(installer.this_file_dir, 'nix',
                                                         'install-user-files.sh'))
        for case_idx, (distro_id, rev_text) in enumerate([
                ('nixos', OLDER_REV), ('arch', RUNTIME_REV), ('nixos', SHA256_REV),
                ('nixos', head_rev)]):
            runtime_dir = scratch.runtime(f'useq{case_idx}-toshy-runtime', rev_text.encode())
            output_text, steps_reached, exited = _run_sequence(
                scratch, 'install-user-files', runtime_dir, distro_id=distro_id)
            if rev_text == head_rev:
                assert not exited and steps_reached == ['dot_Xmodmap_warning'], output_text
                continue
            assert exited and steps_reached == [] and REFUSAL_TEXT in output_text, output_text
            assert (f'    bash {wrapper_word}\n' in output_text) == (distro_id == 'nixos'), (
                distro_id, output_text)
            assert (f'    {installer.this_file_word()} install-user-files\n' in output_text) == (
                distro_id != 'nixos'), (distro_id, output_text)
    return True


def test_gate_sits_before_the_questions_in_both_sequences():
    import inspect
    for sequence_fn in (installer.run_nix_install_sequence, installer.run_user_files_sequence):
        body = inspect.getsource(sequence_fn)
        assert body.count('check_runtime_revision(') == 1, sequence_fn.__name__
        gate_at = body.index('check_runtime_revision(')
        for later_call in ('dot_Xmodmap_warning()', 'ask_user_files_questions()',
                           'install_user_files_steps()'):
            assert gate_at < body.index(later_call), (sequence_fn.__name__, later_call)
    body = inspect.getsource(installer.run_nix_install_sequence)
    assert body.index('check_runtime_revision(') < body.index('ask_admin_capability()')
    assert body.index('check_runtime_revision(') < body.index('elevate_privileges()')
    return True


# ---- The option on the command line ----

def test_option_parsing_and_carry_over():
    saved_argv = list(sys.argv)
    saved = {name: getattr(installer, name)
             for name in ('run_nix_install_sequence', 'run_user_files_sequence',
                          'run_install_sequence')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    seen = []

    class _Stop(Exception):
        pass

    try:
        for name in saved:
            def runner(cnfg, name=name):
                seen.append((name, cnfg.allow_revision_mismatch, list(cnfg.given_options)))
                raise _Stop()
            setattr(installer, name, runner)
        for command_name, given in (('nix-install', ['--allow-revision-mismatch']),
                                    ('install-user-files', ['--allow-revision-mismatch']),
                                    ('nix-install', [])):
            installer.cnfg = installer.InstallerSettings()
            sys.argv = ['setup_toshy.py', command_name] + given
            try:
                installer.main()
            except _Stop:
                pass
        assert [(name, flag) for name, flag, _ in seen] == [
            ('run_nix_install_sequence', True), ('run_user_files_sequence', True),
            ('run_nix_install_sequence', None)], seen
        assert seen[0][2] == [('--allow-revision-mismatch', None)] and seen[2][2] == []
        # 'install' does not take the option.
        installer.cnfg = installer.InstallerSettings()
        sys.argv = ['setup_toshy.py', 'install', '--allow-revision-mismatch']
        err_stream = io.StringIO()
        saved_stderr = sys.stderr
        sys.stderr = err_stream
        try:
            installer.main()
            raise AssertionError('install took the option')
        except SystemExit as exit_err:
            assert exit_err.code == 2, exit_err.code
        finally:
            sys.stderr = saved_stderr
        assert 'unrecognized arguments: --allow-revision-mismatch' in err_stream.getvalue()
        # Advice that names the other of the two commands carries the option; 'install' not.
        installer.cnfg = installer.InstallerSettings()
        installer.cnfg.command_name = 'nix-install'
        installer.cnfg.given_options = [('--barebones-config', None),
                                        ('--allow-revision-mismatch', None)]
        assert installer.given_options_text('install-user-files') == (
            ' --barebones-config --allow-revision-mismatch')
        assert installer.given_options_text('install') == ' --barebones-config'
        assert installer.given_options_text('nix-install') == (
            ' --barebones-config --allow-revision-mismatch')
    finally:
        sys.argv = saved_argv
        for name, value in saved.items():
            setattr(installer, name, value)
        installer.cnfg = saved_cnfg
    return True


def test_option_in_help():
    """'--help' of both commands names the option and what it does."""
    saved_argv = list(sys.argv)
    saved_stdout = sys.stdout
    try:
        for command_name in ('nix-install', 'install-user-files'):
            help_stream = io.StringIO()
            sys.argv = ['setup_toshy.py', command_name, '--help']
            sys.stdout = help_stream
            try:
                installer.main()
                raise AssertionError(f'{command_name} --help did not exit')
            except SystemExit as exit_err:
                assert exit_err.code in (0, None), exit_err.code
            finally:
                sys.stdout = saved_stdout
            flat_text = ' '.join(help_stream.getvalue().split())
            assert '--allow-revision-mismatch' in flat_text, flat_text
            assert 'different Toshy revisions' in flat_text, flat_text
    finally:
        sys.argv = saved_argv
        sys.stdout = saved_stdout
    return True


def main():
    test_fns = [
        test_runtime_file_values_that_name_a_commit,
        test_runtime_file_values_that_name_none,
        test_tree_revision_cases,
        test_tree_revision_odd_git_answers,
        test_gate_matching_revisions_pass,
        test_gate_differing_revisions_stop,
        test_gate_override_warns_and_records,
        test_gate_unknown_sides_go_on,
        test_sequences_stop_before_their_first_step,
        test_gate_advice_per_distro,
        test_wrapper_passes_options_through,
        test_user_files_sequence_on_nixos_names_the_wrapper,
        test_gate_sits_before_the_questions_in_both_sequences,
        test_option_parsing_and_carry_over,
        test_option_in_help,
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
