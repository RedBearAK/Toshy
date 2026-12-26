#!/usr/bin/env python3
__version__ = '20261225'

# The fallback of the Toshy KWin D-Bus service when loading the KWin script by path brought no
# window report: the KWin script setup ('toshy_kwin_script_setup.py', which installs, enables and
# reloads the installed script), started at most once in the service's life, as its child.

import os
import sys
import signal
import subprocess

from subprocess import DEVNULL


class SetupChild:
    """
    The setup's lines go to the service's stdout and stderr. Under systemd it ends with the
    unit (same control group); without systemd stop() ends it with the service.
    'child_watch(pid, callback)' reaps it (GLib.child_watch_add in the service).
    """

    def __init__(self, setup_path: 'str', log, child_watch, environ=None):
        self.setup_path     = setup_path
        self.log            = log
        self.child_watch    = child_watch
        self.environ        = os.environ if environ is None else environ
        self.started        = False
        self.running        = False
        self.proc           = None      # kept: Python may reap an unreferenced Popen's child

    def python(self) -> 'str':
        """The launcher's 'TOSHY_PYTHON' when that is an absolute path to a program, else the
        interpreter that runs this service"""
        toshy_python = self.environ.get('TOSHY_PYTHON') or ''
        if os.path.isabs(toshy_python) and os.access(toshy_python, os.X_OK):
            return toshy_python
        return sys.executable

    def start(self) -> None:
        """Start the setup, unless it was started before"""
        if self.started:
            self.log('WW', "The KWin script setup was already started by this instance of the "
                            "service; not starting it again")
            return
        self.started = True
        try:
            self.proc = subprocess.Popen([self.python(), '-u', self.setup_path],
                                            stdin=DEVNULL, close_fds=True)
        except (OSError, ValueError) as start_err:
            self.log('EE', f"Could not start the KWin script setup '{self.setup_path}': "
                            f"{start_err}")
            return
        self.running = True
        self.log('--', f"Started the KWin script setup '{self.setup_path}' "
                        f"(pid {self.proc.pid})")
        self.child_watch(self.proc.pid, self.ended)

    def ended(self, pid, wait_status) -> None:
        """The child watch's callback; the child is reaped by then"""
        self.running = False

    def stop(self) -> None:
        """End the setup if it still runs. Until it is reaped ('running'), its pid cannot
        belong to another process."""
        if self.running and self.proc is not None:
            try:
                os.kill(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass

# End of file #
