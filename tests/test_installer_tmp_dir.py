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
does it: the environment, print(), sys.path and sys.prefix
are put back right after the import.

Not run as root: importing the installer as root makes it exit at once (it refuses root).

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import sys
import stat
import types
import io
import shutil
import signal
import builtins
import tempfile
import subprocess

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, make_program_dir, make_shipped_dir, program_dir     # noqa: E402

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


BINCOMMANDS_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-bincommands-setup.sh')


def _run_bincommands(home: str, path_state: 'str | None', answers: str,
                        path_value: str = '/usr/bin:/bin', extra_env: 'dict | None' = None,
                        timeout: int = 60) -> 'subprocess.CompletedProcess':
    env = {'HOME': home, 'USER': 'tmpdirtest', 'PATH': path_value}
    if path_state is not None:
        env['TOSHY_INSTALLER_PATH_STATE'] = path_state
    env.update(extra_env or {})
    return subprocess.run(['bash', BINCOMMANDS_SCRIPT], env=env, input=answers,
                            capture_output=True, text=True, timeout=timeout)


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
        program = make_program_dir(root)
        record = os.path.join(root, 'seen.txt')
        fake_script = os.path.join(program, 'scripts', 'toshy-bincommands-setup.sh')
        with open(fake_script, 'w') as file:
            file.write('#!/bin/sh\n'
                        f'echo "${{TOSHY_INSTALLER_PATH_STATE:-unset}}" >> \'{record}\'\n')
        os.chmod(fake_script, 0o755)
        installer.cnfg = types.SimpleNamespace(toshy_dir_path=root, separator='-' * 8,
                                                should_reboot=False, reboot_reasons=[])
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
    with _Scratch() as scratch:
        os.mkdir(scratch.user_dir)
        os.chmod(scratch.user_dir, 0o750)           # squatted, so the private folder is used
        locked = os.path.join(scratch.root, 'locked')
        good = os.path.join(scratch.root, 'good')
        tmpdir_good = os.path.join(scratch.root, 'tmpdir')
        work = os.path.join(scratch.root, 'cwd')
        relative_in_work = os.path.join(work, 'relative')
        for path, mode in [(locked, 0o500), (good, 0o700), (tmpdir_good, 0o700), (work, 0o700),
                            (relative_in_work, 0o700)]:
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
            # Nothing usable: decide raises, the installer exits 1 through safe_shutdown(),
            # which drops the sudo ticket ('sudo -k', recorded here, not run), and the folder
            # 'relative' under the current folder, which does exist, stays empty
            os.environ['TMPDIR'] = 'relative'
            installer.fallback_tmp_parents = [locked]
            installer._installer_tmp_dir = None
            saved_error = installer.error
            saved_cnfg = getattr(installer, 'cnfg', None)
            saved_module_print = installer.print
            installer.cnfg = types.SimpleNamespace(priv_elev_cmd='sudo')
            installer.print = lambda *args, **kwargs: None
            saved_subprocess_run = installer.subprocess.run
            commands_run = []
            installer.subprocess.run = lambda cmd, *args, **kwargs: commands_run.append(cmd)
            errors = []
            installer.error = lambda *args, **kwargs: errors.append(' '.join(map(str, args)))
            try:
                installer.installer_tmp_dir()
                raise AssertionError('installer_tmp_dir() did not exit')
            except SystemExit as exit_err:
                assert exit_err.code == 1, exit_err.code
            finally:
                installer.subprocess.run = saved_subprocess_run
                installer.error = saved_error
                installer.print = saved_module_print
                if saved_cnfg is None:
                    del installer.cnfg
                else:
                    installer.cnfg = saved_cnfg
            assert commands_run == [['sudo', '-k']], commands_run
            assert errors and 'No usable folder' in errors[0], errors
            assert os.listdir(work) == ['relative'], os.listdir(work)
            assert os.listdir(relative_in_work) == [], os.listdir(relative_in_work)
        finally:
            os.chdir(cwd)
    return True


