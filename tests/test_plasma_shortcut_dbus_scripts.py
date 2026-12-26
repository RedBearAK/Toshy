#!/usr/bin/env python3
"""
tests/test_plasma_shortcut_dbus_scripts.py

Checks the shell side of the Plasma 6 shortcut rework:
- 'scripts/plasma-shortcut-keys.sh' (get, get-default, set with read-back) through gdbus,
  busctl and python3, in that order, with four integers in every key it sends;
- 'scripts/plasma-task-switcher-fixer.sh' on Plasma 6: the four "Walk Through Windows of
  Current Application" shortcuts set with 'setForeignShortcutKeys' and read back, the
  mismatch message, the fallback to 'kglobalshortcutsrc' with its next-login message, no
  '[TabBoxAlternative] DelayTime', and on Plasma 5 the same program calls as the script
  before the rework;
- 'scripts/kglobalaccel-current-app.sh' swap and reset from another folder.

Every program the scripts can reach is a stand-in from 'tests/plasma_dbus_standins.py' (the
PATH holds nothing else besides plain text tools), and the session bus address points at a
socket that does not exist. Nothing touches the desktop running the tests.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261221'

import os
import re
import sys
import ast
import shutil
import tempfile
import subprocess
import contextlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, TESTS_DIR     # noqa: E402

SCRIPTS_DIR = os.path.join(SHIPPED_DIR, 'scripts')
sys.path.insert(0, TESTS_DIR)
sys.dont_write_bytecode = True

import plasma_dbus_standins as standins     # noqa: E402

HELPER = os.path.join(SCRIPTS_DIR, 'plasma-shortcut-keys.sh')
FIXER = os.path.join(SCRIPTS_DIR, 'plasma-task-switcher-fixer.sh')
CURRENT_APP = os.path.join(SCRIPTS_DIR, 'kglobalaccel-current-app.sh')

WTWOCA = 'Walk Through Windows of Current Application'
ACTIONS = [WTWOCA, f'{WTWOCA} (Reverse)', f'{WTWOCA} Alternative', f'{WTWOCA} Alternative (Reverse)']
ALT_GRAVE, ALT_TILDE, META_GRAVE, META_TILDE = 134217824, 134217854, 268435552, 268435582

# The stock keys of Plasma 6.8 (main ones hold Alt and Meta keys, alternatives none), plus
# two other actions so the registry is not only the four under test.
STOCK_KEYS = {
    f'kwin|{WTWOCA}':                           [[ALT_GRAVE, 0, 0, 0], [META_GRAVE, 0, 0, 0]],
    f'kwin|{WTWOCA} (Reverse)':                 [[ALT_TILDE, 0, 0, 0], [META_TILDE, 0, 0, 0]],
    f'kwin|{WTWOCA} Alternative':               [],
    f'kwin|{WTWOCA} Alternative (Reverse)':     [],
    'kwin|Kill Window':                         [[352321536, 0, 0, 0]],
    'plasmashell|activate application launcher': [[16777250, 0, 0, 0], [150994992, 0, 0, 0]],
}

# The base script's calls on Plasma 5 under these stand-ins (scripts/plasma-task-switcher-fixer.sh
# at 8ead0cd, recorded once). The test also runs that script from git when the commit is there.
BASE_COMMIT = '8ead0cd'
# Left out: the one call the fixer no longer makes.
DROPPED_CALL = ['kwriteconfig5', '--file', 'kwinrc', '--group', 'Plugins', '--key', 'highlightwindowEnabled', 'false']
PLASMA5_BASE_CALLS = [
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox', '--key', 'ApplicationsMode', '1'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox', '--key', 'HighlightWindows', 'false'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox', '--key', 'LayoutName', 'big_icons'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox', '--key', 'DelayTime', '0'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBox', '--key', 'OrderMinimizedMode', '1'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBoxAlternative', '--key', 'HighlightWindows', 'false'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBoxAlternative', '--key', 'LayoutName', 'thumbnail_grid'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBoxAlternative', '--key', 'DelayTime', '0'],
    ['kwriteconfig5', '--file', 'kwinrc', '--group', 'TabBoxAlternative', '--key', 'OrderMinimizedMode', '1'],
    ['kwriteconfig5', '--file', 'kglobalshortcutsrc', '--group', 'kwin', '--key', WTWOCA,
        f'none,Alt+`,{WTWOCA}'],
    ['kwriteconfig5', '--file', 'kglobalshortcutsrc', '--group', 'kwin', '--key', f'{WTWOCA} (Reverse)',
        f'none,Alt+~,{WTWOCA} (Reverse)'],
    ['kwriteconfig5', '--file', 'kglobalshortcutsrc', '--group', 'kwin', '--key', f'{WTWOCA} Alternative',
        f'Alt+`,none,{WTWOCA} Alternative'],
    ['kwriteconfig5', '--file', 'kglobalshortcutsrc', '--group', 'kwin',
        '--key', f'{WTWOCA} Alternative (Reverse)', f'Alt+~,none,{WTWOCA} Alternative (Reverse)'],
    ['sleep', '0.5'],
    ['pgrep', 'kglobalaccel5'],
    ['killall', '-TERM', 'kglobalaccel5'],
    ['sleep', '2'],
    ['kstart5', '--windowclass', 'kglobalaccel', '--no-startup-id', 'kglobalaccel5'],
    ['sleep', '0.5'],
    ['gdbus', 'call', '--session', '--dest', 'org.kde.KWin', '--object-path', '/KWin',
        '--method', 'org.kde.KWin.reconfigure'],
    ['sleep', '0.5'],
]


@contextlib.contextmanager
def _sandbox(tools=standins.STANDIN_TOOLS, keys=None, **env_extra):
    """A scratch folder with the stand-ins, a registry in the stock state, and a run()
    that runs a command there and returns (exit status, output, calls)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-plasma-dbus-test-')
    bin_dir = standins.make_standin_bin(os.path.join(work_dir, 'bin'), tools)
    state_path = os.path.join(work_dir, 'state.json')
    log_path = os.path.join(work_dir, 'calls.log')
    defaults = {name: value for name, value in STOCK_KEYS.items()}
    standins.write_state(state_path, keys if keys is not None else dict(STOCK_KEYS), defaults)
    env = standins.standin_env(bin_dir, state_path, log_path, **env_extra)
    other_dir = os.path.join(work_dir, 'elsewhere')
    os.mkdir(other_dir)

    def run(cmd_lst, **more_env):
        open(log_path, 'w').close()
        run_env = dict(env)
        run_env.update({key: str(value) for key, value in more_env.items()})
        proc = subprocess.run(cmd_lst, env=run_env, cwd=other_dir, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)
        return proc.returncode, proc.stdout, standins.read_log(log_path)

    sandbox = {'run': run, 'state_path': state_path, 'work_dir': work_dir}
    try:
        yield sandbox
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _dbus_calls(calls, method_part):
    """The gdbus/busctl/python3 calls that name 'method_part', without the 'import dbus' check."""
    return [call for call in calls if call[0] in standins.STANDIN_TOOLS
            and any(method_part in arg for arg in call) and call[1:3] != ['-c', 'import dbus']]


