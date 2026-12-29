#!/usr/bin/env python3
"""
tests/test_setup_gnome_ext_step.py

Tests for how 'setup_toshy.py' uses 'toshy_common/gnome_ext_install.py':

- gnome_extensions_step() lets the state of Toshy's own extension decide whether the step for the
  others also takes care of the window context, what the user is warned of, and whether a login
  is due;
- when Toshy's own starts only at the next login, another one is asked for as a bridge until then,
  with the real step on a stand-in shell: when it is asked for, what is said, and that the login is
  due only without a bridge;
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
- The acknowledgement before the step changes anything: the words it takes ('y' and 'yes' go
  ahead; 'n', 'no', 's', 'skip' skip, in any case and with blanks around; anything else, a bare
  Enter included, is asked again, three tries in all, then it is a skip), what it says for
  installs and for switching on, and that
  Ctrl+C and the end of input pass through. Both call sites, with the real step on a stand-in
  shell: the question comes only when something would change, an 'n' changes nothing and the
  "read this" prompt and the end reminder follow what the look found, and an 'n' there does not
  turn into '--skip-gnome-extensions' in the setting or in rerun advice.

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_tmp_dir.py' does it: the
environment, print(), sys.path and sys.prefix are put back right
after the import. Not run as root: importing the installer as root makes it exit at once.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261229'

import os
import sys
import builtins
import argparse
import tempfile
import subprocess as subprocess_module

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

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

from tests.installer_names import whole_installer     # noqa: E402
installer = whole_installer(installer)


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
    the replaced functions, and puts everything back after. 'own_state' is the state that the step
    for Toshy's own extension reports; without it, as on a GNOME that has no copy of it."""

    def __init__(self, desktop, session, report=None, skip=None, distro=None, own_state='no-copy', others=()):
        self.own_report = installer.gnome_own_extension.OwnExtensionReport(own_state, others)
        self.own_calls = []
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
        self.saved_own_step = installer.gnome_own_extension.install_own_extension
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

        def fake_own_step(*args, **kwargs):
            self.own_calls.append(args)
            return self.own_report
        installer.gnome_own_extension.install_own_extension = fake_own_step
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
        installer.gnome_own_extension.install_own_extension = self.saved_own_step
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
        assert patched.calls == [] and patched.own_calls == [], (desktop, patched.calls)
    return True


def test_own_extension_decides_about_the_others():
    """What each state of Toshy's own extension leaves to the step for the others, and what is said
    then: (state, others running, the others' step ran) -> (window context left to that step,
    checks after, needs a login, reasons, reminder at the end). 'bridge': only until the login."""
    warning, folder_check, tray_check = 'ask_for_attn_on_info', 'check_gnome_wayland_exts', 'check_gnome_indicator_ext'
    xremap = ['Xremap']
    cases = [
        ('running', [], True, False, [], False, [], False),
        ('next-login', [], True, 'bridge', [], True, [], False),
        ('next-login', xremap, True, False, [], False, ['gnome_ext_later'], False),
        ('next-login', [], False, 'bridge', [tray_check], True, [], False),
        ('next-login', xremap, False, False, [tray_check], False, ['gnome_ext_later'], False),
        ('switched-off', [], True, False, [warning], False, [], True),
        ('switched-off', xremap, True, False, [], False, [], False),
        ('switched-off', xremap, False, False, [tray_check], False, [], False),
        ('all-off', [], False, False, [warning, tray_check], False, [], True),
        ('no-copy', [], True, True, [warning], False, [], True),
        ('no-copy', xremap, True, True, [], False, [], False),
        ('failed', [], True, True, [warning], False, [], True),
        ('failed', [], False, True, [folder_check, tray_check], False, [], True),
        ('no-shell', [], False, True, [folder_check, tray_check], False, [], True),
    ]
    for state, others, ran, left_to_step, after, needs_login, reasons, reminder in cases:
        label = (state, others, ran)
        for session in ('wayland', 'x11'):
            report = make_report(ran=ran, window_context=bool(others))
            with _Patched('gnome', session, report, own_state=state, others=others) as patched:
                installer.gnome_extensions_step()
                settings = installer.cnfg
                seen = (settings.gnome_ext_relogin_needed, settings.reboot_reasons,
                        installer.gnome_extensions_reminder_due())
                assert not settings.should_reboot, label
            wanted = (bool(left_to_step), left_to_step == 'bridge')
            if session == 'x11' and left_to_step == 'bridge':
                wanted = (False, False)         # a later Wayland login starts Toshy's own
            assert [(kwargs['window_context'], kwargs['bridge']) for kwargs in patched.step_kwargs] == [wanted], label
            copies_dir = patched.own_calls[0][0]
            assert copies_dir.endswith(os.path.join('app', 'gnome-extension')), copies_dir
            if session == 'wayland':
                assert patched.names()[1:] == after, (label, patched.names())
                assert seen == (needs_login, reasons, reminder), (label, seen)
            else:       # nothing about windows on X11
                assert patched.names()[1:] == [name for name in after if name == tray_check], (label, patched.names())
                assert seen == (False, [], False), (label, seen)
    return True


