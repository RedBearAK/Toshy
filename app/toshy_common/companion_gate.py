#!/usr/bin/env python3
__version__ = '20261229'

# The start gate of the window context D-Bus services ("companions": COSMIC, KWin, Polo,
# wlroots). Each companion asks here whether to start, to exit because the session is another
# desktop's, or to exit because the session is not far enough along yet to tell.
#
# Why: at login the systemd user manager gets the session's environment in steps (COSMIC:
# 'XDG_SESSION_TYPE=tty' with the desktop name first, the display variables later, then
# 'wayland'). A companion started between two steps used to exit with status 0, which
# 'Restart=on-failure' does not restart, so the keymapper waited for its bus name for the
# whole session. Now an exit that rests on missing information uses TOO_EARLY_EXIT_STATUS,
# and systemd starts the companion again.
#
# The gate uses the session type, desktop and window manager as 'env_context' resolves them
# (the same detection as before, process-list fallback included) and each companion's own
# rule. "Not mine" stays a clean exit 0 only when it rests on positive information: an X11
# session, a desktop name or an identified window manager that is another one, or a Wayland
# display that is up (its socket is there) in a session where neither a desktop nor a window
# manager is identified: a compositor that the detection does not know (weston, cage, dwl),
# which is not the COSMIC, KWin or Polo companion's session. Without that rule those three
# exited "too early" and were started again until their start limit.

import io
import os
import sys
import stat
import contextlib

from toshy_common.env_context import NONE_DETECTED, OwnProcessSnapshot, window_mgr_identified
# The status of a companion that found the session not ready yet. The units restart on any
# failure except 79, so systemd starts the companion again after 'RestartSec'.
from toshy_common.exit_statuses import TOO_EARLY_EXIT_STATUS


VERDICT_START               = 'start'
VERDICT_NOT_MINE            = 'not_mine'
VERDICT_TOO_EARLY           = 'too_early'

RESOLVED_SESSION_TYPES      = ('x11', 'wayland')


class CompanionRule:
    """What a companion needs: its name for messages, the resolved field its existing gate
    checks ('DESKTOP_ENV', 'WINDOW_MGR', or None when a Wayland session is enough), the values
    of that field that mean "mine", and the desktops and window managers that are its own (a
    session that names one of these but is not "mine" yet is not positively another one)."""

    __slots__ = ('label', 'gate_field', 'mine_values', 'own_desktops', 'own_window_mgrs')

    def __init__(self, label, gate_field, mine_values, own_desktops, own_window_mgrs):
        self.label              = label
        self.gate_field         = gate_field
        self.mine_values        = frozenset(mine_values)
        self.own_desktops       = frozenset(own_desktops)
        self.own_window_mgrs    = frozenset(own_window_mgrs)


# The gates as the services had them: COSMIC on the desktop name, KWin and Polo on the window
# manager process, wlroots on the session type alone (it finds out from the compositor).
# KWin's own desktops are the ones 'env_context' knows to run 'kwin_wayland' ('kde', 'lxqt').
COMPANION_RULES = {
    'cosmic':   CompanionRule('COSMIC', 'DESKTOP_ENV', ('cosmic',), ('cosmic',), ('cosmic-comp',)),
    'kwin':     CompanionRule('kwin_wayland', 'WINDOW_MGR', ('kwin_wayland',), ('kde', 'lxqt'),
                                ('kwin_wayland',)),
    'polo':     CompanionRule('Polo', 'WINDOW_MGR', ('polo',), ('mate',), ('polo',)),
    'wlroots':  CompanionRule('wlroots', None, (), (), ()),
}


class CompanionVerdict:
    """The gate's answer: 'kind' is one of the VERDICT_* words, 'reason' says why in words
    for a log line (values in single quotes)."""

    __slots__ = ('kind', 'reason')

    def __init__(self, kind, reason):
        self.kind       = kind
        self.reason     = reason

    def __repr__(self):
        return f'CompanionVerdict({self.kind!r}, {self.reason!r})'


def quoted(value, max_len=120) -> "str":
    """'value' as text in single quotes for a log line: None and non-strings as their str(),
    control characters escaped (a value cannot break the journal line), cut at 'max_len'."""
    text = value if isinstance(value, str) else str(value)
    if len(text) > max_len:
        text = text[:max_len] + '...'
    safe_text = ''.join(char if char.isprintable() else repr(char)[1:-1] for char in text)
    return f"'{safe_text}'"


