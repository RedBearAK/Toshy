#!/usr/bin/env python3
"""
tests/test_update_keeps_autostart_off.py

An update leaves "Autostart Toshy" switched off for a user who switched it off, and starts the
services for the running session all the same. The installer runs 'toshy-systemd-setup.sh' with
'--keep-autostart-off'; run by hand, without it, the script enables the services as always.

The real setup and remove scripts run in a scratch home with a stand-in 'systemctl' that keeps
the enabled units in a folder of its own and answers 'is-enabled' as systemd does: on standard
output 'enabled', 'disabled', 'linked' or 'masked', and for a unit that is not there 'not-found'
(new systemd) or only an error line (old systemd).
"""
__version__ = '20261228'

import os
import sys
import types
import shutil
import builtins
import tempfile
import subprocess

import pytest

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir, program_dir     # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-keep-autostart-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

CONFIG = 'toshy-config.service'
SESSMON = 'toshy-session-monitor.service'
UNITS = ['toshy-cosmic-dbus.service', 'toshy-polo-dbus.service', 'toshy-kwin-dbus.service',
         'toshy-wlroots-dbus.service', CONFIG, SESSMON]
STAYS_OFF_LINE = ("'Autostart Toshy' stays switched off, as it was. To switch it on, run "
                  "'toshy-services-enable' or use the tray icon menu.")

SYSTEMCTL = r'''#!/bin/sh
root='{root}'
[ "$1" = '--user' ] && shift
[ "$1" = '--quiet' ] && shift
verb="$1"
[ $# -gt 0 ] && shift
[ "$1" = '--no-block' ] && shift
unit="$1"
echo "$verb $unit" >> "$root/calls.log"
state_path="$root/unit-states/$unit"
case "$verb" in
    reenable)   echo enabled > "$state_path" ;;
    disable)    rm -f "$state_path" ;;
    is-enabled)
        if [ ! -e "$root/home/.config/systemd/user/$unit" ]; then
            if [ -e "$root/old-systemd" ]; then
                echo "Failed to get unit file state for $unit: No such file or directory" >&2
                exit 1
            fi
            echo not-found
            exit 4
        fi
        state=disabled
        [ -e "$state_path" ] && read -r state < "$state_path"
        echo "$state"
        [ "$state" = enabled ] ;;
esac
'''


class ScratchInstall:
    """A scratch home with Toshy's folder, and the units an earlier install left there."""

    def __init__(self, root, unit_states, old_systemd=False):
        """'unit_states' gives the state of each unit that is there: {unit: state}."""
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.user_units = os.path.join(self.home, '.config', 'systemd', 'user')
        self.states = os.path.join(self.root, 'unit-states')
        own_bin = os.path.join(self.root, 'bin')
        local_bin = os.path.join(self.home, '.local', 'bin')
        for folder in (self.user_units, self.states, own_bin, local_bin):
            os.makedirs(folder)
        program = make_program_dir(os.path.join(self.home, '.config', 'toshy'))
        for name in ('systemd-user-service-units', 'desktop-files'):
            shutil.copytree(os.path.join(SHIPPED_DIR, name), os.path.join(program, name))
        self.script = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-systemd-setup.sh')
        os.symlink(os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-systemd-remove.sh'),
                   os.path.join(local_bin, 'toshy-systemd-remove'))
        for name, text in (('systemctl', SYSTEMCTL.replace('{root}', self.root)),
                           ('sleep', '#!/bin/sh\nexit 0\n')):
            with open(os.path.join(own_bin, name), 'w', encoding='utf-8') as tool_file:
                tool_file.write(text)
            os.chmod(os.path.join(own_bin, name), 0o755)
        if old_systemd:
            open(os.path.join(self.root, 'old-systemd'), 'w').close()
        for unit, state in unit_states.items():
            with open(os.path.join(self.user_units, unit), 'w', encoding='utf-8') as unit_file:
                unit_file.write('[Unit]\nDescription=from an earlier install\n')
            if state != 'disabled':
                with open(os.path.join(self.states, unit), 'w', encoding='utf-8') as state_file:
                    state_file.write(state + '\n')
        self.env = {'PATH': f'{own_bin}:/usr/bin:/bin', 'HOME': self.home, 'USER': 'toshytester',
                    'LANG': 'C.UTF-8', 'DBUS_SESSION_BUS_ADDRESS': f'unix:path={self.root}/no-bus'}

    def set_up(self, *options):
        """Run the setup script; returns what it printed and the units it started."""
        log_path = os.path.join(self.root, 'calls.log')
        if os.path.exists(log_path):
            os.unlink(log_path)
        result = subprocess.run(['/bin/bash', self.script, *options], env=self.env, cwd=self.root,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=60)
        assert result.returncode == 0, (result.stdout, result.stderr)
        with open(log_path, encoding='utf-8') as log_file:
            calls = [line.split() for line in log_file]
        for unit in UNITS:
            assert os.path.isfile(os.path.join(self.user_units, unit)), unit
        return result.stdout, [call[1] for call in calls if call[0] == 'start']

    def give_session_look(self, text):
        """Install a stand-in for the script that looks whether the session is ready."""
        folder = os.path.join(program_dir(os.path.join(self.home, '.config', 'toshy')), 'scripts')
        os.makedirs(folder, exist_ok=True)
        look_path = os.path.join(folder, 'tshysvc-session-env')
        with open(look_path, 'w', encoding='utf-8') as look_file:
            look_file.write('#!/bin/sh\n' + text)
        os.chmod(look_path, 0o755)

    def enabled(self):
        return sorted(os.listdir(self.states))


