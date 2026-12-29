#!/usr/bin/env python3
"""
tests/home_fence.py

The mechanics of the test fence that 'tests/conftest.py' puts around every test run under
pytest. See the header of 'tests/conftest.py' for what the fence does and how a test brings
its own stand-in or home; this module holds the pieces, so 'tests/test_home_fence.py' can
drive each of them with a fake "real home" in a scratch folder.

Nothing here writes outside the run's own root folder, except the removal of the root folder
of an earlier run that is provably over (its lock is free) or older than an hour without a
lock file. The folder that holds the roots is never changed.
"""
__version__ = '20261223'

import os
import pwd
import sys
import stat
import time
import fcntl
import shlex
import shutil
import tempfile

from tests.shipped_paths import shipped_dir_in

RUN_ROOT_PREFIX = 'toshy-test-run-'
LOCK_FILE_NAME = 'run.lock'
NEW_LOCK_SUFFIX = '.new'        # the lock's name until it is held
VIOLATION_LOG_NAME = 'fence-violations.log'
STALE_UNLOCKED_SECS = 3600      # a root with no lock file yet is left alone for this long
GUARD_EXIT_CODE = 97

# The tools a test must never run for real: they change the system, the session or the
# user's settings, or talk to the session. A test that needs one of these names puts its own
# stand-in in a folder ahead of the guard folder on PATH (or gives PATH outright).
GUARDED_TOOLS = (
    'apk', 'apt', 'apt-get', 'busctl', 'dbus-send', 'dbus-update-activation-environment',
    'dconf', 'dnf', 'dnf5', 'doas', 'dpkg', 'dracut', 'emerge', 'eopkg', 'flatpak', 'gdbus',
    'gnome-extensions', 'gpasswd', 'groupadd', 'gsettings', 'kdialog', 'killall', 'kquitapp5',
    'kquitapp6', 'kwriteconfig5', 'kwriteconfig6', 'loginctl', 'mkinitcpio', 'modprobe',
    'nix-env', 'notify-send', 'pacman', 'pip', 'pip3', 'pkexec', 'pkill', 'qarma', 'qdbus',
    'qdbus-qt5', 'qdbus-qt6', 'qdbus6', 'reboot', 'rpm', 'rpm-ostree', 'run0', 'shutdown', 'su',
    'sudo', 'systemctl', 'systemd-run', 'udevadm', 'update-initramfs', 'usermod', 'xbps-install',
    'xdg-open', 'xmessage', 'yad', 'yum', 'zenity', 'zenity-gtk', 'zypper',
)

# Variables a program uses to find the desktop session, the user's agents or a way to ask for
# a password. They are removed for the run; a test that needs one sets it itself.
SESSION_VARS = (
    'AT_SPI_BUS_ADDRESS', 'DBUS_STARTER_ADDRESS', 'DBUS_STARTER_BUS_TYPE', 'DESKTOP_SESSION',
    'DISPLAY', 'GNOME_DESKTOP_SESSION_ID', 'GNOME_KEYRING_CONTROL', 'GPG_AGENT_INFO',
    'HYPRLAND_INSTANCE_SIGNATURE', 'I3SOCK', 'KDE_FULL_SESSION', 'KDE_SESSION_UID',
    'KDE_SESSION_VERSION', 'KONSOLE_DBUS_SERVICE', 'KONSOLE_DBUS_SESSION', 'KONSOLE_DBUS_WINDOW',
    'NIRI_SOCKET', 'NOTIFY_SOCKET', 'SESSION_MANAGER', 'SSH_AGENT_PID', 'SSH_ASKPASS',
    'SSH_AUTH_SOCK', 'SUDO_ASKPASS', 'SWAYSOCK', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET',
    'XAUTHORITY', 'XDG_CURRENT_DESKTOP', 'XDG_SEAT', 'XDG_SESSION_CLASS', 'XDG_SESSION_DESKTOP',
    'XDG_SESSION_ID', 'XDG_SESSION_TYPE', 'XDG_VTNR',
)

