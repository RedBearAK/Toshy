#!/usr/bin/env python3
"""
toshy_installer/cutefish_keyboard.py

The installer's part for the keyboard mode of Cutefish 1.0 and later, and for the key of its
Launchpad. Only 'setup_toshy.py' uses this module. It is not a program, and it is not installed
with Toshy.

Cutefish's own compositor has two keyboard modes. In 'command', its default, the compositor
itself gives the keys Mac-style shortcuts: it exchanges modifier keys and rewrites shortcuts for
the focused window. It does that to the keys Toshy sends too, so that both remap at once. In 'pc'
it passes the keys on as they are, which is what Toshy needs. 'pc' is "Ctrl" on the Keyboard page
of Cutefish's Settings, 'command' is "Command".

  "install", "apply-tweaks"     set_pc_mode() sets 'pc' and remembers the mode that was set before
  "remove-tweaks", "uninstall"  restore_mode() puts the remembered mode back, unless the user has
                                chosen another one since

The remembered mode is one word in a file of the user's state folder, which an update of Toshy
does not touch. There is a file only when set_pc_mode() found another mode than 'pc'.

In the mode 'pc', tapping Super alone opens the Launchpad. Outside terminals, that is the physical
Ctrl key when Toshy remaps. So move_launchpad_key() gives the Launchpad Super+Escape instead, and
restore_launchpad_key() puts the Super tap back. Both change only the key they know: a Launchpad
key that the user has set is never replaced. A second file remembers that Toshy changed it. Each
mode has its own keys, so the key is changed after the mode is set, and put back before.

It must load on Python 3.6 or later before Toshy's venv exists, so it imports only the standard
library and modules of 'toshy_common' that do the same.
"""
__version__ = '20261229'

import os

from toshy_common import cutefish_shortcuts
from toshy_common.cutefish_shortcuts import (LAUNCHPAD_ACTION, SUPER_TAP, TOSHY_LAUNCHPAD_KEY, dbus_tool,
                                                key_text, run_dbus_tool)
from toshy_common.logger import error

# What 'setup_toshy.py' may use (see above). 'tests/test_installer_parts.py' holds both sides to it.
__all__ = [
    'CUTEFISH_COMPOSITOR',
    'set_pc_mode',
    'restore_mode',
    'move_launchpad_key',
    'restore_launchpad_key',
    'changes_are_remembered',
]

# The compositor as 'env_context' names it. The desktop's name alone is not enough: older
# versions of Cutefish have the same one, and run KWin.
CUTEFISH_COMPOSITOR     = 'cutefish-compositor'

PC_MODE                 = 'pc'
SERVICE_NAME            = 'org.cutefish.Keyboard1'      # the interface has the same name
SERVICE_PATH            = '/org/cutefish/Keyboard1'
MODE_PROPERTY           = 'shortcutConvention'
SET_METHOD              = 'setShortcutConvention'
PROPERTIES_GET          = 'org.freedesktop.DBus.Properties.Get'
# What stands before and after the mode in each D-Bus tool's answer to the property's reading
ANSWER_FORMS            = {
    'busctl':       ('s "', '"'),
    'gdbus':        ("(<'", "'>,)"),
    'dbus-send':    ('variant ', ''),
}
MAX_MODE_CHARS          = 40

MODE_FILE               = 'cutefish-keyboard-mode'
LAUNCHPAD_FILE          = 'cutefish-launchpad-key'
CANNOT_ASK              = 'Cutefish cannot be asked from here (an ssh login, or no Cutefish session)'


def _state_file_path(file_name) -> 'str':
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(state_home, 'toshy', file_name)


def _mode_or_none(text) -> 'str | None':
    """The text if it can be the name of a keyboard mode. It comes from another program or a
    file, and goes into a command and into messages."""
    if text and len(text) <= MAX_MODE_CHARS and all(char.isalnum() and ord(char) < 128 or char in '-_'
                                                    for char in text) and text[0].isalpha():
        return text
    return None


