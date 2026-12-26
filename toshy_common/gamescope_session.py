#!/usr/bin/env python3
__version__ = '20261225'

# Whether the user's graphical login session is a gamescope session ("Game Mode" on SteamOS,
# Bazzite, ChimeraOS, Nobara, Jovian-NixOS), where Toshy does not run the keymapper.
#
# Detection keys on the session, never on the distro or the machine. The facts, strongest
# first:
#
#   - The 'Desktop' property of the user's display session in logind ('loginctl show-user
#     UID -p Display', then 'show-session'). The display manager sets it when the session is
#     created, before the user manager hears of the session, and every mode switch is a new
#     session, so it is never stale. SDDM gives the session file's 'DesktopNames' ('gamescope'),
#     LightDM and GDM the session file's name ('gamescope-session-steam'), so a name counts as
#     gamescope when it is 'gamescope' or starts with 'gamescope-' or 'gamescope_'.
#   - Running user units whose names start with 'gamescope-session' (Valve's
#     'gamescope-session.service', the 'gamescope-session-plus@CLIENT.service' of the others),
#     in a state other than inactive or failed. Used only when the session tells nothing: a
#     unit is 'activating' or 'deactivating' for a while in a normal start, and 'failed' for
#     good after Game Mode crashed.
#   - The desktop name in an environment (XDG_CURRENT_DESKTOP, else XDG_SESSION_DESKTOP, else
#     DESKTOP_SESSION: the first one set, as env_context reads it). Every gamescope session
#     launcher imports 'XDG_CURRENT_DESKTOP=gamescope' and 'XDG_SESSION_TYPE=x11' into the
#     user manager, but the value stays there after a switch until the next session imports
#     its own, so on its own it only says "maybe".
#   - Traces that the system has gamescope sessions at all: a unit file named
#     'gamescope-session*' for the user manager, or a session file ('wayland-sessions',
#     'xsessions' in STANDARD_DATA_DIRS and the first folders of XDG_DATA_DIRS) named so or
#     with 'gamescope' in 'DesktopNames'.
#
# A gamescope window that a user runs inside a desktop session ('gamescope -- game' on Plasma,
# or as a Steam launch option) changes none of these: the session keeps its desktop's name, no
# 'gamescope-session*' unit starts and nothing is imported into the user manager. No process
# is looked at, for that reason (and in a crash loop there is no gamescope process at all).
#
# The verdicts: 'gamescope', 'desktop', 'undetermined'. The keymapper may run only for
# 'desktop'. 'undetermined' is given only where a gamescope session runs, may be starting, or
# is installed, and the session cannot be read; on a system with no trace of a gamescope
# session, an unreadable session gives 'desktop', as Toshy behaved before.
#
# Every outside value is read with a time limit, a size limit and strict parsing; a value
# that fails is "not known", never an exception.
#
# Command line (exit 2 or anything else not listed: the check itself could not be made):
#
#     check-start         for the units' start condition ('scripts/tshysvc-session-check'):
#                         exit 0 when Toshy may start, 80 when it may not (a gamescope or
#                         unidentified session, or a desktop session while the environment
#                         the unit was started with still names gamescope)
#     session-desktop ID  for the session monitor, at a change of the display session: exit
#                         0 when logind session ID is a gamescope session, 1 when it is not
#     session-kind        for the start commands' look before they start the units
#                         ('tshysvc-session-check --session-kind'): exit 80 when the verdict
#                         is 'gamescope', 0 when it is 'desktop', 1 when it is 'undetermined'
#                         (the check cannot tell); it decides nothing about a start

import os
import sys
import time
import select
import signal
import subprocess

# The exit status of 'check-start' when Toshy may not start, and of 'session-kind' for a
# gamescope session. Only 'tshysvc-session-check' sees it; as the units' start condition that
# script turns it into its own exit status 1 (systemd: skip the unit).
from toshy_common.exit_statuses import GAMESCOPE_EXIT_STATUS


VERDICT_GAMESCOPE       = 'gamescope'
VERDICT_DESKTOP         = 'desktop'
VERDICT_UNDETERMINED    = 'undetermined'

