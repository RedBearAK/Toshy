#!/usr/bin/env python3
"""
tests/test_reboot_decision.py

Checks how 'setup_toshy.py' closes "install" and "nix-install"
(finish_install_with_reboot_check()): the check that Toshy works in this session, whether to
show the reboot banner, and what the closing lines say.

The libinput disable-while-typing quirk is no reason for the banner: when this run installed
it, the closing lines carry a short notice instead, shown when the udev database lists a
touchpad or cannot be read, and left out when it lists none. A quirk that was already there
gives no notice.

Where the run set up the systemd services, the check runs on every closing, with or without a
recorded reason: the devices are usable now, the systemd user manager has the session's
display variable, the config service is active, stays active through the watch and keeps its
NRestarts count, and at the end of the watch the keymapper's virtual keyboard is listed.

A reason for the banner (group membership, a failed udev reload, '~/.local/bin' missing from
PATH, the Cinnamon applet, the Polo helper, the marker of an earlier run) prints its own
line(s) under it. A passed check clears the permission reasons; the PATH and Cinnamon reasons
stay as notes without a banner. A failed check keeps the banner when a reason was recorded,
with a line naming what failed (and, for a failing config service, the commands that show
why); with no reason it shows no banner but a warning naming what failed and what to do.
Without systemd there is no check, and the reasons alone decide.

Stand-ins: a fake 'subprocess' namespace answers 'systemctl --user' and 'udevadm' from a
script per case and records 'Popen' (the tray start); scratch files with chosen modes stand
for '/dev/uinput' and '/dev/input', and a scratch text for '/proc/bus/input/devices'; the
watch's sleep records its steps and never sleeps. Source checks hold the notice at every
closing site of the commands that install the quirk, the watch length against the unit file
and the service scripts, and the virtual keyboard's name against the vendored keymapper.

The installer is imported through 'test_runtime_link_state.py'.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261228'

import io
import ast
import glob
import os
import sys
import types
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases
from tests.installer_names import whole_installer     # noqa: E402

installer = whole_installer(link_cases.installer)

RC_REMINDER_MARK = 'RC FILES REMINDER STAND-IN'
BANNER_MARK = 'REBOOT BANNER STAND-IN'
PERMISSIONS_LINE = 'ALERT: Permissions changed. You MUST reboot for Toshy to work.'
NOTICE_FIRST = "NOTE: The touchpad's disable-while-typing fix for Toshy's virtual"
NOTICE_SECOND = 'keyboard takes effect after you log out and back in once (or reboot).'
WORKS_NOW = 'Keyboard remapping works now.'
COMPLETED_LINE = '>> Task completed successfully <<'
VERIFIED_LINE = 'Verified in this session: the input devices are usable now, and the Toshy'
NO_REBOOT_LINE = 'Rebooting should not be necessary.'
FAILED_LINE_START = 'Not confirmed in this session: '
WARNING_LINE = 'WARNING: Could not confirm that Toshy works in this session.'
SERVICE_ADVICE = "Run 'toshy-services-log' to see the config service's output, or"
SERVICE_ADVICE_SECOND = "'toshy-debug' to run the keymapper in this terminal with verbose output."
SESSION_ADVICE = 'Log out and back in (or reboot). If Toshy does not work after that,'
RUNNING_AS_ROOT = os.geteuid() == 0


# Samples of 'udevadm info --export-db' (blocks separated by a blank line).

UDEV_KEYBOARD = (
    'P: /devices/platform/i8042/serio0/input/input3\n'
    'M: input3\n'
    'E: DEVPATH=/devices/platform/i8042/serio0/input/input3\n'
    'E: NAME="AT Translated Set 2 keyboard"\n'
    'E: SUBSYSTEM=input\n'
    'E: ID_INPUT=1\n'
    'E: ID_INPUT_KEY=1\n'
    'E: ID_INPUT_KEYBOARD=1\n'
)
UDEV_MOUSE = (
    'P: /devices/pci0000:00/0000:00:14.0/usb1/1-2/1-2:1.0/0003:046D:C077.0002/input/input7\n'
    'N: input/event7\n'
    'E: NAME="Logitech USB Optical Mouse"\n'
    'E: SUBSYSTEM=input\n'
    'E: ID_INPUT=1\n'
    'E: ID_INPUT_MOUSE=1\n'
)
UDEV_TOUCHPAD = (
    'P: /devices/platform/i8042/serio1/input/input5/event5\n'
    'N: input/event5\n'
    'E: NAME="SynPS/2 Synaptics TouchPad"\n'
    'E: SUBSYSTEM=input\n'
    'E: ID_INPUT=1\n'
    'E: ID_INPUT_TOUCHPAD=1\n'
    'E: ID_INTEGRATION=internal\n'
)
UDEV_TABLET = (
    'P: /devices/virtual/input/input11\n'
    'E: NAME="QEMU USB Tablet"\n'
    'E: SUBSYSTEM=input\n'
    'E: ID_INPUT=1\n'
    'E: ID_INPUT_TABLET=1\n'
    'E: ID_INPUT_TOUCHPAD=0\n'
)
UDEV_SOUND = (
    'P: /devices/pci0000:00/0000:00:1b.0/sound/card0\n'
    'E: SUBSYSTEM=sound\n'
    'E: ID_INPUT_TOUCHPAD=1\n'      # not an input device: must not count
)
UDEV_BLOCK = (
    'P: /devices/pci0000:00/0000:00:1f.2/ata1/host0/target0:0:0/0:0:0:0/block/sda\n'
    'N: sda\n'
    'E: SUBSYSTEM=block\n'
    'E: ID_TYPE=disk\n'
)

UDEV_WITH_TOUCHPAD = '\n'.join([UDEV_KEYBOARD, UDEV_TOUCHPAD, UDEV_MOUSE])
UDEV_WITHOUT_TOUCHPAD = '\n'.join([UDEV_MOUSE, UDEV_KEYBOARD, UDEV_BLOCK])
# Many devices in no order, the touchpad deep in the list after a look-alike that is not an
# input device and a tablet that says it is no touchpad, with a doubled blank line.
UDEV_MANY_DEVICES = '\n'.join([UDEV_BLOCK, UDEV_SOUND, UDEV_MOUSE, UDEV_TABLET, UDEV_BLOCK,
                               UDEV_KEYBOARD, '', UDEV_MOUSE, UDEV_TOUCHPAD, UDEV_SOUND])
UDEV_MANY_NO_TOUCHPAD = '\n'.join([UDEV_SOUND, UDEV_TABLET, UDEV_BLOCK, UDEV_MOUSE,
                                   UDEV_KEYBOARD, UDEV_TABLET])


# Samples of '/proc/bus/input/devices' (blocks separated by a blank line).

def _input_device(device_name, handlers, phys_text=''):
    return (f'I: Bus=0003 Vendor=046d Product=c52b Version=0111\n'
            f'N: Name="{device_name}"\n'
            f'P: Phys={phys_text}\n'
            f'S: Sysfs=/devices/virtual/input/input{len(device_name)}\n'
            f'U: Uniq=\n'
            f'H: Handlers={handlers}\n'
            f'B: PROP=0\n'
            f'B: EV=120013\n')


DEVICE_POWER = _input_device('Power Button', 'kbd event0', 'LNXPWRBN/button/input0')
DEVICE_KEYBOARD = _input_device('AT Translated Set 2 keyboard', 'sysrq kbd leds event3',
                                'isa0060/serio0/input0')
DEVICE_TOUCHPAD = _input_device('SynPS/2 Synaptics TouchPad', 'mouse1 event5',
                                'isa0060/serio1/input0')
DEVICE_VIRTUAL_KBD = _input_device('XWayKeyz (virtual) Keyboard', 'sysrq kbd event21')
# Look-alikes that are not the keymapper's keyboard: the name without its parentheses, in
# other letter case, cut short, and the full text only in another field than the name.
DEVICE_NO_PARENS = _input_device('XWayKeyz virtual Keyboard', 'kbd event22')
DEVICE_LOWER_CASE = _input_device('xwaykeyz (virtual) keyboard', 'kbd event23')
DEVICE_CUT_SHORT = _input_device('XWayKeyz (virtua', 'kbd event24')
DEVICE_TEXT_IN_PHYS = _input_device('Logitech USB Receiver', 'mouse0 event7',
                                    'XWayKeyz (virtual) Keyboard/input0')

DEVICES_WITH_VIRTUAL_KBD = '\n'.join([DEVICE_POWER, DEVICE_KEYBOARD, DEVICE_TOUCHPAD,
                                      DEVICE_VIRTUAL_KBD])
DEVICES_WITHOUT_VIRTUAL_KBD = '\n'.join([DEVICE_POWER, DEVICE_TOUCHPAD, DEVICE_KEYBOARD])
# Every look-alike in no order, one of them twice with another device between, and the
# real keyboard nowhere.
DEVICES_LOOK_ALIKES = '\n'.join([DEVICE_CUT_SHORT, DEVICE_KEYBOARD, DEVICE_NO_PARENS,
                                 DEVICE_TEXT_IN_PHYS, DEVICE_POWER, DEVICE_LOWER_CASE,
                                 DEVICE_NO_PARENS])
# The real keyboard last, after the look-alikes and a doubled blank line.
DEVICES_LOOK_ALIKES_THEN_REAL = '\n'.join([DEVICE_TEXT_IN_PHYS, DEVICE_LOWER_CASE,
                                           DEVICE_TOUCHPAD, '', DEVICE_CUT_SHORT,
                                           DEVICE_VIRTUAL_KBD])


class _Patched:
    """Set attributes of the installer module for a block, and put them back after it."""

    def __init__(self, **new_values):
        self.new_values = new_values
        self.saved_values = {}

    def __enter__(self):
        for attr_name, attr_value in self.new_values.items():
            self.saved_values[attr_name] = getattr(installer, attr_name)
            setattr(installer, attr_name, attr_value)
        return self

    def __exit__(self, *exc_info):
        for attr_name, attr_value in self.saved_values.items():
            setattr(installer, attr_name, attr_value)
        return False


class _FakeSubprocess:
    """
    Answers the commands the reboot decision runs. 'active_answers' are the 'is-active'
    answers in turn (the last one repeats), 'restart_answers' the NRestarts answers in turn,
    'environment' the 'show-environment' text (None: exit code 1), 'udev_db' the
    'udevadm info --export-db' text (None: exit code 1), 'exit_props' the answer to the
    'show' of the last exit (None: exit code 1; by default a plain failure, status 1).
    'systemctl' or 'udevadm' named in 'missing' raises FileNotFoundError; named in
    'timing_out' raises TimeoutExpired.
    """
    SubprocessError     = subprocess.SubprocessError
    CalledProcessError  = subprocess.CalledProcessError
    TimeoutExpired      = subprocess.TimeoutExpired

    def __init__(self, active_answers=('active',), restart_answers=('0',),
                 environment='WAYLAND_DISPLAY=wayland-0\nDISPLAY=:0\n', udev_db='',
                 missing=(), timing_out=(),
                 exit_props='Result=exit-code\nExecMainCode=1\nExecMainStatus=1\n'):
        self.active_answers = list(active_answers)
        self.exit_props = exit_props
        self.restart_answers = list(restart_answers)
        self.environment = environment
        self.udev_db = udev_db
        self.missing = missing
        self.timing_out = timing_out
        self.commands = []
        self.popened = []

    @staticmethod
    def _answer(answer_text, ok_text=None):
        if answer_text is None:
            return types.SimpleNamespace(returncode=1, stdout=b'')
        return_code = 0 if ok_text is None or answer_text == ok_text else 3
        if isinstance(answer_text, str):
            answer_text = answer_text.encode('utf-8')
        return types.SimpleNamespace(returncode=return_code, stdout=answer_text)

    @staticmethod
    def _next(answers):
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def run(self, cmd_lst, **kwargs):
        self.commands.append(list(cmd_lst))
        if cmd_lst[0] in self.missing:
            raise FileNotFoundError(2, 'No such file or directory', cmd_lst[0])
        if cmd_lst[0] in self.timing_out:
            raise subprocess.TimeoutExpired(cmd_lst, kwargs.get('timeout'))
        if cmd_lst[0] == 'udevadm':
            return self._answer(self.udev_db)
        assert cmd_lst[:2] == ['systemctl', '--user'], cmd_lst
        if cmd_lst[2] == 'is-active':
            return self._answer(self._next(self.active_answers), ok_text='active')
        if cmd_lst[2] == 'show' and 'NRestarts' in cmd_lst:
            restart_text = self._next(self.restart_answers)
            return self._answer(None if restart_text is None else restart_text + '\n')
        if cmd_lst[2] == 'show' and 'ExecMainStatus' in cmd_lst:
            return self._answer(self.exit_props)
        if cmd_lst[2] == 'show-environment':
            return self._answer(self.environment)
        raise AssertionError(f'unexpected command {cmd_lst!r}')

    def Popen(self, cmd_lst, **kwargs):
        self.popened.append(list(cmd_lst))
        return types.SimpleNamespace(pid=4242)

    def systemctl_calls(self):
        return [cmd_lst for cmd_lst in self.commands if cmd_lst[0] == 'systemctl']

    def udevadm_calls(self):
        return [cmd_lst for cmd_lst in self.commands if cmd_lst[0] == 'udevadm']


class _Devices:
    """Scratch stand-ins for '/dev/uinput', '/dev/input' and '/proc/bus/input/devices'.
    'uinput_mode' None leaves the uinput file out; 'entries' maps names in the input folder to
    a file mode (None: a folder); 'devices_list' is the text of the devices list (None: the
    file is left out, so it cannot be read)."""

    def __init__(self, uinput_mode=0o660, entries=None, devices_list=DEVICES_WITH_VIRTUAL_KBD):
        self.uinput_mode = uinput_mode
        self.entries = {'by-id': None, 'event2': 0o660, 'mouse0': 0o600, 'event11': 0o640,
                        'event0': 0o660} if entries is None else entries
        self.devices_list = devices_list

    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix='toshy-reboot-decision-dev-')
        self.uinput_path = os.path.join(self.path, 'uinput')
        self.input_dir = os.path.join(self.path, 'input')
        self.devices_list_path = os.path.join(self.path, 'devices')
        os.mkdir(self.input_dir)
        if self.devices_list is not None:
            with open(self.devices_list_path, 'w', encoding='utf-8') as devices_file:
                devices_file.write(self.devices_list)
        if self.uinput_mode is not None:
            open(self.uinput_path, 'w').close()
            os.chmod(self.uinput_path, self.uinput_mode)
        for entry_name, entry_mode in self.entries.items():
            entry_path = os.path.join(self.input_dir, entry_name)
            if entry_mode is None:
                os.mkdir(entry_path)
            else:
                open(entry_path, 'w').close()
                os.chmod(entry_path, entry_mode)
        return self

    def __exit__(self, *exc_info):
        shutil.rmtree(self.path, ignore_errors=True)
        return False


class _Closing:
    """The result of one run of finish_install_with_reboot_check()."""

    def __init__(self, output_text, fake_subprocess, slept, marker_calls):
        self.output_text = output_text
        self.lines = output_text.splitlines()
        self.fake = fake_subprocess
        self.slept = slept
        self.marker_calls = marker_calls

    def has_banner(self):
        return BANNER_MARK in self.output_text

    def tray_started(self):
        return any(cmd_lst[0].endswith('toshy-tray') for cmd_lst in self.fake.popened)

    def index_of(self, text):
        found = [line_index for line_index, out_line in enumerate(self.lines)
                    if text in out_line]
        assert len(found) == 1, f'{text!r} found at {found!r} in {self.output_text!r}'
        return found[0]

    def count_of(self, text):
        return sum(1 for out_line in self.lines if text in out_line)


def _run_closing(fake_subprocess, devices, reasons=(), quirk_installed=None,
                 marker_present=False, polo_relogin=False, gnome_relogin=False, session_type='wayland',
                 init_system='systemd', systemctl_present=True):
    """Run finish_install_with_reboot_check() with the reasons recorded as the install steps
    record them, the stand-ins in place and print() captured. 'init_system' other than
    'systemd' is a run that set up no systemd services."""
    slept = []
    marker_calls = []
    scratch_home = tempfile.mkdtemp(prefix='toshy-reboot-decision-home-')
    saved_streams = (sys.stdout, sys.stderr)
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    out_stream = io.StringIO()
    stand_ins = _Patched(
        subprocess=fake_subprocess,
        home_dir=scratch_home,
        uinput_dev_path=devices.uinput_path,
        input_dev_dir=devices.input_dir,
        input_devices_list_path=devices.devices_list_path,
        config_service_watch_sleep=slept.append,
        original_environ_items=(),
        reboot_marker_present=lambda: marker_present,
        create_reboot_marker=lambda: marker_calls.append('create'),
        remove_reboot_marker=lambda: marker_calls.append('remove'),
        show_reboot_prompt=lambda: print(BANNER_MARK),
        polo_helper_needs_relogin=lambda: polo_relogin,
        show_rc_files_reminder=lambda lb: print(f'{lb}  {RC_REMINDER_MARK}'),
        skipped_tasks_lst=[],
        env_ctx=installer.env_ctx.replace(DESKTOP_ENV='xfce', SESSION_TYPE=session_type),
    )
    try:
        with stand_ins:
            installer.cnfg = installer.InstallerSettings()
            installer.cnfg.autostart_tray_icon = True
            installer.cnfg.remind_extensions = False
            installer.cnfg.dwt_quirk_installed = quirk_installed
            installer.cnfg.systemctl_present = systemctl_present
            installer.cnfg.gnome_ext_relogin_needed = gnome_relogin
            installer.cnfg.init_system = init_system
            for reason_word in reasons:
                installer.add_reboot_reason(reason_word)
            sys.stdout = out_stream
            sys.stderr = out_stream
            installer.finish_install_with_reboot_check()
    finally:
        sys.stdout, sys.stderr = saved_streams
        installer.cnfg = saved_cnfg
        shutil.rmtree(scratch_home, ignore_errors=True)
    return _Closing(out_stream.getvalue(), fake_subprocess, slept, marker_calls)


def _assert_notice(closing, label, works_now):
    first_index = closing.index_of(NOTICE_FIRST)
    assert NOTICE_SECOND in closing.lines[first_index + 1], f'{label}: {closing.output_text!r}'
    assert closing.count_of(WORKS_NOW) == (1 if works_now else 0), (
        f'{label}: {closing.output_text!r}')
    notice_end = first_index + (2 if works_now else 1)
    assert closing.index_of(RC_REMINDER_MARK) == notice_end + 1, (
        f'{label}: notice not right before the reminder: {closing.output_text!r}')


def _assert_no_notice(closing, label):
    assert closing.count_of('disable-while-typing') == 0, f'{label}: {closing.output_text!r}'


def _assert_reboot_kept(closing, label):
    assert closing.has_banner(), f'{label}: no banner: {closing.output_text!r}'
    assert closing.count_of(PERMISSIONS_LINE) == 1, f'{label}: {closing.output_text!r}'
    assert not closing.tray_started(), f'{label}: tray started'
    assert 'remove' not in closing.marker_calls, f'{label}: marker removed'
    assert 'create' in closing.marker_calls, f'{label}: marker not written'
    assert VERIFIED_LINE not in closing.output_text, f'{label}: {closing.output_text!r}'
    assert COMPLETED_LINE not in closing.output_text, f'{label}: {closing.output_text!r}'
    assert closing.count_of(FAILED_LINE_START) == 1, f'{label}: {closing.output_text!r}'
    assert closing.count_of(WARNING_LINE) == 0, f'{label}: {closing.output_text!r}'


def _assert_reboot_skipped(closing, label):
    assert not closing.has_banner(), f'{label}: banner shown: {closing.output_text!r}'
    assert closing.tray_started(), f'{label}: tray not started'
    assert f'Toshy install complete. {NO_REBOOT_LINE}' in closing.output_text
    assert closing.count_of('ALERT:') == 0, f'{label}: {closing.output_text!r}'
    assert closing.count_of(WARNING_LINE) == 0, f'{label}: {closing.output_text!r}'


def _alert_text(closing):
    """The '>>' lines of the closing joined into one text, so that a wrapped line reads as
    the sentence it was."""
    return ' '.join(_alert_lines(closing))


# The quirk is no reboot reason; its notice.

def test_quirk_alone_verified_says_works_now():
    """Quirk installed, nothing else due, the check passes: no banner, the tray starts, the
    check ran its whole watch, and the notice (with the remapping line) follows the touchpad
    answer (present, absent, unreadable in four ways)."""
    cases = [
        ('touchpad',                _FakeSubprocess(udev_db=UDEV_WITH_TOUCHPAD), True),
        ('touchpad among many',     _FakeSubprocess(udev_db=UDEV_MANY_DEVICES), True),
        ('no touchpad',             _FakeSubprocess(udev_db=UDEV_WITHOUT_TOUCHPAD), False),
        ('many, no touchpad',       _FakeSubprocess(udev_db=UDEV_MANY_NO_TOUCHPAD), False),
        ('udevadm fails',           _FakeSubprocess(udev_db=None), True),
        ('udevadm missing',         _FakeSubprocess(missing=('udevadm',)), True),
        ('udevadm times out',       _FakeSubprocess(timing_out=('udevadm',)), True),
        ('udevadm prints nothing',  _FakeSubprocess(udev_db=''), True),
    ]
    for label, fake_subprocess, notice_expected in cases:
        with _Devices() as devices:
            closing = _run_closing(fake_subprocess, devices, quirk_installed=True)
        _assert_reboot_skipped(closing, label)
        assert closing.fake.systemctl_calls() != [], f'{label}: no check'
        assert sum(closing.slept) == installer.config_service_watch_secs, (label, closing.slept)
        assert closing.marker_calls == [], f'{label}: {closing.marker_calls!r}'
        assert VERIFIED_LINE in closing.output_text, f'{label}: {closing.output_text!r}'
        if notice_expected:
            _assert_notice(closing, label, works_now=True)
        else:
            _assert_no_notice(closing, label)
            assert closing.count_of(WORKS_NOW) == 0, f'{label}: {closing.output_text!r}'
    return True


def test_quirk_already_present_gives_no_notice():
    for quirk_state in (None, False):
        with _Devices() as devices:
            closing = _run_closing(_FakeSubprocess(udev_db=UDEV_WITH_TOUCHPAD), devices,
                                   quirk_installed=quirk_state)
        _assert_reboot_skipped(closing, f'quirk {quirk_state!r}')
        _assert_no_notice(closing, f'quirk {quirk_state!r}')
        assert closing.fake.udevadm_calls() == [], closing.fake.commands
    return True


def test_quirk_does_not_block_the_skip():
    """Quirk plus an added group, everything verifies: the reboot is skipped and the notice
    is shown with the touchpad."""
    with _Devices() as devices:
        closing = _run_closing(_FakeSubprocess(udev_db=UDEV_MANY_DEVICES), devices,
                               reasons=['group'], quirk_installed=True)
    _assert_reboot_skipped(closing, 'quirk and group')
    assert VERIFIED_LINE in closing.output_text, closing.output_text
    assert closing.marker_calls == ['remove'], closing.marker_calls
    _assert_notice(closing, 'quirk and group', works_now=True)
    return True


def test_quirk_notice_under_the_banner():
    """Quirk plus a reason that is not skipped: the notice comes under the banner, after the
    failed check's line, without the remapping line."""
    with _Devices(uinput_mode=None) as devices:
        closing = _run_closing(_FakeSubprocess(udev_db=UDEV_WITH_TOUCHPAD), devices,
                               reasons=['group'], quirk_installed=True)
    _assert_reboot_kept(closing, 'quirk under banner')
    _assert_notice(closing, 'quirk under banner', works_now=False)
    assert closing.index_of(PERMISSIONS_LINE) < closing.index_of(FAILED_LINE_START)
    assert closing.index_of(FAILED_LINE_START) < closing.index_of(NOTICE_FIRST)
    return True


