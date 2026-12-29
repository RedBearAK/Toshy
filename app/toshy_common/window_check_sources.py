"""The focused window as Toshy itself gets it, for compositors that offer no window protocol.

toshy_common/window_check_sources.py

The second source of windows of 'toshy-window-check', beside the protocols in 'window_check.py'.
A source has an 'intro', which says where its values come from, and ask(), which returns

  - (class, title) of the focused window,
  - None when no window has the focus, or
  - a text that says why the window is not known at the moment.

ask() can be repeated for as long as wanted: a Toshy service, a shell or an X server that went away
is found again.
"""
__version__ = '20261229'

import io
import os
import contextlib

SERVICE_LIMIT_SECS = 2          # the longest wait for one answer of a service (not for the bus itself)

BUS_ADDRESS = ('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus')
NO_OWNER_ERROR = 'org.freedesktop.DBus.Error.NameHasNoOwner'

KWIN_SERVICE_NAME = 'org.toshy.Plasma'
KWIN_SERVICE_PATH = '/org/toshy/Plasma'
KWIN_NOT_RUNNING = (f"Toshy's KWin D-Bus service ('{KWIN_SERVICE_NAME}') is not running, so Toshy gets no window.\n"
                    f"'toshy-services-status' shows the state of the services.")
KWIN_NO_REPORT = ("The service is running, but Toshy's KWin script has not reported a window to it yet.\n"
                    "Focus another window. If nothing changes here, the KWin script is not running:\n"
                    "try 'toshy-services-restart', which loads it again. 'toshy-services-log' shows\n"
                    "whether that worked.")


class KWinServiceSource:
    """Toshy's KWin D-Bus service, which has the window from the KWin script. Asking never starts it.

    Not asked through the keymapper's own class: that one waits without a limit for the service to
    start, and gives the same answer for a missing service and a missing report."""

    intro = (f"The focused window that Toshy's KWin D-Bus service ('{KWIN_SERVICE_NAME}') has from the KWin\n"
                f"script. The keymapper gets the same. If you focus another window and nothing changes here,\n"
                f"the script has stopped reporting; 'toshy-services-restart' loads it again.\n"
                f"(The script reports nothing when no window has the focus: the last one stays.)")

    def __init__(self):
        import dbus
        self._dbus = dbus
        self._bus = None

    def ask(self):
        try:
            if self._bus is None:
                self._bus = self._dbus.SessionBus(private=True)     # a shared one could not be replaced
            return self._ask_service()
        except self._dbus.DBusException:
            if self._bus is not None:
                self._bus.close()
                self._bus = None
            return "The D-Bus session bus, on which Toshy's KWin D-Bus service would be, does not answer."

    def _call(self, address, method, *texts):
        return self._bus.call_blocking(*address, method, 's' * len(texts), texts, timeout=SERVICE_LIMIT_SECS)

    def _service_owner(self) -> 'str | None':
        """The unique bus name of the running service. A call to that name cannot start one."""
        try:
            return self._call(BUS_ADDRESS, 'GetNameOwner', KWIN_SERVICE_NAME)
        except self._dbus.DBusException as bus_error:
            if bus_error.get_dbus_name() == NO_OWNER_ERROR:
                return None
            raise

    def _ask_service(self):
        owner = self._service_owner()
        if owner is None:
            return KWIN_NOT_RUNNING
        try:
            reply = self._call((owner, KWIN_SERVICE_PATH, KWIN_SERVICE_NAME), 'GetActiveWindow')
        except self._dbus.DBusException as call_error:
            if self._service_owner() != owner:
                return KWIN_NOT_RUNNING         # it ended while it was asked
            return (f"Toshy's KWin D-Bus service ('{KWIN_SERVICE_NAME}') is running, but gives no answer\n"
                    f"({call_error.get_dbus_name()}). Try 'toshy-services-restart'.")
        if not isinstance(reply, dict):
            return f"Toshy's KWin D-Bus service ('{KWIN_SERVICE_NAME}') gives an answer of an unknown kind."
        # As in the keymapper: without 'has_window' (an older service) the values count as they are
        if 'has_window' in reply and not reply['has_window']:
            return KWIN_NO_REPORT
        return str(reply.get('resource_class', '')), str(reply.get('caption', ''))


class KeymapperSource:
    """The keymapper's own class for the session, where it only asks: it gets the window from another
    program than a Toshy service. What it logs is not shown. Its waits are its own: a GNOME Shell or
    an X server that hangs holds up the view."""

    def __init__(self, provider_class, asked, no_answer):
        self.intro = f"The focused window as the keymapper gets it, from {asked}."
        self._provider_class = provider_class
        self._provider = None
        self._no_answer = no_answer

    def ask(self):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                if self._provider is None:
                    self._provider = self._provider_class()
                context = self._provider.get_window_context()
        except Exception as ask_error:      # of any library the class uses; the next try starts anew
            self._provider = None
            return f"{self._no_answer}\n({type(ask_error).__name__})"
        if context['wndw_ctxt_error']:
            self._provider = None           # it may be tied to a program that has ended
            return self._no_answer
        window = (context['wm_class'], context['wm_name'])
        return window if any(window) else None


def window_source(session_type, provider_class):
    """The source for the keymapper's window context class of this session, None if there is none."""
    name = getattr(provider_class, '__name__', None)
    if name == 'Wl_KWin_WindowContext':
        return KWinServiceSource()
    if name == 'Wl_GNOME_WindowContext':
        return KeymapperSource(provider_class, 'a GNOME Shell extension',
                                "No GNOME Shell extension tells Toshy the focused window. For the state of Toshy's\n"
                                "own extension, and what to do, run 'toshy-window-check --session'.")
    if session_type == 'x11':
        return KeymapperSource(provider_class, 'the X server',
                                f"The X server at '{os.environ.get('DISPLAY', '')}' cannot be asked for the window.")
    return None

# End of file #