GAMESCOPE_WORD          = 'gamescope'
UNIT_PREFIX             = 'gamescope-session'
# Unit states that mean the gamescope session is running, starting or stopping.
RUNNING_UNIT_STATES     = frozenset(('active', 'activating', 'deactivating', 'reloading',
                                     'refreshing'))
ENV_DESKTOP_VARS        = ('XDG_CURRENT_DESKTOP', 'XDG_SESSION_DESKTOP', 'DESKTOP_SESSION')

CMD_TIMEOUT_SECS        = 3         # each 'loginctl' or 'systemctl' call
OUTPUT_LIMIT            = 64 * 1024 # bytes of one command's output, or of one session file
VALUE_LIMIT             = 256       # characters of one property value
SESSION_DIRS_LIMIT      = 16        # folders of XDG_DATA_DIRS looked at
SESSION_FILES_LIMIT     = 200       # files looked at in each sessions folder

# The data folders that are always looked in for session files, before the first ones of
# XDG_DATA_DIRS: a long or odd XDG_DATA_DIRS must not hide the system's own session files.
STANDARD_DATA_DIRS      = ('/usr/local/share', '/usr/share')

# What starts Toshy after a refusal, for the messages.
LATER_START_WORDS       = ("Toshy starts at the next login to a desktop session (the 'Toshy "
                           "Systemd Services Kickstart' login entry starts it)")


###############################  NAMES  ###############################

def names_gamescope(text) -> 'bool':
    """True when 'text' names a gamescope session: one of its entries (separated by ':', ';'
    or ',') is 'gamescope' or starts with 'gamescope-' or 'gamescope_', ignoring case, a
    folder part and a '.desktop' ending. Anything that is not a string is False."""
    if not isinstance(text, str) or len(text) > VALUE_LIMIT:
        return False
    for entry in text.replace(';', ':').replace(',', ':').split(':'):
        entry = entry.strip().casefold().rsplit('/', 1)[-1]
        if entry.endswith('.desktop'):
            entry = entry[:-len('.desktop')]
        if entry == GAMESCOPE_WORD or entry.startswith((GAMESCOPE_WORD + '-',
                                                        GAMESCOPE_WORD + '_')):
            return True
    return False


def env_desktop_name(environ) -> 'str':
    """The desktop name an environment gives, read as env_context reads it: the first of
    ENV_DESKTOP_VARS that is set and not empty, stripped; '' when none is (or 'environ' is
    not a mapping)."""
    if not hasattr(environ, 'get'):
        return ''
    for var_name in ENV_DESKTOP_VARS:
        value = environ.get(var_name)
        if isinstance(value, str) and value.strip():
            return value.strip()[:VALUE_LIMIT]
    return ''


def _printable(text) -> 'str':
    """'text' cut to VALUE_LIMIT, with anything that is not printable shown as '?', for a
    message on one line."""
    text = str(text)[:VALUE_LIMIT]
    return ''.join(char if char.isprintable() and char not in '\t' else '?' for char in text)


#############################  READERS  ###############################

