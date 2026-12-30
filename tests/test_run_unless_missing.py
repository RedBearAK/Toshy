#!/usr/bin/env python3
"""
tests/test_run_unless_missing.py

Checks run_unless_missing() in 'setup_toshy.py', the wrapper the installer puts around
commands that may be absent on some supported system. It must hand the call through
unchanged when the program exists, report a missing program by name and return None, and
let every other error through: a non-zero exit, a file that is not executable, a missing
working folder, a script whose '#!' interpreter is missing, and an empty command list.
Also checks what is built on it: the list of skipped tasks and the closing lines that use
it, the uninstall's fallback to the scripts shipped beside the installer, the KWin script
step's rule for a missing tool, and the uninstall's KWin script removal without the
package tool.

'setup_toshy.py' is imported as a module, the same way 'test_runtime_link_state.py' does it
(its install sequence runs only under "__main__"); the environment, print(), sys.path and
sys.prefix are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261228'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile
import subprocess
import contextlib

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, shipped_dir_in     # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix

from tests.installer_names import whole_installer     # noqa: E402
installer = whole_installer(installer)
shutil.rmtree(_import_runtime_dir, ignore_errors=True)


class _StrictOut(io.TextIOWrapper):
    """A stdout that encodes as UTF-8 strictly, as a terminal would: a lone surrogate in a
    message raises here instead of passing unnoticed."""
    def __init__(self):
        super().__init__(io.BytesIO(), encoding='utf-8', errors='strict', write_through=True)

    def getvalue(self):
        return self.buffer.getvalue().decode('utf-8')


def _strict_text(*args):
    text = ' '.join(str(arg) for arg in args)
    text.encode('utf-8')        # strict, like a real logger's output
    return text


def _call(call, cmd_lst, task, **kwargs):
    """Run the helper and return (result, printed text)."""
    printed = _StrictOut()
    with contextlib.redirect_stdout(printed):
        result = installer.run_unless_missing(call, cmd_lst, task, **kwargs)
    return result, printed.getvalue()


def _write_script(folder, name, text, mode=0o755):
    path = os.path.join(folder, name)
    with open(path, 'w') as script_file:
        script_file.write(text)
    os.chmod(path, mode)
    return path


def test_found_program_passes_result_through():
    result, printed = _call(subprocess.run, ['sh', '-c', 'echo walnut; exit 0'], 'a found task',
                            stdout=subprocess.PIPE, universal_newlines=True, check=True)
    assert isinstance(result, subprocess.CompletedProcess), f'got {result!r}'
    assert result.stdout == 'walnut\n', f'stdout {result.stdout!r}'
    assert printed == '', f'printed {printed!r}'
    return True


def test_found_program_through_popen():
    process, printed = _call(subprocess.Popen, ['sh', '-c', 'echo chestnut'], 'a popen task',
                                stdout=subprocess.PIPE)
    out, _ = process.communicate()
    assert out == b'chestnut\n', f'stdout {out!r}'
    assert printed == ''
    return True


def test_missing_bare_name_is_reported():
    result, printed = _call(subprocess.run, ['toshy-no-such-command-anywhere', '--flag'],
                            'the hazel step', check=True)
    assert result is None, f'got {result!r}'
    assert printed == "Skipped the hazel step: command 'toshy-no-such-command-anywhere' not found.\n", (
        f'printed {printed!r}')
    return True


def test_missing_absolute_path_is_reported():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        gone_path = os.path.join(scratch, 'bin', 'toshy-config-stop')
        result, printed = _call(subprocess.run, [gone_path], 'stopping the pecan config')
        assert result is None
        assert f"command '{gone_path}' not found" in printed, f'printed {printed!r}'
        # A path from outside the program is printed through ascii(): no raw control or
        # non-ASCII characters reach the terminal.
        odd_path = os.path.join(scratch, 'caf\u00e9', 'toshy\x1b[2Jstop')
        result, printed = _call(subprocess.run, [odd_path], 'stopping the walnut config')
        assert result is None
        assert printed == f"Skipped stopping the walnut config: command {ascii(odd_path)} not found.\n", (
            f'printed {printed!r}')
        assert '\x1b' not in printed and '\u00e9' not in printed
        return True
    finally:
        shutil.rmtree(scratch)


def test_missing_name_on_the_calls_own_path():
    """A program found only on the PATH given in 'env' counts as present; one missing from
    that PATH counts as missing even when the installer's own PATH has it."""
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        _write_script(scratch, 'toshy-almond-tool', '#!/bin/sh\necho almond\n')
        env_with = dict(os.environ, PATH=scratch + os.pathsep + os.environ.get('PATH', ''))
        result, printed = _call(subprocess.run, ['toshy-almond-tool'], 'the almond step',
                                env=env_with, stdout=subprocess.PIPE)
        assert result.stdout == b'almond\n' and printed == ''
        env_without = dict(os.environ, PATH=os.path.join(scratch, 'empty-folder'))
        result, printed = _call(subprocess.run, ['sh', '-c', 'true'], 'the cashew step',
                                env=env_without)
        assert result is None, f'got {result!r}'
        assert "command 'sh' not found" in printed, f'printed {printed!r}'
        return True
    finally:
        shutil.rmtree(scratch)


