#!/usr/bin/env python3
"""
tests/test_program_finds_its_place.py

Toshy's own files find each other, and the config file finds them, without a path spelled by
hand, in a scratch home:

- 'toshy-versions' reads the versions of the copy it belongs to, and the config file's from
  the config folder, also when its folder is somewhere else and reached through a link.
- The start splash and the two start notice programs find 'toshy_common', and the notice programs
  the folder beside theirs with the icon, when they are started through a link to their folder.
- The three launchers of the keymapper give it Toshy's program folder on PYTHONPATH, so that a
  config file finds 'toshy_common' without putting a folder on the path itself.
- The icon files that both default config files name exist, under the three names that a
  user's own code in a config file may use.
"""
__version__ = '20261226'

import os
import re
import sys
import shutil
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from toshy_common.toshy_folders import config_folder, program_folder     # noqa: E402

NOTICE_SCRIPTS = ('toshy-start-splash.py', 'toshy-start-notice.py', 'toshy-config-start-notice.py')
KEYMAPPER_LAUNCHERS = ('scripts/tshysvc-config', 'scripts/bin/toshy-config-start.sh',
                       'scripts/bin/toshy-config-start-verbose.sh')


def _write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    path.chmod(mode)


def _run(command, home, **env):
    result = subprocess.run(command, cwd='/', stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                            env={'HOME': str(home), 'USER': 'tester', 'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin',
                                 'PYTHONDONTWRITEBYTECODE': '1', **env})
    return result.returncode, result.stdout, result.stderr


@pytest.fixture
def linked_install(tmp_path):
    """Toshy's files in a folder of another name, and a link 'scripts' in the config folder"""
    toshy_dir = tmp_path / 'home of a tester' / '.config' / 'toshy'
    program_dir = toshy_dir / 'own files'
    for folder in ('scripts', 'toshy_common'):
        shutil.copytree(os.path.join(SHIPPED_DIR, folder), str(program_dir / folder),
                        ignore=shutil.ignore_patterns('__pycache__'))
    (toshy_dir / 'scripts').symlink_to('own files/scripts')
    return tmp_path / 'home of a tester', toshy_dir, program_dir


def test_versions_come_from_the_scripts_own_copy(linked_install):
    home, toshy_dir, program_dir = linked_install
    _write(toshy_dir / 'toshy_config.py', "__version__ = '20310415'\n")
    _write(toshy_dir / 'toshy_common' / 'stdio_fence.py', "raise SystemExit('the wrong toshy_common')\n")
    _write(program_dir / 'toshy_common' / 'xkb_check.py', "__version__ = '20320617beta'\n")
    _write(program_dir / 'toshy_tray.py', "__version__ = '20330708'\n")
    for scripts_dir in (toshy_dir / 'scripts', program_dir / 'scripts'):
        status, printed, problems = _run([sys.executable, str(scripts_dir / 'toshy_versions.py')], home)
        assert status == 0, problems
        versions = dict(re.findall(r'^  (\S.*?)  +(\S.*)$', printed, re.MULTILINE))
        found = [versions.get(name) for name in ('Config File', 'XKB Options Check', 'Tray Indicator')]
        assert found == ['2031.04.15', '2032.06.17.beta', '2033.07.08'], printed


@pytest.mark.parametrize('script_name', NOTICE_SCRIPTS)
def test_notice_scripts_find_toshy_common_through_a_link(linked_install, script_name):
    home, toshy_dir, program_dir = linked_install
    # Loaded without starting it: it has put its folder on the module path then
    load = ("import sys, runpy\n"
            "runpy.run_path(sys.argv[1], run_name='loaded_by_a_test')\n"
            "import toshy_common.stdio_fence as found\nprint(found.__file__)\n")
    expected = os.path.join(os.path.realpath(str(program_dir)), 'toshy_common', 'stdio_fence.py')
    for scripts_dir in (toshy_dir / 'scripts', program_dir / 'scripts'):
        status, printed, problems = _run([sys.executable, '-I', '-c', load, str(scripts_dir / script_name)], home)
        assert (status, printed) == (0, expected + '\n'), problems


