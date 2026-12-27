#!/usr/bin/env python3
"""
tests/test_gui_tk_fallback.py

'toshy_gui/__main__.py': without GTK 4 or libadwaita the preferences app opens its tkinter version,
and without tkinter too it says what is missing, also as a notification, and ends with status 1.
The real entry point runs in a child process, with stand-ins for 'gi', 'tkinter', 'notify-send' and for both versions.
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


# Writes each argument on a line of its own
NOTIFY_STAND_IN = '''#!/bin/sh
if [ "$1" = --help ]; then echo '  -p, --print-id'; exit 0; fi
printf '%s\\n' "$@" >> "$NOTIFIED_FILE"
echo 17
'''


def _run(tmp_path, missing, *options, gi_code=GI_STAND_IN, tkinter_code='', tk_version_code=None,
            notify_code=NOTIFY_STAND_IN):
    """(shown version, its command line without the interpreter, the finished process)"""
    package_dir = tmp_path / 'toshy_gui'
    package_dir.mkdir()
    with open(os.path.join(SHIPPED_DIR, 'toshy_gui', '__main__.py'), encoding='utf-8') as entry_file:
        (package_dir / '__main__.py').write_text(entry_file.read(), encoding='utf-8')
    (package_dir / '__init__.py').write_text('')
    (package_dir / 'main_gtk4.py').write_text(VERSION_STAND_IN % 'gtk4')
    (package_dir / 'main_tkinter.py').write_text(tk_version_code or VERSION_STAND_IN % 'tk')
    (tmp_path / 'gi.py').write_text(gi_code)
    (tmp_path / 'tkinter.py').write_text(tkinter_code)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    if notify_code is not None:
        (bin_dir / 'notify-send').write_text(notify_code)
        (bin_dir / 'notify-send').chmod(0o755)
    child_env = dict(os.environ, MISSING_TYPELIBS=missing, PYTHONDONTWRITEBYTECODE='1',
                        PYTHONPATH=os.pathsep.join([str(tmp_path), SHIPPED_DIR]),
                        PATH=str(bin_dir), NOTIFIED_FILE=str(tmp_path / 'notified'))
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


def _notified(tmp_path):
    notified_path = tmp_path / 'notified'
    return notified_path.read_text() if notified_path.exists() else ''


NO_TKINTER = [
    pytest.param("raise ModuleNotFoundError(\"No module named 'tkinter'\", name='tkinter')",
                    "No module named 'tkinter'", id='no tkinter'),
    pytest.param('import _tkinter_not_built_here', "No module named '_tkinter_not_built_here'",
                    id='no compiled part'),
    pytest.param("raise ImportError('libtk8.6.so: cannot open shared object file', name='_tkinter')",
                    'libtk8.6.so: cannot open', id='no Tk library')]


@pytest.mark.parametrize('tkinter_code, tk_reason', NO_TKINTER)
@pytest.mark.parametrize('missing, options', [('Gtk', ()), ('Adw', ('--verbose',)), ('Gtk Adw', ('--tk',)),
                                                ('', ('--tk', '--verbose'))])
def test_missing_toolkits_are_named(tmp_path, tkinter_code, tk_reason, missing, options):
    version, _args, result = _run(tmp_path, missing, *options, tkinter_code=tkinter_code)
    assert version is None and result.returncode == 1, result.stdout
    assert 'Traceback' not in result.stderr and 'instead' not in result.stderr, result.stderr
    for output in (result.stderr, _notified(tmp_path)):
        assert output.count('cannot open') == 1 + tk_reason.count('cannot open'), output
        assert output.count(tk_reason) == 1, output
        # What GTK 4 lacks matters only where that version was tried
        assert ('Namespace' in output) == ('--tk' not in options), output
    assert '--urgency=critical' in _notified(tmp_path).splitlines()


@pytest.mark.parametrize('notify_code', [None, '#!/nonexistent/interpreter\n', '#!/bin/sh\nexit 1\n'])
def test_message_without_a_working_notify_send(tmp_path, notify_code):
    version, _args, result = _run(tmp_path, 'Gtk', tkinter_code='raise ImportError("No Tk here")',
                                    notify_code=notify_code)
    assert version is None and result.returncode == 1
    assert 'No Tk here' in result.stderr and 'Traceback' not in result.stderr, result.stderr


@pytest.mark.parametrize('failing', ['tkinter_code', 'tk_version_code'])
def test_other_errors_are_not_hidden(tmp_path, failing):
    code = {'tkinter_code': 'raise RuntimeError("something else")',
            'tk_version_code': 'import toshy_module_that_is_gone'}[failing]
    version, _args, result = _run(tmp_path, 'Adw', '--tk', **{failing: code})
    assert version is None and result.returncode == 1
    assert 'Traceback' in result.stderr and 'cannot open' not in result.stderr, result.stderr
    assert _notified(tmp_path) == ''


def test_gtk4_version_does_not_need_tkinter(tmp_path):
    version, _args, result = _run(tmp_path, '', tkinter_code='raise ImportError("No Tk here")')
    assert version == 'gtk4' and result.stderr == '', result.stderr


# End of file #
