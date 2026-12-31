#!/usr/bin/env python3
"""
tests/test_kwin_script_reload.py

Checks the reload of the installed Toshy KWin script
('kwin-dbus-service/toshy_kwin_script_reload.py', called from the end of
'kwin-dbus-service/toshy_kwin_script_setup.py', which the Toshy KWin D-Bus service starts once
when loading the shipped script by path brought no window report), and the load report in the
KWin script.

The D-Bus tools are stand-ins on a private PATH ('tests/kwin_reload_standins.py') that log
each call and answer from a scenario: real replies in the form of 'dbus-send', 'gdbus' and
'qdbus', an error reply, a reply that never comes, -1 from loadScript, false from
unloadScript, text that is no reply, and a service that holds a placeholder for good.
The checks: the calls come in the order unload, load, start and never as run() on a
script object; each wait ends at its bound, counted in time asked to sleep so that the
start of each stand-in does not shorten it on a busy machine; each failure leaves one log
line naming the call and its reply; the setup runs the kickstart script only when the
service still holds a placeholder.

The KWin script itself needs KWin. Here its text is checked (the load report goes through
the activation handler, the timer has a bound and is built inside try), and when 'node' is
installed the script also runs under node with stand-ins for KWin's globals. That KWin runs
it the same way is checked only in guests.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261230'

import os
import re
import sys
import json
import time
import fcntl
import types
import shutil
import signal
import tempfile
import subprocess
import importlib.util

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR, make_program_dir     # noqa: E402

SERVICE_DIR = os.path.join(SHIPPED_DIR, 'kwin-dbus-service')
SETUP_PATH = os.path.join(SERVICE_DIR, 'toshy_kwin_script_setup.py')
KWIN_JS_PATH = os.path.join(SHIPPED_DIR, 'kwin-script', 'kde5_kde6_merged',
                            'toshy-dbus-notifyactivewindow', 'contents', 'code', 'main.js')
sys.dont_write_bytecode = True

for folder in (TESTS_DIR, SERVICE_DIR):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import kwin_reload_standins                 # noqa: E402
import toshy_kwin_script_reload as reload_mod   # noqa: E402

SCRIPT_NAME = 'toshy-dbus-notifyactivewindow'
UNKNOWN_KWIN = ('Error org.freedesktop.DBus.Error.UnknownObject: No such object path '
                "'/Scripting'")
NO_SERVICE = ('Error org.freedesktop.DBus.Error.ServiceUnknown: The name org.toshy.Plasma '
              'was not provided by any .service files')
# Short waits for the tests; the module's own values are put back after each test.
# The waits run on the bench's counted clock (time asked to sleep, see Bench.clock), so the
# start of each stand-in, a whole Python interpreter, does not eat them on a busy machine.
# The call limit is wall time (subprocess.run's timeout) and stays well above that start cost.
# The two that log a line at 1 s last a little longer than that.
SHORT_WAITS = {'CALL_TIMEOUT_S': 1.5, 'SERVICE_WAIT_S': 1.5, 'UNLOAD_WAIT_S': 0.5,
               'WINDOW_WAIT_S': 0.8, 'LOCK_WAIT_S': 1.3, 'POLL_S': 0.2}
# How long a call that never answers may take in wall time beyond its limit (the kill and
# the reap of the stand-in), and how long a whole reload may take on a busy machine
CALL_KILL_SLACK_S = 2.0
WALL_LIMIT_S = 10.0


class ReloadWaitHung(BaseException):
    """Raised by Bench.bounded_sleep. Not an Exception, so the reload's own guard against
    unexpected errors cannot turn a wait that never ends into a plain False."""


class Bench:
    """A scratch folder with the stand-ins on PATH, a data folder holding (or not) the
    installed script, and the module's waits shortened. Put everything back with close()."""

    def __init__(self, scenario: 'dict', with_script: 'bool' = True):
        self.scratch = tempfile.mkdtemp(prefix='toshy-kwin-reload-test-')
        self.bin_dir = kwin_reload_standins.make_standin_bin(os.path.join(self.scratch, 'bin'))
        self.data_home = os.path.join(self.scratch, 'data')
        self.runtime_dir = os.path.join(self.scratch, 'runtime')
        os.makedirs(self.runtime_dir, mode=0o700)
        self.script_file = os.path.join(self.data_home, 'kwin', 'scripts', SCRIPT_NAME,
                                        'contents', 'code', 'main.js')
        # An empty folder of its own: an empty XDG_DATA_DIRS means the system folders
        self.data_dirs = os.path.join(self.scratch, 'data-dirs')
        os.makedirs(self.data_dirs)
        if with_script:
            os.makedirs(os.path.dirname(self.script_file))
            with open(self.script_file, 'w') as script:
                script.write('// stand-in\n')
        self.log_path = os.path.join(self.scratch, 'calls.log')
        self.scenario_path = os.path.join(self.scratch, 'scenario.json')
        with open(self.scenario_path, 'w') as scenario_file:
            json.dump(scenario, scenario_file)
        self.saved_environ = dict(os.environ)
        self.saved_waits = {name: getattr(reload_mod, name) for name in SHORT_WAITS}
        os.environ.update({
            'PATH': self.bin_dir + os.pathsep + os.environ.get('PATH', ''),
            'FAKE_KWIN_SCENARIO': self.scenario_path,
            'FAKE_KWIN_STATE': os.path.join(self.scratch, 'state.json'),
            'FAKE_KWIN_LOG': self.log_path,
        })
        for name, value in SHORT_WAITS.items():
            setattr(reload_mod, name, value)
        self.environ = {'XDG_DATA_HOME': self.data_home, 'XDG_DATA_DIRS': self.data_dirs,
                        'HOME': self.scratch, 'XDG_RUNTIME_DIR': self.runtime_dir}
        self.lines = []
        self.started = time.monotonic()
        self.slept_s = 0.0
        self.call_times = []        # (method, wall seconds) of each call through timed_run

    def reloader(self, tool: 'str' = 'dbus-send'):
        tool_path = os.path.join(self.bin_dir, tool)
        kwargs = {'dbus-send': 'dbus_send_cmd', 'gdbus': 'gdbus_cmd', 'qdbus': 'qdbus_cmd'}
        return reload_mod.KWinScriptReloader(log=self.lines.append, environ=self.environ,
                                             sleep=self.bounded_sleep, clock=self.clock,
                                             runner=self.timed_run,
                                             **{kwargs[tool]: tool_path})

    def clock(self) -> 'float':
        """The counted clock of the waits: the sleep asked for so far, not wall time. A wait
        then ends after the same number of polls however long each stand-in takes to start."""
        return self.slept_s

    def bounded_sleep(self, seconds: 'float') -> None:
        """The sleep of the waits: it advances the counted clock and only yields in wall time
        (the stand-ins answer from their state file, not from the time). A wait that has not
        ended WALL_LIMIT_S into the test, in either clock, fails it instead of hanging the
        run."""
        if (time.monotonic() - self.started > WALL_LIMIT_S
                or self.slept_s > WALL_LIMIT_S):
            raise ReloadWaitHung('a wait of the reload did not end')
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise AssertionError(f'the reload asked to sleep {seconds!r} s')
        self.slept_s += seconds
        time.sleep(0)

    def timed_run(self, cmd_lst, **kwargs):
        """subprocess.run, with the wall time of each call recorded under its method"""
        started = time.monotonic()
        try:
            return subprocess.run(cmd_lst, **kwargs)
        finally:
            prefixes = (reload_mod.KWIN_SCRIPTING_IFACE + '.', reload_mod.TOSHY_SVC_IFACE + '.')
            method = next((arg[len(prefix):] for arg in cmd_lst for prefix in prefixes
                           if isinstance(arg, str) and arg.startswith(prefix)), None)
            self.call_times.append((method, time.monotonic() - started))

    def calls(self) -> 'list':
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path) as log_file:
            return [json.loads(line) for line in log_file]

    def methods(self) -> 'list':
        return [call[1] for call in self.calls()]

    def close(self):
        os.environ.clear()
        os.environ.update(self.saved_environ)
        for name, value in self.saved_waits.items():
            setattr(reload_mod, name, value)
        shutil.rmtree(self.scratch)