def test_path_entries_compared_whole():
    """'~/.local/bin' counts only as a whole PATH entry (with or without a trailing slash),
    in the installer and in the bincommands script."""
    folder = '/home/pathtest/.local/bin'
    cases = [
        (f'/usr/bin:{folder}:/bin',             True),
        (f'{folder}',                           True),
        (f'/usr/bin:{folder}/',                 True),
        (f'{folder}//:/usr/bin',                True),
        (f'/usr/bin:{folder}-old//',            False),
        (f'{folder}-old:/usr/bin:/bin',         False),
        ('/usr/bin:/home/pathtest/.local/binaries',   False),
        (f'/opt{folder}:/usr/bin',              False),
        ('/usr/bin::/bin',                      False),
        ('/usr/bin:/home/pathtest/Xlocal/bin',  False),
        (f'/sbin:{folder}-old:{folder}',        True),
    ]
    for path_value, expected in cases:
        assert installer.path_has_folder(path_value, folder) is expected, path_value
    for suffix, expected in [('', True), ('-old', False), ('/', True), ('x', False),
                                ('//', True), ('-old/', False)]:
        home = tempfile.mkdtemp(prefix='toshy-tmpdir-script-entry-test-')
        try:
            path_value = f'/usr/bin:{home}/.local/bin{suffix}:/bin'
            result = _run_bincommands(home, None, 'n\nn\nn\nn\n', path_value=path_value)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert ('is already in PATH' in result.stdout) is expected, (suffix, result.stdout)
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return True


SHELL_FILE_NAMES = ['.profile', '.bashrc', '.zprofile']
ADDED_BLOCK_LINE = '# >>> Toshy: add ~/.local/bin to PATH >>>'
# Generous for a loaded machine: the script takes well under a second for each check here,
# and the slow forms these tests guard against took minutes
SLOW_LIMIT_SECS = 30


def _added_blocks(home: str) -> 'dict[str, int]':
    counts = {}
    for name in SHELL_FILE_NAMES:
        path = os.path.join(home, name)
        with open(path, errors='replace') as file:
            counts[name] = file.read().count(ADDED_BLOCK_LINE)
    return counts


def test_long_trailing_slash_run_in_path():
    """PATH with ~/.local/bin followed by 100,000 slashes (passed in the script's
    environment) counts as in PATH within the time limit; the same run followed by 'x' does
    not, and the shell files get one block each."""
    for suffix, expect_in_path in [('', True), ('x', False)]:
        home = tempfile.mkdtemp(prefix='toshy-tmpdir-slash-run-test-')
        try:
            entry = os.path.join(home, '.local', 'bin') + '/' * 100000 + suffix
            path_value = f'/usr/bin:/bin:{entry}:/usr/sbin'
            try:
                result = _run_bincommands(home, 'fix', '', path_value=path_value,
                                            timeout=SLOW_LIMIT_SECS)
            except subprocess.TimeoutExpired:
                raise AssertionError(f'the script took over {SLOW_LIMIT_SECS} s on a PATH '
                                        f'entry with 100,000 trailing slashes ({suffix!r})')
            assert result.returncode == 0, (suffix, result.stdout[-500:], result.stderr[-500:])
            in_path = 'is already in PATH' in result.stdout
            assert in_path is expect_in_path, (suffix, result.stdout[-500:])
            for name in SHELL_FILE_NAMES:
                exists = os.path.isfile(os.path.join(home, name))
                if expect_in_path:
                    assert not exists, (suffix, name)
                else:
                    assert _added_blocks(home)[name] == 1, (suffix, name)
        finally:
            shutil.rmtree(home, ignore_errors=True)
    return True


def test_sigterm_removes_private_folder():
    """SIGTERM ends the installer through sys.exit(), so the private fallback folder is
    removed (a child process imports the installer, as this file does, and waits)."""
    with _Scratch() as scratch:
        os.mkdir(scratch.user_dir)
        os.chmod(scratch.user_dir, 0o755)           # squatted, so the private folder is used
        child_code = '\n'.join([
            'import sys, time',
            f'sys.path.insert(0, {REPO_DIR!r})',
            'sys.dont_write_bytecode = True',
            'answer_out = sys.stdout',
            'sys.stdout = sys.stderr            # for the log lines: stdout carries the answer only',
            'import setup_toshy as installer',
            f'installer.shared_tmp_root = {scratch.shared_root!r}',
            f'installer.fallback_tmp_parents = [{scratch.private_parent!r}]',
            "answer_out.write(installer.installer_tmp_dir() + '\\n')",
            'answer_out.flush()',
            'time.sleep(30)',
        ])
        child = subprocess.Popen([sys.executable, '-c', child_code], stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True)
        try:
            folder = child.stdout.readline().strip()
            assert folder.startswith(scratch.private_parent + os.sep), folder
            assert os.path.isdir(folder), folder
            child.send_signal(signal.SIGTERM)
            assert child.wait(timeout=20) == 1, child.returncode
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
        assert not os.path.exists(folder), folder
    return True


def _strict_collector(errors: list):
    """A stand-in for installer.error() that writes each message to a strict UTF-8 stream
    (so a lone surrogate in a message fails the test) and keeps it in 'errors'"""
    strict_out = io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict')
    def collect(*args, **kwargs):
        message = ' '.join(map(str, args))
        print(message, file=strict_out)
        strict_out.flush()
        errors.append(message)
    return collect


