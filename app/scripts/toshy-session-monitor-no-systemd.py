#!/usr/bin/env python3
"""
scripts/toshy-session-monitor-no-systemd.py

The session monitor for systems without systemd (with systemd: 'tshysvc-sessmon'), and for
CentOS 7, where systemd has no user services. There, nothing ends the user's keymapper at a
logout, and nothing stops it while another user has the screen: it would go on holding the
keyboards at the login screen and in the other user's session. This ends the keymapper at a
logout, and then itself. While another session is in front it stops the keymapper, and starts it
again when its own session is back.

'toshy-config-start' starts it right before it hands its process over to the keymapper ('exec'),
with the process id the keymapper will have. So there is one monitor for each keymapper, and it
always knows which process is its own:

    the display server ends     a logout: the keymapper is ended, then the monitor ends
    another screen in front     the keymapper is stopped once this has lasted AWAY_SECS
    its own screen in front     after such a stop, once this has lasted BACK_SECS:
                                'toshy-config-start --background', which brings the next
                                monitor, and this one ends. A keymapper that this monitor
                                did not stop is never started
    the keymapper ends          stopped by the user or replaced: the monitor ends too
    a new start, or a stop      ends the monitor ('toshy_stop_session_monitor' in
                                'toshy-stop-earlier.sh')

The display server is the process that listens on the session's display socket (the Wayland
compositor, or the X server), as the kernel names it for a connection to that socket. A screen
lock, a text console, a suspend or a stopped session bus do not end it. Both processes are held
by a handle of the kernel (pidfd), so another process that gets the same id later is never
mistaken for one of them. On CentOS 7 the kernel and Python are too old for that: there the open
'/proc' folder of the process is the handle, and the monitor looks at it every second.

"In front" is a matter of the virtual terminals: each session, login screen and text console has
its own, and '/sys/class/tty/tty0/active' names the one that is shown (elogind makes the "Active"
property of a session from the same file). The one of this session is what the display server says
in its command line ('vt7'), or its controlling terminal. When neither tells, or the two differ,
only the logout is watched for. And a terminal that has never been in front since the monitor
started is not believed to be the right one: nothing is stopped until it has been.

With a pidfd the kernel wakes the monitor for each of these changes, so waiting takes no
processor time.

It runs as the user, and nothing else depends on it. What cannot be found out for certain is
written to the log and nothing is done: the keymapper then runs on, as it does without a
monitor. The log: '~/.local/state/toshy/session-monitor.log'.

Usage: toshy-session-monitor-no-systemd.py --pid=PID [--screen=ttyN]
'--screen' names a terminal that an earlier monitor has seen in front.
"""
__version__ = '20261229'

import os
import sys
import time
import errno
import select
import signal
import socket
import struct
import subprocess

# The Toshy folder (this file is in its 'scripts' folder), for the 'toshy_common' modules:
# last on the module path, so nothing in it can stand in for a standard module.
TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TOSHY_DIR not in sys.path:
    sys.path.append(TOSHY_DIR)

from toshy_common.user_services import OS_RELEASE_PATH, systemd_lacks_user_services  # noqa: E402

TERM_WAIT_SECS      = 8         # SIGKILL when the keymapper has not ended this long after SIGTERM
KILL_WAIT_SECS      = 3
# How long another screen, or the session's own, must be in front before the monitor acts. The
# keymapper of the session that is left has to be gone when the one of the other session starts.
AWAY_SECS           = 1
BACK_SECS           = 2
START_AGAIN_SECS    = 10        # the pause after a start command that could not be run
LOOK_AGAIN_SECS     = 30        # the longest wait without a look, should an event be missed
LOOK_WITHOUT_PIDFD_SECS = 1     # between two looks at a process that has no pidfd
CONNECT_SECS        = 5         # the most the display server gets to accept a connection
IDENTITY_LOOKS      = 20
# The keymapper's process is the start script until it becomes the keymapper
KEYMAPPER_NAMES     = {'toshy-config-start', 'toshy-config-start.sh', 'xwaykeyz',
                       '.xwaykeyz-wrapped', 'xwaykeyz-wrapped'}     # the last two: from Nix
LOG_BYTES_MAX       = 200_000   # a longer log is put aside as '.old' at the next start

# The tests point these elsewhere
SYSTEMD_RUN_DIR     = '/run/systemd/system'
INIT_NAME_PATH      = '/proc/1/comm'
X11_SOCKET_DIR      = '/tmp/.X11-unix'
ACTIVE_SCREEN_PATH  = '/sys/class/tty/tty0/active'

