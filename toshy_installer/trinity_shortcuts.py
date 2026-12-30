#!/usr/bin/env python3
"""
toshy_installer/trinity_shortcuts.py

The installer's shortcut tweaks for the Trinity desktop (TDE, which continues KDE 3). Only
'setup_toshy.py' uses this module. It is not a program, and it is not installed with Toshy.

Trinity's Konsole has no shortcut at all for Copy, Close Session, Find in History and the font
size, and Q4OS turns off TWin's shortcut for switching between the windows of one application. No
remap can reach an action without a key, so the keys that Toshy's config sends are added there
(shortcuts_lst below).

What a shortcut entry means to Trinity (TDEShortcutList::readSettings(), TDEShortcut::init()):

  - Keys are separated by ';', and an action has two at most. A list of three clears them all.
  - 'none' is no key. An entry that is empty or missing is the program's default.
  - 'default(Alt+F4)' is the same as 'Alt+F4'.

The rules for changing one:

  - Keys that are there stay there. Ours is added where a place is free, and to a TWin action
    only when it has no key.
  - A key that another action has is not taken from it.
  - What was added is noted in a file of our own next to Trinity's ('toshyrc'), so that removing
    the tweaks takes away those keys and no others. A key that is noted is not added again: when
    it is gone, the user took it away.
  - When an entry can't be read, it is not written.

Values are read and written with Trinity's own 'kreadconfig' and 'kwriteconfig'. A KDE installed
beside Trinity can have programs of the same names, so they are never looked up by name alone.
"""
__version__ = '20261229'

import os
import shutil
import subprocess

from collections import namedtuple
from subprocess import DEVNULL, PIPE

from toshy_common.logger import error

# What 'setup_toshy.py' may use
__all__ = ['add_shortcuts', 'remove_shortcuts']

MAX_KEYS = 2                                    # TDEShortcut::MAX_SEQUENCES
RECORD_FILE = 'toshyrc'
USUAL_BIN_DIR = '/opt/trinity/bin'              # when 'TDEDIR' doesn't say
TOOL_TIMEOUT_S = 15

KONSOLE = ('konsolerc', 'Shortcuts')
GLOBAL = ('kdeglobals', 'Global Shortcuts')

# action:       its name in the config file
# label:        its name for the user
# default_keys: what the program uses when the config file has no value
# wanted_keys:  what Toshy's config sends, the most needed one first
# if_unset:     add the keys only when the action has none
Shortcut = namedtuple('Shortcut', 'place action label default_keys wanted_keys if_unset')

shortcuts_lst = [
    Shortcut(KONSOLE, 'edit_copy', 'Copy in Konsole', [], ['Ctrl+Insert'], False),
    Shortcut(KONSOLE, 'close_session', 'Close Session in Konsole', [], ['Ctrl+Shift+W'], False),
    # Not Ctrl+Shift+F, which is Full Screen here. Toshy's config has a keymap for this one.
    Shortcut(KONSOLE, 'find_history', 'Find in History in Konsole', [], ['Ctrl+Alt+F'], False),
    Shortcut(KONSOLE, 'bigger_font', 'Enlarge Font in Konsole', [], ['Ctrl+Shift+Equal'], False),
    Shortcut(KONSOLE, 'smaller_font', 'Shrink Font in Konsole', [], ['Ctrl+Minus'], False),
    # Without a value TWin has a key for each of these by default, so there is nothing to add then.
    # The tilde is what TWin sees for Shift+Grave while its window list is open. The second key is
    # for the first press on a layout without a tilde there.
    Shortcut(GLOBAL, 'Walk Through Windows of Same Application',
                'Walk Through Windows of Same Application',
                ['Alt+QuoteLeft'], ['Alt+QuoteLeft'], True),
    Shortcut(GLOBAL, 'Walk Through Windows of Same Application (Reverse)',
                'Walk Through Windows of Same Application (Reverse)',
                ['Alt+AsciiTilde'], ['Alt+AsciiTilde', 'Alt+Shift+QuoteLeft'], True),
]

# Key names that mean the same key, and those that are another key with Shift (US layout)
same_key_dct        = {'`': 'quoteleft', 'grave': 'quoteleft', 'control': 'ctrl'}
shifted_key_dct     = {'~': 'quoteleft', 'asciitilde': 'quoteleft', 'plus': 'equal',
                        'underscore': 'minus'}


class ToolProblem(Exception):
    """One of Trinity's programs is missing, failed, or did not do what it was asked."""


###################################################################################################
##  SHORTCUT ENTRIES
###################################################################################################