def test_install_libinput_quirk_sets_no_reboot():
    """install_libinput_dwt_quirk() through a fake script run: installed, it records the
    quirk and no reboot reason; already there, it records neither."""
    for check_code, expected_quirk in ((1, True), (0, None)):
        calls = []

        def stand_in_run(cmd_lst, *args, **kwargs):
            calls.append(list(cmd_lst))
            return_code = check_code if 'check-quirk' in cmd_lst else 0
            return types.SimpleNamespace(returncode=return_code, stdout='', stderr='')
        saved_cnfg = getattr(installer, 'cnfg', None)
        saved_streams = (sys.stdout, sys.stderr)
        try:
            with _Patched(run_unless_missing=lambda call, cmd_lst, task, **kwargs:
                                call(cmd_lst, **kwargs),
                          subprocess=types.SimpleNamespace(run=stand_in_run),
                          create_reboot_marker=lambda: calls.append(['create marker'])):
                installer.cnfg = installer.InstallerSettings()
                installer.cnfg.priv_elev_cmd = 'sudo'
                sys.stdout = io.StringIO()
                installer.install_libinput_dwt_quirk()
                settings = installer.cnfg
        finally:
            sys.stdout, sys.stderr = saved_streams
            installer.cnfg = saved_cnfg
        assert settings.dwt_quirk_installed is expected_quirk, (check_code, calls)
        assert not settings.should_reboot, (check_code, settings.should_reboot)
        assert settings.reboot_reasons == [], settings.reboot_reasons
        assert ['create marker'] not in calls, calls
        assert any('install-quirk' in cmd_lst for cmd_lst in calls) == (check_code == 1), calls
    return True


