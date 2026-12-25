#!/usr/bin/env python3
"""
tests/test_kwin_script_loader_steps.py

The KWin script loader of the Toshy KWin D-Bus service
('kwin-dbus-service/toshy_kwin_script_loader.py') step by step, with a stand-in bus, timers and
clock: each reply, report, error and passing second comes when the test says so, in orders that a
real bus gives only now and then. 'tests/test_kwin_load_by_path.py' runs the whole service on a
private bus.
"""
__version__ = '20261225'

import os
import sys

import pytest

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(REPO_DIR, 'kwin-dbus-service'))
from toshy_kwin_script_loader import (                                      # noqa: E402
    KWinScriptLoader, INSTALLED_NAME, SECOND_NAME, REFUSED_LIMIT_S, REPORT_LIMIT_S)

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


def test_kwin_change_is_told_while_the_setup_runs(steps):
    steps.begin()
    steps.loader.hold()
    steps.bus.on_owner(':1.8')
    assert steps.kwin_changes == [':1.8']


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

# End of file #
