#!/usr/bin/env python3
"""
tests/test_setup_polo_elevated_step.py

Tests for the Polo helper's elevated step in 'setup_toshy.py' (polo_elevated_program), run as
this user with the owner override that only tests pass ('--test-owner-uid', honoured only when
the program is not running as root), against scratch prefixes. Another account is played by a
thread that changes names while the step runs: a top folder swapped for a link to a victim
folder after the check, another folder renamed into its place, a prefix spelled with '..'
through a link, a name flipped to a link and back in a loop, an old tree with a folder that
others can write being written while it is removed, a name planted where the check saw none,
the staging folder swapped or holding a link or a named pipe, every limit, and the removal
mode under the same changes. The victim folder must be unchanged after every run, and every
run has a hard time limit. One more test plants a '.pth' file in the site folder of the
interpreter that runs the step and checks that it does not run.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning
test functions).
"""
__version__ = '20261213'

import io
import os
import sys
import time
import stat
import types
import shutil
import signal
import builtins
import tempfile
import threading
import contextlib
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

if 'setup_toshy' not in sys.modules:
    _fake_logger = types.ModuleType('toshy_common.logger')
    _fake_logger.debug = lambda *args, **kwargs: None
    _fake_logger.error = lambda *args, **kwargs: None
    _fake_logger.warn = lambda *args, **kwargs: None
    _fake_logger.info = lambda *args, **kwargs: None
    _fake_logger.VERBOSE = False
    _fake_logger.FLUSH = False
    sys.modules.setdefault('toshy_common.logger', _fake_logger)
    # As in test_setup_polo_provider.py: put back what importing the script changes
    _saved_environ = dict(os.environ)
    _saved_print = builtins.print
    _saved_sys_path = list(sys.path)
    _saved_sys_prefix = sys.prefix
    _import_runtime_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-runtime-')
    os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
    import setup_toshy as installer
    os.environ.clear()
    os.environ.update(_saved_environ)
    builtins.print = _saved_print
    sys.path[:] = _saved_sys_path
    sys.prefix = _saved_sys_prefix
    shutil.rmtree(_import_runtime_dir, ignore_errors=True)
else:
    installer = sys.modules['setup_toshy']

NAME = 'toshy-provider'
HELPER = 'toshy-window-info'
# The helper's interpreter in these tests: the real one running them (the uninstall test runs the
# removal step with it, as the installer runs it with the installed helper's interpreter)
STEP_INTERP = os.path.realpath(sys.executable)
LOOP_RUNS = 40


@contextlib.contextmanager
def _time_limit(seconds, what):
    """Fail instead of hanging: SIGALRM after 'seconds'."""
    def on_alarm(signum, frame):
        raise AssertionError(f'time limit of {seconds} s reached: {what}')
    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _write(path, text='x\n', mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as file:
        file.write(text)
    os.chmod(path, mode)


def _identity(path):
    try:
        path_stat = os.lstat(path)
    except FileNotFoundError:
        return 'absent'
    return f'{path_stat.st_dev}:{path_stat.st_ino}'


def _step(args, timeout=60):
    """Run the elevated step as this user, with this Python and '-I -S' as the installer does."""
    cmd_lst = ([sys.executable, '-I', '-S', '-c', installer.polo_elevated_program] + list(args) +
               ['--test-owner-uid', str(os.getuid())])
    return subprocess.run(cmd_lst, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)


def _snapshot(root):
    """Everything under 'root' (not following links): path, type, mode, size, content or target."""
    items = []
    for dir_path, dir_names, file_names in os.walk(root):
        dir_names.sort()
        for name in sorted(dir_names + file_names) + ([] if dir_path != root else ['.']):
            path = os.path.normpath(os.path.join(dir_path, name))
            path_stat = os.lstat(path)
            if stat.S_ISLNK(path_stat.st_mode):
                detail = os.readlink(path)
            elif stat.S_ISREG(path_stat.st_mode):
                with open(path, 'rb') as file:
                    detail = file.read()
            else:
                detail = ''
            items.append((os.path.relpath(path, root), stat.S_IFMT(path_stat.st_mode),
                          stat.S_IMODE(path_stat.st_mode), path_stat.st_ino, detail))
    return items


class _Scene:
    """A scratch prefix with 'lib' and 'libexec', a staging folder laid out as the installer
    stages the helper, and a victim folder that no run may change."""

    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.prefix = os.path.join(work_dir, 'prefix')
        self.stage = os.path.join(work_dir, 'stage')
        self.victim = os.path.join(work_dir, 'victim')
        os.makedirs(os.path.join(self.prefix, 'lib'))
        os.makedirs(os.path.join(self.prefix, 'libexec'))
        os.mkdir(self.stage, 0o700)
        site = os.path.join(self.stage, 'lib', NAME, 'site')
        _write(os.path.join(site, 'pywayland', '__init__.py'), 'version = 1\n')
        _write(os.path.join(site, 'pywayland', 'protocol', 'core.py'), 'core\n')
        _write(os.path.join(site, 'cffi', 'api.py'), 'api\n')
        _write(os.path.join(site, '_cffi_backend.so'), 'elf\n', 0o755)
        exec_dir = os.path.join(self.stage, 'libexec', NAME)
        _write(os.path.join(exec_dir, 'protocols_scanner_0419', 'scan.py'), 'scan\n')
        _write(os.path.join(exec_dir, HELPER), f'#!{STEP_INTERP} -I\nprint(1)\n', 0o755)
        _write(os.path.join(self.victim, 'site', 'data'), 'precious\n')
        _write(os.path.join(self.victim, 'keep', 'deep', 'file.py'), 'two\n')
        os.makedirs(os.path.join(self.victim, 'shared'))
        os.chmod(os.path.join(self.victim, 'shared'), 0o777)
        os.symlink('/etc/hostname', os.path.join(self.victim, 'alink'))
        self.victim_before = _snapshot(self.victim)

    def top(self, sub):
        return os.path.join(self.prefix, sub, NAME)

    def install(self, libexec_want=None, lib_want=None, stage=None, stage_uid=None, timeout=60):
        return _step(['install', self.prefix, stage or self.stage, str(os.getuid() if stage_uid is None else stage_uid),
                      _identity(self.top('libexec')) if libexec_want is None else libexec_want,
                      _identity(self.top('lib')) if lib_want is None else lib_want], timeout=timeout)

    def remove(self, libexec_want=None, lib_want=None):
        return _step(['remove', self.prefix,
                      _identity(self.top('libexec')) if libexec_want is None else libexec_want,
                      _identity(self.top('lib')) if lib_want is None else lib_want])

    def installed_matches(self):
        wanted = installer.polo_build_manifest(self.stage)
        return installer.polo_manifest_differences(wanted, installer.polo_build_manifest(self.prefix)) == []

    def victim_unchanged(self):
        return _snapshot(self.victim) == self.victim_before


def _refused(result, *parts):
    assert result.returncode == 3, (result.returncode, result.stderr)
    assert result.stderr.startswith('refused: '), result.stderr
    for part in parts:
        assert part in result.stderr, (part, result.stderr)


class _Racer:
    """Another account, played by a thread: runs 'step_fn' over and over until stopped. Steps
    that fail (a name already gone) are ignored, as a real attacker's would be."""

    def __init__(self, step_fn):
        self.step_fn = step_fn
        self.stop_event = threading.Event()
        self.count = 0
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self.stop_event.is_set() and self.count < 1000000:
            try:
                self.step_fn()
            except OSError:
                pass
            self.count += 1

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc_info):
        self.stop_event.set()
        self.thread.join(30)
        assert not self.thread.is_alive(), 'the racing thread did not stop'


