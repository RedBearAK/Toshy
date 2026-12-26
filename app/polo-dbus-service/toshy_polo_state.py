__version__ = '20261129'

# Reader of the state file published by the Toshy Polo provider 'toshy-window-info'.
#
# The Polo compositor (MATE on Wayland) gives its window information protocol only to a
# trusted root-owned program, the provider, which publishes the focused window by atomically
# replacing a small JSON file. The Toshy Polo D-Bus service answers 'GetActiveWindow' from
# that file through the class below. This module uses only the standard library, so it can
# be tested without D-Bus, pywayland or a compositor.
#
# What the answer is in each state:
#   - 'active': the window's 'app_id' and 'title', as strings.
#   - 'no_window' (the desktop or a panel has focus): empty strings. No app list in the
#     default config matches an empty class, so the general (non-terminal) shortcuts keep
#     working on the desktop.
#   - provider missing, stale or 'unavailable': the 'ERR_no_polo_*' placeholders, in the
#     way the wlroots and COSMIC services return 'ERR_no_wlr_*' before any window is known.
#     They match no app list either, so the general shortcuts keep working, and they show
#     in the keymapper's verbose log that window information is missing. Raising a D-Bus
#     error instead would make the keymapper use its error context ('wndw_ctxt_error'),
#     which turns ALL remapping off (pass-through), and log a refresh attempt per key press.
#   - Every answer also has 'problem': why window information is unavailable (the text logged
#     here), or an empty string. The keymapper logs it, so the reason shows in its journal too.

import os
import json
import time


ERR_NO_POLO_APP_CLASS   = "ERR_no_polo_app_class"
ERR_NO_POLO_WDW_TITLE   = "ERR_no_polo_wdw_title"

STATE_FORMAT            = 1
STATE_MAX_BYTES         = 65536     # the real file is a few hundred bytes
REMINDER_SECS           = 600       # repeat the line about an unchanged problem this often
PROVIDER_PATH           = '/usr/local/libexec/toshy-provider/toshy-window-info'

CHECK_HINT = (  f"Check that the Toshy installer installed the provider '{PROVIDER_PATH}', "
                f"that 'toshy-window-info' is on Polo's trusted list "
                f"(gsettings get org.mate.polo.session trusted-components), "
                f"and log out and back in once after the first install.")

REASON_HINTS = {
    'global_missing':       "Polo does not offer the provider its window information protocol "
                            "(provider not trusted, or not a Polo session).",
    'no_wayland':           "The provider has no Wayland connection.",
    'protocol_modules':     "The provider could not load its protocol modules; "
                            "run the Toshy installer again.",
    'pywayland_missing':    "The provider's root-owned pywayland copy is missing or broken; "
                            "run the Toshy installer again.",
}


def state_file_path():
    """Path of the state file published by the Polo provider 'toshy-window-info'."""
    # The provider's rule: XDG_RUNTIME_DIR only when it is an absolute path
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR', '')
    if not os.path.isabs(runtime_dir):
        runtime_dir = f'/run/user/{os.getuid()}'
    return os.path.join(runtime_dir, 'toshy-window-info', 'state.json')


def as_text(value):
    """Any value from the file as a str that D-Bus can carry (never trust the file)."""
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    if not isinstance(value, str):
        return ''
    # Lone surrogates (possible through JSON escapes) and NUL cannot go over D-Bus.
    return value.encode('utf-8', errors='replace').decode('utf-8').replace('\x00', '')


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


PROVIDER_NAME           = os.path.basename(PROVIDER_PATH)


def proc_identity(pid):
    """(inode, ctime) of '/proc/<pid>', or None when that folder cannot be checked. One stat call,
    without spawning anything."""
    try:
        stat_res = os.stat(f'/proc/{pid}')
    except (OverflowError, ValueError, OSError):
        return None
    return (stat_res.st_ino, stat_res.st_ctime_ns)


def pid_runs_provider(pid):
    """True when the command line of process 'pid' has an argument whose basename is the
    provider's name (the provider runs as '<python> -I <path>/toshy-window-info')."""
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as cmdline_file:
            raw_bytes = cmdline_file.read(65536)
    except (OverflowError, ValueError, OSError):
        return False
    provider_name = PROVIDER_NAME.encode()
    return any(os.path.basename(arg) == provider_name for arg in raw_bytes.split(b'\0'))


