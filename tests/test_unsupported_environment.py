#!/usr/bin/env python3
"""
tests/test_unsupported_environment.py

Checks what happens when the keymapper exits with status 78, its word for "no window context
method for this session type and window manager":

  - The config service unit (each shipped unit whose 'ExecStart' runs 'tshysvc-config') has
    'RestartPreventExitStatus' with 78 in its [Service] section, read by a small unit file
    parser, and still restarts on other failures ('Restart=always').
  - The real 'scripts/tshysvc-config' hands the keymapper's exit status on unchanged and
    starts it with 'exec' (the stand-in keymapper runs in the script's own process). It runs
    with HOME, XDG_RUNTIME_DIR and PATH pointed into the test's folder, with stand-ins for
    the keymapper, 'pkill', 'xhost' and the sourced runtime helper.
  - The installer's check in this session ('setup_toshy.py', verify_config_service_stable())
    asks 'systemctl --user show' for the last exit when the service is 'failed', and for
    status 78 returns the unsupported-session text with the names quoted. A plain failure, a
    passed check, an answer that is not one clean 'Name=value' line per property, a missing
    'systemctl', a failing 'show' and one that times out keep the present warning. Stand-in
    'systemctl' programs in the test's folder answer from files there.
  - When the installer's own detection did not identify the window manager, the text says so
    and names no placeholder word to add to the list.
  - The guard of both configs (the environment section of each, run with stand-ins for
    detection and the keymapper's 'environ_api'): in a session that is not x11 (in any
    capitals), a session type other than 'wayland' or a window manager that
    env_context.window_mgr_identified() does not accept exits with status 1 before
    'environ_api'; an identified pair, and any x11 session, reach it unchanged. The helpers
    themselves for each placeholder and odd value.
  - The closing lines for that result: the new warning and text, without the "Could not
    confirm" warning or the log advice, with and without the reboot banner.

The installer is imported through 'test_runtime_link_state.py'; the
closing is run through the harness of 'test_reboot_decision.py'.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import io
import os
import sys
import types
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR, make_program_dir     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases
import test_reboot_decision as decision_cases
from runtime_env_standins import folder_lines

installer = link_cases.installer

from toshy_common import env_context

UNITS_DIR = os.path.join(SHIPPED_DIR, 'systemd-user-service-units')
SERVICE_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
UNSUPPORTED_STATUS = 78
WINDOW_MGR_NAME = 'xfwl4'
SESSION_NAME = 'wayland'
UNSUPPORTED_WARNING = 'WARNING: The keymapper does not support this session.'
OLD_WARNING = 'WARNING: Could not confirm that Toshy works in this session.'
UNSUPPORTED_PART = (f"window context method for window manager '{WINDOW_MGR_NAME}' in a "
                    f"'{SESSION_NAME}' session")
FAILED_PART = "The config service ('toshy-config.service') is 'failed', not 'active'."
UNASKED_PART = "Could not ask 'systemctl --user' about the config service"


# The unit files.

def _parse_unit(unit_path):
    """{section name: {key: [values in order]}} of a systemd unit file: '[Name]' starts a
    section, '#' and ';' lines are comments, a key may repeat. A line of any other shape
    fails the test, so a typo cannot hide a directive."""
    sections = {}
    current = None
    with open(unit_path, encoding='utf-8') as unit_file:
        for line_number, raw_line in enumerate(unit_file, start=1):
            unit_line = raw_line.strip()
            if not unit_line or unit_line[0] in '#;':
                continue
            if unit_line.startswith('[') and unit_line.endswith(']'):
                current = sections.setdefault(unit_line[1:-1], {})
                continue
            key_text, equal_sign, value_text = unit_line.partition('=')
            assert equal_sign and current is not None, f'{unit_path}:{line_number}: {raw_line!r}'
            current.setdefault(key_text.strip(), []).append(value_text.strip())
    return sections


def test_units_stop_restarting_on_status_78():
    """Each shipped unit that starts the keymapper has 78 in RestartPreventExitStatus, in its
    [Service] section and nowhere else, keeps Restart=always, and the installer's constant
    is the same number."""
    keymapper_units = []
    for unit_name in sorted(os.listdir(UNITS_DIR)):
        if not unit_name.endswith('.service'):
            continue
        sections = _parse_unit(os.path.join(UNITS_DIR, unit_name))
        service = sections.get('Service', {})
        if not any('tshysvc-config' in exec_value for exec_value in service.get('ExecStart', [])):
            continue
        keymapper_units.append(unit_name)
        prevent_words = [word for value_text in service.get('RestartPreventExitStatus', [])
                         for word in value_text.split()]
        assert str(UNSUPPORTED_STATUS) in prevent_words, (unit_name, service)
        assert service.get('Restart') == ['always'], (unit_name, service)
        for section_name, section in sections.items():
            if section_name != 'Service':
                assert 'RestartPreventExitStatus' not in section, (unit_name, section_name)
    assert keymapper_units == ['toshy-config.service'], keymapper_units
    assert installer.keymapper_unsupported_env_status == UNSUPPORTED_STATUS
    return True


def test_unit_parser_sees_wrong_section_and_value():
    """The parser above tells a directive in the wrong section or with another value from
    the right one (a check of the test itself)."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-unsupported-unit-')
    try:
        unit_path = os.path.join(scratch_dir, 'sample.service')
        with open(unit_path, 'w', encoding='utf-8') as unit_file:
            unit_file.write('[Unit]\nRestartPreventExitStatus=78\n'
                            '# RestartPreventExitStatus=78\n'
                            '[Service]\nExecStart=/bin/true\n'
                            'RestartPreventExitStatus=1 780 SIGHUP\n'
                            'Restart=always\n[Install]\nWantedBy=default.target\n')
        sections = _parse_unit(unit_path)
        assert sections['Unit']['RestartPreventExitStatus'] == ['78'], sections
        assert sections['Service']['RestartPreventExitStatus'] == ['1 780 SIGHUP'], sections
        assert '78' not in sections['Service']['RestartPreventExitStatus'][0].split()
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