# The events of the in-process guard (Python audit hooks), by what their arguments hold.
WRITE_PATH_EVENTS = {
    'os.remove': (0,), 'os.rmdir': (0,), 'os.mkdir': (0,), 'os.rename': (0, 1),
    'os.symlink': (1,), 'os.link': (1,), 'os.chmod': (0,), 'os.chown': (0,), 'os.truncate': (0,),
    'os.utime': (0,), 'shutil.rmtree': (0,), 'shutil.move': (0, 1), 'shutil.copyfile': (1,),
    'shutil.copytree': (1,),
}
FOLLOWING_EVENTS = frozenset(('os.chmod', 'os.chown', 'os.utime', 'os.truncate',
                              'shutil.copyfile', 'shutil.copytree'))
DIR_FD_INDEX = {'os.remove': 1, 'os.rmdir': 1, 'os.mkdir': 2, 'os.symlink': 2, 'os.chmod': 2,
                'os.chown': 3, 'os.utime': 3}
EXEC_EVENTS = frozenset(('subprocess.Popen', 'os.exec', 'os.posix_spawn', 'os.spawn',
                         'os.system'))
WATCHED_EVENTS = frozenset(set(WRITE_PATH_EVENTS) | set(EXEC_EVENTS) | {'open', 'socket.connect'})
WRITE_OPEN_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


SHELL_NAMES = frozenset(('sh', 'bash', 'dash', 'zsh', 'ksh', 'mksh', 'ash', 'yash'))
# Words of a shell command line after which the next word is a program again.
SHELL_COMMAND_STARTERS = frozenset((';', '&', '&&', '|', '||', '|&', '(', '((', '!', 'then',
                                    'do', 'else', 'elif', 'if', 'while', 'until', 'exec',
                                    'command', 'nohup', 'env', 'time', '{', '$', '$(', '`'))


def _shell_script(program: 'str | None', words: 'list[str]') -> 'str | None':
    """The command string of 'sh -c <string>' (any shell in SHELL_NAMES, the option '-c'
    alone or in a group such as '-ec'), or None for any other command."""
    if not program or os.path.basename(program) not in SHELL_NAMES:
        return None
    for index, word in enumerate(words[1:], start=1):
        if word == '--' or not word.startswith('-'):
            return None
        if not word.startswith('--') and 'c' in word[1:]:
            return words[index + 1] if index + 1 < len(words) else None
    return None


def _shell_words(text: 'str') -> 'list[str]':
    """The words of a shell command line, with ';', '&&', '|', '(' and redirections as words
    of their own; split at white space when the line cannot be parsed."""
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return text.split()


def _shell_command_words(words: 'list[str]') -> 'list[str]':
    """The words of a shell command line that stand where a program name stands: the first,
    the first after a command separator or a word such as 'exec' or 'then', each after any
    'NAME=value' assignments."""
    found = []
    expect_program = True
    for word in words:
        if word in SHELL_COMMAND_STARTERS:
            expect_program = True
            continue
        if expect_program:
            if '=' in word and not word.startswith(('=', '/')):
                continue                # an assignment before the program
            if word.startswith('-'):
                continue                # an option of 'env', 'time' or 'nohup'
            found.append(word.lstrip('$(`'))
            expect_program = False
    return found


class FenceViolation(PermissionError):
    """Raised by the in-process guard before a refused operation runs."""


def _real(path: 'str') -> 'str':
    return os.path.realpath(os.path.abspath(path))


# The real location of a folder, by its path, checked against the folder's device and inode on
# each use: one stat() instead of one lstat() per path component. A folder has one parent, so
# the same inode means the same location unless the folder itself was moved; a moved folder is
# looked up again as soon as its old path stops leading to it.
_folder_cache = {}
FOLDER_CACHE_MAX = 20000


