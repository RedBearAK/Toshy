#!/usr/bin/env python3
"""
Reload the installed Toshy KWin script, so the script reports the active window at load and
the service holds a real window without the user switching windows. Used by
'toshy_kwin_script_setup.py', which the service starts once when loading the shipped script by
path ('toshy_kwin_script_loader.py') did not lead to a window report.

The steps, each D-Bus call made with a command line tool and a time limit:
  1. wait (bounded) for the service to answer GetActiveWindow; when it already holds a
     real window, stop there (no reload);
  2. take a lock in the user's runtime folder, so two reloads never overlap;
  3. unloadScript(name), wait until isScriptLoaded(name) is false, loadScript(file, name),
     then start() on /Scripting. Never run() on the object KWin registers for the id that
     loadScript returns ('/Scripting/Script<id>' in KWin 6, '/<id>' in KWin 5): that id is
     the length of KWin's script list, so after another script was unloaded the path can
     belong to a different script, and run() there does nothing for ours.
     start() loads the enabled scripts that are not loaded, unloads the loaded ones that
     are disabled in KWin's settings, and runs the loaded ones that are not running, the
     same as a KWin reconfigure. Once unloadScript has been sent, the script may be gone
     whatever the reply, so the reload ends with this one start() however the steps end;
  4. wait (bounded) for the service to hold a real window, also after a failed step.
refresh_active_window() returns False, and the caller runs the kickstart dialog, when the
service still holds a placeholder after that wait, or when the reload could not run (no
D-Bus tool, no answer from the service, the lock kept by another reload and no window).

Every failure is one log line naming the call and its reply. refresh_active_window() does
not raise: an unexpected error is logged and leads to the kickstart.
"""
__version__ = '20261224'

import os
import time
import fcntl
import subprocess

import toshy_kwin_script_reload_rgx as rgx

TOSHY_SVC_NAME          = 'org.toshy.Plasma'
TOSHY_SVC_PATH          = '/org/toshy/Plasma'
TOSHY_SVC_IFACE         = 'org.toshy.Plasma'
KWIN_SVC_NAME           = 'org.kde.KWin'
KWIN_SCRIPTING_PATH     = '/Scripting'
KWIN_SCRIPTING_IFACE    = 'org.kde.kwin.Scripting'

KWIN_SCRIPT_NAME        = 'toshy-dbus-notifyactivewindow'
# Where KWin itself looks for an installed script's file, under each XDG data folder
KWIN_SCRIPT_REL_PATH    = os.path.join('kwin', 'scripts', KWIN_SCRIPT_NAME,
                                        'contents', 'code', 'main.js')

# What the service holds before any report ('NO_DATA', from its own start), what the
# KWin script sends for a missing window property ('UNDEF'), and an empty class
PLACEHOLDER_CLASSES     = ('NO_DATA', 'UNDEF', '')

LOCK_FILE_NAME          = 'toshy-kwin-script-reload.lock'

CALL_TIMEOUT_S          = 3.0       # limit of each D-Bus call (dbus-send and gdbus also
                                    # get a 2 s reply limit of their own, qdbus has none)
SERVICE_WAIT_S          = 10.0      # how long to wait for the service to answer at all
UNLOAD_WAIT_S           = 2.0       # how long to wait for KWin to drop the unloaded script
WINDOW_WAIT_S           = 2.0       # how long to wait for a real window after the reload
LOCK_WAIT_S             = 15.0      # how long to wait for another reload to finish
POLL_S                  = 0.25
STATUS_EVERY_S          = 5.0


class CallResult:
    """The outcome of one D-Bus call: 'ok' is True for a reply that is not an error."""

    def __init__(self, ok: 'bool', text: 'str', problem: 'str' = ''):
        self.ok         = ok
        self.text       = text
        self.problem    = problem


