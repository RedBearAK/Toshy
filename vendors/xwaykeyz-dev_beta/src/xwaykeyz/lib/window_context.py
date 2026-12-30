import os
import abc
try:
    import dbus
except ModuleNotFoundError:
    dbus = None
import re
import json
import errno
import time
import socket
import struct

from codecs import register_error      # a fixed handler name; no codec lookups here
from random import randint

# Removing the typing import to avoid trouble with Python 3.15+
# from typing import Dict, Optional

from .logger import error, debug, info, warn, settle_streams

# Provider classes for window context info


NO_CONTEXT_WAS_ERROR = {"wm_class": "", "wm_name": "", "wndw_ctxt_error": True}


# The wait for a provider's D-Bus service at start-up (wait_for_dbus_object). It has no limit:
# a session whose service comes up late (a late login, a slow start) still gets remapping.
DBUS_WAIT_FAST_RETRY_SECONDS    = 0.25              # pause between attempts at first,
DBUS_WAIT_FAST_PHASE_SECONDS    = 5                 # for this many seconds of waiting,
DBUS_WAIT_RETRY_SECONDS         = 3                 # then this pause between attempts
DBUS_WAIT_QUIET_SECONDS         = 1                 # no error line for a wait shorter than this
DBUS_WAIT_FIRST_REMINDERS       = (15, 30, 60)      # reminder lines at these seconds of waiting,
DBUS_WAIT_REMINDER_EVERY        = 300               # then at each multiple of this
DBUS_WAIT_ERROR_TEXT_MAX        = 300               # characters of D-Bus error text in a line
# D-Bus error names after which the reminder says the service is probably not running: nothing
# owns the bus name, and bus activation found no service file for it or failed to start one
# (every org.freedesktop.DBus.Error.Spawn.* error)
DBUS_WAIT_NOT_RUNNING_NAMES     = ('org.freedesktop.DBus.Error.ServiceUnknown',
                                   'org.freedesktop.DBus.Error.NameHasNoOwner')
DBUS_WAIT_NOT_RUNNING_PREFIX    = 'org.freedesktop.DBus.Error.Spawn.'
# Clock, pause and output flush of that wait, looked up at each call so tests can replace them
_dbus_wait_clock                = time.monotonic
_dbus_wait_sleep                = time.sleep
_dbus_wait_flush                = settle_streams


def _log_quietly(log_func, text, flush=False):
    """Log a line of the D-Bus wait; a failure to log must not stop the wait. With flush, the
    output streams are flushed after the line, so a reader of a pipe (a journal without the
    --flush option) sees it while the wait goes on; a failure to flush must not stop it either."""
    try:
        log_func(text)
    except Exception:
        pass
    if flush:
        try:
            _dbus_wait_flush()
        except Exception:
            pass


def _dbus_wait_not_running(dbus_error):
    """True when the D-Bus error name of a failed attempt (dbus-python's get_dbus_name()) says
    that nothing owns the bus name: ServiceUnknown, NameHasNoOwner or a Spawn error. False for any
    other name, for no name, and when the name cannot be read; never raises."""
    try:
        get_name = getattr(dbus_error, 'get_dbus_name', None)
        if not callable(get_name):
            return False
        name = get_name()
        if not isinstance(name, str):
            return False
        return name in DBUS_WAIT_NOT_RUNNING_NAMES or name.startswith(DBUS_WAIT_NOT_RUNNING_PREFIX)
    except Exception:
        return False


def _dbus_wait_error_text(dbus_error):
    """The text of a failed attempt's exception for a line a user sees: one line (line breaks,
    tabs and other characters that do not print become spaces, runs of spaces one space), cut
    to DBUS_WAIT_ERROR_TEXT_MAX characters with a mark when longer. Never raises, so an
    exception whose text cannot be read cannot stop the wait."""
    try:
        text = str(dbus_error)
        text = ' '.join(''.join(char if char.isprintable() else ' ' for char in text).split())
        if not text:
            return f"{type(dbus_error).__name__} (no text)"
        limit = DBUS_WAIT_ERROR_TEXT_MAX
        if len(text) > limit:
            text = f"{text[:limit]} [cut at {limit} characters]"
        return text
    except Exception:
        try:
            return f"{type(dbus_error).__name__} (its text could not be read)"
        except Exception:
            return "(the error text could not be read)"


def _next_dbus_wait_reminder(elapsed):
    """The first reminder point (seconds of waiting) after elapsed: one of
    DBUS_WAIT_FIRST_REMINDERS, then the next multiple of DBUS_WAIT_REMINDER_EVERY.
    Points the wait has already passed are skipped, so a jump of the clock gives
    one reminder, not one per missed point."""
    for point in DBUS_WAIT_FIRST_REMINDERS:
        if point > elapsed:
            return point
    return (int(elapsed // DBUS_WAIT_REMINDER_EVERY) + 1) * DBUS_WAIT_REMINDER_EVERY


def wait_for_dbus_object(session_bus, bus_name, object_path, service_desc, dbus_exception):
    """
    Return session_bus.get_object(bus_name, object_path), trying again while it
    raises dbus_exception, for as long as it takes: every
    DBUS_WAIT_FAST_RETRY_SECONDS for the first DBUS_WAIT_FAST_PHASE_SECONDS of
    the wait, then every DBUS_WAIT_RETRY_SECONDS. The fast phase is for a
    service started at the same time as the keymapper, which owns its bus name
    a fraction of a second after the first attempt; it then answers without a
    3 s pause. Without a window context the keymapper cannot remap correctly, so it
    does not start without the service; and since the service may come right
    long after the keymapper started, the wait has no limit. This runs while
    the provider is built, before main_loop() grabs any input device.

    A wait that ends within DBUS_WAIT_QUIET_SECONDS of the start of the first
    attempt logs only debug lines. Otherwise: one line at the first failed
    attempt at or after that point (what is waited for, and that nothing is
    remapped until it answers, with that attempt's D-Bus error), a reminder
    with the seconds waited and the latest attempt's D-Bus error at the first
    failed attempt at or after each point of _next_dbus_wait_reminder (15, 30
    and 60 s, then every 5 minutes; one line after a jump of the clock, not one
    per missed point), and one line with the seconds waited when the service
    answers after that first line. A reminder adds that the service is probably
    not running only when the error's D-Bus name says that nothing owns the bus
    name (_dbus_wait_not_running). In those lines the error is one line of at
    most DBUS_WAIT_ERROR_TEXT_MAX characters (_dbus_wait_error_text); the full
    exception text of each attempt goes to the debug log. Each of those lines
    is followed by a flush of the output streams (_dbus_wait_flush), so a
    reader of a pipe sees it while the wait goes on. Elapsed time comes from a
    monotonic clock, counted from the start of the first attempt, so a bus
    whose every call blocks before it fails gives true times; should the clock
    still step back, the first line is logged at once rather than never. Any
    other exception, and KeyboardInterrupt from the pause, reach the caller as
    before.

    service_desc names what owns bus_name in plain words, such as
    'the Toshy COSMIC D-Bus service'.
    """
    where = f"'{bus_name}' (object '{object_path}')"
    start = _dbus_wait_clock()
    announced = False       # the first error line was logged (or tried)
    next_reminder = None
    while True:
        try:
            proxy = session_bus.get_object(bus_name, object_path)
        except dbus_exception as dbus_error:
            now = _dbus_wait_clock()
            error_text = _dbus_wait_error_text(dbus_error)
            try:
                debug_text = f"CTX_WAIT: No answer from {where}:\n\t{dbus_error}"
            except Exception:
                debug_text = f"CTX_WAIT: No answer from {where}: {error_text}"
            _log_quietly(debug, debug_text)
            elapsed = now - start
            if not announced:
                if elapsed >= DBUS_WAIT_QUIET_SECONDS or elapsed < 0:
                    announced = True
                    next_reminder = _next_dbus_wait_reminder(max(0.0, elapsed))
                    _log_quietly(error,
                        f"CTX_WAIT: Waiting for {service_desc} on D-Bus at {where}, which "
                        f"tells the keymapper which window has focus. No key is remapped and "
                        f"no input device is grabbed until it answers; trying again every "
                        f"{DBUS_WAIT_FAST_RETRY_SECONDS:g} s for the first "
                        f"{DBUS_WAIT_FAST_PHASE_SECONDS:g} s, then every "
                        f"{DBUS_WAIT_RETRY_SECONDS:g} s. D-Bus error: {error_text}", flush=True)
            else:
                # A clock that went back gives a negative elapsed time, short of every point
                if elapsed >= next_reminder:
                    next_reminder = _next_dbus_wait_reminder(elapsed)
                    hint = ""
                    if _dbus_wait_not_running(dbus_error):
                        hint = " (The service is probably not running.)"
                    _log_quietly(error,
                        f"CTX_WAIT: (reminder) Still waiting after {int(elapsed)} s for "
                        f"{service_desc} on D-Bus at {where}; no key is remapped until it "
                        f"answers. Latest D-Bus error: {error_text}{hint}", flush=True)
            if 0 <= elapsed < DBUS_WAIT_FAST_PHASE_SECONDS:
                _dbus_wait_sleep(DBUS_WAIT_FAST_RETRY_SECONDS)
            else:
                _dbus_wait_sleep(DBUS_WAIT_RETRY_SECONDS)
            continue
        if announced:
            waited = int(max(0.0, _dbus_wait_clock() - start))
            _log_quietly(info,
                f"CTX_WAIT: {service_desc[:1].upper()}{service_desc[1:]} answered on D-Bus at "
                f"{where} after {waited} s; remapping starts.", flush=True)
        return proxy


# Pause between attempts to connect while a compositor's connection queue is full
SOCKET_CONNECT_RETRY_SECONDS    = 0.002


def _connect_within_deadline(sock, path, set_remaining_timeout):
    """
    Connect a Unix socket that has a time limit; every provider that talks to a
    compositor's socket connects through this. The compositors' connection
    queues are short (sway asks for 3, Hyprland for 10), so a few programs that
    ask at the same moment fill them. On a socket with a timeout, connect() then
    fails at once with EAGAIN instead of waiting, and leaves the socket as it
    was. That is not a hung compositor, so it is tried again until there is room.

    set_remaining_timeout(sock) is called before each attempt. It gives the
    socket what is left of the query's time, and ends the attempts by raising
    socket.timeout when nothing is left. Other errors of connect() are the
    caller's. The caller closes the socket.
    """
    while True:
        set_remaining_timeout(sock)
        try:
            sock.connect(path)
            return
        except BlockingIOError:
            time.sleep(SOCKET_CONNECT_RETRY_SECONDS)


class WindowContextProviderInterface(abc.ABC):
    """Abstract base class for all window context provider classes."""

    _environment_registry:  'dict[tuple, type]' = {}
    _instantiation_used:    bool = False

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if 'get_supported_environments' not in cls.__dict__:
            return
        if cls.__name__.startswith('Example'):
            return
        for env in cls.get_supported_environments():
            WindowContextProviderInterface._environment_registry[env] = cls

    @classmethod
    def make_provider(cls, session_type, wl_compositor):
        """Construct the window context provider for this session.
        Raises RuntimeError on a second call — only one per process."""
        if WindowContextProviderInterface._instantiation_used:
            raise RuntimeError(
                "make_provider() has already been called this session. "
                "Reuse the existing instance from transform.window_context "
                "instead of constructing a new one."
            )

        env = (session_type, wl_compositor)
        if env not in cls._environment_registry:
            raise ValueError(f"Unsupported environment: {env}")

        WindowContextProviderInterface._instantiation_used = True
        return cls._environment_registry[env]()

    @classmethod
    def get_all_supported_environments(cls):
        """Return the list of all (session_type, window_manager) tuples
        that have a registered provider class."""
        return list(cls._environment_registry.keys())

    @classmethod
    @abc.abstractmethod
    def get_supported_environments(cls):
        """
        This method should return a list of environments that the subclass 
        supports, in the form [('session_type', 'window_manager')]. In Wayland
        the window manager is often referred to as the Wayland compositor.
        For this reason the environ_api function has the `wl_compositor`
        argument, to accept the detected window manager process name and
        target the window context provider that advertises a matching
        environment tuple.

        Each environment should be represented as a tuple. For example, the
        X11/Xorg provider subclass returns:

            [('x11', None)]

        ... meaning it supports any Linux X11/Xorg window manager. 

        Wayland methods are usually going to be specific to a certain compositor,
        until more universal standards evolve. (This may never happen.)

        If an environment is specific to a certain window manager, the 
        window manager should be included in the tuple. For example, if 
        a subclass supports the 'wayland' session specifically only for the 
        'gnome-shell' window manager, this method should return:

            [('wayland', 'gnome-shell')].

        At this time only 'x11' and 'wayland' session types are in common use. It
        is necessary to note the session type due to many window managers retaining
        the same name from X11/Xorg to their Wayland counterpart, while requiring
        completely different window context methods.

        :returns: A list of tuples, each representing an environment combination
        of session type and window manager supported by the subclass.
        """

    @abc.abstractmethod
    def get_window_context(self):
        """
        This method should return the current window's context as a dictionary.

        The returned dictionary should contain the following keys:

        - "wm_class": The class of the window.
        - "wm_name": The name of the window.
        - "wndw_ctxt_error": A boolean indicating whether there was an error 
            in obtaining the window's context.

        The "wm_class" and "wm_name" values are expected to be strings.
        The "wndw_ctxt_error" value is expected to be a boolean, which should 
        be False if the window's context was successfully obtained, 
        and True otherwise.

        Example of a successful context:

        {
            "wm_class": "ExampleClass",
            "wm_name": "ExampleName",
            "wndw_ctxt_error": False
        }

        In case of an error, the method should return NO_CONTEXT_WAS_ERROR, 
        which is a predefined global variable "constant":

        NO_CONTEXT_WAS_ERROR = {"wm_class": "", "wm_name": "", "wndw_ctxt_error": True}

        :returns: A dictionary containing window context information.
        """


# An example class to copy and paste to start supporting a new environment
class Example_WindowContext(WindowContextProviderInterface):
    """Window context provider object for [Example] environments"""

    def __init__(self):
        """Set up whatever the whole class instance needs here"""
        pass

    @classmethod
    def get_supported_environments(cls):
        """This class supports the [example environment] on [session type]"""
        return [
            ('wayland', 'example-environment'),
        ]

    def get_window_context(self):
        """Return window context to KeyContext"""
        pass


class Wl_Pantheon_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Wayland+Pantheon environments.
    This class interacts with Pantheon's Gala D-Bus interface to obtain
    information about the currently focused window.
    """

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()

        self.wm_class           = 'NO_DATA_YET'
        self.app_id             = 'NO_DATA_YET'
        self.title              = 'NO_DATA_YET'

        self.gala_dbus_obj      = 'org.pantheon.gala'
        self.gala_dbus_path     = '/org/pantheon/gala/DesktopInterface'
        self.dbus_svc_name      = 'Pantheon Gala D-Bus service'

        self.proxy_gala_svc = wait_for_dbus_object(
            self.session_bus, self.gala_dbus_obj, self.gala_dbus_path,
            "Pantheon's window manager Gala", self.DBusException
        )
        self.iface_gala_svc = dbus.Interface(
            self.proxy_gala_svc, 'org.pantheon.gala.DesktopIntegration'
        )

    @classmethod
    def get_supported_environments(cls):
        """
        This class supports the Pantheon environment on Wayland, using
        the Pantheon Gala D-Bus interface.
        """
        return [
            # Window manager is 'gala'
            ('wayland', 'gala'),
            # TODO: Remove deprecated 'pantheon' desktop environment entry by mid-2027?
            ('wayland', 'pantheon'),
        ]

    def get_window_context(self):
        """
        Return window context to KeyContext
        Queries the Gala D-Bus service for the current window's app class and title.
        """
        try:
            # Use GetWindows method to find the focused window
            windows = self.iface_gala_svc.GetWindows()
            for window in windows:
                window_id, properties = window
                if properties.get('has-focus', False):
                    # This block only executes if the get() succeeded and did not return "False"
                    self.wm_class = properties.get('wm-class', '')
                    self.app_id = properties.get('app-id', '').rstrip('.desktop')
                    self.title = properties.get('title', '')
                    # debug(f"####  Pantheon wm-class:    '{self.wm_class}'")
                    # debug(f"####  Pantheon app-id:      '{self.app_id}'")
                    # debug(f"####  Pantheon title:       '{self.title}'")
                    break
            else:
                # return NO_CONTEXT_WAS_ERROR       # Prevents keymapping on bare desktop/workspace.

                # Pantheon Wayland session appears to suffer from a defect that affects some other
                # desktop environments. When no window is open on a workspace, the desktop itself
                # will not be considered a focused window, so nothing will be returned from the `for`
                # loop, which means some dummy info must be returned instead of NO_CONTEXT_WAS_ERROR. 
                return {
                    "wm_class": 'ERR_No_Focused_Window', 
                    "wm_name": 'ERR_No_Focused_Window', 
                    "wndw_ctxt_error": False
                }

        except self.DBusException as dbus_error:
            error(f'{self.dbus_svc_name} interface stale?:\n\t{dbus_error}')
            error(f'Trying to refresh {self.dbus_svc_name} interface...')
            try:
                self.proxy_gala_svc = self.session_bus.get_object(
                    self.gala_dbus_obj, self.gala_dbus_path
                )
                self.iface_gala_svc = dbus.Interface(
                    self.proxy_gala_svc, 'org.pantheon.gala.DesktopIntegration'
                )
            except self.DBusException as dbus_error:
                error(f'Error refreshing {self.dbus_svc_name} interface.\n\t{dbus_error}')
                return NO_CONTEXT_WAS_ERROR

        debug(f"PANTHEON_CTX: Using D-Bus interface '{self.gala_dbus_obj}' for window context", ctx='CX')

        return {"wm_class": self.wm_class or self.app_id, "wm_name": self.title, "wndw_ctxt_error": False}


class Wl_COSMIC_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Wayland+COSMIC environments.
    Nearly identical to the Wlroots context provider class, but talks
    to a different D-Bus service object/path interface address. 
    """

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()

        self.app_id             = None
        self.title              = None

        self.toshy_dbus_obj     = 'org.toshy.Cosmic'
        self.toshy_dbus_path    = '/org/toshy/Cosmic'
        self.dbus_svc_name      = 'Toshy COSMIC D-Bus service'

        self.proxy_toshy_svc = wait_for_dbus_object(  self.session_bus, self.toshy_dbus_obj,
                                                        self.toshy_dbus_path, f'the {self.dbus_svc_name}',
                                                        self.DBusException)
        self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                self.toshy_dbus_obj)

    @classmethod
    def get_supported_environments(cls):
        """
        This class supports the COSMIC environment on Wayland, by talking
        to the Toshy COSMIC D-Bus service at 'org.toshy.Cosmic'. 
        """
        return [
            # Window manager is 'cosmic-comp'
            ('wayland', 'cosmic-comp'),
            # TODO: Remove deprecated 'cosmic' desktop environment entry by mid-2027?
            ('wayland', 'cosmic'),
        ]

    def get_window_context(self):
        """
        Return window context to KeyContext
        Gets window context info from Toshy COSMIC D-Bus service, fed by Wayland events.
        """
        try:
            # Convert to native Python dict type from 'dbus.Dictionary()' type
            window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
        except self.DBusException as dbus_error:
            error(f'{self.dbus_svc_name} interface stale?:\n\t{dbus_error}')
            error(f'Trying to refresh {self.dbus_svc_name} interface...')
            try:
                self.proxy_toshy_svc = self.session_bus.get_object( self.toshy_dbus_obj,
                                                                    self.toshy_dbus_path)
                self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                        self.toshy_dbus_obj)
            except self.DBusException as dbus_error:
                error(f'Error refreshing {self.dbus_svc_name} interface.\n\t{dbus_error}')
            try:
                # Convert to native Python dict type from 'dbus.Dictionary()' type
                window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
                debug(f'{self.dbus_svc_name} interface restored!')
            except self.DBusException as dbus_error: 
                debug(f'Error returned from {self.dbus_svc_name}:\n\t{dbus_error}')
                return NO_CONTEXT_WAS_ERROR

        # native_dict = {str(key): str(value) for key, value in dbus_dict.items()}
        new_wdw_info_dct    = {str(key): str(value) for key, value in window_info_dct.items()}

        self.app_id         = new_wdw_info_dct.get('app_id', '')
        self.title          = new_wdw_info_dct.get('title', '')

        debug(f"COSMIC_DBUS_SVC: Using D-Bus interface '{self.toshy_dbus_obj}' for window context", ctx='CX')

        return {"wm_class": self.app_id, "wm_name": self.title, "wndw_ctxt_error": False}


