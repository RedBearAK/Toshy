#!/usr/bin/env python3
"""
Have KWin load the shipped Toshy KWin script by its file path, for the Toshy KWin D-Bus
service. The service starts this once it owns its bus name, because the script reports the
active window to that name when it loads.

The calls go to KWin's '/Scripting' object over the service's own bus connection. They are
asynchronous with a time limit each, so the service's loop keeps serving and a stop signal is
honoured between any two of them. Each call waits for the reply to the one before (sent
without waiting, KWin can refuse the load, because it drops an unloaded script only on its
next event loop pass):

  1. unloadScript() for both names below, so no earlier copy runs beside the new one;
  2. loadScript(path, name), start(), isScriptLoaded(name).

The name is the installed script's, so an enabled installed copy does not run beside ours
while ours has that name. But start() unloads a script whose installed package is disabled in
KWin's settings, ours too under that name; then the script is loaded again under a second
name, which no package has. An installed script enabled after that does run beside ours, until
the next load; both report the same window.

Only a report counts as success (report_arrived(), called for each NotifyActiveWindow):
loadScript() accepts a missing file, and isScriptLoaded() says true for it until start(). KWin
(5.27 and 6.x) has another thread read the file at start(), so the report normally follows the
reply; it is taken in either order.

A failed or refused call is retried from step 1 (Plasma 5.27 answers 'UnknownObject' for a
moment after its bus name appears), except once the script is known to be loaded or has
reported: then only the question whether it is still loaded is asked again. When
REFUSED_LIMIT_S passes without a loaded script, or REPORT_LIMIT_S after that without a report,
or when the file is missing, 'on_give_up(reason)' is called. A script that is loaded stays so,
and a later report is used. When none is known to be loaded, KWin is asked for one more start(),
which loads an enabled installed script (our tries had unloaded it).

While 'org.kde.KWin' has no owner the loader waits for it, without a limit. A new owner (KWin
was restarted) gets the script loaded again. The calls are addressed to the owner's unique
name, so they never reach another KWin than the one they were meant for, and a reply is used
only while the call it belongs to is the current one.
"""
__version__ = '20261225'

import os

from toshy_kwin_wait_lines import WaitLines

KWIN_BUS_NAME           = 'org.kde.KWin'
KWIN_SCRIPTING_PATH     = '/Scripting'
KWIN_SCRIPTING_IFACE    = 'org.kde.kwin.Scripting'

INSTALLED_NAME          = 'toshy-dbus-notifyactivewindow'
SECOND_NAME             = 'toshy-dbus-notifyactivewindow-by-path'
SCRIPT_REL_PATH         = os.path.join('kwin-script', 'kde5_kde6_merged', INSTALLED_NAME,
                                        'contents', 'code', 'main.js')

CALL_LIMIT_S            = 5.0       # the reply to one call
RETRY_PAUSES_S          = (0.05, 0.1, 0.2, 0.5, 1.0)    # between tries, the last repeats
REFUSED_LIMIT_S         = 20.0      # from the first call until the script is loaded
# From then until its first report. The active window can be null for about 2 s after a login,
# and the script itself looks for one for 10 s, so this is longer than both.
REPORT_LIMIT_S          = 15.0
LAST_START_LIMIT_S      = 600.0     # the reply to the start() at a give-up; nothing waits for it
TICK_S                  = 1.0       # how often limits and due lines are looked at
LIMITED_WAIT_EVERY_S    = 5.0       # a line this often during a wait that has a limit

PHASE_NO_KWIN           = 'no-kwin'     # 'org.kde.KWin' has no owner that we know of
PHASE_LOADING           = 'loading'     # the calls, and the pauses between tries
PHASE_WAITING           = 'waiting'     # loaded; no report yet
PHASE_DONE              = 'done'        # reported, or given up


def shipped_script_path(toshy_dir: 'str') -> 'str':
    """The script's file in 'toshy_dir', the folder that holds 'kwin-dbus-service'"""
    return os.path.join(os.path.abspath(toshy_dir), SCRIPT_REL_PATH)


