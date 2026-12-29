#!/usr/bin/env python3
"""
tests/test_app_switcher_question.py

Tests for what the installer does about the Application Switcher KWin script on Plasma
(check_kde_app_switcher() in 'setup_toshy.py'), and for the option '--app-switcher':

- Toshy not installed before and the script missing: the question. Enter and 'y' install, 'n' does
  not, an answer it does not take asks again, three of them or no answer to read skip the script.
- Toshy installed before (its command leads to a file, in the layout of v26.12.5 and in today's)
  and the script missing: no question; the printed command is one the installer accepts. After an
  uninstall the config folder is still there and the commands are gone: the question again.
- Script there: upgraded, without setting up the task switcher again, unless its key in 'kwinrc' is
  'false', or missing on an update; then nothing is installed.
- 'SingleClick' is written with '--fancy-pants' alone.
- '--app-switcher' answers in advance in each of these, '--fancy-pants' installs in each of them,
  unless '--app-switcher=no' is given with it.
- With a barebones config, which gets no desktop tweaks, nothing is asked or announced.

Each case runs on Plasma 5 and 6 and through both install paths, "install" and the questions shared
by "install-user-files" and "nix-install", and then through the KDE tweaks step, so that what is
checked is what that step does: the script, the task switcher fixer and 'SingleClick'.

The home is a scratch folder, PATH holds only fake 'kwriteconfig' commands, the fixer is a fake,
and the KWin script install is a recorder. The real removal script runs with that scratch home.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261228'

import io
import os
import sys
import shlex
import shutil
import argparse
import builtins
import tempfile
import contextlib
import subprocess

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, shipped_dir_in     # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-switcher-question-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

from tests.installer_names import whole_installer     # noqa: E402
installer = whole_installer(installer)

_MISSING = object()

QUESTION = 'Install a KWin script that enables macOS-like grouped window switching? [Y/n]: '
WRONG_ANSWER = "Response invalid. Valid responses are 'y' or 'n' (or Enter for 'y')."
UPDATE_LINE = ('The KWin script for macOS-like grouped window switching is not installed. '
                'Updates leave it out.')
OFF_LINE = 'Application Switcher KWin script is switched off in System Settings and stays that way.'
GOOD_LINE = 'Application Switcher KWin script is installed. Good.'

# What the KDE tweaks step does: with '--fancy-pants', for a script that is new or asked for, and
# for one that is brought up to date
FANCY_STEPS = ['install switcher', 'fixer', 'SingleClick']
NEW_STEPS = ['install switcher', 'fixer']
UPDATE_STEPS = ['install switcher']
NO_STEPS = []

RECORDER = '#!/bin/sh\nprintf \'%s %s\\n\' "${0##*/}" "$*" >> "$SWITCHER_TEST_LOG"\n'

PLASMA_VERSIONS = ('5', '6')
ROUTES = ('install', 'user-files')


class _Reached(Exception):
    """Raised by the stand-in for the step after the questions."""


class _Scene:
    """A scratch home with the installer pointed at it; everything is put back at the end."""

    def __init__(self, distro_id='fedora'):
        self.distro_id = distro_id

    def __enter__(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='toshy-switcher-question-'))
        self.home = os.path.join(self.root, 'home')
        self.bin_dir = os.path.join(self.root, 'fake-bin')
        self.local_bin = os.path.join(self.home, '.local', 'bin')
        self.toshy_dir = os.path.join(self.home, '.config', 'toshy')
        self.log_path = os.path.join(self.root, 'calls.log')
        fixer_path = os.path.join(shipped_dir_in(self.root), 'scripts', 'plasma-task-switcher-fixer.sh')
        self.put(fixer_path, RECORDER, 0o755)
        for plasma_version in PLASMA_VERSIONS:
            self.put(os.path.join(self.bin_dir, f'kwriteconfig{plasma_version}'), RECORDER, 0o755)
        os.makedirs(self.local_bin)
        self.saved_environ = dict(os.environ)
        self.saved_argv = list(sys.argv)
        self.saved_names = {}
        os.environ['HOME'] = self.home
        os.environ['PATH'] = self.bin_dir
        os.environ['SWITCHER_TEST_LOG'] = self.log_path
        for name in ('XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'TOSHY_RUNTIME_DIR'):
            os.environ.pop(name, None)
        # Not the '/etc/xdg' of the computer that runs the tests
        os.environ['XDG_CONFIG_DIRS'] = os.path.join(self.root, 'no-xdg')
        self.patch('home_dir', self.home)
        self.patch('home_local_bin', self.local_bin)
        self.patch('error', lambda *words, **_kwargs: print(*words))
        self.patch('debug', lambda *_words, **_kwargs: None)
        return self

    def __exit__(self, *_exc_info):
        for name, value in self.saved_names.items():
            if value is _MISSING:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        sys.argv = self.saved_argv
        os.environ.clear()
        os.environ.update(self.saved_environ)
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def patch(self, name, value):
        if name not in self.saved_names:
            self.saved_names[name] = getattr(installer, name, _MISSING)
        setattr(installer, name, value)

    def put(self, file_path, text='', mode=0o644):
        assert file_path.startswith(self.root + os.sep), file_path
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as new_file:
            new_file.write(text)
        os.chmod(file_path, mode)

    def add_toshy(self, layout='today', commands=('toshy-config-start', 'toshy-tray')):
        """An installed Toshy: the config folder and links to its commands."""
        self.put(os.path.join(self.toshy_dir, 'toshy_config.py'),
                    '###  SLICE_MARK_START: keymapper_api  ###\n###  SLICE_MARK_END: keymapper_api  ###\n')
        scripts_parts = ('app', 'scripts', 'bin') if layout == 'today' else ('scripts', 'bin')
        for command in commands:
            script_path = os.path.join(self.toshy_dir, *scripts_parts, f'{command}.sh')
            self.put(script_path, '#!/bin/sh\n', 0o755)
            os.symlink(script_path, os.path.join(self.local_bin, command))

    def add_switcher(self, kwinrc=None, config_home=None):
        self.put(os.path.join(self.home, '.local', 'share', 'kwin', 'scripts', 'applicationswitcher',
                                'metadata.json'), '{}')
        if kwinrc is not None:
            self.put(os.path.join(config_home or os.path.join(self.home, '.config'), 'kwinrc'), kwinrc)

    def settings(self, plasma_version, **values):
        settings = installer.InstallerSettings()
        settings.toshy_dir_path = self.toshy_dir
        for name, value in values.items():
            setattr(settings, name, value)
        self.patch('cnfg', settings)
        self.patch('env_ctx', installer.env_ctx.replace(
            DESKTOP_ENV='kde', DE_MAJ_VER=plasma_version, DISTRO_ID=self.distro_id))
        return settings

    def questions(self, route, answers):
        """Run the questions of an install path. Returns (questions asked, printed text)."""
        asked = []
        left = list(answers)

        def fake_input(prompt=''):
            asked.append(prompt)
            assert left, f'asked more than expected: {asked}'
            answer = left.pop(0)
            if answer is EOFError:
                raise EOFError()
            return answer

        def _stop(*_args):
            raise _Reached()

        def _nothing(*_args):
            return None

        self.patch('gnome_extensions_step', _nothing)
        self.patch('cosmic_compose_key_step', _nothing)
        for name in ('ask_admin_capability', 'dot_Xmodmap_warning', 'get_environment_info',
                        'refuse_missing_fedora_pkg_mgr'):
            self.patch(name, _nothing)
        self.patch('runtime_link_state', lambda: (os.path.join(self.home, 'runtime-link'), 'absent'))
        self.patch('get_supported_distro_ids_lst', lambda: [self.distro_id])
        self.patch('check_polo_window_info', _stop)
        for name in ('elevate_privileges', 'install_toshy_files', 'install_bin_commands'):
            self.patch(name, _stop)
        printed = io.StringIO()
        saved_input = builtins.input
        builtins.input = fake_input
        try:
            with contextlib.redirect_stdout(printed):
                if route == 'install':
                    installer.cnfg.skip_update_check = True
                    try:
                        installer.run_install_sequence(installer.cnfg)
                    except _Reached:
                        pass
                    else:
                        raise AssertionError('the install did not get past the questions')
                else:
                    installer.ask_user_files_questions()
        finally:
            builtins.input = saved_input
        assert not left, f'answers not asked for: {left}'
        return asked, printed.getvalue()

    def tweak_steps(self):
        """Run the KDE tweaks step. Returns the names of what it did for the switcher."""
        def _log(line):
            with open(self.log_path, 'a', encoding='utf-8') as log_file:
                log_file.write(line + '\n')

        assert self.root.startswith(os.path.realpath(tempfile.gettempdir()) + os.sep), self.root
        with open(self.log_path, 'w', encoding='utf-8'):
            pass
        self.patch('this_file_dir', self.root)
        self.patch('install_app_switcher_kwin_script', lambda: _log('install switcher'))
        self.patch('do_kwin_reconfigure', lambda: None)
        self.patch('notify_KDE_mouse_settings', lambda: True)
        self.patch('plasma_launcher_meta_route', lambda: (installer.LAUNCHER_ROUTE_KWINRC, []))
        with contextlib.redirect_stdout(io.StringIO()):
            installer.apply_tweaks_KDE()
        with open(self.log_path, encoding='utf-8') as log_file:
            calls = log_file.read().splitlines()
        steps = []
        for call in calls:
            if call.startswith('kwriteconfig'):
                assert call.startswith(f'kwriteconfig{installer.env_ctx.DE_MAJ_VER} '), call
                if '--key SingleClick' in call:
                    steps.append('SingleClick')
            else:
                steps.append('fixer' if call.startswith('plasma-task-switcher-fixer') else call)
        return steps


def _each_way():
    for plasma_version in PLASMA_VERSIONS:
        for route in ROUTES:
            yield plasma_version, route


def _check(prepare, answers, expected_steps, asked_count=None, present=(), absent=(), **settings):
    """Run one case on both Plasma versions and both install paths."""
    for plasma_version, route in _each_way():
        with _Scene() as scene:
            prepare(scene)
            scene.settings(plasma_version, **settings)
            asked, text = scene.questions(route, answers)
            label = (plasma_version, route, answers, settings, text)
            assert asked == [QUESTION] * (len(answers) if asked_count is None else asked_count), (asked, label)
            for line in present:
                assert line in text.splitlines(), (line, label)
            for line in absent:
                assert line not in text, (line, label)
            steps = scene.tweak_steps()
            assert steps == expected_steps, (steps, label)


def _nothing_there(_scene):
    pass


def _toshy_only(scene):
    scene.add_toshy()


def _switched_on(scene):
    scene.add_toshy()
    scene.add_switcher('[Plugins]\napplicationswitcherEnabled=true\n')


def _switched_off(scene):
    scene.add_toshy()
    scene.add_switcher('[Compositing]\nBackend=OpenGL\n\n[Plugins]\nblurEnabled=true\n'
                        'applicationswitcherEnabled=false\n')


def test_first_install_asks():
    for answer, steps in (('', NEW_STEPS), ('y', NEW_STEPS), (' Yes ', NEW_STEPS), ('n', NO_STEPS),
                            ('NO', NO_STEPS)):
        _check(_nothing_there, [answer], steps, absent=[UPDATE_LINE, WRONG_ANSWER])
    return True


def test_wrong_answers_ask_again_then_skip():
    _check(_nothing_there, ['maybe', 'y'], NEW_STEPS, present=[WRONG_ANSWER])
    _check(_nothing_there, ['q', '1', 'n'], NO_STEPS, present=[WRONG_ANSWER])
    _check(_nothing_there, ['what', 'yep', 'what'], NO_STEPS, present=[
        'Response invalid. Max attempts reached, so the KWin script is not installed.'])
    return True


def test_no_readable_answer_skips():
    for answers in ([EOFError], ['x', EOFError]):
        _check(_nothing_there, answers, NO_STEPS, present=[
            'No answer could be read, so the KWin script is not installed',
            "('--app-switcher=yes' or '=no' answers this question in advance)."])
    return True


def test_update_without_the_script_does_not_ask():
    for layout in ('v26.12.5', 'today'):
        _check(lambda scene: scene.add_toshy(layout), [], NO_STEPS, present=[
            UPDATE_LINE, 'To install it, run:',
            f'    {installer.this_file_word()} apply-tweaks --app-switcher=yes'])
    return True


def test_unfinished_or_removed_toshy_is_no_earlier_install():
    def _config_folder_only(scene):         # an install that failed early, or after an uninstall
        scene.add_toshy(commands=())

    def _links_lead_nowhere(scene):         # the folder removed by hand
        scene.add_toshy()
        shutil.rmtree(scene.toshy_dir)

    def _uninstalled(scene):
        scene.add_toshy()
        script_path = os.path.join(shipped_dir_in(REPO_DIR), 'scripts', 'toshy-bincommands-remove.sh')
        result = subprocess.run(['/bin/bash', script_path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={'HOME': scene.home, 'USER': 'someone', 'PATH': '/usr/bin:/bin'},
                                timeout=60)
        assert result.returncode == 0 and os.listdir(scene.local_bin) == [], result.stdout
        assert os.path.isfile(os.path.join(scene.toshy_dir, 'toshy_config.py'))

    for prepare in (_config_folder_only, _links_lead_nowhere, _uninstalled):
        _check(prepare, ['n'], NO_STEPS, absent=[UPDATE_LINE])
        _check(prepare, ['y'], NEW_STEPS, absent=[UPDATE_LINE])
    return True


def test_setup_script_makes_the_command_the_check_looks_for():
    script_path = os.path.join(shipped_dir_in(REPO_DIR), 'scripts', 'toshy-bincommands-setup.sh')
    with open(script_path, encoding='utf-8') as setup_file:
        link_lines = [line.split() for line in setup_file if line.startswith('ln -sf ')]
    assert '"${LOCAL_BIN}/toshy-config-start"' in [words[-1] for words in link_lines], link_lines
    return True


def _no_key(scene):
    scene.add_toshy('v26.12.5')
    scene.add_switcher('[Other]\napplicationswitcherEnabled=true\n[Plugins]\nblurEnabled=true\n')


def _no_file(scene):
    scene.add_toshy()
    scene.add_switcher()


def _system_file(scene, value):
    """The key in the second of the system's config folders; the first one has none."""
    folders = [os.path.join(scene.root, name) for name in ('first-xdg', 'second-xdg', 'third-xdg')]
    os.environ['XDG_CONFIG_DIRS'] = ':'.join(['', 'relative/xdg'] + folders)
    scene.put(os.path.join(folders[0], 'kwinrc'), '[Desktops]\nNumber=2\n')
    scene.put(os.path.join(folders[1], 'kwinrc'), f'[Plugins]\napplicationswitcherEnabled={value}\n')
    scene.put(os.path.join(folders[2], 'kwinrc'), '[Plugins]\napplicationswitcherEnabled=false\n')


