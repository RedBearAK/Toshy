#!/usr/bin/env python3
"""
tests/test_user_services.py

CentOS 7: systemd is the init system there, but has no user services, so Toshy starts like on a
system without systemd. The second question behind "is systemd the init system?" is
systemd_lacks_user_services() ('toshy_common/user_services.py'), and for the shell scripts
toshy_systemd_lacks_user_services ('scripts/toshy-user-services.sh').

  - Both give the same answer for each release file: a yes for CentOS 7 only.
  - What asks them: the runtime (tray, preferences apps, terminal menu), the login autostart, the
    start script, its session monitor and the installer. A system without systemd and every other
    distro with systemd get the answers they always had.

The init system's name and the release file are scratch files in every case, never the machine's.
"""
__version__ = '20261229'

import io
import os
import sys
import time
import signal
import tempfile
import builtins
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
from test_config_start_notice_script import Home, read_text, write_program     # noqa: E402
from test_start_after_install import RUNNING, _assert_nothing_started, installer, lines
from test_start_after_install import scene     # noqa: E402,F401 (a fixture)
from session_monitor_standins import MONITOR_NAME, Session     # noqa: E402
from toshy_common import runtime_utils, user_services     # noqa: E402

HELPER_NAME = 'toshy-user-services.sh'
HELPER_PATH = os.path.join(SHIPPED_DIR, 'scripts', HELPER_NAME)
BIN_DIR = os.path.join(SHIPPED_DIR, 'scripts', 'bin')

# As the distro ships it
CENTOS_7 = '''NAME="CentOS Linux"
VERSION="7 (Core)"
ID="centos"
ID_LIKE="rhel fedora"
VERSION_ID="7"
PRETTY_NAME="CentOS Linux 7 (Core)"

CENTOS_MANTISBT_PROJECT="CentOS-7"
REDHAT_SUPPORT_PRODUCT_VERSION="7"
'''
ALMA_8 = 'NAME="AlmaLinux"\nID="almalinux"\nID_LIKE="rhel centos fedora"\nVERSION_ID="8.10"\n'

RELEASES = {
    'centos-7': (CENTOS_7, True),
    'centos-7-minor': ('ID=centos\nVERSION_ID=7.9', True),
    'centos-7-single-quotes': ("VERSION_ID='7'\n  ID='centos'  \n", True),
    'centos-stream-8': ('NAME="CentOS Stream"\nID="centos"\nVERSION_ID="8"\n', False),
    'centos-stream-9': ('NAME="CentOS Stream"\nVERSION_ID="9"\nID="centos"\n', False),
    'centos-70': ('ID="centos"\nVERSION_ID="70"\n', False),
    'centos-no-version': ('ID="centos"\nVERSION="7"\n', False),
    'rhel-7': ('ID="rhel"\nID_LIKE="fedora"\nVERSION_ID="7.9"\n', False),
    'other-distro-7': ('ID=debian\nVERSION_ID="7"\n', False),
    'like-centos-7': ('ID="anolis"\nID_LIKE="centos"\nVERSION_ID="7.9"\n', False),
    'alma-8': (ALMA_8, False),
    'tumbleweed': ('ID="opensuse-tumbleweed"\nVERSION_ID="20261227"\n', False),
    'commented-out': ('#ID="centos"\n#VERSION_ID="7"\nID=arch\n', False),
    'command-in-it': ('ID="$(echo centos)"\nVERSION_ID="7"\n', False),
    'empty': ('', False),
    'no-file': (None, False),
}
# What a place has to decide: the init system's name, the release file, "do the services start Toshy?"
SYSTEMS = {
    'centos-7': ('systemd', CENTOS_7, False),
    'alma-8': ('systemd', ALMA_8, True),
    'systemd-no-release-file': ('systemd', None, True),
    'no-systemd': ('runit', RELEASES['tumbleweed'][0], False),
}
each_system = pytest.mark.parametrize('init_name, release, services_start', list(SYSTEMS.values()),
                                      ids=list(SYSTEMS))


def write_release(folder, text):
    path = os.path.join(str(folder), 'os-release')
    if text is not None:
        write_program(path, text, executable=False)
    return path


