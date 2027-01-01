#!/usr/bin/env python3
"""
tests/test_cutefish_script_packages.py

Checks what 'dev/cutefish_build_install_fedora.sh' does with finished packages that were made
from other commits than the ones it names, as after an update of the script: 'install' stops
and names the command that makes new ones, and 'status' says so. Without that, 'install' would
say "already installed" and mean the old Cutefish.

The cases: packages from an older list of commits, from the same list, with no list beside them
(an older version of the script wrote none), from '--newest', and an older list beside which a
stopped build left the new one. Going back is checked too: 'uninstall' and 'restore' run with
old packages in the build folder. 'build' is run with stand-ins for its container steps.

The script's functions are run by bash, without the part at its end that starts a command and
asks for Fedora. 'rpm', 'dnf', 'sudo' and other tools are stand-ins in the test's own folder.

Runnable under pytest only (it uses the 'tmp_path' fixture).
"""
__version__ = '20261231'

import os
import sys
import shutil
import subprocess

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from tests.shipped_paths import REPO_DIR     # noqa: E402


SCRIPT = os.path.join(REPO_DIR, 'dev', 'cutefish_build_install_fedora.sh')
SYSTEM_CHECKS = '\ncheck_user\ncheck_system\n'
FIRST_RUN_LINE = '\nsay "Checks (nothing is changed by them)"\n'
OLD_COMPOSITOR = '1140e1204f21f9ba75d1221a5c87db1da2d8cf66'
MIN_INSTALL_SPACE = '\nmin_install_mib=2000'
INSTALLED = '1.0~git20261229-20261230013308.fc44'

pytestmark = pytest.mark.skipif(not shutil.which('bash'), reason="bash is not installed")

RPM = f"""#!/bin/sh
[ "$1" = -qa ] && exit 0
[ "$1" = -qf ] && printf 'cutefish-local' && exit 0
case "$*" in
    *NAME*ARCH*) printf 'cutefish-local.x86_64' ;;
    *) printf '%s' '{INSTALLED}' ;;
esac
"""


class Scene:
    """A build folder with finished packages, and the script's functions to run on it"""

    def __init__(self, folder):
        self.folder = folder
        self.home = folder / 'home'
        self.build_dir = folder / 'build'
        self.work_dir = self.build_dir / 'fedora-44'
        self.rpms = self.work_dir / 'rpms'
        self.tools = folder / 'tools'
        self.calls = folder / 'calls'
        for path in (self.home, self.rpms, self.tools):
            path.mkdir(parents=True)
        self.calls.write_text('')
        (self.build_dir / '.made-by-cutefish-build').touch()
        for name in ('cutefish-local', 'cutefish-local-apps'):
            (self.rpms / f'{name}-{INSTALLED}.x86_64.rpm').touch()
        for path in (self.work_dir, self.rpms):
            (path / 'build-key').write_text('some-key\n')
        self.stand_in('rpm', RPM)
        self.stand_in('pgrep', '#!/bin/sh\nexit 1\n')
        self.stand_in('loginctl', '#!/bin/sh\nexit 0\n')
        for name in ('dnf', 'sudo', 'podman'):
            self.stand_in(name, f'#!/bin/sh\necho "{name} $*" >> "{self.calls}"\nexit 1\n')
        with open(SCRIPT, encoding='utf-8') as file:
            text = file.read()
        assert text.count(FIRST_RUN_LINE) == 1
        assert text.count(SYSTEM_CHECKS) == text.count(MIN_INSTALL_SPACE) == 1
        self.script = folder / 'whole_script.sh'
        self.script.write_text(
            text.replace(SYSTEM_CHECKS, '\nrelease=44; work_dir=$build_dir/fedora-44\n')
                .replace(MIN_INSTALL_SPACE, '\nmin_install_mib=0'))
        self.functions = folder / 'cutefish_script.sh'
        self.functions.write_text(text.split(FIRST_RUN_LINE)[0] + '\n')

    def stand_in(self, name, text):
        path = self.tools / name
        path.write_text(text)
        path.chmod(0o755)

    def run(self, todo, *options):
        """Runs the bash lines 'todo' after the script's own functions"""
        lines = '\n'.join((
            'functions=$1; shift',
            '. "$functions"',
            "release=44; work_dir=$build_dir/fedora-44; source_dir=$build_dir/sources",
            todo,
        ))
        return self.bash('-c', lines, 'cutefish_script', str(self.functions), *options)

    def run_command(self, *words):
        """Runs the whole script, without its checks of the user, of Fedora and of the free space"""
        return self.bash(str(self.script), *words)

    def bash(self, *words):
        env = dict(os.environ, HOME=str(self.home), PATH=f"{self.tools}:{os.environ['PATH']}")
        return subprocess.run(
            ['bash', *words, '--build-dir', str(self.build_dir),
                '--backup-dir', str(self.folder / 'backups')],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            universal_newlines=True, timeout=60)

    def script_commits(self):
        result = self.run('pinned_commits')
        lines = [line for line in result.stdout.splitlines() if line.count(' ') == 2]
        assert result.returncode == 0 and len(lines) >= 18, result.stdout
        return '\n'.join(lines) + '\n'

    def older_commits(self):
        lines = self.script_commits().splitlines()
        older = [f'cutefish-compositor {OLD_COMPOSITOR} desktop'
                    if line.startswith('cutefish-compositor ') else line for line in lines]
        assert older != lines
        return '\n'.join(older) + '\n'


