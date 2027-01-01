#!/usr/bin/env python3
"""
tests/test_cutefish_keyboard_mode.py

Toshy's change of Cutefish's keyboard mode to 'pc' and of its Launchpad's key, and the way back at
uninstall ('toshy_common/cutefish_keyboard.py' and 'cutefish_service.py'); where the installer and
the tweak 'cutefish-keys' use them; the warning when the config starts in the mode 'command', also
when Cutefish answers or shows notifications only later; and the config's reading of the Launchpad's key.

The D-Bus tools are stand-ins in a temporary folder that is the whole PATH. They keep the mode and
the shortcuts in a file, write down each call, and answer in the form of the real 'busctl', 'gdbus'
or 'dbus-send', with the rules of Cutefish's own shortcuts service. 'notify-send' is one too, and the
pauses of the warning are on a clock that only the test moves.
"""
__version__ = '20261231'

import io
import os
import ast
import sys
import json
import contextlib
import subprocess
import time

from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.test_setup_polo_provider import installer, _StandIn     # noqa: E402
from tests.test_window_check import _run_command                   # noqa: E402
from toshy_common.env_context import WM_UNIDENTIFIED_BY_LOGIC     # noqa: E402
from toshy_common import cutefish_keyboard                         # noqa: E402
from toshy_common.notification_manager import NotificationManager       # noqa: E402
from toshy_common.cutefish_service import SUPER_TAP, TOSHY_LAUNCHPAD_KEY           # noqa: E402
from toshy_common.env_context import EnvironmentContext            # noqa: E402
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI, resolve_outputs           # noqa: E402

TOOL_TEXT = '''#!{python}
import json, os, sys
folder = {folder!r}
tool, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(folder + '/calls', 'a') as calls:
    calls.write(json.dumps([tool] + args) + '\\n')
with open(folder + '/service') as service_file:
    service = json.load(service_file)
if any('NameHasOwner' in arg for arg in args):
    # The bus answers this, also when Cutefish does not
    assert args[-1].replace('string:', '') == 'org.freedesktop.Notifications'
    has_owner = str(service['shows_notices']).lower()
    print({{'busctl': 'b ' + has_owner, 'gdbus': '(%s,)' % has_owner, 'dbus-send': '   boolean ' + has_owner}}[tool])
    sys.exit()
if service['mode'] is None:
    sys.exit('The name org.cutefish.Keyboard1 was not provided by any .service files')
if any('Shortcuts1' in arg for arg in args):
    # Each mode has its own keys. In 'command' the Launchpad has none.
    keys = service['keys'].setdefault(service['mode'], {{'toggle-app-list': [], 'lock-screen': [[113, 10]]}})
    names = {{0xffeb: 'Super_L', 0xff1b: 'Escape', 113: 'q', 0x20: 'space', 0x1008ff41: 'XF86Launch1'}}
    if any('replaceAccelerator' in arg for arg in args):
        action, *numbers = [arg.split(':')[-1] for arg in args[-6:]]
        old, new = [int(number) for number in numbers[:2]], [int(number) for number in numbers[3:]]
        holders = [name for name, held in keys.items() if new in held]
        if old not in keys.get(action, []):
            result = 'not-found'
        elif holders and service.get('asked') != [action, new]:
            result, service['asked'] = 'conflict-can-override', [action, new]
        elif service['refuses_keys']:
            result = 'key-not-allowed'
        else:
            result = 'success'
            for name in holders:
                keys[name].remove(new)
            keys[action][keys[action].index(old)] = new
        with open(folder + '/service', 'w') as service_file:
            json.dump(service, service_file)
        answer = json.dumps({{'result': result}})
    else:
        answer = json.dumps({{'actions': [{{'name': name, 'defaults': [], 'accelerators': [
            {{'keysym': key[0], 'modifiers': key[1], 'keyName': names[key[0]], 'keyText': "'"}} for key in held]}}
            for name, held in keys.items()]}})
    if service['shortcuts_answer'] is not None:
        answer = service['shortcuts_answer']
    print({{'busctl': json.dumps({{'type': 's', 'data': [answer]}}), 'gdbus': repr((answer,)),
            'dbus-send': '   ' + answer}}[tool])
    sys.exit()
setting = any('setShortcutConvention' in arg for arg in args)
if setting:
    wanted = args[-1].replace('string:', '')
    accepted = wanted in service['accepts']
    if accepted:
        service['mode'] = wanted
        with open(folder + '/service', 'w') as service_file:
            json.dump(service, service_file)
    answers = {{'busctl': 'b %s' % str(accepted).lower(), 'gdbus': '(%s,)' % str(accepted).lower(),
                'dbus-send': '   boolean %s' % str(accepted).lower()}}
else:
    answers = {{'busctl': 's "%s"' % service['mode'], 'gdbus': "(<'%s'>,)" % service['mode'],
                'dbus-send': '   variant       %s' % service['mode']}}
print(service.get('answer') or answers[tool])
'''