ALL_OFF = dict.fromkeys(UNITS, 'disabled')
ALL_ON = dict.fromkeys(UNITS, 'enabled')


def test_an_update_keeps_autostart_off_and_starts_the_services(tmp_path):
    install = ScratchInstall(tmp_path, ALL_OFF)
    # A second update finds what the first one left
    for _ in range(2):
        printed, started = install.set_up('--keep-autostart-off')
        assert install.enabled() == []
        assert started == UNITS
        assert printed.splitlines().count(STAYS_OFF_LINE) == 1, printed


def test_game_mode_promises_no_start_at_the_next_login(tmp_path):
    install = ScratchInstall(tmp_path, ALL_OFF)
    install.give_session_look('exit 80\n')
    printed, _ = install.set_up('--keep-autostart-off')
    assert "('Game Mode')" in printed and STAYS_OFF_LINE in printed
    assert 'next login' not in printed, printed


@pytest.mark.parametrize('unit_states, command', [
    (ALL_OFF, "'toshy-services-start'"), (ALL_ON, "'toshy-systemd-setup' again")], ids=['off', 'on'])
def test_an_interrupt_names_a_command_that_keeps_the_setting(tmp_path, unit_states, command):
    install = ScratchInstall(tmp_path, unit_states)
    # The look's parent is 'timeout', and that one's parent is the setup script
    install.give_session_look('kill -INT "$(ps -o ppid= -p "$PPID" | tr -d " ")"\n'
                              'exec /usr/bin/sleep 5\n')
    result = subprocess.run(['/bin/bash', install.script, '--keep-autostart-off'],
                            env=install.env, cwd=install.root, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 130, (result.stdout, result.stderr)
    assert f"were not started (run {command})." in result.stdout, result.stdout


def test_the_script_run_by_hand_enables(tmp_path):
    install = ScratchInstall(tmp_path, ALL_OFF)
    printed, started = install.set_up()
    assert install.enabled() == sorted(UNITS) and started == UNITS
    assert STAYS_OFF_LINE not in printed


@pytest.mark.parametrize('old_systemd', [False, True])
@pytest.mark.parametrize('unit_states', [
    {},                                                     # a first install
    ALL_ON,
    {CONFIG: 'disabled'},                                   # the removal stopped halfway
    {SESSMON: 'disabled', 'toshy-kwin-dbus.service': 'disabled'},
    {**ALL_OFF, SESSMON: 'enabled'},
    {**ALL_OFF, CONFIG: 'enabled'},
    {**ALL_OFF, CONFIG: 'linked'},
    {**ALL_OFF, SESSMON: 'masked'},
], ids=['first-install', 'all-on', 'config-alone', 'monitor-without-config', 'monitor-on',
        'config-on', 'config-linked', 'monitor-masked'])
def test_anything_but_both_units_switched_off_enables(tmp_path, unit_states, old_systemd):
    install = ScratchInstall(tmp_path, unit_states, old_systemd)
    printed, started = install.set_up('--keep-autostart-off')
    assert install.enabled() == sorted(UNITS) and started == UNITS
    assert STAYS_OFF_LINE not in printed


@pytest.mark.parametrize('unit_states', [
    {}, ALL_ON, ALL_OFF, {CONFIG: 'disabled'}, {**ALL_OFF, SESSMON: 'enabled'}, {**ALL_OFF, CONFIG: 'masked'},
    {**ALL_ON, CONFIG: 'disabled', SESSMON: 'disabled'},
], ids=['first-install', 'all-on', 'all-off', 'config-alone', 'monitor-on', 'config-masked', 'the-two-off'])
def test_the_installer_and_the_script_agree_on_off(tmp_path, monkeypatch, unit_states):
    """The installer asks before the script runs, for what depends on the answer (Cutefish's keyboard mode)."""
    install = ScratchInstall(tmp_path, unit_states)
    monkeypatch.setenv('PATH', install.env['PATH'])
    monkeypatch.setattr(installer, 'home_dir', install.home)
    monkeypatch.setattr(installer, 'systemd_services_in_use', lambda: True)
    is_off = installer.autostart_is_switched_off()
    printed, _started = install.set_up('--keep-autostart-off')
    assert is_off == (STAYS_OFF_LINE in printed), printed
    assert is_off == ({unit_states.get(CONFIG), unit_states.get(SESSMON)} == {'disabled'})


def test_without_an_answer_units_or_systemd_the_installer_knows_too(tmp_path, monkeypatch):
    install = ScratchInstall(tmp_path, ALL_OFF)
    monkeypatch.setattr(installer, 'home_dir', install.home)
    monkeypatch.setenv('PATH', str(tmp_path / 'nothing-here'))
    monkeypatch.setattr(installer, 'systemd_services_in_use', lambda: True)
    assert installer.autostart_is_switched_off() is False
    # Units of the same names that are not the ones an earlier install left in the user's folder
    monkeypatch.setenv('PATH', install.env['PATH'])
    with open(tmp_path / 'bin' / 'systemctl', 'w', encoding='utf-8') as tool_file:
        tool_file.write('#!/bin/sh\necho disabled\nexit 1\n')
    assert installer.autostart_is_switched_off() is True
    os.unlink(os.path.join(install.user_units, SESSMON))
    assert installer.autostart_is_switched_off() is False
    monkeypatch.setattr(installer, 'systemd_services_in_use', lambda: False)
    for stored in (True, False, True):
        monkeypatch.setattr(installer, 'cnfg', types.SimpleNamespace(nonsystemd_autostart_off=stored), raising=False)
        assert installer.autostart_is_switched_off() is stored


def test_the_installer_asks_to_keep_autostart_off(monkeypatch, tmp_path):
    commands = []
    monkeypatch.setattr(installer, 'cnfg', types.SimpleNamespace(
        separator='', toshy_dir_path=str(tmp_path)), raising=False)
    monkeypatch.setattr(installer, 'systemd_services_in_use', lambda: True)
    monkeypatch.setattr(installer, 'show_task_completed_msg', lambda: None)
    monkeypatch.setattr(installer.subprocess, 'run', lambda cmd_lst, **_: commands.append(cmd_lst))
    installer.setup_systemd_services()
    assert len(commands) == 1 and commands[0][1:] == ['--keep-autostart-off'], commands
    assert os.path.basename(commands[0][0]) == 'toshy-systemd-setup.sh', commands


# End of file #