class Wl_Polo_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Wayland+Polo environments (MATE on Wayland).
    Nearly identical to the COSMIC context provider class, but talks to the 
    Toshy Polo D-Bus service, which is fed by a trusted Toshy provider program 
    that Polo starts and gives its window information protocol.
    """

    PLACEHOLDER_APP_CLASS   = 'ERR_no_polo_app_class'     # service answer without window info

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()

        self.app_id             = None
        self.title              = None

        self.toshy_dbus_obj     = 'org.toshy.Polo'
        self.toshy_dbus_path    = '/org/toshy/Polo'
        self.dbus_svc_name      = 'Toshy Polo D-Bus service'

        self.init_problem_logging()

        self.proxy_toshy_svc = wait_for_dbus_object(  self.session_bus, self.toshy_dbus_obj,
                                                        self.toshy_dbus_path, f'the {self.dbus_svc_name}',
                                                        self.DBusException)
        self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                self.toshy_dbus_obj)

    def init_problem_logging(self):
        """Starting state of the missing window information lines (log_window_info_problem)."""
        self.problem_text       = None      # reason last logged for missing window info, or None
        self.problem_repeat_cnt = 0         # lookups with that same reason since its last line
        self.max_problem_repeat = 15        # reminder when the count reaches this, then re-rolled

    @classmethod
    def get_supported_environments(cls):
        """
        This class supports the Polo compositor on Wayland, by talking
        to the Toshy Polo D-Bus service at 'org.toshy.Polo'. 
        """
        return [
            # Window manager (compositor) process name is 'polo'
            ('wayland', 'polo'),
        ]

    def get_window_context(self):
        """
        Return window context to KeyContext
        Gets window context info from Toshy Polo D-Bus service, fed by the Toshy Polo provider.
        """
        try:
            # Convert to native Python dict type from 'dbus.Dictionary()' type
            window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
        except self.DBusException as dbus_error:
            error(f'{self.dbus_svc_name} interface stale?:\n\t{dbus_error}')
            error(f'Trying to refresh {self.dbus_svc_name} interface...')
            try:
                self.proxy_toshy_svc = self.session_bus.get_object( self.toshy_dbus_obj,
                                                                    self.toshy_dbus_path)
                self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                        self.toshy_dbus_obj)
            except self.DBusException as dbus_error:
                error(f'Error refreshing {self.dbus_svc_name} interface.\n\t{dbus_error}')
            try:
                # Convert to native Python dict type from 'dbus.Dictionary()' type
                window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
                debug(f'{self.dbus_svc_name} interface restored!')
            except self.DBusException as dbus_error: 
                debug(f'Error returned from {self.dbus_svc_name}:\n\t{dbus_error}')
                return NO_CONTEXT_WAS_ERROR

        # native_dict = {str(key): str(value) for key, value in dbus_dict.items()}
        new_wdw_info_dct    = {str(key): str(value) for key, value in window_info_dct.items()}

        self.app_id         = new_wdw_info_dct.get('app_id', '')
        self.title          = new_wdw_info_dct.get('title', '')

        self.log_window_info_problem(new_wdw_info_dct)

        debug(f"POLO_DBUS_SVC: Using D-Bus interface '{self.toshy_dbus_obj}' for window context", ctx='CX')

        return {"wm_class": self.app_id, "wm_name": self.title, "wndw_ctxt_error": False}

    def log_window_info_problem(self, window_info_dct):
        """
        Log an error while the service has no window information: 'App-specific shortcuts
        will not match.' followed by the reply's 'problem' entry, or by a pointer to the
        service's log when the placeholder app_id comes from a service without that entry;
        on the first occurrence, when the reason changes, and as a reminder when the count of
        further lookups with the same reason reaches max_problem_repeat (15 at first, then a
        random 12 to 17 each time). One line when it is available again.
        The returned context is not changed, so general remapping keeps working.
        """
        problem = window_info_dct.get('problem', '')
        if not problem and window_info_dct.get('app_id') == self.PLACEHOLDER_APP_CLASS:
            problem = ( "No window information from the Polo provider, and the "
                        f"{self.dbus_svc_name} gave no reason; see its log "
                        f"(on systemd: 'journalctl --user -u toshy-polo-dbus').")
        if problem:
            if problem == self.problem_text:
                self.problem_repeat_cnt += 1
                if self.problem_repeat_cnt < self.max_problem_repeat:
                    return
                self.max_problem_repeat = randint(12, 17)
                reminder = '(reminder) '
            else:
                reminder = ''
            error(f"POLO_DBUS_SVC: {reminder}App-specific shortcuts will not match. {problem}")
            self.problem_text       = problem
            self.problem_repeat_cnt = 0
        elif self.problem_text is not None:
            info(   "POLO_DBUS_SVC: Window information from the Polo provider is available "
                    "again, app-specific shortcuts match again.")
            self.problem_text       = None


class Wl_Wlroots_WindowContext(WindowContextProviderInterface):
    """Window context provider object for Wayland+Wlroots environments"""

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()

        self.app_id             = None
        self.title              = None

        self.toshy_dbus_obj     = 'org.toshy.Wlroots'
        self.toshy_dbus_path    = '/org/toshy/Wlroots'
        self.dbus_svc_name      = 'Toshy Wlroots D-Bus service'

        self.proxy_toshy_svc = wait_for_dbus_object(  self.session_bus, self.toshy_dbus_obj,
                                                        self.toshy_dbus_path, f'the {self.dbus_svc_name}',
                                                        self.DBusException)
        self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                self.toshy_dbus_obj)

    @classmethod
    def get_supported_environments(cls):
        """
        This class supports the Wlroots environment on Wayland, as long as the 
        'wlr_foreign_toplevel_management_unstable_v1' protocol is implemented in 
        the Wayland compositor, and the version 3 'zwlr_foreign_toplevel_manager_v1'
        interface is available to bind to in the registry.
        """
        return [
            # There's no actual "wlroots" probably, it's generic. Leave at top of list.
            ('wayland', 'wlroots'),
            # Specific DEs/WMs that should work with "wlroots" provider (list may get long):
            ('wayland', 'cwc'),
            ('wayland', 'driftwm'),
            ('wayland', 'hypr'),
            ('wayland', 'hyprland'),
            ('wayland', 'kylin-wlcom'),      # UKUI on Wayland
            ('wayland', 'labwc'),
            ('wayland', 'mango'),
            ('wayland', 'miracle-wm'),
            ('wayland', 'miriway'),
            ('wayland', 'miriway-shell'),    # actual process name for 'miriway' compositor?
            ('wayland', 'niri'),
            ('wayland', 'phoc'),             # Phosh
            ('wayland', 'pinnacle'),
            ('wayland', 'qtile'),
            ('wayland', 'river'),
            ('wayland', 'scroll'),
            ('wayland', 'somewm'),
            ('wayland', 'sway'),
            ('wayland', 'treeland'),
            ('wayland', 'wayfire'),
            ('wayland', 'xfwl4'),           # Xfce 4.22 and later on Wayland
        ]

    def get_window_context(self):
        """
        Return window context to KeyContext
        Gets window context info from D-Bus service fed by Wlroots Wayland events, 
        from 'wlr_foreign_toplevel_management_unstable_v1' protocol.
        """
        try:
            # Convert to native Python dict type from 'dbus.Dictionary()' type
            window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
        except self.DBusException as dbus_error:
            error(f'{self.dbus_svc_name} interface stale?:\n\t{dbus_error}')
            error(f'Trying to refresh {self.dbus_svc_name} interface...')
            try:
                self.proxy_toshy_svc = self.session_bus.get_object( self.toshy_dbus_obj,
                                                                    self.toshy_dbus_path)
                self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                        self.toshy_dbus_obj)
            except self.DBusException as dbus_error:
                error(f'Error refreshing {self.dbus_svc_name} interface.\n\t{dbus_error}')
            try:
                # Convert to native Python dict type from 'dbus.Dictionary()' type
                window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
                debug(f'{self.dbus_svc_name} interface restored!')
            except self.DBusException as dbus_error: 
                debug(f'Error returned from {self.dbus_svc_name}:\n\t{dbus_error}')
                return NO_CONTEXT_WAS_ERROR

        # native_dict = {str(key): str(value) for key, value in dbus_dict.items()}
        new_wdw_info_dct    = {str(key): str(value) for key, value in window_info_dct.items()}

        self.app_id         = new_wdw_info_dct.get('app_id', '')
        self.title          = new_wdw_info_dct.get('title', '')

        debug(f"WLR_DBUS_SVC: Using D-Bus interface '{self.toshy_dbus_obj}' for window context", ctx='CX')

        return {"wm_class": self.app_id, "wm_name": self.title, "wndw_ctxt_error": False}


class _SwayNotAnswering(Exception):
    """A sway IPC socket exists but takes no connection, or gives no whole reply, in time."""


class Wl_sway_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Wayland+sway environments.

    Asks sway's own IPC socket for the window tree, the way 'swaymsg -t get_tree'
    does, with a new connection for each query, and takes the focused window
    from it. Nothing is opened at start-up, so the keymapper starts even when
    the socket is not there yet, and finds it once it appears. The reply is
    untrusted bytes: decoded leniently, and anything that is not a sway IPC
    message with a JSON object of a sane size is an error, never a guess that
    no window has focus. Values from outside (the socket path, OS errors, the
    reply) reach log lines only through ascii().
    """

    # The protocol of i3 and sway (sway-ipc(7)): the magic text, then the payload's
    # length and the message type in the byte order of the machine, then the payload.
    _IPC_MAGIC = b'i3-ipc'
    _IPC_HEADER = struct.Struct('=6sII')
    _IPC_GET_TREE = 4
    # Seconds a whole query (connect, send, read) may take. A healthy one takes a
    # few milliseconds at most; sway answers from its event loop, between frames.
    _IPC_TIMEOUT_SECONDS = 0.2
    # Seconds after sway did not answer (a query ran out of time, or its socket
    # refused the connection) during which the provider answers with the error
    # context at once, without touching the socket. A hung compositor then costs
    # one timeout per back-off period, not one per key press. A connection queue
    # that is full for a moment is no reason: see _connect_within_deadline().
    _IPC_BACKOFF_SECONDS = 3.0
    # Longest payload used, in bytes; a longer one is unusable, like one that is not
    # JSON. The tree holds every window, at one to two kilobytes each.
    _MAX_IPC_PAYLOAD_BYTES = 2 * 1024 * 1024
    # The socket's name holds sway's process ID, and the keymapper's environment the name
    # from when it was started
    _NEW_SOCKET_HINT = 'if sway was started again since, restart the keymapper'
    # Answer while no window has the keyboard: a layer-shell surface (a launcher), a
    # lock screen, a disabled output, an empty workspace, or a container of windows
    _NO_WINDOW = {"wm_class": "sway-no-focused-window", "wm_name": "sway-no-focused-window",
                    "wndw_ctxt_error": False}

    def __init__(self):
        # Kind of the problem last logged, None while queries work
        self.problem_kind   = None
        # time.monotonic() before which no query is tried after a timeout
        self.backoff_until  = 0.0
        # Monotonic time by which the query in progress must be done
        self.query_deadline = 0.0

    @classmethod
    def get_supported_environments(cls):
        # This class supports the sway window manager environment on Wayland
        return [
            ('wayland', 'sway'),
            ('wayland', 'swaywm'),
        ]

    def _report_problem(self, kind, detail):
        """Log a problem when its kind differs from the last one logged, not on every query."""
        if kind != self.problem_kind:
            error(f'CTX_SWAY: No window context from sway, keys pass through unmapped '
                    f'until this is resolved.\n\t{detail}')
            # Recorded only once the line is out: a log call that raised is tried again
            self.problem_kind = kind
        return NO_CONTEXT_WAS_ERROR

    def _set_remaining_timeout(self, sock):
        """Give the socket what is left of the query's time; raise socket.timeout when none is."""
        remaining = self.query_deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout('the query ran out of time')
        sock.settimeout(remaining)

    def _recv_exactly(self, sock, size):
        """Read size bytes. Raises EOFError when sway closes the connection before that."""
        chunks = []
        while size > 0:
            self._set_remaining_timeout(sock)
            chunk = sock.recv(min(65536, size))
            if not chunk:
                raise EOFError('sway closed the connection before the end of its reply')
            chunks.append(chunk)
            size -= len(chunk)
        return b''.join(chunks)

    def _query_tree(self, path):
        """
        Return the payload of sway's answer to GET_TREE, as bytes. Raises
        _SwayNotAnswering when the socket does not take the connection or the
        whole reply does not arrive in time, ValueError when the answer is not a
        usable sway IPC message, EOFError when it is cut off, OSError otherwise.
        """
        self.query_deadline = time.monotonic() + self._IPC_TIMEOUT_SECONDS
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            try:
                _connect_within_deadline(sock, path, self._set_remaining_timeout)
                self._set_remaining_timeout(sock)
                sock.sendall(self._IPC_HEADER.pack(self._IPC_MAGIC, 0, self._IPC_GET_TREE))
                header = self._recv_exactly(sock, self._IPC_HEADER.size)
                magic, length, message_type = self._IPC_HEADER.unpack(header)
                if magic != self._IPC_MAGIC or message_type != self._IPC_GET_TREE:
                    raise ValueError(f'the reply starts with {header!a}, which is not the start '
                                     f'of a window tree')
                if length > self._MAX_IPC_PAYLOAD_BYTES:
                    raise ValueError(f'the reply announces {length} bytes, more than the limit '
                                     f'of {self._MAX_IPC_PAYLOAD_BYTES} bytes')
                return self._recv_exactly(sock, length)
            except socket.timeout:
                raise _SwayNotAnswering(
                    f'no whole reply within {self._IPC_TIMEOUT_SECONDS * 1000:.0f} ms')
            except ConnectionRefusedError:
                raise _SwayNotAnswering(f'connection refused; {self._NEW_SOCKET_HINT}')

    @staticmethod
    def _find_focused(tree):
        """The node of the tree that has the focus, None when there is none."""
        pending = [tree]
        while pending:
            node = pending.pop()
            if not isinstance(node, dict):
                continue
            if node.get('focused') is True:
                return node
            for children in (node.get('nodes'), node.get('floating_nodes')):
                if isinstance(children, list):
                    pending.extend(children)
        return None

    def get_active_wdw_ctx_sway_ipc(self):
        """Get sway window context using the IPC socket."""
        # sway sets both to the same path
        path = os.environ.get('SWAYSOCK') or os.environ.get('I3SOCK')
        if not path:
            # Never pick a socket by searching for one: it could be another session's
            # or a nested sway's, which would give wrong window info.
            return self._report_problem('variable',
                "'SWAYSOCK' is not set in the keymapper's environment. Start the keymapper from "
                "inside the sway session, or let sway's config export the variable to systemd "
                "('exec systemctl --user import-environment SWAYSOCK') and restart the keymapper.")
        if time.monotonic() < self.backoff_until:
            return NO_CONTEXT_WAS_ERROR     # logged when the back-off started

        try:
            payload = self._query_tree(path)
        except _SwayNotAnswering as not_answering:
            self.backoff_until = time.monotonic() + self._IPC_BACKOFF_SECONDS
            return self._report_problem('not answering',
                f'sway is not answering on {path!a} ({not_answering}); trying again every '
                f'{self._IPC_BACKOFF_SECONDS:.0f} s until it answers.')
        except (ValueError, EOFError) as reply_err:
            return self._report_problem('reply', f'sway IPC socket {path!a}: {reply_err}.')
        except OSError as conn_err:
            return self._report_problem('socket',
                f'sway IPC socket {path!a} cannot be used: '
                f'{(conn_err.strerror or str(conn_err))!a}; {self._NEW_SOCKET_HINT}.')

        try:
            tree = json.loads(payload.decode('utf-8', 'replace'))
        except (ValueError, RecursionError):
            # RecursionError: nested deeper than the parser's recursion limit
            tree = None
        if not isinstance(tree, dict):
            return self._report_problem('reply',
                f'sway IPC socket {path!a} sent a window tree that is not a usable JSON object '
                f'({len(payload)} bytes): {payload[:80]!a}')

        if self.problem_kind is not None:
            info(f'CTX_SWAY: Window context from sway IPC socket {path!a} works again.')
            self.problem_kind = None

        focused = self._find_focused(tree)
        # Only a window's node has an 'app_id' (null for an XWayland window). The focus can
        # also be on a workspace without windows, or on a container the user selected.
        if focused is None or 'app_id' not in focused:
            debug("CTX_SWAY: No window has focus, general remaps apply.", ctx='CX')
            return self._NO_WINDOW

        xwayland_properties = focused.get('window_properties')
        if not isinstance(xwayland_properties, dict):
            xwayland_properties = {}
        wm_class = focused.get('app_id') or xwayland_properties.get('class') or 'sway-ctx-error'
        wm_name = focused.get('name') or 'sway-ctx-error'
        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

    def get_window_context(self):
        """Return window context to KeyContext"""
        return self.get_active_wdw_ctx_sway_ipc()