def _call_commands(tool) -> 'tuple[list[str], list[str]]':
    """The start of the command that reads the mode, and of the one that sets it, for a D-Bus tool."""
    if tool == 'busctl':
        return ([tool, '--user', 'get-property', SERVICE_NAME, SERVICE_PATH, SERVICE_NAME, MODE_PROPERTY],
                [tool, '--user', 'call', SERVICE_NAME, SERVICE_PATH, SERVICE_NAME, SET_METHOD, 's'])
    if tool == 'gdbus':
        start_lst = [tool, 'call', '--session', '--dest', SERVICE_NAME, '--object-path', SERVICE_PATH, '--method']
        return (start_lst + [PROPERTIES_GET, SERVICE_NAME, MODE_PROPERTY],
                start_lst + [f'{SERVICE_NAME}.{SET_METHOD}'])
    start_lst = ['dbus-send', '--session', '--print-reply=literal', f'--dest={SERVICE_NAME}', SERVICE_PATH]
    return (start_lst + [PROPERTIES_GET, f'string:{SERVICE_NAME}', f'string:{MODE_PROPERTY}'],
            start_lst + [f'{SERVICE_NAME}.{SET_METHOD}'])


def _read_mode() -> 'str | None':
    """The keyboard mode that is set, or None if Cutefish could not be asked."""
    tool = dbus_tool()
    output = run_dbus_tool(_call_commands(tool)[0]) if tool else None
    if output is None:
        return None
    before, after = ANSWER_FORMS[tool]
    text = output.strip()
    if not (text.startswith(before) and text.endswith(after)):
        return None
    return _mode_or_none(text[len(before):len(text) - len(after)].strip())


def _set_mode(mode) -> 'bool':
    """True if Cutefish has the mode afterwards. Read back, not taken from the call's answer."""
    tool = dbus_tool()
    if tool is None:
        return False
    run_dbus_tool(_call_commands(tool)[1] + [f'string:{mode}' if tool == 'dbus-send' else mode])
    return _read_mode() == mode


def _remembered_mode() -> 'str | None':
    try:
        with open(_state_file_path(MODE_FILE), 'r', encoding='utf-8', errors='replace') as state_file:
            return _mode_or_none(state_file.read(MAX_MODE_CHARS + 10).strip())
    except OSError:
        return None


def _remember(file_name, word) -> 'bool':
    state_path = _state_file_path(file_name)
    try:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, 'w', encoding='utf-8') as state_file:
            state_file.write(f'{word}\n')
    except OSError as os_err:
        error(f"Could not write the file {state_path!a}: {os_err.strerror}")
        return False
    return True


def _forget(file_name):
    try:
        os.unlink(_state_file_path(file_name))
    except FileNotFoundError:
        pass
    except OSError as os_err:
        error(f"Could not remove the file {_state_file_path(file_name)!a}: {os_err.strerror}")


def changes_are_remembered() -> 'bool':
    return any(os.path.lexists(_state_file_path(file_name)) for file_name in (MODE_FILE, LAUNCHPAD_FILE))


def set_pc_mode(apply_command):
    """Set the 'pc' mode, and say so. 'apply_command' is the installer's command line that does
    this again, for the message when it cannot be done from here."""
    mode = _read_mode()
    if mode == PC_MODE:
        print("Cutefish's keyboard mode is 'pc' already, as Toshy needs it.")
        return
    by_hand_text = (f"Toshy needs the mode 'pc'. In a terminal of the Cutefish desktop, run:\n"
                    f"    {apply_command}\n"
                    f"Or choose \"Ctrl\" for the shortcut key on the Keyboard page of Cutefish's Settings.")
    if mode is None:
        error("Cutefish's keyboard mode was not changed: Cutefish cannot be asked from here "
                "(an ssh login, or no Cutefish session).")
        print(by_hand_text)
        return
    # First, so that the user's mode is never lost. Without it the mode stays as it is.
    if not _remember(MODE_FILE, mode):
        error(f"Cutefish's keyboard mode was not changed: the present one, '{mode}', could not be saved.")
        print(by_hand_text)
        return
    if not _set_mode(PC_MODE):
        error(f"Cutefish did not accept the keyboard mode 'pc'. It was '{mode}' before.")
        print(by_hand_text)
        return
    print(f"Changed Cutefish's keyboard mode from '{mode}' to 'pc'. In the mode '{mode}' Cutefish remaps\n"
            f"shortcuts itself, on top of Toshy. Uninstalling Toshy puts '{mode}' back.")


def restore_mode(remove_command):
    """Put the mode back that set_pc_mode() replaced, unless the user has changed it since."""
    remembered = _remembered_mode()
    if remembered is None or remembered == PC_MODE:
        print("Cutefish's keyboard mode is left as it is: Toshy has not changed it.")
        _forget(MODE_FILE)
        return
    mode = _read_mode()
    if mode is not None and mode != PC_MODE:
        print(f"Cutefish's keyboard mode is left at '{mode}', which was set after Toshy's change.")
        _forget(MODE_FILE)
        return
    if mode is None or not _set_mode(remembered):
        reason = CANNOT_ASK if mode is None else 'Cutefish did not accept it'
        error(f"Cutefish's keyboard mode was not put back to '{remembered}': {reason}.")
        print(f"In a terminal of the Cutefish desktop, run:\n"
                f"    {remove_command}\n"
                f"Or choose the shortcut key on the Keyboard page of Cutefish's Settings.")
        return
    _forget(MODE_FILE)
    print(f"Put Cutefish's keyboard mode back to '{remembered}', as it was before Toshy.")