def test_not_executable_raises_permission_error():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        plain_path = _write_script(scratch, 'not-executable.sh', '#!/bin/sh\nexit 0\n', mode=0o644)
        try:
            _call(subprocess.run, [plain_path], 'the walnut step')
        except PermissionError:
            return True
        raise AssertionError('no PermissionError for a file without the execute bit')
    finally:
        shutil.rmtree(scratch)


def test_nonzero_exit_passes_through():
    try:
        _call(subprocess.run, ['sh', '-c', 'exit 3'], 'the brazil step', check=True)
    except subprocess.CalledProcessError as proc_err:
        assert proc_err.returncode == 3 and proc_err.cmd == ['sh', '-c', 'exit 3']
    else:
        raise AssertionError('CalledProcessError was swallowed')
    result, printed = _call(subprocess.run, ['sh', '-c', 'exit 5'], 'the brazil step')
    assert result.returncode == 5 and printed == ''
    return True


def test_missing_cwd_is_not_reported_as_missing_command():
    try:
        _call(subprocess.run, ['sh', '-c', 'true'], 'the peanut step',
                cwd='/nonexistent-toshy-test-folder')
    except FileNotFoundError:
        return True
    raise AssertionError('a missing working folder was reported as a missing command')


def test_missing_interpreter_is_not_reported_as_missing_command():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        script_path = _write_script(scratch, 'orphan.sh',
                                    '#!/nonexistent-toshy-test-folder/bash\nexit 0\n')
        try:
            _call(subprocess.run, [script_path], 'the orphan step')
        except FileNotFoundError:
            return True
        raise AssertionError('a script with a missing interpreter was reported as missing')
    finally:
        shutil.rmtree(scratch)


def test_empty_command_list_raises_like_subprocess():
    try:
        subprocess.run([])
    except Exception as direct_err:
        expected_type = type(direct_err)
    else:
        raise AssertionError('subprocess.run([]) did not raise')
    try:
        _call(subprocess.run, [], 'the empty step')
    except expected_type:
        return True
    raise AssertionError(f'expected {expected_type.__name__} for an empty command list')


_ABSENT = object()


class _Patched:
    """Set attributes on the installer module (and PATH) for one test, then put them back."""
    def __init__(self, path_dirs=None, restore_skips=True, **attrs):
        self.attrs = attrs
        self.path_dirs = path_dirs
        self.restore_skips = restore_skips

    def __enter__(self):
        self.saved = {name: getattr(installer, name, _ABSENT) for name in self.attrs}
        for name, value in self.attrs.items():
            setattr(installer, name, value)
        self.saved_path = os.environ.get('PATH')
        if self.path_dirs is not None:
            os.environ['PATH'] = os.pathsep.join(self.path_dirs)
        self.saved_skips = list(installer.skipped_tasks_lst)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _ABSENT:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        if self.saved_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = self.saved_path
        if self.restore_skips:
            installer.skipped_tasks_lst[:] = self.saved_skips
        return False


def _stub_bin(folder, *names, log_path=None):
    """Executable stand-ins that log their arguments (one line per call) and exit 0."""
    os.makedirs(folder, exist_ok=True)
    for name in names:
        log_line = f'echo "{name} $*" >> "{log_path}"\n' if log_path else ''
        _write_script(folder, name, f'#!/bin/sh\n{log_line}exit 0\n')
    return folder


def _captured(fn, *args):
    """Run fn and return (stdout text, error() texts, exit code or None)."""
    errors = []
    printed = _StrictOut()
    exit_code = None

    def fake_shutdown(code):
        raise SystemExit(code)
    with _Patched(restore_skips=False, error=lambda *args, **kwargs: errors.append(_strict_text(*args)),
                    safe_shutdown=fake_shutdown):
        with contextlib.redirect_stdout(printed):
            try:
                fn(*args)
            except SystemExit as exit_err:
                exit_code = exit_err.code
    return printed.getvalue(), errors, exit_code