def _real_target(path: 'str', follow: 'bool' = True) -> 'str':
    """Where an operation on 'path' lands: the real location of its folder, joined with its
    last component, which is followed when it is a symbolic link and 'follow' is true (an
    open, a mode change; not a removal or a rename, which act on the link itself)."""
    if path.startswith('/') and '/.' not in path and '//' not in path:
        absolute = path
    else:
        absolute = os.path.abspath(path)
    folder, _slash, name = absolute.rpartition('/')
    folder = folder or '/'
    try:
        info = os.stat(folder)
    except OSError:
        return _real(absolute)
    cached = _folder_cache.get(folder)
    if cached is not None and cached[0] == info.st_dev and cached[1] == info.st_ino:
        real_folder = cached[2]
    else:
        real_folder = os.path.realpath(folder)
        if len(_folder_cache) >= FOLDER_CACHE_MAX:
            _folder_cache.clear()
        _folder_cache[folder] = (info.st_dev, info.st_ino, real_folder)
    target = (real_folder.rstrip('/') + '/' + name) if name else real_folder
    if follow and name and os.path.islink(target):
        return _real(target)
    return target


def _is_under(path: 'str', roots: 'list[str]') -> 'bool':
    for root in roots:
        if path == root or path.startswith(root.rstrip('/') + '/'):
            return True
    return False


class _RootSet:
    """Folders, with the prefixes to test a path against made once."""

    def __init__(self, roots) -> None:
        self.roots      = frozenset(roots)
        self.prefixes   = tuple(root.rstrip('/') + '/' for root in roots)

    def holds(self, path: 'str') -> 'bool':
        return path in self.roots or path.startswith(self.prefixes)


def _as_text(value) -> 'str | None':
    if isinstance(value, bytes):
        return os.fsdecode(value)
    if isinstance(value, str):
        return value
    if isinstance(value, os.PathLike):
        return _as_text(os.fspath(value))
    return None