def _scripting_methods(methods: 'list') -> 'list':
    return [method for method in methods if method != 'GetActiveWindow']


def _lines_naming(lines: 'list', text: 'str') -> 'list':
    return [line for line in lines if text in line]


def _assert_reload_order(bench: 'Bench', tool: 'str'):
    calls = bench.calls()
    methods = [call[1] for call in calls]
    assert 'run' not in methods, methods
    assert not any('/Scripting/Script' in call[2] for call in calls), calls
    scripting = _scripting_methods(methods)
    assert scripting[0] == 'unloadScript', scripting
    assert scripting[-2:] == ['loadScript', 'start'], scripting
    assert set(scripting[1:-2]) <= {'isScriptLoaded'}, scripting
    load_call = next(call for call in calls if call[1] == 'loadScript')
    assert load_call[3:] == [bench.script_file, SCRIPT_NAME], load_call
    assert all(call[0] == tool for call in calls), calls


# -------------------------------------------------------------------- the reload


def test_reload_order_with_each_tool():
    """unload, isScriptLoaded until false, load, start; never run(); with all three tools"""
    for tool, lag in (('dbus-send', 2), ('gdbus', 0), ('qdbus', 3)):
        bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]},
                       'window_after_start': 'org.kde.konsole', 'unload_lag': lag})
        try:
            assert bench.reloader(tool).refresh_active_window() is True, (tool, bench.lines)
            _assert_reload_order(bench, tool)
            assert bench.methods().count('isScriptLoaded') == lag + 1, (tool, bench.methods())
            assert bench.methods()[-1] == 'GetActiveWindow', bench.methods()
        finally:
            bench.close()
    return True