@pytest.fixture
def scene(tmp_path):
    return Scene(tmp_path)


def packages_line(result):
    lines = [line for line in result.stdout.splitlines() if line.startswith('    check packages:')]
    assert len(lines) == 1, result.stdout
    return lines[0]


def assert_install_stops(scene, reason):
    result = scene.run('run_install')
    assert result.returncode == 1, result.stdout
    assert 'nothing was installed' in result.stdout
    assert reason in result.stdout
    assert " build' first" in result.stdout
    assert 'already installed' not in result.stdout
    assert scene.calls.read_text() == ''


@pytest.mark.parametrize('options', [(), ('--dry-run',)], ids=['install', 'dry run'])
def test_install_command_with_and_without_dry_run(scene, options):
    for content, reason in (
        (scene.older_commits(), 'made from other commits'),
        ('', "it isn't known which commits"),
    ):
        (scene.rpms / 'components.txt').write_text(content)
        result = scene.run_command('install', *options)
        assert result.returncode == 1, result.stdout
        assert reason in result.stdout and " build' first" in result.stdout
        assert 'the install would do this' not in result.stdout

    (scene.rpms / 'components.txt').write_text(scene.script_commits())
    result = scene.run_command('install', *options)
    assert result.returncode == 0, result.stdout
    wanted = 'the install would do this' if options else 'this build is already installed'
    assert wanted in result.stdout


def assert_install_goes_on(scene):
    result = scene.run('run_install')
    assert result.returncode == 0, result.stdout
    assert 'this build is already installed' in result.stdout


def test_packages_from_an_older_list(scene):
    (scene.rpms / 'components.txt').write_text(scene.older_commits())
    assert_install_stops(scene, 'made from other commits')
    line = packages_line(scene.run('run_status'))
    assert 'made from other commits' in line and " build' makes new ones" in line
    assert 'ready' not in line


def test_packages_from_the_same_list(scene):
    (scene.rpms / 'components.txt').write_text(scene.script_commits())
    assert_install_goes_on(scene)
    assert "ready in '" in packages_line(scene.run('run_status'))


@pytest.mark.parametrize('content', [None, ''], ids=['no file', 'empty file'])
def test_packages_without_a_list(scene, content):
    if content is not None:
        (scene.rpms / 'components.txt').write_text(content)
    assert_install_stops(scene, "it isn't known which commits")
    line = packages_line(scene.run('run_status'))
    assert "it isn't known" in line and " build' makes sure" in line
    assert 'ready' not in line


