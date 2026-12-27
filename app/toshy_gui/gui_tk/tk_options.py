"""
The tabs of the Tk preferences app that are made from the shared option metadata.

toshy_gui/gui_tk/tk_options.py

A new option in 'toshy_common/preference_items.py' or a new flag in 'toshy_common/overlay_context.py'
gets its control here by itself.
"""

__version__ = '20261226'

import tkinter as tk

from tkinter import ttk

from toshy_common import control_texts
from toshy_common.overlay_context import OVL_METADATA, OverlayFlag, get_flag_parent
from toshy_common.preference_items import (
    KBTYPE_GROUP,
    KBTYPE_OVERRIDE_VALUES,
    KBTYPE_OVERRIDE_WARNING,
    PREF_CHOICE_GROUPS,
    PREF_GROUP_HELP,
    PREF_GROUP_MAIN,
    PREF_TOGGLES,
)

from toshy_gui.gui_tk.tk_widgets import Columns, add_heading, add_help_button


class ChoiceButtons:
    """A group of radio buttons with one button for each value."""

    def __init__(self, parent, app, values, labels: 'dict', get_value, set_value,
                    value_help: 'dict' = None, on_saved=None):
        """'get_value()' gives the stored value, 'set_value(value)' changes it in the settings.
        'on_saved(value)' runs when the user's choice has been saved."""
        self.app        = app
        self.get_value  = get_value
        self.set_value  = set_value
        self.on_saved   = on_saved
        self.variable   = tk.StringVar(parent, get_value())
        self.buttons    = {}
        for value in values:
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, padx=('6p', 0))
            label = labels.get(value, value)
            self.buttons[value] = ttk.Radiobutton(row, text=label, value=value,
                                                    variable=self.variable, command=self._on_chosen)
            self.buttons[value].pack(side=tk.LEFT)
            if value_help and value in value_help:
                add_help_button(row, label, value_help[value])

    def _on_chosen(self):
        self.app.change(self.get_value, self.set_value, self.variable.get(), self.on_saved)

    def show_settings(self):
        self.variable.set(self.get_value())


class SwitchButton:
    """A switch for one on/off setting. The arguments are like those of ChoiceButtons."""

    def __init__(self, row, app, label: 'str', get_value, set_value, on_saved=None):
        self.app        = app
        self.get_value  = get_value
        self.set_value  = set_value
        self.on_saved   = on_saved
        self.variable   = tk.BooleanVar(row, bool(get_value()))
        self.button     = ttk.Checkbutton(row, text=label, style='Switch.TCheckbutton',
                                            variable=self.variable, command=self._on_switched)
        self.button.pack(side=tk.LEFT)

    def _on_switched(self):
        self.app.change(self.get_value, self.set_value, bool(self.variable.get()), self.on_saved)

    def show_settings(self):
        self.variable.set(bool(self.get_value()))


def attribute_access(cnfg, attr_name: 'str'):
    """'get_value' and 'set_value' for a preference that is an attribute of the settings."""
    return (lambda: getattr(cnfg, attr_name)), (lambda value: setattr(cnfg, attr_name, value))


