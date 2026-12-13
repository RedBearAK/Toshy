#!/usr/bin/env python3
"""
tests/test_installer_tmp_dir.py

Tests for where 'setup_toshy.py' keeps its temporary files, separated per user the way
/run/user/<uid> is: this user's own XDG_RUNTIME_DIR is used; one that is not a real folder
owned by this user is not; without it, a folder 'toshy-installer-<uid>' with mode 700 is
made under the shared temporary root; when that name is taken (another owner, a looser mode,
a symlink, a file) a private folder for this run is used and a message names the path.
Also: the reboot marker is not followed through a symlink, install_bin_commands() passes the
PATH answer to the script it launches, and 'scripts/toshy-bincommands-setup.sh' acts on it.

The shared temporary root is the module constant 'shared_tmp_root', pointed at a scratch
folder here, so nothing is made in the real /tmp except the private fallback folders, which
the tests remove.

'setup_toshy.py' is imported as a module the same way 'tests/test_setup_polo_provider.py'
does it: the logger is stubbed first, and the environment, print(), sys.path and sys.prefix
are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import stat
import types
import io
import shutil
import builtins
import tempfile
import subprocess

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

EUID = os.geteuid()
USER_DIR_NAME = f'toshy-installer-{EUID}'


class _Scratch:
    """A scratch shared root, private-folder parent and runtime folder for one test; puts
    everything back after, also when setting up fails part way."""

    def __init__(self, runtime_dir_value: 'str | None' = None):
        self.runtime_dir_value = runtime_dir_value
        self.warnings: 'list[str]' = []
        self.private_dirs: 'list[str]' = []
        self.root = None

    def __enter__(self):
        self._saved_env = {name: os.environ.get(name) for name in ['XDG_RUNTIME_DIR', 'TMPDIR']}
        self._saved_root = installer.shared_tmp_root
        self._saved_parents = list(installer.fallback_tmp_parents)
        self._saved_warn = installer.warn
        self._saved_state = installer._installer_tmp_dir
        try:
            self.root = tempfile.mkdtemp(prefix='toshy-tmpdir-test-')
            self.shared_root = os.path.join(self.root, 'shared')
            os.mkdir(self.shared_root)
            os.chmod(self.shared_root, 0o1777)
            self.private_parent = os.path.join(self.root, 'private-parent')
            os.mkdir(self.private_parent, 0o700)
            self.user_dir = os.path.join(self.shared_root, USER_DIR_NAME)
            installer.shared_tmp_root = self.shared_root
            installer.fallback_tmp_parents = [self.private_parent]
            installer.warn = lambda *args, **kwargs: self.warnings.append(' '.join(map(str, args)))
            os.environ.pop('TMPDIR', None)
            if self.runtime_dir_value is None:
                os.environ.pop('XDG_RUNTIME_DIR', None)
            else:
                os.environ['XDG_RUNTIME_DIR'] = self.runtime_dir_value
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def decide(self) -> 'tuple[str, bool]':
        folder, private = installer.decide_installer_tmp_dir()
        if private:
            self.private_dirs.append(folder)
        return folder, private

    def __exit__(self, *exc_info):
        for name, value in self._saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        installer.shared_tmp_root = self._saved_root
        installer.fallback_tmp_parents = self._saved_parents
        installer.warn = self._saved_warn
        installer._installer_tmp_dir = self._saved_state
        for private_dir in self.private_dirs:
            shutil.rmtree(private_dir, ignore_errors=True)
        if self.root is not None:
            for dir_path, dir_names, _ in os.walk(self.root):
                for dir_name in dir_names:
                    full_path = os.path.join(dir_path, dir_name)
                    if not os.path.islink(full_path):
                        os.chmod(full_path, 0o700)
            shutil.rmtree(self.root, ignore_errors=True)
        return False


def _checksum_tree(path: str) -> 'list[tuple[str, str]]':
    """Names and contents under 'path', to show nothing was written through it."""
    result = []
    for dir_path, dir_names, file_names in os.walk(path):
        dir_names.sort()
        for file_name in sorted(file_names):
            full_path = os.path.join(dir_path, file_name)
            with open(full_path, 'rb') as file:
                result.append((os.path.relpath(full_path, path), file.read().hex()))
    return result


def test_own_runtime_dir_used():
    """This user's XDG_RUNTIME_DIR is used as it is, whatever its mode (as on main)."""
    for mode in [0o700, 0o750, 0o711]:
        with _Scratch() as scratch:
            runtime_dir = os.path.join(scratch.root, f'run-user-{mode:o}')
            os.mkdir(runtime_dir)
            os.chmod(runtime_dir, mode)
            os.environ['XDG_RUNTIME_DIR'] = runtime_dir
            assert scratch.decide() == (runtime_dir, False), oct(mode)
            assert not os.path.exists(scratch.user_dir), oct(mode)
            assert scratch.warnings == [], scratch.warnings
    return True


