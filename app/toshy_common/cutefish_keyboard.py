#!/usr/bin/env python3
"""
toshy_common/cutefish_keyboard.py

Toshy's changes to the keyboard settings of Cutefish 1.0 and later: its keyboard mode, and the key
of its Launchpad. Used by the installer ("install", "apply-tweaks", "remove-tweaks", "uninstall"),
by 'toshy-tweaks cutefish-keys', which runs this module, and by the config when it starts.

Cutefish's own compositor has two keyboard modes. In 'command', its default, the compositor
itself gives the keys Mac-style shortcuts: it exchanges modifier keys and rewrites shortcuts for
the focused window. It does that to the keys Toshy sends too, so that both remap at once. In 'pc'
it passes the keys on as they are, which is what Toshy needs. 'pc' is "Ctrl" on the Keyboard page
of Cutefish's Settings, 'command' is "Command".

In the mode 'pc', tapping Super alone opens the Launchpad. Outside terminals, that is the physical
Ctrl key when Toshy remaps. So the Launchpad gets Super+Escape instead. A Launchpad key that the
user has set is never replaced. Each mode has its own keys, so the key is changed after the mode
is set, and put back before.

  apply_tweaks()    sets both, and remembers what was there before Toshy's first change
  remove_tweaks()   puts both back, unless the user has chosen something else since
  start_mode_check()    for the config: a warning when it starts while Cutefish remaps too. The
                        mode is the user's setting, so nothing is changed there.

What was there before is remembered in two files of the user's state folder, which an update of
Toshy does not touch: one word with the mode, only if it was another one than 'pc', and a mark that
the Launchpad's key was changed.

It must load on Python 3.6 or later before Toshy's venv exists, so it imports only the standard
library and modules of 'toshy_common' that do the same.
"""
__version__ = '20261229'

import os
import re
import sys
import time
import shutil
import threading
import subprocess

from subprocess import DEVNULL, PIPE

from toshy_common import cutefish_service
from toshy_common.cutefish_service import (CUTEFISH_COMPOSITOR, LAUNCHPAD_ACTION, SUPER_TAP, TOSHY_LAUNCHPAD_KEY,
                                            key_text, mode_or_none, read_mode, set_mode)
from toshy_common.logger import error
from toshy_common.toshy_folders import config_folder

PC_MODE                 = 'pc'
COMMAND_MODE            = 'command'
MODE_FILE               = 'cutefish-keyboard-mode'
LAUNCHPAD_FILE          = 'cutefish-launchpad-key'

TWEAK_COMMAND           = 'toshy-tweaks cutefish-keys'
SETTINGS_WORDS          = "choose \"Ctrl\" as the shortcut key on the Keyboard page of Cutefish's Settings"
# The config reads the Launchpad's key when it starts, and in the mode 'command' there is none
RESTART_WORDS           = "then restart Toshy with 'toshy-services-restart'"
TURN_OFF_COMMANDS       = ('toshy-services-stop', 'toshy-services-disable')    # now, and at the next logins
TURN_ON_COMMANDS        = ('toshy-services-enable', 'toshy-services-start')     # the way back from those
CANNOT_ASK              = 'Cutefish cannot be asked from here (an ssh login, or no Cutefish session)'

START_CHECK_LIMIT_SECS  = 3
NOTICE_PAUSE_SECS       = 30        # longer than the pause between two starts of a service that keeps failing
NOTICE_FILE             = 'toshy-cutefish-mode-notice'
CONFIG_SERVICE          = 'toshy-config.service'


def _state_file_path(file_name) -> 'str':
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(state_home, 'toshy', file_name)


def _remembered_mode() -> 'str | None':
    try:
        with open(_state_file_path(MODE_FILE), 'r', encoding='utf-8', errors='replace') as state_file:
            return mode_or_none(state_file.read(100).strip())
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


def _set_pc_mode(again_command) -> 'bool':
    """Set the 'pc' mode, and say so. True if it is set now. 'again_command' does this again, for
    the message when it cannot be done from here."""
    mode = read_mode()
    if mode == PC_MODE:
        print("Cutefish's keyboard mode is 'pc' already, as Toshy needs it.")
        return True
    by_hand_text = (f"Toshy needs the mode 'pc'. In a terminal of the Cutefish desktop, run:\n"
                    f"    {again_command}\n"
                    f"Or {SETTINGS_WORDS},\n"
                    f"{RESTART_WORDS}.")
    if mode is None:
        error(f"Cutefish's keyboard mode was not changed: {CANNOT_ASK}.")
        print(by_hand_text)
        return False
    # First, so that the user's mode is never lost. Without it the mode stays as it is. The mode
    # from before Toshy's first change stays remembered when the user has changed it since.
    if _remembered_mode() in (None, PC_MODE) and not _remember(MODE_FILE, mode):
        error(f"Cutefish's keyboard mode was not changed: the present one, '{mode}', could not be saved.")
        print(by_hand_text)
        return False
    if not set_mode(PC_MODE):
        error(f"Cutefish did not accept the keyboard mode 'pc'. It was '{mode}' before.")
        print(by_hand_text)
        return False
    print(f"Changed Cutefish's keyboard mode from '{mode}' to 'pc'. In the mode '{mode}' Cutefish remaps\n"
            f"shortcuts itself, on top of Toshy. Uninstalling Toshy puts '{_remembered_mode()}' back.")
    return True


