#!/usr/bin/env python3
"""
toshy_common/cutefish_service.py

Cutefish 1.0 and later: reads and changes the keyboard settings of its compositor over D-Bus. What
Toshy sets there, and when, is in 'cutefish_keyboard.py'.

  'org.cutefish.Keyboard1'      the keyboard mode, 'command' or 'pc'
  'org.cutefish.Shortcuts1'     which keys the desktop's actions have in the mode that is set; the
                                config reads the Launchpad's key here when it loads, so that
                                Cmd+Space sends what opens the Launchpad now

It must load on Python 3.6 or later before Toshy's venv exists, so it imports only the standard
library.
"""
__version__ = '20261231'

import ast
import json
import shutil
import subprocess

from subprocess import DEVNULL, PIPE

# The compositor as 'env_context' names it. The desktop's name alone is not enough: older
# versions of Cutefish have the same one, and run KWin.
CUTEFISH_COMPOSITOR     = 'cutefish-compositor'

# The interfaces have the same names
MODE_SERVICE            = 'org.cutefish.Keyboard1'
MODE_PATH               = '/org/cutefish/Keyboard1'
MODE_PROPERTY           = 'shortcutConvention'
SET_MODE_METHOD         = 'setShortcutConvention'
PROPERTIES_GET          = 'org.freedesktop.DBus.Properties.Get'
# What stands before and after the mode in each D-Bus tool's answer to the property's reading
MODE_ANSWER_FORMS       = {
    'busctl':       ('s "', '"'),
    'gdbus':        ("(<'", "'>,)"),
    'dbus-send':    ('variant ', ''),
}
MAX_MODE_CHARS          = 40

SERVICE_NAME            = 'org.cutefish.Shortcuts1'
SERVICE_PATH            = '/org/cutefish/Shortcuts1'
LAUNCHPAD_ACTION        = 'toggle-app-list'

# A key as the service counts it: X keysym and modifier bits (accelerators/accelerator.h)
SHIFT, CONTROL, ALT, META = 1, 2, 4, 8
SUPER_TAP               = (0xffeb, 0)                   # Super_L: Cutefish's own key for the Launchpad
TOSHY_LAUNCHPAD_KEY     = (0xff1b, META)                # Super+Escape: what the installer sets

# The bus itself. Asking it about a name starts no service, unlike a call to the name.
BUS_NAME                = 'org.freedesktop.DBus'
BUS_PATH                = '/org/freedesktop/DBus'

DBUS_TOOLS              = ('busctl', 'gdbus', 'dbus-send')
CALL_TIMEOUT_SECONDS    = 10


def dbus_tool() -> 'str | None':
    for tool in DBUS_TOOLS:
        if shutil.which(tool):
            return tool
    return None


def run_dbus_tool(cmd_lst, limit=CALL_TIMEOUT_SECONDS) -> 'str | None':
    """The command's output, or None if it failed or did not end in time."""
    try:
        result = subprocess.run(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, timeout=limit,
                                universal_newlines=True, errors='replace')
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def name_has_owner(name, limit=CALL_TIMEOUT_SECONDS) -> 'bool':
    """True if a program has the name on the session bus now. Starts none for it."""
    tool = dbus_tool()
    method = 'NameHasOwner'
    cmd_lst = {
        'busctl':       ['busctl', '--user', 'call', BUS_NAME, BUS_PATH, BUS_NAME, method, 's', name],
        'gdbus':        ['gdbus', 'call', '--session', '--dest', BUS_NAME, '--object-path', BUS_PATH,
                            '--method', f'{BUS_NAME}.{method}', name],
        'dbus-send':    ['dbus-send', '--session', '--print-reply=literal', f'--dest={BUS_NAME}', BUS_PATH,
                            f'{BUS_NAME}.{method}', f'string:{name}'],
    }.get(tool)
    output = run_dbus_tool(cmd_lst, limit) if cmd_lst else None
    return (output or '').strip() in ('b true', '(true,)', 'boolean true')


def mode_or_none(text) -> 'str | None':
    """The text if it can be the name of a keyboard mode. It comes from another program or a
    file, and goes into a command and into messages."""
    if text and len(text) <= MAX_MODE_CHARS and all(char.isalnum() and ord(char) < 128 or char in '-_'
                                                    for char in text) and text[0].isalpha():
        return text
    return None