def _gdbus_key_lists(call):
    """The key lists of a recorded gdbus set call, parsed from its GVariant text."""
    keys_text = call[-1].replace('@a(ai)', '').strip()
    return [list(item[0]) for item in ast.literal_eval(keys_text)]


def _all_sent_key_lists(calls):
    """Every key list sent by any tool in 'calls' (gdbus GVariant, busctl counts, python3 text)."""
    sent = []
    for call in calls:
        if call[0] == 'gdbus' and any('setForeignShortcutKeys' in arg or 'setShortcutKeys' in arg
                                        for arg in call):
            sent.extend(_gdbus_key_lists(call))
        elif call[0] == 'busctl' and 'setForeignShortcutKeys' in call:
            values = [arg for arg in call[1:] if not arg.startswith('--')][6:]
            rest = values[5:]
            count, pos = int(rest[0]), 1
            for _ in range(count):
                size = int(rest[pos])
                sent.append([int(value) for value in rest[pos + 1:pos + 1 + size]])
                pos += size + 1
        elif call[0] == 'python3' and call[1] == '-c' and call[3:4] == ['set']:
            sent.extend([int(value) for value in key.split(',')] for key in call[11:])
    return sent


# ---- the helper --------------------------------------------------------------------------

def test_helper_reads_and_sets_through_gdbus_with_four_integers():
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', HELPER, 'get', 'plasmashell',
                                            'activate application launcher'])
        assert status == 0, output
        assert output.split() == ['16777250,0,0,0', '150994992,0,0,0'], output
        assert calls == [['gdbus', 'call', '--session', '--timeout', '10', '--dest',
                            'org.kde.kglobalaccel', '--object-path', '/kglobalaccel', '--method',
                            'org.kde.KGlobalAccel.shortcutKeys',
                            "['plasmashell', 'activate application launcher', '', '']"]], calls

        # One integer, two, and four: every key goes out as four integers.
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', 'Kill Window',
                                            '201326688', '5,6', '1,2,3,4'])
        assert status == 0, output
        sets = _dbus_calls(calls, 'setForeignShortcutKeys')
        assert len(sets) == 1, calls
        assert sets[0][-1] == '[([201326688, 0, 0, 0],), ([5, 6, 0, 0],), ([1, 2, 3, 4],)]', sets
        assert len(_dbus_calls(calls, '.shortcutKeys')) == 1, calls
        assert output.split() == ['201326688,0,0,0', '5,6,0,0', '1,2,3,4'], output

        # More than four integers in one key is refused before any call.
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', 'Kill Window', '1,2,3,4,5'])
        assert status == 1 and calls == [], (status, output, calls)
    return True


