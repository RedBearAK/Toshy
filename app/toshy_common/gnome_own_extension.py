__version__ = '20261229'

# Toshy's own GNOME Shell extension: choosing the copy for the running GNOME Shell, putting it in
# place, switching it on, removing it, and saying in what state it is.
#
# The extension tells the keymapper which window has the focus in a GNOME Wayland session. Toshy
# ships it in 'gnome-extension/', one folder for each range of GNOME versions, and the
# 'shell-version' list in each folder's 'metadata.json' is the only place that names versions. It
# is not on extensions.gnome.org, so nothing here needs the network or a dialog.
#
# GNOME Shell reads the folders of new extensions only when it starts, on Wayland at a login. What
# is put in place here therefore runs from the next login on; an extension that runs already goes
# on with the files it was started with.
#
# The user's switch is respected. switch_on() comes before the folder is put in place, so a folder
# that is there means that the extension was switched on once: if it is not on now, somebody
# switched it off, and it stays off. A removed folder is a new start.
#
# The installer runs this before any venv exists, on the system Python: standard library and
# Python 3.6 syntax only. Used by 'setup_toshy.py' and 'toshy-window-check'.

import os
import json
import time
import shutil

from toshy_common.gnome_ext_install import (GVariantTextError, OWN_SESSION_LOCAL_DISPLAY,
                                            SETTLE_CHECKS, SETTLE_EVERY_SECONDS, STATE_ACTIVE,
                                            STATE_ERROR, STATE_OUT_OF_DATE, ShellExtensionsBus,
                                            is_switched_off, map_supports, parse_gvariant_text,
                                            quoted_names, run_quick, state_of, state_text,
                                            version_parts, window_context_running)


OWN_UUID                    = 'window-info@toshy.app'
OWN_NAME                    = 'Toshy Window Info'
COPIES_FOLDER               = 'gnome-extension'         # in Toshy's program folder
NEEDED_FILES                = ('extension.js', 'metadata.json')

SETTINGS_SCHEMA             = 'org.gnome.shell'
ENABLED_KEY                 = 'enabled-extensions'
DISABLED_KEY                = 'disabled-extensions'     # wins over the other; not in GNOME 3.32
ALL_OFF_KEY                 = 'disable-user-extensions'
SETTINGS_CALL_SECONDS       = 10

# What install_own_extension() found or did
RUNNING                     = 'running'             # GNOME Shell runs it
NEXT_LOGIN                  = 'next-login'          # in place and on, starts at the next login
SWITCHED_OFF                = 'switched-off'        # the user switched it off, so it stays off
ALL_OFF                     = 'all-off'             # in place and on, but GNOME has all extensions off
NO_COPY                     = 'no-copy'             # no copy is for this version of GNOME Shell
NO_SHELL                    = 'no-shell'            # no GNOME Shell answers here
FAILED                      = 'failed'              # it could not be put in place or switched on
READY_STATES                = (RUNNING, NEXT_LOGIN)
COVERING_STATES             = (RUNNING, NEXT_LOGIN, SWITCHED_OFF, ALL_OFF)

ALL_OFF_ADVICE = ("To switch extensions on, use the main switch in the Extensions app, or run:\n"
                    f"  gsettings set {SETTINGS_SCHEMA} {ALL_OFF_KEY} false")


# ---------------------------------------------------------------------------------------------
# The copies that Toshy ships
# ---------------------------------------------------------------------------------------------

def shipped_copies(copies_dir: 'str') -> 'list':
    """(folder, list of GNOME versions) for each usable copy in 'copies_dir'. A folder without
    the needed files, or whose 'metadata.json' is not that of this extension, is left out."""
    copies = []
    try:
        names = sorted(os.listdir(copies_dir))
    except OSError:
        return copies
    for name in names:
        folder = os.path.join(copies_dir, name)
        if not all(os.path.isfile(os.path.join(folder, needed)) for needed in NEEDED_FILES):
            continue
        try:
            with open(os.path.join(folder, 'metadata.json'), encoding='utf-8') as metadata_file:
                metadata = json.load(metadata_file)
        except (OSError, ValueError, RecursionError):
            continue
        versions = metadata.get('shell-version') if isinstance(metadata, dict) else None
        if isinstance(versions, list) and metadata.get('uuid') == OWN_UUID:
            copies.append((folder, [version for version in versions if isinstance(version, str)]))
    return copies


