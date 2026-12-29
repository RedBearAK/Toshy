#!/usr/bin/env python3
"""
tests/test_plasma_konsole_fixer.py

Tests for 'scripts/plasma-konsole-fixer.sh': which Konsole profile gets the two profile
settings (Word mode and the kitty keyboard protocol off) and what happens to the others. The
script runs with a scratch home and scratch data folders, and stand-ins for 'kreadconfig' and
'kwriteconfig' that read and write plain INI files there.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261228'

import os
import sys
import shlex
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
sys.dont_write_bytecode = True

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'plasma-konsole-fixer.sh')

# 'KCONFIG_FAILS_ON' names a key that is refused, as for a file that cannot be written
KCONFIG_STAND_IN = r'''
import os, sys, configparser
tool, *words = sys.argv[1:]
options = {}
while words and words[0].startswith('--'):
    option, value, *words = words
    options[option] = value
path = os.path.join(os.environ['HOME'], '.config', options['--file'])
config = configparser.RawConfigParser(delimiters=('=',), strict=False)
config.optionxform = str
config.read(path)
group, key = options['--group'], options['--key']
if tool.startswith('kread'):
    print(config.get(group, key, fallback=''))
else:
    if key == os.environ.get('KCONFIG_FAILS_ON'):
        sys.exit(2)
    if not config.has_section(group):
        config.add_section(group)
    config.set(group, key, *words)
    with open(path, 'w') as config_file:
        config.write(config_file, space_around_delimiters=False)
'''

WORK_PROFILE = """[Appearance]
ColorScheme=Breeze
Font=Hack,16,-1,5,50,0,0,0,0,0
WordMode=true

[General]
Name=My Work
Parent=FALLBACK/

[Scrolling]
HistorySize=4321