def test_helper_clears_with_an_empty_list_and_compares_without_order():
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', WTWOCA])
        assert status == 0, output
        assert _dbus_calls(calls, 'setForeignShortcutKeys')[0][-1] == '@a(ai) []', calls
        state = standins.read_state(box['state_path'])
        assert state['keys'][f'kwin|{WTWOCA}'] == [], state
        # The service may keep an old key first; a set is checked without regard to order.
        state['keys']['plasmashell|activate application launcher'] = [[150994992, 0, 0, 0]]
        standins.write_state(box['state_path'], state['keys'], state['defaults'])
        status, output, calls = box['run'](['bash', HELPER, 'set', 'plasmashell',
                                            'activate application launcher', '16777250', '150994992'])
        assert status == 0, output
    return True


def test_helper_tool_order_gdbus_then_busctl_then_python():
    with _sandbox(tools=('busctl', 'python3')) as box:
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', f'{WTWOCA} Alternative',
                                            str(ALT_GRAVE)])
        assert status == 0, output
        assert [call[0] for call in calls] == ['busctl', 'busctl'], calls
        assert calls[0] == ['busctl', '--user', '--timeout=10', 'call', 'org.kde.kglobalaccel',
                            '/kglobalaccel', 'org.kde.KGlobalAccel', 'setForeignShortcutKeys',
                            'asa(ai)', '4', 'kwin', f'{WTWOCA} Alternative', '', '',
                            '1', '4', str(ALT_GRAVE), '0', '0', '0'], calls[0]
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', WTWOCA])
        assert status == 0, output
        assert calls[0][-6:] == ['4', 'kwin', WTWOCA, '', '', '0'], calls[0]

    with _sandbox(tools=('python3',)) as box:
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', f'{WTWOCA} Alternative',
                                            str(ALT_GRAVE)])
        assert status == 0, output
        real_calls = [call for call in calls if call[1:3] != ['-c', 'import dbus']]
        assert [call[0] for call in real_calls] == ['python3', 'python3'], calls
        assert real_calls[0][3:7] == ['set', 'setForeignShortcutKeys', 'kwin', f'{WTWOCA} Alternative']
        assert real_calls[0][11:] == [f'{ALT_GRAVE},0,0,0'], real_calls[0]

    # A failing gdbus hands the call to busctl.
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', HELPER, 'get', 'kwin', 'Kill Window'],
                                            FAKE_FAIL_TOOLS='gdbus')
        assert status == 0, output
        assert [call[0] for call in calls] == ['gdbus', 'busctl'], calls
        assert "through 'gdbus' failed" in output, output

    # python3 without the 'dbus' module does not count as a tool.
    with _sandbox(tools=('python3',)) as box:
        status, output, calls = box['run'](['bash', HELPER, 'get', 'kwin', 'Kill Window'],
                                            FAKE_NO_DBUS_MODULE=1)
        assert status == 2, output
        assert 'No tool to call the shortcut service' in output, output
    return True


