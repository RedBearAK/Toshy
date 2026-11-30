#!/usr/bin/env python3
"""
tests/test_setup_polo_provider.py

Tests for the Polo window information helper steps in 'setup_toshy.py' that can run without
root, gsettings or a compositor: editing the GVariant text of Polo's trusted components list,
the manifest comparison that decides whether the installed helper must be replaced, the path
guard that refuses to install over or remove anything unexpected, the content of the
helper's autostart entry, and the decision to show the login notice when the helper starts
only at the next login.

'setup_toshy.py' is a script, but its install sequence runs only under "__main__", so it is
imported here as a module. Importing it still sanitizes PATH, overrides print() and installs
signal handlers; the test restores PATH and print() right after the import. The logger is
stubbed before the import, the same way the sibling test files do it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261129'

import os
import sys
import types
import shutil
import builtins
import tempfile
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

# At import the script may drop a marker file into XDG_RUNTIME_DIR; point that at a scratch
# folder, and put the environment and print() back afterwards.
_saved_environ = dict(os.environ)
_saved_print = builtins.print
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-polo-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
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
    # 'cnfg' exists only when the script runs as "__main__"; a stand-in holds what is read here
    installer.cnfg = types.SimpleNamespace(WINDOW_MGR=None, polo_helper_ready=None)
    saved = (installer.polo_helper_trusted, installer.polo_helper_live)
    try:
        for session_name in ['polo', 'marco', 'kwin']:
            for helper_ready in [True, False, None]:
                for helper_trusted in [True, False]:
                    for helper_live in [True, False]:
                        installer.cnfg.WINDOW_MGR = session_name
                        installer.cnfg.polo_helper_ready = helper_ready
                        installer.polo_helper_trusted = lambda answer=helper_trusted: answer
                        installer.polo_helper_live = lambda answer=helper_live: answer
                        expected = (session_name == 'polo' and helper_ready is True
                                    and helper_trusted and not helper_live)
                        case = (session_name, helper_ready, helper_trusted, helper_live)
                        assert installer.polo_helper_needs_relogin() == expected, case
    finally:
        installer.polo_helper_trusted, installer.polo_helper_live = saved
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
