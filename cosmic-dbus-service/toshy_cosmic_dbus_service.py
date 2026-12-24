#!/usr/bin/env python3
__version__ = '20261224'

# Reference for generating the protocol modules with pywayland scanner:
# https://github.com/flacjacket/pywayland/issues/8#issuecomment-987040284

# Protocol documentation (original on which COSMIC variant is based):
# https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1

# COSMIC protocol specification XML files:
# https://github.com/pop-os/cosmic-protocols/blob/main/unstable/cosmic-toplevel-info-unstable-v1.xml
# https://github.com/pop-os/cosmic-protocols/blob/main/unstable/cosmic-workspace-unstable-v1.xml

# pywayland method had a NotImplementedError for NewId argument,
# but PR #64 was merged. 


print("(--) Starting Toshy D-Bus service to monitor 'zcosmic_toplevel_info_v1'...", flush=True)

import os
import sys
import dbus
import time
import struct
import platform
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

from protocols.cosmic_toplevel_info_unstable_v1.zcosmic_toplevel_info_v1 import (
    ZcosmicToplevelInfoV1,
    ZcosmicToplevelInfoV1Proxy,
    ZcosmicToplevelHandleV1
)

# COSMIC protocol update has shifted to involving 'ext_foreign_toplevel_list_v1' interface.
from protocols.ext_foreign_toplevel_list_v1.ext_foreign_toplevel_list_v1 import (
    ExtForeignToplevelListV1,
    ExtForeignToplevelListV1Proxy,
    ExtForeignToplevelHandleV1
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
    f.write('toshy-csmc-dbus')


sep_reps        = 80
sep_char        = '='
separator       = sep_char * sep_reps

LOG_PFX = 'TOSHY_COSMIC_DBUS_SVC'

# Start in a Wayland session whose desktop is COSMIC. A session that cannot be told yet
# (no session type resolved, or no desktop or window manager identified) exits with the
# companion gate's "too early" status, and systemd starts the service again.
start_verdict, env_ctx = gate_companion('cosmic', detect_environment, debug, LOG_PFX)

if start_verdict.kind != VERDICT_START:
    debug(f'{LOG_PFX}: Probably not COSMIC desktop environment. Exiting.')
    time.sleep(2)
    sys.exit(0)


# debug("")
# debug(  f'Toshy COSMIC D-Bus service script sees this environment:'
#         f'\n\t{env_ctx.DISTRO_ID        = }'
#         f'\n\t{env_ctx.DISTRO_VER       = }'
#         f'\n\t{env_ctx.VARIANT_ID       = }'
#         f'\n\t{env_ctx.SESSION_TYPE     = }'
#         f'\n\t{env_ctx.DESKTOP_ENV      = }'
#         f'\n\t{env_ctx.DE_MAJ_VER       = }\n', ctx="CG")


TOSHY_COSMIC_DBUS_SVC_PATH      = '/org/toshy/Cosmic'
TOSHY_COSMIC_DBUS_SVC_IFACE     = 'org.toshy.Cosmic'

ERR_NO_COSMIC_APP_CLASS = "ERR_no_cosmic_app_class"
ERR_NO_COSMIC_WDW_TITLE = "ERR_no_cosmic_wdw_title"

# Create a mapping of state values to their names
STATE_MAP = {
    0: "maximized",
    1: "minimized",
    2: "activated",
    3: "fullscreen",
    4: "sticky"  # Since version 2
}


def destroy_handle(handle, window_info):
    """Send 'destroy' for a closed window's handle. A failure is logged, never raised."""
    try:
        handle.destroy()
    except Exception as destroy_err:
        error(f"{LOG_PFX}: Could not destroy a handle of the closed window with app_id "
              f"{window_info.get('app_id')!a} and title {window_info.get('title')!a}: {destroy_err!a}")


class WaylandClient:
    def __init__(self):
        self.display                            = None
        self.wl_fd                              = None
        self.registry                           = None
        self.cosmic_protocol_ver                = None

        self.cosmic_toplvl_mgr: ZcosmicToplevelInfoV1Proxy      = None
        self.foreign_toplvl_mgr: ExtForeignToplevelListV1Proxy  = None

        self.wdw_handles_dct                    = {}
        self.cosmic_to_foreign_map              = {}
        self.active_foreign_handle              = None
        self.active_app_class                   = ERR_NO_COSMIC_APP_CLASS
        self.active_wdw_title                   = ERR_NO_COSMIC_WDW_TITLE

    def print_running_applications(self):
        """Print a complete list of running applications."""
        print("\nFull list of running application classes (not windows):")
        print(f"{'App ID':<30} {'Title':<50}")
        print("-" * 80)
        for handle, info in self.wdw_handles_dct.items():
            app_id = info.get('app_id', ERR_NO_COSMIC_APP_CLASS)
            title  = info.get('title', ERR_NO_COSMIC_WDW_TITLE)
            # print(f"{handle}")
            print(f"{app_id:<30} {title:<50}")
        print()

    def connect(self):
        try:
            self.display = Display()
            self.display.connect()
            self.wl_fd = self.display.get_fd()
            self.registry = self.display.get_registry()
            self.registry.dispatcher['global'] = self.handle_registry_global
            self.display.roundtrip()
        except Exception as e:
            # The gate found a COSMIC session, so the compositor is coming: not reachable
            # yet is "too early", and systemd starts the service again (status 0 would not)
            wayland_display = os.environ.get('WAYLAND_DISPLAY') or ''
            debug(too_early_line(LOG_PFX, f"cannot connect to the Wayland display "
                                            f"(WAYLAND_DISPLAY={quoted(wayland_display)}): {e}"))
            clean_shutdown(TOO_EARLY_EXIT_STATUS)

    def handle_registry_global(self, registry, id_, interface_name, version):
        # COSMIC is using their own namespace instead of 'zwlr_foreign_toplevel_manager_v1'
        # Each global is bound at no more than the version the generated module implements: a newer
        # compositor would otherwise send events the module has no entry for
        if interface_name == 'zcosmic_toplevel_info_v1':
            version = min(version, ZcosmicToplevelInfoV1.version)
            self.cosmic_protocol_ver = version
            self.cosmic_toplvl_mgr = registry.bind(id_, ZcosmicToplevelInfoV1, version)
            if version == 1:
                # Generated protocol modules are no longer compatible with this version
                self.cosmic_toplvl_mgr.dispatcher["toplevel"] = self.handle_toplevel_event_v1
            elif version >= 2:
                # Windows come from 'ext_foreign_toplevel_list_v1'. That global may have been bound
                # first, and the roundtrip below may already have announced windows, which are
                # tracked without a COSMIC handle until now: request theirs.
                for foreign_toplvl_handle in list(self.wdw_handles_dct):
                    self.attach_cosmic_handle(foreign_toplvl_handle)
        if interface_name == 'ext_foreign_toplevel_list_v1':
            print(f"Subscribing to 'toplevel' events from foreign toplevel manager...")
            self.foreign_toplvl_mgr = registry.bind(id_, ExtForeignToplevelListV1,
                                                    min(version, ExtForeignToplevelListV1.version))
            self.foreign_toplvl_mgr.dispatcher['toplevel'] = self.handle_toplevel_event_v2
        self.display.roundtrip()

    def handle_toplevel_event_v2(self,
                foreign_toplvl_mgr: ExtForeignToplevelListV1Proxy,
                foreign_toplvl_handle: ExtForeignToplevelHandleV1):
        """Track a window announced by the foreign toplevel list, and request its COSMIC handle."""

        # The foreign handle is the window's key. Its entry and listeners do not depend on the
        # COSMIC info manager, which may not be bound yet (the globals can come in either order).
        self.wdw_handles_dct[foreign_toplvl_handle] = {
            'cosmic_handle':    None,
            'app_id':           None,
            'title':            None,
            'state':            None,
            'ready':            False,  # Mark as false until all properties are received
        }

        # Event listeners for the foreign toplevel handle
        # (cosmic toplevel handle will never emit these events now, they are deprecated since v2)
        foreign_toplvl_handle.dispatcher['title']       = self.handle_title_change
        foreign_toplvl_handle.dispatcher['app_id']      = self.handle_app_id_change
        foreign_toplvl_handle.dispatcher['closed']      = self.handle_window_closed

        self.attach_cosmic_handle(foreign_toplvl_handle)

    def attach_cosmic_handle(self, foreign_toplvl_handle):
        """Request the COSMIC handle (which has the state events) for a tracked foreign handle, once
        the info manager is bound at version 2 or later. Does nothing before that, on version 1 (no
        such request there), for an unknown window, or for one that already has its handle."""
        if self.cosmic_toplvl_mgr is None or self.cosmic_protocol_ver is None or self.cosmic_protocol_ver < 2:
            return
        window_info = self.wdw_handles_dct.get(foreign_toplvl_handle)
        if window_info is None or window_info.get('cosmic_handle') is not None:
            return
        try:
            cosmic_toplvl_handle: ZcosmicToplevelHandleV1 = (
                self.cosmic_toplvl_mgr.get_cosmic_toplevel(foreign_toplvl_handle))
        except Exception as request_err:
            error(f"{LOG_PFX}: Could not request the COSMIC handle for the window with app_id "
                  f"{window_info.get('app_id')!a}: {request_err!a}")
            return
        window_info['cosmic_handle'] = cosmic_toplvl_handle

        # Store a reverse mapping from COSMIC handle to foreign handle
        # (We are dealing with two different handles for each toplevel window.)
        self.cosmic_to_foreign_map[cosmic_toplvl_handle] = foreign_toplvl_handle

        # Event listeners for v2 cosmic toplevel handle
        # (foreign toplevel handle does not have the state events)
        cosmic_toplvl_handle.dispatcher['state']        = self.handle_state_change

    def handle_toplevel_event_v1(self,
                                toplevel_manager: ZcosmicToplevelInfoV1Proxy,
                                toplevel_handle: ZcosmicToplevelHandleV1):
        # On version 1 the COSMIC handle is the window's key; its entry exists from the start, so
        # an event for a handle without an entry is one queued behind 'closed'
        self.wdw_handles_dct[toplevel_handle] = {
            'cosmic_handle':    None,
            'app_id':           None,
            'title':            None,
            'state':            None,
            'ready':            False,
        }
        toplevel_handle.dispatcher['app_id']    = self.handle_app_id_change
        toplevel_handle.dispatcher['title']     = self.handle_title_change
        toplevel_handle.dispatcher['closed']    = self.handle_window_closed
        toplevel_handle.dispatcher['state']     = self.handle_state_change

    def handle_app_id_change(self, handle, app_id):
        if handle not in self.wdw_handles_dct:
            return      # a closed window (an event queued behind 'closed'): nothing to update
        app_id = text_or_placeholder(app_id, ERR_NO_COSMIC_APP_CLASS)
        self.wdw_handles_dct[handle]['app_id'] = app_id
        # Deal with possible out-of-order Wayland events
        if handle == self.active_foreign_handle:
            self.active_app_class = app_id

    def handle_title_change(self, handle, title):
        if handle not in self.wdw_handles_dct:
            return      # a closed window (an event queued behind 'closed'): nothing to update
        title = text_or_placeholder(title, ERR_NO_COSMIC_WDW_TITLE)
        self.wdw_handles_dct[handle]['title'] = title
        # Deal with possible out-of-order Wayland events
        if handle == self.active_foreign_handle:
            self.active_wdw_title = title

    def handle_window_closed(self, handle):
        """Remove window from local state."""

        # A closed window must not stay the answer until another window is activated
        if handle is not None and handle == self.active_foreign_handle:
            self.active_foreign_handle  = None
            self.active_app_class       = ERR_NO_COSMIC_APP_CLASS
            self.active_wdw_title       = ERR_NO_COSMIC_WDW_TITLE

        # The window's entry: keyed by the foreign handle on version 2 and up (it holds the COSMIC
        # extension handle), by the COSMIC handle itself on version 1
        window_info = self.wdw_handles_dct.pop(handle, None)
        if window_info is None:
            return      # closed a second time, or never tracked: nothing to remove or destroy
        print(f"Window has been closed:\n  {handle}")

        cosmic_handle = window_info.get('cosmic_handle')
        if cosmic_handle is not None:
            self.cosmic_to_foreign_map.pop(cosmic_handle, None)

        # The protocols ask the client to destroy the handles after 'closed', so the compositor
        # can free them: the COSMIC extension handle first, then the handle it extends
        for closed_handle in (cosmic_handle, handle):
            if closed_handle is not None:
                destroy_handle(closed_handle, window_info)

    def handle_state_change(self, handle, states_bytes):
        """Track active window app class and title based on state changes."""

        # An empty array, or the all-zeroes one ('maximized' alone), is not filtered out: for the
        # active window it means the window lost activation, handled below

        # Process states_bytes as an array of 4-byte (32-bit) integers
        # Interpret 4 bytes as an integer (little-endian arrays?)
        state_values = []
        if isinstance(states_bytes, bytes):
            if len(states_bytes) % 4:
                debug(f'{LOG_PFX}: Ignoring a state array of invalid length {len(states_bytes)}.')
                return
            state_values = list(struct.unpack(f'{len(states_bytes)//4}I', states_bytes))

        # Convert state values to their corresponding names
        state_names = [STATE_MAP.get(state, f"Unknown state: {state}") for state in state_values]

        # print()
        # print(f"{'State change event (bytes):':<30}",   f"{states_bytes}")
        # print(f"{'State change event (values):':<30}",  f"{state_values}")
        # print(f"{'State change event (names):':<30}",   f"{state_names}")

        # The window's key in 'wdw_handles_dct' (and in 'active_foreign_handle'): the foreign handle
        # the COSMIC handle maps to on version 2 and up (None if unknown), the handle itself on version 1
        window_handle = None

        if self.cosmic_protocol_ver is None:
            return      # no info manager bound yet, so no COSMIC handle can have sent this
        elif self.cosmic_protocol_ver >= 2:
            window_handle = self.cosmic_to_foreign_map.get(handle)
        elif self.cosmic_protocol_ver == 1:
            window_handle = handle
        else:
            return

        if ZcosmicToplevelHandleV1.state.activated.value in state_values:

            # An unknown or closed window, or one whose app_id or title has not arrived yet,
            # gets the placeholders, never the previous window's values or only half of them
            window_info = self.wdw_handles_dct.get(window_handle) or {}
            self.active_foreign_handle = window_handle
            self.active_app_class = text_or_placeholder(window_info.get('app_id'), ERR_NO_COSMIC_APP_CLASS)
            self.active_wdw_title = text_or_placeholder(window_info.get('title'), ERR_NO_COSMIC_WDW_TITLE)

            # self.print_running_applications()  # Print the list of running applications
            # print()
            # print("#" * 80)
            # print(f"{'Active app class:':<30}", f"'{self.active_app_class}'")
            # print(f"{'Active window title:':<30}", f"'{self.active_wdw_title}'")
            # print("#" * 80)
        elif window_handle is not None and window_handle == self.active_foreign_handle:
            # No toplevel has the keyboard (a layer-shell surface or an empty workspace has it)
            self.active_foreign_handle  = None
            self.active_app_class       = ERR_NO_COSMIC_APP_CLASS
            self.active_wdw_title       = ERR_NO_COSMIC_WDW_TITLE


class DBUS_Object(dbus.service.Object):
    """Class to handle D-Bus interactions"""
    def __init__(self, session_bus, object_path, interface_name):
        super().__init__(session_bus, object_path)
        self.interface_name     = interface_name
        self.dbus_svc_bus_name  = dbus.service.BusName(interface_name, bus=session_bus)

    @dbus.service.method(TOSHY_COSMIC_DBUS_SVC_IFACE, out_signature='a{sv}')
    def GetActiveWindow(self):
        # debug(f'{LOG_PFX}: GetActiveWindow() called...')
        return {'app_id':   text_or_placeholder(wl_client.active_app_class, ERR_NO_COSMIC_APP_CLASS),
                'title':    text_or_placeholder(wl_client.active_wdw_title, ERR_NO_COSMIC_WDW_TITLE)}


def wayland_event_callback(fd, condition, display: Display):
    if condition & GLib.IO_ERR or condition & GLib.IO_HUP:
        error("Wayland display file descriptor is no longer valid.")
        clean_shutdown()  # Perform cleanup and shutdown
        return False  # Stop calling this function
    if condition & GLib.IO_IN:
        # display.dispatch()    # dispatch() fails to prompt new events to appear
        # dispatch() also seems to trigger the callback to get called many times in a loop,
        # but without any new useful events appearing, while roundtrip() just shows
        # the new events that I need to see, as they happen.
        display.roundtrip()     # gets new events to appear immediately
    return True


def main():
    companion_stop.defer_to_loop()     # a signal from here on queues the quit

    # Initialize the D-Bus main loop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    # Connect to the session bus
    session_bus = dbus.SessionBus()

    # Create the DBUS_Object
    try:
        DBUS_Object(session_bus, TOSHY_COSMIC_DBUS_SVC_PATH, TOSHY_COSMIC_DBUS_SVC_IFACE)
    except DBusException as dbus_error:
        error(f"{LOG_PFX}: Error occurred while creating D-Bus service object:\n\t{dbus_error}")
        sys.exit(1)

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

    # Run the main loop until a stop is asked for
    # dbus.mainloop.glib.DBusGMainLoop().run()
    return companion_stop.run()


if __name__ == "__main__":
    loop_exit_status = main()
    # After main() is done: disconnect and exit, on the main thread
    clean_shutdown(loop_exit_status)

# End of file #