# The check in this session.

def test_check_runs_without_a_reason():
    """No reason recorded and no quirk: the check still runs its whole watch and looks for
    the virtual keyboard; passed, the closing says so and needs no reboot."""
    with _Devices(devices_list=DEVICES_LOOK_ALIKES_THEN_REAL) as devices:
        closing = _run_closing(_FakeSubprocess(restart_answers=('6', '6')), devices,
                               session_type='x11')
    _assert_reboot_skipped(closing, 'no reason')
    assert VERIFIED_LINE in closing.output_text, closing.output_text
    assert sum(closing.slept) == installer.config_service_watch_secs, closing.slept
    assert closing.marker_calls == [], closing.marker_calls
    assert ("Found the keymapper's virtual keyboard ('XWayKeyz (virtual) Keyboard')."
            in closing.output_text), closing.output_text
    assert closing.index_of('Checking that Toshy works in this session') < (
        closing.index_of(VERIFIED_LINE)), closing.output_text
    assert closing.index_of(VERIFIED_LINE) < closing.index_of(COMPLETED_LINE), (
        closing.output_text)
    return True


def test_group_added_and_verified_skips_reboot():
    """Group added; devices usable, display variable present, service stable, virtual
    keyboard listed: the reboot is skipped after a full watch. Wayland, X11, and a session type
    with nothing to check."""
    cases = [
        ('wayland', 'wayland', 'LANG=en_US.UTF-8\nWAYLAND_DISPLAY=wayland-1\nHOME=/home/kestrel\n',
            ('active',), ('3', '3')),
        ('x11', 'x11', 'DISPLAY=:1\nXAUTHORITY=/run/user/1000/xauth_QzRr\n',
            ('active',), ('0', '0')),
        ('other session', 'tty', 'LANG=C\n', ('active',), ('12', '12')),
    ]
    for label, session_type, environment, active_answers, restart_answers in cases:
        fake_subprocess = _FakeSubprocess(active_answers=active_answers,
                                          restart_answers=restart_answers,
                                          environment=environment)
        with _Devices() as devices:
            closing = _run_closing(fake_subprocess, devices, reasons=['group'],
                                   marker_present=True, session_type=session_type)
        _assert_reboot_skipped(closing, label)
        assert VERIFIED_LINE in closing.output_text, f'{label}: {closing.output_text!r}'
        assert "config service ('toshy-config.service') is running." in closing.output_text
        assert closing.marker_calls == ['remove'], f'{label}: {closing.marker_calls!r}'
        assert sum(closing.slept) == installer.config_service_watch_secs, closing.slept
        assert all(step == installer.config_service_poll_secs for step in closing.slept)
        assert ("Checking that 'toshy-config.service' keeps running for "
                f'{installer.config_service_watch_secs} seconds') in closing.output_text
        asked_environment = any('show-environment' in cmd_lst
                                for cmd_lst in closing.fake.systemctl_calls())
        assert asked_environment == (session_type != 'tty'), f'{label}: {closing.fake.commands!r}'
    return True


