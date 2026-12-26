#!/usr/bin/env python3
"""
tests/test_setup_polo_provider.py

Tests for the Polo window information helper steps in 'toshy_installer/polo_helper.py' that
can run without root, gsettings or a compositor: editing the GVariant text of Polo's trusted components list,
the manifest comparison that decides whether the installed helper must be replaced, the path
guard that refuses to install over or remove anything unexpected, the content of the
helper's autostart entry, the decision to show the login notice when the helper starts
only at the next login, collecting and staging the venv's packages (with and without
'cffi.libs'), the elevated step run as a user against a scratch prefix (with the owner
override that only tests pass), the choice and checks of the helper's interpreter, the trusted
list update with a fake gsettings, the up-front question with a fake input(), the status of
the installed helper judged from the disk alone, one table of the user's autostart and
trusted entries by command, answer, install outcome, helper on disk and entries before (with
a second run of each), the Polo step's choice between installing and judging, an unreadable
installed file ending the install with a message instead of an exception, a folder that cannot
be listed stopping the manifest and ownership walks, the real ownership, interpreter and
'--check' runs, and paths that are not UTF-8 in the messages. One more test covers the
environment the installer keeps after detection, with and without '--override-distro'.

'setup_toshy.py' is a script, but its install sequence runs only under "__main__", so it is
imported here as a module. Importing it still sanitizes PATH, overrides print(), installs
signal handlers and, inside a venv, drops the venv from sys.path and resets sys.prefix; the
test restores the environment, print(), sys.path and sys.prefix right after the import. The logger is
stubbed before the import, the same way the sibling test files do it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import io
import os
import atexit
import sys
import stat
import types
import shutil
import builtins
import tempfile
import contextlib
import subprocess
import configparser
import errno
import signal
import socket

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
sys.modules['toshy_common.logger'] = _fake_logger

# Older versions of the script dropped a marker file into XDG_RUNTIME_DIR at import; it is
# still pointed at a scratch folder, and the environment and print() are put back afterwards.
# Inside a venv the script also removes the venv's folders from sys.path and resets
# sys.prefix; put those back too, or every test module imported after this one in the same
# process loses the venv's packages.
_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-polo-test-runtime-')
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

ENTRY = 'toshy-window-info'


def _edit(text, add):
    return installer.polo_edit_trusted_list_text(text, add)


def _items(text):
    return installer.polo_parse_gvariant_str_array(text)


def test_trusted_list_add_to_empty_forms():
    """Both empty forms gsettings can print get exactly our entry."""
    for empty_text in ['@as []', '[]', '  @as [ ]  ']:
        new_text, changed = _edit(empty_text, add=True)
        assert changed, empty_text
        assert _items(new_text) == [ENTRY], (empty_text, new_text)
    print('PASS test_trusted_list_add_to_empty_forms')
    return True


def test_trusted_list_add_keeps_others_and_order():
    current = "['polo-shell-ui', 'xdg-desktop-portal-wlr', 'mate-panel']"
    new_text, changed = _edit(current, add=True)
    assert changed
    assert _items(new_text) == ['polo-shell-ui', 'xdg-desktop-portal-wlr', 'mate-panel', ENTRY]
    print('PASS test_trusted_list_add_keeps_others_and_order')
    return True


def test_trusted_list_add_when_present_changes_nothing():
    for current in [f"['polo-shell-ui', '{ENTRY}']", f"['{ENTRY}', 'polo-shell-ui', '{ENTRY}']"]:
        new_text, changed = _edit(current, add=True)
        assert not changed and new_text == current, current
    print('PASS test_trusted_list_add_when_present_changes_nothing')
    return True


def test_trusted_list_remove_keeps_others_and_order():
    current = f"['first-helper', '{ENTRY}', 'second-helper', '{ENTRY}', 'third-helper']"
    new_text, changed = _edit(current, add=False)
    assert changed
    assert _items(new_text) == ['first-helper', 'second-helper', 'third-helper'], new_text
    only_ours, changed = _edit(f"['{ENTRY}']", add=False)
    assert changed and only_ours == '@as []', only_ours
    not_there, changed = _edit("['first-helper']", add=False)
    assert not changed and not_there == "['first-helper']"
    empty_text, changed = _edit('@as []', add=False)
    assert not changed and empty_text == '@as []'
    print('PASS test_trusted_list_remove_keeps_others_and_order')
    return True


def test_trusted_list_quotes_and_commas_round_trip():
    """Entries with quotes, commas, brackets and backslashes survive an add and a remove."""
    tricky = ["it's", 'comma, inside', 'bracket ] inside', 'back\\slash', 'double " quote']
    # How gsettings prints them: double quotes for a string with a single quote in it
    current = ("[\"it's\", 'comma, inside', 'bracket ] inside', 'back\\\\slash', "
                "'double \" quote']")
    assert _items(current) == tricky, _items(current)
    added_text, changed = _edit(current, add=True)
    assert changed and _items(added_text) == tricky + [ENTRY], added_text
    removed_text, changed = _edit(added_text, add=False)
    assert changed and _items(removed_text) == tricky, removed_text
    # A look-alike entry is not ours
    look_alike = f"['{ENTRY}-old', 'x{ENTRY}']"
    same_text, changed = _edit(look_alike, add=False)
    assert not changed and same_text == look_alike
    print('PASS test_trusted_list_quotes_and_commas_round_trip')
    return True


def test_trusted_list_rejects_garbage():
    for bad_text in ['', 'nonsense', "['unterminated", "['one' 'two']", "['one'] trailing",
                     '@as', "[one]"]:
        try:
            _edit(bad_text, add=True)
        except ValueError:
            continue
        raise AssertionError(f'no ValueError for {bad_text!r}')
    print('PASS test_trusted_list_rejects_garbage')
    return True


def _make_layout(prefix, shebang='#!/usr/bin/python3.14 -I', script_body='print("hello")\n',
                 extra_file=None, protocol_text='PROTOCOL = 1\n'):
    paths = installer.polo_install_paths(prefix)
    os.makedirs(os.path.join(paths['libexec_dir'], 'protocols_scanner_0419'))
    os.makedirs(os.path.join(paths['site_dir'], 'pywayland'))
    with open(paths['provider_path'], 'w') as file:
        file.write(shebang + '\n' + script_body)
    with open(os.path.join(paths['libexec_dir'], 'protocols_scanner_0419',
                           'mate_appmenu_v1.py'), 'w') as file:
        file.write(protocol_text)
    with open(os.path.join(paths['site_dir'], 'pywayland', '__init__.py'), 'w') as file:
        file.write('__version__ = "0.4.19"\n')
    if extra_file:
        with open(os.path.join(paths['site_dir'], extra_file), 'w') as file:
            file.write('extra\n')
    return paths


def _differences(wanted_kwargs, installed_kwargs):
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        wanted_prefix = os.path.join(work_dir, 'wanted')
        installed_prefix = os.path.join(work_dir, 'installed')
        _make_layout(wanted_prefix, **wanted_kwargs)
        _make_layout(installed_prefix, **installed_kwargs)
        return installer.polo_manifest_differences(installer.polo_build_manifest(wanted_prefix),
                                                   installer.polo_build_manifest(installed_prefix))
    finally:
        shutil.rmtree(work_dir)


def test_manifest_identical_layouts_match():
    assert _differences({}, {}) == []
    print('PASS test_manifest_identical_layouts_match')
    return True


def test_manifest_changed_file_differs():
    diffs = _differences({'protocol_text': 'PROTOCOL = 2\n'}, {})
    assert len(diffs) == 1 and 'content differs' in diffs[0] and 'mate_appmenu_v1.py' in diffs[0]
    # One changed byte in the helper's body
    diffs = _differences({'script_body': 'print("hellp")\n'}, {})
    assert len(diffs) == 1 and ENTRY in diffs[0], diffs
    print('PASS test_manifest_changed_file_differs')
    return True


def test_manifest_changed_shebang_differs():
    diffs = _differences({'shebang': '#!/usr/bin/python3.13 -I'}, {})
    assert len(diffs) == 1 and 'interpreter line differs' in diffs[0], diffs
    print('PASS test_manifest_changed_shebang_differs')
    return True


def test_manifest_extra_installed_file_differs():
    diffs = _differences({}, {'extra_file': 'leftover.py'})
    assert len(diffs) == 1 and 'not part of this version' in diffs[0], diffs
    diffs = _differences({'extra_file': 'new_module.py'}, {})
    assert len(diffs) == 1 and 'not installed yet' in diffs[0], diffs
    print('PASS test_manifest_extra_installed_file_differs')
    return True


def test_manifest_missing_install_differs():
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        _make_layout(os.path.join(work_dir, 'wanted'))
        wanted = installer.polo_build_manifest(os.path.join(work_dir, 'wanted'))
        installed = installer.polo_build_manifest(os.path.join(work_dir, 'nothing-here'))
        assert installed == {}
        assert len(installer.polo_manifest_differences(wanted, installed)) == len(wanted)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_manifest_missing_install_differs')
    return True


def test_path_guard_refuses_unexpected_paths():
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        prefix = os.path.join(work_dir, 'prefix')
        paths = installer.polo_install_paths(prefix)
        guard = installer.polo_existing_paths_problem

        # Nothing installed yet: nothing to object to
        assert guard(paths, prefix) is None

        # A path that is not the one this installer uses
        wrong_paths = dict(paths, lib_dir=os.path.join(prefix, 'lib', 'something-else'))
        assert 'not the expected path' in guard(wrong_paths, prefix)
        assert 'not the expected path' in guard(paths, os.path.join(work_dir, 'other-prefix'))

        # A symbolic link in place of a folder
        target_dir = os.path.join(work_dir, 'elsewhere')
        os.makedirs(target_dir)
        os.makedirs(os.path.dirname(paths['libexec_dir']))
        os.symlink(target_dir, paths['libexec_dir'])
        assert 'symbolic link' in guard(paths, prefix)
        os.remove(paths['libexec_dir'])

        # A file in place of a folder
        with open(paths['libexec_dir'], 'w') as file:
            file.write('not a folder\n')
        assert 'not a folder' in guard(paths, prefix)
        os.remove(paths['libexec_dir'])

        # A real folder that root does not own (this test runs as a user)
        os.makedirs(paths['libexec_dir'])
        assert 'not owned by root' in guard(paths, prefix)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_path_guard_refuses_unexpected_paths')
    return True


def test_autostart_entry_content():
    entry_path = os.path.join(REPO_DIR, 'desktop-files', installer.polo_autostart_file_name)
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    with open(entry_path, 'r', encoding='utf-8') as file:
        parser.read_file(file)
    entry = parser['Desktop Entry']
    expected_exec = installer.polo_install_paths()['provider_path']
    assert entry['Exec'] == expected_exec, entry['Exec']
    assert entry['Exec'] == '/usr/local/libexec/toshy-provider/toshy-window-info'
    assert os.path.basename(entry['Exec']) == installer.polo_trusted_component
    assert ' ' not in entry['Exec'] and 'env' not in entry['Exec'].split('/')
    assert entry['Type'] == 'Application'
    assert entry['X-MATE-AutoRestart'] == 'true'
    assert entry['OnlyShowIn'] == 'MATE;'
    assert entry['NoDisplay'] == 'true'
    assert entry.get('Name') and entry.get('Comment')
    assert 'TryExec' not in entry and 'Path' not in entry
    print('PASS test_autostart_entry_content')
    return True


def test_python_version_floor():
    """The helper needs Python 3.8 or newer; older or unknown versions are refused."""
    for version_str in ['3.8', '3.9', '3.13', '3.14', '4.0']:
        assert installer.polo_python_version_problem(version_str) is None, version_str
    for version_str in ['3.6', '3.7', '2.7']:
        problem = installer.polo_python_version_problem(version_str)
        assert problem and "'{}'".format(version_str) in problem and '3.8 or newer' in problem, problem
    for version_str in [None, '', 'three', '3']:
        problem = installer.polo_python_version_problem(version_str)
        assert problem and 'is not known' in problem, (version_str, problem)
    print('PASS test_python_version_floor')
    return True


def test_state_file_path_rule():
    """Same rule as the helper: XDG_RUNTIME_DIR only when absolute, else /run/user/<uid>."""
    fallback = '/run/user/{}/toshy-window-info/state.json'.format(os.getuid())
    saved = os.environ.get('XDG_RUNTIME_DIR')
    try:
        os.environ['XDG_RUNTIME_DIR'] = '/run/example-runtime'
        assert installer.polo_state_file_path() == '/run/example-runtime/toshy-window-info/state.json'
        for value in ['relative/runtime', '']:
            os.environ['XDG_RUNTIME_DIR'] = value
            assert installer.polo_state_file_path() == fallback, value
        del os.environ['XDG_RUNTIME_DIR']
        assert installer.polo_state_file_path() == fallback
    finally:
        if saved is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = saved
    print('PASS test_state_file_path_rule')
    return True


def test_relogin_notice_decision():
    """The login notice is forced only in a Polo session, with the helper installed in this run
    and trusted, while no live helper runs."""
    # 'cnfg' exists only when the script runs as "__main__"; a stand-in holds what is read here,
    # and another one stands in for the detected environment in 'env_ctx'
    installer.cnfg = types.SimpleNamespace(polo_helper_ready=None)
    saved = (installer.polo_helper_trusted, installer.polo_helper_live, installer.env_ctx)
    try:
        for session_name in ['polo', 'marco', 'kwin']:
            for helper_ready in [True, False, None]:
                for helper_trusted in [True, False]:
                    for helper_live in [True, False]:
                        installer.env_ctx = types.SimpleNamespace(WINDOW_MGR=session_name)
                        installer.cnfg.polo_helper_ready = helper_ready
                        installer.polo_helper_trusted = lambda answer=helper_trusted: answer
                        installer.polo_helper_live = lambda answer=helper_live: answer
                        expected = (session_name == 'polo' and helper_ready is True
                                    and helper_trusted and not helper_live)
                        case = (session_name, helper_ready, helper_trusted, helper_live)
                        assert installer.polo_helper_needs_relogin() == expected, case
    finally:
        installer.polo_helper_trusted, installer.polo_helper_live, installer.env_ctx = saved
        del installer.cnfg
    print('PASS test_relogin_notice_decision')
    return True


def test_helper_live_rule():
    """A helper counts as live only with a valid state file whose pid runs 'toshy-window-info'
    and whose status is not 'unavailable' (the D-Bus service's reader, loaded from the repo)."""
    import json
    import subprocess
    saved_environ = dict(os.environ)
    runtime_dir = tempfile.mkdtemp(prefix='toshy-polo-test-live-')
    fake_helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)',
                                    os.path.join(runtime_dir, ENTRY)])
    try:
        os.environ['XDG_RUNTIME_DIR'] = runtime_dir
        installer.cnfg = types.SimpleNamespace(toshy_dir_path=REPO_DIR)
        state_dir = os.path.join(runtime_dir, ENTRY)
        os.mkdir(state_dir, 0o700)
        state_path = os.path.join(state_dir, 'state.json')

        def write_state(provider_pid, status):
            with open(state_path, 'w', encoding='utf-8') as state_file:
                json.dump({'format': 1, 'provider_pid': provider_pid, 'status': status,
                            'reason': '', 'app_id': 'editor', 'title': 'notes'}, state_file)

        assert not installer.polo_helper_live(), 'no state file'
        write_state(fake_helper.pid, 'active')
        assert installer.polo_helper_live(), 'running helper, active'
        write_state(fake_helper.pid, 'no_window')
        assert installer.polo_helper_live(), 'running helper, no window'
        write_state(fake_helper.pid, 'unavailable')
        assert not installer.polo_helper_live(), 'running helper, unavailable'
        write_state(os.getpid(), 'active')
        assert not installer.polo_helper_live(), 'pid of a process that is not the helper'
        with open(state_path, 'w', encoding='utf-8') as state_file:
            state_file.write('not json')
        assert not installer.polo_helper_live(), 'unreadable state file'
        installer.cnfg.toshy_dir_path = os.path.join(runtime_dir, 'missing-toshy-folder')
        write_state(fake_helper.pid, 'active')
        assert not installer.polo_helper_live(), 'state reader cannot be loaded'
    finally:
        fake_helper.kill()
        fake_helper.wait(timeout=10)
        del installer.cnfg
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(runtime_dir, ignore_errors=True)
    print('PASS test_helper_live_rule')
    return True


_MISSING = object()


class _StandIn:
    """Replace names in the installer module for the length of a 'with' block, then put the
    originals back (or remove a name that did not exist before)."""

    def __init__(self, **replacements):
        self.replacements = replacements
        self.saved = {}

    def __enter__(self):
        for name, value in self.replacements.items():
            self.saved[name] = getattr(installer, name, _MISSING)
            setattr(installer, name, value)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _MISSING:
                delattr(installer, name)
            else:
                setattr(installer, name, value)
        return False


class _Messages:
    """Collects what the installer prints and what it reports through error(). Both encode
    strictly as UTF-8, as a terminal or a log file would, so a message carrying a string that
    cannot be encoded (a path with a byte that is not UTF-8) fails the test instead of passing."""

    def __init__(self, errors='strict', encoding='utf-8'):
        self.printed = io.TextIOWrapper(io.BytesIO(), encoding=encoding, errors=errors,
                                        write_through=True)
        self.encoding = encoding
        self.encode_errors = errors
        self.errors = []

    def error(self, message, *args, **kwargs):
        str(message).encode(self.encoding, self.encode_errors)
        self.errors.append(str(message))

    def text(self):
        return self.printed.buffer.getvalue().decode(self.encoding) + '\n'.join(self.errors)


