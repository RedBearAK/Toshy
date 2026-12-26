#!/usr/bin/env python3
"""
tests/test_kwin_load_by_path.py

The Toshy KWin D-Bus service has KWin load the shipped KWin script by path once it owns its bus
name. These tests run the real service script on a private dbus-daemon against a stand-in KWin
('tests/kwin_scripting_standin.py', a process of its own) and look at the calls KWin got, the
window the service then answers with, and the service's log lines.

Stand-ins inside the service's process: the start gate (says "start"), the keymapper's logger
(print), the write to '/proc/self/comm', and the KWin script setup, which is a small script that
says it started and then waits until the test ends it or for SIGTERM; the loader's stop() says that
it ran. The time limits are shortened
where a test waits for one to pass, and only the limits it waits for; anything else is waited for by
its event. The names, the order of the calls and the retry pauses are the real ones.
To see whether the tests hold on a slow machine, run them with 'KWIN_STANDIN_SLOW_S=0.4', which
makes the stand-in KWin take that long over each call.

The children need a Python with 'gi', 'dbus' and 'cffi' and a 'dbus-daemon' (as in
'tests/test_companion_stop_signal.py', whose fixtures are used); skipped without them.
"""
__version__ = '20261225'

import os
import sys
import json
import time
import signal
import selectors
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402
from tests.test_companion_stop_signal import child_python, private_bus     # noqa: F401 (fixtures)

SERVICE_PATH    = os.path.join(SHIPPED_DIR, 'kwin-dbus-service', 'toshy_kwin_dbus_service.py')
STANDIN_PATH    = os.path.join(TESTS_DIR, 'kwin_scripting_standin.py')
MAIN_JS         = os.path.join(SHIPPED_DIR, 'kwin-script', 'kde5_kde6_merged',
                               'toshy-dbus-notifyactivewindow', 'contents', 'code', 'main.js')
FIRST_NAME      = 'toshy-dbus-notifyactivewindow'
SECOND_NAME     = 'toshy-dbus-notifyactivewindow-by-path'
# The calls of one try, up to a name that KWin keeps
FULL_LOAD       = ['unloadScript', 'unloadScript', 'loadScript', 'start', 'isScriptLoaded']

REACH_LIMIT_S   = 15.0
EXIT_LIMIT_S    = 2.5
SHORT_TICKS     = {'TICK_S': 0.1}
REPORT_LIMIT    = dict(SHORT_TICKS, REPORT_LIMIT_S=1.2)     # for a script that never reports
REFUSED_LIMIT   = dict(SHORT_TICKS, REFUSED_LIMIT_S=2.0)    # for one that is never loaded

RUNNER_CODE = r'''
import os, sys, json, types, builtins, runpy
toshy_dir, service_path, options = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
sys.path[:0] = [toshy_dir, os.path.join(toshy_dir, 'kwin-dbus-service')]


def log_line(*args, **kwargs):
    print(*args, flush=True)


for name in ('xwaykeyz', 'xwaykeyz.lib', 'xwaykeyz.lib.logger'):
    sys.modules[name] = types.ModuleType(name)
sys.modules['xwaykeyz'].lib = sys.modules['xwaykeyz.lib']
sys.modules['xwaykeyz.lib'].logger = sys.modules['xwaykeyz.lib.logger']
sys.modules['xwaykeyz.lib.logger'].__dict__.update(debug=log_line, error=log_line, VERBOSE=False)

from toshy_common import companion_gate
companion_gate.gate_companion = lambda *args: (
    companion_gate.CompanionVerdict(companion_gate.VERDICT_START, 'stand-in gate'), None)

import toshy_kwin_script_loader as loader_mod
import toshy_kwin_setup_child as child_mod
for constant, value in options['constants'].items():
    assert hasattr(loader_mod, constant), constant
    setattr(loader_mod, constant, value)
real_init = child_mod.SetupChild.__init__


def init_with_standin(self, setup_path, *args, **kwargs):
    assert os.path.isfile(setup_path), setup_path
    real_init(self, options['setup_path'], *args, **kwargs)


child_mod.SetupChild.__init__ = init_with_standin
real_stop = loader_mod.KWinScriptLoader.stop


def stop_with_line(self):
    real_stop(self)
    print('LOADER stopped', flush=True)


loader_mod.KWinScriptLoader.stop = stop_with_line
real_open = builtins.open
builtins.open = lambda file, *args, **kwargs: real_open(
    os.devnull if file == '/proc/self/comm' else file, *args, **kwargs)
runpy.run_path(service_path, run_name='__main__')
'''