class Fence:
    """What is protected and what is allowed, and the checks the guards run against them.
    The live fence is made once per run by start_run(); a test makes its own with fake
    roots to prove a check fires without touching the real ones."""

    def __init__(self, protected_roots: 'list[str]', allowed_roots: 'list[str]',
                    run_root: 'str', violation_log: 'str',
                    home_roots: 'list[str] | None' = None) -> None:
        self.protected_roots    = sorted({_real(root) for root in protected_roots})
        # The homes and the runtime folder, without the shared temporary folders: what a
        # module global may not hold (a constant such as '/tmp' is fine there).
        self.home_roots         = sorted({_real(root) for root in (home_roots or protected_roots)})
        self.allowed_roots      = sorted({_real(root) for root in allowed_roots})
        self.run_root           = _real(run_root)
        self.violation_log      = violation_log
        self.violations         = []
        self.guarded_tools      = frozenset(GUARDED_TOOLS)
        self._root_sets         = {}

    def reaches_out(self, path: 'str', follow: 'bool' = True) -> 'bool':
        """True when 'path' is under a protected root and not under an allowed one."""
        full_path = _real_target(path, follow)
        protected = self._root_set('protected_roots')
        allowed = self._root_set('allowed_roots')
        return protected.holds(full_path) and not allowed.holds(full_path)

    def _root_set(self, attr_name: 'str') -> '_RootSet':
        """The _RootSet of a root list, made again when the list was replaced."""
        roots = getattr(self, attr_name)
        cached = self._root_sets.get(attr_name)
        if cached is None or cached[0] is not roots:
            cached = (roots, _RootSet(roots))
            self._root_sets[attr_name] = cached
        return cached[1]

    def reaches_home(self, path: 'str') -> 'bool':
        """True when 'path' is under a home root and not under an allowed one."""
        full_path = _real(path)
        return (_is_under(full_path, self.home_roots)
                and not _is_under(full_path, self.allowed_roots))

    def refuse(self, message: 'str') -> None:
        self.violations.append(message)
        raise FenceViolation(f'test fence: {message}')

    def check(self, event: 'str', args: 'tuple') -> None:
        """Refuse the event (raise FenceViolation, and record it) when it reaches outside."""
        if event == 'open':
            self._check_open(args)
        elif event in WRITE_PATH_EVENTS:
            self._check_write(event, args)
        elif event == 'socket.connect':
            self._check_connect(args)
        elif event in EXEC_EVENTS:
            self._check_exec(event, args)

    def _check_open(self, args: 'tuple') -> None:
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        path = _as_text(path)
        if path is None:
            return
        if isinstance(mode, str):
            writing = any(letter in mode for letter in 'wax+')
        else:
            writing = isinstance(flags, int) and bool(flags & WRITE_OPEN_FLAGS)
        if writing and self.reaches_out(path):
            self.refuse(f"a test tried to open '{path}' for writing, outside its own folders")

    def _check_write(self, event: 'str', args: 'tuple') -> None:
        dir_fd_index = DIR_FD_INDEX.get(event)
        dir_fd = args[dir_fd_index] if dir_fd_index is not None and len(args) > dir_fd_index \
            else None
        for index in WRITE_PATH_EVENTS[event]:
            if index >= len(args):
                continue
            path = _as_text(args[index])
            if path is None:
                continue
            if not path.startswith('/') and isinstance(dir_fd, int):
                try:
                    path = os.path.join(os.readlink(f'/proc/self/fd/{dir_fd}'), path)
                except OSError:
                    continue
            if self.reaches_out(path, event in FOLLOWING_EVENTS):
                self.refuse(f"a test tried '{event}' on '{path}', outside its own folders")

    def _check_connect(self, args: 'tuple') -> None:
        address = args[1] if len(args) > 1 else None
        address = _as_text(address)
        if address is None:
            return                  # an IP address: not this fence's business
        if address.startswith('\0') or address == '':
            self.refuse(f"a test tried to connect to the abstract socket '{address[1:]}'")
        if not _is_under(_real(address), [self.run_root]):
            self.refuse(f"a test tried to connect to the socket '{address}', outside the "
                        f"run's root '{self.run_root}'")

    def _check_exec(self, event: 'str', args: 'tuple') -> None:
        if event == 'os.system':
            command = _as_text(args[0]) or ''
            self._check_shell_text(command, None)
            return
        if event == 'subprocess.Popen':
            executable, argv, _cwd, env = (tuple(args) + (None,) * 4)[:4]
        elif event == 'os.spawn':
            _mode, executable, argv, env = (tuple(args) + (None,) * 4)[:4]
        else:
            executable, argv, env = (tuple(args) + (None,) * 3)[:3]
        if isinstance(argv, (str, bytes, os.PathLike)):
            argv = [argv]
        words = [text for text in (_as_text(word) for word in (argv or [])) if text is not None]
        program = _as_text(executable) or (words[0] if words else None)
        if program:
            self._check_program(program, env)
        self._check_words(words, ' '.join(words))
        shell_text = _shell_script(program, words)
        if shell_text is not None:
            self._check_shell_text(shell_text, env)
        if isinstance(env, dict):
            self._check_child_env(env)

    def _check_shell_text(self, text: 'str', env) -> None:
        """The words of a shell command line: the paths it names, the program of each
        command in it, and any guarded tool it names by absolute path."""
        words = _shell_words(text)
        self._check_words(words, text)
        for word in _shell_command_words(words):
            self._check_program(word, env)
        for word in words:
            if word.startswith('/') and os.path.basename(word) in self.guarded_tools:
                self._check_program(word, env)

    def _check_program(self, program: 'str', env) -> None:
        name = os.path.basename(program)
        if name not in self.guarded_tools:
            return
        if '/' in program:
            found = program
        else:
            path_value = None
            if isinstance(env, dict):
                path_value = env.get('PATH', env.get(b'PATH'))
            path_value = _as_text(path_value) if path_value is not None \
                else os.environ.get('PATH', os.defpath)
            found = shutil.which(program, path=path_value)
        if found is None:
            return
        found = _real(found)
        if not _is_under(found, [self.run_root] + self.allowed_roots):
            self.refuse(f"a test tried to run the real '{name}' ('{found}')")

    def _check_words(self, words: 'list[str]', shown: 'str') -> None:
        for word in words:
            for piece in word.split('='):
                piece = piece.strip('\'"')
                if piece.startswith('/') and self.reaches_out(piece):
                    self.refuse(f"a test tried to run a command naming '{piece}', outside its "
                                f"own folders: {shown[:200]}")

    def _check_child_env(self, env: 'dict') -> None:
        for name in ('HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
            value = _as_text(env.get(name, env.get(name.encode())))
            if value and value.startswith('/') and self.reaches_out(value):
                self.refuse(f"a test tried to start a command with {name}='{value}'")


# The live fence of this run, set by start_run(); the audit hook reads it on every event.
live_fence: 'Fence | None' = None
_hook_installed = False


def audit_hook(event: 'str', args: 'tuple') -> None:
    if event not in WATCHED_EVENTS:
        return
    if event == 'open' and len(args) == 3:
        # The most frequent event by far: a read is let through before anything else.
        mode, flags = args[1], args[2]
        if type(mode) is str:
            if 'w' not in mode and 'a' not in mode and 'x' not in mode and '+' not in mode:
                return
        elif type(flags) is int and not flags & WRITE_OPEN_FLAGS:
            return
    fence = live_fence
    if fence is None:
        return
    fence.check(event, args)


def install_audit_hook() -> None:
    """An audit hook cannot be removed again, so it is added once per process and reads the
    live fence through a module global."""
    global _hook_installed
    if not _hook_installed:
        sys.addaudithook(audit_hook)
        _hook_installed = True


# --------------------------------------------------------------------------- the run root

def _try_lock(lock_path: 'str') -> 'int | None':
    """An open file descriptor holding an exclusive lock on 'lock_path', or None when another
    process holds it."""
    try:
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock_fd)
        return None
    return lock_fd


