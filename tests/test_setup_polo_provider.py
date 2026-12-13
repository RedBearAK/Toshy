#!/usr/bin/env python3
"""
tests/test_setup_polo_provider.py

Tests for the Polo window information helper steps in 'setup_toshy.py' that can run without
root, gsettings or a compositor: editing the GVariant text of Polo's trusted components list,
the manifest comparison that decides whether the installed helper must be replaced, the path
guard that refuses to install over or remove anything unexpected, the content of the
helper's autostart entry, the decision to show the login notice when the helper starts
only at the next login, collecting and staging the venv's packages (with and without
'cffi.libs'), the elevated install script run as a user against a scratch prefix with a
'chown' that does nothing, the choice and checks of the helper's interpreter, the trusted
list update with a fake gsettings, the up-front question with a fake input(), the
withdrawal of a helper that fails its check after the install, and an unreadable installed
file ending the Polo step with a message instead of an exception. One more test covers the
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
import sys
import stat
import types
import shutil
import builtins
import tempfile
import contextlib
import subprocess
import configparser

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
    entry_path = os.path.join(REPO_DIR, 'desktop', installer.polo_autostart_file_name)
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
        installer.__dict__.pop('cnfg', None)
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
            self.saved[name] = installer.__dict__.get(name, _MISSING)
            setattr(installer, name, value)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _MISSING:
                installer.__dict__.pop(name, None)
            else:
                setattr(installer, name, value)
        return False


class _Messages:
    """Collects what the installer prints and what it reports through error()."""

    def __init__(self):
        self.printed = io.StringIO()
        self.errors = []

    def error(self, message, *args, **kwargs):
        self.errors.append(str(message))

    def text(self):
        return self.printed.getvalue() + '\n'.join(self.errors)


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
    """A folder with a 'chown' that does nothing, so the install script can run as a user."""
    bin_dir = os.path.join(work_dir, 'fake-bin')
    _write_file(os.path.join(bin_dir, 'chown'), '#!/bin/sh\nexit 0\n', 0o755)
    return bin_dir


def test_install_script_as_user():
    """The elevated install script, run as this user against a scratch prefix with a 'chown'
    that does nothing: the result matches the staged layout, and files left by an older
    version are removed, in a fresh install and over an existing one."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    saved_path = os.environ.get('PATH', '')
    try:
        os.environ['PATH'] = _fake_chown_dir(work_dir) + os.pathsep + saved_path
        src_dir = _make_helper_source(work_dir)
        venv_path, venv_info = _make_venv(work_dir)
        items, _problem = installer.polo_collect_site_items(venv_info, venv_path)
        stage_dir = os.path.join(work_dir, 'stage')
        installer.polo_stage_files(stage_dir, src_dir, items, '/usr/bin/python3.13')
        prefix = os.path.join(work_dir, 'prefix')
        paths = installer.polo_install_paths(prefix)
        cmd_lst = ['sh', '-c', installer.polo_install_shell_script, 'sh', stage_dir, prefix]

        subprocess.run(cmd_lst, check=True, timeout=60)
        wanted = installer.polo_build_manifest(stage_dir)
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix)) == []

        # Leftovers of an older version, and a cache folder, are gone after the next install
        _write_file(os.path.join(paths['libexec_dir'], 'protocols_scanner_0418', 'old.py'), 'old\n')
        _write_file(os.path.join(paths['lib_dir'], 'stray-file'), 'stray\n')
        _write_file(os.path.join(paths['site_dir'], 'leftover', '__init__.py'), 'old\n')
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix))
        subprocess.run(cmd_lst, check=True, timeout=60)
        assert installer.polo_manifest_differences(wanted, installer.polo_build_manifest(prefix)) == []
        assert not os.path.exists(os.path.join(paths['lib_dir'], '.site.old'))
    finally:
        os.environ['PATH'] = saved_path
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
    fake, messages = run_case('not a list', add=True)
    assert fake.set_calls() == [] and 'Could not read' in messages.text()

    fake, messages = run_case(others, add=True, keep_writes=False)
    assert len(fake.set_calls()) == 1 and 'did not keep the change' in messages.text()
    print('PASS test_update_trusted_components')
    return True


class _ShutdownCalled(Exception):
    pass