SETUP_CODE = r'''
import os, sys, time, signal


def on_term(signum, frame):
    print('SETUP got SIGTERM', flush=True)
    os._exit(0)


signal.signal(signal.SIGTERM, on_term)
print('SETUP started', len(sys.argv), flush=True)
gives_up_at = time.monotonic() + 60
while not os.path.exists(os.environ['SETUP_END_FILE']) and time.monotonic() < gives_up_at:
    time.sleep(0.02)
print('SETUP ends', flush=True)
'''

ASK_CODE = r'''
import sys, dbus
bus = dbus.SessionBus()
reply = bus.call_blocking('org.toshy.Plasma', '/org/toshy/Plasma', 'org.toshy.Plasma',
                            'GetActiveWindow', '', (), timeout=5)
print(reply['resource_class'], reply['caption'], sep='|')
'''

HOLD_NAME_CODE = r'''
import sys, time, dbus
bus = dbus.SessionBus()
assert bus.request_name('org.toshy.Plasma', 0) == 1
print('HOLDING', flush=True)
sys.stdin.readline()
'''


class Child:
    """A child process whose output (stdout and stderr) is collected"""

    def __init__(self, cmd_lst, env, cwd):
        self.output     = b''
        self.process    = subprocess.Popen(cmd_lst, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, env=env, cwd=cwd)
        self.selector   = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def read(self, seconds=0.0):
        """Collect what comes within 'seconds'"""
        deadline = time.monotonic() + seconds
        while True:
            left = max(0.0, deadline - time.monotonic())
            for _key, _events in self.selector.select(timeout=min(left, 0.05)):
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    return self.text()
                self.output += chunk
            if left == 0.0:
                return self.text()

    def text(self):
        return self.output.decode('utf-8', 'replace')

    def wait_for(self, wanted, count=1, limit=REACH_LIMIT_S):
        deadline = time.monotonic() + limit
        while self.read(0.02).count(wanted) < count:
            assert time.monotonic() < deadline and self.process.poll() is None, \
                f"no {count} x '{wanted}' within {limit} s:\n{self.text()}"
        return self.text()

    def read_to_end(self, limit=REACH_LIMIT_S):
        """Collect the output until every process that writes to it has ended"""
        deadline = time.monotonic() + limit
        while True:
            assert time.monotonic() < deadline, f"output still open after {limit} s:\n{self.text()}"
            if self.selector.select(timeout=0.05):
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    return self.text()
                self.output += chunk

    def close(self):
        if self.process.stdout.closed:
            return
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.read(0.1)
        self.selector.close()
        self.process.stdin.close()
        self.process.stdout.close()


class KWin(Child):
    """One stand-in KWin process"""

    def do(self, verb, **fields):
        done = f'"done": "{verb}"'
        count = self.read().count(done)
        self.process.stdin.write(json.dumps(dict(fields, do=verb)).encode() + b'\n')
        self.process.stdin.flush()
        self.wait_for(done, count + 1)

    def calls(self):
        """(method, arguments, result) of each call served so far"""
        lines = [json.loads(line) for line in self.read().splitlines() if line.startswith('{')]
        return [(line['call'], line['args'], line['result']) for line in lines if 'call' in line]

    def methods(self):
        return [method for method, _args, _result in self.calls()]


