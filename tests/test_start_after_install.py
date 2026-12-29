#!/usr/bin/env python3
"""
tests/test_start_after_install.py

The start of Toshy at the end of an install on a system without systemd. The closings of all three
install commands are the real ones, in the scratch home of 'test_login_start_lines.py', with a
stand-in for the installed 'toshy-config-restart' that records its call and puts the processes of a
start into a scratch process list. The devices are scratch files too. No real command is called,
and no real process, device or session is looked at.

- Toshy is started when the devices can be used, also with "Autostart Toshy" off, and whatever
  change of permissions was recorded. Only a start that is seen to work takes the reboot banner away.
- Nothing is started or stopped over ssh (also with a display), on a text console, in a shell of
  another user's session, in Game Mode, when the devices are not usable, when Polo's helper waits
  for a login, or with systemd.
- A start that fails, takes too long or is interrupted leaves the install finished, and says so.
- What is started gets the environment of the user's shell.
- With the real 'toshy-config-restart' and a stand-in keymapper: Toshy outlives the installer, its
  terminal and a Ctrl+C there, and has nothing of the installer's open.
"""
__version__ = '20261228'

import os
import sys
import json
import time
import shlex
import signal

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_login_start_lines as lines    # noqa: E402
from test_config_start_background import RUNNING as SCRIPT_RUNNING, Scene as TerminalScene     # noqa: E402
from test_config_start_notice_script import alive     # noqa: E402

installer = lines.installer

COMMANDS = lines.COMMANDS
OLD_PID, NEW_PID = 9004242, 9004711
RUNNING = 'Toshy is running now, in the version just installed.'
NOT_USABLE = "Toshy was not started: the keymapper's input devices are not usable in this session"
NOT_READY = 'Toshy did not start, or is not ready yet.'
UNSUPPORTED = 'Toshy did not start: the keymapper does not support this session.'
NOT_FOUND = 'Toshy was started, but its keymapper was not found running.'
REPLACED = 'Toshy was started, but its keymapper stopped or was replaced.'
OLD_STAYED = 'Toshy was started, but the old version did not stop.'
NO_VIRTUAL = 'Toshy was started, but its virtual keyboard was not found.'
NO_KEYBOARD = 'Toshy was started, but its keymapper has no keyboard to remap.'
SEE_LOG = "See the messages above and the log 'config-start.log'."
TRY_AGAIN = "To try again, run 'toshy-config-restart'."
NO_REBOOT = 'Rebooting should not be necessary.'
BANNER = 'stand-in reboot banner'
ALL_TEXTS = lines.ALL_TEXTS + [
    RUNNING, NOT_USABLE, NOT_READY, UNSUPPORTED, NOT_FOUND, REPLACED, OLD_STAYED, NO_VIRTUAL,
    NO_KEYBOARD, SEE_LOG, TRY_AGAIN]

DESKTOP_ENVIRON = {'DISPLAY': ':0.0', 'HOME': '/a/home', 'PATH': '/users/own/bin:/usr/bin:/bin',
                    'USER': 'deckhand', 'PYTHONPATH': '/users/own/modules', 'EMPTY': ''}

# A power button has the 'kbd' handler too; the keymapper leaves it alone
DEVICES_LIST = """\
N: Name="AT Translated Set 2 keyboard"
H: Handlers=sysrq kbd leds event0

N: Name="Power Button"
H: Handlers=kbd event1

N: Name="A Mouse With a kbd in Its Name"
H: Handlers=mouse0 event2 js0

"""
VIRTUAL_DEVICE = """\
N: Name="XWayKeyz (virtual) Keyboard"
H: Handlers=sysrq kbd leds mouse3 event7

"""