class Cutefish:
    """A Cutefish session with a keyboard service, a state folder and one or more D-Bus tools."""

    def __init__(self, folder, monkeypatch):
        self.folder = folder
        self.state_path = folder / 'state' / 'toshy' / 'cutefish-keyboard-mode'
        (folder / 'bin').mkdir()
        self.tools('busctl')
        monkeypatch.setenv('PATH', str(folder / 'bin'))
        monkeypatch.setenv('XDG_STATE_HOME', str(folder / 'state'))
        self.has('command')

    def tools(self, *names):
        for old in (self.folder / 'bin').iterdir():
            old.unlink()
        for name in names:
            tool = self.folder / 'bin' / name
            tool.write_text(TOOL_TEXT.format(python=sys.executable, folder=str(self.folder)))
            tool.chmod(0o755)
        # Only looked for, where a test gives the config a sender of its own
        (self.folder / 'bin' / 'notify-send').write_text('#!/bin/sh\nexit 1\n')
        (self.folder / 'bin' / 'notify-send').chmod(0o755)

    def has(self, mode, accepts=('pc', 'command', 'other-mode'), answer=None, launchpad=(SUPER_TAP,), others=None,
            refuses_keys=False, shortcuts_answer=None, shows_notices=True):
        keys = {'toggle-app-list': launchpad, 'stop-screen-recording': [[0xff1b, 10]], **(others or {})}
        (self.folder / 'service').write_text(json.dumps({
            'mode': mode, 'accepts': accepts, 'answer': answer, 'keys': {'pc': keys}, 'refuses_keys': refuses_keys,
            'shortcuts_answer': shortcuts_answer, 'shows_notices': shows_notices}))

    @property
    def launchpad(self):
        """The Launchpad's keys in the mode 'pc'."""
        keys = json.loads((self.folder / 'service').read_text())['keys']['pc']['toggle-app-list']
        return [tuple(key) for key in keys]

    @property
    def launchpad_remembered(self):
        return (self.state_path.parent / 'cutefish-launchpad-key').exists()

    @property
    def mode(self):
        return json.loads((self.folder / 'service').read_text())['mode']

    @property
    def remembered(self):
        return self.state_path.read_text() if self.state_path.exists() else None

    def calls(self):
        path = self.folder / 'calls'
        calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        if calls:
            path.unlink()
        return calls

    def run(self, function, command='./setup_toshy.py apply-tweaks'):
        """What the function prints, errors included."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            function(command)
        return output.getvalue()

    def install(self):
        return self.run(cutefish_keyboard._set_pc_mode)

    def uninstall(self):
        return self.run(cutefish_keyboard._restore_mode, './setup_toshy.py remove-tweaks')


@pytest.fixture
def cutefish(tmp_path, monkeypatch):
    return Cutefish(tmp_path, monkeypatch)


@pytest.mark.parametrize('tool', ['busctl', 'gdbus', 'dbus-send'])
def test_install_sets_pc_and_uninstall_puts_the_mode_back(cutefish, tool):
    cutefish.tools(tool)
    for users_mode in ('command', 'other-mode'):
        cutefish.has(users_mode)
        text = cutefish.install()
        assert f"from '{users_mode}' to 'pc'" in text and 'Uninstalling' in text
        assert (cutefish.mode, cutefish.remembered) == ('pc', f'{users_mode}\n')
        text = cutefish.uninstall()
        assert f"back to '{users_mode}'" in text
        assert (cutefish.mode, cutefish.remembered) == (users_mode, None)
    assert {call[0] for call in cutefish.calls()} == {tool}


def test_more_installs_keep_the_remembered_mode(cutefish):
    cutefish.install()
    cutefish.calls()
    for _ in range(3):
        assert "'pc' already" in cutefish.install()
        assert (cutefish.mode, cutefish.remembered) == ('pc', 'command\n')
    assert not [call for call in cutefish.calls() if 'setShortcutConvention' in call]
    cutefish.uninstall()
    assert cutefish.mode == 'command'


def test_a_mode_the_user_sets_later_stays(cutefish):
    cutefish.install()
    cutefish.has('other-mode')
    assert "left at 'other-mode'" in cutefish.uninstall()
    assert (cutefish.mode, cutefish.remembered) == ('other-mode', None)
    # Changed while Toshy is installed, and set again: the way back is to the first mode
    cutefish.has('command')
    cutefish.install()
    cutefish.has('other-mode')
    assert "puts 'command' back" in cutefish.install()
    cutefish.uninstall()
    assert cutefish.mode == 'command'


def test_pc_before_the_first_install_stays(cutefish):
    cutefish.has('pc')
    cutefish.install()
    assert cutefish.remembered is None
    assert 'left as it is' in cutefish.uninstall()
    assert cutefish.mode == 'pc'


def test_without_a_session_it_says_what_to_do(cutefish):
    cutefish.has(None)
    text = cutefish.install()
    assert 'was not changed' in text and './setup_toshy.py apply-tweaks' in text and 'Keyboard page' in text
    assert cutefish.remembered is None
    cutefish.has('command')
    cutefish.install()
    cutefish.has(None)
    text = cutefish.uninstall()
    assert "was not put back to 'command'" in text and './setup_toshy.py remove-tweaks' in text
    assert cutefish.remembered == 'command\n'
    # Later, in the session
    cutefish.has('pc')
    cutefish.uninstall()
    assert (cutefish.mode, cutefish.remembered) == ('command', None)


def test_without_a_dbus_tool_it_says_what_to_do(cutefish):
    cutefish.tools()
    assert './setup_toshy.py apply-tweaks' in cutefish.install()
    assert (cutefish.mode, cutefish.remembered) == ('command', None)


def test_a_refused_mode_is_no_success(cutefish):
    cutefish.has('command', accepts=('command', 'other-mode'))
    text = cutefish.install()
    assert "did not accept the keyboard mode 'pc'" in text and 'Changed' not in text
    cutefish.has('pc', accepts=('pc',))
    assert "was not put back to 'command'" in cutefish.uninstall()
    assert (cutefish.mode, cutefish.remembered) == ('pc', 'command\n')


def test_answers_of_another_form_change_nothing(cutefish):
    for answer in ('s "two words"', 's ""', 'u 7', '; touch x', 's "' + 'long' * 30 + '"', 's "pc\x1b[31m"',
                    's "pc" s "command"', '-s'):
        cutefish.has('command', answer=answer)
        assert 'was not changed' in cutefish.install(), answer
        assert (cutefish.mode, cutefish.remembered) == ('command', None), answer
    assert not [call for call in cutefish.calls() if 'setShortcutConvention' in call]


def test_a_damaged_memory_is_not_sent(cutefish):
    cutefish.state_path.parent.mkdir(parents=True)
    for content in (b'', b'\n\n', b'--help\n', b'two words\n', b'\xff\xfe', b'command' * 50, b'pc\n'):
        cutefish.has('pc')
        cutefish.state_path.write_bytes(content)
        cutefish.uninstall()
        assert (cutefish.mode, cutefish.remembered) == ('pc', None), content
    assert not cutefish.calls()


def test_a_mode_that_cannot_be_saved_is_not_changed(cutefish):
    (cutefish.folder / 'state').write_text('a file where the folder should be')
    text = cutefish.install()
    assert 'could not be saved' in text and 'Keyboard page' in text
    assert cutefish.mode == 'command'


def _move(cutefish):
    return cutefish.run(lambda command: cutefish_keyboard._move_launchpad_key())


def _restore(cutefish):
    return cutefish.run(cutefish_keyboard._restore_launchpad_key, './setup_toshy.py remove-tweaks')


@pytest.mark.parametrize('tool', ['busctl', 'gdbus', 'dbus-send'])
def test_the_launchpad_key_is_moved_and_put_back(cutefish, tool):
    cutefish.tools(tool)
    # The second time with a further key of the user's, which stays
    for more_keys in ([], [(0x20, 12)]):
        cutefish.has('pc', launchpad=[SUPER_TAP] + more_keys)
        assert 'to Super+Escape' in _move(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == ([TOSHY_LAUNCHPAD_KEY] + more_keys, True)
        assert 'already' in _move(cutefish) and cutefish.launchpad_remembered
        assert 'opens Cutefish\'s Launchpad again' in _restore(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == ([SUPER_TAP] + more_keys, False)
    assert {call[0] for call in cutefish.calls()} == {tool}


def test_the_users_own_launchpad_key_stays(cutefish):
    for own_keys, words in (([(0x20, 8)], 'Super+space'), ([(0x1008ff41, 0), (0x20, 6)], 'XF86Launch1 or Ctrl+Alt+space'),
                            ([], 'no key')):
        cutefish.has('pc', launchpad=own_keys)
        assert f'set by hand: {words}.' in _move(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == (own_keys, False)
        # Set after Toshy's change
        cutefish.has('pc')
        _move(cutefish)
        cutefish.has('pc', launchpad=own_keys)
        assert 'left as it was set' in _restore(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == (own_keys, False)
    # The Super key, put back by the user, is a choice too: the next install leaves it
    cutefish.has('pc')
    _move(cutefish)
    cutefish.has('pc')
    assert 'set by hand: Super_L.' in _move(cutefish)
    assert cutefish.launchpad == [SUPER_TAP]


def test_a_key_that_does_something_else_is_not_taken(cutefish):
    for _ in range(3):
        cutefish.has('pc', others={'custom-command-2': [TOSHY_LAUNCHPAD_KEY]})
        for _ in range(2):      # Cutefish takes a second identical request as the confirmation
            assert "something else ('custom-command-2')" in _move(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == ([SUPER_TAP], False)
    cutefish.has('pc')
    _move(cutefish)
    cutefish.has('pc', launchpad=[TOSHY_LAUNCHPAD_KEY], others={'custom-command-2': [SUPER_TAP]})
    assert 'left as it was set' in _restore(cutefish)
    assert cutefish.launchpad == [TOSHY_LAUNCHPAD_KEY]


def test_unknown_answers_change_no_key(cutefish):
    good_key = {'keysym': 0xffeb, 'modifiers': 0, 'keyName': 'Super_L'}
    for answer in ('', 'no json', '[]', '7', '{}', '{"actions": 7}', '{"actions": ["toggle-app-list"]}',
                    json.dumps({'actions': [{'name': 'toggle-overview', 'accelerators': [good_key]}]}),
                    json.dumps({'actions': [{'name': 'toggle-app-list', 'keys': [good_key]}]}),
                    json.dumps({'actions': [{'name': 'toggle-app-list', 'accelerators': [dict(good_key, keysym='x')]}]}),
                    json.dumps({'actions': [{'name': 'toggle-app-list', 'accelerators': [dict(good_key, modifiers=[])]}]})):
        cutefish.has('pc', shortcuts_answer=answer)
        cutefish.calls()
        assert 'was not changed' in _move(cutefish), answer
        assert not [call for call in cutefish.calls() if any('replaceAccelerator' in arg for arg in call)], answer
        assert not cutefish.launchpad_remembered, answer


def test_a_refused_key_is_no_success(cutefish):
    cutefish.has('pc', refuses_keys=True)
    text = _move(cutefish)
    assert 'did not accept' in text and 'Changed' not in text and not cutefish.launchpad_remembered
    cutefish.has('pc')
    _move(cutefish)
    cutefish.has('pc', launchpad=[TOSHY_LAUNCHPAD_KEY], refuses_keys=True)
    assert 'did not accept' in _restore(cutefish) and cutefish.launchpad_remembered


def test_a_key_that_cannot_be_reached_is_put_back_later(cutefish):
    cutefish.has('pc')
    _move(cutefish)
    for mode, words in ((None, './setup_toshy.py remove-tweaks'), ('command', "only in the keyboard mode 'pc'")):
        cutefish.has(mode, launchpad=[TOSHY_LAUNCHPAD_KEY])
        assert words in _restore(cutefish)
        assert (cutefish.launchpad, cutefish.launchpad_remembered) == ([TOSHY_LAUNCHPAD_KEY], True)
    cutefish.has('pc', launchpad=[TOSHY_LAUNCHPAD_KEY])
    _restore(cutefish)
    assert (cutefish.launchpad, cutefish.launchpad_remembered) == ([SUPER_TAP], False)


def test_a_launchpad_key_that_cannot_be_saved_is_not_changed(cutefish):
    cutefish.has('pc')
    (cutefish.folder / 'state').write_text('a file where the folder should be')
    assert 'could not be saved' in _move(cutefish)
    assert cutefish.launchpad == [SUPER_TAP]


def test_cmd_space_sends_the_key_that_is_set(cutefish):
    session = EnvironmentContext(DESKTOP_ENV='cutefish', WINDOW_MGR='cutefish-compositor', SESSION_TYPE='wayland')

    def launcher():
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return resolve_outputs(session)[SLOT_LAUNCHER_UI].combo

    for keys, combo in (([SUPER_TAP], 'Super'), ([TOSHY_LAUNCHPAD_KEY], 'Super-Esc'), ([(0x20, 12)], 'Alt-Super-Space'),
                        ([(0x20, 16), (0x20, 3)], 'Shift-C-Space'),
                        ([], 'Super-Esc')):       # as in the mode 'command', which has no key for it
        cutefish.has('pc', launchpad=keys)
        assert launcher() == combo, keys
    # No answer: the key that the installer sets
    cutefish.has(None)
    assert launcher() == 'Super-Esc'


class _Settings:
    venv_path = '/nonexistent'
    toshy_dir_path = '/nonexistent'
    separator = '-' * 20
    barebones_config = fancy_pants = tweak_applied = systemctl_present = None
    nonsystemd_autostart_off = False
    polo_entries_reconciled = True


RELOAD_RUNNING_CONFIG = cutefish_keyboard._reload_running_config


@pytest.fixture(autouse=True)
def reloads(monkeypatch):
    """How often the running config was told to start again."""
    calls = []
    monkeypatch.setattr(cutefish_keyboard, '_reload_running_config', lambda: calls.append('reload'))
    return calls


def _installer_step(step, barebones=False, during_install=None, **environment):
    """What the installer's step prints on this desktop, with everything but Cutefish's part replaced."""
    others = {name: lambda *args, **kwargs: None for name in (
        'apply_tweaks_Cinnamon', 'apply_tweaks_GNOME', 'apply_tweaks_KDE', 'remove_tweaks_Cinnamon',
        'remove_tweaks_GNOME', 'remove_tweaks_KDE', 'show_task_completed_msg')}
    output = io.StringIO()
    with _StandIn(cnfg=_Settings(), env_ctx=installer.EnvironmentContext(**environment),
                    is_barebones_config_file=lambda: barebones,
                    polo_gsettings_schema_installed=lambda: False, **others):
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            getattr(installer, step)(**({} if during_install is None else {'during_install': during_install}))
    return output.getvalue()


NEW_CUTEFISH = {'DESKTOP_ENV': 'cutefish', 'WINDOW_MGR': 'cutefish-compositor', 'SESSION_TYPE': 'wayland',
                'DISTRO_ID': 'cutefish'}


def test_the_installer_changes_it_on_the_new_cutefish_only(cutefish):
    for changes in ({'WINDOW_MGR': 'kwin_x11', 'SESSION_TYPE': 'x11'},
                    {'WINDOW_MGR': 'kwin', 'SESSION_TYPE': 'x11', 'DISTRO_ID': 'ubuntu'},
                    {'WINDOW_MGR': 'kwin_wayland', 'DESKTOP_ENV': 'lxqt'},
                    {'WINDOW_MGR': 'sway', 'DESKTOP_ENV': 'sway', 'DISTRO_ID': 'arch'}):
        environment = dict(NEW_CUTEFISH, **changes)
        text = _installer_step('apply_cutefish_tweaks', **environment)
        text += _installer_step('remove_cutefish_tweaks', **environment)
        assert 'Cutefish' not in text, changes
    assert cutefish.calls() == []
    # Another distro with the new desktop; and an ssh login, where the desktop has no name
    for changes in ({}, {'DISTRO_ID': 'debian'}, {'DESKTOP_ENV': 'none_detected', 'SESSION_TYPE': 'tty'}):
        cutefish.has('command')
        _installer_step('apply_cutefish_tweaks', **dict(NEW_CUTEFISH, **changes))
        assert (cutefish.mode, cutefish.launchpad) == ('pc', [TOSHY_LAUNCHPAD_KEY]), changes
        _installer_step('remove_cutefish_tweaks', **dict(NEW_CUTEFISH, **changes))
        assert (cutefish.mode, cutefish.launchpad) == ('command', [SUPER_TAP]), changes


def test_the_running_config_is_restarted_only_after_a_change(cutefish, reloads):
    for step, wanted in (('apply', 1), ('apply', 0), ('remove', 1), ('remove', 0)):
        _installer_step(f'{step}_cutefish_tweaks', **NEW_CUTEFISH)
        assert len(reloads) == wanted, step
        reloads.clear()
    # The user's own key, and only the mode is wrong
    cutefish.has('command', launchpad=[(0x20, 8)])
    _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
    assert reloads == ['reload']


def test_an_install_changes_nothing_that_runs(cutefish, reloads):
    """The install sequence starts the config after this step."""
    _installer_step('apply_cutefish_tweaks', during_install=True, **NEW_CUTEFISH)
    assert (cutefish.mode, cutefish.launchpad, reloads) == ('pc', [TOSHY_LAUNCHPAD_KEY], [])


def test_a_running_config_starts_again_in_the_final_mode(cutefish, monkeypatch):
    modes_at_start = []
    monkeypatch.setattr(cutefish_keyboard, '_reload_running_config', lambda: modes_at_start.append(cutefish.mode))
    for step in ('apply', 'remove'):
        _installer_step(f'{step}_cutefish_tweaks', **NEW_CUTEFISH)
    assert modes_at_start == ['pc', 'command']


def test_an_update_leaves_cutefishs_shortcuts_to_who_switched_toshy_off(cutefish, monkeypatch):
    monkeypatch.setattr(cutefish_keyboard, '_keymapper_lacks_cutefish', lambda python_path: False)
    for mode, is_off, during_install, wanted in (
            ('command', True, True, 'command'), ('other-mode', True, True, 'other-mode'), ('pc', True, True, 'pc'),
            ('command', False, True, 'pc'), ('command', True, False, 'pc')):       # the last: "apply-tweaks"
        cutefish.has(mode)
        with _StandIn(autostart_is_switched_off=lambda: is_off):
            text = _installer_step('apply_cutefish_tweaks', during_install=during_install, **NEW_CUTEFISH)
        case = (mode, is_off, during_install, text)
        assert cutefish.mode == wanted, case
        assert cutefish.launchpad == [TOSHY_LAUNCHPAD_KEY if wanted == 'pc' else SUPER_TAP], case
        lines = (f"Cutefish's keyboard mode stays '{mode}', as 'Autostart Toshy' is off. To use Toshy's shortcuts, "
                    f"run './setup_toshy.py apply-tweaks'.\n"
                    f"This update still starts Toshy, which then runs until the next logout. To stop it now, run "
                    f"'toshy-services-stop'.\n")
        assert (lines in text) == (wanted != 'pc'), case
        assert ('This update still starts Toshy' in text) == (wanted != 'pc'), case
        cutefish.run(lambda command: cutefish_keyboard.remove_tweaks(command))
    # Not to be asked: the usual words on what to do
    cutefish.has(None)
    with _StandIn(autostart_is_switched_off=lambda: True):
        assert 'was not changed' in _installer_step('apply_cutefish_tweaks', during_install=True, **NEW_CUTEFISH)


def test_the_restart_is_of_the_config_service_if_it_runs(tmp_path, monkeypatch, capsys):
    calls_path, systemctl = tmp_path / 'systemctl-calls', tmp_path / 'bin' / 'systemctl'
    systemctl.parent.mkdir()
    monkeypatch.setenv('PATH', str(systemctl.parent))
    RELOAD_RUNNING_CONFIG()
    assert "restart it ('toshy-config-restart')" in capsys.readouterr().out     # no 'systemctl' here
    for exit_status in (0, 5):
        systemctl.write_text(f'#!/bin/sh\necho "$*" >> "{calls_path}"\nexit {exit_status}\n')
        systemctl.chmod(0o755)
        RELOAD_RUNNING_CONFIG()
    # 'try-restart' starts nothing that the user has stopped
    assert calls_path.read_text().splitlines() == ['--user try-restart toshy-config.service'] * 2
    assert os.path.isfile(os.path.join(shipped_paths.SHIPPED_DIR, 'systemd-user-service-units', 'toshy-config.service'))


def _calls_in(function_name):
    """The calls of this function of the installer, and the names it uses, in the order of the source:
    two lists of (line, name, keyword arguments)."""
    with open(installer.__file__, encoding='utf-8') as source_file:
        (function,) = [node for node in ast.parse(source_file.read()).body
                        if isinstance(node, ast.FunctionDef) and node.name == function_name]
    calls = [(node.lineno, node.func.id, [keyword.arg for keyword in node.keywords])
                for node in ast.walk(function) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
    names = [(node.lineno, node.id, None) for node in ast.walk(function) if isinstance(node, ast.Name)]
    return sorted(calls, key=lambda call: call[0]), sorted(names, key=lambda name: name[0])


def test_the_mode_is_set_before_the_config_starts():
    """Else the first start warns about a mode that the installer is about to change."""
    # 'autostart_config_nonsystemd' reads the autostart setting that this step asks for
    for sequence, before in (
            ('run_install_sequence', ['autostart_config_nonsystemd', 'install_pip_packages', 'install_bin_commands']),
            ('install_user_files_steps', ['install_toshy_files', 'autostart_config_nonsystemd', 'install_bin_commands'])):
        calls, _names = _calls_in(sequence)
        lines = {name: line for line, name, _keywords in calls}
        (keywords,) = [keywords for _line, name, keywords in calls if name == 'apply_cutefish_tweaks']
        assert keywords == ['during_install'], sequence
        for name in before:
            assert lines[name] < lines['apply_cutefish_tweaks'], (sequence, name)
        assert lines['apply_cutefish_tweaks'] < lines['setup_systemd_services'], sequence


@pytest.mark.parametrize('command, steps', [
    ('apply-tweaks', [('apply_cutefish_tweaks', {}), ('apply_desktop_tweaks', {})]),
    ('remove-tweaks', [('remove_cutefish_tweaks', {}), ('remove_desktop_tweaks', {})])])
def test_the_tweaks_commands_include_cutefish(monkeypatch, command, steps):
    """Without 'during_install': the command is the user's word, and restarts a running config."""
    steps_run = []

    def recorder(name):
        return lambda **options: steps_run.append((name, options))

    monkeypatch.setattr(sys, 'argv', ['setup_toshy.py', command])
    stand_ins = {f'{verb}_{what}_tweaks': recorder(f'{verb}_{what}_tweaks')
                    for verb in ('apply', 'remove') for what in ('cutefish', 'desktop')}
    with _StandIn(cnfg=installer.InstallerSettings(), get_environment_info=lambda: None, safe_shutdown=lambda status: None, **stand_ins):
        with contextlib.redirect_stdout(io.StringIO()):
            installer.main()
    assert steps_run == steps


