#!/usr/bin/env python3
__version__ = '20261224'

# Reference for generating the protocol modules with pywayland scanner:
# https://github.com/flacjacket/pywayland/issues/8#issuecomment-987040284

# Protocol documentation:
# https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1

# pywayland method had a NotImplementedError for NewId argument,
# but PR #64 was merged. 


print("(--) Starting Toshy D-Bus service to monitor 'zwlr_foreign_toplevel_manager_v1'...", flush=True)

import os
import sys
import dbus
import time
import platform
import subprocess
import dbus.service
import dbus.mainloop.glib
import xwaykeyz.lib.logger

from pywayland.client import Display
from gi.repository import GLib
from dbus.exceptions import DBusException
from subprocess import DEVNULL
from xwaykeyz.lib.logger import debug, error

xwaykeyz.lib.logger.VERBOSE = True


# Independent module/script to create a D-Bus window context service in 
# a wlroots Wayland environment, which will be notified of window 
# focus changes by the Wayland compositor, as long as the compositor 
# implements the `wlr_foreign_toplevel_management_unstable_v1` protocol.

# Add paths to avoid errors like ModuleNotFoundError or ImportError
home_dir            = os.path.expanduser("~")
parent_folder_path  = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
current_folder_path = os.path.abspath(os.path.dirname(__file__))

sys.path.insert(0, current_folder_path)
sys.path.insert(0, parent_folder_path)

from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError

from toshy_common.pythonpath import prepend_to_pythonpath
prepend_to_pythonpath(parent_folder_path, current_folder_path)

# local imports now that path is prepped
from toshy_common.env_context import detect_environment
from toshy_common.companion_gate import (gate_companion, too_early_line, quoted,
                                            VERDICT_START, TOO_EARLY_EXIT_STATUS)
from toshy_common.companion_stop import CompanionStop
from toshy_common.wayland_string_decoding import check_and_fix_string_decoding, text_or_placeholder

# At start-up, before the Wayland display is connected: pywayland may drop a whole event whose
# title or app ID is not valid UTF-8, which would leave stale window info here.
debug(check_and_fix_string_decoding().summary())

from protocols.wlr_foreign_toplevel_management_unstable_v1.zwlr_foreign_toplevel_manager_v1 import (
    ZwlrForeignToplevelManagerV1,
    ZwlrForeignToplevelManagerV1Proxy,
    ZwlrForeignToplevelHandleV1
)

if os.name == 'posix' and os.geteuid() == 0:
    error("This app should not be run as root/superuser.")
    sys.exit(1)


# Establish our Wayland client global variable
wl_client = None

# The loop main() runs. From main() on, SIGINT, SIGQUIT and SIGTERM queue a quit on it (before
# that they exit at once), and the cleanup below runs after it has returned.
companion_stop = CompanionStop(GLib, debug)

def clean_shutdown(exit_status=0):
    """Stop with 'exit_status'. From a callback of the running loop, ask the loop to quit (the
    entry point calls this again once it has returned); otherwise disconnect and exit now."""
    if companion_stop.loop_is_running():
        companion_stop.request(exit_status)
        return
    if companion_stop.stop_requested() is not None:
        # A stop asked for first wins (a signal's 0 over a later "too early" 75)
        exit_status = companion_stop.stop_requested()
    if wl_client and wl_client.display:  # Check if the display is globally defined and initialized
        try:
            wl_client.display.disconnect()
        except Exception as e:
            error(f"Error disconnecting display: {e}")
    sys.exit(exit_status)


if platform.system() != 'Windows':
    companion_stop.install()
else:
    error(f'This is only meant to run on Linux. Exiting...')
    sys.exit(1)

# Set the process name now that we know we are on Linux
with open('/proc/self/comm', 'w') as f:
    f.write('toshy-wlr-dbus')


sep_reps        = 80
sep_char        = '='
separator       = sep_char * sep_reps

LOG_PFX = 'TOSHY_WLR_DBUS_SVC'

# Start in any Wayland session: whether the compositor offers the interface is found out after
# connecting. A session whose type cannot be resolved yet exits with the companion gate's
# "too early" status, and systemd starts the service again.
start_verdict, env_ctx = gate_companion('wlroots', detect_environment, debug, LOG_PFX)

# TODO: put the DE restriction back in place, find a way to identify wlroots compositors
if start_verdict.kind == VERDICT_START: # and env_ctx.DESKTOP_ENV not in ['kde', 'plasma', 'gnome', 'cinnamon']:
    pass