def test_installed_script_is_upgraded():
    def _unreadable(scene):                 # a folder: unreadable for root, too
        scene.add_toshy()
        scene.add_switcher()
        os.makedirs(os.path.join(scene.home, '.config', 'kwinrc'))

    def _dangling_link(scene):
        scene.add_toshy()
        scene.add_switcher()
        os.symlink(os.path.join(scene.root, 'not-mounted', 'kwinrc'),
                    os.path.join(scene.home, '.config', 'kwinrc'))

    def _on_for_the_system(scene):
        _no_key(scene)
        _system_file(scene, 'true')

    for prepare in (_switched_on, _unreadable, _dangling_link, _on_for_the_system):
        _check(prepare, [], UPDATE_STEPS, present=[GOOD_LINE], absent=[OFF_LINE, UPDATE_LINE])
    return True


def test_missing_key_counts_only_on_an_update():
    def _off_for_the_system(scene):
        _no_key(scene)
        _system_file(scene, 'false')

    def _new_install(prepare):
        def _without_commands(scene):
            prepare(scene)
            for command in os.listdir(scene.local_bin):
                os.remove(os.path.join(scene.local_bin, command))
        return _without_commands

    for prepare in (_no_key, _no_file, _off_for_the_system):
        _check(prepare, [], NO_STEPS, present=[OFF_LINE], absent=[GOOD_LINE, UPDATE_LINE])
    for prepare in (_no_key, _no_file):
        _check(_new_install(prepare), [], NEW_STEPS, present=[GOOD_LINE], absent=[OFF_LINE])
    return True


