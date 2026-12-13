#!/usr/bin/env python3
"""
tests/test_process_manager.py

Tests for 'toshy_common/process_manager.py': where the lockfiles live and when a PID read
from a lockfile is signalled.

The lockfile folder is this user's XDG_RUNTIME_DIR when it is an absolute path to a real
folder owned by this user; otherwise '/tmp/toshy_uid<uid>' (here a scratch folder in place
of '/tmp'), used only when it is a real folder owned by this user. When the name is taken
there is no lockfile. A PID from the lockfile is signalled only when the lockfile is a
regular file of this user holding a plain PID, and the process is this user's and runs the
same component. The kill function is replaced by a recorder: no real process is signalled.

'psutil' and the logger are stubbed before the import ('psutil' is not in the test venv).

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import stat
import time
import types
import shutil
import signal
import tempfile
import subprocess

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True

LOG_LINES: 'list[str]' = []

def _strict_log(*args, **kwargs):
    """Record a log line the way the real logger prints it: the text must encode as strict
    UTF-8 (a lone surrogate from an undecodable argument fails the test here)."""
    text = ' '.join(map(str, args))
    text.encode('utf-8', 'strict')
    LOG_LINES.append(text)


_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = _strict_log
_fake_logger.error = _strict_log
_fake_logger.VERBOSE = False
_fake_logger.FLUSH = False


class _FakePsutilProcess:
    def __init__(self, pid):
        self.pid = pid

    def status(self):
        return 'running'


_fake_psutil = types.ModuleType('psutil')
_fake_psutil.Process = _FakePsutilProcess
_fake_psutil.NoSuchProcess = type('NoSuchProcess', (Exception,), {})
_fake_psutil.STATUS_ZOMBIE = 'zombie'

_saved_modules = {name: sys.modules.get(name) for name in ['toshy_common.logger', 'psutil']}
sys.modules['toshy_common.logger'] = _fake_logger
sys.modules['psutil'] = _fake_psutil
import toshy_common.process_manager as process_manager
for _name, _module in _saved_modules.items():
    if _module is None:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _module

EUID = os.geteuid()
USER_DIR_NAME = f'toshy_uid{os.getuid()}'


class _Scratch:
    """A scratch shared root and runtime folder; puts the module and environment back after."""

    def __init__(self):
        self.root = None

    def __enter__(self):
        self._saved_env = os.environ.get('XDG_RUNTIME_DIR')
        self._saved_root = process_manager.shared_tmp_root
        self._saved_umask = os.umask(0o022)
        os.umask(self._saved_umask)
        self.root = tempfile.mkdtemp(prefix='toshy-procmgr-test-')
        self.shared_root = os.path.join(self.root, 'shared')
        os.mkdir(self.shared_root)
        os.chmod(self.shared_root, 0o1777)
        self.user_dir = os.path.join(self.shared_root, USER_DIR_NAME)
        process_manager.shared_tmp_root = self.shared_root
        os.environ.pop('XDG_RUNTIME_DIR', None)
        LOG_LINES.clear()
        return self

    def manager(self, component: str = 'tray') -> 'process_manager.ProcessManager':
        saved_handlers = {sig: signal.getsignal(sig) for sig in [signal.SIGINT, signal.SIGQUIT]}
        try:
            mgr = process_manager.ProcessManager(component, f'Test {component}')
        finally:
            for sig, handler in saved_handlers.items():
                signal.signal(sig, handler)
        mgr.kills = []
        mgr.kill_fn = lambda pid, sig: mgr.kills.append((pid, sig))
        return mgr

    def __exit__(self, *exc_info):
        if self._saved_env is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = self._saved_env
        process_manager.shared_tmp_root = self._saved_root
        os.umask(self._saved_umask)
        for dir_path, dir_names, _ in os.walk(self.root):
            for dir_name in dir_names:
                full_path = os.path.join(dir_path, dir_name)
                if not os.path.islink(full_path):
                    os.chmod(full_path, 0o700)
        shutil.rmtree(self.root, ignore_errors=True)
        return False


def _fake_owner(path_to_fake: str, real_fn):
    """A stat function that reports another owner for one path (or one open file)."""
    def stat_other_owner(target, *args, **kwargs):
        result = real_fn(target, *args, **kwargs)
        if isinstance(target, int) or os.path.abspath(target) == path_to_fake:
            fields = list(result)
            fields[stat.ST_UID] = EUID + 1000
            return os.stat_result(fields)
        return result
    return stat_other_owner


def test_runtime_dir_used_when_own():
    """Own XDG_RUNTIME_DIR is used; relative, a symlink, a file, missing or another owner's
    falls back to the per-user folder."""
    with _Scratch() as scratch:
        own_runtime = os.path.join(scratch.root, 'run-own')
        other_runtime = os.path.join(scratch.root, 'run-other')
        for path in [own_runtime, other_runtime]:
            os.mkdir(path, 0o700)
        link_runtime = os.path.join(scratch.root, 'run-link')
        os.symlink(own_runtime, link_runtime)
        file_runtime = os.path.join(scratch.root, 'run-file')
        with open(file_runtime, 'w') as file:
            file.write('not a folder\n')
        os.environ['XDG_RUNTIME_DIR'] = own_runtime
        mgr = scratch.manager()
        assert mgr.lock_file == os.path.join(own_runtime, 'toshy_runtime_cache', 'lock',
                                                'toshy_tray.lock'), mgr.lock_file
        real_lstat = os.lstat
        process_manager.os.lstat = _fake_owner(other_runtime, real_lstat)
        try:
            for value in ['run-own', link_runtime, file_runtime,
                            os.path.join(scratch.root, 'missing'), other_runtime, '']:
                os.environ['XDG_RUNTIME_DIR'] = value
                mgr = scratch.manager()
                assert mgr.lock_file is not None, value
                assert mgr.lock_file.startswith(scratch.user_dir + os.sep), (value, mgr.lock_file)
        finally:
            process_manager.os.lstat = real_lstat
        assert os.listdir(other_runtime) == []
        assert sorted(os.listdir(own_runtime)) == ['toshy_runtime_cache']
    return True


def test_user_folder_created_private():
    """Made fresh with mode 700 under a restrictive and a permissive umask; an own folder with
    a looser mode (as main's os.makedirs() left it) is set to 700 and used."""
    for umask in [0o077, 0o000, 0o022]:
        with _Scratch() as scratch:
            os.umask(umask)
            mgr = scratch.manager()
            assert mgr.lock_file is not None, oct(umask)
            for folder in [scratch.user_dir, mgr.toshy_run_tmp_dir, mgr.lock_file_dir]:
                assert stat.S_IMODE(os.lstat(folder).st_mode) == 0o700, (oct(umask), folder)
    with _Scratch() as scratch:
        os.mkdir(scratch.user_dir)
        os.chmod(scratch.user_dir, 0o755)
        mgr = scratch.manager()
        assert mgr.lock_file is not None
        assert stat.S_IMODE(os.lstat(scratch.user_dir).st_mode) == 0o700
    return True


def test_taken_name_gives_no_lockfile():
    """The per-user name taken by another owner's folder, a symlink, a file, or a planted
    subfolder: no lockfile, one error line naming the path, nothing written through it."""
    real_lstat = os.lstat
    for squat_kind in ['other owner', 'symlink to folder', 'file', 'other owner subfolder',
                        'symlink to nowhere']:
        with _Scratch() as scratch:
            target_dir = os.path.join(scratch.root, 'someone-elses-folder')
            os.mkdir(target_dir, 0o777)
            fake_path = scratch.user_dir
            if squat_kind == 'other owner':
                os.mkdir(scratch.user_dir, 0o700)
            elif squat_kind == 'symlink to folder':
                os.symlink(target_dir, scratch.user_dir)
            elif squat_kind == 'file':
                with open(scratch.user_dir, 'w') as file:
                    file.write('squatted\n')
            elif squat_kind == 'other owner subfolder':
                os.mkdir(scratch.user_dir, 0o700)
                fake_path = os.path.join(scratch.user_dir, 'toshy_runtime_cache')
                os.mkdir(fake_path, 0o777)
            elif squat_kind == 'symlink to nowhere':
                os.symlink(os.path.join(scratch.root, 'nowhere'), scratch.user_dir)
            process_manager.os.lstat = _fake_owner(fake_path, real_lstat) \
                if 'owner' in squat_kind else real_lstat
            try:
                mgr = scratch.manager()
            finally:
                process_manager.os.lstat = real_lstat
            assert mgr.lock_file is None, squat_kind
            problem_lines = [line for line in LOG_LINES if 'No lockfile' in line]
            assert len(problem_lines) == 1, (squat_kind, LOG_LINES)
            assert f"'{fake_path}'" in problem_lines[0], (squat_kind, problem_lines)
            assert os.listdir(target_dir) == [], squat_kind
            assert not os.path.lexists(os.path.join(scratch.root, 'nowhere')), squat_kind
            # The lockfile methods do nothing then
            assert mgr.get_pid_from_lockfile() is None
            mgr.write_pid_to_lockfile()
            mgr.remove_lockfile()
            mgr.handle_existing_process()
            assert mgr.kills == [], squat_kind
    return True


def _start_child(args: 'list', expected: bytes) -> 'subprocess.Popen':
    """Start a child and wait (at most 10 s) until '/proc' shows 'expected' in its command
    line, so the exec has finished before a test reads it."""
    child = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cmdline = b''
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with open(f'/proc/{child.pid}/cmdline', 'rb') as cmdline_file:
                cmdline = cmdline_file.read()
        except OSError:
            cmdline = b''
        if expected in cmdline:
            return child
        time.sleep(0.02)
    child.kill()
    child.wait()
    raise AssertionError(f'child {child.pid} never showed {expected!a} in its command line '
                            f'within 10 s (last seen: {cmdline!a})')


def test_lockfile_content_checked():
    """Malformed lockfile contents are stale (nothing signalled, a line says why); a live
    stand-in of the component is signalled; a live process of ours that is another program
    and a PID that does not exist are not."""
    with _Scratch() as scratch:
        stand_in_dir = os.path.join(scratch.root, 'standin')
        os.mkdir(stand_in_dir)
        stand_in = os.path.join(stand_in_dir, 'toshy_tray.py')
        with open(stand_in, 'w') as file:
            file.write('import time\ntime.sleep(30)\n')
        other_target = os.path.join(scratch.root, 'other-file')
        with open(other_target, 'w') as file:
            file.write(f'{os.getpid() + 7}\n')
        sleeper = _start_child(['sleep', '30'], b'sleep')
        component = _start_child([sys.executable, stand_in], b'toshy_tray.py')
        gone = subprocess.Popen(['true'])
        gone.wait()
        odd_arg = _start_child([os.fsencode(sys.executable), b'-c', b'import time; time.sleep(30)',
                                b'caf\xe9-arg'], b'caf\xe9-arg')
        try:
            mgr = scratch.manager('tray')
            cases = [
                ('empty',               b'',                            'not a PID'),
                ('letters',             b'abc',                         'not a PID'),
                ('negative',            b'-42',                         'not a PID'),
                ('zero',                b'0',                           'cannot be'),
                ('one',                 b'1',                           'cannot be'),
                ('own pid',             str(os.getpid()).encode(),      'cannot be'),
                ('parent pid',          str(os.getppid()).encode(),     'cannot be'),
                ('huge',                b'9' * 30,                      'no process'),
                ('newline after',       f'{sleeper.pid}\n'.encode(),    'not a Test tray'),
                ('junk after',          f'{component.pid}x\n'.encode(), 'not a PID'),
                ('one megabyte',        b'7' * (1024 * 1024),           'longer than'),
                ('not existing',        str(gone.pid).encode(),         'no process'),
                ('other program',       str(sleeper.pid).encode(),      'not a Test tray'),
                ('undecodable argument', str(odd_arg.pid).encode(),    'caf\\udce9-arg'),
                ('component',           f' {component.pid}\n'.encode(), None),
            ]
            for label, content, expected in cases:
                LOG_LINES.clear()
                mgr.kills.clear()
                with open(mgr.lock_file, 'wb') as file:
                    file.write(content)
                try:
                    mgr.handle_existing_process()
                    finished = True
                except EnvironmentError:
                    finished = False            # the stand-in did not die: signals were recorded
                if expected is None:
                    assert mgr.kills == [(component.pid, signal.SIGTERM),
                                            (component.pid, signal.SIGKILL)], (label, mgr.kills)
                    assert finished is False, label
                else:
                    assert mgr.kills == [], (label, mgr.kills)
                    assert any(expected in line for line in LOG_LINES), (label, LOG_LINES)
            # A symlink at the lockfile name is not followed, and writing replaces it
            LOG_LINES.clear()
            mgr.kills.clear()
            os.unlink(mgr.lock_file)
            os.symlink(other_target, mgr.lock_file)
            mgr.handle_existing_process()
            assert mgr.kills == [] and any('a symlink' in line for line in LOG_LINES), LOG_LINES
            mgr.write_pid_to_lockfile()
            assert not os.path.islink(mgr.lock_file)
            with open(other_target) as file:
                assert file.read() == f'{os.getpid() + 7}\n'
            with open(mgr.lock_file) as file:
                assert file.read() == str(os.getpid())
            # A lockfile owned by another user is not used
            LOG_LINES.clear()
            with open(mgr.lock_file, 'w') as file:
                file.write(str(component.pid))
            real_fstat = os.fstat
            process_manager.os.fstat = _fake_owner('', real_fstat)
            try:
                mgr.handle_existing_process()
            finally:
                process_manager.os.fstat = real_fstat
            assert mgr.kills == [] and any('owned by UID' in line for line in LOG_LINES), LOG_LINES
            # '/proc' unreadable: not signalled
            LOG_LINES.clear()
            saved_proc_root = process_manager.proc_root
            unreadable_proc = os.path.join(scratch.root, 'proc-not-a-folder')
            with open(unreadable_proc, 'w') as file:
                file.write('')
            process_manager.proc_root = unreadable_proc
            try:
                mgr.handle_existing_process()
            finally:
                process_manager.proc_root = saved_proc_root
            assert mgr.kills == [] and any('cannot be read' in line for line in LOG_LINES), \
                LOG_LINES
        finally:
            for child in [sleeper, component, odd_arg]:
                child.kill()
                child.wait()
    return True


def _fake_proc_entry(proc_dir: str, pid: int, uid: int, args: 'list[bytes]'):
    entry = os.path.join(proc_dir, str(pid))
    os.makedirs(entry, exist_ok=True)
    with open(os.path.join(entry, 'status'), 'w') as file:
        file.write(f'Name:\tpython3\nPid:\t{pid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
    with open(os.path.join(entry, 'cmdline'), 'wb') as file:
        file.write(b'\0'.join(args) + b'\0')


def test_fake_proc_identity_checks():
    """With a fake '/proc': another user's process with the tray's command line is not
    signalled; a process that changes identity after SIGTERM gets no SIGKILL; an unexpected
    error in the check signals nothing, and the next write replaces the lock."""
    pid = 4242 if os.getpid() != 4242 else 4243
    tray_args = [b'/usr/bin/python3', b'/home/someone/.config/toshy/toshy_tray.py']
    saved_proc_root = process_manager.proc_root
    with _Scratch() as scratch:
        fake_proc = os.path.join(scratch.root, 'proc')
        process_manager.proc_root = fake_proc
        try:
            mgr = scratch.manager('tray')
            # Another user's process
            _fake_proc_entry(fake_proc, pid, os.getuid() + 1000, tray_args)
            with open(mgr.lock_file, 'w') as file:
                file.write(str(pid))
            mgr.handle_existing_process()
            assert mgr.kills == [], mgr.kills
            assert any('belongs to UID' in line for line in LOG_LINES), LOG_LINES
            # Identity changes between SIGTERM and SIGKILL
            LOG_LINES.clear()
            _fake_proc_entry(fake_proc, pid, os.getuid(), tray_args)

            def kill_then_swap(kill_pid, sig):
                mgr.kills.append((kill_pid, sig))
                _fake_proc_entry(fake_proc, pid, os.getuid(), [b'/usr/bin/editor', b'notes.txt'])

            mgr.kill_fn = kill_then_swap
            mgr.handle_existing_process()
            assert mgr.kills == [(pid, signal.SIGTERM)], mgr.kills
            assert any('no SIGKILL' in line for line in LOG_LINES), LOG_LINES
            # An unexpected error in the check
            LOG_LINES.clear()
            mgr.kills.clear()
            mgr.kill_fn = lambda kill_pid, sig: mgr.kills.append((kill_pid, sig))
            saved_problem = mgr.process_problem

            def broken_check(check_pid):
                raise RuntimeError('unexpected \udce9 in the check')

            mgr.process_problem = broken_check
            try:
                mgr.initialize()
            finally:
                mgr.process_problem = saved_problem
            assert mgr.kills == [], mgr.kills
            assert any('the check failed' in line for line in LOG_LINES), LOG_LINES
            with open(mgr.lock_file) as file:
                assert file.read() == str(os.getpid())
        finally:
            process_manager.proc_root = saved_proc_root
    return True


def _alarm(signum, frame):
    raise AssertionError('the lockfile read blocked (hard time limit of 5 s)')


def test_lockfile_not_regular():
    """A FIFO or a folder at the lockfile name: no hang, no signal, a line says why."""
    with _Scratch() as scratch:
        mgr = scratch.manager('tray')
        saved_handler = signal.signal(signal.SIGALRM, _alarm)
        try:
            for kind in ['fifo', 'folder', 'fifo']:
                LOG_LINES.clear()
                if os.path.lexists(mgr.lock_file):
                    if os.path.isdir(mgr.lock_file):
                        os.rmdir(mgr.lock_file)
                    else:
                        os.unlink(mgr.lock_file)
                if kind == 'fifo':
                    os.mkfifo(mgr.lock_file, 0o600)
                else:
                    os.mkdir(mgr.lock_file, 0o700)
                signal.alarm(5)
                try:
                    mgr.handle_existing_process()
                finally:
                    signal.alarm(0)
                assert mgr.kills == [], (kind, mgr.kills)
                assert any('not a regular file' in line for line in LOG_LINES), (kind, LOG_LINES)
        finally:
            signal.signal(signal.SIGALRM, saved_handler)
    return True


def test_cmdline_names_component():
    """The launch forms of 'toshy-tray.sh' and 'toshy-gui.sh' match their own component only."""
    tray_args = ['/home/user/.config/toshy/.venv/bin/python', '/home/user/.config/toshy/toshy_tray.py']
    gui_args = ['/nix/store/abc-python3-env/bin/python', '-m', 'toshy_gui']
    cases = [
        (tray_args,                                     'tray',     True),
        (tray_args,                                     'gui-gtk4', False),
        (gui_args,                                      'gui-gtk4', True),
        (gui_args,                                      'gui',      False),
        (gui_args + ['--tk'],                           'gui',      True),
        (gui_args + ['--tk'],                           'gui-gtk4', False),
        (gui_args + ['--tk', '--gtk4'],                 'gui-gtk4', True),
        (gui_args + ['--t'],                            'gui',      True),
        (gui_args + ['--t'],                            'gui-gtk4', False),
        (gui_args + ['--tk', '--gt'],                   'gui-gtk4', True),
        (gui_args + ['--v'],                            'gui-gtk4', True),
        (['python3', '-mtoshy_gui', '--verbose'],       'gui-gtk4', True),
        (['python3', '/x/toshy_gui/main_tkinter.py'],   'gui',      True),
        (['python3', '/x/toshy_tray.py.bak'],           'tray',     False),
        (['sleep', '30'],                               'tray',     False),
        (['python3', '-m', 'toshy_gui'],                'config',   False),
        ([],                                            'tray',     False),
    ]
    for args, component, expected in cases:
        assert process_manager.cmdline_names_component(args, component) is expected, \
            (args, component)
    return True


def main():
    test_fns = [
        test_runtime_dir_used_when_own,
        test_user_folder_created_private,
        test_taken_name_gives_no_lockfile,
        test_lockfile_content_checked,
        test_fake_proc_identity_checks,
        test_lockfile_not_regular,
        test_cmdline_names_component,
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
