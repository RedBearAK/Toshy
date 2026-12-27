"""
The window of the Tk preferences app: the services panel, the tabs, and the bottom line.

toshy_gui/gui_tk/tk_window.py

Tk may be used from the main thread only. Other threads (the monitors, the service actions) hand
over a function with 'in_main_thread', and the window runs it from its own loop.

The controls never write a value that was only shown: Tk runs a control's command when the user
clicks it, not when its variable is set.
"""

__version__ = '20261226'

import os
import time
import queue
import sqlite3
import threading
import traceback
import tkinter as tk

from tkinter import ttk

from toshy_common import control_texts
from toshy_common.logger import debug, error

from toshy_gui.gui_tk.tk_look import Look, apply_scaling
from toshy_gui.gui_tk.tk_options import KeyboardTab, OptionsTab, OverlaysTab, SwitchButton, attribute_access
from toshy_gui.gui_tk.tk_services import ServicesPanel
from toshy_gui.gui_tk.tk_startup import StartupTab
from toshy_gui.gui_tk.tk_widgets import ScrolledPage, close_on_key

APP_CLASS_NAME          = 'Toshy-Prefs'
ICON_FILE               = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                        'resources', 'toshy_app_icon_rainbow_512px.png')
QUEUE_INTERVAL_MS       = 100
# Room for the title bar and panels, and for the window's borders
SCREEN_HEIGHT_ALLOWANCE = 70
SCREEN_WIDTH_ALLOWANCE  = 10
# With systemd, nothing reports that the services were enabled or disabled. It is read again with
# each report of their status, and when the window gets the focus, then at most this often.
AUTOSTART_READ_SECONDS  = 3

TABS = (
    ('Options',             OptionsTab),
    ('Keyboard',            KeyboardTab),
    ('Overlays',            OverlaysTab),
    ('Startup and Tools',   StartupTab),
)


