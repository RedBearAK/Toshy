#!/usr/bin/env python3
"""
tests/test_tray_opens_programs.py

The programs that the tray icon's menu opens are found: started by the installer, the tray gets the
user's own PATH and not the installer's (Trinity's programs are in '/opt/trinity/bin'), and
Trinity's terminal is Konsole. Without any terminal, a notification says so.
"""
__version__ = '20261229'

import os
import ast
import sys
import types
import shutil
import builtins
import tempfile

import pytest

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
from toshy_common import terminal_utils         # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-tray-programs-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)


def test_installer_starts_the_tray_with_the_users_path(tmp_path, monkeypatch):
    home, starts = tmp_path / 'home', []
    monkeypatch.setattr(installer, 'original_PATH_str', '/home/me/bin:/usr/bin:/opt/trinity/bin')
    monkeypatch.setattr(installer, 'subprocess', types.SimpleNamespace(
        Popen=lambda cmd_lst, **options: starts.append((cmd_lst, options))))
    monkeypatch.setattr(installer, 'home_dir', str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.configtde'))
    assert installer.start_tray_icon() is True
    [(cmd_lst, options)] = starts
    assert cmd_lst == [str(home / '.local' / 'bin' / 'toshy-tray')]
    assert options['env']['PATH'] == '/home/me/bin:/usr/bin:/opt/trinity/bin'
    assert {name: value for name, value in options['env'].items() if name != 'PATH'} == \
        {name: value for name, value in os.environ.items() if name != 'PATH'}


def test_trinitys_konsole_comes_before_other_terminals(monkeypatch):
    tried = []
    monkeypatch.setattr(terminal_utils, 'launch_detached',
                        lambda cmd_lst: tried.append(cmd_lst[0]) or cmd_lst[0] == 'konsole')
    assert terminal_utils.run_cmd_lst_in_terminal(['/bin/true'], desktop_env='trinity') is True
    assert tried == ['konsole']


def test_missing_terminal_is_told_with_a_text():
    """'notify-send' and the D-Bus call take only strings"""
    tray_path = os.path.join(SHIPPED_DIR, 'toshy_tray.py')
    with open(tray_path, encoding='utf-8') as tray_file:
        tree = ast.parse(tray_file.read(), tray_path)
    tree.body = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == 'fn_show_services_log']
    told = []

    def no_terminal(cmd_lst, desktop_env=None):
        raise terminal_utils.TerminalNotFoundError('No suitable terminal emulator could be found.')

    scope = {'term_utils': types.SimpleNamespace(run_cmd_lst_in_terminal=no_terminal,
                                                 TerminalNotFoundError=terminal_utils.TerminalNotFoundError),
             'env_ctx': types.SimpleNamespace(DESKTOP_ENV='trinity'), 'icon_file_inverse': 'an-icon',
             'ntfy': types.SimpleNamespace(send_notification=lambda *args: told.append(args))}
    exec(compile(tree, tray_path, 'exec'), scope)
    scope['fn_show_services_log'](None)
    assert told == [('No suitable terminal emulator could be found.', 'an-icon')]


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))


# End of file #