def _resolved_word(value) -> "str":
    """A resolved value as a lower-case word, '' for anything that is not a string."""
    return value.strip().casefold() if isinstance(value, str) else ''


def _desktop_identified(desktop_env) -> "bool":
    word = _resolved_word(desktop_env)
    return bool(word) and word != NONE_DETECTED


# The characters a session value may have for the session environment gate's script
# ('scripts/tshysvc-session-env'), which refuses any other value, and its length limit. The
# socket check below takes the same values, so the two agree on whether a display is up.
SAFE_VALUE_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
                             '_.:/@+,-')
SAFE_VALUE_MAX_LEN = 200


def wayland_display_up(environ=None) -> "bool":
    """Whether the Wayland display that 'WAYLAND_DISPLAY' names is up: its socket exists, is a
    socket (not a link, not a '.lock' file) and belongs to this user. A relative name is looked
    up in 'XDG_RUNTIME_DIR' (an absolute folder), an absolute one as it is; a relative name
    with a slash or without an absolute runtime folder, a value the gate's script refuses (a
    character outside SAFE_VALUE_CHARS, over SAFE_VALUE_MAX_LEN), an unset or empty variable,
    or anything that cannot be read is False, as in the gate's script."""
    try:
        environ = os.environ if environ is None else environ
        display_name = environ.get('WAYLAND_DISPLAY') or ''
        if not isinstance(display_name, str) or not display_name.strip():
            return False
        if len(display_name) > SAFE_VALUE_MAX_LEN \
                or any(char not in SAFE_VALUE_CHARS for char in display_name):
            return False
        if display_name.endswith('.lock'):
            return False
        if display_name.startswith('/'):
            socket_path = display_name
        else:
            runtime_dir = environ.get('XDG_RUNTIME_DIR') or ''
            if '/' in display_name or not isinstance(runtime_dir, str) \
                    or not runtime_dir.startswith('/'):
                return False
            socket_path = os.path.join(runtime_dir, display_name)
        socket_stat = os.lstat(socket_path)
        return stat.S_ISSOCK(socket_stat.st_mode) and socket_stat.st_uid == os.getuid()
    except Exception:
        return False


def companion_verdict(companion, env_ctx, display_up=False) -> "CompanionVerdict":
    """Whether the companion 'companion' (a COMPANION_RULES key) starts, exits as not its
    session, or exits as too early, from the resolved 'env_ctx' (an EnvironmentContext or
    anything with SESSION_TYPE, DESKTOP_ENV and WINDOW_MGR) and 'display_up' (True only when
    the Wayland display's socket is there; see wayland_display_up()). Never raises for odd
    values: an unknown companion or a missing context is "too early", the side that gets
    another try."""
    rule = COMPANION_RULES.get(companion)
    if rule is None:
        return CompanionVerdict(VERDICT_TOO_EARLY, f"unknown companion {quoted(companion)}")
    session_type    = getattr(env_ctx, 'SESSION_TYPE', None)
    desktop_env     = getattr(env_ctx, 'DESKTOP_ENV', None)
    window_mgr      = getattr(env_ctx, 'WINDOW_MGR', None)
    session_word    = _resolved_word(session_type)

    if session_word not in RESOLVED_SESSION_TYPES:
        return CompanionVerdict(VERDICT_TOO_EARLY,
                                f"the session type resolved to {quoted(session_type)}, "
                                f"not 'x11' or 'wayland'")
    if session_word != 'wayland':
        return CompanionVerdict(VERDICT_NOT_MINE, f"the session type is {quoted(session_type)}")
    if rule.gate_field is None:
        return CompanionVerdict(VERDICT_START, "the session type is 'wayland'")

    gate_value = getattr(env_ctx, rule.gate_field, None)
    if _resolved_word(gate_value) in rule.mine_values:
        return CompanionVerdict(VERDICT_START, f"{rule.gate_field} is {quoted(gate_value)}")
    if _desktop_identified(desktop_env) and _resolved_word(desktop_env) not in rule.own_desktops:
        return CompanionVerdict(VERDICT_NOT_MINE, f"the desktop is {quoted(desktop_env)}")
    if window_mgr_identified(window_mgr) and _resolved_word(window_mgr) not in rule.own_window_mgrs:
        return CompanionVerdict(VERDICT_NOT_MINE, f"the window manager is {quoted(window_mgr)}")
    if display_up is True and not _desktop_identified(desktop_env) \
            and not window_mgr_identified(window_mgr):
        return CompanionVerdict(VERDICT_NOT_MINE,
                                f"the Wayland display is up, but neither a desktop "
                                f"({quoted(desktop_env)}) nor a window manager "
                                f"({quoted(window_mgr)}) is identified: a compositor the "
                                f"detection does not know, not a {rule.label} session")
    return CompanionVerdict(VERDICT_TOO_EARLY,
                            f"desktop {quoted(desktop_env)} and window manager "
                            f"{quoted(window_mgr)} do not tell yet whether this is a "
                            f"{rule.label} session")