def test_restored_db_copy_removed():
    """install_toshy_files() removes the preferences db copy from the temporary folder once it
    is restored into the new config folder (copied, same size); a copy that could not be
    restored is kept, and the error names the backup folder that holds the database. A copy
    this run did not make (left by an earlier run) is never restored."""
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_source = installer.this_file_dir
    saved_module_print = installer.print
    saved_error = installer.error
    db_name = 'toshy_user_preferences.sqlite'
    try:
        installer.print = lambda *args, **kwargs: None
        for case in ['copy restored', 'no copy', 'restore fails', 'copy restored', 'empty copy',
                        'size differs', 'copy of an earlier run']:
            errors = []
            installer.error = _strict_collector(errors)
            with _Scratch() as scratch:
                work_dir = os.path.join(scratch.root, 'work\udcff')
                os.mkdir(work_dir, 0o700)
                installer._installer_tmp_dir = work_dir
                source_dir = os.path.join(scratch.root, 'source')
                default_config_dir = os.path.join(make_shipped_dir(source_dir), 'default-toshy-config')
                os.makedirs(default_config_dir)
                with open(os.path.join(default_config_dir, 'toshy_config.py'), 'w') as file:
                    file.write('# default config\n')
                installer.this_file_dir = source_dir
                toshy_dir = os.path.join(scratch.root, 'home\udcfe', '.config', 'toshy')
                backup_copy = os.path.join(work_dir, db_name)
                db_text = {'copy restored': 'prefs of an earlier install\n' * 3,
                            'restore fails': 'prefs kept\n', 'empty copy': '',
                            'size differs': 'prefs cut short later\n',
                            'copy of an earlier run': 'older prefs\n'}.get(case)
                if db_text is not None:
                    with open(backup_copy, 'w') as file:
                        file.write(db_text)
                installer.cnfg = types.SimpleNamespace(
                    separator='-' * 8, toshy_dir_path=toshy_dir, db_file_name=db_name,
                    db_file_path=os.path.join(toshy_dir, db_name), backup_succeeded=True,
                    barebones_config=False, existing_cfg_slices=None, existing_cfg_data=None,
                    keymapper_tmp_path=os.path.join(source_dir, 'keymapper-tmp'),
                    config_backup_dir_path='/backups/toshy_stamp\udcfd',
                    db_copy_made_this_run=db_text is not None and 'earlier' not in case)
                saved_copy = installer.shutil.copy
                saved_copytree = installer.shutil.copytree

                def copytree_and_block_the_db(source, destination, *args, **kwargs):
                    # A folder at the db's name in the new config folder makes the restore fail.
                    # copytree() calls itself for each subfolder: only the outer call adds it.
                    result = saved_copytree(source, destination, *args, **kwargs)
                    if destination == program_dir(toshy_dir):
                        os.makedirs(os.path.join(toshy_dir, db_name))
                    return result

                def copy_cut_short(source, destination):
                    result = saved_copy(source, destination)
                    if source == backup_copy:
                        with open(os.path.join(destination, db_name), 'w') as file:
                            file.write('cut')
                    return result

                if case == 'size differs':
                    installer.shutil.copy = copy_cut_short
                if case.startswith('restore fails'):
                    installer.shutil.copytree = copytree_and_block_the_db
                try:
                    installer.install_toshy_files()
                finally:
                    installer.shutil.copy = saved_copy
                    installer.shutil.copytree = saved_copytree
                restored = os.path.join(toshy_dir, db_name)
                if case in ['copy restored', 'empty copy']:
                    with open(restored) as file:
                        assert file.read() == db_text, case
                    assert not os.path.lexists(backup_copy), case
                    assert errors == [], (case, errors)
                elif case in ['no copy', 'copy of an earlier run']:
                    assert not os.path.lexists(restored), case
                    assert errors == [], (case, errors)
                    if db_text is not None:
                        with open(backup_copy) as file:
                            assert file.read() == db_text, case
                else:
                    with open(backup_copy) as file:
                        assert file.read() == db_text, case
                    assert any('Could not restore' in line for line in errors), errors
                    assert any(ascii('/backups/toshy_stamp\udcfd') in line for line in errors), errors
                    if case == 'size differs':
                        assert any('bytes' in line for line in errors), errors
    finally:
        installer.print = saved_module_print
        installer.error = saved_error
        installer.this_file_dir = saved_source
        if saved_cnfg is None:
            if hasattr(installer, 'cnfg'):
                del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
    return True