def _restore_mode(remove_command):
    """Put the mode back that _set_pc_mode() replaced, unless the user has changed it since."""
    remembered = _remembered_mode()
    if remembered is None or remembered == PC_MODE:
        print("Cutefish's keyboard mode is left as it is: Toshy has not changed it.")
        _forget(MODE_FILE)
        return
    mode = read_mode()
    if mode is not None and mode != PC_MODE:
        print(f"Cutefish's keyboard mode is left at '{mode}', which was set after Toshy's change.")
        _forget(MODE_FILE)
        return
    if mode is None or not set_mode(remembered):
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
    shortcuts = cutefish_service.read_shortcuts()
    if shortcuts is None or LAUNCHPAD_ACTION not in shortcuts:
        return None, {}
    return shortcuts[LAUNCHPAD_ACTION], {key: action for action, keys in shortcuts.items() for key in keys}


def _move_launchpad_key() -> 'bool':
    """Give the Launchpad Super+Escape in place of the Super tap, and say so. True if it was changed.
    Only for the mode 'pc'. Whatever else opens it stays, and so does a user's own choice."""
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
    if not cutefish_service.replace_key(LAUNCHPAD_ACTION, SUPER_TAP, TOSHY_LAUNCHPAD_KEY):
        error("Cutefish did not accept Super+Escape as the key of its Launchpad.")
        if SUPER_TAP in (_launchpad_keys()[0] or {}):
            _forget(LAUNCHPAD_FILE)
        return False
    print("Changed the key of Cutefish's Launchpad from tapping Super to Super+Escape. With Toshy it\n"
            "opens with Cmd+Space, and no longer when the Ctrl key is tapped. Uninstalling Toshy puts\n"
            "the Super key back.")
    return True


def _restore_launchpad_key(remove_command) -> 'bool':
    """Give the Launchpad the Super tap back that _move_launchpad_key() took, unless the user has
    changed its key since. True if it was changed. Before _restore_mode(): in another mode the key
    cannot be reached."""
    if not os.path.lexists(_state_file_path(LAUNCHPAD_FILE)):
        return False
    mode = read_mode()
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
    if not cutefish_service.replace_key(LAUNCHPAD_ACTION, TOSHY_LAUNCHPAD_KEY, SUPER_TAP):
        error("The key of Cutefish's Launchpad was not put back to the Super key: Cutefish did not accept it.")
        return False
    _forget(LAUNCHPAD_FILE)
    print("Tapping the Super key opens Cutefish's Launchpad again, as before Toshy.")
    return True


