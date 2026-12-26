#!/usr/bin/env python3
"""
tests/test_env_dump.py

Tests for 'scripts/toshy-env-dump.sh', whose zip file people attach to public issues. A copy
of the script runs in a scratch folder with stand-in commands, a planted environment and a
planted process and device list; then the zip file is searched for everything that must not be
in it, and for the facts it is made for.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import sys
import shutil
import zipfile
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, program_dir     # noqa: E402

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-env-dump.sh')
# Another bash to run the script with, such as an old version
BASH = os.environ.get('TOSHY_TEST_BASH') or shutil.which('bash')

DEVICES = '''I: Bus=0005 Vendor=05ac Product=0267 Version=0110
N: Name="Mary Major’s Magic Keyboard"
P: Phys=a0:b1:c2:d3:e4:f5
S: Sysfs=/devices/leaksysfs/0005:05AC:0267.0004/input/input20
U: Uniq=0a:1b:2c:3d:4e:5f
H: Handlers=sysrq kbd event7
B: EV=120013

I: Bus=0003 Vendor=046d Product=c52b Version=0111
N: Name="Logitech K400 0a:1b:2c:3d:4e:60"
U: Uniq=leakserial
N: Name="Major’s AirPods"
N: Name="Clavier de mary"
H: Handlers=mouse2 event9
'''

DETECTION = '''#!/bin/sh
echo "ENV: leakdebugline"
echo "(EV) Toshy env_context module sees this environment:"
printf "\\t\\t DISTRO_ID       = 'mint'\\n\\t\\t WINDOW_MGR      = 'kwin_wayland'\\n"
'''

XPROP = '''#!/bin/sh
case "$*" in
    "-root _NET_SUPPORTING_WM_CHECK") echo "_NET_SUPPORTING_WM_CHECK(WINDOW): window id # 0x40000a" ;;
    "-id 0x40000a _NET_WM_NAME WM_CLASS") echo '_NET_WM_NAME(UTF8_STRING) = "KWin"' ;;
    *) echo 'PULSE_COOKIE(STRING) = "leakcookie"' ;;
esac
'''

BUSCTL = '''#!/bin/sh
echo ':1.7 4242 leakowner leakowner :1.7 user@1000.service - -'
echo 'org.kde.KWin 4243 kwin_wayland leakowner :1.8 user@1000.service - -'
echo 'org.kde.polkit-kde-authentication-agent-1 4245 polkit leakowner'
echo 'org.mozilla.firefox.L2hvbWUvbW1ham9yLy5jb25maWcvbW96aWxsYS9maXJlZm94 4244 firefox leakowner'
echo 'org.example.Idle - - - (activatable) - -'
'''

SYSTEMCTL = '''#!/bin/sh
echo 'toshy-config.service loaded active running Leakdescription --with token'
echo 'plasma-kwin_wayland.service loaded failed failed KDE Window Manager'
'''


class _Dump:
    """A scratch folder with the script, its stand-ins and a planted system."""

    def __init__(self, user='mmajor', host='zanzi.bar+1', full_name='Mary Major'):
        self.user, self.host, self.full_name = user, host, full_name

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-env-dump-')
        self.home = os.path.join(self.root, 'homes', self.user)
        self.downloads = os.path.join(self.home, 'Downloads')
        self.runtime_dir = os.path.join(self.root, 'runtime')
        self.proc = os.path.join(self.root, 'proc')
        for folder in (self.downloads, self.runtime_dir):
            os.makedirs(folder)
        with open(SCRIPT_PATH, 'r', encoding='utf-8') as script_file:
            script = script_file.read()
        assert script.count('\nPROC_DIR=/proc\n') == 1
        self.script = self.write('scripts/toshy-env-dump.sh',
                                 script.replace('\nPROC_DIR=/proc\n', f"\nPROC_DIR='{self.proc}'\n"))
        self.write('scripts/bin/toshy-env.sh', DETECTION)
        self.write('proc/bus/input/devices', DEVICES)
        self.write('bin/xprop', XPROP)
        self.write('bin/xdpyinfo', "#!/bin/sh\necho 'name of display: leakdisplay:0'\n"
                                   "echo 'vendor string:    The X.Org Foundation'\n")
        self.write('bin/busctl', BUSCTL)
        self.write('bin/systemctl', SYSTEMCTL)
        self.write('bin/id', f"#!/bin/sh\necho '{self.user}'\n")
        self.write('bin/getent', f"#!/bin/sh\necho '{self.user}:x:1:1:{self.full_name},,,:/:/bin/sh'\n")
        self.write('bin/uname', f"#!/bin/sh\n[ \"$1\" = -n ] && echo '{self.host}' || echo 'Linux 6.1'\n")
        return self

    def __exit__(self, *_exc_info):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, name: str, text: str) -> str:
        file_path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as new_file:
            new_file.write(text)
        os.chmod(file_path, 0o755)
        return file_path

    def add_process(self, pid: int, name: str, *args, parent=1, uid=None):
        uid = os.geteuid() if uid is None else uid
        self.write(f'proc/{pid}/status', f'Name:\t{name}\nUmask:\t0022\nPPid:\t{parent}\n'
                                         f'Uid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t1\t1\t1\t1\n')
        self.write(f'proc/{pid}/cmdline', ''.join(arg + '\0' for arg in args))

    def run(self, answer='y', **variables):
        env = {'PATH': os.path.join(self.root, 'bin') + os.pathsep + os.environ['PATH'],
               'HOME': self.home, 'USER': self.user, 'HOSTNAME': self.host,
               'XDG_RUNTIME_DIR': self.runtime_dir, **variables}
        return subprocess.run([BASH, self.script], env=env, cwd=self.root, input=answer,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
                              universal_newlines=True)

    def files(self) -> 'dict[str, str]':
        """The text of each file in the one zip file, by its name without the folder."""
        zip_name, = os.listdir(self.downloads)
        with zipfile.ZipFile(os.path.join(self.downloads, zip_name)) as archive:
            return {os.path.basename(name): archive.read(name).decode('utf-8')
                    for name in archive.namelist() if not name.endswith('/')}


def test_private_data_stays_out_and_facts_are_in() -> bool:
    with _Dump() as dump:
        toshy_dir = f'{dump.home}/.config/toshy'
        tray_path = os.path.join(program_dir(toshy_dir), 'toshy_tray.py')
        dump.add_process(1, 'systemd', '/sbin/init', 'leakinit', parent=0, uid=0)
        dump.add_process(2, 'kthreadd', parent=0, uid=0)
        dump.add_process(31, 'kworker/leak', parent=2, uid=0)
        dump.add_process(200, 'ssh', 'ssh', 'leaklogin@leakserver')
        dump.add_process(201, 'editor', 'editor', f'{dump.home}/leakfile.txt')
        dump.add_process(202, 'kwin_wayland', '/usr/bin/kwin_wayland', '--xwayland',
                         '--wayland-fd', '7')
        dump.add_process(203, 'python3', f'{toshy_dir}/.venv/bin/python3', '-P',
                         tray_path)
        dump.add_process(204, 'bash', 'bash', '-c', f'LEAK=1 {tray_path}')
        dump.add_process(205, 'labwc', 'labwc', '-s', 'foot leakcommand')
        dump.add_process(206, 'sway', 'sway', '--config', '/etc/sway/config', '--', 'leakword')
        dump.add_process(207, 'gamescope', 'gamescope', '-W', '1280', 'leakgame')
        dump.add_process(208, 'xwaykeyz', 'xwaykeyz', '-w', '--api-token=leakoption')
        dump.add_process(210, 'gnome-session-i', 'gnome-session-inhibit', 'mpv', 'leakfilm')
        dump.add_process(211, 'sway', 'sway', '-c', '/home/leakother/sway.conf')
        dump.add_process(209, f'{dump.user}-job', 'x', uid=os.geteuid() + 7)
        result = dump.run(
            DISPLAY=':1', XDG_CURRENT_DESKTOP='KDE', XDG_SESSION_TYPE='wayland',
            KDE_SESSION_VERSION='6', WAYFIRE_CONFIG_FILE=f'{dump.home}/wayfire.ini',
            NEWDESK_SOCKET='/run/leaksocket', GITHUB_TOKEN='leaktoken',
            XDG_ACTIVATION_TOKEN='leakactivation', XDG_SESSION_COOKIE='leaksessioncookie',
            LC_PASSED='leaklocale', KDE_API='leakprefix',
            NOTES='first\nXDG_CURRENT_DESKTOP=leakline\nLEAKNAME=leaksecond',
            DESKTOP_SESSION='plasma\nleakmultiline')
        assert result.returncode == 0, result.stdout
        files = dump.files()
        whole = '\n'.join(files.values())

        private = ('leak', dump.user, dump.host, 'zanzi', 'mary', 'a0:b1', '0a:1b', dump.home)
        found = [text for text in private if text.lower() in whole.lower()]
        assert not found, found

        env_lines = files['environment_variables.txt'].splitlines()
        for line in ('XDG_CURRENT_DESKTOP=KDE', 'XDG_SESSION_TYPE=wayland', 'DISPLAY=:1',
                     'KDE_SESSION_VERSION=6', 'WAYFIRE_CONFIG_FILE=<home>/wayfire.ini',
                     'NEWDESK_SOCKET is set', 'GITHUB_TOKEN is set', 'NOTES is set'):
            assert line in env_lines, line
        assert files['process_list.txt'].splitlines()[1:] == [
            '1 0 root systemd',
            '200 1 this-user ssh',
            '201 1 this-user editor',
            '202 1 this-user kwin_wayland : /usr/bin/kwin_wayland --xwayland --wayland-fd 7',
            '203 1 this-user python3 : <home>/.config/toshy/.venv/bin/python3 -P '
            f'<home>/{os.path.relpath(tray_path, dump.home)}',
            '204 1 this-user bash',
            '205 1 this-user labwc : labwc -s <more not shown>',
            '206 1 this-user sway : sway --config /etc/sway/config <more not shown>',
            '207 1 this-user gamescope',
            '208 1 this-user xwaykeyz : xwaykeyz -w <more not shown>',
            '209 1 other <user>-job',
            '210 1 this-user gnome-session-i',
            '211 1 this-user sway : sway -c /home/<user>/sway.conf',
        ], files['process_list.txt']
        for name, text in (('input_devices.txt', '"<owner>’s Magic Keyboard"'),
                           ('input_devices.txt', '"Logitech K400 <address>"'),
                           ('input_devices.txt', '"<owner>’s AirPods"'),
                           ('input_devices.txt', '"Clavier de <user>"'),
                           ('input_devices.txt', 'H: Handlers=sysrq kbd event7'),
                           ('x11.txt', 'The X.Org Foundation'), ('x11.txt', '"KWin"'),
                           ('user_services.txt', 'plasma-kwin_wayland.service loaded failed failed'),
                           ('toshy_detection.txt', "WINDOW_MGR      = 'kwin_wayland'"),
                           ('README.txt', 'XDG_CURRENT_DESKTOP=KDE')):
            assert text in files[name], (name, files[name])
        assert files['session_bus_names.txt'].splitlines() == [
            'org.kde.KWin', 'org.kde.polkit-kde-authentication-agent-1',
            'org.mozilla.firefox.<long part not shown>']

        listed = {line[2:].split(':')[0] for line in files['README.txt'].splitlines()
                  if line.startswith('- ')}
        assert listed == set(files) - {'README.txt'}, listed
        assert os.listdir(dump.runtime_dir) == []
    return True


def test_common_and_special_names() -> bool:
    """A user named like a compositor does not garble the data; special characters are masked."""
    with _Dump(user='sway', host='pi', full_name='') as dump:
        dump.add_process(300, 'sway', '/usr/bin/sway', '-c', f'{dump.home}/sway.conf')
        dump.add_process(301, 'foot', 'foot')
        dump.add_process(302, 'pi', 'pi')
        assert dump.run(XDG_CURRENT_DESKTOP='sway').returncode == 0
        files = dump.files()
        assert 'XDG_CURRENT_DESKTOP=sway' in files['environment_variables.txt']
        assert files['process_list.txt'].splitlines()[1:] == [
            '300 1 this-user sway : /usr/bin/sway -c <home>/sway.conf',
            '301 1 this-user foot', '302 1 this-user pi']
    with _Dump(user='a.b*[c]$&|^', host='back\\slash(1)') as dump:
        dump.add_process(400, 'a.b*[c]$&|^ a.b*[c]$&|^', 'x')
        dump.add_process(401, 'aXbb', 'x')
        dump.add_process(402, 'back\\slash(1)', 'x')
        assert dump.run().returncode == 0
        assert dump.files()['process_list.txt'].splitlines()[1:] == [
            '400 1 this-user <user> <user>', '401 1 this-user aXbb', '402 1 this-user <host>']
    return True


def test_missing_tools_are_tolerated() -> bool:
    with _Dump() as dump:
        dump.add_process(500, 'niri', 'niri', '--session')
        for tool in ('xprop', 'xdpyinfo', 'busctl', 'systemctl', 'dbus-send'):
            dump.write(f'bin/{tool}', '#!/bin/sh\necho leakerror >&2\nexit 1\n')
        os.remove(os.path.join(dump.root, 'scripts', 'bin', 'toshy-env.sh'))
        result = dump.run(DISPLAY='leakhost:10', XDG_SESSION_TYPE='x11')
        assert result.returncode == 0, result.stdout
        files = dump.files()
        assert 'niri --session' in files['process_list.txt']
        assert 'gave no answer' in files['toshy_detection.txt']
        assert 'No answer' in files['session_bus_names.txt']
        assert 'leak' not in '\n'.join(files.values())
    return True


def test_no_zip_without_masking_or_consent() -> bool:
    with _Dump() as dump:
        assert dump.run(answer='n').returncode == 1
        dump.write('bin/sed', '#!/bin/sh\nexit 1\n')
        result = dump.run()
        assert result.returncode == 1 and 'no zip file was made' in result.stdout, result.stdout
        assert os.listdir(dump.downloads) == [] and os.listdir(dump.runtime_dir) == []
    return True


def main() -> int:
    tests = [test_func for name, test_func in sorted(globals().items())
             if name.startswith('test_') and callable(test_func)]
    passed = 0
    for test_func in tests:
        try:
            passed += bool(test_func())
            print(f'PASS  {test_func.__name__}')
        except Exception as test_err:
            print(f'FAIL  {test_func.__name__}: {test_err!r}')
    print(f'{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