class _HyprlandNotAnswering(Exception):
    """A Hyprland command socket exists but takes no connection, or no reply, in time."""
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


class Wl_Hyprland_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Wayland+Hyprland environments.

    Asks Hyprland's command socket for the active window, the way hyprctl
    does, with a new connection for each query (Hyprland closes it after one
    reply). Nothing is opened at start-up, so the keymapper starts even when
    the socket is not there yet, and finds it once it appears. The reply is
    untrusted bytes: decoded leniently, and anything that is not a JSON
    object of a sane size is an error, never a guess that no window has focus.
    Values from outside (paths built from the environment, OS errors, the
    reply) reach log lines only through ascii().
    """

    # Hyprland before 0.40 kept its sockets here; newer ones use $XDG_RUNTIME_DIR/hypr
    _LEGACY_SOCKET_BASE = '/tmp/hypr'
    # Seconds a whole query (connect, send, read) may take. A healthy query takes
    # about 0.3 ms against a stand-in server; Hyprland answers from its event loop
    # between frames, so 200 ms leaves a busy compositor a dozen 60 Hz frames.
    _IPC_TIMEOUT_SECONDS = 0.2
    # Seconds after Hyprland did not answer (a query ran out of time, or its
    # socket refused the connection) during which the provider answers with the
    # error context at once, without touching the socket. A hung compositor then
    # costs one timeout per back-off period, not one per key press. A connection
    # queue that is full for a moment is no reason: see
    # _connect_within_deadline(). (A missing socket file costs about 60
    # microseconds per query and needs no back-off.)
    _IPC_BACKOFF_SECONDS = 3.0
    # Longest reply used, in bytes; a longer one is unusable, like one that is
    # not JSON. A native Wayland title fits in one wire message of a few
    # kilobytes; only XWayland clients can set longer ones. A query with a reply
    # at this limit took a few milliseconds at most against a stand-in server,
    # where the earlier 4 MiB bound allowed tens of milliseconds per key press.
    _MAX_IPC_REPLY_BYTES = 256 * 1024
    # Answer while Hyprland reports no focused window ('{}')
    _NO_WINDOW = {"wm_class": "hypr_no_window", "wm_name": "hypr_no_window", "wndw_ctxt_error": False}

    def __init__(self):
        self.first_run      = True
        self.sock           = None
        self.wm_class       = None
        self.wm_name        = None
        # Kind of the problem last logged, None while queries work
        self.problem_kind   = None
        # time.monotonic() before which no query is tried after a timeout
        self.backoff_until  = 0.0
        # Monotonic time by which the query in progress must be done
        self.query_deadline = 0.0

    @classmethod
    def get_supported_environments(cls):
        # This class supports the Hyprland window manager environment on Wayland
        return [
            ('wayland', 'hyprland'),
            ('wayland', 'hypr')
        ]

    def _back_off(self, detail):
        """Hyprland is not answering: answer with the error context, without trying the socket, for a while."""
        self.backoff_until = time.monotonic() + self._IPC_BACKOFF_SECONDS
        return self._report_problem('not answering',
            f'{detail}; trying again every {self._IPC_BACKOFF_SECONDS:.0f} s until it answers.')

    def _report_problem(self, kind, detail):
        """Log a problem when its kind differs from the last one logged, not on every query."""
        if kind != self.problem_kind:
            error(f'CTX_HYPR: No window context from Hyprland, keys pass through unmapped '
                    f'until this is resolved.\n\t{detail}')
            # Recorded only once the line is out: a log call that raised is tried again
            self.problem_kind = kind
        return NO_CONTEXT_WAS_ERROR

    def _set_remaining_timeout(self, sock):
        """Give the socket what is left of the query's time; raise socket.timeout when none is."""
        remaining = self.query_deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout('the query ran out of time')
        sock.settimeout(remaining)

    def _socket_paths(self, signature):
        """
        Command socket paths to try, in order: the runtime folder Hyprland 0.40
        and newer use (hyprctl's own default when XDG_RUNTIME_DIR is unset),
        then the old '/tmp/hypr' folder.
        """
        runtime_dir = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
        return [
            os.path.join(runtime_dir, 'hypr', signature, '.socket.sock'),
            os.path.join(self._LEGACY_SOCKET_BASE, signature, '.socket.sock'),
        ]

    def _open_socket(self, signature):
        """
        Return a new socket connected to the first command socket path that
        accepts, and that path. Raises _HyprlandNotAnswering when a socket
        file exists but refuses the connection (and none accepts) or does not
        connect in time; OSError naming every path tried otherwise ('found'
        only when no socket file exists at all). A full connection queue is
        waited out until the query's time, which all paths share, is over.
        """
        missing = []
        failures = []
        not_answering = None
        limit_ms = f'{self._IPC_TIMEOUT_SECONDS * 1000:.0f} ms'
        for path in self._socket_paths(signature):
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                _connect_within_deadline(sock, path, self._set_remaining_timeout)
                return sock, path
            except socket.timeout:
                sock.close()
                raise _HyprlandNotAnswering(
                    f'Hyprland is not answering on {path!a} (no connection within {limit_ms})')
            except OSError as conn_err:
                sock.close()
                if conn_err.errno in (errno.ENOENT, errno.ENOTDIR):
                    missing.append(path)
                elif conn_err.errno == errno.ECONNREFUSED:
                    if not_answering is None:
                        not_answering = f'Hyprland is not answering on {path!a} (connection refused)'
                else:
                    failures.append(f'{path!a} ({(conn_err.strerror or str(conn_err))!a})')
        if not_answering:
            raise _HyprlandNotAnswering(not_answering)
        if failures:
            failures += [f'{path!a} (no such file)' for path in missing]
            raise OSError('No Hyprland command socket accepted a connection, tried: ' + ', '.join(failures))
        raise OSError('No Hyprland command socket found, looked for: '
                      + ', '.join(f'{path!a}' for path in missing))

    def _recv_ipc_reply(self):
        """
        Read the whole reply, not just the first 1024 bytes, which could end
        inside a title or inside a multi-byte character: read until the end
        of the stream, as hyprctl does. Hyprland closes the connection once
        the reply is written (0.40 to current releases); a server that keeps
        it open runs into the query's deadline. Reads at most one byte more
        than _MAX_IPC_REPLY_BYTES, so a longer reply is known by its length.
        """
        chunks = []
        size = 0
        while size <= self._MAX_IPC_REPLY_BYTES:
            self._set_remaining_timeout(self.sock)
            chunk = self.sock.recv(min(65536, self._MAX_IPC_REPLY_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b''.join(chunks)

    def get_active_wdw_ctx_hypr_ipc(self):
        """Get Hyprland window context using the IPC command socket."""
        signature = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')
        if not signature:
            # Never pick an instance folder by guessing: it could be another
            # session's or an old one, which would give wrong window info.
            return self._report_problem('signature',
                "'HYPRLAND_INSTANCE_SIGNATURE' is not set in the keymapper's environment.")
        if time.monotonic() < self.backoff_until:
            return NO_CONTEXT_WAS_ERROR     # logged when the back-off started

        self.query_deadline = time.monotonic() + self._IPC_TIMEOUT_SECONDS
        try:
            self.sock, path = self._open_socket(signature)
        except _HyprlandNotAnswering as not_answering:
            return self._back_off(not_answering.detail)
        except OSError as conn_err:
            # The message is built by _open_socket with ascii() paths, or an OS error
            return self._report_problem('socket', f'{conn_err}' if conn_err.errno is None
                                        else f'{conn_err!a}')

        try:
            # Flags go before the slash, as hyprctl sends them
            self._set_remaining_timeout(self.sock)
            self.sock.sendall(b'j/activewindow')
            response: bytes     = self._recv_ipc_reply()
        except socket.timeout:
            return self._back_off(f'Hyprland IPC socket {path!a} did not answer in time '
                                  f'(limit {self._IPC_TIMEOUT_SECONDS * 1000:.0f} ms)')
        except OSError as ctx_err:
            return self._report_problem('transfer',
                f'Hyprland IPC socket {path!a} failed during the query: {ctx_err!a}')
        finally:
            # Hyprland closes its end after one reply: never reuse this socket
            self.sock.close()
            self.sock = None

        if len(response) > self._MAX_IPC_REPLY_BYTES:
            return self._report_problem('reply size',
                f'Hyprland IPC socket {path!a} sent a reply of more than '
                f'{self._MAX_IPC_REPLY_BYTES} bytes, the limit; it is not used.')
        wdw_info_str            = response.decode('utf-8', 'replace')
        try:
            window_info         = json.loads(wdw_info_str)
        except (ValueError, RecursionError):
            # RecursionError: nested deeper than the parser's recursion limit
            window_info         = None
        if not isinstance(window_info, dict):
            # Empty, cut off, not JSON ('unknown request' from a Hyprland that
            # rejects the request), too deeply nested, or JSON that is not an object
            shown = wdw_info_str if len(wdw_info_str) <= 80 else wdw_info_str[:80] + '...'
            return self._report_problem('reply',
                f'Hyprland IPC socket {path!a} sent a reply that is not a usable JSON object '
                f'({len(response)} bytes): {shown!a}')

        if self.problem_kind is not None:
            info(f'CTX_HYPR: Window context from Hyprland IPC socket {path!a} works again.')
            self.problem_kind = None
        if self.first_run:
            debug(f'CTX_HYPR: Using IPC socket {path!a} for window context.', ctx='CX')
            self.first_run = False

        if "class" not in window_info:
            # '{}' is Hyprland's answer when no window has focus
            debug('CTX_HYPR: No active window reported by Hyprland IPC.', ctx='CX')
            return self._NO_WINDOW
        self.wm_class           = window_info.get("class")
        self.wm_name            = window_info.get("title", "hypr-context-error")
        return {"wm_class": self.wm_class, "wm_name": self.wm_name, "wndw_ctxt_error": False}

    def get_window_context(self):
        """Return window context to KeyContext"""
        return self.get_active_wdw_ctx_hypr_ipc()


class _CutefishWindowsUnusable(Exception):
    """An answer of Cutefish's debug service that does not name the active window reliably. The
    text says what is wrong with its form, and never repeats what is in it (window titles)."""


class Wl_Cutefish_WindowContext(WindowContextProviderInterface):
    """
    Window context provider object for Cutefish 1.0 and later (the Wayland desktop with a
    compositor of its own, 'cutefish-compositor'; the earlier Cutefish ran KWin on X11).

    Asks the compositor's window debug service on D-Bus for its list of windows, at each query,
    and takes the active one. Nothing else tells which window is active there, but this service is
    meant for debugging and may change or go away without notice. So what is used
    of its answer is checked, and any other form than the one known is an error, never a guess.
    'ListWindows' is the only one of its methods called: it can also move windows and press keys.

    get_window_context() is where a supported interface can go in front of this one.
    """

    DEBUG_SERVICE_NAME          = 'org.cutefish.WindowDebug1'
    DEBUG_SERVICE_PATH          = '/org/cutefish/WindowDebug1'
    DEBUG_SERVICE_IFACE         = 'org.cutefish.WindowDebug1'

    # The longest wait for one answer (seconds). It takes about 2 ms, but more than 200 ms
    # was seen once while windows opened in a virtual machine. The keyboard is not read meanwhile,
    # and libdbus would wait 25 s.
    CALL_TIMEOUT_SECONDS        = 0.5
    # Seconds after a call without an answer during which the service is not asked: a compositor
    # that hangs then costs one timeout per back-off period, not one per key press. Short, because
    # keys pass through unmapped until it ends, also after a single late answer.
    BACKOFF_SECONDS             = 1.0
    # Longest answer used, in characters. A window takes one to two thousand.
    MAX_ANSWER_CHARS            = 2 * 1024 * 1024

    # Names of the D-Bus errors of a call that got no answer in time. 'NoReply' is also the one
    # when the service goes away during the call.
    NO_ANSWER_ERRORS            = ('org.freedesktop.DBus.Error.NoReply',
                                    'org.freedesktop.DBus.Error.Timeout',
                                    'org.freedesktop.DBus.Error.TimedOut')

    # Answer while no window is active (the bare desktop): general remaps apply, as with sway
    _NO_WINDOW = {"wm_class": "cutefish-no-active-window", "wm_name": "cutefish-no-active-window",
                    "wndw_ctxt_error": False}

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()
        self.init_query_state()

        # The object itself is not kept: it stays tied to the compositor process of this moment
        wait_for_dbus_object(self.session_bus, self.DEBUG_SERVICE_NAME, self.DEBUG_SERVICE_PATH,
                                "the window debug service of Cutefish's compositor",
                                self.DBusException)

    def init_query_state(self):
        """Starting state of the queries and of their log lines."""
        # Kinds of problems logged since the last usable answer
        self.problems_logged    = set()
        # time.monotonic() before which the service is not asked, after it gave no answer
        self.backoff_until      = 0.0

    @classmethod
    def get_supported_environments(cls):
        """This class supports the compositor of Cutefish 1.0 and later on Wayland."""
        return [
            ('wayland', 'cutefish-compositor'),
            # The kernel cuts process names to 15 characters
            ('wayland', 'cutefish-compos'),
            ('wayland', 'cutefish'),
        ]

    def get_window_context(self):
        """Return window context to KeyContext"""
        return self.get_debug_service_context()

    def get_debug_service_context(self):
        """The context from the compositor's window debug service."""
        if time.monotonic() < self.backoff_until:
            return NO_CONTEXT_WAS_ERROR     # logged when the back-off started
        try:
            # By name, not through an object: after a restart of the compositor the name leads
            # to the new one
            answer = self.session_bus.call_blocking(
                self.DEBUG_SERVICE_NAME, self.DEBUG_SERVICE_PATH, self.DEBUG_SERVICE_IFACE,
                'ListWindows', '', (), timeout=self.CALL_TIMEOUT_SECONDS)
        except self.DBusException as dbus_error:
            return self._call_failed(dbus_error)

        try:
            active_window = self._find_active_window(answer)
        except _CutefishWindowsUnusable as unusable:
            return self._report_problem('form',
                f'the debug service answered in an unknown form ({unusable}). It may have '
                f'changed with an update of Cutefish.')

        if self.problems_logged:
            info("CTX_CUTEFISH: Window context from Cutefish's debug service works again.")
            self.problems_logged.clear()

        if active_window is None:
            debug("CTX_CUTEFISH: No window is active, general remaps apply.", ctx='CX')
            return self._NO_WINDOW
        debug(f"CTX_CUTEFISH: Using D-Bus interface '{self.DEBUG_SERVICE_NAME}' for window context",
                ctx='CX')
        wm_class, wm_name = active_window
        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

    def _call_failed(self, dbus_error):
        """No answer from the service: log it, and leave it alone for a while if it hangs."""
        get_name = getattr(dbus_error, 'get_dbus_name', None)
        error_name = get_name() if callable(get_name) else None
        if error_name in self.NO_ANSWER_ERRORS:
            self.backoff_until = time.monotonic() + self.BACKOFF_SECONDS
            return self._report_problem('no answer',
                f'the debug service gave no answer (the wait for one ends after '
                f'{self.CALL_TIMEOUT_SECONDS * 1000:.0f} ms); trying again after '
                f'{self.BACKOFF_SECONDS:.0f} s, until it answers.')
        if _dbus_wait_not_running(dbus_error):
            return self._report_problem('not running',
                'the debug service is not on the session bus. The compositor may be restarting.')
        return self._report_problem('call', f'the debug service cannot be asked ({error_name!a}).')

    def _report_problem(self, kind, detail):
        """Log a problem the first time its kind comes up since the last usable answer, not on
        every query."""
        if kind not in self.problems_logged:
            error(f"CTX_CUTEFISH: No window context from Cutefish's compositor, keys pass through "
                    f"unmapped until this is resolved.\n\t'{self.DEBUG_SERVICE_NAME}': {detail}")
            # Recorded only once the line is out: a log call that raised is tried again
            self.problems_logged.add(kind)
        return NO_CONTEXT_WAS_ERROR

    @classmethod
    def _find_active_window(cls, answer):
        """The app ID and title of the active window in the service's answer, or None when no
        window is active. Raises _CutefishWindowsUnusable for anything but the form known."""
        if not isinstance(answer, str):
            raise _CutefishWindowsUnusable('not a text')
        if len(answer) > cls.MAX_ANSWER_CHARS:
            raise _CutefishWindowsUnusable(f'more than {cls.MAX_ANSWER_CHARS} characters')
        try:
            # Not strict: a tab or a line break in some window's title is no reason to refuse all
            windows = json.loads(answer, strict=False)
        except (ValueError, RecursionError):
            # RecursionError: nested deeper than the parser's recursion limit
            raise _CutefishWindowsUnusable('not JSON') from None
        if not isinstance(windows, list):
            raise _CutefishWindowsUnusable('not a list of windows')

        active_windows = []
        for window in windows:
            # Asked of every window: if 'active' were renamed, no window would seem to be active
            if not isinstance(window, dict) or not isinstance(window.get('active'), bool):
                raise _CutefishWindowsUnusable("a window without a usable 'active'")
            if window['active']:
                active_windows.append(window)
        if not active_windows:
            return None
        if len(active_windows) > 1:
            raise _CutefishWindowsUnusable('more than one active window')

        texts = []
        for key in ('appId', 'title'):
            text = active_windows[0].get(key)
            if not isinstance(text, str):
                raise _CutefishWindowsUnusable(f"an active window without a usable '{key}'")
            # JSON can hold half a character pair ("\ud83d"), which cannot be printed
            texts.append(text.encode('utf-8', 'replace').decode('utf-8'))
        return tuple(texts)


class Wl_KWin_WindowContext(WindowContextProviderInterface):
    """Window context provider object for kwin_wayland environments, such
    as KDE Plasma, LXQt and other DEs that can use kwin_wayland."""

    # True from the first query the service answered without a window to the next with one
    no_window_known             = False

    # True while the service's replies have no usable 'has_window'
    has_window_missing          = False

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException      = DBusException
        self.session_bus        = dbus.SessionBus()

        self.wm_class           = None
        self.wm_name            = None
        self.res_name           = None

        # Renamed the D-Bus object/path specifically for Plasma (there are others, like Wlroots)
        # TODO: Rename to reference KWin instead of Plasma? Other DEs can use kwin_wayland.
        self.toshy_dbus_obj     = 'org.toshy.Plasma'
        self.toshy_dbus_path    = '/org/toshy/Plasma'

        self.proxy_toshy_svc = wait_for_dbus_object(  self.session_bus, self.toshy_dbus_obj,
                                                        self.toshy_dbus_path, 'the Toshy KWin D-Bus service',
                                                        self.DBusException)
        self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                self.toshy_dbus_obj)

    @classmethod
    def get_supported_environments(cls):
        # This class supports the kwin_wayland environment (KDE Plasma, LXQt, etc.)
        return [
            # Window manager is 'kwin_wayland'
            ('wayland', 'kwin_wayland'),
            # TODO: Remove deprecated 'plasma' and 'kde' desktop environment entries by mid-2027?
            ('wayland', 'plasma'),
            ('wayland', 'kde'),
        ]

    def _no_window_yet(self):
        """The service answers, but has no window: no context, so keys pass through. Logs one
        line when this starts and none while it lasts; it can start again in a session, because
        the service forgets its window when KWin restarts."""
        self.wm_class = self.wm_name = self.res_name = None     # no earlier window lives on
        if not self.no_window_known:
            self.no_window_known = True
            warn("KWIN_DBUS_CTX: The Toshy KWin D-Bus service has no window: the Toshy KWin "
                 "script has not reported one since the service or KWin started. Keys pass "
                 "through without remapping until it does.")
        return NO_CONTEXT_WAS_ERROR

    def _window_reported(self):
        """The service has a window: ends the state of _no_window_yet(), with one line. The line
        gives no duration: the service is only asked at a key press, so the window may have been
        there for long."""
        if not self.no_window_known:
            return
        self.no_window_known = False
        info("KWIN_DBUS_CTX: The Toshy KWin D-Bus service has a window now. Keys are remapped.")

    def _check_has_window(self, usable):
        """Logs one error line when the replies begin to lack a usable 'has_window'."""
        if not usable and not self.has_window_missing:
            error(f"KWIN_DBUS_CTX: The Toshy KWin D-Bus service ('{self.toshy_dbus_obj}') gives no "
                  f"usable 'has_window' in its reply, so it is older than this keymapper or was not "
                  f"updated with it: while no window is known yet, shortcuts can be wrong, for "
                  f"example in terminals. Update Toshy so that both match, then restart its services.")
        self.has_window_missing = not usable

    def get_window_context(self):
        """
        Return window context to KeyContext
        Gets window context info from D-Bus service fed by KWin script
        """
        try:
            # Convert to native Python dict type from 'dbus.Dictionary()' type
            window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
        except self.DBusException as dbus_error:
            error(f'Toshy KWIN D-Bus service interface stale?:\n\t{dbus_error}')
            error(f'Trying to refresh Toshy KWIN D-Bus service interface...')
            try:
                self.proxy_toshy_svc = self.session_bus.get_object( self.toshy_dbus_obj,
                                                                    self.toshy_dbus_path)
                self.iface_toshy_svc = dbus.Interface(  self.proxy_toshy_svc,
                                                        self.toshy_dbus_obj)
            except self.DBusException as dbus_error:
                error(f'Error refreshing Toshy KWIN D-Bus service interface.\n\t{dbus_error}')
            try:
                # Convert to native Python dict type from 'dbus.Dictionary()' type
                window_info_dct     = dict(self.iface_toshy_svc.GetActiveWindow())
                debug(f'Toshy KWIN D-Bus service interface restored!')
            except self.DBusException as dbus_error: 
                debug(f'Error returned from Toshy KWIN D-Bus service:\n\t{dbus_error}')
                return NO_CONTEXT_WAS_ERROR

        # 'has_window' is false while the service has had no window report since it or KWin
        # started. It may be absent: the service comes with Toshy, the keymapper can be installed
        # separately, so an older service is possible. Its three fields are then used as they are.
        # A value that is not a boolean or integer counts as absent. An error line tells of both.
        # Read before the str() conversion below, which would make False a truthy 'False'.
        has_window          = window_info_dct.get('has_window')
        usable              = isinstance(has_window, int)       # dbus.Boolean is an int
        self._check_has_window(usable)
        if usable and not has_window:
            return self._no_window_yet()
        self._window_reported()

        # native_dict = {str(key): str(value) for key, value in dbus_dict.items()}
        new_wdw_info_dct    = {str(key): str(value) for key, value in window_info_dct.items()}
        # 'caption' is X11/Xorg WM_NAME equivalent
        self.wm_name        = new_wdw_info_dct.get('caption', '')
        # 'resourceClass' is X11/Xorg WM_CLASS equivalent
        self.wm_class       = new_wdw_info_dct.get('resource_class', '')
        # 'resourceName' has no X11/Xorg equivalent (tends to be process name?)
        self.res_name       = new_wdw_info_dct.get('resource_name', '')

        debug(f"KWIN_DBUS_CTX: Using D-Bus interface '{self.toshy_dbus_obj}' for window context", ctx='CX')

        return {"wm_class": self.wm_class, "wm_name": self.wm_name, "wndw_ctxt_error": False}


class Wl_Cinnamon_WindowContext(WindowContextProviderInterface):
    """Window context provider object for Wayland+Cinnamon environments"""

    def __init__(self):
        from dbus.exceptions import DBusException

        self.DBusException          = DBusException
        session_bus                 = dbus.SessionBus()

        path_toshy_focused_wdw      = "/app/toshy/ToshyFocusedWindow"
        obj_toshy_focused_wdw       = "app.toshy.ToshyFocusedWindow"

        proxy_toshy_focused_wdw     = wait_for_dbus_object( session_bus, "org.Cinnamon",
                                                            path_toshy_focused_wdw,
                                                            'the Cinnamon shell', DBusException)
        self.iface_toshy_focused_wdw = dbus.Interface(proxy_toshy_focused_wdw, obj_toshy_focused_wdw)

    @classmethod
    def get_supported_environments(cls):
        # This class supports the Cinnamon environment on Wayland
        return [
            ('wayland', 'cinnamon')
        ]

    def get_window_context(self):
        """
        This function gets the window context from the Toshy Cinnamon extension via D-Bus.
        """
        try:
            window_info_dbus = self.iface_toshy_focused_wdw.GetFocusedWindowInfo()
            window_info_dict = json.loads(window_info_dbus)

            wm_class = window_info_dict.get('appClass', '')
            wm_name = window_info_dict.get('windowTitle', '')
        except self.DBusException as dbus_err:
            print(f"Error querying Cinnamon extension: {dbus_err}")
            return NO_CONTEXT_WAS_ERROR

        debug(f"CINN_EXT: Using 'Toshy Focused Window Info' extension for window context.", ctx='CX')
        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}