def test_skips_are_recorded():
    with _Patched():
        before = len(installer.skipped_tasks_lst)
        _call(subprocess.run, ['sh', '-c', 'true'], 'the found step')
        _call(subprocess.run, ['toshy-no-such-command-cashew'], 'the cashew step')
        _call(subprocess.run, ['/nonexistent-toshy-test-folder/hazelnut'], 'the hazelnut step')
        _call(subprocess.run, ['sh', '-c', 'exit 3'], 'the failing step')
        skipped = installer.skipped_tasks_since(before)
        assert skipped == ['the cashew step', 'the hazelnut step'], skipped
    return True


def test_task_end_line_names_skips():
    with _Patched():
        before = len(installer.skipped_tasks_lst)
        printed = _StrictOut()
        with contextlib.redirect_stdout(printed):
            installer.show_task_completed_msg(before)
        assert 'successfully' in printed.getvalue(), printed.getvalue()
        _call(subprocess.run, ['toshy-no-such-command-almond'], 'the almond step')
        printed = _StrictOut()
        with contextlib.redirect_stdout(printed):
            installer.show_task_completed_msg(before)
            installer.show_task_completed_msg()
        first, second = printed.getvalue().splitlines()
        assert 'successfully' not in first and 'skipped: the almond step' in first, first
        assert 'successfully' in second, second
    return True


def _kde_env(session_type):
    return types.SimpleNamespace(DESKTOP_ENV='kde', DE_MAJ_VER='6', SESSION_TYPE=session_type,
                                    WINDOW_MGR='kwin_wayland', DISTRO_ID='fedora')


def test_remove_desktop_tweaks_reports_skips():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        stubs = dict(env_ctx=_kde_env('wayland'),
                        cnfg=types.SimpleNamespace(separator='=' * 8, barebones_config=False,
                                                    valid_KDE_vers=['6', '5', '4', '3']),
                        is_barebones_config_file=lambda: False,
                        polo_gsettings_schema_installed=lambda: False,
                        do_kwin_reconfigure=lambda: None)
        with _Patched(path_dirs=[os.path.join(scratch, 'empty')], **stubs):
            printed, errors, exit_code = _captured(installer.remove_desktop_tweaks)
        assert 'Removed known desktop tweaks' not in printed and 'successfully' not in printed, printed
        assert "skipped: removing the KDE Meta key tweak; removing the KDE task switcher tweak" in printed, printed
        with _Patched(path_dirs=[_stub_bin(os.path.join(scratch, 'bin'), 'kwriteconfig6')], **stubs):
            printed, errors, exit_code = _captured(installer.remove_desktop_tweaks)
        assert 'Removed known desktop tweaks applied by installer.' in printed, printed
        assert 'successfully' in printed and 'skipped' not in printed, printed
        return True
    finally:
        shutil.rmtree(scratch)


SHIPPED_SCRIPTS = [('scripts', 'bin', 'toshy-config-stop.sh'),
                    ('scripts', 'bin', 'toshy-services-stop.sh'),
                    ('scripts', 'bin', 'toshy-systemd-remove.sh'),
                    ('scripts', 'toshy-desktopapps-remove.sh'),
                    ('scripts', 'toshy-bincommands-remove.sh')]


def test_uninstall_scripts_fall_back_to_shipped_copies():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        installed = os.path.join(scratch, 'toshy-config-stop')
        os.symlink(os.path.join(scratch, 'gone', 'toshy-config-stop.sh'), installed)
        shipped = installer.installed_or_shipped_script(installed, *SHIPPED_SCRIPTS[0])
        assert shipped == os.path.join(shipped_dir_in(installer.this_file_dir), *SHIPPED_SCRIPTS[0]), shipped
        real = _write_script(scratch, 'toshy-services-stop', '#!/bin/sh\nexit 0\n')
        assert installer.installed_or_shipped_script(real, *SHIPPED_SCRIPTS[1]) == real
        for parts in SHIPPED_SCRIPTS:
            path = os.path.join(SHIPPED_DIR, *parts)
            assert os.access(path, os.X_OK), f'{path} is not an executable file'
            with open(path) as script_file:
                text = ''.join(line for line in script_file if not line.lstrip().startswith('#'))
            # Each works from $HOME alone: nothing in it reads the config folder.
            for config_ref in ('.config/toshy', 'TOSHY_CONFIG', 'TOSHY_PROGRAM', 'toshy-runtime-env'):
                assert config_ref not in text, f'{parts[-1]} uses {config_ref!r}'
        return True
    finally:
        shutil.rmtree(scratch)


