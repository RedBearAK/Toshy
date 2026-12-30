"""Which windows the Wayland compositor tells Toshy about.

toshy_common/window_check.py

The 'toshy-window-check' command. It says which session this is and which window protocols the
compositor offers, whether Toshy can see the focused window with them, and then shows the app ID
and title of the focused window as they change. Where the compositor offers no such protocol, the
window comes from where the keymapper gets it, if 'window_check_sources.py' has a way to ask there.
It only reads: no service is started, and no window is changed.

The protocol modules are the ones of Toshy's COSMIC service, whose folder has those of all three
protocols. The D-Bus services themselves cannot be imported (they connect and start on import),
so 'WindowTracker' keeps the same rules as their event handlers in a shorter form.
"""
__version__ = '20261229'

import os
import sys
import time
import select
import signal
import socket
import struct
import argparse

from toshy_common import cutefish_keyboard, gnome_own_extension
from toshy_common.env_context import (OWN_SESSION_NO_DISPLAY, detect_environment, detect_own_session,
                                        is_gamescope_env, window_mgr_identified)
from toshy_common.window_check_sources import window_source
from toshy_common.wayland_string_decoding import check_and_fix_string_decoding, text_or_placeholder

TOSHY_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOLS_PARENT_DIR = os.path.join(TOSHY_DIR, 'cosmic-dbus-service')

WLR_MANAGER = 'zwlr_foreign_toplevel_manager_v1'
COSMIC_INFO = 'zcosmic_toplevel_info_v1'
EXT_LIST = 'ext_foreign_toplevel_list_v1'
WINDOW_PROTOCOLS = (WLR_MANAGER, COSMIC_INFO, EXT_LIST)

# Exit statuses. A normal end is 0, also when Ctrl+C ends the live view.
NO_METHOD_STATUS = 1            # Toshy cannot see the focused window in this session
CANNOT_CHECK_STATUS = 2         # no compositor to ask, or it stopped answering (argparse: wrong option)
INTERRUPTED_STATUS = 130        # Ctrl+C before the answer was complete

ANSWER_LIMIT_SECS = 10          # the longest wait for one answer of the compositor
ANSWER_NOTICE_SECS = 1          # a longer wait says what it waits for
SETTLE_SECS = 0.2               # COSMIC sends a window's state a moment after the window, and takes the
                                # focus from one window a moment before it gives it to the next
ASK_PAUSE_SECS = 0.5            # between two questions to a source that does not tell of changes

# The keymapper's window context classes, and how each one gets the focused window
WLROOTS_METHOD = 'Wl_Wlroots_WindowContext'
COSMIC_METHOD = 'Wl_COSMIC_WindowContext'
GNOME_METHOD = 'Wl_GNOME_WindowContext'
METHOD_DESCRIPTIONS = {
    WLROOTS_METHOD:                 "its 'wlroots' method",
    COSMIC_METHOD:                  "its COSMIC D-Bus service",
    'Wl_KWin_WindowContext':        "its KWin script and D-Bus service",
    GNOME_METHOD:                   'a GNOME Shell extension',
    'Wl_Cinnamon_WindowContext':    "its Cinnamon extension",
    'Wl_Pantheon_WindowContext':    "the D-Bus interface of Pantheon's window manager",
    'Wl_Polo_WindowContext':        "its Polo D-Bus service",
    'Wl_Cutefish_WindowContext':    "the debug service of Cutefish's compositor",
    'Wl_sway_WindowContext':        "sway's own IPC interface",
    'Wl_Hyprland_WindowContext':    "Hyprland's own IPC interface",
}
NO_DISPLAY_TEXT = ("'WAYLAND_DISPLAY' is not set here, so there is no Wayland compositor to ask.\n"
                    "Run this command in a terminal window of the desktop session, not over ssh\n"
                    "or on a text console.")
NO_LIST_TEXT = ("'--list' cannot list the windows in this session: only the focused window is known here,\n"
                "and 'toshy-window-check' without '--list' shows that one.")