def copy_for(copies: 'list', shell_version: 'str') -> 'str | None':
    """The folder of the copy that lists this version of GNOME Shell, None if none does."""
    for folder, versions in copies:
        if map_supports(versions, shell_version):
            return folder
    return None


def _version_order(version: 'str') -> 'tuple':
    parts = version_parts(version) or ('0', '')
    return int(parts[0]), int(parts[1] or 0)


def not_covered_text(copies: 'list', shell_version: 'str') -> 'str':
    """Why no copy is for this version, and what to do, in one or two lines."""
    versions = sorted((version for _folder, listed in copies for version in listed), key=_version_order)
    if not versions:
        return ("The files of Toshy's own window extension are not in the Toshy folder.\n"
                "Download Toshy again to get them.")
    shown_version = '.'.join(part for part in version_parts(shell_version) or (shell_version,) if part)
    if _version_order(shell_version) < _version_order(versions[0]):
        return (f"Toshy's own window extension is not for GNOME {shown_version} "
                f"(it starts at {versions[0]}).")
    return (f"Toshy's own window extension doesn't know GNOME {shown_version} yet "
            f"(it covers up to {versions[-1]}).\nUpdate Toshy when a newer version is out.")


# ---------------------------------------------------------------------------------------------
# The installed folder
# ---------------------------------------------------------------------------------------------

def extension_folder(home_dir: 'str') -> 'str':
    """Where GNOME Shell looks for this extension among the user's own."""
    data_home = os.environ.get('XDG_DATA_HOME', '')
    # In a terminal of a snap (an editor's, for one) it is the snap's own folder, not the shell's
    if not os.path.isabs(data_home) or '/snap/' in data_home:
        data_home = os.path.join(home_dir, '.local', 'share')
    return os.path.join(data_home, 'gnome-shell', 'extensions', OWN_UUID)


def _work_folders(target_dir: 'str') -> 'tuple':
    """The names beside the target that put_in_place() uses for a moment: the new files before
    they take the place, and the old folder until they have it."""
    parent_dir, name = os.path.split(target_dir)
    return os.path.join(parent_dir, f'.{name}.new'), os.path.join(parent_dir, f'.{name}.old')


