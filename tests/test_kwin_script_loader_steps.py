#!/usr/bin/env python3
"""
tests/test_kwin_script_loader_steps.py

The KWin script loader of the Toshy KWin D-Bus service
('kwin-dbus-service/toshy_kwin_script_loader.py') step by step, with a stand-in bus, timers and
clock: each reply, report, error and passing second comes when the test says so, in orders that a
real bus gives only now and then. 'tests/test_kwin_load_by_path.py' runs the whole service on a
private bus. Also here: which Python the fallback setup ('toshy_kwin_setup_child.py') runs under.
"""
__version__ = '20261225'

import os
import sys
import itertools
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402
sys.path.insert(0, os.path.join(SHIPPED_DIR, 'kwin-dbus-service'))
from toshy_kwin_script_loader import (                                      # noqa: E402
    KWinScriptLoader, PHASE_DONE, PHASE_WAITING, INSTALLED_NAME, SECOND_NAME, REFUSED_LIMIT_S,
    REPORT_LIMIT_S)
from toshy_kwin_script_reload import KWIN_SCRIPT_REL_PATH, KWinScriptReloader   # noqa: E402
from toshy_kwin_setup_child import SetupChild                               # noqa: E402
from toshy_kwin_wait_lines import WaitLines                                 # noqa: E402

# For the load beside the setup's reload: how far the load gets before each call of the reload (a
# whole load is 5 steps), and which of these calls KWin finds in its queue with the load's last one
LOADER_STEPS = (0, 2, 3, 5)
QUEUED = [(False, False, False, False), (True, True, True, True), (True, False, False, True)]

FULL_LOAD   = ['unloadScript', 'unloadScript', 'loadScript', 'start', 'isScriptLoaded']


class Timers:
    """GLib's timers on a clock that only advance() moves"""

    def __init__(self):
        self.now, self.last_id, self.timers = 100.0, 0, {}

    def clock(self):
        return self.now

    def timeout_add(self, interval_ms, callback):
        self.last_id += 1
        self.timers[self.last_id] = [self.now + interval_ms / 1000, interval_ms, callback]
        return self.last_id

    def source_remove(self, timer_id):
        del self.timers[timer_id]

    def advance(self, seconds):
        end = self.now + seconds
        while True:
            due = [(timer[0], timer_id) for timer_id, timer in self.timers.items() if timer[0] <= end]
            if not due:
                break
            self.now, timer_id = min(due)
            timer = self.timers[timer_id]
            if timer[2]():
                timer[0] = self.now + timer[1] / 1000
            else:
                self.timers.pop(timer_id, None)
        self.now = end


class Failure(Exception):
    def get_dbus_name(self):
        return self.args[0]


class Call:
    def __init__(self, owner, method, args, on_reply, on_error):
        self.owner, self.method, self.args = owner, method, args
        self.reply, self.on_error, self.cancelled = on_reply, on_error, False

    def cancel(self):
        self.cancelled = True

    def fail(self, name='org.freedesktop.DBus.Error.NoReply'):
        self.on_error(Failure(name))


class Bus:
    """Keeps the calls; the test answers them"""

    def __init__(self):
        self.calls, self.on_owner = [], None

    def watch_name_owner(self, _name, callback):
        self.on_owner = callback
        return self

    def cancel(self):
        self.on_owner = None

    def call_async(self, owner, _path, _iface, method, signature, args, on_reply, on_error, timeout):
        assert timeout > 0 and signature == 's' * len(args)
        self.calls.append(Call(owner, method, args, on_reply, on_error))
        return self.calls[-1]