def test_unremovable_db_copy_not_restored_later():
    """A run whose removal of the restored db copy fails leaves the copy in the temporary
    folder; a later fresh install (config folder removed by hand, so nothing to back up)
    does not restore it. Runs backup_toshy_config() and install_toshy_files() twice."""
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_source = installer.this_file_dir
    saved_home = installer.home_dir
    saved_module_print = installer.print
    saved_error = installer.error
    saved_unlink = installer.os.unlink
    db_name = 'toshy_user_preferences.sqlite'
    errors = []
    try:
        installer.print = lambda *args, **kwargs: None
        installer.error = _strict_collector(errors)
        with _Scratch() as scratch:
            work_dir = os.path.join(scratch.root, 'work\udcff')
            os.mkdir(work_dir, 0o700)
            installer._installer_tmp_dir = work_dir
            source_dir = os.path.join(scratch.root, 'source')
            default_config_dir = os.path.join(make_shipped_dir(source_dir), 'default-toshy-config')
            os.makedirs(default_config_dir)
            with open(os.path.join(default_config_dir, 'toshy_config.py'), 'w') as file:
                file.write('# default config\n')
            installer.this_file_dir = source_dir
            home = os.path.join(scratch.root, 'home\udcfe')
            installer.home_dir = home
            toshy_dir = os.path.join(home, '.config', 'toshy')
            os.makedirs(toshy_dir)
            with open(os.path.join(toshy_dir, db_name), 'w') as file:
                file.write('prefs of the first run\n')
            backup_copy = os.path.join(work_dir, db_name)

            def fresh_cnfg():
                return types.SimpleNamespace(
                    separator='-' * 8, toshy_dir_path=toshy_dir, db_file_name=db_name,
                    db_file_path=os.path.join(toshy_dir, db_name), backup_succeeded=None,
                    barebones_config=False, existing_cfg_slices=None, existing_cfg_data=None,
                    keymapper_tmp_path=os.path.join(source_dir, 'keymapper-tmp'),
                    config_backup_dir_path=None, db_copy_made_this_run=False)

            def unlink_fails_for_copy(path, *args, **kwargs):
                if path == backup_copy:
                    raise PermissionError(13, 'Permission denied (stub, \udcfc)', path)
                return saved_unlink(path, *args, **kwargs)

            # First run: the db is backed up and restored, but the copy cannot be removed
            installer.cnfg = fresh_cnfg()
            installer.backup_toshy_config()
            installer.os.unlink = unlink_fails_for_copy
            try:
                installer.install_toshy_files()
            finally:
                installer.os.unlink = saved_unlink
            with open(os.path.join(toshy_dir, db_name)) as file:
                assert file.read() == 'prefs of the first run\n'
            assert os.path.isfile(backup_copy), 'the stub should have kept the copy'
            assert any('Problem removing the preferences db copy' in line
                        for line in errors), errors
            # Later fresh run: the config folder was removed by hand
            shutil.rmtree(toshy_dir)
            del errors[:]
            installer.cnfg = fresh_cnfg()
            installer.backup_toshy_config()
            installer.install_toshy_files()
            assert os.path.isfile(os.path.join(toshy_dir, 'toshy_config.py'))
            assert not os.path.lexists(os.path.join(toshy_dir, db_name)), \
                'the copy of an earlier run was restored'
            assert errors == [], errors
    finally:
        installer.os.unlink = saved_unlink
        installer.print = saved_module_print
        installer.error = saved_error
        installer.this_file_dir = saved_source
        installer.home_dir = saved_home
        if saved_cnfg is None:
            if hasattr(installer, 'cnfg'):
                del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
    return True