def _kill_command(proc):
    """Stop 'proc' and anything it started (it leads its own process group), and reap it."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=1)
    except (OSError, subprocess.SubprocessError):
        pass


def run_command(args, timeout=None) -> 'str | None':
    """The output of a command, or None when it cannot be started, does not end within
    'timeout' seconds (CMD_TIMEOUT_SECS when None), exits with a status other than 0, or
    writes more than OUTPUT_LIMIT bytes. The output is read in chunks as it comes, so no
    more than OUTPUT_LIMIT bytes are ever held; a command that overruns either limit is
    killed with anything it started. Decoded leniently."""
    timeout = CMD_TIMEOUT_SECS if timeout is None else timeout
    deadline = time.monotonic() + timeout
    child_env = dict(os.environ)
    child_env.update({'LC_ALL': 'C', 'SYSTEMD_COLORS': '0', 'SYSTEMD_PAGER': '',
                      'SYSTEMD_LESS': ''})
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=child_env,
                                start_new_session=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    chunks, total = [], 0
    try:
        out_fd = proc.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            ready, _, _ = select.select([out_fd], [], [], remaining)
            if not ready:
                continue
            chunk = os.read(out_fd, OUTPUT_LIMIT + 1 - total)
            if not chunk:
                break
            total += len(chunk)
            if total > OUTPUT_LIMIT:
                raise TimeoutError     # too much output: handled like an overrun of time
            chunks.append(chunk)
        proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    except (TimeoutError, OSError, ValueError, subprocess.SubprocessError):
        _kill_command(proc)
        return None
    finally:
        try:
            proc.stdout.close()
        except OSError:
            pass
    if proc.returncode != 0:
        return None
    return b''.join(chunks).decode('utf-8', errors='replace')


def parse_properties(text, wanted_names) -> 'dict[str, str] | None':
    """{name: value} from 'Name=value' lines (the form 'loginctl show-*' and 'systemctl show'
    print with '-p'), or None when a line has another shape or another name, a name repeats,
    or a value is longer than VALUE_LIMIT or holds a control character. Empty lines are
    skipped. Names not printed are missing from the result."""
    if not isinstance(text, str):
        return None
    found = {}
    for line in text.split('\n'):
        if not line.strip():
            continue
        name, equal_sign, value = line.partition('=')
        if (not equal_sign or name not in wanted_names or name in found
                or len(value) > VALUE_LIMIT or not value.isprintable()):
            return None
        found[name] = value
    return found


SESSION_ID_CHARS        = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
                                    '0123456789-_')


def _valid_session_id(text) -> 'bool':
    """True for a logind session id: 1 to 64 ASCII letters, digits, '-' or '_'."""
    return (isinstance(text, str) and 0 < len(text) <= 64
            and all(char in SESSION_ID_CHARS for char in text))


def read_display_session(uid=None) -> 'dict[str, str] | None':
    """The user's display session in logind as {'Id', 'Desktop', 'Type', 'Class', 'State'}
    (values as logind gives them), {} when logind names no display session, or None when
    logind cannot be asked or answers in an unexpected shape."""
    uid = os.getuid() if uid is None else uid
    user_text = run_command(['loginctl', 'show-user', str(uid), '-p', 'Display', '--value'])
    if user_text is None:
        return None
    session_id = user_text.strip()
    if not session_id:
        return {}
    if not _valid_session_id(session_id) or '\n' in user_text.strip('\n'):
        return None
    wanted = ('Id', 'Desktop', 'Type', 'Class', 'State')
    session_text = run_command(['loginctl', 'show-session', session_id,
                                '-p', 'Id', '-p', 'Desktop', '-p', 'Type', '-p', 'Class',
                                '-p', 'State'])
    props = parse_properties(session_text, wanted)
    if props is None or props.get('Id') != session_id:
        return None
    return {name: props.get(name, '') for name in wanted}


def read_running_units() -> 'list[tuple[str, str]] | None':
    """[(unit name, ActiveState)] of the loaded user units named 'gamescope-session*' whose
    state is in RUNNING_UNIT_STATES; None when 'systemctl --user' cannot be asked or answers
    in an unexpected shape."""
    text = run_command(['systemctl', '--user', 'show', '-p', 'Id', '-p', 'ActiveState',
                        '--', UNIT_PREFIX + '*'])
    if text is None:
        return None
    running = []
    for block in text.split('\n\n'):
        if not block.strip():
            continue
        props = parse_properties(block, ('Id', 'ActiveState'))
        if props is None or 'Id' not in props or 'ActiveState' not in props:
            return None
        if not props['Id'].startswith(UNIT_PREFIX):
            return None
        if props['ActiveState'] in RUNNING_UNIT_STATES:
            running.append((props['Id'], props['ActiveState']))
    return running


def unit_file_traces() -> 'bool | None':
    """True when the user manager has a unit file named 'gamescope-session*', False when it
    has none, None when it cannot be asked."""
    text = run_command(['systemctl', '--user', 'list-unit-files', '--no-legend',
                        '--no-pager', '--', UNIT_PREFIX + '*'])
    if text is None:
        return None
    return any(line.split()[0].startswith(UNIT_PREFIX)
               for line in text.split('\n') if line.split())


def session_data_dirs(environ=None) -> 'list[str]':
    """STANDARD_DATA_DIRS, then the first SESSION_DIRS_LIMIT absolute folders of
    XDG_DATA_DIRS that are not among them."""
    environ = os.environ if environ is None else environ
    dirs_text = environ.get('XDG_DATA_DIRS', '') if hasattr(environ, 'get') else ''
    dirs = list(STANDARD_DATA_DIRS)
    extra_dirs = []
    for folder in (dirs_text if isinstance(dirs_text, str) else '').split(':'):
        folder = folder.rstrip('/') or folder
        if len(extra_dirs) >= SESSION_DIRS_LIMIT:
            break
        if folder.startswith('/') and folder not in dirs and folder not in extra_dirs:
            extra_dirs.append(folder)
    return dirs + extra_dirs


def session_file_traces(environ=None) -> 'bool':
    """True when a session file in 'wayland-sessions' or 'xsessions' of session_data_dirs()
    is named for gamescope or has gamescope in 'DesktopNames'. Unreadable folders and files
    count as nothing found."""
    for data_dir in session_data_dirs(environ):
        for sub_name in ('wayland-sessions', 'xsessions'):
            sessions_dir = os.path.join(data_dir, sub_name)
            try:
                file_names = sorted(os.listdir(sessions_dir))[:SESSION_FILES_LIMIT]
            except (OSError, ValueError):
                continue
            for file_name in file_names:
                if not file_name.endswith('.desktop'):
                    continue
                if names_gamescope(file_name):
                    return True
                try:
                    with open(os.path.join(sessions_dir, file_name), 'rb') as session_file:
                        file_bytes = session_file.read(OUTPUT_LIMIT)
                except OSError:
                    continue
                for line in file_bytes.decode('utf-8', errors='replace').split('\n'):
                    key, equal_sign, value = line.partition('=')
                    if equal_sign and key.strip() == 'DesktopNames' and names_gamescope(value):
                        return True
    return False


###########################  DECISIONS  ###############################

def classify(session, running_units, env_name, traces_found) -> 'tuple[str, str]':
    """(verdict, reason) from the facts:

      session           read_display_session(): a dict, {} (no display session) or None
      running_units     read_running_units(): a list or None
      env_name          the desktop name of the environment to check ('' when none)
      traces_found      a callable giving True/False/None for "the system has gamescope
                        sessions installed"; called only when the other facts do not
                        decide, so a desktop session costs no file scan

    The session's Desktop decides when it is set (and the session is not closing). Without
    it: a running 'gamescope-session*' unit says gamescope; an environment naming gamescope
    says undetermined; a readable session with an environment naming another desktop says
    desktop (a session started from a TTY has no Desktop); installed traces say
    undetermined; nothing at all says desktop, as before."""
    usable = isinstance(session, dict) and session.get('State', '') != 'closing'
    session_id = session.get('Id', '') if isinstance(session, dict) else ''
    desktop = session.get('Desktop', '') if usable else ''
    if desktop:
        if names_gamescope(desktop):
            return VERDICT_GAMESCOPE, (f"session '{_printable(session_id)}' is a gamescope "
                                       f"session (desktop '{_printable(desktop)}')")
        return VERDICT_DESKTOP, (f"session '{_printable(session_id)}' is a desktop session "
                                 f"(desktop '{_printable(desktop)}')")
    if session is None:
        session_words = 'logind could not be asked about the display session'
    elif not session:
        session_words = 'logind names no display session'
    elif not usable:
        session_words = f"display session '{_printable(session_id)}' is closing"
    else:
        session_words = f"display session '{_printable(session_id)}' has no desktop name"
    if running_units:
        unit_name, unit_state = running_units[0]
        return VERDICT_GAMESCOPE, (f"{session_words}, and user unit '{_printable(unit_name)}' "
                                   f"is '{_printable(unit_state)}'")
    if names_gamescope(env_name):
        return VERDICT_UNDETERMINED, (f"{session_words}, and the environment names desktop "
                                      f"'{_printable(env_name)}'")
    if usable and session and env_name:
        return VERDICT_DESKTOP, (f"{session_words}; the environment names desktop "
                                 f"'{_printable(env_name)}'")
    if traces_found():
        return VERDICT_UNDETERMINED, (f"{session_words}, and this system has gamescope "
                                      f"sessions installed")
    return VERDICT_DESKTOP, f"{session_words}; no gamescope session found on this system"


def installed_traces(environ=None) -> 'bool':
    """True when this system has gamescope sessions installed (unit files or session
    files)."""
    return bool(unit_file_traces()) or session_file_traces(environ)


def session_verdict(env_name) -> 'tuple[str, str, str]':
    """(verdict, reason, display session id or '') from the live system, with 'env_name' as
    the environment's desktop name."""
    session = read_display_session()
    running_units = None
    if not (isinstance(session, dict) and session.get('Desktop')
            and session.get('State') != 'closing'):
        running_units = read_running_units()
    verdict, reason = classify(session, running_units, env_name, installed_traces)
    session_id = session.get('Id', '') if isinstance(session, dict) else ''
    return verdict, reason, session_id


