#!/usr/bin/env python3
"""
scripts/toshy-start-notice.py

The start notice service ('toshy-start-notice.service', started by 'tshysvc-start-notice'): a
small splash window while the keymapper starts, until it is ready.

    "starting"       when the config service ('toshy-config.service') starts the keymapper
    "ready"          once the keymapper is ready (see ReadyJudge); the window closes ~2 s later
    "did not start"  when that has not happened within LIMIT_SECS of the start, or when the
                     config service stopped with a failure; the window closes after ~10 s
    (closed)         at once when the config service is stopped on purpose, or when it ended
                     with RUNTIME_STATUS (its start script sends its own notification then);
                     a click closes the window too

Between the keymapper's start and its grab of the keyboards there is a gap of a few seconds,
longer when a key is held (the keymapper waits for held keys to be released before it grabs a
keyboard), and nothing else on the screen spans it. The splash does. The window is the
separate program 'toshy-start-splash.py' (GTK4, else Tk), a child of this service; when it
reports no usable toolkit or display (its status 5), dies, or ends without ever having been
on screen while an outcome waited for it, the same texts go to desktop notifications
instead. A window refused only because the session's environment had not reached the user
manager yet (no session type, no display; at a login) is tried again at the next start of the
sequence, and the 'starting' notification is withdrawn once it shows. When the service is
stopped during a start that notifications stand in for, "stopped" replaces "starting". The
window's stderr is read here: GTK's theme parser warnings (a theme's style sheet, not the
window's own) are left out and counted in one line, the rest goes to this service's log.

One owner for the session. The unit is not enabled for login: 'tshysvc-config', at every start
of the config service, starts this service when it is not running and pokes it (SIGUSR1 to its
main process; see the launcher 'tshysvc-start-notice' for why a poke can never end a service
that is just starting). The service does not watch for starts when it is idle: it sleeps until
a poke, and it takes one look at the config service when it starts. When the look a poke
brings cannot be read, it looks again, POKE_LOOKS looks in all. Whatever it needs to know
across a restart loop is held in memory, here, for the session.

The rules live in decide(), a function with no I/O: it takes the state and one event (a poke,
a look at the config service, "ready" for a main process, a tick of the monotonic clock, the
window shown, closed by the user or ended with its status, the preference's value) and returns
the new state and a list of actions (open the window with a text, send it a word, send a
notification, set this service's status text, log a line, read the preference, take a look).
The Service class around it is the thin I/O shell; each outside call it makes is bounded and
checks what it reads.

    A start is a new main process of the config service (or the service activating with none
    yet). NRestarts 0 is a start by hand ('restart', a start from stopped, the first one); more
    is an automatic restart (a crash, a restart loop; also a 'start' while an automatic restart
    is pending, which systemd takes as that restart).
    A start by hand gets a full sequence: "starting", then "ready" or "did not start", its
    limit counted from that start (a start by hand during a sequence starts the sequence and
    its limit again, in the same window). Automatic restarts while a sequence is unresolved
    belong to it: the limit goes on, the window stays on "starting".
    At the limit "did not start" shows once and the loop counts as reported (in memory). Its
    later automatic restarts are followed quietly: nothing is shown until the keymapper is
    ready (then "ready" shows once, and the memory is cleared) or a start by hand comes (the
    memory is cleared, and it gets a full sequence). A keymapper still starting at the limit
    that becomes ready later gets "ready" the same way.
    One window at a time. No limit on the number of starts followed. The preference
    'start_splash' is read at each start by hand and at the first start of a sequence.
    When the service starts and finds the keymapper already running and ready, it shows
    nothing.

The service publishes where it is as its unit's status text (sd_notify 'STATUS='), one of:
    idle                nothing followed
    splash pid=N        a splash window is on screen (or on its way) for the start of main
                        process N; the KWin kickstart waits while this shows
    following pid=N     a start followed with no window (clicked away, or notifications)
    quiet pid=N         a restart loop followed quietly after "did not start"
    checking pid=N      at its own start: is the running keymapper ready already?

Logs: 'journalctl --user -b -u toshy-start-notice'.
"""
__version__ = '20261226'

import os
import sys
import copy
import time
import fcntl
import select
import shutil
import signal
import socket
import subprocess

# The Toshy folder (this file is in its 'scripts' folder), for 'toshy_common.stdio_fence':
# last on the module path, so nothing in it can stand in for a standard module. The real path,
# as the folder can be reached through a link.
TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TOSHY_DIR not in sys.path:
    sys.path.append(TOSHY_DIR)

CONFIG_UNIT = 'toshy-config.service'
NOTICE_UNIT = 'toshy-start-notice.service'

# The texts are the owner's to change. This is their one place: the splash window gets them
# from here (its own text is only the click line, in 'toshy-start-splash.py').
# "Hands off the keyboard": the keymapper waits for held keys to be released before it grabs a
# keyboard (up to 5 s each), so typing during the start delays the grab. A line break shows as
# one in the window and in a notification's body.
TEXT_STARTING = ('Toshy is starting.\nHands off the keyboard for a moment.\n'
                 'The keyboard will be remapped in a few seconds.')
TEXT_READY = 'Toshy is ready. The keyboard is remapped.'
# On a handheld whose built-in devices Toshy leaves alone (a Steam Deck), only external
# keyboards are remapped; see choose_texts().
TEXT_STARTING_HANDHELD = ('Toshy is starting.\nHands off the keyboard for a moment.\n'
                          'Any external keyboards will be remapped in a few seconds.')
TEXT_READY_HANDHELD = 'Toshy is ready. Remapping any external keyboards.'
TEXT_FAILED = "Toshy did not start. Run 'toshy-services-log' to see why."
# Only in a notification, when the service was stopped on purpose.
TEXT_STOPPED = 'Toshy was stopped.'
TEXTS = {'starting': TEXT_STARTING, 'ready': TEXT_READY, 'failed': TEXT_FAILED,
         'stopped': TEXT_STOPPED}
# The failure text of the config-only start ('toshy-config-start-notice.py', the start without
# the systemd unit), which uses the wording choose_texts() picks for the rest. The services log
# holds nothing of that start (without systemd there is no such log; from the tray or a
# terminal the keymapper's output goes to the log of 'toshy-config-start'), and 'toshy-debug'
# shows the keymapper's start in a terminal on any system.
TEXT_FAILED_CONFIG_ONLY = "Toshy did not start. Run 'toshy-debug' to see why."
NOTICE_TITLE = 'Toshy'
NOTICE_ICON = 'toshy_app_icon_rainbow'

