#!/usr/bin/env python3
"""
tests/companion_gate_standins.py

Stand-ins shared by 'test_companion_gate.py' and 'test_companion_start_paths.py': a session
world for one 'with' block, in which the real environment detection ('env_context') and the
companion gate see a made-up session and nothing of the real one.

  - The session variables are replaced by the given ones (the others are removed), and
    XDG_RUNTIME_DIR points at a folder of the world's own, with the given Wayland sockets
    (socket nodes made with mknod, no listener).
  - env_context.PROC_ROOT points at a fake '/proc' with this test process, the given
    processes of this user, and two that must not count: another user's 'kwin_wayland' and a
    zombie 'sway'.
  - env_context's 'subprocess' gives the given 'ps ax' listing and fails every other command
    (status 1); its 'time' only records sleeps.
  - companion_gate.X11_SOCKET_DIR points at a folder of the world's own, with the given X
    sockets (or no folder at all).

Everything made lives in one temporary folder, removed by its exact path afterwards.
"""
__version__ = '20261223'

import os
import sys
import stat
import shutil
import tempfile

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import env_context
from toshy_common import companion_gate


OWN_UID = os.getuid()
OTHER_UID = OWN_UID + 4242

# Every variable the detection or the gate reads that a test may set; all are removed first.
SESSION_VARS = (
    'XDG_SESSION_TYPE', 'WAYLAND_DISPLAY', 'DISPLAY', 'XDG_CURRENT_DESKTOP',
    'XDG_SESSION_DESKTOP', 'DESKTOP_SESSION', 'KDE_SESSION_VERSION', 'WAYFIRE_SOCKET',
    'WAYFIRE_CONFIG_FILE', 'INVOCATION_ID',
)

PS_HEADER = '    PID TTY      STAT   TIME COMMAND'

# 'ps ax' listings for the session type fallback of env_context.
QUIET_LISTING = '\n'.join((
    PS_HEADER,
    '      1 ?        Ss     0:01 /sbin/init',
    '    305 pts/0    Ss     0:00 -bash',
    '    498 ?        S      0:00 /usr/lib/systemd/systemd --user',
)) + '\n'

COSMIC_LISTING = '\n'.join((
    PS_HEADER,
    '      1 ?        Ss     0:01 /sbin/init',
    '   1520 ?        Ssl    0:04 cosmic-comp',
    '   1611 ?        Sl     0:00 /usr/bin/Xwayland :1 -rootless',
    '    305 pts/0    Ss     0:00 -bash',
)) + '\n'


def _write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as out_file:
        out_file.write(data)


