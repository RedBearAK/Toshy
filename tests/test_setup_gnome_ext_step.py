#!/usr/bin/env python3
"""
tests/test_setup_gnome_ext_step.py

Tests for how 'setup_toshy.py' uses 'toshy_common/gnome_ext_install.py':

- gnome_extensions_step() runs only on GNOME; with '--skip-gnome-extensions' it does not call the
  D-Bus step (so no dialog and no request to extensions.gnome.org) and runs the old checks of the
  installed extension folders instead, as it does when the step was skipped for a missing bus.
- Over ssh, or without a display of its own (a TTY), the real D-Bus step does nothing to the
  shell and says why in one line, and the old checks run. The installer's own environment
  decides, not the session type env_context may guess from the process list.
- On NixOS the installer tells the step that the shell calls 'unzip' by its full path.
- After the step ran, the "read this" prompt comes once, and only for what is still missing: a
  window context extension on Wayland (not on X11), a tray icon extension anywhere.
- The end-of-install reminder about GNOME extensions is left out once the step reported a window
  context extension running.
- The step is called by "install" (run_install_sequence) and by the questions that
  "install-user-files" and "nix-install" share (ask_user_files_questions).
- The option is accepted by "install", "install-user-files" and "nix-install", sets the setting, and
  is carried into rerun advice.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_tmp_dir.py' does it: the
logger is stubbed first, and the environment, print(), sys.path and sys.prefix are put back right
after the import. Not run as root: importing the installer as root makes it exit at once.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261219'

import os
import sys
import types
import builtins
import argparse
import subprocess as subprocess_module

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.info = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
_fake_logger.FLUSH = False
_saved_logger = sys.modules.get('toshy_common.logger')
sys.modules['toshy_common.logger'] = _fake_logger

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
if _saved_logger is not None:
    sys.modules['toshy_common.logger'] = _saved_logger


_MISSING = object()


def _fresh_settings():
    """Give the installer a new InstallerSettings ('cnfg' is made only when it runs as a
    program); returns what was there, for _restore_settings()."""
    saved = getattr(installer, 'cnfg', _MISSING)
    installer.cnfg = installer.InstallerSettings()
    return saved


def _restore_settings(saved):
    if saved is _MISSING:
        del installer.cnfg
    else:
        installer.cnfg = saved


class _Patched:
    """Replaces installer attributes and the desktop values for one test, records the calls of
    the replaced functions, and puts everything back after."""

    def __init__(self, desktop, session, report=None, skip=None, distro=None):
        self.desktop = desktop
        self.session = session
        self.distro = distro
        self.step_kwargs = []
        self.report = report
        self.skip = skip
        self.calls = []
        self.lines = []

    def __enter__(self):
        self.saved = {name: getattr(installer, name) for name in
                        ('check_gnome_wayland_exts', 'check_gnome_indicator_ext', 'ask_for_attn_on_info')}
        self.saved_step = installer.gnome_ext_install.install_gnome_extensions
        self.saved_env = installer.env_ctx
        self.saved_cnfg = _fresh_settings()
        self.saved_print = installer.print      # the installer's own print(), a module global
        installer.env_ctx = installer.env_ctx.replace(DESKTOP_ENV=self.desktop, SESSION_TYPE=self.session)
        if self.distro is not None:
            installer.env_ctx = installer.env_ctx.replace(DISTRO_ID=self.distro)
        installer.cnfg.skip_gnome_exts = self.skip
        installer.cnfg.gnome_wc_ext_active = None
        for name in self.saved:
            setattr(installer, name, self.recorder(name))

        def fake_step(session_type, own_session, out=print, **kwargs):
            self.calls.append(('install_gnome_extensions', session_type))
            self.step_kwargs.append(kwargs)
            return self.report
        installer.gnome_ext_install.install_gnome_extensions = fake_step
        installer.print = lambda *args, **kwargs: self.lines.append(' '.join(str(arg) for arg in args))
        return self

    def recorder(self, name):
        def record(*args, **kwargs):
            self.calls.append((name,))
        return record

    def __exit__(self, *exc_info):
        installer.print = self.saved_print
        for name, value in self.saved.items():
            setattr(installer, name, value)
        installer.gnome_ext_install.install_gnome_extensions = self.saved_step
        installer.env_ctx = self.saved_env
        _restore_settings(self.saved_cnfg)
        return False

    def names(self):
        return [call[0] for call in self.calls]


def make_report(ran=True, window_context=True, tray=True):
    report = installer.gnome_ext_install.StepReport()
    report.ran = ran
    report.window_context_active = window_context
    report.tray_active = tray
    return report


def test_only_on_gnome():
    for desktop in ('kde', 'cinnamon', 'budgie'):
        with _Patched(desktop, 'wayland', make_report()) as patched:
            installer.gnome_extensions_step()
        assert patched.calls == [], (desktop, patched.calls)
    return True


def test_nixos_shell_calls_unzip_by_full_path():
    # NixOS's GNOME Shell calls 'unzip' by its store path: the installer says so to the step, which
    # then does not look for 'unzip' on PATH. Other distros, Nix on them included, do not.
    for distro, expected in (('nixos', True), ('fedora', False), ('opensuse-tumbleweed', False),
                                ('ubuntu', False), ('nixos', True)):
        with _Patched('gnome', 'wayland', make_report(), distro=distro) as patched:
            installer.gnome_extensions_step()
        assert [kwargs.get('unzip_by_full_path') for kwargs in patched.step_kwargs] == [expected], \
            (distro, patched.step_kwargs)
    return True


def test_skip_option_and_unreachable_shell_use_old_checks():
    cases = [
        (True, None, 'wayland', ['check_gnome_wayland_exts', 'check_gnome_indicator_ext']),
        (True, None, 'x11', ['check_gnome_indicator_ext']),
        (None, make_report(ran=False), 'wayland',
            ['install_gnome_extensions', 'check_gnome_wayland_exts', 'check_gnome_indicator_ext']),
    ]
    for skip, report, session, expected in cases:
        with _Patched('gnome', session, report, skip=skip) as patched:
            installer.gnome_extensions_step()
            assert installer.cnfg.gnome_wc_ext_active is None
        assert patched.names() == expected, (skip, session, patched.names())
        if skip:
            assert any("'--skip-gnome-extensions' was given" in line for line in patched.lines), patched.lines
    return True


class _AbsentShellBus:
    """A bus whose session has no GNOME Shell: records each use, so a test can tell whether the
    step went past its own-session check."""

    def __init__(self):
        self.used = []

    def shell_version(self):
        self.used.append('shell_version')
        return installer.gnome_ext_install.CallResult(
            error_name='org.freedesktop.DBus.Error.ServiceUnknown', error_text='no shell here')

    def __getattr__(self, name):
        self.used.append(name)
        raise AssertionError(f"unexpected bus use: '{name}'")


_SESSION_VARIABLES = ('WAYLAND_DISPLAY', 'DISPLAY', 'SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY',
                        'XDG_SESSION_TYPE')
_SSH_CONNECTION = '192.0.2.7 51234 192.0.2.20 22'


def _session_type_from_process_list(environ):
    """SESSION_TYPE as env_context derives it with 'environ', when the process list shows a
    Wayland desktop (GDM's 'gdm-wayland-session' and an 'Xwayland' of the same user)."""
    from toshy_common import env_context

    class StandInSubprocess:
        CalledProcessError = subprocess_module.CalledProcessError

        @staticmethod
        def check_output(cmd_lst, **kwargs):
            assert cmd_lst == ['ps', 'ax'], cmd_lst
            return (b'  PID TTY STAT TIME COMMAND\n'
                    b' 1840 tty2 Ssl+ 0:00 /usr/libexec/gdm-wayland-session --register-session gnome-session\n'
                    b' 1902 ? Ssl 2:13 /usr/bin/gnome-shell\n'
                    b' 2210 ? Sl 0:01 /usr/bin/Xwayland :0 -rootless -noreset\n'
                    b' 3005 pts/3 Ss 0:00 -bash\n')

    class StandInTime:
        @staticmethod
        def sleep(seconds):
            pass
    saved = (env_context.subprocess, env_context.time, dict(os.environ))
    try:
        env_context.subprocess, env_context.time = StandInSubprocess, StandInTime
        os.environ.clear()
        os.environ.update(environ)
        info = env_context.EnvironmentInfo()
        info._get_session_type()
        return info.SESSION_TYPE
    finally:
        env_context.subprocess, env_context.time = saved[0], saved[1]
        os.environ.clear()
        os.environ.update(saved[2])


def test_own_session_decides_and_old_checks_run_on_skip():
    # The installer's own environment decides, never the session type guessed from the process
    # list. Each case: variables set, session type in effect, expected word, whether it runs.
    tty_environ = {'XDG_SESSION_TYPE': 'tty'}
    guessed_type = _session_type_from_process_list(tty_environ)
    assert guessed_type == 'wayland', guessed_type      # the guess that must play no part
    cases = [
        ('local Wayland', {'WAYLAND_DISPLAY': 'wayland-0', 'XDG_SESSION_TYPE': 'wayland'}, 'wayland', True, ''),
        ('startx X11', {'DISPLAY': ':0', 'XDG_SESSION_TYPE': 'tty'}, 'x11', True, ''),
        ('ssh without display', {'SSH_CONNECTION': _SSH_CONNECTION, 'SSH_TTY': '/dev/pts/3',
                                    'XDG_SESSION_TYPE': 'tty'}, 'wayland', False, 'over ssh'),
        ('ssh -X', {'SSH_CONNECTION': _SSH_CONNECTION, 'DISPLAY': 'localhost:10.0',
                    'XDG_SESSION_TYPE': 'tty'}, 'x11', False, 'over ssh'),
        ('ssh client only', {'SSH_CLIENT': '192.0.2.7 51234 22', 'WAYLAND_DISPLAY': 'wayland-1'},
            'wayland', False, 'over ssh'),
        ('bare TTY, desktop running', tty_environ, guessed_type, False, 'no display of its own'),
        ('empty variables', {'WAYLAND_DISPLAY': '', 'DISPLAY': '', 'SSH_CONNECTION': '', 'SSH_CLIENT': '',
                                'SSH_TTY': '', 'XDG_SESSION_TYPE': 'tty'}, 'x11', False, 'no display of its own'),
        ('empty ssh variables, local display', {'WAYLAND_DISPLAY': 'wayland-1', 'SSH_CONNECTION': '',
                                                'SSH_TTY': ' '}, 'wayland', True, ''),
    ]
    saved_environ = dict(os.environ)
    try:
        for label, environ, session, runs, seen in cases:
            for name in _SESSION_VARIABLES:
                os.environ.pop(name, None)
            os.environ.update(environ)
            bus = _AbsentShellBus()
            with _Patched('gnome', session) as patched:
                real_step = patched.saved_step

                def step_with_bus(session_type, own_session, out=print, **kwargs):
                    patched.calls.append(('install_gnome_extensions', session_type))
                    return real_step(session_type, own_session, out=out, bus=bus,
                                        which=lambda name: f'/usr/bin/{name}')
                installer.gnome_ext_install.install_gnome_extensions = step_with_bus
                installer.gnome_extensions_step()
                wc_flag = installer.cnfg.gnome_wc_ext_active
            assert bus.used == (['shell_version'] if runs else []), (label, bus.used)
            # Skipped either way here (no shell on this bus): the old checks run
            old_checks = (['check_gnome_wayland_exts'] if session == 'wayland' else []) + ['check_gnome_indicator_ext']
            assert patched.names() == ['install_gnome_extensions'] + old_checks, (label, patched.names())
            assert wc_flag is None
            step_lines = [line for line in patched.lines if line.strip()]
            assert len(step_lines) == 1, (label, patched.lines)
            if runs:
                assert 'GNOME Shell is not running on this session bus' in step_lines[0], (label, step_lines)
            else:
                assert seen in step_lines[0], (label, step_lines)
                assert 'run the installer again from a terminal inside the GNOME session' in step_lines[0]
    finally:
        os.environ.clear()
        os.environ.update(saved_environ)
    return True


def test_prompt_only_for_what_is_missing():
    cases = [
        ('wayland', make_report(), []),
        ('wayland', make_report(window_context=False), ['ask_for_attn_on_info']),
        ('x11', make_report(window_context=False), []),
        ('wayland', make_report(window_context=False, tray=False), ['ask_for_attn_on_info']),
        ('x11', make_report(tray=False), ['ask_for_attn_on_info']),
    ]
    for session, report, expected_after in cases:
        with _Patched('gnome', session, report) as patched:
            installer.gnome_extensions_step()
            wc_flag = installer.cnfg.gnome_wc_ext_active
        assert patched.names() == ['install_gnome_extensions'] + expected_after, (session, patched.names())
        assert wc_flag is report.window_context_active
        text = '\n'.join(patched.lines)
        assert ('No window context extension is running' in text) == (session == 'wayland'
                                                                        and not report.window_context_active)
        assert ('No tray icon extension is running' in text) == (not report.tray_active)
    return True


def test_end_reminder_follows_the_step():
    saved_env = installer.env_ctx
    saved_cnfg = _fresh_settings()
    try:
        cases = [('gnome', 'wayland', True, None, False), ('gnome', 'wayland', False, None, True),
                    ('gnome', 'wayland', None, None, True), ('gnome', 'x11', None, None, False),
                    ('kde', 'wayland', None, None, False), ('gnome', 'wayland', True, True, True)]
        for desktop, session, wc_flag, remind, expected in cases:
            installer.env_ctx = saved_env.replace(DESKTOP_ENV=desktop, SESSION_TYPE=session)
            installer.cnfg.gnome_wc_ext_active, installer.cnfg.remind_extensions = wc_flag, remind
            assert installer.gnome_extensions_reminder_due() is expected, (desktop, session, wc_flag, remind)
    finally:
        installer.env_ctx = saved_env
        _restore_settings(saved_cnfg)
    source_text = open(installer.__file__).read()
    assert source_text.count('if gnome_extensions_reminder_due():') == 2     # both end-of-run reminders
    return True


class _Stop(Exception):
    pass


def test_option_on_three_commands():
    runners = {'install': 'run_install_sequence', 'install-user-files': 'run_user_files_sequence',
                'nix-install': 'run_nix_install_sequence'}
    saved = {name: getattr(installer, name) for name in runners.values()}
    saved_argv = list(sys.argv)
    saved_cnfg = _fresh_settings()
    seen = []
    try:
        for name in runners.values():
            def runner(cnfg, name=name):
                seen.append((name, cnfg.skip_gnome_exts, list(cnfg.given_options)))
                raise _Stop()
            setattr(installer, name, runner)
        for command in ('install', 'nix-install', 'install-user-files'):
            for given in (['--skip-gnome-extensions'], []):
                installer.cnfg.skip_gnome_exts = None
                sys.argv = ['setup_toshy.py', command] + given
                try:
                    installer.main()
                except _Stop:
                    pass
        assert [(name, flag) for name, flag, _opts in seen] == [
            ('run_install_sequence', True), ('run_install_sequence', None),
            ('run_nix_install_sequence', True), ('run_nix_install_sequence', None),
            ('run_user_files_sequence', True), ('run_user_files_sequence', None)], seen
        assert ('--skip-gnome-extensions', None) in seen[0][2] and seen[1][2] == []
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        sys.argv = saved_argv
        _restore_settings(saved_cnfg)
    args = argparse.Namespace(skip_gnome_extensions=True, fancy_pants=True)
    assert installer.given_cli_options(args) == [('--fancy-pants', None), ('--skip-gnome-extensions', None)]
    assert '--skip-gnome-extensions' in installer.SHARED_INSTALL_OPTIONS
    return True


class _Reached(Exception):
    """Raised by a stubbed step after the GNOME extension step, to stop the run there."""


def _run_with_stubs(run_fn, stubs):
    """Run run_fn() with installer attributes replaced by stubs (name -> function) and the
    desktop set to GNOME Wayland; returns the names of the stubs called, in order."""
    reached = []
    saved = {name: getattr(installer, name) for name in stubs}
    saved_env = installer.env_ctx
    saved_cnfg = _fresh_settings()
    try:
        installer.env_ctx = saved_env.replace(DESKTOP_ENV='gnome', SESSION_TYPE='wayland', DISTRO_ID='fedora')
        for name, stub_fn in stubs.items():
            def recorder(*args, name=name, stub_fn=stub_fn, **kwargs):
                reached.append(name)
                return stub_fn()
            setattr(installer, name, recorder)
        try:
            run_fn()
        except _Reached:
            pass
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        installer.env_ctx = saved_env
        _restore_settings(saved_cnfg)
    return reached


def _stop():
    raise _Reached()


def test_install_sequence_calls_the_step():
    # Drives the real run_install_sequence() up to the step after the GNOME extension step
    def run_install():
        installer.cnfg.prep_only = False
        installer.cnfg.skip_update_check = True
        installer.run_install_sequence(installer.cnfg)
    stubs = {
        'runtime_link_state':           lambda: ('/nonexistent/toshy-runtime', 'absent'),
        'config_folder_state':          lambda: ('folder', None),
        'ask_admin_capability':         lambda: None,
        'dot_Xmodmap_warning':          lambda: None,
        'get_environment_info':         lambda: None,
        'get_supported_distro_ids_lst': lambda: ['fedora', 'ubuntu', 'arch'],
        'gnome_extensions_step':        lambda: None,
        'check_kde_app_switcher':       _stop,
        'check_polo_window_info':       _stop,
        'elevate_privileges':           _stop,
    }
    reached = _run_with_stubs(run_install, stubs)
    assert reached[-2:] == ['gnome_extensions_step', 'check_polo_window_info'], reached
    assert reached.count('gnome_extensions_step') == 1, reached
    return True


def test_user_files_questions_call_the_step():
    # "install-user-files" and "nix-install" both ask these questions
    stubs = {'gnome_extensions_step': lambda: None, 'check_kde_app_switcher': _stop}
    reached = _run_with_stubs(installer.ask_user_files_questions, stubs)
    assert reached == ['gnome_extensions_step'], reached
    return True


def main():
    test_fns = [
        test_only_on_gnome,
        test_nixos_shell_calls_unzip_by_full_path,
        test_skip_option_and_unreachable_shell_use_old_checks,
        test_own_session_decides_and_old_checks_run_on_skip,
        test_prompt_only_for_what_is_missing,
        test_end_reminder_follows_the_step,
        test_option_on_three_commands,
        test_install_sequence_calls_the_step,
        test_user_files_questions_call_the_step,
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