# The service script.

def _write_program(program_path, program_text):
    with open(program_path, 'w', encoding='utf-8') as program_file:
        program_file.write(program_text)
    os.chmod(program_path, 0o755)


def _run_service_script(scratch_dir, exit_status):
    """Run the real 'tshysvc-config' with HOME and XDG_RUNTIME_DIR inside scratch_dir and
    stand-ins first on PATH. Returns (its exit code, the stand-in keymapper's arguments,
    whether the keymapper ran in the script's own process, the 'pkill' calls)."""
    home_path = os.path.join(scratch_dir, 'home')
    bin_path = os.path.join(home_path, '.local', 'bin')
    scripts_path = os.path.join(make_program_dir(os.path.join(home_path, '.config', 'toshy')), 'scripts')
    runtime_path = os.path.join(scratch_dir, 'runtime')
    log_path = os.path.join(scratch_dir, 'log')
    for folder_path in (bin_path, runtime_path, log_path):
        os.makedirs(folder_path, exist_ok=True)
    # The marker of an earlier start in this session, so the script does not sleep.
    open(os.path.join(runtime_path, 'toshy-service-config.start'), 'w').close()
    env_path = os.path.join(scripts_path, 'toshy-runtime-env.sh')
    with open(env_path, 'w', encoding='utf-8') as env_file:
        env_file.write(folder_lines() + '# stand-in for the runtime helper: nothing to activate\n')
    _write_program(os.path.join(bin_path, 'xwaykeyz'),
                   '#!/bin/sh\n'
                   'echo "$$" > "$STANDIN_LOG/keymapper.pid"\n'
                   'printf "%s\\n" "$@" > "$STANDIN_LOG/keymapper.args"\n'
                   'exit "$STANDIN_STATUS"\n')
    # 'systemctl' for the start notice block, which starts and pokes its unit in the background.
    for tool_name in ('pkill', 'xhost', 'systemctl'):
        _write_program(os.path.join(bin_path, tool_name),
                       f'#!/bin/sh\nprintf "%s\\n" "$*" >> "$STANDIN_LOG/{tool_name}.calls"\n'
                       'exit 1\n')
    for stale_name in ('keymapper.pid', 'keymapper.args', 'pkill.calls', 'xhost.calls',
                       'systemctl.calls'):
        stale_path = os.path.join(log_path, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)
    child_env = {
        'HOME': home_path,
        'USER': 'toshytester',
        'PATH': f"{bin_path}:{os.environ.get('PATH', os.defpath)}",
        'XDG_RUNTIME_DIR': runtime_path,
        'XDG_SESSION_TYPE': 'wayland',
        'STANDIN_LOG': log_path,
        'STANDIN_STATUS': str(exit_status),
    }
    script_proc = subprocess.Popen(['bash', SERVICE_SCRIPT], env=child_env, cwd=scratch_dir,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        script_output, _ = script_proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        script_proc.kill()
        script_proc.communicate()
        raise AssertionError(f"'{SERVICE_SCRIPT}' did not end within 30 seconds")

    def _read(file_name):
        file_path = os.path.join(log_path, file_name)
        if not os.path.exists(file_path):
            return None
        with open(file_path, encoding='utf-8') as log_file:
            return log_file.read()

    keymapper_pid = _read('keymapper.pid')
    same_process = keymapper_pid is not None and keymapper_pid.strip() == str(script_proc.pid)
    return (script_proc.returncode, _read('keymapper.args'), same_process, _read('pkill.calls'),
            script_output.decode('utf-8', 'replace'))


def test_service_script_passes_the_status_on():
    """The keymapper's exit status is the script's exit status, for 78 and for others; the
    keymapper is started with 'exec' and the config file; 'pkill' is the stand-in."""
    scratch_dir = tempfile.mkdtemp(prefix='toshy-unsupported-script-')
    try:
        for exit_status in (UNSUPPORTED_STATUS, 1, 0, 42, 255, UNSUPPORTED_STATUS, 3):
            return_code, keymapper_args, same_process, pkill_calls, script_output = \
                _run_service_script(scratch_dir, exit_status)
            label = f'status {exit_status}: {script_output!r}'
            assert return_code == exit_status, (return_code, label)
            config_path = os.path.join(scratch_dir, 'home', '.config', 'toshy', 'toshy_config.py')
            assert keymapper_args == f'-w\n-c\n{config_path}\n', (keymapper_args, label)
            assert same_process, f'keymapper not started with exec: {label}'
            assert pkill_calls is not None and 'bin/xwaykeyz' in pkill_calls, (pkill_calls, label)
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return True


# The installer's check.

# Stand-in 'systemctl': answers from files in its own folder and logs each call there.
#   state        the 'is-active' answer (exit 0 for 'active', else 3)
#   exit-props   the answer to the 'show' of the last exit
#   show-code    the exit code of that 'show' (default 0)
#   show-sleeps  when present, that 'show' sleeps until the installer's timeout
SYSTEMCTL_STANDIN = r'''#!/bin/sh
here="$(dirname "$0")"
printf '%s\n' "$*" >> "$here/calls"
case "$*" in
    "--user is-active toshy-config.service")
        state="$(cat "$here/state")"
        printf '%s\n' "$state"
        [ "$state" = active ] && exit 0
        exit 3 ;;
    "--user show -p NRestarts --value toshy-config.service")
        printf '0\n'
        exit 0 ;;
    "--user show -p Result -p ExecMainCode -p ExecMainStatus toshy-config.service")
        [ -e "$here/show-sleeps" ] && exec sleep 30
        cat "$here/exit-props"
        exit "$(cat "$here/show-code" 2>/dev/null || echo 0)" ;;
esac
printf 'stand-in systemctl: unexpected call: %s\n' "$*" >&2
exit 99
'''


class _CheckRun:
    """Run verify_config_service_stable() with a stand-in 'systemctl' (or none) on PATH, the
    names of an Xfce Wayland session in env_ctx, a scratch config folder and a watch that
    does not sleep. Gives the result, the stand-in's calls and the scratch folder."""

    def __init__(self, state='failed', exit_props='', show_code=0, show_sleeps=False,
                 with_systemctl=True, window_mgr=WINDOW_MGR_NAME):
        self.state = state
        self.exit_props = exit_props
        self.show_code = show_code
        self.show_sleeps = show_sleeps
        self.with_systemctl = with_systemctl
        self.window_mgr = window_mgr

    def run(self):
        scratch_dir = tempfile.mkdtemp(prefix='toshy-unsupported-check-')
        standin_dir = os.path.join(scratch_dir, 'standin-bin')
        os.mkdir(standin_dir)
        if self.with_systemctl:
            _write_program(os.path.join(standin_dir, 'systemctl'), SYSTEMCTL_STANDIN)
            for file_name, file_text in (('state', self.state + '\n'),
                                         ('exit-props', self.exit_props),
                                         ('show-code', f'{self.show_code}\n')):
                answer_path = os.path.join(standin_dir, file_name)
                with open(answer_path, 'w', encoding='utf-8') as answer_file:
                    answer_file.write(file_text)
            if self.show_sleeps:
                open(os.path.join(standin_dir, 'show-sleeps'), 'w').close()
        self.toshy_dir_path = os.path.join(scratch_dir, 'home', '.config', 'toshy')
        saved_path = os.environ.get('PATH')
        had_cnfg = hasattr(installer, 'cnfg')
        saved_cnfg = getattr(installer, 'cnfg', None)
        stand_ins = decision_cases._Patched(
            env_ctx=installer.env_ctx.replace(SESSION_TYPE=SESSION_NAME, DESKTOP_ENV='xfce',
                                              WINDOW_MGR=self.window_mgr),
            config_service_watch_sleep=lambda step_secs: None,
        )
        saved_stdout = sys.stdout
        try:
            with stand_ins:
                installer.cnfg = types.SimpleNamespace(toshy_dir_path=self.toshy_dir_path)
                # With no stand-in, PATH holds only the empty folder: no 'systemctl' at all.
                os.environ['PATH'] = (f'{standin_dir}:{saved_path}' if self.with_systemctl
                                      else standin_dir)
                sys.stdout = io.StringIO()
                self.result = installer.verify_config_service_stable()
        finally:
            sys.stdout = saved_stdout
            if saved_path is None:
                os.environ.pop('PATH', None)
            else:
                os.environ['PATH'] = saved_path
            if had_cnfg:
                installer.cnfg = saved_cnfg
            else:
                del installer.cnfg
        calls_path = os.path.join(standin_dir, 'calls')
        self.calls = []
        if os.path.exists(calls_path):
            with open(calls_path, encoding='utf-8') as calls_file:
                self.calls = calls_file.read().splitlines()
        shutil.rmtree(scratch_dir, ignore_errors=True)
        return self


def _props(result='exit-code', main_code='1', main_status='78'):
    return f'Result={result}\nExecMainCode={main_code}\nExecMainStatus={main_status}\n'


def test_check_names_the_unsupported_session():
    """A 'failed' service whose last start exited with 78: the unsupported-session text, with
    the window manager, the session type and the config file in single quotes."""
    for exit_props in (_props(),
                       'ExecMainStatus=78\nResult=exit-code\nExecMainCode=1\n',
                       'ExecMainCode=1\n\nResult=exit-code\nExecMainStatus=78'):
        check = _CheckRun(exit_props=exit_props).run()
        passed, failed_text, failed_kind = check.result
        label = f'{exit_props!r}: {check.result!r}'
        assert passed is False and failed_kind == installer.check_kind_unsupported, label
        assert UNSUPPORTED_PART in failed_text, label
        cfg_path = os.path.join(check.toshy_dir_path, 'toshy_config.py')
        assert f"'wlroots_compositors' list in the config file '{cfg_path}'" in failed_text, label
        assert f"add '{WINDOW_MGR_NAME}' to" in failed_text, label
        assert "('zwlr_foreign_toplevel_manager_v1')" in failed_text, label
        assert "'toshy-services-restart'" in failed_text, label
        assert failed_text.endswith('the compositor needs support in the keymapper.'), label
    return True


def test_check_keeps_the_old_warning():
    """Anything but a clean status 78 on a 'failed' service keeps the present result."""
    cases = [
        ('plain failure, status 1', _CheckRun(exit_props=_props(main_status='1')), FAILED_PART),
        ('failed with status 0', _CheckRun(exit_props=_props(result='success', main_status='0')),
            FAILED_PART),
        ('status 3', _CheckRun(exit_props=_props(main_status='3')), FAILED_PART),
        ('78 but killed by a signal', _CheckRun(exit_props=_props(result='signal', main_code='2')),
            FAILED_PART),
        ('78 with result success', _CheckRun(exit_props=_props(result='success')), FAILED_PART),
        ('activating with 78 left from before',
            _CheckRun(state='activating', exit_props=_props()),
            "is 'activating', not 'active'."),
        ('inactive with 78', _CheckRun(state='inactive', exit_props=_props()),
            "is 'inactive', not 'active'."),
        ('status with a suffix', _CheckRun(exit_props=_props(main_status='78x')), FAILED_PART),
        ('status with a space', _CheckRun(exit_props=_props(main_status=' 78')), FAILED_PART),
        ('status empty', _CheckRun(exit_props=_props(main_status='')), FAILED_PART),
        ('status of 5000 digits', _CheckRun(exit_props=_props(main_status='7' * 5000)),
            FAILED_PART),
        ('status with a leading zero', _CheckRun(exit_props=_props(main_status='078')),
            FAILED_PART),
        ('status in other digits', _CheckRun(exit_props=_props(main_status='\u0667\u0668')),
            FAILED_PART),
        ('status twice', _CheckRun(exit_props=_props() + 'ExecMainStatus=1\n'), FAILED_PART),
        ('status missing', _CheckRun(exit_props='Result=exit-code\nExecMainCode=1\n'),
            FAILED_PART),
        ('another property too', _CheckRun(exit_props=_props() + 'NRestarts=0\n'), FAILED_PART),
        ('a line without a name', _CheckRun(exit_props='78\n' + _props()), FAILED_PART),
        ('garbage', _CheckRun(exit_props='\x00\xff unit not loaded ===\n'), FAILED_PART),
        ('nothing', _CheckRun(exit_props=''), FAILED_PART),
        ('show exits non-zero', _CheckRun(exit_props=_props(), show_code=1), FAILED_PART),
        ('show times out', _CheckRun(exit_props=_props(), show_sleeps=True), FAILED_PART),
        ('no systemctl at all', _CheckRun(with_systemctl=False), UNASKED_PART),
    ]
    for label, check, expected_part in cases:
        check.run()
        passed, failed_text, failed_kind = check.result
        assert passed is False, (label, check.result)
        assert failed_kind != installer.check_kind_unsupported, (label, check.result)
        assert expected_part in failed_text, (label, check.result)
    return True


def test_check_asks_only_when_failed():
    """The last exit is asked only of a 'failed' service; an active service passes the check
    with no such question."""
    active = _CheckRun(state='active', exit_props=_props()).run()
    assert active.result == (True, None, None), active.result
    show_line = '--user show -p Result -p ExecMainCode -p ExecMainStatus toshy-config.service'
    assert active.calls.count(show_line) == 0, active.calls
    activating = _CheckRun(state='activating', exit_props=_props()).run()
    assert activating.calls.count(show_line) == 0, activating.calls
    failed = _CheckRun(exit_props=_props(main_status='1')).run()
    assert failed.calls.count(show_line) == 1, failed.calls
    return True


# The closing lines.

def _closing_lines(show_fn, failed_text, failed_kind):
    out_stream = io.StringIO()
    saved_stdout = sys.stdout
    try:
        sys.stdout = out_stream
        show_fn('==', failed_text, failed_kind)
    finally:
        sys.stdout = saved_stdout
    return out_stream.getvalue().splitlines()


def test_closing_lines_for_the_unsupported_session():
    """The new warning and the whole text, without the old warning, the log advice or the
    reboot advice, under the banner and without it; the old kinds as before."""
    check = _CheckRun(exit_props=_props()).run()
    failed_text = check.result[1]
    for show_fn in (installer.show_unconfirmed_lines, installer.show_failed_check_line):
        out_lines = _closing_lines(show_fn, failed_text, installer.check_kind_unsupported)
        label = f'{show_fn.__name__}: {out_lines!r}'
        assert out_lines[0] == f'==  >>  {UNSUPPORTED_WARNING}', label
        joined = ' '.join(out_line.split('>>  ', 1)[1] for out_line in out_lines[1:])
        assert joined == failed_text, label
        all_text = '\n'.join(out_lines)
        for absent_text in (OLD_WARNING, 'Not confirmed in this session', 'toshy-services-log',
                            'Log out and back in'):
            assert absent_text not in all_text, (absent_text, label)
    old_lines = _closing_lines(installer.show_unconfirmed_lines, FAILED_PART,
                               installer.check_kind_service)
    assert OLD_WARNING in old_lines[0], old_lines
    assert any('toshy-services-log' in out_line for out_line in old_lines), old_lines
    return True


def test_install_closing_with_status_78():
    """The whole closing of an install (finish_install_with_reboot_check()) with the service
    'failed' on status 78: no reason recorded gives the new warning and no old one; a reason
    gives the banner with the new warning under it. The line right after the check names the
    session instead of 'Could not confirm'."""
    saved_env_ctx = installer.env_ctx
    try:
        installer.env_ctx = installer.env_ctx.replace(WINDOW_MGR=WINDOW_MGR_NAME)
        for reasons in ([], ['group']):
            fake_subprocess = decision_cases._FakeSubprocess(active_answers=('failed',),
                                                             exit_props=_props())
            with decision_cases._Devices() as devices:
                closing = decision_cases._run_closing(fake_subprocess, devices, reasons=reasons,
                                                      session_type=SESSION_NAME)
            label = f'{reasons!r}: {closing.output_text!r}'
            assert closing.has_banner() == bool(reasons), label
            assert closing.count_of(UNSUPPORTED_WARNING) == 1, label
            assert closing.count_of(OLD_WARNING) == 0, label
            assert 'Could not confirm that Toshy works' not in closing.output_text, label
            assert 'Not confirmed in this session' not in closing.output_text, label
            assert closing.count_of('toshy-services-log') == 0, label
            # Once right after the check (plain lines), once in the closing ('>>' lines).
            plain_text = ' '.join(' '.join(out_line for out_line in closing.lines
                                           if '>>' not in out_line).split())
            assert plain_text.count(UNSUPPORTED_PART) == 1, label
            assert decision_cases._alert_text(closing).count(UNSUPPORTED_PART) == 1, label
    finally:
        installer.env_ctx = saved_env_ctx
    return True


# A window manager that detection did not identify.

CONFIG_DIR = os.path.join(SHIPPED_DIR, 'default-toshy-config')
CONFIG_FILES = ('toshy_config.py', 'toshy_config_barebones.py')
SECTION_START = 'env_ctx         = detect_environment()'
SECTION_END = '# Global variable to store the local machine ID'


def test_window_mgr_identified_helper():
    """Each placeholder word, in any case and with spaces, and None, a non-string, an empty
    or blank string are not identified; real names are."""
    assert env_context.WINDOW_MGR_PLACEHOLDERS == frozenset(
        ('none_detected', 'wm_unidentified_by_logic')), env_context.WINDOW_MGR_PLACEHOLDERS
    not_identified = ['wm_unidentified_by_logic', 'none_detected', '  WM_Unidentified_By_Logic ',
                      'None_Detected', '', '   ', None, 42, ['xfwl4'], b'xfwl4']
    for odd_value in not_identified:
        assert env_context.window_mgr_identified(odd_value) is False, odd_value
    for wm_name in ('xfwl4', 'kwin_wayland', 'Hyprland', 'miriway-shell', 'none'):
        assert env_context.window_mgr_identified(wm_name) is True, wm_name
    parts_cases = [
        (('x11', 'none_detected'), []),
        (('X11', None), []),
        (('X11 ', 'xfwl4'), ['session type']),
        (('Wayland', 'xfwl4'), []),
        (('wayland', 'wm_unidentified_by_logic'), ['window manager']),
        (('tty', 'sway'), ['session type']),
        ((None, ''), ['session type', 'window manager']),
        ((b'wayland', 'niri'), ['session type']),
    ]
    for (session_type, window_mgr), expected_parts in parts_cases:
        found_parts = env_context.unidentified_env_parts(session_type, window_mgr)
        assert found_parts == expected_parts, (session_type, window_mgr, found_parts)
    assert env_context.unidentified_env_parts('wayland', 'none_detected',
                                              check_window_mgr=False) == []
    return True


def _config_section(config_name):
    """The environment section of a config file: from the detection call to the comment
    after the 'environ_api' call, blank-padded so line numbers stay true."""
    with open(os.path.join(CONFIG_DIR, config_name), encoding='utf-8') as config_file:
        config_lines = config_file.read().split('\n')
    starts = [line_index for line_index, config_line in enumerate(config_lines)
              if config_line.startswith(SECTION_START)]
    ends = [line_index for line_index, config_line in enumerate(config_lines)
            if config_line.startswith(SECTION_END)]
    assert len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0], (config_name, starts, ends)
    return '\n' * starts[0] + '\n'.join(config_lines[starts[0]:ends[0]])