def test_each_call_carries_a_time_limit():
    """dbus-send and gdbus get their own reply limit; every call also has a process limit"""
    seen = []
    def recorder(cmd_lst, **kwargs):
        seen.append((cmd_lst, kwargs.get('timeout')))
        return subprocess.CompletedProcess(cmd_lst, 1, '', 'Error stand-in')
    for kind, tool_option in (('dbus_send_cmd', '--reply-timeout=2000'),
                              ('gdbus_cmd', '--timeout'), ('qdbus_cmd', None)):
        reloader = reload_mod.KWinScriptReloader(log=lambda line: None, runner=recorder,
                                                 **{kind: 'tool'})
        reloader.call('org.kde.KWin', '/Scripting', 'org.kde.kwin.Scripting', 'start')
        cmd_lst, timeout = seen[-1]
        assert timeout and timeout <= 5, (kind, timeout)
        if tool_option:
            assert tool_option in cmd_lst, (kind, cmd_lst)
    return True


def test_already_holding_a_window_needs_no_reload():
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'org.kde.dolphin']]}})
    try:
        assert bench.reloader('gdbus').refresh_active_window() is True, bench.lines
        assert bench.methods() == ['GetActiveWindow'], bench.methods()
    finally:
        bench.close()
    return True


def test_service_late_then_reload():
    """The service answers only after more than 1 s, so the wait gets its first line"""
    bench = Bench({'answers': {'GetActiveWindow': [['error', NO_SERVICE]] * 7
                                                  + [['ok', 'NO_DATA']]},
                   'window_after_start': 'firefox', 'unload_lag': 1})
    try:
        assert bench.reloader().refresh_active_window() is True, bench.lines
        _assert_reload_order(bench, 'dbus-send')
        assert len(_lines_naming(bench.lines, 'Waiting for service')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_service_never_answers():
    """Bounded wait, one line, no call to KWin, kickstart wanted"""
    bench = Bench({'answers': {'GetActiveWindow': [['error', NO_SERVICE]]}})
    try:
        started, counted_start = time.monotonic(), bench.clock()
        assert bench.reloader().refresh_active_window() is False, bench.lines
        elapsed, counted = time.monotonic() - started, bench.clock() - counted_start
        limit, poll = SHORT_WAITS['SERVICE_WAIT_S'], SHORT_WAITS['POLL_S']
        assert limit - 1e-9 <= counted < limit + poll + 1e-9, counted
        assert elapsed < WALL_LIMIT_S, elapsed
        assert set(bench.methods()) == {'GetActiveWindow'}, bench.methods()
        assert len(_lines_naming(bench.lines, 'did not answer')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_placeholder_that_never_changes():
    """The reload runs, the wait after it ends at its bound, one line, kickstart wanted"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA'], ['ok', 'UNDEF'],
                                                   ['ok', 'NO_DATA']]}})
    try:
        reloader = bench.reloader('qdbus')
        started, counted_start = time.monotonic(), bench.clock()
        assert reloader.refresh_active_window() is False, bench.lines
        elapsed, counted = time.monotonic() - started, bench.clock() - counted_start
        _assert_reload_order(bench, 'qdbus')
        # Only the window wait sleeps here: the service answers and the unload is at once
        limit, poll = SHORT_WAITS['WINDOW_WAIT_S'], SHORT_WAITS['POLL_S']
        assert limit - 1e-9 <= counted < limit + poll + 1e-9, counted
        assert elapsed < WALL_LIMIT_S, elapsed
        last_start = len(bench.methods()) - 1 - bench.methods()[::-1].index('start')
        assert bench.methods()[last_start + 1:].count('GetActiveWindow') >= 2, bench.methods()
        assert len(_lines_naming(bench.lines, 'still holds a placeholder')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_load_answers_minus_one():
    """-1 (a script of that name is loaded): one line naming loadScript and '-1', start()
    still runs, and the window that arrives is taken"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                               'loadScript': [['ok', -1]]},
                   'window_after_start': 'org.kde.kate'})
    try:
        assert bench.reloader('gdbus').refresh_active_window() is True, bench.lines
        _assert_reload_order(bench, 'gdbus')
        named = _lines_naming(bench.lines, "'loadScript(")
        assert len(named) == 1 and "'-1'" in named[0], bench.lines
    finally:
        bench.close()
    return True


def test_unload_answers_false():
    """false (it was not loaded): one line, then load and start as usual"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                               'unloadScript': [['ok', False]]},
                   'window_after_start': 'org.kde.konsole'})
    try:
        assert bench.reloader().refresh_active_window() is True, bench.lines
        _assert_reload_order(bench, 'dbus-send')
        named = _lines_naming(bench.lines, "'unloadScript(")
        assert len(named) == 1 and "'false'" in named[0], bench.lines
    finally:
        bench.close()
    return True


def test_unload_error_reply_ends_with_start():
    """An error reply: one line naming the call and quoting the reply; nothing loaded, the
    closing start(), and the placeholder that stays leads to the kickstart"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                               'unloadScript': [['error', UNKNOWN_KWIN]]}})
    try:
        assert bench.reloader('qdbus').refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods()) == ['unloadScript', 'start'], bench.methods()
        named = _lines_naming(bench.lines, "'unloadScript(")
        assert len(named) == 1 and UNKNOWN_KWIN in named[0] and "'qdbus'" in named[0], bench.lines
        assert len(_lines_naming(bench.lines, 'still holds a placeholder')) == 1, bench.lines
        assert not _lines_naming(bench.lines, 'not reloading'), bench.lines
    finally:
        bench.close()
    return True