PRIVACY_TEXT = "Full window titles follow. Please look through them before you post them in a public issue."
DIALOG_HINT = ("While Toshy is running, Shift+Option+Cmd+I,I (double-tap the 'I') shows the class and\n"
                "title of the focused window.")

STATE_ACTIVATED = 2             # the same numbers in the wlroots and the COSMIC protocol
STATE_NAMES = ('maximized', 'minimized', 'focused', 'fullscreen', 'sticky')


class CannotCheck(Exception):
    """The compositor cannot be asked (any more); the text says why."""


class StopAsked(Exception):
    """Ctrl+C, or a request to terminate."""


def visible(text) -> 'str':
    """The text in quotes, unchanged but for characters that a terminal would not show as they are
    (control and format characters, other spaces than the usual one), which are escaped."""
    if text is None:
        return '(none)'
    shown = ''.join(char if char.isprintable() else char.encode('unicode_escape').decode('ascii')
                    for char in text)
    return f"'{shown}'"


# ---- the report on the session ----

def keymapper_class(session_type, window_mgr) -> 'type | None':
    """The keymapper's window context class for this session, None if it has none. On X11 there is
    one for all window managers."""
    from xwaykeyz.lib.window_context import WindowContextProviderInterface
    environment = (session_type, None if session_type == 'x11' else window_mgr)
    return WindowContextProviderInterface._environment_registry.get(environment)


def keymapper_method(window_mgr) -> 'str | None':
    """Name of the keymapper's class for this window manager on Wayland, None if it has none."""
    provider_class = keymapper_class('wayland', window_mgr)
    return provider_class.__name__ if provider_class else None


def usable_protocol(offers, method=None) -> 'str | None':
    """The offered protocol that tells which window is focused, None if there is none. 'offers' is
    {interface name: version}. 'ext_foreign_toplevel_list_v1' alone only lists the windows."""
    cosmic_works = offers.get(COSMIC_INFO) == 1 or (COSMIC_INFO in offers and EXT_LIST in offers)
    if cosmic_works and (method == COSMIC_METHOD or WLR_MANAGER not in offers):
        return COSMIC_INFO
    return WLR_MANAGER if WLR_MANAGER in offers else None


def settings_advice(env_ctx) -> 'str':
    """How to select the 'wlroots' method in the config for a compositor Toshy does not know."""
    name = next((name for name in (env_ctx.WINDOW_MGR, env_ctx.DESKTOP_ENV)
                    if window_mgr_identified(name)), None)
    either = 'either of these settings' if name else 'this setting'
    lines = [f"To use it, change {either} in the 'env_overrides' slice of the config file",
             "('~/.config/toshy/toshy_config.py'), then run 'toshy-services-restart':", ""]
    if name:
        lines += [f"  wlroots_compositors = [ '{name}', ]", "or"]
    lines += ["  OVERRIDE_WINDOW_MGR = 'wlroots'", "",
              "(This command does not read the config file. If that is already set, nothing more is needed here.)", "",
              "If Toshy then works, please open an issue that names the compositor and its version."]
    return '\n'.join(lines)


def verdict(env_ctx, offers, method) -> 'tuple[str, int]':
    """(text, exit status): can Toshy see the focused window on this Wayland compositor."""
    protocol = usable_protocol(offers, method)
    how = METHOD_DESCRIPTIONS.get(method, 'a method of its own')
    if method is None:
        if WLR_MANAGER in offers:
            return ("Toshy's 'wlroots' method can work here, but Toshy does not know this compositor.\n"
                    + settings_advice(env_ctx)), 0
        return (f"Toshy does not know this compositor, and its 'wlroots' method cannot work here,\n"
                f"because the compositor does not offer '{WLR_MANAGER}'.\n"
                f"Toshy cannot tell which window has the focus in this session."), NO_METHOD_STATUS
    needed = {WLROOTS_METHOD: WLR_MANAGER, COSMIC_METHOD: COSMIC_INFO}.get(method)
    if needed and protocol != needed:
        return (f"Toshy knows this compositor and uses {how}, but the compositor does not\n"
                f"offer the protocol for it, so Toshy cannot tell which window has the focus."), NO_METHOD_STATUS
    text = f"Toshy knows this compositor and uses {how}. No setting is needed."
    if not needed and WLR_MANAGER in offers:
        text += "\nThe 'wlroots' method would work here too."
    return text, 0