LIMIT_SECS = 45                 # from a start to "did not start"
POLL_SECS = 1                   # the look interval while a start or a loop is followed
SLOW_AFTER_SECS = 180           # a loop followed quietly this long is looked at less often:
SLOW_POLL_SECS = 5
CALL_SECS = 3                   # time limit of each 'systemctl', 'journalctl', 'notify-send'
STEADY_DOWN_LOOKS = 2           # looks in a row with the config service down before it counts
POKE_LOOKS = 3                  # looks after a poke while idle, POLL_SECS apart, when one fails
STOP_NOTIFY_SECS = 1            # the 'stopped' notification's time limit as the service stops
# The window program's own limit, started again at each 'starting' (it is kept for the whole
# sequence and shows whenever it maps); the service stops it WINDOW_SPARE_SECS after that.
WINDOW_LIMIT_SECS = 120
WINDOW_SPARE_SECS = 15
NO_WINDOW_STATUS = 5            # the window program's status for no toolkit or display
# Why the last window of a sequence could not be shown, as a word. The service's own checks
# give 'no-session' (no graphical session type) and 'no-display' (no DISPLAY or
# WAYLAND_DISPLAY): at a login the session's environment can reach the user manager after the
# first start, so the next start of the sequence tries the window again. 'no-toolkit' (the
# window program's status 5), 'unusable' (a gamescope session, the program missing or not
# starting) and 'ended' (it died) stay notifications for the sequence.
CURABLE_REFUSALS = ('no-session', 'no-display')
# How long the window shows the outcome (CLOSE_AFTER_MS in 'toshy-start-splash.py'): the
# kickstart's wait is bounded by LIMIT_SECS, the failure's time and a margin.
FAILED_SHOW_SECS = 10
PREF_KEY = 'start_splash'
# The config service's exit status when there is no usable Toshy runtime ('tshysvc-config'
# exits with it, and its unit does not restart on it): RUNTIME_UNUSABLE_EXIT_STATUS of
# 'toshy_common/exit_statuses.py', kept here as this file also loads without that folder.
RUNTIME_STATUS = 79
PREF_BUSY_SECS = 2
VIRT_KEYBOARD_NAME = 'XWayKeyz (virtual) Keyboard'
VIRT_DEVICE_PREFIX = 'XWayKeyz (virtual) '
# The keymapper's own line once its first device grabs are done (vendored 'input.py').
KEYMAPPER_READY_LINE = '(--) Ready to process input.'
KEYMAPPER_NAMES = ('xwaykeyz', '.xwaykeyz-wrapped', 'xwaykeyz-wrapped')
JOURNAL_SILENT_LOOKS = 3        # looks with no journal line at all before it is given up
KEYBOARDLESS_LOOKS = 8
DEVICES_READ_CAP = 262144
FD_SCAN_CAP = 4096
READ_CAP = 65536                # the most read from any one tool's output
SHOW_PROPS = ('ActiveState', 'SubState', 'MainPID', 'NRestarts', 'Result', 'ExecMainStatus')
# What the window gets from the user manager's environment (refreshed at each window: a
# session switch or a new login can change them while this service runs).
DISPLAY_VARS = ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_SESSION_TYPE',
                'XDG_CURRENT_DESKTOP', 'XDG_SESSION_DESKTOP', 'DBUS_SESSION_BUS_ADDRESS')
PROC_DIR = '/proc'              # a test points it elsewhere
# The window program's stderr: read here, a line at most this long (longer lines are cut), at
# most STDERR_READ_CHUNKS reads of 4096 bytes per pass of the loop. GTK's theme parser
# warnings (a theme written for another GTK version can give a hundred at each start) are
# dropped and counted; every other line, a traceback included, goes on to this service's own
# stderr (the journal).
STDERR_LINE_CAP = 4096
STDERR_READ_CHUNKS = 16
THEME_PARSER_WORDS = ('Theme parser error', 'Theme parser warning')


def log_line(text):
    try:
        print(f'Toshy start notice: {text}', flush=True)
    except (OSError, ValueError):
        pass


