#!/usr/bin/env python3
"""
tests/test_install_watch_dots.py

Checks the line of spaced dots that 'setup_toshy.py' prints while it watches the config
service (verify_config_service_stable(), class WatchDotsLine): one '  .' for each whole second
waited, on one line, ended by a newline before whatever is printed next.

  - A full watch prints the whole line (one dot per second of the watch) between the line
    saying what is watched and the result line.
  - An early end (the service stops after a few seconds, at the first look, or before the
    watch) prints the dots of the seconds waited and ends the line; with no dot there is no
    empty line.
  - A poll step shorter than a second gives no dot per look but one per second; a longer one
    gives the seconds' dots at its look. At each look the dots on screen match the whole
    seconds waited.
  - The sleeps and the looks at the service (their number and their times on a fake clock
    that the watch's injectable sleep moves) follow the schedule of the watch before the dots
    were added, written out here as literal lists and as that loop's own arithmetic.
  - Ctrl+C (KeyboardInterrupt in a sleep) and an exception from a look end the line and pass
    on unchanged.
  - A stdout that raises on a dot (a broken pipe, a closed file) stops the dots; the watch
    goes on to its normal result.
  - Through the closing of the install (the harness of 'test_reboot_decision.py'), the dots
    stand on their own line between the watch's first lines and the result.

Stand-ins: the service's state and restart count come from Python functions set on the
installer module; nothing runs 'systemctl', and the sleep never sleeps.

The installer is imported through 'test_runtime_link_state.py'.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import io
import os
import sys
import errno

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import TESTS_DIR     # noqa: E402
sys.path.insert(0, TESTS_DIR)
import test_runtime_link_state as link_cases
import test_reboot_decision as decision_cases

installer = link_cases.installer

DOT = '  .'
WATCH_SECS = installer.config_service_watch_secs
FIRST_LINE = ("Checking that 'toshy-config.service' keeps running for "
              f"{WATCH_SECS} seconds (ends early if")
SECOND_LINE = "it stops), then looking for the keymapper's virtual keyboard..."
KEPT_LINE = (f"'toshy-config.service' kept running for {WATCH_SECS} seconds, "
             "without a restart.")


class _DotBreakingStream(io.StringIO):
    """A stdout that takes 'good_dots' dots and then raises 'dot_error' on every further dot;
    other text is kept."""

    def __init__(self, good_dots, dot_error):
        super().__init__()
        self.good_dots = good_dots
        self.dot_error = dot_error
        self.dot_tries = 0

    def write(self, out_text):
        if out_text == DOT:
            self.dot_tries += 1
            if self.dot_tries > self.good_dots:
                raise self.dot_error
        return super().write(out_text)


class _WatchRun:
    """
    Run verify_config_service_stable() with a fake clock. 'look_states' are the states the
    looks during the watch get in turn (the last repeats); the look before the watch gets
    'first_state'. 'interrupt_at_sleep' raises KeyboardInterrupt in that sleep (counted from
    1), 'raise_at_look' raises RuntimeError at that look during the watch (from 1).
    """

    def __init__(self, poll_secs=1, look_states=('active',), first_state='active',
                 restarts=(4, 4), interrupt_at_sleep=None, raise_at_look=None,
                 out_stream=None):
        self.poll_secs = poll_secs
        self.look_states = look_states
        self.first_state = first_state
        self.restarts = list(restarts)
        self.interrupt_at_sleep = interrupt_at_sleep
        self.raise_at_look = raise_at_look
        self.out_stream = io.StringIO() if out_stream is None else out_stream
        self.clock_secs = 0
        self.sleeps = []
        self.look_times = []
        self.dots_at_looks = []
        self.result = None
        self.raised = None

    def _sleep(self, step_secs):
        self.sleeps.append(step_secs)
        if self.interrupt_at_sleep == len(self.sleeps):
            raise KeyboardInterrupt()
        self.clock_secs += step_secs

    def _state(self):
        self.look_times.append(self.clock_secs)
        self.dots_at_looks.append(self.out_stream.getvalue().count(DOT))
        look_number = len(self.look_times) - 1
        if look_number == 0:
            return self.first_state
        if self.raise_at_look == look_number:
            raise RuntimeError('look failed')
        return self.look_states[min(look_number, len(self.look_states)) - 1]

    def _restarts(self):
        return self.restarts.pop(0) if self.restarts else None

    def run(self):
        stand_ins = decision_cases._Patched(
            config_service_poll_secs=self.poll_secs,
            config_service_watch_sleep=self._sleep,
            config_service_state=self._state,
            config_service_restarts=self._restarts,
            config_service_exit_props=lambda: None,
        )
        saved_stdout = sys.stdout
        try:
            with stand_ins:
                sys.stdout = self.out_stream
                self.result = installer.verify_config_service_stable()
        except BaseException as watch_exc:
            self.raised = watch_exc
        finally:
            sys.stdout = saved_stdout
        self.output_text = self.out_stream.getvalue()
        self.lines = self.output_text.splitlines()
        return self


def _dots_line(dot_count):
    return DOT * dot_count


def _old_schedule(poll_secs, watch_secs=WATCH_SECS):
    """The sleeps of the watch loop before the dots: the same arithmetic, written out."""
    sleeps = []
    waited_secs = 0
    while waited_secs < watch_secs:
        step_secs = min(poll_secs, watch_secs - waited_secs)
        sleeps.append(step_secs)
        waited_secs += step_secs
    return sleeps


def _look_times(sleeps):
    """The clock at each look: one before the watch, then one after each sleep."""
    look_times = [0]
    for step_secs in sleeps:
        look_times.append(look_times[-1] + step_secs)
    return look_times


def test_full_watch_prints_the_whole_line():
    watch = _WatchRun().run()
    assert watch.raised is None, watch.raised
    assert watch.result == (True, None, None), watch.result
    assert watch.lines == [FIRST_LINE, SECOND_LINE, _dots_line(WATCH_SECS), KEPT_LINE], (
        watch.output_text)
    assert watch.lines[2] == '  .  .  .  .  .  .  .  .  .  .', watch.lines[2]
    assert watch.output_text.endswith(KEPT_LINE + '\n'), watch.output_text
    assert '\r' not in watch.output_text and '\x1b' not in watch.output_text
    assert watch.dots_at_looks == list(range(WATCH_SECS + 1)), watch.dots_at_looks
    return True


def test_early_end_prints_the_seconds_waited():
    """The service stops at the look after 4, 7 and 1 seconds (poll step 1 second), at the
    first look of a half-second step, and before the watch."""
    cases = [
        ('after 4 s',      1,   ('active', 'active', 'active', 'inactive'), 'active', 4),
        ('after 7 s',      1,   ('active',) * 6 + ('failed',), 'active', 7),
        ('after 1 s',      1,   ('deactivating',), 'active', 1),
        ('first half step', 0.5, ('inactive',), 'active', 0),
        ('before watch',   1,   ('active',), 'inactive', 0),
    ]
    for label, poll_secs, look_states, first_state, dot_count in cases:
        watch = _WatchRun(poll_secs=poll_secs, look_states=look_states,
                          first_state=first_state).run()
        assert watch.raised is None, (label, watch.raised)
        assert watch.result[0] is False, (label, watch.result)
        assert watch.output_text.count(DOT) == dot_count, (label, watch.output_text)
        assert KEPT_LINE not in watch.output_text, (label, watch.output_text)
        if first_state != 'active':
            assert watch.output_text == '', (label, watch.output_text)
            continue
        if dot_count:
            assert watch.lines == [FIRST_LINE, SECOND_LINE, _dots_line(dot_count)], (
                label, watch.output_text)
            assert watch.output_text.endswith(_dots_line(dot_count) + '\n'), label
            assert f'after about {dot_count} seconds' in watch.result[1], (label, watch.result)
        else:
            assert watch.lines == [FIRST_LINE, SECOND_LINE], (label, watch.output_text)
            assert watch.output_text.endswith(SECOND_LINE + '\n'), (label, watch.output_text)
    return True


def test_restart_found_at_the_end_ends_the_line():
    watch = _WatchRun(restarts=(5, 6)).run()
    assert watch.result[0] is False and 'restart count 5, then 6' in watch.result[1], (
        watch.result)
    assert watch.lines == [FIRST_LINE, SECOND_LINE, _dots_line(WATCH_SECS)], watch.output_text
    assert watch.output_text.endswith('\n'), watch.output_text
    return True


def test_short_and_long_poll_steps_give_one_dot_per_second():
    """Poll steps of a quarter, a half, three quarters, a tenth (a sum that falls just short
    of each second) and three seconds: at each look the dots match the whole seconds waited,
    and the full line has one dot per second of the watch."""
    for poll_secs in (0.25, 0.5, 0.75, 0.1, 3):
        watch = _WatchRun(poll_secs=poll_secs).run()
        assert watch.result == (True, None, None), (poll_secs, watch.result)
        assert watch.lines == [FIRST_LINE, SECOND_LINE, _dots_line(WATCH_SECS), KEPT_LINE], (
            poll_secs, watch.output_text)
        # round(..., 6): ten steps of 0.1 add up to 0.9999999999999999, one second waited.
        expected_dots = [min(WATCH_SECS, int(round(look_time, 6)))
                         for look_time in watch.look_times]
        assert watch.dots_at_looks == expected_dots, (poll_secs, watch.look_times,
                                                      watch.dots_at_looks)
    return True


def test_sleeps_and_looks_follow_the_old_schedule():
    """The sleeps and the times of the looks, as literal lists for steps of 1, 3 and 0.75
    seconds, and as the old loop's arithmetic for steps of 0.5, 0.1 and 0.25."""
    literal_cases = [
        (1,    [1] * 10),
        (3,    [3, 3, 3, 1]),
        (0.75, [0.75] * 13 + [0.25]),
    ]
    for poll_secs, expected_sleeps in literal_cases:
        watch = _WatchRun(poll_secs=poll_secs).run()
        assert watch.sleeps == expected_sleeps, (poll_secs, watch.sleeps)
        assert watch.sleeps == _old_schedule(poll_secs), (poll_secs, watch.sleeps)
        assert watch.look_times == _look_times(expected_sleeps), (poll_secs, watch.look_times)
    for poll_secs in (0.5, 0.1, 0.25):
        watch = _WatchRun(poll_secs=poll_secs).run()
        assert watch.sleeps == _old_schedule(poll_secs), (poll_secs, watch.sleeps)
        assert watch.look_times == _look_times(watch.sleeps), (poll_secs, watch.look_times)
    stopped = _WatchRun(look_states=('active', 'active', 'active', 'active', 'failed')).run()
    assert stopped.sleeps == [1] * 5, stopped.sleeps
    assert stopped.look_times == [0, 1, 2, 3, 4, 5], stopped.look_times
    return True