RESTART_STANDIN = """\
#!{python} -I
import os, sys, json, time, shutil, signal
scratch = {scratch!r}
with open(scratch + '/calls', 'a') as calls_file:
    calls_file.write(json.dumps(dict(args=sys.argv[1:], environ=dict(os.environ), cwd=os.getcwd(),
        stdin=os.readlink('/proc/self/fd/0'))) + '\\n')
plan = json.load(open(scratch + '/plan.json'))
for pid in plan['ends']:
    shutil.rmtree(scratch + '/proc/' + str(pid))
for pid in plan['starts']:
    os.rename(scratch + '/staged/' + str(pid), scratch + '/proc/' + str(pid))
if plan['interrupts']:
    signal.signal(signal.SIGINT, lambda *args: None)
    os.kill(os.getppid(), signal.SIGINT)
time.sleep(plan['takes'])
sys.exit(plan['status'])
"""


class _StartScene(lines._Scene):
    def __init__(self, tmp_path, monkeypatch, capsys):
        super().__init__(tmp_path, monkeypatch, capsys)
        self.scratch = tmp_path
        self.devices = tmp_path / 'input'
        self.devices.mkdir()
        self.uinput = tmp_path / 'uinput'
        for device_path in (self.uinput, self.devices / 'event0', self.devices / 'event1',
                            self.devices / 'event2'):
            device_path.write_text('')
        self.devices_list = tmp_path / 'devices'
        self.devices_list.write_text(DEVICES_LIST + VIRTUAL_DEVICE)
        self.home_bin = self.home / '.local' / 'bin'
        self.home_bin.mkdir(parents=True)
        self.command = self.home_bin / 'toshy-config-restart'
        self.command.write_text(RESTART_STANDIN.format(python=sys.executable, scratch=str(tmp_path)))
        self.command.chmod(0o755)
        self.waited, self.tray_starts, self.marker_calls = [], [], []
        self.stand_ins = {
            'original_environ_items': tuple(DESKTOP_ENVIRON.items()),
            'home_local_bin': str(self.home_bin), 'uinput_dev_path': str(self.uinput),
            'input_dev_dir': str(self.devices), 'input_devices_list_path': str(self.devices_list),
            'config_service_watch_sleep': self.waited.append,
            'show_reboot_prompt': lambda: print(BANNER),
            'create_reboot_marker': lambda: self.marker_calls.append('create'),
            'remove_reboot_marker': lambda: self.marker_calls.append('remove'),
            'start_tray_icon': lambda: bool(self.tray_starts.append(len(self.calls()))),
        }
        self.plan()
        self.stage_keymapper()

    def plan(self, status=0, ends=(), starts=(NEW_PID,), takes=0, interrupts=False):
        (self.scratch / 'plan.json').write_text(json.dumps(dict(
            status=status, ends=list(ends), starts=list(starts), takes=takes, interrupts=interrupts)))

    def stage_keymapper(self, pid=NEW_PID, holds=('uinput', 'input/event0', 'input/event2')):
        """The process that the stand-in command starts, with what it has open"""
        proc_root, self.proc_root = self.proc_root, self.scratch / 'staged'
        lines._add_keymapper(self, pid)
        fd_dir = self.proc_root / str(pid) / 'fd'
        fd_dir.mkdir()
        for fd_number, name in enumerate(holds, start=3):
            (fd_dir / str(fd_number)).symlink_to(self.scratch / name)
        (fd_dir / '1').symlink_to(self.home / '.local/state/toshy/config-start.log')
        self.proc_root = proc_root

    def environ(self, **changes):
        self.stand_ins['original_environ_items'] = tuple(dict(DESKTOP_ENVIRON, **changes).items())

    def parents(self, *uids):
        """Processes above this one, nearest first, ending at process 1"""
        pids = [os.getpid()] + [9001000 - number for number in range(len(uids))] + [1]
        own_status = self.proc_root / str(os.getpid()) / 'status'
        own_status.write_text(own_status.read_text() + f'PPid:\t{pids[1]}\n')
        for pid, parent_pid, uid in zip(pids[1:], pids[2:] + [0], uids + (0,)):
            self.add_process(pid, 'a-program', uid=uid)
            status_path = self.proc_root / str(pid) / 'status'
            status_path.write_text(status_path.read_text() + f'PPid:\t{parent_pid}\n')

    def calls(self):
        calls_path = self.scratch / 'calls'
        return ([json.loads(line) for line in calls_path.read_text().splitlines()]
                if calls_path.exists() else [])

    def close(self, *args, **options):
        """closing(), with the whole output kept in 'output'"""
        real_readouterr = self.capsys.readouterr
        captured = []

        def readouterr():
            captured.append(real_readouterr())
            return captured[-1]
        self.monkeypatch.setattr(self.capsys, 'readouterr', readouterr)
        try:
            return self.closing(*args, **options)
        finally:
            self.monkeypatch.setattr(self.capsys, 'readouterr', real_readouterr)
            self.output = captured[-1].out


