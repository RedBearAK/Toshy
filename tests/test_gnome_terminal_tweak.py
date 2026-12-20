#!/usr/bin/env python3
"""
tests/test_gnome_terminal_tweak.py

Checks set_gnome_terminal_prefs_keybinding() in 'setup_toshy.py', the GNOME tweak that binds
Ctrl+comma to GNOME Terminal's preferences dialog. The success line must appear only when
the 'gsettings set' command succeeds; a system without GNOME Terminal's (relocatable)
settings schema gets a one-line note and no 'gsettings set'; a failing command gets an
error line instead of the success line.

A fake 'gsettings' script on PATH (shell built-ins only, since PATH holds just its folder)
answers 'list-relocatable-schemas' with a chosen list and 'set' with a chosen exit status,
and logs each call, so the real subprocess calls are used.

'setup_toshy.py' is imported as a module, the same way 'test_run_unless_missing.py' does it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261219'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile
import contextlib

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
sys.modules.setdefault('toshy_common.logger', _fake_logger)

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-gnome-terminal-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)


SUCCESS_LINE = 'Set a keybinding for GNOME Terminal preferences.'
ABSENT_LINE = 'GNOME Terminal is not installed'
ERROR_LINE = 'Problem while setting the GNOME Terminal preferences keybinding.'

# Relocatable schemas of a system without GNOME Terminal, with near-miss names around the one
# the tweak looks for, and one entry out of order.
OTHER_SCHEMAS = [
    'org.gnome.Ptyxis.Profile',
    'org.gnome.Terminal.Legacy.KeybindingsExtra',
    'org.gnome.Console.Profile',
    'org.gnome.Terminal.Legacy.Keybindings.Old',
    'ca.desrt.dconf-editor.Demo.Relocatable',
    'org.gnome.Ptyxis.Profile',
]

FAKE_GSETTINGS = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_GSETTINGS_LOG"
case "$1" in
    list-relocatable-schemas)
        while IFS= read -r name; do printf '%s\\n' "$name"; done < "$FAKE_GSETTINGS_SCHEMAS"
        exit "${FAKE_GSETTINGS_LIST_RC:-0}" ;;
    set)
        if [ "${FAKE_GSETTINGS_SET_RC:-0}" != 0 ]; then
            echo 'No such key \u201cpreferences\u201d' >&2
        fi
        exit "${FAKE_GSETTINGS_SET_RC:-0}" ;;
esac
exit 64
"""


@contextlib.contextmanager
def _fake_gsettings(schemas, set_rc=0, list_rc=0, with_gsettings=True):
    """Put a fake 'gsettings' first on PATH (or none at all) and collect printed text, error
    lines and the fake's call log."""
    work_dir = tempfile.mkdtemp(prefix='toshy-gnome-terminal-test-')
    bin_dir = os.path.join(work_dir, 'bin')
    os.mkdir(bin_dir)
    if with_gsettings:
        fake_path = os.path.join(bin_dir, 'gsettings')
        with open(fake_path, 'w') as fake_file:
            fake_file.write(FAKE_GSETTINGS)
        os.chmod(fake_path, 0o755)
    schemas_path = os.path.join(work_dir, 'schemas.txt')
    with open(schemas_path, 'w') as schemas_file:
        schemas_file.write(''.join(f'{name}\n' for name in schemas))
    log_path = os.path.join(work_dir, 'calls.log')
    open(log_path, 'w').close()
    saved_environ = dict(os.environ)
    saved_error = installer.error
    saved_skipped = list(installer.skipped_tasks_lst)
    errors_lst = []
    outcome = {'printed': '', 'errors': errors_lst, 'calls': []}
    os.environ['PATH'] = bin_dir
    os.environ['FAKE_GSETTINGS_LOG'] = log_path
    os.environ['FAKE_GSETTINGS_SCHEMAS'] = schemas_path
    os.environ['FAKE_GSETTINGS_SET_RC'] = str(set_rc)
    os.environ['FAKE_GSETTINGS_LIST_RC'] = str(list_rc)
    installer.error = lambda *args, **kwargs: errors_lst.append(' '.join(map(str, args)))
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            yield outcome
    finally:
        outcome['printed'] = printed.getvalue()
        with open(log_path) as log_file:
            outcome['calls'] = log_file.read().splitlines()
        installer.error = saved_error
        installer.skipped_tasks_lst[:] = saved_skipped
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(work_dir, ignore_errors=True)


