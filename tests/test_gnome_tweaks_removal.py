#!/usr/bin/env python3
"""
tests/test_gnome_tweaks_removal.py

The uninstall and 'remove-tweaks' reset only GNOME settings that the install sets: a shortcut
the user chose, such as Alt+Tab or Alt+Grave, is not Toshy's to reset.

apply_tweaks_GNOME() and remove_tweaks_GNOME() in 'setup_toshy.py' run with recording
'gsettings' and 'dconf' stand-ins first on PATH, from the test's own folder.
"""
__version__ = '20261228'

import os
import sys
import shutil
import builtins
import tempfile
import types

import pytest

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-gnome-removal-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

RECORDER = '#!/bin/sh\nprintf "%s\\n" "$(basename "$0") $*" >> "$RECORDED_CALLS"\nexit 0\n'


@pytest.fixture
def recorded_calls(tmp_path, monkeypatch):
    """A function that returns the stand-ins' calls since it was last called, as word lists."""
    own_bin = tmp_path / 'own-bin'
    own_bin.mkdir()
    for name in ('gsettings', 'dconf'):
        (own_bin / name).write_text(RECORDER)
        (own_bin / name).chmod(0o755)
    log_path = tmp_path / 'calls.log'
    log_path.write_text('')
    monkeypatch.setenv('PATH', f'{own_bin}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('RECORDED_CALLS', str(log_path))

    def take_calls():
        calls = [line.split() for line in log_path.read_text().splitlines()]
        log_path.write_text('')
        return calls
    return take_calls


@pytest.mark.parametrize('gnome_version', ['3', '44', '49'])
def test_removal_resets_only_what_the_install_sets(recorded_calls, monkeypatch, capsys,
                                                   gnome_version):
    monkeypatch.setattr(installer, 'env_ctx', types.SimpleNamespace(DE_MAJ_VER=gnome_version))
    installer.apply_tweaks_GNOME()
    set_keys = [call[2:4] for call in recorded_calls() if call[:2] == ['gsettings', 'set']]
    installer.remove_tweaks_GNOME()
    removal_calls = recorded_calls()
    assert ['org.gnome.mutter', 'overlay-key'] in set_keys, set_keys
    assert ['gsettings', 'reset', 'org.gnome.mutter', 'overlay-key'] in removal_calls
    for call in removal_calls:
        assert call[:2] == ['gsettings', 'reset'] and call[2:4] in set_keys, (call, set_keys)
    assert 'Mac-like task switching' not in capsys.readouterr().out


# End of file #