def protocol_table(offers) -> 'str':
    lines = ["Window protocols the compositor offers to ordinary programs:"]
    for name in WINDOW_PROTOCOLS:
        lines.append(f"  {name:<34}{'version ' + str(offers[name]) if name in offers else 'not offered'}")
    if usable_protocol(offers) is None and EXT_LIST in offers:
        lines.append(f"('{EXT_LIST}' lists windows, but not which one has the focus.)")
    return '\n'.join(lines)


# ---- the windows ----

class Window:
    def __init__(self):
        self.app_id = None
        self.title = None
        self.states = ()
        self.state_handle = None        # COSMIC version 2: the second object, which has the state

    def state_text(self) -> 'str':
        return ', '.join(STATE_NAMES[state] if state < len(STATE_NAMES) else f'state {state}'
                            for state in self.states) or '-'


class WindowTracker:
    """The open windows and the focused one, from the events of a toplevel protocol. The rules are
    those of the D-Bus services: the last window that got the 'activated' state is the focused
    one until it loses that state or is closed, and a closed window is never the focused one."""

    def __init__(self, get_state_handle=None):
        self.windows = {}
        self.focused_handle = None
        self.finished = False
        self._manager = None
        self._get_state_handle = get_state_handle

    def follow(self, manager):
        # Kept, because pywayland does not: a manager that is garbage collected sends no new windows
        self._manager = manager
        manager.dispatcher['toplevel'] = self.on_toplevel
        manager.dispatcher['finished'] = self.on_finished

    def focused(self) -> 'Window | None':
        return self.windows.get(self.focused_handle)

    def on_finished(self, _manager):
        self.finished = True

    def on_toplevel(self, _manager, handle):
        window = self.windows[handle] = Window()
        handle.dispatcher['title'] = self.on_title
        handle.dispatcher['app_id'] = self.on_app_id
        handle.dispatcher['closed'] = self.on_closed
        state_source = handle
        if self._get_state_handle is not None:
            state_source = window.state_handle = self._get_state_handle(handle)
        state_source.dispatcher['state'] = lambda _source, states: self.on_state(handle, states)

    def on_title(self, handle, title):
        if handle in self.windows:
            self.windows[handle].title = text_or_placeholder(title, None)

    def on_app_id(self, handle, app_id):
        if handle in self.windows:
            self.windows[handle].app_id = text_or_placeholder(app_id, None)

    def on_state(self, handle, states):
        """'states' is an array of 32-bit numbers, as bytes."""
        states = states if isinstance(states, bytes) else b''
        count = len(states) // 4
        numbers = struct.unpack(f'{count}I', states[:count * 4])
        window = self.windows.get(handle)
        if window is not None:
            window.states = numbers
        if STATE_ACTIVATED in numbers:
            self.focused_handle = handle if window is not None else None
        elif handle == self.focused_handle:
            self.focused_handle = None

    def on_closed(self, handle):
        window = self.windows.pop(handle, None)
        if handle == self.focused_handle:
            self.focused_handle = None
        if window is None:
            return
        # The protocols ask for this, so that the compositor can free its side
        for closed_handle in (window.state_handle, handle):
            if closed_handle is not None:
                closed_handle.destroy()


# ---- the compositor ----

def too_old_for_windows(pywayland_version) -> 'bool':
    """True for a pywayland before 0.4.18: it drops the event that announces a window."""
    try:
        return tuple(int(part) for part in pywayland_version.split('.')[:3]) < (0, 4, 18)
    except ValueError:
        return False        # a version that cannot be read is given a try