class Wl_GNOME_WindowContext(WindowContextProviderInterface):
    """Window context provider object for Wayland+GNOME environments"""

    # While another extension answers, the pause before Toshy's own is asked again
    OWN_EXT_RETRY_SECONDS       = 3

    # The longest wait for an answer of Toshy's own extension (seconds). It takes a millisecond
    # or two; the keyboard is not read meanwhile, and libdbus would wait 25 s.
    OWN_EXT_TIMEOUT_SECONDS     = 1.0

    # While no extension answers, the pause before the error about it is shown again
    ERROR_REMINDER_SECONDS      = 600

    # What Toshy's own extension names as having the keyboard in place of the focused window,
    # and that gets a class of its own: 'gnome-shell-overview' and so on
    SHELL_KEYBOARD_OWNERS       = ('overview', 'dialog', 'menu', 'notification')

    # What the shell's states of an extension mean ('state' of GetExtensionInfo, the same
    # numbers from GNOME 3.32 on)
    EXTENSION_STATES = {
        1: "it is on, but does not answer",
        2: "it is switched off",
        3: "it failed to load",
        4: "it does not support this GNOME version",
        6: "it is installed, but not switched on",
    }

    def __init__(self):
        # import dbus
        from dbus.exceptions import DBusException

        self.DBusException          = DBusException
        session_bus                 = dbus.SessionBus()

        # No introspection: the one call has no arguments, and a failed introspection is logged
        proxy_own_ext               = session_bus.get_object("org.gnome.Shell",
                                                "/app/toshy/GnomeWindowInfo", introspect=False)
        self.iface_own_ext          = dbus.Interface(proxy_own_ext, "app.toshy.GnomeWindowInfo")
        self.own_ext_retry_at       = None      # monotonic time; None: ask at the next query
        self.own_ext_in_use         = False

        # The lock screen's object is on the shell's own connection in every GNOME from 3.32 on.
        # It is missing where the shell can't lock, hence no introspection here either.
        proxy_screen_shield         = session_bus.get_object("org.gnome.Shell",
                                                "/org/gnome/ScreenSaver", introspect=False)
        self.iface_screen_shield    = dbus.Interface(proxy_screen_shield, "org.gnome.ScreenSaver")

        path_focused_wdw            = "/org/gnome/shell/extensions/FocusedWindow"
        obj_focused_wdw             = "org.gnome.shell.extensions.FocusedWindow"
        proxy_focused_wdw           = session_bus.get_object("org.gnome.Shell", path_focused_wdw)
        self.iface_focused_wdw      = dbus.Interface(proxy_focused_wdw, obj_focused_wdw)

        path_windowsext             = "/org/gnome/Shell/Extensions/WindowsExt"
        obj_windowsext              = "org.gnome.Shell.Extensions.WindowsExt"
        proxy_windowsext            = session_bus.get_object("org.gnome.Shell", path_windowsext)
        self.iface_windowsext       = dbus.Interface(proxy_windowsext,obj_windowsext)

        path_xremap                 = "/com/k0kubun/Xremap"
        obj_xremap                  = "com.k0kubun.Xremap"
        proxy_xremap                = session_bus.get_object("org.gnome.Shell", path_xremap)
        self.iface_xremap           = dbus.Interface(proxy_xremap, obj_xremap)

        # The shell's own 'OverviewActive' property: the overview takes the keyboard
        # without changing the focused window, so the extensions keep naming that window.
        proxy_shell                 = session_bus.get_object("org.gnome.Shell", "/org/gnome/Shell")
        self.iface_shell_props      = dbus.Interface(proxy_shell, "org.freedesktop.DBus.Properties")
        self.iface_shell_exts       = dbus.Interface(proxy_shell, "org.gnome.Shell.Extensions")
        self.overview_err_logged    = False

        self.last_good_ext_uuid     = None
        self.cycle_count            = 0
        # Monotonic time of the last error about no extension answering; None: not shown since
        # an extension answered
        self.all_failed_shown_at    = None

        self.ext_uuid_own           = 'window-info@toshy.app'
        self.ext_uuid_focused_wdw   = 'focused-window-dbus@flexagoon.com'
        self.ext_uuid_windowsext    = 'window-calls-extended@hseliger.eu'
        self.ext_uuid_xremap        = 'xremap@k0kubun.com'

        self.GNOME_SHELL_EXTENSIONS = {
            self.ext_uuid_xremap:       self.get_wl_gnome_dbus_xremap_context,
            self.ext_uuid_windowsext:   self.get_wl_gnome_dbus_windowsext_context,
            self.ext_uuid_focused_wdw:  self.get_wl_gnome_dbus_focused_wdw_context,
        }

    @classmethod
    def get_supported_environments(cls):
        # This class supports the GNOME environment on Wayland
        return [
            # Window manager is 'gnome-shell'
            ('wayland', 'gnome-shell'),
            # TODO: Remove deprecated 'gnome' desktop environment entry by mid-2027? 
            ('wayland', 'gnome'),
            # 'mutter' observed as window manager process name in NixOS, in 2026-02-02
            ('wayland', 'mutter'),
        ]

    def get_window_context(self):
        """
        This function gets the window context from one of the compatible 
        GNOME Shell extensions, via D-Bus.
        
        Toshy's own extension is asked first, and again every few seconds
        while another one answers in its place.
        
        Of the others, it attempts to get the window context from the shell
        extension that was successfully used last time.
        
        If it fails, it tries the others. If all fail, it returns an error.

        While the Activities overview is open, the extensions still name the
        window that had focus before it, so the overview gets its own context.
        Toshy's own extension tells of the overview itself, and of the shell's
        dialogs, menus and notifications.
        """

        if self.own_ext_retry_at is None or time.monotonic() >= self.own_ext_retry_at:
            context = self.get_own_ext_context()
            if context is not None:
                self.own_ext_retry_at = None
                if not context["wndw_ctxt_error"]:
                    self.all_failed_shown_at = None
                return context
            self.own_ext_retry_at = time.monotonic() + self.OWN_EXT_RETRY_SECONDS

        if self.is_overview_active():
            debug("SHELL_OVERVIEW: Activities overview is open, not querying extensions", ctx='CX')
            return {"wm_class": "gnome-shell-overview", "wm_name": "gnome-shell-overview",
                    "wndw_ctxt_error": False}

        # Order of the extensions
        extension_uuids = list(self.GNOME_SHELL_EXTENSIONS.keys())

        # If we have a last successful extension
        if self.last_good_ext_uuid in extension_uuids:
            starting_index = extension_uuids.index(self.last_good_ext_uuid)
        else:
            # We don't have a last successful extension, so start from the first
            starting_index = 0

        # Create a new list that starts with the last successful extension, followed by the others
        ordered_extensions = extension_uuids[starting_index:] + extension_uuids[:starting_index]

        for extension_uuid in ordered_extensions:
            try:
                # Call the function associated with the extension
                context = self.GNOME_SHELL_EXTENSIONS[extension_uuid]()
            except self.DBusException as dbus_err:
                dbus_err = str(dbus_err).replace("Object does not exist", "\n\t Object does not exist")
                debug(f"Error querying GNOME Shell extension '{extension_uuid}':\n\t{dbus_err}")
                # Continue to the next extension
                continue
            else:
                # No exceptions were thrown, so this extension is now the preferred one
                self.last_good_ext_uuid = extension_uuid
                self.all_failed_shown_at = None
                debug(f"SHELL_EXT: Using UUID '{self.last_good_ext_uuid}' for window context", ctx='CX')
                if self.own_ext_in_use:
                    self.own_ext_in_use = False
                    warn(f"SHELL_EXT: Extension '{self.ext_uuid_own}' stopped answering: "
                            f"{self.own_ext_state()}. Using '{extension_uuid}' until it answers.")
                return context

        # If we reach here, it means all extensions have failed
        self.last_good_ext_uuid = None
        self.own_ext_in_use = False
        self.own_ext_retry_at = None        # nothing answers in its place: ask it each time

        # The error is shown once, then as a reminder now and then, not with every key press
        if (self.all_failed_shown_at is None
                or time.monotonic() >= self.all_failed_shown_at + self.ERROR_REMINDER_SECONDS):
            if self.is_screen_locked():
                # The shell switches the extensions off while the screen is locked. This doesn't
                # count as shown, so a failure after the unlock shows the error at once.
                debug("SHELL_EXT: Screen is locked, no extension answers", ctx='CX')
            else:
                self.all_failed_shown_at = time.monotonic()
                self.show_error_all_exts_failed()

        return NO_CONTEXT_WAS_ERROR

    def get_own_ext_context(self):
        """The context from Toshy's own extension, or None when others are to be asked.
        One call tells the window and who gets the next key press ('keyboard')."""
        try:
            window_info = self.iface_own_ext.GetWindowInfo(timeout=self.OWN_EXT_TIMEOUT_SECONDS)
        except self.DBusException as dbus_err:
            debug(f"SHELL_EXT: No answer from '{self.ext_uuid_own}':\n\t{dbus_err}", ctx='CX')
            if self.is_no_reply(dbus_err):
                # The shell itself is stuck, or just ended. The other extensions run in it too
                # and would be waited for much longer, so this key goes without a context.
                return NO_CONTEXT_WAS_ERROR
            return None
        if not isinstance(window_info, dict):
            debug(f"SHELL_EXT: Unusable answer from '{self.ext_uuid_own}'", ctx='CX')
            return None

        if not self.own_ext_in_use:
            self.own_ext_in_use = True
            info(f"SHELL_EXT: Using extension '{self.ext_uuid_own}' for window context.")

        keyboard = self.reply_text(window_info, 'keyboard')
        debug(f"SHELL_EXT: '{self.ext_uuid_own}' answered, keyboard: '{keyboard}'", ctx='CX')
        if not keyboard and self.is_overview_active():
            # A GNOME where the extension can't tell who has the keyboard
            keyboard = 'overview'
        if keyboard in self.SHELL_KEYBOARD_OWNERS:
            # The shell has the keyboard, while the window named is still the one behind
            wm_class = wm_name = f"gnome-shell-{keyboard}"
        else:
            # 'window', 'shell' (Alt+Tab and the like), nothing, or a value not known here
            wm_class = self.reply_text(window_info, 'class')
            wm_name = self.reply_text(window_info, 'title')
        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

    @staticmethod
    def reply_text(window_info, key):
        """A text of the extension's answer. The extension leaves out what it could not read;
        that, and a value that is no text, gives an empty one."""
        value = window_info.get(key)
        return str(value) if isinstance(value, str) else ''

    @staticmethod
    def is_no_reply(dbus_err):
        """Whether a call ended without a reply: its time ran out, or the shell went away."""
        get_name = getattr(dbus_err, 'get_dbus_name', None)
        return callable(get_name) and get_name() == 'org.freedesktop.DBus.Error.NoReply'

    def own_ext_state(self):
        """What the shell says about Toshy's own extension, for a log line."""
        try:
            ext_info = self.iface_shell_exts.GetExtensionInfo(self.ext_uuid_own,
                                                        timeout=self.OWN_EXT_TIMEOUT_SECONDS)
            if not ext_info:
                return "it is not installed, or was installed after this login"
            return self.EXTENSION_STATES.get(int(ext_info['state']), f"state {ext_info['state']}")
        except (self.DBusException, KeyError, TypeError, ValueError, OverflowError):
            return "the shell does not tell its state"

    def is_screen_locked(self):
        """Whether the shell's lock screen is up; a failed read counts as not locked. The shell
        says so only when the lock screen's fade has ended. On GNOME 3.32, any input during the
        fade cancels that, and it says 'not locked' for the whole lock."""
        try:
            return bool(self.iface_screen_shield.GetActive(timeout=self.OWN_EXT_TIMEOUT_SECONDS))
        except self.DBusException as dbus_err:
            debug(f"SHELL_EXT: Could not ask whether the screen is locked:\n\t{dbus_err}", ctx='CX')
            return False

    def is_overview_active(self):
        """Read the shell's 'OverviewActive' property; a failed read counts as not active."""
        try:
            overview_active = bool(self.iface_shell_props.Get("org.gnome.Shell", "OverviewActive"))
        except self.DBusException as dbus_err:
            # Shells without the property, or a shell restarting: one line until a read works again
            if not self.overview_err_logged:
                self.overview_err_logged = True
                debug(f"SHELL_OVERVIEW: Could not read 'OverviewActive', "
                        f"using the extensions alone:\n\t{dbus_err}", ctx='CX')
            return False
        self.overview_err_logged = False
        return overview_active

    def show_error_all_exts_failed(self):
        """Print out informative error about all shell extensions failing to respond."""
        own_ext_state = self.own_ext_state()
        if own_ext_state == self.EXTENSION_STATES[2]:
            own_ext_state += ", or the screen is locked"
        print()
        error(  f'############################################################################')
        error(  f'SHELL_EXT: No compatible GNOME Shell extension responding via D-Bus.'
                f'\n\t(Ignore this error if screen was locked/inactive at the time.)'
                f'\n\tExtension \'{self.ext_uuid_own}\' comes with Toshy: {own_ext_state}.'
                f'\n\tThese other shell extensions work with xwaykeyz:'
                f'\n\t  {self.ext_uuid_xremap} (GNOME 3.36 or later):'
                f'\n\t    (https://extensions.gnome.org/extension/5060/xremap/)'
                f'\n\t  {self.ext_uuid_windowsext} (GNOME 41 or later):'
                f'\n\t    (https://extensions.gnome.org/extension/4974/window-calls-extended/)'
                f'\n\t  {self.ext_uuid_focused_wdw} (GNOME 43 or later):'
                f'\n\t    (https://extensions.gnome.org/extension/5592/focused-window-d-bus/)')
        error(  f'Install "Extension Manager" from Flathub to manage GNOME Shell extensions')
        error(  f'############################################################################\n')

    def get_wl_gnome_dbus_focused_wdw_context(self):
        """utility function to query the 'Focused Window D-Bus' extension"""
        wm_class            = ''
        wm_name             = ''
        
        try:
            focused_wdw_dbus    = self.iface_focused_wdw.Get()
            # print(f'{focused_wdw_dbus = }')
            focused_wdw_dct     = json.loads(focused_wdw_dbus)
            # print(f'{focused_wdw_dct = }')

            wm_class            = focused_wdw_dct.get('wm_class', '')
            wm_name             = focused_wdw_dct.get('title', '')
        except self.DBusException as dbus_error:
            # This will be the error if no window info found (e.g., GNOME desktop):
            # org.gnome.gjs.JSError.Error: No window in focus
            if 'No window in focus' in str(dbus_error): pass
            else: raise   # pass on the original exception if not 'No window in focus'

        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

    def get_wl_gnome_dbus_windowsext_context(self):
        """utility function to query the 'Window Calls Extended' extension"""
        wm_class            = ''
        wm_name             = ''

        wm_class            = str(self.iface_windowsext.FocusClass())
        wm_name             = str(self.iface_windowsext.FocusTitle())

        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

    def get_wl_gnome_dbus_xremap_context(self):
        """utility function to query the 'Xremap' extension"""
        active_window_dbus  = ''
        active_window_dct   = ''
        wm_class            = ''
        wm_name             = ''

        active_window_dbus  = self.iface_xremap.ActiveWindow()
        active_window_dct   = json.loads(active_window_dbus)

        # use get() with default value to avoid KeyError for 
        # GNOME Shell/desktop lack of properties returned
        active_window_dct: 'dict[str, str]'
        wm_class            = active_window_dct.get('wm_class', '')
        wm_name             = active_window_dct.get('title', '')

        return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}