def _write_stderr(line):
    try:
        print(line, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


# ---- The config service as seen at one look ----

class Look:
    """One look at the config service. 'pid' is 0 without a main process; 'restarts' is None
    when NRestarts could not be read."""

    def __init__(self, state='', substate='', pid=0, restarts=None, result='', status=''):
        self.state, self.substate, self.pid = state, substate, pid
        self.restarts, self.result, self.status = restarts, result, status

    def __repr__(self):
        return (f'Look({self.state!r}, {self.substate!r}, pid={self.pid}, '
                f'restarts={self.restarts}, result={self.result!r})')

    @property
    def auto_restart_pending(self):
        return self.substate.startswith('auto-restart')

    @property
    def running(self):
        """A main process exists and the service is up or coming up."""
        return self.pid > 0 and self.state in ('active', 'activating', 'reloading')

    @property
    def down(self):
        return self.state in ('inactive', 'failed') and not self.auto_restart_pending


def small_number(text, limit=10):
    """A whole number of at most 'limit' plain digits, or None."""
    text = (text or '').strip()
    if not text or len(text) > limit or not all(char in '0123456789' for char in text):
        return None
    return int(text)


def parse_show(text):
    """A Look from the output of 'systemctl show -p ...' (NAME=VALUE lines), or None when
    the output does not hold ActiveState (unreadable)."""
    values = {}
    for line in (text or '').splitlines()[:64]:
        name, sep, value = line.partition('=')
        if sep and name in SHOW_PROPS and name not in values:
            values[name] = value.strip()
    if not values.get('ActiveState'):
        return None
    pid = small_number(values.get('MainPID'))
    return Look(state=values['ActiveState'], substate=values.get('SubState', ''),
                pid=pid if pid is not None else 0,
                restarts=small_number(values.get('NRestarts')),
                result=values.get('Result', ''), status=values.get('ExecMainStatus', ''))


# ---- The decision function ----

class State:
    """Everything decide() knows. A fresh one is idle."""

    def __init__(self):
        self.mode = 'idle'          # 'idle', 'sequence', 'reported', 'checking'
        self.known_pid = 0          # the last main process seen
        self.ready_pid = 0          # the main process judged ready last
        self.seq_pid = 0            # the main process the sequence follows
        self.seq_began = 0.0        # monotonic time of the start that began the sequence
        self.seq_restarts = None
        self.pending_nopid = None   # NRestarts of a start seen activating with no process yet
        self.down_looks = 0
        self.down_kind = ''
        self.awaiting = None        # a start waiting for the preference: (by_hand, pid, now)
        self.window = None          # None, 'pending' (started, not shown yet), 'shown'
        self.window_word = ''       # the last text word the window was given
        self.window_seq_closed = False      # the user closed it in this sequence
        self.window_reopened = False
        self.presentation = ''      # 'window', 'notify', 'closed' (clicked away)
        self.notified_starting = False      # a 'starting' notification stands (not replaced)
        self.window_refusal = ''    # why the last window could not be shown (CURABLE_REFUSALS)
        self.reported_at = 0.0
        self.quiet_starts = 0
        self.slow = False
        self.unreadable_said = False
        self.poke_looks_left = 0    # looks still to take after a poke whose look failed (idle)
        self.status = 'idle'        # the status text published last (READY=1 sends 'idle')


def decide(state, event):
    """The new state and a list of actions for one event. No I/O.

    Events (tuples):
        ('startup', look, now)          the service's first look (look may be None)
        ('poke', now)                   'tshysvc-config' says a start is happening
        ('look', look, now, origin)     a look at the config service; origin 'poke' or 'poll'
        ('ready', pid, now)             the keymapper of main process pid is ready
        ('tick', now)                   the monotonic clock
        ('window', what, value, now)    what: 'shown', 'closed' (by the user), 'exited'
                                        (value: its exit status, negative for a signal),
                                        'refused' (not started; value: the reason word)
        ('preference', is_on, now)
        ('stop', now)                   the service is stopping
    Actions (tuples):
        ('look',)  ('read_preference',)  ('open_window', word)  ('say', word)
        ('notify', word)  ('withdraw',)  ('status', text)  ('log', text)  ('new_judge',)
    """
    state = copy.copy(state)
    actions = []
    kind = event[0]
    if kind == 'startup':
        _on_startup(state, event[1], event[2], actions)
    elif kind == 'poke':
        actions.append(('look',))
    elif kind == 'look':
        _on_look(state, event[1], event[2], event[3], actions)
    elif kind == 'ready':
        _on_ready(state, event[1], event[2], actions)
    elif kind == 'tick':
        _on_tick(state, event[1], actions)
    elif kind == 'window':
        _on_window(state, event[1], event[2], event[3], actions)
    elif kind == 'preference':
        _on_preference(state, event[1], event[2], actions)
    elif kind == 'stop':
        _on_stop(state, actions)
    status = status_text(state)
    if status != state.status:
        state.status = status
        actions.append(('status', status))
    return state, actions


def status_text(state):
    if state.window is not None:
        return f'splash pid={state.seq_pid}'
    if state.mode == 'sequence':
        return f'following pid={state.seq_pid}'
    if state.mode == 'reported':
        return f'quiet pid={state.seq_pid}'
    if state.mode == 'checking':
        return f'checking pid={state.seq_pid}'
    return 'idle'


def look_interval(state):
    """Seconds to the next look, or None (idle: only a poke brings one, and the looks again
    after a poke whose look failed)."""
    if state.mode == 'idle' and state.poke_looks_left > 0:
        return POLL_SECS
    if state.mode in ('sequence', 'checking'):
        return POLL_SECS
    if state.mode == 'reported':
        return SLOW_POLL_SECS if state.slow else POLL_SECS
    return None


def _log(actions, text):
    actions.append(('log', text))


def _secs(now, since):
    return max(0, int(now - since))


def _on_startup(state, look, now, actions):
    if look is not None and look.pid > 0:
        state.known_pid = look.pid
    if look is not None and look.running:
        state.mode = 'checking'
        state.seq_pid = look.pid
        state.seq_began = now
        state.seq_restarts = look.restarts
        actions.append(('new_judge',))
        _log(actions, f"started; '{CONFIG_UNIT}' runs (main process '{look.pid}'): looking "
                      f"whether its keymapper is ready already (nothing is shown for it), until "
                      f"a start comes.")
    else:
        what = 'could not be read' if look is None else f"is '{look.state}'"
        _log(actions, f"started; '{CONFIG_UNIT}' {what}; waiting for a start.")


def _on_look(state, look, now, origin, actions):
    if look is None:
        _on_unreadable(state, origin, actions)
        return
    state.unreadable_said = False
    if state.poke_looks_left > 0:
        # A look again after a poke whose look failed: it stands for that poke.
        state.poke_looks_left = 0
        origin = 'poke'
    by_hand = look.restarts == 0
    start = None            # (by_hand, pid) of a start seen at this look
    if look.running and look.pid != state.known_pid:
        if state.pending_nopid is not None and state.pending_nopid == look.restarts:
            # The main process of a start already seen while it was coming up.
            if state.mode in ('sequence', 'reported', 'checking'):
                state.seq_pid = look.pid
        else:
            start = (by_hand, look.pid)
        state.pending_nopid = None
    elif (origin == 'poke' and look.running and look.pid != state.ready_pid
          and state.mode in ('idle', 'checking')):
        # The poke comes from the main process itself, just before the keymapper starts in it.
        start = (by_hand, look.pid)
    elif (look.state == 'activating' and look.pid == 0 and not look.auto_restart_pending
          and state.pending_nopid is None):
        state.pending_nopid = look.restarts
        start = (by_hand, 0)
    if look.pid > 0:
        state.known_pid = look.pid
    if look.down or look.auto_restart_pending:
        state.pending_nopid = None
    if start is not None:
        state.down_looks = 0
        _on_start(state, start[0], start[1], look, now, actions)
        return
    if look.down and state.mode != 'idle':
        down_kind = 'stopped' if look.result == 'success' else 'failed'
        if down_kind != state.down_kind:
            state.down_looks = 0
        state.down_kind = down_kind
        state.down_looks += 1
        if state.down_looks >= STEADY_DOWN_LOOKS:
            _on_down(state, look, now, actions)
    else:
        state.down_looks = 0


def _on_unreadable(state, origin, actions):
    """A look that could not be read. A poke's look stands for the next POKE_LOOKS - 1 looks
    as well, in every mode: the first that reads is taken as the poke's (a start from the main
    process already seen, as at the service's own start, is found only so). Outside idle the
    looks go on by themselves; idle, only those looks come, and the start is lost after them."""
    retry = origin != 'poke' and state.poke_looks_left > 0
    if origin == 'poke':
        state.poke_looks_left = POKE_LOOKS - 1
    elif retry:
        state.poke_looks_left -= 1
    if state.mode != 'idle':
        if not state.unreadable_said:
            state.unreadable_said = True
            _log(actions, f"'{CONFIG_UNIT}' could not be read; looking again.")
        return
    if origin == 'poke':
        _log(actions, f"'{CONFIG_UNIT}' could not be read after a poke; looking again, up to "
                      f"{POKE_LOOKS - 1} more times {POLL_SECS} s apart.")
    elif retry and state.poke_looks_left == 0:
        _log(actions, f"'{CONFIG_UNIT}' could not be read in {POKE_LOOKS} looks after a "
                      f"poke; this start gets no splash.")


def _on_start(state, by_hand, pid, look, now, actions):
    how = 'a start by hand' if by_hand else 'an automatic restart'
    if look.restarts is None:
        how = 'a start (its restart count could not be read)'
    where = f"'{CONFIG_UNIT}' (main process '{pid or 'none yet'}', NRestarts " \
            f"{look.restarts if look.restarts is not None else 'unknown'})"
    if state.mode == 'sequence' and not by_hand:
        state.seq_pid = pid
        _log(actions, f"{how} of {where} during the sequence, "
                      f"{_secs(now, state.seq_began)} s after its start: part of it, its limit "
                      f"goes on.")
        _retry_window(state, actions)
        return
    if state.mode == 'reported' and not by_hand:
        state.seq_pid = pid
        state.quiet_starts += 1
        if state.quiet_starts == 1:
            _log(actions, f"{how} of {where}: 'did not start' was shown for this restart loop; "
                          f"following it quietly (only 'ready' is shown).")
        return
    if state.mode == 'reported':
        _log(actions, f"{how} of {where}: the restart loop's 'did not start' is forgotten.")
        _clear_reported(state)
    # A start that needs the preference: by hand, or the first of a sequence.
    state.awaiting = (by_hand, pid, now, look.restarts, how, where)
    actions.append(('read_preference',))


def _on_preference(state, is_on, now, actions):
    if state.awaiting is None:
        return
    by_hand, pid, began, restarts, how, where = state.awaiting
    state.awaiting = None
    if not is_on:
        _log(actions, f"{how} of {where}; switched off in the preferences ('Start Splash'); "
                      f"none shown.")
        if state.mode == 'sequence':
            _say(state, 'stopped', actions)
        state.mode = 'idle'
        state.seq_pid = pid
        return
    again = state.mode == 'sequence'
    state.mode = 'sequence'
    state.seq_pid = pid
    state.seq_began = began
    state.seq_restarts = restarts
    state.down_looks = 0
    state.window_seq_closed = False
    state.window_reopened = False
    actions.append(('new_judge',))
    _log(actions, f"{how} of {where}: {'the sequence starts again; ' if again else ''}"
                  f"following it for up to {LIMIT_SECS} s.")
    if state.window is not None:
        state.presentation = 'window'
        _say(state, 'starting', actions)
    else:
        _open(state, 'starting', actions)


def _open(state, word, actions):
    state.window = 'pending'
    state.window_word = word
    state.presentation = 'window'
    state.window_refusal = ''
    actions.append(('open_window', word))


def _retry_window(state, actions):
    """At a start inside a sequence that notifications stand in for: the window once more
    when its refusal was one this start can have cured (CURABLE_REFUSALS)."""
    if (state.window is None and state.presentation == 'notify'
            and state.window_refusal in CURABLE_REFUSALS):
        _log(actions, f"the splash window was refused at an earlier start "
                      f"('{state.window_refusal}'); trying it again for this one.")
        _open(state, 'starting', actions)


def _notify(state, word, actions):
    """A notification; any word but 'starting' replaces a 'starting' one that stands."""
    state.notified_starting = word == 'starting'
    actions.append(('notify', word))


def _say(state, word, actions):
    """A word for the window when there is one; 'stopped' closes it."""
    if state.window is None:
        return False
    if word != 'stopped':
        state.window_word = word
    else:
        state.window_word = 'stopped'
    actions.append(('say', word))
    return True


def _present_outcome(state, word, actions):
    if state.presentation == 'window' and _say(state, word, actions):
        return
    if state.presentation == 'notify':
        if word != 'stopped' or state.notified_starting:
            _notify(state, word, actions)


def _showing(state, text):
    """How a log line names an outcome: shown, or not when a click closed the window."""
    if state.presentation == 'closed':
        return f"not showing '{text}' (the splash window was closed by a click)"
    return f"showing '{text}'"


def _on_ready(state, pid, now, actions):
    if pid <= 0:
        return
    if state.mode == 'sequence' and pid == state.seq_pid:
        _log(actions, f"the keymapper is up (main process '{pid}') after "
                      f"{_secs(now, state.seq_began)} s; {_showing(state, 'ready')}.")
        _present_outcome(state, 'ready', actions)
    elif state.mode == 'reported' and pid == state.seq_pid:
        _log(actions, f"the keymapper is up (main process '{pid}') "
                      f"{_secs(now, state.seq_began)} s after the start that was reported, after "
                      f"{state.quiet_starts} restarts followed quietly; showing 'ready'.")
        if state.window is not None:
            state.presentation = 'window'
            _say(state, 'ready', actions)
        else:
            _open(state, 'ready', actions)
        _clear_reported(state)
    elif state.mode == 'checking' and pid == state.seq_pid:
        _log(actions, f"the keymapper of main process '{pid}' is ready already; nothing shown.")
    else:
        state.ready_pid = pid
        return
    state.ready_pid = pid
    state.mode = 'idle'


def _clear_reported(state):
    state.quiet_starts = 0
    state.slow = False
    state.reported_at = 0.0


def _on_tick(state, now, actions):
    if state.mode == 'sequence' and now - state.seq_began >= LIMIT_SECS:
        _log(actions, f"the keymapper of '{CONFIG_UNIT}' was not up {LIMIT_SECS} s after its "
                      f"start (main process '{state.seq_pid or 'none'}'); "
                      f"{_showing(state, 'did not start')}, then following its restarts "
                      f"quietly.")
        _present_outcome(state, 'failed', actions)
        state.mode = 'reported'
        state.reported_at = now
        state.quiet_starts = 0
        state.slow = False
    elif (state.mode == 'reported' and not state.slow
          and now - state.reported_at >= SLOW_AFTER_SECS):
        state.slow = True
        _log(actions, f"the restart loop goes on {_secs(now, state.reported_at)} s after 'did "
                      f"not start' ({state.quiet_starts} restarts followed quietly); looking "
                      f"every {SLOW_POLL_SECS} s now, and at each start.")
    elif state.mode == 'checking' and now - state.seq_began >= LIMIT_SECS:
        _log(actions, f"the keymapper of main process '{state.seq_pid}', running when this "
                      f"service started, was not seen ready in {LIMIT_SECS} s; nothing shown.")
        state.mode = 'idle'


def _runtime_missing(look):
    """Whether the config service ended with RUNTIME_STATUS; a status that is missing, empty
    or not that number is not."""
    status = getattr(look, 'status', None)
    return isinstance(status, str) and status.strip() == str(RUNTIME_STATUS)


def _on_down(state, look, now, actions):
    what = (f"'{CONFIG_UNIT}' went '{look.state}' (result '{look.result}', status "
            f"'{look.status}')")
    # With no usable runtime the start script sends its own notification, which says what to
    # do ('tshysvc-config'), so nothing here says 'did not start' as well: the splash closes,
    # or the 'starting' notification is withdrawn. When the script could not send it (no
    # 'notify-send', no session bus, no usable XDG_RUNTIME_DIR), the user gets no message
    # from either side; that is accepted for this rare case.
    if state.down_kind == 'failed' and _runtime_missing(look) and state.mode != 'idle':
        reported = 'the start script reported the missing Python runtime itself'
        if state.mode == 'sequence':
            _log(actions, f"{what} {_secs(now, state.seq_began)} s after its start: {reported}; "
                          f"closing the splash, not showing 'did not start'.")
            if state.presentation == 'window':
                _say(state, 'stopped', actions)
            elif state.presentation == 'notify' and state.notified_starting:
                state.notified_starting = False
                actions.append(('withdraw',))
        else:
            _log(actions, f"{what}: the restart loop has ended; {reported}.")
            _clear_reported(state)
        state.mode = 'idle'
        state.down_looks = 0
        return
    if state.mode == 'sequence':
        if state.down_kind == 'stopped':
            closing = ('the splash window was closed by a click already'
                       if state.presentation == 'closed' else 'closing the splash')
            _log(actions, f"{what} {_secs(now, state.seq_began)} s after its start: stopped on "
                          f"purpose; {closing}.")
            _present_outcome(state, 'stopped', actions)
        else:
            _log(actions, f"{what} {_secs(now, state.seq_began)} s after its start; "
                          f"{_showing(state, 'did not start')}.")
            _present_outcome(state, 'failed', actions)
    elif state.mode == 'reported':
        _log(actions, f"{what}: the restart loop has ended; nothing more is followed.")
        _clear_reported(state)
    state.mode = 'idle'
    state.down_looks = 0


def _on_window(state, what, value, now, actions):
    if state.window is None:
        return
    if what == 'shown':
        if state.window == 'pending':
            state.window = 'shown'
            _log(actions, f"the splash window is on screen ('{state.window_word}'), "
                          f"{_secs(now, state.seq_began)} s after the start.")
            if state.notified_starting:
                # A window tried again after a refusal: the user does not get both.
                state.notified_starting = False
                _log(actions, "withdrawing the 'starting' notification sent before the window "
                              "could be shown.")
                actions.append(('withdraw',))
        return
    if what == 'closed':
        state.window_seq_closed = True
        if state.presentation == 'window':
            state.presentation = 'closed'
        _log(actions, 'the splash window was closed by a click; nothing more is shown for this '
                      'start.')
        return
    if what not in ('exited', 'refused'):
        return
    refusal = 'ended'
    if what == 'refused':
        refusal = value if value in CURABLE_REFUSALS else 'unusable'
        value = NO_WINDOW_STATUS
    elif value == NO_WINDOW_STATUS:
        refusal = 'no-toolkit'
    was_shown = state.window == 'shown'
    word = state.window_word
    state.window = None
    if state.window_seq_closed or word == 'stopped':
        return
    if value == 0 and word in ('ready', 'failed') and was_shown:
        return
    unresolved = state.mode == 'sequence'
    if value == 0 and was_shown and unresolved and not state.window_reopened:
        # It was closing after an outcome as 'starting' reached it: a new window.
        state.window_reopened = True
        _log(actions, "the splash window closed as the next start came; opening it again.")
        _open(state, 'starting', actions)
        return
    if refusal == 'no-session':
        why = 'no graphical session (yet)'
    elif refusal == 'no-display':
        why = 'no DISPLAY or WAYLAND_DISPLAY (yet)'
    elif refusal == 'unusable':
        why = 'it cannot run here'
    elif value == NO_WINDOW_STATUS:
        why = 'no usable toolkit or display for it'
    elif value is None or value < 0:
        why = f'it ended by signal {-value if value is not None else "unknown"}'
    else:
        why = f'it ended with status {value}'
    if unresolved:
        state.presentation = 'notify'
        state.window_refusal = refusal
        if state.notified_starting:
            _log(actions, f"the splash window could not be shown ({why}); the 'starting' "
                          f"notification stays.")
            return
        _log(actions, f"the splash window could not be shown ({why}); using a notification.")
        _notify(state, 'starting', actions)
    elif word in ('ready', 'failed') and not was_shown:
        # An outcome for a window that never came on screen (no toolkit, or one that never
        # mapped until its own limit): the outcome as a notification.
        state.presentation = 'notify'
        state.window_refusal = refusal
        _log(actions, f"the splash window ended without being shown ({why}); showing "
                      f"'{word}' in a notification.")
        _notify(state, word, actions)
    else:
        _log(actions, f"the splash window ended before it showed '{word}' ({why}).")


def _on_stop(state, actions):
    """The service stops: a 'starting' notification of an unresolved sequence would stay on
    screen for its full time, so 'stopped' replaces it. A window closes by itself (its pipe
    ends)."""
    if state.mode == 'sequence' and state.notified_starting:
        _log(actions, "stopping during a start; replacing the 'starting' notification with "
                      "'stopped'.")
        _notify(state, 'stopped', actions)


# ---- "Ready" ----

class ReadyJudge:
    """How "ready" is judged for one sequence, from one observation per look of the config
    service's current main process:
      journal   the keymapper's own KEYMAPPER_READY_LINE in the journal of that process. It
                prints it after its first grab of every device it found at start (also one
                grabbed late, after a held key), so it follows the grabs. Needs 'journalctl'
                and a unit with 'PYTHONUNBUFFERED=1' (older units deliver the line only when
                the keymapper exits).
      devices   otherwise: the process holds an input device open other than its own virtual
                ones, on two looks in a row (or KEYBOARDLESS_LOOKS looks with none). That
                comes up to a few seconds before a grab that waits for a held key, and a
                mouse or tablet counts too.
    Either way only when the process is the keymapper and its virtual keyboard is listed. The
    journal rule falls back to the devices rule for the rest of the sequence when a journal
    read fails, or when the journal shows no line at all of the keymapper's process (which
    always logs at start) on JOURNAL_SILENT_LOOKS looks: it cannot be read from here then."""

    def __init__(self, rule):
        self.rule = rule
        self.steady = 0
        self.last_pid = 0
        self.silent = 0

    def reset(self):
        self.steady, self.last_pid, self.silent = 0, 0, 0

    def judge(self, observation):
        """(ready, log lines) for one observation: a dict with 'pid', 'keymapper' (bool),
        'listed' (the virtual keyboard), 'inputs' (count), and for the journal rule
        'journal_ready' and 'journal_any' (True, False, or None when the read failed)."""
        lines = []
        pid = observation.get('pid') or 0
        if pid <= 0 or not observation.get('keymapper') or not observation.get('listed'):
            self.reset()
            return False, lines
        if pid == self.last_pid:
            self.steady += 1
        else:
            self.steady, self.silent, self.last_pid = 1, 0, pid
        if self.rule == 'journal':
            ready_read = observation.get('journal_ready')
            if ready_read is True:
                return True, lines
            any_read = observation.get('journal_any') if ready_read is False else None
            if ready_read is None or any_read is None:
                self.rule = 'devices'
                lines.append("the journal could not be read; judging 'ready' by the devices "
                             "rule.")
            elif any_read is False:
                self.silent += 1
                if self.silent >= JOURNAL_SILENT_LOOKS:
                    self.rule = 'devices'
                    lines.append(f"the journal shows nothing of the keymapper's process "
                                 f"'{pid}'; judging 'ready' by the devices rule.")
            else:
                self.silent = 0
            if self.rule == 'journal':
                return False, lines
        inputs = observation.get('inputs') or 0
        return (inputs > 0 and self.steady >= 2) or self.steady >= KEYBOARDLESS_LOOKS, lines


def parse_devices(listing):
    """(virtual event nodes, virtual keyboard listed) from the kernel's input device list."""
    nodes, listed, name = set(), False, ''
    for line in listing.splitlines():
        if line.startswith('N: Name="') and line.endswith('"'):
            name = line[len('N: Name="'):-1]
            if name == VIRT_KEYBOARD_NAME:
                listed = True
        elif line.startswith('H: Handlers='):
            if name.startswith(VIRT_DEVICE_PREFIX):
                for handler in line[len('H: Handlers='):].split():
                    if handler.startswith('event') and handler[5:].isdigit():
                        nodes.add(handler)
        elif line == '':
            name = ''
    return nodes, listed


def is_keymapper(cmdline_args):
    """Whether the base name of one of the first four arguments of a command line is, as a
    whole, one of KEYMAPPER_NAMES: 'xwaykeyz' (pip's console script in a venv, or the bare
    command), '.xwaykeyz-wrapped' (Nix: the package's wrapper renames the real script), or
    'xwaykeyz-wrapped'. No substring match: a Nix store folder holding 'xwaykeyz' does not
    count."""
    return any(arg.rsplit('/', 1)[-1] in KEYMAPPER_NAMES for arg in cmdline_args[:4])


# ---- The I/O shell ----

def run_tool(args, limit=CALL_SECS, env=None):
    """(status, output) of one bounded call; output capped at READ_CAP bytes, status None
    when it could not run or ran out of time."""
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=limit, env=env, cwd='/')
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ''
    output = proc.stdout[:READ_CAP].decode('utf-8', 'replace')
    if len(proc.stdout) > READ_CAP:
        return None, output
    return proc.returncode, output