class Steps:
    def __init__(self, tmp_path):
        self.script = tmp_path / 'main.js'
        self.script.write_text('// a script')
        self.timers, self.bus, self.lines, self.give_ups = Timers(), Bus(), [], []
        self.kwin_changes = []
        self.loader = KWinScriptLoader(
            self.bus, self.timers, str(self.script),
            log=lambda level, text: self.lines.append(f'({level}) {text}'),
            on_give_up=self.give_ups.append, clock=self.timers.clock,
            on_kwin_changed=lambda: self.kwin_changes.append(self.loader.kwin_owner))

    def methods(self):
        return [call.method for call in self.bus.calls]

    def answer(self, *expected):
        """Answer the open call, for each (method, reply values...)"""
        for method, *values in expected:
            call = self.bus.calls[-1]
            assert call.method == method and not call.cancelled, (method, self.methods())
            call.reply(*values)

    def load_up_to(self, method):
        """From the unload: answer all calls before 'method', which is left open"""
        for step, values in zip(FULL_LOAD, ((True,), (False,), (0,), (), (True,))):
            if step == method:
                break
            self.answer((step, *values))
        assert self.methods()[-1] == method

    def begin(self, owner=':1.7'):
        self.loader.begin()
        self.bus.on_owner(owner)

    def text(self):
        return '\n'.join(self.lines)

    def succeeded(self):
        return self.text().count('reported the active window')


@pytest.fixture
def steps(tmp_path):
    return Steps(tmp_path)


# ------------------------------------------------------------------------ whose report it is


def test_report_while_the_unload_is_open_is_not_ours(steps):
    # An earlier copy of the script, which the open call is about to end
    steps.begin()
    steps.loader.report_arrived()
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', True))
    assert steps.loader.phase == PHASE_WAITING and not steps.succeeded(), steps.text()
    steps.loader.report_arrived()
    assert steps.succeeded() == 1


@pytest.mark.parametrize('open_call', ['unloadScript', 'loadScript'])
def test_report_of_the_try_before_does_not_count_for_the_next(steps, open_call):
    # start() failed, so the script is unloaded and loaded again; a report of the first copy
    # comes while that goes on
    steps.begin()
    steps.load_up_to('start')
    steps.bus.calls[-1].fail()
    steps.timers.advance(0.06)
    steps.load_up_to(open_call)
    steps.loader.report_arrived()
    while steps.methods()[-1] != 'isScriptLoaded' or steps.loader.current_call is None:
        steps.answer((steps.methods()[-1], *{'loadScript': (0,), 'start': ()}.get(
            steps.methods()[-1], (True,))))
    steps.answer(('isScriptLoaded', True))
    assert steps.loader.phase == PHASE_WAITING and not steps.succeeded(), steps.text()


def test_report_in_the_kwin_before_does_not_count_for_the_next(steps):
    steps.begin()
    steps.load_up_to('isScriptLoaded')
    steps.loader.report_arrived()
    steps.answer(('isScriptLoaded', True))
    assert steps.succeeded() == 1
    steps.bus.on_owner(':1.8')
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', True))
    assert steps.loader.phase == PHASE_WAITING and steps.succeeded() == 1, steps.text()
    steps.loader.report_arrived()
    assert steps.succeeded() == 2


def test_report_after_a_change_of_kwin_during_the_setup_is_not_ours(steps):
    steps.begin()
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', True))
    steps.loader.give_up('a reason')
    steps.bus.on_owner(':1.8')
    steps.loader.report_arrived()                   # the setup's own copy in the new KWin
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', True))
    assert steps.loader.phase == PHASE_WAITING and not steps.succeeded(), steps.text()


# ------------------------------------------------------------------------ limits, errors


def test_script_that_goes_away_again_does_not_extend_the_wait(steps):
    steps.begin()
    began_at = steps.timers.now
    while not steps.give_ups:
        assert steps.timers.now - began_at < 3 * REPORT_LIMIT_S, steps.text()
        if steps.loader.current_call is None:
            steps.timers.advance(0.25)
        elif steps.methods()[-1] == 'isScriptLoaded':
            # Loaded right after each load, and gone at the next look
            steps.answer(('isScriptLoaded', steps.methods()[-2] == 'start'))
        else:
            steps.load_up_to('isScriptLoaded')
    assert steps.timers.now - began_at <= REPORT_LIMIT_S + 1.0, steps.text()
    assert steps.methods().count('loadScript') > 3


@pytest.mark.parametrize('place', ['owner', 'reply', 'timer', 'report'])
def test_unexpected_error_in_a_callback_leads_to_the_fallback(steps, place):
    def broken(*args):
        raise RuntimeError('broken for the test')
    if place == 'owner':
        steps.loader.file_problem = broken
        steps.begin()
    else:
        steps.begin()
        steps.load_up_to('isScriptLoaded')
        if place == 'reply':
            steps.loader.wait_for_report = broken
            steps.answer(('isScriptLoaded', True))
        elif place == 'timer':
            steps.loader.give_up_at_limit = broken
            steps.timers.advance(REFUSED_LIMIT_S + 1.0)
        else:
            steps.answer(('isScriptLoaded', True))
            steps.loader.succeed = broken
            steps.loader.report_arrived()
    assert steps.give_ups == ['unexpected error: RuntimeError: broken for the test']
    assert steps.loader.phase == PHASE_DONE and steps.timers.timers == {}