class PreferencesWindow:
    """Builds the window. 'run' shows it until the user closes it."""

    def __init__(self, cnfg, runtime, service_manager, ntfy, desktop_env: 'str', app_version: 'str'):
        self.cnfg               = cnfg
        self.runtime            = runtime
        self.service_manager    = service_manager
        self.ntfy               = ntfy
        self.desktop_env        = desktop_env
        self.main_thread_queue  = queue.Queue()
        self.working            = False
        self.action_count       = 0         # goes up at the start and at the end of each
        self.work_controls      = []        # disabled while a service action runs
        self.wide_parts         = []        # stacked on a screen too narrow for them
        self.autostart_read_at  = time.monotonic()

        # The class name is what task switchers show
        self.root = tk.Tk(className=APP_CLASS_NAME)
        self.root.withdraw()
        self.root.title('Toshy Preferences')
        self.root.option_add('*Toplevel.className', APP_CLASS_NAME)
        self._set_icon()
        apply_scaling(self.root)
        self.look = Look(self.root)
        self.look.set_dark(cnfg.gui_dark_theme)
        self._add_content(app_version)
        self._place()
        self.root.bind('<Control-w>', close_on_key)
        self.root.bind('<FocusIn>', self._on_focus)
        self.root.after(QUEUE_INTERVAL_MS, self._run_queue)

    # ---- Building -----------------------------------------------------------

    def _set_icon(self):
        try:
            # Pillow, because the Tk of CentOS 7 cannot read PNG files
            from PIL import Image, ImageTk
            self.icon_image = ImageTk.PhotoImage(Image.open(ICON_FILE), master=self.root)
            self.root.wm_iconphoto(True, self.icon_image)
        except (ImportError, OSError, tk.TclError) as icon_err:
            debug(f"Could not set the window icon: {icon_err}")

    def _add_content(self, app_version: 'str'):
        frame = ttk.Frame(self.root, padding=('9p', '6p'))
        frame.pack(fill=tk.BOTH, expand=True)
        # The bottom line's text, which changes with the control under the pointer
        self.hint = tk.StringVar(self.root, control_texts.SETTINGS_IMMEDIATE_TEXT)

        self.services = ServicesPanel(frame, self)
        self.services.pack(side=tk.TOP, fill=tk.X, pady=(0, '5p'))

        bottom = ttk.Frame(frame)
        bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=('4p', 0))
        self.theme_switch = SwitchButton(
            ttk.Frame(bottom), self, 'Dark Theme', *attribute_access(self.cnfg, 'gui_dark_theme'))
        self.theme_switch.button.master.pack(side=tk.RIGHT)
        if not self.look.has_dark:
            self.theme_switch.button.state(['disabled'])
        ttk.Label(bottom, textvariable=self.hint).pack(anchor=tk.W)
        ttk.Label(bottom, text=f'App Version {app_version}').pack(anchor=tk.W)

        self.notebook = ttk.Notebook(frame)
        self.notebook.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.notebook.enable_traversal()
        self.pages, self.tabs = [], {}
        for name, tab_class in TABS:
            page = ScrolledPage(self.notebook)
            tab = tab_class(page.body, self)
            tab.pack(fill=tk.BOTH, expand=True)
            self.notebook.add(page, text=name)
            self.pages.append(page)
            self.tabs[name] = tab

    def _place(self):
        """The size of the content, but no more than the screen has; in the middle, a bit higher."""
        self.root.update_idletasks()
        screen_width, screen_height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if self.root.winfo_reqwidth() > screen_width - SCREEN_WIDTH_ALLOWANCE:
            for part in self.wide_parts:
                part.stack()
            self.root.update_idletasks()
        width   = min(self.root.winfo_reqwidth(), screen_width - SCREEN_WIDTH_ALLOWANCE)
        height  = min(self.root.winfo_reqheight(), screen_height - SCREEN_HEIGHT_ALLOWANCE)
        left    = (screen_width - width) // 2
        top     = (screen_height - height) // 3
        self.root.geometry(f'{width}x{height}+{left}+{top}')
        self.root.minsize(width, min(height, screen_height // 2))

    # ---- For the controls ---------------------------------------------------

    def add_hint(self, widget, text: 'str'):
        """Show a text in the bottom line while the pointer is on a control."""
        if not text:
            return
        widget.bind('<Enter>', lambda _event: self.hint.set(text))
        widget.bind('<Leave>', lambda _event: self.hint.set(control_texts.SETTINGS_IMMEDIATE_TEXT))

    def notify(self, message: 'str', **options):
        """Send a notification, without waiting for the program that sends it."""
        threading.Thread(target=self.ntfy.send_notification, args=(message,), kwargs=options,
                            daemon=True).start()

    def change(self, get_value, set_value, new_value, on_saved=None):
        """Save the user's new value of one preference. All preferences are stored together, so
        they are read again first: a change by another program a moment ago is not undone."""
        saved = False
        try:
            self.cnfg.load_settings()
            if get_value() != new_value:
                set_value(new_value)
                self.cnfg.save_settings()
                saved = True
        except sqlite3.Error as db_err:
            error(f"The setting could not be saved: {db_err}")
            self.notify(f"The setting could not be saved: {db_err}", urgency='critical')
        try:
            self.cnfg.load_settings()       # what is stored now, also when saving failed
        except sqlite3.Error as db_err:
            error(f"The settings could not be read: {db_err}")
        self.show_settings()
        if saved and on_saved is not None:
            on_saved(new_value)

    def start_work(self, action):
        """Run a service action, which takes seconds, in a thread. One at a time. The thread is
        no daemon, so an action is finished even if the window is closed meanwhile."""
        if self.working:
            return
        self.working = True
        self.action_count += 1
        for control in self.work_controls:
            control.state(['disabled'])

        def work():
            try:
                action()
            except Exception:
                error(f"A service action failed:\n{traceback.format_exc()}")
            finally:
                self.in_main_thread(self._end_work)

        threading.Thread(target=work).start()

    def _end_work(self):
        self.working = False
        self.action_count += 1
        for control in self.work_controls:
            control.state(['!disabled'])
        self._read_autostart()

    # ---- Changes from outside -----------------------------------------------

    def in_main_thread(self, function, *args):
        """For other threads: have the window call a function soon."""
        self.main_thread_queue.put((function, args))

    def _run_queue(self):
        try:
            while True:
                function, args = self.main_thread_queue.get_nowait()
                function(*args)
        except queue.Empty:
            pass
        finally:
            self.root.after(QUEUE_INTERVAL_MS, self._run_queue)

    def show_settings(self):
        """Show the current settings in all controls. Saves nothing."""
        self.look.set_dark(self.cnfg.gui_dark_theme)
        self.theme_switch.show_settings()
        for tab in self.tabs.values():
            tab.show_settings()

    def on_service_report(self, config_status: 'str', session_status: 'str'):
        """Called by the service monitor, in its thread."""
        self.in_main_thread(self.services.show_status, config_status, session_status)
        self.tabs['Startup and Tools'].read_autostart()

    def _read_autostart(self):
        threading.Thread(target=self.tabs['Startup and Tools'].read_autostart, daemon=True).start()

    def _on_focus(self, _event):
        now = time.monotonic()
        if self.runtime.is_systemd and now - self.autostart_read_at > AUTOSTART_READ_SECONDS:
            self.autostart_read_at = now
            self._read_autostart()

    # -------------------------------------------------------------------------

    def run(self):
        self.root.deiconify()
        self.root.mainloop()

# End of file #