SERVICE_KIND = installer.check_kind_service
SESSION_KIND = installer.check_kind_session
NO_KEYBOARD_TEXT = ("The keymapper's virtual keyboard ('XWayKeyz (virtual) Keyboard') does not "
                    'exist, so the keymapper is not running.')
UNASKED_TEXT = "Could not ask 'systemctl --user' about the config service"
NO_DEVICES_TEXT = "The keymapper's input devices are not usable in this session"


def _failing_cases():
    """(label, fake subprocess, devices, session type, a part of the text naming what failed,
    its kind) for each sub-check failing alone."""
    stable = dict(active_answers=('active',), restart_answers=('1',))
    cases = [
        ('uinput missing', _FakeSubprocess(**stable), _Devices(uinput_mode=None), 'wayland',
            NO_DEVICES_TEXT, SESSION_KIND),
        ('only non-event nodes', _FakeSubprocess(**stable),
            _Devices(entries={'mouse0': 0o660, 'by-path': None, 'js1': 0o660}), 'x11',
            "No accessible event devices in '", SESSION_KIND),
        ('no input folder entries', _FakeSubprocess(**stable), _Devices(entries={}), 'wayland',
            NO_DEVICES_TEXT, SESSION_KIND),
        ('service inactive', _FakeSubprocess(active_answers=('inactive',)), _Devices(), 'wayland',
            "The config service ('toshy-config.service') is 'inactive', not 'active'.",
            SERVICE_KIND),
        ('service failed', _FakeSubprocess(active_answers=('failed',)), _Devices(), 'x11',
            "is 'failed', not 'active'.", SERVICE_KIND),
        ('service activating', _FakeSubprocess(active_answers=('activating',)), _Devices(),
            'wayland', "is 'activating', not 'active'.", SERVICE_KIND),
        ('restarted during the watch', _FakeSubprocess(active_answers=('active',),
            restart_answers=('4', '5')), _Devices(), 'wayland',
            'restarted during the check (restart count 4, then 5).', SERVICE_KIND),
        ('restarted twice during the watch', _FakeSubprocess(active_answers=('active',),
            restart_answers=('0', '2')), _Devices(), 'x11',
            '(restart count 0, then 2)', SERVICE_KIND),
        ('active, then activating', _FakeSubprocess(active_answers=(
            'active', 'active', 'active', 'active', 'activating', 'active')), _Devices(),
            'wayland', "stopped running during the check (state 'activating' after about 4 "
            'seconds).', SERVICE_KIND),
        ('active, then inactive at the last look', _FakeSubprocess(active_answers=(
            'active',) * 10 + ('inactive',)), _Devices(), 'x11',
            "(state 'inactive' after about 10 seconds)", SERVICE_KIND),
        ('is-active unanswered during the watch', _FakeSubprocess(active_answers=(
            'active', 'active', None, 'active')), _Devices(), 'tty', UNASKED_TEXT, SESSION_KIND),
        ('no WAYLAND_DISPLAY on Wayland', _FakeSubprocess(
            environment='DISPLAY=:0\nXDG_SESSION_TYPE=wayland\n', **stable), _Devices(), 'wayland',
            "'WAYLAND_DISPLAY' is not in the systemd user manager's environment, which the "
            'config service needs.', SESSION_KIND),
        ('empty WAYLAND_DISPLAY on Wayland', _FakeSubprocess(
            environment='WAYLAND_DISPLAY=\nDISPLAY=:0\n', **stable), _Devices(), 'wayland',
            "'WAYLAND_DISPLAY' is not in", SESSION_KIND),
        ('no DISPLAY on X11', _FakeSubprocess(
            environment='WAYLAND_DISPLAY=wayland-0\nPATH=/usr/bin\n', **stable), _Devices(), 'x11',
            "'DISPLAY' is not in", SESSION_KIND),
        ('environment unreadable', _FakeSubprocess(environment=None, **stable), _Devices(),
            'x11', "Could not read the systemd user manager's environment", SESSION_KIND),
        ('systemctl missing', _FakeSubprocess(missing=('systemctl',)), _Devices(), 'wayland',
            "Could not read the systemd user manager's environment", SESSION_KIND),
        ('systemctl missing, nothing to check for the display',
            _FakeSubprocess(missing=('systemctl',)), _Devices(), 'tty', UNASKED_TEXT,
            SESSION_KIND),
        ('systemctl times out', _FakeSubprocess(timing_out=('systemctl',)), _Devices(), 'x11',
            "Could not read the systemd user manager's environment", SESSION_KIND),
        ('NRestarts unreadable', _FakeSubprocess(restart_answers=(None,)), _Devices(), 'wayland',
            UNASKED_TEXT, SESSION_KIND),
        ('NRestarts not a number', _FakeSubprocess(restart_answers=('[not set]',)), _Devices(),
            'x11', UNASKED_TEXT, SESSION_KIND),
        ('NRestarts empty after the watch', _FakeSubprocess(restart_answers=('2', '')),
            _Devices(), 'wayland', UNASKED_TEXT, SESSION_KIND),
        ('NRestarts odd digits', _FakeSubprocess(restart_answers=('\u00b2', '\u00b2')),
            _Devices(), 'wayland', UNASKED_TEXT, SESSION_KIND),
        ('virtual keyboard absent, service active', _FakeSubprocess(**stable),
            _Devices(devices_list=DEVICES_WITHOUT_VIRTUAL_KBD), 'x11', NO_KEYBOARD_TEXT,
            SERVICE_KIND),
        ('only look-alikes of the virtual keyboard', _FakeSubprocess(**stable),
            _Devices(devices_list=DEVICES_LOOK_ALIKES), 'wayland', NO_KEYBOARD_TEXT,
            SERVICE_KIND),
        ('devices list empty', _FakeSubprocess(**stable), _Devices(devices_list=''), 'tty',
            NO_KEYBOARD_TEXT, SERVICE_KIND),
        ('devices list unreadable', _FakeSubprocess(**stable), _Devices(devices_list=None),
            'wayland', "Could not read '", SESSION_KIND),
    ]
    if not RUNNING_AS_ROOT:     # root passes os.access() on any mode
        cases += [
            ('uinput read-only', _FakeSubprocess(**stable), _Devices(uinput_mode=0o400), 'x11',
                'No write permission on', SESSION_KIND),
            ('event nodes read-only', _FakeSubprocess(**stable),
                _Devices(entries={'event3': 0o400, 'event1': 0o440, 'mouse2': 0o600}), 'wayland',
                'No accessible event devices', SESSION_KIND),
        ]
    return cases