def test_ctrl_c_leaves_a_fresh_line():
    """KeyboardInterrupt in the seventh sleep (six dots shown) and in the first (none)."""
    for interrupt_at_sleep, dot_count in ((7, 6), (1, 0)):
        watch = _WatchRun(interrupt_at_sleep=interrupt_at_sleep).run()
        assert isinstance(watch.raised, KeyboardInterrupt), (interrupt_at_sleep, watch.raised)
        assert watch.result is None, watch.result
        assert len(watch.sleeps) == interrupt_at_sleep, watch.sleeps
        expected_lines = [FIRST_LINE, SECOND_LINE] + ([_dots_line(dot_count)] if dot_count
                                                      else [])
        assert watch.lines == expected_lines, (interrupt_at_sleep, watch.output_text)
        assert watch.output_text.endswith('\n'), (interrupt_at_sleep, watch.output_text)
    return True


def test_exception_from_a_look_ends_the_line():
    watch = _WatchRun(raise_at_look=3).run()
    assert isinstance(watch.raised, RuntimeError), watch.raised
    assert watch.lines == [FIRST_LINE, SECOND_LINE, _dots_line(3)], watch.output_text
    assert watch.output_text.endswith('\n'), watch.output_text
    return True


def test_stdout_that_fails_on_dots_does_not_stop_the_watch():
    """The stream refuses the first dot (broken pipe), the fourth (closed file) and the
    seventh (another OSError): the dots stop, the watch runs its full length and ends as it
    would, with a fresh line after the dots that got through."""
    cases = [
        (0, BrokenPipeError(errno.EPIPE, 'Broken pipe')),
        (3, ValueError('I/O operation on closed file.')),
        (6, OSError(errno.EIO, 'Input/output error')),
    ]
    for good_dots, dot_error in cases:
        out_stream = _DotBreakingStream(good_dots, dot_error)
        watch = _WatchRun(out_stream=out_stream).run()
        assert watch.raised is None, (good_dots, watch.raised)
        assert watch.result == (True, None, None), (good_dots, watch.result)
        assert watch.sleeps == [1] * WATCH_SECS, (good_dots, watch.sleeps)
        assert len(watch.look_times) == WATCH_SECS + 1, (good_dots, watch.look_times)
        assert out_stream.dot_tries == good_dots + 1, (good_dots, out_stream.dot_tries)
        expected_lines = ([FIRST_LINE, SECOND_LINE]
                          + ([_dots_line(good_dots)] if good_dots else []) + [KEPT_LINE])
        assert watch.lines == expected_lines, (good_dots, watch.output_text)
    return True