def test_helper_read_back_mismatch_and_unreachable_service():
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', HELPER, 'set', 'kwin', 'Kill Window', '201326688'],
                                            FAKE_IGNORE_SET='Kill Window')
        assert status == 3, output
        assert "did not take the keys: asked for '201326688,0,0,0'" in output, output
        status, output, calls = box['run'](['bash', HELPER, 'get', 'kwin', 'Kill Window'],
                                            FAKE_FAIL_TOOLS='gdbus,busctl,python3')
        assert status == 4, output
        assert [call[0] for call in calls if call[1:3] != ['-c', 'import dbus']] == \
            ['gdbus', 'busctl', 'python3'], calls
    return True


# ---- the fixer on Plasma 6 ---------------------------------------------------------------

def _fixer_plasma6(box, **env_extra):
    return box['run'](['bash', FIXER], KDE_SESSION_VERSION=6, **env_extra)


def test_fixer_plasma6_sets_the_four_shortcuts_live_and_reads_them_back():
    with _sandbox() as box:
        status, output, calls = _fixer_plasma6(box)
        assert status == 0, output
        sets = _dbus_calls(calls, 'setForeignShortcutKeys')
        assert [call[-2:] for call in sets] == [
            [f"['kwin', '{WTWOCA}', '', '']", '@a(ai) []'],
            [f"['kwin', '{WTWOCA} (Reverse)', '', '']", '@a(ai) []'],
            [f"['kwin', '{WTWOCA} Alternative', '', '']", f'[([{ALT_GRAVE}, 0, 0, 0],)]'],
            [f"['kwin', '{WTWOCA} Alternative (Reverse)', '', '']", f'[([{ALT_TILDE}, 0, 0, 0],)]'],
        ], sets
        reads = _dbus_calls(calls, 'KGlobalAccel.shortcutKeys')
        assert [call[-1] for call in reads] == [f"['kwin', '{name}', '', '']" for name in ACTIONS], reads
        # Each set is followed by its read-back.
        kinds = [('set' if 'org.kde.KGlobalAccel.setForeignShortcutKeys' in call else 'read')
                    for call in calls if 'org.kde.kglobalaccel' in call]
        assert kinds == ['set', 'read'] * 4, kinds
        assert _dbus_calls(calls, 'setShortcutKeys') == [], calls
        assert not any('kglobalshortcutsrc' in call for call in calls), calls
        assert ['kwriteconfig6', '--file', 'kwinrc', '--group', 'TabBoxAlternative',
                '--key', 'DelayTime', '0'] not in calls, calls
        assert ['kwriteconfig6', '--file', 'kwinrc', '--group', 'TabBox',
                '--key', 'DelayTime', '0'] in calls, calls
        reconfigures = [call for call in calls if 'org.kde.KWin.reconfigure' in call]
        assert len(reconfigures) == 1, calls
        assert calls.index(reconfigures[0]) < calls.index(sets[0]), calls
        assert not any(name in call for call in calls for name in ('pgrep', 'killall', 'kstart5'))
        state = standins.read_state(box['state_path'])
        assert [state['keys'][f'kwin|{name}'] for name in ACTIONS] == \
            [[], [], [[ALT_GRAVE, 0, 0, 0]], [[ALT_TILDE, 0, 0, 0]]], state
        assert 'no logout needed' in output, output
        assert 'log out' not in output.lower(), output
    return True


