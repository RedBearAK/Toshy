#!/usr/bin/env python3
"""
toshy_installer/cutefish_keyboard.py

The installer's part for the keyboard mode of Cutefish 1.0 and later. Only 'setup_toshy.py' uses
this module. It is not a program, and it is not installed with Toshy.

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

It must load on Python 3.6 or later before Toshy's venv exists, so it imports only the standard
library and 'toshy_common.logger'.
"""
__version__ = '20261229'

import os
import shutil
import subprocess

from subprocess import DEVNULL, PIPE

from toshy_common.logger import error

# What 'setup_toshy.py' may use (see above). 'tests/test_installer_parts.py' holds both sides to it.
__all__ = [
    'CUTEFISH_COMPOSITOR',
    'set_pc_mode',
    'restore_mode',
    'mode_is_remembered',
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
CALL_TIMEOUT_SECONDS    = 10
MAX_MODE_CHARS          = 40


def _state_file_path() -> 'str':
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(state_home, 'toshy', 'cutefish-keyboard-mode')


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


def _run(cmd_lst) -> 'str | None':
    """The command's output, or None if it failed or did not end in time."""
    try:
        result = subprocess.run(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, timeout=CALL_TIMEOUT_SECONDS,
                                universal_newlines=True, errors='replace')
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _dbus_tool() -> 'str | None':
    for tool in ANSWER_FORMS:
        if shutil.which(tool):
            return tool
    return None


def _read_mode() -> 'str | None':
    """The keyboard mode that is set, or None if Cutefish could not be asked."""
    tool = _dbus_tool()
    output = _run(_call_commands(tool)[0]) if tool else None
    if output is None:
        return None
    before, after = ANSWER_FORMS[tool]
    text = output.strip()
    if not (text.startswith(before) and text.endswith(after)):
        return None
    return _mode_or_none(text[len(before):len(text) - len(after)].strip())


def _set_mode(mode) -> 'bool':
    """True if Cutefish has the mode afterwards. Read back, not taken from the call's answer."""
    tool = _dbus_tool()
    if tool is None:
        return False
    _run(_call_commands(tool)[1] + [f'string:{mode}' if tool == 'dbus-send' else mode])
    return _read_mode() == mode


def _remembered_mode() -> 'str | None':
    try:
        with open(_state_file_path(), 'r', encoding='utf-8', errors='replace') as state_file:
            return _mode_or_none(state_file.read(MAX_MODE_CHARS + 10).strip())
    except OSError:
        return None


def _remember_mode(mode) -> 'bool':
    state_path = _state_file_path()
    try:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, 'w', encoding='utf-8') as state_file:
            state_file.write(f'{mode}\n')
    except OSError as os_err:
        error(f"Could not write the file {state_path!a}: {os_err.strerror}")
        return False
    return True


def _forget_mode():
    try:
        os.unlink(_state_file_path())
    except FileNotFoundError:
        pass
    except OSError as os_err:
        error(f"Could not remove the file {_state_file_path()!a}: {os_err.strerror}")


def mode_is_remembered() -> 'bool':
    return os.path.lexists(_state_file_path())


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
    if not _remember_mode(mode):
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
        _forget_mode()
        return
    mode = _read_mode()
    if mode is not None and mode != PC_MODE:
        print(f"Cutefish's keyboard mode is left at '{mode}', which was set after Toshy's change.")
        _forget_mode()
        return
    if mode is None or not _set_mode(remembered):
        reason = ("Cutefish cannot be asked from here (an ssh login, or no Cutefish session)" if mode is None
                    else 'Cutefish did not accept it')
        error(f"Cutefish's keyboard mode was not put back to '{remembered}': {reason}.")
        print(f"In a terminal of the Cutefish desktop, run:\n"
                f"    {remove_command}\n"
                f"Or choose the shortcut key on the Keyboard page of Cutefish's Settings.")
        return
    _forget_mode()
    print(f"Put Cutefish's keyboard mode back to '{remembered}', as it was before Toshy.")

# End of file #