def test_the_uninstall_puts_the_mode_back_after_toshy_stopped():
    """Else a config that is still running starts again in a mode that it warns about."""
    calls, names = _calls_in('uninstall_toshy')
    (restore_line,) = [line for line, name, _keywords in calls if name == 'remove_cutefish_tweaks']
    for name in ('toshy_cfg_stop_cmd', 'toshy_svcs_stop_cmd', 'sysd_rm_cmd'):
        assert max(line for line, used, _none in names if used == name) < restore_line, name


def test_the_hint_names_the_installed_command_when_there_is_one(cutefish, tmp_path, monkeypatch):
    monkeypatch.setattr(_Settings, 'toshy_dir_path', str(tmp_path / 'toshy'))
    installed = [tmp_path / 'toshy' / 'app' / 'scripts' / 'toshy-cutefish-keys.sh',
                    tmp_path / 'home' / '.local' / 'bin' / 'toshy-tweaks']
    cutefish.has(None)
    with _StandIn(home_dir=str(tmp_path / 'home')):
        for path in installed:
            assert 'apply-tweaks' in _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
            path.parent.mkdir(parents=True)
            path.write_text('')
        text = _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
    assert 'toshy-tweaks cutefish-keys' in text and 'apply-tweaks' not in text


def _tweak(monkeypatch, tmp_path, window_mgr='cutefish-compositor', config_text='SLICE_MARK'):
    """Exit status and output of the tweak 'cutefish-keys' in this session."""
    from toshy_common import env_context
    monkeypatch.setattr(env_context, 'detect_environment', lambda: EnvironmentContext(WINDOW_MGR=window_mgr))
    monkeypatch.setattr(cutefish_keyboard, 'config_folder', lambda: str(tmp_path))
    (tmp_path / 'toshy_config.py').write_text(config_text)
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        status = cutefish_keyboard.main()
    return status, output.getvalue()