"""
WORK_PROFILE_AFTER = (WORK_PROFILE.replace('WordMode=true', 'WordMode=false')
                      + '[Terminal Features]\nKittyKeyboardEnabled=false\n\n')
BUILT_IN = 'FALLBACK/'


class _Home:
    """A scratch home; 'local' and 'system' are its two system data folders."""

    def __init__(self, kde_version: str = '6'):
        self.kde_version = kde_version

    def __enter__(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='toshy-konsole-fixer-'))
        # The order of these names is that of '/home', '/usr/local/share' and '/usr/share'
        self.home = os.path.join(self.root, 'home of user')
        self.local = os.path.join(self.root, 'local')
        self.system = os.path.join(self.root, 'system')
        self.config_path = os.path.join(self.home, '.config', 'konsolerc')
        self.user_dir = os.path.join(self.home, '.local', 'share', 'konsole')
        tool_dir = os.path.join(self.root, 'tools')
        for folder in (os.path.dirname(self.config_path), self.local, self.system, tool_dir):
            os.makedirs(folder)
        stand_in = os.path.join(self.root, 'kconfig.py')
        self.put(stand_in, KCONFIG_STAND_IN)
        for tool in ('kreadconfig', 'kwriteconfig'):
            tool_path = os.path.join(tool_dir, tool + self.kde_version)
            self.put(tool_path, '#!/bin/sh\nexec ' + shlex.join(
                [sys.executable, '-I', stand_in, tool]) + ' "$@"\n')
            os.chmod(tool_path, 0o755)
        for tool in ('bash', 'mkdir'):
            os.symlink(shutil.which(tool), os.path.join(tool_dir, tool))
        self.env = {'PATH': tool_dir, 'HOME': self.home, 'KDE_SESSION_VERSION': self.kde_version,
                    'XDG_DATA_DIRS': f'{self.local}:{self.system}/'}
        return self

    def __exit__(self, *_exc_info):
        shutil.rmtree(self.root, ignore_errors=True)

    @staticmethod
    def put(file_path: str, text: str) -> str:
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as new_file:
            new_file.write(text)
        return file_path

    def user_profile(self, file_name: str, text: str = WORK_PROFILE) -> str:
        return self.put(os.path.join(self.user_dir, file_name), text)

    def set_default(self, value: str):
        self.put(self.config_path, f'[Desktop Entry]\nDefaultProfile={value}\n')

    def default(self) -> str:
        for line in self.text(self.config_path).splitlines():
            if line.startswith('DefaultProfile='):
                return line.partition('=')[2]
        return ''

    @staticmethod
    def text(file_path: str) -> str:
        with open(file_path, 'r', encoding='utf-8') as some_file:
            return some_file.read()

    def files(self) -> 'dict[str, str]':
        return {os.path.join(folder, name): self.text(os.path.join(folder, name))
                for top in (self.home, self.local, self.system)
                for folder, _dirs, names in os.walk(top) for name in names}

    def run(self, status: int = 0, **more_env: str) -> str:
        result = subprocess.run(['bash', SCRIPT_PATH], cwd=self.root, timeout=30,
                                env={**self.env, **more_env}, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True)
        assert (result.returncode, result.stderr) == (status, ''), result
        assert ('Turned off in the profile' in result.stdout) == (status == 0), result
        assert result.stdout.endswith('\nFinished.\n') == (status == 0), result
        return result.stdout


def _new_profile(parent: str, name: str = 'Toshy') -> str:
    return (f'[General]\nParent={parent}\nName={name}\n\n[Appearance]\nWordMode=false\n\n'
            '[Terminal Features]\nKittyKeyboardEnabled=false\n\n')


def test_no_default_makes_one_new_profile():
    for kde_version in ('5', '6'):
        with _Home(kde_version) as home:
            printed = home.run()
            new_path = os.path.join(home.user_dir, 'Toshy.profile')
            assert f"'{new_path}'" in printed and 'other profiles' not in printed, printed
            assert home.default() == 'Toshy.profile'
            assert home.text(new_path) == _new_profile(BUILT_IN)
            assert 'TabBarPosition=Bottom' in home.text(home.config_path)

            files = home.files()
            home.run()
            assert home.files() == files
            home.set_default('')            # back to the built-in one, then the tweak again
            home.run()
            assert home.default() == 'Toshy.profile'
            assert os.listdir(home.user_dir) == ['Toshy.profile']
    return True


def test_default_of_the_user_keeps_its_other_settings():
    with _Home() as home:
        work_path = home.user_profile('My Work.profile')
        other_path = home.user_profile('Other.profile', '[General]\nName=Other\n')
        home.set_default('My Work.profile')
        printed = home.run()
        assert f"'{work_path}'" in printed and 'other profiles' in printed, printed
        assert home.text(work_path) == WORK_PROFILE_AFTER
        assert home.text(other_path) == '[General]\nName=Other\n'
        assert home.default() == 'My Work.profile'
        files = home.files()
        home.run()
        assert home.files() == files
    return True


def test_data_home_of_the_user():
    """A relative 'XDG_DATA_HOME' is not valid, and Qt does not use it either."""
    for value, folder in (('{root}/data home/', '{root}/data home'),
                          ('data home', '{root}/home of user/.local/share')):
        with _Home() as home:
            home.run(XDG_DATA_HOME=value.format(root=home.root))
            new_path = os.path.join(folder.format(root=home.root), 'konsole', 'Toshy.profile')
            assert home.text(new_path) == _new_profile(BUILT_IN), value
    return True


def test_system_profile_is_inherited():
    """Also when the user has a file of the same name: Konsole reads that of the system."""
    for user_text in ('', WORK_PROFILE):
        with _Home() as home:
            home.put(os.path.join(home.local, 'konsole', 'Distro.profile'), '[General]\nName=No\n')
            system_path = home.put(os.path.join(home.system, 'konsole', 'Distro.profile'),
                                   '[General]\nName=Distro\n')
            if user_text:
                home.user_profile('Distro.profile', user_text)
            home.set_default('Distro.profile')
            before = home.files()
            assert "those of 'Distro'" in home.run()
            new_path = os.path.join(home.user_dir, 'Toshy.profile')
            after = home.files()
            assert after.pop(new_path) == _new_profile(system_path)
            assert home.default() == 'Toshy.profile'
            after[home.config_path] = before[home.config_path]
            assert after == before
            home.run()
            assert 'Toshy 2.profile' not in os.listdir(home.user_dir)
    return True


def test_missing_default_counts_as_the_built_in_one():
    for value in ('Gone.profile', 'My Work'):       # Konsole wants the whole file name
        with _Home() as home:
            work_path = home.user_profile('My Work.profile')
            home.user_profile('My Work')
            home.set_default(value)
            assert f"'{value}' does not exist" in home.run(), value
            assert home.default() == 'Toshy.profile', value
            assert home.text(work_path) == WORK_PROFILE, value
    return True


def test_a_default_that_is_no_file_name_is_refused():
    with _Home() as home:
        outside = home.put(os.path.join(home.root, 'Outside.profile'), WORK_PROFILE)
        work_path = home.user_profile('My Work.profile')
        for value in (outside, '../../../../Outside.profile', 'konsole/My Work.profile'):
            home.set_default(value)
            assert f"not a plain file name: '{value}'" in home.run(status=1), value
            assert (home.text(outside), home.text(work_path)) == (WORK_PROFILE,) * 2, value
            assert home.default() == value
            assert os.listdir(home.user_dir) == ['My Work.profile'], value
    return True


def test_a_default_that_cannot_be_used_is_left_alone():
    for mode, text, message in ((0o400, WORK_PROFILE, 'write-protected'),
                                (0o600, '[Appearance]\nWordMode=true\n', 'has no name'),
                                (0o000, WORK_PROFILE, 'cannot be read')):
        if os.geteuid() == 0 and mode != 0o600:
            continue        # root can read and write these
        with _Home() as home:
            work_path = home.user_profile('My Work.profile', text)
            home.set_default('My Work.profile')
            os.chmod(work_path, mode)
            if mode == 0o000:
                # The stand-in cannot tell an unreadable file from an empty one, nor can Konsole
                assert not os.access(work_path, os.R_OK)
            assert message in home.run(status=1), message
            os.chmod(work_path, 0o600)
            assert home.text(work_path) == text, message
            assert home.default() == 'My Work.profile', message
            assert os.listdir(home.user_dir) == ['My Work.profile'], message
            assert 'TabBarPosition=Bottom' in home.text(home.config_path), message
    return True


def test_a_taken_name_is_not_overwritten():
    with _Home() as home:
        own_text = '[General]\nName=Toshy\nParent=/elsewhere/Mine.profile\n'
        own_path = home.user_profile('Toshy.profile', own_text)
        link_path = os.path.join(home.user_dir, 'Toshy 2.profile')
        os.symlink(os.path.join(home.root, 'nowhere'), link_path)
        home.run()
        assert home.text(own_path) == own_text
        assert os.path.islink(link_path) and not os.path.exists(link_path)
        assert home.default() == 'Toshy 3.profile'
        new_text = home.text(os.path.join(home.user_dir, 'Toshy 3.profile'))
        assert new_text == _new_profile(BUILT_IN, 'Toshy 3')
    return True


def test_profile_chosen_by_the_theme_is_not_changed():
    with _Home() as home:
        home.put(home.config_path, '[LightDarkTheme]\nSyncProfileWithSystemTheme=true\n')
        assert 'light or dark theme' in home.run(status=1)
        assert not os.path.exists(home.user_dir) and not home.default()
    return True


def test_a_failed_write_is_reported():
    """The others are still written, and a profile without both settings is not made the default."""
    for key in ('ExpandTabWidth', 'WordMode', 'KittyKeyboardEnabled', 'DefaultProfile'):
        with _Home() as home:
            result = subprocess.run(['bash', SCRIPT_PATH], cwd=home.root, timeout=30,
                                    env={**home.env, 'KCONFIG_FAILS_ON': key},
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True)
            assert result.returncode == 1, (key, result)
            assert 'some settings could not be written' in result.stdout, (key, result)
            assert 'TabBarPosition=Bottom' in home.text(home.config_path), key
            is_default = key == 'ExpandTabWidth'
            assert (home.default() == 'Toshy.profile') == is_default, key
            assert ('Turned off in the profile' in result.stdout) == is_default, (key, result)
            home.run()                                  # and the next run finishes the same file
            assert home.default() == 'Toshy.profile', key
            assert os.listdir(home.user_dir) == ['Toshy.profile'], key
    return True


def main() -> int:
    test_fns = [
        test_no_default_makes_one_new_profile,
        test_default_of_the_user_keeps_its_other_settings,
        test_data_home_of_the_user,
        test_system_profile_is_inherited,
        test_missing_default_counts_as_the_built_in_one,
        test_a_default_that_is_no_file_name_is_refused,
        test_a_default_that_cannot_be_used_is_left_alone,
        test_a_taken_name_is_not_overwritten,
        test_profile_chosen_by_the_theme_is_not_changed,
        test_a_failed_write_is_reported,
    ]
    passed_cnt = 0
    for test_fn in test_fns:
        try:
            passed_cnt += bool(test_fn())
        except AssertionError as test_err:
            print(f'FAILED: {test_fn.__name__}: {test_err}')
    print(f'{passed_cnt} of {len(test_fns)} passed')
    return 0 if passed_cnt == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
