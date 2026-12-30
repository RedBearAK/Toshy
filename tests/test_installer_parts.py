#!/usr/bin/env python3
"""
tests/test_installer_parts.py

Tests for the seam between 'setup_toshy.py' and the modules split off from it into
'toshy_installer/' ('polo_helper.py', and 'cutefish_keyboard.py' for the first point):

- The seam is narrow in both directions. The installer uses only the names in the module's
  __all__, through the module, and uses all of them; the module never imports the installer,
  imports only the standard library and 'toshy_common.logger', and has no name left over that
  only the installer defines.
- Before the installer's set_up() call, using anything it hands over stops with an error that
  says so. After hand_over_to_polo_helper(), the module holds the installer's own objects, and
  after a new detection of the environment the new one.
- A stand-in set by a test reaches the file that reads the name (tests/installer_names.py).
- The folder is found next to 'setup_toshy.py' from any start folder, and a module of the same
  name in the start folder, or on PYTHONPATH, is not loaded. This starts a copy of the script's
  import lines alone, never the installer.
- install_toshy_files() copies the folder 'app' and no other, and its tracked files have the
  top-level names listed in SHIPPED_NAMES ('tests/shipped_paths.py').

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261229'

import os
import ast
import sys
import types
import shutil
import builtins
import symtable
import tempfile
import contextlib
import subprocess
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, SHIPPED_NAMES, file_named     # noqa: E402

from tests.test_setup_polo_provider import installer, _StandIn     # noqa: E402
from toshy_installer import cutefish_keyboard, polo_helper         # noqa: E402

SETUP_PATH = os.path.join(REPO_DIR, 'setup_toshy.py')
MODULE_PATH = os.path.join(REPO_DIR, 'toshy_installer', 'polo_helper.py')

HANDED_OVER = ['cnfg', 'env_ctx', 'this_file_name', 'autostart_dir_path', 'polo_tmp_dir', 'safe_shutdown',
                'ensure_XDG_autostart_dir_exists', 'call_attn_to_pwd_prompt_if_needed']


def _source(path):
    with open(path, encoding='utf-8') as source_file:
        return source_file.read()


def _fresh_module():
    """The module as the installer finds it when it starts: loaded anew, nothing handed over."""
    module_spec = importlib.util.spec_from_file_location('fresh_polo_helper', MODULE_PATH)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def test_installer_uses_the_public_names_through_the_module():
    setup_tree = ast.parse(_source(SETUP_PATH))
    imports = [node for node in ast.walk(setup_tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                and 'toshy_installer' in ast.unparse(node)]
    assert [ast.unparse(node) for node in imports] == [
        'from toshy_installer import polo_helper', 'from toshy_installer import trinity_shortcuts',
        'from toshy_installer import cutefish_keyboard']
    for part in (polo_helper, cutefish_keyboard):
        part_name = part.__name__.split('.')[-1]
        used_names = {node.attr for node in ast.walk(setup_tree) if isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name) and node.value.id == part_name}
        assert used_names == set(part.__all__), used_names ^ set(part.__all__)
    # The module is only ever the start of 'polo_helper.<name>': not passed on, not rebound
    all_uses = [node for node in ast.walk(setup_tree) if isinstance(node, ast.Name) and node.id == 'polo_helper']
    through_module = [node for node in ast.walk(setup_tree) if isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name) and node.value.id == 'polo_helper'
                        and isinstance(node.ctx, ast.Load)]
    assert len(all_uses) == len(through_module) > 0, (len(all_uses), len(through_module))
    assert all(callable(getattr(polo_helper, name)) for name in polo_helper.__all__)
    return True


def test_module_does_not_reach_back_into_the_installer():
    source_text = _source(MODULE_PATH)
    imported = []
    for node in ast.walk(ast.parse(source_text)):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and '*' not in [alias.name for alias in node.names], ast.unparse(node)
            imported.append(node.module)
    assert 'setup_toshy' not in imported and '__main__' not in imported, imported
    others = [name for name in imported
                if name not in ('toshy_common.logger', 'toshy_common.toshy_folders',
                                'toshy_common.autostart_folders')]
    if hasattr(sys, 'stdlib_module_names'):     # Python 3.10
        assert [name for name in others if name.split('.')[0] not in sys.stdlib_module_names] == []

    def global_names(table):
        names = {symbol.get_name() for symbol in table.get_symbols() if symbol.is_referenced()
                    and (table.get_type() == 'module' or symbol.is_global())}
        return names.union(*[global_names(child) for child in table.get_children()])

    left_over = sorted(name for name in global_names(symtable.symtable(source_text, MODULE_PATH, 'exec'))
                        if name not in vars(polo_helper) and not hasattr(builtins, name))
    assert left_over == [], left_over
    return True


def test_use_before_set_up_says_so():
    fresh = _fresh_module()
    waiting = [name for name, value in vars(fresh).items() if isinstance(value, fresh.NotHandedOver)]
    assert sorted(waiting) == sorted(HANDED_OVER), waiting

    def set_attribute(value):
        value.polo_entries_reconciled = True

    uses = [lambda value: value.separator, set_attribute, lambda value: value(1),
            lambda value: os.path.join(value, 'x.desktop'), lambda value: f'./{value} install']
    attempts = [(name, lambda name=name, use=use: use(getattr(fresh, name))) for name in waiting for use in uses]
    # And through the installer's own ways in
    attempts += [('env_ctx', fresh.check_polo_window_info), ('env_ctx', fresh.polo_helper_needs_relogin),
                    ('autostart_dir_path', fresh.uninstall_polo_window_info),
                    ('cnfg', lambda: fresh.polo_helper_step(install_now=True, install_offered=False))]
    for name, attempt in attempts:
        try:
            attempt()
        except RuntimeError as not_set_up:
            assert 'set_up()' in str(not_set_up) and f"'{name}'" in str(not_set_up), (name, not_set_up)
        else:
            raise AssertionError(f'{name}: no error')
    try:
        fresh.set_up(cnfg=types.SimpleNamespace(), env_ctx=None)
    except TypeError as missing_names:
        assert 'polo_tmp_dir' in str(missing_names), missing_names
    else:
        raise AssertionError('set_up() took an incomplete hand-over')
    return True


def test_hand_over_gives_the_installers_own_objects():
    """The real get_environment_info() with a stand-in detection, run twice with different
    results: the module has the installer's own objects, and the environment of the last run."""
    fresh = _fresh_module()
    fake_cnfg = types.SimpleNamespace(separator='-' * 20, init_system=None, prep_only=None, override_distro=None)
    with _StandIn(cnfg=fake_cnfg, env_ctx=installer.env_ctx, polo_helper=fresh, detect_environment=None), \
            open(os.devnull, 'w') as null_file, contextlib.redirect_stdout(null_file):
        for window_mgr, override_distro in [('polo', None), ('marco', 'Fedora'), ('polo', 'Debian')]:
            fake_cnfg.override_distro = override_distro
            detected = installer.EnvironmentContext(WINDOW_MGR=window_mgr, DISTRO_ID='ubuntu', DESKTOP_ENV='mate')
            installer.detect_environment = lambda detected=detected: detected
            installer.get_environment_info()
            for name in HANDED_OVER:
                assert getattr(fresh, name) is getattr(installer, name), (window_mgr, name)
            assert fresh.env_ctx.WINDOW_MGR == window_mgr
            assert fresh.env_ctx.DISTRO_ID == (override_distro or 'ubuntu').casefold()
    return True