def _kwin_step(session_type, tool_names):
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        bin_dir = _stub_bin(os.path.join(scratch, 'bin'), *tool_names)

        def no_tmp_dir():
            raise AssertionError('the KWin step went past its tool check')
        with _Patched(path_dirs=[bin_dir], restore_skips=False, env_ctx=_kde_env(session_type),
                        cnfg=types.SimpleNamespace(separator='=' * 8, toshy_dir_path=scratch,
                                                    valid_KDE_vers=['6', '5', '4', '3']),
                        installer_tmp_dir=no_tmp_dir):
            return _captured(installer.setup_kwin_dbus_script)
    finally:
        shutil.rmtree(scratch)


def test_kwin_step_rule_for_a_missing_tool():
    printed, errors, exit_code = _kwin_step('x11', ['kwriteconfig6'])
    assert exit_code is None and 'Skipped the Toshy KWin script' in printed, (printed, errors)
    assert 'Wayland session needs it' in printed and "'kpackagetool6'" in printed, printed
    for session_type in ('wayland', 'none_detected', 'mir'):
        printed, errors, exit_code = _kwin_step(session_type, ['kwriteconfig6'])
        joined = ' '.join(errors)
        assert exit_code == 1, (session_type, printed, errors)
        assert f"session type: '{session_type}'" in joined and "'kpackagetool6'" in joined, joined
    printed, errors, exit_code = _kwin_step('wayland', ['kpackagetool6'])
    assert exit_code == 1 and "Command 'kwriteconfig6' not found" in ' '.join(errors), errors
    printed, errors, exit_code = _kwin_step('wayland', [])
    assert exit_code == 1 and "Commands 'kpackagetool6' and 'kwriteconfig6'" in ' '.join(errors), errors
    printed, errors, exit_code = _kwin_step('x11', [])
    assert exit_code is None and "'kpackagetool6' and 'kwriteconfig6'" in printed, printed
    return True


def test_uninstall_kwin_script_removal_without_kpackagetool():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        script_dir = os.path.join(scratch, '.local', 'share', 'kwin', 'scripts', 'toshy-kwin-pecan')
        os.makedirs(os.path.join(script_dir, 'contents'))
        log_path = os.path.join(scratch, 'calls.log')
        with _Patched(path_dirs=[os.path.join(scratch, 'empty')], home_dir=scratch):
            before = len(installer.skipped_tasks_lst)
            printed, errors, exit_code = _captured(installer.remove_kwin_script_without_kpackagetool,
                                                    'toshy-kwin-pecan', 'kpackagetool6', 'kwriteconfig6')
            skipped = installer.skipped_tasks_since(before)
        assert not os.path.exists(script_dir) and errors == [], (printed, errors)
        assert "Skipped resetting the Toshy KWin script's key in 'kwinrc': command 'kwriteconfig6' not found" in printed, printed
        assert skipped == ["resetting the Toshy KWin script's key in 'kwinrc'"], skipped
        bin_dir = _stub_bin(os.path.join(scratch, 'bin'), 'kwriteconfig6', log_path=log_path)
        with _Patched(path_dirs=[bin_dir], home_dir=scratch):
            printed, errors, exit_code = _captured(installer.remove_kwin_script_without_kpackagetool,
                                                    'toshy-kwin-pecan', 'kpackagetool6', 'kwriteconfig6')
        with open(log_path) as log_file:
            calls = log_file.read()
        assert calls == 'kwriteconfig6 --file kwinrc --group Plugins --key toshy-kwin-pecanEnabled --delete\n', calls
        assert 'No Toshy KWin script folder' in printed and "Reset the Toshy KWin script's key" in printed, printed
        return True
    finally:
        shutil.rmtree(scratch)


def test_kwin_fallback_with_a_non_utf8_home():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        home = os.path.join(scratch, 'home\udcff')
        script_dir = os.path.join(home, '.local', 'share', 'kwin', 'scripts', 'toshy-kwin-pecan')
        os.makedirs(script_dir)
        with _Patched(path_dirs=[os.path.join(scratch, 'empty')], home_dir=home):
            printed, errors, exit_code = _captured(installer.remove_kwin_script_without_kpackagetool,
                                                    'toshy-kwin-pecan', 'kpackagetool6', 'kwriteconfig6')
        assert not os.path.exists(script_dir) and errors == [], (printed, errors)
        assert 'home\\udcff' in printed, printed
        return True
    finally:
        shutil.rmtree(scratch)