@pytest.mark.parametrize('with_list', [True, False])
def test_packages_from_the_newest_commits(scene, with_list):
    newest = scene.older_commits().replace(OLD_COMPOSITOR, 'c' * 40)
    (scene.rpms / 'newest-commits.txt').write_text(newest)
    if with_list:
        (scene.rpms / 'components.txt').write_text(newest)
    assert_install_goes_on(scene)
    line = packages_line(scene.run('run_status'))
    assert "ready in '" in line and 'from the newest commits' in line


def test_list_of_a_stopped_build_is_not_taken_for_the_packages(scene):
    (scene.rpms / 'components.txt').write_text(scene.older_commits())
    (scene.work_dir / 'components.txt').write_text(scene.script_commits())
    assert_install_stops(scene, 'made from other commits')


@pytest.mark.parametrize('with_list', [True, False])
def test_going_back_is_not_stopped(scene, with_list):
    if with_list:
        (scene.rpms / 'components.txt').write_text(scene.older_commits())
    helpers = (
        'run_home_files_tool() { echo 0; }',
        'name_leftovers() { :; }',
        'remove_packages() { echo "removing: $*"; }',
    )
    result = scene.run('\n'.join((*helpers, 'run_uninstall')))
    assert result.returncode == 0, result.stdout
    assert 'removing: cutefish-local.x86_64' in result.stdout
    assert 'Cutefish is removed' in result.stdout

    # No backup is there, so 'restore' ends with its own message, not with one about packages.
    result = scene.run('run_restore', 'restore')
    assert 'backup' in result.stdout
    assert 'commits' not in result.stdout


BUILD_STAND_INS = r"""
lock_build_folder() { mkdir -p "$build_dir/recipes" "$source_dir"; }
make_build_image() { :; }
podman_unlocked() { echo some-image; }
check_packages() { :; }
start_container() {
    case $1 in
        building) echo "key of $(sha256sum < "$work_dir/components.txt")" > "$work_dir/build-key" ;;
        'making the packages')
            echo "the packages are made"
            rm -f "$work_dir"/rpms/*
            touch "$work_dir/rpms/$desktop_package-1.rpm" "$work_dir/rpms/$apps_package-1.rpm"
            cp "$work_dir/build-key" "$work_dir/rpms/build-key" ;;
    esac
}
"""


def test_build_writes_the_list_down(scene):
    (scene.rpms / 'components.txt').write_text(scene.older_commits())
    result = scene.run(BUILD_STAND_INS + 'run_build')
    assert result.returncode == 0, result.stdout
    assert 'the packages are made' in result.stdout
    assert (scene.rpms / 'components.txt').read_text() == scene.script_commits()

    # Packages that an older version of the script made from the same commits are kept.
    (scene.rpms / 'components.txt').unlink()
    result = scene.run(BUILD_STAND_INS + 'run_build')
    assert 'the packages are already made' in result.stdout
    assert (scene.rpms / 'components.txt').read_text() == scene.script_commits()
    assert_install_goes_on(scene)


@pytest.mark.parametrize('same_commits', [False, True], ids=['newer', 'the same commits'])
def test_build_of_the_newest_commits_and_back(scene, same_commits):
    newest = scene.older_commits().replace(OLD_COMPOSITOR, 'c' * 40)
    if same_commits:    # the packages are then kept, with the marker of '--newest' in their folder
        newest = scene.script_commits()
    (scene.build_dir / 'newest-commits.txt').write_text(newest)
    result = scene.run(BUILD_STAND_INS + 'run_build', '--newest', '--yes')
    assert result.returncode == 0, result.stdout
    assert (scene.rpms / 'newest-commits.txt').read_text() == newest
    assert_install_goes_on(scene)

    result = scene.run(BUILD_STAND_INS + 'run_build')
    assert result.returncode == 0, result.stdout
    assert ('the packages are already made' in result.stdout) == same_commits
    assert not (scene.rpms / 'newest-commits.txt').exists()
    assert_install_goes_on(scene)

# End of File #