def test_script_left_by_an_uninstall_gets_the_task_switcher_again():
    def _script_only(scene):
        scene.add_toshy(commands=())
        scene.add_switcher('[Plugins]\napplicationswitcherEnabled=true\n')

    _check(_script_only, [], NEW_STEPS, present=[GOOD_LINE], absent=[OFF_LINE, UPDATE_LINE])
    return True


def test_switched_off_script_is_left_alone():
    def _off_in_xdg_config_home(scene):
        other_config = os.path.join(scene.home, 'other-config')
        os.environ['XDG_CONFIG_HOME'] = other_config
        scene.add_toshy()
        scene.add_switcher('[Plugins]\napplicationswitcherEnabled=true\napplicationswitcherEnabled=False \n',
                            other_config)

    for prepare in (_switched_off, _off_in_xdg_config_home):
        _check(prepare, [], NO_STEPS, absent=[GOOD_LINE, UPDATE_LINE], present=[
            OFF_LINE, '(After you switch it on there, the next Toshy update also updates it, and',
            "'toshy-tweaks task-switcher' sets up the task switcher for it.)"])
    return True


def test_option_answers_in_advance():
    for prepare, no_words in ((_nothing_there, 'not installed'), (_toshy_only, 'not installed'),
                                (_switched_on, 'left as it is'), (_switched_off, 'left as it is')):
        _check(prepare, [], NEW_STEPS, app_switcher_wanted=True, present=[
            "Application Switcher KWin script: will be installed and switched on ('--app-switcher=yes')."])
        _check(prepare, [], NO_STEPS, app_switcher_wanted=False, present=[
            f"Application Switcher KWin script: {no_words} ('--app-switcher=no')."])
    return True


