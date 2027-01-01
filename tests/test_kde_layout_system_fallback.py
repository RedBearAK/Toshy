"""
tests/test_kde_layout_system_fallback.py

On KDE Plasma, layout correction needs the variant of the active layout (Dvorak is the
variant 'dvorak' of 'us'), which Plasma's D-Bus interface leaves out. It comes from kxkbrc,
or from the system keyboard settings when kxkbrc lists no layouts: on Wayland as Plasma
passed them on at login, then from systemd-localed, or from /etc/default/keyboard where
localed can't tell. Settings whose layouts differ from the ones Plasma reports are not used.
"""
__version__ = '20261231'

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common.kblayout_detect import kbld_backend_kde as kde    # noqa: E402
from toshy_common.kblayout_detect import kbld_registry             # noqa: E402

NOTHING     = ([], [])
US          = ('us', '', 'English (US)')
DVORAK      = ('us', '', 'English (Dvorak)')
GERMAN_NEO  = ('de', '', 'German (Neo 2)')


@pytest.fixture
def resolve(monkeypatch, tmp_path):
    """Returns a function that gives the (layout, variant) pairs for the given settings."""

    def resolve_layouts(dbus_list, kxkbrc='', login_env=None, localed=NOTHING, etc_text=None,
                        session_type='wayland'):
        kxkbrc_path, etc_path = tmp_path / 'kxkbrc', tmp_path / 'keyboard'
        kxkbrc_path.write_text(kxkbrc)
        if etc_text is not None:
            etc_path.write_bytes(etc_text.encode('latin-1'))
        monkeypatch.setattr(kde, 'KDE_KXKBRC_PATH', str(kxkbrc_path))
        monkeypatch.setattr(kde, 'SYSTEM_KEYBOARD_PATH', str(etc_path))
        for name in ('LAYOUT', 'VARIANT'):
            monkeypatch.delenv(f'XKB_DEFAULT_{name}', raising=False)
        for name, value in (login_env or {}).items():
            monkeypatch.setenv(f'XKB_DEFAULT_{name}', value)
        backend = kde.KdeBackend()
        backend.session_type = session_type
        monkeypatch.setattr(backend, '_call_get_layouts_list', lambda: dbus_list)
        monkeypatch.setattr(backend, '_read_localed', lambda: localed)
        backend._build_table()
        return [(spec.layout, spec.variant) for spec in backend._table]

    return resolve_layouts


def test_variant_from_what_plasma_passed_on_at_login(resolve):
    assert resolve([DVORAK], login_env={'LAYOUT': 'us', 'VARIANT': 'dvorak'}) == [('us', 'dvorak')]


def test_variant_from_localed(resolve):
    assert resolve([DVORAK], localed=(['us'], ['dvorak'])) == [('us', 'dvorak')]


def test_variant_from_etc_default_keyboard(resolve):
    etc_text = 'XKBLAYOUT="us"\nXKBVARIANT="dvorak"\n'
    assert resolve([DVORAK], etc_text=etc_text) == [('us', 'dvorak')]


def test_a_system_variant_changed_after_the_login_is_not_used(resolve):
    """KWin keeps the layout it started with, here plain US, until the next login."""
    layouts = resolve([US], login_env={'LAYOUT': 'us'}, localed=(['us'], ['dvorak']))
    assert layouts == [('us', 'default')]


@pytest.mark.parametrize('session_type', ['x11', None])
def test_the_login_settings_count_only_on_wayland(resolve, session_type):
    """Plasma on X11 doesn't use these variables, so they can be there for another desktop."""
    layouts = resolve([US], login_env={'LAYOUT': 'us', 'VARIANT': 'dvorak'},
                      localed=(['us'], ['']), session_type=session_type)
    assert layouts == [('us', 'default')]


def test_the_backend_is_told_the_session_type(monkeypatch):
    monkeypatch.setattr(kde.KdeBackend, 'available', lambda self: True)
    for session_type in ('wayland', 'x11'):
        backend = kbld_registry.select_backend('kde', session_type)
        assert (type(backend), backend.session_type) == (kde.KdeBackend, session_type)


def test_localed_is_asked_when_the_login_settings_do_not_match(resolve):
    layouts = resolve([DVORAK], login_env={'LAYOUT': 'fr', 'VARIANT': 'bepo'},
                      localed=(['us'], ['dvorak']))
    assert layouts == [('us', 'dvorak')]


def test_etc_default_keyboard_does_not_overrule_localed(resolve):
    layouts = resolve([DVORAK], localed=(['fr'], ['bepo']),
                      etc_text='XKBLAYOUT=us\nXKBVARIANT=intl\n')
    assert layouts == [('us', 'default')]


def test_an_unreadable_etc_default_keyboard_is_skipped(resolve):
    assert resolve([US], etc_text='XKBLAYOUT=us\nXKBVARIANT=\xe9\n') == [('us', 'default')]