def _remove(path: 'str'):
    """Remove a folder, a file or a link (never what a link leads to), if it is there."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.unlink(path)


def bring_back_old_folder(target_dir: 'str'):
    """If an earlier run was cut off between the two renames of put_in_place(), undo the first."""
    _new_dir, old_dir = _work_folders(target_dir)
    if os.path.isdir(old_dir) and not os.path.lexists(target_dir):
        os.rename(old_dir, target_dir)


def put_in_place(source_dir: 'str', target_dir: 'str'):
    """Make 'target_dir' a folder with the files of 'source_dir' and nothing else. They are written
    beside it first and take the place by a rename, so GNOME Shell never finds half a copy. Raises
    OSError; what was there before is still there then."""
    new_dir, old_dir = _work_folders(target_dir)
    os.makedirs(os.path.dirname(target_dir), exist_ok=True)
    _remove(new_dir)
    os.mkdir(new_dir)
    for name in sorted(os.listdir(source_dir)):
        source_path = os.path.join(source_dir, name)
        if not os.path.isfile(source_path):
            continue
        # Content only: in a Nix store the files and folders are read-only
        with open(source_path, 'rb') as source_file, open(os.path.join(new_dir, name), 'wb') as new_file:
            shutil.copyfileobj(source_file, new_file)
            new_file.flush()
            os.fsync(new_file.fileno())
    if not os.path.lexists(target_dir):
        os.rename(new_dir, target_dir)
        return
    _remove(old_dir)
    os.rename(target_dir, old_dir)
    try:
        os.rename(new_dir, target_dir)
    except BaseException:       # Ctrl+C included
        os.rename(old_dir, target_dir)
        raise
    try:
        _remove(old_dir)
    except OSError:
        pass                    # the new files are in place; the next run tries again


# ---------------------------------------------------------------------------------------------
# GNOME Shell's settings
# ---------------------------------------------------------------------------------------------

class SettingsError(Exception):
    """A setting of GNOME Shell could not be read or changed; the text says why."""


def _gvariant_string(text: 'str') -> 'str':
    """A string in GVariant text form. 'gsettings' takes any printable character as it is."""
    shown = ''.join(char if char.isprintable() else f'\\U{ord(char):08x}'
                    for char in text.replace('\\', '\\\\').replace("'", "\\'"))
    return f"'{shown}'"


class ShellSettings:
    """GNOME Shell's settings on extensions, through 'gsettings'. Each change starts from a list
    that was read just before, and is read again after."""

    def __init__(self, gsettings_path: 'str', runner=run_quick):
        self.gsettings_path = gsettings_path
        self.runner = runner
        self._keys = None

    def _run(self, *words) -> 'str':
        status, stdout, stderr = self.runner([self.gsettings_path] + list(words), SETTINGS_CALL_SECONDS)
        if status != 0:
            reason = stderr.decode('utf-8', 'replace').strip() or f'exit status {status}'
            raise SettingsError(f"'gsettings {words[0]}' failed: {reason.splitlines()[0]}")
        return stdout.decode('utf-8', 'replace').strip()

    def _has_key(self, key: 'str') -> 'bool':
        if self._keys is None:
            self._keys = self._run('list-keys', SETTINGS_SCHEMA).split()
        return key in self._keys

    def read(self, key: 'str', missing):
        """The value of a key, 'missing' in a GNOME version without that key."""
        if not self._has_key(key):
            return missing
        text = self._run('get', SETTINGS_SCHEMA, key)
        try:
            return parse_gvariant_text(text)
        except (GVariantTextError, RecursionError):
            raise SettingsError(f"the setting '{key}' could not be read")

    def read_list(self, key: 'str') -> 'list':
        entries = self.read(key, [])
        if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
            raise SettingsError(f"the setting '{key}' is not a list of names")
        return entries

    def set_listed(self, key: 'str', listed: 'bool'):
        """Have this extension once in the list of 'key', or not at all. The other entries stay
        as they are, and nothing is written when the list is right already."""
        entries = self.read_list(key)
        if entries.count(OWN_UUID) == int(listed):
            return
        wanted = [entry for entry in entries if entry != OWN_UUID] + ([OWN_UUID] if listed else [])
        self._run('set', SETTINGS_SCHEMA, key, '[' + ', '.join(map(_gvariant_string, wanted)) + ']')
        # Without dconf or a session bus 'gsettings' can report success and keep nothing
        if (OWN_UUID in self.read_list(key)) != listed:
            raise SettingsError(f"the change of the setting '{key}' was not kept")

    def is_on(self) -> 'bool':
        return OWN_UUID in self.read_list(ENABLED_KEY) and OWN_UUID not in self.read_list(DISABLED_KEY)

    def switch_on(self):
        self.set_listed(DISABLED_KEY, False)
        self.set_listed(ENABLED_KEY, True)

    def forget(self):
        """Take the extension out of both lists. A running shell then stops it."""
        self.set_listed(ENABLED_KEY, False)
        self.set_listed(DISABLED_KEY, False)

    def all_off(self) -> 'bool':
        return self.read(ALL_OFF_KEY, False) is True


def switch_on_advice(shell_version: 'str') -> 'str':
    if version_parts(shell_version) == ('3', '32'):     # without the command and the app
        return "To switch it on, use GNOME Tweaks."
    return f"To switch it on, use the Extensions app, or run:\n  gnome-extensions enable {OWN_UUID}"


# ---------------------------------------------------------------------------------------------
# Install, remove, report
# ---------------------------------------------------------------------------------------------

class OwnExtensionReport:
    """'state' is one of the words above, 'others_running' the names of the other window context
    extensions that GNOME Shell runs now."""

    def __init__(self, state: 'str', others_running=()):
        self.state = state
        self.others_running = list(others_running)

    @property
    def covers(self) -> 'bool':
        """Whether Toshy's own extension is the one for this GNOME, so that none is downloaded."""
        return self.state in COVERING_STATES

    @property
    def ready(self) -> 'bool':
        """Whether it runs now or from the next login on."""
        return self.state in READY_STATES


def _session_bus_known() -> 'bool':
    """Whether there is a session bus to ask. Without one 'gdbus' may start a bus of its own."""
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR')
    return bool(os.environ.get('DBUS_SESSION_BUS_ADDRESS')
                or (runtime_dir and os.path.exists(os.path.join(runtime_dir, 'bus'))))


