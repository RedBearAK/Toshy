#!/usr/bin/env python3
__version__ = '20261222'

# toshy_common/builtin_input_devices.py
#
# The built-in input devices of handheld PCs that the keymapper must never grab. Toshy is only
# meant for the external keyboards plugged into such a machine; its own controls (the game
# controller's emulated keyboard, the power and volume keys) belong to the handheld's own
# software.
#
# One table, BUILTIN_INPUT_DEVICES, holds the devices. Each entry is the exact evdev device
# name (what the keymapper's 'ignore_devices' list matches against), the machines it applies
# on (None for any machine, or a set of (sys_vendor, product_name) pairs read from DMI), and,
# as a comment above it, where the name comes from and what the device is.
#
# builtin_devices_to_ignore() returns the names that apply on this machine. A machine
# condition fails closed: a DMI file that is missing, unreadable, too long, not UTF-8 or
# holding any other value means the entry does not apply. Some names in the table (the PC
# keyboard controller of the Steam Deck) are also the name of every laptop's built-in
# keyboard, so a wrong match would silently stop remapping on laptops.
#
# Pointing devices are not listed: the keymapper never grabs them (its pointer monitor only
# reads them).
#
# The function logs nothing; the config file logs what it ignores.

import os


DMI_ROOT_DEFAULT        = '/sys/class/dmi/id'

# DMI files hold one short line. Anything longer than this is not a value we know.
DMI_READ_LIMIT_BYTES    = 256

# The Steam Deck, LCD ('Jupiter') and OLED ('Galileo') models. The pairs are
# /sys/class/dmi/id/sys_vendor and /sys/class/dmi/id/product_name, as matched by:
#   - InputPlumber, rootfs/usr/share/inputplumber/devices/50-steam_deck.yaml
#     (dmi_data: sys_vendor Valve, product_name Jupiter or Galileo)
#   - SteamOS steamos-powerbuttond, steamos-power-button.hwdb
#     ('dmi:*svnValve:pnJupiter:*' and 'dmi:*svnValve:pnGalileo:*', where 'svn' is
#     sys_vendor and 'pn' is product_name)
STEAM_DECK_MACHINES     = frozenset([
    ('Valve', 'Jupiter'),
    ('Valve', 'Galileo'),
])


class BuiltinInputDevice:
    """One built-in device of a handheld: its exact evdev name, and the machines it
    applies on (None means any machine)."""

    def __init__(self, device_name: 'str', machines: 'frozenset | None' = None):
        self.device_name    = device_name
        self.machines       = machines


BUILTIN_INPUT_DEVICES = [

    # Steam Deck controller, emulated keyboard interface (USB 28de:1205, interface 1; the
    # "lizard mode" keyboard that sends arrows, Enter and Esc from the controls). It has a
    # full keyboard key set, so the keymapper's keyboard test passes and it would be
    # grabbed. The mouse interface (interface 0) has the same name; it is a pointing
    # device and is never grabbed either way.
    # Sources: real-device evtest list on a Deck (hajimehoshi/ebiten issue 3268), SDL log
    # on a Deck (godotengine/godot issue 108311), lsusb on a Deck (ValveSoftware/SteamOS
    # issue 1308), SDL test/testevdev.c ("Steam Deck - keyboard", captured from a device).
    # The name is the USB manufacturer and product strings of Valve's controller hardware,
    # so no machine condition is needed.
    BuiltinInputDevice('Valve Software Steam Deck Controller'),

    # The same controller on units whose USB product string is "Steam Controller"
    # (some OLED units, and the Deck under another distribution).
    # Sources: real-device device list (ShadowBlip/InputPlumber issue 433, a Deck on
    # Gentoo), SDL test/testevdev.c (OLED "Galileo" entries, EVIOCGNAME "Valve Software
    # Steam Controller"). Valve's separate Steam Controller (28de:1102) is expected to
    # report the same USB strings for its own emulated keyboard (not confirmed from a dump),
    # which is not meant for remapping either.
    BuiltinInputDevice('Valve Software Steam Controller'),

    # The PC keyboard controller (i8042, bus 0011, 0001:0001). On a Steam Deck it carries
    # only the volume keys and the power key, and SteamOS's steamos-powerbuttond reads the
    # power key from it (the hwdb tells it to ignore "Power Button" on Jupiter and
    # Galileo). A remapper grabbing it breaks the long-press power menu (rvaiya/keyd issue
    # 788). InputPlumber's Steam Deck profile names it too (50-steam_deck.yaml, phys
    # 'isa0060/serio0/input0').
    # The name is the one the kernel's 'atkbd' driver gives every PS/2 keyboard, which is why
    # this entry has a machine condition.
    # On every other laptop this is the built-in keyboard, so it applies ONLY on a Steam
    # Deck, by DMI.
    BuiltinInputDevice('AT Translated Set 2 keyboard', machines=STEAM_DECK_MACHINES),

    # Other handhelds: NO entries yet. A handheld counts for is_listed_handheld() (the start
    # notice's wording) only through an entry with a machine condition, so give its entries
    # the machine's DMI pairs even when the names are unique to it.
    # An entry needs the evdev names from a real device
    # (an 'evtest' list or 'toshy-devices' output from the machine itself), the DMI values
    # of the machine for any name that also exists elsewhere, and what each device carries.
    # What is known so far, from InputPlumber's device profiles (not from device dumps):
    #   - Lenovo Legion Go (LENOVO 83E1): controller interfaces 17ef:6182-6184 and
    #     17ef:61eb-61ed ("... Mouse", "... Touchpad", "... Keyboard"), names not confirmed.
    #   - Lenovo Legion Go S (LENOVO 83L3, 83N6, 83Q2, 83Q3): "wch.cn Legion Go S Mouse" and
    #     "wch.cn Legion Go S Touchpad" (1a86:e310, 1a86:e311), both pointing devices.
    #   - ASUS ROG Ally (ASUSTeK COMPUTER INC., board RC71L): keyboard-like device 0b05:1abe
    #     carrying the extra buttons, name not confirmed.
    #   - On the Legion Go, Go S and Go 2 the power key also arrives through
    #     "AT Translated Set 2 keyboard" (remapped to F16 by steamos-powerbuttond's hwdb).

]