def test_check_polo_window_info():
    """The up-front question: asked only on MATE with Polo running or installed, never for an
    unprivileged install, not again when pre-answered, and an invalid answer stops."""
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
        return fake_cnfg.polo_window_info_wanted, asked, stopped

    # Not relevant: no question, and a pre-answered 'yes' is dropped
    for desktop_env, window_mgr, polo_on_path in [('kde', 'polo', True), ('mate', 'marco', False)]:
        wanted, asked, _stopped = run_case(desktop_env, window_mgr, polo_on_path, pre_answer=True)
        assert wanted is None and asked == [], (desktop_env, window_mgr, polo_on_path)
    wanted, asked, _stopped = run_case('mate', 'polo', True, unprivileged=True, answer='y')
    assert wanted is False and asked == []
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


class _InstallRun:
    """Runs install_polo_window_info() and the Polo part of apply_desktop_tweaks() against a
    scratch prefix and autostart folder, as this user: the venv query and the interpreter checks
    are stood in for, the elevated step runs the real install script through 'env' with a
    'chown' that does nothing, and gsettings is a fake holding the trusted list."""

    def __init__(self, work_dir, trusted_text="['polo-shell-ui']", verify_result=True,
                 **extra_replacements):
        self.work_dir = work_dir
        self.prefix = os.path.join(work_dir, 'prefix')
        self.autostart_dir = os.path.join(work_dir, 'autostart')
        self.venv_path, self.venv_info = _make_venv(work_dir)
        self.gsettings = _FakeGsettings(trusted_text)
        self.messages = _Messages()
        self.verify_result = verify_result
        self.verify_calls = 0
        self.fake_bin = _fake_chown_dir(work_dir)
        self.extra_replacements = extra_replacements
        self.cnfg = types.SimpleNamespace(
            toshy_dir_path=REPO_DIR, venv_path=self.venv_path, priv_elev_cmd='env',
            separator='-' * 20, polo_window_info_wanted=True, polo_helper_ready=None,
            barebones_config=True, fancy_pants=None, tweak_applied=None)
        self.env_ctx = types.SimpleNamespace(DESKTOP_ENV='mate')

    def autostart_path(self):
        return os.path.join(self.autostart_dir, installer.polo_autostart_file_name)

    def fake_verify(self, paths):
        self.verify_calls += 1
        return self.verify_result

    def run(self, apply_tweaks=True):
        real_paths_fn = installer.polo_install_paths
        prefix = self.prefix
        replacements = dict(
            cnfg=self.cnfg,
            env_ctx=self.env_ctx,
            polo_install_prefix=prefix,
            polo_install_paths=lambda prefix=prefix: real_paths_fn(prefix),
            polo_existing_paths_problem=lambda paths, prefix=prefix: None,
            polo_query_venv=lambda venv_python: self.venv_info,
            polo_resolve_base_interpreter=lambda venv_path, venv_info: '/usr/bin/python3.13',
            polo_interpreter_problem=lambda interp_path, version_str: None,
            polo_verify_installed=self.fake_verify,
            polo_signal_running_provider=lambda provider_path, after_msg: None,
            call_attn_to_pwd_prompt_if_needed=lambda: None,
            autostart_dir_path=self.autostart_dir,
            polo_gsettings_schema_installed=lambda: True,
            subprocess=self.gsettings,
            error=self.messages.error,
        )
        replacements.update(self.extra_replacements)
        saved_path = os.environ.get('PATH', '')
        # The fake gsettings stands in for 'subprocess'; the install script needs the real one
        real_run = subprocess.run

        def run_command(cmd_lst, **kwargs):
            if cmd_lst[:1] == ['gsettings']:
                return _FakeGsettings.run(self.gsettings, cmd_lst, **kwargs)
            return real_run(cmd_lst, **kwargs)
        self.gsettings.run = run_command
        try:
            os.environ['PATH'] = self.fake_bin + os.pathsep + saved_path
            with _StandIn(**replacements), contextlib.redirect_stdout(self.messages.printed):
                installer.install_polo_window_info()
                if apply_tweaks:
                    installer.apply_desktop_tweaks()
                self.entry_wanted = installer.polo_trusted_entry_wanted()
        finally:
            os.environ['PATH'] = saved_path
        return self