class OptionsTab(ttk.Frame):
    """The on/off preferences: those without a group on the left, the groups on the right."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.switches = {}
        if app.runtime.barebones_config:
            ttk.Label(self, text='Barebones configuration').pack()
            return
        columns = Columns(self, app)
        columns.pack(fill=tk.X)
        shown_groups = {PREF_GROUP_MAIN}
        for toggle in PREF_TOGGLES:
            if toggle.group not in shown_groups:
                shown_groups.add(toggle.group)
                add_heading(columns.right, toggle.group, toggle.group, PREF_GROUP_HELP.get(toggle.group, ''))
            row = ttk.Frame(columns.left if toggle.group == PREF_GROUP_MAIN else columns.right)
            row.pack(fill=tk.X, pady='1p')
            self.switches[toggle.attr_name] = SwitchButton(
                row, app, toggle.label_long, *attribute_access(app.cnfg, toggle.attr_name))
            add_help_button(row, toggle.help_title, toggle.help_text)

    def show_settings(self):
        for switch in self.switches.values():
            switch.show_settings()


class KeyboardTab(ttk.Frame):
    """The preferences with more than two values. The longest group has the left column."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app        = app
        self.choices    = {}
        # A barebones config reads the keyboard type only
        groups = [group for group in PREF_CHOICE_GROUPS
                    if group is KBTYPE_GROUP or not app.runtime.barebones_config]
        longest = max(groups, key=lambda group: len(group.values))
        columns = Columns(self, app)
        columns.pack(fill=tk.X)
        for group in groups:
            column = columns.left if group is longest else columns.right
            add_heading(column, group.help_title, group.help_title, group.help_text)
            self.choices[group.attr_name] = ChoiceButtons(
                column, app, group.values, group.value_labels,
                *attribute_access(app.cnfg, group.attr_name), value_help=group.value_help,
                on_saved=self._warn_of_keyboard_type if group is KBTYPE_GROUP else None)

    def _warn_of_keyboard_type(self, kbtype: 'str'):
        if kbtype in KBTYPE_OVERRIDE_VALUES:
            self.app.notify(KBTYPE_OVERRIDE_WARNING)
        else:
            self.app.notify(f'Keyboard type set to {kbtype} (default)')

    def show_settings(self):
        for choice in self.choices.values():
            choice.show_settings()


class OverlaysTab(ttk.Frame):
    """The overlay flags, in two columns, below the presets."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app        = app
        self.switches   = {}
        header = ttk.Frame(self)
        header.pack(fill=tk.X, pady=(0, '4p'))
        self.subheading = ttk.Label(header, text=control_texts.OVERLAYS_SUBHEADING)
        self.subheading.pack(side=tk.LEFT)
        app.wide_parts.append(self)
        add_help_button(header, control_texts.OVERLAYS_HELP_TITLE, control_texts.OVERLAYS_HELP_TEXT)
        self.preset_buttons = {}
        for text, mask in reversed(control_texts.OVERLAY_PRESETS):
            button = ttk.Button(header, text=text.label, width=9,
                                command=lambda mask=mask: app.change(
                                    self._get_mask, self._set_mask, mask))
            button.pack(side=tk.RIGHT, padx=('6p', 0))
            app.add_hint(button, text.tooltip)
            self.preset_buttons[text.label] = button

        built_in    = [entry for entry in OVL_METADATA if entry[0] < OverlayFlag.USER_FLAG_A]
        user_flags  = [entry for entry in OVL_METADATA if entry[0] >= OverlayFlag.USER_FLAG_A]
        columns = Columns(self, app)
        columns.pack(fill=tk.X)
        for entry in built_in:
            self._add_flag(columns.left, *entry)
        add_heading(columns.right, control_texts.OVERLAYS_USER_FLAGS_HEADING)
        for entry in user_flags:
            self._add_flag(columns.right, *entry)
        self.show_settings()

    def stack(self):
        """For a screen that is too narrow: the presets go below the line of text."""
        self.subheading.pack_forget()
        self.subheading.pack(side=tk.TOP, anchor=tk.W, before=self.subheading.master.winfo_children()[1])

    def _add_flag(self, column, flag, display_name: 'str', description: 'str'):
        row = ttk.Frame(column)
        row.pack(fill=tk.X, pady='1p')
        self.switches[flag] = SwitchButton(
            row, self.app, display_name,
            lambda: bool(self.app.cnfg.overlay_mask & flag),
            lambda switched_on: self._set_flag(flag, switched_on))
        add_help_button(row, display_name, description)

    def _set_flag(self, flag, switched_on: 'bool'):
        # The settings switch dependent overlays along with this one
        mask = self.app.cnfg.overlay_mask
        self.app.cnfg.overlay_mask = (mask | flag) if switched_on else (mask & ~flag)

    def _get_mask(self):
        return self.app.cnfg.overlay_mask

    def _set_mask(self, mask):
        self.app.cnfg.overlay_mask = mask

    def show_settings(self):
        for flag, switch in self.switches.items():
            switch.show_settings()
            needed = get_flag_parent(flag)
            if needed is not None:
                usable = bool(self.app.cnfg.overlay_mask & needed)
                switch.button.state(['!disabled' if usable else 'disabled'])

# End of file #
