#!/usr/bin/env python3
"""
toshy_common/shortcut_detect/sc_det_lxqt.py

Reader mechanics for LXQt's 'lxqt/globalkeyshortcuts.conf', the file of
the lxqt-globalkeysd daemon (X11 sessions only; its autostart entry is
marked X-LXQt-X11-Only). One section per shortcut, named after the key,
percent-encoded, plus a running number:

    [Alt%2BF1.11]
    Comment=Show/hide main menu
    Enabled=true
    path=/panel/fancymenu/show_hide

Rules taken from the daemon (lxqt-globalkeys daemon/core.cpp, 2026-12):
the user's file, when it exists, replaces the system files; a missing
'Enabled' means enabled; 'Exec' and 'interface' entries are commands and
D-Bus calls, for which 'path' is not a panel action.
"""
__version__ = '20261225'

import os

from urllib.parse import unquote

from toshy_common.logger import error
from toshy_common.shortcut_detect.sc_det_accel import normalize_kde_accel
from toshy_common.shortcut_detect.sc_det_result import (
    STATUS_DISABLED,
    STATUS_RESOLVED,
)


_LXQT_SHORTCUTS_REL_PATH = os.path.join('lxqt', 'globalkeyshortcuts.conf')

# What Qt reads as a false boolean in a settings file.
_QT_FALSE_WORDS = ('false', '0', '')


def lxqt_shortcut_file_paths() -> 'list[str]':
    """The user's file alone when it exists, else the system files in
    XDG_CONFIG_DIRS order (highest priority first)."""
    config_home = os.environ.get('XDG_CONFIG_HOME', '')
    if not config_home:
        config_home = os.path.join(os.path.expanduser('~'), '.config')
    user_path = os.path.join(config_home, _LXQT_SHORTCUTS_REL_PATH)
    if os.path.exists(user_path):
        return [user_path]

    config_dirs_str = os.environ.get('XDG_CONFIG_DIRS', '') or '/etc/xdg'
    return [os.path.join(dir_str, _LXQT_SHORTCUTS_REL_PATH)
            for dir_str in config_dirs_str.split(':') if dir_str]


def _entries_from_file(file_path: str) -> 'list[tuple[str, dict]]':
    """Return [(section name, {key: value})] in file order."""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='replace') as file_obj:
            lines_lst = file_obj.read().splitlines()
    except OSError:
        return []

    entries_lst = []
    for line in lines_lst:
        stripped_line = line.strip()
        if stripped_line.startswith('['):
            entries_lst.append((stripped_line[1:].partition(']')[0], {}))
        elif entries_lst and '=' in stripped_line:
            key_str, _, value_str = stripped_line.partition('=')
            entries_lst[-1][1][key_str.strip()] = value_str.strip()
    return entries_lst


def read_lxqt_panel_action(action_paths) -> 'tuple | None':
    """Read the shortcut of the first of action_paths (panel action paths
    in order of preference) that has a usable enabled entry.

    Returns (status, combo, raw, note), STATUS_DISABLED when entries exist
    but all are switched off, or None when nothing could be determined."""
    entries_lst = []
    for file_path in lxqt_shortcut_file_paths():
        entries_lst.extend(_entries_from_file(file_path))

    disabled_raw = None
    unparsed_raw = None
    for action_path in action_paths:
        for section_name, values_dct in entries_lst:
            if values_dct.get('path') != action_path:
                continue
            if 'Exec' in values_dct or 'interface' in values_dct:
                continue
            raw_accel = unquote(section_name).partition('.')[0]
            if values_dct.get('Enabled', 'true').lower() in _QT_FALSE_WORDS:
                disabled_raw = raw_accel
                continue
            combo_str = normalize_kde_accel(raw_accel)
            if combo_str is None:
                error(f"SC_DET: Could not parse LXQt shortcut for '{action_path}': "
                        f'{raw_accel!r}', ctx='DT')
                unparsed_raw = raw_accel
                continue
            return (STATUS_RESOLVED, combo_str, raw_accel, action_path)

    if disabled_raw is not None and unparsed_raw is None:
        return (STATUS_DISABLED, None, disabled_raw, 'switched off in LXQt')
    return None

# End of file #