# X11 text properties are decoded here rather than by python-xlib, which
# decodes UTF8_STRING strictly (raising on invalid bytes) and returns raw
# bytes for any other type, COMPOUND_TEXT included.

# Compound text is ISO 2022: GL starts as ASCII, GR as the ISO 8859-1 right
# half, and escape sequences designate other sets into GL or GR (GL sets
# further below). These are the GR designations X libraries emit, mapped to the Python codec that decodes
# ASCII plus that right half. Any other designation into GR (ESC $ - F, or a
# final byte not listed here) sets GR back to ISO 8859-1.
_COMPOUND_TEXT_96_SETS = {
    b'A': 'iso8859-1',      b'B': 'iso8859-2',      b'C': 'iso8859-3',
    b'D': 'iso8859-4',      b'F': 'iso8859-7',      b'G': 'iso8859-6',
    b'H': 'iso8859-8',      b'L': 'iso8859-5',      b'M': 'iso8859-9',
    b'b': 'iso8859-15',
}
# JIS X 0201 katakana (ESC ) I) has no Python codec of its own: in GR, bytes
# 0xA1 to 0xDF are the halfwidth katakana U+FF61 to U+FF9F, and the other bytes
# above 0x7F are not in the set. Decoded through this table.
_JISX0201_KATAKANA = 'jisx0201-katakana'
_JISX0201_KATAKANA_TABLE = {
    byte: chr(0xFF61 + byte - 0xA1) if 0xA1 <= byte <= 0xDF else '\ufffd'
    for byte in range(0x80, 0x100)
}
_COMPOUND_TEXT_94_SETS = {
    b'I': _JISX0201_KATAKANA,
}
_COMPOUND_TEXT_94N_SETS = {
    b'A': 'gb2312',         # GB 2312 in GR is EUC-CN
    b'B': 'euc_jp',         # JIS X 0208 in GR
    b'C': 'euc_kr',         # KS C 5601 in GR
}
# The intermediate bytes of a designation into GR mapped to its table above;
# ESC $ - F (96^N) has no table
_COMPOUND_TEXT_GR_SETS = {
    b')':   _COMPOUND_TEXT_94_SETS,
    b'-':   _COMPOUND_TEXT_96_SETS,
    b'$)':  _COMPOUND_TEXT_94N_SETS,
}
# Sets designated into GL. libX11 (1.8) emits ESC ( B for ASCII, ESC ( J for
# JIS X 0201 Roman (for U+203E, with ESC ( B before any ASCII after it) and
# ESC $ ( A, B and C for GB 2312, JIS X 0208 and KS C 5601, as xterm and
# xmessage titles show, in UTF-8 locales too. Neither it nor the Compound
# Text standard uses the short forms ESC $ @, A, B, and libX11 does not read
# them as designations either (it returns them unchanged, ESC included): they
# stay unknown sequences, dropped. A 94x94 set in GL takes bytes 0x21 to 0x7E in
# pairs, decoded as its GR form with the high bit set; JIS X 0201 Roman is
# ASCII but for 0x5C (yen sign) and 0x7E (overline); JIS X 0201 katakana
# (ESC ( I) has its halfwidth katakana at 0x21 to 0x5F. Any other 94-set
# (ESC ( F) reads as ASCII, as libX11 reads it, and any other 94x94 set
# (ESC $ ( F) gives one U+FFFD per byte pair: its characters are not known.
_JISX0201_ROMAN = 'jisx0201-roman'
_JISX0201_ROMAN_TABLE = str.maketrans({'\\': '\u00a5', '~': '\u203e'})
_JISX0201_KATAKANA_GL_TABLE = {
    code: chr(0xFF61 + code - 0x21) if code <= 0x5F else '\ufffd'
    for code in range(0x21, 0x7F)
}
_COMPOUND_TEXT_GL_94_SETS = {
    b'B':   None,               # ASCII, the initial set
    b'J':   _JISX0201_ROMAN,
    b'I':   _JISX0201_KATAKANA,
}
_COMPOUND_TEXT_GL_UNKNOWN_94N = 'unknown-94x94'
# ESC ( F or ESC $ ( F, with at most one more intermediate (ESC ( SP F, a
# DRCS set, is an unknown set like any other final byte)
_COMPOUND_TEXT_GL_DESIGNATION = re.compile(rb'\x1b\$?\([\x20-\x2f]?[\x30-\x7e]')
# Splits text into runs of GL graphic bytes and the bytes between them
# (controls, space, DEL, GR bytes), the GL runs at odd indexes
_COMPOUND_TEXT_GL_GRAPHIC_SPLIT = re.compile(rb'([\x21-\x7e]+)')
# Any byte that is not GL graphic
_COMPOUND_TEXT_NOT_GL_GRAPHIC = re.compile(rb'[^\x21-\x7e]')
# GL bytes to their GR form
_COMPOUND_TEXT_GL_TO_GR = bytes.maketrans(bytes(range(0x21, 0x7F)), bytes(range(0xA1, 0xFF)))
# Error handler for 94x94 pairs moved to GR: one U+FFFD for each undefined
# pair, the next pair starting two bytes on (the codecs' own 'replace' steps
# one byte, which pairs the second byte with the next pair's first)
_COMPOUND_TEXT_PAIR_ERRORS = 'xwaykeyz-compound-text-pair'


