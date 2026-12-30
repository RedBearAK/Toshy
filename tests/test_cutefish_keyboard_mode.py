#!/usr/bin/env python3
"""
tests/test_cutefish_keyboard_mode.py

The installer's change of Cutefish's keyboard mode to 'pc', and the way back at uninstall
('toshy_installer/cutefish_keyboard.py'), and where the installer calls them.

The D-Bus tools are stand-ins in a temporary folder that is the whole PATH. They keep the mode in
a file, write down each call, and answer in the form of the real 'busctl', 'gdbus' or 'dbus-send'.
"""
__version__ = '20261229'

import io
import os
import sys
import json
import contextlib

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.test_setup_polo_provider import installer, _StandIn     # noqa: E402
from toshy_common.env_context import WM_UNIDENTIFIED_BY_LOGIC     # noqa: E402
from toshy_installer import cutefish_keyboard                      # noqa: E402

TOOL_TEXT = '''#!{python}
import json, os, sys
folder = {folder!r}
tool, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(folder + '/calls', 'a') as calls:
    calls.write(json.dumps([tool] + args) + '\\n')
with open(folder + '/service') as service_file:
    service = json.load(service_file)
if service['mode'] is None:
    sys.exit('The name org.cutefish.Keyboard1 was not provided by any .service files')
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

    def has(self, mode, accepts=('pc', 'command', 'other-mode'), answer=None):
        (self.folder / 'service').write_text(json.dumps({'mode': mode, 'accepts': accepts, 'answer': answer}))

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
        return self.run(cutefish_keyboard.set_pc_mode)

    def uninstall(self):
        return self.run(cutefish_keyboard.restore_mode, './setup_toshy.py remove-tweaks')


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
    # Changed between two installs: the later choice is the one to go back to
    cutefish.has('command')
    cutefish.install()
    cutefish.has('other-mode')
    cutefish.install()
    cutefish.uninstall()
    assert cutefish.mode == 'other-mode'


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


class _Settings:
    separator = '-' * 20
    barebones_config = fancy_pants = tweak_applied = None
    polo_entries_reconciled = True


def _installer_step(step, barebones=False, **environment):
    """What the installer's step prints on this desktop, with everything but Cutefish's part replaced."""
    others = {name: lambda *args, **kwargs: None for name in (
        'apply_tweaks_Cinnamon', 'apply_tweaks_GNOME', 'apply_tweaks_KDE', 'remove_tweaks_Cinnamon',
        'remove_tweaks_GNOME', 'remove_tweaks_KDE', 'show_task_completed_msg')}
    output = io.StringIO()
    with _StandIn(cnfg=_Settings(), env_ctx=installer.EnvironmentContext(**environment),
                    is_barebones_config_file=lambda: barebones,
                    polo_gsettings_schema_installed=lambda: False, **others):
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            getattr(installer, step)()
    return output.getvalue()


NEW_CUTEFISH = {'DESKTOP_ENV': 'cutefish', 'WINDOW_MGR': 'cutefish-compositor', 'SESSION_TYPE': 'wayland',
                'DISTRO_ID': 'cutefish'}


def test_the_installer_changes_it_on_the_new_cutefish_only(cutefish):
    for changes in ({'WINDOW_MGR': 'kwin_x11', 'SESSION_TYPE': 'x11'},
                    {'WINDOW_MGR': 'kwin', 'SESSION_TYPE': 'x11', 'DISTRO_ID': 'ubuntu'},
                    {'WINDOW_MGR': 'kwin_wayland', 'DESKTOP_ENV': 'lxqt'},
                    {'WINDOW_MGR': 'sway', 'DESKTOP_ENV': 'sway', 'DISTRO_ID': 'arch'}):
        environment = dict(NEW_CUTEFISH, **changes)
        text = _installer_step('apply_desktop_tweaks', **environment)
        text += _installer_step('remove_desktop_tweaks', **environment)
        assert 'Cutefish' not in text, changes
    assert cutefish.calls() == []
    # Another distro with the new desktop; and an ssh login, where the desktop has no name
    for changes in ({}, {'DISTRO_ID': 'debian'}, {'DESKTOP_ENV': 'none_detected', 'SESSION_TYPE': 'tty'}):
        cutefish.has('command')
        _installer_step('apply_desktop_tweaks', **dict(NEW_CUTEFISH, **changes))
        assert cutefish.mode == 'pc', changes
        _installer_step('remove_desktop_tweaks', **dict(NEW_CUTEFISH, **changes))
        assert cutefish.mode == 'command', changes


def test_nobody_logged_in_on_cutefish(cutefish):
    cutefish.has(None)
    text = _installer_step('apply_desktop_tweaks', DESKTOP_ENV='none_detected', SESSION_TYPE='tty',
                            WINDOW_MGR=WM_UNIDENTIFIED_BY_LOGIC, DISTRO_ID='cutefish')
    assert 'was not changed' in text and 'apply-tweaks' in text


def test_a_barebones_config_leaves_it_but_the_way_back_stays(cutefish):
    text = _installer_step('apply_desktop_tweaks', barebones=True, **NEW_CUTEFISH)
    assert 'barebones' in text and cutefish.calls() == []
    _installer_step('apply_desktop_tweaks', **NEW_CUTEFISH)
    assert cutefish.mode == 'pc'
    _installer_step('remove_desktop_tweaks', barebones=True, **NEW_CUTEFISH)
    assert cutefish.mode == 'command'

# End of file #