else:
    debug(f'{LOG_PFX}: Probably not a wlroots environment. Exiting.')
    time.sleep(2)
    sys.exit(0)


# debug("")
# debug(  f'Toshy Wlroots D-Bus service script sees this environment:'
#         f'\n\t{env_ctx.DISTRO_ID        = }'
#         f'\n\t{env_ctx.DISTRO_VER       = }'
#         f'\n\t{env_ctx.VARIANT_ID       = }'
#         f'\n\t{env_ctx.SESSION_TYPE     = }'
#         f'\n\t{env_ctx.DESKTOP_ENV      = }'
#         f'\n\t{env_ctx.DE_MAJ_VER       = }\n', ctx="CG")


TOSHY_WLR_DBUS_SVC_PATH         = '/org/toshy/Wlroots'
TOSHY_WLR_DBUS_SVC_IFACE        = 'org.toshy.Wlroots'

ERR_NO_WLR_APP_CLASS = "ERR_no_wlr_app_class"
ERR_NO_WLR_WDW_TITLE = "ERR_no_wlr_wdw_title"

COUNTDOWN_MS = 6000  # 6 seconds
countdown_timer = COUNTDOWN_MS
interface_is_bound = False
interface_is_available = True


def countdown_callback():
    global countdown_timer
    if interface_is_bound:
        return False  # Stop calling this function
    countdown_timer -= 100  # Decrement by 100ms
    if countdown_timer <= 0:
        debug("Failed to bind Wayland interface within timeout period. Wlroots exiting.")
        clean_shutdown()
    return True  # Continue calling this function


def check_interface_availability():
    global interface_is_available
    if not wl_client.toplevel_manager:  # Check if the interface is still available
        debug(f"{LOG_PFX}: Probably not a wlroots environment. Exiting.")
        interface_is_available = False
        clean_shutdown()  # Perform cleanup and shutdown
    if not wl_client.check_connection():  # Check if the connection to the Wayland server is still available
        debug("Wayland interface is not available. Wlroots going dormant.")
        interface_is_available = False
        clean_shutdown()  # Perform cleanup and shutdown
    return interface_is_available  # Continue calling this function if the interface is available


def destroy_handle(handle, window_info):
    """Send 'destroy' for a window's handle. A failure is logged, never raised."""
    try:
        handle.destroy()
    except Exception as destroy_err:
        error(f"{LOG_PFX}: Could not destroy the handle of the window with app_id "
              f"{window_info.get('app_id')!a} and title {window_info.get('title')!a}: {destroy_err!a}")


