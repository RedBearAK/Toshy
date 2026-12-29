"""
Starting the keyboard layout correction never stops the config from loading: when the layout
modules can't be imported or the layout can't be read, only the correction stays off.
"""
__version__ = '20261228'

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import kblayout_setup     # noqa: E402

CONTEXT_MODULE = 'toshy_common.kblayout_context'


class UnloadableLibrary(types.ModuleType):
    """Fails the way a binding does whose symbols the system's library doesn't have."""

    def __getattr__(self, name):
        if name == 'KeyboardLayoutContext':
            raise ImportError('undefined symbol: xkb_keymap_key_get_mods_for_level')
        raise AttributeError(name)


class LayoutContext:
    """Stands in for the coordinator."""

    def __init__(self, apply_correction_map, number_row):
        self.number_row = number_row

    def start(self):
        return True

    def stop(self):
        pass


class UnreadableLayout(LayoutContext):
    def start(self):
        raise ValueError('the layout file is broken')


def module_with(context_class):
    module = types.ModuleType(CONTEXT_MODULE)
    module.KeyboardLayoutContext = context_class
    return module


@pytest.fixture(autouse=True)
def correction_switched_on(monkeypatch):
    monkeypatch.setattr(kblayout_setup, '_CORRECTION_API_AVAILABLE', True)
    monkeypatch.setattr(kblayout_setup, '_layout_context', None)
    monkeypatch.setattr(kblayout_setup, 'layout_correction_options',
                        lambda: {'correction_enabled': True, 'correct_number_row': False}, raising=False)


@pytest.mark.parametrize('module, reason', [
    (UnloadableLibrary(CONTEXT_MODULE), 'undefined symbol'),
    (None, CONTEXT_MODULE),
    (module_with(UnreadableLayout), 'layout file is broken'),
], ids=['library without the symbol', 'missing module', 'unreadable layout'])
def test_a_failure_costs_only_the_correction(monkeypatch, module, reason):
    messages = []
    monkeypatch.setitem(sys.modules, CONTEXT_MODULE, module)
    monkeypatch.setattr(kblayout_setup, 'error', lambda text, **_options: messages.append(text))

    assert kblayout_setup.start_kblayout_correction() is False
    assert kblayout_setup._layout_context is None
    assert len(messages) == 1 and reason in messages[0], messages


def test_correction_starts_when_all_is_well(monkeypatch):
    monkeypatch.setitem(sys.modules, CONTEXT_MODULE, module_with(LayoutContext))

    assert kblayout_setup.start_kblayout_correction() is True
    assert kblayout_setup._layout_context.number_row == 'positional'