def test_failed_verification_withdraws_helper():
    """A helper that fails its check after the install is not added to Polo's trusted list in
    the same run; an autostart entry and a trusted entry from an earlier install are removed;
    the installed files stay. A helper that passes gets both. A later run that finds the files
    up to date checks them again, and withdraws them again when the check still fails."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        passing = _InstallRun(os.path.join(work_dir, 'passing')).run()
        assert passing.verify_calls == 1
        assert passing.cnfg.polo_helper_ready is True and passing.entry_wanted
        assert os.path.isfile(passing.autostart_path())
        assert ENTRY in _items(passing.gsettings.current_text), passing.gsettings.current_text

        failing_dir = os.path.join(work_dir, 'failing')
        failing = _InstallRun(failing_dir, trusted_text=f"['polo-shell-ui', '{ENTRY}']",
                              verify_result=False)
        _write_file(failing.autostart_path(), '[Desktop Entry]\n')     # left by an earlier install
        failing.run()
        provider_path = installer.polo_install_paths(failing.prefix)['provider_path']
        assert os.path.isfile(provider_path), 'the installed files must stay for a repair'
        assert failing.cnfg.polo_window_info_wanted is False
        assert failing.cnfg.polo_helper_ready is None and not failing.entry_wanted
        assert not os.path.lexists(failing.autostart_path())
        assert _items(failing.gsettings.current_text) == ['polo-shell-ui'], failing.gsettings.current_text
        assert not any(ENTRY in cmd[-1] for cmd in failing.gsettings.set_calls()), \
            'the trusted entry was written back in the same run'
        text = failing.messages.text()
        assert 'did not pass verification' in text and 'turned off for this run' in text
        assert f"Removed autostart entry '{failing.autostart_path()}'" in text
        assert 'Run the installer again to repair them' in text

        # A rerun finds the same files in place (owners stood in for) and checks them again
        failing.cnfg.polo_window_info_wanted = True
        failing.extra_replacements = dict(polo_tree_ownership_problems=lambda root_dirs: [])
        failing.messages = _Messages()
        failing.run()
        text = failing.messages.text()
        assert 'is up to date' in text and failing.verify_calls == 2, text
        assert 'did not pass verification' in text and not failing.entry_wanted
        assert ENTRY not in _items(failing.gsettings.current_text)
        assert not os.path.lexists(failing.autostart_path())
    finally:
        shutil.rmtree(work_dir)
    print('PASS test_failed_verification_withdraws_helper')
    return True


def test_unreadable_installed_file_skips():
    """An installed file the installer cannot read ends the Polo step with an error that names
    it and the usual skip message, instead of an exception that stops the whole installer.
    The same holds for the comparison after staging and for the verification walk."""
    if os.geteuid() == 0:
        print('PASS test_unreadable_installed_file_skips (skipped: root can read any file)')
        return True
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    unreadable_paths = []
    try:
        install_run = _InstallRun(os.path.join(work_dir, 'unreadable'))
        paths = _make_layout(install_run.prefix)
        unreadable_path = os.path.join(paths['site_dir'], 'pywayland', '__init__.py')
        os.chmod(unreadable_path, 0o000)
        unreadable_paths.append(unreadable_path)
        install_run.run(apply_tweaks=False)
        text = install_run.messages.text()
        assert f"Could not read the installed helper: '{unreadable_path}'" in text, text
        assert 'Skipping Polo window information support' in text
        assert install_run.verify_calls == 0 and install_run.cnfg.polo_helper_ready is None
        assert not os.path.lexists(install_run.autostart_path())
        with open(os.path.join(paths['libexec_dir'], 'protocols_scanner_0419',
                               'mate_appmenu_v1.py')) as file:
            assert file.read() == 'PROTOCOL = 1\n', 'the installed files must not be replaced'

        def raise_permission_error(root_dirs):
            raise PermissionError(13, 'Permission denied', '/scratch/prefix/lib/toshy-provider/site')
        compare_run = _InstallRun(os.path.join(work_dir, 'compare'),
                                  polo_tree_ownership_problems=raise_permission_error)
        _make_layout(compare_run.prefix)
        compare_run.run(apply_tweaks=False)
        text = compare_run.messages.text()
        assert ("Could not compare the helper files: '/scratch/prefix/lib/toshy-provider/site': "
                "Permission denied") in text, text
        assert 'Skipping Polo window information support' in text and compare_run.verify_calls == 0

        # The verification walk: a folder that can be listed but not entered
        verify_prefix = os.path.join(work_dir, 'verify')
        verify_paths = _make_layout(verify_prefix)
        closed_dir = os.path.join(verify_paths['site_dir'], 'pywayland')
        os.chmod(closed_dir, 0o600)
        unreadable_paths.append(closed_dir)
        messages = _Messages()
        with _StandIn(error=messages.error), contextlib.redirect_stdout(messages.printed):
            verified = installer.polo_verify_installed(verify_paths)
        assert verified is False
        assert any('could not check the installed files' in line and closed_dir in line
                   for line in messages.errors), messages.errors
    finally:
        for path in unreadable_paths:
            os.chmod(path, 0o700)
        shutil.rmtree(work_dir)
    print('PASS test_unreadable_installed_file_skips')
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
        test_check_polo_window_info,
        test_failed_verification_withdraws_helper,
        test_unreadable_installed_file_skips,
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
