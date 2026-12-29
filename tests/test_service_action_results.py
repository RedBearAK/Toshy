#!/usr/bin/env python3
"""
tests/test_service_action_results.py

What the four actions of 'toshy_common/service_manager.py' say after a start or a stop: the
state that 'systemctl --user is-active' or 'pgrep' reports then, and no success without it.
The Toshy commands, 'systemctl' and 'pgrep' are stand-ins in a folder of the test. PATH holds
nothing else, so a missing stand-in is a missing command. The waits are cut short.
"""
__version__ = '20261229'

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths, proc_launcher_loader     # noqa: E402, F401 (Toshy's folders on sys.path)

from toshy_common import service_manager    # noqa: E402


COMMANDS = {
    'restart_services':     'toshy-services-restart',
    'stop_services':        'toshy-services-stop',
    'restart_config_only':  'toshy-config-restart',
    'stop_config_only':     'toshy-config-stop',
}

# Gives the answers of its folder in turn, and the last one from then on
ANSWERING_STANDIN = '''#!{python} -I
import os, sys, time
folder = {folder!r}
with open(os.path.join(folder, 'calls'), 'a+') as calls:
    calls.write(' '.join(sys.argv[1:]) + '\\n')
    calls.seek(0)
    call_count = len(calls.readlines())
answers = {answers!r}
text, status = answers[min(call_count, len(answers)) - 1]
if text == 'hang':
    time.sleep(30)
sys.stdout.write(text)
sys.exit(status)
'''


class Notifications:
    def __init__(self):
        self.sent = []

    def send_notification(self, message, icon_file=None):
        self.sent.append((message, icon_file))


class Scene:
    def __init__(self, folder, monkeypatch):
        self.folder, self.monkeypatch = folder, monkeypatch
        self.bin = folder / 'bin'
        self.local_bin = folder / 'home' / '.local' / 'bin'
        self.bin.mkdir()
        self.local_bin.mkdir(parents=True)
        monkeypatch.setenv('HOME', str(folder / 'home'))
        monkeypatch.setenv('PATH', str(self.bin))
        monkeypatch.setattr(service_manager, 'SERVICES_WAIT_SECS', 0)
        monkeypatch.setattr(service_manager, 'CONFIG_STOP_WAIT_SECS', 0)
        monkeypatch.setattr(service_manager, 'LOOK_AGAIN_SECS', 0.4)
        monkeypatch.setattr(service_manager, 'LOOK_PAUSE_SECS', 0.01)
        monkeypatch.setattr(service_manager, 'LOOK_TIMEOUT_SECS', 10)
        for name in COMMANDS.values():
            self.program(self.local_bin / name, f'#!/bin/sh\n: > "{folder}/{name}.ran"\nexit 1\n')

    def program(self, path, text):
        path.write_text(text, encoding='utf-8')
        path.chmod(0o755)

    def answers(self, tool, *answers):
        answer_folder = self.folder / tool
        answer_folder.mkdir()
        self.program(self.bin / tool, ANSWERING_STANDIN.format(
            python=sys.executable, folder=str(answer_folder), answers=answers))

    def calls(self, tool):
        return (self.folder / tool / 'calls').read_text(encoding='utf-8').splitlines()

    def act(self, action):
        """The message and the icon of the one notification that the action sends."""
        ntfy = Notifications()
        manager = service_manager.ServiceManager(ntfy, 'active', 'inactive', 'grayscale')
        getattr(manager, action)()
        assert len(ntfy.sent) == 1, ntfy.sent
        return ntfy.sent[0]

    def has_run(self, name):
        deadline = time.monotonic() + 10
        while not (self.folder / f'{name}.ran').exists():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True


@pytest.fixture
def scene(tmp_path, monkeypatch):
    return Scene(tmp_path, monkeypatch)


WAITING = 'Toshy services are waiting for the desktop session'
NOT_YET = "The Toshy config service is not running yet (state '{}')"
NOT_STOPPED = "The Toshy config service has not stopped yet (state '{}')"