def test_fixer_plasma6_reports_a_mismatch_plainly():
    with _sandbox() as box:
        status, output, calls = _fixer_plasma6(box, FAKE_IGNORE_SET=f'{WTWOCA} Alternative')
        assert status == 1, output
        assert f"Shortcut 'kwin' '{WTWOCA} Alternative' did not take the keys" in output, output
        assert 'Some shortcuts did not take the keys' in output, output
        assert 'no logout needed' not in output, output
        # The other three were still set.
        assert len(_dbus_calls(calls, 'setForeignShortcutKeys')) == 4, calls
    return True


def test_fixer_plasma6_without_a_tool_writes_the_rc_file_and_says_next_login():
    for tools, env_extra in (((), {}), (standins.STANDIN_TOOLS, {'FAKE_FAIL_TOOLS': 'gdbus,busctl,python3'})):
        with _sandbox(tools=tools) as box:
            status, output, calls = _fixer_plasma6(box, **env_extra)
            assert status == 0, output
            rc_writes = [call for call in calls if 'kglobalshortcutsrc' in call]
            # The same lines the Plasma 5 path writes, with 'kwriteconfig6'.
            assert [write[1:] for write in rc_writes] == [call[1:] for call in PLASMA5_BASE_CALLS
                                                            if 'kglobalshortcutsrc' in call], rc_writes
            assert [write[0] for write in rc_writes] == ['kwriteconfig6'] * 4, rc_writes
            assert 'they take effect at the next login' in output, output
            assert 'no logout needed' not in output, output
            assert 'MUST log out' not in output, output
    return True


# ---- four integers per key: over every recorded call and over the scripts' text ----------

def test_four_integers_in_every_key_sent_and_in_the_scripts():
    sent = []
    for tools in (standins.STANDIN_TOOLS, ('busctl',), ('python3',)):
        with _sandbox(tools=tools) as box:
            sent.extend(_all_sent_key_lists(_fixer_plasma6(box)[2]))
            for mode in ('swap', 'reset'):
                if 'gdbus' in tools:
                    sent.extend(_all_sent_key_lists(box['run'](['bash', CURRENT_APP, mode],
                                                                KDE_SESSION_VERSION=6)[2]))
            sent.extend(_all_sent_key_lists(box['run'](
                ['bash', HELPER, 'set', 'kwin', 'Kill Window', '7', '8,9', '1,2,3'])[2]))
    assert len(sent) >= 8, sent
    assert all(len(key) == 4 for key in sent), sent

    # Source-level fence: every key literal written in the scripts holds four integers.
    literal_rgx = re.compile(r'\(\[\s*(-?\d+(?:\s*,\s*-?\d+)*)\s*\],\)')
    for script in (FIXER, HELPER, CURRENT_APP):
        with open(script) as script_file:
            for line_no, line in enumerate(script_file, 1):
                for match in literal_rgx.finditer(line):
                    count = len(match.group(1).split(','))
                    assert count == 4, f"'{script}' line {line_no}: {count} integers in a key"
    return True


def test_no_script_calls_setShortcutKeys_or_qdbus_for_shortcuts():
    for script in (FIXER, HELPER, CURRENT_APP):
        with open(script) as script_file:
            code_lines = [line for line in script_file if not line.lstrip().startswith('#')]
        code = ''.join(code_lines)
        assert 'setShortcutKeys' not in code, script
        assert not re.search(r'qdbus\S*\s+org\.kde\.kglobalaccel', code), script
    return True