def test_fancy_pants_installs_in_every_case():
    for prepare in (_nothing_there, _toshy_only, _switched_on, _switched_off):
        for wanted in (None, True):
            _check(prepare, [], FANCY_STEPS, fancy_pants=True, app_switcher_wanted=wanted,
                    absent=[OFF_LINE, UPDATE_LINE])
    return True


def test_option_no_wins_over_fancy_pants():
    for prepare, no_words in ((_nothing_there, 'not installed'), (_toshy_only, 'not installed'),
                                (_switched_on, 'left as it is'), (_switched_off, 'left as it is')):
        _check(prepare, [], ['SingleClick'], fancy_pants=True, app_switcher_wanted=False, present=[
            f"Application Switcher KWin script: {no_words} ('--app-switcher=no')."])
    for plasma_version in PLASMA_VERSIONS:
        for words, expected in ((['--fancy-pants'], FANCY_STEPS), (['--app-switcher=no'], NO_STEPS),
                                (['--fancy-pants', '--app-switcher=no'], ['SingleClick']),
                                (['--app-switcher=yes', '--fancy-pants'], FANCY_STEPS)):
            with _Scene() as scene:
                _switched_on(scene)
                scene.settings(plasma_version)
                steps = _run_apply_tweaks(scene, words)
                assert steps == expected, (plasma_version, words, steps)
    return True


