#!/usr/bin/env python3
"""
tests/test_plasma_tweaks_apply.py

Tests for how the Plasma tweaks reach programs that are running: the KConfig change signal of
'scripts/plasma-krunner-fixer.sh' and the 'notifyChange' signal of the installer's single-click
tweak. The programs they call are the stand-ins of 'plasma_dbus_standins.py' and recorders in a
scratch folder that is the whole PATH; nothing reaches a real session.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import sys
import shutil
import tempfile
import contextlib
import subprocess

from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
sys.dont_write_bytecode = True

import plasma_dbus_standins as standins             # noqa: E402
from test_kde_meta_key_tweak import installer       # noqa: E402

KRUNNER_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'plasma-krunner-fixer.sh')
TYPING_KEY = 'ActivateWhenTypingOnDesktop'


@contextlib.contextmanager
def _scratch(tools):
    """Yields (environment, log path) with the stand-ins named in 'tools' on the PATH."""
    root = tempfile.mkdtemp(prefix='toshy-tweaks-apply-')
    try:
        bin_dir = standins.make_standin_bin(os.path.join(root, 'bin'), tools)
        state_path, log_path = os.path.join(root, 'state.json'), os.path.join(root, 'log')
        standins.write_state(state_path)
        yield standins.standin_env(bin_dir, state_path, log_path), log_path
    finally:
        shutil.rmtree(root)


def _run_krunner_script(kde_version, tools, **extra):
    """Returns (output, the calls it made)."""
    with _scratch(tools) as (env, log_path):
        env.update(KDE_SESSION_VERSION=kde_version, **extra)
        proc = subprocess.run([shutil.which('bash'), KRUNNER_SCRIPT], env=env, timeout=60,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True)
        assert proc.returncode == 0, proc.stdout
        return proc.stdout, standins.read_log(log_path)


def _written_keys(calls):
    return {call[call.index('--key') + 1] for call in calls if call[0].startswith('kwriteconfig')}


def test_krunner_signal_comes_last_and_names_the_groups():
    for kde_version in ('6', '5'):
        output, calls = _run_krunner_script(kde_version, ('gdbus', 'busctl'))
        assert [call[0] for call in calls].count('gdbus') == 1, calls
        assert calls[-1][:2] == ['gdbus', 'emit'], calls[-1]
        payload = calls[-1][-1]
        name_bytes = ','.join(str(byte) for byte in TYPING_KEY.encode())
        assert payload == (f"@a{{saay}} {{'General': [[{name_bytes}]], 'Plugins': [], "
                            "'Plugins\\u001dFavorites': []}"), payload
        assert 'they apply now' in output, output
    return True


def test_krunner_signal_through_busctl_when_gdbus_fails():
    output, calls = _run_krunner_script('6', ('gdbus', 'busctl'), FAKE_FAIL_TOOLS='gdbus')
    name_bytes = [str(byte) for byte in TYPING_KEY.encode()]
    assert calls[-1] == ['busctl', '--user', 'emit', '/krunnerrc', 'org.kde.kconfig.notify',
                            'ConfigChanged', 'a{saay}', '3', 'General', '1', str(len(name_bytes)),
                            *name_bytes, 'Plugins', '0', 'Plugins\x1dFavorites', '0'], calls[-1]
    assert 'they apply now' in output, output
    return True


def test_krunner_without_a_tool_says_next_login():
    output, _ = _run_krunner_script('5', ())
    assert 'at the next login' in output and 'apply now' not in output, output
    return True


def test_krunner_key_names_of_each_plasma():
    common = {TYPING_KEY, 'browserhistoryEnabled', 'browsertabsEnabled',
                'org.kde.activities2Enabled', 'plugins'}
    _, calls = _run_krunner_script('5', ('gdbus',))
    assert _written_keys(calls) == common | {
        'HistoryEnabled', 'bookmarksEnabled', 'recentdocumentsEnabled', 'webshortcutsEnabled'}
    _, calls = _run_krunner_script('6', ('gdbus',))
    assert _written_keys(calls) == common | {
        'historyBehavior', 'krunner_bookmarksrunnerEnabled', 'krunner_recentdocumentsEnabled',
        'krunner_webshortcutsEnabled'}
    return True


def test_single_click_signal():
    """gdbus first, then dbus-send (a recorder here), then False with neither."""
    for tools, removed, expected in (
        (('gdbus',), None, ['gdbus', 'emit', '--session', '--object-path', '/KGlobalSettings',
                    '--signal', 'org.kde.KGlobalSettings.notifyChange', '3', '0']),
        ((), None, ['dbus-send', '--session', '--type=signal', '/KGlobalSettings',
                    'org.kde.KGlobalSettings.notifyChange', 'int32:3', 'int32:0']),
        ((), 'dbus-send', None),
    ):
        with _scratch(tools) as (env, log_path):
            if removed:
                os.remove(os.path.join(env['PATH'], removed))
            with mock.patch.dict(os.environ, env, clear=True):
                sent = installer.notify_KDE_mouse_settings()
            assert sent is (expected is not None), tools
            assert standins.read_log(log_path) == ([expected] if expected else []), tools
    return True


def main() -> int:
    test_fns = [
        test_krunner_signal_comes_last_and_names_the_groups,
        test_krunner_signal_through_busctl_when_gdbus_fails,
        test_krunner_without_a_tool_says_next_login,
        test_krunner_key_names_of_each_plasma,
        test_single_click_signal,
    ]
    passed = 0
    for test_fn in test_fns:
        try:
            result = test_fn() is True
        except AssertionError as failure:
            result = False
            print(f'  {failure}')
        print(f"{'PASS' if result else 'FAIL'}: {test_fn.__name__}")
        passed += result
    print(f'{passed} of {len(test_fns)} passed')
    return 0 if passed == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