def read_capped(path, cap):
    """(text, cut) of a file read up to cap bytes, or (None, False)."""
    try:
        with open(path, 'rb') as read_file:
            data = read_file.read(cap + 1)
    except OSError:
        return None, False
    return data[:cap].decode('utf-8', 'replace'), len(data) > cap


def sd_notify(text, environ=None):
    """Send one sd_notify(3) message to NOTIFY_SOCKET; False when there is none or it fails."""
    address = (environ if environ is not None else os.environ).get('NOTIFY_SOCKET', '')
    if not address or address[0] not in '/@':
        return False
    if address[0] == '@':
        address = '\0' + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify_sock:
            notify_sock.settimeout(1)
            notify_sock.connect(address)
            notify_sock.sendall(text.encode('utf-8', 'replace'))
    except (OSError, ValueError):
        return False
    return True


def read_preference(home):
    """False only when the stored 'start_splash' is not 'true' (case ignored), as the
    Settings class reads it; a missing database, table, row or 'sqlite3' module, or any
    error, is True. Read-only, with a short busy wait."""
    db_path = os.path.join(home or '/nonexistent', '.config', 'toshy',
                           'toshy_user_preferences.sqlite')
    if not os.path.isfile(db_path):
        return True
    try:
        import sqlite3
        from urllib.request import pathname2url
        cnxn = sqlite3.connect('file:' + pathname2url(db_path) + '?mode=ro', uri=True,
                               timeout=PREF_BUSY_SECS)
        try:
            row = cnxn.execute('SELECT value FROM config_preferences WHERE name = ?',
                               (PREF_KEY,)).fetchone()
        finally:
            cnxn.close()
    except Exception:       # a missing table or module, a damaged file: on
        return True
    return row is None or str(row[0]).strip().lower() == 'true'