def key_id(key):
    """The key in a form to compare by. Trinity writes 'Alt+Ctrl+F' where a person may have
    written 'Ctrl+Alt+F'."""
    chord_ids = []
    for chord in key.split(','):
        parts = set()
        for part in chord.lower().split('+'):
            part = same_key_dct.get(part.strip(), part.strip())
            if part in shifted_key_dct:
                parts.add('shift')
                part = shifted_key_dct[part]
            parts.add(part)
        chord_ids.append('+'.join(sorted(parts)))
    return ','.join(chord_ids)


def keys_in(value):
    """The keys of a shortcut entry. An empty list for 'none' and for an empty entry."""
    keys = []
    for key in value.split(';'):
        key = key.strip()
        if key.startswith('default(') and key.endswith(')'):
            key = key[len('default('):-1].strip()
        if key and key != 'none':
            keys.append(key)
    return keys


def keys_in_use(value, default_keys):
    """The keys the action has with this entry: the default ones when the entry is empty."""
    return keys_in(value) if value.strip() else list(default_keys)


def value_for(keys, default_keys):
    """The entry that gives the action these keys."""
    if [key_id(key) for key in keys] == [key_id(key) for key in default_keys]:
        return ''
    return ';'.join(keys) if keys else 'none'


###################################################################################################
##  TRINITY'S PROGRAMS AND FILES
###################################################################################################

def trinity_bin_dir():
    """The folder with Trinity's own programs, or None."""
    candidates = []
    if os.environ.get('TDEDIR'):
        candidates.append(os.path.join(os.environ['TDEDIR'], 'bin'))
    candidates.append(USUAL_BIN_DIR)
    # Only Trinity has a program of this name
    tde_config = shutil.which('tde-config')
    if tde_config:
        candidates.append(os.path.dirname(os.path.realpath(tde_config)))
    for bin_dir in candidates:
        if all(os.access(os.path.join(bin_dir, tool), os.X_OK)
                for tool in ('kreadconfig', 'kwriteconfig')):
            return bin_dir
    return None


def user_config_dir():
    """The folder with this user's Trinity settings"""
    tde_home = os.environ.get('TDEHOME') or os.path.join(os.path.expanduser('~'), '.trinity')
    return os.path.join(os.path.expanduser(tde_home), 'share', 'config')