def _compound_text_pair_replace(err):
    return '\ufffd', err.start + 2 - err.start % 2


register_error(_COMPOUND_TEXT_PAIR_ERRORS, _compound_text_pair_replace)

# An escape sequence (ESC, intermediate bytes, final byte) or a CSI sequence
# (CSI, parameter bytes, intermediate bytes, final byte). Compound text's own
# sequences have at most two intermediates (ESC $ ( F, ESC % / F) and its CSI
# direction sequences at most one parameter byte (CSI 1 ], CSI 2 ], CSI ]);
# the bounds leave room for a third intermediate (ESC ( SP F, a DRCS set) and
# for ECMA-48 parameter lists. A longer run is not a control sequence: its
# bytes are text. The bounds also keep an unfinished sequence at the cut below
# short (_COMPOUND_TEXT_MAX_UNFINISHED bytes at most).
_COMPOUND_TEXT_ESC_MAX_INTERMEDIATES = 3
_COMPOUND_TEXT_CSI_MAX_PARAMETERS = 16
_COMPOUND_TEXT_CSI_MAX_INTERMEDIATES = 3
_COMPOUND_TEXT_ESC_BODY = rb'\x1b[\x20-\x2f]{0,%d}' % _COMPOUND_TEXT_ESC_MAX_INTERMEDIATES
_COMPOUND_TEXT_CSI_BODY = rb'\x9b[\x30-\x3f]{0,%d}[\x20-\x2f]{0,%d}' % (
    _COMPOUND_TEXT_CSI_MAX_PARAMETERS, _COMPOUND_TEXT_CSI_MAX_INTERMEDIATES)
# Any designation into GR: optional $, then ) or -, more intermediates, final
# byte (matched only against whole sequences of _COMPOUND_TEXT_CONTROL below,
# which bounds the intermediates as a whole)
_COMPOUND_TEXT_GR_DESIGNATION = re.compile(
    rb'\x1b\$?[)-][\x20-\x2f]{0,%d}[\x30-\x7e]' % (_COMPOUND_TEXT_ESC_MAX_INTERMEDIATES - 1))
# An extended segment's encoding name is looked up in the map below only if it
# is ASCII letters, digits and '-_.:' (as registered X charset names such as
# 'ISO8859-15' or 'JISX0208.1983-0' are). Anything else is an unknown encoding.
_COMPOUND_TEXT_SEGMENT_NAME = re.compile(rb'[A-Za-z0-9][A-Za-z0-9_.:-]*')
# The complete list of encodings an extended segment may name (case folded),
# mapped to their Python codec: the X charset registry names, and the Python
# names of text codecs a title could name (Japanese, Chinese and Korean
# multi-byte encodings, UTF-16 and UTF-32, Windows code pages, KOI8-T, the
# ISO 8859 parts with a hyphen). Any other name is an unknown charset, its
# data read as ISO 8859-1. A name from the window never reaches Python's codec
# registry, which holds slow pure-Python codecs (punycode, idna) too; only the
# fixed codec names of this map do, inside bytes.decode(). Every entry is
# held by tests/test_window_context_decoding.py to a decoder implemented in C,
# a worst-case decode of the limit well under the per-title bound, and the cut
# property; an entry added here is checked by the same tests.
_COMPOUND_TEXT_X_CHARSETS = {
    **{f'iso8859-{part}': f'iso8859-{part}' for part in range(1, 17) if part != 12},
    **{f'iso-8859-{part}': f'iso8859-{part}' for part in range(1, 17) if part != 12},
    'koi8-r':           'koi8-r',
    'koi8-u':           'koi8-u',
    'koi8-t':           'koi8-t',
    'big5-0':           'big5',
    'big5':             'big5',
    'big5hkscs-0':      'big5hkscs',
    'big5hkscs':        'big5hkscs',
    'gbk-0':            'gbk',
    'gbk':              'gbk',
    'gb18030-0':        'gb18030',
    'gb18030':          'gb18030',
    'gb2312':           'gb2312',
    'tis620-0':         'tis-620',
    'tis-620':          'tis-620',
    'utf-8':            'utf-8',
    'utf8':             'utf-8',
    'utf-16':           'utf-16',
    'utf-16be':         'utf-16-be',
    'utf-16le':         'utf-16-le',
    'utf-32':           'utf-32',
    'utf-32be':         'utf-32-be',
    'utf-32le':         'utf-32-le',
    'shift_jis':        'shift_jis',
    'shift-jis':        'shift_jis',
    'sjis':             'shift_jis',
    'cp932':            'cp932',
    'euc-jp':           'euc_jp',
    'euc_jp':           'euc_jp',
    'iso-2022-jp':      'iso2022_jp',
    'euc-kr':           'euc_kr',
    'euc_kr':           'euc_kr',
    'cp949':            'cp949',
    'cp950':            'cp950',
    **{f'microsoft-cp{page}': f'cp{page}' for page in range(1250, 1259)},
    **{f'cp{page}': f'cp{page}' for page in range(1250, 1259)},
    **{f'windows-{page}': f'cp{page}' for page in range(1250, 1259)},
}
_COMPOUND_TEXT_CONTROL = re.compile(
    _COMPOUND_TEXT_ESC_BODY + rb'[\x30-\x7e]|' + _COMPOUND_TEXT_CSI_BODY + rb'[\x40-\x7e]')