def test_runtime_dir_not_owned_not_used():
    """XDG_RUNTIME_DIR that is another user's, a symlink, a file or missing is not used."""
    with _Scratch() as scratch:
        real_lstat = os.lstat
        other_runtime = os.path.join(scratch.root, 'run-user-other')
        own_runtime = os.path.join(scratch.root, 'run-user-own')
        link_runtime = os.path.join(scratch.root, 'run-user-link')
        file_runtime = os.path.join(scratch.root, 'run-user-file')
        for path in [other_runtime, own_runtime]:
            os.mkdir(path, 0o700)
        os.symlink(own_runtime, link_runtime)
        with open(file_runtime, 'w') as file:
            file.write('not a folder\n')

        def lstat_other_owner(path):
            result = real_lstat(path)
            if os.path.abspath(path) != other_runtime:
                return result
            fields = list(result)
            fields[stat.ST_UID] = EUID + 1000
            return os.stat_result(fields)

        installer.os.lstat = lstat_other_owner
        try:
            values = [other_runtime, link_runtime, file_runtime,
                        os.path.join(scratch.root, 'missing'), other_runtime]
            for value in values:
                os.environ['XDG_RUNTIME_DIR'] = value
                assert scratch.decide() == (scratch.user_dir, False), value
        finally:
            installer.os.lstat = real_lstat
        assert os.listdir(other_runtime) == []
        assert os.listdir(own_runtime) == []
    return True


def test_unset_gives_user_tmp_folder():
    """Without XDG_RUNTIME_DIR, 'toshy-installer-<uid>' is made with mode 700, even under an
    umask that would take owner bits away, and found again on the next run."""
    saved_umask = os.umask(0o022)
    try:
        for umask in [0o022, 0o077, 0o277]:
            with _Scratch() as scratch:
                os.umask(umask)
                assert scratch.decide() == (scratch.user_dir, False), oct(umask)
                user_stat = os.lstat(scratch.user_dir)
                assert stat.S_IMODE(user_stat.st_mode) == 0o700, oct(user_stat.st_mode)
                assert user_stat.st_uid == EUID
                with open(os.path.join(scratch.user_dir, 'kept'), 'w') as file:
                    file.write('from the first run\n')
                assert scratch.decide() == (scratch.user_dir, False), oct(umask)
                assert os.listdir(scratch.user_dir) == ['kept']
                assert scratch.warnings == [], scratch.warnings
    finally:
        os.umask(saved_umask)
    return True


def test_squatted_name_gives_private_folder():
    """The per-user name taken by a looser folder, a symlink, a file or another owner's
    folder: a private folder for this run, a message naming the path, nothing written
    through the name."""
    real_lstat = os.lstat
    for squat_kind in ['loose folder', 'symlink to folder', 'file', 'other owner', 'symlink to nowhere']:
        with _Scratch() as scratch:
            target_dir = os.path.join(scratch.root, 'someone-elses-folder')
            os.mkdir(target_dir, 0o777)
            os.chmod(target_dir, 0o777)
            with open(os.path.join(target_dir, 'toshy_user_preferences.sqlite'), 'w') as file:
                file.write('their data\n')
            if squat_kind == 'loose folder':
                os.mkdir(scratch.user_dir)
                os.chmod(scratch.user_dir, 0o755)
            elif squat_kind == 'symlink to folder':
                os.symlink(target_dir, scratch.user_dir)
            elif squat_kind == 'file':
                with open(scratch.user_dir, 'w') as file:
                    file.write('squatted\n')
            elif squat_kind == 'other owner':
                os.mkdir(scratch.user_dir, 0o700)
            elif squat_kind == 'symlink to nowhere':
                os.symlink(os.path.join(scratch.root, 'nowhere'), scratch.user_dir)
            before = _checksum_tree(target_dir)

            def lstat_other_owner(path):
                result = real_lstat(path)
                if squat_kind != 'other owner' or os.path.abspath(path) != scratch.user_dir:
                    return result
                fields = list(result)
                fields[stat.ST_UID] = EUID + 1000
                return os.stat_result(fields)

            installer.os.lstat = lstat_other_owner
            try:
                folder, private = scratch.decide()
            finally:
                installer.os.lstat = real_lstat
            assert private is True, squat_kind
            assert folder != scratch.user_dir and os.path.isdir(folder), squat_kind
            assert stat.S_IMODE(os.lstat(folder).st_mode) == 0o700, squat_kind
            assert any(f"'{scratch.user_dir}'" in line for line in scratch.warnings), scratch.warnings
            assert _checksum_tree(target_dir) == before, squat_kind
            assert not os.path.exists(os.path.join(scratch.root, 'nowhere')), squat_kind
    return True