def _mode_commands(tool) -> 'tuple[list[str], list[str]]':
    """The start of the command that reads the mode, and of the one that sets it, for a D-Bus tool."""
    if tool == 'busctl':
        return ([tool, '--user', 'get-property', MODE_SERVICE, MODE_PATH, MODE_SERVICE, MODE_PROPERTY],
                [tool, '--user', 'call', MODE_SERVICE, MODE_PATH, MODE_SERVICE, SET_MODE_METHOD, 's'])
    if tool == 'gdbus':
        start_lst = [tool, 'call', '--session', '--dest', MODE_SERVICE, '--object-path', MODE_PATH, '--method']
        return (start_lst + [PROPERTIES_GET, MODE_SERVICE, MODE_PROPERTY],
                start_lst + [f'{MODE_SERVICE}.{SET_MODE_METHOD}'])
    start_lst = ['dbus-send', '--session', '--print-reply=literal', f'--dest={MODE_SERVICE}', MODE_PATH]
    return (start_lst + [PROPERTIES_GET, f'string:{MODE_SERVICE}', f'string:{MODE_PROPERTY}'],
            start_lst + [f'{MODE_SERVICE}.{SET_MODE_METHOD}'])


def read_mode(limit=CALL_TIMEOUT_SECONDS) -> 'str | None':
    """The keyboard mode that is set, or None if Cutefish could not be asked."""
    tool = dbus_tool()
    output = run_dbus_tool(_mode_commands(tool)[0], limit) if tool else None
    if output is None:
        return None
    before, after = MODE_ANSWER_FORMS[tool]
    text = output.strip()
    if not (text.startswith(before) and text.endswith(after)):
        return None
    return mode_or_none(text[len(before):len(text) - len(after)].strip())


def set_mode(mode) -> 'bool':
    """True if Cutefish has the mode afterwards. Read back, not taken from the call's answer."""
    tool = dbus_tool()
    if tool is None:
        return False
    run_dbus_tool(_mode_commands(tool)[1] + [f'string:{mode}' if tool == 'dbus-send' else mode])
    return read_mode() == mode


def _call(method, *args, limit=CALL_TIMEOUT_SECONDS) -> 'dict | None':
    """The service's answer, which is a JSON object in a string. None if it is anything else."""
    tool = dbus_tool()
    words = [str(arg) for arg in args]
    if tool == 'busctl':
        signature = ''.join('u' if isinstance(arg, int) else 's' for arg in args)
        cmd_lst = [tool, '--user', '--json=short', 'call', SERVICE_NAME, SERVICE_PATH, SERVICE_NAME, method]
        cmd_lst += [signature] + words if args else []
    elif tool == 'gdbus':
        cmd_lst = [tool, 'call', '--session', '--dest', SERVICE_NAME, '--object-path', SERVICE_PATH,
                    '--method', f'{SERVICE_NAME}.{method}'] + words
    elif tool == 'dbus-send':
        cmd_lst = [tool, '--session', '--print-reply=literal', f'--dest={SERVICE_NAME}', SERVICE_PATH,
                    f'{SERVICE_NAME}.{method}']
        cmd_lst += [f"{'uint32' if isinstance(arg, int) else 'string'}:{arg}" for arg in args]
    else:
        return None
    output = run_dbus_tool(cmd_lst, limit)
    if output is None:
        return None
    try:
        if tool == 'busctl':
            (output,) = json.loads(output)['data']
        elif tool == 'gdbus':
            (output,) = ast.literal_eval(output.strip())
        answer = json.loads(output)
    except (ValueError, TypeError, KeyError, SyntaxError, RecursionError, MemoryError):
        return None
    return answer if isinstance(answer, dict) else None


def read_shortcuts(limit=CALL_TIMEOUT_SECONDS) -> 'dict[str, dict] | None':
    """The keys of each action in the present keyboard mode: {action: {(keysym, modifiers): keysym
    name}}. None if the service does not answer, or not in the form that is known."""
    answer = _call('accelerators', limit=limit)
    try:
        shortcuts = {action['name']: {(key['keysym'], key['modifiers']): key['keyName']
                                        for key in action['accelerators']} for action in answer['actions']}
    except (TypeError, KeyError):
        return None
    for keys in shortcuts.values():
        for (keysym, modifiers), name in keys.items():
            if not (isinstance(keysym, int) and isinstance(modifiers, int) and isinstance(name, str)):
                return None
    return shortcuts


def replace_key(action, old_key, new_key) -> 'bool':
    """Give the action another key in place of 'old_key'. True if the action has it afterwards, and
    no longer the old one: read back, not taken from the call's answer. The caller makes sure that
    no other action has the new key: asked twice, the service would take it from that action."""
    _call('replaceAccelerator', action, *old_key, 0, *new_key)
    keys = (read_shortcuts() or {}).get(action, {})
    return new_key in keys and old_key not in keys


def key_text(key, name) -> 'str':
    """The key for a message, as 'Super+Escape'."""
    words = [word for bit, word in ((CONTROL, 'Ctrl'), (ALT, 'Alt'), (SHIFT, 'Shift'), (META, 'Super')) if key[1] & bit]
    return '+'.join(words + [''.join(char for char in name if char.isprintable())[:40]])

# End of file #
