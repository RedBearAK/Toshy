#!/usr/bin/env python3
__version__ = '20261224'

# The fallback of the Toshy KWin D-Bus service when loading the KWin script by path did not
# lead to a window report: the KWin script setup ('toshy_kwin_script_setup.py', which
# installs, enables and reloads the installed script and can show the kickstart dialog),
# started at most once in the service's life, as its child.

import os
import sys
import signal
import subprocess

from subprocess import DEVNULL


class SetupChild:
    """
    The setup inherits the service's stdout and stderr (the journal under systemd), gets no
    stdin, and runs in the service's session: under systemd it is in the unit's control group
    and ends with the unit; without systemd stop() ends it with the service.
    'child_watch(pid, callback)' reaps it when it ends (GLib.child_watch_add in the service).
    'on_ended', when given, is called once after that.
    """

    def __init__(self, setup_path: 'str', log, child_watch, on_ended=None, environ=None):
        self.setup_path     = setup_path
        self.log            = log
        self.child_watch    = child_watch
        self.on_ended       = on_ended
        self.environ        = os.environ if environ is None else environ
        self.started        = False
        self.running        = False
        self.proc           = None      # kept: Python may reap an unreferenced Popen's child

    def python(self) -> 'str':
        """The interpreter the launcher resolved and exported ('TOSHY_PYTHON') when it is an
        absolute path to a program, else the one that runs this service"""
        toshy_python = self.environ.get('TOSHY_PYTHON') or ''
        if os.path.isabs(toshy_python) and os.access(toshy_python, os.X_OK):
            return toshy_python
        return sys.executable

    def start(self) -> 'bool':
        """Start the setup. True when it started; False when it was started before or could
        not start (a line says which)."""
        if self.started:
            self.log('WW', "The KWin script setup already ran for this instance of the "
                            "service; not starting it again")
            return False
        self.started = True
        try:
            self.proc = subprocess.Popen([self.python(), '-u', self.setup_path],
                                            stdin=DEVNULL, close_fds=True)
        except (OSError, ValueError) as start_err:
            self.log('EE', f"Could not start the KWin script setup '{self.setup_path}': "
                            f"{start_err}")
            return False
        self.running = True
        self.log('--', f"Started the KWin script setup '{self.setup_path}' "
                        f"(pid {self.proc.pid})")
        self.child_watch(self.proc.pid, self.ended)
        return True

    def ended(self, pid, wait_status) -> None:
        """The child watch's callback (the child is reaped by then; its own lines say how it
        went)"""
        if not self.running:
            return
        self.running = False
        if self.on_ended is not None:
            self.on_ended()

    def stop(self) -> None:
        """End the setup if it still runs. While 'running' is True it is not reaped, so its
        pid cannot belong to another process."""
        if self.running and self.proc is not None:
            try:
                os.kill(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass

# End of file #