def _info_after_change(bus: 'ShellExtensionsBus', sleep) -> 'dict':
    """What GNOME Shell says about the extension. If it knows it from before, it may be starting
    it at this moment, because of the changed setting."""
    for check in range(SETTLE_CHECKS):
        if check:
            sleep(SETTLE_EVERY_SECONDS)
        info = bus.extension_info(OWN_UUID).first_value
        if not isinstance(info, dict) or not info:
            return {}
        if state_of(info) in (STATE_ACTIVE, STATE_ERROR, STATE_OUT_OF_DATE):
            break
    return info


def install_own_extension(copies_dir: 'str', home_dir: 'str', session_type: 'str', own_session: 'str',
                            out=print, bus=None, settings=None, which=shutil.which,
                            sleep=time.sleep) -> 'OwnExtensionReport':
    """Put the copy for the running GNOME Shell in place and switch it on, unless the user switched
    it off. Says with 'out' what it did; says nothing when no GNOME Shell answers. 'own_session' is
    the answer of 'env_context.detect_own_session()': there is no dialog, so this works over ssh too,
    if the user's session bus is there."""
    if bus is None:
        gdbus_path = which('gdbus')
        if not gdbus_path or (own_session != OWN_SESSION_LOCAL_DISPLAY and not _session_bus_known()):
            return OwnExtensionReport(NO_SHELL)
        bus = ShellExtensionsBus(gdbus_path)
    shell_version = bus.shell_version().first_value
    if not isinstance(shell_version, str):
        return OwnExtensionReport(NO_SHELL)

    def say(text):
        for line in text.splitlines():
            out(f"  {line}")

    listing = bus.list_extensions().first_value
    others = [name for _uuid, name in window_context_running(listing)] if isinstance(listing, dict) else []
    out(f"Toshy's own window extension, '{OWN_NAME}' ('{OWN_UUID}'):")
    copies = shipped_copies(copies_dir)
    source_dir = copy_for(copies, shell_version)
    if source_dir is None:
        say(not_covered_text(copies, shell_version))
        return OwnExtensionReport(NO_COPY, others)

    target_dir = extension_folder(home_dir)
    try:
        if settings is None:
            gsettings_path = which('gsettings')
            if not gsettings_path:
                raise SettingsError("the command 'gsettings' was not found")
            settings = ShellSettings(gsettings_path)
        bring_back_old_folder(target_dir)
        was_there = os.path.isdir(target_dir)
        switched_off = was_there and not settings.is_on()
        if not switched_off:
            settings.switch_on()        # before the folder is there: see the top of this file
        put_in_place(source_dir, target_dir)
        all_off = settings.all_off()
    except (OSError, SettingsError) as problem:
        say(f"It could not be put in place and switched on: {problem}")
        return OwnExtensionReport(FAILED, others)

    if switched_off:
        say("It was switched off in GNOME and stays that way (its files are up to date).")
        say(switch_on_advice(shell_version))
        return OwnExtensionReport(SWITCHED_OFF, others)
    say(f"{'Its files are up to date' if was_there else 'Installed'}, and it is switched on.")
    if session_type == 'x11':
        say("(Toshy needs it only in a Wayland session. It is there now so that a Wayland login\n"
            "works too.)")
    if all_off:
        say("But extensions are switched off in GNOME, so it does not run.")
        say(ALL_OFF_ADVICE)
        return OwnExtensionReport(ALL_OFF, others)
    info = _info_after_change(bus, sleep)
    running = state_of(info) == STATE_ACTIVE
    if state_of(info) == STATE_ERROR:
        say(f"GNOME Shell could not run it so far ({' '.join(state_text(info).split())}).")
    say("GNOME Shell runs it." if running else "GNOME Shell starts it at the next login.")
    if others:
        say(f"Leaving {quoted_names(others)} as it is: Toshy asks its own extension first.")
    return OwnExtensionReport(RUNNING if running else NEXT_LOGIN, others)


