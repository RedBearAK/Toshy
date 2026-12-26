#!/usr/bin/env python3
"""
tests/test_start_notice_wording.py

The wording of the start notice's 'starting' and 'ready' texts by machine
(choose_texts() in 'scripts/toshy-start-notice.py', is_listed_handheld() in
'toshy_common/builtin_input_devices.py'), with DMI folder stand-ins: each test makes its own
folder with tempfile.mkdtemp() and removes it by that exact path; nothing reads the real
'/sys'.

  - Laptops and desktops of several vendors, Valve with another product, and a machine whose
    DMI files are missing, empty or unreadable get the ordinary wording, which does not say
    "external".
  - A Steam Deck (Valve 'Jupiter' or 'Galileo', a trailing newline as the kernel writes it)
    gets the handheld wording: "Any external keyboards ...".
  - The ordinary wording also when the module cannot be imported, when is_listed_handheld()
    raises, and when it answers anything but True.
  - The Service takes its texts from choose_texts() once, and the 'failed' and 'stopped'
    texts are the same in both wordings.
"""
__version__ = '20261222'

import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import start_notice_scenes as scenes     # noqa: E402

notice = scenes.notice

from toshy_common import builtin_input_devices as builtin_devices     # noqa: E402

ORDINARY_MACHINES = [
    ('LENOVO', '21AH00BXUS'),
    ('Dell Inc.', 'XPS 13 9310'),
    ('Valve', 'Jupiter2'),          # Valve, another product
    ('ASUSTeK COMPUTER INC.', 'ROG Ally RC71L_RC71L'),
    ('Apple Inc.', 'iMac12,2'),
    ('valve', 'galileo'),           # other capitals
]
DECK_MACHINES = [('Valve', 'Jupiter'), ('Valve', 'Galileo')]


def _dmi_folder(sys_vendor, product_name):
    """A DMI stand-in with the two files the table reads, each ending in a newline as the
    kernel writes them. None for a value leaves that file out."""
    folder = tempfile.mkdtemp(prefix='toshy-wording-dmi-')
    for file_name, value in (('sys_vendor', sys_vendor), ('product_name', product_name)):
        if value is not None:
            with open(os.path.join(folder, file_name), 'w', encoding='utf-8') as dmi_file:
                dmi_file.write(value + '\n')
    return folder


def _assert_ordinary(texts):
    assert texts['starting'] == notice.TEXT_STARTING, texts
    assert texts['ready'] == notice.TEXT_READY, texts
    assert 'external' not in texts['starting'].lower()
    assert 'external' not in texts['ready'].lower()


def _assert_handheld(texts):
    assert texts['starting'] == notice.TEXT_STARTING_HANDHELD, texts
    assert texts['ready'] == notice.TEXT_READY_HANDHELD, texts
    assert 'Any external keyboards' in texts['starting']
    assert 'external keyboards' in texts['ready']


def test_ordinary_machines_get_the_ordinary_wording():
    for sys_vendor, product_name in ORDINARY_MACHINES:
        folder = _dmi_folder(sys_vendor, product_name)
        try:
            assert builtin_devices.is_listed_handheld(folder) is False, (sys_vendor,
                                                                         product_name)
            _assert_ordinary(notice.choose_texts(folder))
        finally:
            shutil.rmtree(folder)


def test_steam_deck_gets_the_handheld_wording():
    for sys_vendor, product_name in DECK_MACHINES:
        folder = _dmi_folder(sys_vendor, product_name)
        try:
            assert builtin_devices.is_listed_handheld(folder) is True, product_name
            _assert_handheld(notice.choose_texts(folder))
        finally:
            shutil.rmtree(folder)


def test_unreadable_dmi_gets_the_ordinary_wording():
    folder = _dmi_folder('Valve', None)         # product_name missing
    try:
        _assert_ordinary(notice.choose_texts(folder))
        with open(os.path.join(folder, 'product_name'), 'w', encoding='utf-8'):
            pass                                # empty
        _assert_ordinary(notice.choose_texts(folder))
        os.remove(os.path.join(folder, 'product_name'))
        os.mkdir(os.path.join(folder, 'product_name'))      # a folder, not a file
        _assert_ordinary(notice.choose_texts(folder))
        _assert_ordinary(notice.choose_texts(os.path.join(folder, 'no-such-folder')))
        _assert_ordinary(notice.choose_texts('relative/dmi'))
    finally:
        shutil.rmtree(folder)


def test_failures_get_the_ordinary_wording(monkeypatch):
    folder = _dmi_folder('Valve', 'Galileo')
    try:
        _assert_handheld(notice.choose_texts(folder))

        def raises(*args, **kwargs):
            raise RuntimeError('broken table')
        monkeypatch.setattr(builtin_devices, 'is_listed_handheld', raises)
        _assert_ordinary(notice.choose_texts(folder))
        for answer in ('yes', 1, None, [True]):
            monkeypatch.setattr(builtin_devices, 'is_listed_handheld',
                                lambda *args, answer=answer: answer)
            _assert_ordinary(notice.choose_texts(folder))
        monkeypatch.undo()
        # The module cannot be imported (the package attribute goes too: 'from package
        # import name' finds it there first).
        import toshy_common
        monkeypatch.setitem(sys.modules, 'toshy_common.builtin_input_devices', None)
        monkeypatch.delattr(toshy_common, 'builtin_input_devices')
        _assert_ordinary(notice.choose_texts(folder))
    finally:
        shutil.rmtree(folder)


def test_service_takes_its_texts_once():
    deck_folder = _dmi_folder('Valve', 'Jupiter')
    laptop_folder = _dmi_folder('LENOVO', '20XW0026US')
    try:
        service = notice.Service(environ={}, scripts_dir=deck_folder, dmi_root=deck_folder)
        _assert_handheld(service.texts)
        service = notice.Service(environ={}, scripts_dir=laptop_folder,
                                 dmi_root=laptop_folder)
        _assert_ordinary(service.texts)
        for texts in (notice.choose_texts(deck_folder), notice.choose_texts(laptop_folder)):
            assert texts['failed'] == notice.TEXT_FAILED
            assert texts['stopped'] == notice.TEXT_STOPPED
            assert sorted(texts) == sorted(notice.TEXTS)
        # The module's own table is left as it was.
        assert notice.TEXTS['starting'] == notice.TEXT_STARTING
    finally:
        shutil.rmtree(deck_folder)
        shutil.rmtree(laptop_folder)

# End of File #