def test_the_tweak_does_what_the_installer_does(cutefish, tmp_path, monkeypatch, reloads):
    monkeypatch.setattr(cutefish_keyboard, '_keymapper_lacks_cutefish', lambda python_path: False)
    _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
    # The user chooses the other mode in the settings; the Launchpad's key in 'pc' is still ours
    cutefish.has('command', launchpad=[TOSHY_LAUNCHPAD_KEY])
    reloads.clear()
    status, text = _tweak(monkeypatch, tmp_path)
    assert (status, cutefish.mode, reloads) == (0, 'pc', ['reload']), text
    assert "with 'toshy-services-enable ; toshy-services-start'" in text
    assert _tweak(monkeypatch, tmp_path)[0] == 0 and reloads == ['reload']
    _installer_step('remove_cutefish_tweaks', **NEW_CUTEFISH)
    assert (cutefish.mode, cutefish.launchpad) == ('command', [SUPER_TAP])


def test_the_tweak_says_why_it_does_nothing(cutefish, tmp_path, monkeypatch):
    barebones_text = "###  SLICE_MARK_START: barebones_user_cfg  ###  EDITS OUTSIDE"
    for settings, words in (({'window_mgr': 'kwin_x11'}, 'not Cutefish 1.0'), ({'window_mgr': None}, 'not Cutefish 1.0'),
                            ({'config_text': barebones_text}, 'barebones')):
        status, text = _tweak(monkeypatch, tmp_path, **settings)
        assert (status, words in text, cutefish.mode) == (1, True, 'command'), (settings, text)
    monkeypatch.setattr(cutefish_keyboard, '_keymapper_lacks_cutefish', lambda python_path: True)
    status, text = _tweak(monkeypatch, tmp_path)
    assert (status, 'does not\nsupport' in text, cutefish.mode) == (1, True, 'command')
    monkeypatch.setattr(cutefish_keyboard, '_keymapper_lacks_cutefish', lambda python_path: False)
    cutefish.has(None)
    status, text = _tweak(monkeypatch, tmp_path)
    assert status == 1 and 'toshy-tweaks cutefish-keys' in text and 'Keyboard page' in text
    assert "restart Toshy with 'toshy-services-restart'" in text
    assert 'toshy-services-enable' not in text


