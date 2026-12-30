#!/usr/bin/env python3
"""
toshy_common/cutefish_shortcuts.py

Cutefish 1.0 and later: asks the shortcuts service of its compositor ('org.cutefish.Shortcuts1')
which keys its actions have. The installer changes the Launchpad's key with it, and the config
reads that key when it loads, so that Cmd+Space sends what opens the Launchpad now.

The service answers for the keyboard mode that is set. Each mode has its own keys.

It must load on Python 3.6 or later before Toshy's venv exists, so it imports only the standard
library.
"""
__version__ = '20261229'

import ast
import json
import shutil
import subprocess

from subprocess import DEVNULL, PIPE

SERVICE_NAME            = 'org.cutefish.Shortcuts1'     # the interface has the same name
SERVICE_PATH            = '/org/cutefish/Shortcuts1'
LAUNCHPAD_ACTION        = 'toggle-app-list'

# A key as the service counts it: X keysym and modifier bits (accelerators/accelerator.h)
SHIFT, CONTROL, ALT, META = 1, 2, 4, 8
SUPER_TAP               = (0xffeb, 0)                   # Super_L: Cutefish's own key for the Launchpad
TOSHY_LAUNCHPAD_KEY     = (0xff1b, META)                # Super+Escape: what the installer sets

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