class PoloStateReader:
    """Answers 'GetActiveWindow' from the provider's state file."""

    def __init__(self, state_path, log_pfx, log_info, log_error):
        self.state_path         = state_path
        self.log_pfx            = log_pfx
        self.log_info           = log_info
        self.log_error          = log_error
        self.file_key           = None      # (device, inode, mtime_ns, size) of the last read
        self.file_state         = None      # validated content of the last read, or None
        self.file_problem       = 'was not read yet'
        self.read_count         = 0         # number of times the file was actually read
        self.last_problem       = None      # problem logged last ('' when available)
        self.last_problem_time  = 0.0
        self.provider_identity  = None      # (pid, '/proc/<pid>' identity) last seen to be the provider

    def _read_file(self):
        """Re-read the file only when its identity or modification time changed."""
        try:
            stat_res = os.stat(self.state_path)
        except FileNotFoundError:
            self.file_key, self.file_state, self.file_problem = None, None, 'is missing'
            return
        except OSError as os_err:
            self.file_key, self.file_state = None, None
            self.file_problem = f'cannot be checked ({os_err})'
            return
        file_key = (stat_res.st_dev, stat_res.st_ino, stat_res.st_mtime_ns, stat_res.st_size)
        if file_key == self.file_key:
            return
        self.file_state = None
        try:
            with open(self.state_path, 'rb') as state_file:
                # Remember the identity of the file actually read (it may have been replaced)
                stat_res = os.fstat(state_file.fileno())
                file_key = (stat_res.st_dev, stat_res.st_ino, stat_res.st_mtime_ns, stat_res.st_size)
                raw_bytes = state_file.read(STATE_MAX_BYTES + 1)
        except FileNotFoundError:
            self.file_key, self.file_problem = None, 'is missing'
            return
        except OSError as os_err:
            self.file_key, self.file_problem = None, f'cannot be read ({os_err})'
            return
        self.read_count += 1
        self.file_key = file_key
        self.provider_identity = None   # a (re)read file gets the full command line check
        self.file_problem = 'could not be checked'      # replaced below by the actual result
        if len(raw_bytes) > STATE_MAX_BYTES:
            self.file_problem = f'is larger than {STATE_MAX_BYTES} bytes'
            return
        try:
            content = json.loads(raw_bytes.decode('utf-8', errors='replace'))
        except ValueError as json_err:
            self.file_problem = f'cannot be parsed ({json_err})'
            return
        except (RecursionError, MemoryError) as json_err:
            # A deeply nested file exhausts the parser; the cached key then records this problem
            self.file_problem = f'cannot be parsed ({type(json_err).__name__})'
            return
        if not isinstance(content, dict):
            self.file_problem = 'does not hold a JSON object'
            return
        state_format = content.get('format')
        if not is_int(state_format) or state_format != STATE_FORMAT:
            self.file_problem = f"has format '{as_text(str(state_format))[:20]}', expected '{STATE_FORMAT}'"
            return
        provider_pid = content.get('provider_pid')
        if not is_int(provider_pid) or provider_pid <= 0:
            self.file_problem = 'has no valid provider_pid'
            return
        status = content.get('status')
        if status not in ('active', 'no_window', 'unavailable'):
            self.file_problem = f"has an unknown status '{as_text(status)[:40]}'"
            return
        self.file_problem = ''
        self.file_state = {
            'provider_pid':         provider_pid,
            'status':               status,
            'reason':               as_text(content.get('reason'))[:40],
            'app_id':               as_text(content.get('app_id')),
            'title':                as_text(content.get('title')),
            'provider_version':     as_text(content.get('provider_version'))[:40],
            'pywayland_version':    as_text(content.get('pywayland_version'))[:40],
        }

    def _provider_running(self, pid):
        """True when 'pid' is a live process that is the provider. A live pid alone is not
        enough, since a pid can be reused after the provider died, so the command line is
        checked. That costs an open and a read, so it is done once per (re)read of the file and
        again only when the identity of '/proc/<pid>' changes. On other calls one stat of
        '/proc/<pid>' suffices (as cheap as the signal-0 check it replaces): the kernel gives
        each new process's '/proc/<pid>' folder a new inode number and ctime, so a reused pid
        does not compare equal to the cached identity. A '/proc/<pid>' that cannot be checked
        or read counts as not running."""
        identity = proc_identity(pid)
        if identity is None:
            self.provider_identity = None
            return False
        if self.provider_identity == (pid, identity):
            return True
        # Stat again after the command line was read: had the pid died and been reused in
        # between, the command line would belong to a different process than the identity.
        if not pid_runs_provider(pid) or proc_identity(pid) != identity:
            self.provider_identity = None
            return False
        self.provider_identity = (pid, identity)
        return True

    def _report(self, problem):
        """Log a change of the provider's condition, and repeat a problem at a long interval."""
        now = time.monotonic()
        if problem == self.last_problem:
            if not problem or now - self.last_problem_time < REMINDER_SECS:
                return
            self.log_error(f"{self.log_pfx}: (reminder) {problem}")
            self.last_problem_time = now
            return
        self.last_problem       = problem
        self.last_problem_time  = now
        if problem:
            self.log_error(f"{self.log_pfx}: {problem}")
        else:
            self.log_info(  f"{self.log_pfx}: Polo window information provider is available "
                            f"(pid {self.file_state['provider_pid']}, "
                            f"version '{self.file_state['provider_version']}', "
                            f"pywayland '{self.file_state['pywayland_version']}'), "
                            f"state file '{self.state_path}'.")

    def get_active_window(self):
        """The answer for 'GetActiveWindow': always a dict of three str values."""
        self._read_file()
        problem = ''
        if self.file_state is None:
            problem = ( f"No Polo window information: state file '{self.state_path}' "
                        f"{self.file_problem}. {CHECK_HINT}")
        elif not self._provider_running(self.file_state['provider_pid']):
            problem = ( f"No Polo window information: state file '{self.state_path}' is stale, "
                        f"provider pid {self.file_state['provider_pid']} is not running "
                        f"'{PROVIDER_NAME}'. "
                        f"{CHECK_HINT}")
        elif self.file_state['status'] == 'unavailable':
            reason = self.file_state['reason']
            reason_hint = REASON_HINTS.get(reason)
            problem = ( f"No Polo window information: the provider reports 'unavailable' with "
                        f"reason '{reason}' in state file '{self.state_path}'. "
                        f"{reason_hint + ' ' if reason_hint else ''}{CHECK_HINT}")
        self._report(problem)
        if problem:
            return {'app_id': ERR_NO_POLO_APP_CLASS, 'title': ERR_NO_POLO_WDW_TITLE, 'problem': problem}
        if self.file_state['status'] == 'no_window':
            return {'app_id': '', 'title': '', 'problem': ''}
        return {'app_id': self.file_state['app_id'], 'title': self.file_state['title'], 'problem': ''}

    def periodic_check(self):
        """GLib timer callback: logs changes even while no key is pressed."""
        self.get_active_window()
        return True     # keep calling

# End of file #