def test_each_failing_sub_check_keeps_reboot():
    """A reason recorded and the check failing: the banner with the reason's line and a line
    naming what failed."""
    for label, fake_subprocess, devices, session_type, failed_part, _kind in _failing_cases():
        with devices:
            closing = _run_closing(fake_subprocess, devices, reasons=['group'],
                                   session_type=session_type)
        _assert_reboot_kept(closing, label)
        assert sum(closing.slept) <= installer.config_service_watch_secs, (label, closing.slept)
        alert_text = _alert_text(closing)
        assert f'{PERMISSIONS_LINE} {FAILED_LINE_START}' in alert_text, f'{label}: {alert_text!r}'
        assert failed_part in alert_text.split(FAILED_LINE_START, 1)[1], (
            f'{label}: {alert_text!r}')
        assert closing.count_of(NO_REBOOT_LINE) == 0, f'{label}: {closing.output_text!r}'
    return True


def test_no_reason_failed_check_warns():
    """No reason recorded (the quirk alone) and the check failing: no banner, a warning that
    names what failed and what to do by the kind of failure, the notice without the
    remapping line, and neither the no-reboot line nor the verified line."""
    for label, fake_subprocess, devices, session_type, failed_part, kind in _failing_cases():
        fake_subprocess.udev_db = UDEV_WITH_TOUCHPAD
        with devices:
            closing = _run_closing(fake_subprocess, devices, quirk_installed=True,
                                   session_type=session_type)
        assert not closing.has_banner(), f'{label}: banner: {closing.output_text!r}'
        assert closing.count_of(WARNING_LINE) == 1, f'{label}: {closing.output_text!r}'
        assert closing.count_of(FAILED_LINE_START) == 0, f'{label}: {closing.output_text!r}'
        alert_text = _alert_text(closing)
        assert failed_part in alert_text.split(WARNING_LINE, 1)[1], f'{label}: {alert_text!r}'
        assert closing.count_of(SERVICE_ADVICE) == (1 if kind == SERVICE_KIND else 0), (
            f'{label}: {closing.output_text!r}')
        assert closing.count_of(SESSION_ADVICE) == (1 if kind == SESSION_KIND else 0), (
            f'{label}: {closing.output_text!r}')
        assert closing.count_of(NO_REBOOT_LINE) == 0, f'{label}: {closing.output_text!r}'
        assert closing.count_of(WORKS_NOW) == 0, f'{label}: {closing.output_text!r}'
        assert VERIFIED_LINE not in closing.output_text, f'{label}: {closing.output_text!r}'
        assert COMPLETED_LINE not in closing.output_text, f'{label}: {closing.output_text!r}'
        assert closing.count_of('ALERT:') == 0, f'{label}: {closing.output_text!r}'
        assert closing.marker_calls == [], f'{label}: {closing.marker_calls!r}'
        assert closing.tray_started(), f'{label}: tray not started'
        assert 'Toshy install complete. Report issues on the GitHub repo.' in (
            closing.output_text), f'{label}: {closing.output_text!r}'
        _assert_notice(closing, label, works_now=False)
        assert closing.index_of(WARNING_LINE) < closing.index_of(NOTICE_FIRST), label
    return True


def test_banner_failed_service_check_gives_advice():
    """A reason recorded and the check failing for the config service: under the banner the
    reason's lines, the line naming what failed, then the two commands that show why the
    service fails, in that order. A failure of the session kind under the banner gets no
    advice lines (the banner already says to reboot or log out)."""
    service_cases = [
        ('path, service failed', ['path'], False,
            _FakeSubprocess(active_answers=('failed',)), _Devices(), 'wayland',
            "is 'failed', not 'active'."),
        ('cinnamon and group, restarted', ['cinnamon', 'group'], False,
            _FakeSubprocess(active_answers=('active',), restart_answers=('3', '6')),
            _Devices(), 'x11', '(restart count 3, then 6)'),
        ('polo, virtual keyboard absent', [], True,
            _FakeSubprocess(active_answers=('active',), restart_answers=('2',)),
            _Devices(devices_list=DEVICES_WITHOUT_VIRTUAL_KBD), 'wayland', NO_KEYBOARD_TEXT),
    ]
    for label, reasons, polo_relogin, fake_subprocess, devices, session_type, failed_part \
            in service_cases:
        with devices:
            closing = _run_closing(fake_subprocess, devices, reasons=reasons,
                                   polo_relogin=polo_relogin, session_type=session_type)
        assert closing.has_banner(), f'{label}: no banner: {closing.output_text!r}'
        assert closing.count_of(WARNING_LINE) == 0, f'{label}: {closing.output_text!r}'
        expected_reasons = [reason_line for reason_word in reasons
                            for reason_line in REASON_TEXTS[reason_word]]
        if polo_relogin:
            expected_reasons += REASON_TEXTS['polo']
        # Each reason text once, even where two reasons share it.
        expected_reasons = list(dict.fromkeys(expected_reasons))
        assert _reason_lines(closing) == expected_reasons, (
            f'{label}: {_reason_lines(closing)!r}')
        failed_index = closing.index_of(FAILED_LINE_START)
        advice_index = closing.index_of(SERVICE_ADVICE)
        assert closing.index_of(BANNER_MARK) < closing.index_of(expected_reasons[0]), label
        assert closing.index_of(expected_reasons[-1]) < failed_index < advice_index, (
            f'{label}: {closing.output_text!r}')
        failed_text = ' '.join(out_line.split('>>  ', 1)[1]
                               for out_line in closing.lines[failed_index:advice_index])
        assert failed_part in failed_text, f'{label}: {failed_text!r}'
        assert SERVICE_ADVICE_SECOND in closing.lines[advice_index + 1], (
            f'{label}: {closing.output_text!r}')
        assert closing.count_of(SERVICE_ADVICE_SECOND) == 1, f'{label}: {closing.output_text!r}'
        assert closing.count_of(SESSION_ADVICE) == 0, f'{label}: {closing.output_text!r}'
        assert advice_index + 2 == closing.index_of(RC_REMINDER_MARK), (
            f'{label}: {closing.output_text!r}')

    session_cases = [
        ('udev, uinput missing', ['udev'], False, _FakeSubprocess(),
            _Devices(uinput_mode=None), 'wayland'),
        ('path, no WAYLAND_DISPLAY', ['path'], False, _FakeSubprocess(
            environment='DISPLAY=:0\nXDG_SESSION_TYPE=wayland\n', active_answers=('active',),
            restart_answers=('1',)), _Devices(), 'wayland'),
        ('cinnamon and polo, NRestarts unreadable', ['cinnamon'], True,
            _FakeSubprocess(restart_answers=(None,)), _Devices(), 'x11'),
    ]
    for label, reasons, polo_relogin, fake_subprocess, devices, session_type in session_cases:
        with devices:
            closing = _run_closing(fake_subprocess, devices, reasons=reasons,
                                   polo_relogin=polo_relogin, session_type=session_type)
        assert closing.has_banner(), f'{label}: no banner: {closing.output_text!r}'
        assert closing.count_of(FAILED_LINE_START) == 1, f'{label}: {closing.output_text!r}'
        assert closing.count_of(SERVICE_ADVICE) == 0, f'{label}: {closing.output_text!r}'
        assert closing.count_of(SERVICE_ADVICE_SECOND) == 0, f'{label}: {closing.output_text!r}'
        assert closing.count_of(SESSION_ADVICE) == 0, f'{label}: {closing.output_text!r}'
    return True