REMOVAL_FUNCS = (os.unlink, os.remove, os.rmdir)


def _create_held_lock(run_root: 'str') -> 'int':
    """The open descriptor of 'run.lock' in 'run_root', locked, kept for the run's life.
    The file is made and locked under another name and only then renamed to 'run.lock', so
    a sweep by another run sees either no 'run.lock' (a fresh root, which its age rule keeps)
    or a held one. Raises RuntimeError when the lock cannot be made or held."""
    lock_path = os.path.join(run_root, LOCK_FILE_NAME)
    new_lock_path = os.path.join(run_root, LOCK_FILE_NAME + NEW_LOCK_SUFFIX)
    try:
        lock_fd = os.open(new_lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW
                          | os.O_CLOEXEC, 0o600)
    except OSError as error:
        raise RuntimeError(f"test fence: could not make the lock file '{new_lock_path}': "
                           f"{error}") from error
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.rename(new_lock_path, lock_path)
    except OSError as error:
        os.close(lock_fd)
        raise RuntimeError(f"test fence: could not hold the lock '{lock_path}' of this run's "
                           f"root: {error}") from error
    return lock_fd


def _remove_tree(path: 'str') -> 'bool':
    """Remove a run root, making read-only or unreadable folders a test left inside it
    writable first. Never follows a symbolic link out of the tree, and never changes the mode
    of anything outside it (the folder that holds the root is left as it is). A root that
    still cannot be removed gets one line on stderr naming it. True when the root is gone."""
    top = os.path.abspath(path)
    inside_prefix = top.rstrip('/') + '/'
    retried_folders = set()

    def _inside(candidate: 'str') -> 'bool':
        return os.path.abspath(candidate).startswith(inside_prefix)

    def _on_error(func, failed_path, _exc_info):
        if not _inside(failed_path):
            return                      # the root itself, or the folder that holds it
        failed_path = os.path.abspath(failed_path)
        try:
            parent = os.path.dirname(failed_path)
            if (parent == top or _inside(parent)) and not os.path.islink(parent):
                os.chmod(parent, stat.S_IRWXU)
            if (failed_path not in retried_folders and not os.path.islink(failed_path)
                    and os.path.isdir(failed_path)):
                retried_folders.add(failed_path)        # once per folder: no endless retry
                os.chmod(failed_path, stat.S_IRWXU)
                _rmtree(failed_path)
            elif func in REMOVAL_FUNCS:
                func(failed_path)
        except OSError:
            pass

    def _rmtree(tree_path: 'str') -> None:
        if sys.version_info >= (3, 12):
            shutil.rmtree(tree_path, onexc=_on_error)
        else:
            shutil.rmtree(tree_path, onerror=_on_error)

    try:
        if not os.path.islink(top) and os.path.isdir(top):
            os.chmod(top, stat.S_IRWXU)
        _rmtree(top)
    except OSError:
        pass
    if not os.path.lexists(top):
        return True
    print(f"test fence: could not remove the run root '{top}'; it can be removed by hand",
          file=sys.stderr)
    return False