def wayland_socket_path() -> 'str':
    """The compositor's socket, from the variables that the session sets."""
    name = os.environ.get('WAYLAND_DISPLAY')
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR')
    if not name:
        raise CannotCheck(NO_DISPLAY_TEXT)
    if os.path.isabs(name):
        return name
    if not runtime_dir:
        raise CannotCheck("'XDG_RUNTIME_DIR' is not set, so the compositor's socket cannot be found.")
    return os.path.join(runtime_dir, name)


class Compositor:
    """A connection of our own to the compositor. Every wait has a limit or ends with Ctrl+C.

    The signal handlers only note the signal and wake the wait: an exception raised by a handler
    while pywayland runs an event callback would be printed and lost."""

    def __init__(self, socket_path):
        self.socket_path = socket_path
        self.display = None
        self.registry = None
        self.globals = {}               # {interface name: (number, version)}
        self._stop_asked = False
        self._wake_reader, self._wake_writer = socket.socketpair()
        self._wake_writer.setblocking(False)

    def _note_stop(self, _signum, _frame):
        self._stop_asked = True

    def connect(self):
        from pywayland.client import Display

        signal.set_wakeup_fd(self._wake_writer.fileno())
        signal.signal(signal.SIGINT, self._note_stop)
        signal.signal(signal.SIGTERM, self._note_stop)

        # Connected here, not by the Wayland library: that says only that it failed, and has no limit
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.settimeout(ANSWER_LIMIT_SECS)
            connection.connect(self.socket_path)
            connection.settimeout(None)
        except OSError as connect_err:
            connection.close()
            raise CannotCheck(f"Cannot connect to the Wayland compositor at '{self.socket_path}': "
                                f"{connect_err}") from None
        display = Display(connection.detach())      # it owns the socket from here on
        display.connect()
        self.display = display
        self.registry = display.get_registry()
        self.registry.dispatcher['global'] = self._on_global
        self.wait_for_answer()

    def _on_global(self, _registry, number, interface, version):
        self.globals.setdefault(interface, (number, version))

    def bind(self, interface_class):
        """Bind a global that was offered, at no more than the version our module knows."""
        number, version = self.globals[interface_class.name]
        return self.registry.bind(number, interface_class, min(version, interface_class.version))

    def handle_events(self, limit=None):
        """Wait up to 'limit' seconds (None: no limit) for events, and handle them."""
        try:
            self.display.flush()
            readable = select.select([self.display.get_fd(), self._wake_reader], [], [], limit)[0]
            if self._stop_asked:
                raise StopAsked()
            if self.display.get_fd() in readable:
                self.display.read()
                self.display.dispatch()
        except (OSError, RuntimeError):     # what pywayland raises when the connection is gone
            raise CannotCheck('The compositor closed the connection.') from None

    def wait_for_answer(self):
        """Wait until the compositor has handled everything sent so far."""
        answers = []
        callback = self.display.sync()
        callback.dispatcher['done'] = lambda *_args: answers.append(True)
        start = time.monotonic()
        noticed = False
        while not answers:
            waited = time.monotonic() - start
            if waited >= ANSWER_LIMIT_SECS:
                raise CannotCheck(f"The compositor at '{self.socket_path}' did not answer within "
                                    f"{ANSWER_LIMIT_SECS} seconds.")
            if waited >= ANSWER_NOTICE_SECS and not noticed:
                noticed = True
                print(f"Waiting for the compositor at '{self.socket_path}' to answer "
                        f"(up to {ANSWER_LIMIT_SECS} seconds)...", flush=True)
            self.handle_events((ANSWER_LIMIT_SECS if noticed else ANSWER_NOTICE_SECS) - waited)

    def settle(self):
        """Handle what comes in the next moment, for events that belong together."""
        settled_at = time.monotonic() + SETTLE_SECS
        while time.monotonic() < settled_at:
            self.handle_events(max(0, settled_at - time.monotonic()))

    def track_windows(self, protocol) -> 'WindowTracker':
        """Start following the windows with 'protocol' (from usable_protocol())."""
        if PROTOCOLS_PARENT_DIR not in sys.path:
            sys.path.insert(0, PROTOCOLS_PARENT_DIR)
        if protocol == WLR_MANAGER:
            from protocols.wlr_foreign_toplevel_management_unstable_v1 import ZwlrForeignToplevelManagerV1
            tracker = WindowTracker()
            tracker.follow(self.bind(ZwlrForeignToplevelManagerV1))
        else:
            from protocols.cosmic_toplevel_info_unstable_v1 import ZcosmicToplevelInfoV1
            from protocols.ext_foreign_toplevel_list_v1 import ExtForeignToplevelListV1
            cosmic_info = self.bind(ZcosmicToplevelInfoV1)
            if self.globals[COSMIC_INFO][1] == 1:
                tracker = WindowTracker()
                tracker.follow(cosmic_info)
            else:
                tracker = WindowTracker(get_state_handle=cosmic_info.get_cosmic_toplevel)
                tracker.follow(self.bind(ExtForeignToplevelListV1))
        self.wait_for_answer()      # the windows
        self.wait_for_answer()      # COSMIC: what was asked about each window
        self.settle()
        return tracker

    def close(self):
        if self.display is not None:
            self.display.disconnect()
            self.display = None


