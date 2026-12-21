#!/usr/bin/env python3
"""
tests/test_kde_meta_key_tweak.py

Checks the Meta key tweak in apply_tweaks_KDE() and its removal in remove_tweaks_KDE() in
'setup_toshy.py':
- where a tap of Meta is one of the DEFAULT keys of plasmashell's 'activate application
  launcher' shortcut (Plasma 6.2 and later), the tweak removes just that key in the shortcut
  service and keeps the others in their order, and the removal puts Meta back;
- where it is not (Plasma 6.0 and 6.1: the action has no Meta key or is absent), the
  tweak writes '[ModifierOnlyShortcuts] Meta=' to 'kwinrc' as before and calls no setter;
- on Plasma 5 the helper is never run, whatever the service would answer: both functions run
  the same 'kwriteconfig5' commands and print the same lines as before the launcher route;
- where the service or the helper cannot be read, both still do the 'kwinrc' step, and
  neither claims that Meta was disabled or re-enabled: a warning names the shortcut instead;
- "Re-enabled" is printed only when the launcher shortcut holds Meta again, or on the
  'kwinrc' route.

Nothing here reaches a real path: the functions under test read 'this_file_dir' (pointed at
the temporary folder), 'env_ctx' and 'cnfg' (replaced, with the switcher steps off), and run
'kwriteconfig6' and the D-Bus tools from PATH, which holds only recorders and stand-ins; HOME
and XDG_RUNTIME_DIR point into the temporary folder too.

The installer runs the real 'scripts/plasma-shortcut-keys.sh' (copied into a temporary folder
that stands in for the repo) against the stand-in gdbus/busctl/python3 of
'tests/plasma_dbus_standins.py'; PATH holds only stand-ins and plain text tools, and the
session bus address points at a socket that does not exist. 'setup_toshy.py' is imported as a
module the way 'test_kde_task_switcher_fixer_once.py' does it.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261221'

import io
import os
import sys
import types
import shutil
import builtins
import tempfile
import contextlib

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.join(TESTS_DIR, '..')
sys.path.insert(0, REPO_DIR)
sys.path.insert(0, TESTS_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

import plasma_dbus_standins as standins     # noqa: E402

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
_import_runtime_dir = tempfile.mkdtemp(prefix='toshy-kde-meta-test-runtime-')
os.environ['XDG_RUNTIME_DIR'] = _import_runtime_dir
import setup_toshy as installer     # noqa: E402
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
shutil.rmtree(_import_runtime_dir, ignore_errors=True)

LAUNCHER = 'plasmashell|activate application launcher'
META = [16777250, 0, 0, 0]
ALT_F1 = [150994992, 0, 0, 0]
CTRL_ESC = [83886080, 0, 0, 0]          # Ctrl+Escape: 0x04000000 + Key_Escape 0x01000000
META_K_META_L = [268435531, 268435532, 0, 0]    # a two-chord key, Meta+K then Meta+L
OTHER = {'kwin|Kill Window': [[352321536, 0, 0, 0]]}

META_LINE = 'Disabled Meta key opening application menu.'
REENABLED_LINE = 'Re-enabled Meta key opening application menu.'

# What the base version (before the launcher route) runs and prints on Plasma 5, with the
# switcher steps off: the program calls in order, and the whole printed text.
PLASMA_5_APPLY_CALLS = [
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'ModifierOnlyShortcuts',
        '--key', 'Meta', ''],
    ['kwin reconfigure'],
]
PLASMA_5_APPLY_PRINTED = 'Disabled Meta key opening application menu. (Use Cmd+Space instead.)\n'
PLASMA_5_REMOVE_CALLS = [
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'ModifierOnlyShortcuts',
        '--key', 'Meta', '--delete'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox',
        '--key', 'ApplicationsMode', '--delete'],
    ['kwin reconfigure'],
]
PLASMA_5_REMOVE_PRINTED = ('Re-enabled Meta key opening application menu.\n'
                            'Disabled "Only one window per application" task switcher option.\n')

# Plasma 5 surroundings: a service that would answer with Meta as a launcher default, every
# D-Bus tool failing, and no D-Bus tool at all.
PLASMA_5_SURROUNDINGS = (
    {'keys': {LAUNCHER: [META, ALT_F1]}, 'defaults': {LAUNCHER: [META, ALT_F1]}},
    {'keys': {LAUNCHER: [CTRL_ESC]}, 'defaults': {LAUNCHER: [META, ALT_F1]},
        'FAKE_FAIL_TOOLS': 'gdbus,busctl,python3'},
    {'keys': {}, 'defaults': {}, 'tools': ()},
)


@contextlib.contextmanager
def _fake_kde(keys=None, defaults=None, tools=standins.STANDIN_TOOLS, plasma_major='6',
                **env_extra):
    """Point the installer at a temporary repo folder holding the real shortcut helper,
    with the stand-ins as the whole PATH and the given registry; record the KWin reconfigure
    and every run of the shortcut helper, and collect printed text, error lines and program
    calls."""
    work_dir = tempfile.mkdtemp(prefix='toshy-kde-meta-test-')
    scripts_dir = os.path.join(work_dir, 'scripts')
    os.mkdir(scripts_dir)
    shutil.copy2(os.path.join(REPO_DIR, 'scripts', 'plasma-shortcut-keys.sh'), scripts_dir)
    bin_dir = standins.make_standin_bin(os.path.join(work_dir, 'bin'), tools)
    state_path = os.path.join(work_dir, 'state.json')
    log_path = os.path.join(work_dir, 'calls.log')
    open(log_path, 'w').close()
    all_keys = dict(OTHER)
    all_keys.update(keys or {})
    all_defaults = dict(OTHER)
    all_defaults.update(defaults or {})
    standins.write_state(state_path, all_keys, all_defaults)

    saved_environ = dict(os.environ)
    saved_attrs = {name: getattr(installer, name) for name in (
        'env_ctx', 'this_file_dir', 'error', 'warn', 'do_kwin_reconfigure',
        'run_plasma_shortcut_keys')}
    if not hasattr(installer, 'cnfg'):
        installer.cnfg = installer.InstallerSettings()
    saved_cnfg = installer.cnfg
    saved_skipped = list(installer.skipped_tasks_lst)
    errors_lst = []
    helper_runs_lst = []
    outcome = {'printed': '', 'errors': errors_lst, 'calls': [], 'state_path': state_path,
                'helper_runs': helper_runs_lst}
    real_helper_runner = installer.run_plasma_shortcut_keys

    def _recorded_helper_runner(*args, **kwargs):
        helper_runs_lst.append(args)
        return real_helper_runner(*args, **kwargs)
    os.environ.clear()
    os.environ.update(standins.standin_env(bin_dir, state_path, log_path, **env_extra))
    installer.env_ctx = installer.env_ctx.replace(DESKTOP_ENV='kde', DE_MAJ_VER=plasma_major)
    installer.run_plasma_shortcut_keys = _recorded_helper_runner
    installer.this_file_dir = work_dir
    installer.error = lambda *args, **kwargs: errors_lst.append(' '.join(map(str, args)))
    installer.warn = lambda *args, **kwargs: errors_lst.append(' '.join(map(str, args)))
    installer.do_kwin_reconfigure = lambda: standins._log_call(['kwin reconfigure'])
    installer.cnfg = installer.InstallerSettings()
    installer.cnfg.fancy_pants = False
    installer.cnfg.app_switcher = False
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(io.StringIO()):
            yield outcome
    finally:
        outcome['printed'] = printed.getvalue()
        outcome['calls'] = standins.read_log(log_path)
        outcome['state'] = standins.read_state(state_path)
        for name, value in saved_attrs.items():
            setattr(installer, name, value)
        installer.cnfg = saved_cnfg
        installer.skipped_tasks_lst[:] = saved_skipped
        os.environ.clear()
        os.environ.update(saved_environ)
        shutil.rmtree(work_dir, ignore_errors=True)


def _run(function):
    """Run a tweak function only while the installer points at the temporary folder."""
    assert installer.this_file_dir.startswith(tempfile.gettempdir()), installer.this_file_dir
    function()


def _launcher_sets(calls):
    return [call for call in calls if call[0] == 'gdbus'
            and 'org.kde.KGlobalAccel.setForeignShortcutKeys' in call
            and "'activate application launcher'" in call[-2]]


def _kwinrc_meta_calls(calls):
    return [call for call in calls if call[0].startswith('kwriteconfig')
            and 'ModifierOnlyShortcuts' in call]


def test_plasma_62_and_later_removes_meta_and_keeps_alt_f1():
    with _fake_kde(keys={LAUNCHER: [META, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.apply_tweaks_KDE)
    sets = _launcher_sets(out['calls'])
    assert [call[-1] for call in sets] == ['[([150994992, 0, 0, 0],)]'], out['calls']
    assert _kwinrc_meta_calls(out['calls']) == [], out['calls']
    assert out['state']['keys'][LAUNCHER] == [ALT_F1], out['state']
    assert META_LINE in out['printed'], out['printed']
    assert out['errors'] == [], out['errors']
    assert out['calls'][-1] == ['kwin reconfigure'], out['calls']

    # Applying again changes nothing and says so.
    with _fake_kde(keys={LAUNCHER: [ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.apply_tweaks_KDE)
    assert _launcher_sets(out['calls']) == [], out['calls']
    assert _kwinrc_meta_calls(out['calls']) == [], out['calls']
    assert 'already does not open' in out['printed'], out['printed']
    return True


def test_three_keys_with_meta_in_the_middle_keep_the_other_two_in_order():
    keys = [CTRL_ESC, META, META_K_META_L]
    with _fake_kde(keys={LAUNCHER: keys}, defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.apply_tweaks_KDE)
    sets = _launcher_sets(out['calls'])
    assert [call[-1] for call in sets] == [
        '[([83886080, 0, 0, 0],), ([268435531, 268435532, 0, 0],)]'], out['calls']
    assert out['state']['keys'][LAUNCHER] == [CTRL_ESC, META_K_META_L], out['state']
    assert out['errors'] == [], out['errors']

    with _fake_kde(keys={LAUNCHER: [CTRL_ESC, META_K_META_L]},
                    defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.remove_tweaks_KDE)
    sets = _launcher_sets(out['calls'])
    assert [call[-1] for call in sets] == [
        '[([16777250, 0, 0, 0],), ([83886080, 0, 0, 0],), ([268435531, 268435532, 0, 0],)]'
        ], out['calls']
    assert out['errors'] == [], out['errors']
    return True


def test_removal_puts_meta_back_once_and_deletes_the_kwinrc_key():
    with _fake_kde(keys={LAUNCHER: [ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.remove_tweaks_KDE)
    assert [call[-1] for call in _launcher_sets(out['calls'])] == [
        '[([16777250, 0, 0, 0],), ([150994992, 0, 0, 0],)]'], out['calls']
    assert out['state']['keys'][LAUNCHER] == [META, ALT_F1], out['state']
    kwinrc_calls = _kwinrc_meta_calls(out['calls'])
    assert [call[-1] for call in kwinrc_calls] == ['--delete'], out['calls']
    assert out['errors'] == [], out['errors']
    assert REENABLED_LINE in out['printed'], out['printed']

    # Meta present already: no setter call, and Meta is on the launcher.
    with _fake_kde(keys={LAUNCHER: [META, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]}) as out:
        _run(installer.remove_tweaks_KDE)
    assert _launcher_sets(out['calls']) == [], out['calls']
    assert REENABLED_LINE in out['printed'], out['printed']
    assert out['errors'] == [], out['errors']
    return True


def test_older_plasma_writes_kwinrc_and_sets_no_shortcut():
    # The launcher action without a Meta default key (Plasma 6.0 or 6.1), and no action at all.
    for keys, defaults in (({LAUNCHER: [ALT_F1]}, {LAUNCHER: [ALT_F1]}), ({}, {})):
        with _fake_kde(keys=keys, defaults=defaults) as out:
            _run(installer.apply_tweaks_KDE)
        assert _launcher_sets(out['calls']) == [], out['calls']
        kwinrc_calls = _kwinrc_meta_calls(out['calls'])
        assert kwinrc_calls == [['kwriteconfig6', '--file', 'kwinrc', '--group',
                                    'ModifierOnlyShortcuts', '--key', 'Meta', '']], out['calls']
        assert META_LINE in out['printed'], out['printed']
        assert out['errors'] == [], out['errors']

        with _fake_kde(keys=keys, defaults=defaults) as out:
            _run(installer.remove_tweaks_KDE)
        assert _launcher_sets(out['calls']) == [], out['calls']
        assert [call[-1] for call in _kwinrc_meta_calls(out['calls'])] == ['--delete'], out['calls']
        assert REENABLED_LINE in out['printed'], out['printed']
        assert out['errors'] == [], out['errors']
    return True


def test_unreadable_service_writes_kwinrc_and_says_the_shortcut_was_not_read():
    # The service unreachable (every tool fails: helper exit 4) and no D-Bus tool at all
    # (helper exit 2).
    for fake_options in ({'FAKE_FAIL_TOOLS': 'gdbus,busctl,python3'}, {'tools': ()}):
        with _fake_kde(keys={LAUNCHER: [META, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]},
                        **fake_options) as out:
            _run(installer.apply_tweaks_KDE)
        assert _launcher_sets(out['calls']) == [], out['calls']
        assert len(_kwinrc_meta_calls(out['calls'])) == 1, out['calls']
        assert out['state']['keys'][LAUNCHER] == [META, ALT_F1], out['state']
        assert META_LINE not in out['printed'], out['printed']
        assert len(out['errors']) == 1, out['errors']
        assert "Wrote the Meta key setting to 'kwinrc'" in out['errors'][0], out['errors']
        assert "'activate application launcher' shortcut could not be read" in out['errors'][0]
        assert 'keeps opening the application launcher' in out['printed'], out['printed']
        assert 'setup_toshy.py apply-tweaks' in out['printed'], out['printed']
    return True


def test_removal_with_an_unreadable_service_deletes_kwinrc_and_does_not_claim_meta_is_back():
    for fake_options in ({'FAKE_FAIL_TOOLS': 'gdbus,busctl,python3'}, {'tools': ()}):
        with _fake_kde(keys={LAUNCHER: [ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]},
                        **fake_options) as out:
            _run(installer.remove_tweaks_KDE)
        assert _launcher_sets(out['calls']) == [], out['calls']
        assert [call[-1] for call in _kwinrc_meta_calls(out['calls'])] == ['--delete'], out['calls']
        assert out['state']['keys'][LAUNCHER] == [ALT_F1], out['state']
        assert REENABLED_LINE not in out['printed'], out['printed']
        assert len(out['errors']) == 1, out['errors']
        assert "Removed the Meta key setting from 'kwinrc'" in out['errors'][0], out['errors']
        assert "'activate application launcher' shortcut could not be read" in out['errors'][0]
        assert "'Activate Application Launcher' in System Settings" in out['printed']
        assert 'setup_toshy.py remove-tweaks' in out['printed'], out['printed']
    return True


def test_removal_with_a_set_that_does_not_take_reports_it_and_does_not_claim_meta_is_back():
    with _fake_kde(keys={LAUNCHER: [CTRL_ESC, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]},
                    FAKE_IGNORE_SET='activate application launcher') as out:
        _run(installer.remove_tweaks_KDE)
    assert len(_launcher_sets(out['calls'])) == 1, out['calls']
    assert out['state']['keys'][LAUNCHER] == [CTRL_ESC, ALT_F1], out['state']
    assert "Could not put the Meta key back" in out['errors'][0], out['errors']
    assert 'exit status 3' in out['errors'][0], out['errors']
    assert REENABLED_LINE not in out['printed'], out['printed']
    assert [call[-1] for call in _kwinrc_meta_calls(out['calls'])] == ['--delete'], out['calls']
    return True


def test_a_set_that_does_not_take_is_reported():
    with _fake_kde(keys={LAUNCHER: [META, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]},
                    FAKE_IGNORE_SET='activate application launcher') as out:
        _run(installer.apply_tweaks_KDE)
    assert len(_launcher_sets(out['calls'])) == 1, out['calls']
    assert len(out['errors']) == 2, out['errors']
    assert "Could not remove the Meta key" in out['errors'][0], out['errors']
    assert 'exit status 3' in out['errors'][0], out['errors']
    assert 'did not take the keys' in out['errors'][1], out['errors']
    assert META_LINE not in out['printed'], out['printed']
    return True


def test_busctl_alone_does_the_same():
    with _fake_kde(keys={LAUNCHER: [META, ALT_F1]}, defaults={LAUNCHER: [META, ALT_F1]},
                    tools=('busctl',)) as out:
        _run(installer.apply_tweaks_KDE)
    assert out['state']['keys'][LAUNCHER] == [ALT_F1], out['state']
    assert {call[0] for call in out['calls'] if call[0] in standins.STANDIN_TOOLS} == {'busctl'}
    assert out['errors'] == [], out['errors']
    return True


def test_plasma_5_apply_runs_only_the_kwinrc_step_as_before():
    for surroundings in PLASMA_5_SURROUNDINGS:
        with _fake_kde(plasma_major='5', **surroundings) as out:
            _run(installer.apply_tweaks_KDE)
        assert out['helper_runs'] == [], (surroundings, out['helper_runs'])
        assert out['calls'] == PLASMA_5_APPLY_CALLS, (surroundings, out['calls'])
        assert out['printed'] == PLASMA_5_APPLY_PRINTED, (surroundings, out['printed'])
        assert out['errors'] == [], (surroundings, out['errors'])
    return True


def test_plasma_5_removal_runs_only_the_kwinrc_steps_as_before():
    for surroundings in PLASMA_5_SURROUNDINGS:
        with _fake_kde(plasma_major='5', **surroundings) as out:
            _run(installer.remove_tweaks_KDE)
        assert out['helper_runs'] == [], (surroundings, out['helper_runs'])
        assert out['calls'] == PLASMA_5_REMOVE_CALLS, (surroundings, out['calls'])
        assert out['printed'] == PLASMA_5_REMOVE_PRINTED, (surroundings, out['printed'])
        assert out['errors'] == [], (surroundings, out['errors'])
    return True


def main() -> int:
    test_fns = [
        test_plasma_62_and_later_removes_meta_and_keeps_alt_f1,
        test_three_keys_with_meta_in_the_middle_keep_the_other_two_in_order,
        test_removal_puts_meta_back_once_and_deletes_the_kwinrc_key,
        test_older_plasma_writes_kwinrc_and_sets_no_shortcut,
        test_unreadable_service_writes_kwinrc_and_says_the_shortcut_was_not_read,
        test_removal_with_an_unreadable_service_deletes_kwinrc_and_does_not_claim_meta_is_back,
        test_removal_with_a_set_that_does_not_take_reports_it_and_does_not_claim_meta_is_back,
        test_a_set_that_does_not_take_is_reported,
        test_busctl_alone_does_the_same,
        test_plasma_5_apply_runs_only_the_kwinrc_step_as_before,
        test_plasma_5_removal_runs_only_the_kwinrc_steps_as_before,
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