def _localed_bus(monkeypatch, answer):
    """Puts a stand-in for the system bus in place. Returns the list of calls it gets."""
    calls = []

    def call_sync(service, path, interface, method, params, *_args):
        calls.append((service, path, interface, method, params))
        if isinstance(answer, Exception):
            raise answer
        return types.SimpleNamespace(unpack=lambda: (answer,))

    monkeypatch.setattr(kde, 'Gio', types.SimpleNamespace(
        BusType=types.SimpleNamespace(SYSTEM='system'),
        DBusCallFlags=types.SimpleNamespace(NONE=0),
        bus_get_sync=lambda bus, _cancel: types.SimpleNamespace(call_sync=call_sync),
    ), raising=False)
    monkeypatch.setattr(kde, 'GLib', types.SimpleNamespace(
        Variant=lambda signature, value: (signature, value),
        VariantType=types.SimpleNamespace(new=lambda signature: signature),
    ), raising=False)
    return calls


def test_read_localed(monkeypatch):
    calls = _localed_bus(monkeypatch, {'X11Layout': 'us,de', 'X11Variant': 'dvorak'})
    assert kde.KdeBackend()._read_localed() == (['us', 'de'], ['dvorak', ''])
    assert calls == [('org.freedesktop.locale1', '/org/freedesktop/locale1',
                      'org.freedesktop.DBus.Properties', 'GetAll',
                      ('(s)', ('org.freedesktop.locale1',)))]


@pytest.mark.parametrize('answer', [{}, {'X11Layout': ''}, RuntimeError('no such service')])
def test_read_localed_without_layouts(monkeypatch, answer):
    _localed_bus(monkeypatch, answer)
    assert kde.KdeBackend()._read_localed() == NOTHING


def test_kxkbrc_wins_over_the_system_settings(resolve):
    layouts = resolve([('fr', '', 'French')],
                      kxkbrc='[Layout]\nLayoutList=fr,us,de\nVariantList=azerty,,neo\n',
                      login_env={'LAYOUT': 'fr', 'VARIANT': 'bepo'}, localed=(['fr'], ['oss']))
    assert layouts == [('fr', 'azerty')]


def test_a_kxkbrc_that_does_not_match_is_not_replaced_by_the_system_settings(resolve, capsys):
    layouts = resolve([DVORAK], kxkbrc='[Layout]\nLayoutList=de\nVariantList=neo\n',
                      localed=(['us'], ['dvorak']))
    assert layouts == [('us', 'default')]
    assert "kxkbrc has 'de'" in capsys.readouterr().err


def test_several_layouts_each_get_their_own_variant(resolve):
    layouts = resolve([US, GERMAN_NEO, DVORAK],
                      login_env={'LAYOUT': 'us,de,us', 'VARIANT': ',neo,dvorak'})
    assert layouts == [('us', 'default'), ('de', 'neo'), ('us', 'dvorak')]


def test_fewer_system_layouts_than_plasma_reports_are_not_used(resolve, capsys):
    layouts = resolve([DVORAK, GERMAN_NEO], localed=(['us'], ['dvorak']))
    assert layouts == [('us', 'default'), ('de', 'default')]
    warning = capsys.readouterr().err
    assert "Plasma reports the layouts 'us,de'" in warning
    assert "systemd-localed has 'us'" in warning
    assert 'kxkbrc' not in warning


@pytest.mark.parametrize('text, expected', [
    ('# comment\nXKBMODEL="pc105"\nXKBLAYOUT="us,de"\nXKBVARIANT="dvorak,"\n',
        (['us', 'de'], ['dvorak', ''])),
    ("XKBLAYOUT=us    # the first one\nXKBVARIANT='dvorak'\n", (['us'], ['dvorak'])),
    ('XKBLAYOUT=us\n# XKBLAYOUT=de\n', (['us'], [''])),
    ('XKBLAYOUT=us\nXKBOPTIONS="not closed\n', (['us'], [''])),
    ('XKBMODEL="pc105"\nXKBVARIANT="dvorak"\n', NOTHING),
    ('', NOTHING),
])
def test_parse_etc_default_keyboard(text, expected):
    assert kde.parse_etc_default_keyboard(text) == expected


@pytest.mark.parametrize('layouts, variants, expected', [
    ('us,fr,de', '', (['us', 'fr', 'de'], ['', '', ''])),
    (' us , de', 'dvorak', (['us', 'de'], ['dvorak', ''])),
    ('us', 'dvorak,neo,oss', (['us'], ['dvorak'])),
    ('', 'dvorak', NOTHING),
])
def test_split_xkb_layouts(layouts, variants, expected):
    assert kde.split_xkb_layouts(layouts, variants) == expected


# End of file #