def sweep_stale_roots(parent: 'str', now: 'float | None' = None) -> 'list[str]':
    """Remove the root folders of earlier runs in 'parent' that are over: a folder named
    'toshy-test-run-*', a real folder owned by this user, whose lock file nobody holds (a live
    run holds its lock until it exits). A folder with no 'run.lock' yet (a run that is
    starting holds its lock under a temporary name until it renames it) is removed only when
    its modification time is older than STALE_UNLOCKED_SECS; the time is set when the folder
    is made and only moves forward as entries are added. Returns the removed paths."""
    removed = []
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return removed
    for entry in entries:
        if not entry.name.startswith(RUN_ROOT_PREFIX):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            continue
        lock_path = os.path.join(entry.path, LOCK_FILE_NAME)
        if os.path.lexists(lock_path):
            lock_fd = _try_lock(lock_path)
            if lock_fd is None:
                continue                    # a live run, or a lock we cannot open
            try:
                _remove_tree(entry.path)
            finally:
                os.close(lock_fd)
        else:
            age = (now if now is not None else time.time()) - info.st_mtime
            if age < STALE_UNLOCKED_SECS:
                continue
            _remove_tree(entry.path)
        if not os.path.lexists(entry.path):
            removed.append(entry.path)
    return removed


GUARD_SCRIPT = """#!/bin/sh
# Written by the Toshy test fence ('tests/home_fence.py'): refuses to run the real tool.
printf "test fence: a test tried to run the real '%s'\\n" "${{0##*/}}" >&2
printf '%s %s\\n' "${{0##*/}}" "$*" >> {log_path}
exit {exit_code}
"""


def write_guard_folder(guard_dir: 'str', log_path: 'str') -> None:
    os.makedirs(guard_dir, exist_ok=True)
    script_text = GUARD_SCRIPT.format(log_path=shlex.quote(log_path),
                                      exit_code=GUARD_EXIT_CODE)
    for tool_name in GUARDED_TOOLS:
        tool_path = os.path.join(guard_dir, tool_name)
        with open(tool_path, 'w') as tool_file:
            tool_file.write(script_text)
        os.chmod(tool_path, 0o755)


class RunState:
    """Everything start_run() set up, for the conftest hooks and the proof tests."""

    def __init__(self) -> None:
        self.real_home          = ''
        self.real_runtime_dir   = ''
        self.real_tmp_parent    = ''
        self.run_root           = ''
        self.home               = ''
        self.runtime_dir        = ''
        self.tmp_dir            = ''
        self.guard_dir          = ''
        self.violation_log      = ''
        self.session_bus_path   = ''
        self.fence_env          = {}
        self.removed_vars       = {}
        self.swept_roots        = []
        self.lock_fd            = None
        self.fence: 'Fence | None' = None


