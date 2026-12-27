#!/usr/bin/env python3
"""
tests/test_gui_tk_fallback.py

'toshy_gui/__main__.py': without GTK 4 or libadwaita the preferences app opens its tkinter version.
The real entry point runs in a child process, with stand-ins for 'gi' and for both versions.
"""
__version__ = '20261226'

import os
import sys
import pytest
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

if SHIPPED_DIR not in sys.path:
    sys.path.insert(0, SHIPPED_DIR)
from tests.test_process_manager import process_manager  # noqa: E402 (with its stand-in 'psutil')

GI_STAND_IN = '''
import os
def require_version(name, version):
    if name in os.environ['MISSING_TYPELIBS'].split():
        raise ValueError(f'Namespace {name} not available for version {version}')
'''
VERSION_STAND_IN = '''
def main():
    with open('/proc/self/cmdline', 'rb') as cmdline_file:
        args = cmdline_file.read().decode().split('\\0')[1:-1]
    print('SHOWN', %r, *args)
'''


def _run(tmp_path, missing, *options, gi_code=GI_STAND_IN):
    """(shown version, its command line without the interpreter, the finished process)"""
    package_dir = tmp_path / 'toshy_gui'
    package_dir.mkdir()
    with open(os.path.join(SHIPPED_DIR, 'toshy_gui', '__main__.py'), encoding='utf-8') as entry_file:
        (package_dir / '__main__.py').write_text(entry_file.read(), encoding='utf-8')
    (package_dir / '__init__.py').write_text('')
    (package_dir / 'main_gtk4.py').write_text(VERSION_STAND_IN % 'gtk4')
    (package_dir / 'main_tkinter.py').write_text(VERSION_STAND_IN % 'tk')
    (tmp_path / 'gi.py').write_text(gi_code)
    child_env = dict(os.environ, MISSING_TYPELIBS=missing, PYTHONDONTWRITEBYTECODE='1',
                        PYTHONPATH=os.pathsep.join([str(tmp_path), SHIPPED_DIR]))
    result = subprocess.run([sys.executable, '-m', 'toshy_gui', *options], env=child_env,
                            cwd=str(tmp_path), capture_output=True, text=True, timeout=30)
    shown = [line.split()[1:] for line in result.stdout.splitlines() if line.startswith('SHOWN ')]
    assert len(shown) <= 1, result.stdout
    return (shown[0][0], shown[0][1:], result) if shown else (None, None, result)


@pytest.mark.parametrize('missing', ['Gtk', 'Adw', 'Gtk Adw'])
@pytest.mark.parametrize('options', [(), ('--verbose',)])
def test_tkinter_version_opens_when_a_part_is_missing(tmp_path, missing, options):
    version, args, result = _run(tmp_path, missing, *options)
    assert version == 'tk' and result.returncode == 0, result.stderr
    assert f"Namespace {missing.split()[0]} not available" in result.stderr
    assert 'tkinter version instead' in result.stderr
    assert ('--verbose' in args) == ('--verbose' in options), args
    # The next instance must recognize this one as the tkinter version
    assert process_manager.cmdline_names_component(['python3'] + args, 'gui'), args
    assert not process_manager.cmdline_names_component(['python3'] + args, 'gui-gtk4'), args


def test_tkinter_version_opens_without_pygobject(tmp_path):
    version, _args, result = _run(tmp_path, '', gi_code="raise ImportError('No gi here')")
    assert version == 'tk' and 'No gi here' in result.stderr, result.stderr


def test_gtk4_version_opens_when_nothing_is_missing(tmp_path):
    version, _args, result = _run(tmp_path, 'Gst')
    assert version == 'gtk4' and 'instead' not in result.stderr, result.stderr


@pytest.mark.parametrize('option, expected', [('--gtk4', 'gtk4'), ('--tk', 'tk')])
def test_a_version_asked_for_is_the_one_that_opens(tmp_path, option, expected):
    version, _args, result = _run(tmp_path, 'Gtk Adw', option)
    assert version == expected and 'instead' not in result.stderr, result.stderr


# End of file #