class Bench:
    def __init__(self, python, bus_address, tmp_path):
        self.python, self.tmp_path = python, tmp_path
        self.setup_end_file = tmp_path / 'setup-may-end'
        self.env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=bus_address,
                        SETUP_END_FILE=str(self.setup_end_file))
        self.setup_end_file.touch()
        for name in ('PYTHONPATH', 'TOSHY_PYTHON'):
            self.env.pop(name, None)
        self.children = []
        self.service = None
        for name, code in (('runner', RUNNER_CODE), ('setup', SETUP_CODE), ('ask', ASK_CODE),
                           ('hold', HOLD_NAME_CODE)):
            (tmp_path / f'{name}.py').write_text(code)

    def child(self, kind, *args):
        child = kind([self.python, '-I', '-B', '-u', *args], self.env, str(self.tmp_path))
        self.children.append(child)
        return child

    def kwin(self, own=True, publish=True, **settings):
        kwin = self.child(KWin, STANDIN_PATH)
        kwin.wait_for('"up"')
        if settings:
            kwin.do('set', **settings)
        if publish:
            kwin.do('publish')
        if own:
            kwin.do('own')
        return kwin

    def start_service(self, limits=None, script=None):
        constants = dict(limits or {})
        if script is not None:
            constants['SCRIPT_REL_PATH'] = script
        options = {'constants': constants, 'setup_path': str(self.tmp_path / 'setup.py')}
        self.service = self.child(Child, str(self.tmp_path / 'runner.py'), SHIPPED_DIR,
                                  SERVICE_PATH, json.dumps(options))
        return self.service

    def hold_setup(self):
        """The setup stand-in runs until end_setup()"""
        self.setup_end_file.unlink()

    def end_setup(self):
        self.setup_end_file.touch()

    def window(self):
        """(resource class, caption) from the service's GetActiveWindow"""
        result = subprocess.run([self.python, '-I', '-B', str(self.tmp_path / 'ask.py')],
                                env=self.env, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, (result.stderr, self.service.read())
        return tuple(result.stdout.strip().split('|', 1))

    def close(self):
        for child in reversed(self.children):
            child.close()


@pytest.fixture
def bench(child_python, private_bus, tmp_path):                             # noqa: F811
    bench = Bench(child_python, private_bus, tmp_path)
    try:
        yield bench
    finally:
        bench.close()


def reported_as(name):
    return f"loaded by path as '{name}', reported the active window"


def shipped(name):
    return ('standin.app', f'{name} from {MAIN_JS}')


INSTALLED_WINDOW = ('standin.app', f'{FIRST_NAME} from installed')


# ------------------------------------------------------------------------ the load


@pytest.mark.parametrize('report_after', [0, None, 0.4],
                         ids=['report-after-reply', 'report-before-reply', 'late-report'])
def test_load_at_service_start(bench, report_after):
    kwin = bench.kwin(report_after=report_after)
    service = bench.start_service()
    service.wait_for(reported_as(FIRST_NAME))
    assert kwin.calls() == [('unloadScript', [FIRST_NAME], 0), ('unloadScript', [SECOND_NAME], 0),
                            ('loadScript', [MAIN_JS, FIRST_NAME], 0), ('start', [], None),
                            ('isScriptLoaded', [FIRST_NAME], 1)]
    assert bench.window() == shipped(FIRST_NAME)
    # Further reports are taken as they come and lead to nothing more
    kwin.do('report')
    kwin.do('report')
    service.read(1.3)
    assert kwin.methods() == FULL_LOAD
    assert 'SETUP' not in service.text() and '(WW)' not in service.text(), service.text()


def test_enabled_installed_script_does_not_run_beside_ours_under_its_name(bench):
    kwin = bench.kwin(package='enabled')
    kwin.do('start')
    service = bench.start_service()
    service.wait_for(reported_as(FIRST_NAME))
    kwin.do('start')        # a KWin reconfigure later on
    assert kwin.calls()[0] == ('unloadScript', [FIRST_NAME], 1)
    # In one try: the load is sent only when the unloaded script is gone
    assert kwin.methods() == FULL_LOAD and 'refused' not in service.text(), service.text()
    assert bench.window() == shipped(FIRST_NAME)


def test_answer_before_the_first_report_is_the_placeholder(bench):
    kwin = bench.kwin(window=False)
    service = bench.start_service()
    service.wait_for('waiting for its first report')
    assert bench.window() == ('NO_DATA', 'NO_DATA')
    kwin.do('set', window=True)
    kwin.do('report')
    service.wait_for(reported_as(FIRST_NAME))
    assert bench.window() == shipped(FIRST_NAME)
    assert 'SETUP' not in service.text()


def test_kwin_arriving_late(bench):
    service = bench.start_service()
    service.wait_for("Waiting for KWin: its bus name 'org.kde.KWin' has no owner")
    kwin = bench.kwin()
    service.wait_for(reported_as(FIRST_NAME))
    assert kwin.methods() == FULL_LOAD
    assert bench.window() == shipped(FIRST_NAME)


@pytest.mark.parametrize('answer', ['UnknownObject', 'UnknownMethod'])
def test_scripting_object_missing_right_after_the_name_appears(bench, answer):
    service = bench.start_service()
    kwin = bench.kwin(publish=False)
    if answer == 'UnknownObject':
        kwin.do('set', unknown=True)
        kwin.do('publish')
        text = service.wait_for(answer)
        time.sleep(0.4)
        kwin.do('set', unknown=False)
    else:
        text = service.wait_for(answer)
        time.sleep(0.2)
        kwin.do('publish')
    assert "'unloadScript' was an error" in text, text
    service.wait_for(reported_as(FIRST_NAME))
    assert kwin.methods() == FULL_LOAD
    # One line for the same answer, however often it came
    assert service.text().count(answer) == 1 and 'SETUP' not in service.text()


def test_refused_load_is_tried_again_from_the_unload(bench):
    kwin = bench.kwin(refusals=3)
    service = bench.start_service()
    service.wait_for(reported_as(FIRST_NAME) + ' (try 4)')
    assert kwin.methods() == FULL_LOAD[:3] * 3 + FULL_LOAD
    assert [result for method, _, result in kwin.calls() if method == 'loadScript'] == [-1, -1, -1, 0]
    assert 'SETUP' not in service.text()


def test_disabled_installed_script_leads_to_the_second_name(bench):
    kwin = bench.kwin(package='disabled')
    service = bench.start_service()
    service.wait_for(reported_as(SECOND_NAME))
    assert [args[1] for method, args, _ in kwin.calls() if method == 'loadScript'] == \
        [FIRST_NAME, SECOND_NAME]
    assert bench.window() == shipped(SECOND_NAME)
    # The next service instance ends the copy the first one left in KWin
    service.process.terminate()
    assert service.process.wait(timeout=EXIT_LIMIT_S) == 0
    kwin.do('set', package=None)
    count = len(kwin.calls())
    bench.start_service().wait_for(reported_as(FIRST_NAME))
    assert kwin.calls()[count:count + 2] == [('unloadScript', [FIRST_NAME], 0),
                                             ('unloadScript', [SECOND_NAME], 1)]


def test_script_unloaded_while_its_report_is_awaited(bench):
    kwin = bench.kwin(window=False)
    service = bench.start_service(SHORT_TICKS)
    service.wait_for('waiting for its first report')
    kwin.wait_for('"ran"')      # else the first script can still find the window
    kwin.do('set', package='disabled', window=True)
    kwin.do('start')
    service.wait_for(reported_as(SECOND_NAME))
    assert bench.window() == shipped(SECOND_NAME)


def test_lost_answer_during_the_wait_does_not_unload_the_script(bench):
    kwin = bench.kwin(window=False, delays={'isScriptLoaded': [0, None, 0.1, None]})
    service = bench.start_service(dict(SHORT_TICKS, CALL_LIMIT_S=1.5))
    service.wait_for("'isScriptLoaded' was an error")
    kwin.wait_for('"call": "isScriptLoaded"', 5)
    kwin.do('set', window=True)
    kwin.do('report')
    service.wait_for(reported_as(FIRST_NAME))
    assert kwin.methods()[:5] == FULL_LOAD
    assert set(kwin.methods()[5:]) == {'isScriptLoaded'}, kwin.methods()


@pytest.mark.parametrize('dropped', [False, True], ids=['kept', 'dropped'])
@pytest.mark.parametrize('method', ['start', 'isScriptLoaded'])
def test_lost_answer_after_the_report(bench, method, dropped):
    # The script is not unloaded for it, but one that KWin dropped meanwhile is loaded again
    kwin = bench.kwin(delays={method: [None]})
    service = bench.start_service(dict(SHORT_TICKS, CALL_LIMIT_S=1.5))
    kwin.wait_for(f'"call": "{method}"')
    kwin.wait_for('"reported"')
    if dropped:
        kwin.do('set', package='disabled')
        kwin.do('start')
    name = SECOND_NAME if dropped else FIRST_NAME
    service.wait_for(reported_as(name))
    assert kwin.methods().count('loadScript') == (2 if dropped else 1), kwin.calls()
    assert kwin.calls()[-1] == ('isScriptLoaded', [name], 1)


# ------------------------------------------------------------------------ the fallback


def test_no_report_leads_to_one_setup(bench):
    kwin = bench.kwin(window=False)
    # Long enough for the line at 1 s
    service = bench.start_service(dict(SHORT_TICKS, REPORT_LIMIT_S=2.5))
    text = service.wait_for('SETUP ends')
    assert 'no report of an active window came within 2.5 s' in text, text
    assert text.index('Still waiting for the KWin script') < text.index('SETUP started'), text
    service.read(1.5)
    assert service.text().count('SETUP started') == 1, service.text()
    # The script stays loaded, and a window that comes later is taken
    assert kwin.methods().count('unloadScript') == 2
    kwin.do('set', window=True)
    kwin.do('report')
    service.wait_for('has come after all')
    assert bench.window() == shipped(FIRST_NAME)


def test_kwin_that_keeps_refusing_leads_to_one_setup(bench):
    kwin = bench.kwin(refusals=10000)
    service = bench.start_service(REFUSED_LIMIT)
    text = service.wait_for('SETUP ends')
    assert "KWin refused 'loadScript'" in text and 'KWin did not load the script in' in text, text
    # Asked at the end to start an installed script, and nothing more after that
    kwin.wait_for('"answered": "start"', 2)
    count = len(kwin.calls())
    service.read(1.5)
    assert len(kwin.calls()) == count and service.text().count('SETUP started') == 1
    assert kwin.methods()[-2:] == ['start', 'start'] and kwin.methods().count('start') == 2


def test_installed_script_runs_again_after_a_give_up(bench):
    # Each try unloaded it. The second KWin gets no setup, which would load it otherwise
    service = bench.start_service(REFUSED_LIMIT)
    for count in (1, 2):
        kwin = bench.kwin(own=False, refusals=10000, package='enabled')
        kwin.do('start')        # as KWin does at its own start
        kwin.do('own')
        service.wait_for('has come after all', count)
        assert kwin.calls()[0] == ('unloadScript', [FIRST_NAME], 1)
        assert bench.window() == INSTALLED_WINDOW
        kwin.close()
    assert service.text().count('SETUP started') == 1, service.text()
    assert 'not starting it again' in service.text(), service.text()


def test_installed_script_runs_again_in_a_kwin_that_was_stuck(bench):
    # It works off all calls at once then: the first start() comes before the script is dropped
    kwin = bench.kwin(package='enabled')
    kwin.do('start')
    kwin.wait_for('"reported"')
    kwin.process.send_signal(signal.SIGSTOP)
    service = bench.start_service(dict(REFUSED_LIMIT, CALL_LIMIT_S=0.6))
    service.wait_for('SETUP started')
    assert bench.window() == ('NO_DATA', 'NO_DATA')
    kwin.process.send_signal(signal.SIGCONT)
    service.wait_for('has come after all')
    assert bench.window() == INSTALLED_WINDOW
    assert set(kwin.methods()) == {'unloadScript', 'start'}, kwin.calls()


def test_calls_without_a_reply_lead_to_the_setup(bench):
    bench.kwin(delays={'unloadScript': [None] * 50})
    service = bench.start_service(dict(REFUSED_LIMIT, CALL_LIMIT_S=0.6))
    text = service.wait_for('SETUP started')
    assert "'unloadScript' was an error: 'org.freedesktop.DBus.Error.NoReply'" in text, text


@pytest.mark.parametrize('content', [None, '', 'folder'], ids=['missing', 'empty', 'folder'])
def test_file_that_cannot_be_loaded_is_not_given_to_kwin(bench, content):
    script = bench.tmp_path / 'main.js'
    if content == 'folder':
        script.mkdir()
    elif content is not None:
        script.write_text(content)
    kwin = bench.kwin()
    service = bench.start_service(script=str(script))
    text = service.wait_for('SETUP started')
    assert f"the KWin script file '{script}' " in text, text
    assert kwin.calls() == []


def test_file_that_goes_away_during_the_load_leads_to_the_setup(bench):
    # KWin takes the load, and drops the script after start(). One look can still find it loaded,
    # from which moment the limit for the report counts.
    script = bench.tmp_path / 'main.js'
    script.write_text('// a script')
    kwin = bench.kwin(delays={'loadScript': ['held']})
    limits = dict(REFUSED_LIMIT, REFUSED_LIMIT_S=4.0, REPORT_LIMIT_S=4.0)
    service = bench.start_service(limits, script=str(script))
    kwin.wait_for('"call": "loadScript"')
    script.unlink()
    kwin.do('answer')
    text = service.wait_for('SETUP started')
    assert f"KWin does not keep '{FIRST_NAME}' loaded" in text, text
    assert ('KWin did not load the script in' in text
            or 'the script is loaded, but no report' in text), text
    assert '"reported"' not in kwin.read(), text


def test_kwin_restart_during_the_setup_loads_at_once_and_never_starts_it_twice(bench):
    bench.hold_setup()
    first = bench.kwin(window=False)
    service = bench.start_service(REPORT_LIMIT)
    service.wait_for('SETUP started')
    first.close()
    second = bench.kwin()
    service.wait_for(reported_as(FIRST_NAME))
    assert bench.window() == shipped(FIRST_NAME)
    second.close()
    bench.kwin(window=False)
    text = service.wait_for('not starting it again')
    assert text.count('SETUP started') == 1 and 'SETUP ends' not in text, text
    bench.end_setup()
    service.wait_for('SETUP ends')


# ------------------------------------------------------------------------ KWin restarting


def test_window_of_an_ended_kwin_is_forgotten(bench):
    kwin = bench.kwin()
    service = bench.start_service()
    service.wait_for(reported_as(FIRST_NAME))
    assert bench.window() == shipped(FIRST_NAME)
    kwin.close()
    service.wait_for('has no owner any more')
    assert bench.window() == ('NO_DATA', 'NO_DATA')
    kwin = bench.kwin(window=False)
    service.wait_for('waiting for its first report')
    assert bench.window() == ('NO_DATA', 'NO_DATA')
    kwin.do('set', window=True)
    kwin.do('report')
    service.wait_for(reported_as(FIRST_NAME), 2)
    assert bench.window() == shipped(FIRST_NAME)


def test_kwin_restarts_at_irregular_intervals(bench):
    kwin = bench.kwin()
    service = bench.start_service()
    service.wait_for(reported_as(FIRST_NAME))
    for count, (up_s, gone_s) in enumerate([(0.0, 0.3), (0.9, 0.0), (0.05, 1.4), (0.0, 0.0)], 2):
        service.read(up_s)
        kwin.close()
        service.read(gone_s)
        kwin = bench.kwin(package=(None, 'enabled', 'disabled')[count % 3])
        service.wait_for('reported the active window', count)
        assert kwin.methods()[:5] == FULL_LOAD
        assert bench.window() == shipped(SECOND_NAME if count % 3 == 2 else FIRST_NAME)
    assert 'SETUP' not in service.text(), service.text()


@pytest.mark.parametrize('method', ['unloadScript', 'loadScript', 'start', 'isScriptLoaded'])
def test_kwin_ending_in_the_middle_of_a_load(bench, method):
    first = bench.kwin(delays={method: [None]}, window=False)
    # Without KWin for longer than a load may take: that is a wait, not a failed load
    limits = dict(SHORT_TICKS, REFUSED_LIMIT_S=4.0) if method == 'loadScript' else SHORT_TICKS
    service = bench.start_service(limits)
    first.wait_for(f'"call": "{method}"')
    first.close()
    if method == 'loadScript':
        service.read(5.0)
        assert 'SETUP' not in service.text() and 'trying again' not in service.text(), service.text()
    second = bench.kwin()
    service.wait_for(reported_as(FIRST_NAME))
    assert second.methods() == FULL_LOAD
    assert bench.window() == shipped(FIRST_NAME)


def test_late_reply_of_an_earlier_attempt_is_ignored(bench):
    # KWin's name goes and comes on the same connection while a call is open, so its late
    # reply does reach the service: a refusal, and the new attempt's own load is open then
    kwin = bench.kwin(refusals=1, delays={'loadScript': ['held', 'held']})
    service = bench.start_service()
    kwin.wait_for('"call": "loadScript"')
    kwin.do('release')
    kwin.do('own')
    kwin.wait_for('"call": "loadScript"', 2)
    kwin.do('answer')
    kwin.do('answer')
    service.wait_for(reported_as(FIRST_NAME))
    assert kwin.methods() == FULL_LOAD[:3] + FULL_LOAD
    assert 'refused' not in service.text(), service.text()


def test_reply_after_the_call_limit_is_ignored(bench):
    # The late reply comes while the next try waits for its own
    kwin = bench.kwin(delays={'loadScript': ['held', 'held']})
    service = bench.start_service({'CALL_LIMIT_S': 1.5})
    kwin.wait_for('"call": "loadScript"', 2)
    kwin.do('answer')
    kwin.do('answer')
    service.wait_for(reported_as(FIRST_NAME) + ' (try 2)')
    assert kwin.methods() == FULL_LOAD[:3] + FULL_LOAD
    assert 'NoReply' in service.text()


# ------------------------------------------------------------------------ the bus name, stops


def test_nothing_is_loaded_while_an_old_instance_holds_the_name(bench):
    kwin = bench.kwin()
    old = bench.child(Child, str(bench.tmp_path / 'hold.py'))
    old.wait_for('HOLDING')
    service = bench.start_service()
    service.wait_for("Waiting for the bus name 'org.toshy.Plasma'")
    assert kwin.calls() == []
    old.process.stdin.write(b'\n')
    old.process.stdin.flush()
    text = service.wait_for(reported_as(FIRST_NAME))
    assert "owns the bus name 'org.toshy.Plasma' after" in text, text
    assert kwin.methods() == FULL_LOAD
    assert bench.window() == shipped(FIRST_NAME)


# Where the service is when the signal comes, and what the stand-in KWin is made to do for it
STOP_POINTS = {
    'queued':       None,
    'no-kwin':      None,
    'unload-open':  dict(delays={'unloadScript': [None]}),
    'load-open':    dict(delays={'loadScript': [None]}),
    'start-open':   dict(delays={'start': [None]}, window=False),
    'retrying':     dict(refusals=10000),
    'no-report':    dict(window=False),
    'setup':        dict(window=False),
    'reported':     dict(),
}
STOP_CASES = [('queued', 'SIGTERM'), ('no-kwin', 'SIGINT'), ('unload-open', 'SIGQUIT'),
              ('load-open', 'SIGTERM'), ('start-open', 'SIGINT'), ('retrying', 'SIGTERM'),
              ('retrying', 'SIGQUIT'), ('no-report', 'SIGTERM'), ('no-report', 'SIGINT'),
              ('setup', 'SIGTERM'), ('setup', 'SIGQUIT'), ('setup', 'SIGINT'),
              ('reported', 'SIGQUIT')]


@pytest.mark.parametrize('point, signal_name', STOP_CASES,
                         ids=[f'{point}-{name}' for point, name in STOP_CASES])
def test_stop_ends_the_service_in_time(bench, point, signal_name):
    bench.hold_setup()
    if point == 'queued':
        bench.child(Child, str(bench.tmp_path / 'hold.py')).wait_for('HOLDING')
    kwin = None if STOP_POINTS[point] is None else bench.kwin(**STOP_POINTS[point])
    service = bench.start_service(REPORT_LIMIT if point == 'setup' else None)
    if point == 'queued':
        service.wait_for("Waiting for the bus name 'org.toshy.Plasma'")
    elif point == 'no-kwin':
        service.wait_for('Waiting for KWin')
    elif point.endswith('-open'):
        kwin.wait_for(f'"call": "{point.split("-")[0]}')
    else:
        service.wait_for({'retrying': "KWin refused 'loadScript'", 'setup': 'SETUP started',
                          'no-report': 'waiting for its first report',
                          'reported': reported_as(FIRST_NAME)}[point])
    sent_at = time.monotonic()
    service.process.send_signal(getattr(signal, signal_name))
    status = service.process.wait(timeout=EXIT_LIMIT_S)
    assert time.monotonic() - sent_at < EXIT_LIMIT_S
    if kwin is not None:
        kwin.close()
    text = service.read_to_end()
    assert status == 0 and f"Signal '{signal_name}' received. Exiting." in text, (status, text)
    assert 'Traceback' not in text and 'unexpected error' not in text, text
    assert text.count('SETUP started') == text.count('SETUP got SIGTERM') == int(point == 'setup'), text
    assert text.count('LOADER stopped') == 1, text

# End of file #