def choose_texts(dmi_root=None):
    """The texts for this machine: TEXTS, with the handheld wording for 'starting' and 'ready'
    on a handheld whose built-in devices Toshy leaves alone (is_listed_handheld() of
    'toshy_common/builtin_input_devices.py', the table the configs ignore those devices by;
    'dmi_root' None is its default, the real DMI folder). Two short reads of DMI files. A
    missing module, any error or any answer but True gives the ordinary wording. Never
    raises."""
    texts = dict(TEXTS)
    try:
        from toshy_common import builtin_input_devices
        if dmi_root is None:
            handheld = builtin_input_devices.is_listed_handheld()
        else:
            handheld = builtin_input_devices.is_listed_handheld(dmi_root)
    except Exception:
        handheld = False
    if handheld is True:
        texts['starting'] = TEXT_STARTING_HANDHELD
        texts['ready'] = TEXT_READY_HANDHELD
    return texts


def parse_environment(text):
    """NAME=VALUE lines of 'systemctl show-environment' for DISPLAY_VARS; values that
    systemd printed quoted or escaped are left out."""
    found = {}
    for line in text.splitlines()[:4096]:
        name, sep, value = line.partition('=')
        if sep and name in DISPLAY_VARS and not value.startswith("$'") and '\n' not in value:
            found[name] = value
    return found