# ---- the fixer on Plasma 5: unchanged ----------------------------------------------------

def _base_fixer_text():
    """The fixer before the rework, from git, or None when the commit is not reachable."""
    try:
        proc = subprocess.run(['git', '-C', REPO_DIR, 'show', f'{BASE_COMMIT}:scripts/'
                                'plasma-task-switcher-fixer.sh'], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, universal_newlines=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def test_fixer_plasma5_path_makes_the_same_calls_as_before():
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', FIXER], KDE_SESSION_VERSION=5)
        assert status == 0, output
        assert calls == PLASMA5_BASE_CALLS, calls
        base_text = _base_fixer_text()
        if base_text is not None:
            base_path = os.path.join(box['work_dir'], 'base-fixer.sh')
            with open(base_path, 'w') as base_file:
                base_file.write(base_text)
            base_status, base_output, base_calls = box['run'](['bash', base_path],
                                                                KDE_SESSION_VERSION=5)
            assert base_calls.count(DROPPED_CALL) == 1, base_calls
            base_calls.remove(DROPPED_CALL)
            assert base_calls == calls, (base_calls, calls)
            assert base_status == status, (base_status, status)
    return True


# ---- kglobalaccel-current-app.sh ---------------------------------------------------------

def test_current_app_swap_and_reset_use_the_foreign_call_from_any_folder():
    with _sandbox() as box:
        status, output, calls = box['run'](['bash', CURRENT_APP, 'reset'], KDE_SESSION_VERSION=6)
        assert status == 0, output
        sets = [call for call in calls if call[0] == 'gdbus' and any(
                'setForeignShortcutKeys' in arg for arg in call)]
        assert len(sets) == 4, calls
        for call in sets:
            assert call[-2].startswith("['kwin', "), call
            assert call[-1] == '@a(ai) []' or call[-1].startswith('[(['), call
        by_action = {ast.literal_eval(call[-2])[1]: call[-1] for call in sets}
        assert by_action == {
            f'{WTWOCA} Alternative': '@a(ai) []',
            f'{WTWOCA} Alternative (Reverse)': '@a(ai) []',
            WTWOCA: f'[([{ALT_GRAVE}, 0, 0, 0],)]',
            f'{WTWOCA} (Reverse)': f'[([{ALT_TILDE}, 0, 0, 0],)]',
        }, by_action
        # The clears come before the sets, so no key is held by two actions at once.
        assert [call[-1] == '@a(ai) []' for call in sets] == [True, True, False, False], sets
        assert not any('setShortcutKeys' in arg for call in calls for arg in call), calls

        status, output, calls = box['run'](['bash', CURRENT_APP, 'swap'], KDE_SESSION_VERSION=6)
        assert status == 0, output
        state = standins.read_state(box['state_path'])
        assert [state['keys'][f'kwin|{name}'] for name in ACTIONS] == \
            [[], [], [[ALT_GRAVE, 0, 0, 0]], [[ALT_TILDE, 0, 0, 0]]], state
    return True


def main() -> int:
    test_fns = [
        test_helper_reads_and_sets_through_gdbus_with_four_integers,
        test_helper_clears_with_an_empty_list_and_compares_without_order,
        test_helper_tool_order_gdbus_then_busctl_then_python,
        test_helper_read_back_mismatch_and_unreachable_service,
        test_fixer_plasma6_sets_the_four_shortcuts_live_and_reads_them_back,
        test_fixer_plasma6_reports_a_mismatch_plainly,
        test_fixer_plasma6_without_a_tool_writes_the_rc_file_and_says_next_login,
        test_four_integers_in_every_key_sent_and_in_the_scripts,
        test_no_script_calls_setShortcutKeys_or_qdbus_for_shortcuts,
        test_fixer_plasma5_path_makes_the_same_calls_as_before,
        test_current_app_swap_and_reset_use_the_foreign_call_from_any_folder,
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