def test_watch_ends_early_and_says_why():
    with _Devices() as devices:
        stopped = _run_closing(_FakeSubprocess(active_answers=(
            'active', 'active', 'active', 'failed')), devices, reasons=['udev'])
        restarted = _run_closing(_FakeSubprocess(restart_answers=('7', '8')), devices,
                                 reasons=['udev'])
    assert stopped.slept == [1, 1, 1], stopped.slept
    assert ("Could not confirm that Toshy works: The config service ('toshy-config.service') "
            "stopped running during the check (state 'failed' after about 3 seconds)."
            in ' '.join(stopped.lines)), stopped.output_text
    assert sum(restarted.slept) == installer.config_service_watch_secs, restarted.slept
    assert ("Could not confirm that Toshy works: The config service ('toshy-config.service') "
            'restarted during the check (restart count 7, then 8).'
            in ' '.join(restarted.lines)), restarted.output_text
    return True


def test_non_systemd_closing_has_no_check():
    """A run that set up no systemd services (another init system, or 'systemctl' missing on
    systemd): no check and no warning. No reason gives the no-reboot ending (the quirk notice
    without the remapping line, as nothing was started); a reason gives the banner with its
    line, and, without systemd, how to start Toshy (these runs are not in a desktop session; what
    happens in one is in 'test_start_after_install.py')."""
    for init_system, systemctl_present in (('openrc', True), ('runit', False),
                                           ('systemd', False), (None, True)):
        label = f'{init_system!r}, systemctl {systemctl_present!r}'
        with _Devices(devices_list=None) as devices:
            plain = _run_closing(_FakeSubprocess(udev_db=UDEV_WITH_TOUCHPAD), devices,
                                 quirk_installed=True, init_system=init_system,
                                 systemctl_present=systemctl_present)
            with_group = _run_closing(_FakeSubprocess(), devices, reasons=['group'],
                                      init_system=init_system,
                                      systemctl_present=systemctl_present)
            with_path = _run_closing(_FakeSubprocess(), devices, reasons=['path'],
                                     init_system=init_system,
                                     systemctl_present=systemctl_present)
        for closing in (plain, with_group, with_path):
            assert closing.fake.systemctl_calls() == [], f'{label}: {closing.fake.commands!r}'
            assert closing.slept == [], f'{label}: {closing.slept!r}'
            for absent_text in (WARNING_LINE, FAILED_LINE_START, VERIFIED_LINE, WORKS_NOW,
                                'Checking that Toshy works in this session'):
                assert closing.count_of(absent_text) == 0, f'{label}: {closing.output_text!r}'
        assert not plain.has_banner() and plain.tray_started(), f'{label}: {plain.output_text!r}'
        assert f'Toshy install complete. {NO_REBOOT_LINE}' in plain.output_text, label
        _assert_notice(plain, label, works_now=False)
        assert with_group.has_banner() and not with_group.tray_started(), label
        start_later, start_there = [], []
        if init_system in ('openrc', 'runit'):
            start_later = ["After the next login, 'toshy-config-restart' starts or restarts it."]
            start_there = ["To start it, run 'toshy-config-restart' in a terminal of your desktop",
                            'session.']
        assert _reason_lines(with_group) == [PERMISSIONS_LINE] + start_later, _reason_lines(with_group)
        assert 'create' in with_group.marker_calls, with_group.marker_calls
        assert with_path.has_banner(), f'{label}: {with_path.output_text!r}'
        assert _reason_lines(with_path) == REASON_TEXTS['path'] + start_there, _reason_lines(with_path)
        assert with_path.marker_calls == [], with_path.marker_calls
    return True


# The reason lines.

REASON_TEXTS = {
    'group':    [PERMISSIONS_LINE],
    'udev':     [PERMISSIONS_LINE],
    'marker':   [PERMISSIONS_LINE],
    'path':     ["ALERT: '~/.local/bin' is not in PATH in this session. Open a new",
                 'terminal window for the Toshy terminal commands to be found. If they',
                 'are still not found there, log out and back in (or reboot).'],
    'cinnamon': ['ALERT: The Cinnamon menu hotkey (Ctrl+Escape, for Cmd+Space) takes',
                 'effect after you log out and back in (or reboot).'],
    'polo':     ['ALERT: Polo starts the window information helper at login. Log out',
                 'and back in (or reboot) for Toshy to remap keys.'],
}


def _as_notes(alert_lines):
    return [alert_line.replace('ALERT: ', 'NOTE: ', 1) for alert_line in alert_lines]


def _alert_lines(closing):
    """The '>>' lines of the closing, without their border."""
    return [out_line.split('>>  ', 1)[1] for out_line in closing.lines if '  >>  ' in out_line]


def _reason_lines(closing):
    """The '>>' lines before the line naming a failed check (the reasons' lines)."""
    reason_lines = []
    for alert_line in _alert_lines(closing):
        if alert_line.startswith(FAILED_LINE_START):
            break
        reason_lines.append(alert_line)
    return reason_lines


def _reason_closing(reasons, marker_present=False, polo_relogin=False):
    """A closing where the check fails (no uinput), so every reason stays."""
    with _Devices(uinput_mode=None) as devices:
        return _run_closing(_FakeSubprocess(), devices, reasons=reasons,
                            marker_present=marker_present, polo_relogin=polo_relogin)


def test_each_reason_prints_its_own_lines():
    for reason_word, expected_lines in REASON_TEXTS.items():
        closing = _reason_closing([reason_word] if reason_word not in ('marker', 'polo') else [],
                                  marker_present=reason_word == 'marker',
                                  polo_relogin=reason_word == 'polo')
        assert closing.has_banner(), f'{reason_word}: {closing.output_text!r}'
        assert _reason_lines(closing) == expected_lines, (
            f'{reason_word}: {_reason_lines(closing)!r}')
        assert closing.count_of(FAILED_LINE_START) == 1, f'{reason_word}: {closing.output_text!r}'
        assert not closing.tray_started(), reason_word
        marker_written = 'create' in closing.marker_calls
        assert marker_written == (reason_word in ('group', 'udev', 'marker')), (
            f'{reason_word}: marker calls {closing.marker_calls!r}')
    return True


def test_reasons_together():
    """Two and three reasons, out of their usual order, a repeat, and the marker: each text
    once, in the order the reasons came up."""
    path_then_polo = _reason_closing(['path'], polo_relogin=True)
    assert _reason_lines(path_then_polo) == REASON_TEXTS['path'] + REASON_TEXTS['polo'], (
        _reason_lines(path_then_polo))
    assert 'create' not in path_then_polo.marker_calls, path_then_polo.marker_calls

    mixed = _reason_closing(['cinnamon', 'udev', 'cinnamon', 'group'], marker_present=True)
    assert _reason_lines(mixed) == REASON_TEXTS['cinnamon'] + [PERMISSIONS_LINE], (
        _reason_lines(mixed))
    assert 'create' in mixed.marker_calls, mixed.marker_calls
    return True


def test_marker_from_earlier_run():
    """A marker alone keeps the banner with the permissions line when the check fails, and is
    removed when the check passes."""
    kept = _reason_closing([], marker_present=True)
    assert kept.has_banner() and _reason_lines(kept) == [PERMISSIONS_LINE], kept.output_text
    with _Devices() as devices:
        cleared = _run_closing(_FakeSubprocess(restart_answers=('9', '9')), devices,
                               marker_present=True)
    _assert_reboot_skipped(cleared, 'marker cleared')
    assert cleared.marker_calls == ['remove'], cleared.marker_calls
    return True


def test_polo_reason_survives_the_skip():
    """Everything verifies, but the Polo helper waits for a login: the banner stays with the
    PATH and Polo lines (the permissions line is cleared), and no marker is written."""
    with _Devices() as devices:
        closing = _run_closing(_FakeSubprocess(restart_answers=('0', '0')), devices,
                               reasons=['group', 'path'], polo_relogin=True)
    assert closing.has_banner(), closing.output_text
    assert VERIFIED_LINE in closing.output_text, closing.output_text
    assert _alert_lines(closing) == REASON_TEXTS['path'] + REASON_TEXTS['polo'], (
        _alert_lines(closing))
    assert closing.count_of(FAILED_LINE_START) == 0, closing.output_text
    assert closing.marker_calls == ['remove'], closing.marker_calls
    return True