def test_start_without_reply():
    """start() never answers: the call ends at its limit, one line names it"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                               'start': [['timeout']]}})
    try:
        assert bench.reloader('gdbus').refresh_active_window() is False, bench.lines
        start_times = [seconds for method, seconds in bench.call_times if method == 'start']
        limit = SHORT_WAITS['CALL_TIMEOUT_S']
        assert len(start_times) == 1, bench.call_times
        assert limit <= start_times[0] < limit + CALL_KILL_SLACK_S, start_times
        named = _lines_naming(bench.lines, "'start()'")
        assert len(named) == 1 and 'no reply within' in named[0], bench.lines
    finally:
        bench.close()
    return True


def test_load_reply_that_is_no_id():
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                               'loadScript': [['garbage', 'Cannot find the method\n']]}})
    try:
        assert bench.reloader('qdbus').refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods())[-2:] == ['loadScript', 'start'], bench.methods()
        assert bench.methods().count('start') == 1, bench.methods()
        named = _lines_naming(bench.lines, "'loadScript(")
        assert len(named) == 1 and 'Cannot find the method' in named[0], bench.lines
    finally:
        bench.close()
    return True


def test_unloaded_script_that_stays_loaded():
    """isScriptLoaded keeps answering true: the wait ends at its bound, nothing loaded, the
    closing start()"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}, 'unload_lag': 1000})
    try:
        assert bench.reloader().refresh_active_window() is False, bench.lines
        assert 'loadScript' not in bench.methods(), bench.methods()
        assert _scripting_methods(bench.methods())[-1] == 'start', bench.methods()
        # The wait polls every 0.1 s of the counted clock until UNLOAD_WAIT_S has passed
        polls = round(SHORT_WAITS['UNLOAD_WAIT_S'] / 0.1) + 1
        assert bench.methods().count('isScriptLoaded') in (polls, polls + 1), bench.methods()
        assert len(_lines_naming(bench.lines, "'isScriptLoaded(")) == 1, bench.lines
    finally:
        bench.close()
    return True


# Each way a step after the unload can fail: (test name, tool, the scenario's answers)
FAILED_STEPS = [
    ('unload reply lost', 'dbus-send', {'unloadScript': [['timeout']]}),
    ('isScriptLoaded error', 'gdbus', {'isScriptLoaded': [['error', UNKNOWN_KWIN]]}),
    ('isScriptLoaded no reply', 'qdbus', {'isScriptLoaded': [['timeout']]}),
    ('still listed', 'dbus-send', 'unload_lag'),
    ('loadScript error', 'gdbus', {'loadScript': [['error', UNKNOWN_KWIN]]}),
    ('loadScript no reply', 'qdbus', {'loadScript': [['timeout']]}),
    ('loadScript unreadable', 'dbus-send', {'loadScript': [['garbage', 'weird\n']]}),
]


def _failed_step_scenario(answers, window: 'str' = None) -> 'dict':
    scenario = {'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}}
    if answers == 'unload_lag':
        scenario['unload_lag'] = 1000
    else:
        scenario['answers'].update(answers)
    if window:
        scenario['window_after_start'] = window
    return scenario


def test_failed_steps_end_with_one_start():
    """Once the unload was sent, each failed step ends the reload with start(), the last
    scripting call and the only start(); with no window after it, the kickstart is wanted
    and no line says the script was not reloaded"""
    for name, tool, answers in FAILED_STEPS:
        bench = Bench(_failed_step_scenario(answers))
        try:
            assert bench.reloader(tool).refresh_active_window() is False, (name, bench.lines)
            scripting = _scripting_methods(bench.methods())
            assert scripting[0] == 'unloadScript' and scripting[-1] == 'start', (name, scripting)
            assert scripting.count('start') == 1 and 'run' not in scripting, (name, scripting)
            assert len(_lines_naming(bench.lines, 'stopped early')) == 1, (name, bench.lines)
            assert len(_lines_naming(bench.lines, 'still holds a placeholder')) == 1, \
                (name, bench.lines)
            assert not _lines_naming(bench.lines, 'not reloading'), (name, bench.lines)
        finally:
            bench.close()
    return True


def test_closing_start_that_repairs_it():
    """A failed step, then the closing start() brings the window: True, no kickstart"""
    for name, tool, answers in FAILED_STEPS:
        bench = Bench(_failed_step_scenario(answers, window='org.kde.konsole'))
        try:
            assert bench.reloader(tool).refresh_active_window() is True, (name, bench.lines)
            assert _scripting_methods(bench.methods())[-1] == 'start', (name, bench.methods())
            assert len(_lines_naming(bench.lines, 'did not complete')) == 1, (name, bench.lines)
        finally:
            bench.close()
    return True


def test_load_reply_with_odd_digits():
    """'--5' and digits that are not ASCII are no script id: one line, the closing start(),
    and no exception"""
    for tool, reply in (('dbus-send', 'method return\n   int32 --5\n'),
                        ('dbus-send', '   int32 \u00b2\n'),
                        ('gdbus', '(\u0663,)\n'),
                        ('qdbus', '-\u0664\n')):
        bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                                   'loadScript': [['garbage', reply]]}})
        try:
            assert bench.reloader(tool).refresh_active_window() is False, (reply, bench.lines)
            assert _scripting_methods(bench.methods())[-1] == 'start', bench.methods()
            assert len(_lines_naming(bench.lines, 'not a script id')) == 1, (reply, bench.lines)
            assert not _lines_naming(bench.lines, 'Unexpected error'), (reply, bench.lines)
        finally:
            bench.close()
    return True


