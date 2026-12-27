"""
The services panel of the Tk preferences app, always visible above the tabs.

toshy_gui/gui_tk/tk_services.py
"""

__version__ = '20261226'

import tkinter as tk

from tkinter import ttk

from toshy_common import control_texts

from toshy_gui.gui_tk.tk_widgets import add_help_button


class ServicesPanel(ttk.Frame):
    """The status of the services, and the buttons that start and stop them."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.config_status  = tk.StringVar(self, 'Unknown')
        self.session_status = tk.StringVar(self, 'Unknown')
        self._add_status()
        self._add_buttons()
        app.wide_parts.append(self)

    def stack(self):
        """For a screen that is too narrow: the buttons go below the status."""
        self.status_box.pack(side=tk.TOP)
        self.button_box.pack(side=tk.TOP, pady=('4p', 0))

    def _add_status(self):
        status_box = ttk.Frame(self)
        status_box.pack(side=tk.LEFT, padx=('8p', 0))
        self.status_box = status_box
        header = ttk.Frame(status_box)
        header.pack(fill=tk.X)
        ttk.Label(header, text=control_texts.SERVICES_STATUS.label,
                    style='Heading.TLabel').pack(side=tk.LEFT)
        help_button = add_help_button(header, control_texts.SERVICES_STATUS.help_title,
                                        control_texts.SERVICES_STATUS.help_text)
        self.app.add_hint(help_button, control_texts.SERVICES_STATUS.tooltip)
        rows = ttk.Frame(status_box)
        rows.pack(pady=('4p', 0))
        for row, (name, variable) in enumerate((('Toshy Config', self.config_status),
                                                ('Session Monitor', self.session_status))):
            ttk.Label(rows, text=f'{name} :').grid(row=row, column=0, sticky=tk.E)
            ttk.Label(rows, textvariable=variable, style='Name.TLabel', width=9).grid(
                row=row, column=1, sticky=tk.W, padx=('4p', 0), pady='1p')

    def _add_buttons(self):
        manager = self.app.service_manager
        button_box = ttk.Frame(self)
        button_box.pack(side=tk.RIGHT)
        self.button_box = button_box
        self.buttons = {}
        for name, text, action, row, column in (
            ('services_start',  control_texts.SERVICES_START,       manager.restart_services,       0, 0),
            ('services_stop',   control_texts.SERVICES_STOP,        manager.stop_services,          1, 0),
            ('config_start',    control_texts.CONFIG_ONLY_START,    manager.restart_config_only,    0, 1),
            ('config_stop',     control_texts.CONFIG_ONLY_STOP,     manager.stop_config_only,       1, 1),
        ):
            button = ttk.Button(button_box, text=text.label, width=23,
                                command=lambda action=action: self.app.start_work(action))
            if row == 0:
                button.configure(style='Accent.TButton')
            button.grid(row=row, column=column, padx=('10p', 0), pady='2p')
            if name.startswith('services') and not self.app.runtime.is_systemd:
                button.state(['disabled'])
                self.app.add_hint(button, control_texts.SERVICES_NEED_SYSTEMD_TOOLTIP)
            else:
                self.app.work_controls.append(button)
                self.app.add_hint(button, text.tooltip)
            self.buttons[name] = button

    def show_status(self, config_status: 'str', session_status: 'str'):
        self.config_status.set(config_status)
        self.session_status.set(session_status)

# End of file #
