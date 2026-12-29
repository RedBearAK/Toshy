#!/usr/bin/env python3
"""
tests/test_kde_task_switcher_fixer_once.py

Checks apply_tweaks_KDE() in 'setup_toshy.py': when the Application Switcher is wanted, the
KDE tweak step installs the KWin script, does a KWin reconfigure and then runs
'scripts/plasma-task-switcher-fixer.sh' once, unless the run only updates the script. A second
run of the fixer would only repeat its work. The single-click tweak comes with '--fancy-pants'
alone.

Nothing real is touched: the installer's 'this_file_dir' points at a temporary folder holding
a fake fixer script, PATH holds only a folder with a fake 'kwriteconfig5'/'kwriteconfig6'
(shell built-ins only), and the KWin script install and the KWin reconfigure are replaced by
recorders. Every call lands in one log, so the order of the steps is checked too.

'setup_toshy.py' is imported as a module, the same way 'test_gnome_terminal_tweak.py' does it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import io
import os
import sys
import shutil
import builtins
import tempfile
import contextlib

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import shipped_dir_in     # noqa: E402

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-kde-fixer-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)


FIXER_ERROR_LINE = 'Problem fixing the Plasma task switcher via script.'

FAKE_FIXER = """#!/bin/sh
printf 'fixer %s\\n' "$*" >> "$FAKE_KDE_CALL_LOG"
exit "${FAKE_FIXER_RC:-0}"
"""

FAKE_KWRITECONFIG = """#!/bin/sh
printf '%s %s\\n' "${0##*/}" "$*" >> "$FAKE_KDE_CALL_LOG"
exit 0
"""


@contextlib.contextmanager
def _fake_kde_session(kde_ver, fancy_pants, app_switcher, fixer_rc=0, switcher_setup=False):
    """Point the installer at a fake fixer script and fake 'kwriteconfig' commands, record the
    KWin script install and the KWin reconfigure, and collect the call log and error lines."""
    work_dir = tempfile.mkdtemp(prefix='toshy-kde-fixer-test-')
    bin_dir = os.path.join(work_dir, 'bin')
    scripts_dir = os.path.join(shipped_dir_in(work_dir), 'scripts')
    os.mkdir(bin_dir)
    os.makedirs(scripts_dir)
    fakes = [(os.path.join(scripts_dir, 'plasma-task-switcher-fixer.sh'), FAKE_FIXER)]
    fakes += [(os.path.join(bin_dir, f'kwriteconfig{ver}'), FAKE_KWRITECONFIG) for ver in '56']
    for fake_path, fake_text in fakes:
        with open(fake_path, 'w') as fake_file:
            fake_file.write(fake_text)
        os.chmod(fake_path, 0o755)
    log_path = os.path.join(work_dir, 'calls.log')
    open(log_path, 'w').close()

    def _log_step(step_name):
        with open(log_path, 'a') as log_file:
            log_file.write(f'{step_name}\n')

    saved_environ = dict(os.environ)
    saved_attrs = {name: getattr(installer, name) for name in (
        'env_ctx', 'this_file_dir', 'error', 'warn',
        'install_app_switcher_kwin_script', 'do_kwin_reconfigure', 'plasma_launcher_meta_route')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    saved_skipped = list(installer.skipped_tasks_lst)
    errors_lst = []
    outcome = {'printed': '', 'errors': errors_lst, 'calls': []}
    os.environ['PATH'] = bin_dir
    os.environ['FAKE_KDE_CALL_LOG'] = log_path
    os.environ['FAKE_FIXER_RC'] = str(fixer_rc)
    installer.env_ctx = installer.env_ctx.replace(DESKTOP_ENV='kde', DE_MAJ_VER=kde_ver)
    installer.this_file_dir = work_dir
    installer.error = lambda *args, **kwargs: errors_lst.append(' '.join(map(str, args)))
    installer.warn = lambda *args, **kwargs: errors_lst.append(' '.join(map(str, args)))
    installer.install_app_switcher_kwin_script = lambda: _log_step('install switcher')
    installer.do_kwin_reconfigure = lambda: _log_step('kwin reconfigure')
    # The Meta key tweak takes the 'kwinrc' route here; 'test_kde_meta_key_tweak.py' covers
    # how that route is chosen.
    installer.plasma_launcher_meta_route = lambda: (installer.LAUNCHER_ROUTE_KWINRC, [])
    installer.cnfg = installer.InstallerSettings()
    installer.cnfg.fancy_pants = fancy_pants
    installer.cnfg.app_switcher = app_switcher
    installer.cnfg.task_switcher_setup = switcher_setup
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            yield outcome
    finally:
        outcome['printed'] = printed.getvalue()
        with open(log_path) as log_file:
            outcome['calls'] = log_file.read().splitlines()
        for name, value in saved_attrs.items():
            setattr(installer, name, value)
        installer.cnfg = saved_cnfg
        installer.skipped_tasks_lst[:] = saved_skipped
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(work_dir, ignore_errors=True)


def _apply_tweaks_in_fake_session():
    """Run the tweak step only when the installer points at the fake folder, so the real
    fixer script can never run against the session running the tests."""
    fixer_dir = os.path.join(shipped_dir_in(installer.this_file_dir), 'scripts')
    assert fixer_dir.startswith(tempfile.gettempdir()), fixer_dir
    installer.apply_tweaks_KDE()


def _steps(calls):
    """The call log with each 'kwriteconfig' call shortened to the key it writes."""
    steps_lst = []
    for call in calls:
        if call.startswith('kwriteconfig'):
            call_words = call.split()
            steps_lst.append(f"kwriteconfig {call_words[call_words.index('--key') + 1]}")
        else:
            steps_lst.append(call.strip())
    return steps_lst


SWITCHER_STEPS = [
    'kwriteconfig Meta',
    'kwin reconfigure',
    'install switcher',
    'kwin reconfigure',
    'fixer',
    'kwriteconfig SingleClick',
]


def test_fancy_pants_on_plasma_6_runs_the_fixer_once():
    with _fake_kde_session('6', fancy_pants=True, app_switcher=False) as outcome:
        _apply_tweaks_in_fake_session()
    assert _steps(outcome['calls']) == SWITCHER_STEPS, outcome['calls']
    assert outcome['errors'] == [], outcome['errors']
    assert 'Disabled single-click' in outcome['printed'], outcome['printed']
    return True


def test_app_switcher_on_plasma_5_runs_the_fixer_once():
    with _fake_kde_session('5', fancy_pants=False, app_switcher=True, switcher_setup=True) as outcome:
        _apply_tweaks_in_fake_session()
    assert _steps(outcome['calls']) == SWITCHER_STEPS[:-1], outcome['calls']
    kwriteconfig_calls = [call.split()[0] for call in outcome['calls']
                            if call.startswith('kwriteconfig')]
    assert kwriteconfig_calls == ['kwriteconfig5'], outcome['calls']
    assert outcome['errors'] == [], outcome['errors']
    return True


def test_update_of_the_switcher_keeps_the_task_switcher_settings():
    for kde_ver in ('5', '6'):
        with _fake_kde_session(kde_ver, fancy_pants=False, app_switcher=True) as outcome:
            _apply_tweaks_in_fake_session()
        assert _steps(outcome['calls']) == SWITCHER_STEPS[:-2], outcome['calls']
        assert "Left the task switcher settings as they are. ('toshy-tweaks task-switcher'" in outcome['printed']
        assert outcome['errors'] == [], outcome['errors']
    return True


def test_failing_fixer_reports_once_and_the_step_carries_on():
    with _fake_kde_session('6', fancy_pants=True, app_switcher=True, fixer_rc=3) as outcome:
        _apply_tweaks_in_fake_session()
    assert _steps(outcome['calls']) == SWITCHER_STEPS, outcome['calls']
    assert len(outcome['errors']) == 1, outcome['errors']
    assert outcome['errors'][0].startswith(FIXER_ERROR_LINE), outcome['errors']
    assert 'exit status 3' in outcome['errors'][0], outcome['errors']
    return True


def test_without_the_switcher_the_fixer_does_not_run():
    with _fake_kde_session('6', fancy_pants=False, app_switcher=False) as outcome:
        _apply_tweaks_in_fake_session()
    assert _steps(outcome['calls']) == ['kwriteconfig Meta', 'kwin reconfigure'], outcome['calls']
    assert outcome['errors'] == [], outcome['errors']
    return True


def test_plasma_4_applies_no_tweaks():
    with _fake_kde_session('4', fancy_pants=True, app_switcher=True) as outcome:
        _apply_tweaks_in_fake_session()
    assert outcome['calls'] == [], outcome['calls']
    assert 'No tweaks available for KDE 4' in outcome['printed'], outcome['printed']
    return True


def main() -> int:
    test_fns = [
        test_fancy_pants_on_plasma_6_runs_the_fixer_once,
        test_app_switcher_on_plasma_5_runs_the_fixer_once,
        test_update_of_the_switcher_keeps_the_task_switcher_settings,
        test_failing_fixer_reports_once_and_the_step_carries_on,
        test_without_the_switcher_the_fixer_does_not_run,
        test_plasma_4_applies_no_tweaks,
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