@pytest.fixture
def scene(tmp_path, monkeypatch, capsys):
    handler = signal.getsignal(signal.SIGINT)
    yield _StartScene(tmp_path, monkeypatch, capsys)
    assert signal.getsignal(signal.SIGINT) is handler


def _assert_says(closing_text, *expected):
    found = [text for text in ALL_TEXTS if text in closing_text]
    assert found == [text for text in ALL_TEXTS if text in expected], closing_text


def _assert_nothing_started(scene):
    assert scene.calls() == [] and '§  Starting Toshy...' not in scene.output, scene.output


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('preference, login_text', [
    ('True', lines.IF_ENTRIES_RUN), ('False', lines.SWITCHED_OFF)])
def test_started_and_seen_to_work(scene, command_name, preference, login_text):
    scene.store_preference(preference)
    lines._add_keymapper(scene, OLD_PID)
    scene.plan(ends=[OLD_PID])
    _assert_says(scene.close(command_name), login_text, RUNNING)
    assert len(scene.calls()) == 1 and scene.calls()[0]['args'] == []
    assert sum(scene.waited) == installer.keymapper_watch_secs
    assert BANNER not in scene.output and scene.marker_calls == []
    assert scene.tray_starts == [1]     # after the start of the keymapper
    assert (NO_REBOOT in scene.output) == (command_name != 'install-user-files')


def test_the_command_runs_as_from_the_users_shell(scene):
    scene.monkeypatch.setenv('CFLAGS', '-I/set/by/the/installer')
    scene.monkeypatch.chdir(scene.scratch)
    scene.close()
    call = scene.calls()[0]
    # Python adds LC_CTYPE when it finds the C locale
    call['environ'].pop('LC_CTYPE', None)
    assert call['environ'] == DESKTOP_ENVIRON
    assert call['cwd'] == str(scene.home) and call['stdin'] == '/dev/null'


@pytest.mark.parametrize('command_name', ['install', 'nix-install'])
@pytest.mark.parametrize('due', [
    dict(reasons=['group']), dict(reasons=['udev', 'group', 'udev']), dict(marker=True)])
def test_a_start_that_works_takes_the_banner_away(scene, command_name, due):
    _assert_says(scene.close(command_name, **due), lines.IF_ENTRIES_RUN, RUNNING)
    assert BANNER not in scene.output and 'MUST reboot' not in scene.output
    assert NO_REBOOT in scene.output and scene.marker_calls == ['remove']


def test_what_a_new_login_cures_stays_as_a_note(scene):
    closing_text = scene.close(reasons=['path', 'group', 'cinnamon'])
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, RUNNING)
    assert BANNER not in scene.output and 'MUST reboot' not in scene.output
    assert "NOTE: '~/.local/bin' is not in PATH" in closing_text and 'NOTE: The Cinnamon' in closing_text


def test_user_files_do_not_ask_for_the_group_when_it_works(scene):
    _assert_says(scene.close('install-user-files', group_warned=True), lines.IF_ENTRIES_RUN, RUNNING)
    assert 'before Toshy can work' not in scene.output and scene.tray_starts == [1]


