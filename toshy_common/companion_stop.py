#!/usr/bin/env python3
__version__ = '20261224'

# The stop of the window context D-Bus services ("companions": COSMIC, KWin, Polo, wlroots).
# A Python signal handler runs in whatever Python code the main thread runs next. Raising
# SystemExit there while the GLib loop ran was lost when that code was a callback whose caller
# swallows exceptions (dbus-python's message filter, which sees every incoming message;
# pywayland's event callbacks, through cffi): the service logged that it was exiting and ran on
# until systemd's stop timeout aborted it. From main() on, a signal now queues a quit on the
# loop the service runs, and the service cleans up and exits after that loop has returned.

import os
import sys
import signal

STOP_SIGNALS                = (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM)


class CompanionStop:
    """The loop a companion runs, and the way it is stopped. 'glib' is the GLib module (given
    in, so tests can pass a stand-in); 'log_fn' takes one message."""

    def __init__(self, glib, log_fn):
        self.glib           = glib
        self.log_fn         = log_fn
        self.main_loop      = None      # made by run()
        self.exit_status    = None      # the status of the first stop asked for
        self.quit_queued    = False
        self.deferred       = False     # set by defer_to_loop()

    def install(self):
        for signum in STOP_SIGNALS:
            signal.signal(signum, self.on_signal)

    def defer_to_loop(self):
        """Called first in main(): from here on (the start-up there, whose Wayland and D-Bus
        callbacks may swallow an exception, then the loop) a signal queues the quit."""
        self.deferred = True

    def stop_requested(self):
        """The exit status of a stop asked for so far, or None. Start-up asks this after each
        step that can take time, and ends with this status through its normal exit path."""
        return self.exit_status

    def loop_is_running(self):
        return self.main_loop is not None and bool(self.main_loop.is_running())

    def on_signal(self, signum, frame):
        try:
            signal_name = signal.Signals(signum).name
        except ValueError:
            signal_name = str(signum)
        if self.exit_status is not None:
            # A second signal (the first one's stop is stuck, or cleanup is slow): end now
            self._log(f"Signal '{signal_name}' received while stopping. Exiting now.")
            os._exit(self.exit_status)
        self._log(f"\nSignal '{signal_name}' received. Exiting.\n")
        self.request(0)
        if not self.deferred:
            sys.exit(0)     # before main(): plain code (imports, the start gate), exit at once

    def _log(self, message):
        """Log from the handler, which may have interrupted a write to the same stream."""
        try:
            self.log_fn(message)
            sys.stdout.flush()
        except Exception:
            pass

    def request(self, exit_status):
        """Ask for a stop with 'exit_status' (the first one asked for is kept). Safe from a
        signal handler and from any callback: the quit is queued on the loop, and it happens
        when the loop runs, also when the loop has not started yet."""
        if self.exit_status is None:
            self.exit_status = exit_status
        if not self.quit_queued:
            self.quit_queued = True
            self.glib.idle_add(self._quit, priority=self.glib.PRIORITY_HIGH)

    def _quit(self):
        if self.main_loop is not None:
            self.main_loop.quit()
        return False

    def run(self):
        """Run the loop until a stop is asked for, and return the exit status to end with."""
        if self.exit_status is None:
            self.main_loop = self.glib.MainLoop()
            self.main_loop.run()
        return 0 if self.exit_status is None else self.exit_status

# End of file #
