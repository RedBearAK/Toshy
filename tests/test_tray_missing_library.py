#!/usr/bin/env python3
"""
tests/test_tray_missing_library.py

Without an AppIndicator library, or without GTK 3, the tray icon app says what is missing, in the
terminal and as one notification, and ends with status 1 and no traceback. With either of the two
AppIndicator libraries it goes on.

The real 'toshy_tray.py' runs in a child process, in a scratch home, with stand-ins for 'gi',
'psutil', 'notify-send' and the D-Bus question about accessibility. Where nothing is missing, the
stand-in ends it at its import of 'Gtk', before it makes an icon.
"""
__version__ = '20261229'

import os
import sys
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

GI_STAND_IN = '''
import os
def require_version(name, version):
    if name in os.environ['MISSING_TYPELIBS'].split():
        raise ValueError(f'Namespace {name} not available')
'''
REPOSITORY_STAND_IN = '''
import os
def __getattr__(name):
    if name in os.environ['NOT_IMPORTABLE'].split():
        raise ImportError(f'cannot import name {name}')
    if name == 'Gtk':
        print('WENT ON')
        raise SystemExit(0)
    if name.startswith('_'):
        raise AttributeError(name)
    return 'library ' + name
'''
# One line for each notification: its arguments, with '|' between them
NOTIFY_STAND_IN = '''#!/bin/sh
if [ "$1" = --help ]; then echo '  -p, --print-id'; exit 0; fi
for argument in "$@"; do printf '%s|' "$argument" | tr '\\n' ' '; done >> "$NOTIFIED_FILE"
echo >> "$NOTIFIED_FILE"
echo 23
'''


def _start_tray(tmp_path, missing, not_importable='', notify_code=NOTIFY_STAND_IN):
    """(the finished process, the notifications it sent)"""
    modules, bin_dir, home = tmp_path / 'modules', tmp_path / 'bin', tmp_path / 'home'
    (modules / 'gi').mkdir(parents=True)
    (modules / 'gi' / '__init__.py').write_text(GI_STAND_IN)
    (modules / 'gi' / 'repository.py').write_text(REPOSITORY_STAND_IN)
    (modules / 'psutil.py').write_text('')
    (home / '.config' / 'toshy').mkdir(parents=True)
    bin_dir.mkdir()
    programs = {'gdbus': '#!/bin/sh\nexit 1\n'}
    if notify_code is not None:
        programs['notify-send'] = notify_code
    for name, code in programs.items():
        (bin_dir / name).write_text(code)
        (bin_dir / name).chmod(0o755)
    notified = tmp_path / 'notified'
    child_env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE='1',
                        PYTHONPATH=os.pathsep.join([str(modules), SHIPPED_DIR]),
                        PATH=f'{bin_dir}:/usr/bin:/bin' if notify_code else str(bin_dir),
                        MISSING_TYPELIBS=missing, NOT_IMPORTABLE=not_importable,
                        NOTIFIED_FILE=str(notified))
    result = subprocess.run([sys.executable, os.path.join(SHIPPED_DIR, 'toshy_tray.py')],
                            env=child_env, cwd=str(tmp_path), stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    return result, notified.read_text().splitlines() if notified.exists() else []


@pytest.mark.parametrize('missing, not_importable, library, reason', [
    ('AyatanaAppIndicator3 AppIndicator3', '', 'the AppIndicator library',
        'Namespace AppIndicator3 not available'),
    ('AyatanaAppIndicator3', 'AppIndicator3', 'the AppIndicator library',
        'cannot import name AppIndicator3'),
    ('Gtk', '', 'GTK 3', 'Namespace Gtk not available'),
])
def test_missing_library_is_explained_once(tmp_path, missing, not_importable, library, reason):
    result, notifications = _start_tray(tmp_path, missing, not_importable)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'Traceback' not in result.stderr and 'WENT ON' not in result.stdout, result.stderr
    assert result.stderr.count(reason) == 1, result.stderr
    assert len(notifications) == 1, notifications
    assert '--urgency=critical|' in notifications[0]
    for output in (result.stderr, notifications[0]):
        for part in (f'needs {library},', 'Remapping is not affected', 'Toshy Preferences',
                     'Package names to look for'):
            assert output.count(part) == 1, (part, output)


@pytest.mark.parametrize('missing, not_importable', [
    ('', ''), ('AyatanaAppIndicator3', ''), ('AppIndicator3', ''), ('Gst', 'AyatanaAppIndicator3')])
def test_one_of_the_two_libraries_is_enough(tmp_path, missing, not_importable):
    result, notifications = _start_tray(tmp_path, missing, not_importable)
    assert result.returncode == 0 and 'WENT ON' in result.stdout, result.stdout + result.stderr
    assert notifications == [] and 'needs' not in result.stderr


@pytest.mark.parametrize('notify_code', [None, '#!/nonexistent/interpreter\n', '#!/bin/sh\nexit 1\n'])
def test_message_without_a_working_notify_send(tmp_path, notify_code):
    result, _notifications = _start_tray(tmp_path, 'AyatanaAppIndicator3 AppIndicator3',
                                            notify_code=notify_code)
    assert result.returncode == 1 and 'Traceback' not in result.stderr, result.stderr
    assert 'needs the AppIndicator library' in result.stderr


# End of file #