def test_closing_note_names_the_other_one():
    """Only when it is one: (others running, names in the report or None if its step did not run)"""
    longest = max((name for _uuid, name in installer.gnome_ext_install.WINDOW_CONTEXT_EXTENSIONS), key=len)
    cases = [(['Xremap'], ['Xremap'], 'Xremap'), ([], [longest], longest), (['Focused Window D-Bus'], None, 'Focused Window D-Bus'),
                (['Xremap', longest], ['Xremap', longest], None), (['Xremap', longest], None, None)]
    for others, names, named in cases:
        report = make_report(ran=names is not None, window_context=bool(names))
        report.window_context_names = names or []
        with _Patched('gnome', 'wayland', report, own_state='next-login', others=others):
            installer.gnome_extensions_step()
            assert installer.cnfg.reboot_reasons == ['gnome_ext_later'], (others, names)
            lines = installer.reason_line_texts(installer.cnfg.reboot_reasons)
        wanted = f"uses '{named}'." if named else 'uses the other one that runs now.'
        assert wanted in ' '.join(lines) and max(len(line) for line in lines) <= 72, lines
        assert lines[0] == "ALERT: GNOME starts Toshy's own window extension at the next login."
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
        assert len(patched.own_calls) == (0 if skip else 1), 'the option leaves our own alone too'
        if skip:
            assert any("'--skip-gnome-extensions' was given" in line for line in patched.lines), patched.lines
    return True