def _start(notices):
    """What the config logs when it starts; its notifications go to 'notices'."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        cutefish_keyboard.start_mode_check(lambda **notice: notices.append(notice) or True).join(timeout=30)
    return output.getvalue()


def test_a_start_in_the_mode_command_warns(cutefish, tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    notices = []
    text = _start(notices)
    (notice,) = notices
    for words in (text, notice['message']):
        for command in ('toshy-tweaks cutefish-keys', 'toshy-services-stop', 'toshy-services-disable'):
            assert command in words, (command, words)
    assert '"Ctrl" as the shortcut key on the Keyboard page' in text and text.count('(EE)') == 1
    # The tweak first; after the other way the config has to read the Launchpad's key again
    in_order = [text.index(words) for words in ("run 'toshy-tweaks cutefish-keys'", '"Ctrl"', "'toshy-services-restart'",
                                                "Cutefish's own remapping")]
    assert in_order == sorted(in_order), text
    assert len(notice['message']) <= 187        # what the four lines of Cutefish's notifications hold
    # A service that keeps failing: each start is logged, and only the first shows a notification
    notice_path = tmp_path / cutefish_keyboard.NOTICE_FILE
    for _ in range(3):
        assert 'toshy-tweaks' in _start(notices)
        assert len(notices) == 1
    a_minute_ago = notice_path.stat().st_mtime - 60
    os.utime(notice_path, (a_minute_ago, a_minute_ago))
    _start(notices)
    assert len(notices) == 2
    assert cutefish.mode == 'command' and not [call for call in cutefish.calls() if 'setShortcutConvention' in call]


def test_a_start_in_any_other_state_is_silent(cutefish, tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    notices = []
    for settings in ({'mode': 'pc'}, {'mode': 'other-mode'}):
        cutefish.has(**settings)
        assert (_start(notices), notices) == ('', []), settings


class _Login:
    """A login on a clock that only the config's pauses move: after each, 'changes' has what is new by then."""

    def __init__(self, cutefish, tmp_path, monkeypatch):
        self.now, self.changes, self.cutefish = 0, {}, cutefish
        monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
        monkeypatch.setattr(cutefish_keyboard, 'time', SimpleNamespace(
            sleep=self.sleep, monotonic=lambda: self.now, time=time.time))

    def sleep(self, seconds):
        assert seconds >= 1, 'a busy loop'
        self.now += seconds
        for moment in sorted(moment for moment in self.changes if moment <= self.now):
            self.cutefish.has(**self.changes.pop(moment))