class WaylandClient:
    def __init__(self):
        self.display            = None
        self.registry           = None
        self.toplevel_manager   = None
        self.wl_fd              = None

        self.wdw_handles_dct    = {}
        self.active_handle      = None
        self.active_app_class   = ERR_NO_WLR_APP_CLASS
        self.active_wdw_title   = ERR_NO_WLR_WDW_TITLE

    def connect(self):
        try:
            self.display = Display()
            self.display.connect()
            self.wl_fd = self.display.get_fd()
            self.registry = self.display.get_registry()
            self.registry.dispatcher["global"] = self.handle_registry_global
            self.display.roundtrip()
        except Exception as e:
            # A Wayland session that cannot be reached yet is "too early": systemd starts the
            # service again (status 0 would not). A compositor that answers but lacks the
            # interface is still "not a wlroots environment" (exit 0, below).
            wayland_display = os.environ.get('WAYLAND_DISPLAY') or ''
            error(too_early_line(LOG_PFX, f"cannot connect to the Wayland display "
                                            f"(WAYLAND_DISPLAY={quoted(wayland_display)}): {e}"))
            clean_shutdown(TOO_EARLY_EXIT_STATUS)

    def handle_registry_global(self, registry, id_, interface_name, version):
        global interface_is_bound
        if interface_name == 'zwlr_foreign_toplevel_manager_v1':
            # Never above the version the generated module implements: a newer compositor would
            # otherwise send events the module has no entry for
            bind_version = min(version, ZwlrForeignToplevelManagerV1.version)
            self.toplevel_manager = registry.bind(id_, ZwlrForeignToplevelManagerV1, bind_version)
            self.toplevel_manager.dispatcher["toplevel"] = self.handle_toplevel_event
            self.toplevel_manager.dispatcher["finished"] = self.handle_manager_finished
            interface_is_bound = True
            # run the kickstart script here to generate a KWin event (hopefully)
            kickstart_script    = 'toshy-kwin-script-kickstart.sh'
            kickstart_cmd       = os.path.join(home_dir, '.config', 'toshy', 'scripts', kickstart_script)
            if companion_stop.stop_requested() is not None:
                return      # stopping: launch nothing
            try:
                # 'wlroots': the context service the kickstart asks whether it holds a window
                subprocess.Popen([kickstart_cmd, 'wlroots'], stderr=DEVNULL, stdout=DEVNULL)
            except subprocess.CalledProcessError as proc_err:
                error(f"Problem running the kickstart script: {proc_err}")
            except FileNotFoundError as file_err:
                error(f"Kickstart script not found:\n\t{file_err}")

    def handle_toplevel_event(self, toplevel_manager, toplevel_handle):

        # Initialize the dictionary entry with default values to avoid KeyError
        self.wdw_handles_dct[toplevel_handle] = {
            'app_id': ERR_NO_WLR_APP_CLASS,
            'title': ERR_NO_WLR_WDW_TITLE
        }

        toplevel_handle.dispatcher["app_id"]            = self.handle_app_id_change
        toplevel_handle.dispatcher["title"]             = self.handle_title_change
        toplevel_handle.dispatcher['closed']            = self.handle_window_closed
        toplevel_handle.dispatcher['state']             = self.handle_state_change

    def handle_manager_finished(self, toplevel_manager):
        """The compositor is done with the toplevel manager and has destroyed it."""
        debug(f"{LOG_PFX}: The compositor sent 'finished' for the toplevel manager.")
        # Nothing the service still holds can be kept current: answer with the placeholders
        self.active_handle      = None
        self.active_app_class   = ERR_NO_WLR_APP_CLASS
        self.active_wdw_title   = ERR_NO_WLR_WDW_TITLE
        held_windows = list(self.wdw_handles_dct.items())
        self.wdw_handles_dct.clear()
        for handle, window_info in held_windows:
            destroy_handle(handle, window_info)
        # The manager has no destroy request; pywayland's destroy() frees only the client side
        try:
            toplevel_manager.destroy()
        except Exception as destroy_err:
            error(f"{LOG_PFX}: Could not free the toplevel manager: {destroy_err!a}")
        # Without a manager, check_interface_availability() shuts the service down on its next
        # run (within a second), outside this Wayland event, as when the manager is missing
        self.toplevel_manager = None

    def handle_app_id_change(self, handle, app_id):
        if handle not in self.wdw_handles_dct:
            return      # a closed window (an event queued behind 'closed'): nothing to update
        app_id = text_or_placeholder(app_id, ERR_NO_WLR_APP_CLASS)
        self.wdw_handles_dct[handle]['app_id'] = app_id
        # Don't rely only on state handler to set active window info in asynchronous event situations
        # Only update active window app_id if this event is for the active handle
        if handle == self.active_handle:
            self.active_app_class = app_id

    def handle_title_change(self, handle, title):
        if handle not in self.wdw_handles_dct:
            return      # a closed window (an event queued behind 'closed'): nothing to update
        title = text_or_placeholder(title, ERR_NO_WLR_WDW_TITLE)
        self.wdw_handles_dct[handle]['title'] = title
        # Don't rely only on state handler to set active window info in asynchronous event situations
        # Only update active window title if this event is for the active handle
        if handle == self.active_handle:
            self.active_wdw_title = title

    def handle_window_closed(self, handle):
        window_info = self.wdw_handles_dct.pop(handle, None)
        # A closed window must not stay the answer until another window is activated
        if handle == self.active_handle:
            self.active_handle      = None
            self.active_app_class   = ERR_NO_WLR_APP_CLASS
            self.active_wdw_title   = ERR_NO_WLR_WDW_TITLE
        # The protocol asks the client to destroy the handle after 'closed', so the compositor
        # can free it. A handle closed a second time (already destroyed) is left alone.
        if window_info is not None:
            destroy_handle(handle, window_info)

    def handle_state_change(self, handle, states_bytes):
        states = []
        if isinstance(states_bytes, bytes):
            states = list(states_bytes)
        if ZwlrForeignToplevelHandleV1.state.activated.value in states:
            # A closed or unknown window gets the placeholders and does not become the active handle
            window_info = self.wdw_handles_dct.get(handle)
            if window_info is None:
                self.active_handle      = None
                self.active_app_class   = ERR_NO_WLR_APP_CLASS
                self.active_wdw_title   = ERR_NO_WLR_WDW_TITLE
                return
            self.active_handle = handle
            self.active_app_class = text_or_placeholder(window_info.get('app_id'), ERR_NO_WLR_APP_CLASS)
            self.active_wdw_title = text_or_placeholder(window_info.get('title'), ERR_NO_WLR_WDW_TITLE)
            # print()
            # print(f"Active app class: '{self.active_app_class}'")
            # print(f"Active window title: '{self.active_wdw_title}'")
            # self.print_running_applications()
        elif handle == self.active_handle:
            # No toplevel has the keyboard (a layer-shell surface or an empty workspace has it)
            self.active_handle      = None
            self.active_app_class   = ERR_NO_WLR_APP_CLASS
            self.active_wdw_title   = ERR_NO_WLR_WDW_TITLE

    def check_connection(self):
        try:
            ret = self.display.flush()
            if ret == -1:
                error("Wayland connection check: flush failed")
                return False
        except Exception as e:
            error(f"Wayland connection lost: {e}")
            return False
        return True

    def print_running_applications(self):
        print("\nList of running applications:")
        print(f"{'App ID':<30} {'Title':<50}")
        print("-" * 80)
        for handle, info in self.wdw_handles_dct.items():
            app_id = info.get('app_id', ERR_NO_WLR_APP_CLASS)
            title = info.get('title', ERR_NO_WLR_WDW_TITLE)
            print(f"{app_id:<30} {title:<50}")
        print()