def test_unexpected_error_is_logged_not_raised():
    """An exception after the unload was sent: the closing start() still runs, one line
    names the error, and the result asks for the kickstart. Before the unload: no start()"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]},
                   'window_after_start': 'org.kde.konsole'})
    try:
        reloader = bench.reloader()
        def crafted_scalar(result):
            raise RuntimeError('crafted reply reader failure')
        reloader.scalar = crafted_scalar
        assert reloader.refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods()) == ['unloadScript', 'start'], bench.methods()
        named = _lines_naming(bench.lines, 'Unexpected error')
        assert len(named) == 1 and 'RuntimeError' in named[0], bench.lines
    finally:
        bench.close()

    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}})
    try:
        reloader = bench.reloader()
        def crafted_lookup():
            raise ValueError('crafted lookup failure')
        reloader.find_script_file = crafted_lookup
        assert reloader.refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods()) == [], bench.methods()
        assert len(_lines_naming(bench.lines, 'ValueError')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_window_arrives_while_waiting_for_the_lock():
    """The check after taking the lock: another reload brought a window meanwhile, so no
    call to KWin"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA'], ['ok', 'org.kde.kate']]}})
    try:
        assert bench.reloader('gdbus').refresh_active_window() is True, bench.lines
        assert _scripting_methods(bench.methods()) == [], bench.methods()
        assert bench.methods() == ['GetActiveWindow', 'GetActiveWindow'], bench.methods()
        assert len(_lines_naming(bench.lines, 'no reload needed')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_empty_class_is_a_placeholder():
    """An empty resource class is no window: the reload runs"""
    for tool in ('dbus-send', 'gdbus', 'qdbus'):
        bench = Bench({'answers': {'GetActiveWindow': [['ok', '']]},
                       'window_after_start': 'org.kde.konsole'})
        try:
            assert bench.reloader(tool).refresh_active_window() is True, (tool, bench.lines)
            _assert_reload_order(bench, tool)
            assert not _lines_naming(bench.lines, 'no reload needed'), (tool, bench.lines)
        finally:
            bench.close()
    return True


def test_missing_script_file():
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}}, with_script=False)
    try:
        assert bench.reloader().refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods()) == [], bench.methods()
        assert len(_lines_naming(bench.lines, 'not found')) == 1, bench.lines
    finally:
        bench.close()
    return True