def test_stand_ins_reach_the_file_that_reads_them():
    """The tests' own way to the installer (tests/installer_names.py): a name both files read is
    replaced in both, a name of the module only there, and one that no file reads is refused."""
    setup_module = sys.modules['setup_toshy']
    answer, notes_fn = types.SimpleNamespace(separator='='), lambda *args: None
    with _StandIn(cnfg=answer, error=notes_fn, polo_helper_live=notes_fn):
        assert setup_module.cnfg is answer and polo_helper.cnfg is answer
        assert setup_module.error is notes_fn and polo_helper.error is notes_fn
        assert polo_helper.polo_helper_live is notes_fn and not hasattr(setup_module, 'polo_helper_live')
    assert polo_helper.cnfg is not answer and polo_helper.error is not notes_fn
    assert polo_helper.polo_helper_live is not notes_fn
    try:
        installer.polo_helper_alive = notes_fn
    except AttributeError as refused:
        assert 'polo_helper_alive' in str(refused), refused
    else:
        raise AssertionError('a name that no file of the installer has was accepted')
    return True


DECOY_TEXT = 'raise SystemExit("a module from the start folder was loaded: " + __file__)\n'


def test_found_from_any_start_folder():
    source_text = _source(SETUP_PATH)
    import_line = 'from toshy_installer import polo_helper\n'
    assert source_text.count(import_line) == 1
    import_part = source_text[:source_text.index(import_line)] + import_line
    assert 'def ' not in import_part, 'more than the import lines would run here'
    work_dir = os.path.realpath(tempfile.mkdtemp(prefix='toshy-installer-parts-test-'))
    try:
        checkout = os.path.join(work_dir, 'checkout')
        for folder in ('toshy_common', 'toshy_installer'):
            shutil.copytree(file_named(folder), os.path.join(checkout, os.path.relpath(file_named(folder), REPO_DIR)),
                            ignore=shutil.ignore_patterns('__pycache__'))
        script_path = os.path.join(checkout, 'setup_toshy.py')
        with open(script_path, 'w', encoding='utf-8') as script_file:
            script_file.write(import_part + 'print(polo_helper.__file__)\n')
        start_dir = os.path.join(work_dir, 'start')
        for decoy in ['toshy_installer/__init__.py', 'toshy_installer/polo_helper.py', 'polo_helper.py',
                        'toshy_common/__init__.py', 'json.py', 'hashlib.py']:
            decoy_path = os.path.join(start_dir, decoy)
            os.makedirs(os.path.dirname(decoy_path), exist_ok=True)
            with open(decoy_path, 'w') as decoy_file:
                decoy_file.write(DECOY_TEXT)
        os.symlink(script_path, os.path.join(start_dir, 'link-to-setup'))
        child_env = {name: value for name, value in os.environ.items() if name != 'PYTHONPATH'}
        child_env['PYTHONDONTWRITEBYTECODE'] = '1'
        for start_dir_used, script_word in [(start_dir, script_path), (start_dir, '../checkout/setup_toshy.py'),
                                            (start_dir, './link-to-setup'), ('/', script_path)]:
            result = subprocess.run([sys.executable, script_word], cwd=start_dir_used, env=child_env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    universal_newlines=True, timeout=60)
            assert result.returncode == 0, (script_word, result.stderr)
            assert result.stdout.strip() == os.path.join(checkout, 'toshy_installer', 'polo_helper.py'), result.stdout
        # Nor from an installed Toshy whose folder is on PYTHONPATH, as in a terminal that was opened
        # with a Toshy shortcut
        installed_env = dict(child_env, PYTHONPATH=start_dir)
        os.unlink(os.path.join(start_dir, 'json.py'))
        os.unlink(os.path.join(start_dir, 'hashlib.py'))
        result = subprocess.run([sys.executable, script_path], cwd='/', env=installed_env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        assert result.returncode == 0, result.stderr
        # The decoys do stop a program that looks in the start folder: '-c' does
        control = subprocess.run([sys.executable, '-c', 'import toshy_installer'], cwd=start_dir, env=child_env,
                                    stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        assert 'a module from the start folder was loaded' in control.stderr, control.stderr
    finally:
        shutil.rmtree(work_dir)
    return True


class _CopyReached(Exception):
    """Ends install_toshy_files() at its copy of the source folder."""


def test_only_the_listed_names_are_copied_to_the_user():
    copies = []

    def fake_copytree(source, dest, ignore=None, **_options):
        copies.append((source, ignore))
        raise _CopyReached()

    fake_shutil = types.SimpleNamespace(copytree=fake_copytree, ignore_patterns=shutil.ignore_patterns,
                                        Error=shutil.Error)
    fake_cnfg = types.SimpleNamespace(separator='-' * 20, toshy_dir_path='/nonexistent/toshy',
                                        keymapper_tmp_path='/nonexistent/keymapper-temp', backup_succeeded=True)
    with _StandIn(cnfg=fake_cnfg, shutil=fake_shutil), \
            open(os.devnull, 'w') as null_file, contextlib.redirect_stdout(null_file):
        try:
            installer.install_toshy_files()
        except _CopyReached:
            pass
    assert [os.path.realpath(source) for source, _ignore in copies] == [os.path.realpath(SHIPPED_DIR)], copies
    ignore_fn = copies[0][1]

    # The tracked files, so that a stray file in the working folder does not count
    if not os.path.exists(os.path.join(REPO_DIR, '.git')) or shutil.which('git') is None:
        print('SKIP: no git checkout, so no list of the repository\'s files')
        return True
    def tracked_in(folder):
        listing = subprocess.run(['git', '-C', folder, 'ls-files', '-z'], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        assert listing.returncode == 0, listing.stderr
        return [path.split('/') for path in listing.stdout.split('\0') if path]

    # copytree() asks about the names of each folder it enters: every tracked file is copied
    installed = tracked_in(SHIPPED_DIR)
    assert [parts for parts in installed if ignore_fn(SHIPPED_DIR, parts)] == []
    assert ignore_fn(SHIPPED_DIR, ['__pycache__', 'toshy_common']) == {'__pycache__'}
    installed_top_level = {parts[0] for parts in installed}
    assert installed_top_level == SHIPPED_NAMES, sorted(installed_top_level ^ SHIPPED_NAMES)
    return True


def main():
    tests = [
        test_installer_uses_the_public_names_through_the_module,
        test_module_does_not_reach_back_into_the_installer,
        test_use_before_set_up_says_so,
        test_hand_over_gives_the_installers_own_objects,
        test_stand_ins_reach_the_file_that_reads_them,
        test_found_from_any_start_folder,
        test_only_the_listed_names_are_copied_to_the_user,
    ]
    passed = 0
    for test in tests:
        result = test()
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
