#!/usr/bin/env python3
"""
scripts/toshy-config-start-notice.py

The start splash of the config-only start: 'toshy-config-start' (the tray's config-only items,
the login autostart on systems without systemd, a terminal) starts this in the background just
before it hands its process over to the keymapper ('exec'), with the process id the keymapper
will have (the shell's own, which 'exec' keeps). It shows the window of the systemd start's
notice service ('toshy-start-notice.py') with its texts, and then ends:

    "starting"       at once, when the preference 'start_splash' is on (off: nothing, it ends)
    "ready"          once the keymapper is ready (see below); the window closes ~2 s later
    "did not start"  when the keymapper's process ends first, or LIMIT_SECS after the start;
                     the window closes ~10 s later
    (closed)         at once when this program is stopped (SIGTERM: 'toshy-config-stop', the
                     next 'toshy-config-start' and the other starts stop it; SIGINT: a Ctrl+C
                     in the terminal that started it); a click closes the window too

No session-long process, no systemd, no restart loop handling: one start, one outcome.

The keymapper does not depend on this program. It is neither the keymapper's parent nor its
child (started from a subshell, it belongs to init or the session's subreaper), it has no
input (/dev/null), and all it does to the keymapper is read files under /proc. The keymapper's
stdout and stderr stay what 'toshy-config-start' has (its own log for a start from a terminal
or the tray, the session's log at a login, a terminal with '--foreground'); this program inherits copies of them and writes
its own log lines there, never reads them, and the keymapper never waits on it. A caller that
reads that output to its end (a pipe) also waits for this program to end, which is at most
its limit and the outcome's show time later. When this program, the window program, the
toolkit or the display is missing or fails, or any of them is killed, the keymapper runs on
as it does without it.

"Ready" is judged by the devices rule of the notice service (ReadyJudge with its 'devices'
rule and Service.observe in 'toshy-start-notice.py'), one look every POLL_SECS: a look counts
when the process (the same one as on the look before) runs the keymapper (its command line)
and the keymapper's virtual keyboard is listed in '/proc/bus/input/devices'. It is ready at
the first look, from the second such look in a row on, on which the process holds an input
event device open other than its own virtual ones, or at KEYBOARDLESS_LOOKS such looks in a
row with none. The keymapper opens the devices before it grabs them, so with a key held at
the start this can come before the grab, which waits for the key to be let go. The
keymapper's own line '(--) Ready to process input.' is not used: it goes where the
keymapper's output goes, and reading it would put a pipe or a file between the keymapper and
that place.

The window, its words and notifications are the notice service's own code (Service.open_window,
Window, Service.notify), loaded from 'toshy-start-notice.py' beside this file (its texts are
the one place for them: the service's wording for this machine from choose_texts(), and
TEXT_FAILED_CONFIG_ONLY for this start's failure), with this
program's environment (the session's own) in place of the user manager's: no 'systemctl'.
Without a window (no display, no toolkit, the window program missing or ending before an
outcome) the texts go to notifications ('notify-send'); without a session bus or
'notify-send' there is no notice at all, and the log says so.

Usage: toshy-config-start-notice.py --pid=PID [--limit=SECONDS]
"""
__version__ = '20261226'

import os
import sys
import time
import select
import signal
import importlib.util

# The Toshy folder (this file is in its 'scripts' folder), for 'toshy_common.stdio_fence':
# last on the module path, so nothing in it can stand in for a standard module. The real path,
# as the folder can be reached through a link.
TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TOSHY_DIR not in sys.path:
    sys.path.append(TOSHY_DIR)

NOTICE_FILE = 'toshy-start-notice.py'
# How long the window shows each outcome (CLOSE_AFTER_MS in 'toshy-start-splash.py'), and the
# most this program waits beyond that for the window to end before it stops it (a window that
# is not on screen yet shows the outcome its full time once it maps).
OUTCOME_SHOW_SECS = {'ready': 2, 'failed': 10}
OUTCOME_SPARE_SECS = 20
STATUS_EVERY_SECS = 15          # a log line this often while the start is waited for
PROC_DIR = '/proc'              # a test points it elsewhere
SLICE_SECS = 0.5                # the longest one wait of the loop (a stop is seen this fast)