# Longest compound text value decoded, in bytes; the rest is dropped. The cost
# is linear but high, Python work per escape sequence and per extended
# segment: crafted values at this size measured about 4 ms of CPU time for
# dense designations into GR (a worst-case segment of any encoding in the map
# above under 1 ms), and at most about 8 ms for the worst shape, runs that
# mix a 94x94 set in GL with GR bytes after every designation; 256 kB took up
# to 0.8 s. A query decodes at most nine values, each up to this size: the
# title and the two WM_CLASS parts of the window found, both WM_CLASS parts
# of each of up to _MAX_FOCUS_PROXY_STEPS FocusProxy windows (a part that
# decodes to 'FocusProxy' can hold escapes around the name), and the class
# of each of up to _MAX_EMPTY_CLASS_WINDOWS windows whose class decodes to
# nothing (the walk in Xorg_WindowContext._find_actual_window). Crafted with
# all nine at full size, such a query measured about 55 ms of CPU time. Real
# titles are far shorter and decode well under a millisecond.
_COMPOUND_TEXT_MAX_BYTES = 4096
# A control sequence cut off by that limit before its final byte, at the end of
# the last run of GR text: a proper prefix of a sequence the pattern above
# accepts. Dropped, as the full value may complete it.
_COMPOUND_TEXT_CUT_CONTROL = re.compile(
    rb'(?:' + _COMPOUND_TEXT_ESC_BODY + rb'|' + _COMPOUND_TEXT_CSI_BODY + rb')\Z')
# Most bytes such an unfinished sequence can hold
_COMPOUND_TEXT_MAX_UNFINISHED = 1 + _COMPOUND_TEXT_CSI_MAX_PARAMETERS + _COMPOUND_TEXT_CSI_MAX_INTERMEDIATES


def _compound_text_segment_codec(name: bytes):
    """The Python codec for an extended segment's encoding name, or None."""
    if not _COMPOUND_TEXT_SEGMENT_NAME.fullmatch(name):
        return None
    return _COMPOUND_TEXT_X_CHARSETS.get(name.decode('ascii').lower())


def _decode_compound_text_segment(header_and_data: bytes):
    """
    Decode the part of an extended segment (ESC % / F M L ...) after its two
    length bytes: the encoding name, STX, then the data. The data is decoded
    by the named encoding if it is in _COMPOUND_TEXT_X_CHARSETS, otherwise
    as ISO 8859-1. Without an STX the segment is all header and gives ''.
    """
    stx = header_and_data.find(b'\x02')
    if stx < 0:
        return ''
    segment_data = header_and_data[stx + 1:]
    codec = _compound_text_segment_codec(header_and_data[:stx])
    if codec:
        try:
            return segment_data.decode(codec, 'replace')
        except (LookupError, UnicodeError, ValueError):
            pass
    return segment_data.decode('iso8859-1')


def _decode_compound_text_gr(data: bytes, gr_encoding):
    """Decode bytes between control sequences with the set designated into GR."""
    if gr_encoding == _JISX0201_KATAKANA:
        return data.decode('iso8859-1').translate(_JISX0201_KATAKANA_TABLE)
    return data.decode(gr_encoding, 'replace')