def shell_answer(path):
    result = subprocess.run(
        ['/bin/bash', '-c', 'source "$1"; toshy_systemd_lacks_user_services "$2"', 'bash', HELPER_PATH, path],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    assert result.returncode in (0, 1) and result.stdout == result.stderr == '', result
    return result.returncode == 0


@pytest.mark.parametrize('text, expected', list(RELEASES.values()), ids=list(RELEASES))
def test_python_and_shell_say_yes_on_centos_7_only(tmp_path, text, expected):
    path = write_release(tmp_path, text)
    assert user_services.systemd_lacks_user_services(path) is expected
    assert shell_answer(path) is expected


def test_a_file_that_cannot_be_read_means_no(tmp_path):
    folder = tmp_path / 'a folder'
    folder.mkdir()
    paths = [str(folder)]
    if os.getuid() != 0:
        paths.append(write_release(tmp_path, CENTOS_7))
        os.chmod(paths[-1], 0)
    for path in paths:
        assert user_services.systemd_lacks_user_services(path) is False
        assert shell_answer(path) is False


def test_both_read_the_same_file_by_default():
    assert user_services.OS_RELEASE_PATH == '/etc/os-release'
    assert read_text(HELPER_PATH).count('/etc/os-release') == 1


# -- the places that ask --

def scratch_scripts(folder, init_name, release, *names):
    """Copies of the scripts 'names' and of the helper in 'folder'/scripts, reading scratch files."""
    comm_path = os.path.join(str(folder), 'init-name')
    write_program(comm_path, init_name + '\n', False)
    release_path = write_release(folder, release)
    scripts = os.path.join(str(folder), 'scripts')
    write_program(os.path.join(scripts, HELPER_NAME),
                  read_text(HELPER_PATH).replace('/etc/os-release', release_path), False)
    for name in names:
        text = read_text(os.path.join(BIN_DIR, name))
        assert '/proc/1/comm' in text
        write_program(os.path.join(scripts, 'bin', name), text.replace('/proc/1/comm', comm_path))
    return scripts


@each_system
def test_the_runtime_of_the_apps(tmp_path, monkeypatch, init_name, release, services_start):
    real_open, release_path = open, write_release(tmp_path, release)

    def scratch_open(path, *args, **kwargs):
        if path == '/proc/1/comm':
            return io.StringIO(init_name + '\n')
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(builtins, 'open', scratch_open)
    monkeypatch.setattr(runtime_utils, 'systemd_lacks_user_services',
                        lambda: user_services.systemd_lacks_user_services(release_path))
    monkeypatch.setattr(runtime_utils, 'setup_python_paths', lambda folder: None)
    monkeypatch.setenv('TOSHY_CONFIG_DIR', str(tmp_path))
    (tmp_path / 'toshy_config.py').write_text('')
    assert runtime_utils.initialize_toshy_runtime().is_systemd is services_start


@each_system
def test_the_login_autostart(tmp_path, init_name, release, services_start):
    scripts = scratch_scripts(tmp_path, init_name, release, 'toshy-idempotent-autostart.sh')
    write_program(str(tmp_path / 'bin' / 'pgrep'), '#!/bin/sh\nexit 1\n')
    write_program(str(tmp_path / 'home/.local/bin/toshy-config-start'), '#!/bin/sh\necho START\n')
    # Through a link, as the installed command is
    command = tmp_path / 'home/.local/bin/toshy-idempotent-autostart'
    command.symlink_to(os.path.join(scripts, 'bin', 'toshy-idempotent-autostart.sh'))
    result = subprocess.run([str(command)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            timeout=30, env={'HOME': str(tmp_path / 'home'), 'USER': 'toshytester',
                                             'PATH': f'{tmp_path}/bin:/usr/bin:/bin'})
    assert result.returncode == 0 and result.stderr == '', result
    assert result.stdout.endswith('START\n') is not services_start, result.stdout
    assert ('Init system is systemd' in result.stdout) is services_start, result.stdout


@each_system
def test_the_start_script_and_its_monitor(tmp_path, init_name, release, services_start):
    home = Home(tmp_path, with_runner=False)
    program = os.path.join(home.toshy, 'app')
    scratch_scripts(program, init_name, release, 'toshy-config-start.sh')
    scripts = os.path.join(program, 'scripts')
    write_program(os.path.join(scripts, 'toshy-stop-earlier.sh'),
                  read_text(os.path.join(SHIPPED_DIR, 'scripts', 'toshy-stop-earlier.sh')), False)
    write_program(os.path.join(scripts, MONITOR_NAME),
                  "import os\nopen(os.environ['STANDIN_ROOT'] + '/monitor-ran', 'w').close()\n", False)
    try:
        result = subprocess.run(
            ['/bin/bash', os.path.join(scripts, 'bin', 'toshy-config-start.sh'), '--background'],
            env=home.env, cwd=home.root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=60)
        assert result.returncode == 0 and 'Toshy is running' in result.stdout, result
        assert ('To go back to the services' in result.stdout) is services_start, result.stdout
        note = os.path.join(home.root, 'monitor-ran')
        if services_start:
            time.sleep(1)
            assert not os.path.exists(note)
        else:
            home.wait_for(lambda: os.path.exists(note), 'the monitor')
    finally:
        started = home.started()
        if started:
            os.kill(started['pid'], signal.SIGKILL)


@each_system
def test_the_session_monitor(init_name, release, services_start):
    # Not 'tmp_path': the name of a socket has room for 107 characters only
    with tempfile.TemporaryDirectory(prefix='u') as folder:
        session = Session(folder)
        try:
            if init_name == 'systemd':
                os.mkdir(session.changes['SYSTEMD_RUN_DIR'])
            session.write('init-name', init_name + '\n')
            session.changes['OS_RELEASE_PATH'] = write_release(folder, release)
            server, keymapper = session.display_server(), session.keymapper()
            monitor = session.monitor(keymapper)
            if services_start:
                assert monitor.wait(timeout=10) == 0
                assert 'systemd is in charge' in session.log() and keymapper.poll() is None
            else:
                session.wait_for_log('the display server is process')
                server.kill()
                assert monitor.wait(timeout=10) == 0
                assert keymapper.wait(timeout=5) == -signal.SIGTERM, session.log()
        finally:
            session.close()


@each_system
def test_the_installer(scene, monkeypatch, tmp_path, init_name, release, services_start):   # noqa: F811
    release_path = write_release(tmp_path, release)
    monkeypatch.setattr(installer, 'systemd_lacks_user_services',
                        lambda: user_services.systemd_lacks_user_services(release_path))
    closing = scene.close(init_system=init_name)
    if services_start:
        _assert_nothing_started(scene)
        assert RUNNING not in closing
    else:
        assert RUNNING in closing and lines.IF_ENTRIES_RUN in closing, closing
        assert len(scene.calls()) == 1
    monkeypatch.setattr(installer, 'cnfg', installer.InstallerSettings())
    installer.cnfg.init_system, installer.cnfg.systemctl_present = init_name, True
    assert installer.systemd_services_in_use() is services_start
    installer.cnfg.systemctl_present = False
    assert installer.systemd_services_in_use() is False


if __name__ == '__main__':
    sys.exit(pytest.main([os.path.abspath(__file__), '-v']))

# End of file #