@pytest.fixture
def login(cutefish, tmp_path, monkeypatch):
    return _Login(cutefish, tmp_path, monkeypatch)


@pytest.mark.parametrize('tool', ['busctl', 'gdbus', 'dbus-send'])
def test_a_cutefish_that_answers_late_still_gets_the_notice(cutefish, login, tool):
    cutefish.tools(tool)
    cutefish.has(None, shows_notices=False)
    login.changes = {9: {'mode': 'command', 'shows_notices': False}, 31: {'mode': 'command'}}
    notices = []
    text = _start(notices)
    assert len(notices) == 1 and 31 <= login.now <= 33
    in_order = [text.index(words) for words in (
        "Waiting for Cutefish's answer about its keyboard mode, for about 60 s", "keyboard mode: command",
        'Cutefish is remapping the keys too', "Waiting for a program that shows notifications", ': there.')]
    assert in_order == sorted(in_order), text
    # The question is to the bus: a call to the name could start another desktop's service
    assert not [call for call in cutefish.calls() if 'org.freedesktop.Notifications' in ' '.join(call)
                and 'NameHasOwner' not in ' '.join(call)]


def test_a_late_answer_that_is_pc_gives_no_warning(cutefish, login):
    cutefish.has(None)
    login.changes = {9: {'mode': 'pc'}}
    notices = []
    text = _start(notices)
    assert notices == [] and '(EE)' not in text and 'keyboard mode: pc' in text