class DBUS_Object(dbus.service.Object):
    """Class to handle D-Bus interactions"""
    def __init__(self, session_bus, object_path, interface_name):
        super().__init__(session_bus, object_path)
        self.interface_name     = interface_name
        self.dbus_svc_bus_name  = dbus.service.BusName(interface_name, bus=session_bus)

    @dbus.service.method(TOSHY_WLR_DBUS_SVC_IFACE, out_signature='a{sv}')
    def GetActiveWindow(self):
        # debug(f'{LOG_PFX}: GetActiveWindow() called...')
        return {'app_id':   text_or_placeholder(wl_client.active_app_class, ERR_NO_WLR_APP_CLASS),
                'title':    text_or_placeholder(wl_client.active_wdw_title, ERR_NO_WLR_WDW_TITLE)}


def wayland_event_callback(fd, condition, display: Display):
    if condition & GLib.IO_ERR or condition & GLib.IO_HUP:
        error("Wayland display file descriptor is no longer valid.")
        clean_shutdown()  # Perform cleanup and shutdown
        return False  # Stop calling this function
    if condition & GLib.IO_IN:
        # Use read() + dispatch() instead of roundtrip() to avoid blocking loop
        # read() reads events from the FD into the queue
        # dispatch() processes queued events and returns immediately
        display.read()
        display.dispatch()
    return True


def main():
    companion_stop.defer_to_loop()     # a signal from here on queues the quit

    # Initialize the D-Bus main loop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    # Connect to the session bus
    session_bus = dbus.SessionBus()

    # Create the DBUS_Object
    try:
        DBUS_Object(session_bus, TOSHY_WLR_DBUS_SVC_PATH, TOSHY_WLR_DBUS_SVC_IFACE)
    except DBusException as dbus_error:
        error(f"{LOG_PFX}: Error occurred while creating D-Bus service object:\n\t{dbus_error}")
        clean_shutdown()

    # A stop asked for during start-up ends it here, and at the checks below (the entry point
    # disconnects the display and exits with its status)
    if companion_stop.stop_requested() is not None:
        return companion_stop.stop_requested()

    global wl_client        # Is this necessary?
    wl_client = WaylandClient()
    wl_client.connect()     # This connects display, gets registry, and also gets file descriptor
    if companion_stop.stop_requested() is not None:
        return companion_stop.stop_requested()

    GLib.io_add_watch(wl_client.wl_fd, GLib.IO_IN, wayland_event_callback, wl_client.display)

    wl_client.display.roundtrip() # get the event cycle started (callback never gets called without this)
    if companion_stop.stop_requested() is not None:
        return companion_stop.stop_requested()

    # Add the countdown callback to the GLib main loop with a 100ms interval
    GLib.timeout_add(100, countdown_callback)

    # Add the periodic check to the GLib main loop with a 1-second interval
    GLib.timeout_add_seconds(1, check_interface_availability)

    # Run the main loop until a stop is asked for
    # dbus.mainloop.glib.DBusGMainLoop().run()
    return companion_stop.run()


if __name__ == "__main__":
    loop_exit_status = main()
    # After main() is done: disconnect and exit, on the main thread
    clean_shutdown(loop_exit_status)

# End of file #
