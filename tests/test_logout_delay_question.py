#!/usr/bin/env python3
"""
tests/test_logout_delay_question.py

Tests for the installer's question whether background services end right at logout
('toshy_installer/logout_delay.py' and its callers in 'setup_toshy.py'):

- Yes and Enter write Toshy's file, reload systemd-logind and never restart it. No, wrong answers
  and closed input change nothing, and only a no is remembered.
- An update after a yes asks nothing and repairs a changed file; after a no it asks nothing.
- Nothing is asked without systemd-logind, with one that doesn't know the setting, with a value that
  is 0 already, with the setting in somebody else's file, and with a read-only '/etc'.
- A failing or impossible reload, a failing write and a file that overrides Toshy's are reported,
  and the install goes on.
- The option answers in advance on "install", "prep-only" and "apply-tweaks", also the other way.
- Where Game Mode is installed, nothing is asked; the option still counts, with a warning.
- run_install_sequence() asks before elevation and writes after it, for "install" and "prep-only", and
  leaves both out for a user without admin rights.
- uninstall_toshy() asks too, and comes to its normal end also without admin rights.
- The uninstall removes that file and nothing else, and the folder only when the installer made it.

'systemctl', 'busctl' and 'sudo' are stand-ins in a scratch folder that also holds the config
folders and the home. The stand-in for systemd-logind takes its value from the files there.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261229'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile
import contextlib

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-logout-delay-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

from toshy_common import gamescope_session   # noqa: E402
from toshy_installer import logout_delay     # noqa: E402
from tests.test_uninstall_again import ScratchSystem, run_uninstall     # noqa: E402

QUESTION = 'End background services right at logout? [Y/n]: '
UNINSTALL_QUESTION = "Go back to systemd's 10 seconds after a logout? [Y/n]: "

SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$SCENE/calls.log"
case "$1" in
    --user) cat "$SCENE/gamescope-units" 2>/dev/null; exit 0 ;;
    show)
        [ -e "$SCENE/no-logind" ] && [ "$4" = ActiveState ] && { echo 'ActiveState=inactive'; exit 0; }
        case "$4" in
            ActiveState) echo 'ActiveState=active' ;;
            CanReload) if [ -e "$SCENE/no-reload" ]; then echo 'CanReload=no'; else echo 'CanReload=yes'; fi ;;
        esac ;;
    reload)
        [ -e "$SCENE/reload-fails" ] && { echo 'Job failed.' >&2; exit 1; }
        delay=10
        for conf in "$SCENE/etc/systemd/logind.conf" "$SCENE"/etc/systemd/logind.conf.d/*.conf; do
            [ -e "$conf" ] || continue
            found=$(sed -n 's/^UserStopDelaySec=//p' "$conf" | tail -n 1)
            [ -n "$found" ] && delay=$found
        done
        echo "${delay}000000" | sed 's/^00*$/0/' > "$SCENE/delay" ;;
    *) exit 5 ;;
esac
'''
BUSCTL = r'''#!/bin/sh
[ -e "$SCENE/old-systemd" ] && { echo 'Unknown property or interface.' >&2; exit 1; }
echo "t $(cat "$SCENE/delay")"
'''
SUDO = r'''#!/bin/sh
echo "sudo $*" >> "$SCENE/calls.log"
[ "$1" = -k ] && exit 0
[ "$1" = -n ] && shift
[ "$1" = "$(cat "$SCENE/failing" 2>/dev/null)" ] && { echo "$1: no way" >&2; exit 1; }
exec "$@"
'''
RESTORECON = r'''#!/bin/sh
echo "restorecon $*" >> "$SCENE/calls.log"
'''


class _Scene:
    """A scratch system with the installer pointed at it; everything is put back at the end."""

    def __enter__(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='toshy-logout-delay-'))
        self.conf_dir = os.path.join(self.root, 'etc', 'systemd', 'logind.conf.d')
        self.drop_in = os.path.join(self.conf_dir, '50-toshy-user-stop-delay.conf')
        self.state_file = os.path.join(self.root, 'state', 'toshy', 'toshy-end-services-at-logout')
        for name, text in (('systemctl', SYSTEMCTL), ('busctl', BUSCTL), ('sudo', SUDO),
                            ('restorecon', RESTORECON)):
            self.put(f'bin/{name}', text, 0o755)
        self.put('etc/systemd/logind.conf', '[Login]\n#UserStopDelaySec=10\n')
        self.put('delay', '10000000\n')
        self.saved_environ = dict(os.environ)
        self.saved_names = []
        os.environ.update(SCENE=self.root, PATH=f"{self.root}/bin:{os.environ.get('PATH', os.defpath)}",
                            XDG_STATE_HOME=os.path.join(self.root, 'state'))
        self.patch(logout_delay, 'DROP_IN_PATH', self.drop_in)
        self.patch(logout_delay, 'MAIN_CONF_PATHS', tuple(
            os.path.join(self.root, folder, 'systemd', 'logind.conf') for folder in ('etc', 'run', 'lib')))
        self.patch(gamescope_session, 'STANDARD_DATA_DIRS', (os.path.join(self.root, 'share'),))
        os.environ.pop('XDG_DATA_DIRS', None)
        settings = installer.InstallerSettings()
        settings.priv_elev_cmd = 'sudo'
        settings.init_system = 'systemd'
        self.patch(installer, 'cnfg', settings)
        self.asked = []
        return self

    def __exit__(self, *_exc_info):
        for module, name, value, was_there in reversed(self.saved_names):
            if was_there:
                setattr(module, name, value)
            else:
                delattr(module, name)
        os.environ.clear()
        os.environ.update(self.saved_environ)
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def patch(self, module, name, value):
        self.saved_names.append((module, name, getattr(module, name, None), hasattr(module, name)))
        setattr(module, name, value)

    def put(self, rel_path, text='', mode=0o644):
        file_path = os.path.join(self.root, rel_path)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as new_file:
            new_file.write(text)
        os.chmod(file_path, mode)

    def text(self, file_path):
        with open(file_path, encoding='utf-8') as text_file:
            return text_file.read()

    def delay(self):
        return self.text(os.path.join(self.root, 'delay')).strip()

    def calls(self):
        log_path = os.path.join(self.root, 'calls.log')
        return self.text(log_path).splitlines() if os.path.exists(log_path) else []

    def _answered(self, answers, call):
        """Run 'call' with these answers. Returns (what it returned, the text it printed)."""
        left = list(answers)
        self.asked = []

        def fake_input(prompt=''):
            self.asked.append(prompt)
            assert left, f'asked more than expected: {self.asked}'
            answer = left.pop(0)
            if answer is EOFError:
                raise EOFError()
            return answer

        saved_input = builtins.input
        builtins.input = fake_input
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                result = call()
        finally:
            builtins.input = saved_input
        assert not left, f'not asked for: {left}'
        # Whatever happens, systemd-logind is never restarted, stopped or signalled
        for call_line in self.calls():
            assert not any(word in call_line for word in ('restart', 'stop ', 'kill')), call_line
        return result, printed.getvalue()

    def install(self, *answers, wanted=None):
        installer.cnfg.logout_delay_wanted = wanted
        return self._answered(answers, lambda: installer.set_up_logout_delay(
                                                installer.decide_logout_delay()))[1]

    def uninstall(self, *answers):
        def steps():
            if installer.ask_logout_delay_removal():
                logout_delay.remove(installer.run_elevated)
            logout_delay.forget_no()
        return self._answered(answers, steps)[1]


def test_yes_and_enter_write_the_file_and_reload():
    for answers in (['y'], [''], ['what', 'YES ']):
        with _Scene() as scene:
            old_umask = os.umask(0o077)
            try:
                text = scene.install(*answers)
            finally:
                os.umask(old_umask)
            assert scene.asked == [QUESTION] * len(answers), scene.asked
            assert scene.text(scene.drop_in) == logout_delay.DROP_IN_TEXT + logout_delay.FOLDER_NOTE
            assert '\n[Login]\nUserStopDelaySec=0\n' in scene.text(scene.drop_in)
            assert os.stat(scene.drop_in).st_mode & 0o777 == 0o644
            assert os.stat(scene.conf_dir).st_mode & 0o777 == 0o755
            assert scene.delay() == '0' and 'now end right at logout.' in text, text
            assert not os.path.exists(scene.state_file)
            assert 'sudo systemctl reload systemd-logind.service' in scene.calls(), scene.calls()
            assert f'restorecon {scene.conf_dir} {scene.drop_in}' in scene.calls(), scene.calls()
    return True


def test_no_answers_that_change_nothing():
    for answers, remembered, words in ((['n'], True, ''), (['x', 'No'], True, ''),
                                        ([EOFError], False, 'No answer could be read'),
                                        (['q', EOFError], False, "=yes' or '=no'"),
                                        (['x', 'nope', '1'], False, 'Max attempts reached')):
        with _Scene() as scene:
            text = scene.install(*answers)
            assert words in text, text
            assert not os.path.exists(scene.conf_dir) and scene.delay() == '10000000'
            assert not [line for line in scene.calls() if line.startswith('sudo')], scene.calls()
            assert os.path.exists(scene.state_file) is remembered, answers
            # The next update asks again only when there was no answer
            scene.install(*([] if remembered else ['n']))
    return True


def test_update_after_yes_repairs_without_a_question():
    with _Scene() as scene:
        scene.install('y')
        before = len(scene.calls())
        assert 'Already set.' in scene.install()
        assert not [line for line in scene.calls()[before:] if line.startswith('sudo')]
        for spoiled, mode in (('[Login]\nUserStopDelaySec=45\n', 0o644), ('', 0o644),
                                (logout_delay.DROP_IN_TEXT, 0o600)):
            scene.put(os.path.relpath(scene.drop_in, scene.root), spoiled, mode)
            text = scene.install()
            assert scene.asked == [] and 'end right at logout' in text, text
            assert scene.text(scene.drop_in) == logout_delay.DROP_IN_TEXT
            assert os.stat(scene.drop_in).st_mode & 0o777 == 0o644 and scene.delay() == '0'
        # The file is right, but systemd-logind has not read it
        scene.put('delay', '10000000\n')
        assert 'now end right at logout' in scene.install() and scene.delay() == '0'
    return True


def test_not_asked():
    cases = (
        ('no-logind', '', None), ('old-systemd', '', None), ('delay', '0\n', None), ('delay', '45000000\n', None),
        ('etc/systemd/logind.conf', '[Login]\nKillUserProcesses=no\nUserStopDelaySec=10\n', True),
        ('etc/systemd/logind.conf.d/10-admin.conf', '[Login]\n UserStopDelaySec = 10s\n', True),
        ('lib/systemd/logind.conf.d/90-distro.conf', '[Login]\nUserStopDelaySec=3\n', True),
    )
    for rel_path, content, in_a_file in cases:
        with _Scene() as scene:
            scene.put(rel_path, content)
            assert scene.install() == '' and scene.asked == [], rel_path
            assert not os.path.exists(scene.drop_in) and not os.path.exists(scene.state_file)
            if in_a_file or rel_path in ('no-logind', 'old-systemd'):
                text = scene.install(wanted=True)
                assert 'has no effect' in text and not os.path.exists(scene.drop_in), text
                assert (os.path.join(scene.root, rel_path) in text) is bool(in_a_file), text
    # A file that doesn't set it: another section, a comment, another key, or hidden by one in /etc
    with _Scene() as scene:
        scene.put('etc/systemd/logind.conf.d/20-other.conf',
                    '[Sleep]\nUserStopDelaySec=1\n[Login]\n;UserStopDelaySec=2\nIdleAction=lock\n')
        scene.put('lib/systemd/logind.conf.d/20-other.conf', '[Login]\nUserStopDelaySec=3\n')
        scene.install('n')
        assert scene.asked == [QUESTION]
    # Another init system: not even looked at
    with _Scene() as scene:
        installer.cnfg.init_system = 'openrc'
        assert scene.install() == '' and scene.calls() == []
    # A link at the place of Toshy's file is somebody else's
    with _Scene() as scene:
        os.makedirs(scene.conf_dir)
        os.symlink('/dev/null', scene.drop_in)
        assert scene.install() == '' and scene.uninstall() == '' and os.path.islink(scene.drop_in)
    return True


def test_read_only_etc():
    def refuse(_path):
        raise OSError('no answer')

    for file_was_there, refused in ((False, False), (True, False), (False, True)):
        with _Scene() as scene:
            if file_was_there:
                scene.install('y')
            before = [line for line in scene.calls() if line.startswith('sudo')]
            real_statvfs = os.statvfs
            looked_at = []

            def read_only(path, looked_at=looked_at, real_statvfs=real_statvfs):
                looked_at.append(path)
                real = real_statvfs(path)
                return types.SimpleNamespace(f_flag=real.f_flag | os.ST_RDONLY)

            scene.patch(os, 'statvfs', refuse if refused else read_only)
            assert scene.install() == '' and scene.asked == []
            for wanted, word in ((True, 'yes'), (False, 'no')):
                text = scene.install(wanted=wanted)
                assert 'has no effect' in text and 'cannot be written here' in text, (word, text)
            # The nearest folder that is there is the one that counts
            nearest = scene.conf_dir if file_was_there else os.path.dirname(scene.conf_dir)
            assert refused or set(looked_at) == {nearest}, looked_at
            assert [line for line in scene.calls() if line.startswith('sudo')] == before
            assert os.path.exists(scene.drop_in) is file_was_there
            assert not os.path.exists(scene.state_file)
    return True


def test_reload_that_fails_or_is_not_possible():
    for marker, words in (('no-reload', ''), ('reload-fails', 'Job failed.')):
        with _Scene() as scene:
            scene.put(marker)
            text = scene.install('y')
            assert words in text and 'from the next start of this computer on' in text, text
            assert os.path.exists(scene.drop_in)
            tried = 'sudo systemctl reload systemd-logind.service' in scene.calls()
            assert tried is (marker == 'reload-fails')
            # After the next start
            scene.put('delay', '0\n')
            assert 'Already set.' in scene.install()
            text = scene.uninstall('y')
            assert 'until the next start of this computer' in text, text
            assert not os.path.exists(scene.drop_in)
    return True


def test_failing_write_goes_on():
    for command in ('mkdir', 'tee', 'chmod'):
        with _Scene() as scene:
            scene.put('failing', command)
            text = scene.install('y')
            assert f'{command}: no way' in text and 'Toshy works without that' in text, text
            assert scene.delay() == '10000000'
    return True


def test_overridden_by_a_later_file():
    with _Scene() as scene:
        scene.install('y')
        scene.put('etc/systemd/logind.conf.d/99-admin.conf', '[Login]\nUserStopDelaySec=30\n')
        scene.put('delay', '30000000\n')
        text = scene.install()
        assert scene.asked == [] and 'overrides' in text and '99-admin.conf' in text, text
        scene.uninstall('')
        assert os.listdir(scene.conf_dir) == ['99-admin.conf'] and scene.delay() == '30000000'
    return True


def test_option_answers_in_advance_both_ways():
    with _Scene() as scene:
        scene.install(wanted=False)
        assert os.path.exists(scene.state_file) and not os.path.exists(scene.drop_in)
        scene.install(wanted=True)
        assert scene.delay() == '0' and not os.path.exists(scene.state_file)
        text = scene.install(wanted=False)
        assert 'now end 10 seconds after the last logout' in text and not os.path.exists(scene.conf_dir), text
        assert scene.install() == '' and scene.asked == []
        # A yes counts too when systemd-logind still has the 0 of a removed file
        scene.put('delay', '0\n')
        scene.install(wanted=True)
        assert os.path.exists(scene.drop_in)
    return True


def test_option_on_the_command_line():
    saved_argv = list(sys.argv)
    seen = []

    def fake_sequence(cnfg):
        seen.append((cnfg.command_name, cnfg.logout_delay_wanted, list(cnfg.given_options)))

    class _Exit(Exception):
        pass

    def fake_shutdown(_status):
        raise _Exit()

    try:
        for command in ('install', 'prep-only', 'apply-tweaks'):
            for words, wanted in ((['--end-services-at-logout=yes'], True),
                                    (['--end-services-at-logout', 'no'], False), ([], None)):
                with _Scene() as scene:
                    scene.patch(installer, 'run_install_sequence', fake_sequence)
                    scene.patch(installer, 'safe_shutdown', fake_shutdown)
                    for name in ('get_environment_info', 'apply_cutefish_tweaks', 'apply_desktop_tweaks',
                                    'elevate_privileges'):
                        scene.patch(installer, name, lambda: None)
                    sys.argv = ['setup_toshy.py', command] + words
                    try:
                        scene._answered([], installer.main)
                    except _Exit:
                        pass
                    if command == 'apply-tweaks':
                        assert os.path.exists(scene.drop_in) is (wanted is True), words
                        assert os.path.exists(scene.state_file) is (wanted is False), words
                    else:
                        options = [('--end-services-at-logout', 'yes' if wanted else 'no')] if words else []
                        assert seen.pop() == (command, wanted, options)
    finally:
        sys.argv = saved_argv
    return True


def test_uninstall():
    # The folder goes only when the installer made it and nothing else is in it
    for folder_was_there, other_file in ((False, None), (True, None), (False, '10-admin.conf')):
        with _Scene() as scene:
            if folder_was_there:
                os.makedirs(scene.conf_dir)
            scene.install('y')
            scene.install()     # an update keeps the note about the folder
            if other_file:
                scene.put(f'etc/systemd/logind.conf.d/{other_file}', '[Login]\nIdleAction=lock\n')
            text = scene.uninstall('')
            assert scene.asked == [UNINSTALL_QUESTION], scene.asked
            assert 'now end 10 seconds after the last logout' in text and scene.delay() == '10000000', text
            assert os.path.isdir(scene.conf_dir) is bool(folder_was_there or other_file)
            assert not os.path.exists(scene.drop_in)
            removals = [line for line in scene.calls() if line.startswith(('sudo rm ', 'sudo rm -'))]
            assert removals == [f'sudo rm -f {scene.drop_in}'], removals
    for answers in (['n'], [EOFError], ['x', 'y e s', '0']):
        with _Scene() as scene:
            scene.install('y')
            text = scene.uninstall(*answers)
            assert os.path.exists(scene.drop_in) and f"sudo rm '{scene.drop_in}'" in text, text
    # After a no there is nothing to remove, and a later install asks again
    with _Scene() as scene:
        scene.install('n')
        assert scene.uninstall() == '' and scene.asked == []
        scene.install('n')
        assert scene.asked == [QUESTION]
    return True


def test_game_mode():
    traces = (('share/wayland-sessions/gamescope-wayland.desktop', '[Desktop Entry]\n'),
                ('share/xsessions/steam.desktop', '[Desktop Entry]\nDesktopNames=gamescope\n'),
                ('gamescope-units', 'gamescope-session-plus@.service static -\n'))
    for rel_path, content in traces:
        with _Scene() as scene:
            scene.put(rel_path, content)
            assert scene.install() == '' and scene.asked == [], rel_path
            assert not os.path.exists(scene.drop_in) and not os.path.exists(scene.state_file)
            text = scene.install(wanted=True)
            assert text.count('(WW)') == 1 and 'Game Mode' in text and scene.delay() == '0', text
            assert '(WW)' not in scene.install()
    with _Scene() as scene:
        scene.put('share/wayland-sessions/plasma.desktop', '[Desktop Entry]\nDesktopNames=KDE\n')
        scene.install('n')
        assert scene.asked == [QUESTION]
    return True


class _NextStep(Exception):
    """Raised by the stand-in for the step after the system steps."""


def test_the_install_sequence_calls_the_step():
    def next_step(*_args):
        raise _NextStep()

    for prep_only, unprivileged in ((False, False), (True, False), (False, True)):
        with _Scene() as scene:
            steps = []
            for name in ('runtime_link_state', 'ask_admin_capability', 'dot_Xmodmap_warning', 'get_environment_info',
                            'refuse_missing_fedora_pkg_mgr', 'gnome_extensions_step', 'cosmic_compose_key_step',
                            'check_kde_app_switcher', 'elevate_privileges', 'install_distro_pkgs',
                            'setup_uinput_module', 'install_libinput_dwt_quirk', 'install_udev_rules',
                            'verify_user_groups', 'show_touchpad_quirk_notice'):
                scene.patch(installer, name, lambda *_args, name=name, **_kwargs: steps.append(name))
            scene.patch(installer, 'runtime_link_state', lambda: (scene.root + '/no-link', 'absent'))
            scene.patch(installer, 'get_supported_distro_ids_lst', lambda: ['fedora'])
            scene.patch(installer, 'env_ctx', installer.env_ctx.replace(DISTRO_ID='fedora', DESKTOP_ENV='xfce'))
            scene.patch(installer.polo_helper, 'check_polo_window_info', lambda: None)
            scene.patch(installer, 'preflight_keymapper_source', next_step)
            scene.patch(installer, 'safe_shutdown', next_step)
            real_ask = installer.ask_logout_delay
            scene.patch(installer, 'ask_logout_delay', lambda: (steps.append('ask'), real_ask())[1])
            real_set_up = installer.set_up_logout_delay
            scene.patch(installer, 'set_up_logout_delay',
                        lambda decision: (steps.append('set up'), real_set_up(decision)))
            cnfg = installer.cnfg
            cnfg.toshy_dir_path = os.path.join(scene.root, 'home', '.config', 'toshy')
            cnfg.prep_only = prep_only
            cnfg.unprivileged_user = unprivileged
            cnfg.skip_update_check = True

            def sequence():
                try:
                    installer.run_install_sequence(installer.cnfg)
                except _NextStep:
                    return True
                return False

            ended, _text = scene._answered([] if unprivileged else [''], sequence)
            assert ended and os.path.exists(scene.drop_in) is not unprivileged, steps
            if unprivileged:
                assert 'ask' not in steps and 'set up' not in steps, steps
            else:
                assert (steps.index('ask') < steps.index('elevate_privileges')
                        < steps.index('install_udev_rules') < steps.index('set up')), steps
    return True


def test_the_uninstall_sequence_calls_the_step():
    for failing, answer in ((None, ''), ('true', ''), ('rm', ''), (None, 'n'), ('true', 'y'), ('no command', '')):
        with _Scene() as scene:
            scene.install('y')
            system = ScratchSystem()
            try:
                system.install()
                for name in ('systemctl', 'busctl', 'sudo'):
                    shutil.copy(os.path.join(scene.root, 'bin', name), os.path.join(system.bin, name))
                if failing == 'no command':
                    scene.patch(installer, 'known_privilege_elevation_cmds', ['toshy-test-no-such-command'])
                elif failing:
                    scene.put('failing', failing)
                settings = dict(detect_elevation_command=lambda: None, unprivileged_user=False, sep_char='#',
                                first_priv_elev_done=False, prep_only=False, nix_install=False)
                # With 'y' the uninstall also wants the rules file gone: never with a real 'rm'
                assert answer != 'y' or failing == 'true'
                output, errors, exit_code, crash = run_uninstall(system, 'xfce', 'other', answer, settings)
            finally:
                system.close()
            assert crash is None and exit_code == 0, (crash, exit_code, output)
            assert UNINSTALL_QUESTION in output and 'Toshy uninstall complete.' in output, output
            removed = failing is None and answer == ''
            assert os.path.exists(scene.drop_in) is not removed, (failing, answer)
            assert (f"    sudo rm '{scene.drop_in}'" in output) is not removed, output
            # Both the installer's messages and those of its part
            assert bool(errors or '(EE)' in output) is bool(failing), errors
            assert 'admin question' not in output, output
            assert ('70-toshy-keymapper-input.rules' in output) is (answer == 'y'), output
            assert scene.delay() == ('10000000' if removed else '0')
    return True


TESTS = [value for name, value in list(globals().items()) if name.startswith('test_')]


def main():
    passed = 0
    for test in TESTS:
        try:
            test()
            passed += 1
            print(f'PASS: {test.__name__}')
        except Exception as test_err:       # noqa: BLE001
            print(f'FAIL: {test.__name__}: {test_err!r}')
    print(f'{passed}/{len(TESTS)} passed')
    return 0 if passed == len(TESTS) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