VT_DEVICE_MAJOR     = 4         # '/dev/tty1' to '/dev/tty63'
VT_NUMBER_MAX       = 63
# The kernel may show this one while the machine goes to sleep and wakes up
SUSPEND_SCREEN      = 'tty63'
# Set for 'toshy-config-start' when the monitor runs it: the terminal that is in front
RETURN_VAR          = 'TOSHY_SESSION_RETURN'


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
    """Whether systemd is the init system: its own session monitor is used there, except on CentOS 7."""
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
        self.handle, self.proc_folder = None, None
        try:
            self.handle = os.pidfd_open(pid)
        except (OSError, AttributeError) as err:
            # AttributeError: Python older than 3.9. ENOSYS: Linux older than 5.3
            if isinstance(err, OSError) and err.errno != errno.ENOSYS:
                raise Unsure(f"no handle for process {pid} ({err})") from None
            try:
                self.proc_folder = os.open(f'/proc/{pid}', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            except OSError as os_err:
                raise Unsure(f"no handle for process {pid} ({os_err})") from None

    def ended(self, wait_secs=0):
        """Whether it has ended, waiting up to 'wait_secs' for that."""
        if self.handle is not None:
            return bool(select.select([self.handle], [], [], wait_secs)[0])
        deadline = time.monotonic() + wait_secs
        while not self.ended_by_proc_folder():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        return True

    def ended_by_proc_folder(self):
        """The open folder stays the one of this process, also when another gets its id."""
        try:
            stat_file = os.open('stat', os.O_RDONLY | os.O_CLOEXEC, dir_fd=self.proc_folder)
            try:
                text = os.read(stat_file, 4096)
            finally:
                os.close(stat_file)
        except (ProcessLookupError, FileNotFoundError):
            return True
        except OSError:
            return False                # not known: the keymapper is left alone
        # The state follows the command name, which is in parentheses and may hold anything
        return text.rpartition(b')')[2].split()[:1] in ([b'Z'], [b'X'])

    def send(self, signum):
        try:
            if self.handle is not None:
                signal.pidfd_send_signal(self.handle, signum)
            elif not self.ended():
                os.kill(self.pid, signum)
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


def controlling_screen(pid):
    """The virtual terminal that controls process 'pid' ('tty7'), or '' when it has none."""
    try:
        with open(f'/proc/{pid}/stat', 'rb') as stat_file:
            # The command name (field 2) is in parentheses and may hold anything, ')' too
            device = int(stat_file.read().rpartition(b')')[2].split()[4])
    except (OSError, ValueError, IndexError):
        return ''
    major, minor = os.major(device), os.minor(device)
    return f'tty{minor}' if major == VT_DEVICE_MAJOR and 1 <= minor <= VT_NUMBER_MAX else ''


def screen_of(server):
    """The virtual terminal of the display server ('tty7'). An X server that is told to keep its
    terminal, or to share one, may be shown on another one; then only 'vtN' counts."""
    options = server.words[1:]
    seat = os.environ.get('XDG_SEAT', '')
    if '-seat' in options[:-1]:
        seat = options[options.index('-seat') + 1]
    if seat not in ('', 'seat0'):
        raise Unsure(f"it belongs to '{seat}', which has no virtual terminals")
    if '-sharevts' in options:
        raise Unsure('it shares the virtual terminal of another one')
    named = {f'tty{int(word[2:])}' for word in options
             if word.startswith('vt') and word[2:].isascii() and word[2:].isdigit()}
    controlling = controlling_screen(server.pid)
    if '-keeptty' in options and not named:
        raise Unsure('it keeps the terminal it was started from')
    screens = named | ({controlling} if controlling and '-keeptty' not in options else set())
    if len(screens) != 1:
        raise Unsure(f"its virtual terminal is not certain ({sorted(screens)})")
    return screens.pop()


class Screen:
    """The virtual terminal of this session, and whether it is the one in front."""

    def __init__(self, server, seen_in_front):
        self.name, self.active_fd, self.confirmed = '', None, False
        try:
            self.name = screen_of(server)
            self.active_fd = os.open(ACTIVE_SCREEN_PATH, os.O_RDONLY | os.O_CLOEXEC)
        except (Unsure, OSError) as why:
            log_line(f"only a logout is watched for, not the switching of users: {why}")
            return
        self.confirmed = seen_in_front == self.name
        log_line(f"this session is on '{self.name}', in front now is '{self.in_front()}'")

    def in_front(self):
        """The terminal in front, or '' when that cannot be told."""
        try:
            name = os.pread(self.active_fd, 64, 0).decode('ascii', 'replace').strip()
        except OSError:
            time.sleep(1)           # a file that can't be read could wake the monitor without end
            return ''
        return name if name.startswith('tty') and name != SUSPEND_SCREEN else ''

    def state(self):
        """'here', 'away', or '' when it is not known."""
        if self.active_fd is None:
            return ''
        name = self.in_front()
        if name == self.name:
            self.confirmed = True
            return 'here'
        return 'away' if name and self.confirmed else ''


class Monitor:
    """One keymapper, the display server of its session, and the session's screen."""

    def __init__(self, keymapper, server, screen):
        self.keymapper = keymapper
        self.server = server
        self.screen = screen
        self.stopped_here = False       # this monitor stopped the keymapper, for another session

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

    def start_keymapper(self):
        """Run the start command, apart from this monitor. True when it runs."""
        command = os.path.join(os.environ.get('HOME', ''), '.local', 'bin', 'toshy-config-start')
        environ = dict(os.environ)
        environ[RETURN_VAR] = self.screen.name
        # The start puts Toshy's runtime first on PATH each time: one entry of each is enough
        environ['PATH'] = os.pathsep.join(dict.fromkeys(environ.get('PATH', '').split(os.pathsep)))
        log_line(f"back in front on '{self.screen.name}': starting the keymapper with '{command}' "
                 f"(its messages: 'config-start.log' in this folder)")
        try:
            subprocess.Popen([command, '--background'], env=environ, cwd='/', stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, start_new_session=True)
        except OSError as os_err:
            log_line(f"the start command could not be run ({os_err}); trying again every "
                     f"{START_AGAIN_SECS} s while this session is in front")
            return False
        return True

    def follow(self):
        """Watch until there is nothing left to watch over."""
        state, since, start_after = '', 0, 0
        while True:
            if self.server.ended():
                self.end_keymapper('logout, the display server has ended')
                log_line('the session is over; the monitor ends')
                return
            if not self.stopped_here and self.keymapper.ended():
                log_line('the keymapper was stopped or replaced; the monitor ends')
                return
            now = time.monotonic()
            latest = self.screen.state()
            if latest != state:
                state, since = latest, now
            wait_secs = LOOK_AGAIN_SECS
            if state == 'away' and not self.stopped_here:
                wait_secs = since + AWAY_SECS - now
                if wait_secs <= 0:
                    self.stopped_here = self.end_keymapper(
                        f"'{self.screen.in_front()}' is in front and not '{self.screen.name}'")
                    continue
            elif state == 'here' and self.stopped_here:
                wait_secs = max(since + BACK_SECS, start_after) - now
                if wait_secs <= 0:
                    if self.start_keymapper():
                        return
                    start_after = now + START_AGAIN_SECS
                    continue
            self.wait(min(wait_secs, LOOK_AGAIN_SECS))

    def wait(self, wait_secs):
        """Wait for one of the two processes to end or another screen in front."""
        poller = select.poll()
        for process in [self.server] if self.stopped_here else [self.server, self.keymapper]:
            if process.handle is not None:
                poller.register(process.handle, select.POLLIN)
            else:
                wait_secs = min(wait_secs, LOOK_WITHOUT_PIDFD_SECS)
        if self.screen.active_fd is not None:
            poller.register(self.screen.active_fd, select.POLLPRI)
        poller.poll(wait_secs * 1000)


def on_stop(signum, frame):
    log_line('stopped, by a new start of the keymapper or by a stop command')
    sys.exit(0)


def main(argv):
    options = dict(word.partition('=')[::2] for word in argv)
    pid, seen_in_front = options.pop('--pid', ''), options.pop('--screen', '')
    if options or not (pid.isascii() and pid.isdigit()) or int(pid) < 2:
        log_line('usage: toshy-session-monitor-no-systemd.py --pid=PID [--screen=ttyN]')
        return 2
    try:
        # Away from the process group and terminal of the start: closing that terminal, or a
        # logout that ends the group, must not end the monitor before the keymapper.
        os.setsid()
    except OSError:
        pass                        # it leads a group of its own already
    open_log()
    signal.signal(signal.SIGTERM, on_stop)
    if is_systemd_in_charge() and not systemd_lacks_user_services(OS_RELEASE_PATH):
        log_line('systemd is in charge of the session here; nothing to do')
        return 0
    try:
        keymapper = hold_keymapper(int(pid))
        log_line(f"watching over the keymapper, process {keymapper.pid}")
        server = hold_display_server()
    except Unsure as unsure:
        log_line(f"not monitoring this session, the keymapper is left alone: {unsure}")
        return 1
    Monitor(keymapper, server, Screen(server, seen_in_front)).follow()
    return 0


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()
    sys.exit(main(sys.argv[1:]))

# End of file #
