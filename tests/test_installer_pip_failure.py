#!/usr/bin/env python3
"""
tests/test_installer_pip_failure.py

When a pip command fails, the installer stops at once with status 1 and says that Toshy is not set
up, which Python the venv has, where the failed package is named, and what to do. pip is not run:
'subprocess' is a stand-in that fails at the command a test names.
"""
__version__ = '20261229'

import os
import sys
import subprocess
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import setup_toshy as installer

VENV_VERSION = '3.99.4'     # not the version that runs the installer


def _install(tmp_path, monkeypatch, fails_at, venv_python_works=True):
    """Run the pip step, in which the pip command that names 'fails_at' fails. Returns the last
    argument of each pip command that ran."""
    keymapper_dir = tmp_path / 'keymapper-temp'
    keymapper_dir.mkdir()
    ran = []

    def run(command, **_options):
        ran.append(command[-1])
        return SimpleNamespace(returncode=1 if fails_at in command[-1] else 0)

    def check_output(command, **_options):
        assert command[:3] == [str(tmp_path / 'venv/bin/python'), '-I', '-c'], command
        if 'python_version' not in command[3]:
            return '/some/folder\n'
        if not venv_python_works:
            raise subprocess.CalledProcessError(127, command)
        return f'{VENV_VERSION}\n'

    def stop(status):
        raise SystemExit(status)

    monkeypatch.setattr(installer, 'subprocess', SimpleNamespace(
        run=run, check_output=check_output, SubprocessError=subprocess.SubprocessError))
    monkeypatch.setattr(installer, 'cnfg', SimpleNamespace(
        venv_path=str(tmp_path / 'venv'), keymapper_tmp_path=str(keymapper_dir), separator='=' * 9,
        no_dbus_python=False, systemctl_present=True), raising=False)
    monkeypatch.setattr(installer, 'pip_pkgs', ['evdev', 'dbus-python', 'watchdog'])
    monkeypatch.setattr(installer, 'add_moved_header_dirs_to_C_INCLUDE_PATH', lambda: None)
    monkeypatch.setattr(installer, 'show_task_completed_msg', lambda: None)
    monkeypatch.setattr(installer, 'safe_shutdown', stop)
    for name in ('CFLAGS', 'LDFLAGS', 'PYTHONPATH'):
        monkeypatch.setenv(name, '')        # so that what the step sets is undone
    with pytest.raises(SystemExit) as stopped:
        installer.install_pip_packages()
    assert stopped.value.code == 1
    return ran


@pytest.mark.parametrize('fails_at, what', [
    ('wheel', 'The Python packages'),
    ('watchdog', 'The Python packages'),
    ('keymapper-temp', 'The keymapper'),
])
def test_failed_pip_command_is_explained(tmp_path, monkeypatch, capsys, fails_at, what):
    ran = _install(tmp_path, monkeypatch, fails_at)
    assert fails_at in ran[-1], 'nothing may run after the failure'
    text = capsys.readouterr().out
    assert f'{what} could not be installed, so Toshy is not set up.' in text
    assert f"'{VENV_VERSION}'" in text
    for part in ('lines from pip above', 'network or a timeout', 'run the installer again',
                 'a system package it needs may be missing', 'support this Python version yet', '/toshy/issues/'):
        assert text.count(part) == 1, (part, text)
    # That option would leave a missing system package missing
    assert '--skip-native' not in text


def test_message_with_a_venv_python_that_does_not_run(tmp_path, monkeypatch, capsys):
    _install(tmp_path, monkeypatch, 'pillow', venv_python_works=False)
    text = capsys.readouterr().out
    assert "'unknown'" in text and 'Toshy is not set up' in text


# End of file #