def _run_config_section(config_name, session_type, desktop_env, window_mgr, user_list=None):
    """Run a config's environment section with a detected context of these values. Returns
    (exit code or None, the 'environ_api' calls, the error lines)."""
    environ_calls = []
    error_lines = []
    namespace = {
        'sys':                      sys,
        'detect_environment':       lambda: env_context.EnvironmentContext(
                                        SESSION_TYPE=session_type, DESKTOP_ENV=desktop_env,
                                        WINDOW_MGR=window_mgr),
        'unidentified_env_parts':   env_context.unidentified_env_parts,
        'environ_api':              lambda **kwargs: environ_calls.append(kwargs),
        'debug':                    lambda *args, **kwargs: None,
        'error':                    lambda *args, **kwargs: error_lines.append(' '.join(
                                        str(arg) for arg in args)),
    }
    if user_list is not None:
        namespace['wlroots_compositors'] = user_list
    exit_code = None
    config_path = os.path.join(CONFIG_DIR, config_name)
    try:
        exec(compile(_config_section(config_name), config_path, 'exec'), namespace)
    except SystemExit as exit_err:
        exit_code = exit_err.code
    return exit_code, environ_calls, error_lines


def test_config_guard_retries_unidentified_wm():
    """Both configs: in a session that is not x11, a session type that is not 'wayland' (in
    any capitals) or a window manager that is not identified exits with status 1 (not 78)
    before 'environ_api', and the error names the unidentified part(s) and quotes what was
    detected. What main does with each, for comparison: the keymapper rejects every one of
    these pairs and main exits 1 for all of them, so the head matches main."""
    session_part, wm_part = 'session type', 'window manager'
    both_parts = f'{session_part} and {wm_part}'
    cases = [
        (('wayland', 'xfce', 'wm_unidentified_by_logic', None), wm_part),
        (('wayland', 'none_detected', 'none_detected', None), wm_part),
        (('wayland', 'gnome', '', None), wm_part),
        (('wayland', 'kde', None, None), wm_part),
        (('Wayland', 'xfce', 'wm_unidentified_by_logic', None), wm_part),
        (('none_detected', 'xfce', '  WM_Unidentified_By_Logic ', None), both_parts),
        (('wayland', 'mate', 42, None), wm_part),
        # A trailing space: the keymapper only lower-cases, so 'x11 ' is no x11 session to it.
        (('X11 ', 'xfce', 'none_detected', None), both_parts),
        (('none_detected', 'xfce', 'xfwl4', None), session_part),
        (('tty', 'kde', 'kwin_wayland', None), session_part),
        ((42, 'gnome', 'mutter', None), session_part),
        # The user's list picks 'wlroots': the window manager is not checked, the session is.
        (('tty', 'xfce', 'none_detected', ['Obscure', 'XFCE']), session_part),
    ]
    for config_name in CONFIG_FILES:
        for (session_type, desktop_env, window_mgr, user_list), parts_text in cases:
            label = f'{config_name}: {(session_type, desktop_env, window_mgr, user_list)!r}'
            exit_code, environ_calls, error_lines = _run_config_section(
                config_name, session_type, desktop_env, window_mgr, user_list)
            assert exit_code == 1, (exit_code, label)
            assert environ_calls == [], (environ_calls, label)
            assert len(error_lines) == 1, (error_lines, label)
            assert f"The {parts_text} of this session could not be identified (yet)." \
                in error_lines[0], (error_lines, label)
            assert f"SESSION_TYPE = '{session_type}', WINDOW_MGR = '{window_mgr}'" \
                in error_lines[0], (error_lines, label)
            # The way out is named only when it is the window manager that is missing.
            assert ("OVERRIDE_WINDOW_MGR = 'wlroots'" in error_lines[0]) \
                == (wm_part in parts_text), (error_lines, label)
    return True