def _set_calls(calls):
    return [call for call in calls if call.startswith('set ')]


def test_schema_present_and_set_succeeds():
    schemas = OTHER_SCHEMAS[:3] + ['org.gnome.Terminal.Legacy.Keybindings'] + OTHER_SCHEMAS[3:]
    with _fake_gsettings(schemas) as outcome:
        installer.set_gnome_terminal_prefs_keybinding()
    assert SUCCESS_LINE in outcome['printed'], outcome['printed']
    assert ABSENT_LINE not in outcome['printed'], outcome['printed']
    assert outcome['errors'] == [], outcome['errors']
    assert _set_calls(outcome['calls']) == [
        'set org.gnome.Terminal.Legacy.Keybindings:/org/gnome/terminal/legacy/keybindings/ '
        'preferences <Control>comma'], outcome['calls']
    return True


def test_schema_absent_skips_with_a_note():
    with _fake_gsettings(OTHER_SCHEMAS) as outcome:
        installer.set_gnome_terminal_prefs_keybinding()
    printed_lines = outcome['printed'].splitlines()
    assert printed_lines == [
        "GNOME Terminal is not installed (no 'org.gnome.Terminal.Legacy.Keybindings' schema). "
        "Skipped its preferences keybinding."], printed_lines
    assert SUCCESS_LINE not in outcome['printed']
    assert outcome['errors'] == [], outcome['errors']
    assert _set_calls(outcome['calls']) == [], outcome['calls']
    return True


def test_schema_present_and_set_fails():
    schemas = ['org.gnome.Terminal.Legacy.Keybindings'] + OTHER_SCHEMAS
    with _fake_gsettings(schemas, set_rc=1) as outcome:
        installer.set_gnome_terminal_prefs_keybinding()
    assert SUCCESS_LINE not in outcome['printed'], outcome['printed']
    assert ABSENT_LINE not in outcome['printed'], outcome['printed']
    assert len(outcome['errors']) == 1, outcome['errors']
    assert outcome['errors'][0].startswith(ERROR_LINE), outcome['errors']
    assert 'exit status 1' in outcome['errors'][0], outcome['errors']
    assert len(_set_calls(outcome['calls'])) == 1, outcome['calls']
    return True


def test_schema_list_unreadable_still_tries_the_set():
    """When the schema list cannot be read, the tweak does not claim GNOME Terminal is absent:
    it tries the command, and its own result decides the line."""
    with _fake_gsettings(OTHER_SCHEMAS, list_rc=1, set_rc=1) as outcome:
        installer.set_gnome_terminal_prefs_keybinding()
    assert ABSENT_LINE not in outcome['printed'], outcome['printed']
    assert SUCCESS_LINE not in outcome['printed'], outcome['printed']
    assert len(outcome['errors']) == 1 and outcome['errors'][0].startswith(ERROR_LINE)
    assert len(_set_calls(outcome['calls'])) == 1, outcome['calls']
    return True


def test_missing_gsettings_is_reported_as_a_missing_command():
    with _fake_gsettings(OTHER_SCHEMAS, with_gsettings=False) as outcome:
        installer.set_gnome_terminal_prefs_keybinding()
        skipped_now = list(installer.skipped_tasks_lst)
    assert ABSENT_LINE not in outcome['printed'], outcome['printed']
    assert SUCCESS_LINE not in outcome['printed'], outcome['printed']
    assert "command 'gsettings' not found" in outcome['printed'], outcome['printed']
    assert skipped_now[-1:] == ['the GNOME Terminal preferences keybinding'], skipped_now
    assert outcome['errors'] == [], outcome['errors']
    return True


def main() -> int:
    test_fns = [
        test_schema_present_and_set_succeeds,
        test_schema_absent_skips_with_a_note,
        test_schema_present_and_set_fails,
        test_schema_list_unreadable_still_tries_the_set,
        test_missing_gsettings_is_reported_as_a_missing_command,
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