def test_reboot_marker_not_followed():
    """A symlink at the reboot marker's name does not count, is replaced and not written
    through; a private folder for this run starts without a marker."""
    with _Scratch() as scratch:
        work_dir = os.path.join(scratch.root, 'work')
        os.mkdir(work_dir, 0o700)
        installer._installer_tmp_dir = work_dir
        marker = os.path.join(work_dir, installer.reboot_marker_name)
        target = os.path.join(scratch.root, 'link-target')
        with open(target, 'w') as file:
            file.write('do not touch\n')
        assert installer.reboot_marker_present() is False
        os.symlink(target, marker)
        assert installer.reboot_marker_present() is False
        installer.create_reboot_marker()
        assert not os.path.islink(marker) and os.path.isfile(marker)
        assert installer.reboot_marker_present() is True
        installer.create_reboot_marker()                # already there: stays as it is
        installer.remove_reboot_marker()
        assert installer.reboot_marker_present() is False
        os.symlink(os.path.join(scratch.root, 'dangling'), marker)
        installer.create_reboot_marker()                # main's os.mknod raised here
        assert installer.reboot_marker_present() is True
        assert not os.path.exists(os.path.join(scratch.root, 'dangling'))
        os.unlink(marker)
        os.symlink(target, marker)
        installer.remove_reboot_marker()                # removes the link, not the target
        assert not os.path.lexists(marker)
        with open(target) as file:
            assert file.read() == 'do not touch\n'
        # A private folder for this run holds no earlier marker: no reboot is assumed
        with _Scratch() as squat_scratch:
            os.mkdir(squat_scratch.user_dir)
            os.chmod(squat_scratch.user_dir, 0o755)
            private_dir, private = squat_scratch.decide()
            assert private is True
            installer._installer_tmp_dir = private_dir
            assert installer.reboot_marker_present() is False
            assert any('reboot reminder' in line for line in squat_scratch.warnings), \
                squat_scratch.warnings
            installer.create_reboot_marker()            # this run's own reason still counts
            assert installer.reboot_marker_present() is True
    return True


BINCOMMANDS_SCRIPT = os.path.join(REPO_DIR, 'scripts', 'toshy-bincommands-setup.sh')


def _skipped_as_root(test_name: str) -> bool:
    """The bincommands script refuses root; say so loudly instead of passing quietly."""
    if os.geteuid() != 0:
        return False
    sys.stderr.write(f'SKIPPED {test_name}: the bincommands script refuses to run as root\n')
    return True


def _run_bincommands(home: str, path_state: 'str | None', answers: str,
                        path_value: str = '/usr/bin:/bin') -> 'subprocess.CompletedProcess':
    env = {'HOME': home, 'USER': 'tmpdirtest', 'PATH': path_value}
    if path_state is not None:
        env['TOSHY_INSTALLER_PATH_STATE'] = path_state
    return subprocess.run(['bash', BINCOMMANDS_SCRIPT], env=env, input=answers,
                            capture_output=True, text=True, timeout=60)


def _local_bin_lines(home: str) -> 'dict[str, int]':
    counts = {}
    for name in ['.profile', '.bash_profile', '.bashrc', '.zprofile']:
        path = os.path.join(home, name)
        if os.path.isfile(path):
            with open(path) as file:
                counts[name] = file.read().count('.local/bin:')
    return counts