def test_gnome_extension_waits_for_a_login():
    """The keymapper runs, but nothing tells it the window before the login: the banner stays, as
    for Polo. With another extension at work meanwhile it is a note, also when the check fails."""
    for restart_answers in (('0', '0'), ('1', '3')):
        with _Devices() as devices:
            closing = _run_closing(_FakeSubprocess(restart_answers=restart_answers), devices, gnome_relogin=True)
        assert closing.has_banner() and closing.marker_calls == [], closing.output_text
        assert "GNOME starts Toshy's window extension at login. Log out and back in" in _alert_text(closing)

        saved_class = installer.InstallerSettings
        class NotedSettings(saved_class):
            def __init__(self):
                super().__init__()
                self.reboot_reasons = ['gnome_ext_later']
        installer.InstallerSettings = NotedSettings
        try:
            with _Devices() as devices:
                closing = _run_closing(_FakeSubprocess(restart_answers=restart_answers), devices)
        finally:
            installer.InstallerSettings = saved_class
        assert not closing.has_banner() and closing.tray_started(), closing.output_text
        assert (VERIFIED_LINE in closing.output_text) == (restart_answers == ('0', '0')), closing.output_text
        text = _alert_text(closing)
        assert "NOTE: GNOME starts Toshy's own window extension at the next login. Until then" in text, text
        assert 'After that login you can remove the other one' in text, text
    return True


def test_passed_check_keeps_relogin_reasons_as_notes():
    """The check passes: the permission reasons go (and the marker with them), the PATH and
    Cinnamon reasons stay as notes in the no-reboot ending, without a banner, in the order
    they came up. With the quirk the notes come before its notice."""
    cases = [
        (['path'],                              False, REASON_TEXTS['path'], False),
        (['cinnamon'],                          False, REASON_TEXTS['cinnamon'], False),
        (['cinnamon', 'path'],                  False,
            REASON_TEXTS['cinnamon'] + REASON_TEXTS['path'], False),
        (['group', 'path'],                     False, REASON_TEXTS['path'], True),
        (['udev', 'cinnamon', 'group', 'path', 'cinnamon'], True,
            REASON_TEXTS['cinnamon'] + REASON_TEXTS['path'], True),
    ]
    for reasons, quirk_installed, expected_lines, marker_removed in cases:
        label = f'{reasons!r}'
        with _Devices() as devices:
            closing = _run_closing(_FakeSubprocess(udev_db=UDEV_WITH_TOUCHPAD), devices,
                                   reasons=reasons, quirk_installed=quirk_installed)
        _assert_reboot_skipped(closing, label)
        assert VERIFIED_LINE in closing.output_text, f'{label}: {closing.output_text!r}'
        note_lines = _as_notes(expected_lines)
        shown_lines = _alert_lines(closing)
        assert shown_lines[:len(note_lines)] == note_lines, f'{label}: {shown_lines!r}'
        assert closing.count_of(PERMISSIONS_LINE) == 0, f'{label}: {closing.output_text!r}'
        assert closing.marker_calls == (['remove'] if marker_removed else []), (
            f'{label}: {closing.marker_calls!r}')
        if quirk_installed:
            _assert_notice(closing, label, works_now=True)
            assert closing.index_of(note_lines[-1]) + 1 == closing.index_of(NOTICE_FIRST), label
        else:
            assert closing.index_of(note_lines[-1]) + 1 == closing.index_of(RC_REMINDER_MARK)
    return True


def test_reason_lines_without_a_reason():
    """apply-tweaks prints the reason lines too; with no reason recorded (should_reboot set
    some other way) the permissions line stands in, as before."""
    saved_cnfg = getattr(installer, 'cnfg', None)
    saved_streams = (sys.stdout, sys.stderr)
    outputs = {}
    try:
        for reasons in ([], ['cinnamon'], ['path', 'marker', 'polo']):
            installer.cnfg = installer.InstallerSettings()
            installer.cnfg.reboot_reasons = list(reasons)
            sys.stdout = io.StringIO()
            installer.show_reboot_reason_lines('==')
            outputs[tuple(reasons)] = sys.stdout.getvalue().splitlines()
    finally:
        sys.stdout, sys.stderr = saved_streams
        installer.cnfg = saved_cnfg
    assert outputs[()] == [f'==  >>  {PERMISSIONS_LINE}'], outputs[()]
    assert outputs[('cinnamon',)] == [f'==  >>  {text}' for text in REASON_TEXTS['cinnamon']]
    assert outputs[('path', 'marker', 'polo')] == [
        f'==  >>  {text}' for text in
        REASON_TEXTS['path'] + [PERMISSIONS_LINE] + REASON_TEXTS['polo']]
    return True


# The touchpad detector.

def test_touchpad_in_udev_db():
    cases = [
        ('touchpad present',                UDEV_WITH_TOUCHPAD,         True),
        ('only mouse and keyboard',         UDEV_WITHOUT_TOUCHPAD,      False),
        ('touchpad among many, irregular',  UDEV_MANY_DEVICES,          True),
        ('many, tablet says no touchpad',   UDEV_MANY_NO_TOUCHPAD,      False),
        ('look-alike outside input',        UDEV_SOUND + '\n' + UDEV_KEYBOARD, False),
        ('touchpad alone, no blank end',    UDEV_TOUCHPAD.rstrip('\n'), True),
        ('empty',                           '',                         None),
        ('blank lines only',                '\n\n\n',                   None),
        ('not udev output',                 'Unknown command verb\n',   None),
        ('no input device',                 UDEV_BLOCK + '\n' + UDEV_SOUND, None),
    ]
    for label, db_text, expected in cases:
        found = installer.touchpad_in_udev_db(db_text)
        assert found is expected, f'{label}: {found!r}'
    return True


def test_machine_has_touchpad_reads_udevadm():
    """Bytes that are not UTF-8 in a device name do not break the read; a failing, missing or
    slow 'udevadm' answers None."""
    odd_name = UDEV_TOUCHPAD.replace('SynPS/2', 'Synaptics \xff').encode('latin-1')
    cases = [
        ('odd bytes', _FakeSubprocess(udev_db=UDEV_KEYBOARD.encode('utf-8') + b'\n' + odd_name),
            True),
        ('exit code 1', _FakeSubprocess(udev_db=None), None),
        ('missing', _FakeSubprocess(missing=('udevadm',)), None),
        ('times out', _FakeSubprocess(timing_out=('udevadm',)), None),
        ('no touchpad', _FakeSubprocess(udev_db=UDEV_MANY_NO_TOUCHPAD), False),
    ]
    for label, fake_subprocess, expected in cases:
        with _Patched(subprocess=fake_subprocess):
            found = installer.machine_has_touchpad()
        assert found is expected, f'{label}: {found!r}'
        assert fake_subprocess.udevadm_calls() == [['udevadm', 'info', '--export-db']], label
    return True


# The virtual keyboard.

def test_virtual_kbd_in_devices_list():
    """A device counts when its name contains 'XWayKeyz (virtual)'; the text in another field,
    a name without the parentheses, in other case or cut short does not."""
    cases = [
        ('keyboard last',                   DEVICES_WITH_VIRTUAL_KBD,           True),
        ('keyboard alone, no blank end',    DEVICE_VIRTUAL_KBD.rstrip('\n'),    True),
        ('after look-alikes',               DEVICES_LOOK_ALIKES_THEN_REAL,      True),
        ('name without quotes',             'N: Name=XWayKeyz (virtual) Keyboard\n', True),
        ('longer name with the prefix',
            _input_device('XWayKeyz (virtual) Keyboard 2', 'kbd event30'), True),
        ('no keyboard',                     DEVICES_WITHOUT_VIRTUAL_KBD,        False),
        ('only look-alikes',                DEVICES_LOOK_ALIKES,                False),
        ('text in the Phys field only',     DEVICE_TEXT_IN_PHYS,                False),
        ('name tag indented',               '  N: Name="XWayKeyz (virtual) Keyboard"\n', False),
        ('empty',                           '',                                 False),
        ('not the devices list',            'XWayKeyz (virtual) Keyboard\n',    False),
    ]
    for label, devices_text, expected in cases:
        found = installer.virtual_kbd_in_devices_list(devices_text)
        assert found is expected, f'{label}: {found!r}'
    return True


def test_keymapper_virtual_kbd_present_reads_the_list():
    """Bytes that are not UTF-8 in another device's name do not break the read; a list that
    is missing or is a folder answers None."""
    scratch = tempfile.mkdtemp(prefix='toshy-reboot-decision-list-')
    try:
        odd_list = os.path.join(scratch, 'odd-bytes')
        with open(odd_list, 'wb') as list_file:
            list_file.write(DEVICE_POWER.replace('Power Button', 'Clavier \xe9').encode('latin-1')
                            + b'\n' + DEVICE_VIRTUAL_KBD.encode('utf-8'))
        look_alike_list = os.path.join(scratch, 'look-alikes')
        with open(look_alike_list, 'w', encoding='utf-8') as list_file:
            list_file.write(DEVICES_LOOK_ALIKES)
        cases = [
            ('odd bytes, then the keyboard', odd_list, True),
            ('look-alikes', look_alike_list, False),
            ('missing', os.path.join(scratch, 'absent'), None),
            ('a folder', scratch, None),
        ]
        for label, list_path, expected in cases:
            with _Patched(input_devices_list_path=list_path):
                found = installer.keymapper_virtual_kbd_present()
            assert found is expected, f'{label}: {found!r}'
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return True