def start_run(checkout_dir: 'str') -> 'RunState':
    """Make this run's root folder and point the environment into it. Called from
    'tests/conftest.py' at import, before any test module is imported."""
    global live_fence
    state = RunState()
    pw_home = pwd.getpwuid(os.getuid()).pw_dir
    state.real_home = os.environ.get('HOME') or pw_home
    state.real_runtime_dir = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
    state.real_tmp_parent = tempfile.gettempdir()
    state.swept_roots = sweep_stale_roots(state.real_tmp_parent)

    state.run_root = _real(tempfile.mkdtemp(prefix=f'{RUN_ROOT_PREFIX}{os.getpid()}-',
                                            dir=state.real_tmp_parent))
    state.lock_fd = _create_held_lock(state.run_root)

    state.home = os.path.join(state.run_root, 'home')
    state.runtime_dir = os.path.join(state.run_root, 'runtime')
    state.tmp_dir = os.path.join(state.run_root, 'tmp')
    state.guard_dir = os.path.join(state.run_root, 'guard-bin')
    state.violation_log = os.path.join(state.run_root, VIOLATION_LOG_NAME)
    for folder in (state.home, state.runtime_dir, state.tmp_dir):
        os.mkdir(folder, 0o700)
    open(state.violation_log, 'w').close()
    write_guard_folder(state.guard_dir, state.violation_log)
    state.session_bus_path = os.path.join(state.runtime_dir, 'no-session-bus')

    state.fence_env = {
        'HOME':                     state.home,
        'XDG_CONFIG_HOME':          os.path.join(state.home, '.config'),
        'XDG_DATA_HOME':            os.path.join(state.home, '.local', 'share'),
        'XDG_CACHE_HOME':           os.path.join(state.home, '.cache'),
        'XDG_STATE_HOME':           os.path.join(state.home, '.local', 'state'),
        'XDG_RUNTIME_DIR':          state.runtime_dir,
        'TMPDIR':                   state.tmp_dir,
        'DBUS_SESSION_BUS_ADDRESS': f'unix:path={state.session_bus_path}',
        'DBUS_SYSTEM_BUS_ADDRESS':  f"unix:path={os.path.join(state.run_root, 'no-system-bus')}",
    }
    for name in SESSION_VARS:
        if name in os.environ:
            state.removed_vars[name] = os.environ.pop(name)
    os.environ.update(state.fence_env)
    os.environ['PATH'] = guarded_path(os.environ.get('PATH', os.defpath), state.guard_dir)
    tempfile.tempdir = state.tmp_dir

    homes = [state.real_home, pw_home, state.real_runtime_dir]
    protected = homes + [state.real_tmp_parent, '/tmp', '/var/tmp', '/run/dbus']
    allowed = [checkout_dir, sys.prefix, sys.base_prefix, state.run_root]
    state.fence = Fence(protected, allowed, state.run_root, state.violation_log, homes)
    live_fence = state.fence
    install_audit_hook()
    return state


def guarded_path(path_value: 'str', guard_dir: 'str') -> 'str':
    """'path_value' with 'guard_dir' as its first entry and nowhere else."""
    entries = [entry for entry in path_value.split(os.pathsep) if entry and entry != guard_dir]
    return os.pathsep.join([guard_dir] + entries)


def end_run(state: 'RunState') -> None:
    """Remove the run root. Called at the end of the pytest session and at exit."""
    global live_fence
    live_fence = None
    if state.run_root and os.path.isdir(state.run_root):
        _remove_tree(state.run_root)
    if state.lock_fd is not None:
        try:
            os.close(state.lock_fd)
        except OSError:
            pass
        state.lock_fd = None


# ---------------------------------------------------------------- the after-test snapshot

# (folder relative to the real home, name prefixes to keep or None for all, names to skip)
SNAPSHOT_FOLDERS = (
    ('.config/autostart',                       None,                   ()),
    ('.config/toshy',                           None,                   ('__pycache__',)),
    ('.config/systemd/user',                    ('toshy',),             ()),
    ('.config/systemd/user/default.target.wants',           ('toshy',), ()),
    ('.config/systemd/user/graphical-session.target.wants', ('toshy',), ()),
    ('.local/bin',                              ('toshy', 'tshysvc'),   ()),
    ('.local/share/applications',               ('toshy', 'Toshy'),     ()),
    ('.local/share/kwin/scripts',               ('toshy',),             ()),
    ('.local/share/gnome-shell/extensions',     ('toshy', 'Toshy', 'window-info', 'xremap'), ()),
    ('.local/state/toshy',                      None,                   ()),
)
SNAPSHOT_FILES = ('.config/kwinrc', '.config/kglobalshortcutsrc')
# Files a running Toshy writes by itself: only whether they exist is compared.
LIVE_FILE_SUFFIXES = ('.sqlite', '.sqlite-journal', '.sqlite-wal', '.sqlite-shm')


def _entry_signature(path: 'str', name: 'str'):
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if name.endswith(LIVE_FILE_SUFFIXES):
        return ('present',)
    link_target = os.readlink(path) if stat.S_ISLNK(info.st_mode) else None
    return (stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns, link_target)