@pytest.mark.parametrize('old_runs', [False, True])
@pytest.mark.parametrize('due', [
    dict(reasons=['group']), dict(marker=True), dict(),
    dict(command_name='install-user-files', group_warned=True)])
@pytest.mark.parametrize('closed', ['uinput', 'every event device', 'uinput missing'])
def test_devices_not_usable(scene, closed, due, old_runs):
    if closed == 'uinput missing':
        scene.uinput.unlink()
    else:
        paths = [scene.uinput] if closed == 'uinput' else list(scene.devices.iterdir())
        refused = {str(path) for path in paths}
        real_access = os.access
        scene.monkeypatch.setattr(os, 'access', lambda path, *args, **options:
            str(path) not in refused and real_access(path, *args, **options))
    old_texts = []
    if old_runs:
        lines._add_keymapper(scene, OLD_PID)
        old_texts = [lines.OLD_RUNS]
    closing_text = scene.close(**due)
    _assert_nothing_started(scene)
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, NOT_USABLE, *old_texts,
                    lines.SWITCH_LATER if old_runs else lines.START_LATER)
    assert (BANNER in scene.output) == (due.get('reasons') is not None or 'marker' in due)
    assert NO_REBOOT not in scene.output and 'remove' not in scene.marker_calls


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('place', ['ssh', 'ssh -X', 'mosh', 'console', 'su', 'su as root', 'gamescope'])
@pytest.mark.parametrize('old_runs', [False, True])
def test_not_in_the_users_own_desktop_session(scene, command_name, place, old_runs):
    own_uid = os.getuid()
    if place == 'ssh':
        scene.environ(DISPLAY='', SSH_CONNECTION='192.0.2.7 50022 192.0.2.9 22')
    elif place == 'ssh -X':
        scene.environ(DISPLAY='localhost:10.0', SSH_CLIENT='192.0.2.7 50022 22')
    elif place == 'mosh':
        scene.environ(DISPLAY=' ', WAYLAND_DISPLAY='', SSH_TTY='/dev/pts/3')
    elif place == 'console':
        scene.environ(DISPLAY='')
    elif place == 'su':
        scene.parents(own_uid, 0, own_uid + 7, own_uid + 7, 0)
    elif place == 'su as root':
        scene.parents(0, 0, own_uid, own_uid + 1)
    else:
        scene.stand_ins['env_ctx'] = installer.env_ctx.replace(
            DISTRO_ID='antix', DESKTOP_ENV='gamescope', WINDOW_MGR='gamescope')
    if old_runs:
        lines._add_keymapper(scene, OLD_PID)
    closing_text = scene.close(command_name)
    _assert_nothing_started(scene)
    _assert_says(closing_text, lines.IF_ENTRIES_RUN,
                    *([lines.OLD_RUNS, lines.SWITCH_THERE] if old_runs else [lines.START_THERE]))


def test_the_banner_stays_where_nothing_could_be_checked(scene):
    scene.environ(DISPLAY='', SSH_CONNECTION='192.0.2.7 50022 192.0.2.9 22')
    closing_text = scene.close(reasons=['group'])
    _assert_nothing_started(scene)
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, lines.START_LATER)
    assert BANNER in scene.output and scene.marker_calls == ['create']


def test_own_terminal_below_root_programs(scene):
    scene.parents(os.getuid(), os.getuid(), 0, os.getuid(), 0)
    _assert_says(scene.close(), lines.IF_ENTRIES_RUN, RUNNING)


def test_the_helper_of_polo_waits_for_a_login(scene):
    lines._add_keymapper(scene, OLD_PID)
    closing_text = scene.close(reasons=['group'], polo_relogin=True)
    _assert_nothing_started(scene)
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, lines.OLD_RUNS, lines.SWITCH_LATER)
    assert BANNER in scene.output


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('init_system', ['systemd', None, ''])
def test_nothing_with_systemd_or_an_unknown_init_system(scene, command_name, init_system):
    _assert_says(scene.close(command_name, init_system=init_system))
    _assert_nothing_started(scene)