@pytest.mark.parametrize('action, answers, start, icon', [
    ('restart_services', [('active\nactive\n', 0)], 'Toshy systemd services (re)started.', 'active'),
    # No line for the gate, from an install without it
    ('restart_services', [('active\n', 0)], 'Toshy systemd services (re)started.', 'active'),
    ('restart_services', [('failed\ninactive\n', 3)],
        "The Toshy config service is not running (state 'failed'). 'toshy-services-log'", 'inactive'),
    ('restart_services', [('activating\nactive\n', 3)], NOT_YET.format('activating'), 'inactive'),
    ('restart_services', [('inactive\ninactive\n', 3)], NOT_YET.format('inactive'), 'inactive'),
    ('restart_services', [('inactive\nactivating\n', 3)], WAITING, 'grayscale'),
    ('restart_services', [('failed\nactivating\n', 3)], WAITING, 'grayscale'),
    # The state of before the action, then the ones on the way
    ('restart_services', [('failed\ninactive\n', 3), ('inactive\nactivating\n', 3),
                            ('activating\nactive\n', 3), ('active\nactive\n', 0)],
        'Toshy systemd services (re)started.', 'active'),
    ('stop_services', [('inactive\ninactive\n', 3)], 'Toshy systemd services stopped.', 'inactive'),
    ('stop_services', [('failed\ninactive\n', 3)], 'Toshy systemd services stopped.', 'inactive'),
    ('stop_services', [('active\nactive\n', 0)], NOT_STOPPED.format('active'), 'active'),
    ('stop_services', [('deactivating\nactive\n', 3)], NOT_STOPPED.format('deactivating'), 'active'),
    ('stop_services', [('active\nactive\n', 0), ('deactivating\nactive\n', 3), ('inactive\ninactive\n', 3)],
        'Toshy systemd services stopped.', 'inactive'),
])
def test_message_names_the_state(scene, action, answers, start, icon):
    scene.answers('systemctl', *answers)
    message, sent_icon = scene.act(action)
    assert message.startswith(start)
    assert sent_icon == icon
    assert set(scene.calls('systemctl')) == {
        '--user is-active toshy-config.service toshy-session-env.service'}
    assert scene.has_run(COMMANDS[action])


@pytest.mark.parametrize('action, start, instead', [
    ('restart_services', 'Toshy services not started: ', "'Re/Start Config-Only'"),
    ('stop_services', 'No Toshy services to stop: ', "'Stop Config-Only'"),
])
@pytest.mark.parametrize('has_systemctl', [True, False], ids=['no user manager', 'no systemctl'])
def test_no_user_services(scene, action, start, instead, has_systemctl):
    if has_systemctl:
        scene.answers('systemctl', ('', 1))
    message, icon = scene.act(action)
    assert message.startswith(start + 'systemd user services are not available on this system.')
    assert instead in message
    assert icon == 'grayscale'


@pytest.mark.parametrize('action', ['restart_services', 'stop_services'])
def test_hanging_systemctl(scene, action):
    scene.answers('systemctl', ('hang', 0))
    scene.monkeypatch.setattr(service_manager, 'LOOK_TIMEOUT_SECS', 0.5)
    began = time.monotonic()
    message, icon = scene.act(action)
    assert time.monotonic() - began < 10
    assert message.startswith('Could not find out whether the Toshy services ')
    assert icon == 'grayscale'


@pytest.mark.parametrize('action, answers, start, icon', [
    ('restart_config_only', [('4242\n', 0)], 'Toshy config-only process (re)started.', 'active'),
    ('restart_config_only', [('', 1), ('', 1), ('4242\n', 0)],
        'Toshy config-only process (re)started.', 'active'),
    ('restart_config_only', [('', 1)], 'The Toshy config-only process is not running yet.', 'inactive'),
    ('restart_config_only', [('', 3)], 'Could not find out whether', 'grayscale'),
    ('restart_config_only', None, 'Could not find out whether', 'grayscale'),
    ('stop_config_only', [('', 1)], 'Toshy config-only process stopped.', 'inactive'),
    ('stop_config_only', [('4242\n', 0), ('4242\n5353\n', 0), ('', 1)],
        'Toshy config-only process stopped.', 'inactive'),
    ('stop_config_only', [('4242\n', 0)], 'A Toshy keymapper process is still running.', 'active'),
    ('stop_config_only', None, 'Could not find out whether', 'grayscale'),
])
def test_config_only(scene, action, answers, start, icon):
    if answers:
        scene.answers('pgrep', *answers)
    message, sent_icon = scene.act(action)
    assert message.startswith(start)
    assert sent_icon == icon
    if answers:
        assert set(scene.calls('pgrep')) == {f'-u {os.getuid()} -f /bin/xwaykeyz'}
    assert scene.has_run(COMMANDS[action])


@pytest.mark.parametrize('action', list(COMMANDS))
def test_missing_toshy_command(scene, action):
    scene.answers('systemctl', ('active\nactive\n', 0))
    (scene.local_bin / COMMANDS[action]).unlink()
    message, icon = scene.act(action)
    assert message.startswith('Failed to st') and message.endswith(f'{COMMANDS[action]} not found')
    assert icon == 'grayscale'


def test_works_without_notifications(scene):
    scene.answers('systemctl', ('inactive\ninactive\n', 3))
    service_manager.ServiceManager().stop_services()
    assert scene.has_run('toshy-services-stop')


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))

# End of file #