# ------------------------------------------------------------------------ lost answers


@pytest.mark.parametrize('lost', ['start', 'isScriptLoaded'])
def test_lost_answer_after_the_report_only_asks_again(steps, lost):
    steps.begin()
    steps.load_up_to(lost)
    steps.loader.report_arrived()
    steps.bus.calls[-1].fail()
    count = len(steps.bus.calls)
    steps.timers.advance(1.0)
    assert steps.methods()[count:] == ['isScriptLoaded'] and not steps.succeeded()
    steps.answer(('isScriptLoaded', True))
    assert steps.succeeded() == 1 and steps.give_ups == [], steps.text()


def test_every_wait_says_so_at_1_10_30_and_60_seconds_and_each_5_minutes(steps):
    steps.loader.begin()                            # a wait for KWin, without a limit
    lines, said_at = WaitLines(steps.timers.clock), []
    for pause in [0.5] * 1300 + [700.0, 0.5, 199.0, 0.5]:       # one long pause: a suspend
        steps.timers.now += pause
        if lines.due():
            said_at.append(lines.elapsed())
    assert said_at == [1.0, 10.0, 30.0, 60.0, 300.0, 600.0, 1350.0, 1549.5]
    # The two waits with a limit
    steps.bus.on_owner(':1.7')
    steps.timers.advance(REFUSED_LIMIT_S - 1.0)
    assert steps.text().count('Still waiting for KWin to load the script') == 2, steps.text()
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', True))
    steps.timers.advance(REPORT_LIMIT_S - 1.0)
    assert steps.text().count("Still waiting for the KWin script's first report") == 2, steps.text()


def test_report_counts_at_the_limit_when_no_answer_comes(steps):
    steps.begin()
    steps.load_up_to('isScriptLoaded')
    steps.loader.report_arrived()
    for _ in range(int(REFUSED_LIMIT_S)):
        if not steps.bus.calls[-1].cancelled and steps.loader.current_call is not None:
            steps.bus.calls[-1].fail()
        steps.timers.advance(1.0)
    assert steps.succeeded() == 1 and steps.give_ups == [], steps.text()
    assert steps.methods().count('unloadScript') == 2


def test_report_of_a_script_that_is_gone_does_not_count_at_the_limit(steps):
    steps.begin()
    steps.load_up_to('isScriptLoaded')
    steps.answer(('isScriptLoaded', False))         # a disabled package: on to the second name
    steps.load_up_to('isScriptLoaded')
    steps.loader.report_arrived()
    steps.answer(('isScriptLoaded', False))
    steps.timers.now += REFUSED_LIMIT_S             # the limit passes during the pause
    steps.loader.on_tick()
    assert len(steps.give_ups) == 1 and not steps.succeeded(), steps.text()
    assert f"KWin does not keep '{SECOND_NAME}' loaded" in steps.give_ups[0]


# ------------------------------------------------------------------------ the start() at a give-up


def give_up_on_refusals(steps):
    """Each try's load is refused until the limit"""
    for _ in range(100):
        if steps.give_ups:
            return
        if steps.loader.current_call is not None:
            steps.load_up_to('loadScript')
            steps.answer(('loadScript', -1))
        steps.timers.advance(0.3)
    raise AssertionError(steps.text())


def test_give_up_without_a_loaded_script_starts_the_installed_one(steps):
    steps.begin()
    give_up_on_refusals(steps)
    assert steps.methods()[-2:] == ['loadScript', 'start'] and len(steps.give_ups) == 1
    # Its reply is followed by one more, then nothing
    steps.bus.calls[-1].reply()
    steps.bus.calls[-1].reply()
    steps.timers.advance(30.0)
    assert steps.methods()[-3:] == ['loadScript', 'start', 'start']
    # What it started reports: one line, however often
    steps.loader.report_arrived()
    steps.loader.report_arrived()
    assert steps.text().count('has come after all') == 1 and len(steps.give_ups) == 1