class _FakeGsettings:
    """Stands in for 'subprocess' inside the installer: answers 'gsettings get' and 'gsettings
    set' for Polo's trusted components from a value held here, and records every command.
    'keep_writes=False' makes a write vanish, as without a D-Bus session."""

    def __init__(self, current_text, get_fails=False, keep_writes=True):
        self.current_text = current_text
        self.get_fails = get_fails
        self.keep_writes = keep_writes
        self.commands = []
        self.SubprocessError = subprocess.SubprocessError
        self.CalledProcessError = subprocess.CalledProcessError
        self.STDOUT = subprocess.STDOUT

    def run(self, cmd_lst, **kwargs):
        self.commands.append(list(cmd_lst))
        if cmd_lst[:2] == ['gsettings', 'get']:
            if self.get_fails:
                return subprocess.CompletedProcess(cmd_lst, 1, '', 'No such schema')
            return subprocess.CompletedProcess(cmd_lst, 0, self.current_text + '\n', '')
        if cmd_lst[:2] == ['gsettings', 'set']:
            if self.keep_writes:
                self.current_text = cmd_lst[4]
            return subprocess.CompletedProcess(cmd_lst, 0, '', '')
        raise AssertionError(f'unexpected command: {cmd_lst}')

    def set_calls(self):
        return [cmd for cmd in self.commands if cmd[:2] == ['gsettings', 'set']]