def test_kwin_fallback_with_an_undetected_kde_version():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        script_dir = os.path.join(scratch, '.local', 'share', 'kwin', 'scripts', 'toshy-kwin-pecan')
        os.makedirs(script_dir)
        with _Patched(path_dirs=[os.path.join(scratch, 'empty')], home_dir=scratch):
            before = len(installer.skipped_tasks_lst)
            printed, errors, exit_code = _captured(installer.remove_kwin_script_without_kpackagetool,
                                                    'toshy-kwin-pecan', None, None)
            skipped = installer.skipped_tasks_since(before)
        assert not os.path.exists(script_dir) and errors == [], (printed, errors)
        assert 'None' not in printed and printed.lower().count('the kde version could not be detected') == 2, printed
        assert skipped == ["resetting the Toshy KWin script's key in 'kwinrc'"], skipped
        return True
    finally:
        shutil.rmtree(scratch)


def test_kwin_x11_skip_is_counted():
    with _Patched():
        before = len(installer.skipped_tasks_lst)
        printed, errors, exit_code = _kwin_step('x11', ['kwriteconfig6'])
        skipped = installer.skipped_tasks_since(before)
    assert skipped == ['the Toshy KWin script'], skipped
    assert 'Task completed, but skipped: the Toshy KWin script' in printed, printed
    return True


def test_dwt_quirk_skip_ends_with_skipped_line():
    scratch = tempfile.mkdtemp(prefix='toshy-missing-cmd-test-')
    try:
        with _Patched(path_dirs=[os.path.join(scratch, 'empty')],
                        cnfg=types.SimpleNamespace(separator='=' * 8, priv_elev_cmd='sudo')):
            printed, errors, exit_code = _captured(installer.install_libinput_dwt_quirk)
        assert "command 'bash' not found" in printed, printed
        assert 'Task completed, but skipped: the libinput DWT quirk' in printed, printed
        return True
    finally:
        shutil.rmtree(scratch)


def _install_banner(skips):
    settings = types.SimpleNamespace(sep_char='=', separator='=' * 8, should_reboot=False,
                                        autostart_tray_icon=False, remind_extensions=False,
                                        polo_relogin_needed=False, gnome_ext_relogin_needed=False,
                                        reboot_reasons=[],
                                        dwt_quirk_installed=None, init_system='runit',
                                        uinput_loads_at_boot=None,
                                        login_start_line='')
    with _Patched(cnfg=settings, env_ctx=_kde_env('x11'), reboot_marker_present=lambda: False,
                    polo_helper_needs_relogin=lambda: False,
                    systemd_services_in_use=lambda: False):
        installer.skipped_tasks_lst[:] = skips
        printed, errors, exit_code = _captured(installer.finish_install_with_reboot_check)
        settings.should_reboot = True
        with _Patched(reboot_marker_present=lambda: True,
                        create_reboot_marker=lambda: None, show_reboot_prompt=lambda: None):
            printed_reboot, errors, exit_code = _captured(installer.finish_install_with_reboot_check)
    return printed, printed_reboot


def test_install_banner_names_skips():
    for printed in _install_banner([]):
        assert 'Toshy install complete.' in printed and 'skipped' not in printed, printed
    for printed in _install_banner(['the Toshy KWin script', 'refreshing the font cache']):
        assert 'Toshy install complete' not in printed, printed
        assert ('Toshy install finished, but skipped: the Toshy KWin script; refreshing the '
                'font cache.') in printed, printed
        assert 'run the installer again' in printed, printed
    return True


def main() -> int:
    test_fns = [
        test_found_program_passes_result_through,
        test_found_program_through_popen,
        test_missing_bare_name_is_reported,
        test_missing_absolute_path_is_reported,
        test_missing_name_on_the_calls_own_path,
        test_not_executable_raises_permission_error,
        test_nonzero_exit_passes_through,
        test_missing_cwd_is_not_reported_as_missing_command,
        test_missing_interpreter_is_not_reported_as_missing_command,
        test_empty_command_list_raises_like_subprocess,
        test_skips_are_recorded,
        test_task_end_line_names_skips,
        test_remove_desktop_tweaks_reports_skips,
        test_uninstall_scripts_fall_back_to_shipped_copies,
        test_kwin_step_rule_for_a_missing_tool,
        test_uninstall_kwin_script_removal_without_kpackagetool,
        test_kwin_fallback_with_a_non_utf8_home,
        test_kwin_fallback_with_an_undetected_kde_version,
        test_kwin_x11_skip_is_counted,
        test_dwt_quirk_skip_ends_with_skipped_line,
        test_install_banner_names_skips,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