def _flipper(top, victim):
    """Rename the top folder away, put a link to the victim at its name, then put it back."""
    real = top + '.real'

    def flip():
        os.rename(top, real)
        try:
            os.symlink(victim, top)
            os.unlink(top)
        finally:
            os.rename(real, top)
    return flip


def test_swap_and_rename_after_the_check():
    """The round-6 swap (the top folder replaced by a link to another folder after the check),
    another folder renamed into its place, and a name planted where the check saw none: each is
    refused, and the other folder is unchanged."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'swap and rename'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            lib_top = scene.top('lib')
            libexec_id, lib_id = _identity(scene.top('libexec')), _identity(lib_top)

            # Swap: the checked folder moved away, a link to the victim at its name
            os.rename(lib_top, lib_top + '.moved')
            os.symlink(scene.victim, lib_top)
            _refused(scene.install(libexec_id, lib_id), lib_top, 'without following a link')
            _refused(scene.remove(libexec_id, lib_id), lib_top, 'without following a link')
            assert scene.victim_unchanged()
            os.unlink(lib_top)

            # Another folder (owned by the same account, as root's would be) renamed into place
            other = os.path.join(scene.prefix, 'lib', 'otherpkg')
            _write(os.path.join(other, 'data.txt'), 'keepme\n')
            other_before = _snapshot(other)
            os.rename(other, lib_top)
            _refused(scene.install(libexec_id, lib_id), lib_top, 'is not the folder that was checked')
            _refused(scene.remove(libexec_id, lib_id), lib_top, 'is not the folder that was checked')
            os.rename(lib_top, other)
            assert _snapshot(other) == other_before

            # A folder or a link planted where the check saw no folder
            os.rename(lib_top + '.moved', lib_top)
            shutil.rmtree(lib_top)
            os.mkdir(lib_top)
            _refused(scene.install(libexec_id, 'absent'), lib_top, 'appeared after the check')
            os.rmdir(lib_top)
            os.symlink(scene.victim, lib_top)
            _refused(scene.install(libexec_id, 'absent'), lib_top, 'appeared after the check')
            assert scene.victim_unchanged()
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_swap_and_rename_after_the_check')
    return True


def test_dotdot_prefix_through_a_link():
    """A prefix spelled with '..' after a link ('<dir>/link/../b', the link pointing into another
    account's folder): the system resolves it, and the step acts only on what it pins there. A
    link planted at the top folder's name is refused; without it the step installs."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'dotdot prefix'):
            scene = _Scene(os.path.join(work_dir, 'scene'))
            other_home = os.path.join(work_dir, 'other')
            os.makedirs(os.path.join(other_home, 'sub'))
            os.makedirs(os.path.join(other_home, 'b', 'lib'))
            os.makedirs(os.path.join(work_dir, 'b'))
            os.symlink(os.path.join(other_home, 'sub'), os.path.join(work_dir, 'link'))
            scene.prefix = os.path.join(work_dir, 'link', '..', 'b')     # resolves to other/b
            os.symlink(scene.victim, os.path.join(other_home, 'b', 'lib', NAME))
            _refused(scene.install('absent', 'absent'), 'appeared after the check')
            assert scene.victim_unchanged()
            os.unlink(os.path.join(other_home, 'b', 'lib', NAME))
            # Both top folders are pinned before either is created: the refused run left nothing
            assert not os.path.lexists(os.path.join(other_home, 'b', 'libexec', NAME))
            assert not os.path.lexists(os.path.join(other_home, 'b', 'libexec'))
            assert scene.install().returncode == 0
            assert os.path.isdir(os.path.join(other_home, 'b', 'lib', NAME, 'site', 'pywayland'))
            assert not os.path.exists(os.path.join(work_dir, 'b', 'lib'))
            assert scene.victim_unchanged()
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_dotdot_prefix_through_a_link')
    return True


def test_flip_loop_during_install_and_removal():
    """A thread flips the lib top folder to a link to the victim and back while the step runs,
    LOOP_RUNS times for the install and for the removal: each run either completes (installed
    tree equal to the stage, or both folders gone) or is refused, and the victim is unchanged."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    outcomes = {'install': [0, 0], 'remove': [0, 0]}
    try:
        with _time_limit(600, 'flip loop'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            libexec_id, lib_id = _identity(scene.top('libexec')), _identity(scene.top('lib'))
            for _run in range(LOOP_RUNS):
                with _Racer(_flipper(scene.top('lib'), scene.victim)):
                    result = scene.install(libexec_id, lib_id)
                assert result.returncode in (0, 3), result.stderr
                outcomes['install'][result.returncode == 3] += 1
                assert scene.victim_unchanged(), result.stderr
                assert _identity(scene.top('lib')) == lib_id
                if result.returncode == 0:
                    assert scene.installed_matches()
            template = os.path.join(work_dir, 'template')
            shutil.copytree(scene.prefix, template, symlinks=True)
            for _run in range(LOOP_RUNS):
                shutil.rmtree(scene.prefix)
                shutil.copytree(template, scene.prefix, symlinks=True)
                libexec_id, lib_id = _identity(scene.top('libexec')), _identity(scene.top('lib'))
                with _Racer(_flipper(scene.top('lib'), scene.victim)):
                    result = scene.remove(libexec_id, lib_id)
                assert result.returncode in (0, 3), result.stderr
                outcomes['remove'][result.returncode == 3] += 1
                assert scene.victim_unchanged(), result.stderr
                if result.returncode == 0:
                    assert not os.path.lexists(scene.top('lib')) and not os.path.lexists(scene.top('lib') + '.real')
                    assert not os.path.lexists(scene.top('libexec'))
    finally:
        shutil.rmtree(work_dir)
    print(f"PASS test_flip_loop_during_install_and_removal (completed, refused: {outcomes})")
    return True


def test_writable_old_folder_written_during_removal():
    """An old tree with a folder that others can write, written by a free-running thread through
    its own descriptor (so it keeps writing wherever the folder moves) and with a name in it
    flipped to a link to the victim: each install either completes or is refused, and the victim
    is unchanged. Whether the writer keeps up with the removal depends on the scheduler, so the
    outcome is not asserted; test_removal_bound_between_passes reaches the bound every time."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    outcomes = [0, 0]
    try:
        with _time_limit(600, 'writable old folder'):
            scene = _Scene(work_dir)
            for _run in range(LOOP_RUNS // 4):
                assert scene.install().returncode == 0
                pkg = os.path.join(scene.top('lib'), 'site', 'pywayland')
                os.chmod(pkg, 0o777)
                for num in range(5):
                    _write(os.path.join(pkg, f'old{num}.py'))
                os.makedirs(os.path.join(pkg, 'inner', 'deeper'))
                pkg_fd = os.open(pkg, os.O_RDONLY | os.O_DIRECTORY)
                counter = [0]

                def write_and_flip():
                    counter[0] += 1
                    file_fd = os.open(f'new{counter[0] % 7}-{counter[0] % 3}', os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=pkg_fd)
                    os.close(file_fd)
                    os.rename('inner', 'inner.away', src_dir_fd=pkg_fd, dst_dir_fd=pkg_fd)
                    os.symlink(scene.victim, 'inner', dir_fd=pkg_fd)
                    os.unlink('inner', dir_fd=pkg_fd)
                    os.rename('inner.away', 'inner', src_dir_fd=pkg_fd, dst_dir_fd=pkg_fd)
                try:
                    with _Racer(write_and_flip):
                        result = scene.install()
                finally:
                    os.close(pkg_fd)
                assert result.returncode in (0, 3), result.stderr
                outcomes[result.returncode == 3] += 1
                if result.returncode == 3:
                    assert ('still changed after ' in result.stderr or 'changed while' in result.stderr
                            or 'without following a link' in result.stderr), result.stderr
                assert scene.victim_unchanged(), result.stderr
                for name in os.listdir(scene.top('lib')):
                    if name.startswith('.site.'):
                        _remove_tree(os.path.join(scene.top('lib'), name))
    finally:
        _remove_tree(work_dir)
    print(f'PASS test_writable_old_folder_written_during_removal (completed, refused: {outcomes})')
    return True


def _step_with_pass_hook(args, on_pass, timeout=60):
    """Run the elevated step as _step() does, with the test-only pass hook: 'on_pass(where)' is
    called after each removal pass, while the step waits for it."""
    to_step_read, to_step_write = os.pipe()
    from_step_read, from_step_write = os.pipe()
    cmd_lst = ([sys.executable, '-I', '-S', '-c', installer.polo_elevated_program] + list(args) +
               ['--test-pass-fds', str(to_step_read), str(from_step_write),
                '--test-owner-uid', str(os.getuid())])
    try:
        proc = subprocess.Popen(cmd_lst, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, pass_fds=(to_step_read, from_step_write))
    finally:
        os.close(to_step_read)
        os.close(from_step_write)
    try:
        with os.fdopen(from_step_read, 'rb') as reports:
            for line in reports:
                on_pass(line.decode('utf-8', 'surrogateescape').rstrip('\n'))
                os.write(to_step_write, b'x')
        stdout_text, stderr_text = proc.communicate(timeout=timeout)
    finally:
        os.close(to_step_write)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    return subprocess.CompletedProcess(cmd_lst, proc.returncode, stdout_text, stderr_text)


def test_removal_bound_between_passes():
    """Driven through the test-only pass hook, so the same thing happens on every run: an entry
    added to a folder of the old tree after each removal pass over it (as another account that
    can write it would) ends the install, and the removal, at exactly
    polo_elevated_remove_passes passes, refused before the folder is given up; the victim is
    unchanged. Without additions the same runs complete."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    passes = installer.polo_elevated_remove_passes
    try:
        with _time_limit(120, 'removal bound'):
            scene = _Scene(work_dir)
            for mode in ('install', 'remove'):
                for add_entries in (True, False):
                    for sub in ('lib', 'libexec'):
                        _remove_tree(scene.top(sub))
                    assert scene.install('absent', 'absent').returncode == 0
                    pkg = os.path.join(scene.top('lib'), 'site', 'pywayland')
                    for num in range(5):
                        _write(os.path.join(pkg, f'old{num}.py'))
                    over_pkg = []

                    def on_pass(where):
                        if where.endswith('/pywayland'):
                            over_pkg.append(where)
                            if add_entries and len(over_pkg) < 20:
                                _write(os.path.join(where, f'added{len(over_pkg)}.py'))
                    args = (['install', scene.prefix, scene.stage, str(os.getuid())] if mode == 'install'
                            else ['remove', scene.prefix])
                    args += [_identity(scene.top('libexec')), _identity(scene.top('lib'))]
                    if mode == 'install':
                        _write(os.path.join(scene.stage, 'libexec', NAME, HELPER),
                               f'#!/usr/bin/python3 -I\nprint({len(over_pkg) + 2})\n', 0o755)
                    result = _step_with_pass_hook(args, on_pass)
                    case = (mode, add_entries)
                    if add_entries:
                        _refused(result, f'still changed after {passes} passes')
                        assert len(over_pkg) == passes, (case, over_pkg)
                    else:
                        assert result.returncode == 0, (case, result.stderr)
                        assert len(over_pkg) == 1, (case, over_pkg)
                    assert scene.victim_unchanged(), case
    finally:
        _remove_tree(work_dir)
    print('PASS test_removal_bound_between_passes')
    return True


def test_top_folder_swapped_before_its_removal():
    """Driven through the pass hook: after the pass that empties a top folder, another empty
    folder is put at its name (the real one renamed aside), as an account that can rename
    entries in '<prefix>/lib' could. The step opens the name again before removing it, finds a
    folder other than the one it pinned, and refuses: the substituted folder stays."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'top swapped before removal'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            for sub in ('lib', 'libexec'):
                top = scene.top(sub)
                if not os.path.lexists(top):
                    assert scene.install().returncode == 0
                other = os.path.join(scene.prefix, sub, 'other-empty-folder')
                os.mkdir(other)
                other_ino = os.lstat(other).st_ino
                swaps = []

                def on_pass(where):
                    if where == top and not swaps:
                        os.rename(top, top + '.moved')
                        os.rename(other, top)
                        swaps.append(where)
                args = ['remove', scene.prefix, _identity(scene.top('libexec')), _identity(scene.top('lib'))]
                result = _step_with_pass_hook(args, on_pass)
                _refused(result, 'was replaced while it was being removed')
                assert swaps == [top], (sub, swaps)
                assert os.lstat(top).st_ino == other_ino, sub
                assert os.path.isdir(top + '.moved'), sub
                os.rmdir(top)
                os.rename(top + '.moved', top)
                _remove_tree(top)
                assert scene.victim_unchanged(), sub
    finally:
        _remove_tree(work_dir)
    print('PASS test_top_folder_swapped_before_its_removal')
    return True


def test_folders_locked_before_their_entries_go():
    """Driven through the pass hook: a folder of the old tree that group and others could write
    (mode 0777), and the top folders, are owned by the step's owner (the test override: this
    user) with mode 0755 when the first removal pass over them has run, so no other account can
    add to them while they are removed, and the installer can still read what is left."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'locked before removal'):
            scene = _Scene(work_dir)
            for mode in ('install', 'remove'):
                for sub in ('lib', 'libexec'):
                    _remove_tree(scene.top(sub))
                assert scene.install('absent', 'absent').returncode == 0
                pkg = os.path.join(scene.top('lib'), 'site', 'pywayland')
                for num in range(3):
                    _write(os.path.join(pkg, f'old{num}.py'))
                os.chmod(pkg, 0o777)
                seen = {}

                def on_pass(where):
                    if where.endswith('/pywayland') or where in (scene.top('lib'), scene.top('libexec')):
                        if where not in seen and os.path.lexists(where):
                            where_stat = os.lstat(where)
                            seen[where] = (where_stat.st_uid, stat.S_IMODE(where_stat.st_mode))
                args = (['install', scene.prefix, scene.stage, str(os.getuid())] if mode == 'install'
                        else ['remove', scene.prefix])
                args += [_identity(scene.top('libexec')), _identity(scene.top('lib'))]
                result = _step_with_pass_hook(args, on_pass)
                assert result.returncode == 0, (mode, result.stderr)
                # The install removes the old site after renaming it to '.site.old'
                pkg_seen = [owner_mode for where, owner_mode in seen.items() if where.endswith('/pywayland')]
                assert pkg_seen == [(os.getuid(), 0o755)], (mode, seen)
                if mode == 'remove':
                    for sub in ('lib', 'libexec'):
                        assert seen.get(scene.top(sub)) == (os.getuid(), 0o755), (mode, sub, seen)
                assert scene.victim_unchanged(), mode
    finally:
        _remove_tree(work_dir)
    print('PASS test_folders_locked_before_their_entries_go')
    return True


def test_staged_count_agrees_with_the_step():
    """The installer's staging and the elevated step count the same entries: a source whose
    staged tree holds exactly polo_walk_total_entries_limit entries (with a '__pycache__'
    folder that the copy leaves out, and that is not counted) is staged and installed; one
    entry more is refused by the staging, and the same tree handed to the step is refused by
    it, both naming the entries limit."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    limit = installer.polo_walk_total_entries_limit
    try:
        with _time_limit(180, 'staged count'):
            scene = _Scene(work_dir)
            src_dir = os.path.join(work_dir, 'source')
            _write(os.path.join(src_dir, installer.polo_trusted_component), '#!/usr/bin/python3\nprint(1)\n', 0o755)
            _write(os.path.join(src_dir, 'protocols_scanner_0419', 'scan.py'), 'scan\n')
            for total in (limit, limit + 1):
                item = os.path.join(work_dir, f'site-{total}', 'pywayland')
                # More cached entries than the sources leave uncounted (the helper, the scanner
                # folder, 'site' and the item itself), so counting them would refuse at the limit
                for num in range(6):
                    _write(os.path.join(item, '__pycache__', f'mod{num}.cpython.pyc'), 'cache\n')
                # Staged: helper, scanner folder, its file; 'site', 'pywayland', five folders
                files_left = total - 10
                for folder_num in range(5):
                    count = files_left // (5 - folder_num)
                    files_left -= count
                    folder = os.path.join(item, f'part{folder_num}')
                    os.makedirs(folder)
                    for file_num in range(count):
                        open(os.path.join(folder, f'm{file_num}.py'), 'w').close()
                stage = tempfile.mkdtemp(prefix='stage-', dir=work_dir)
                try:
                    installer.polo_stage_files(stage, src_dir, [item], STEP_INTERP)
                    staged = True
                except installer.PoloTreeProblem as tree_problem:
                    staged = False
                    assert f'hold more than {limit} entries' in str(tree_problem), tree_problem
                if total == limit:
                    assert staged
                    result = scene.install(stage=stage)
                    assert result.returncode == 0, result.stderr
                else:
                    assert not staged
                    # The same tree, staged by hand, handed to the step
                    _remove_tree(stage)
                    stage = tempfile.mkdtemp(prefix='stage-', dir=work_dir)
                    exec_dir = os.path.join(stage, 'libexec', NAME)
                    shutil.copytree(os.path.join(src_dir, 'protocols_scanner_0419'),
                                    os.path.join(exec_dir, 'protocols_scanner_0419'))
                    _write(os.path.join(exec_dir, HELPER), f'#!{STEP_INTERP} -I\nprint(1)\n', 0o755)
                    shutil.copytree(item, os.path.join(stage, 'lib', NAME, 'site', 'pywayland'),
                                    ignore=installer.polo_stage_ignore_fn)
                    result = scene.install(stage=stage)
                    _refused(result, f'the trees hold more than {limit} entries')
                assert scene.victim_unchanged(), total
    finally:
        _remove_tree(work_dir)
    print('PASS test_staged_count_agrees_with_the_step')
    return True


def _remove_tree(path):
    """rmtree() that first makes every folder writable (a test may leave 0700 or 0555 ones)."""
    for dir_path, _dir_names, _file_names in os.walk(path):
        if not os.path.islink(dir_path):
            os.chmod(dir_path, 0o755)
    shutil.rmtree(path, ignore_errors=True)


def test_group_writable_parents_and_top():
    """Debian's root:staff 2775 layout: the prefix and 'lib' are group-writable with the set-group
    bit, the top folders absent. The step creates them, owned by the step's owner, mode 0755
    (without the inherited set-group bit). A top folder that group and others can write is
    repaired to 0755, and its content replaced."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'group-writable layout'):
            scene = _Scene(work_dir)
            for path in [scene.prefix, os.path.join(scene.prefix, 'lib')]:
                os.chmod(path, 0o2775)
            assert scene.install('absent', 'absent').returncode == 0
            for sub in ('lib', 'libexec'):
                top_stat = os.lstat(scene.top(sub))
                assert stat.S_IMODE(top_stat.st_mode) == 0o755, (sub, oct(top_stat.st_mode))
                assert top_stat.st_uid == os.getuid()
            assert scene.installed_matches()
            os.chmod(scene.top('lib'), 0o777)
            _write(os.path.join(scene.top('lib'), 'site', 'planted.pth'), 'import os\n')
            assert scene.install().returncode == 0
            assert stat.S_IMODE(os.lstat(scene.top('lib')).st_mode) == 0o755
            assert scene.installed_matches()
    finally:
        _remove_tree(work_dir)
    print('PASS test_group_writable_parents_and_top')
    return True


def test_staging_folder_is_pinned_and_checked():
    """The staging folder must be a folder (not a link) owned by the uid passed, mode 0700;
    inside it only folders and regular files are copied: a link or a named pipe, the helper
    itself as a link included, is refused (without waiting on the pipe) by the checks before
    anything in the prefix changes."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'staging folder'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            before = _snapshot(scene.prefix)
            _refused(scene.install(stage_uid=os.getuid() + 1), 'is not owned by uid')
            os.chmod(scene.stage, 0o755)
            _refused(scene.install(), 'with mode 0o700')
            os.chmod(scene.stage, 0o700)
            link_stage = os.path.join(work_dir, 'stage-link')
            os.symlink(scene.stage, link_stage)
            _refused(scene.install(stage=link_stage), 'without following a link')
            assert _snapshot(scene.prefix) == before

            site = os.path.join(scene.stage, 'lib', NAME, 'site')
            os.symlink(scene.victim, os.path.join(site, 'zz-link'))
            _refused(scene.install(), 'zz-link', 'is a symbolic link, not a file or folder')
            assert _snapshot(scene.prefix) == before
            os.unlink(os.path.join(site, 'zz-link'))
            os.mkfifo(os.path.join(site, 'cffi', 'zz-pipe'))
            _refused(scene.install(timeout=30), 'zz-pipe', 'is a named pipe (FIFO), not a file or folder')
            assert _snapshot(scene.prefix) == before
            os.unlink(os.path.join(site, 'cffi', 'zz-pipe'))
            # The helper itself as a link
            helper = os.path.join(scene.stage, 'libexec', NAME, HELPER)
            real_helper = os.path.join(work_dir, 'helper.real')
            os.rename(helper, real_helper)
            os.symlink(real_helper, helper)
            _refused(scene.install(), HELPER, 'is a symbolic link, not a file or folder')
            assert _snapshot(scene.prefix) == before
            os.unlink(helper)
            os.rename(real_helper, helper)
            assert scene.install().returncode == 0 and scene.installed_matches()
            assert scene.victim_unchanged()
    finally:
        _remove_tree(work_dir)
    print('PASS test_staging_folder_is_pinned_and_checked')
    return True


def test_limits_in_stage_and_old_tree():
    """Each walk limit, in the staging folder (at the limit installs, one past is refused) and
    in an old tree that the step would remove (refused before anything changes)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    depth_limit = installer.polo_walk_depth_limit
    folder_limit = installer.polo_walk_folder_entries_limit
    total_limit = installer.polo_walk_total_entries_limit
    path_limit = installer.polo_walk_path_bytes_limit
    file_limit = installer.polo_manifest_file_limit
    bytes_limit = installer.polo_manifest_total_limit
    try:
        with _time_limit(300, 'limits'):
            scene = _Scene(os.path.join(work_dir, 'scene'))
            site = os.path.join(scene.stage, 'lib', NAME, 'site')

            def entries_now():
                return sum(len(dirs) + len(files) for root in (os.path.join(scene.stage, 'lib', NAME),
                                                                os.path.join(scene.stage, 'libexec', NAME))
                           for _path, dirs, files in os.walk(root))

            def plant_depth(base, extra):
                # 'site' is one folder below the top folder
                path = os.path.join(base, *(['deeper'] * (depth_limit - 1 + extra)))
                os.makedirs(path)
                return 'nested more than'

            def plant_folder(base, extra):
                many = os.path.join(base, 'zz_many')
                os.mkdir(many)
                for num in range(folder_limit + extra):
                    open(os.path.join(many, f'f{num}'), 'w').close()
                return 'holds more than'

            def plant_total(base, extra):
                count = total_limit + extra - entries_now()
                num = 0
                while count > 0:
                    folder = os.path.join(base, f'zz_fill{num}')
                    os.mkdir(folder)
                    count -= 1
                    for file_num in range(min(count, folder_limit - 7)):
                        open(os.path.join(folder, f'f{file_num}'), 'w').close()
                    count -= min(count, folder_limit - 7)
                    num += 1
                return 'hold more than'

            def plant_path(base, extra):
                # '/site/' + 255 bytes + '/' + name
                folder = os.path.join(base, 'a' * 255)
                os.mkdir(folder)
                open(os.path.join(folder, 'b' * (path_limit - 262 + extra)), 'w').close()
                return 'is longer than'

            def plant_file(base, extra):
                with open(os.path.join(base, 'zz_big.so'), 'wb') as file:
                    file.truncate(file_limit + extra)
                return 'is larger than'

            def plant_bytes(base, extra):
                left = bytes_limit + extra - sum(os.path.getsize(os.path.join(path, name))
                                                 for path, _dirs, files in os.walk(scene.stage) for name in files)
                num = 0
                while left > 0:
                    with open(os.path.join(base, f'zz_part{num}.so'), 'wb') as file:
                        file.truncate(min(left, file_limit))
                    left -= min(left, file_limit)
                    num += 1
                return 'add up to more than'

            plants = [('depth', plant_depth), ('folder-entries', plant_folder), ('total-entries', plant_total),
                      ('path-bytes', plant_path), ('file-bytes', plant_file), ('total-bytes', plant_bytes)]
            pristine = os.path.join(work_dir, 'pristine-stage')
            shutil.copytree(scene.stage, pristine)
            for plant_name, plant_fn in plants:
                for extra in (0, 1):
                    shutil.rmtree(scene.stage)
                    shutil.copytree(pristine, scene.stage)
                    os.chmod(scene.stage, 0o700)
                    part = plant_fn(site, extra)
                    for sub in ('lib', 'libexec'):
                        _remove_tree(scene.top(sub))
                    result = scene.install('absent', 'absent', timeout=120)
                    if extra:
                        # Refused by the checks, before the missing top folders are created
                        _refused(result, part)
                        assert not os.path.lexists(scene.top('lib')), plant_name
                        assert not os.path.lexists(scene.top('libexec')), plant_name
                    else:
                        assert result.returncode == 0, (plant_name, result.stderr)
                        assert scene.installed_matches(), plant_name

            # An old tree past a limit: refused before anything changes
            shutil.rmtree(scene.stage)
            shutil.copytree(pristine, scene.stage)
            os.chmod(scene.stage, 0o700)
            for plant_name, plant_fn in plants[:4]:
                for sub in ('lib', 'libexec'):
                    _remove_tree(scene.top(sub))
                assert scene.install('absent', 'absent').returncode == 0
                part = plant_fn(os.path.join(scene.top('lib'), 'site'), 1)
                before = _snapshot(scene.prefix)
                _refused(scene.install(timeout=120), part)
                assert _snapshot(scene.prefix) == before, plant_name
                _refused(scene.remove(), part)
                assert _snapshot(scene.prefix) == before, plant_name
    finally:
        _remove_tree(work_dir)
    print('PASS test_limits_in_stage_and_old_tree')
    return True


def _plant_long_file(top, leftover, canonical, path_bytes):
    """A file below 'top/leftover' whose path below the top folder, counted with 'canonical' in
    place of 'leftover' (as the walks count it), is 'path_bytes' long. Returns its path."""
    rest = path_bytes - len('/' + canonical + '/')
    parts = []
    while rest > 201:
        parts.append('p' * 200)
        rest -= 201
    parts.append('f' * rest)
    path = os.path.join(top, leftover, *parts)
    _write(path, 'long\n')
    assert len(('/' + canonical + '/' + '/'.join(parts)).encode()) == path_bytes
    return path


def test_interrupted_install_states_are_repaired():
    """An install stopped after its first change (an I/O error, a racing account) leaves the
    helper's names in one of a few states; the next install accepts each and repairs it, with a
    tree at the path limit below a leftover name (counted under the name it stands for), and
    refuses each before any change one byte past the limit, as the installer's walk does. The
    states: after the leftovers were removed and the new site built ('.site.new' present); after
    the libexec side was replaced around the old helper (also '.toshy-window-info.new'); between
    the two renames of the site swap ('.site.old' and '.site.new', no 'site'); after the site
    swap ('.site.old' present, old helper); after the helper rename ('.site.old' present). Also
    the reviewer's case: a tree installed with a path at the limit is updated."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    path_limit = installer.polo_walk_path_bytes_limit
    try:
        with _time_limit(240, 'interrupted states'):
            scene = _Scene(os.path.join(work_dir, 'scene'))
            stage_site = os.path.join(scene.stage, 'lib', NAME, 'site')
            stage_exec = os.path.join(scene.stage, 'libexec', NAME)

            def old_site(dest):
                _write(os.path.join(dest, 'pywayland', '__init__.py'), 'version = 0\n')
                _write(os.path.join(dest, 'cffi', 'old_api.py'), 'old\n')

            def old_exec(dest):
                _write(os.path.join(dest, 'protocols_scanner_0418', 'old.py'), 'old\n')
                _write(os.path.join(dest, HELPER), '#!/usr/bin/python3 -I\nprint(0)\n', 0o755)

            def new_site(dest):
                shutil.copytree(stage_site, dest)

            def new_exec(dest):
                shutil.copytree(stage_exec, dest)

            # (state, lib entries, libexec builder, the leftover that holds the long path)
            states = [
                ('site-new-built', {'site': old_site, '.site.new': new_site}, old_exec, '.site.new'),
                ('libexec-replaced', {'site': old_site, '.site.new': new_site},
                 lambda dest: (new_exec(dest), os.rename(os.path.join(dest, HELPER),
                                                         os.path.join(dest, '.' + HELPER + '.new')),
                               old_exec_helper_only(dest)), '.site.new'),
                ('between-site-renames', {'.site.old': old_site, '.site.new': new_site}, old_exec, '.site.old'),
                ('after-site-swap', {'.site.old': old_site, 'site': new_site},
                 lambda dest: (new_exec(dest), os.rename(os.path.join(dest, HELPER),
                                                         os.path.join(dest, '.' + HELPER + '.new')),
                               old_exec_helper_only(dest)), '.site.old'),
                ('after-helper-rename', {'.site.old': old_site, 'site': new_site}, new_exec, '.site.old'),
            ]

            def old_exec_helper_only(dest):
                _write(os.path.join(dest, HELPER), '#!/usr/bin/python3 -I\nprint(0)\n', 0o755)

            for state_name, lib_entries, exec_builder, long_in in states:
                for extra in (0, 1):
                    case = (state_name, extra)
                    for sub in ('lib', 'libexec'):
                        _remove_tree(scene.top(sub))
                    os.mkdir(scene.top('lib'))
                    for entry_name, builder in lib_entries.items():
                        builder(os.path.join(scene.top('lib'), entry_name))
                    exec_builder(scene.top('libexec'))
                    long_path = _plant_long_file(scene.top('lib'), long_in, 'site', path_limit + extra)
                    walk_problems = []
                    try:
                        for _item in installer.polo_walk_tree(scene.top('lib')):
                            pass
                    except installer.PoloTreeProblem as tree_problem:
                        walk_problems.append(str(tree_problem))
                    before = _snapshot(scene.prefix)
                    result = scene.install()
                    if extra:
                        _refused(result, 'is longer than %d bytes' % path_limit)
                        assert _snapshot(scene.prefix) == before, case
                        assert len(walk_problems) == 1 and 'is longer than' in walk_problems[0], (case, walk_problems)
                    else:
                        assert walk_problems == [], (case, walk_problems)
                        assert result.returncode == 0, (case, result.stderr)
                        assert scene.installed_matches(), case
                        assert sorted(os.listdir(scene.top('lib'))) == ['site'], case
                        assert sorted(os.listdir(scene.top('libexec'))) == sorted(os.listdir(stage_exec)), case
                        assert not os.path.lexists(long_path), case

            # The reviewer's case: installed with a path at the limit, then updated twice
            for sub in ('lib', 'libexec'):
                _remove_tree(scene.top(sub))
            _plant_long_file(os.path.join(scene.stage, 'lib', NAME), 'site', 'site', path_limit)
            assert scene.install('absent', 'absent').returncode == 0
            for version in (2, 3):
                _write(os.path.join(stage_exec, HELPER), f'#!/usr/bin/python3 -I\nprint({version})\n', 0o755)
                result = scene.install()
                assert result.returncode == 0, (version, result.stderr)
                assert scene.installed_matches() and sorted(os.listdir(scene.top('lib'))) == ['site'], version
            assert scene.victim_unchanged()
    finally:
        _remove_tree(work_dir)
    print('PASS test_interrupted_install_states_are_repaired')
    return True


def _wait_then(condition_fn, action_fn, stop_event, give_up_secs=60):
    """A thread body: poll 'condition_fn' until it holds (or 'stop_event' is set, or
    'give_up_secs' pass), then run 'action_fn' once. Returns a list that gets True when it ran."""
    done = []

    def body():
        deadline = time.monotonic() + give_up_secs
        while not stop_event.is_set() and time.monotonic() < deadline:
            try:
                if condition_fn():
                    action_fn()
                    done.append(True)
                    return
            except OSError:
                pass
    return body, done


def test_swap_while_the_step_works():
    """The top folder's name is swapped for a link to the victim while the step is copying into
    the folder it pinned (a thread waits for '.site.new' to appear): the step finishes in the
    folder it pinned, wherever that now is, and the victim is unchanged. The same swap while
    the removal empties the folder ends in a refusal, the victim unchanged."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(300, 'swap while the step works'):
            scene = _Scene(work_dir)
            # Enough files that the copy takes a while
            for folder_num in range(3):
                bulk = os.path.join(scene.stage, 'lib', NAME, 'site', f'bulk{folder_num}')
                os.makedirs(bulk)
                for file_num in range(800):
                    with open(os.path.join(bulk, f'f{file_num}.py'), 'w') as file:
                        file.write('x = 1\n')
            assert scene.install().returncode == 0
            lib_top = scene.top('lib')
            moved = lib_top + '.moved'
            stop_event = threading.Event()

            def swap():
                os.rename(lib_top, moved)
                os.symlink(scene.victim, lib_top)
            body, done = _wait_then(lambda: '.site.new' in os.listdir(lib_top), swap, stop_event)
            thread = threading.Thread(target=body, daemon=True)
            identities = (_identity(scene.top('libexec')), _identity(lib_top))
            thread.start()
            try:
                result = scene.install(*identities, timeout=120)
            finally:
                stop_event.set()
                thread.join(30)
            assert done, 'the swap did not happen during the copy'
            assert result.returncode == 0, result.stderr
            assert scene.victim_unchanged()
            os.unlink(lib_top)
            os.rename(moved, lib_top)
            assert scene.installed_matches()

            # The removal: the swap once the step has begun to empty the folder
            identities = (_identity(scene.top('libexec')), _identity(lib_top))
            stop_event = threading.Event()
            body, done = _wait_then(lambda: 'site' not in os.listdir(lib_top), swap, stop_event)
            thread = threading.Thread(target=body, daemon=True)
            thread.start()
            try:
                result = scene.remove(*identities)
            finally:
                stop_event.set()
                thread.join(30)
            assert done, 'the swap did not happen during the removal'
            _refused(result, lib_top, 'was replaced while it was being removed')
            assert scene.victim_unchanged()
            assert os.listdir(moved) == []
    finally:
        _remove_tree(work_dir)
    print('PASS test_swap_while_the_step_works')
    return True


@contextlib.contextmanager
def _installer_names(**replacements):
    """Replace names in the installer module for the duration, then put them back."""
    missing = object()
    saved = {name: getattr(installer, name, missing) for name in replacements}
    for name, value in replacements.items():
        setattr(installer, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(installer, name)
            else:
                setattr(installer, name, value)


def test_uninstall_acts_on_the_folders_it_examined():
    """The uninstall's own steps (the question, then the removal by the elevated step): a folder
    renamed into the helper's place between the question and the removal is refused by the
    step, one renamed in before the question is not offered for removal (its names are not the
    helper's); both keep their content. Without that, both folders are removed. The helper's own interpreter runs the
    step."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    printed = io.StringIO()
    errors = []
    try:
        with _time_limit(120, 'uninstall'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            other = os.path.join(scene.prefix, 'lib', 'otherpkg')
            _write(os.path.join(other, 'data.txt'), 'keepme\n')
            other_before = _snapshot(other)
            replacements = dict(
                cnfg=types.SimpleNamespace(priv_elev_cmd='env', separator='-' * 20),
                polo_install_prefix=scene.prefix,
                polo_install_paths=lambda prefix=scene.prefix: _real_paths_fn(prefix),
                polo_existing_paths_problem=lambda paths, prefix=scene.prefix: _real_existing_paths_problem(paths, prefix),
                polo_interpreter_file_problem=lambda path: None if path == STEP_INTERP else 'not this one',
                polo_elevated_test_args=['--test-owner-uid', str(os.getuid())],
                call_attn_to_pwd_prompt_if_needed=lambda: None,
                polo_signal_running_provider=lambda provider_path, after_msg: None,
                error=lambda message, *args, **kwargs: errors.append(str(message)),
                os=_RootOwnedOs(),
                input=lambda prompt='': 'y',
            )
            with _installer_names(**replacements), contextlib.redirect_stdout(printed):
                removal = installer.polo_ask_remove_helper_folders()
                assert removal['interp_path'] == STEP_INTERP, removal
                os.rename(scene.top('lib'), scene.top('lib') + '.moved')
                os.rename(other, scene.top('lib'))
                installer.polo_remove_helper_folders(removal)
                assert any('is not the folder that was checked' in line for line in printed.getvalue().splitlines()), printed.getvalue()
                os.rename(scene.top('lib'), other)
                assert _snapshot(other) == other_before
                # Renamed in before the question: not the helper's to delete, so not offered
                os.rename(other, scene.top('lib'))
                assert installer.polo_ask_remove_helper_folders() == {}
                assert "holds 'data.txt', which is not a name of the helper's layout" in errors[-1], errors
                assert (f"An administrator must first move or remove '{scene.top('lib')}/data.txt' by "
                        "hand") in printed.getvalue(), printed.getvalue()
                assert _snapshot(scene.top('lib')) == other_before
                os.rename(scene.top('lib'), other)
                os.rename(scene.top('lib') + '.moved', scene.top('lib'))
                removal = installer.polo_ask_remove_helper_folders()
                installer.polo_remove_helper_folders(removal)
            assert not os.path.lexists(scene.top('lib')) and not os.path.lexists(scene.top('libexec'))
            assert 'Removed the Polo helper folders.' in printed.getvalue(), printed.getvalue()
            assert _snapshot(other) == other_before
    finally:
        _remove_tree(work_dir)
    print('PASS test_uninstall_acts_on_the_folders_it_examined')
    return True


class _RootOwnedOs:
    """The installer's 'os' with lstat() and fstat() reporting root:root, as installed files
    would be."""

    def __getattr__(self, name):
        return getattr(os, name)

    def fstat(self, fd):
        fields = list(os.fstat(fd))
        fields[4], fields[5] = 0, 0
        return os.stat_result(fields)

    def lstat(self, path):
        fields = list(os.lstat(path))
        fields[4], fields[5] = 0, 0
        return os.stat_result(fields)


_real_paths_fn = installer.polo_install_paths
_real_existing_paths_problem = installer.polo_existing_paths_problem


def test_layout_names_cover_the_staged_tree():
    """Every name the staging puts directly in a top folder, from this Toshy folder's helper
    source, is in polo_layout_top_names (a new top-level name must be added there, or the
    elevated step would refuse the next install over it)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        stage = os.path.join(work_dir, 'stage')
        installer.polo_stage_files(stage, os.path.join(REPO_DIR, installer.polo_src_dir_name), [],
                                   STEP_INTERP)
        paths = installer.polo_install_paths(stage)
        for key in ('libexec_dir', 'lib_dir'):
            unknown = set(os.listdir(paths[key])) - set(installer.polo_layout_top_names[key])
            assert not unknown, (key, unknown)
        assert HELPER in os.listdir(paths['libexec_dir'])
    finally:
        _remove_tree(work_dir)
    print('PASS test_layout_names_cover_the_staged_tree')
    return True


def test_only_the_helpers_names_are_deleted():
    """Root deletes or replaces only a top folder whose entries all have names of the helper's
    layout. Another package's folder renamed into the helper's place before the check (so its
    identity is the one examined) is refused by the install and by the removal, its data kept;
    each known name alone is replaced; in a top folder that group and others can write, an
    unknown planted name is refused too, while a known name planted as a named pipe ('site') is
    replaced, as before."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(180, 'known names'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            lib_top, exec_top = scene.top('lib'), scene.top('libexec')

            # Another package's folder renamed in before the check
            other = os.path.join(scene.prefix, 'lib', 'otherpkg')
            _write(os.path.join(other, 'data.txt'), 'keepme\n')
            other_before = _snapshot(other)
            os.rename(lib_top, lib_top + '.ours')
            os.rename(other, lib_top)
            _refused(scene.install(), lib_top, "holds 'data.txt', which is not a name of the helper's layout")
            _refused(scene.remove(), lib_top, "holds 'data.txt', which is not a name of the helper's layout")
            assert _snapshot(lib_top) == other_before
            os.rename(lib_top, other)
            os.rename(lib_top + '.ours', lib_top)

            # Each known name alone is replaced
            known = [('lib', 'site', 'dir'), ('lib', '.site.new', 'dir'), ('lib', '.site.old', 'file'),
                     ('libexec', HELPER, 'file'), ('libexec', f'.{HELPER}.new', 'file'),
                     ('libexec', 'protocols_scanner_0418', 'dir'), ('libexec', 'protocols_scanner_0419', 'dir')]
            for sub, name, kind in known:
                for top in (lib_top, exec_top):
                    _remove_tree(top)
                    os.mkdir(top)
                target = os.path.join(scene.top(sub), name)
                if kind == 'dir':
                    _write(os.path.join(target, 'old.py'), 'old\n')
                else:
                    _write(target, 'old\n')
                result = scene.install()
                assert result.returncode == 0, (name, result.stderr)
                assert scene.installed_matches(), name
                assert set(installer.polo_layout_top_names[f'{sub}_dir']) >= {name}

            # A top folder others can write: an unknown planted name is not ours either
            os.chmod(lib_top, 0o777)
            _write(os.path.join(lib_top, 'planted'), 'other account\n')
            _refused(scene.install(), lib_top, "holds 'planted'")
            assert os.path.exists(os.path.join(lib_top, 'planted'))
            os.unlink(os.path.join(lib_top, 'planted'))
            shutil.rmtree(os.path.join(lib_top, 'site'))
            os.mkfifo(os.path.join(lib_top, 'site'))
            assert scene.install().returncode == 0
            assert stat.S_IMODE(os.lstat(lib_top).st_mode) == 0o755 and scene.installed_matches()
            assert scene.victim_unchanged()
    finally:
        _remove_tree(work_dir)
    print('PASS test_only_the_helpers_names_are_deleted')
    return True


def test_pth_file_of_the_interpreter_does_not_run():
    """The installer runs the step with '-I -S': a '.pth' file in the interpreter's own site
    folder does not run (here a venv's, which this user can write; with '-I' alone it would)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(180, 'pth file'):
            venv_dir = os.path.join(work_dir, 'venv')
            subprocess.run([sys.executable, '-m', 'venv', '--without-pip', venv_dir], check=True, timeout=120)
            venv_python = os.path.join(venv_dir, 'bin', 'python')
            site_dir = subprocess.run([venv_python, '-I', '-c', 'import sysconfig; print(sysconfig.get_paths()["purelib"])'],
                                      stdout=subprocess.PIPE, universal_newlines=True, check=True,
                                      timeout=60).stdout.strip()
            marker = os.path.join(work_dir, 'pth-ran')
            _write(os.path.join(site_dir, 'zz-planted.pth'), f'import os; open({marker!r}, "w").close()\n')
            prefix = os.path.join(work_dir, 'prefix')
            os.makedirs(prefix)
            saved_cnfg = getattr(installer, 'cnfg', None)
            installer.cnfg = types.SimpleNamespace(priv_elev_cmd='env')
            try:
                cmd_lst = installer.polo_elevated_cmd(venv_python, ['remove', prefix, 'absent', 'absent'])
            finally:
                installer.cnfg = saved_cnfg
            result = subprocess.run(cmd_lst, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            assert result.returncode == 0, result.stderr
            assert not os.path.exists(marker), 'the planted .pth file ran'
            # The same command without '-S' runs it: the test can see the difference
            subprocess.run([arg for arg in cmd_lst if arg != '-S'], stderr=subprocess.PIPE, timeout=60)
            assert os.path.exists(marker), 'the control run did not run the .pth file'
    finally:
        _remove_tree(work_dir)
    print('PASS test_pth_file_of_the_interpreter_does_not_run')
    return True


def test_owner_override_only_for_tests():
    """Without '--test-owner-uid' the step expects root as the owner, so as a user it refuses the
    folders it finds (and cannot pass for root); the installer adds no such argument."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-step-test-')
    try:
        with _time_limit(120, 'owner override'):
            scene = _Scene(work_dir)
            assert scene.install().returncode == 0
            cmd_lst = [sys.executable, '-I', '-S', '-c', installer.polo_elevated_program, 'remove', scene.prefix,
                       _identity(scene.top('libexec')), _identity(scene.top('lib'))]
            result = subprocess.run(cmd_lst, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
            if os.geteuid() != 0:
                _refused(result, f'is owned by uid {os.getuid()}, not by root')
            assert installer.polo_elevated_test_args == []
    finally:
        _remove_tree(work_dir)
    print('PASS test_owner_override_only_for_tests')
    return True


def main() -> int:
    test_fns = [
        test_swap_and_rename_after_the_check,
        test_dotdot_prefix_through_a_link,
        test_flip_loop_during_install_and_removal,
        test_writable_old_folder_written_during_removal,
        test_removal_bound_between_passes,
        test_top_folder_swapped_before_its_removal,
        test_folders_locked_before_their_entries_go,
        test_staged_count_agrees_with_the_step,
        test_swap_while_the_step_works,
        test_uninstall_acts_on_the_folders_it_examined,
        test_group_writable_parents_and_top,
        test_staging_folder_is_pinned_and_checked,
        test_limits_in_stage_and_old_tree,
        test_interrupted_install_states_are_repaired,
        test_layout_names_cover_the_staged_tree,
        test_only_the_helpers_names_are_deleted,
        test_pth_file_of_the_interpreter_does_not_run,
        test_owner_override_only_for_tests,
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