@pytest.mark.parametrize('case', ['new-owner', 'same-owner-again', 'error'])
def test_no_second_start_into_a_new_load(steps, case):
    steps.begin()
    give_up_on_refusals(steps)
    last_start = steps.bus.calls[-1]
    if case == 'error':
        last_start.fail()
        assert steps.bus.calls[-1] is last_start
        return
    steps.bus.on_owner('')
    steps.bus.on_owner(':1.9' if case == 'new-owner' else ':1.7')
    count = len(steps.bus.calls)
    last_start.reply()
    assert len(steps.bus.calls) == count and steps.bus.calls[-1].method == 'unloadScript'


@pytest.mark.parametrize('case', ['loaded', 'no-file'])
def test_no_start_at_a_give_up_when_the_script_is_loaded_or_nothing_was_unloaded(steps, case):
    if case == 'no-file':
        steps.script.unlink()
    steps.begin()
    if case == 'loaded':
        for _ in range(int(REPORT_LIMIT_S) + 1):
            if steps.methods()[-1] == 'unloadScript':
                steps.load_up_to('isScriptLoaded')
            if steps.loader.current_call is not None:
                steps.answer(('isScriptLoaded', True))
            steps.timers.advance(1.0)
    assert len(steps.give_ups) == 1, steps.text()
    assert steps.methods().count('start') == int(case == 'loaded')


def test_give_up_reaches_the_fallback_when_the_bus_refuses_the_start(steps):
    steps.begin()
    steps.load_up_to('loadScript')

    def refuse(*args, **kwargs):
        raise Failure('org.freedesktop.DBus.Error.Disconnected')
    steps.bus.call_async = refuse
    steps.answer(('loadScript', -1))
    steps.timers.advance(REFUSED_LIMIT_S + 1.0)
    assert len(steps.give_ups) == 1 and "Could not ask KWin for 'start'" in steps.text()


# ------------------------------------------------------------------------ KWin's bus name


def test_kwin_change_is_told_for_each_owner_but_the_first(steps):
    steps.loader.begin()
    told = []
    for owner, expected in ((':1.7', 0), (':1.7', 0), (':1.8', 1), ('', 2), ('', 2), (':1.9', 3)):
        steps.bus.on_owner(owner)
        told.append(owner)
        assert len(steps.kwin_changes) == expected, (told, steps.kwin_changes)


def test_no_owner_at_the_start_is_no_change(steps):
    steps.begin(owner='')
    assert steps.kwin_changes == []


def test_wait_for_an_owner_the_bus_does_not_name_is_told(steps):
    steps.loader.begin()
    assert steps.lines == []
    steps.timers.advance(11.0)
    waits = [line for line in steps.lines if "Waiting for KWin: its bus name 'org.kde.KWin'" in line]
    assert len(waits) == 2 and 'the bus has not answered who owns it' in waits[0], steps.text()
    # KWin's name can still get an owner that the bus does tell about
    steps.bus.on_owner(':1.7')
    assert steps.methods() == ['unloadScript']
    steps.timers.advance(3.0)
    assert steps.text().count('Waiting for KWin') == 2, steps.text()


def test_stop_while_waiting_for_kwin_ends_the_wait(steps):
    steps.loader.begin()
    steps.loader.stop()
    steps.timers.advance(20.0)
    assert steps.lines == [] and steps.timers.timers == {} and steps.bus.on_owner is None


# ------------------------------------------------------------------------ beside the fallback


class ScriptingModel:
    """KWin's script list for two callers. An unloaded script goes at the next loop pass, a
    started one reports there (when there is an active window)."""

    def __init__(self, package, window, on_report):
        self.package, self.window, self.on_report = package, window, on_report
        self.loaded, self.leaving, self.running, self.reports = set(), set(), set(), 0

    def loop_pass(self):
        for name in self.leaving:
            self.loaded.discard(name)
            self.running.discard(name)
        self.leaving = set()
        for _ in range(self.reports if self.window else 0):
            self.on_report()
        self.reports = 0

    def serve(self, method, args):
        name = args[-1] if args else INSTALLED_NAME
        if method == 'unloadScript':
            self.leaving |= {name} & self.loaded
            return name in self.loaded
        if method == 'loadScript':
            if name in self.loaded:
                return -1
            self.loaded.add(name)
            return len(self.loaded) - 1
        if method == 'isScriptLoaded':
            return name in self.loaded
        assert method == 'start', method
        if self.package == 'disabled':
            self.leaving |= {name} & self.loaded
        elif self.package == 'enabled':
            self.loaded.add(name)
        self.reports += len(self.loaded - self.running - self.leaving)
        self.running |= self.loaded
        return None


