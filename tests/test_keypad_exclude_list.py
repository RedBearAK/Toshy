"""The user's list of devices that are not number pads reaches the pattern, in its new and its old form."""

from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / 'app' / 'default-toshy-config' / 'toshy_config.py'
SLICE_END = '###  SLICE_MARK_END: exclude_kpad_devs  ###'


def excluded_devices(user_slice):
    """Run the config's own lines after the slice, with the given text as the user's slice."""
    source = CONFIG.read_text(encoding='utf-8')
    after_slice = source.split(SLICE_END, 1)[1].split('\n', 1)[1]
    lines = after_slice.split('exclude_kpad_devs_Str = ', 1)[0]
    namespace = {}
    exec(user_slice + '\n' + lines, namespace)
    return namespace['exclude_kpad_devs_lst']


def test_new_list_is_used():
    devices = excluded_devices("exclude_kpad_devs_UserCustom_lst = ['My Odd Keypad', 'Other Device']")
    assert 'My Odd Keypad' in devices and 'Other Device' in devices


def test_old_list_of_dicts_gives_plain_names():
    devices = excluded_devices("exclude_kpad_devs_UserCustom_lod = [{'devn': 'My Odd Keypad'}]")
    assert 'My Odd Keypad' in devices
    assert all(isinstance(device, str) for device in devices)


def test_no_user_list_keeps_the_shipped_entries_only():
    devices = excluded_devices('')
    assert devices == excluded_devices('exclude_kpad_devs_UserCustom_lst = []')
    assert all(isinstance(device, str) for device in devices)

# End of file #