def log_line(text):
    try:
        print(f'Toshy config-only start notice: {text}', flush=True)
    except (OSError, ValueError):
        pass


def load_notice(scripts_dir):
    """The notice service's module from 'scripts_dir', a private copy for this program (its
    globals may be changed here), or None when it cannot be loaded."""
    path = os.path.join(scripts_dir, NOTICE_FILE)
    try:
        spec = importlib.util.spec_from_file_location('toshy_start_notice_for_config', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as load_err:   # missing, unreadable, an older or broken file
        log_line(f"the start notice code '{path}' could not be loaded ('{load_err}'); no "
                 f"splash.")
        return None
    return module


def parse_args(argv):
    """(pid, limit secs) from the command line, or None when it is not usable. Each value is
    joined to its option with '='; the limit is 1 to 600 seconds."""
    pid, limit = None, None
    for arg in argv:
        name, sep, value = arg.partition('=')
        value = value.strip()
        digits = sep and 0 < len(value) <= 9 and all(char in '0123456789' for char in value)
        if name == '--pid' and digits and int(value) > 0:
            pid = int(value)
        elif name == '--limit' and digits and 1 <= int(value) <= 600:
            limit = int(value)
        else:
            return None
    if pid is None:
        return None
    return pid, limit


def process_identity(proc_dir, pid):
    """(start time, state) of process 'pid' from its 'stat' file, or None when it is gone or
    the file cannot be read or understood. The start time stays the same across 'exec' and
    differs for another process that got the same id later."""
    try:
        with open(os.path.join(proc_dir, str(pid), 'stat'), 'rb') as stat_file:
            text = stat_file.read(4096).decode('utf-8', 'replace')
    except OSError:
        return None
    # The command name (field 2) is in parentheses and may hold anything, ')' too.
    _, sep, rest = text.rpartition(')')
    fields = rest.split()
    if not sep or len(fields) < 20 or not fields[19].isdigit():
        return None
    return fields[19], fields[0]


def make_notice_class(notice):
    """The notice service's Service with this program's environment for the window and
    notifications, and none of its own loop."""

    class ConfigOnlyNotice(notice.Service):

        session_guess_said = False

        def window_env(self):
            """This program's environment (the session's own; nothing is asked of a service
            manager). A session type that is not 'x11' or 'wayland' (missing with an older
            display manager, 'tty' after 'startx') is taken from the display variables
            for the window."""
            env = {name: value for name, value in self.environ.items()
                   if name not in ('NOTIFY_SOCKET', 'WATCHDOG_PID', 'WATCHDOG_USEC')}
            session_type = env.get('XDG_SESSION_TYPE', '')
            if session_type not in ('x11', 'wayland'):
                guess = ('wayland' if env.get('WAYLAND_DISPLAY')
                         else 'x11' if env.get('DISPLAY') else '')
                if guess:
                    env['XDG_SESSION_TYPE'] = guess
                    if not self.session_guess_said:
                        self.session_guess_said = True
                        log_line(f"XDG_SESSION_TYPE is '{session_type}'; taking '{guess}' "
                                 f"from the display variables for the window.")
            return env

    return ConfigOnlyNotice


class Runner:
    """One config-only start: the window (or notifications) from 'starting' to its outcome."""

    def __init__(self, notice, pid, limit_secs=None, environ=None, scripts_dir=None,
                 proc_dir=None, clock=time.monotonic, dmi_root=None):
        self.notice = notice
        self.pid = pid
        self.limit_secs = limit_secs or notice.LIMIT_SECS
        self.environ = dict(environ if environ is not None else os.environ)
        self.proc_dir = proc_dir or PROC_DIR
        self.clock = clock
        # This program's private copy of the notice module: its lines carry this program's
        # name and its /proc is this one's. Its text tables are left as they are.
        notice.log_line = log_line
        notice.PROC_DIR = self.proc_dir
        self.service = make_notice_class(notice)(environ=self.environ, scripts_dir=scripts_dir,
                                                 dmi_root=dmi_root)
        # The service's own texts (the wording choose_texts() picked for this machine), with
        # this start's failure text: a copy of the service's dict, so no table of the module
        # changes. The window and the notifications read the texts from here.
        texts = dict(self.service.texts)
        texts['failed'] = notice.TEXT_FAILED_CONFIG_ONLY
        self.service.texts = texts
        self.judge = notice.ReadyJudge('devices')
        self.service.judge = self.judge
        self.presentation = 'window'    # 'window', 'notify', 'closed' (by a click)
        self.window_shown = False
        self.stopping = False
        self.began = clock()

    # -- signals --

    def on_stop(self, signum, frame):
        self.stopping = True

    def install_signals(self):
        """SIGTERM and SIGINT stop it; SIGHUP too, unless it was ignored when it started
        ('nohup'): then it stays ignored. SIGINT is handled even though it comes in ignored:
        bash starts a background command of a script with SIGINT ignored, and a Ctrl+C in the
        terminal of 'toshy-config-start' (which reaches the whole process group) ends the
        keymapper, so this closes the splash instead of saying 'did not start'. At a login
        and from the tray no terminal sends one."""
        signal.signal(signal.SIGTERM, self.on_stop)
        signal.signal(signal.SIGINT, self.on_stop)
        if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
            signal.signal(signal.SIGHUP, self.on_stop)

    # -- the window --

    def secs(self):
        return max(0, int(self.clock() - self.began))

    def open_window(self):
        """The window program inherits the signal mask: with SIGINT blocked while it starts,
        a Ctrl+C in the terminal does not end it (with a traceback), and this program closes
        it instead. A SIGINT that comes meanwhile is held and handled once it is unblocked."""
        mask = None
        try:
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        except (AttributeError, OSError, ValueError):
            pass
        try:
            refused = self.service.open_window('starting')
        finally:
            if mask is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        if refused is not None:
            self.to_notifications('starting', 'the splash window could not be started')

    def to_notifications(self, word, why):
        self.presentation = 'notify'
        log_line(f"{why}; using notifications instead.")
        self.service.notify(word)

    def window_fds(self):
        window = self.service.window
        if window is None:
            return []
        fds = [window.proc.stdout]
        if not window.err_eof:
            fds.append(window.proc.stderr)
        return fds

    def wait(self, secs):
        """Wait up to 'secs' (at most SLICE_SECS) for the window to say something."""
        secs = max(0.0, min(secs, SLICE_SECS))
        fds = self.window_fds()
        try:
            if fds:
                select.select(fds, [], [], secs)
            else:
                time.sleep(secs)
        except (OSError, ValueError):
            if self.service.window is not None:
                self.service.window.eof = True

    def window_events(self, outcome=None):
        """What the window said ('shown', 'closed'), then its end. Returns True once the
        window has ended (or there is none)."""
        window = self.service.window
        if window is None:
            return True
        window.read_errors()
        words = window.read_words()
        ended = window.eof or window.proc.poll() is not None
        if ended:
            for _ in range(64):
                if window.eof:
                    break
                more = window.read_words()
                if not more and not window.eof:
                    break
                words += more
        for word in words:
            if word == 'shown' and not self.window_shown:
                self.window_shown = True
                log_line(f"the splash window is on screen, {self.secs()} s after the start.")
            elif word == 'closed' and self.presentation == 'window':
                self.presentation = 'closed'
                log_line('the splash window was closed by a click; nothing more is shown for '
                         'this start.')
        if not ended:
            return False
        status = window.finish(1)
        self.service.window = None
        if self.presentation != 'window' or self.stopping:
            return True
        if outcome is None:
            why = (f'the splash window ended before the keymapper was ready (status '
                   f'{status})')
            if status == self.notice.NO_WINDOW_STATUS:
                why = 'no usable toolkit or display for the splash window'
            self.to_notifications('starting', why)
        elif not self.window_shown:
            self.to_notifications(outcome, f'the splash window ended without being shown '
                                           f'(status {status})')
        return True

    def close_window(self):
        window = self.service.window
        if window is not None:
            window.say('stopped')
            window.finish(1)
            self.service.window = None

    # -- the keymapper --

    def look(self, identity):
        """'ended', 'ready' or None (still starting) for one look at the keymapper."""
        now_identity = process_identity(self.proc_dir, self.pid)
        if (now_identity is None or now_identity[0] != identity[0]
                or now_identity[1] in ('Z', 'X', 'x')):
            return 'ended'
        ready, lines = self.judge.judge(self.service.observe(self.pid))
        for line in lines:
            log_line(line)
        return 'ready' if ready else None

    # -- the run --

    def run(self):
        self.install_signals()
        if not self.notice.read_preference(self.environ.get('HOME')):
            log_line("switched off in the preferences ('Start Splash'); none shown.")
            return 0
        identity = process_identity(self.proc_dir, self.pid)
        self.open_window()
        outcome, why = None, ''
        if identity is None:
            outcome = 'failed'
            why = (f"the keymapper's process '{self.pid}' had ended before it could be looked "
                   f"at")
        else:
            log_line(f"waiting up to {self.limit_secs} s for the keymapper (process "
                     f"'{self.pid}') to be ready: its virtual keyboard listed and its input "
                     f"devices open; 'did not start' if the process ends first.")
        next_look = self.began
        next_status = self.began + STATUS_EVERY_SECS
        while outcome is None and not self.stopping:
            now = self.clock()
            if now >= next_look:
                next_look = now + self.notice.POLL_SECS
                state = self.look(identity)
                if state == 'ready':
                    outcome, why = 'ready', f'the keymapper is ready after {self.secs()} s'
                    break
                if state == 'ended':
                    outcome = 'failed'
                    why = (f"the keymapper's process '{self.pid}' ended {self.secs()} s after "
                           f"the start")
                    break
            if now - self.began >= self.limit_secs:
                outcome = 'failed'
                why = f'the keymapper was not ready {self.limit_secs} s after the start'
                break
            if now >= next_status:
                next_status = now + STATUS_EVERY_SECS
                log_line(f"still waiting for the keymapper (process '{self.pid}') to be "
                         f"ready, {self.secs()} s after the start (limit {self.limit_secs} s).")
            self.window_events()
            self.wait(min(next_look, self.began + self.limit_secs) - self.clock())
        if self.stopping:
            self.stop()
            return 0
        self.window_events()
        self.present(outcome, why)
        return 0

    def present(self, outcome, why):
        shown_text = 'did not start' if outcome == 'failed' else 'ready'
        if self.presentation == 'closed':
            log_line(f"{why}; not showing '{shown_text}' (the splash window was closed by a "
                     f"click).")
            return
        if self.presentation == 'notify' or self.service.window is None:
            log_line(f"{why}.")
            if self.presentation == 'notify':
                self.service.notify(outcome)
            return
        log_line(f"{why}; showing '{shown_text}'.")
        window = self.service.window
        window.say(outcome)
        # End of input: the window closes at the outcome's time once it is on screen.
        try:
            window.proc.stdin.close()
        except (OSError, ValueError):
            pass
        deadline = self.clock() + OUTCOME_SHOW_SECS[outcome] + OUTCOME_SPARE_SECS
        while not self.window_events(outcome):
            if self.stopping:
                self.stop()
                return
            if self.clock() >= deadline:
                log_line(f"the splash window did not close by itself in "
                         f"{OUTCOME_SHOW_SECS[outcome] + OUTCOME_SPARE_SECS} s; stopping it.")
                self.close_window()
                if not self.window_shown:
                    self.to_notifications(outcome, 'the splash window was never shown')
                return
            self.wait(deadline - self.clock())

    def stop(self):
        log_line('stopped; closing the splash.')
        self.service.stopping = True
        if self.presentation == 'notify':
            self.service.notify('stopped')
        self.close_window()


def main(argv=None, proc_dir=None, dmi_root=None):
    parsed = parse_args(sys.argv[1:] if argv is None else argv)
    if parsed is None:
        log_line('usage: toshy-config-start-notice.py --pid=PID [--limit=SECONDS]')
        return 2
    # The real path: 'assets' is beside this folder, not beside a link to it
    scripts_dir = os.path.dirname(os.path.realpath(__file__))
    notice = load_notice(scripts_dir)
    if notice is None:
        return 1
    runner = None
    try:
        runner = Runner(notice, parsed[0], limit_secs=parsed[1], scripts_dir=scripts_dir,
                        proc_dir=proc_dir, dmi_root=dmi_root)
        return runner.run()
    except Exception as run_err:        # a bug or an odd system: the window goes, nothing else
        log_line(f"stopped by an error ('{type(run_err).__name__}: {run_err}').")
        if runner is not None:
            try:
                runner.close_window()
            except Exception:
                pass
        return 1


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()
    sys.exit(main())

# End of file #