def is_theme_parser_noise(line):
    """Whether a line of the window program's stderr is one of GTK's theme parser warnings
    ('Theme parser error: ...' or 'Theme parser warning: ...', from a theme's style sheet,
    nothing of the window's own)."""
    return any(words in line for words in THEME_PARSER_WORDS)


class Window:
    """The splash window program, a child of this service: words go to its stdin, it says
    'shown' and 'closed' on its stdout, and its stderr is read here (read_errors)."""

    def __init__(self, proc):
        self.proc = proc
        self.pending = b''
        self.armed_at = time.monotonic()
        self.eof = False
        self.err_pending = b''
        self.err_cut = False            # the rest of a line passed on cut is left out
        self.err_eof = proc.stderr is None
        self.noise_dropped = 0

    def read_errors(self, write=None):
        """Pass on what the window wrote to stderr now (never blocks; at most
        STDERR_READ_CHUNKS reads): GTK's theme parser warnings and empty lines are dropped
        (the former counted), every other line goes to 'write' (this service's stderr) as
        it came. A line longer than STDERR_LINE_CAP is passed on cut. Sets err_eof at the end
        of its output."""
        write = write or _write_stderr
        for _ in range(STDERR_READ_CHUNKS):
            if self.err_eof:
                return
            try:
                chunk = os.read(self.proc.stderr.fileno(), 4096)
            except BlockingIOError:
                return
            except (OSError, ValueError):
                chunk = b''
            if not chunk:
                self.err_eof = True
                if self.err_pending and not self.err_cut:
                    self._pass_error_line(self.err_pending, write)
                self.err_pending = b''
                return
            self.err_pending += chunk
            while b'\n' in self.err_pending:
                line, self.err_pending = self.err_pending.split(b'\n', 1)
                if not self.err_cut:
                    self._pass_error_line(line, write)
                self.err_cut = False
            if len(self.err_pending) > STDERR_LINE_CAP:
                if not self.err_cut:
                    self._pass_error_line(self.err_pending[:STDERR_LINE_CAP], write)
                self.err_cut = True
                self.err_pending = b''

    def _pass_error_line(self, raw_line, write):
        line = raw_line[:STDERR_LINE_CAP].decode('utf-8', 'replace').rstrip()
        if not line.strip():
            return
        if is_theme_parser_noise(line):
            self.noise_dropped += 1
            return
        write(line)

    def say(self, word):
        try:
            self.proc.stdin.write(word.encode() + b'\n')
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass
        if word in ('starting',):
            self.armed_at = time.monotonic()

    def read_words(self):
        """Whole lines read now (never blocks); sets eof at the end of its output."""
        try:
            chunk = os.read(self.proc.stdout.fileno(), 4096)
        except BlockingIOError:
            return []
        except (OSError, ValueError):
            chunk = b''
        if not chunk:
            self.eof = True
            return []
        self.pending += chunk
        words = []
        while b'\n' in self.pending:
            line, self.pending = self.pending.split(b'\n', 1)
            words.append(line.decode('utf-8', 'replace').strip())
        if len(self.pending) > 4096:
            self.pending = b''
        return words

    def finish(self, wait_secs=3):
        """Close its stdin and wait (bounded) for it to end; stop it when it does not. What
        is left of its stderr is passed on (bounded), with one line counting the theme
        parser warnings dropped. Returns its exit status (negative for a signal)."""
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            status = self.proc.wait(timeout=wait_secs)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                status = self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                status = None
        self.read_errors()
        if self.noise_dropped:
            log_line(f"left out {self.noise_dropped} GTK 'Theme parser' warning lines of the "
                     f"splash window (its theme's style sheet, not the window's own).")
            self.noise_dropped = 0
        if self.proc.stderr is not None:
            try:
                self.proc.stderr.close()
            except (OSError, ValueError):
                pass
            self.err_eof = True
        return status