def test_path_state_reaches_script():
    """'good' skips the PATH setup, 'fix' adds it without asking, unset or anything else
    asks (answered 'n' here). A second 'fix' run adds no duplicate lines."""
    if _skipped_as_root('test_path_state_reaches_script'):
        return True
    declines = 'n\nn\nn\nn\n'
    cases = [
        ('fix',     True),
        ('good',    False),
        (None,      False),
        ('GOOD',    False),         # not the exact word: treated as unset, so it asks
        ('fix',     True),
    ]
    for path_state, expect_added in cases:
        home = tempfile.mkdtemp(prefix='toshy-tmpdir-script-test-')
        try:
            result = _run_bincommands(home, path_state, declines)
            assert result.returncode == 0, (path_state, result.stdout, result.stderr)
            added = _local_bin_lines(home).get('.profile', 0) > 0
            assert added is expect_added, (path_state, result.stdout)
            if path_state == 'good':
                assert 'PATH' not in result.stdout, result.stdout
            if path_state == 'fix':
                first_counts = _local_bin_lines(home)
                again = _run_bincommands(home, 'fix', declines)
                assert again.returncode == 0, again.stderr
                assert _local_bin_lines(home) == first_counts, (first_counts, again.stdout)
                assert 'already configured' in again.stdout, again.stdout
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return True


def test_installer_passes_path_state():
    """install_bin_commands() hands 'good' or 'fix' to the script it launches."""
    root = tempfile.mkdtemp(prefix='toshy-tmpdir-bincmd-test-')
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_in_path = installer.home_local_bin_in_path
    saved_module_print = installer.print
    try:
        os.makedirs(os.path.join(root, 'scripts'))
        record = os.path.join(root, 'seen.txt')
        fake_script = os.path.join(root, 'scripts', 'toshy-bincommands-setup.sh')
        with open(fake_script, 'w') as file:
            file.write('#!/bin/sh\n'
                        f'echo "${{TOSHY_INSTALLER_PATH_STATE:-unset}}" >> \'{record}\'\n')
        os.chmod(fake_script, 0o755)
        installer.cnfg = types.SimpleNamespace(toshy_dir_path=root, separator='-' * 8,
                                                should_reboot=False)
        installer.print = lambda *args, **kwargs: None     # the module's own print()
        for in_path in [True, None, True, False]:
            installer.home_local_bin_in_path = in_path
            installer.install_bin_commands()
        with open(record) as file:
            seen = file.read().split()
        assert seen == ['good', 'fix', 'good', 'fix'], seen
        assert 'TOSHY_INSTALLER_PATH_STATE' not in os.environ
    finally:
        installer.print = saved_module_print
        installer.home_local_bin_in_path = saved_in_path
        if saved_cnfg is None:
            if hasattr(installer, 'cnfg'):
                del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
        shutil.rmtree(root, ignore_errors=True)
    return True


def test_script_skips_second_section_when_path_good():
    """Run by hand with ~/.local/bin already in PATH, the first section finds PATH good and
    the second section must skip too, even though '.profile' lacks the line and the answers
    would say yes."""
    if _skipped_as_root('test_script_skips_second_section_when_path_good'):
        return True
    for profile_text in [None, '# no PATH line here\n', 'export EDITOR=vi\n\n']:
        home = tempfile.mkdtemp(prefix='toshy-tmpdir-script-skip-test-')
        try:
            if profile_text is not None:
                with open(os.path.join(home, '.profile'), 'w') as file:
                    file.write(profile_text)
            path_value = f'{home}/.local/bin:/usr/bin:/bin'
            result = _run_bincommands(home, None, 'y\ny\ny\ny\n', path_value=path_value)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert 'is already in PATH' in result.stdout, result.stdout
            assert _local_bin_lines(home).get('.profile', 0) == 0, result.stdout
            assert 'Added PATH modification' not in result.stdout, result.stdout
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return True


def test_relative_runtime_dir_not_used():
    """XDG_RUNTIME_DIR is used only when absolute, as polo_state_file_path() does."""
    with _Scratch() as scratch:
        cwd = os.getcwd()
        os.chdir(scratch.root)
        try:
            os.mkdir('rel', 0o700)
            for value in ['rel', '.', 'rel/', './rel']:
                os.environ['XDG_RUNTIME_DIR'] = value
                assert scratch.decide() == (scratch.user_dir, False), value
        finally:
            os.chdir(cwd)
    return True