# Process names of compositors and display servers, for the evidence only (never for the
# verdict). Compared whole and ignoring case with this user's processes.
KNOWN_COMPOSITOR_NAMES = (
    'cosmic-comp', 'kwin_wayland', 'kwin_x11', 'gnome-shell', 'mutter', 'sway', 'Hyprland',
    'labwc', 'wayfire', 'river', 'niri', 'polo', 'miriway-shell', 'miracle-wm', 'treeland',
    'cwc', 'driftwm', 'kylin-wlcom', 'mango', 'phoc', 'pinnacle', 'scroll', 'somewm',
    'cutefish-compos',      # 'cutefish-compositor', as the kernel cuts it
    'gamescope', 'Xwayland', 'Xorg',
)

# Where X servers put their sockets. A module attribute so tests can point it elsewhere.
X11_SOCKET_DIR = '/tmp/.X11-unix'


class SessionEvidence:
    """What else shows whether a graphical session is up or arriving, independent of the
    resolved values: the raw session variables, the Wayland sockets in 'XDG_RUNTIME_DIR', the
    X sockets, and this user's compositor processes. A tuple of names, or None for "unknown"
    (the folder or process list could not be read)."""

    __slots__ = ('session_type_var', 'wayland_display_var', 'display_var', 'desktop_var',
                    'wayland_sockets', 'x_sockets', 'compositors')

    def __init__(self, **values):
        for name in self.__slots__:
            setattr(self, name, values.get(name))

    def __repr__(self):
        fields = ', '.join(f'{name}={getattr(self, name)!r}' for name in self.__slots__)
        return f'SessionEvidence({fields})'

    def describe(self) -> "str":
        """The evidence as one stretch of text, each value in single quotes."""
        def names_text(names):
            if names is None:
                return 'unknown'
            return ', '.join(quoted(name) for name in names) if names else 'none'
        return (f"XDG_SESSION_TYPE={quoted(self.session_type_var)}, "
                f"WAYLAND_DISPLAY={quoted(self.wayland_display_var)}, "
                f"DISPLAY={quoted(self.display_var)}, "
                f"desktop variable={quoted(self.desktop_var)}; "
                f"Wayland sockets: {names_text(self.wayland_sockets)}; "
                f"X sockets: {names_text(self.x_sockets)}; "
                f"compositor processes: {names_text(self.compositors)}")


def _socket_names(folder, prefix, require_socket):
    """Sorted names in 'folder' that start with 'prefix' (and are sockets, when
    'require_socket'), or None when 'folder' is not given or cannot be listed."""
    if not folder:
        return None
    try:
        entries = list(os.scandir(folder))
    except (OSError, ValueError, TypeError):
        return None
    names = []
    for entry in entries:
        if not entry.name.startswith(prefix) or entry.name.endswith('.lock'):
            continue
        if require_socket:
            try:
                if not stat.S_ISSOCK(entry.stat(follow_symlinks=False).st_mode):
                    continue
            except OSError:
                continue
        names.append(entry.name)
    return tuple(sorted(names))


def _compositor_names(proc_root):
    """The KNOWN_COMPOSITOR_NAMES this user runs, or None when the process list cannot be read.
    The process list's own complaint is held back: "unknown" in the one line says it."""
    with contextlib.redirect_stdout(io.StringIO()):
        snapshot = OwnProcessSnapshot.take(proc_root)
    if snapshot is None:
        return None
    return tuple(name for name in KNOWN_COMPOSITOR_NAMES
                    if snapshot.has_name([name], ignore_case=True))