def run_tool(bin_dir, tool, *arguments):
    """What the program printed. ToolProblem when it could not run or failed."""
    try:
        result = subprocess.run([os.path.join(bin_dir, tool)] + list(arguments), stdout=PIPE,
                                stderr=DEVNULL, universal_newlines=True, errors='replace',
                                timeout=TOOL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as tool_err:
        raise ToolProblem(f"Problem running Trinity's '{tool}': {tool_err}")
    if result.returncode != 0:
        raise ToolProblem(f"Trinity's '{tool}' failed with exit status {result.returncode}.")
    return result.stdout


def read_entry(bin_dir, file_name, group, key):
    """The value, or an empty string when there is none"""
    return run_tool(bin_dir, 'kreadconfig', '--file', file_name, '--group', group,
                    '--key', key).strip()


def write_entry(bin_dir, file_name, group, key, value):
    """Write the value and read it back. ToolProblem when it is not there afterwards."""
    run_tool(bin_dir, 'kwriteconfig', '--file', file_name, '--group', group, '--key', key, value)
    if read_entry(bin_dir, file_name, group, key) != value:
        raise ToolProblem(f"Trinity did not keep the new value of '{key}' in '{file_name}'.")


def user_entries(file_name, group):
    """All entries of a group in this user's own file. 'kreadconfig' can only read an entry whose
    name is known. An empty dict when there is no such file."""
    entries = {}
    try:
        with open(os.path.join(user_config_dir(), file_name), encoding='utf-8',
                    errors='replace') as config_file:
            lines = config_file.read().splitlines()
    except FileNotFoundError:
        return entries
    except OSError as os_err:
        raise ToolProblem(f"Could not read Trinity's '{file_name}': {os_err}")
    current_group = None
    for line in lines:
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            current_group = line[1:-1]
        elif current_group == group and '=' in line and not line.startswith('#'):
            name, value = line.split('=', 1)
            entries[name.split('[$', 1)[0].strip()] = value.strip()
    return entries


def action_with_key(key, shortcut):
    """The other action that has this key in the user's file, or None"""
    for action, value in sorted(user_entries(*shortcut.place).items()):
        if action != shortcut.action and key_id(key) in [key_id(other) for other in keys_in(value)]:
            return action
    return None


def tell_twin(bin_dir):
    """Have the running window manager read its shortcuts again. False when it was not reached."""
    try:
        run_tool(bin_dir, 'dcop', 'twin', 'KWinInterface', 'reconfigure')
    except ToolProblem:
        return False
    return True


###################################################################################################
##  THE TWEAK
###################################################################################################

def add_keys(bin_dir, shortcut):
    """Add the wanted keys to one action. Returns the keys that were added."""
    file_name, group = shortcut.place
    keys = keys_in_use(read_entry(bin_dir, file_name, group, shortcut.action),
                        shortcut.default_keys)
    note = read_entry(bin_dir, RECORD_FILE, file_name, shortcut.action)
    had_ids = [key_id(key) for key in keys]
    noted_ids = [key_id(key) for key in keys_in(note)]
    missing_keys = [key for key in shortcut.wanted_keys if key_id(key) not in had_ids]
    if not missing_keys:
        print(f"Already set: '{shortcut.label}' ({', '.join(keys)})")
        return []
    missing_keys = [key for key in missing_keys if key_id(key) not in noted_ids]
    if not missing_keys:
        print(f"Left as it is: '{shortcut.label}'. Its key from an earlier install was taken away.")
        return []
    if keys and shortcut.if_unset:
        print(f"Left as it is: '{shortcut.label}' has a key of your own ({', '.join(keys)}).")
        return []

    added_keys = []
    for key in missing_keys:
        other_action = action_with_key(key, shortcut)
        if other_action:
            print(f"Left out {key} for '{shortcut.label}': the action '{other_action}' has it.")
        elif len(keys) + len(added_keys) >= MAX_KEYS:
            print(f"Left out {key} for '{shortcut.label}': it has the most keys that Trinity "
                    f"allows ({', '.join(keys + added_keys)}).")
        else:
            added_keys.append(key)
    if not added_keys:
        return []

    # The note comes first: a key without one would stay forever. It goes again when the key could
    # not be added, or the next install would take the key for one that the user took away.
    write_entry(bin_dir, RECORD_FILE, file_name, shortcut.action,
                ';'.join(keys_in(note) + added_keys))
    try:
        write_entry(bin_dir, file_name, group, shortcut.action, ';'.join(keys + added_keys))
    except ToolProblem:
        write_entry(bin_dir, RECORD_FILE, file_name, shortcut.action, note)
        raise
    print(f"Added {' and '.join(added_keys)} for '{shortcut.label}'.")
    return added_keys


def remove_keys(bin_dir, shortcut):
    """Take the keys that were added to one action away again. Returns the keys that were."""
    file_name, group = shortcut.place
    noted_ids = [key_id(key) for key in
                    keys_in(read_entry(bin_dir, RECORD_FILE, file_name, shortcut.action))]
    if not noted_ids:
        return []
    keys = keys_in_use(read_entry(bin_dir, file_name, group, shortcut.action),
                        shortcut.default_keys)
    kept_keys = [key for key in keys if key_id(key) not in noted_ids]
    removed_keys = [key for key in keys if key_id(key) in noted_ids]
    if removed_keys:
        write_entry(bin_dir, file_name, group, shortcut.action,
                    value_for(kept_keys, shortcut.default_keys))
        print(f"Removed {' and '.join(removed_keys)} from '{shortcut.label}'.")
    return removed_keys


def change_all(change_keys, note_skipped, task):
    """Call 'change_keys' for each shortcut and have the programs use the result. False when
    something went wrong."""
    bin_dir = trinity_bin_dir()
    if bin_dir is None:
        print(f"Skipped {task}: Trinity's 'kreadconfig' and 'kwriteconfig' were not found.")
        note_skipped(task)
        return False

    all_done = True
    changed_places = []
    for shortcut in shortcuts_lst:
        try:
            if change_keys(bin_dir, shortcut):
                changed_places.append(shortcut.place)
        except ToolProblem as problem:
            all_done = False
            error(f"Could not change the shortcut '{shortcut.label}'.\n\t{problem}")

    if KONSOLE in changed_places:
        print('Konsole windows that are open now follow when they are started again.')
    if GLOBAL in changed_places and not tell_twin(bin_dir):
        print("The window manager's shortcuts change at the next login.")
    return all_done


def add_shortcuts(note_skipped):
    """Give the actions the keys that Toshy's config sends. 'note_skipped' is called with the
    task's name when Trinity's programs are missing."""
    change_all(add_keys, note_skipped, 'the Trinity shortcuts')


def remove_shortcuts(note_skipped):
    """Take away the keys that add_shortcuts() added, and the note about them."""
    if not change_all(remove_keys, note_skipped, 'removing the Trinity shortcuts'):
        return      # The note stays, for another try
    try:
        os.remove(os.path.join(user_config_dir(), RECORD_FILE))
    except FileNotFoundError:
        print('No Trinity shortcuts were added, so there is nothing to remove.')
    except OSError as os_err:
        error(f"Could not remove '{RECORD_FILE}' from Trinity's settings: {os_err}")

# End of file #