def _decode_compound_text_gl_pairs(run: bytes, gl_set):
    """Decode a run of GL graphic bytes in a 94x94 set: pairs of bytes, a lone
    last byte giving one U+FFFD."""
    if gl_set == _COMPOUND_TEXT_GL_UNKNOWN_94N:
        text = '\ufffd' * (len(run) // 2)
    else:
        text = run[:len(run) & ~1].translate(_COMPOUND_TEXT_GL_TO_GR).decode(gl_set, _COMPOUND_TEXT_PAIR_ERRORS)
    return text + '\ufffd' if len(run) & 1 else text


def _decode_compound_text_gl_pair_runs(runs, gl_set):
    """_decode_compound_text_gl_pairs for many runs, with one decode: two NULs
    between the runs keep each run's pairs aligned. No pair decodes to a NUL,
    and the error handler resumes two bytes on, so the NULs always come
    through (the codecs' own 'replace' can take them into a cut KS C 5601
    make-up sequence)."""
    if gl_set == _COMPOUND_TEXT_GL_UNKNOWN_94N:
        texts = ['\ufffd' * (len(run) // 2) for run in runs]
    else:
        evens = b'\0\0'.join([run[:len(run) & ~1] for run in runs])
        texts = evens.translate(_COMPOUND_TEXT_GL_TO_GR).decode(
            gl_set, _COMPOUND_TEXT_PAIR_ERRORS).split('\0\0')
    return [text + '\ufffd' if len(run) & 1 else text for text, run in zip(texts, runs)]


# The codecs of the 94x94 sets, multi-byte in GR
_COMPOUND_TEXT_94N_CODECS = frozenset(_COMPOUND_TEXT_94N_SETS.values())
# Parts of a run (GL runs and the bytes between) up to which they are decoded
# one by one; past it, with one decode for each kind
_COMPOUND_TEXT_FEW_PARTS = 9


def _decode_compound_text_run(data: bytes, gl_set, gr_encoding):
    """Decode bytes between control sequences with the sets in GL and GR."""
    if gl_set is None:
        return _decode_compound_text_gr(data, gr_encoding)
    if gl_set == _JISX0201_ROMAN:
        # Only GL bytes change: the GR sets decode their bytes to ASCII only
        # in euc_jp's three-byte JIS X 0212 form (0x8F 0xA2 0xB7 is a tilde,
        # then read as an overline here); libX11 1.8 was not seen to write it
        return _decode_compound_text_gr(data, gr_encoding).translate(_JISX0201_ROMAN_TABLE)
    if gl_set == _JISX0201_KATAKANA:
        return _decode_compound_text_gr(data, gr_encoding).translate(_JISX0201_KATAKANA_GL_TABLE)
    # A 94x94 set: runs of GL graphic bytes go in pairs; space, controls and
    # GR bytes between them end a pair (a lone byte gives one U+FFFD) and
    # decode as they would otherwise
    if not _COMPOUND_TEXT_NOT_GL_GRAPHIC.search(data):
        return _decode_compound_text_gl_pairs(data, gl_set)
    parts = _COMPOUND_TEXT_GL_GRAPHIC_SPLIT.split(data)
    if len(parts) <= _COMPOUND_TEXT_FEW_PARTS:
        return ''.join([_decode_compound_text_gl_pairs(part, gl_set) if index & 1
                        else _decode_compound_text_gr(part, gr_encoding)
                        for index, part in enumerate(parts) if part])
    if gr_encoding in _COMPOUND_TEXT_94N_CODECS:
        # a multi-byte GR set: a NUL after a lone or cut character would
        # change how it decodes, so the parts between GL runs go one by one
        between = [_decode_compound_text_gr(part, gr_encoding) for part in parts[0::2]]
    else:
        # A single-byte GR set decodes each byte on its own, and the text
        # holds no NUL (the caller splits there): a NUL joins the parts
        # between the GL runs for one GR decode
        between = _decode_compound_text_gr(b'\0'.join(parts[0::2]), gr_encoding).split('\0')
    texts = [''] * len(parts)
    texts[0::2] = between
    texts[1::2] = _decode_compound_text_gl_pair_runs(parts[1::2], gl_set)
    return ''.join(texts)


def _decode_compound_text(data: bytes):
    """
    Best-effort COMPOUND_TEXT decoder that never raises. GL starts as ASCII
    and GR as ISO 8859-1; the sets listed above are decoded when designated
    into GL or GR, any other designation into GR sets it back to ISO 8859-1,
    and the sets stay across UTF-8 and extended segments. A NUL starts both
    afresh, as libX11 splits a value at each NUL first: in text, in a UTF-8
    segment (which ends there) and in an extended segment's length or name
    (which end there), but not in an extended segment's declared data, which
    libX11 does not read and UTF-16 or UTF-32 fills with NUL bytes. UTF-8
    segments (ESC % G ... ESC % @) are decoded as UTF-8. Extended segments (ESC % / F M L name STX data) are cut to their
    declared length (or the end of the data), their header is dropped, and
    their data is decoded by the named encoding if it is known, else as ISO
    8859-1. All other escape and CSI sequences are dropped.
    Only the first _COMPOUND_TEXT_MAX_BYTES bytes are decoded (see
    _decode_compound_text_limited).
    """
    return _decode_compound_text_limited(data)[0]


def _decode_compound_text_limited(data: bytes, cut=False):
    """
    _decode_compound_text, returning (text, cut): cut is True when the value
    was longer than _COMPOUND_TEXT_MAX_BYTES and only that many bytes were
    decoded, or when the caller says `data` is already the start of a longer
    value (a bounded property read). The cut is handled where the parser meets it: a UTF-8 or extended
    segment cut in the middle decodes what it has (a character cut in two gives
    at most one U+FFFD), and only where the parser is looking for a control
    sequence, in the last run of GR text, is a control sequence cut before its
    final byte dropped.
    """
    if len(data) > _COMPOUND_TEXT_MAX_BYTES:
        cut = True
        data = data[:_COMPOUND_TEXT_MAX_BYTES]
    if b'\x1b' not in data and b'\x9b' not in data:
        return data.decode('iso8859-1'), cut
    # libX11 splits a value at each NUL before decoding and decodes each part
    # from the initial state. Here a NUL does the same, in text, in a UTF-8
    # segment (which ends there) and in an extended segment's header, but not
    # in an extended segment's declared data: libX11 does not read those
    # segments at all, the length is authoritative, and UTF-16 or UTF-32 data
    # holds NUL bytes.
    #
    # Each search is bounded by where the parser goes next, so the work stays
    # linear: next_nul is the first NUL at or after pos (len(data) if none),
    # found again only once pos has passed it, and the searches for a UTF-8
    # segment's end or an extended segment's STX stop at it.
    pieces          = []
    next_nul        = data.find(b'\0')
    if next_nul < 0:
        next_nul = len(data)
    gl_set          = None
    gr_encoding     = 'iso8859-1'
    pos             = 0
    while pos < len(data):
        if next_nul < pos:
            next_nul = data.find(b'\0', pos)
            if next_nul < 0:
                next_nul = len(data)
        match = _COMPOUND_TEXT_CONTROL.search(data, pos)
        end = match.start() if match else len(data)
        if cut and not match:
            cut_control = _COMPOUND_TEXT_CUT_CONTROL.search(data, pos)
            if cut_control:
                end = cut_control.start()
        if next_nul < end:
            # Both sets start afresh at the NUL, and no designation follows
            # within this run: the rest of it is ASCII and ISO 8859-1
            pieces.append(_decode_compound_text_run(data[pos:next_nul], gl_set, gr_encoding))
            pieces.append(data[next_nul:end].decode('iso8859-1'))
            gl_set, gr_encoding = None, 'iso8859-1'
        elif end == pos:
            pass    # an empty run: nothing to decode
        elif gl_set is None:
            pieces.append(_decode_compound_text_gr(data[pos:end], gr_encoding))
        else:
            pieces.append(_decode_compound_text_run(data[pos:end], gl_set, gr_encoding))
        if not match:
            break
        pos = match.end()
        sequence = match.group()
        if sequence == b'\x1b%G':
            # UTF-8 segment runs to ESC % @ (or to the end); its bytes may include
            # 0x9B. A NUL before ESC % @ ends it there, and both sets start afresh.
            if next_nul < pos:
                next_nul = data.find(b'\0', pos)
                if next_nul < 0:
                    next_nul = len(data)
            utf8_end = data.find(b'\x1b%@', pos, next_nul)
            if utf8_end < 0 and next_nul < len(data):
                pieces.append(data[pos:next_nul].decode('utf-8', 'replace') + '\0')
                gl_set, gr_encoding = None, 'iso8859-1'
                pos = next_nul + 1
                continue
            if utf8_end < 0:
                utf8_end = len(data)
                if cut:
                    # the end sequence itself cut off: ESC or ESC %
                    if data.endswith(b'\x1b%'):
                        utf8_end -= 2
                    elif data.endswith(b'\x1b'):
                        utf8_end -= 1
                    utf8_end = max(utf8_end, pos)
            pieces.append(data[pos:utf8_end].decode('utf-8', 'replace'))
            pos = utf8_end + 3
        elif sequence[:3] == b'\x1b%/':
            # Extended segment: two length bytes (7 bits each, high bit set), then
            # that many bytes of name, STX and data. A length past the end is cut.
            # A NUL in the length bytes or the name ends the segment there.
            if next_nul < pos:
                next_nul = data.find(b'\0', pos)
                if next_nul < 0:
                    next_nul = len(data)
            header_nul = next_nul < min(pos + 2, len(data))
            if not header_nul and pos + 2 > len(data):
                break
            if not header_nul:
                length = ((data[pos] & 0x7f) << 7) | (data[pos + 1] & 0x7f)
                segment_end = min(pos + 2 + length, len(data))
                # the name ends at STX; a NUL before it, within the segment, ends the segment
                header_nul = (next_nul < segment_end
                              and data.find(b'\x02', pos + 2, next_nul) < 0)
            if header_nul:
                pieces.append('\0')
                gl_set, gr_encoding = None, 'iso8859-1'
                pos = next_nul + 1
                continue
            pieces.append(_decode_compound_text_segment(data[pos + 2:segment_end]))
            pos = segment_end
        elif sequence[1:2] in (b'(', b'$') and _COMPOUND_TEXT_GL_DESIGNATION.fullmatch(sequence):
            if sequence[1:2] == b'$':
                gl_set = (_COMPOUND_TEXT_94N_SETS.get(sequence[-1:], _COMPOUND_TEXT_GL_UNKNOWN_94N)
                          if len(sequence) == 4 else _COMPOUND_TEXT_GL_UNKNOWN_94N)
            else:
                gl_set = _COMPOUND_TEXT_GL_94_SETS.get(sequence[-1:]) if len(sequence) == 3 else None
        elif _COMPOUND_TEXT_GR_DESIGNATION.fullmatch(sequence):
            sets = _COMPOUND_TEXT_GR_SETS.get(sequence[1:-1], {})
            gr_encoding = sets.get(sequence[-1:], 'iso8859-1')
    return ''.join(pieces), cut


def _parse_wm_class(text):
    """
    Return the (instance, class) pair from WM_CLASS text, or None if empty.
    WM_CLASS should be two NUL-terminated strings; a single string without
    a separator is used as both instance and class.
    """
    if not text:
        return None
    if text.endswith('\0'):
        text = text[:-1]
    parts = text.split('\0')
    if len(parts) < 2:
        return parts[0], parts[0]
    return parts[0], parts[1]


class Xorg_WindowContext(WindowContextProviderInterface):
    """Window context provider object for X11/Xorg environments"""

    # Most bytes read of a title (_NET_WM_NAME, WM_NAME) or WM_CLASS. Each is
    # read with one GetProperty request for that many bytes (in the protocol's
    # 4-byte units); the reply's bytes_after tells how much more the property
    # holds, without fetching it. A value up to this size is read whole, and
    # decoded as a whole: compound text then has its own, smaller decoding
    # limit (_COMPOUND_TEXT_MAX_BYTES). A longer value is cut here and logged.
    # Real titles reach several kB (a CJK dialog title of 12 kB was seen).
    _PROPERTY_READ_MAX_BYTES = 65536
    # Bound on the remembered (window, message) pairs for once-per-window logging
    _MAX_LOGGED_WINDOW_NOTES = 256
    # Most parent steps the walk from the focused window to the window with the
    # context takes (see _find_actual_window). A focused child window without a
    # class or title sits a few levels under its top-level window (toolkits
    # that give every widget its own X window nest them); past this many steps
    # the window is not identified, as when the walk reaches the root.
    _MAX_WINDOW_WALK_STEPS = 16
    # Of those, most steps up from a window whose class says FocusProxy, each
    # of which decodes that window's class. Java's focus proxy is a direct
    # child of the frame it serves, one step.
    _MAX_FOCUS_PROXY_STEPS = 2
    # Of those, most windows the walk goes past whose WM_CLASS is set and not
    # empty but decodes to nothing (only control sequences; no toolkit sets
    # one). Each costs a decode of up to _COMPOUND_TEXT_MAX_BYTES, so without
    # this bound a chain of them costs up to _MAX_WINDOW_WALK_STEPS decodes.
    # A window without the property, or with an empty one, costs nothing and
    # does not count.
    _MAX_EMPTY_CLASS_WINDOWS = 2

    def __init__(self):
        self._display = None
        self._logged_window_notes = set()

        # Import Xlib modules here
        from Xlib import X, Xatom
        from Xlib.xobject.drawable import Window
        from Xlib.display import Display
        from Xlib.error import (
                            ConnectionClosedError,
                            DisplayConnectionError,
                            DisplayNameError,
                            BadValue,
                            BadWindow,
                            XError
                            )
        self.X                      = X
        self.Xatom                  = Xatom
        self.Window                 = Window
        self.Display                = Display
        self.ConnectionClosedError  = ConnectionClosedError
        self.DisplayConnectionError = DisplayConnectionError
        self.DisplayNameError       = DisplayNameError
        self.BadValue               = BadValue
        self.BadWindow              = BadWindow
        self.XError                 = XError

    @classmethod
    def get_supported_environments(cls):
        # This class supports any X11/Xorg window manager
        return [
            ('x11', None),
        ]

    def get_window_context(self):
        """
        Get window context from Xorg, window name, class,
        whether there is an X error or not
        """
        try:
            self._display = self._display or self.Display()
            wm_class    = ""
            wm_name     = ""

            input_focus = self._display.get_input_focus().focus
            # The walk up to the actual window has already read _NET_WM_NAME and
            # WM_CLASS for it, so they are not read again here.
            window, net_wm_name, pair = self._find_actual_window(input_focus)
            if window:
                wm_name = net_wm_name
                # We use _NET_WM_NAME string (UTF-8) here in preference to WM_NAME,
                # which is often COMPOUND_TEXT when non-ASCII characters are in
                # the window name string. Both are decoded by _read_text_property().

                # Mitigation for '_NET_WM_NAME' not being set at all(!), but WM_NAME is good:
                # (this was observed in KDE 4.x application launcher/menu)
                if wm_name is None:
                    self._log_once_per_window(window,
                        'Xlib _NET_WM_NAME query returned NoneType, falling back to WM_NAME')
                    wm_name = self._read_text_property(window, self.Xatom.WM_NAME, 'WM_NAME')
                    if wm_name is None:
                        self._log_once_per_window(window,
                            'Xlib WM_NAME query returned no text, falling back to error string')
                        wm_name = "ERR: Xorg_WindowContext: Bad _NET_WM_NAME and WM_NAME"
                if pair:
                    wm_class = pair[1]

            debug(f"CTX_X11: Using Xlib for window context", ctx='CX')

            return {"wm_class": wm_class, "wm_name": wm_name, "wndw_ctxt_error": False}

        # the window went away (or similar) between the focus query and a property read
        except self.XError as xerror:
            error(xerror)
            return {"wm_class": "", "wm_name": "", "wndw_ctxt_error": False}
        except self.ConnectionClosedError as xerror:
            error(xerror)
            self._display = None
            return NO_CONTEXT_WAS_ERROR
        # most likely DISPLAY env isn't even set
        except self.DisplayNameError as xerror:
            error(xerror)
            self._display = None
            return NO_CONTEXT_WAS_ERROR
        # seen when we don't have permission to the X display
        except self.DisplayConnectionError as xerror:
            error(xerror)
            self._display = None
            return NO_CONTEXT_WAS_ERROR

    def get_actual_window(self, window):
        return self._find_actual_window(window)[0]

    def _find_actual_window(self, window):
        """
        Return (window, _NET_WM_NAME text, WM_CLASS pair) for the window that
        has the context, walking up from `window`, or (None, None, None).

        The walk goes to the parent while a window has neither a class nor a
        title, or its class says FocusProxy: Java's AWT gives the focus to a
        child window of that class, which is not the application window.
        https://github.com/JetBrains/jdk8u_jdk/blob/master/src/solaris/classes/sun/awt/X11/XFocusProxyWindow.java#L35
        The walk is bounded by _MAX_WINDOW_WALK_STEPS, _MAX_FOCUS_PROXY_STEPS
        and _MAX_EMPTY_CLASS_WINDOWS and stops at a window it has seen before; then, as at the root, no
        window is identified, and that is logged once for the focused window.
        Only the class is decoded on the way; the title only for the window returned.
        """
        focused = window
        seen = set()
        proxy_steps = 0
        empty_class_windows = 0
        for steps in range(self._MAX_WINDOW_WALK_STEPS + 1):
            if not isinstance(window, self.Window):
                return None, None, None
            if window.id in seen:
                self._log_once_per_window(focused,
                    f'The walk up from the focused window came back to window '
                    f'{window.id:#x}; no window context')
                return None, None, None
            seen.add(window.id)
            try:
                wmclass, class_decodes_to_nothing = self._read_wm_class_noting_empty(window)
                focus_proxy = wmclass is not None and "FocusProxy" in wmclass
                if not focus_proxy:
                    # use _NET_WM_NAME string instead of WM_NAME to bypass (COMPOUND_TEXT) encoding problems
                    title = self._read_property_bytes(window, self._display.get_atom("_NET_WM_NAME"),
                                                      '_NET_WM_NAME')
                    if wmclass is not None or title is not None:
                        return window, self._decode_property(window, '_NET_WM_NAME', title), wmclass
                if class_decodes_to_nothing:
                    empty_class_windows += 1
                    if empty_class_windows > self._MAX_EMPTY_CLASS_WINDOWS:
                        self._log_once_per_window(focused,
                            f'More than {self._MAX_EMPTY_CLASS_WINDOWS} windows whose class decodes to '
                            f'nothing from the focused window up; no window context')
                        return None, None, None
                if steps == self._MAX_WINDOW_WALK_STEPS:
                    self._log_once_per_window(focused,
                        f'No window with a class or title within {self._MAX_WINDOW_WALK_STEPS} '
                        f'parent windows of the focused window; no window context')
                    return None, None, None
                if focus_proxy:
                    if proxy_steps == self._MAX_FOCUS_PROXY_STEPS:
                        self._log_once_per_window(focused,
                            f'More than {self._MAX_FOCUS_PROXY_STEPS} nested FocusProxy windows '
                            f'from the focused window up; no window context')
                        return None, None, None
                    proxy_steps += 1
                parent_window = window.query_tree().parent
            except self.XError as xerror:
                # the window went away during the walk (or similar)
                error(xerror)
                return None, None, None
            if not parent_window:
                return None, None, None
            window = parent_window
        return None, None, None     # not reached: the loop returns at the last step

    def _read_property_bytes(self, window, atom, name, max_bytes=None):
        """
        Return (value, type atom, cut) of an 8-bit property, the value as bytes
        (or str if python-xlib already decoded it), or None when it is not set
        or not 8-bit. One GetProperty request reads at most max_bytes, by
        default _PROPERTY_READ_MAX_BYTES (python-xlib's get_full_property
        fetches the whole rest of the value in a second one); cut is True when
        the property holds more, which is logged once per window and property
        with its size, and the value is then its first max_bytes bytes.
        """
        if max_bytes is None:
            max_bytes = self._PROPERTY_READ_MAX_BYTES
        prop = window.get_property(atom, self.X.AnyPropertyType, 0, -(-max_bytes // 4))
        if prop is None or prop.format != 8:
            return None
        data = prop.value
        size = len(data) + prop.bytes_after
        cut = size > max_bytes
        if cut:
            self._log_once_per_window(window,
                f'{name} holds {size} bytes; only the first {max_bytes} are read',
                key=('property cut', name))
        if isinstance(data, str):
            return data[:max_bytes], prop.property_type, cut
        return bytes(data[:max_bytes]), prop.property_type, cut

    def _decode_text(self, window, name, data, prop_type, cut=False):
        """
        Decode property bytes of any type to str, never raising on the content.
        cut says `data` is the start of a longer value (a bounded read): a
        character or control sequence it cuts off is decoded as a cut one:
        UTF-8 gives one U+FFFD for it, and other types are guessed as UTF-8,
        with one U+FFFD for a character cut at the end.
        """
        if prop_type == self._display.get_atom('UTF8_STRING'):
            return data.decode('utf-8', 'replace')
        if prop_type == self.Xatom.STRING:
            return data.decode('iso8859-1')
        if prop_type != self._display.get_atom('COMPOUND_TEXT'):
            # Any other type (TEXT, an arbitrary atom): UTF-8 if it is valid UTF-8
            try:
                return data.decode('utf-8')
            except UnicodeDecodeError as err:
                # Valid up to a character the read cut off: one U+FFFD for it,
                # as UTF8_STRING gives, not a reading as compound text
                if cut and err.reason == 'unexpected end of data' and err.end == len(data):
                    return data[:err.start].decode('utf-8') + '\ufffd'
        text, _ = _decode_compound_text_limited(data, cut)
        if len(data) > _COMPOUND_TEXT_MAX_BYTES:
            # (a part of a value the read cut has no known size)
            self._log_once_per_window(window,
                f'{name} holds {"more than " if cut else ""}{len(data)} bytes of compound text; '
                f'only the first {_COMPOUND_TEXT_MAX_BYTES} are decoded',
                key=('compound text cut', name))
        return text

    def _decode_property(self, window, name, prop):
        """Decode what _read_property_bytes returned to str; None stays None."""
        if prop is None:
            return None
        data, prop_type, cut = prop
        if isinstance(data, str):
            return data
        return self._decode_text(window, name, data, prop_type, cut)

    def _read_text_property(self, window, atom, name):
        """
        Read a text property of any type and decode it to str, never raising on
        the content. Returns None when the property is not set or not 8-bit.
        """
        return self._decode_property(window, name, self._read_property_bytes(window, atom, name))

    def _read_wm_class(self, window):
        """See _read_wm_class_noting_empty, which returns this and more."""
        return self._read_wm_class_noting_empty(window)[0]

    def _read_wm_class_noting_empty(self, window):
        """
        Return (pair, decodes_to_nothing): pair is WM_CLASS as described
        below, and decodes_to_nothing is True when the property is set and not
        empty but gives None (the walk counts such windows).

        The pair: WM_CLASS as an (instance, class) pair, or None if it is not set
        or holds no text. The two parts are split at their NUL bytes before
        decoding (see below), so each is decoded and limited on its own and a
        long instance part can never be taken for the class. A single string
        without a separator is used as both instance and class.

        None means what it meant when the whole value was decoded first and
        then split (_parse_wm_class): the value is empty, or holds no NUL and
        decodes to ''. A value with a NUL gives a pair, even of empty parts,
        as its decoded text held the NUL. The walk in _find_actual_window
        goes to the parent only for None (and no title). The control sequence
        limits differ from main here: a value that is only an over-long
        sequence decoded to '' on main (None) and is now kept as text (a pair).

        Each part starts in the initial state: a GR designation does not carry
        over a NUL, and for TEXT and other types each part is tested for valid
        UTF-8 on its own.

        At most _PROPERTY_READ_MAX_BYTES are read. Past that, a class part
        whose NUL is not within the read, or an instance part that runs past
        it, leaves the class unknown: ''. Keymap conditions are regular
        expressions on the class, so a prefix could match a condition the
        real class does not.
        """
        prop = self._read_property_bytes(window, self.Xatom.WM_CLASS, 'WM_CLASS')
        if prop is None:
            return None, False
        data, prop_type, cut = prop
        if isinstance(data, str):
            return _parse_wm_class(data), False
        if not data:
            return None, False
        # Split the raw bytes, never the decoded text. ICCCM types WM_CLASS as
        # STRING, and python-xlib reads it only as STRING and splits the raw
        # value on NUL; the same rule is used here for the other types, which
        # no reference defines. A NUL inside compound text segment data
        # therefore ends the part.
        first_nul = data.find(b'\0')
        if first_nul < 0 and cut:
            # The instance part runs past the bytes read (it is cut, and
            # logged): the class after it is not known
            return (self._decode_text(window, 'WM_CLASS instance', data, prop_type, cut), ''), False
        if first_nul < 0:
            only = self._decode_text(window, 'WM_CLASS', data, prop_type)
            if not only:
                return None, True
            return (only, only), False
        if first_nul == len(data) - 1 and not cut:
            only = self._decode_text(window, 'WM_CLASS', data[:first_nul], prop_type)
            return (only, only), False
        second_nul = data.find(b'\0', first_nul + 1)
        instance = self._decode_text(window, 'WM_CLASS instance', data[:first_nul], prop_type)
        if second_nul < 0 and cut:
            # The class part runs past the bytes read: it is not known. Keymap
            # conditions are regular expressions on the class, so a prefix
            # could match a condition the real class does not.
            return (instance, ''), False
        class_end = second_nul if second_nul >= 0 else len(data)
        wm_class = self._decode_text(window, 'WM_CLASS class', data[first_nul + 1:class_end], prop_type)
        return (instance, wm_class), False

    def _log_once_per_window(self, window, message, key=None):
        """Log a message the first time it applies to a window, not on every key
        press. With a key, messages that share it count as the same note."""
        note = (window.id, message if key is None else key)
        if note in self._logged_window_notes:
            return
        if len(self._logged_window_notes) >= self._MAX_LOGGED_WINDOW_NOTES:
            self._logged_window_notes.clear()
        self._logged_window_notes.add(note)
        error(f'{message} (window {window.id:#x})')
