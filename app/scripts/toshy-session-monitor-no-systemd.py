#!/usr/bin/env python3
"""
scripts/toshy-session-monitor-no-systemd.py

The session monitor for systems without systemd (with systemd: 'tshysvc-sessmon'). There,
nothing ends the user's keymapper at a logout, and it would go on holding the keyboards at the
login screen and in the next user's session. This ends it, and then itself.

'toshy-config-start' starts it right before it hands its process over to the keymapper ('exec'),
with the process id the keymapper will have. So there is one monitor for each keymapper, and it
always knows which process is its own:

    the display server ends     a logout: the keymapper is ended, then the monitor ends
    the keymapper ends          stopped by the user or replaced: the monitor ends too
    a new start, or a stop      ends the monitor ('toshy_stop_session_monitor' in
                                'toshy-stop-earlier.sh')

The display server is the process that listens on the session's display socket (the Wayland
compositor, or the X server), as the kernel names it for a connection to that socket. A screen
lock, a text console, a suspend or a stopped session bus do not end it. Both processes are held
by a handle of the kernel (pidfd), so another process that gets the same id later is never
mistaken for one of them, and waiting takes no processor time.

It runs as the user, and nothing else depends on it. What cannot be found out for certain is
written to the log and nothing is done: the keymapper then runs on, as it does without a
monitor. The log: '~/.local/state/toshy/session-monitor.log'.

Usage: toshy-session-monitor-no-systemd.py --pid=PID
"""
__version__ = '20261227'

import os
import sys
import time
import select
import signal
import socket
import struct

# The Toshy folder (this file is in its 'scripts' folder), for 'toshy_common.stdio_fence':
# last on the module path, so nothing in it can stand in for a standard module.
TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TOSHY_DIR not in sys.path:
    sys.path.append(TOSHY_DIR)

TERM_WAIT_SECS      = 8         # SIGKILL when the keymapper has not ended this long after SIGTERM
KILL_WAIT_SECS      = 3
CONNECT_SECS        = 5         # the most the display server gets to accept a connection
IDENTITY_LOOKS      = 20
# The keymapper's process is the start script until it becomes the keymapper
KEYMAPPER_NAMES     = {'toshy-config-start', 'toshy-config-start.sh', 'xwaykeyz'}
LOG_BYTES_MAX       = 200_000   # a longer log is put aside as '.old' at the next start

# The tests point these elsewhere
SYSTEMD_RUN_DIR     = '/run/systemd/system'
INIT_NAME_PATH      = '/proc/1/comm'
X11_SOCKET_DIR      = '/tmp/.X11-unix'


class Unsure(Exception):
    """Something could not be found out; the text says what."""


def log_line(text):
    try:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Toshy session monitor [{os.getpid()}]: {text}",
              flush=True)
    except (OSError, ValueError, RuntimeError):     # RuntimeError: a signal came during a print
        pass


def open_log():
    """Send stdout and stderr to the monitor's own log. (What it inherits is the output of
    'toshy-config-start', whose log is a new file at each start.)"""
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.join(os.environ.get('HOME', ''), '.local', 'state')
    log_path = os.path.join(state_home, 'toshy', 'session-monitor.log')
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        if os.path.exists(log_path) and os.path.getsize(log_path) > LOG_BYTES_MAX:
            os.replace(log_path, log_path + '.old')
        log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600)
    except OSError as os_err:
        log_line(f"the log '{log_path}' cannot be used ({os_err}); its lines go here")
        return
    os.dup2(log_fd, 1)
    os.dup2(log_fd, 2)
    os.close(log_fd)


def is_systemd_in_charge():
    """Whether systemd is the init system: its own session monitor is used there."""
    if os.path.isdir(SYSTEMD_RUN_DIR):
        return True
    try:
        with open(INIT_NAME_PATH, encoding='utf-8', errors='replace') as name_file:
            return name_file.read().strip() == 'systemd'
    except OSError:
        return False


def command_line(pid):
    """The command line of process 'pid' as a list of words."""
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as cmdline_file:
            words = cmdline_file.read().decode('utf-8', 'backslashreplace').split('\0')
    except OSError as os_err:
        raise Unsure(f"the command line of process {pid} cannot be read ({os_err})") from None
    return words[:-1]


class Process:
    """A process, held by the kernel's handle for it from here on."""

    def __init__(self, pid):
        self.pid = pid
        try:
            self.handle = os.pidfd_open(pid)
        except (OSError, AttributeError) as err:    # AttributeError: Python older than 3.9
            raise Unsure(f"no handle for process {pid} ({err})") from None

    def ended(self, wait_secs=0):
        """Whether it has ended, waiting up to 'wait_secs' for that."""
        return bool(select.select([self.handle], [], [], wait_secs)[0])

    def send(self, signum):
        try:
            signal.pidfd_send_signal(self.handle, signum)
        except ProcessLookupError:
            pass