@pytest.mark.parametrize('script_name, show_folder', [
    ('toshy-start-notice.py', "print(names['Service'](environ={}).scripts_dir)"),
    ('toshy-config-start-notice.py', "names['main'].__globals__['load_notice'] = print\nnames['main'](['--pid=4321'])"),
])
def test_notice_scripts_know_their_real_folder(linked_install, script_name, show_folder):
    home, toshy_dir, program_dir = linked_install
    load = ("import sys, runpy\n"
            f"names = runpy.run_path(sys.argv[1], run_name='loaded_by_a_test')\n{show_folder}\n")
    expected = os.path.realpath(str(program_dir / 'scripts'))
    for scripts_dir in (toshy_dir / 'scripts', program_dir / 'scripts'):
        status, printed, problems = _run([sys.executable, '-I', '-c', load, str(scripts_dir / script_name)], home)
        assert (status, printed) == (0, expected + '\n'), problems


@pytest.mark.parametrize('launcher', KEYMAPPER_LAUNCHERS)
def test_keymapper_gets_the_program_folder_on_pythonpath(tmp_path, launcher):
    home = tmp_path / 'home'
    toshy_dir = config_folder(str(home))
    program_dir = make_program_dir(toshy_dir)
    for folder in ('scripts', 'toshy_common'):
        shutil.copytree(os.path.join(SHIPPED_DIR, folder), os.path.join(program_dir, folder),
                        ignore=shutil.ignore_patterns('__pycache__'), dirs_exist_ok=True)
    _write(tmp_path / 'home/.config/toshy/toshy_config.py',
           "import os, toshy_common.toshy_folders as found\nprint('config found', found.__file__)\n"
           "print('PYTHONPATH', os.environ['PYTHONPATH'])\n")

    # A runtime whose keymapper runs the config file, and nothing real for the rest
    runtime_bin = tmp_path / 'runtime' / 'bin'
    _write(runtime_bin / 'python', f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', 0o755)
    _write(runtime_bin / 'xwaykeyz', f"#!{sys.executable}\nimport sys, runpy\nrunpy.run_path(sys.argv[-1])\n", 0o755)
    tools = tmp_path / 'tools'
    for name in ('pkill', 'xhost', 'sleep', 'systemctl', 'notify-send'):
        _write(tools / name, '#!/bin/sh\nexit 0\n', 0o755)
    for name in ('toshy-services-stop', 'toshy-kwin-dbus-service', 'toshy-cosmic-dbus-service',
                 'toshy-polo-dbus-service', 'toshy-wlroots-dbus-service'):
        _write(home / '.local/bin' / name, '#!/bin/sh\nexit 0\n', 0o755)

    other = '/srv/python-shared:/opt/site-extras'
    for given, expected in ((None, program_dir), (f'{other}:', f'{program_dir}:{other}'),
                            (f'/opt/last:{program_dir}', f'{program_dir}:/opt/last')):
        env = {} if given is None else {'PYTHONPATH': given}
        status, printed, problems = _run(
            ['/bin/bash', os.path.join(program_dir, launcher)], home, PATH=f'{tools}:/usr/bin:/bin',
            TOSHY_RUNTIME_DIR=str(runtime_bin.parent), XDG_SESSION_TYPE='wayland', XDG_RUNTIME_DIR=str(tmp_path),
            DBUS_SESSION_BUS_ADDRESS=f'unix:path={tmp_path}/no-bus', **env)
        assert status == 0, (given, printed, problems)
        assert f"config found {os.path.join(program_dir, 'toshy_common', 'toshy_folders.py')}\n" in printed, printed
        assert f'PYTHONPATH {expected}\n' in printed, printed


@pytest.mark.parametrize('config_name', ('toshy_config.py', 'toshy_config_barebones.py'))
def test_icon_files_of_the_default_configs_exist(tmp_path, config_name):
    toshy_dir = config_folder(str(tmp_path / 'home'))
    shutil.copytree(os.path.join(SHIPPED_DIR, 'assets'), os.path.join(make_program_dir(toshy_dir), 'assets'))
    with open(os.path.join(SHIPPED_DIR, 'default-toshy-config', config_name), encoding='utf-8') as config_file:
        lines = re.findall(r'^(?:assets_path|icon_file_\w+) *= .*\n', config_file.read(), re.MULTILINE)
    names = {'os': os, 'program_folder': program_folder, 'current_folder_path': toshy_dir}
    exec(''.join(lines), names)
    for icon_name, file_name in (('icon_file_active', 'toshy_app_icon_rainbow.svg'),
                                 ('icon_file_grayscale', 'toshy_app_icon_rainbow_inverse_grayscale.svg'),
                                 ('icon_file_inverse', 'toshy_app_icon_rainbow_inverse.svg')):
        assert os.path.basename(names[icon_name]) == file_name
        assert os.path.isfile(names[icon_name]), names[icon_name]


# End of file #