FAILED_STARTS = {
    'status 1':         (dict(status=1, starts=[], ends=[OLD_PID]), NOT_READY),
    'not ready yet':    (dict(status=1, ends=[OLD_PID]), NOT_READY),
    'nothing stopped':  (dict(status=1, starts=[]), NOT_READY),
    'too slow':         (dict(takes=30, starts=[], ends=[OLD_PID]), NOT_READY),
    'interrupted':      (dict(takes=0.2, status=130, interrupts=True, ends=[OLD_PID]), NOT_READY),
    'unsupported':      (dict(status=78, starts=[], ends=[OLD_PID]), UNSUPPORTED),
    'gone at once':     (dict(starts=[], ends=[OLD_PID]), NOT_FOUND),
    'old one stays':    (dict(), OLD_STAYED),
}


@pytest.mark.parametrize('command_name', COMMANDS)
@pytest.mark.parametrize('case', FAILED_STARTS)
def test_failed_starts(scene, case, command_name):
    """The banner stays when it is due, the install counts as finished, and the old version is said
    to run only when it does"""
    plan, problem = FAILED_STARTS[case]
    scene.stand_ins['config_restart_timeout_s'] = 1.5 if case == 'too slow' else 60
    lines._add_keymapper(scene, OLD_PID)
    scene.plan(**plan)
    closing_text = scene.close(command_name, reasons=['group'])
    assert len(scene.calls()) == 1
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, problem, SEE_LOG,
                    *([] if case == 'unsupported' else [TRY_AGAIN]),
                    *([lines.OLD_RUNS] if OLD_PID not in plan.get('ends', ()) else []))
    if command_name != 'install-user-files':
        assert 'Toshy install complete.' in scene.output and NO_REBOOT not in scene.output
        assert BANNER in scene.output and scene.marker_calls == ['create']


@pytest.mark.parametrize('broken', ['missing', 'not executable'])
def test_command_that_cannot_run(scene, broken):
    if broken == 'missing':
        scene.command.unlink()
    else:
        scene.command.chmod(0o644)
    lines._add_keymapper(scene, OLD_PID)
    _assert_says(scene.close(), lines.IF_ENTRIES_RUN, lines.OLD_RUNS, NOT_READY, SEE_LOG, TRY_AGAIN)
    assert BANNER not in scene.output and NO_REBOOT not in scene.output


@pytest.mark.parametrize('later', ['ends', 'replaced'])
def test_keymapper_that_does_not_stay(scene, later):
    def watch(secs):
        scene.waited.append(secs)
        if len(scene.waited) == 3:
            (scene.proc_root / str(NEW_PID)).rename(scene.scratch / 'ended')
            if later == 'replaced':
                lines._add_keymapper(scene, NEW_PID + 40)
    scene.stand_ins['config_service_watch_sleep'] = watch
    _assert_says(scene.close(marker=True), lines.IF_ENTRIES_RUN, REPLACED, SEE_LOG, TRY_AGAIN)
    assert BANNER in scene.output and 'remove' not in scene.marker_calls and len(scene.waited) == 3


@pytest.mark.parametrize('second_ends', [True, False])
def test_second_new_keymapper_process(scene, second_ends):
    """One that is there only at the first look is a program the keymapper is just starting"""
    scene.stage_keymapper(NEW_PID + 9)
    scene.plan(starts=[NEW_PID, NEW_PID + 9])

    def watch(_secs):
        second = scene.proc_root / str(NEW_PID + 9)
        if second_ends and second.exists():
            second.rename(scene.scratch / 'ended')
    scene.stand_ins['config_service_watch_sleep'] = watch
    closing_text = scene.close(reasons=['group'])
    assert (RUNNING in closing_text) == second_ends == (BANNER not in scene.output)
    assert ('but more than one keymapper is running.' in closing_text) != second_ends