def test_barebones_config_is_not_asked():
    def _barebones_there(scene):
        scene.add_toshy()
        scene.put(os.path.join(scene.toshy_dir, 'toshy_config.py'),
                    '###  SLICE_MARK_START: barebones_user_cfg  ###\n###  SLICE_MARK_END: barebones_user_cfg  ###\n')

    for prepare, settings in ((_barebones_there, {}), (_nothing_there, {'barebones_config': True})):
        for plasma_version, route in _each_way():
            with _Scene() as scene:
                prepare(scene)
                scene.settings(plasma_version, **settings)
                asked, text = scene.questions(route, [])
                assert asked == [] and 'KWin script' not in text and not installer.cnfg.app_switcher, text
    return True


def test_option_on_four_commands():
    runners = {'install': 'run_install_sequence', 'install-user-files': 'run_user_files_sequence',
                'nix-install': 'run_nix_install_sequence', 'apply-tweaks': 'apply_desktop_tweaks'}
    given_words = ((['--app-switcher=yes'], True), (['--app-switcher', 'no'], False), ([], None))
    for command, runner_name in runners.items():
        for words, expected in given_words:
            with _Scene() as scene:
                scene.settings('6')
                seen = []

                def _runner(*_args):
                    seen.append((installer.cnfg.app_switcher_wanted, installer.cnfg.app_switcher))
                    raise _Reached()

                scene.patch('get_environment_info', lambda: None)
                scene.patch(runner_name, _runner)
                sys.argv = ['setup_toshy.py', command] + words
                try:
                    installer.main()
                except _Reached:
                    pass
                tweaks_only = command == 'apply-tweaks'
                assert seen == [(expected, expected if tweaks_only else None)], (command, words, seen)
                assert installer.cnfg.given_options == (
                    [] if expected is None else [('--app-switcher', 'yes' if expected else 'no')]), words
    args = argparse.Namespace(app_switcher='no', fancy_pants=True)
    assert installer.given_cli_options(args) == [('--fancy-pants', None), ('--app-switcher', 'no')]
    assert '--app-switcher' in installer.SHARED_INSTALL_OPTIONS
    return True