def _keymapper_lacks_cutefish(python_path) -> 'bool':
    """True if the installed keymapper has no window context method for the new Cutefish. Only its
    clear "no" counts: False also when there is no such Python, or it cannot load the keymapper."""
    check_code = ("from xwaykeyz.lib.window_context import WindowContextProviderInterface as providers; "
                    f"print(('wayland', '{CUTEFISH_COMPOSITOR}') in providers._environment_registry)")
    try:
        result = subprocess.run([python_path, '-I', '-c', check_code], stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL,
                                timeout=30, universal_newlines=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == 'False'


def _reload_running_config():
    """The config reads the Launchpad's key when it starts, so a running one has to start again."""
    if not shutil.which('systemctl'):
        print("If Toshy is running, restart it ('toshy-config-restart'), so that Cmd+Space sends the right key.")
        return
    try:
        # Does nothing when the service is not running
        subprocess.run(['systemctl', '--user', 'try-restart', CONFIG_SERVICE], stdin=DEVNULL, stdout=DEVNULL,
                        stderr=DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass


def apply_tweaks(python_path, again_command, config_starts_later=False, autostart_is_off=False) -> 'bool':
    """Make Cutefish's keyboard settings the ones Toshy needs, and say what was done. True if the
    mode is right now. 'python_path' is the Python that has the keymapper, 'again_command' does
    this again. With 'config_starts_later' the caller starts the config after this, so that a
    running one is left alone here. With 'autostart_is_off' another mode than 'pc' is the user's
    choice of Cutefish's shortcuts over Toshy's, and stays: Toshy won't run after the next login."""
    if _keymapper_lacks_cutefish(python_path):
        print("Cutefish's keyboard settings are left as they are: the installed keymapper does not\n"
                "support this version of Cutefish, so its own shortcuts stay in use.")
        return False
    mode_before = read_mode()
    if autostart_is_off and mode_before not in (None, PC_MODE):
        print(f"Cutefish's keyboard mode stays '{mode_before}', as 'Autostart Toshy' is off. To use Toshy's "
                f"shortcuts, run '{again_command}'.\n"
                f"This update still starts Toshy, which then runs until the next logout. To stop it now, run "
                f"'{TURN_OFF_COMMANDS[0]}'.")
        return False
    if not _set_pc_mode(again_command):
        return False
    has_changed = _move_launchpad_key() or mode_before != PC_MODE
    if has_changed and not config_starts_later:
        _reload_running_config()
    return True


def remove_tweaks(again_command):
    """Put back what apply_tweaks() changed, and say so. A config that is still running starts
    again only then, so that it finds the mode it will work with."""
    has_changed = _restore_launchpad_key(again_command)
    _restore_mode(again_command)
    if has_changed:
        _reload_running_config()


def _notice_is_due() -> 'bool':
    """False if the last one was a moment ago: a service that keeps failing starts again and again.
    Every start counts, so that a longer row of them shows only the first."""
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR', '')
    if not os.path.isabs(runtime_dir):
        return True
    notice_path = os.path.join(runtime_dir, NOTICE_FILE)
    try:
        is_due = not 0 <= time.time() - os.stat(notice_path).st_mtime < NOTICE_PAUSE_SECS
    except OSError:
        is_due = True
    try:
        with open(notice_path, 'w', encoding='utf-8'):
            pass
        os.utime(notice_path, None)
    except OSError:
        pass
    return is_due


def _check_mode(send_notification):
    if read_mode(START_CHECK_LIMIT_SECS) != COMMAND_MODE:
        return
    error(f"Cutefish is remapping the keys too, so shortcuts will be wrong. Choose one of the two:\n"
            f"       Toshy's remapping: run '{TWEAK_COMMAND}',\n"
            f"         or {SETTINGS_WORDS},\n"
            f"         {RESTART_WORDS}\n"
            f"       Cutefish's own remapping: turn Toshy off with '{' ; '.join(TURN_OFF_COMMANDS)}'")
    if _notice_is_due():
        # Has to fit the four lines of Cutefish's notifications
        send_notification(message=f"Cutefish remaps the keys too, so shortcuts are wrong. To fix it: "
                                    f"'{TWEAK_COMMAND}'. To keep Cutefish's keys: "
                                    f"'{' ; '.join(TURN_OFF_COMMANDS)}'.", urgency='critical')


def start_mode_check(send_notification) -> 'threading.Thread':
    """Warn if Cutefish remaps the keys itself now. Read once, in a thread of its own, so that the
    config does not wait for it. An unknown mode or no answer gives no warning."""
    thread = threading.Thread(target=_check_mode, args=(send_notification,), name='cutefish-mode-check', daemon=True)
    thread.start()
    return thread


def mode_report() -> 'str':
    """The mode, for a report on the session."""
    mode = read_mode(START_CHECK_LIMIT_SECS)
    words = {PC_MODE: 'as Toshy needs it',
                COMMAND_MODE: f"Cutefish remaps the keys too: run '{TWEAK_COMMAND}'"}.get(mode, 'not known to Toshy')
    return f"'{mode}' ({words})" if mode else 'could not be read'


def _config_is_barebones() -> 'bool':
    try:
        with open(os.path.join(config_folder(), 'toshy_config.py'), encoding='utf-8', errors='replace') as config_file:
            return bool(re.search(r'###  SLICE_MARK_(?:START|END): \w*barebones\w*  ###', config_file.read()))
    except OSError:
        return False


def main() -> 'int':
    """The tweak 'cutefish-keys'. Runs with the Python that has the keymapper."""
    from toshy_common.env_context import detect_environment
    if detect_environment().WINDOW_MGR != CUTEFISH_COMPOSITOR:
        print("Nothing was changed: this session is not Cutefish 1.0 or later.", file=sys.stderr)
        return 1
    if _config_is_barebones():
        print("Nothing was changed: the barebones config remaps nothing by itself, so Cutefish's own\n"
                "shortcuts stay in use.", file=sys.stderr)
        return 1
    if not apply_tweaks(sys.executable, TWEAK_COMMAND):
        return 1
    # In mode 'pc' nothing remaps the keys while Toshy is off, and a stopped one was not started here
    print(f"If you had turned Toshy off, turn it on again with '{' ; '.join(TURN_ON_COMMANDS)}'.")
    return 0


if __name__ == '__main__':
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    sys.exit(main())

# End of file #