class Service:
    """The I/O shell around decide()."""

    def __init__(self, environ=None, scripts_dir=None, dmi_root=None):
        self.environ = dict(environ if environ is not None else os.environ)
        # The real path: 'assets' is beside this folder, not beside a link to it
        self.scripts_dir = scripts_dir or os.path.dirname(os.path.realpath(__file__))
        self.texts = choose_texts(dmi_root)
        self.state = State()
        self.judge = ReadyJudge('devices')
        self.window = None
        self.last_look_at = 0.0
        self.pending_judge = None
        self.poked = False
        self.stopping = False
        self.notify_id = ''
        self.notify_env = None
        self.cut_said = set()
        self.wake_read = self.wake_write = -1

    # -- events and actions --

    def feed(self, event):
        """decide() for one event, its actions performed in order; an action that brings an
        event of its own (a look, the preference, a window that could not start) is decided
        after the actions before it, never in the middle of them."""
        queue = [event]
        while queue:
            self.state, actions = decide(self.state, queue.pop(0))
            for action in actions:
                follow = self.perform(action)
                if follow is not None:
                    queue.append(follow)
        if self.pending_judge is not None:
            look, now = self.pending_judge
            self.pending_judge = None
            self.judge_look(look, now)

    def perform(self, action):
        kind = action[0]
        if kind == 'log':
            log_line(action[1])
        elif kind == 'status':
            sd_notify(f'STATUS={action[1]}', self.environ)
        elif kind == 'look':
            now = time.monotonic()
            look = self.look()
            self.last_look_at = now
            self.pending_judge = (look, now)
            return ('look', look, now, 'poke')
        elif kind == 'read_preference':
            return ('preference', read_preference(self.environ.get('HOME')), time.monotonic())
        elif kind == 'new_judge':
            self.judge = ReadyJudge(self.choose_rule())
        elif kind == 'open_window':
            return self.open_window(action[1])
        elif kind == 'say':
            if self.window is not None:
                self.window.say(action[1])
        elif kind == 'notify':
            self.notify(action[1])
        elif kind == 'withdraw':
            self.withdraw()
        return None

    def look(self):
        args = ['systemctl', '--user', 'show']
        for name in SHOW_PROPS:
            args += ['-p', name]
        status, output = run_tool(args + [CONFIG_UNIT])
        return parse_show(output) if status == 0 else None

    def poll_look(self):
        now = time.monotonic()
        look = self.look()
        self.last_look_at = now
        self.pending_judge = (look, now)
        self.feed(('look', look, now, 'poll'))

    def judge_look(self, look, now):
        if self.state.mode not in ('sequence', 'reported', 'checking'):
            return
        if look is None or look.state != 'active' or look.pid <= 0:
            self.judge.reset()
            return
        ready, lines = self.judge.judge(self.observe(look.pid))
        for line in lines:
            log_line(line)
        if ready:
            self.feed(('ready', look.pid, now))

    def choose_rule(self):
        if not shutil.which('journalctl', path=self.environ.get('PATH')):
            log_line("judging 'ready' by the devices rule: 'journalctl' not found.")
            return 'devices'
        status, output = run_tool(['systemctl', '--user', 'show', '-p', 'Environment',
                                   CONFIG_UNIT])
        line = output.splitlines()[0] if status == 0 and output else ''
        words = line.split('=', 1)[1].split() if line.startswith('Environment=') else []
        if 'PYTHONUNBUFFERED=1' in words:
            log_line(f"judging 'ready' by the journal rule: the keymapper's "
                     f"'{KEYMAPPER_READY_LINE}' line for the config service's main process.")
            return 'journal'
        log_line(f"judging 'ready' by the devices rule: '{CONFIG_UNIT}' does not set "
                 f"'PYTHONUNBUFFERED=1' (an older unit file), so the keymapper's lines come "
                 f"late.")
        return 'devices'

    def observe(self, pid):
        observation = {'pid': pid, 'keymapper': False, 'listed': False, 'inputs': 0}
        cmdline, _ = read_capped(os.path.join(PROC_DIR, str(pid), 'cmdline'), 4096)
        if cmdline is None or not is_keymapper(cmdline.split('\0')):
            return observation
        observation['keymapper'] = True
        listing, cut = read_capped(os.path.join(PROC_DIR, 'bus', 'input', 'devices'),
                                   DEVICES_READ_CAP)
        if cut and 'devices' not in self.cut_said:
            self.cut_said.add('devices')
            log_line(f"the input device list '{PROC_DIR}/bus/input/devices' is longer than "
                     f"{DEVICES_READ_CAP} bytes; only that much was read.")
        nodes, listed = parse_devices(listing or '')
        observation['listed'] = listed
        if not listed:
            return observation
        observation['inputs'] = self.count_inputs(pid, nodes)
        if self.judge.rule == 'journal':
            observation['journal_ready'] = self.journal_has(pid, KEYMAPPER_READY_LINE)
            if observation['journal_ready'] is False:
                observation['journal_any'] = self.journal_has(pid, None)
        return observation

    def count_inputs(self, pid, virtual_nodes):
        fd_dir = os.path.join(PROC_DIR, str(pid), 'fd')
        count = 0
        try:
            names = os.listdir(fd_dir)
        except OSError:
            return 0
        if len(names) > FD_SCAN_CAP and 'fds' not in self.cut_said:
            self.cut_said.add('fds')
            log_line(f"the main process '{pid}' has more than {FD_SCAN_CAP} open files; only "
                     f"that many were looked at.")
        for name in names[:FD_SCAN_CAP]:
            try:
                target = os.readlink(os.path.join(fd_dir, name))
            except OSError:
                continue
            node = target[len('/dev/input/'):] if target.startswith('/dev/input/') else ''
            if node.startswith('event') and node[5:].isdigit() and node not in virtual_nodes:
                count += 1
        return count

    def journal_has(self, pid, message):
        """True or False whether the config unit's journal holds an entry of process pid
        (with message: exactly that message), None when the read failed."""
        # '-q': an older journalctl (systemd 239, for one) prints '-- No entries --' on stdout
        # when nothing matches, which would read as an entry; '-q' is documented in the
        # journalctl man page of systemd 219 (CentOS 7).
        args = ['journalctl', '-q', '-b', '--no-pager', '-o', 'cat', '-n',
                '5' if message else '1', f'_SYSTEMD_USER_UNIT={CONFIG_UNIT}', f'_PID={pid}']
        if message:
            args.append(f'MESSAGE={message}')
        status, output = run_tool(args)
        if status != 0:
            return None
        lines = output.splitlines()
        if message:
            return message in lines
        return any(line.strip() for line in lines)

    # -- the window --

    def window_env(self):
        env = {name: value for name, value in self.environ.items()
               if name not in ('NOTIFY_SOCKET', 'WATCHDOG_PID', 'WATCHDOG_USEC')}
        status, output = run_tool(['systemctl', '--user', 'show-environment'])
        if status == 0:
            env.update(parse_environment(output))
        return env

    def open_window(self, word):
        """Start the window with its first word. Returns the event of a window that could not
        start (NO_WINDOW_STATUS), else None."""
        now = time.monotonic()
        env = self.window_env()
        session_type = env.get('XDG_SESSION_TYPE', '')
        python_cmd = env.get('TOSHY_PYTHON', '')
        if not (python_cmd.startswith('/') and os.access(python_cmd, os.X_OK)):
            python_cmd = sys.executable
        splash_path = os.path.join(self.scripts_dir, 'toshy-start-splash.py')
        reason, refusal = '', 'unusable'
        if session_type not in ('x11', 'wayland'):
            reason = f"not a graphical session (XDG_SESSION_TYPE='{session_type}')"
            refusal = 'no-session'
        elif 'gamescope' in env.get('XDG_CURRENT_DESKTOP', '').lower():
            reason = 'a gamescope session'
        elif not env.get('DISPLAY') and not env.get('WAYLAND_DISPLAY'):
            reason = 'no DISPLAY or WAYLAND_DISPLAY'
            refusal = 'no-display'
        elif not os.path.isfile(splash_path):
            reason = f"the splash program '{splash_path}' is missing"
        if reason:
            log_line(f'no splash window: {reason}.')
            return ('window', 'refused', refusal, now)
        icon_path = os.path.join(os.path.dirname(self.scripts_dir), 'assets',
                                 'toshy_app_icon_rainbow_512px.png')
        args = [python_cmd, '-I', splash_path, '--status-file=-',
                f'--limit={WINDOW_LIMIT_SECS}', f'--icon={icon_path}', f'--initial={word}',
                f'--text-starting={self.texts["starting"]}',
                f'--text-ready={self.texts["ready"]}', f'--text-failed={self.texts["failed"]}']
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, cwd='/')
        except (OSError, ValueError, subprocess.SubprocessError) as start_err:
            log_line(f"the splash window could not start ('{start_err}').")
            return ('window', 'refused', 'unusable', now)
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)
        self.window = Window(proc)
        return None

    def window_events(self):
        """Feed what the window said, then its end (or stop it past its limit)."""
        window = self.window
        if window is None:
            return
        window.read_errors()
        words = window.read_words()
        ended = window.eof or window.proc.poll() is not None
        for _ in range(64):         # the rest of what an ended window wrote
            if window.eof or not ended:
                break
            more = window.read_words()
            if not more and not window.eof:
                break
            words += more
        for word in words:
            if word in ('shown', 'closed') and self.window is window:
                self.feed(('window', word, None, time.monotonic()))
        overdue = time.monotonic() - window.armed_at > WINDOW_LIMIT_SECS + WINDOW_SPARE_SECS
        if overdue and not ended:
            log_line(f'the splash window outlived its own limit of {WINDOW_LIMIT_SECS} s; '
                     f'stopping it.')
        if (ended or overdue) and self.window is window:
            status = window.finish(0 if overdue else 3)
            self.window = None
            self.feed(('window', 'exited', status, time.monotonic()))

    # -- notifications --

    def notify(self, word):
        """One notification, each call bounded (CALL_SECS; as the service stops, the
        environment of the last notification, STOP_NOTIFY_SECS and SIGTERM ignored)."""
        limit = CALL_SECS
        if self.stopping and self.notify_env is not None:
            env, limit = self.notify_env, STOP_NOTIFY_SECS
        else:
            env = self.window_env()
            self.notify_env = env
        if not env.get('DBUS_SESSION_BUS_ADDRESS'):
            log_line(f"no notification either ('{word}'): no session bus.")
            return
        if not shutil.which('notify-send', path=env.get('PATH')):
            log_line(f"no notification either ('{word}'): 'notify-send' not found.")
            return
        expire = {'starting': 60000, 'ready': 6000, 'failed': 15000, 'stopped': 4000}[word]
        args = ['notify-send', '--app-name=Toshy', f'--icon={NOTICE_ICON}', '--urgency=normal',
                f'--expire-time={expire}']
        if word == 'starting':
            self.notify_id = ''
            _, help_text = run_tool(['notify-send', '--help'], env=env)
            if '--print-id' in help_text:
                args.append('--print-id')
        elif self.notify_id:
            args.append(f'--replace-id={self.notify_id}')
        call = args + ['--', NOTICE_TITLE, self.texts[word]]
        if self.stopping:
            # systemd stops the unit by sending SIGTERM to every process in its cgroup, which
            # can reach this call too: it starts with SIGTERM ignored (inherited across exec)
            # and keeps its time limit, which ends it with SIGKILL.
            call = ['/bin/sh', '-c', 'trap "" TERM; exec "$@"', 'sh'] + call
        status, output = run_tool(call, limit=limit, env=env)
        if status != 0:
            log_line(f"the notification '{word}' could not be sent (status {status}).")
            return
        log_line(f"showing '{word}' in a notification.")
        if word == 'starting':
            first = output.strip().splitlines()[0] if output.strip() else ''
            if small_number(first) is not None:
                self.notify_id = first

    def withdraw(self):
        """Close the 'starting' notification (CloseNotification with its id, 'busctl' or
        'gdbus', STOP_NOTIFY_SECS at most); without an id it stays until it expires."""
        note_id, self.notify_id = self.notify_id, ''
        env = self.notify_env if self.notify_env is not None else self.environ
        if small_number(note_id) is None:
            log_line("the 'starting' notification cannot be withdrawn (its id is not known); "
                     "it ends at its own time.")
            return
        dest = ('org.freedesktop.Notifications', '/org/freedesktop/Notifications')
        if shutil.which('busctl', path=env.get('PATH')):
            args = ['busctl', '--user', 'call', dest[0], dest[1], dest[0], 'CloseNotification',
                    'u', note_id]
        elif shutil.which('gdbus', path=env.get('PATH')):
            args = ['gdbus', 'call', '--session', '--dest', dest[0], '--object-path', dest[1],
                    '--method', f'{dest[0]}.CloseNotification', note_id]
        else:
            log_line("the 'starting' notification cannot be withdrawn (no 'busctl' or "
                     "'gdbus'); it ends at its own time.")
            return
        status, _ = run_tool(args, limit=STOP_NOTIFY_SECS, env=env)
        if status != 0:
            log_line(f"the 'starting' notification could not be withdrawn (status {status}).")

    # -- the loop --

    def on_poke(self, signum, frame):
        self.poked = True

    def on_stop(self, signum, frame):
        self.stopping = True

    def install_signals(self):
        self.wake_read, self.wake_write = os.pipe()
        for wake_fd in (self.wake_read, self.wake_write):
            os.set_blocking(wake_fd, False)
            fcntl.fcntl(wake_fd, fcntl.F_SETFD, fcntl.FD_CLOEXEC)
        try:
            signal.set_wakeup_fd(self.wake_write, warn_on_full_buffer=False)
        except TypeError:       # Python 3.6
            signal.set_wakeup_fd(self.wake_write)
        signal.signal(signal.SIGUSR1, self.on_poke)
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(signum, self.on_stop)

    def wait_secs(self, now):
        """Seconds the loop may sleep: to the next look while one is due, to the window's
        limit while there is one, else None (until a poke or the window says something)."""
        waits = []
        interval = look_interval(self.state)
        if interval is not None:
            waits.append(max(0.0, self.last_look_at + interval - now))
        if self.window is not None:
            waits.append(max(0.0, self.window.armed_at + WINDOW_LIMIT_SECS
                             + WINDOW_SPARE_SECS - now) + 0.05)
        return min(waits) if waits else None

    def step(self, ready_list):
        """One pass of the loop after select() returned."""
        if self.wake_read in ready_list:
            try:
                while os.read(self.wake_read, 512):
                    pass
            except OSError:         # BlockingIOError: drained
                pass
        if self.stopping:
            return
        self.window_events()
        interval = look_interval(self.state)
        if self.poked:
            self.poked = False
            self.feed(('poke', time.monotonic()))
        elif interval is not None and time.monotonic() >= self.last_look_at + interval:
            self.poll_look()
        self.feed(('tick', time.monotonic()))

    def run(self):
        self.install_signals()
        log_line(f"service ({__version__}) started; it shows a splash at each start of "
                 f"'{CONFIG_UNIT}' (its start script pokes it).")
        sd_notify('READY=1\nSTATUS=idle', self.environ)
        now = time.monotonic()
        startup_look = self.look()
        self.last_look_at = now
        self.pending_judge = (startup_look, now)
        self.feed(('startup', startup_look, now))
        while not self.stopping:
            readable = [self.wake_read]
            if self.window is not None:
                readable.append(self.window.proc.stdout)
                if not self.window.err_eof:
                    readable.append(self.window.proc.stderr)
            try:
                ready_list = select.select(readable, [], [],
                                           self.wait_secs(time.monotonic()))[0]
            except InterruptedError:
                ready_list = []
            except (OSError, ValueError):
                # The window's pipe went bad: take it as its end.
                if self.window is None:
                    raise
                self.window.eof = True
                ready_list = []
            self.step(ready_list)
        log_line('stopping.')
        self.feed(('stop', time.monotonic()))
        if self.window is not None:
            self.window.finish(1)
            self.window = None
        sd_notify('STOPPING=1\nSTATUS=idle', self.environ)
        return 0


def main():
    return Service().run()


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()
    sys.exit(main())

# End of file #