def test_no_answer_ends_the_wait(cutefish, login):
    notices = []
    for settings in ({'mode': None}, {'mode': 'command', 'answer': 'u 7'}):
        cutefish.has(**settings)
        login.now = 0
        text = _start(notices)
        assert notices == [] and 60 <= login.now <= 62 and 'given up' in text and '(EE)' not in text, settings
    cutefish.has('command', shows_notices=False)
    login.now = 0
    text = _start(notices)
    assert notices == [] and 60 <= login.now <= 62 and 'given up' in text and text.count('(EE)') == 1
    # Nothing was shown, so the next start may show it
    cutefish.has('command')
    _start(notices)
    assert len(notices) == 1


def test_a_mode_changed_during_the_wait_needs_no_notice(cutefish, login):
    cutefish.has('command', shows_notices=False)
    login.changes = {9: {'mode': 'pc', 'shows_notices': False}, 31: {'mode': 'pc'}}
    notices = []
    text = _start(notices)
    assert notices == [] and 31 <= login.now <= 33 and "it is 'pc' now" in text


def test_a_notification_that_fails_or_hangs_is_sent_again(cutefish, login, tmp_path, monkeypatch):
    """With the real NotificationManager and a stand-in for 'notify-send'."""
    monkeypatch.setattr(cutefish_keyboard, 'SEND_LIMIT_SECS', 1)
    sent_path = tmp_path / 'sent'
    notify_send = tmp_path / 'bin' / 'notify-send'
    for trouble in ('exit 1', 'exec /bin/sleep 20', None):
        sent_path.write_text('')
        cutefish.tools('busctl')
        # Its first notification has the trouble. It takes '-p', with which the config's would be replaced
        notify_send.write_text(f"""#!/bin/sh
[ "$1" = --help ] && echo --print-id && exit
echo "$*" >> '{sent_path}'
[ -e '{tmp_path}/troubled' ] && exit
: > '{tmp_path}/troubled'
{trouble}
""")
        notify_send.chmod(0o755)
        if trouble is None:
            notify_send.unlink()
        for name in ('troubled', cutefish_keyboard.NOTICE_FILE):
            if (tmp_path / name).exists():
                (tmp_path / name).unlink()
        output = io.StringIO()
        login.now = 0
        with contextlib.redirect_stdout(output):
            thread = cutefish_keyboard.start_mode_check(NotificationManager(title='Toshy').send_notification)
            thread.join(timeout=30)
        assert not thread.is_alive()
        sent = [line for line in sent_path.read_text().splitlines() if line]
        text = output.getvalue()
        if trouble is None:
            assert sent == [] and login.now == 0 and "'notify-send' is not installed" in text, text
            continue
        assert len(sent) == 2 and login.now == 2 and ': sent.' in text, (trouble, sent, text)
        assert all('--urgency=critical' in line and ' -r ' not in line for line in sent), sent