def test_unrestored_db_copy_notice():
    """A db copy in the temporary folder that this run did not make is not restored and is
    left in place, and the user is told where it is, which backup folder holds a database
    and the command to copy it back; a copy made by this run is restored without that
    notice; no copy, no notice. A failed copy at the backup step names the folder safely.
    Runs backup_toshy_config() and install_toshy_files()."""
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_source = installer.this_file_dir
    saved_home = installer.home_dir
    saved_module_print = installer.print
    saved_error = installer.error
    saved_warn = installer.warn
    db_name = 'toshy_user_preferences.sqlite'
    try:
        installer.print = lambda *args, **kwargs: None
        for case in ['leftover, no db this run', 'leftover, db this run', 'no leftover',
                        'leftover, no backups', 'copy fails at backup']:
            errors = []
            warnings = []
            installer.error = _strict_collector(errors)
            with _Scratch() as scratch:
                installer.warn = _strict_collector(warnings)     # _Scratch sets its own
                work_dir = os.path.join(scratch.root, 'work\udcff')
                if case != 'copy fails at backup':
                    os.mkdir(work_dir, 0o700)
                installer._installer_tmp_dir = work_dir
                source_dir = os.path.join(scratch.root, 'source')
                default_config_dir = os.path.join(make_shipped_dir(source_dir), 'default-toshy-config')
                os.makedirs(default_config_dir)
                with open(os.path.join(default_config_dir, 'toshy_config.py'), 'w') as file:
                    file.write('# default config\n')
                installer.this_file_dir = source_dir
                home = os.path.join(scratch.root, "home dir é's")
                installer.home_dir = home
                toshy_dir = os.path.join(home, '.config', 'toshy')
                backups_dir = os.path.join(home, '.config', 'toshy_config_backups')
                backup_copy = os.path.join(work_dir, db_name)
                if case.startswith('leftover'):
                    with open(backup_copy, 'w') as file:
                        file.write('prefs of an unfinished run\n')
                if case != 'leftover, no backups':
                    # the older backup holds a db, the newer one does not; one name is not
                    # a backup name
                    for name, with_db in [('toshy_20261201_101010', True),
                                            ('toshy_20261202_090807', False),
                                            ('toshy_notes', True)]:
                        os.makedirs(os.path.join(backups_dir, name))
                        if with_db:
                            with open(os.path.join(backups_dir, name, db_name), 'w') as file:
                                file.write('backed up prefs\n')
                if case in ['leftover, db this run', 'copy fails at backup']:
                    os.makedirs(toshy_dir)
                    with open(os.path.join(toshy_dir, db_name), 'w') as file:
                        file.write('prefs of this run\n')
                installer.cnfg = types.SimpleNamespace(
                    separator='-' * 8, toshy_dir_path=toshy_dir, db_file_name=db_name,
                    db_file_path=os.path.join(toshy_dir, db_name), backup_succeeded=None,
                    barebones_config=False, existing_cfg_slices=None, existing_cfg_data=None,
                    keymapper_tmp_path=os.path.join(source_dir, 'keymapper-tmp'),
                    config_backup_dir_path=None, db_copy_made_this_run=False)
                installer.backup_toshy_config()
                installer.install_toshy_files()
                restored = os.path.join(toshy_dir, db_name)
                notice = [line for line in warnings if 'earlier run' in line]
                if case == 'leftover, db this run':
                    with open(restored) as file:
                        assert file.read() == 'prefs of this run\n', case
                    assert not os.path.lexists(backup_copy), case
                    assert warnings == [] and errors == [], (case, warnings, errors)
                elif case == 'no leftover':
                    assert not os.path.lexists(restored), case
                    assert warnings == [] and errors == [], (case, warnings, errors)
                elif case == 'copy fails at backup':
                    # nothing to restore; the database is in this run's backup folder
                    assert not os.path.lexists(restored), case
                    with open(os.path.join(installer.cnfg.config_backup_dir_path,
                                            db_name)) as file:
                        assert file.read() == 'prefs of this run\n', case
                    assert warnings == [], (case, warnings)
                    assert any('Problem copying preferences db file to ' + ascii(work_dir)
                                in line for line in errors), errors
                else:
                    assert not os.path.lexists(restored), case
                    with open(backup_copy) as file:
                        assert file.read() == 'prefs of an unfinished run\n', case
                    assert errors == [], (case, errors)
                    assert len(notice) == 1 and ascii(backup_copy) in notice[0], warnings
                    text = '\n'.join(warnings)
                    if case == 'leftover, no backups':
                        assert 'Backups of the config folder are kept in ' + ascii(
                            backups_dir) in text, warnings
                    else:
                        assert ('The newest backup folder holding a preferences db file is '
                                + ascii(os.path.join(backups_dir, 'toshy_20261201_101010'))
                                in text), warnings
                    command = (f'cp -- {ascii(backup_copy)} '
                                f'{installer.shlex.quote(restored)}')
                    assert command in text, (command, warnings)
    finally:
        installer.print = saved_module_print
        installer.error = saved_error
        installer.warn = saved_warn
        installer.this_file_dir = saved_source
        installer.home_dir = saved_home
        if saved_cnfg is None:
            if hasattr(installer, 'cnfg'):
                del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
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
        test_path_entries_compared_whole,
        test_long_trailing_slash_run_in_path,
        test_sigterm_removes_private_folder,
        test_restored_db_copy_removed,
        test_unremovable_db_copy_not_restored_later,
        test_unrestored_db_copy_notice,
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