def _run_printed_command(scene, text):
    """Give the printed command to main(), with the real tweaks step. Returns its steps."""
    command_lines = [line for line in text.splitlines() if '--app-switcher=yes' in line]
    assert len(command_lines) == 1, text
    words = shlex.split(command_lines[0])
    script_index = [os.path.basename(word) for word in words].index('setup_toshy.py')
    assert words[script_index + 1] == 'apply-tweaks', words
    return words[:script_index + 1], _run_apply_tweaks(scene, words[script_index + 2:])


def _run_apply_tweaks(scene, option_words):
    """Run "apply-tweaks" with these options through main(). Returns the steps of the KDE tweaks."""
    steps = []
    scene.patch('get_environment_info', lambda: None)
    scene.patch('safe_shutdown', lambda _status: None)
    scene.patch('apply_desktop_tweaks', lambda: steps.extend(scene.tweak_steps()))
    sys.argv = ['setup_toshy.py', 'apply-tweaks'] + option_words
    with contextlib.redirect_stdout(io.StringIO()):
        installer.main()
    return steps


def test_printed_command_installs_the_script():
    for plasma_version, route in _each_way():
        with _Scene() as scene:
            scene.add_toshy()
            scene.settings(plasma_version)
            _asked, text = scene.questions(route, [])
            scene.settings(plasma_version)
            words, steps = _run_printed_command(scene, text)
            assert words == [installer.this_file_path] and steps == NEW_STEPS, (words, steps)
    return True


def test_printed_command_on_nixos():
    # Only "install-user-files" gets this far there
    for plasma_version, runtime_dir in (('5', None), ('6', None), ('6', '/nix/some where/runtime')):
        with _Scene(distro_id='nixos') as scene:
            scene.add_toshy()
            scene.settings(plasma_version)
            if runtime_dir:
                os.environ['TOSHY_RUNTIME_DIR'] = runtime_dir
            _asked, text = scene.questions('user-files', [])
            assert 'To install it, run this from a folder with the Toshy source:' in text, text
            scene.settings(plasma_version)
            words, steps = _run_printed_command(scene, text)
            python_path = os.path.join(runtime_dir or os.path.join(scene.home, 'runtime-link'), 'bin', 'python')
            assert words == [python_path, './setup_toshy.py'] and steps == NEW_STEPS, (words, steps)
    return True


def main():
    tests = [value for name, value in list(globals().items()) if name.startswith('test_')]
    passed = 0
    for test in tests:
        try:
            test()
        except Exception as test_err:       # noqa: BLE001 (report and go on)
            print(f'FAIL {test.__name__}: {type(test_err).__name__}: {test_err}')
        else:
            passed += 1
            print(f'ok   {test.__name__}')
    print(f'{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