def test_config_guard_passes_identified_and_x11():
    """Both configs: an identified name reaches 'environ_api' unchanged (also one the keymapper
    will refuse), an x11 session reaches it whatever the window manager, and a desktop in the
    user's 'wlroots_compositors' list still chooses 'wlroots'."""
    cases = [
        (('wayland', 'xfce', 'xfwl4', None), ('wayland', 'xfwl4')),
        (('wayland', 'none_detected', 'obscurewm', None), ('wayland', 'obscurewm')),
        (('wayland', 'kde', 'kwin_wayland', []), ('wayland', 'kwin_wayland')),
        (('x11', 'xfce', 'wm_unidentified_by_logic', None), ('x11', 'wm_unidentified_by_logic')),
        (('x11', 'lxde', None, None), ('x11', None)),
        # Capitals: the keymapper lower-cases the session type, so main used its x11 provider
        # here and the head must too.
        (('X11', 'xfce', 'wm_unidentified_by_logic', None), ('X11', 'wm_unidentified_by_logic')),
        (('x11', 'kde', 'none_detected', ['kde']), ('x11', 'wlroots')),
        (('Wayland', 'xfce', 'xfwl4', None), ('Wayland', 'xfwl4')),
        (('wayland', 'xfce', 'none_detected', ['Obscure', 'XFCE']), ('wayland', 'wlroots')),
        # What OVERRIDE_WINDOW_MGR = 'wlroots' gives, the other way out the error names.
        (('wayland', 'obscure', 'wlroots', None), ('wayland', 'wlroots')),
    ]
    for config_name in CONFIG_FILES:
        for (session_type, desktop_env, window_mgr, user_list), expected in cases:
            label = f'{config_name}: {(session_type, desktop_env, window_mgr, user_list)!r}'
            exit_code, environ_calls, error_lines = _run_config_section(
                config_name, session_type, desktop_env, window_mgr, user_list)
            assert exit_code is None, (exit_code, label)
            assert environ_calls == [{'session_type': expected[0],
                                      'wl_compositor': expected[1]}], (environ_calls, label)
            assert error_lines == [], (error_lines, label)
    return True