def fake_process(proc_root, pid, name, uid=OWN_UID, state='S (sleeping)'):
    """One '<proc_root>/<pid>' folder with 'status', 'comm' and 'cmdline' as the kernel writes them."""
    pid_dir = os.path.join(proc_root, str(pid))
    _write_bytes(os.path.join(pid_dir, 'status'),
                 (f"Name:\t{name}\nState:\t{state}\nTgid:\t{pid}\n"
                  f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t100\t100\t100\t100\n").encode())
    _write_bytes(os.path.join(pid_dir, 'comm'), name.encode()[:15] + b'\n')
    _write_bytes(os.path.join(pid_dir, 'cmdline'), f'/usr/bin/{name}\0'.encode())
    return pid_dir


class _ListingSubprocess:
    """Stand-in for env_context's 'subprocess': 'ps ax' gives the world's listing, every other
    command fails with status 1, as a command that finds nothing does."""

    CalledProcessError = env_context.subprocess.CalledProcessError
    PIPE = env_context.subprocess.PIPE
    DEVNULL = env_context.subprocess.DEVNULL
    listing = QUIET_LISTING

    @classmethod
    def check_output(cls, *args, **kwargs):
        if args and args[0] == ['ps', 'ax']:
            return cls.listing.encode()
        raise env_context.subprocess.CalledProcessError(1, args[0] if args else 'command')

    @staticmethod
    def run(*args, **kwargs):
        raise env_context.subprocess.CalledProcessError(1, args[0] if args else 'command')

    @staticmethod
    def Popen(*args, **kwargs):
        raise FileNotFoundError(args[0] if args else 'command')


class _RecordingTime:
    def __init__(self):
        self.sleep_calls = []

    def sleep(self, seconds):
        self.sleep_calls.append(seconds)


class SessionWorld:
    """See the module docstring. 'env' is a dict of session variables; 'processes' a list of
    this user's process names; 'listing' the 'ps ax' text; 'wayland_sockets' and 'x_sockets'
    names of socket nodes ('x_sockets' None: no X socket folder); 'runtime_dir' False: no
    XDG_RUNTIME_DIR at all, 'missing': it names a folder that does not exist, 'unreadable':
    a folder with mode 000; 'proc_unreadable': the fake '/proc' cannot be listed."""

    def __init__(self, env=None, processes=(), listing=QUIET_LISTING, wayland_sockets=(),
                 x_sockets=None, runtime_dir=True, proc_unreadable=False):
        self.env = dict(env or {})
        self.processes = tuple(processes)
        self.listing = listing
        self.wayland_sockets = tuple(wayland_sockets)
        self.x_sockets = x_sockets
        self.runtime_mode = runtime_dir
        self.proc_unreadable = proc_unreadable

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy_test_companion_world_')
        self.saved_environ = dict(os.environ)
        self.saved_proc_root = env_context.PROC_ROOT
        self.saved_subprocess = env_context.subprocess
        self.saved_time = env_context.time
        self.saved_x_dir = companion_gate.X11_SOCKET_DIR
        self.time = _RecordingTime()

        self.proc_root = os.path.join(self.root, 'proc')
        fake_process(self.proc_root, os.getpid(), 'python3')
        for offset, name in enumerate(self.processes):
            fake_process(self.proc_root, 4100 + offset * 7, name)
        fake_process(self.proc_root, 3999, 'kwin_wayland', uid=OTHER_UID)
        fake_process(self.proc_root, 4001, 'sway', state='Z (zombie)')
        if self.proc_unreadable:
            self.proc_root = os.path.join(self.root, 'no-such-proc')

        self.runtime_path = os.path.join(self.root, 'runtime')
        os.makedirs(self.runtime_path)
        for name in self.wayland_sockets:
            os.mknod(os.path.join(self.runtime_path, name), stat.S_IFSOCK | 0o600)
        _write_bytes(os.path.join(self.runtime_path, 'wayland-9.lock'), b'')
        _write_bytes(os.path.join(self.runtime_path, 'wayland-7'), b'a plain file, not a socket')
        self.x_path = os.path.join(self.root, 'x11-unix')
        if self.x_sockets is not None:
            os.makedirs(self.x_path)
            for name in self.x_sockets:
                os.mknod(os.path.join(self.x_path, name), stat.S_IFSOCK | 0o600)

        test_environ = {name: value for name, value in self.saved_environ.items()
                        if name not in SESSION_VARS and name != 'XDG_RUNTIME_DIR'}
        if self.runtime_mode is True:
            test_environ['XDG_RUNTIME_DIR'] = self.runtime_path
        elif self.runtime_mode == 'missing':
            test_environ['XDG_RUNTIME_DIR'] = os.path.join(self.root, 'no-such-runtime')
        elif self.runtime_mode == 'unreadable':
            test_environ['XDG_RUNTIME_DIR'] = self.runtime_path
            os.chmod(self.runtime_path, 0)
        test_environ.update(self.env)
        os.environ.clear()
        os.environ.update(test_environ)

        _ListingSubprocess.listing = self.listing
        env_context.PROC_ROOT = self.proc_root
        env_context._proc_problem_logged = ''
        env_context.subprocess = _ListingSubprocess
        env_context.time = self.time
        companion_gate.X11_SOCKET_DIR = self.x_path
        return self

    def __exit__(self, *exc_info):
        os.environ.clear()
        os.environ.update(self.saved_environ)
        env_context.PROC_ROOT = self.saved_proc_root
        env_context._proc_problem_logged = ''
        env_context.subprocess = self.saved_subprocess
        env_context.time = self.saved_time
        companion_gate.X11_SOCKET_DIR = self.saved_x_dir
        os.chmod(self.runtime_path, 0o700)
        shutil.rmtree(self.root)
        return False


def report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


def finish(name_str: str, results_lst: 'list[bool]') -> bool:
    all_ok = all(results_lst)
    assert all_ok, f'{name_str}: {results_lst.count(False)} check(s) failed'
    return all_ok

# End of file #