def gather_session_evidence(environ=None, proc_root=None) -> "SessionEvidence":
    """The SessionEvidence for 'environ' (os.environ by default). Never raises: a part that
    fails is None ("unknown"), and if building the record itself fails, every part is."""
    try:
        environ = os.environ if environ is None else environ
        desktop_var = (environ.get('XDG_CURRENT_DESKTOP') or environ.get('XDG_SESSION_DESKTOP')
                        or environ.get('DESKTOP_SESSION') or '')
        try:
            wayland_sockets = _socket_names(environ.get('XDG_RUNTIME_DIR'), 'wayland-', True)
        except Exception:
            wayland_sockets = None
        try:
            x_sockets = _socket_names(X11_SOCKET_DIR, 'X', False)
            if x_sockets is None and not os.path.lexists(X11_SOCKET_DIR):
                x_sockets = ()          # no X server has run since boot
        except Exception:
            x_sockets = None
        try:
            compositors = _compositor_names(proc_root)
        except Exception:
            compositors = None
        return SessionEvidence(session_type_var=environ.get('XDG_SESSION_TYPE') or '',
                                wayland_display_var=environ.get('WAYLAND_DISPLAY') or '',
                                display_var=environ.get('DISPLAY') or '',
                                desktop_var=desktop_var, wayland_sockets=wayland_sockets,
                                x_sockets=x_sockets, compositors=compositors)
    except Exception:
        return SessionEvidence()


# The end of a "too early" line from a start by systemd: the session environment gate
# ('toshy-session-env.service') runs before the companion units and lets them through at once
# on a full ready, or on purpose after a soft or weak ready, when the values stopped changing
# but are not complete. The line says that it fired after that, and counts as evidence
# ("canary") of how often this exit still catches something, for a later release that may
# remove it. A start without systemd (by hand, or on a system without it) has no gate
# in front of it, so its line has no canary.
TOO_EARLY_CANARY = ("Toshy start canary: the companion start gate's too-early exit fired after "
                    "the session environment gate let the services through.")


def too_early_line(log_prefix, reason, evidence=None, environ=None) -> "str":
    """The one log line of a "too early" exit: the reason, the evidence, the exit status and
    what happens next (systemd starts a unit's service again; started by hand, nobody does)."""
    environ = os.environ if environ is None else environ
    if evidence is None:
        evidence = gather_session_evidence(environ)
    if environ.get('INVOCATION_ID'):
        next_step = 'systemd will start the service again'
        canary = f' {TOO_EARLY_CANARY}'
    else:
        next_step = 'start it again once the desktop session is up'
        canary = ''
    return (f"{log_prefix}: Too early to start: {reason}. Seen: {evidence.describe()}. "
            f"Exiting with status {TOO_EARLY_EXIT_STATUS}; {next_step}.{canary}")


def exit_too_early(log_fn, log_prefix, reason, evidence=None, environ=None):
    """Log the one "too early" line with 'log_fn' and exit with TOO_EARLY_EXIT_STATUS."""
    log_fn(too_early_line(log_prefix, reason, evidence, environ))
    sys.exit(TOO_EARLY_EXIT_STATUS)


def gate_companion(companion, detect_fn, log_fn, log_prefix):
    """Run 'detect_fn' (detect_environment) and return '(verdict, env_ctx)' for a start or a
    "not mine" verdict; the caller handles "not mine" with its own message. A "too early"
    verdict logs one line and exits here with TOO_EARLY_EXIT_STATUS. What detection prints is
    held back until the verdict: it is printed as before for a start or "not mine", and left
    out for "too early" (that line carries the evidence), so a companion that systemd starts
    again and again logs one line per try. If detection raises, its output is printed and the
    exception goes on, as before."""
    held_output = io.StringIO()
    try:
        with contextlib.redirect_stdout(held_output):
            env_ctx = detect_fn()
    except BaseException:
        sys.stdout.write(held_output.getvalue())
        sys.stdout.flush()
        raise
    verdict = companion_verdict(companion, env_ctx, display_up=wayland_display_up())
    if verdict.kind == VERDICT_TOO_EARLY:
        exit_too_early(log_fn, log_prefix, verdict.reason)
    sys.stdout.write(held_output.getvalue())
    sys.stdout.flush()
    return verdict, env_ctx

# End of file #