def test_non_utf8_paths_print_safely():
    """A runtime folder or TMPDIR that is not valid UTF-8 is shown without raising, under a
    strict UTF-8 output."""
    strict_out = io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict')
    saved_debug, saved_warn_real = installer.debug, installer.warn

    def to_strict(*args, **kwargs):
        print(*args, file=strict_out)

    with _Scratch() as scratch:
        root_bytes = os.fsencode(scratch.root)
        missing = os.fsdecode(os.path.join(root_bytes, b'\xff\xfe-missing'))
        odd_parent = os.fsdecode(os.path.join(root_bytes, b'\xfe\xff-tmp'))
        os.mkdir(odd_parent, 0o700)
        os.mkdir(scratch.user_dir)
        os.chmod(scratch.user_dir, 0o755)           # squatted, so the private folder is used
        installer.fallback_tmp_parents = [odd_parent]
        installer.debug = to_strict
        installer.warn = to_strict
        try:
            for value in [missing, os.fsdecode(os.path.join(root_bytes, b'caf\xe9')), missing]:
                os.environ['XDG_RUNTIME_DIR'] = value
                folder, private = scratch.decide()
                assert private is True and folder.startswith(odd_parent), folder
                strict_out.flush()
        finally:
            installer.debug, installer.warn = saved_debug, saved_warn_real
        text = strict_out.buffer.getvalue().decode('utf-8')
        assert '\\udcff\\udcfe-missing' in text, text
        assert '\\udcfe\\udcff-tmp' in text, text
    return True


def test_unwritable_shared_root_names_creation_failure():
    """When the per-user folder cannot be created, the message says so, not 'No such file'."""
    if _skipped_as_root('test_unwritable_shared_root_names_creation_failure'):
        return True
    with _Scratch() as scratch:
        os.chmod(scratch.shared_root, 0o555)
        try:
            folder, private = scratch.decide()
        finally:
            os.chmod(scratch.shared_root, 0o1777)
        assert private is True
        problem_lines = [line for line in scratch.warnings if 'Could not use' in line]
        assert len(problem_lines) == 1, scratch.warnings
        assert 'could not create it' in problem_lines[0], problem_lines
        assert 'Permission denied' in problem_lines[0], problem_lines
        assert 'No such file' not in problem_lines[0], problem_lines
    return True


def test_private_folder_parents():
    """The private folder goes in TMPDIR (if absolute) or the first usable listed parent,
    never the current folder; with none usable, the installer exits with an error."""
    if _skipped_as_root('test_private_folder_parents'):
        return True
    with _Scratch() as scratch:
        os.mkdir(scratch.user_dir)
        os.chmod(scratch.user_dir, 0o750)           # squatted, so the private folder is used
        locked = os.path.join(scratch.root, 'locked')
        good = os.path.join(scratch.root, 'good')
        tmpdir_good = os.path.join(scratch.root, 'tmpdir')
        work = os.path.join(scratch.root, 'cwd')
        for path, mode in [(locked, 0o500), (good, 0o700), (tmpdir_good, 0o700), (work, 0o700)]:
            os.mkdir(path)
            os.chmod(path, mode)
        cwd = os.getcwd()
        os.chdir(work)
        try:
            cases = [
                (None,          [locked, good],     good),
                ('relative',    [locked, good],     good),
                (tmpdir_good,   [locked, good],     tmpdir_good),
                (locked,        [locked, good, locked], good),
            ]
            for tmpdir_value, parents, expected_parent in cases:
                if tmpdir_value is None:
                    os.environ.pop('TMPDIR', None)
                else:
                    os.environ['TMPDIR'] = tmpdir_value
                installer.fallback_tmp_parents = parents
                folder, private = scratch.decide()
                assert private and os.path.dirname(folder) == expected_parent, (tmpdir_value, folder)
            # Nothing usable: decide raises, the installer exits 1, the current folder stays empty
            os.environ['TMPDIR'] = 'relative'
            installer.fallback_tmp_parents = [locked]
            installer._installer_tmp_dir = None
            saved_error = installer.error
            errors = []
            installer.error = lambda *args, **kwargs: errors.append(' '.join(map(str, args)))
            try:
                installer.installer_tmp_dir()
                raise AssertionError('installer_tmp_dir() did not exit')
            except SystemExit as exit_err:
                assert exit_err.code == 1, exit_err.code
            finally:
                installer.error = saved_error
            assert errors and 'No usable folder' in errors[0], errors
            assert os.listdir(work) == [], os.listdir(work)
        finally:
            os.chdir(cwd)
    return True


def main():
    test_fns = [
        test_own_runtime_dir_used,
        test_runtime_dir_not_owned_not_used,
        test_unset_gives_user_tmp_folder,
        test_squatted_name_gives_private_folder,
        test_reboot_marker_not_followed,
        test_path_state_reaches_script,
        test_installer_passes_path_state,
        test_script_skips_second_section_when_path_good,
        test_relative_runtime_dir_not_used,
        test_non_utf8_paths_print_safely,
        test_unwritable_shared_root_names_creation_failure,
        test_private_folder_parents,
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