def _read_dmi_value(dmi_root: 'str', file_name: 'str'):
    """The stripped text of one DMI file, or None if it cannot be read, is longer than
    the limit, or is not UTF-8. Never raises."""
    try:
        # Only an absolute folder: a relative one would read from the current folder.
        if not isinstance(dmi_root, str) or not os.path.isabs(dmi_root):
            return None
        file_path = os.path.join(dmi_root, file_name)
        with open(file_path, 'rb') as dmi_file:
            raw_bytes = dmi_file.read(DMI_READ_LIMIT_BYTES + 1)
        if len(raw_bytes) > DMI_READ_LIMIT_BYTES:
            return None
        return raw_bytes.decode('utf-8').strip()
    except (OSError, ValueError, TypeError):
        # ValueError covers UnicodeDecodeError and a path with a NUL byte.
        return None


def _machine_pair(dmi_root: 'str'):
    """(sys_vendor, product_name) of this machine, or None if either is unknown."""
    sys_vendor      = _read_dmi_value(dmi_root, 'sys_vendor')
    product_name    = _read_dmi_value(dmi_root, 'product_name')
    if not sys_vendor or not product_name:
        return None
    return (sys_vendor, product_name)


def builtin_devices_to_ignore(dmi_root: 'str' = DMI_ROOT_DEFAULT):
    """The names of the built-in handheld devices that must not be grabbed on this
    machine, in table order, without duplicates. DMI is read only when an entry has a
    machine condition, and at most once. Never raises; logs nothing."""
    names_lst       = []
    machine_read    = False
    machine         = None
    try:
        for entry in BUILTIN_INPUT_DEVICES:
            if entry.machines is not None:
                if not machine_read:
                    machine         = _machine_pair(dmi_root)
                    machine_read    = True
                if machine is None or machine not in entry.machines:
                    continue
            if entry.device_name not in names_lst:
                names_lst.append(entry.device_name)
    except Exception:
        # A broken table entry must not stop the config from loading. Keep what was
        # gathered so far: those entries were checked.
        pass
    return names_lst


def is_listed_handheld(dmi_root: 'str' = DMI_ROOT_DEFAULT):
    """Whether this machine is one of the handhelds the table names by a machine condition
    (a Steam Deck for now), where Toshy leaves the built-in devices alone and is for external
    keyboards. Entries without a machine condition apply on any machine and do not count. Fails
    closed like the table: a DMI value that cannot be read, or any error, gives False. Never
    raises; logs nothing. The start notice ('scripts/toshy-start-notice.py') words its texts
    by it."""
    try:
        machine = None
        machine_read = False
        for entry in BUILTIN_INPUT_DEVICES:
            if entry.machines is None:
                continue
            if not machine_read:
                machine         = _machine_pair(dmi_root)
                machine_read    = True
            if machine is not None and machine in entry.machines:
                return True
    except Exception:
        pass
    return False


def _is_list_of_strings(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def merged_device_list(user_list, builtin_names, user_only_list=None):
    """The user's own ignore list, unchanged and in order, followed by each built-in name
    that is not in it yet and that the user has not put in their own 'only_devices' list
    (user_only_list): a user's explicit choice wins. That check is by exact name only; a
    device the user lists by path, by-id link or synthetic id is not recognised as the same
    device. A name the user put in their own ignore list stays ignored. Returns None when
    either user list is not a list of strings, so the caller leaves the user's settings
    alone."""
    if not _is_list_of_strings(user_list):
        return None
    if user_only_list is None:
        user_only_list = []
    if not _is_list_of_strings(user_only_list):
        return None
    merged_lst = list(user_list)
    for name in builtin_names:
        if not isinstance(name, str) or name in merged_lst or name in user_only_list:
            continue
        merged_lst.append(name)
    return merged_lst


# End of file #