def test_a_config_that_starts_again_at_once_shows_one_notice(cutefish, login, tmp_path):
    """At a login the first start can end before anything can show the notice."""
    notices = []
    cutefish.has('command', shows_notices=False)
    _start(notices)
    cutefish.has('command')
    _start(notices)
    assert len(notices) == 1
    # Each start counts from the one before, so that a longer row shows no second one
    notice_path = tmp_path / cutefish_keyboard.NOTICE_FILE
    for pause in (5, 20, 25):
        earlier = notice_path.stat().st_mtime - pause
        os.utime(notice_path, (earlier, earlier))
        text = _start(notices)
        assert len(notices) == 1 and 'one was sent a moment ago' in text, pause


def _start_with(outcomes):
    """How often a start sends, and what it logs. Each outcome is an exception or what the sender
    returns; the last one stays."""
    attempts = []

    def sender(**_notice):
        outcome = outcomes[min(len(attempts), len(outcomes) - 1)]
        attempts.append(outcome)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with contextlib.redirect_stdout(io.StringIO()) as output:
        cutefish_keyboard.start_mode_check(sender).join(timeout=30)
    return len(attempts), output.getvalue()


def test_a_failed_notification_leaves_it_to_the_next_start(cutefish, login, tmp_path):
    for failure in (False, OSError('no such program')):
        login.now = 0
        attempts, text = _start_with([failure])
        assert attempts > 2 and 'given up' in text and text.count("'notify-send' failed") == 1, text
        assert not (tmp_path / cutefish_keyboard.NOTICE_FILE).exists()
    assert _start_with([True])[0] == 1


def test_a_notification_without_an_answer_is_sent_at_most_twice(cutefish, login, tmp_path):
    """It can have arrived each time."""
    hangs = subprocess.TimeoutExpired('notify-send', 10)
    for outcomes, total in (([hangs], 2), ([hangs, False], 2), ([False, False, hangs], 4)):
        attempts, text = _start_with(outcomes)
        assert attempts == total and 'given up after a second try' in text and 'did not end within' in text, text
        assert _start_with([True])[0] == 0, 'the next start shows it again'
        (tmp_path / cutefish_keyboard.NOTICE_FILE).unlink()


def test_what_is_missing_is_named_without_a_wait(cutefish, login):
    cutefish.tools()
    attempts, text = _start_with([True])
    assert (attempts, login.now) == (0, 0) and "none of 'busctl', 'gdbus', 'dbus-send' is installed" in text


def test_a_cutefish_that_stops_answering_is_named(cutefish, login, monkeypatch):
    answers = ['command', None, None, 'command']
    monkeypatch.setattr(cutefish_keyboard, 'read_mode', lambda limit: answers.pop(0))
    attempts, text = _start_with([True])
    assert attempts == 1 and text.count('Cutefish did not answer') == 1 and "'notify-send' failed" not in text


def test_the_report_names_the_mode(cutefish):
    for mode, words in (('pc', "'pc' (as Toshy needs it)"), ('command', "run 'toshy-tweaks cutefish-keys'"),
                        ('other-mode', "'other-mode' (not known to Toshy)"), (None, 'could not be read')):
        cutefish.has(mode)
        assert words in cutefish_keyboard.mode_report()


def test_the_window_check_shows_the_mode_on_the_new_cutefish(cutefish, tmp_path):
    for window_mgr, mode, line in (('cutefish-compositor', 'pc', "Keyboard mode:   'pc' (as Toshy needs it)"),
                                    ('cutefish-compositor', 'command', "Keyboard mode:   'command' (Cutefish remaps the "
                                                                "keys too: run 'toshy-tweaks cutefish-keys')"),
                                    ('kwin_wayland', 'command', None)):
        cutefish.has(mode)
        _status, printed, _errors = _run_command(str(tmp_path), 'wayland', window_mgr, WAYLAND_DISPLAY='wayland-gone',
                                                    PATH=os.environ['PATH'])
        assert [text for text in printed.splitlines() if 'mode' in text] == ([line] if line else []), printed


def test_a_keymapper_without_cutefish_leaves_the_keyboard_alone(cutefish, tmp_path, monkeypatch):
    venv_python = tmp_path / 'venv' / 'bin' / 'python'
    venv_python.parent.mkdir(parents=True)
    monkeypatch.setattr(_Settings, 'venv_path', str(tmp_path / 'venv'))
    for script, mode in (('echo False', 'command'), ('echo True', 'pc'), ('exit 1', 'pc'), ('echo False; exit 1', 'pc'),
                            ('echo other words', 'pc')):
        cutefish.has('command')
        venv_python.write_text(f'#!/bin/sh\n{script}\n')
        venv_python.chmod(0o755)
        text = _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
        assert cutefish.mode == mode, script
        assert ('does not\nsupport' in text) == (mode == 'command'), script


def test_nobody_logged_in_on_cutefish(cutefish):
    cutefish.has(None)
    text = _installer_step('apply_cutefish_tweaks', DESKTOP_ENV='none_detected', SESSION_TYPE='tty',
                            WINDOW_MGR=WM_UNIDENTIFIED_BY_LOGIC, DISTRO_ID='cutefish')
    assert 'was not changed' in text and 'apply-tweaks' in text


def test_a_barebones_config_leaves_it_but_the_way_back_stays(cutefish):
    text = _installer_step('apply_cutefish_tweaks', barebones=True, **NEW_CUTEFISH)
    assert 'barebones' in text and cutefish.calls() == []
    _installer_step('apply_cutefish_tweaks', **NEW_CUTEFISH)
    assert cutefish.mode == 'pc'
    _installer_step('remove_cutefish_tweaks', barebones=True, **NEW_CUTEFISH)
    assert cutefish.mode == 'command'

# End of file #