class KWinScriptLoader:
    """
    'bus' is a dbus-python bus with a main loop, 'glib' the GLib module, 'log(level, text)'
    takes the lines, 'on_give_up(reason)' starts the fallback, 'clock' is a monotonic clock.
    'on_kwin_changed()', when given, is called when KWin's bus name loses its owner or gets
    another one: what the script in the earlier KWin reported is not true any more.
    """

    def __init__(self, bus, glib, script_path: 'str', log, on_give_up, clock,
                    on_kwin_changed=None):
        self.bus                = bus
        self.glib               = glib
        self.script_path        = script_path
        self.log                = log
        self.on_give_up         = on_give_up
        self.clock              = clock
        self.on_kwin_changed    = on_kwin_changed

        self.phase              = PHASE_DONE
        self.kwin_owner         = None      # unique name, '' for no owner, None before we know
        self.owner_watch        = None
        self.held               = False     # the fallback runs: load nothing meanwhile
        self.load_when_released = False

        # The state of the load for the current owner
        self.script_name        = INSTALLED_NAME
        self.tries              = 0
        self.last_problem       = ''
        self.limit_at           = 0.0
        self.report_expected    = False     # start() was sent: a report is our script's
        self.report_seen        = False
        self.was_loaded         = False
        self.lines              = None

        self.current_call       = None      # a token: replies to any other call are ignored
        self.pending_call       = None
        self.pause_timer        = None
        self.tick_timer         = None

    # ---------------------------------------------------------------- from the service

    def begin(self) -> None:
        """Watch for KWin and load the script into it, now or when it appears"""
        if self.owner_watch is None:
            # A wait from here on: dbus-python passes on who the owner is and that there is
            # none, but logs any other error to that question at debug level only
            self.phase = PHASE_NO_KWIN
            self.lines = WaitLines(self.clock)
            self.start_ticking()
            self.owner_watch = self.bus.watch_name_owner(KWIN_BUS_NAME,
                                                            self.guarded(self.on_owner))

    def stop(self) -> None:
        self.abandon()
        self.phase = PHASE_DONE
        if self.owner_watch is not None:
            self.owner_watch.cancel()
            self.owner_watch = None

    def report_arrived(self) -> None:
        """The service got a NotifyActiveWindow call"""
        self.guarded(self.on_report)()

    def hold(self) -> None:
        """The fallback works on KWin's scripts: load nothing until release()"""
        self.held = True

    def release(self) -> None:
        """The fallback has ended; load the script if KWin was restarted meanwhile"""
        self.held = False
        if self.load_when_released:
            self.load_when_released = False
            if self.kwin_owner:
                self.guarded(self.begin_load)()

    # ---------------------------------------------------------------- KWin's bus name

    def on_owner(self, owner) -> None:
        owner = str(owner or '')
        if owner == self.kwin_owner:
            return
        first_answer            = self.kwin_owner is None
        self.kwin_owner         = owner
        self.report_expected    = False     # what comes now is not a report of our load
        self.abandon()
        # Not at the first answer: a script that was there before this service may have reported
        if not first_answer and self.on_kwin_changed is not None:
            self.on_kwin_changed()
        if not owner:
            self.load_when_released = False
            self.phase = PHASE_NO_KWIN
            self.lines = WaitLines(self.clock)
            self.start_ticking()
            if not first_answer:
                self.log('--', f"KWin's bus name '{KWIN_BUS_NAME}' has no owner any more; "
                                "the KWin script is loaded again when it returns")
            return
        if self.held:
            self.load_when_released = True
            self.phase = PHASE_DONE
            self.log('--', f"KWin's bus name '{KWIN_BUS_NAME}' has a new owner; the KWin "
                            "script is loaded once the KWin script setup has ended")
            return
        self.begin_load()

    # ---------------------------------------------------------------- the load

    def begin_load(self) -> None:
        self.abandon()
        self.script_name        = INSTALLED_NAME
        self.tries              = 0
        self.last_problem       = ''
        self.was_loaded         = False
        problem = self.file_problem()
        if problem:
            self.give_up(problem)
            return
        self.limit_at           = self.clock() + REFUSED_LIMIT_S
        self.lines              = WaitLines(self.clock, points=(),
                                            every_s=LIMITED_WAIT_EVERY_S)
        self.start_ticking()
        self.try_load()

    def file_problem(self) -> 'str':
        """Why the shipped file cannot be loaded, or ''. KWin itself does not say."""
        try:
            with open(self.script_path, 'rb') as script_file:
                if not script_file.read(1):
                    return f"the KWin script file '{self.script_path}' is empty"
        except OSError as file_err:
            return (f"the KWin script file '{self.script_path}' cannot be read: "
                    f"{file_err.strerror}")
        return ''

    def try_load(self) -> None:
        self.phase              = PHASE_LOADING
        self.report_expected    = False
        self.report_seen        = False
        self.tries             += 1
        self.call('unloadScript', (INSTALLED_NAME,), self.on_installed_name_unloaded)

    def on_installed_name_unloaded(self, *reply) -> None:
        # False only means that nothing of that name was loaded
        self.call('unloadScript', (SECOND_NAME,), self.on_second_name_unloaded)

    def on_second_name_unloaded(self, *reply) -> None:
        self.call('loadScript', (self.script_path, self.script_name), self.on_loaded)

    def on_loaded(self, *reply) -> None:
        script_id = reply[0] if reply else None
        if not isinstance(script_id, int) or script_id < 0:
            answer = 'nothing' if script_id is None else f"'{script_id}'"
            self.retry(f"KWin refused 'loadScript' for '{self.script_name}' (answered "
                        f"{answer})")
            return
        # From here on, not from the reply to start(): a report can come before that
        self.report_expected = True
        self.call('start', (), self.on_started)

    def on_started(self, *reply) -> None:
        self.call('isScriptLoaded', (self.script_name,), self.on_looked)

    def on_looked(self, *reply) -> None:
        if not (reply and reply[0]):
            self.script_gone()
        elif self.phase == PHASE_LOADING:
            self.wait_for_report()

    def script_gone(self) -> None:
        """KWin dropped the script: at start(), or since (then also for another caller)"""
        self.report_expected = self.report_seen = False     # its report counts no more
        if self.script_name == INSTALLED_NAME:
            self.log('--', f"KWin unloaded '{INSTALLED_NAME}' at 'start' (it does when the "
                            "installed script is disabled in its settings); loading as "
                            f"'{SECOND_NAME}'")
            self.script_name = SECOND_NAME
            self.try_load()
            return
        self.retry(f"KWin does not keep '{self.script_name}' loaded")

    def wait_for_report(self) -> None:
        self.phase = PHASE_WAITING
        if not self.was_loaded:
            # Once for this owner, so a script that goes away again cannot extend the wait
            self.was_loaded = True
            self.limit_at   = self.clock() + REPORT_LIMIT_S
            self.lines      = WaitLines(self.clock, points=(), every_s=LIMITED_WAIT_EVERY_S)
        if self.report_seen:
            self.succeed()
            return
        self.log('--', f"KWin loaded the script '{self.script_path}' as "
                        f"'{self.script_name}'; waiting for its first report of an active "
                        f"window, up to {REPORT_LIMIT_S:g} s")

    def on_report(self) -> None:
        if not self.report_expected or self.report_seen:
            return
        self.report_seen = True
        if self.phase == PHASE_WAITING:
            self.succeed()
        elif self.phase == PHASE_DONE:
            self.log('--', "A report of an active window has come after all")

    def succeed(self) -> None:
        name, tries = self.script_name, self.tries
        self.abandon()
        self.phase = PHASE_DONE
        self.log('--', f"The KWin script, loaded by path as '{name}', reported the active "
                        f"window{'' if tries == 1 else f' (try {tries})'}")

    def call_failed(self, problem: 'str') -> None:
        # The script is loaded, as far as we know (it was, or it has reported): do not unload it
        # over a lost answer. The next tick asks again; only 'not loaded' leads to a new load.
        if self.phase == PHASE_WAITING or self.report_seen:
            if problem != self.last_problem:
                self.last_problem = problem
                self.log('--', f"{problem}; asking again")
            return
        self.retry(problem)

    def retry(self, problem: 'str') -> None:
        """Try again from the first call after a pause (the ticks watch the limit)"""
        if problem != self.last_problem:
            self.last_problem = problem
            self.log('--', f"{problem}; trying again")
        self.phase = PHASE_LOADING
        pause_s = RETRY_PAUSES_S[min(self.tries, len(RETRY_PAUSES_S)) - 1]
        self.end_call()
        self.pause_timer = self.glib.timeout_add(int(pause_s * 1000),
                                                    self.guarded(self.on_pause_over))

    def on_pause_over(self) -> 'bool':
        self.pause_timer = None
        self.try_load()
        return False

    def give_up(self, reason: 'str') -> None:
        """End the load for this KWin. 'report_expected' stays: a script that is loaded stays
        loaded, and its first report still gets its line. When none is known to be loaded, KWin
        is asked to start the installed one."""
        none_loaded = self.phase == PHASE_LOADING and self.tries > 0 and not self.report_seen
        self.abandon()
        self.phase = PHASE_DONE
        self.log('WW', f"Loading the KWin script by path did not work: {reason}")
        if none_loaded:
            self.start_installed_script()
        self.on_give_up(reason)

    def start_installed_script(self) -> None:
        """Each try unloaded the installed name, so KWin may be left without any Toshy script:
        have it load an enabled installed one itself, which start() does. A KWin that did not
        answer works off our calls in one go when it does again, and drops a script only after
        that, so this start() can find the name still taken: its reply, however late, is
        followed by one more. Nothing waits for either. The fallback meets a loaded script
        then, or one that loads while it works, which its reload allows for."""
        owner = self.kwin_owner
        self.report_expected = True         # a report from here on is of what this starts

        def start_again(*reply):
            if self.phase == PHASE_DONE and self.kwin_owner == owner:
                self.send_start(owner, lambda *reply: None)
        self.log('--', f"Asking KWin to start the installed script '{INSTALLED_NAME}', if it is "
                        "enabled")
        self.send_start(owner, start_again)

    def send_start(self, owner: 'str', on_reply) -> None:
        """start() outside the load: no try depends on it, and an error changes nothing"""
        try:
            self.bus.call_async(owner, KWIN_SCRIPTING_PATH, KWIN_SCRIPTING_IFACE, 'start', '', (),
                                on_reply, lambda call_err: None, timeout=LAST_START_LIMIT_S)
        except Exception as send_err:
            self.log('--', f"Could not ask KWin for 'start': {self.error_text(send_err)}")

    # ---------------------------------------------------------------- limits and lines

    def start_ticking(self) -> None:
        if self.tick_timer is None:
            self.tick_timer = self.glib.timeout_add(int(TICK_S * 1000),
                                                    self.guarded(self.on_tick))

    def on_tick(self) -> 'bool':
        if self.phase == PHASE_DONE:
            self.tick_timer = None
            return False
        waited = self.lines.elapsed()
        if self.phase == PHASE_NO_KWIN:
            if self.lines.due():
                problem = ("has no owner" if self.kwin_owner is not None else
                            "has no known owner (the bus has not answered who owns it)")
                self.log('WW', f"Waiting for KWin: its bus name '{KWIN_BUS_NAME}' {problem}. "
                                "The KWin script is loaded as soon as it has one "
                                f"({waited:.0f} s so far)")
            return True
        if self.clock() >= self.limit_at:
            self.give_up_at_limit()
            return self.tick_timer is not None
        if self.lines.due():
            left = f"({waited:.0f} s so far, {self.limit_at - self.clock():.0f} s left)"
            if self.phase == PHASE_WAITING:
                self.log('--', "Still waiting for the KWin script's first report of an "
                                f"active window {left}")
            else:
                self.log('--', "Still waiting for KWin to load the script: "
                                f"{self.last_problem or 'no reply yet'} {left}")
        if self.current_call is None and self.pause_timer is None:
            # Loaded, as far as we know. A start() by someone else may have unloaded it (a
            # disabled installed script), or the last call got no answer
            self.call('isScriptLoaded', (self.script_name,), self.on_looked)
        return True

    def give_up_at_limit(self) -> None:
        if self.report_seen:
            self.succeed()
            return
        if self.phase == PHASE_WAITING:
            self.give_up(f"the script is loaded, but no report of an active window came "
                            f"within {REPORT_LIMIT_S:g} s")
        else:
            self.give_up(f"KWin did not load the script in {self.tries} tries; last: "
                            f"{self.last_problem or 'no reply'}")

    # ---------------------------------------------------------------- calls and timers

    def call(self, method: 'str', args: 'tuple', on_reply) -> None:
        """Send one call to KWin's scripting object. 'on_reply' gets the reply's values; an
        error or no reply within the limit goes to call_failed()."""
        self.end_call()
        token = self.current_call = object()

        def replied(*reply):
            if token is self.current_call:
                self.current_call = self.pending_call = None
                on_reply(*reply)

        def failed(call_err):
            if token is self.current_call:
                self.current_call = self.pending_call = None
                self.call_failed(f"KWin's answer to '{method}' was an error: "
                                    f"{self.error_text(call_err)}")

        try:
            pending_call = self.bus.call_async(self.kwin_owner, KWIN_SCRIPTING_PATH,
                                                KWIN_SCRIPTING_IFACE, method, 's' * len(args),
                                                args, self.guarded(replied),
                                                self.guarded(failed), timeout=CALL_LIMIT_S)
        except Exception as send_err:
            # A path that is not valid UTF-8, a closed connection
            failed(send_err)
            return
        if token is self.current_call:
            self.pending_call = pending_call

    @staticmethod
    def error_text(call_err) -> 'str':
        get_name = getattr(call_err, 'get_dbus_name', None)
        name = get_name() if callable(get_name) else None
        return f"'{name or type(call_err).__name__}'"

    def end_call(self) -> None:
        """Forget the current call; its reply, should it still come, is ignored"""
        pending_call, self.pending_call, self.current_call = self.pending_call, None, None
        if pending_call is not None:
            pending_call.cancel()

    def abandon(self) -> None:
        """End the call, the pause and the ticks"""
        self.end_call()
        for timer in (self.pause_timer, self.tick_timer):
            if timer is not None:
                self.glib.source_remove(timer)
        self.pause_timer = self.tick_timer = None

    def guarded(self, callback):
        """'callback' for the main loop or dbus-python, which would only print an exception
        and leave this loader waiting: an unexpected error leads to the fallback instead"""
        def run(*args):
            try:
                return callback(*args)
            except Exception as unexpected_err:
                self.give_up(f"unexpected error: {type(unexpected_err).__name__}: "
                                f"{unexpected_err}")
                return False
        return run

# End of file #