# ---- the command ----

def print_windows(tracker):
    print(f"{PRIVACY_TEXT}\n\nWindows: {len(tracker.windows)}")
    for window in tracker.windows.values():
        print(f"\n  app ID (class):  {visible(window.app_id)}"
                f"\n  title (name):    {visible(window.title)}"
                f"\n  state:           {window.state_text()}")


def print_focused(current):
    """One entry of the live view: (app ID, title), None when no window has the focus, or a text
    that says why the window is not known."""
    now = time.strftime('%H:%M:%S')
    if current is None:
        current = 'no window has the focus'
    if isinstance(current, str):
        print(f"\n{now}  " + current.replace('\n', '\n' + ' ' * 10), flush=True)
        return
    app_id, title = current
    print(f"\n{now}  app ID (class):  {visible(app_id)}"
            f"\n          title (name):    {visible(title)}", flush=True)


def show_focused_window(compositor, tracker):
    """Print the focused window now and after each change. Ends with StopAsked or CannotCheck."""
    print(f"{PRIVACY_TEXT}\n\n"
            "The focused window, followed until Ctrl+C (quotes are not part of the text):", flush=True)
    shown = ()
    while True:
        if shown and tracker.focused() is None:
            compositor.settle()
        window = tracker.focused()
        current = (window.app_id, window.title) if window else None
        if current != shown:
            shown = current
            print_focused(current)
        if tracker.finished:
            raise CannotCheck('The compositor stopped sending window information.')
        compositor.handle_events()


def show_source(source, wait):
    """The same for a source of 'window_check_sources', which is asked again and again. 'wait'
    waits for some seconds, and ends the view with an exception."""
    print(f"{source.intro}\n\n{PRIVACY_TEXT}\n\nFollowed until Ctrl+C (quotes are not part of the text):", flush=True)
    shown = ()
    while True:
        current = source.ask()
        if current is None and shown:
            wait(SETTLE_SECS)       # the focus may be on its way from one window to the next
            current = source.ask()
        if current != shown:
            shown = current
            print_focused(current)
        wait(ASK_PAUSE_SECS)


def check_x11(only_session, list_windows) -> 'int':
    print("In an X11 session Toshy asks the X server for the focused window, with any window\n"
            "manager. The Wayland window protocols do not matter here.")
    if only_session:
        print(DIALOG_HINT)
    elif list_windows:
        print(f"\n{NO_LIST_TEXT}")
    else:
        source = window_source('x11', keymapper_class('x11', None))
        print()
        try:
            show_source(source, time.sleep)
        except KeyboardInterrupt:
            print()
    return 0