def run_beside_the_reload(steps, data_home, turns, package, window):
    """The loader and the setup's reload of the installed script in one new KWin. 'turns' has
    one (loader steps, queued) for each of the reload's calls: how far the loader gets before
    it, and whether that call was in KWin's queue by then, so that no loop pass comes between."""
    kwin = ScriptingModel(package, window, steps.loader.report_arrived)
    turns = iter(turns)

    def loader_step(then_pass=True):
        if steps.loader.current_call is None:
            steps.timers.advance(0.25)
            return
        call = steps.bus.calls[-1]
        value = kwin.serve(call.method, call.args)
        if then_pass:
            kwin.loop_pass()
        call.reply(*(() if value is None else (value,)))

    def tool(cmd_lst, **_kwargs):
        count, queued = next(turns, (0, False))
        for step in range(count):
            loader_step(then_pass=not (queued and step == count - 1))
        value = kwin.serve(cmd_lst[3].rpartition('.')[2], cmd_lst[4:])
        if not queued:
            kwin.loop_pass()
        return subprocess.CompletedProcess(cmd_lst, 0, str(value).lower(), '')

    def sleep(seconds):
        kwin.loop_pass()
        steps.timers.advance(seconds)
    steps.begin()
    KWinScriptReloader(log=steps.lines.append, qdbus_cmd='qdbus', runner=tool, sleep=sleep,
                       clock=steps.timers.clock,
                       environ={'XDG_DATA_HOME': str(data_home)}).reload_script()
    for _ in range(400):
        if steps.loader.phase == PHASE_DONE:
            break
        loader_step()
    kwin.loop_pass()
    return kwin


@pytest.mark.parametrize('window', [True, False], ids=['window', 'no-window'])
@pytest.mark.parametrize('package', ['enabled', 'disabled', None])
def test_a_script_runs_after_a_load_beside_the_setups_reload(tmp_path, package, window):
    # KWin was restarted while the setup runs. In whatever order their calls come, a script is
    # left running, and the loader takes its report
    script = tmp_path / KWIN_SCRIPT_REL_PATH
    script.parent.mkdir(parents=True)
    script.write_text('// a script')
    for counts in itertools.product(LOADER_STEPS, repeat=4):
        for queued in QUEUED:
            steps = Steps(tmp_path)
            turns = list(zip(counts, queued))
            kwin = run_beside_the_reload(steps, tmp_path, turns, package, window)
            assert kwin.running, (turns, steps.text())
            assert steps.succeeded() == int(window), (turns, steps.text())
            assert len(steps.give_ups) == int(not window), (turns, steps.text())


# ------------------------------------------------------------------------ the setup's Python


@pytest.mark.parametrize('toshy_python, used', [
    ('program', True), ('not-executable', False), ('missing', False), ('relative', False),
    ('', False), (None, False)])
def test_setup_runs_under_the_launchers_python(tmp_path, monkeypatch, toshy_python, used):
    program = tmp_path / 'program'
    for path, mode in ((program, 0o755), (tmp_path / 'not-executable', 0o644)):
        path.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/ran"\n')
        path.chmod(mode)
    monkeypatch.chdir(tmp_path)
    value = {'relative': 'program', '': '', None: None}.get(toshy_python,
                                                             str(tmp_path / str(toshy_python)))
    child = SetupChild('the-setup.py', log=lambda level, text: None,
                       child_watch=lambda pid, callback: None,
                       environ={} if value is None else {'TOSHY_PYTHON': value})
    assert child.python() == (str(program) if used else sys.executable)
    if used:
        child.start()
        assert child.proc.wait(timeout=10) == 0
        assert (tmp_path / 'ran').read_text() == '-u the-setup.py\n'

# End of file #
