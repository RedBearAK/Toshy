"""
On KDE with no layouts in kxkbrc, the layout variant comes from the system keyboard
configuration, so layout correction builds the real layout (us/dvorak) instead of plain us.
"""
__version__ = '20261231'

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common.kblayout_detect import kbld_backend_kde as kde    # noqa: E402

DVORAK_LIST = [('us', '', 'English (Dvorak)')]


def backend_with(monkeypatch, dbus_list, kxkbrc, locale1, etc_keyboard=([], [])):
    backend = kde.KdeBackend()
    monkeypatch.setattr(backend, '_call_get_layouts_list', lambda: dbus_list)
    monkeypatch.setattr(backend, '_read_kxkbrc', lambda: kxkbrc)
    monkeypatch.setattr(backend, '_read_locale1_xkb', lambda: locale1)
    monkeypatch.setattr(backend, '_read_etc_default_keyboard', lambda: etc_keyboard)
    backend._build_table()
    return backend


def test_empty_kxkbrc_takes_variant_from_localed(monkeypatch):
    backend = backend_with(monkeypatch, DVORAK_LIST, ([], []), (['us'], ['dvorak']))
    spec = backend._table[0]
    assert (spec.layout, spec.variant) == ('us', 'dvorak')


def test_empty_kxkbrc_falls_back_to_etc_default_keyboard(monkeypatch):
    backend = backend_with(monkeypatch, DVORAK_LIST, ([], []), ([], []), (['us'], ['dvorak']))
    assert backend._table[0].variant == 'dvorak'


def test_kxkbrc_layouts_win_over_system_configuration(monkeypatch):
    backend = backend_with(monkeypatch, [('fr', '', 'French')], (['fr'], ['azerty']),
                            (['us'], ['dvorak']))
    spec = backend._table[0]
    assert (spec.layout, spec.variant) == ('fr', 'azerty')


def test_system_layouts_that_do_not_match_dbus_are_not_used(monkeypatch):
    backend = backend_with(monkeypatch, [('de', '', 'German')], ([], []), (['us'], ['dvorak']))
    spec = backend._table[0]
    assert spec.layout == 'de'
    assert spec.variant != 'dvorak'


def test_parse_etc_default_keyboard():
    text = '# comment\nXKBMODEL="pc105"\nXKBLAYOUT="us,de"\nXKBVARIANT="dvorak,"\nXKBOPTIONS=""\n'
    assert kde.parse_etc_default_keyboard(text) == (['us', 'de'], ['dvorak', ''])


def test_parse_etc_default_keyboard_without_layout():
    assert kde.parse_etc_default_keyboard('XKBMODEL="pc105"\n') == ([], [])


def test_split_xkb_layouts_pads_variants():
    assert kde.split_xkb_layouts('us,fr', '') == (['us', 'fr'], ['', ''])