def run_check(only_session=False, list_windows=False) -> 'int':
    if detect_own_session() == OWN_SESSION_NO_DISPLAY:
        raise CannotCheck(NO_DISPLAY_TEXT)      # detection would wait and guess from the processes
    env_ctx = detect_environment()
    print(f"\nSession type:    {env_ctx.SESSION_TYPE}"
            f"\nDesktop:         {env_ctx.DESKTOP_ENV}"
            f"\nWindow manager:  {env_ctx.WINDOW_MGR}", flush=True)
    if env_ctx.WINDOW_MGR == cutefish_keyboard.CUTEFISH_COMPOSITOR:
        print(f"Keyboard mode:   {cutefish_keyboard.mode_report()}")
    print(flush=True)
    if env_ctx.SESSION_TYPE == 'x11':
        return check_x11(only_session, list_windows)
    if is_gamescope_env(env_ctx.DESKTOP_ENV, env_ctx.WINDOW_MGR):
        print("This is a gamescope session ('Game Mode'), where Toshy does not remap keys.")
        return NO_METHOD_STATUS

    compositor = Compositor(wayland_socket_path())
    live = False
    try:
        # Before the connection: without it, pywayland may drop an event with an odd title
        pywayland_version = check_and_fix_string_decoding().pywayland_version
        if too_old_for_windows(pywayland_version):
            raise CannotCheck(f"The installed pywayland '{pywayland_version}' cannot receive windows from a "
                                f"compositor, neither for this\ncommand nor for Toshy's services. "
                                f"Version '0.4.18' or later is needed; try 'toshy-reinstall'.")
        compositor.connect()
        offers = {name: compositor.globals[name][1] for name in WINDOW_PROTOCOLS if name in compositor.globals}
        method = keymapper_method(env_ctx.WINDOW_MGR)
        text, status = verdict(env_ctx, offers, method)
        print(f"{protocol_table(offers)}\n\n{text}\n", flush=True)
        if method == GNOME_METHOD:
            copies_dir = os.path.join(TOSHY_DIR, gnome_own_extension.COPIES_FOLDER)
            print(gnome_own_extension.own_extension_state_text(copies_dir, os.path.expanduser('~')) + '\n',
                    flush=True)
        if only_session:
            return status
        protocol = usable_protocol(offers, method)
        if protocol is None:
            source = window_source('wayland', keymapper_class('wayland', env_ctx.WINDOW_MGR))
            if source is None:
                print("This command cannot show the windows here, without such a protocol."
                        + (f"\n{DIALOG_HINT}" if status == 0 else ''))
            elif list_windows:
                print(NO_LIST_TEXT)
            else:
                live = True
                show_source(source, compositor.handle_events)
            return status
        tracker = compositor.track_windows(protocol)
        if list_windows:
            print_windows(tracker)
            return status
        live = True
        show_focused_window(compositor, tracker)
    except StopAsked:
        print()
        return status if live else INTERRUPTED_STATUS
    finally:
        compositor.close()


def main(argv=None) -> 'int':
    parser = argparse.ArgumentParser(
        prog='toshy-window-check',
        description="Show which window protocols the Wayland compositor offers, whether Toshy can use "
                    "them, and the class (app ID) and title of the focused window until Ctrl+C.",
        epilog="Exit status: 0 normally, 1 if Toshy cannot see the focused window in this session, "
                "2 if the compositor could not be asked.")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('-s', '--session', action='store_true',
                        help='only the report on the session, without the windows')
    choice.add_argument('-l', '--list', action='store_true',
                        help='list all windows with their state, then end (needs one of the protocols)')
    args = parser.parse_args(argv)
    try:
        return run_check(only_session=args.session, list_windows=args.list)
    except CannotCheck as problem:
        print(f"\n{problem}", file=sys.stderr)
        return CANNOT_CHECK_STATUS
    except ImportError as import_err:
        print(f"\nA part of Toshy's Python environment cannot be loaded: {import_err}\n"
                f"Try 'toshy-reinstall'.", file=sys.stderr)
        return CANNOT_CHECK_STATUS
    except KeyboardInterrupt:
        print()
        return INTERRUPTED_STATUS
    except BrokenPipeError:     # the reader of a pipe is gone ('| head')
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    sys.exit(main())

# End of file #