def _launchpad_keys() -> 'tuple[dict | None, dict]':
    """The Launchpad's keys, None if they could not be read; and {key: action} for all actions."""
    shortcuts = cutefish_shortcuts.read_shortcuts()
    if shortcuts is None or LAUNCHPAD_ACTION not in shortcuts:
        return None, {}
    return shortcuts[LAUNCHPAD_ACTION], {key: action for action, keys in shortcuts.items() for key in keys}


def move_launchpad_key() -> 'bool':
    """Give the Launchpad Super+Escape in place of the Super tap, and say so. True if it was changed.
    Only in the mode 'pc'. Whatever else opens it stays, and so does a user's own choice."""
    if _read_mode() != PC_MODE:
        return False
    keys, owners = _launchpad_keys()
    if keys is None:
        error("The key of Cutefish's Launchpad was not changed: Cutefish did not say which one it has.")
        return False
    if TOSHY_LAUNCHPAD_KEY in keys:
        print("Cutefish's Launchpad opens with Super+Escape already, as Toshy sets it.")
        return False
    if SUPER_TAP not in keys or os.path.lexists(_state_file_path(LAUNCHPAD_FILE)):
        key_words = ' or '.join(key_text(key, name) for key, name in keys.items()) or 'no key'
        print(f"The key of Cutefish's Launchpad is left as it was set by hand: {key_words}.")
        return False
    if TOSHY_LAUNCHPAD_KEY in owners:
        print(f"The key of Cutefish's Launchpad is left as it is: Super+Escape is set for something else "
                f"('{owners[TOSHY_LAUNCHPAD_KEY]}').")
        return False
    if not _remember(LAUNCHPAD_FILE, 'Super_L'):
        error("The key of Cutefish's Launchpad was not changed: the present one could not be saved.")
        return False
    if not cutefish_shortcuts.replace_key(LAUNCHPAD_ACTION, SUPER_TAP, TOSHY_LAUNCHPAD_KEY):
        error("Cutefish did not accept Super+Escape as the key of its Launchpad.")
        if SUPER_TAP in (_launchpad_keys()[0] or {}):
            _forget(LAUNCHPAD_FILE)
        return False
    print("Changed the key of Cutefish's Launchpad from tapping Super to Super+Escape. With Toshy it\n"
            "opens with Cmd+Space, and no longer when the Ctrl key is tapped. Uninstalling Toshy puts\n"
            "the Super key back.")
    return True


def restore_launchpad_key(remove_command) -> 'bool':
    """Give the Launchpad the Super tap back that move_launchpad_key() took, unless the user has
    changed its key since. True if it was changed. Before restore_mode(): in another mode the key
    cannot be reached."""
    if not os.path.lexists(_state_file_path(LAUNCHPAD_FILE)):
        return False
    mode = _read_mode()
    keys, owners = _launchpad_keys()
    if mode is None or keys is None:
        error(f"The key of Cutefish's Launchpad was not put back to the Super key: {CANNOT_ASK}.")
        print(f"In a terminal of the Cutefish desktop, run:\n"
                f"    {remove_command}")
        return False
    if mode != PC_MODE:
        print("The Launchpad's Super key can be put back only in the keyboard mode 'pc' (\"Ctrl\" on the\n"
                "Keyboard page of Cutefish's Settings). There it is Super+Escape until you change it.")
        return False
    if TOSHY_LAUNCHPAD_KEY not in keys or SUPER_TAP in owners:
        print("The key of Cutefish's Launchpad is left as it was set after Toshy's change.")
        _forget(LAUNCHPAD_FILE)
        return False
    if not cutefish_shortcuts.replace_key(LAUNCHPAD_ACTION, TOSHY_LAUNCHPAD_KEY, SUPER_TAP):
        error("The key of Cutefish's Launchpad was not put back to the Super key: Cutefish did not accept it.")
        return False
    _forget(LAUNCHPAD_FILE)
    print("Tapping the Super key opens Cutefish's Launchpad again, as before Toshy.")
    return True

# End of file #