def start_allowed(verdict, env_name) -> 'tuple[bool, str]':
    """(may Toshy start, why not) for a verdict and the desktop name of the environment it
    would start with."""
    if verdict == VERDICT_GAMESCOPE:
        return False, 'this is a gamescope session (Game Mode)'
    if verdict != VERDICT_DESKTOP:
        return False, ('the session could not be identified on a system with gamescope '
                       'sessions')
    if names_gamescope(env_name):
        return False, (f"the environment this service was started with still names desktop "
                       f"'{_printable(env_name)}' from a gamescope session (the desktop has "
                       f"not yet given the user manager its own)")
    return True, ''


def read_session_desktop(session_id) -> 'str | None':
    """The 'Desktop' of logind session 'session_id' ('' when it has none), or None when the
    id is not a session id, or logind cannot be asked or answers in an unexpected shape."""
    if not _valid_session_id(session_id):
        return None
    props = parse_properties(run_command(['loginctl', 'show-session', session_id,
                                          '-p', 'Id', '-p', 'Desktop']), ('Id', 'Desktop'))
    if props is None or props.get('Id') != session_id:
        return None
    return props.get('Desktop', '')


#############################  COMMANDS  ##############################

def main(args=None) -> 'int':
    args = sys.argv[1:] if args is None else args
    command = args[0] if args else ''
    if command == 'check-start' and len(args) == 1:
        env_name = env_desktop_name(os.environ)
        verdict, reason, _ = session_verdict(env_name)
        allowed, why_not = start_allowed(verdict, env_name)
        if allowed:
            print(f'Session check: {reason}.')
            return 0
        print(f'Session check: Toshy does not start now, because {why_not}: {reason}. '
              f'{LATER_START_WORDS}.')
        return GAMESCOPE_EXIT_STATUS
    if command == 'session-kind' and len(args) == 1:
        verdict, reason, _ = session_verdict(env_desktop_name(os.environ))
        print(f'Session check: {reason}.')
        if verdict == VERDICT_GAMESCOPE:
            return GAMESCOPE_EXIT_STATUS
        return 0 if verdict == VERDICT_DESKTOP else 1
    if command == 'session-desktop' and len(args) == 2:
        desktop = read_session_desktop(args[1])
        if desktop is None:
            print(f"Session check: logind could not be asked about session "
                  f"'{_printable(args[1])}'.")
            return 2
        kind = 'a gamescope' if names_gamescope(desktop) else 'not a gamescope'
        print(f"Session check: session '{_printable(args[1])}' is {kind} session (desktop "
              f"'{_printable(desktop)}').")
        return 0 if names_gamescope(desktop) else 1
    print(f"Session check: unknown command '{_printable(' '.join(args))}'. Commands: "
          f"check-start, session-kind, session-desktop ID.")
    return 2


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    try:
        sys.exit(main())
    except Exception as unexpected:     # never a traceback in a service log; status 2
        print(f'Session check failed: {_printable(repr(unexpected))}')
        sys.exit(2)

# End of file #
