#!/usr/bin/env python3
"""
tests/test_builtin_input_devices.py

Checks the table of built-in handheld input devices that the keymapper must never grab
('toshy_common/builtin_input_devices.py') and the section of both default configs that hands
the names to the keymapper's 'ignore_devices' list:

  - builtin_devices_to_ignore() with DMI folder stand-ins (each test makes its own folder
    with tempfile.mkdtemp(); nothing reads the real '/sys'): the two Valve controller names
    on every machine, and "AT Translated Set 2 keyboard" only for sys_vendor 'Valve' with
    product_name 'Jupiter' or 'Galileo'. A laptop vendor, Valve with another product, other
    capitals, missing files or folder, an empty file, a file past the read limit, a folder
    where a file should be, an unreadable file, bytes that are not UTF-8, a NUL byte and a
    second line all leave the keyboard name out. A value with trailing whitespace and a
    newline still matches, and so does a value padded to exactly the read limit.
  - merged_device_list(): the user's list is kept in order, built-in names are added once,
    and a value that is not a list of strings gives None.
  - The section of each config (from its 'BUILT-IN HANDHELD DEVICES' comment to the end
    comment), run with stand-ins for the keymapper's 'devices_api', 'debug' and 'error' and
    with the real table function pointed at a DMI stand-in: the user's own 'only_devices' and
    'ignore_devices' entries are kept and the built-in names added, one debug line names each
    built-in device in single quotes, a built-in name the user put in 'only_devices' is not
    ignored (by exact name), and unreadable settings leave them alone with an error.
    It sits after the 'keymapper_api' slice, outside every slice.
  - The same section against the real keymapper module 'xwaykeyz.config_api' (its
    '_DEVICE_ARGS' read back the way 'cli.py' does after loading the config).

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261222'

import os
import sys
import stat
import types
import shutil
import tempfile
import functools

REPO_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from toshy_common import builtin_input_devices as builtin_devices

CONFIG_DIR = os.path.join(REPO_DIR, 'default-toshy-config')
CONFIG_FILES = ('toshy_config.py', 'toshy_config_barebones.py')
SECTION_START = '# BUILT-IN HANDHELD DEVICES'
SECTION_END = '# END OF BUILT-IN HANDHELD DEVICES'
SLICE_END = '###  SLICE_MARK_END: keymapper_api  ###'

DECK_CONTROLLER = 'Valve Software Steam Deck Controller'
STEAM_CONTROLLER = 'Valve Software Steam Controller'
AT_KEYBOARD = 'AT Translated Set 2 keyboard'
CONTROLLER_NAMES = [DECK_CONTROLLER, STEAM_CONTROLLER]
DECK_NAMES = [DECK_CONTROLLER, STEAM_CONTROLLER, AT_KEYBOARD]
READ_LIMIT = builtin_devices.DMI_READ_LIMIT_BYTES


def _make_dmi_folder(parent_dir, folder_name, file_values):
    """A DMI stand-in folder: each value is bytes to write, None to leave the file out, or
    'folder' to put a folder where the file should be."""
    dmi_dir = os.path.join(parent_dir, folder_name)
    os.makedirs(dmi_dir)
    for file_name, file_value in file_values.items():
        file_path = os.path.join(dmi_dir, file_name)
        if file_value is None:
            continue
        if file_value == 'folder':
            os.makedirs(file_path)
            continue
        with open(file_path, 'wb') as dmi_file:
            dmi_file.write(file_value)
    return dmi_dir


def _dmi(sys_vendor, product_name):
    return {'sys_vendor': sys_vendor, 'product_name': product_name}


# (folder name, DMI files, expected names)
DMI_CASES = [
    ('deck_lcd',            _dmi(b'Valve\n', b'Jupiter\n'),                 DECK_NAMES),
    ('deck_oled',           _dmi(b'Valve\n', b'Galileo\n'),                 DECK_NAMES),
    ('deck_oled_padded',    _dmi(b'  Valve \t\n', b'Galileo  \n\n'),        DECK_NAMES),
    ('deck_at_limit',       _dmi(b'Valve' + b' ' * (READ_LIMIT - 5), b'Jupiter'), DECK_NAMES),
    ('laptop_lenovo',       _dmi(b'LENOVO\n', b'21CBCTO1WW\n'),            CONTROLLER_NAMES),
    ('laptop_apple',        _dmi(b'Apple Inc.\n', b'iMac12,2\n'),          CONTROLLER_NAMES),
    ('valve_other_product', _dmi(b'Valve\n', b'Neptune\n'),                CONTROLLER_NAMES),
    ('valve_lower_case',    _dmi(b'valve\n', b'jupiter\n'),                CONTROLLER_NAMES),
    ('product_swapped',     _dmi(b'Jupiter\n', b'Valve\n'),                CONTROLLER_NAMES),
    ('no_product_file',     _dmi(b'Valve\n', None),                        CONTROLLER_NAMES),
    ('no_files',            _dmi(None, None),                              CONTROLLER_NAMES),
    ('empty_vendor',        _dmi(b'', b'Jupiter\n'),                       CONTROLLER_NAMES),
    ('blank_product',       _dmi(b'Valve\n', b' \n'),                      CONTROLLER_NAMES),
    ('vendor_past_limit',   _dmi(b'Valve' + b' ' * (READ_LIMIT - 4), b'Jupiter\n'), CONTROLLER_NAMES),
    ('product_huge',        _dmi(b'Valve\n', b'Galileo' + b'\n' * 100000), CONTROLLER_NAMES),
    ('product_is_folder',   _dmi(b'Valve\n', 'folder'),                    CONTROLLER_NAMES),
    ('vendor_not_utf8',     _dmi(b'Valve\xff\n', b'Jupiter\n'),            CONTROLLER_NAMES),
    ('product_latin1',      _dmi(b'Valve\n', b'\xe9Galileo\n'),            CONTROLLER_NAMES),
    ('product_nul_byte',    _dmi(b'Valve\n', b'Jupiter\x00\n'),            CONTROLLER_NAMES),
    ('product_two_lines',   _dmi(b'Valve\n', b'Jupiter\nGalileo\n'),       CONTROLLER_NAMES),
]


def test_dmi_cases():
    """Each DMI stand-in gives the expected names; only a Steam Deck adds the AT keyboard."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        for folder_name, file_values, expected in DMI_CASES:
            dmi_dir = _make_dmi_folder(scratch_dir, folder_name, file_values)
            found = builtin_devices.builtin_devices_to_ignore(dmi_dir)
            assert found == expected, (folder_name, found)
        # No DMI folder at all.
        missing_dir = os.path.join(scratch_dir, 'no_such_folder')
        assert builtin_devices.builtin_devices_to_ignore(missing_dir) == CONTROLLER_NAMES
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_unreadable_file():
    """A product_name that cannot be opened (mode 000) is not a Steam Deck. As root the mode
    does not stop the read, so then only the readable case is checked."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        dmi_dir = _make_dmi_folder(scratch_dir, 'unreadable', _dmi(b'Valve\n', b'Galileo\n'))
        assert builtin_devices.builtin_devices_to_ignore(dmi_dir) == DECK_NAMES
        product_path = os.path.join(dmi_dir, 'product_name')
        os.chmod(product_path, 0)
        try:
            if os.geteuid() != 0:
                found = builtin_devices.builtin_devices_to_ignore(dmi_dir)
                assert found == CONTROLLER_NAMES, found
        finally:
            os.chmod(product_path, stat.S_IRUSR | stat.S_IWUSR)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_odd_dmi_roots_do_not_raise():
    """A root that is not a usable path still returns the controller names."""
    for odd_root in (None, 42, 'dmi\x00root', b'\xff/no/such/root', ''):
        found = builtin_devices.builtin_devices_to_ignore(odd_root)
        assert found == CONTROLLER_NAMES, (odd_root, found)
    return True


def test_table_shape():
    """Every entry has a non-empty name; the AT keyboard entry carries the Steam Deck
    condition and the controller entries none; the Deck pairs are the documented ones."""
    names_seen = []
    for entry in builtin_devices.BUILTIN_INPUT_DEVICES:
        assert isinstance(entry.device_name, str) and entry.device_name.strip(), entry
        assert entry.device_name == entry.device_name.strip(), entry.device_name
        names_seen.append(entry.device_name)
        if entry.machines is not None:
            assert isinstance(entry.machines, frozenset) and entry.machines, entry.machines
            for machine_pair in entry.machines:
                assert isinstance(machine_pair, tuple) and len(machine_pair) == 2, machine_pair
    assert names_seen == DECK_NAMES, names_seen
    by_name = {entry.device_name: entry for entry in builtin_devices.BUILTIN_INPUT_DEVICES}
    assert by_name[AT_KEYBOARD].machines == frozenset(
        [('Valve', 'Jupiter'), ('Valve', 'Galileo')]), by_name[AT_KEYBOARD].machines
    assert by_name[DECK_CONTROLLER].machines is None
    assert by_name[STEAM_CONTROLLER].machines is None
    return True


def test_merged_device_list():
    """The user's entries stay first and in order, a built-in name already there is not
    added again, and a user value that is not a list of strings gives None."""
    user_lst = ['Logitech USB Receiver', AT_KEYBOARD, '/dev/input/by-id/usb-Example-event-kbd',
                'b0003:v046d:pc52b:e0111:n1a2b3c4d']
    merged = builtin_devices.merged_device_list(user_lst, DECK_NAMES)
    assert merged == user_lst + CONTROLLER_NAMES, merged
    assert user_lst[-1] == 'b0003:v046d:pc52b:e0111:n1a2b3c4d'     # the user's list is not changed
    assert builtin_devices.merged_device_list([], CONTROLLER_NAMES) == CONTROLLER_NAMES
    assert builtin_devices.merged_device_list([STEAM_CONTROLLER], CONTROLLER_NAMES) == \
        [STEAM_CONTROLLER, DECK_CONTROLLER]
    assert builtin_devices.merged_device_list(['Keychron K2'], []) == ['Keychron K2']
    for odd_value in (None, 'Keychron K2', ('Keychron K2',), ['Keychron K2', 7], {'keyboard': 1}):
        assert builtin_devices.merged_device_list(odd_value, DECK_NAMES) is None, odd_value
        if odd_value is not None:
            assert builtin_devices.merged_device_list([], DECK_NAMES, odd_value) is None, odd_value
    # A built-in name in the user's only list is not added; one in their ignore list stays.
    assert builtin_devices.merged_device_list(
        [], DECK_NAMES, ['Keychron K2', AT_KEYBOARD]) == CONTROLLER_NAMES
    assert builtin_devices.merged_device_list(
        [AT_KEYBOARD], DECK_NAMES, [AT_KEYBOARD]) == [AT_KEYBOARD] + CONTROLLER_NAMES
    return True


# The config section.

def _config_text(config_name):
    with open(os.path.join(CONFIG_DIR, config_name), encoding='utf-8') as config_file:
        return config_file.read()


def _config_section(config_name):
    """The built-in device section of a config, blank-padded so line numbers stay true."""
    config_lines = _config_text(config_name).split('\n')
    starts = [line_index for line_index, config_line in enumerate(config_lines)
              if config_line.startswith(SECTION_START)]
    ends = [line_index for line_index, config_line in enumerate(config_lines)
            if config_line.startswith(SECTION_END)]
    assert len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0], (config_name, starts, ends)
    return '\n' * starts[0] + '\n'.join(config_lines[starts[0]:ends[0] + 1])


def _run_config_section(config_name, dmi_dir, keymapper_module, devices_api_fn=None):
    """Run a config's built-in device section with the real table function pointed at
    dmi_dir. Returns (the 'devices_api' calls, debug lines, error lines)."""
    devices_calls = []
    debug_lines = []
    error_lines = []

    def _record_devices_api(**kwargs):
        devices_calls.append(kwargs)
        if devices_api_fn is not None:
            devices_api_fn(**kwargs)

    namespace = {
        'builtin_devices_to_ignore':    functools.partial(
                                            builtin_devices.builtin_devices_to_ignore, dmi_dir),
        'merged_device_list':           builtin_devices.merged_device_list,
        'xwaykeyz_config_api':          keymapper_module,
        'devices_api':                  _record_devices_api,
        'debug':                        lambda *args, **kwargs: debug_lines.append(
                                            ' '.join(str(arg) for arg in args)),
        'error':                        lambda *args, **kwargs: error_lines.append(
                                            ' '.join(str(arg) for arg in args)),
    }
    config_path = os.path.join(CONFIG_DIR, config_name)
    exec(compile(_config_section(config_name), config_path, 'exec'), namespace)
    return devices_calls, debug_lines, error_lines


def _keymapper_standin(only_devices, ignore_devices):
    return types.SimpleNamespace(_DEVICE_ARGS={'only_devices': only_devices,
                                               'ignore_devices': ignore_devices})


def test_config_section_placement():
    """Both configs: the section comes after the 'keymapper_api' slice and is in no slice,
    the slice still has the user's devices_api() call, and the names it needs are imported."""
    for config_name in CONFIG_FILES:
        config_text = _config_text(config_name)
        section_at = config_text.index(SECTION_START)
        assert config_text.index(SLICE_END) < section_at, config_name
        before_text = config_text[:section_at]
        assert before_text.count('SLICE_MARK_START') == before_text.count('SLICE_MARK_END'), \
            config_name
        slice_text = config_text[:config_text.index(SLICE_END)]
        assert 'devices_api(' in slice_text[slice_text.index('SLICE_MARK_START: keymapper_api'):]
        assert 'from xwaykeyz import config_api as xwaykeyz_config_api\n' in config_text
        assert 'import builtin_devices_to_ignore, merged_device_list\n' in config_text
    return True