def take_snapshot(real_home: 'str') -> 'dict':
    """Names, kinds, sizes, modification times and link targets of the real paths a Toshy
    install owns, under 'real_home'. Read-only: one listing per folder, one lstat per entry."""
    snapshot = {}
    for folder, prefixes, skipped in SNAPSHOT_FOLDERS:
        folder_path = os.path.join(real_home, folder)
        try:
            names = os.listdir(folder_path)
        except OSError:
            snapshot[folder_path] = None
            continue
        snapshot[folder_path] = 'folder'
        for name in names:
            if name in skipped or (prefixes and not name.startswith(prefixes)):
                continue
            if name.endswith(('-journal', '-wal', '-shm')):
                continue                    # transient files of a running SQLite user
            entry_path = os.path.join(folder_path, name)
            snapshot[entry_path] = _entry_signature(entry_path, name)
    for file_name in SNAPSHOT_FILES:
        file_path = os.path.join(real_home, file_name)
        snapshot[file_path] = _entry_signature(file_path, file_name)
    return snapshot


def snapshot_changes(before: 'dict', after: 'dict') -> 'list[str]':
    """One line for each real path that appeared, disappeared or changed."""
    lines = []
    for path in sorted(set(before) | set(after)):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        if old is None:
            lines.append(f"'{path}' appeared")
        elif new is None:
            lines.append(f"'{path}' disappeared")
        else:
            lines.append(f"'{path}' changed")
    return lines


# ------------------------------------------------------------- the bytecode check

# The folders of the checkout that test children import from ('tests' and shipped ones). A run started with
# PYTHONDONTWRITEBYTECODE=1 leaves no new bytecode in them (or in the checkout's top
# '__pycache__'): a child started with '-I' ignores that variable and needs '-B' of its own.
BYTECODE_SHIPPED_FOLDERS = ('toshy_common', 'scripts', 'default-toshy-config')


def bytecode_listing(checkout_dir: 'str') -> 'set[str]':
    """The '__pycache__' folders and the '.pyc' files in them, under the checkout's
    'tests' and BYTECODE_SHIPPED_FOLDERS and in its top '__pycache__'. Read-only, symbolic links not followed."""
    found = set()
    tops = [os.path.join(checkout_dir, '__pycache__'), os.path.join(checkout_dir, 'tests')]
    tops += [os.path.join(shipped_dir_in(checkout_dir), folder) for folder in BYTECODE_SHIPPED_FOLDERS]
    for top in tops:
        for dir_path, _dir_names, file_names in os.walk(top):
            if os.path.basename(dir_path) != '__pycache__':
                continue
            found.add(dir_path)
            found.update(os.path.join(dir_path, name) for name in file_names
                         if name.endswith('.pyc'))
    return found


# ------------------------------------------------------------- the module globals check

def real_path_globals(fence: 'Fence', checkout_dir: 'str') -> 'list[str]':
    """Module globals (and one level inside containers and repo-class instances) of the
    loaded modules of the checkout, outside 'tests/', that hold a path the fence protects."""
    checkout_dir = _real(checkout_dir)
    tests_dir = os.path.join(checkout_dir, 'tests')
    found = []
    for module_name, module in list(sys.modules.items()):
        module_file = getattr(module, '__file__', None)
        if not module_file or not module_file.startswith(checkout_dir) \
                or module_file.startswith(tests_dir) or '/vendors/' in module_file:
            continue
        for name, value in list(vars(module).items()):
            for label, text in _strings_in(name, value, module_name):
                if text.startswith('/') and fence.reaches_home(text):
                    found.append(f"{module_name}.{label} = '{text}'")
    return found


def _strings_in(name: 'str', value, module_name: 'str'):
    if isinstance(value, str):
        yield name, value
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value[:50]):
            if isinstance(item, str):
                yield f'{name}[{index}]', item
    elif isinstance(value, dict):
        for key, item in list(value.items())[:50]:
            if isinstance(item, str):
                yield f'{name}[{key!r}]', item
    elif type(value).__module__ == module_name and hasattr(value, '__dict__'):
        for attr, item in list(vars(value).items()):
            if isinstance(item, str):
                yield f'{name}.{attr}', item

# End of file #