def test_reload_in_flight_elsewhere():
    """Another process holds the reload lock: no call to KWin, one line, the bounded wait
    for a window decides"""
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}})
    lock_path = os.path.join(bench.runtime_dir, reload_mod.LOCK_FILE_NAME)
    holder = subprocess.Popen(
        [sys.executable, '-I', '-c',
         'import fcntl, os, sys, time\n'
         'fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n'
         'fcntl.flock(fd, fcntl.LOCK_EX)\n'
         'print("locked", flush=True)\n'
         'time.sleep(20)\n', lock_path],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == 'locked'
        assert bench.reloader().refresh_active_window() is False, bench.lines
        assert _scripting_methods(bench.methods()) == [], bench.methods()
        assert len(_lines_naming(bench.lines, 'kept the lock')) == 1, bench.lines
        assert len(_lines_naming(bench.lines, 'Waiting for another reload')) == 1, bench.lines
    finally:
        holder.kill()
        holder.wait(timeout=10)
        holder.stdout.close()
        bench.close()
    return True


def test_lock_is_released_after_a_reload():
    bench = Bench({'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]},
                   'window_after_start': 'org.kde.konsole'})
    try:
        assert bench.reloader().refresh_active_window() is True, bench.lines
        lock_path = os.path.join(bench.runtime_dir, reload_mod.LOCK_FILE_NAME)
        lock_fd = os.open(lock_path, os.O_RDWR)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(lock_fd)
    finally:
        bench.close()
    return True


# -------------------------------------------------------------------- the setup's main()


def _run_setup_main(scenario: 'dict') -> 'tuple':
    """Load the setup script with stand-ins for its two outside imports and the D-Bus tools
    on PATH, run main() with the script reported as loaded, and return (the setup's log
    lines, kickstart runs, D-Bus methods called)."""
    bench = Bench(scenario)
    printed = []
    fake_logger = types.ModuleType('xwaykeyz.lib.logger')
    fake_logger.debug = lambda *args, **kwargs: printed.append(' '.join(map(str, args)))
    fake_logger.error = lambda *args, **kwargs: printed.append(' '.join(map(str, args)))
    fake_env_context = types.ModuleType('toshy_common.env_context')
    fake_env_context.detect_environment = lambda: types.SimpleNamespace(
        DESKTOP_ENV='kde', SESSION_TYPE='wayland', DE_MAJ_VER='6')
    fake_modules = {'xwaykeyz': types.ModuleType('xwaykeyz'),
                    'xwaykeyz.lib': types.ModuleType('xwaykeyz.lib'),
                    'xwaykeyz.lib.logger': fake_logger,
                    'toshy_common.env_context': fake_env_context}
    saved_modules = {name: sys.modules.get(name) for name in fake_modules}
    saved_path = list(sys.path)
    saved_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGQUIT)}
    home = os.path.join(bench.scratch, 'home')
    program = make_program_dir(os.path.join(home, '.config', 'toshy'))
    kickstart = os.path.join(program, 'scripts', 'toshy-kwin-script-kickstart.sh')
    kickstart_log = os.path.join(bench.scratch, 'kickstart.log')
    with open(kickstart, 'w') as script:
        script.write(f'#!/bin/sh\necho kickstart >> "{kickstart_log}"\n')
    os.chmod(kickstart, 0o755)
    try:
        sys.modules.update(fake_modules)
        os.environ['PATH'] = bench.bin_dir
        os.environ.update(bench.environ)
        spec = importlib.util.spec_from_file_location('toshy_kwin_script_setup_reload_test',
                                                      SETUP_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.program_folder = lambda: program
        real_reloader = module.KWinScriptReloader
        module.KWinScriptReloader = lambda **kwargs: real_reloader(sleep=bench.bounded_sleep,
                                                                   clock=bench.clock,
                                                                   **kwargs)
        module.is_kwin_script_loaded = lambda: True
        module.print = lambda *args, **kwargs: printed.append(' '.join(map(str, args)))
        module.main()
        deadline = time.monotonic() + 10
        runs = []
        while time.monotonic() < deadline:
            if os.path.exists(kickstart_log):
                with open(kickstart_log) as log_file:
                    runs = log_file.read().split()
                if runs:        # the file is there before its line is
                    break
            if not any('kickstart' in line for line in printed):
                break
            time.sleep(0.05)
        return printed, runs, bench.methods()
    finally:
        for name, module_obj in saved_modules.items():
            if module_obj is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module_obj
        sys.path[:] = saved_path
        for sig, handler in saved_handlers.items():
            signal.signal(sig, handler)
        bench.close()


def test_setup_kickstarts_only_on_a_placeholder():
    printed, runs, methods = _run_setup_main(
        {'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]}})
    assert runs == ['kickstart'], (runs, printed)
    assert 'start' in methods and 'run' not in methods, methods

    printed, runs, methods = _run_setup_main(
        {'answers': {'GetActiveWindow': [['ok', 'NO_DATA']]},
         'window_after_start': 'org.kde.konsole', 'unload_lag': 2})
    assert runs == [], (runs, printed)
    assert not any('kickstart' in line for line in printed), printed

    printed, runs, methods = _run_setup_main(
        {'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                     'unloadScript': [['error', UNKNOWN_KWIN]]}})
    assert runs == ['kickstart'], (runs, printed)
    assert len([line for line in printed if UNKNOWN_KWIN in line]) == 1, printed
    assert methods.count('start') == 1, methods

    # A failed step, and the closing start() brings the window: no kickstart
    printed, runs, methods = _run_setup_main(
        {'answers': {'GetActiveWindow': [['ok', 'NO_DATA']],
                     'isScriptLoaded': [['error', UNKNOWN_KWIN]]},
         'window_after_start': 'org.kde.konsole'})
    assert runs == [], (runs, printed)
    assert not any('kickstart' in line for line in printed), printed
    return True


# -------------------------------------------------------------------- the KWin script


def _kwin_js() -> 'str':
    with open(KWIN_JS_PATH, encoding='utf-8') as js_file:
        text = js_file.read()
    # The commented-out older version at the end of the file is not code
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('//'))


def test_kwin_script_text():
    """The load report goes through the activation handler, once at top level and from the
    timer only while no window exists; the timer has a bound, is built inside try, and stops;
    the D-Bus call itself is as on main (no reply callback)"""
    code = _kwin_js()
    report = re.search(r'function reportActiveWindowAtLoad\(\) \{(.*?)\n\}', code, re.DOTALL)
    assert report, 'no reportActiveWindowAtLoad()'
    body = report.group(1)
    assert 'if (!window) return false;' in body and 'onWindowActivated(window);' in body, body
    assert body.index('if (!window) return false;') < body.index('onWindowActivated(window);')
    tick = re.search(r'function onLoadReportTick\(\) \{(.*?)\n\}', code, re.DOTALL)
    assert tick, 'no onLoadReportTick()'
    assert re.search(r'if \(reportActiveWindowAtLoad\(\) \|\| loadReportTries >= loadReportMaxTries\)'
                     r' \{\s*stopLoadReportTimer\(\);', tick.group(1)), tick.group(1)
    assert re.search(r'^if \(!reportActiveWindowAtLoad\(\)\) \{\n\s*try \{', code, re.MULTILINE), \
        'the timer is not started only when the load report found no window'
    max_tries = re.search(r'const loadReportMaxTries\s*=\s*(\d+);', code)
    interval = re.search(r'const loadReportIntervalMs\s*=\s*(\d+);', code)
    assert max_tries and 0 < int(max_tries.group(1)) <= 40, max_tries
    assert interval and 100 <= int(interval.group(1)) <= 2000, interval
    try_block = re.search(r'try \{(.*?)\} catch', code, re.DOTALL)
    assert try_block and 'new QTimer()' in try_block.group(1), 'QTimer not built inside try'
    assert code.count('new QTimer()') == 1, 'more than one QTimer'
    assert 'setInterval' not in code and 'setTimeout' not in code
    assert code.count('callDBus(') == 1, 'one D-Bus call site, as on main'
    assert re.search(r'resourceName\n\s*\);', code), 'the D-Bus call takes a callback'
    assert re.search(r'function onWindowActivated\(window\) \{\n\s*//.*\n\s*'
                     r'if \(!window\) return;', _raw_js()), 'the null check moved'
    return True


def _raw_js() -> 'str':
    with open(KWIN_JS_PATH, encoding='utf-8') as js_file:
        return js_file.read()


NODE_HARNESS = r"""
const fs = require('fs');
const source = fs.readFileSync(process.argv[2], 'utf8');
const plan = JSON.parse(process.argv[3]);
const sends = [];
const timers = [];
let round = -1;             // -1: the script's top-level code
function signal() {
    const handlers = [];
    return {connect(handler) { handlers.push(handler); }, emit() { handlers.forEach(fn => fn()); }};
}
function windowFor(entry) {
    if (!entry) return null;
    return {caption: entry[0], resourceClass: entry[1], resourceName: entry[2],
            captionChanged: signal(), windowClassChanged: signal()};
}
const workspace = {
    windowList() { return []; },
    get activeWindow() {
        return windowFor(plan.active[Math.min(Math.max(round, 0), plan.active.length - 1)]);
    },
    windowActivated: {connect(handler) { workspace.onActivated = handler; }},
    windowRemoved: {connect(handler) { workspace.onRemoved = handler; }},
};
class QTimer {
    constructor() {
        if (!plan.timer) throw new Error('QTimer is not defined');
        this.timeout = {connect: (fn) => { this.fn = fn; }};
        this.active = false;
        timers.push(this);
    }
    start() { this.active = true; }
    stop() { this.active = false; }
}
function callDBus(...args) {
    sends.push({round: round, method: String(args[3]), cls: args.length > 5 ? String(args[5]) : null,
                title: String(args[4]),
                callback: typeof args[args.length - 1] === 'function'});
}
function readConfig(key, fallback) { return fallback; }
eval(source + '\n;globalThis.loadState = () => ({tries: loadReportTries});');
for (round = 0; round < plan.rounds; round++) {
    if (round === plan.eventAt) workspace.onActivated(windowFor(plan.eventWindow));
    for (const timer of timers) if (timer.active) timer.fn();
}
// Steps on named windows that stay the same object: [step, window, new value]
const named = {};
for (const [step, name, value] of plan.steps || []) {
    if (step === 'open') named[name] = windowFor(value);
    else if (step === 'activate') workspace.onActivated(named[name] || null);
    else if (step === 'close') workspace.onRemoved(named[name]);
    else if (step === 'title') { named[name].caption = value; named[name].captionChanged.emit(); }
    else if (step === 'class') { named[name].resourceClass = value; named[name].windowClassChanged.emit(); }
    else if (step === 'no signal') delete named[name][value];
    else throw new Error('unknown step: ' + step);
}
console.log(JSON.stringify(Object.assign({sends: sends, timers: timers.length,
                                          timersActive: timers.filter(t => t.active).length},
                                         globalThis.loadState())));
"""


def _run_under_node(plan: 'dict') -> 'dict':
    node = shutil.which('node')
    scratch = tempfile.mkdtemp(prefix='toshy-kwin-js-test-')
    try:
        harness = os.path.join(scratch, 'harness.js')
        with open(harness, 'w') as harness_file:
            harness_file.write(NODE_HARNESS)
        result = subprocess.run([node, harness, KWIN_JS_PATH, json.dumps(plan)],
                                capture_output=True, text=True, timeout=30, cwd=scratch)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(scratch)


def test_kwin_script_under_node():
    """A window at load: one send and no timer. No window at load (login): no D-Bus call
    while the window is null, exactly one at the first window, none after. Never a window:
    the timer stops at its bound without a call. An activation event first: its send, and
    the timer stops. No QTimer: no error. No call carries a reply callback."""
    if shutil.which('node') is None:
        try:
            import pytest
        except ImportError:
            print('SKIP test_kwin_script_under_node: no node')
            return True
        pytest.skip('node is not installed')
    konsole = ['~ : bash \u2014 Konsole', 'org.kde.konsole', 'konsole']
    dolphin = ['Home \u2014 Dolphin', 'org.kde.dolphin', 'dolphin']
    shell = ['', 'plasmashell', 'plasmashell']

    def classes(result):
        return [(send['round'], send['method'], send['cls']) for send in result['sends']]

    mid = _run_under_node({'active': [konsole, dolphin], 'timer': True, 'rounds': 30,
                           'eventAt': -5})
    assert classes(mid) == [(-1, 'NotifyActiveWindow', 'org.kde.konsole')] and mid['timers'] == 0, mid

    login = _run_under_node({'active': [None, None, None, None, shell, dolphin, konsole],
                             'timer': True, 'rounds': 40, 'eventAt': -5})
    assert classes(login) == [(4, 'NotifyActiveWindow', 'plasmashell')], login
    assert login['tries'] == 5 and login['timersActive'] == 0, login

    never = _run_under_node({'active': [None], 'timer': True, 'rounds': 60, 'eventAt': -5})
    assert never['sends'] == [] and never['tries'] == 20, never
    assert never['timersActive'] == 0, never

    event_first = _run_under_node({'active': [None, None, None, None, dolphin], 'timer': True,
                                   'rounds': 40, 'eventAt': 2, 'eventWindow': dolphin})
    assert classes(event_first) == [(2, 'NotifyActiveWindow', 'org.kde.dolphin')], event_first
    assert event_first['timersActive'] == 0 and event_first['tries'] == 2, event_first

    without = _run_under_node({'active': [None, konsole], 'timer': False, 'rounds': 5,
                               'eventAt': -5})
    assert without['sends'] == [] and without['timers'] == 0, without

    for result in (mid, login, event_first):
        assert not any(send['callback'] for send in result['sends']), result
    return True


def _sent_after(steps: 'list') -> 'list':
    """(class, title) of each send for the steps, with no window at load"""
    result = _run_under_node({'active': [None], 'timer': False, 'rounds': 0, 'eventAt': -5,
                              'steps': steps})
    return [(send['cls'], send['title']) for send in result['sends']]


def test_changes_of_the_active_window_are_sent():
    """A new title or a new class of the active window is sent at once, without a window switch,
    and once however often the window was activated. Changes of other windows are not sent, and
    a window without one of the signals still reports the other."""
    if shutil.which('node') is None:
        try:
            import pytest
        except ImportError:
            print('SKIP test_changes_of_the_active_window_are_sent: no node')
            return True
        pytest.skip('node is not installed')
    editor, shell = ['alpha.txt', 'org.kde.kate', 'kate'], ['bash', 'org.kde.konsole', 'konsole']
    opened = [['open', 'editor', editor], ['open', 'shell', shell], ['activate', 'editor']]

    assert _sent_after(opened + [['class', 'editor', 'kate-terminal'], ['title', 'editor', 'beta.txt'],
                                 ['class', 'editor', 'org.kde.kate']]) == [
        ('org.kde.kate', 'alpha.txt'), ('kate-terminal', 'alpha.txt'),
        ('kate-terminal', 'beta.txt'), ('org.kde.kate', 'beta.txt')]

    assert _sent_after(opened + [['activate', 'shell'], ['class', 'editor', 'other'],
                                 ['title', 'editor', 'gamma.txt'], ['activate', 'editor'],
                                 ['class', 'editor', 'third'], ['class', 'shell', 'fourth']]) == [
        ('org.kde.kate', 'alpha.txt'), ('org.kde.konsole', 'bash'), ('other', 'gamma.txt'),
        ('third', 'gamma.txt')]

    assert _sent_after(opened + [['close', 'editor'], ['class', 'editor', 'late']]) == [
        ('org.kde.kate', 'alpha.txt')]

    for missing, sent in (('captionChanged', ('new', 'alpha.txt')),
                          ('windowClassChanged', ('org.kde.kate', 'delta.txt'))):
        step = ['class', 'editor', 'new'] if missing == 'captionChanged' else ['title', 'editor', 'delta.txt']
        assert _sent_after([opened[0], ['no signal', 'editor', missing], ['activate', 'editor'],
                            step]) == [('org.kde.kate', 'alpha.txt'), sent], missing
    return True


def main() -> int:
    test_fns = [
        test_reload_order_with_each_tool,
        test_each_call_carries_a_time_limit,
        test_already_holding_a_window_needs_no_reload,
        test_service_late_then_reload,
        test_service_never_answers,
        test_placeholder_that_never_changes,
        test_load_answers_minus_one,
        test_unload_answers_false,
        test_unload_error_reply_ends_with_start,
        test_start_without_reply,
        test_load_reply_that_is_no_id,
        test_unloaded_script_that_stays_loaded,
        test_failed_steps_end_with_one_start,
        test_closing_start_that_repairs_it,
        test_load_reply_with_odd_digits,
        test_unexpected_error_is_logged_not_raised,
        test_window_arrives_while_waiting_for_the_lock,
        test_empty_class_is_a_placeholder,
        test_missing_script_file,
        test_reload_in_flight_elsewhere,
        test_lock_is_released_after_a_reload,
        test_setup_kickstarts_only_on_a_placeholder,
        test_kwin_script_text,
        test_kwin_script_under_node,
        test_changes_of_the_active_window_are_sent,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except (AssertionError, ReloadWaitHung) as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