def test_dots_stand_on_their_own_line_in_the_closing():
    """The install's closing with the harness of 'test_reboot_decision.py': a watch that
    passes, and one where the service fails after three seconds."""
    with decision_cases._Devices() as devices:
        passed = decision_cases._run_closing(decision_cases._FakeSubprocess(), devices)
        stopped = decision_cases._run_closing(decision_cases._FakeSubprocess(active_answers=(
            'active', 'active', 'active', 'failed')), devices, reasons=['udev'])
    for closing, dot_count, next_text in ((passed, WATCH_SECS, KEPT_LINE),
                                          (stopped, 3, None)):
        dot_index = closing.lines.index(SECOND_LINE) + 1
        assert closing.lines[dot_index] == _dots_line(dot_count), closing.output_text
        assert closing.output_text.count(DOT) == dot_count, closing.output_text
        if next_text is not None:
            assert closing.lines[dot_index + 1] == next_text, closing.output_text
        else:
            assert DOT not in closing.lines[dot_index + 1], closing.output_text
    assert "after about 3 seconds" in ' '.join(stopped.lines), stopped.output_text
    return True


def main() -> int:
    test_fns = [
        test_full_watch_prints_the_whole_line,
        test_early_end_prints_the_seconds_waited,
        test_restart_found_at_the_end_ends_the_line,
        test_short_and_long_poll_steps_give_one_dot_per_second,
        test_sleeps_and_looks_follow_the_old_schedule,
        test_ctrl_c_leaves_a_fresh_line,
        test_exception_from_a_look_ends_the_line,
        test_stdout_that_fails_on_dots_does_not_stop_the_watch,
        test_dots_stand_on_their_own_line_in_the_closing,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_count = sum(results_lst)
    print(f'{passed_count}/{len(results_lst)} passed')
    return 0 if passed_count == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