def test_virtual_kbd_name_matches_keymapper():
    """The name the installer looks for is the one each vendored keymapper gives its virtual
    keyboard, and the prefix is the pattern 'toshy-libinput.sh' finds it by."""
    output_paths = sorted(glob.glob(os.path.join(REPO_DIR, 'vendors', 'xwaykeyz-*', 'src',
                                                  'xwaykeyz', 'output.py')))
    assert len(output_paths) >= 1, output_paths
    for output_path in output_paths:
        with open(output_path, encoding='utf-8') as output_file:
            output_tree = ast.parse(output_file.read())
        prefixes = [node.value.value for node in ast.walk(output_tree)
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                    and any(isinstance(target, ast.Name) and target.id == 'VIRT_DEVICE_PREFIX'
                            for target in node.targets)]
        assert prefixes == [installer.keymapper_virtual_kbd_prefix], (output_path, prefixes)
        device_names = [ast.unparse(keyword.value) for node in ast.walk(output_tree)
                        if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'UInput'
                        for keyword in node.keywords if keyword.arg == 'name']
        assert device_names == ['f\'{VIRT_DEVICE_PREFIX} Keyboard\''], (output_path, device_names)
    assert installer.keymapper_virtual_kbd_name == (
        f'{installer.keymapper_virtual_kbd_prefix} Keyboard'), installer.keymapper_virtual_kbd_name

    libinput_path = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-libinput.sh')
    with open(libinput_path, encoding='utf-8') as libinput_file:
        pattern_lines = [libinput_line.strip() for libinput_line in libinput_file
                         if libinput_line.startswith('VIRT_KBD_PATTERN=')]
    assert pattern_lines == [f'VIRT_KBD_PATTERN="{installer.keymapper_virtual_kbd_prefix}"'], (
        pattern_lines)
    return True


# Source checks.

def _called_name(statement):
    """The name called by a statement that is a bare call of a plain name, else None."""
    if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Name)):
        return statement.value.func.id
    return None


def _installer_tree():
    with open(installer.__file__, encoding='utf-8') as source_file:
        return ast.parse(source_file.read())


def _functions_calling(source_tree, called_name):
    names = set()
    for node in ast.walk(source_tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        for inner in ast.walk(node):
            if (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)
                    and inner.func.id == called_name):
                names.add(node.name)
    return names


def _statement_lists(node):
    for inner in ast.walk(node):
        for field_name in ('body', 'orelse', 'finalbody'):
            statements = getattr(inner, field_name, None)
            if isinstance(statements, list):
                yield statements


def test_notice_at_every_closing_site():
    """The commands that install the quirk are "install" and "nix-install"; both close with
    finish_install_with_reboot_check(), where each shell files reminder comes right after the
    notice, and the prep-only end of "install" shows the notice before it exits. A new call
    of install_libinput_dwt_quirk() fails here until its closing lines are added."""
    source_tree = _installer_tree()
    quirk_callers = _functions_calling(source_tree, 'install_libinput_dwt_quirk')
    assert quirk_callers == {'run_install_sequence', 'run_nix_install_sequence'}, quirk_callers
    finish_callers = _functions_calling(source_tree, 'finish_install_with_reboot_check')
    assert quirk_callers <= finish_callers, finish_callers

    functions = {node.name: node for node in ast.walk(source_tree)
                    if isinstance(node, ast.FunctionDef)}
    rc_sites = 0
    for statements in _statement_lists(functions['finish_install_with_reboot_check']):
        for statement_index, statement in enumerate(statements):
            if _called_name(statement) != 'show_rc_files_reminder':
                continue
            rc_sites += 1
            assert statement_index > 0, statement.lineno
            assert _called_name(statements[statement_index - 1]) == 'show_touchpad_quirk_notice', (
                f'no notice right before the reminder at line {statement.lineno}')
    assert rc_sites == 2, rc_sites

    prep_only_exits = 0
    for statements in _statement_lists(functions['run_install_sequence']):
        called = [_called_name(statement) for statement in statements]
        if 'safe_shutdown' in called and any(
                _called_name(statement) == 'print'
                and 'FINISHED with prep-only tasks' in ast.dump(statement)
                for statement in statements):
            prep_only_exits += 1
            notice_index = called.index('show_touchpad_quirk_notice')
            assert notice_index < called.index('safe_shutdown'), called
    assert prep_only_exits == 1, prep_only_exits

    notice_calls = sum(1 for node in ast.walk(source_tree)
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == 'show_touchpad_quirk_notice')
    assert notice_calls == 3, notice_calls
    return True


def test_watch_covers_a_restart_cycle():
    """The watch lasts at least one failed start-and-restart cycle of the shipped unit:
    RestartSec plus the ExecStartPre waits, and longer than the first-start sleep of the
    service script, so a start that fails cannot pass between two looks."""
    unit_path = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-config.service')
    with open(unit_path, encoding='utf-8') as unit_file:
        unit_lines = [unit_line.strip() for unit_line in unit_file]
    restart_secs = [float(unit_line.split('=', 1)[1]) for unit_line in unit_lines
                    if unit_line.startswith('RestartSec=')]
    assert len(restart_secs) == 1, restart_secs
    assert 'Restart=always' in unit_lines, unit_lines

    pre_path = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-service-config-execstartpre.sh')
    with open(pre_path, encoding='utf-8') as pre_file:
        pre_lines = [pre_line.strip() for pre_line in pre_file]
    loop_lines = [pre_line for pre_line in pre_lines if pre_line.startswith('for _ in {1..')]
    sleep_lines = [pre_line for pre_line in pre_lines if pre_line.startswith('sleep ')]
    assert len(loop_lines) == 1 and len(sleep_lines) == 1, (loop_lines, sleep_lines)
    loop_count = int(loop_lines[0].split('{1..', 1)[1].split('}', 1)[0])
    pre_secs = loop_count * float(sleep_lines[0].split()[1])

    svc_path = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
    with open(svc_path, encoding='utf-8') as svc_file:
        svc_sleeps = [svc_line.strip() for svc_line in svc_file
                      if svc_line.strip().startswith('sleep ')]
    first_start_sleep = float(svc_sleeps[0].split()[1])

    watch_secs = installer.config_service_watch_secs
    assert watch_secs >= restart_secs[0] + pre_secs, (watch_secs, restart_secs, pre_secs)
    assert watch_secs > first_start_sleep, (watch_secs, first_start_sleep)
    assert 0 < installer.config_service_poll_secs <= 1, installer.config_service_poll_secs
    return True


def main() -> int:
    test_fns = [
        test_quirk_alone_verified_says_works_now,
        test_quirk_already_present_gives_no_notice,
        test_quirk_does_not_block_the_skip,
        test_quirk_notice_under_the_banner,
        test_install_libinput_quirk_sets_no_reboot,
        test_check_runs_without_a_reason,
        test_group_added_and_verified_skips_reboot,
        test_each_failing_sub_check_keeps_reboot,
        test_no_reason_failed_check_warns,
        test_banner_failed_service_check_gives_advice,
        test_watch_ends_early_and_says_why,
        test_non_systemd_closing_has_no_check,
        test_each_reason_prints_its_own_lines,
        test_reasons_together,
        test_marker_from_earlier_run,
        test_polo_reason_survives_the_skip,
        test_gnome_extension_waits_for_a_login,
        test_passed_check_keeps_relogin_reasons_as_notes,
        test_reason_lines_without_a_reason,
        test_touchpad_in_udev_db,
        test_machine_has_touchpad_reads_udevadm,
        test_virtual_kbd_in_devices_list,
        test_keymapper_virtual_kbd_present_reads_the_list,
        test_virtual_kbd_name_matches_keymapper,
        test_notice_at_every_closing_site,
        test_watch_covers_a_restart_cycle,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
        except KeyboardInterrupt:
            raise
        except SystemExit as exit_err:
            print(f'FAIL {test_fn.__name__}: ended in SystemExit with exit code {exit_err.code!r}')
            results_lst.append(False)
        except BaseException as test_exc:
            print(f'FAIL {test_fn.__name__}: raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