def hold_keymapper(pid):
    """The process that 'toshy-config-start' named: this user's, and still that script or
    already the keymapper."""
    keymapper = Process(pid)
    try:
        owner = os.stat(f'/proc/{pid}').st_uid
    except OSError as os_err:
        raise Unsure(f"the keymapper's process {pid} has ended ({os_err})") from None
    for _ in range(IDENTITY_LOOKS):         # the command line is empty for a moment during the 'exec'
        words = command_line(pid)
        if words:
            break
        time.sleep(0.1)
    if owner != os.getuid() or not KEYMAPPER_NAMES & {os.path.basename(word) for word in words}:
        raise Unsure(f"process {pid} is not this user's keymapper ('{' '.join(words)}')")
    return keymapper


def display_socket_path():
    """The socket of this session's display server. A Wayland session's X server (Xwayland) may
    end while the session lives on, so with WAYLAND_DISPLAY only the compositor counts."""
    wayland = os.environ.get('WAYLAND_DISPLAY', '')
    if wayland:
        path = os.path.join(os.environ.get('XDG_RUNTIME_DIR', ''), wayland)
        if os.path.isabs(path):
            return path
        raise Unsure(f"WAYLAND_DISPLAY is '{wayland}', but XDG_RUNTIME_DIR is not set")
    display = os.environ.get('DISPLAY', '')
    host, _, number = display.partition(':')
    number = number.partition('.')[0]
    if host in ('', 'unix') and number.isascii() and number.isdigit():
        return os.path.join(X11_SOCKET_DIR, f'X{int(number)}')
    raise Unsure(f"no display server of this machine is named (DISPLAY is '{display}')")


def listening_pid(path):
    """The id of the process that listens on the socket 'path', from the kernel."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as display_socket:
            display_socket.settimeout(CONNECT_SECS)
            display_socket.connect(path)
            peer = display_socket.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
    except OSError as os_err:
        raise Unsure(f"no display server answers at '{path}' ({os_err})") from None
    pid = struct.unpack('3i', peer)[0]
    if pid <= 0:
        raise Unsure(f"the kernel names no process for the display server at '{path}'")
    return pid


def hold_display_server():
    path = display_socket_path()
    server = Process(listening_pid(path))
    # Asked again: what the handle holds is the process that listens now, not one that got the id since
    if listening_pid(path) != server.pid or server.ended():
        raise Unsure(f"the display server at '{path}' is changing")
    server.words = command_line(server.pid)
    if not server.words or os.path.basename(server.words[0]) == 'Xwayland':
        raise Unsure(f"the X server at '{path}' belongs to a Wayland session that is not named")
    log_line(f"the display server is process {server.pid} ('{server.words[0]}') at '{path}'")
    return server


class Monitor:
    """One keymapper and the display server of its session."""

    def __init__(self, keymapper, server):
        self.keymapper = keymapper
        self.server = server

    def end_keymapper(self, why):
        """End the keymapper, and return True when it was this that ended it."""
        if self.keymapper.ended():
            return False
        log_line(f"{why}: stopping the keymapper, process {self.keymapper.pid}")
        self.keymapper.send(signal.SIGTERM)
        if not self.keymapper.ended(TERM_WAIT_SECS):
            log_line(f"the keymapper has not ended within {TERM_WAIT_SECS} s: SIGKILL")
            self.keymapper.send(signal.SIGKILL)
            if not self.keymapper.ended(KILL_WAIT_SECS):
                log_line(f"the keymapper, process {self.keymapper.pid}, does not end")
        return True

    def follow(self):
        """Watch until there is nothing left to watch over."""
        while True:
            if self.server.ended():
                self.end_keymapper('logout, the display server has ended')
                log_line('the session is over; the monitor ends')
                return
            if self.keymapper.ended():
                log_line('the keymapper was stopped or replaced; the monitor ends')
                return
            select.select([self.server.handle, self.keymapper.handle], [], [])


def on_stop(signum, frame):
    log_line('stopped, by a new start of the keymapper or by a stop command')
    sys.exit(0)


def main(argv):
    name, _, value = (argv[0] if len(argv) == 1 else '').partition('=')
    if name != '--pid' or not (value.isascii() and value.isdigit()) or int(value) < 2:
        log_line('usage: toshy-session-monitor-no-systemd.py --pid=PID')
        return 2
    try:
        # Away from the process group and terminal of the start: closing that terminal, or a
        # logout that ends the group, must not end the monitor before the keymapper.
        os.setsid()
    except OSError:
        pass                        # it leads a group of its own already
    open_log()
    signal.signal(signal.SIGTERM, on_stop)
    if is_systemd_in_charge():
        log_line('systemd is in charge of the session here; nothing to do')
        return 0
    try:
        keymapper = hold_keymapper(int(value))
        log_line(f"watching over the keymapper, process {keymapper.pid}")
        server = hold_display_server()
    except Unsure as unsure:
        log_line(f"not monitoring this session, the keymapper is left alone: {unsure}")
        return 1
    Monitor(keymapper, server).follow()
    return 0


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()
    sys.exit(main(sys.argv[1:]))

# End of file #
