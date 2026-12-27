"""
The "Startup and Tools" tab of the Tk preferences app: autostart settings, tray icon set, tools.

toshy_gui/gui_tk/tk_startup.py
"""

__version__ = '20261226'

import shutil
import tkinter as tk
import toshy_common.terminal_utils as term_utils

from tkinter import ttk

from toshy_common import autostart_manager, control_texts
from toshy_common.env_context import detect_environment
from toshy_common.logger import debug, error
from toshy_common.proc_launcher import launch_detached
from toshy_common.tray_icons import (
    NO_SYMBOLIC_ICON_DESKTOPS,
    TRAY_ICON_SETS,
    TRAY_ICON_SET_HELP_TEXT,
    TRAY_ICON_SET_HELP_TITLE,
    TRAY_ICON_SET_LABELS,
)

from toshy_gui.gui_tk.tk_options import ChoiceButtons, SwitchButton, attribute_access
from toshy_gui.gui_tk.tk_widgets import Columns, add_heading, add_help_button


class StartupTab(ttk.Frame):

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        columns = Columns(self, app)
        columns.pack(fill=tk.X)
        self._add_autostart(columns.left)
        self._add_tools(columns.left)
        self._add_tray_icon_set(columns.right)

    # ---- Autostart settings -------------------------------------------------

    def _add_autostart(self, column):
        texts = control_texts.AUTOSTART_SETTINGS
        add_heading(column, texts.label, texts.help_title, texts.help_text)
        self.autostart = tk.BooleanVar(self, self.autostart_state())
        self.autostart_button = ttk.Checkbutton(
            self._add_row(column), text=control_texts.AUTOSTART_TOSHY.label,
            style='Switch.TCheckbutton', variable=self.autostart, command=self._on_autostart)
        self.autostart_button.pack(side=tk.LEFT)
        self.app.work_controls.append(self.autostart_button)
        self.app.add_hint(self.autostart_button, control_texts.AUTOSTART_TOSHY.tooltip
                            if self.app.runtime.is_systemd
                            else control_texts.AUTOSTART_TOSHY_NO_SYSTEMD_TOOLTIP)
        self.autoload_tray = SwitchButton(self._add_row(column), self.app,
                                            control_texts.AUTOLOAD_TRAY_ICON.label,
                                            *attribute_access(self.app.cnfg, 'autoload_tray_icon'),
                                            on_saved=self._on_autoload_tray_saved)
        self.start_splash = SwitchButton(self._add_row(column), self.app,
                                            control_texts.START_SPLASH.label,
                                            *attribute_access(self.app.cnfg, 'start_splash'))
        self.app.add_hint(self.start_splash.button, control_texts.START_SPLASH.tooltip)

    @staticmethod
    def _add_row(column):
        row = ttk.Frame(column)
        row.pack(fill=tk.X, pady='1p')
        return row

    def autostart_state(self) -> 'bool':
        """Enabled services with systemd, the stored preference without it."""
        if self.app.runtime.is_systemd:
            return autostart_manager.are_services_enabled(self.app.runtime)
        return bool(self.app.cnfg.autostart_config_nonsystemd)

    def _on_autostart(self):
        switched_on = bool(self.autostart.get())
        if self.app.runtime.is_systemd:
            manager = self.app.service_manager      # its methods send the notification
            self.app.start_work(manager.enable_services if switched_on
                                else manager.disable_services)
            return
        self.app.change(*attribute_access(self.app.cnfg, 'autostart_config_nonsystemd'),
                        switched_on, self._on_config_autostart_saved)

    def _on_config_autostart_saved(self, switched_on: 'bool'):
        autostart_manager.set_config_autostart(switched_on, self.app.runtime)
        self.app.notify(f"Toshy config autostart {'ENABLED' if switched_on else 'DISABLED'}")

    def _on_autoload_tray_saved(self, switched_on: 'bool'):
        autostart_manager.set_tray_icon_autostart(switched_on, self.app.runtime)
        self.app.notify(f"Autoload tray icon {'ENABLED' if switched_on else 'DISABLED'}")

    # ---- Tray icon set ------------------------------------------------------

    def _add_tray_icon_set(self, column):
        cnfg, desktop_env = self.app.cnfg, self.app.desktop_env
        add_heading(column, TRAY_ICON_SET_HELP_TITLE, TRAY_ICON_SET_HELP_TITLE,
                    TRAY_ICON_SET_HELP_TEXT)
        self.tray_icon_set = ChoiceButtons(
            column, self.app, TRAY_ICON_SETS, TRAY_ICON_SET_LABELS,
            lambda: cnfg.get_tray_icon_set(desktop_env),
            lambda icon_set: cnfg.set_tray_icon_set(desktop_env, icon_set))
        # It can still be the stored choice, made in the GTK 4 app, and is then shown as such
        if desktop_env in NO_SYMBOLIC_ICON_DESKTOPS:
            self.tray_icon_set.buttons['symbolic'].state(['disabled'])

    # ---- Tools --------------------------------------------------------------

    def _add_tools(self, column):
        add_heading(column, 'Tools')
        self.tool_buttons = {}
        for text, command in ((control_texts.CONFIG_FOLDER, self._open_config_folder),
                                (control_texts.SERVICES_LOG, self._show_services_log)):
            row = self._add_row(column)
            add_help_button(row, text.help_title, text.help_text)
            button = ttk.Button(row, text=text.label, command=command)
            button.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self.app.add_hint(button, text.tooltip)
            self.tool_buttons[text.label] = button
        if not self.app.runtime.is_systemd:
            log_button = self.tool_buttons[control_texts.SERVICES_LOG.label]
            log_button.state(['disabled'])
            self.app.add_hint(log_button, control_texts.SERVICES_LOG_NEEDS_SYSTEMD_TOOLTIP)

    def _open_config_folder(self):
        opener = 'xdg-open'
        # Sometimes xdg-open is unpatched for Plasma 6 (e.g., Leap 16); use kde-open instead
        if self.app.desktop_env == 'kde' and shutil.which('kde-open') and \
                detect_environment().DE_MAJ_VER == '6':
            opener = 'kde-open'
        if not launch_detached([opener, self.app.runtime.config_dir]):
            message = ("The 'xdg-open' utility is missing.\n"
                        "Try installing 'xdg-utils' package.")
            error(message)
            self.app.notify(message, urgency='critical')

    def _show_services_log(self):
        try:
            term_utils.run_cmd_lst_in_terminal(['toshy-services-log'],
                                                desktop_env=self.app.desktop_env)
        except term_utils.TerminalNotFoundError as term_err:
            self.app.notify(str(term_err))

    # -------------------------------------------------------------------------

    def read_autostart(self):
        """With systemd: show again whether the services are enabled, which other programs change
        too (the installer does during an update). Runs 'systemctl', so not in the main thread."""
        if not self.app.runtime.is_systemd:
            return
        actions_before = self.app.action_count
        try:
            state = self.autostart_state()
        except OSError as os_err:
            debug(f'Could not read whether the Toshy services are enabled: {os_err}')
            return
        self.app.in_main_thread(self._show_autostart, state, actions_before)

    def _show_autostart(self, state: 'bool', actions_before: 'int'):
        # What was read may be out of date once the user has started an action
        if not self.app.working and self.app.action_count == actions_before:
            self.autostart.set(state)

    def show_settings(self):
        if not self.app.runtime.is_systemd:
            self.autostart.set(self.autostart_state())
        self.autoload_tray.show_settings()
        self.start_splash.show_settings()
        self.tray_icon_set.show_settings()

# End of file #
