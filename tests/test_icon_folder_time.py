#!/usr/bin/env python3
"""
tests/test_icon_folder_time.py

Checks 'scripts/toshy-desktopapps-setup.sh': after it copied Toshy's icons, the time of the icon
theme's top folder is new. GTK reads that time to learn of added icons, and to tell whether an
'icon-theme.cache' there is out of date; new files in 'scalable/apps' do not change it.
"""
__version__ = '20261226'

import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

ICON_NAME = 'toshy_app_icon_rainbow.svg'
LONG_AGO = time.time() - 90000


def _run_setup(before):
    """Run the script in a home of its own, with the files of 'before' in the icon theme's folder.
    Returns (time of the folder, time of the cache there or None)."""
    with tempfile.TemporaryDirectory(prefix='toshy-icon-time-') as home:
        program = make_program_dir(os.path.join(home, '.config', 'toshy'))
        for name in ('assets', 'desktop-files', 'scripts'):
            shutil.copytree(os.path.join(SHIPPED_DIR, name), os.path.join(program, name), dirs_exist_ok=True)
        theme = os.path.join(home, '.local', 'share', 'icons', 'hicolor')
        apps = os.path.join(theme, 'scalable', 'apps')
        for name in before:
            path = os.path.join(theme, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as file:
                file.write('something\n')
        for folder, _folders, files in os.walk(theme):
            for path in [folder] + [os.path.join(folder, name) for name in files]:
                os.utime(path, (LONG_AGO, LONG_AGO))
        run = subprocess.run(['bash', os.path.join(program, 'scripts', 'toshy-desktopapps-setup.sh')],
                                env={'HOME': home, 'USER': 'someone', 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
                                cwd=home, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        assert run.returncode == 0, run.stdout
        assert os.path.isfile(os.path.join(apps, ICON_NAME)), run.stdout
        cache = os.path.join(theme, 'icon-theme.cache')
        return os.path.getmtime(theme), os.path.getmtime(cache) if os.path.exists(cache) else None


def test_the_icon_folder_is_new_after_the_copy():
    start = time.time() - 2
    for before in ((), ('scalable/apps/other-app.svg',),
                    ('scalable/apps/other-app.svg', '48x48/apps/third-app.png', 'icon-theme.cache')):
        folder_time, cache_time = _run_setup(before)
        assert folder_time >= start, (before, folder_time, start)
        assert cache_time is None or folder_time > cache_time, (before, folder_time, cache_time)
    return True


if __name__ == '__main__':
    assert test_the_icon_folder_is_new_after_the_copy()
    print('PASS: test_the_icon_folder_is_new_after_the_copy')

# End of file #