def test_config_section_keeps_user_entries():
    """Both configs, on a Steam Deck and on laptops: the user's 'only_devices' and
    'ignore_devices' entries reach devices_api() unchanged and first, the built-in names for
    the machine are added once, and one debug line names each in single quotes."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        deck_dir = _make_dmi_folder(scratch_dir, 'deck', _dmi(b'Valve\n', b'Galileo\n'))
        laptop_dir = _make_dmi_folder(scratch_dir, 'laptop', _dmi(b'Dell Inc.\n', b'XPS 13 9310\n'))
        cases = [
            # (DMI folder, user only list, user ignore list, expected ignore list)
            (deck_dir, [], [], DECK_NAMES),
            (deck_dir, ['Keychron K2', '/dev/input/by-id/usb-Example-event-kbd'],
                ['Logitech USB Receiver', AT_KEYBOARD],
                ['Logitech USB Receiver', AT_KEYBOARD] + CONTROLLER_NAMES),
            (laptop_dir, [], [], CONTROLLER_NAMES),
            (laptop_dir, ['b0003:v046d:pc52b:e0111:n1a2b3c4d'],
                [STEAM_CONTROLLER, 'Kensington Expert Mouse', 'Logitech USB Receiver'],
                [STEAM_CONTROLLER, 'Kensington Expert Mouse', 'Logitech USB Receiver',
                 DECK_CONTROLLER]),
        ]
        for config_name in CONFIG_FILES:
            for dmi_dir, only_lst, ignore_lst, expected_ignores in cases:
                label = (config_name, os.path.basename(dmi_dir), only_lst, ignore_lst)
                module = _keymapper_standin(list(only_lst), list(ignore_lst))
                calls, debug_lines, error_lines = _run_config_section(config_name, dmi_dir, module)
                assert calls == [{'only_devices': only_lst, 'ignore_devices': expected_ignores}], \
                    (label, calls)
                assert error_lines == [], (label, error_lines)
                expected_names = DECK_NAMES if dmi_dir == deck_dir else CONTROLLER_NAMES
                assert len(debug_lines) == len(expected_names), (label, debug_lines)
                for name, debug_line in zip(expected_names, debug_lines):
                    assert f"'{name}'" in debug_line, (label, debug_line)
                    assert 'not be grabbed' in debug_line, (label, debug_line)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_config_section_user_only_devices_wins():
    """Both configs, on a Steam Deck stand-in: a built-in name the user put in their own
    'only_devices' is not added to the ignore list and gets the "kept" debug line; the other
    built-in names are still ignored. An unrelated keyboard in 'only_devices' changes
    nothing. A name in both of the user's lists stays ignored (their own ignore entry)."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        deck_dir = _make_dmi_folder(scratch_dir, 'deck', _dmi(b'Valve\n', b'Galileo\n'))
        cases = [
            # (user only list, user ignore list, expected ignore list, names kept)
            (['Keychron K2', AT_KEYBOARD], [], CONTROLLER_NAMES, [AT_KEYBOARD]),
            ([STEAM_CONTROLLER], ['Logitech USB Receiver'],
                ['Logitech USB Receiver', DECK_CONTROLLER, AT_KEYBOARD], [STEAM_CONTROLLER]),
            (['Keychron K2', '/dev/input/by-id/usb-Example-event-kbd', 'Keychron K2'], [],
                DECK_NAMES, []),
            ([AT_KEYBOARD], [AT_KEYBOARD], [AT_KEYBOARD] + CONTROLLER_NAMES, []),
        ]
        for config_name in CONFIG_FILES:
            for only_lst, ignore_lst, expected_ignores, kept_names in cases:
                label = (config_name, only_lst, ignore_lst)
                module = _keymapper_standin(list(only_lst), list(ignore_lst))
                calls, debug_lines, error_lines = _run_config_section(config_name, deck_dir, module)
                assert calls == [{'only_devices': only_lst, 'ignore_devices': expected_ignores}], \
                    (label, calls)
                assert error_lines == [], (label, error_lines)
                assert len(debug_lines) == len(DECK_NAMES), (label, debug_lines)
                for name, debug_line in zip(DECK_NAMES, debug_lines):
                    assert f"'{name}'" in debug_line, (label, debug_line)
                    if name in kept_names:
                        assert debug_line == ("Built-in handheld device kept, because it is "
                                              f"listed in only_devices: '{name}'"), \
                            (label, debug_line)
                    else:
                        assert 'will not be grabbed' in debug_line, (label, debug_line)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_config_section_unreadable_settings():
    """Both configs: settings that cannot be read back leave devices_api() uncalled and log
    one error naming the devices; no built-in names means no call and no lines."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        deck_dir = _make_dmi_folder(scratch_dir, 'deck', _dmi(b'Valve\n', b'Jupiter\n'))
        odd_modules = [
            types.SimpleNamespace(),                                    # no _DEVICE_ARGS
            types.SimpleNamespace(_DEVICE_ARGS=None),
            _keymapper_standin([], ['Logitech USB Receiver', 3]),
            _keymapper_standin('Keychron K2', []),
            _keymapper_standin(['Keychron K2', None], []),
            _keymapper_standin([], ('Logitech USB Receiver',)),
        ]
        for config_name in CONFIG_FILES:
            for module in odd_modules:
                label = (config_name, vars(module))
                calls, debug_lines, error_lines = _run_config_section(config_name, deck_dir, module)
                assert calls == [], (label, calls)
                assert debug_lines == [], (label, debug_lines)
                assert len(error_lines) == 1, (label, error_lines)
                assert f"'{AT_KEYBOARD}'" in error_lines[0], (label, error_lines)

        # A table that gives nothing on this machine: nothing is called or logged.
        for config_name in CONFIG_FILES:
            module = _keymapper_standin(['Keychron K2'], [])
            saved_table = builtin_devices.BUILTIN_INPUT_DEVICES
            builtin_devices.BUILTIN_INPUT_DEVICES = []
            try:
                calls, debug_lines, error_lines = _run_config_section(
                    config_name, deck_dir, module)
            finally:
                builtin_devices.BUILTIN_INPUT_DEVICES = saved_table
            assert (calls, debug_lines, error_lines) == ([], [], []), config_name
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def test_config_section_with_real_keymapper_module():
    """Both configs, with the real 'xwaykeyz.config_api': a devices_api() call as the user's
    slice makes it, then the section; the module's '_DEVICE_ARGS', read the way 'cli.py'
    reads it after the config loads, holds the user's lists plus the built-in names."""
    from xwaykeyz import config_api as real_config_api
    saved_args = real_config_api._DEVICE_ARGS
    scratch_dir = tempfile.mkdtemp(prefix='toshy-builtin-devices-')
    try:
        deck_dir = _make_dmi_folder(scratch_dir, 'deck', _dmi(b'Valve\n', b'Jupiter\n'))
        for config_name in CONFIG_FILES:
            real_config_api.devices_api(only_devices=['Keychron K2'],
                                        ignore_devices=['Logitech USB Receiver'])
            calls, _debug_lines, error_lines = _run_config_section(
                config_name, deck_dir, real_config_api, real_config_api.devices_api)
            assert error_lines == [] and len(calls) == 1, (config_name, calls, error_lines)
            from xwaykeyz.config_api import _DEVICE_ARGS as loaded_args
            assert loaded_args['only_devices'] == ['Keychron K2'], loaded_args
            assert loaded_args['ignore_devices'] == ['Logitech USB Receiver'] + DECK_NAMES, \
                loaded_args
    finally:
        real_config_api._DEVICE_ARGS = saved_args
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


def main() -> int:
    test_fns = [
        test_dmi_cases,
        test_unreadable_file,
        test_odd_dmi_roots_do_not_raise,
        test_table_shape,
        test_merged_device_list,
        test_config_section_placement,
        test_config_section_keeps_user_entries,
        test_config_section_user_only_devices_wins,
        test_config_section_unreadable_settings,
        test_config_section_with_real_keymapper_module,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
        except KeyboardInterrupt:
            raise
        except BaseException as test_exc:
            print(f'FAIL {test_fn.__name__}: raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