def test_installer_text_without_identified_wm():
    """Status 78 while the installer's own detection has a placeholder (or nothing) for the
    window manager: the text says the window manager was not identified, quotes what was
    detected, and does not advise adding a word to the list."""
    for window_mgr in ('wm_unidentified_by_logic', 'none_detected', 'NONE_DETECTED '):
        check = _CheckRun(exit_props=_props(), window_mgr=window_mgr).run()
        passed, failed_text, failed_kind = check.result
        label = f'{window_mgr!r}: {check.result!r}'
        assert passed is False and failed_kind == installer.check_kind_unsupported, label
        assert f"in this '{SESSION_NAME}' session" in failed_text, label
        assert f"could not identify the window manager itself (detected: '{window_mgr}')" \
            in failed_text, label
        assert "'toshy-services-log'" in failed_text, label
        assert 'wlroots_compositors' not in failed_text, label
        assert f"add '{window_mgr}'" not in failed_text, label
    return True


def main() -> int:
    test_fns = [
        test_units_stop_restarting_on_status_78,
        test_unit_parser_sees_wrong_section_and_value,
        test_service_script_passes_the_status_on,
        test_check_names_the_unsupported_session,
        test_check_keeps_the_old_warning,
        test_check_asks_only_when_failed,
        test_closing_lines_for_the_unsupported_session,
        test_install_closing_with_status_78,
        test_window_mgr_identified_helper,
        test_config_guard_retries_unidentified_wm,
        test_config_guard_passes_identified_and_x11,
        test_installer_text_without_identified_wm,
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
