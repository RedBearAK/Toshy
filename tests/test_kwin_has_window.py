#!/usr/bin/env python3
"""
tests/test_kwin_has_window.py

The Toshy KWin D-Bus service says in its GetActiveWindow reply whether it has a window: the
entry 'has_window', a boolean on the wire. The real service runs on a private dbus-daemon (the
bench of 'tests/test_kwin_load_by_path.py') and is asked with dbus-python, as the keymapper does.
The script reload ('toshy_kwin_script_reload.py') reads the same reply from the output of a command
line tool; it gets that output here in each tool's form, with the entries in every order. Each
vendored keymapper's own provider class reads the reply from the bus.

The bench needs a Python with 'gi', 'dbus' and 'cffi' and a 'dbus-daemon'; skipped without them.
"""
__version__ = '20261225'

import os
import sys
import json
import itertools
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, TESTS_DIR     # noqa: E402
from tests.test_companion_stop_signal import child_python, private_bus     # noqa: F401 (fixtures)
from tests.test_kwin_load_by_path import bench                              # noqa: F401 (fixture)

SERVICE_DIR     = os.path.join(SHIPPED_DIR, 'kwin-dbus-service')
VENDORS_DIR     = os.path.join(REPO_DIR, 'vendors')

for folder in (TESTS_DIR, SERVICE_DIR):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import kwin_reload_standins                     # noqa: E402
import toshy_kwin_script_reload as reload_mod   # noqa: E402

SERVICE         = ('org.toshy.Plasma', '/org/toshy/Plasma', 'org.toshy.Plasma')
NO_DATA_LST     = ['NO_DATA', 'NO_DATA', 'NO_DATA']
KATE_LST        = ['notes.txt \u2014 Kate', 'org.kde.kate', 'kate']
FIELDS          = ('caption', 'resource_class', 'resource_name')

CALL_CODE = r'''
import sys, json, dbus
service, args = json.loads(sys.argv[1]), sys.argv[2:]
bus = dbus.SessionBus()
if args:
    bus.call_blocking(*service, 'NotifyActiveWindow', 'sss', args, timeout=5)
reply = bus.call_blocking(*service, 'GetActiveWindow', '', (), timeout=5)
print(json.dumps({key: [type(value).__name__, value] for key, value in reply.items()}))
'''

# One query of a vendored keymapper's provider: its answer, and the error lines it logged. The
# sway and i3 provider's 'i3ipc' is a stand-in; everything the KWin provider uses is real.
PROVIDER_CODE = r'''
import sys, json, types
sys.modules['i3ipc'] = types.ModuleType('i3ipc')
sys.modules['i3ipc'].Con = object
sys.path.insert(0, sys.argv[1])
from xwaykeyz.lib import window_context
assert window_context.__file__.startswith(sys.argv[1]), window_context.__file__
errors = []
window_context.error = lambda *args, **kwargs: errors.append(' '.join(map(str, args)))
answer = window_context.Wl_KWin_WindowContext().get_window_context()
print('ANSWER ' + json.dumps([answer, errors]))
'''


def ask(bench, *report):                                                    # noqa: F811
    """The service's reply, key -> [dbus type, value], after a window report when one is given"""
    result = subprocess.run([bench.python, '-I', '-B', '-c', CALL_CODE, json.dumps(SERVICE),
                             *report], env=bench.env, cwd=str(bench.tmp_path),
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, (result.stderr, bench.service.read())
    return json.loads(result.stdout)


def reply_of(values, has_window):
    """What ask() returns for these strings; dbus-python's Boolean is an int in JSON"""
    expected = {key: ['String', value] for key, value in zip(FIELDS, values)}
    return dict(expected, has_window=['Boolean', int(has_window)])


def test_has_window_follows_the_reports_and_kwin(bench):                    # noqa: F811
    """The guard that no Toshy release has a service without what its keymapper expects: every
    reply has a real boolean 'has_window', before any report, after one and after
    forget_window(). The keymapper logs an error when the entry is missing."""
    kwin = bench.kwin(window=False)
    service = bench.start_service()
    service.wait_for('waiting for its first report')
    at_start = ask(bench)
    assert at_start == reply_of(NO_DATA_LST, False)
    assert at_start['resource_class'][1] in reload_mod.PLACEHOLDER_CLASSES
    assert ask(bench, *KATE_LST) == reply_of(KATE_LST, True)
    # KWin ends: the service calls forget_window()
    kwin.close()
    service.wait_for('has no owner any more')
    forgotten = ask(bench)
    assert forgotten == reply_of(NO_DATA_LST, False)
    assert forgotten['resource_class'][1] in reload_mod.PLACEHOLDER_CLASSES
    # A reported window that has the placeholder's name is a window, and so is one without names
    assert ask(bench, *NO_DATA_LST) == reply_of(NO_DATA_LST, True)
    assert ask(bench, '', '', '') == reply_of(['', '', ''], True)
    assert ask(bench) == reply_of(['', '', ''], True)


@pytest.mark.parametrize('vendored', ['xwaykeyz-main', 'xwaykeyz-dev_beta'])
def test_vendored_keymapper_understands_the_service(bench, vendored):       # noqa: F811
    """The guard that a release's service and its vendored keymappers fit together"""
    def provider_answer():
        source_dir = os.path.join(VENDORS_DIR, vendored, 'src')
        result = subprocess.run([bench.python, '-I', '-B', '-c', PROVIDER_CODE, source_dir],
                                env=bench.env, cwd=str(bench.tmp_path), capture_output=True,
                                text=True, timeout=20)
        assert result.returncode == 0, (result.stderr, bench.service.read())
        lines = [line for line in result.stdout.splitlines() if line.startswith('ANSWER ')]
        answer, errors = json.loads(lines[-1].split(' ', 1)[1])
        assert not [line for line in errors if 'has_window' in line], errors
        return answer

    kwin = bench.kwin(window=False)
    service = bench.start_service()
    service.wait_for('waiting for its first report')
    assert provider_answer()['wndw_ctxt_error'] is True
    for report in (KATE_LST, NO_DATA_LST, ['', 'org.kde.plasmashell', 'plasmashell']):
        ask(bench, *report)
        assert provider_answer() == {'wm_class': report[1], 'wm_name': report[0],
                                     'wndw_ctxt_error': False}
    kwin.close()
    service.wait_for('has no owner any more')
    assert provider_answer()['wndw_ctxt_error'] is True


def test_reload_reads_the_class_in_any_order_of_the_entries():
    for tool in kwin_reload_standins.STANDIN_TOOLS:
        for resource_class, has_window in (('org.kde.kate', True), ('NO_DATA', False),
                                           ('NO_DATA', True), ('', True)):
            entries = [('caption', 'has_window: false, "quoted"'),
                       ('resource_class', resource_class), ('resource_name', 'kate'),
                       ('has_window', has_window)]
            for ordered in itertools.permutations(entries):
                text = kwin_reload_standins.format_entries(tool, ordered)
                reloader = reload_mod.KWinScriptReloader(
                    print, **{f"{tool.replace('-', '_')}_cmd": tool},
                    runner=lambda cmd_lst, **kwargs:
                        subprocess.CompletedProcess(cmd_lst, 0, text, ''))
                assert reloader.active_window_class() == (True, resource_class), text

# End of file #