def remove_own_extension(home_dir: 'str', on_gnome: 'bool', out=print, settings=None,
                            which=shutil.which) -> 'list':
    """Switch the extension off, take it out of GNOME Shell's settings and remove its folder, and
    nothing else. Outside GNOME only if the folder is there. Returns the problems as texts."""
    target_dir = extension_folder(home_dir)
    folders = [path for path in (target_dir,) + _work_folders(target_dir) if os.path.lexists(path)]
    if not folders and not on_gnome:
        return []
    problems = []
    try:
        if settings is None:
            gsettings_path = which('gsettings')
            if not gsettings_path:
                raise SettingsError("the command 'gsettings' was not found")
            settings = ShellSettings(gsettings_path)
        settings.forget()
    except SettingsError as settings_err:
        if folders:             # else there is nothing that would matter
            problems.append(f"'{OWN_UUID}' may still be in GNOME Shell's list of extensions, which does "
                            f"no harm: {settings_err}")
    for path in folders:
        try:
            _remove(path)
        except OSError as os_err:
            problems.append(f"The folder '{path}' could not be removed: {os_err}")
    if folders and not os.path.lexists(target_dir):
        out(f"Removed Toshy's own GNOME Shell extension, '{OWN_NAME}'.")
    return problems


def _all_off_now(bus: 'ShellExtensionsBus', settings, which) -> 'bool':
    """Whether extensions are switched off altogether. An old GNOME such as 3.32 has only the setting
    for it, and no property to ask for."""
    enabled = bus.user_extensions_enabled().first_value
    if isinstance(enabled, bool):
        return not enabled
    gsettings_path = which('gsettings')
    if settings is None and gsettings_path:
        settings = ShellSettings(gsettings_path)
    try:
        return settings is not None and settings.all_off()
    except SettingsError:
        return False


def own_extension_state_text(copies_dir: 'str', home_dir: 'str', bus=None, settings=None,
                                which=shutil.which) -> 'str':
    """For 'toshy-window-check': the state of the extension in the running GNOME Shell and, when it
    does not run, the way out."""
    start = f"Toshy's own extension, '{OWN_NAME}' ('{OWN_UUID}')"
    if bus is None:
        gdbus_path = which('gdbus')
        if not gdbus_path:
            return f"{start}: its state is not known,\nbecause the command 'gdbus' was not found."
        bus = ShellExtensionsBus(gdbus_path)
    shell_version = bus.shell_version().first_value
    info_result = bus.extension_info(OWN_UUID)
    info = info_result.first_value
    if not isinstance(shell_version, str) or not isinstance(info, dict):
        return (f"{start}: its state is not known,\nbecause GNOME Shell does not answer "
                f"({info_result.error_text or 'no version in its answer'}).")
    state = state_of(info)
    if state == STATE_ACTIVE:
        return f"{start}, runs. Toshy asks it first."

    copies = shipped_copies(copies_dir)
    covered = copy_for(copies, shell_version) is not None
    if _all_off_now(bus, settings, which):
        return f"{start}, does not run,\nbecause extensions are switched off in GNOME.\n{ALL_OFF_ADVICE}"
    if not covered and (not info or state == STATE_OUT_OF_DATE):
        return (f"{start}, does not run.\n{not_covered_text(copies, shell_version)}\n"
                f"One of the other extensions that the Toshy README names can do its work.")
    if not info:
        if os.path.isdir(extension_folder(home_dir)):
            listing = bus.list_extensions().first_value
            others = window_context_running(listing) if isinstance(listing, dict) else []
            if others:
                other_one = f"'{others[0][1]}'" if len(others) == 1 else 'one of the others that run now'
                return (f"{start}, is installed\nand takes over at the next login. "
                        f"Until then Toshy works with {other_one}.")
            return (f"{start}, is installed,\nbut GNOME Shell has not loaded it yet. "
                    f"Log out and back in to start it.")
        return f"{start}, is not installed.\nRun 'toshy-reinstall', then log out and back in."
    if state == STATE_OUT_OF_DATE:
        return (f"{start}, is out of date:\nthe installed copy is not for GNOME {shell_version}. "
                f"Run 'toshy-reinstall', then log out and back in.")
    if state == STATE_ERROR:
        return (f"{start}, does not run.\nGNOME Shell reports: {state_text(info)}\n"
                f"Run 'toshy-reinstall', then log out and back in. If the error stays, please open an issue.")
    if is_switched_off(info):
        return f"{start}, is switched off.\n{switch_on_advice(shell_version)}"
    return (f"{start}, does not run\n(state: {state_text(info)}). "
            f"Log out and back in. If that does not help, run 'toshy-reinstall'.")


# End of file #