@pytest.mark.parametrize('holds, devices_text, problem', [
    # Ready, but without a keyboard: none is there, or only others can be opened
    (['uinput'], DEVICES_LIST + VIRTUAL_DEVICE, NO_KEYBOARD),
    (['uinput', 'input/event2', 'input/event7'], DEVICES_LIST + VIRTUAL_DEVICE, NO_KEYBOARD),
    # The virtual keyboard in the list is another process's
    (['input/event0', 'input/event2'], DEVICES_LIST + VIRTUAL_DEVICE, NO_VIRTUAL),
    (['uinput', 'input/event0'], DEVICES_LIST, NO_VIRTUAL),
    ([], DEVICES_LIST + VIRTUAL_DEVICE, NO_VIRTUAL)])
def test_ready_is_not_enough(scene, holds, devices_text, problem):
    (scene.scratch / 'staged' / str(NEW_PID)).rename(scene.scratch / 'unused')
    scene.stage_keymapper(holds=holds)
    scene.devices_list.write_text(devices_text)
    _assert_says(scene.close(reasons=['group']), lines.IF_ENTRIES_RUN, problem, SEE_LOG, TRY_AGAIN)
    assert BANNER in scene.output and scene.marker_calls == ['create']


def test_unreadable_list_of_devices(scene):
    scene.devices_list.unlink()
    closing_text = scene.close(reasons=['group'])
    assert 'could not be read (No such file or directory)' in closing_text and BANNER in scene.output


def test_module_that_is_not_loaded_at_boot(scene):
    real_settings = installer.InstallerSettings

    def settings():
        cnfg = real_settings()
        cnfg.uinput_loads_at_boot = False
        return cnfg
    scene.stand_ins['InstallerSettings'] = settings
    closing_text = scene.close(reasons=['group'])
    _assert_says(closing_text, lines.IF_ENTRIES_RUN, RUNNING)
    assert "The 'uinput' kernel module could not be set to load at boot." in closing_text


INSTALLER_END = """\
import os, sys, time
sys.path.insert(0, {repo!r})
import setup_toshy as installer
lock_file = open('installer.lock', 'w')
os.set_inheritable(lock_file.fileno(), True)
print('exit status', installer.run_config_restart(), 'of the command')
print('the installer goes on')
"""


@pytest.mark.parametrize('ending', ['ready', 'ctrl-c'])
def test_toshy_outlives_the_installer_and_its_terminal(tmp_path, ending):
    # Not ready for long with the second plan: Ctrl+C ends the wait
    scene = TerminalScene(tmp_path / 'scene', {'write': True} if ending == 'ready' else {'exit_after': 25})
    try:
        program = tmp_path / 'installer-end.py'
        program.write_text(INSTALLER_END.format(repo=REPO_DIR))
        scene.terminal.type(f'{shlex.quote(sys.executable)} -B {shlex.quote(str(program))}\n')
        if ending == 'ready':
            scene.terminal.wait_for('exit status 0 of the command')
            assert SCRIPT_RUNNING in scene.terminal.shown
        else:
            scene.wait_for(scene.started, 'keymapper start')
            time.sleep(0.5)
            scene.terminal.type('\x03')
            scene.terminal.wait_for('exit status (130|None) of the command')
        scene.terminal.wait_for('the installer goes on')
        pid = scene.started()['pid']
        assert os.getsid(pid) == pid
        open_files = []
        for name in os.listdir(f'/proc/{pid}/fd'):
            try:
                open_files.append(os.readlink(f'/proc/{pid}/fd/{name}'))
            except FileNotFoundError:
                pass                    # closed since the listing: the keymapper is running
        assert open_files
        assert not [path for path in open_files if 'installer.lock' in path or 'pts' in path], open_files
        scene.terminal.close()
        time.sleep(1)
        assert alive(pid), scene.report()
    finally:
        scene.finish()


# End of file #