def _write_file(path, text='', mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as file:
        file.write(text)
    if mode is not None:
        os.chmod(path, mode)


def _make_venv(work_dir, with_cffi_libs=True):
    """A venv layout as pip leaves it: the packages the helper needs, their metadata, the cffi
    backend module, an unrelated package, and (older cffi wheels) 'cffi.libs'. Returns
    (venv path, venv_info as the venv's own Python would report it)."""
    venv_path = os.path.join(work_dir, 'venv')
    site_dir = os.path.join(venv_path, 'lib', 'python3.13', 'site-packages')
    _write_file(os.path.join(venv_path, 'pyvenv.cfg'), 'home = /usr/bin\n')
    for package in ['pywayland', 'cffi', 'pycparser', 'requests']:
        _write_file(os.path.join(site_dir, package, '__init__.py'), f'# {package}\n')
    _write_file(os.path.join(site_dir, 'pywayland', '__pycache__', 'cached.pyc'), 'cache\n')
    _write_file(os.path.join(site_dir, 'pywayland.libs', 'libwayland-client-abcd.so.0'), 'lib\n', 0o755)
    for dist_name in ['pywayland-0.4.19', 'cffi-1.17.1', 'pycparser-2.22', 'requests-2.32.0']:
        _write_file(os.path.join(site_dir, f'{dist_name}.dist-info', 'METADATA'), 'meta\n')
    backend_path = os.path.join(site_dir, '_cffi_backend.cpython-313-x86_64-linux-gnu.so')
    _write_file(backend_path, 'backend\n', 0o755)
    if with_cffi_libs:
        _write_file(os.path.join(site_dir, 'cffi.libs', 'libffi-abcd.so.8.1.0'), 'ffi\n', 0o755)
    real_site = os.path.realpath(site_dir)
    venv_info = {
        'version': '3.13',
        'prefix': os.path.realpath(venv_path),
        'base_executable': '',
        'modules': {
            'pywayland': os.path.join(real_site, 'pywayland', '__init__.py'),
            'cffi': os.path.join(real_site, 'cffi', '__init__.py'),
            'pycparser': os.path.join(real_site, 'pycparser', '__init__.py'),
            '_cffi_backend': os.path.join(real_site, os.path.basename(backend_path)),
        },
        'pywayland_version': '0.4.19',
    }
    return venv_path, venv_info


def test_collect_site_items_layouts():
    """The helper's packages, their metadata, the cffi backend and the '.libs' folders are
    collected; unrelated packages are not; an absent 'cffi.libs' is not a problem."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        for with_cffi_libs in [True, False]:
            case_dir = os.path.join(work_dir, f'cffi-libs-{with_cffi_libs}'.lower())
            venv_path, venv_info = _make_venv(case_dir, with_cffi_libs=with_cffi_libs)
            items, problem = installer.polo_collect_site_items(venv_info, venv_path)
            assert problem is None, problem
            names = [os.path.basename(item) for item in items]
            expected = ['_cffi_backend.cpython-313-x86_64-linux-gnu.so', 'cffi',
                        'cffi-1.17.1.dist-info', 'pycparser', 'pycparser-2.22.dist-info',
                        'pywayland', 'pywayland-0.4.19.dist-info', 'pywayland.libs']
            if with_cffi_libs:
                expected.append('cffi.libs')
            assert sorted(names) == sorted(expected), names

        venv_path, venv_info = _make_venv(os.path.join(work_dir, 'missing-module'))
        del venv_info['modules']['_cffi_backend']
        items, problem = installer.polo_collect_site_items(venv_info, venv_path)
        assert items == [] and "no usable '_cffi_backend'" in problem, problem

        venv_path, venv_info = _make_venv(os.path.join(work_dir, 'outside'))
        _other_venv, other_info = _make_venv(os.path.join(work_dir, 'other'))
        venv_info['modules']['cffi'] = other_info['modules']['cffi']
        items, problem = installer.polo_collect_site_items(venv_info, venv_path)
        assert items == [] and 'is outside the Toshy venv' in problem, problem

        # A second site folder (as with 'lib64') holding a package that is also in the first
        venv_path, venv_info = _make_venv(os.path.join(work_dir, 'two-sites'))
        second_site = os.path.join(os.path.realpath(venv_path), 'lib64', 'python3.13', 'site-packages')
        _write_file(os.path.join(second_site, 'cffi', '__init__.py'), '# cffi\n')
        venv_info['modules']['cffi'] = os.path.join(second_site, 'cffi', '__init__.py')
        items, problem = installer.polo_collect_site_items(venv_info, venv_path)
        assert items == [] and "'cffi' is present in two site folders" in problem, problem
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_collect_site_items_layouts')
    return True


def _make_helper_source(work_dir, first_line='#!/usr/bin/python3 -I'):
    src_dir = os.path.join(work_dir, 'polo-provider')
    _write_file(os.path.join(src_dir, ENTRY), first_line + '\nprint("helper body")\n', 0o755)
    _write_file(os.path.join(src_dir, 'protocols_scanner_0419', 'mate_appmenu_v1.py'), 'PROTOCOL = 1\n')
    _write_file(os.path.join(src_dir, 'protocols_scanner_0419', '__pycache__', 'cached.pyc'), 'cache\n')
    _write_file(os.path.join(src_dir, 'protocols_scanner_0419', 'GENERATED_BY'), 'scanner 0.4.19\n')
    _write_file(os.path.join(src_dir, 'mate-appmenu-v1.xml'), '<protocol/>\n')
    return src_dir


def test_stage_files_layout():
    """Staging lays out the helper with the chosen interpreter on its first line, the protocol
    modules, and the site items, with fixed modes and no cache folders."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        src_dir = _make_helper_source(work_dir)
        venv_path, venv_info = _make_venv(work_dir)
        items, problem = installer.polo_collect_site_items(venv_info, venv_path)
        assert problem is None, problem
        stage_dir = os.path.join(work_dir, 'stage')
        installer.polo_stage_files(stage_dir, src_dir, items, '/usr/bin/python3.13')
        paths = installer.polo_install_paths(stage_dir)

        with open(paths['provider_path'], 'rb') as file:
            assert file.read() == b'#!/usr/bin/python3.13 -I\nprint("helper body")\n'
        assert stat.S_IMODE(os.stat(paths['provider_path']).st_mode) == 0o755
        assert sorted(os.listdir(paths['libexec_dir'])) == sorted([ENTRY, 'protocols_scanner_0419'])
        assert sorted(os.listdir(os.path.join(paths['libexec_dir'], 'protocols_scanner_0419'))) == \
            ['GENERATED_BY', 'mate_appmenu_v1.py']
        site_names = sorted(os.listdir(paths['site_dir']))
        assert 'cffi.libs' in site_names and 'requests' not in site_names, site_names
        assert not os.path.exists(os.path.join(paths['site_dir'], 'pywayland', '__pycache__'))
        ffi_path = os.path.join(paths['site_dir'], 'cffi.libs', 'libffi-abcd.so.8.1.0')
        assert stat.S_IMODE(os.stat(ffi_path).st_mode) == 0o755
        init_path = os.path.join(paths['site_dir'], 'cffi', '__init__.py')
        assert stat.S_IMODE(os.stat(init_path).st_mode) == 0o644
        for root_dir in [paths['libexec_dir'], paths['lib_dir']]:
            for dir_path, _dir_names, _file_names in os.walk(root_dir):
                assert stat.S_IMODE(os.stat(dir_path).st_mode) == 0o755, dir_path

        # The manifest of the staged layout lists the 'cffi.libs' library like any other file
        manifest = installer.polo_build_manifest(stage_dir)
        assert manifest[os.path.join('lib', 'toshy-provider', 'site', 'cffi.libs',
                                     'libffi-abcd.so.8.1.0')][0] == 'file'
        script_entry = manifest[os.path.join('libexec', 'toshy-provider', ENTRY)]
        assert script_entry[:2] == ('script', '#!/usr/bin/python3.13 -I'), script_entry

        # A helper source without a '#!' line is refused
        bad_src = _make_helper_source(os.path.join(work_dir, 'bad'), first_line='print("no shebang")')
        try:
            installer.polo_stage_files(os.path.join(work_dir, 'bad-stage'), bad_src, items,
                                       '/usr/bin/python3.13')
        except ValueError as value_err:
            assert "has no '#!' line" in str(value_err)
        else:
            raise AssertionError('no ValueError for a helper without a #! line')
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_stage_files_layout')
    return True


def _fake_chown_dir(work_dir):
    """A folder with a 'chown' that does nothing (no command run by the install calls it now;
    kept on PATH so that one that did could not change an owner)."""
    bin_dir = os.path.join(work_dir, 'fake-bin')
    _write_file(os.path.join(bin_dir, 'chown'), '#!/bin/sh\nexit 0\n', 0o755)
    return bin_dir


def _identity(path):
    """A top folder's identity as the install passes it to the elevated step."""
    try:
        path_stat = os.lstat(path)
    except FileNotFoundError:
        return 'absent'
    return f'{path_stat.st_dev}:{path_stat.st_ino}'


def _elevated_step(args, timeout=60):
    """Run the elevated step as this user (the tests' owner override), with this Python."""
    cmd_lst = ([sys.executable, '-I', '-S', '-c', installer.polo_elevated_program] + list(args) +
               ['--test-owner-uid', str(os.getuid())])
    return subprocess.run(cmd_lst, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)


def test_install_script_as_user():
    """The elevated step's install mode, run as this user against a scratch prefix: the result
    matches the staged layout, and files left by an older version are removed, in a fresh
    install and over an existing one."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        src_dir = _make_helper_source(work_dir)
        venv_path, venv_info = _make_venv(work_dir)
        items, _problem = installer.polo_collect_site_items(venv_info, venv_path)
        stage_dir = os.path.join(work_dir, 'stage')
        os.mkdir(stage_dir, 0o700)
        installer.polo_stage_files(stage_dir, src_dir, items, '/usr/bin/python3.13')
        prefix = os.path.join(work_dir, 'prefix')
        paths = installer.polo_install_paths(prefix)
        os.makedirs(os.path.join(prefix, 'lib'))

        def install():
            result = _elevated_step(['install', prefix, stage_dir, str(os.getuid()),
                                     _identity(paths['libexec_dir']), _identity(paths['lib_dir'])])
            assert result.returncode == 0, result.stderr

        install()
        wanted = installer.polo_build_manifest(stage_dir)
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix)) == []

        # Leftovers of an older version, and a cache folder, are gone after the next install
        _write_file(os.path.join(paths['libexec_dir'], 'protocols_scanner_0418', 'old.py'), 'old\n')
        _write_file(os.path.join(paths['site_dir'], 'stray-file'), 'stray\n')
        _write_file(os.path.join(paths['site_dir'], 'leftover', '__init__.py'), 'old\n')
        _write_file(os.path.join(paths['lib_dir'], '.site.new', 'half', 'copied.py'), 'old\n')
        _write_file(os.path.join(paths['libexec_dir'], f'.{ENTRY}.new'), 'old\n')
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix))
        install()
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix)) == []
        assert not os.path.exists(os.path.join(paths['lib_dir'], '.site.old'))
        assert not os.path.exists(os.path.join(paths['lib_dir'], '.site.new'))
        assert not os.path.exists(os.path.join(paths['libexec_dir'], f'.{ENTRY}.new'))
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_install_script_as_user')
    return True


def test_resolve_base_interpreter():
    """The system interpreter comes from 'pyvenv.cfg' ('executable', then 'home'), then from
    the venv's own report; a candidate inside the venv is passed over."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        venv_path = os.path.join(work_dir, 'venv')
        base_dir = os.path.join(work_dir, 'base-bin')
        venv_own = os.path.join(venv_path, 'bin', 'python3.13')
        named_exec = os.path.join(base_dir, 'python3.13')
        plain_exec = os.path.join(base_dir, 'python3')
        reported = os.path.join(work_dir, 'reported', 'python3.13')
        for path in [venv_own, named_exec, plain_exec, reported]:
            _write_file(path, '', 0o755)
        venv_info = {'version': '3.13', 'base_executable': reported}
        real = os.path.realpath
        resolve = installer.polo_resolve_base_interpreter

        def write_cfg(text):
            _write_file(os.path.join(venv_path, 'pyvenv.cfg'), text)

        write_cfg(f'home = {base_dir}\nexecutable = {plain_exec}\n')
        assert resolve(venv_path, venv_info) == real(plain_exec)
        write_cfg(f'home = {base_dir}\n')
        assert resolve(venv_path, venv_info) == real(named_exec)
        os.remove(named_exec)
        assert resolve(venv_path, venv_info) == real(plain_exec)
        # Only the venv's own copy and the venv's report: the report wins
        write_cfg(f'executable = {venv_own}\n')
        assert resolve(venv_path, venv_info) == real(reported)
        os.remove(os.path.join(venv_path, 'pyvenv.cfg'))
        assert resolve(venv_path, venv_info) == real(reported)
        assert resolve(venv_path, {'version': '3.13', 'base_executable': venv_own}) is None
        assert resolve(venv_path, {'version': '3.13', 'base_executable': ''}) is None
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_resolve_base_interpreter')
    return True


def test_interpreter_problem():
    """Polo trusts the helper only on a root-owned interpreter of the venv's version."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        problem = installer.polo_interpreter_problem
        assert 'could not be found' in problem(None, '3.13')
        assert 'contains white space' in problem('/opt/my python/python3', '3.13')
        assert 'cannot be read' in problem(os.path.join(work_dir, 'missing-python'), '3.13')
        assert 'is not a regular file' in problem(work_dir, '3.13')
        user_file = os.path.join(work_dir, 'user-python')
        _write_file(user_file, '', 0o755)
        if os.geteuid() != 0:
            assert 'is not owned by root' in problem(user_file, '3.13')
        system_python = os.path.realpath(sys.executable)
        if os.stat(system_python).st_uid == 0 and not os.stat(system_python).st_mode & 0o022:
            running_version = '%d.%d' % sys.version_info[:2]
            assert problem(system_python, running_version) is None
            mismatch = problem(system_python, '2.7')
            assert mismatch and f"reports version '{running_version}'" in mismatch, mismatch
        else:
            print(f"  (skipped the root-owned cases: '{system_python}' is not root-owned)")
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_interpreter_problem')
    return True


def test_update_trusted_components():
    """Adding and removing the helper keeps every other entry, writes only on a change, reads
    the list back, and reports a missing schema, a failed read and a lost write."""
    others = "['polo-shell-ui', 'mate-panel']"
    with_entry = f"['polo-shell-ui', '{ENTRY}', 'mate-panel']"

    def run_case(current_text, add, schema=True, **fake_kwargs):
        fake = _FakeGsettings(current_text, **fake_kwargs)
        messages = _Messages()
        with _StandIn(subprocess=fake, error=messages.error,
                      polo_gsettings_schema_installed=lambda: schema), \
                contextlib.redirect_stdout(messages.printed):
            installer.polo_update_trusted_components(add=add)
        return fake, messages

    fake, messages = run_case(others, add=True)
    assert _items(fake.current_text) == ['polo-shell-ui', 'mate-panel', ENTRY], fake.current_text
    assert "Added 'toshy-window-info'" in messages.text() and 'log out' in messages.text()

    fake, messages = run_case(with_entry, add=True)
    assert fake.set_calls() == [] and 'is already in' in messages.text()

    fake, messages = run_case(with_entry, add=False)
    assert _items(fake.current_text) == ['polo-shell-ui', 'mate-panel'], fake.current_text
    assert "Removed 'toshy-window-info'" in messages.text()

    fake, messages = run_case(others, add=False)
    assert fake.set_calls() == [] and 'Nothing to remove' in messages.text()

    fake, messages = run_case(others, add=True, schema=False)
    assert fake.commands == [] and 'apply-tweaks' in messages.text()
    fake, messages = run_case(with_entry, add=False, schema=False)
    assert fake.commands == [] and 'No trusted components entry to remove' in messages.text()

    fake, messages = run_case(others, add=True, get_fails=True)
    assert fake.set_calls() == [] and 'Could not read' in messages.text()
    fake, messages = run_case(with_entry, add=False, get_fails=True)
    assert fake.set_calls() == [] and "with 'dconf-editor' or 'gsettings' instead" in messages.text()
    fake, messages = run_case('not a list', add=True)
    assert fake.set_calls() == [] and 'Could not read' in messages.text()

    fake, messages = run_case(others, add=True, keep_writes=False)
    assert len(fake.set_calls()) == 1 and 'did not keep the change' in messages.text()
    print('PASS test_update_trusted_components')
    return True


def test_helper_trusted_reads_list():
    """polo_helper_trusted() (for the login notice) is True only when the list reads and holds
    the helper; a list without it, a failed read and a missing schema give False."""
    for current_text, schema, get_fails, expected in [
            (f"['mate-panel', '{ENTRY}']", True, False, True),
            ("['mate-panel', 'polo-shell-ui']", True, False, False),
            (f"['{ENTRY}']", True, True, False),
            (f"['{ENTRY}']", False, False, False)]:
        fake = _FakeGsettings(current_text, get_fails=get_fails)
        with _StandIn(subprocess=fake, polo_gsettings_schema_installed=lambda: schema):
            assert installer.polo_helper_trusted() is expected, (current_text, schema, get_fails)
    print('PASS test_helper_trusted_reads_list')
    return True


class _ShutdownCalled(Exception):
    pass


def test_check_polo_window_info():
    """The up-front question: asked only on MATE with Polo running or installed, never for an
    unprivileged install, not again when pre-answered, and an invalid answer stops."""
    last_text = ['']

    def run_case(desktop_env, window_mgr, polo_on_path, answer=None, unprivileged=False,
                 pre_answer=None):
        asked = []

        def fake_input(prompt):
            asked.append(prompt)
            return answer

        def fake_shutdown(exit_code):
            raise _ShutdownCalled(exit_code)

        fake_cnfg = types.SimpleNamespace(unprivileged_user=unprivileged, separator='-' * 20,
                                          polo_window_info_wanted=pre_answer)
        fake_env_ctx = types.SimpleNamespace(DESKTOP_ENV=desktop_env, WINDOW_MGR=window_mgr)
        fake_shutil = types.SimpleNamespace(
            which=lambda name: '/usr/bin/polo' if name == 'polo' and polo_on_path else None)
        messages = _Messages()
        with _StandIn(cnfg=fake_cnfg, env_ctx=fake_env_ctx, input=fake_input,
                      safe_shutdown=fake_shutdown, shutil=fake_shutil, error=messages.error), \
                contextlib.redirect_stdout(messages.printed):
            try:
                installer.check_polo_window_info()
                stopped = False
            except _ShutdownCalled:
                stopped = True
        last_text[:] = [messages.text()]
        return fake_cnfg.polo_window_info_wanted, asked, stopped

    # Not relevant: no question, a pre-answered 'yes' is dropped and a pre-answered 'no' kept
    for desktop_env, window_mgr, polo_on_path in [('kde', 'polo', True), ('mate', 'marco', False),
                                                  ('kde', 'kwin', False)]:
        for pre_answer, expected in [(True, None), (False, False), (None, None)]:
            wanted, asked, _stopped = run_case(desktop_env, window_mgr, polo_on_path, pre_answer=pre_answer)
            assert wanted is expected and asked == [], (desktop_env, window_mgr, polo_on_path, pre_answer)
    # No admin rights: not asked (nobody said no), also over a pre-answered 'yes', which says it
    # cannot install; a pre-answered 'no' stays a no
    for pre_answer, expected in [(None, None), (True, None), (False, False)]:
        wanted, asked, _stopped = run_case('mate', 'polo', True, unprivileged=True, answer='y',
                                           pre_answer=pre_answer)
        assert wanted is expected and asked == [], pre_answer
        assert ("The pre-answered 'yes' cannot install it" in last_text[0]) == (pre_answer is True), last_text
        assert ('kept while it is current or an older version, and removed when it fails a check.' in last_text[0]) == (pre_answer is not False), last_text
    for pre_answer in [True, False]:
        wanted, asked, _stopped = run_case('mate', 'polo', False, pre_answer=pre_answer)
        assert wanted is pre_answer and asked == []
    for answer, expected in [('', True), ('y', True), ('YES', True), ('n', False), ('No', False)]:
        wanted, asked, stopped = run_case('mate', 'polo', False, answer=answer)
        assert wanted is expected and len(asked) == 1 and not stopped, answer
    # A MATE session on Marco with Polo installed is asked too
    wanted, asked, _stopped = run_case('mate', 'marco', True, answer='y')
    assert wanted is True and len(asked) == 1
    wanted, asked, stopped = run_case('mate', 'polo', True, answer='maybe')
    assert stopped and wanted is None and len(asked) == 1
    print('PASS test_check_polo_window_info')
    return True


class _RootOwnedOs:
    """Stands in for the installer's 'os': lstat() reports root:root for every path except
    those in 'foreign' (by path) or 'foreign_inodes' (by device and inode, so that a file the
    install replaces loses its foreign owner, as the real 'chown' would make it), which report
    the owner given there. Everything else is the real 'os', so the real ownership and layout
    checks run as an unprivileged user."""

    def __init__(self, foreign=None, foreign_inodes=None):
        self.foreign = foreign or {}
        self.foreign_inodes = foreign_inodes or {}

    def __getattr__(self, name):
        return getattr(os, name)

    def lstat(self, path):
        real = os.lstat(path)
        fields = list(real)
        fields[4], fields[5] = self.foreign.get(
            path, self.foreign_inodes.get((real.st_dev, real.st_ino), (0, 0)))
        return os.stat_result(fields)

    def fstat(self, fd):
        """The same owners for an open descriptor: by device and inode, a path in 'foreign'
        counting by what it names now."""
        real = os.fstat(fd)
        owner = self.foreign_inodes.get((real.st_dev, real.st_ino))
        for path, path_owner in self.foreign.items():
            try:
                path_stat = os.lstat(path)
            except OSError:
                continue
            if (path_stat.st_dev, path_stat.st_ino) == (real.st_dev, real.st_ino):
                owner = path_owner
        fields = list(real)
        fields[4], fields[5] = owner or (0, 0)
        return os.stat_result(fields)


# The interpreter the installer under test uses for the helper and the elevated step: the real
# one running these tests (it runs the step, as this user); the tests stand it in as root-owned.
FAKE_INTERP = os.path.realpath(sys.executable)
# Another one, for a helper installed by an older venv: only its first line names it and it must
# exist (it is never run), so a link to the real one in a folder of these tests stands in for it.
_interp_dir = tempfile.mkdtemp(prefix='toshy-polo-test-interp-')
atexit.register(shutil.rmtree, _interp_dir, ignore_errors=True)
OTHER_ROOT_INTERP = os.path.join(_interp_dir, 'python3-older')
os.symlink(FAKE_INTERP, OTHER_ROOT_INTERP)
_real_existing_paths_problem = installer.polo_existing_paths_problem
_real_interpreter_file_problem = installer.polo_interpreter_file_problem
_real_paths_fn = installer.polo_install_paths

# The steps of install_user_files_steps() other than the desktop tweaks
_USER_FILES_STEPS = ['backup_toshy_config', 'install_toshy_files', 'install_bin_commands',
                     'install_desktop_apps', 'setup_kwin_dbus_script',
                     'cleanup_legacy_kwin_dbus_autostart', 'setup_systemd_services',
                     'autostart_systemd_kickstarter', 'autostart_config_nonsystemd',
                     'autostart_tray_icon']

# The answer to the Polo question: (cnfg.polo_window_info_wanted, cnfg.unprivileged_user)
# 'no-admin' as check_polo_window_info() leaves it; 'no-admin-yes' with a 'yes' set over it
_ANSWERS = {'yes': (True, False), 'declined': (False, False), 'no-admin': (None, True),
            'no-admin-yes': (True, True), 'no-admin-no': (False, True),
            'not-asked': (None, False)}


class _CommandRun:
    """Runs one installer command's Polo part against a scratch prefix, autostart folder and
    venv, as this user: 'install' runs the install sequence's Polo step and then the desktop
    tweaks, 'apply-tweaks' the tweaks, 'install-user-files' and 'nix-install' their shared user
    steps (the steps other than the tweaks stood in for). The real elevated step runs through
    'env', as this user with the tests' owner override; owners are stood in for by
    _RootOwnedOs, the helper's '--check' by a result held here, the interpreter's owner for
    FAKE_INTERP and OTHER_ROOT_INTERP, and gsettings by a fake holding the trusted list. With
    'venv_good' False the venv query is the real one, which fails on the missing venv Python."""

    def __init__(self, work_dir, trusted_text="['mate-panel', 'polo-shell-ui']"):
        self.work_dir = work_dir
        self.prefix = os.path.join(work_dir, 'prefix')
        self.autostart_dir = os.path.join(work_dir, 'autostart')
        self.venv_path, self.venv_info = _make_venv(work_dir)
        self.venv_good = True
        self.gsettings = _FakeGsettings(trusted_text)
        self.fake_bin = _fake_chown_dir(work_dir)
        self.toshy_dir = REPO_DIR
        self.priv_elev_cmd = 'env'
        self.foreign = {}
        self.foreign_inodes = {}
        self.tmp_dir = os.path.join(work_dir, 'tmp')
        self.check_result = ''
        self.check_calls = 0
        self.extra_replacements = {}
        self.messages = _Messages()
        self.cnfg = None

    def paths(self):
        return _real_paths_fn(self.prefix)

    def autostart_path(self):
        return os.path.join(self.autostart_dir, installer.polo_autostart_file_name)

    def entries(self):
        """(autostart entry present, helper in the trusted list)"""
        return os.path.lexists(self.autostart_path()), ENTRY in _items(self.gsettings.current_text)

    def fake_check_problem(self, paths):
        """'check_result' as polo_check_problem() returns it, or for short a reason string: ''
        passes, a reason worded as the real one for a check that did not run or did not finish
        is 'not-run', any other reason 'failed'."""
        self.check_calls += 1
        if isinstance(self.check_result, tuple):
            return self.check_result
        if not self.check_result:
            return 'passed', ''
        if self.check_result.startswith(('its self-check did not finish', 'its self-check could not be run')):
            return 'not-run', self.check_result
        return 'failed', self.check_result

    def replacements(self):
        prefix = self.prefix
        replacements = dict(
            cnfg=self.cnfg,
            env_ctx=types.SimpleNamespace(DESKTOP_ENV='mate', WINDOW_MGR='polo'),
            polo_install_prefix=prefix,
            polo_install_paths=lambda prefix=prefix: _real_paths_fn(prefix),
            polo_existing_paths_problem=lambda paths, prefix=prefix: _real_existing_paths_problem(paths, prefix),
            polo_resolve_base_interpreter=lambda venv_path, venv_info: FAKE_INTERP,
            polo_interpreter_problem=lambda interp_path, version_str=None: None,
            polo_interpreter_file_problem=lambda path: (
                None if path in (FAKE_INTERP, OTHER_ROOT_INTERP) else _real_interpreter_file_problem(path)),
            polo_check_problem=self.fake_check_problem,
            polo_tmp_dir=lambda: (os.makedirs(self.tmp_dir, exist_ok=True), self.tmp_dir)[1],
            polo_signal_running_provider=lambda provider_path, after_msg: None,
            call_attn_to_pwd_prompt_if_needed=lambda: None,
            polo_elevated_test_args=['--test-owner-uid', str(os.getuid())],
            autostart_dir_path=self.autostart_dir,
            polo_gsettings_schema_installed=lambda: True,
            subprocess=self.gsettings,
            error=self.messages.error,
            os=_RootOwnedOs(self.foreign, self.foreign_inodes),
        )
        if self.venv_good:
            replacements['polo_query_venv'] = lambda venv_python: self.venv_info
        replacements.update(self.extra_replacements)
        return replacements

    def run(self, route='install', answer='yes', strict=True, encoding='utf-8', errors=None):
        """Run one command with fresh settings and a fresh message collector (with 'strict'
        False, one that escapes what 'encoding' cannot encode; 'errors' names another handler)."""
        wanted, unprivileged = _ANSWERS[answer]
        self.cnfg = types.SimpleNamespace(
            toshy_dir_path=self.toshy_dir, venv_path=self.venv_path, priv_elev_cmd=self.priv_elev_cmd,
            separator='-' * 20, polo_window_info_wanted=wanted, unprivileged_user=unprivileged,
            polo_helper_ready=None, polo_entries_reconciled=False, barebones_config=True,
            fancy_pants=None, tweak_applied=None, nix_install=route == 'nix-install')
        self.messages = _Messages(errors=errors or ('strict' if strict else 'backslashreplace'),
                                  encoding=encoding)
        self.check_calls = 0
        # The elevated step creates the helper's folders and, when missing, 'lib' and 'libexec'
        # in the prefix, but not the prefix itself (as '/usr/local' it always exists)
        os.makedirs(self.prefix, exist_ok=True)
        saved_path = os.environ.get('PATH', '')
        # The fake gsettings stands in for 'subprocess'; the elevated step needs the real one
        real_run = subprocess.run

        def run_command(cmd_lst, **kwargs):
            if cmd_lst[:1] == ['gsettings']:
                return _FakeGsettings.run(self.gsettings, cmd_lst, **kwargs)
            return real_run(cmd_lst, **kwargs)
        self.gsettings.run = run_command
        try:
            os.environ['PATH'] = self.fake_bin + os.pathsep + saved_path
            with _StandIn(**self.replacements()), contextlib.redirect_stdout(self.messages.printed):
                if route == 'install':
                    # As run_install_sequence() does: the Polo step, later the tweaks step
                    installer.polo_helper_step(install_now=True, install_offered=True)
                    installer.apply_desktop_tweaks()
                elif route == 'apply-tweaks':
                    installer.apply_desktop_tweaks()
                elif route in ('install-user-files', 'nix-install'):
                    with _StandIn(**{name: (lambda *args, **kwargs: None) for name in _USER_FILES_STEPS}):
                        installer.install_user_files_steps()
                else:
                    raise AssertionError(f'unknown route {route!r}')
        finally:
            os.environ['PATH'] = saved_path
        return self

    def status(self, src_dir=None):
        """polo_helper_status() with this run's stand-ins (the venv query must not run)."""
        self.cnfg = types.SimpleNamespace(toshy_dir_path=self.toshy_dir, venv_path='/nonexistent-venv')
        self.messages = _Messages()
        self.check_calls = 0

        def no_venv_query(venv_python):
            raise AssertionError('the status asked the venv')
        replacements = dict(self.replacements(), polo_query_venv=no_venv_query)
        with _StandIn(**replacements), contextlib.redirect_stdout(self.messages.printed):
            return installer.polo_helper_status(self.paths(), src_dir)


def _install_base(work_dir):
    """A current helper installed by the real install path into 'work_dir/prefix'."""
    base = _CommandRun(work_dir)
    base.run('install', 'yes')
    assert base.status() == ('current', ''), base.messages.text()
    return base


def _change_protocol(paths):
    _write_file(os.path.join(paths['libexec_dir'], 'protocols_scanner_0419', 'mate_appmenu_v1.py'),
                'PROTOCOL = "older"\n')


def _autostart_entry_bytes():
    with open(os.path.join(REPO_DIR, 'desktop-files', installer.polo_autostart_file_name), 'rb') as file:
        return file.read()


def _nohelper_toshy_dir(work_dir):
    """A Toshy folder with its desktop entries but no 'polo-provider' folder."""
    toshy_dir = os.path.join(work_dir, 'toshy-without-helper')
    if not os.path.isdir(toshy_dir):
        shutil.copytree(os.path.join(REPO_DIR, 'desktop-files'), os.path.join(toshy_dir, 'desktop-files'))
    return toshy_dir


def _raise_eio(*args, **kwargs):
    raise OSError(errno.EIO, 'Input/output error', '/scratch/helper')


def _raise_vanished(*args, **kwargs):
    raise FileNotFoundError(errno.ENOENT, 'No such file or directory', '/scratch/helper/gone.py')


def test_helper_status_conditions():
    """polo_helper_status() judges the installed helper from the disk alone (the venv query
    fails the test if it runs): 'absent' with neither folder; 'current' when the program and the
    protocol modules equal this source tree's with the interpreter on the installed first line,
    that interpreter is a root-owned regular file, the tree is root-owned and not writable by
    group or others, and '--check' passes; 'against' with the reason for anything else; 'unknown'
    only when this source tree has no usable helper to compare with. The check runs only when
    everything before it passed. A changed copy of pywayland or cffi is not compared (its loading
    is what '--check' tests)."""
    if os.geteuid() == 0:
        print('PASS test_helper_status_conditions (skipped: root can read any file)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    reopen_paths = []
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        user_interp = os.path.join(work_dir, 'user-python')
        _write_file(user_interp, '#!/bin/sh\n', 0o755)
        bad_src = os.path.join(work_dir, 'bad-src')
        shutil.copytree(os.path.join(REPO_DIR, 'polo-provider'), bad_src)
        with open(os.path.join(bad_src, ENTRY), 'w') as file:
            file.write('print("no first line")\n')

        def rewrite_first_line(new_line):
            def mutate(case):
                path = case.paths()['provider_path']
                with open(path, 'rb') as file:
                    _first, _, body = file.read().partition(b'\n')
                with open(path, 'wb') as file:
                    file.write(new_line.encode() + b'\n' + body)
            return mutate

        def close(rel_parts, mode):
            def mutate(case):
                path = os.path.join(case.prefix, *rel_parts)
                os.chmod(path, mode)
                reopen_paths.append(path)
            return mutate

        def foreign_owner(case):
            case.foreign[case.paths()['provider_path']] = (4242, 4242)

        def plant_unreadable(case):
            path = os.path.join(case.paths()['site_dir'], 'planted.py')
            _write_file(path, 'planted = 1\n', 0o000)
            reopen_paths.append(path)

        def plant_unlistable(case):
            path = os.path.join(case.paths()['site_dir'], 'hidden')
            os.makedirs(path)
            os.chmod(path, 0o000)
            reopen_paths.append(path)

        def writable_site(case):
            os.chmod(case.paths()['site_dir'], 0o777)

        def symlink_libexec(case):
            libexec_dir = case.paths()['libexec_dir']
            os.rename(libexec_dir, libexec_dir + '-real')
            os.symlink(libexec_dir + '-real', libexec_dir)

        protocol_rel = os.path.join('libexec', 'toshy-provider', 'protocols_scanner_0419', 'mate_appmenu_v1.py')
        site_init_rel = os.path.join('lib', 'toshy-provider', 'site', 'pywayland', '__init__.py')
        cases = [
            # name, change, expected state, reason fragment, '--check' expected to run
            ('absent', lambda case: [shutil.rmtree(case.paths()[key]) for key in ('libexec_dir', 'lib_dir')],
                'absent', '', False),
            ('current', None, 'current', '', True),
            ('lib-only', lambda case: shutil.rmtree(case.paths()['libexec_dir']),
                'against', "toshy-provider' is missing or is not a folder", False),
            ('program-missing', lambda case: os.remove(case.paths()['provider_path']),
                'against', 'is missing', False),
            ('program-body', lambda case: _append(case.paths()['provider_path'], '# changed\n'),
                'older', "it differs from the helper in this Toshy folder (it may be older or newer): "
                f"content differs: '{os.path.join('libexec', 'toshy-provider', ENTRY)}'", True),
            ('protocol-changed', lambda case: _change_protocol(case.paths()),
                'older', f"content differs: '{protocol_rel}'", True),
            ('protocol-changed-check-fails', lambda case: (_change_protocol(case.paths()), setattr(
                case, 'check_result', 'its self-check failed (exit status 1): verdict: cannot start')),
                'against', 'its self-check failed', True),
            ('protocol-extra', lambda case: _write_file(os.path.join(
                case.paths()['libexec_dir'], 'protocols_scanner_0419', 'extra.py'), '# extra\n'),
                'older', 'not part of this version', True),
            ('protocol-missing', lambda case: os.remove(os.path.join(case.prefix, protocol_rel)),
                'older', 'not installed yet', True),
            ('site-changed', lambda case: _append(os.path.join(case.prefix, site_init_rel), '# older\n'),
                'current', '', True),
            ('older-root-interpreter', rewrite_first_line(f'#!{OTHER_ROOT_INTERP} -I'), 'current', '', True),
            ('first-line-no-flag', rewrite_first_line(f'#!{FAKE_INTERP}'),
                'against', "is not the '#!<python> -I' line", False),
            ('first-line-relative', rewrite_first_line('#!python3 -I'),
                'against', "is not the '#!<python> -I' line", False),
            ('interpreter-user-owned', rewrite_first_line(f'#!{user_interp} -I'),
                'against', 'is not owned by root', False),
            ('interpreter-missing', rewrite_first_line('#!/nonexistent/python3 -I'),
                'against', "its interpreter '/nonexistent/python3' does not exist", False),
            ('foreign-owner', foreign_owner, 'against', 'is owned by uid 4242, gid 4242, not root:root', False),
            ('group-writable', lambda case: os.chmod(os.path.join(case.prefix, site_init_rel), 0o664),
                'against', 'is writable by group or others', False),
            ('symlink-in-site', lambda case: os.symlink('/etc/hostname', os.path.join(
                case.paths()['site_dir'], 'pywayland', 'linked.py')), 'against', 'is a symbolic link', False),
            ('cache-folder', lambda case: os.makedirs(os.path.join(case.paths()['site_dir'], 'cffi', '__pycache__')),
                'against', 'is a cache folder', False),
            ('libexec-symlink', symlink_libexec, 'against', 'unexpected file layout', False),
            # What this user cannot read, Polo cannot run for this user: evidence against it
            ('unreadable-protocol', close([protocol_rel], 0o000), 'against', 'this user cannot read', False),
            ('unlistable-site', close(['lib', 'toshy-provider', 'site', 'pywayland'], 0o300),
                'against', 'this user cannot read', False),
            ('unreadable-program', close([os.path.join('libexec', 'toshy-provider', ENTRY)], 0o000),
                'against', 'this user cannot read', False),
            ('unreadable-site-file', plant_unreadable, 'against', "this user cannot read '", False),
            ('unlistable-site-folder', plant_unlistable, 'against', "this user cannot read '", False),
            # A writable folder is evidence that no read error may hide
            ('writable-site', writable_site, 'against', "site' is writable by group or others (mode 0o777)", False),
            ('writable-site-planted-file', lambda case: (writable_site(case), plant_unreadable(case)),
                'against', "site' is writable by group or others (mode 0o777)", False),
            ('writable-site-planted-folder', lambda case: (writable_site(case), plant_unlistable(case)),
                'against', "site' is writable by group or others (mode 0o777)", False),
            ('foreign-owner-planted-file', lambda case: (foreign_owner(case), plant_unreadable(case)),
                'against', 'is owned by uid 4242', False),
            # Errors that are not about permissions say nothing about the files
            ('transient-eio', lambda case: case.extra_replacements.update(
                polo_build_manifest=_raise_eio), 'unknown', 'Input/output error', False),
            ('vanished-file', lambda case: case.extra_replacements.update(
                polo_build_manifest=_raise_vanished), 'unknown',
                "a file disappeared while the helper was being checked ('/scratch/helper/gone.py'), "
                "possibly an install running at the same time; run the command again", False),
            ('no-temp-folder', lambda case: case.extra_replacements.update(
                polo_tmp_dir=_raise_eio), 'unknown', 'could not be prepared for comparing', False),
            ('check-fails', lambda case: setattr(case, 'check_result', 'its self-check failed (exit status 1): verdict: cannot start'),
                'against', 'its self-check failed', True),
            ('check-timeout', lambda case: setattr(case, 'check_result', 'its self-check did not finish within 30 seconds'),
                'unknown', 'did not finish', True),
            ('check-not-run', lambda case: setattr(case, 'check_result', ('not-run', 'its self-check could not be run: x')),
                'unknown', 'could not be run', True),
            ('no-source', lambda case: setattr(case, 'toshy_dir', _nohelper_toshy_dir(work_dir)),
                'unknown', 'has no helper to compare it with', False),
            ('bad-source', lambda case: setattr(case, 'src_dir', bad_src),
                'unknown', "helper could not be prepared for comparing", False),
        ]
        for name, change, expected_state, expected_reason, check_runs in cases:
            case = _CommandRun(os.path.join(work_dir, name))
            shutil.copytree(base.prefix, case.prefix, symlinks=True)
            case.src_dir = None
            if change is not None:
                change(case)
            state, reason = case.status(case.src_dir)
            assert state == expected_state, (name, state, reason)
            assert expected_reason in reason and (reason == '') == (expected_reason == ''), (name, reason)
            assert case.check_calls == (1 if check_runs else 0), (name, case.check_calls)
            if name == 'writable-site':     # the folder is named once, not once more as a child
                assert reason.endswith('(mode 0o777)'), reason
            if check_runs:      # staged in the installer's temporary folder, and removed again
                assert os.path.isdir(case.tmp_dir) and os.listdir(case.tmp_dir) == [], name
            assert case.messages.errors == [], (name, case.messages.errors)
    finally:
        for path in reopen_paths:
            os.chmod(path, 0o700)
        shutil.rmtree(work_dir)
    print('PASS test_helper_status_conditions')
    return True


def _append(path, text):
    with open(path, 'a', encoding='utf-8') as file:
        file.write(text)


# What the user's entries become, by the helper's status and the answer: 'present', 'absent' or
# 'keep'. Written out here from the design, not taken from the installer.
_ENTRY_RULES = {
    'current': {'yes': ('present', 'present'), 'not-asked': ('keep', 'present'), 'declined': ('keep', 'keep')},
    'older':   {answer: ('keep', 'keep') for answer in ('yes', 'not-asked', 'declined')},
    'against': {answer: ('absent', 'absent') for answer in ('yes', 'not-asked', 'declined')},
    'absent':  {answer: ('absent', 'absent') for answer in ('yes', 'not-asked', 'declined')},
    'unknown': {answer: ('keep', 'keep') for answer in ('yes', 'not-asked', 'declined')},
}
# Without admin rights the user is not asked: nobody said no
_ANSWER_KIND = {'yes': 'yes', 'declined': 'declined', 'no-admin': 'not-asked',
                'no-admin-yes': 'not-asked', 'no-admin-no': 'declined', 'not-asked': 'not-asked'}
_DISK_STATUS = {'absent': 'absent', 'current': 'current', 'changed': 'older', 'foreign': 'against',
                'check-fails': 'against', 'check-fails-older': 'against', 'check-timeout': 'unknown',
                'check-not-run': 'unknown', 'unknown': 'unknown'}
_CHECK_RESULTS = {'check-fails': 'its self-check failed (exit status 1): verdict: cannot start',
                  'check-fails-older': 'its self-check failed (exit status 1): verdict: cannot start',
                  'check-timeout': 'its self-check did not finish within 30 seconds',
                  'check-not-run': "its self-check could not be run: [Errno 8] Exec format error"}
_STATUS_LINE = {'current': 'is current and passed its check', 'against': 'is not trusted: ',
                'older': "it stays in use until the update succeeds, and this user's entries for it are "
                         "left as they are. ",
                'absent': 'The Polo helper is not installed in',
                'unknown': "cannot be judged, so this user's entries for it are left as they are: "}
_ENTRY_STATES = {'none': (False, False), 'both': (True, True), 'trusted-only': (False, True),
                 'autostart-only': (True, False)}


def _expected_row(route, answer, outcome, disk, entries):
    """The expected status, entries afterwards, change kinds and error fragments of one row."""
    installs = route == 'install' and answer == 'yes'
    status = _DISK_STATUS[disk]
    errors = []
    if installs and disk == 'unknown':
        errors.append('is missing or incomplete')
    elif installs and outcome in ('ok', 'autostart-unwritable', 'gsettings-error'):
        status = _DISK_STATUS[disk] if disk.startswith('check-') else 'current'
        if disk.startswith('check-fails'):
            errors.append('did not pass verification')
        elif disk.startswith('check-'):
            errors.append('could not be verified')
    elif installs and outcome == 'broken-venv':
        errors.append('Asking the venv Python')
    elif installs and outcome == 'interpreter-refused':
        errors.append('Polo would not trust the helper')
    elif installs and outcome == 'elevation-fails' and disk != 'current':
        errors.append('Problem installing the Polo helper files')
    auto_before, trust_before = _ENTRY_STATES[entries]
    auto_rule, trust_rule = _ENTRY_RULES[status][_ANSWER_KIND[answer]]
    auto_after = auto_before if auto_rule == 'keep' else auto_rule == 'present'
    if outcome == 'autostart-unwritable' and auto_after != auto_before:
        errors.append('Could not write the autostart entry' if auto_after else
                      'Could not remove the autostart entry')
        auto_after = auto_before
    trust_after = trust_before if trust_rule == 'keep' else trust_rule == 'present'
    if outcome == 'gsettings-error':
        errors.append("Could not read Polo's trusted components")
        trust_after = trust_before
    changes = []
    if auto_after != auto_before:
        changes.append('autostart-written' if auto_after else 'autostart-removed')
    if trust_after != trust_before:
        changes.append('trust-added' if trust_after else 'trust-removed')
    silent = (not installs and disk == 'absent' and not auto_before and not trust_before
              and outcome != 'gsettings-error')
    hint = outcome == 'gsettings-error' and trust_rule == 'absent'
    return status, (auto_after, trust_after), changes, errors, silent, hint


_CHANGE_LINES = {
    'autostart-written': 'Installed autostart entry',
    'autostart-removed': 'Removed autostart entry',
    'trust-added': f"Added '{ENTRY}' to Polo's trusted components.",
    'trust-removed': f"Removed '{ENTRY}' from Polo's trusted components.",
}


def _check_messages(row, text, errors, status, changes, expected_errors, silent, route, entries_after,
                    hint=False):
    printed = text
    if silent:
        assert 'Polo' not in printed and 'helper' not in printed and errors == [], (row, printed)
        return
    assert _STATUS_LINE[status] in printed, (row, printed)
    if status == 'older':
        # Without admin rights this user cannot update it
        no_admin = row[1].startswith('no-admin')
        assert ("An administrator's next install updates it." in printed) == no_admin, (row, printed)
        assert ('Run the installer again to update it.' in printed) == (not no_admin), (row, printed)
    assert printed.count('The installed Polo helper ') + printed.count('The Polo helper is not installed') == 1, \
        (row, 'one status line', printed)
    for kind, line in _CHANGE_LINES.items():
        assert (line in printed) == (kind in changes), (row, kind, printed)
    assert ('No change for this user' in printed) == (not changes), (row, printed)
    removal_failed = 'Could not remove the autostart entry' in expected_errors
    write_failed = 'Could not write the autostart entry' in expected_errors
    removed = [word for kind, word in [('autostart-removed', 'starts'), ('trust-removed', 'trusts')]
               if kind in changes]
    if removed:
        assert f"Polo no longer {' or '.join(removed)} the helper for this user." in printed, (row, printed)
    else:
        assert 'Polo no longer' not in printed, (row, printed)
    assert ('Polo still starts the helper at login' in printed) == removal_failed, (row, printed)
    auto_after, trust_after = entries_after
    changed_here = 'trust-added' in changes or 'autostart-written' in changes
    assert ('log out and back in' in printed) == (auto_after and trust_after and changed_here), (row, printed)
    no_start = trust_after and not auto_after and 'trust-added' in changes and not write_failed
    assert ('Polo will not start the helper at login until' in printed) == no_start, (row, printed)
    can_add = route in ('install', 'apply-tweaks') and not row[1].startswith('no-admin')
    # Whether this user has admin rights is known only to the install: the advice is conditional
    assert ('needs admin rights: if this user has them' in printed) == (no_start and can_add), (row, printed)
    assert ('This command does not add it' in printed) == (no_start and not can_add), (row, printed)
    assert ('gives this user the entry an install would' in printed) == no_start, (row, printed)
    assert 'as this user with admin rights' not in printed, (row, printed)
    assert ('keeps running until this user logs out' in printed) == (bool(removed) and status != 'absent'), \
        (row, printed)
    install_advice = "run './setup_toshy.py install' as a user with admin rights"
    no_install_advice = 'This command does not install the Polo helper'
    offered = route in ('install', 'apply-tweaks')
    advice = bool(removed) and not removal_failed
    assert (install_advice in printed) == (advice and offered), (row, printed)
    assert (no_install_advice in printed) == (advice and not offered), (row, printed)
    assert ("with 'dconf-editor' or 'gsettings' instead" in printed) == hint, (row, printed)
    unmatched = [line for line in errors if not any(fragment in line for fragment in expected_errors)]
    missing = [fragment for fragment in expected_errors if not any(fragment in line for line in errors)]
    assert not unmatched and not missing and len(errors) == len(expected_errors), \
        (row, 'errors', errors, expected_errors)


def test_entries_follow_status_table():
    """One table over route, answer, install outcome, helper on disk and the user's entries
    before: the entries afterwards and the message lines (one status line, one line per change
    made, the present state when nothing changed, the 'no longer' line and route advice only when
    something was removed, and exactly the expected error lines). The routes that do not install
    run without a venv, as they do for real. A second run of the same command changes nothing
    and reports no removal. '--check' runs at most once per command."""
    if os.geteuid() == 0:
        print('PASS test_entries_follow_status_table (skipped: root ignores folder permissions)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    closed_dirs = []
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        rows = []
        combos = [('install', 'yes'), ('install', 'declined'), ('install', 'no-admin'),
                  ('install', 'no-admin-yes'), ('install', 'no-admin-no'),
                  ('install', 'not-asked'), ('apply-tweaks', 'not-asked'),
                  ('install-user-files', 'not-asked'), ('nix-install', 'not-asked')]
        for route, answer in combos:
            for disk in _DISK_STATUS:
                for entries in _ENTRY_STATES:
                    rows.append((route, answer, 'ok', disk, entries))
        for outcome in ['elevation-fails', 'broken-venv', 'interpreter-refused', 'autostart-unwritable']:
            for disk in ['absent', 'current', 'changed', 'foreign']:
                for entries in ['none', 'trusted-only', 'both']:
                    rows.append(('install', 'yes', outcome, disk, entries))
        for route, answer in [('install', 'yes'), ('install', 'declined'), ('apply-tweaks', 'not-asked'),
                              ('install-user-files', 'not-asked')]:
            for disk in ['absent', 'current', 'changed']:
                for entries in ['none', 'autostart-only', 'both']:
                    rows.append((route, answer, 'gsettings-error', disk, entries))

        for row_index, row in enumerate(rows):
            route, answer, outcome, disk, entries = row
            auto_before, trust_before = _ENTRY_STATES[entries]
            trusted_text = (f"['mate-panel', '{ENTRY}', 'polo-shell-ui']" if trust_before
                            else "['mate-panel', 'polo-shell-ui']")
            run = _CommandRun(os.path.join(work_dir, f'row-{row_index}'), trusted_text=trusted_text)
            if disk != 'absent':
                shutil.copytree(base.prefix, run.prefix, symlinks=True)
            if disk in ('changed', 'check-fails-older'):
                _change_protocol(run.paths())
            if disk == 'foreign':
                provider_stat = os.lstat(run.paths()['provider_path'])
                run.foreign_inodes[(provider_stat.st_dev, provider_stat.st_ino)] = (4242, 4242)
            elif disk.startswith('check-'):
                run.check_result = _CHECK_RESULTS[disk]
            elif disk == 'unknown':
                run.toshy_dir = _nohelper_toshy_dir(work_dir)
            os.makedirs(run.autostart_dir)
            if auto_before:
                with open(run.autostart_path(), 'wb') as file:
                    file.write(_autostart_entry_bytes())
            if route in ('install-user-files', 'nix-install'):
                shutil.rmtree(run.venv_path)        # these routes have no venv
                run.venv_good = False
            if outcome == 'elevation-fails':
                run.priv_elev_cmd = 'false'
            elif outcome == 'broken-venv':
                run.venv_good = False               # the real query, on a venv without its Python
            elif outcome == 'interpreter-refused':
                run.extra_replacements['polo_interpreter_problem'] = \
                    lambda interp_path, version_str: f"the interpreter {interp_path!a} is not owned by root"
            elif outcome == 'autostart-unwritable':
                os.chmod(run.autostart_dir, 0o500)
                closed_dirs.append(run.autostart_dir)
            elif outcome == 'gsettings-error':
                run.gsettings.get_fails = True

            status, entries_after, changes, expected_errors, silent, hint = \
                _expected_row(route, answer, outcome, disk, entries)
            run.run(route, answer)
            assert run.entries() == entries_after, (row, run.entries(), run.messages.text())
            others = [item for item in _items(run.gsettings.current_text) if item != ENTRY]
            assert others == ['mate-panel', 'polo-shell-ui'], (row, run.gsettings.current_text)
            _check_messages(row, run.messages.printed.buffer.getvalue().decode('utf-8'),
                            run.messages.errors, status, changes, expected_errors, silent, route,
                            entries_after, hint)
            assert run.check_calls <= 1, (row, run.check_calls)
            # Ready (for the login notice) only when the trusted list was read and holds it
            ready = status == 'current' and answer == 'yes' and all(entries_after) \
                and route == 'install' and outcome != 'gsettings-error'
            assert bool(run.cnfg.polo_helper_ready) == ready, (row, run.cnfg.polo_helper_ready)

            # The same command again: nothing to change and no removal reported
            run.run(route, answer)
            text = run.messages.printed.buffer.getvalue().decode('utf-8')
            assert run.entries() == entries_after, (row, 'second run', text)
            assert not any(line in text for line in _CHANGE_LINES.values()), (row, 'second run', text)
            assert 'no longer starts or trusts' not in text, (row, 'second run', text)
            assert all(any(fragment in line for fragment in expected_errors)
                       for line in run.messages.errors), (row, 'second run', run.messages.errors)
            assert run.check_calls <= 1, (row, 'second run', run.check_calls)
    finally:
        for path in closed_dirs:
            os.chmod(path, 0o700)
        shutil.rmtree(work_dir)
    print('PASS test_entries_follow_status_table')
    return True


def _autostart_kind(run):
    path = run.autostart_path()
    if os.path.islink(path):
        return 'link'
    if os.path.isdir(path):
        return 'folder'
    if not os.path.lexists(path):
        return 'absent'
    try:
        with open(path, 'rb') as file:
            return 'ours' if file.read() == _autostart_entry_bytes() else 'other'
    except OSError:
        return 'unreadable'


def test_entry_edge_rows():
    """Rows at the edges of the entries' state, each run twice: an autostart path that holds a
    folder, a mode-000 file, a dangling link or a file with other content; an explicit no without
    admin rights; a '--check' that did not finish or could not run on each tweaks-only route,
    followed by one that passes; an autostart entry that cannot be removed. Checked: what is at
    the autostart path, the trusted entry, whether the helper counts as ready (for the login
    notice), the lines that must and must not be printed, and the error lines. The second run
    never reports a change."""
    if os.geteuid() == 0:
        print('PASS test_entry_edge_rows (skipped: root ignores folder permissions)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    closed = []
    trusted_with = f"['mate-panel', '{ENTRY}']"
    trusted_without = "['mate-panel']"

    def autostart_folder(run):
        os.makedirs(run.autostart_path())

    def autostart_mode000(run):
        _write_autostart(run)
        os.chmod(run.autostart_path(), 0o000)
        closed.append(run.autostart_path())

    def autostart_dangling(run):
        os.symlink(os.path.join(run.work_dir, 'nonexistent'), run.autostart_path())

    def autostart_other(run):
        with open(run.autostart_path(), 'wb') as file:
            file.write(_autostart_entry_bytes() + b'Hidden=true\n')

    def both_entries_locked(run):
        _write_autostart(run)
        os.chmod(run.autostart_dir, 0o500)
        closed.append(run.autostart_dir)

    def nothing(run):
        pass

    timeout = 'its self-check did not finish within 30 seconds'
    not_run = ('not-run', 'its self-check could not be run: [Errno 13] Permission denied')
    log_out = 'log out and back in'
    no_start = 'Polo will not start the helper at login until'
    rows = [
        # name, prepare, trusted before, route, answer, check results (first, second run),
        #   autostart afterwards, trusted afterwards, ready, lines printed, lines not printed, errors
        ('folder-yes', autostart_folder, trusted_without, 'install', 'yes', ('', ''),
            'folder', True, False, ['Added', "is not usable: it is not a regular file"],
            [log_out, no_start], ['Polo will not start the helper at login without it']),
        ('mode000-yes', autostart_mode000, trusted_without, 'install', 'yes', ('', ''),
            'ours', True, True, ['Installed autostart entry', 'Added', log_out], [no_start], []),
        ('dangling-yes', autostart_dangling, trusted_without, 'install', 'yes', ('', ''),
            'ours', True, True, ['Installed autostart entry', 'Added', log_out], [no_start], []),
        ('other-content-yes', autostart_other, trusted_with, 'install', 'yes', ('', ''),
            'ours', True, True, ['Installed autostart entry', log_out], [no_start, 'Added'], []),
        ('other-content-tweaks', autostart_other, trusted_without, 'apply-tweaks', 'not-asked', ('', ''),
            'other', True, False,
            ['Added', no_start, "(now not usable (its content is not the entry Toshy installs))"],
            [log_out, 'Installed autostart entry'], []),
        ('no-admin-no', nothing, trusted_without, 'install', 'no-admin-no', ('', ''),
            'absent', False, False, ['is current and passed its check', 'No change for this user'],
            ['Added', no_start], []),
        ('folder-against', autostart_folder, trusted_with,
            'apply-tweaks', 'not-asked', (_CHECK_RESULTS['check-fails'], _CHECK_RESULTS['check-fails']), 'folder', False, False,
            ["Removed 'toshy-window-info' from", 'Polo no longer trusts the helper for this user.',
             "is not Toshy's autostart entry (it is not a regular file)", 'keeps running until this user logs out'],
            ['Polo still starts', 'Polo no longer starts'], ['Could not remove the autostart entry']),
        ('locked-removal', both_entries_locked, trusted_with, 'apply-tweaks', 'not-asked',
            (_CHECK_RESULTS['check-fails'], _CHECK_RESULTS['check-fails']),
            'ours', False, False,
            ["Removed 'toshy-window-info' from", 'Polo no longer trusts the helper for this user.',
             'Polo still starts the helper at login for this user'],
            ['Polo no longer starts', 'To install a current helper'], ['Could not remove the autostart entry']),
    ]
    for route in ['apply-tweaks', 'install-user-files', 'nix-install']:
        for check_name, first_check in [('timeout', timeout), ('not-run', not_run)]:
            rows.append((f'{check_name}-{route}-both', _write_autostart, trusted_with, route, 'not-asked',
                         (first_check, ''), 'ours', True, False,
                         ['cannot be judged', 'No change for this user'], ['Removed', 'Polo no longer'], []))
            rows.append((f'{check_name}-{route}-none', nothing, trusted_without, route, 'not-asked',
                         (first_check, ''), 'absent', False, False,
                         ['cannot be judged', 'No change for this user'], ['Added', 'Removed'], []))
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        for (name, prepare, trusted_before, route, answer, checks, autostart_after, trusted_after,
                ready, printed_lines, absent_lines, error_fragments) in rows:
            run = _CommandRun(os.path.join(work_dir, name), trusted_text=trusted_before)
            shutil.copytree(base.prefix, run.prefix, symlinks=True)
            os.makedirs(run.autostart_dir)
            if route in ('install-user-files', 'nix-install'):
                shutil.rmtree(run.venv_path)
                run.venv_good = False
            prepare(run)
            run.check_result = checks[0]
            run.run(route, answer)
            text = run.messages.printed.buffer.getvalue().decode('utf-8')
            assert _autostart_kind(run) == autostart_after, (name, _autostart_kind(run), text)
            assert (ENTRY in _items(run.gsettings.current_text)) == trusted_after, (name, text)
            assert bool(run.cnfg.polo_helper_ready) == ready, (name, run.cnfg.polo_helper_ready, text)
            for line in printed_lines:
                assert line in text, (name, line, text)
            for line in absent_lines:
                assert line not in text, (name, line, text)
            assert len(run.messages.errors) == len(error_fragments) and all(
                fragment in error for fragment, error in zip(error_fragments, run.messages.errors)), \
                (name, run.messages.errors)
            assert not os.path.lexists(run.autostart_path() + '.tmp'), name

            # Second run: for the check rows the check now passes, which judges the helper
            # current; nothing that the first run left in place is changed back
            run.check_result = checks[1]
            run.run(route, answer)
            text = run.messages.printed.buffer.getvalue().decode('utf-8')
            if name.startswith(('timeout-', 'not-run-')) and name.endswith('-none'):
                assert 'Added' in text and no_start in text, (name, text)     # trust follows the passing check
            else:
                assert not any(line in text for line in _CHANGE_LINES.values()), (name, 'second run', text)
                assert 'Polo no longer' not in text, (name, 'second run', text)
                assert _autostart_kind(run) == autostart_after, (name, 'second run')
                assert (ENTRY in _items(run.gsettings.current_text)) == trusted_after, (name, 'second run')
    finally:
        for path in closed:
            os.chmod(path, 0o700)
        shutil.rmtree(work_dir)
    print('PASS test_entry_edge_rows')
    return True


def _write_autostart(run):
    with open(run.autostart_path(), 'wb') as file:
        file.write(_autostart_entry_bytes())


def test_planted_file_in_writable_site():
    """A site folder others can write, with an unreadable file planted in it by whoever can write
    there: the writable folder is reported (the planted file cannot hide it), both entries are
    removed, and a second run changes nothing. An install with a yes replaces the tree without
    reading it (the ownership walk comes first), which removes the planted file, and then sets
    both entries (the reviewer's container run, step 7, skipped there before the walk came
    first)."""
    if os.geteuid() == 0:
        print('PASS test_planted_file_in_writable_site (skipped: root can read any file)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['mate-panel', '{ENTRY}']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        os.makedirs(run.autostart_dir)
        _write_autostart(run)
        os.chmod(run.paths()['site_dir'], 0o777)
        _write_file(os.path.join(run.paths()['site_dir'], 'planted.py'), 'planted = 1\n', 0o000)
        run.run('apply-tweaks', 'not-asked')
        text = run.messages.text()
        assert "site' is writable by group or others (mode 0o777)" in text, text
        assert run.entries() == (False, False) and run.check_calls == 0, text
        run.run('apply-tweaks', 'not-asked')
        text = run.messages.text()
        assert 'No change for this user' in text and run.entries() == (False, False), text
        run.run('install', 'yes')
        text = run.messages.text()
        assert 'Could not read' not in text, text
        assert 'The installed helper differs from this version:' in text, text
        assert "site' is writable by group or others (mode 0o777)" in text, text
        assert not os.path.lexists(os.path.join(run.paths()['site_dir'], 'planted.py')), text
        assert 'is current and passed its check' in text and run.entries() == (True, True), text
    finally:
        os.system(f"chmod -R u+rwx '{work_dir}' 2>/dev/null")
        shutil.rmtree(work_dir)
    print('PASS test_planted_file_in_writable_site')
    return True


@contextlib.contextmanager
def _time_limit(seconds, what):
    """Fail instead of hanging: a read that blocks (on a named pipe, say) is interrupted by
    SIGALRM after 'seconds' and raises AssertionError naming 'what'."""
    def on_alarm(signum, frame):
        raise AssertionError(f'{what}: did not finish within {seconds} seconds (a read blocked?)')
    saved_handler = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, saved_handler)


def _make_special_file(path, kind):
    """A named pipe ('fifo') or a Unix socket file ('socket') at 'path'. Device nodes cannot be
    made without root; the walk and the read treat every type that is not a folder or a regular
    file alike."""
    if kind == 'fifo':
        os.mkfifo(path)
        return
    saved_cwd = os.getcwd()
    unix_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        # Bound by its name from its own folder: a socket path has a short length limit
        os.chdir(os.path.dirname(path))
        unix_socket.bind(os.path.basename(path))
    finally:
        os.chdir(saved_cwd)
        unix_socket.close()


_SPECIAL_DESC = {'fifo': 'a named pipe (FIFO)', 'socket': 'a socket'}


def _guard_installed_reads(run):
    """Stand in for polo_build_manifest(): record a read of the installed tree while the real
    ownership walk (with the run's owners) finds a problem in it. Returns the list of records."""
    real_build_manifest = installer.polo_build_manifest
    real_walk = installer.polo_tree_ownership_problems
    unsafe_reads = []

    def guarded_build_manifest(prefix):
        if prefix == run.prefix:
            paths = run.paths()
            problems = real_walk([paths['libexec_dir'], paths['lib_dir']], read_errors=[])
            if problems:
                unsafe_reads.append(problems)
        return real_build_manifest(prefix)
    run.extra_replacements['polo_build_manifest'] = guarded_build_manifest
    return unsafe_reads


def test_special_files_in_tree():
    """A named pipe or a socket in the installed tree, at the top of a folder under a name the
    helper's layout does not know, at the top under a name it knows ('site' itself), or deeper
    down, owned by this user or (stood in) by root: the installed tree is never read while a
    problem is found in it, and nothing blocks (each run has a hard time limit). Under an unknown
    name at the top, every route names the folder and that name (the installer deletes only
    what it recognises as the helper's), the advice is for an administrator, the file stays and
    both entries are removed. Otherwise the ownership walk names it with its type before any
    content is read; the routes that do not install remove both entries, and an install with a
    yes replaces the tree without reading it and sets both entries."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        case_num = 0
        for kind in ['fifo', 'socket']:
            for place in ['top', 'known', 'deep']:
                for owner in ['root', 'user']:
                    for route, answer in [('install', 'yes'), ('install', 'declined'), ('install', 'no-admin'),
                                          ('apply-tweaks', 'not-asked'), ('install-user-files', 'not-asked')]:
                        case_num += 1
                        row = (kind, place, owner, route, answer)
                        run = _CommandRun(os.path.join(work_dir, f'case-{case_num}'),
                                          trusted_text=f"['mate-panel', '{ENTRY}']")
                        shutil.copytree(base.prefix, run.prefix, symlinks=True)
                        os.makedirs(run.autostart_dir)
                        _write_autostart(run)
                        paths = run.paths()
                        special_path = {'top': os.path.join(paths['libexec_dir'], f'zz_top_{kind}'),
                                        'known': paths['site_dir'],
                                        'deep': os.path.join(paths['site_dir'], 'pywayland', f'zz_deep_{kind}.py')}[place]
                        if place == 'known':
                            shutil.rmtree(special_path)
                        _make_special_file(special_path, kind)
                        if owner == 'user':
                            special_stat = os.lstat(special_path)
                            run.foreign_inodes[(special_stat.st_dev, special_stat.st_ino)] = \
                                (os.getuid(), os.getgid())
                        unsafe_reads = _guard_installed_reads(run)
                        with _time_limit(60, row):
                            run.run(route, answer)
                        text = run.messages.text()
                        assert unsafe_reads == [], (row, unsafe_reads)
                        if place == 'top':
                            assert (f"'{paths['libexec_dir']}' holds 'zz_top_{kind}', which is not a "
                                    "name of the helper's layout") in text, (row, text)
                            assert (f"An administrator must first move or remove '{special_path}' by "
                                    "hand") in text, (row, text)
                            assert 'Run the installer again' not in text, (row, text)
                            assert 'To install a current helper' not in text, (row, text)
                            assert os.path.lexists(special_path), (row, text)
                            assert run.entries() == (False, False) and run.check_calls == 0, (row, text)
                            continue
                        walk_reason = f"'{special_path}' is {_SPECIAL_DESC[kind]}, not a file or folder"
                        assert walk_reason in text, (row, text)
                        assert 'when its content is read' not in text, (row, text)
                        assert unsafe_reads == [], (row, unsafe_reads)
                        if (route, answer) == ('install', 'yes'):
                            assert 'The installed helper differs from this version:' in text, (row, text)
                            assert stat.S_ISDIR(os.lstat(special_path).st_mode) if place == 'known' \
                                else not os.path.lexists(special_path), (row, text)
                            assert 'is current and passed its check' in text, (row, text)
                            assert run.entries() == (True, True), (row, text)
                        else:
                            assert f"is not trusted: {walk_reason}" in text, (row, text)
                            assert run.entries() == (False, False) and run.check_calls == 0, (row, text)
                            assert os.path.lexists(special_path), (row, text)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_special_files_in_tree')
    return True


def test_special_file_swapped_after_walk():
    """The manifest read itself refuses what is not a regular file, so a file swapped for a named
    pipe or a socket after the ownership walk cannot make it block: polo_file_entry() and the
    first-line read raise PoloTreeProblem naming the type, a symbolic link is not followed, and a
    file past the size limits is not read. With the walk stood in as passing (the swap came after
    it), the status is against and an install with a yes replaces the tree."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        regular_path = os.path.join(work_dir, 'regular.py')
        _write_file(regular_path, 'value = 1\n')
        assert installer.polo_file_entry(regular_path)[0] == 'file'
        link_path = os.path.join(work_dir, 'link.py')
        os.symlink(regular_path, link_path)
        for kind, path in [('fifo', os.path.join(work_dir, 'swapped_fifo.py')),
                           ('socket', os.path.join(work_dir, 'swapped_socket.py')),
                           ('link', link_path)]:
            if kind != 'link':
                _make_special_file(path, kind)
            type_desc = _SPECIAL_DESC.get(kind, 'a symbolic link')
            for read_name, read_fn in [('entry', installer.polo_file_entry),
                                       ('first line', installer.polo_shebang_interpreter)]:
                # The first-line read checks owners first: its folder stands in as root's
                saved_os = installer.os
                installer.os = _RootOwnedOs()
                try:
                    with _time_limit(10, (kind, read_name)):
                        read_fn(path)
                except installer.PoloTreeProblem as tree_problem:
                    assert str(tree_problem) == (f"'{path}' is {type_desc}, not a regular file, "
                                                 "when its content is read"), (kind, read_name, tree_problem)
                else:
                    raise AssertionError(f'{kind}: the {read_name} read did not refuse {path!r}')
                finally:
                    installer.os = saved_os

        # The size limits: one file, and the files of both folders together
        layout_prefix = os.path.join(work_dir, 'layout')
        layout_paths = _make_layout(layout_prefix)
        big_path = os.path.join(layout_paths['site_dir'], 'big.py')
        _write_file(big_path, 'x' * 300 + '\n')
        with _StandIn(polo_manifest_file_limit=200):
            try:
                installer.polo_build_manifest(layout_prefix)
            except installer.PoloTreeProblem as tree_problem:
                assert f"'{big_path}' is larger than" in str(tree_problem), tree_problem
            else:
                raise AssertionError('a file past the per-file limit was read')
        total_size = sum(os.lstat(os.path.join(dir_path, name)).st_size
                         for root_dir in (layout_paths['libexec_dir'], layout_paths['lib_dir'])
                         for dir_path, _dirs, names in os.walk(root_dir) for name in names)
        with _StandIn(polo_manifest_total_limit=total_size):
            installer.polo_build_manifest(layout_prefix)        # exactly at the limit
        with _StandIn(polo_manifest_total_limit=total_size - 1):
            try:
                installer.polo_build_manifest(layout_prefix)
            except installer.PoloTreeProblem as tree_problem:
                assert "the helper's files add up to more than" in str(tree_problem), tree_problem
            else:
                raise AssertionError('files past the total limit were read')

        # The status and the install, with the walk stood in as having passed before the swap
        base = _install_base(os.path.join(work_dir, 'base'))
        for route, answer in [('apply-tweaks', 'not-asked'), ('install', 'yes')]:
            run = _CommandRun(os.path.join(work_dir, f'swap-{route}'), trusted_text=f"['mate-panel', '{ENTRY}']")
            shutil.copytree(base.prefix, run.prefix, symlinks=True)
            os.makedirs(run.autostart_dir)
            _write_autostart(run)
            swapped_path = os.path.join(run.paths()['site_dir'], 'pywayland', '__init__.py')
            os.remove(swapped_path)
            os.mkfifo(swapped_path)
            run.extra_replacements['polo_tree_ownership_problems'] = lambda root_dirs, read_errors=None: []
            with _time_limit(60, ('swap', route)):
                run.run(route, answer)
            text = run.messages.text()
            reason = f"'{swapped_path}' is a named pipe (FIFO), not a regular file, when its content is read"
            assert reason in text, (route, text)
            if route == 'install':
                assert 'The installed helper differs from this version:' in text, text
                assert os.path.isfile(swapped_path) and not os.path.islink(swapped_path), text
                assert 'is current and passed its check' in text and run.entries() == (True, True), text
            else:
                assert f"is not trusted: {reason}" in text, text
                assert run.entries() == (False, False) and run.check_calls == 0, text
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_special_file_swapped_after_walk')
    return True


def _nest_folders(top_dir, count, name='deeper'):
    """'count' folders nested in each other under 'top_dir'; returns the deepest one. Made by
    'mkdir -p': os.makedirs() recurses once per missing folder."""
    deepest = os.path.join(top_dir, *([name] * count))
    subprocess.run(['mkdir', '-p', '--', deepest], check=True)
    return deepest


def _fill_entries(parent_dir, count):
    """Add exactly 'count' entries under 'parent_dir': folders of at most 997 files each (so no
    folder nears the per-folder limit), counting each folder as an entry too."""
    folder_num = 0
    while count > 0:
        folder = os.path.join(parent_dir, f'zz_fill_{folder_num:03d}')
        os.mkdir(folder)
        count -= 1
        for file_num in range(min(count, 997)):
            open(os.path.join(folder, f'f{file_num}'), 'w').close()
        count -= min(count, 997)
        folder_num += 1


def _entries_below(root_dirs):
    return sum(len(dir_names) + len(file_names) for root_dir in root_dirs
               for _dir_path, dir_names, file_names in os.walk(root_dir))


def _remove_tree(path):
    """Remove a test tree that may be nested deeper than shutil.rmtree() can recurse."""
    subprocess.run(['chmod', '-R', 'u+rwx', path], stderr=subprocess.DEVNULL)
    subprocess.run(['rm', '-rf', path], check=True)


def test_walk_limits():
    """Each limit of polo_walk_tree(), at the limit and one past it, with the real limits: the
    depth of folders below a top folder, the entries in one folder, the entries in all and the
    bytes of a path below a top folder. Past a limit the walk raises PoloTreeProblem naming the
    path and the limit; at the limit it walks the whole tree. A tree 1,100 folders deep (where
    os.walk() raises RecursionError before Python 3.12) is refused without an error. Each walk
    has a hard time limit."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        def walk_all(root_dir):
            return sum(1 for _ in installer.polo_walk_tree(root_dir))

        def expect_refusal(root_dir, fragment, what):
            with _time_limit(60, what):
                try:
                    walk_all(root_dir)
                except installer.PoloTreeProblem as tree_problem:
                    assert fragment in str(tree_problem), (what, tree_problem)
                    return str(tree_problem)
            raise AssertionError(f'{what}: the walk did not stop')

        depth_limit = installer.polo_walk_depth_limit
        folder_limit = installer.polo_walk_folder_entries_limit
        total_limit = installer.polo_walk_total_entries_limit
        path_limit = installer.polo_walk_path_bytes_limit

        # Depth: folders nested 'depth_limit' deep pass, one more is refused at the deepest one
        at_root = os.path.join(work_dir, 'depth-at')
        _nest_folders(at_root, depth_limit)
        with _time_limit(60, 'depth at the limit'):
            assert walk_all(at_root) == depth_limit + 1
        past_root = os.path.join(work_dir, 'depth-past')
        past_deepest = _nest_folders(past_root, depth_limit + 1)
        reason = expect_refusal(past_root, f'is nested more than {depth_limit} folders deep', 'depth past')
        assert reason.startswith(f"'{past_deepest}'"), reason

        # Entries in one folder
        at_root = os.path.join(work_dir, 'folder-at')
        os.makedirs(at_root)
        for file_num in range(folder_limit):
            open(os.path.join(at_root, f'f{file_num}'), 'w').close()
        with _time_limit(60, 'folder at the limit'):
            assert walk_all(at_root) == folder_limit + 1
        open(os.path.join(at_root, 'one-more'), 'w').close()
        reason = expect_refusal(at_root, f'holds more than {folder_limit} entries', 'folder past')
        assert reason.startswith(f"'{at_root}'"), reason

        # Entries in all, in folders below the per-folder limit
        at_root = os.path.join(work_dir, 'total-at')
        os.makedirs(at_root)
        _fill_entries(at_root, total_limit)
        assert _entries_below([at_root]) == total_limit
        with _time_limit(60, 'total at the limit'):
            assert walk_all(at_root) == total_limit + 1
        os.mkdir(os.path.join(at_root, 'zz_one_more'))
        expect_refusal(at_root, f'hold more than {total_limit} entries', 'total past')

        # Bytes of a path below the top folder: '/' + 255 + '/' + 255 is exactly the limit
        at_root = os.path.join(work_dir, 'path-at')
        os.makedirs(os.path.join(at_root, 'a' * 255))
        open(os.path.join(at_root, 'a' * 255, 'b' * (path_limit - 257)), 'w').close()
        with _time_limit(60, 'path at the limit'):
            assert walk_all(at_root) == 3
        past_root = os.path.join(work_dir, 'path-past')
        # '/' + 255 + '/' + 254 + '/' + 1 is one byte past it
        os.makedirs(os.path.join(past_root, 'a' * 255, 'b' * (path_limit - 258)))
        open(os.path.join(past_root, 'a' * 255, 'b' * (path_limit - 258), 'c'), 'w').close()
        expect_refusal(past_root, f'is longer than {path_limit} bytes below', 'path past')

        # The same limits hold for the ownership walk (a problem, the walk ends) and the manifest
        deep_root = os.path.join(work_dir, 'deep-1100')
        _nest_folders(deep_root, 1100, name='d')
        expect_refusal(deep_root, f'is nested more than {depth_limit} folders deep', 'deep 1100')
        # With the depth and path limits lifted, the walk still goes through all 1100 folders
        # without recursing (os.walk() raises RecursionError here before Python 3.12)
        with _StandIn(polo_walk_depth_limit=5000, polo_walk_path_bytes_limit=10000), \
                _time_limit(60, 'walk over 1100 folders without the limits'):
            assert walk_all(deep_root) == 1101
        with _time_limit(60, 'ownership walk over 1100 folders'), _StandIn(os=_RootOwnedOs()):
            problems = installer.polo_tree_ownership_problems([deep_root])
        assert len(problems) == 1 and f'nested more than {depth_limit} folders deep' in problems[0], problems
        with _time_limit(60, 'manifest over 1100 folders'):
            try:
                installer.polo_tree_manifest(deep_root, 'deep')
            except installer.PoloTreeProblem as tree_problem:
                assert f'nested more than {depth_limit} folders deep' in str(tree_problem), tree_problem
            else:
                raise AssertionError('the manifest walked 1100 folders deep')
    finally:
        _remove_tree(work_dir)
    print('PASS test_walk_limits')
    return True


def test_trees_past_walk_limits_on_every_route():
    """A helper whose site folder is past one of the walk limits (or at it): at a limit the
    helper is current; one past it (and a tree 1,100 folders deep) the status is against with
    the reason naming the limit, and every route removes both entries: an install with a yes
    stops before elevation (the elevated step would refuse such a tree; its own refusal is
    tested in the elevated step's tests) and gives the administrator's advice once. Nothing in
    the installer reads the installed tree while the walk finds a problem in it, and each run
    has a hard time limit."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        depth_limit = installer.polo_walk_depth_limit
        folder_limit = installer.polo_walk_folder_entries_limit
        total_limit = installer.polo_walk_total_entries_limit
        path_limit = installer.polo_walk_path_bytes_limit

        def plant_depth(run, extra):
            # 'site' is one folder below the top folder
            _nest_folders(run.paths()['site_dir'], depth_limit - 1 + extra)

        def plant_folder(run, extra):
            folder = os.path.join(run.paths()['site_dir'], 'zz_many')
            os.mkdir(folder)
            for file_num in range(folder_limit + extra):
                open(os.path.join(folder, f'f{file_num}'), 'w').close()

        def plant_total(run, extra):
            paths = run.paths()
            _fill_entries(paths['site_dir'], total_limit + extra -
                          _entries_below([paths['libexec_dir'], paths['lib_dir']]))

        def plant_path(run, extra):
            # '/site' + '/' + 255 + '/' + name: the name's length sets the bytes below 'lib'
            folder = os.path.join(run.paths()['site_dir'], 'a' * 255)
            os.mkdir(folder)
            open(os.path.join(folder, 'b' * (path_limit - 262 + extra)), 'w').close()

        def plant_deep(run, extra):
            _nest_folders(run.paths()['site_dir'], 1100, name='d')

        plants = [('depth', plant_depth, f'nested more than {depth_limit} folders deep'),
                  ('folder-entries', plant_folder, f'holds more than {folder_limit} entries'),
                  ('total-entries', plant_total, f'hold more than {total_limit} entries'),
                  ('path-bytes', plant_path, f'is longer than {path_limit} bytes below'),
                  ('deep-1100', plant_deep, f'nested more than {depth_limit} folders deep')]
        routes = [('install', 'yes'), ('install', 'declined'), ('apply-tweaks', 'not-asked'),
                  ('install-user-files', 'not-asked'), ('nix-install', 'not-asked')]
        case_num = 0
        for plant_name, plant_fn, reason_part in plants:
            for extra in ([1] if plant_name == 'deep-1100' else [0, 1]):
                for route, answer in (routes if extra else [('apply-tweaks', 'not-asked')]):
                    case_num += 1
                    row = (plant_name, 'past' if extra else 'at', route, answer)
                    run = _CommandRun(os.path.join(work_dir, f'case-{case_num}'),
                                      trusted_text=f"['mate-panel', '{ENTRY}']")
                    shutil.copytree(base.prefix, run.prefix, symlinks=True)
                    os.makedirs(run.autostart_dir)
                    _write_autostart(run)
                    plant_fn(run, extra)
                    unsafe_reads = _guard_installed_reads(run)
                    step_calls = []
                    run.extra_replacements['polo_run_elevated_step'] = (
                        lambda cmd_lst, what: step_calls.append(what))
                    with _time_limit(120, row):
                        run.run(route, answer)
                    text = run.messages.text()
                    assert unsafe_reads == [], (row, unsafe_reads)
                    if not extra:
                        assert 'is current and passed its check' in text, (row, text)
                        assert run.entries() == (True, True), (row, text)
                    elif (route, answer) == ('install', 'yes'):
                        # A known refusal: stopped before elevation, the advice given once
                        assert step_calls == [], (row, step_calls)
                        assert 'needs elevated privileges' not in text, (row, text)
                        assert ('Not installing the helper: ' in text and 'the elevated step is not run'
                                in text and reason_part in text), (row, text)
                        assert 'is not trusted: ' in text and reason_part in text, (row, text)
                        assert text.count('An administrator must first') == 1, (row, text)
                        assert run.entries() == (False, False), (row, text)
                    else:
                        assert 'is not trusted: ' in text and reason_part in text, (row, text)
                        assert run.entries() == (False, False) and run.check_calls == 0, (row, text)
                    _remove_tree(run.work_dir)
    finally:
        _remove_tree(work_dir)
    print('PASS test_trees_past_walk_limits_on_every_route')
    return True


def test_stage_sources_are_walked_first():
    """Each folder or file the staging copies (from this Toshy folder or its venv) is walked
    first with the walk's limits: a symbolic link (which copytree() would follow), a named pipe,
    a tree nested past the depth limit and a file past the size limit are refused with
    PoloTreeProblem before anything of them is copied; the venv's real layout passes."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        src_dir = _make_helper_source(work_dir)
        _venv_path, venv_info = _make_venv(work_dir)
        site_items, problem = installer.polo_collect_site_items(venv_info, _venv_path)
        assert problem is None, problem
        installer.polo_stage_files(os.path.join(work_dir, 'stage-good'), src_dir, site_items, FAKE_INTERP)
        pkg_dir = next(path for path in site_items if path.endswith(os.sep + 'pywayland'))
        target_dir = os.path.join(work_dir, 'outside')
        os.makedirs(target_dir)
        cases = [('link', lambda: os.symlink(target_dir, os.path.join(pkg_dir, 'zz_link')),
                  lambda: os.remove(os.path.join(pkg_dir, 'zz_link')), 'is a symbolic link, which'),
                 ('fifo', lambda: os.mkfifo(os.path.join(pkg_dir, 'zz_fifo')),
                  lambda: os.remove(os.path.join(pkg_dir, 'zz_fifo')), 'is a named pipe (FIFO), which'),
                 ('deep', lambda: _nest_folders(pkg_dir, installer.polo_walk_depth_limit + 1, name='zz_d'),
                  lambda: _remove_tree(os.path.join(pkg_dir, 'zz_d')),
                  f'nested more than {installer.polo_walk_depth_limit} folders deep'),
                 ('big', lambda: _write_file(os.path.join(pkg_dir, 'zz_big.py'), 'x' * 300),
                  lambda: os.remove(os.path.join(pkg_dir, 'zz_big.py')), 'is larger than')]
        for case_name, plant, unplant, fragment in cases:
            plant()
            stage_dir = os.path.join(work_dir, f'stage-{case_name}')
            try:
                with _StandIn(polo_manifest_file_limit=200), _time_limit(30, case_name):
                    installer.polo_stage_files(stage_dir, src_dir, site_items, FAKE_INTERP)
            except installer.PoloTreeProblem as tree_problem:
                assert fragment in str(tree_problem), (case_name, tree_problem)
            else:
                raise AssertionError(f'{case_name}: the staging copied it')
            assert not os.path.lexists(os.path.join(stage_dir, 'lib', 'toshy-provider', 'site', 'pywayland')), \
                case_name
            unplant()

        # Depth and path bytes count from the top folder the source is copied into, so a source
        # at a limit stages and reads back, and one past it is refused at the source, naming it.
        # 'site/pywayland' is 2 folders and 15 bytes below the top folder.
        depth_limit = installer.polo_walk_depth_limit
        path_limit = installer.polo_walk_path_bytes_limit
        for case_name, extra, plant, fragment in [
                ('depth', 0, lambda extra: _nest_folders(pkg_dir, depth_limit - 2 + extra, name='zz_d'),
                 "folders deep below the helper's top folder once installed"),
                ('path', 0, lambda extra: _write_file(os.path.join(pkg_dir, 'a' * 255, 'b' * (path_limit - 272 + extra))),
                 f"is longer than {path_limit} bytes below the helper's top folder once installed")]:
            for extra in [0, 1]:
                plant(extra)
                stage_dir = os.path.join(work_dir, f'stage-{case_name}-{extra}')
                with _time_limit(30, (case_name, extra)):
                    try:
                        installer.polo_stage_files(stage_dir, src_dir, site_items, FAKE_INTERP)
                        installer.polo_build_manifest(stage_dir)
                    except installer.PoloTreeProblem as tree_problem:
                        assert extra == 1, (case_name, 'refused at the limit', tree_problem)
                        assert fragment in str(tree_problem), (case_name, tree_problem)
                        assert str(tree_problem).startswith(f"'{pkg_dir}"), (case_name, tree_problem)
                    else:
                        assert extra == 0, (case_name, 'one past the limit was staged')
                _remove_tree(os.path.join(pkg_dir, 'zz_d' if case_name == 'depth' else 'a' * 255))
    finally:
        _remove_tree(work_dir)
    print('PASS test_stage_sources_are_walked_first')
    return True


def test_failed_install_script_message():
    """When the elevated step fails, the message gives its exit status and the last lines of its
    own messages (escaped), not the program text; a refusal is printed as its own line, and a
    long line keeps its start and its end."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        run = _CommandRun(os.path.join(work_dir, 'run'))
        failing = os.path.join(work_dir, 'failing-elevation')
        with open(failing, 'w') as file:
            file.write('#!/bin/sh\n'
                       'for n in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do\n'
                       '    printf "line %s \\033\\n" "$n" >&2\n'
                       'done\n'
                       'exit 3\n')
        os.chmod(failing, 0o755)
        run.priv_elev_cmd = failing
        with _time_limit(60, 'failing script'):
            run.run('install', 'yes')
        text = run.messages.text()
        assert 'the elevated step exited with status 3, its last messages:' in text, text
        assert "'line 6 \\x1b'" in text and "'line 15 \\x1b'" in text, text
        assert "'line 5 \\x1b'" not in text, text
        assert 'def pin_top' not in text and 'CalledProcessError' not in text, text
        assert 'Skipping the install of the Polo window information helper' in text, text

        # A refusal: its own line, with the start and the end of a long one
        with open(failing, 'w') as file:
            file.write('#!/bin/sh\n'
                       'echo "a message before" >&2\n'
                       f'echo "refused: \'/start\'{"x" * 400} the reason at the end" >&2\n'
                       'exit 3\n')
        run = _CommandRun(os.path.join(work_dir, 'refusal'))
        run.priv_elev_cmd = failing
        with _time_limit(60, 'refusing step'):
            run.run('install', 'yes')
        text = run.messages.text()
        assert 'the elevated step refused to go on:' in text, text
        lines = [line for line in text.splitlines() if line.startswith('\t')]
        assert len(lines) == 1 and "'/start'" in lines[0] and ' ... ' in lines[0], lines
        assert 'the reason at the end' in lines[0], lines
        assert len(lines[0]) < installer.polo_script_msg_chars + 20, lines
        assert 'a message before' not in text, text
    finally:
        _remove_tree(work_dir)
    print('PASS test_failed_install_script_message')
    return True


def test_other_folder_renamed_into_place_before_the_check():
    """Another package's root-owned folder renamed into the place of the helper's lib folder
    before the install looks at it: the install refuses it before the elevated step (its entries
    are not names of the helper's layout), the folder keeps its data, the advice is for an
    administrator (also in the closing status, never a rerun), and both entries are removed."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['mate-panel', '{ENTRY}']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        os.makedirs(run.autostart_dir)
        _write_autostart(run)
        lib_dir = run.paths()['lib_dir']
        shutil.rmtree(lib_dir)
        _write_file(os.path.join(lib_dir, 'data.txt'), 'keepme\n')
        run.check_result = 'its self-check failed (exit status 1): no pywayland'
        with _time_limit(60, 'renamed folder'):
            run.run('install', 'yes')
        text = run.messages.text()
        assert "holds 'data.txt', which is not a name of the helper's layout" in text, text
        admin_line = (f"An administrator must first move or remove '{lib_dir}/data.txt' by hand: the "
                      "installer deletes only what it recognises as the helper's.")
        assert text.count(admin_line) == 1, text
        assert 'Installing the helper into' not in text, text
        assert 'Run the installer again' not in text and 'To install a current helper' not in text, text
        assert os.listdir(lib_dir) == ['data.txt'], os.listdir(lib_dir)
        with open(os.path.join(lib_dir, 'data.txt')) as file:
            assert file.read() == 'keepme\n'
        assert run.entries() == (False, False), text
    finally:
        _remove_tree(work_dir)
    print('PASS test_other_folder_renamed_into_place_before_the_check')
    return True


def test_top_replaced_while_the_installed_helper_is_read():
    """A top folder replaced (renamed aside, a copy put in its place) while the install reads
    the installed helper: the install's own check of the top folders' identities after the read
    stops it before the elevated step runs (nothing is elevated, the folder aside is untouched),
    and says to run the installer again."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['mate-panel', '{ENTRY}']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        os.makedirs(run.autostart_dir)
        _write_autostart(run)
        paths = run.paths()
        _change_protocol(paths)
        lib_dir = paths['lib_dir']
        real_manifest = installer.polo_build_manifest
        real_step = installer.polo_run_elevated_step
        swapped, step_calls = [], []

        def manifest_then_swap(root_dir):
            manifest = real_manifest(root_dir)
            if root_dir == run.prefix and not swapped:
                os.rename(lib_dir, lib_dir + '.aside')
                shutil.copytree(lib_dir + '.aside', lib_dir, symlinks=True)
                swapped.append(_snapshot_tree(lib_dir + '.aside'))
            return manifest

        def recording_step(cmd_lst, what):
            step_calls.append(what)
            return real_step(cmd_lst, what)
        run.extra_replacements.update(polo_build_manifest=manifest_then_swap,
                                      polo_run_elevated_step=recording_step)
        with _time_limit(60, 'top replaced while read'):
            run.run('install', 'yes')
        text = run.messages.text()
        assert swapped, text
        assert step_calls == [], (step_calls, text)
        assert 'it was replaced while the helper was being read' in text, text
        assert 'Run the installer again' in text, text
        assert _snapshot_tree(lib_dir + '.aside') == swapped[0]
    finally:
        _remove_tree(work_dir)
    print('PASS test_top_replaced_while_the_installed_helper_is_read')
    return True


def _snapshot_tree(root):
    """Path, type, mode and content of everything under 'root', not following links."""
    items = []
    for dir_path, dir_names, file_names in os.walk(root):
        for name in sorted(dir_names + file_names):
            path = os.path.join(dir_path, name)
            path_stat = os.lstat(path)
            content = b''
            if stat.S_ISREG(path_stat.st_mode):
                with open(path, 'rb') as file:
                    content = file.read()
            items.append((os.path.relpath(path, root), stat.S_IFMT(path_stat.st_mode),
                          stat.S_IMODE(path_stat.st_mode), path_stat.st_ino, content))
    return sorted(items)


def test_staging_folder_in_installer_tmp_dir():
    """The install stages the helper files in a new mode-700 folder inside the installer's
    temporary folder (polo_tmp_dir()), and removes it after the elevated step: when the step
    succeeds, when it fails, and when the run ends during the step through sys.exit(), as the
    installer's handlers for SIGINT, SIGQUIT and SIGTERM end it."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    real_step = installer.polo_run_elevated_step
    try:
        for case_name in ['succeeds', 'fails', 'signal']:
            run = _CommandRun(os.path.join(work_dir, case_name))
            seen = []

            def step_in_case(cmd_lst, what, case_name=case_name, run=run, seen=seen):
                stage_dir = cmd_lst[cmd_lst.index('install') + 2]
                stage_stat = os.lstat(stage_dir)
                seen.append((os.path.dirname(stage_dir), stat.S_IMODE(stage_stat.st_mode),
                             stage_stat.st_uid, os.path.basename(stage_dir)))
                if case_name == 'fails':
                    return False
                if case_name == 'signal':
                    raise SystemExit(1)
                return real_step(cmd_lst, what)
            run.extra_replacements['polo_run_elevated_step'] = step_in_case
            try:
                run.run('install', 'yes')
                assert case_name != 'signal', case_name
            except SystemExit:
                assert case_name == 'signal', case_name
            assert len(seen) == 1, (case_name, seen)
            parent, mode, uid, name = seen[0]
            assert parent == run.tmp_dir and mode == 0o700 and uid == os.getuid(), (case_name, seen)
            assert name.startswith('toshy-polo-stage-'), (case_name, seen)
            assert not [entry for entry in os.listdir(run.tmp_dir) if entry.startswith('toshy-polo-stage-')], \
                (case_name, os.listdir(run.tmp_dir))
            assert run.entries() == ((True, True) if case_name == 'succeeds' else (False, False)), case_name
    finally:
        _remove_tree(work_dir)
    print('PASS test_staging_folder_in_installer_tmp_dir')
    return True


def test_unknown_top_name():
    """polo_unknown_top_name(): a top folder holding all its layout's names, or none, or each
    alone, has no unknown name; one other name is found, also among 2,000 other entries after
    reading at most one entry more than the layout has names; a folder that cannot be listed
    gives None (the ownership walk reports it)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        for key in ('libexec_dir', 'lib_dir'):
            names = installer.polo_layout_top_names[key]
            top_dir = os.path.join(work_dir, key)
            os.mkdir(top_dir)
            assert installer.polo_unknown_top_name(top_dir, key) is None, key
            for name in names:
                os.mkdir(os.path.join(top_dir, name))
                assert installer.polo_unknown_top_name(top_dir, key) is None, (key, name)
            for name in names:
                os.rmdir(os.path.join(top_dir, name))
                assert installer.polo_unknown_top_name(top_dir, key) is None, (key, name)
            other_key = 'lib_dir' if key == 'libexec_dir' else 'libexec_dir'
            os.mkdir(os.path.join(top_dir, installer.polo_layout_top_names[other_key][0]))
            assert installer.polo_unknown_top_name(top_dir, key) == installer.polo_layout_top_names[other_key][0]
        many_dir = os.path.join(work_dir, 'many')
        os.mkdir(many_dir)
        for name in installer.polo_layout_top_names['lib_dir']:
            os.mkdir(os.path.join(many_dir, name))
        for file_num in range(2000):
            open(os.path.join(many_dir, f'other{file_num:04d}'), 'w').close()
        read_counts = []
        real_scandir = os.scandir

        class _CountingScandir:
            def __init__(self, path):
                self.inner = real_scandir(path)
                read_counts.append(0)

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                self.inner.close()

            def __iter__(self):
                for entry in self.inner:
                    read_counts[-1] += 1
                    yield entry
        counting_os = types.SimpleNamespace(scandir=_CountingScandir)
        with _StandIn(os=counting_os):
            found = installer.polo_unknown_top_name(many_dir, 'lib_dir')
        assert found.startswith('other'), found
        assert len(read_counts) == 1 and read_counts[0] <= len(installer.polo_layout_top_names['lib_dir']) + 1, read_counts
        os.chmod(many_dir, 0)
        try:
            if os.geteuid() != 0:
                assert installer.polo_unknown_top_name(many_dir, 'lib_dir') is None
        finally:
            os.chmod(many_dir, 0o755)
    finally:
        _remove_tree(work_dir)
    print('PASS test_unknown_top_name')
    return True


def test_advice_after_a_refused_step():
    """When the elevated step refuses what the status did not see before it (an entry renamed in
    under a name that is not the helper's, here one that is not UTF-8; a tree past a walk limit;
    a top folder whose owner is not root), the install and the closing status give the
    administrator's advice for that case once (in the closing status, also on a later run with
    both entries already gone) and never suggest running the installer again; a
    refusal that a rerun can get past (the folder was replaced during the step) still suggests
    it. Every message goes to an ASCII-only stream, escaping as the output fence does
    (backslashreplace) and recording each character it had to escape: only the section
    headers' '\u00a7' may need it, so the other lines, paths and names included, are ASCII by
    themselves."""
    import codecs
    escaped_chars = set()

    def record_and_escape(encode_err):
        escaped_chars.update(encode_err.object[encode_err.start:encode_err.end])
        return codecs.backslashreplace_errors(encode_err)
    codecs.register_error('toshy_polo_test_record', record_and_escape)
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    real_step = installer.polo_run_elevated_step
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        for case_name in ['unknown-name', 'past-a-limit', 'owner', 'replaced']:
            run = _CommandRun(os.path.join(work_dir, case_name), trusted_text=f"['mate-panel', '{ENTRY}']")
            shutil.copytree(base.prefix, run.prefix, symlinks=True)
            os.makedirs(run.autostart_dir)
            _write_autostart(run)
            paths = run.paths()
            _change_protocol(paths)
            # Not empty, so the stand-in 'os' shares this dict and sees what the step adds later
            run.foreign_inodes[(-1, -1)] = (0, 0)
            lib_dir = paths['lib_dir']
            planted = os.path.join(lib_dir, 'otherpkg-\udcff-\u00e9')

            def stand_in_step(refusal):
                return [sys.executable, '-c', 'import sys; sys.stderr.write("refused: " + sys.argv[1] + "\\n"); '
                        'sys.exit(3)', refusal]

            def step_after_change(cmd_lst, what, case_name=case_name, lib_dir=lib_dir, planted=planted, run=run):
                if case_name == 'unknown-name':
                    os.mkdir(planted)
                elif case_name == 'past-a-limit':
                    many_dir = os.path.join(lib_dir, 'site', 'zz_many')
                    os.mkdir(many_dir)
                    for file_num in range(installer.polo_walk_folder_entries_limit + 1):
                        open(os.path.join(many_dir, f'file{file_num}'), 'w').close()
                elif case_name == 'owner':
                    lib_stat = os.lstat(lib_dir)
                    run.foreign_inodes[(lib_stat.st_dev, lib_stat.st_ino)] = (12345, 12345)
                    cmd_lst = stand_in_step(f"'{lib_dir}' is owned by uid 12345, not by root")
                else:
                    cmd_lst = stand_in_step(f"'{lib_dir}' is not the folder that was checked")
                return real_step(cmd_lst, what)
            run.extra_replacements['polo_run_elevated_step'] = step_after_change
            with _time_limit(60, case_name):
                run.run('install', 'yes', encoding='ascii', errors='toshy_polo_test_record')
            text = run.messages.text()
            assert 'the elevated step refused to go on:' in text, (case_name, text)
            if case_name == 'replaced':
                # The older helper stays in place and in use: the entries stay
                assert run.entries() == (True, True), (case_name, text)
                assert 'Run the installer again to update it.' in text, (case_name, text)
                assert 'Run the installer again. If this repeats' in text, (case_name, text)
                assert 'An administrator must first' not in text, (case_name, text)
                continue
            assert run.entries() == (False, False), (case_name, text)
            admin_fix = {
                'unknown-name': (f"move or remove {planted!a} by hand: the installer deletes only what it "
                                 "recognises as the helper's"),
                'past-a-limit': (f"remove '{lib_dir}' by hand: the installer does not remove a tree past "
                                 "the limits of its walk"),
                'owner': f"fix or remove '{lib_dir}' by hand: the installer refuses to replace it",
            }[case_name]
            assert text.count(f"An administrator must first {admin_fix}.") == 1, (case_name, text)
            assert 'Run the installer again' not in text, (case_name, text)
            assert 'To install a current helper' not in text, (case_name, text)
            # Once more with both entries already gone: the closing status still gives it, once
            run.run('apply-tweaks', 'not-asked', encoding='ascii', errors='toshy_polo_test_record')
            again_text = run.messages.text()
            assert 'No change for this user' in again_text, (case_name, again_text)
            assert again_text.count(f"An administrator must first {admin_fix}.") == 1, (case_name, again_text)
            if case_name == 'unknown-name':
                assert os.path.isdir(planted) and "holds 'otherpkg-\\udcff-\\xe9'" in text, text
        assert escaped_chars == {'\u00a7'}, escaped_chars
    finally:
        _remove_tree(work_dir)
    print('PASS test_advice_after_a_refused_step')
    return True


def test_reversed_outcome_broken_venv_keeps_current_helper():
    """With a broken venv, an install run (answer yes) keeps an older helper whose program and
    protocol modules match this version and whose check passes: it stays trusted and started.
    Before this design such a helper was withdrawn as one that could not be compared."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['{ENTRY}', 'mate-panel']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        _append(os.path.join(run.paths()['site_dir'], 'pywayland', '__init__.py'), '# older pywayland\n')
        os.makedirs(run.autostart_dir)
        with open(run.autostart_path(), 'wb') as file:
            file.write(_autostart_entry_bytes())
        run.venv_good = False
        run.run('install', 'yes')
        text = run.messages.text()
        assert 'Asking the venv Python' in text and 'is current and passed its check' in text, text
        assert run.entries() == (True, True) and 'No change for this user' in text, text
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_reversed_outcome_broken_venv_keeps_current_helper')
    return True


def test_missing_schema_is_a_note():
    """Without Polo's settings schema a current helper cannot be added to the trusted list: the
    step says so in a plain line (no error) and how to add it later."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'))
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        run.extra_replacements['polo_gsettings_schema_installed'] = lambda: False
        run.run('apply-tweaks', 'not-asked')
        text = run.messages.text()
        assert run.messages.errors == [] and 'is current and passed its check' in text, text
        assert "settings schema 'org.mate.polo.session' was not found" in text and 'apply-tweaks' in text, text
        assert 'No change for this user' in text and run.gsettings.commands == [], text
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_missing_schema_is_a_note')
    return True


def test_helper_step_choice():
    """The Polo step installs only when this command installs and the user agreed with admin
    rights; otherwise it judges the installed helper. Either way it sets the entries once, with
    the answer as the table reads it, and the tweaks step does not run it a second time. With no
    helper folder and no entry of ours it prints nothing."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        prefix = os.path.join(work_dir, 'prefix')
        os.makedirs(os.path.join(prefix, 'lib', 'toshy-provider'))
        for install_now, answer, expected_call in [
                (True, 'yes', 'install'), (True, 'no-admin', 'status'), (True, 'no-admin-yes', 'status'),
                (True, 'no-admin-no', 'status'), (True, 'declined', 'status'),
                (True, 'not-asked', 'status'), (False, 'yes', 'status'), (False, 'not-asked', 'status')]:
            calls = []
            wanted, unprivileged = _ANSWERS[answer]
            fake_cnfg = types.SimpleNamespace(polo_window_info_wanted=wanted, unprivileged_user=unprivileged,
                                              polo_entries_reconciled=False, separator='-' * 20,
                                              barebones_config=True)
            with _StandIn(cnfg=fake_cnfg, polo_install_paths=lambda prefix=prefix: _real_paths_fn(prefix),
                          autostart_dir_path=os.path.join(work_dir, 'autostart'),
                          polo_trusted_entry_state=lambda: (False, ''),
                          install_polo_window_info=lambda: calls.append('install') or ('current', ''),
                          polo_helper_status=lambda paths=None, src_dir=None: calls.append('status') or ('absent', ''),
                          polo_reconcile_entries=lambda status, answer, offered: calls.append(
                              ('reconcile', status[0], answer, offered))), \
                    contextlib.redirect_stdout(io.StringIO()):
                installer.polo_helper_step(install_now=install_now, install_offered=install_now)
                installer.apply_desktop_tweaks()
            expected_state = 'current' if expected_call == 'install' else 'absent'
            assert calls == [expected_call, ('reconcile', expected_state, _ANSWER_KIND[answer], install_now)], \
                (install_now, answer, calls)
            assert fake_cnfg.polo_entries_reconciled is True

        # Nothing of ours anywhere: no output and no reconcile
        calls = []
        fake_cnfg = types.SimpleNamespace(polo_window_info_wanted=None, unprivileged_user=False,
                                          polo_entries_reconciled=False, separator='-' * 20)
        printed = io.StringIO()
        with _StandIn(cnfg=fake_cnfg,
                      polo_install_paths=lambda prefix=os.path.join(work_dir, 'empty'): _real_paths_fn(prefix),
                      autostart_dir_path=os.path.join(work_dir, 'autostart'),
                      polo_trusted_entry_state=lambda: (False, ''),
                      polo_reconcile_entries=lambda *args: calls.append('reconcile')), \
                contextlib.redirect_stdout(printed):
            installer.polo_helper_step(install_now=False, install_offered=True)
        assert calls == [] and printed.getvalue() == '', (calls, printed.getvalue())
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_helper_step_choice')
    return True


def test_unreadable_installed_file_in_install_run():
    """An installed file the installer cannot read ends the install with a message naming it,
    without an exception that stops the whole installer and without replacing anything; the
    status names the same file and is against (what this user cannot read, Polo cannot run for
    this user), so the user's entries are removed."""
    if os.geteuid() == 0:
        print('PASS test_unreadable_installed_file_in_install_run (skipped: root can read any file)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    closed_path = None
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['{ENTRY}', 'mate-panel']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        closed_path = os.path.join(run.paths()['site_dir'], 'pywayland', '__init__.py')
        os.chmod(closed_path, 0o000)
        os.makedirs(run.autostart_dir)
        with open(run.autostart_path(), 'wb') as file:
            file.write(_autostart_entry_bytes())
        run.run('install', 'yes')
        text = run.messages.text()
        assert f"Could not read the installed helper: '{closed_path}'" in text, text
        assert f"this user cannot read '{closed_path}', so the helper cannot be loaded" in text, text
        assert run.entries() == (False, False) and run.check_calls == 0, text
        # The advice is that an administrator fixes the permissions first, not to run the install
        assert f"An administrator must first make '{closed_path}' readable for this user" in text, text
        assert 'To install a current helper' not in text, text
        assert 'This command does not install the Polo helper' not in text, text
        # The same on the routes that do not install
        for route, answer in [('apply-tweaks', 'not-asked'), ('install-user-files', 'not-asked')]:
            with open(run.autostart_path(), 'wb') as file:
                file.write(_autostart_entry_bytes())
            run.run(route, answer)
            text = run.messages.text()
            assert f"An administrator must first make '{closed_path}' readable for this user" in text, \
                (route, text)
            assert 'To install a current helper' not in text, (route, text)
            assert 'This command does not install the Polo helper' not in text, (route, text)
    finally:
        if closed_path:
            os.chmod(closed_path, 0o600)
        shutil.rmtree(work_dir)
    print('PASS test_unreadable_installed_file_in_install_run')
    return True


def test_vanished_file_in_install_run():
    """A file that disappears while the install reads the installed helper ends the install with
    a message that says so and to run it again, not to check permissions; the status is unknown
    with the same explanation, so the user's entries are left as they are."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        base = _install_base(os.path.join(work_dir, 'base'))
        run = _CommandRun(os.path.join(work_dir, 'run'), trusted_text=f"['{ENTRY}', 'mate-panel']")
        shutil.copytree(base.prefix, run.prefix, symlinks=True)
        os.makedirs(run.autostart_dir)
        _write_autostart(run)
        run.extra_replacements['polo_build_manifest'] = _raise_vanished
        run.run('install', 'yes')
        text = run.messages.text()
        assert "Could not read the installed helper: '/scratch/helper/gone.py'" in text, text
        assert 'A file disappeared while the installed helper was being read' in text, text
        assert 'Check the permissions' not in text, text
        assert "cannot be judged, so this user's entries for it are left as they are: a file disappeared " \
               "while the helper was being checked ('/scratch/helper/gone.py')" in text, text
        assert run.entries() == (True, True) and run.check_calls == 0, text
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_vanished_file_in_install_run')
    return True


def test_unlistable_folder_is_noticed():
    """A folder that cannot be listed (no read permission) under the helper's folders raises from
    the manifest and the ownership walk instead of being passed over, at the top and deeper
    down; a listable folder next to it does not."""
    if os.geteuid() == 0:
        print('PASS test_unlistable_folder_is_noticed (skipped: root can list any folder)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    closed_dirs = []
    try:
        for case_name, mode, rel_parts in [('deep', 0o300, ['site', 'pywayland']),
                                           ('middle', 0o100, ['site']),
                                           ('top', 0o000, [])]:
            prefix = os.path.join(work_dir, case_name)
            paths = _make_layout(prefix)
            _write_file(os.path.join(paths['site_dir'], 'cffi', '__init__.py'), '# cffi\n')
            closed_dir = os.path.join(paths['lib_dir'], *rel_parts)
            # Control: before the folder is closed, both walks finish without an error
            installer.polo_build_manifest(prefix)
            installer.polo_tree_ownership_problems([paths['libexec_dir'], paths['lib_dir']])
            os.chmod(closed_dir, mode)
            closed_dirs.append(closed_dir)
            for walk_name, walk_fn in [
                    ('manifest', lambda: installer.polo_build_manifest(prefix)),
                    ('ownership', lambda: installer.polo_tree_ownership_problems(
                        [paths['libexec_dir'], paths['lib_dir']]))]:
                try:
                    walk_fn()
                except OSError as walk_err:
                    assert walk_err.filename == closed_dir, (case_name, walk_name, walk_err)
                else:
                    raise AssertionError(f'{case_name}: the {walk_name} walk passed over {closed_dir!r}')
    finally:
        for path in reversed(closed_dirs):
            os.chmod(path, 0o700)
        shutil.rmtree(work_dir)
    print('PASS test_unlistable_folder_is_noticed')
    return True


def test_ownership_check_for_real():
    """The real ownership check: a file of another owner and a group-writable file are both
    named, a clean tree gives nothing."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        paths = _make_layout(os.path.join(work_dir, 'tree'))
        foreign_path = os.path.join(paths['site_dir'], 'pywayland', '__init__.py')
        writable_path = os.path.join(paths['libexec_dir'], 'protocols_scanner_0419', 'mate_appmenu_v1.py')
        root_dirs = [paths['libexec_dir'], paths['lib_dir']]
        with _StandIn(os=_RootOwnedOs()):
            assert installer.polo_tree_ownership_problems(root_dirs) == []
        os.chmod(writable_path, 0o664)
        with _StandIn(os=_RootOwnedOs({foreign_path: (4242, 0)})):
            problems = installer.polo_tree_ownership_problems(root_dirs)
        assert problems == [f"'{writable_path}' is writable by group or others (mode 0o664)",
                            f"'{foreign_path}' is owned by uid 4242, gid 0, not root:root"], problems
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_ownership_check_for_real')
    return True


def test_interpreter_file_problem_for_real():
    """The check of the interpreter on the installed helper's first line, with the real 'os':
    a user-owned file, a folder, a missing path; and one reported as root-owned that group or
    others can write."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        user_file = os.path.join(work_dir, 'python3')
        _write_file(user_file, '#!/bin/sh\n', 0o755)
        if os.geteuid() != 0:
            assert 'is not owned by root' in installer.polo_interpreter_file_problem(user_file)
        assert 'is not a regular file' in installer.polo_interpreter_file_problem(work_dir)
        missing = installer.polo_interpreter_file_problem(os.path.join(work_dir, 'missing'))
        assert 'cannot be read' in missing and 'No such file' in missing, missing

        class RootStatOs(_RootOwnedOs):
            def stat(self, path):
                fields = list(os.stat(path))
                fields[4], fields[5] = 0, 0
                return os.stat_result(fields)
        with _StandIn(os=RootStatOs()):
            assert installer.polo_interpreter_file_problem(user_file) is None
            os.chmod(user_file, 0o775)
            assert 'is writable by group or others' in installer.polo_interpreter_file_problem(user_file)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_interpreter_file_problem_for_real')
    return True


def test_messages_with_undecodable_path():
    """Paths with a byte that is not UTF-8 (here in the scratch folder that holds the prefix, the
    autostart folder and the venv) are printed escaped by the status and the entries' report, in
    a tweaks run and in an install run with a broken venv; the strictly encoding collector would
    raise otherwise."""
    if os.geteuid() == 0:
        print('PASS test_messages_with_undecodable_path (skipped: root can read any file)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    odd_dir = os.path.join(work_dir, 'caf\udce9-home')
    try:
        for route in ['apply-tweaks', 'install']:
            base = _CommandRun(os.path.join(odd_dir, route + '-base'))
            base.run('install', 'yes', strict=False)       # the install prints the prefix unescaped
            run = _CommandRun(os.path.join(odd_dir, route), trusted_text=f"['{ENTRY}']")
            shutil.copytree(base.prefix, run.prefix, symlinks=True)
            os.makedirs(run.autostart_dir)
            with open(run.autostart_path(), 'wb') as file:
                file.write(_autostart_entry_bytes())
            provider_stat = os.lstat(run.paths()['provider_path'])
            run.foreign_inodes[(provider_stat.st_dev, provider_stat.st_ino)] = (4242, 4242)
            if route == 'install':
                run.venv_good = False                   # the real query fails on the venv
                run.run('install', 'yes')
            else:
                run.run('apply-tweaks', 'not-asked')
            text = run.messages.text()
            assert 'caf\\udce9-home' in text and 'not root:root' in text, (route, text)
            assert run.entries() == (False, False), (route, text)
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_messages_with_undecodable_path')
    return True


def test_check_problem_runs_helper():
    """polo_check_problem() runs the helper's '--check' for real: a pass gives 'passed', a
    failure 'failed' with the exit status and the last output line (bytes that are not UTF-8
    escaped), a helper that runs too long, is missing or is not executable 'not-run' with a
    reason, and one line before it starts says what it waits for and how long at most."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        def check(script_bytes, mode=0o755, timeout=10):
            provider_path = os.path.join(work_dir, f'helper-{len(os.listdir(work_dir))}')
            if script_bytes is not None:
                with open(provider_path, 'wb') as file:
                    file.write(script_bytes)
                os.chmod(provider_path, mode)
            messages = _Messages()
            with _StandIn(polo_check_timeout=timeout), contextlib.redirect_stdout(messages.printed):
                problem = installer.polo_check_problem({'provider_path': provider_path})
            return problem, messages.text()

        passing, text = check(b'#!/bin/sh\necho "verdict: the provider can start"\nexit 0\n')
        assert passing == ('passed', '') and '--check' in text and 'at most 10 seconds' in text, (passing, text)
        failing, _text = check(b'#!/bin/sh\necho "pywayland: missing"\necho "verdict: cannot start"\nexit 1\n')
        assert failing == ('failed', 'its self-check failed (exit status 1): verdict: cannot start'), failing
        odd_bytes, _text = check(b'#!/bin/sh\nprintf "verdict: caf\\351\\n"\nexit 2\n')
        assert odd_bytes == ('failed', 'its self-check failed (exit status 2): verdict: caf\\xe9'), odd_bytes
        slow, text = check(b'#!/bin/sh\nexec sleep 5\n', timeout=1)
        assert slow == ('not-run', 'its self-check did not finish within 1 seconds') and 'at most 1 seconds' in text, slow
        missing, _text = check(None)
        assert missing[0] == 'not-run' and missing[1].startswith('its self-check could not be run: '), missing
        not_executable, _text = check(b'#!/bin/sh\nexit 0\n', mode=0o644)
        assert not_executable[0] == 'not-run' and \
            not_executable[1].startswith('its self-check could not be run: '), not_executable
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_check_problem_runs_helper')
    return True


def test_environment_override_distro():
    """The installer keeps the detected environment as it is, and '--override-distro'
    replaces only the distro ID, case-folded."""
    detected = installer.EnvironmentContext(
        DISTRO_NAME='opensuse tumbleweed', DISTRO_ID='opensuse-tumbleweed', DISTRO_VER='20261103',
        VARIANT_ID='none_detected', SESSION_TYPE='wayland', DESKTOP_ENV='hyprland',
        DE_MAJ_VER='no_logic_for_de', WINDOW_MGR='hyprland', distro_mjr_ver='20261103',
        distro_mnr_ver='no_mnr_ver')
    for override_distro, expected_id in [(None, 'opensuse-tumbleweed'), ('Fedora', 'fedora')]:
        fake_cnfg = types.SimpleNamespace(separator='-' * 20, init_system=None, prep_only=None,
                                          override_distro=override_distro)
        with _StandIn(cnfg=fake_cnfg, env_ctx=installer.env_ctx,
                      detect_environment=lambda: detected), \
                contextlib.redirect_stdout(io.StringIO()):
            installer.get_environment_info()
            env_ctx = installer.env_ctx
        expected = dict(detected.as_dict(), DISTRO_ID=expected_id)
        assert env_ctx.as_dict() == expected, (override_distro, env_ctx)
    print('PASS test_environment_override_distro')
    return True


def main() -> int:
    test_fns = [
        test_trusted_list_add_to_empty_forms,
        test_trusted_list_add_keeps_others_and_order,
        test_trusted_list_add_when_present_changes_nothing,
        test_trusted_list_remove_keeps_others_and_order,
        test_trusted_list_quotes_and_commas_round_trip,
        test_trusted_list_rejects_garbage,
        test_manifest_identical_layouts_match,
        test_manifest_changed_file_differs,
        test_manifest_changed_shebang_differs,
        test_manifest_extra_installed_file_differs,
        test_manifest_missing_install_differs,
        test_path_guard_refuses_unexpected_paths,
        test_autostart_entry_content,
        test_python_version_floor,
        test_state_file_path_rule,
        test_relogin_notice_decision,
        test_helper_live_rule,
        test_collect_site_items_layouts,
        test_stage_files_layout,
        test_install_script_as_user,
        test_resolve_base_interpreter,
        test_interpreter_problem,
        test_update_trusted_components,
        test_helper_trusted_reads_list,
        test_check_polo_window_info,
        test_helper_status_conditions,
        test_entries_follow_status_table,
        test_entry_edge_rows,
        test_planted_file_in_writable_site,
        test_special_files_in_tree,
        test_special_file_swapped_after_walk,
        test_walk_limits,
        test_trees_past_walk_limits_on_every_route,
        test_stage_sources_are_walked_first,
        test_failed_install_script_message,
        test_other_folder_renamed_into_place_before_the_check,
        test_top_replaced_while_the_installed_helper_is_read,
        test_staging_folder_in_installer_tmp_dir,
        test_unknown_top_name,
        test_advice_after_a_refused_step,
        test_reversed_outcome_broken_venv_keeps_current_helper,
        test_missing_schema_is_a_note,
        test_helper_step_choice,
        test_unreadable_installed_file_in_install_run,
        test_vanished_file_in_install_run,
        test_unlistable_folder_is_noticed,
        test_ownership_check_for_real,
        test_interpreter_file_problem_for_real,
        test_messages_with_undecodable_path,
        test_check_problem_runs_helper,
        test_environment_override_distro,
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