def test_an_enabled_one_found_in_the_folders_needs_no_reminder():
    """With the option GNOME Shell is not asked, and the real check of the folders decides:
    (installed, enabled) -> (attention prompt, reminder at the end)"""
    own_uuid = installer.gnome_own_extension.OWN_UUID
    cases = [
        ([own_uuid], ['dash@example.org', own_uuid], False),
        ([own_uuid, CALLS], [CALLS, TRAY], False),
        ([XREMAP], [own_uuid, TRAY], True),         # one is installed, another one is in the list
        ([], [own_uuid], True),
        ([own_uuid, XREMAP], [], True),
    ]
    saved_home = os.environ.get('HOME')
    for installed, enabled, missing in cases:
        with tempfile.TemporaryDirectory(prefix='toshy-gnome-folders-') as home:
            for uuid in installed:
                os.makedirs(os.path.join(home, '.local', 'share', 'gnome-shell', 'extensions', uuid))
            with _Patched('gnome', 'wayland', skip=True) as patched:
                installer.check_gnome_wayland_exts = patched.saved['check_gnome_wayland_exts']
                installer.cnfg.enabled_gnome_exts = list(enabled)
                os.environ['HOME'] = home
                try:
                    installer.gnome_extensions_step()
                finally:
                    if saved_home is None:
                        del os.environ['HOME']
                    else:
                        os.environ['HOME'] = saved_home
                reminder = installer.gnome_extensions_reminder_due()
                assert not installer.cnfg.gnome_ext_relogin_needed and installer.cnfg.reboot_reasons == []
        label = (installed, enabled, patched.lines)
        assert ('extension is enabled for GNOME Wayland support. Good.' in ' '.join(patched.lines)) is not missing, label
        assert ('ask_for_attn_on_info' in patched.names()) is missing and reminder is missing, label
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
                    return real_step(session_type, own_session, confirm=kwargs['confirm'], out=out, bus=bus,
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
        'refuse_missing_fedora_pkg_mgr': lambda: None,    # reads the host's PATH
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


def test_answer_words():
    for response, expected in (('y', True), (' Y ', True), ('yes', True), ('YES\t', True), ('Yes', True),
                                ('skip', False), (' S ', False), ('No', False), ('n', False), ('SKIP\t', False),
                                ('s', False), ('NO ', False), ('', None), ('   ', None), ('\t', None),
                                ('ye', None), ('yess', None), ('y es', None), ('sk', None), ('skip it', None),
                                ('nope', None), ('q', None), ('\u00df', None)):
        assert installer.gnome_extensions_answer(response) is expected, (response, expected)
    return True


class _Answers:
    """Stands in for input(): gives the answers in order (an exception instance is raised),
    records each prompt."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt=''):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


class _Console:
    """Replaces the installer's print(), error() and input() for one test."""

    def __init__(self, answers):
        self.answers = answers
        self.lines = []
        self.errors = []

    def __enter__(self):
        self.saved = (installer.print, installer.error)
        self.saved_cnfg = _fresh_settings()
        installer.print = lambda *args, **kwargs: self.lines.append(' '.join(str(arg) for arg in args))
        installer.error = lambda *args, **kwargs: self.errors.append(' '.join(str(arg) for arg in args))
        installer.input = self.answers
        return self

    def __exit__(self, *exc_info):
        installer.print, installer.error = self.saved
        del installer.input
        _restore_settings(self.saved_cnfg)
        return False


PROMPT_LINE = "Go ahead with these GNOME Shell extension changes? [y/n]: "
TRAY_NAME = 'AppIndicator and KStatusNotifierItem Support'
WC_KIND = installer.gnome_ext_install.KIND_WINDOW_CONTEXT
TRAY_KIND = installer.gnome_ext_install.KIND_TRAY


def test_prompt_text_and_answers():
    # A fresh shell: two installs
    with _Console(_Answers('y')) as console:
        assert installer.ask_gnome_extensions_go_ahead([], [(WC_KIND, 'Xremap'), (TRAY_KIND, TRAY_NAME)], []) is True
    text = '\n'.join(console.lines)
    assert "No window context extension and no tray icon extension runs in GNOME Shell." in console.lines, text
    assert max(len(line) for line in console.lines) <= 80, console.lines       # the separator's width
    assert "  - install 'Xremap' (window context)" in console.lines, console.lines
    assert f"  - install '{TRAY_NAME}' (tray icon)" in console.lines
    assert 'the next one in the list' in text
    assert '"Install Extension" dialog for each install' in text and 'extensions.gnome.org' in text
    assert "extension's ID and the GNOME Shell version" in text
    assert console.answers.prompts == [PROMPT_LINE] and console.errors == []
    # Only the tray icon extension, as with Toshy's own for the windows: no word of the others
    with _Console(_Answers('y')) as console:
        assert installer.ask_gnome_extensions_go_ahead([], [(TRAY_KIND, TRAY_NAME)], []) is True
    text = '\n'.join(console.lines)
    assert 'or Cancel to skip it. Before each' in text and 'window' not in text.casefold(), text
    assert "Before each install, the installer sends the extension's ID" in text.replace('\n', ' '), text
    # A bridge until the login that starts Toshy's own, alone and with the tray icon extension
    for install in ([(WC_KIND, 'Xremap')], [(WC_KIND, 'Xremap'), (TRAY_KIND, TRAY_NAME)]):
        with _Console(_Answers('n')) as console:
            assert installer.ask_gnome_extensions_go_ahead([], install, [], bridge=True) is False
        text = ' '.join(console.lines)
        assert "Toshy's own window context extension only at the next login. Another one can do its work until then" in text
        assert 'log out and back in (or reboot) before you use Toshy' in text and 'The installer will:' in console.lines
        assert ('No tray icon extension runs in GNOME Shell.' in console.lines) == (len(install) == 2), text
        assert 'No window context' not in text and max(len(line) for line in console.lines) <= 80, console.lines
    # Only the tray icon extension is missing after all: no word of a bridge
    with _Console(_Answers('y')) as console:
        assert installer.ask_gnome_extensions_go_ahead([], [(TRAY_KIND, TRAY_NAME)], [], bridge=True) is True
    assert 'next login' not in ' '.join(console.lines) and 'To fix that, the installer will:' in console.lines
    # One to switch on, one to install, one install only if the switched-on one does not start
    with _Console(_Answers('skip')) as console:
        assert installer.ask_gnome_extensions_go_ahead([(WC_KIND, 'Window Calls Extended')], [(TRAY_KIND, TRAY_NAME)],
                                                        [(WC_KIND, 'Xremap')]) is False
    assert "  - switch on 'Window Calls Extended' (window context; installed, needs no dialog)" in console.lines
    assert ("  - install 'Xremap' (window context) if 'Window Calls Extended' does not start"
            in console.lines), console.lines
    # Only something to switch on: no word of dialogs or of extensions.gnome.org
    with _Console(_Answers(' S ')) as console:
        assert installer.ask_gnome_extensions_go_ahead([(TRAY_KIND, 'Ubuntu AppIndicators')], [], []) is False
    text = '\n'.join(console.lines)
    assert 'No tray icon extension runs in GNOME Shell.' in console.lines, text
    assert 'dialog for each install' not in text and 'extensions.gnome.org' not in text
    # Answers it does not take, a bare Enter included (no default), are asked again, at most
    # three times in all, then it is a skip
    cases = [
        (('maybe', 'yes'), True, 1),
        (('', ' Y '), True, 1),
        (('ye', '', 'No'), False, 2),
        (('ok', 'go', '\u00df'), False, 4),
        (('', '', ''), False, 4),
        (('y', 'skip'), True, 0),
    ]
    for answers, expected, error_count in cases:
        with _Console(_Answers(*answers)) as console:
            assert installer.ask_gnome_extensions_go_ahead([], [(WC_KIND, 'Xremap')], []) is expected, answers
        assert len(console.errors) == error_count, (answers, console.errors)
        assert console.answers.prompts == [PROMPT_LINE] * min(3, len(answers) - len(console.answers.answers))
        if error_count:
            assert console.errors[0] == "Response invalid. Valid responses are 'y' or 'n'.", console.errors
        if error_count == 4:
            assert 'Max attempts reached, so the extensions are left as they are.' in console.errors[-1]
    # Ctrl+C (the installer's signal handler exits) and the end of input pass through, as at the
    # installer's other questions
    for raised in (SystemExit(1), KeyboardInterrupt(), EOFError()):
        with _Console(_Answers(raised)) as console:
            try:
                installer.ask_gnome_extensions_go_ahead([], [(WC_KIND, 'Xremap')], [])
            except type(raised):
                pass
            else:
                raise AssertionError(f'{type(raised).__name__} was swallowed')
    return True


class _ListingBus:
    """A GNOME Shell with the given extensions, for the real step: answers the read-only calls,
    and records the calls that change something (which then succeed)."""

    def __init__(self, listing, version='48.4', dialog_answers=None):
        self.listing = dict(listing)
        self.version = version
        self.dialog_answers = dialog_answers or {}
        self.changes = []

    @staticmethod
    def result(value):
        return installer.gnome_ext_install.CallResult(ok=True, value=(value,))

    def shell_version(self):
        return self.result(self.version)

    def user_extensions_enabled(self):
        return self.result(True)

    def list_extensions(self):
        return self.result(dict(self.listing))

    def extension_info(self, uuid):
        return self.result(self.listing.get(uuid, {}))

    def enable_extension(self, uuid):
        self.changes.append(('enable', uuid))
        self.listing[uuid] = dict(self.listing[uuid], state=1.0, enabled=True)
        return self.result(True)

    def install_remote(self, uuid, wait_s, on_wait):
        self.changes.append(('install', uuid))
        if uuid in self.dialog_answers:
            return self.result(self.dialog_answers[uuid])
        self.listing[uuid] = {'uuid': uuid, 'name': uuid, 'state': 1.0, 'enabled': True}
        return self.result('successful')


XREMAP = 'xremap@k0kubun.com'
CALLS = 'window-calls-extended@hseliger.eu'
FOCUSED = 'focused-window-dbus@flexagoon.com'
TRAY = 'appindicatorsupport@rgcjonas.gmail.com'


def _run_real_step(run_fn, listing, answers, stubs, own_state='no-copy', without_release=(), **shell):
    """Run run_fn() on GNOME Wayland with the real gnome_extensions_step() and the real D-Bus
    step on a _ListingBus. 'own_state' is the state of Toshy's own extension, 'without_release' the
    extensions that have no release for this shell. Returns (stubs reached, bus, input stand-in, lines, settings seen)."""
    bus = _ListingBus(listing, **shell)
    gei = installer.gnome_ext_install
    real_step = installer.gnome_ext_install.install_gnome_extensions
    real_own_step = installer.gnome_own_extension.install_own_extension
    seen = {}

    def step_on_bus(session_type, own_session, confirm, out=print, **kwargs):
        return real_step(session_type, own_session, confirm=confirm, out=out, bus=bus,
                            compat_checker=compat_checker, which=lambda name: f'/usr/bin/{name}',
                            sleep=lambda seconds: None, **kwargs)

    def compat_checker(uuid, _version):
        return (gei.NOT_COMPATIBLE if uuid in without_release else gei.COMPATIBLE), ''

    def remember():
        seen['gnome_wc_ext_active'] = installer.cnfg.gnome_wc_ext_active
        seen['reminder_due'] = installer.gnome_extensions_reminder_due()
        seen['later_text'] = ' '.join(installer.reason_line_texts(['gnome_ext_later']))
        seen['login'] = (installer.cnfg.gnome_ext_relogin_needed, list(installer.cnfg.reboot_reasons))
        seen['skip_gnome_exts'] = installer.cnfg.skip_gnome_exts
        seen['install_options'] = installer.given_options_text('install')

    def remember_then_stop():
        remember()
        _stop()

    def run_then_remember():
        run_fn()
        remember()      # a run that ended without reaching a stub that stops it
    stubs = dict(stubs)
    for name, stub_fn in stubs.items():
        if stub_fn is _stop:
            stubs[name] = remember_then_stop
    stubs['ask_for_attn_on_info'] = lambda: None
    stubs['detect_own_session'] = lambda: 'local_display'
    answers_in = _Answers(*answers)
    lines = []
    saved_print = installer.print
    installer.gnome_ext_install.install_gnome_extensions = step_on_bus
    installer.gnome_own_extension.install_own_extension = (
        lambda *args, **kwargs: installer.gnome_own_extension.OwnExtensionReport(
            own_state, [name for _uuid, name in gei.window_context_running(bus.listing)]))
    installer.print = lambda *args, **kwargs: lines.append(' '.join(str(arg) for arg in args))
    installer.input = answers_in
    try:
        reached = _run_with_stubs(run_then_remember, stubs)
    finally:
        installer.gnome_ext_install.install_gnome_extensions = real_step
        installer.gnome_own_extension.install_own_extension = real_own_step
        installer.print = saved_print
        del installer.input
    return reached, bus, answers_in, lines, seen


def test_bridge_until_the_login():
    """One other window context extension does the work until the login that starts Toshy's own, and
    only then: (state of Toshy's own, listing, answers, more) -> (changes, login due, reasons)"""
    others = [XREMAP, CALLS, FOCUSED]
    def info(uuid, state):
        return {uuid: {'uuid': uuid, 'name': uuid, 'state': float(state), 'enabled': state == 1}}
    tray, xremap_runs, calls_off = info(TRAY, 1), info(XREMAP, 1), info(CALLS, 2)
    focused_old = info(FOCUSED, 4)              # out of date: it cannot run
    waits, no_login, bridged = (True, []), (False, []), (False, ['gnome_ext_later'])
    cases = [
        # a new install, with and without a tray icon extension
        ('next-login', {}, ['y'], {}, [('install', XREMAP), ('install', TRAY)], bridged),
        ('next-login', tray, ['y'], {}, [('install', XREMAP)], bridged),
        ('next-login', dict(tray, **calls_off), ['yes'], {}, [('enable', CALLS)], bridged),
        ('next-login', dict(tray, **focused_old), ['y'], {'without_release': [XREMAP]}, [('install', CALLS)], bridged),
        ('next-login', tray, ['y'], {'dialog_answers': {XREMAP: 'cancelled'}},
            [('install', XREMAP), ('install', CALLS)], bridged),
        # no bridge: declined, cancelled, or no release for this GNOME
        ('next-login', {}, ['n'], {}, [], waits),
        ('next-login', dict(tray, **calls_off), ['', 'huh', 'skip'], {}, [], waits),
        ('next-login', tray, ['y'], {'dialog_answers': dict.fromkeys(others, 'cancelled')},
            [('install', XREMAP), ('install', CALLS), ('install', FOCUSED)], waits),
        ('next-login', tray, ['y'], {'without_release': others, 'version': '54.0'}, [], waits),
        # GNOME versions too old for all of them: no question about the window context
        ('next-login', tray, [], {'version': '3.32.2'}, [], waits),
        ('next-login', {}, ['y'], {'version': '3.34.4'}, [('install', TRAY)], waits),
        ('next-login', dict(tray, **calls_off), ['y'], {'version': '3.32.2'}, [('enable', CALLS)], bridged),
        ('next-login', tray, ['y'], {'version': '3.36.9'}, [('install', XREMAP)], bridged),
        # no question when a window context extension runs, as in an update of a system that works
        ('next-login', dict(tray, **xremap_runs), [], {}, [], bridged),
        ('running', tray, [], {}, [], no_login),
        ('running', dict(tray, **calls_off), [], {}, [], no_login),
        ('running', dict(tray, **xremap_runs), [], {}, [], no_login),
        # nor when the user switched Toshy's own off
        ('switched-off', tray, [], {}, [], no_login),
        ('all-off', dict(tray, **calls_off), [], {}, [], no_login),
    ]
    for own_state, listing, answers, more, changes, login in cases:
        label = (own_state, sorted(listing), answers, more)
        _reached, bus, answers_in, lines, seen = _run_real_step(
            installer.ask_user_files_questions, listing, answers, {}, own_state=own_state, **more)
        text = '\n'.join(lines)
        assert bus.changes == changes, (label, bus.changes)
        assert answers_in.prompts == [PROMPT_LINE] * len(answers) and answers_in.answers == [], (label, text)
        assert seen['login'] == login, (label, seen)
        assert seen['reminder_due'] is (own_state in ('switched-off', 'all-off')), (label, seen)
        # The closing note names the one that runs
        if login == bridged:
            running = [name for _uuid, name in installer.gnome_ext_install.window_context_running(bus.listing)]
            assert len(running) == 1, label
            assert f"Until then Toshy uses '{running[0]}'. After that login you can remove that one" in seen['later_text']
        else:
            assert 'uses the other one that runs now' in seen['later_text'], (label, seen)
        window_asked = bool(answers) and more.get('version') != '3.34.4'
        assert ('Another one can do its work until then' in text) is window_asked, (label, text)
        heading = "one of them is enough until Toshy's own starts"
        assert (heading in text) is (window_asked and answers[-1] in ('y', 'yes')), (label, text)
        assert 'No window context extension' not in text or own_state in ('switched-off', 'all-off'), (label, text)
    return True


def test_prompt_at_both_call_sites():
    def run_install():
        installer.cnfg.prep_only = False
        installer.cnfg.skip_update_check = True
        installer.cnfg.given_options = [('--fancy-pants', None)]
        installer.cnfg.command_name = 'install'
        installer.run_install_sequence(installer.cnfg)

    def run_questions():
        installer.cnfg.given_options = [('--fancy-pants', None)]
        installer.cnfg.command_name = 'install-user-files'
        installer.ask_user_files_questions()
    install_stubs = {
        'runtime_link_state':           lambda: ('/nonexistent/toshy-runtime', 'absent'),
        'config_folder_state':          lambda: ('folder', None),
        'ask_admin_capability':         lambda: None,
        'dot_Xmodmap_warning':          lambda: None,
        'get_environment_info':         lambda: None,
        'get_supported_distro_ids_lst': lambda: ['fedora', 'ubuntu', 'arch'],
        'refuse_missing_fedora_pkg_mgr': lambda: None,    # reads the host's PATH
        'check_kde_app_switcher':       _stop,
        'check_polo_window_info':       _stop,
        'elevate_privileges':           _stop,
    }
    question_stubs = {'check_kde_app_switcher': _stop}     # not reached on GNOME
    running_wc = {XREMAP: {'uuid': XREMAP, 'name': 'Xremap', 'state': 1.0, 'enabled': True}}
    off_wc = {CALLS: {'uuid': CALLS, 'name': 'Window Calls Extended', 'state': 2.0, 'enabled': False}}
    both = dict(running_wc, **{TRAY: {'uuid': TRAY, 'name': TRAY_NAME, 'state': 1.0, 'enabled': True}})
    # (listing, answers, changes, attention prompt, window context flag, reminder due)
    cases = [
        ({}, ['n'], [], True, False, True),
        (running_wc, ['', 'No'], [], True, True, False),
        (off_wc, ['huh', 'Yes'], [('enable', CALLS), ('install', TRAY)], False, True, False),
        ({}, ['y'], [('install', XREMAP), ('install', TRAY)], False, True, False),
        ({}, ['', '', ''], [], True, False, True),
        (both, [], [], False, True, False),
    ]
    for run_fn, stubs in ((run_install, install_stubs), (run_questions, question_stubs)):
        for listing, answers, changes, attention, wc_flag, reminder in cases:
            reached, bus, answers_in, lines, seen = _run_real_step(run_fn, listing, answers, stubs)
            label = (run_fn.__name__, sorted(listing), answers)
            assert bus.changes == changes, (label, bus.changes)
            assert answers_in.prompts == [PROMPT_LINE] * len(answers), (label, answers_in.prompts)
            assert answers_in.answers == [], label
            assert any(line.startswith('Checking the GNOME Shell extensions Toshy uses') for line in lines), label
            assert ('ask_for_attn_on_info' in reached) is attention, (label, reached)
            assert seen['gnome_wc_ext_active'] is wc_flag and seen['reminder_due'] is reminder, (label, seen)
            # An 'n' here is not the option: rerun advice and the setting stay as given
            assert seen['skip_gnome_exts'] is None and seen['install_options'] == ' --fancy-pants', (label, seen)
            declined = [line for line in lines if line.startswith('Leaving the GNOME Shell extensions as they are')]
            assert len(declined) == (0 if changes or not answers else 1), (label, lines)
    return True


def main():
    test_fns = [
        test_only_on_gnome,
        test_own_extension_decides_about_the_others,
        test_bridge_until_the_login,
        test_closing_note_names_the_other_one,
        test_nixos_shell_calls_unzip_by_full_path,
        test_skip_option_and_unreachable_shell_use_old_checks,
        test_an_enabled_one_found_in_the_folders_needs_no_reminder,
        test_own_session_decides_and_old_checks_run_on_skip,
        test_prompt_only_for_what_is_missing,
        test_end_reminder_follows_the_step,
        test_option_on_three_commands,
        test_install_sequence_calls_the_step,
        test_user_files_questions_call_the_step,
        test_answer_words,
        test_prompt_text_and_answers,
        test_prompt_at_both_call_sites,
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