class KWinScriptReloader:
    """
    D-Bus calls through the first of 'dbus-send', 'gdbus' or 'qdbus' that the caller found
    (the order 'toshy_kwin_script_setup.py' uses), and the reload built on them.
    'runner', 'sleep' and 'clock' are subprocess.run, time.sleep and time.monotonic unless
    a test gives its own.
    """

    def __init__(self, log, dbus_send_cmd: 'str' = None, gdbus_cmd: 'str' = None,
                    qdbus_cmd: 'str' = None, runner=None, sleep=None, clock=None,
                    environ: 'dict' = None):
        self.log            = log
        self.tool_kind      = None
        self.tool_cmd       = None
        for kind, cmd in (('dbus-send', dbus_send_cmd), ('gdbus', gdbus_cmd),
                            ('qdbus', qdbus_cmd)):
            if cmd:
                self.tool_kind, self.tool_cmd = kind, cmd
                break
        self.runner         = runner or subprocess.run
        self.sleep          = sleep or time.sleep
        self.clock          = clock or time.monotonic
        self.environ        = os.environ if environ is None else environ

    # ---------------------------------------------------------------- the calls

    def _command(self, dest: 'str', path: 'str', iface: 'str', method: 'str',
                    args: 'list') -> 'list':
        """The command line of one call. 'args' holds (dbus type, value) pairs."""
        if self.tool_kind == 'dbus-send':
            return ([self.tool_cmd, '--session', '--print-reply', '--reply-timeout=2000',
                    f'--dest={dest}', path, f'{iface}.{method}']
                    + [f'{dbus_type}:{value}' for dbus_type, value in args])
        if self.tool_kind == 'gdbus':
            return ([self.tool_cmd, 'call', '--session', '--timeout', '2', '--dest', dest,
                    '--object-path', path, '--method', f'{iface}.{method}']
                    + [str(value) for _, value in args])
        return [self.tool_cmd, dest, path, f'{iface}.{method}'] + [str(value) for _, value in args]

    def call(self, dest: 'str', path: 'str', iface: 'str', method: 'str',
                args: 'list' = ()) -> 'CallResult':
        """Make one call. Failures are described in the result's 'problem', not logged."""
        if self.tool_cmd is None:
            return CallResult(False, '', 'no D-Bus tool (dbus-send, gdbus, qdbus) was found')
        cmd_lst = self._command(dest, path, iface, method, list(args))
        try:
            result = self.runner(cmd_lst, capture_output=True, text=True,
                                    timeout=CALL_TIMEOUT_S, errors='replace')
        except subprocess.TimeoutExpired:
            return CallResult(False, '', f'no reply within {CALL_TIMEOUT_S:g} s')
        except (OSError, ValueError) as run_err:
            return CallResult(False, '', f'the tool did not start: {run_err}')
        stdout = result.stdout if isinstance(result.stdout, str) else ''
        stderr = result.stderr if isinstance(result.stderr, str) else ''
        if result.returncode != 0:
            reply = (stderr.strip() or stdout.strip()).replace('\n', ' ')
            return CallResult(False, stdout, f"exit code {result.returncode}, reply '{reply}'")
        return CallResult(True, stdout)

    def describe(self, method: 'str', args: 'list' = ()) -> 'str':
        values = ', '.join(f"'{value}'" for _, value in args)
        return f"'{method}({values})' with '{self.tool_kind}'"

    def scalar(self, result: 'CallResult') -> 'str':
        """The one boolean or integer of a reply, as text ('true', '-1'), or None."""
        text = result.text.strip()
        if self.tool_kind == 'dbus-send':
            matches = rgx.DBUS_SEND_SCALAR_RGX.findall(text)
            return matches[-1][1].lower() if matches else None
        pattern = rgx.GDBUS_SCALAR_RGX if self.tool_kind == 'gdbus' else rgx.QDBUS_SCALAR_RGX
        match = pattern.match(text)
        return match.group(1).lower() if match else None

    def scripting_call(self, method: 'str', args: 'list' = ()) -> 'CallResult':
        return self.call(KWIN_SVC_NAME, KWIN_SCRIPTING_PATH, KWIN_SCRIPTING_IFACE, method, args)

    def active_window_class(self) -> 'tuple':
        """(answered, resource class or None) from the service's GetActiveWindow."""
        result = self.call(TOSHY_SVC_NAME, TOSHY_SVC_PATH, TOSHY_SVC_IFACE, 'GetActiveWindow')
        if not result.ok:
            return False, None
        pattern = {'dbus-send': rgx.DBUS_SEND_CLASS_RGX,
                    'gdbus': rgx.GDBUS_CLASS_RGX}.get(self.tool_kind, rgx.QDBUS_CLASS_RGX)
        match = pattern.search(result.text)
        return True, (match.group('value') if match else None)

    # ---------------------------------------------------------------- the waits

    def holds_real_window(self) -> 'bool':
        answered, resource_class = self.active_window_class()
        return answered and resource_class is not None and resource_class not in PLACEHOLDER_CLASSES

    def wait_for_service(self, limit_s: 'float' = None) -> 'tuple':
        """Wait until the service answers GetActiveWindow. (answered, holds a real window)."""
        limit_s = SERVICE_WAIT_S if limit_s is None else limit_s
        start = self.clock()
        next_status = start + STATUS_EVERY_S
        first = True
        while True:
            answered, resource_class = self.active_window_class()
            if answered:
                return True, (resource_class is not None
                                and resource_class not in PLACEHOLDER_CLASSES)
            now = self.clock()
            if now - start >= limit_s:
                self.log(f"Service '{TOSHY_SVC_NAME}' did not answer 'GetActiveWindow()' "
                            f"within {limit_s:g} s; not reloading the KWin script")
                return False, False
            if first or now >= next_status:
                self.log(f"Waiting for service '{TOSHY_SVC_NAME}' to answer "
                            f"'GetActiveWindow()'; the wait ends when it answers or after "
                            f"{limit_s:g} s ({now - start:.0f} s so far)")
                next_status = now + STATUS_EVERY_S
                first = False
            self.sleep(POLL_S)

    def wait_for_real_window(self, limit_s: 'float' = None) -> 'bool':
        limit_s = WINDOW_WAIT_S if limit_s is None else limit_s
        start = self.clock()
        while True:
            if self.holds_real_window():
                return True
            if self.clock() - start >= limit_s:
                return False
            self.sleep(POLL_S)

    # ---------------------------------------------------------------- the lock

    def _lock_path(self) -> 'str':
        """The lock file in XDG_RUNTIME_DIR when that is an absolute path to a real folder
        owned by this user, else None (a fixed name in a shared folder could be taken first
        by another user)."""
        runtime_dir = self.environ.get('XDG_RUNTIME_DIR') or ''
        if not os.path.isabs(runtime_dir):
            return None
        try:
            runtime_stat = os.lstat(runtime_dir)
        except OSError:
            return None
        if not os.path.isdir(runtime_dir) or os.path.islink(runtime_dir):
            return None
        if runtime_stat.st_uid != os.geteuid():
            return None
        return os.path.join(runtime_dir, LOCK_FILE_NAME)

    def take_lock(self, limit_s: 'float' = None):
        """An open file holding the reload lock, True when no lock could be made (the
        reload then goes on without one), or None when another reload kept it too long."""
        limit_s = LOCK_WAIT_S if limit_s is None else limit_s
        lock_path = self._lock_path()
        if lock_path is None:
            self.log("No private runtime folder (XDG_RUNTIME_DIR) for the reload lock; "
                        "reloading without it")
            return True
        try:
            lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                                0o600)
        except OSError as open_err:
            self.log(f"Could not open the reload lock '{lock_path}': {open_err}; "
                        "reloading without it")
            return True
        start = self.clock()
        next_status = start
        while True:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return lock_fd
            except OSError:
                pass
            now = self.clock()
            if now - start >= limit_s:
                self.log(f"Another reload of the KWin script kept the lock '{lock_path}' "
                            f"for {limit_s:g} s; not reloading")
                os.close(lock_fd)
                return None
            if now >= next_status:
                self.log(f"Waiting for another reload of the KWin script to finish; the wait "
                            f"ends when the lock '{lock_path}' is free or after {limit_s:g} s "
                            f"({now - start:.0f} s so far)")
                next_status = now + STATUS_EVERY_S
            self.sleep(POLL_S)

    @staticmethod
    def release_lock(lock) -> None:
        if isinstance(lock, int) and not isinstance(lock, bool):
            try:
                os.close(lock)      # closing the descriptor drops the flock
            except OSError:
                pass

    # ---------------------------------------------------------------- the reload

    def find_script_file(self) -> 'str':
        """The installed script's main file, looked up the way KWin does: XDG_DATA_HOME
        (or '~/.local/share'), then each folder of XDG_DATA_DIRS. None when missing."""
        data_home = self.environ.get('XDG_DATA_HOME') or ''
        if not os.path.isabs(data_home):
            home = self.environ.get('HOME') or ''
            data_home = os.path.join(home, '.local', 'share') if os.path.isabs(home) else ''
        data_dirs = (self.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share')
        folders = [data_home] + data_dirs.split(':')
        for folder in folders:
            if not os.path.isabs(folder):
                continue
            candidate = os.path.join(folder, KWIN_SCRIPT_REL_PATH)
            if os.path.isfile(candidate):
                return candidate
        return None

    def reload_script(self) -> 'bool':
        """Unload, load and start the KWin script. True when each step got the reply it
        expects; False (after a log line) when the file is missing or a step failed.
        Once unloadScript has been sent the script may be gone, whatever the reply, so every
        way out of the steps (a failure, an error, success) goes through the one closing
        start(), which loads and runs the scripts enabled in KWin's settings."""
        script_file = self.find_script_file()
        if script_file is None:
            self.log(f"KWin script file '{KWIN_SCRIPT_REL_PATH}' not found in the data "
                        "folders; not reloading the KWin script")
            return False
        steps_ok = False
        try:
            steps_ok = self._unload_and_load(script_file)
        finally:
            started = self._closing_start(steps_ok)
        return steps_ok and started

    def _closing_start(self, steps_ok: 'bool') -> 'bool':
        """The one start() call that ends a reload. True when KWin answered it."""
        if not steps_ok:
            self.log("The reload of the KWin script stopped early; calling 'start()' so "
                        "KWin loads and runs the scripts enabled in its settings")
        result = self.scripting_call('start')
        if not result.ok:
            self.log(f"D-Bus call {self.describe('start')} failed: {result.problem}")
            return False
        return True

    def _unload_and_load(self, script_file: 'str') -> 'bool':
        """The steps before the closing start(); the first call is the unload. True when
        the script was loaded again (or KWin says one of its name is loaded)."""
        name_arg = [('string', KWIN_SCRIPT_NAME)]
        result = self.scripting_call('unloadScript', name_arg)
        if not result.ok:
            # The unload may still have happened (a reply lost or late)
            self.log(f"D-Bus call {self.describe('unloadScript', name_arg)} failed: "
                        f"{result.problem}")
            return False
        unloaded = self.scalar(result)
        if unloaded != 'true':
            # Not loaded (or an answer we cannot read): loading it is still right
            self.log(f"D-Bus call {self.describe('unloadScript', name_arg)} answered "
                        f"'{unloaded}' (expected 'true'); loading the KWin script anyway")

        # KWin drops an unloaded script on its next event loop pass (deleteLater)
        start = self.clock()
        while True:
            result = self.scripting_call('isScriptLoaded', name_arg)
            if not result.ok:
                self.log(f"D-Bus call {self.describe('isScriptLoaded', name_arg)} failed: "
                            f"{result.problem}")
                return False
            if self.scalar(result) == 'false':
                break
            if self.clock() - start >= UNLOAD_WAIT_S:
                self.log(f"D-Bus call {self.describe('isScriptLoaded', name_arg)} still "
                            f"answered '{self.scalar(result)}' {UNLOAD_WAIT_S:g} s after the "
                            "unload")
                return False
            self.sleep(0.1)

        load_args = [('string', script_file), ('string', KWIN_SCRIPT_NAME)]
        result = self.scripting_call('loadScript', load_args)
        if not result.ok:
            self.log(f"D-Bus call {self.describe('loadScript', load_args)} failed: "
                        f"{result.problem}")
            return False
        script_id = self.scalar(result)
        if script_id is None or not rgx.SCRIPT_ID_RGX.fullmatch(script_id):
            self.log(f"D-Bus call {self.describe('loadScript', load_args)} answered "
                        f"'{' '.join(result.text.split())}', not a script id")
            return False
        if int(script_id) < 0:
            # Something loaded a script of that name since the check (a KWin reconfigure);
            # the closing start() still runs it if it is not running yet
            self.log(f"D-Bus call {self.describe('loadScript', load_args)} answered "
                        f"'{script_id}' (a script of that name is loaded); starting anyway")
        return True

    def refresh_active_window(self) -> 'bool':
        """
        Make the service hold the active window: True when it does at the end (with or
        without a reload), False when the caller should run the kickstart dialog.
        Never raises: an unexpected error is logged and gives False.
        """
        try:
            return self._refresh_active_window()
        except Exception as unexpected_err:
            self.log(f"Unexpected error in the reload of the KWin script: "
                        f"{type(unexpected_err).__name__}: '{unexpected_err}'")
            return False

    def _refresh_active_window(self) -> 'bool':
        if self.tool_cmd is None:
            self.log("No D-Bus tool (dbus-send, gdbus, qdbus) was found; not reloading the "
                        "KWin script")
            return False
        answered, holds_real = self.wait_for_service()
        if not answered:
            return False
        if holds_real:
            self.log(f"Service '{TOSHY_SVC_NAME}' already holds a window; no reload needed")
            return True
        lock = self.take_lock()
        if lock is None:
            return self.wait_for_real_window()
        try:
            # Another reload may have finished while this one waited for the lock
            if self.holds_real_window():
                self.log(f"Service '{TOSHY_SVC_NAME}' holds a window; no reload needed")
                return True
            reloaded = self.reload_script()
            # Also after a failed step: the closing start() may have repaired it
            holds_real = self.wait_for_real_window()
            if reloaded:
                outcome = "Reloaded the KWin script"
            else:
                outcome = "The reload of the KWin script did not complete (see above)"
            if holds_real:
                self.log(f"{outcome}; service '{TOSHY_SVC_NAME}' holds a window")
            else:
                self.log(f"{outcome}; service '{TOSHY_SVC_NAME}' still holds a placeholder "
                            f"after {WINDOW_WAIT_S:g} s")
            return holds_real
        finally:
            self.release_lock(lock)


# End of file #
