#!/usr/bin/env python3
"""
tests/test_start_notice_rules.py

The rules of the start notice, held on its decision function decide()
('scripts/toshy-start-notice.py') with timed scenes (tests/start_notice_scenes.py): no
process, no clock, no I/O. Each rule of the module's docstring is a test here, and so is each
wrong outcome of the per-start watcher it replaces:

  - a restart by hand during a quiet sequence got no splash
    (test_restart_by_hand_after_a_reported_loop_gets_a_splash);
  - a restart by hand at second 38 of a slow start was reported "did not start" while it
    was starting, and left a stale record
    (test_restart_by_hand_at_second_38_starts_the_limit_again);
  - a fourth start was swallowed (test_fourth_and_later_starts_are_followed).

Crafted scenes vary their times and process ids (no two-value alternation): restarts come at
irregular intervals, and each scene has one fact out of the simple pattern (a repeated poke, a
late window, a start seen while it comes up).
"""
__version__ = '20261222'

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, TESTS_DIR     # noqa: E402
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import start_notice_scenes as scenes     # noqa: E402
from start_notice_scenes import Scene, unit, waiting     # noqa: E402

notice = scenes.notice
LIMIT = notice.LIMIT_SECS


def _start(when, pid, restarts=0):
    """A start: the unit runs with a new main process, which pokes."""
    return [(when, 'unit', unit('active', pid, restarts)), (when, 'poke')]


def _window(when, what, value=None):
    return (when, 'window', what, value)


def _loop(first_at, pids, gaps, first_restarts=1):
    """Automatic restarts: each pid runs for a moment, crashes, waits, starts again."""
    facts, when = [], first_at
    for number, (pid, gap) in enumerate(zip(pids, gaps)):
        restarts = first_restarts + number
        facts += [(when - 1.5, 'unit', waiting(restarts - 1))]
        facts += _start(when, pid, restarts)
        when += gap
    return facts, when


def test_first_start_shows_starting_then_ready():
    facts = (_start(0.5, 4377) + [_window(1.25, 'shown'), (0.75, 'poke'),
                                  (5.0, 'ready', 4377), _window(7.75, 'exited', 0)])
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    assert scene.statuses() == ['splash pid=4377', 'idle']
    # Seen ready at the look at 5.5 s, 5 s after the start at 0.5 s.
    assert "after 5 s; showing 'ready'" in scene.log(), scene.log()
    assert scene.state.mode == 'idle'
    # Idle again: no look after the outcome without a poke.
    assert not [when for when in scene.looks if when > 6]


def test_restart_by_hand_at_second_38_starts_the_limit_again():
    """A slow start, restarted by hand at second 38: the sequence and its limit start again
    in the same window; it ends in "ready", nothing is left reported."""
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'),
                                 (37.75, 'unit', unit('inactive', 0, 0)),
                                 (38.0, 'unit', unit('activating', 0, 0)),
                                 (38.5, 'unit', unit('active', 5120, 0)), (38.5, 'poke'),
                                 (66.0, 'ready', 5120), _window(68.25, 'exited', 0)]
    scene = Scene(facts).run(120)
    assert scene.shown() == [('open', 'starting'), ('say', 'starting'), ('say', 'ready')]
    assert 'failed' not in scene.words()
    assert 'the sequence starts again' in scene.log()
    # The duration is counted from the restart by hand (it was seen at 38 s, coming up).
    assert "up (main process '5120') after 28 s" in scene.log(), scene.log()
    assert scene.state.mode == 'idle' and scene.state.quiet_starts == 0
    assert scene.statuses()[-1] == 'idle'


def test_restart_by_hand_after_a_reported_loop_gets_a_splash():
    """A loop reported "did not start", followed quietly; then a restart by hand: a full
    sequence in a new window, ending in "ready"."""
    facts, after = _loop(6.0, [4402, 4419, 4436, 4455, 4470, 4489, 4507, 4522, 4540, 4561],
                         [6, 7, 6, 8, 6, 6, 7, 6, 9, 6])
    facts = _start(0.0, 4377) + [_window(0.75, 'shown')] + facts
    facts += [_window(57.0, 'exited', 0)]
    facts += [(after, 'unit', unit('inactive', 0, 0))]
    facts += _start(after + 0.5, 5980, 0) + [_window(after + 1.5, 'shown'),
                                             (after + 6.25, 'ready', 5980)]
    scene = Scene(facts).run(after + 20)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed'), ('open', 'starting'),
                             ('say', 'ready')]
    assert "the restart loop's 'did not start' is forgotten" in scene.log()
    assert scene.state.mode == 'idle'


def test_fourth_and_later_starts_are_followed():
    """Starts by hand one after another, at irregular gaps, some while an outcome shows and
    one while the last window is closing: each gets "starting" and its outcome."""
    times = [0.0, 9.5, 12.25, 27.0, 31.75, 48.5]
    pids = [4377, 4980, 5003, 5611, 5612, 6290]
    facts = []
    for when, pid in zip(times, pids):
        facts += _start(when, pid, 0) + [(when + 3.25, 'ready', pid)]
    facts += [_window(0.5, 'shown'), _window(39.0, 'exited', 0)]
    scene = Scene(facts).run(80)
    words = scene.words()
    assert words.count('starting') == len(times), scene.shown()
    # The second start was restarted before it was ready (12.25 s < 9.5 + 3.25 s).
    assert words.count('ready') == len(times) - 1 and words[-1] == 'ready'
    assert 'failed' not in words
    # The window closed after the fifth "ready": the sixth start opens a new one.
    assert [kind for kind, word in scene.shown() if kind == 'open'] == ['open', 'open']


def test_automatic_restarts_keep_the_limit():
    """Crashes during the sequence belong to it: the limit runs from the start by hand."""
    facts, _ = _loop(7.0, [4391, 4408, 4442], [8, 14, 60])
    facts = _start(0.0, 4377) + [_window(1.0, 'shown')] + facts
    scene = Scene(facts).run(70)
    failed_at = [when for when, kind, word in scene.shown_at() if word == 'failed']
    assert failed_at == [LIMIT], scene.shown_at()
    assert scene.words() == ['starting', 'failed']
    assert scene.log().count('during the sequence') == 3
    assert scene.statuses()[0] == 'splash pid=4377'


def test_quiet_loop_then_repair_then_crash():
    """After "did not start", the loop's restarts show nothing; a repair (ready without a
    restart by hand) shows "ready" once and clears the memory; a crash after it gets a normal
    sequence."""
    facts, after = _loop(5.0, [4402, 4431, 4433, 4470, 4502, 4539, 4561, 4590],
                         [7, 6, 9, 6, 6, 8, 6, 30])
    facts = _start(0.0, 4377) + [_window(1.0, 'shown')] + facts
    facts += [_window(56.0, 'exited', 0), (after - 25, 'ready', 4590)]
    crash_at = after + 11
    facts += [_window(after - 22, 'shown'), _window(after - 20, 'exited', 0),
              (crash_at - 1, 'unit', waiting(9))] + _start(crash_at, 4733, 10)
    facts += [(crash_at + 2.5, 'ready', 4733)]
    scene = Scene(facts).run(crash_at + 10)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed'), ('open', 'ready'),
                             ('open', 'starting'), ('say', 'ready')], scene.shown()
    assert scene.log().count('following it quietly') == 1
    assert 'restarts followed quietly; showing' in scene.log()


def test_start_without_a_reset_count_during_the_loop_is_quiet_and_ends_ready():
    """'systemctl start' during the loop does not reset NRestarts: it is followed quietly
    and ends in "ready" when it works."""
    facts = _start(0.0, 4377) + [_window(0.5, 'shown'), (46.0, 'unit', waiting(3)),
                                 _window(55.5, 'exited', 0)]
    facts += _start(61.0, 4950, 4) + [(61.5, 'poke'), (64.75, 'ready', 4950)]
    scene = Scene(facts).run(80)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed'), ('open', 'ready')]


def test_still_starting_at_the_limit_then_ready():
    facts = _start(0.0, 4377) + [_window(2.0, 'shown'), (52.25, 'ready', 4377)]
    scene = Scene(facts).run(70)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed'), ('say', 'ready')]
    assert scene.state.mode == 'idle' and scene.state.quiet_starts == 0
    assert 'after 0 restarts followed quietly' in scene.log()


def test_single_crash_with_nothing_reported_gets_a_sequence():
    facts = _start(0.0, 4377) + [(3.0, 'ready', 4377), _window(1.0, 'shown'),
                                 _window(5.5, 'exited', 0), (29.0, 'unit', waiting(0))]
    facts += _start(34.0, 4512, 1) + [(37.5, 'ready', 4512)]
    scene = Scene(facts).run(60)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready'), ('open', 'starting'),
                             ('say', 'ready')]
    assert 'an automatic restart' in scene.log()


def test_stop_on_purpose_closes_the_splash():
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'),
                                 (6.0, 'unit', unit('deactivating', 4377, 0)),
                                 (6.5, 'unit', unit('inactive', 0, 0))]
    scene = Scene(facts).run(30)
    assert scene.shown() == [('open', 'starting'), ('say', 'stopped')]
    assert 'stopped on purpose' in scene.log() and scene.state.mode == 'idle'
    # One look down is not a stop (a restart passes through it).
    facts = _start(0.0, 4377) + [(6.0, 'unit', unit('inactive', 0, 0))] + _start(6.75, 4400, 0)
    scene = Scene(facts).run(20)
    assert 'stopped' not in scene.words()


def test_a_failed_service_shows_did_not_start_before_the_limit():
    facts = _start(0.0, 4377) + [(4.0, 'unit', unit('failed', 0, 0, result='exit-code',
                                                    status='78'))]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed')]
    assert "result 'exit-code', status '78'" in scene.log()
    assert scene.state.mode == 'idle'


def test_starts_that_end_before_the_keymapper_say_did_not_start():
    """The start script pokes before its early exits, so the poke's main process is the
    script itself. Exit 79 (no usable runtime; a notice service already running from earlier
    in the session sees it): the unit fails and the splash closes at once, the script's own
    notification saying why (test_a_missing_runtime_is_left_to_the_start_script). Exit 1 (an empty
    session type, a missing keymapper): a restart loop every 5 s, "did not start" at the
    limit. The X server wait: the script runs and never becomes the keymapper, "did not
    start" at the limit, and "ready" if the keymapper gets there later."""
    facts = _start(0.0, 4377) + [_window(0.75, 'shown'),
                                 (2.25, 'unit', unit('failed', 0, 0, result='exit-code',
                                                     status='79'))]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'stopped')]
    assert "status '79'" in scene.log() and scene.state.mode == 'idle'
    facts, _ = _loop(5.25, [4402, 4419, 4425, 4440, 4461, 4470, 4488, 4493],
                     [5.5, 5.25, 6.0, 5.5, 5.75, 5.25, 7.0, 5.5])
    facts = _start(0.0, 4377) + [_window(1.0, 'shown')] + facts
    scene = Scene(facts).run(60)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed')], scene.shown()
    assert [when for when, kind, word in scene.shown_at() if word == 'failed'] == [45.0]
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), (63.5, 'ready', 4377)]
    scene = Scene(facts).run(70)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed'), ('say', 'ready')], \
        scene.shown()


def test_a_long_loop_slows_down_and_never_gives_up():
    pids = [4400 + number * 17 + (number % 3) for number in range(80)]
    gaps = [6 + (number % 4) for number in range(80)]
    facts, after = _loop(5.0, pids, gaps)
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), _window(56.0, 'exited', 0)] + facts
    scene = Scene(facts).run(after)
    slow_from = LIMIT + notice.SLOW_AFTER_SECS
    early = [when for when in scene.looks if LIMIT + 10 < when < LIMIT + 40]
    late = [when for when in scene.looks if slow_from + 30 < when < slow_from + 130]
    # About one look a second, then one each 5 s plus one at each restart's poke.
    assert len(early) >= 28
    assert len(late) < 40, len(late)
    assert scene.log().count('looking every 5 s now') == 1
    assert scene.state.mode == 'reported' and scene.statuses()[-1].startswith('quiet pid=')
    assert scene.log().count('following it quietly') == 1


def test_preference_read_at_starts_by_hand_and_at_the_first_of_a_sequence():
    facts = _start(0.0, 4377) + [(2.0, 'ready', 4377)]
    scene = Scene(facts, preference=False).run(10)
    assert scene.shown() == [] and scene.count('read_preference') == 1
    assert "switched off in the preferences ('Start Splash'); none shown" in scene.log()
    # Switched on later: the next start by hand reads it again and shows.
    facts = (_start(0.0, 4377) + [(2.0, 'ready', 4377), (5.0, 'preference', True)]
             + _start(9.0, 4415, 0) + [(11.0, 'ready', 4415)])
    scene = Scene(facts, preference=False).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    # Automatic restarts inside a sequence do not read it; a restart by hand does.
    facts, _ = _loop(4.0, [4390, 4402, 4433], [5, 7, 5])
    facts = _start(0.0, 4377) + facts + _start(25.0, 4600, 0) + [(27.0, 'ready', 4600)]
    scene = Scene(facts).run(40)
    assert scene.count('read_preference') == 2
    # Off at a restart by hand during a sequence: the window closes.
    facts = (_start(0.0, 4377) + [(3.0, 'preference', False)] + _start(6.0, 4415, 0))
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'stopped')]


def test_service_start_finds_the_keymapper_ready_and_shows_nothing():
    facts = [(0.0, 'ready', 4377)]
    scene = Scene(facts, startup_look=unit('active', 4377, 2)).run(10)
    assert scene.shown() == [] and scene.state.mode == 'idle'
    assert 'is ready already; nothing shown' in scene.log()
    # Started by a start's poke: the poke makes it a sequence.
    facts = [(0.0, 'poke'), (3.0, 'ready', 4377)]
    scene = Scene(facts, startup_look=unit('active', 4377, 0)).run(10)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    # Nothing running at its start: idle, no look until a poke.
    scene = Scene([], startup_look=unit('inactive', 0, 0)).run(10)
    assert scene.looks == [] and scene.statuses() == []


def test_pokes_during_a_sequence_are_harmless():
    facts = _start(0.0, 4377) + [(1.0, 'poke'), (1.25, 'poke'), (8.5, 'poke'),
                                 (13.0, 'ready', 4377)]
    scene = Scene(facts).run(30)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    assert "after 13 s" in scene.log()


def test_start_seen_coming_up_is_one_start():
    """A start seen activating with no main process yet, then its process: one start."""
    facts = _start(0.0, 4377) + [(4.0, 'unit', waiting(0)),
                                 (9.0, 'unit', unit('activating', 0, 1)),
                                 (10.5, 'unit', unit('active', 4455, 1)), (10.5, 'poke'),
                                 (12.0, 'ready', 4455)]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    assert scene.log().count('during the sequence') == 1


def test_window_fallbacks():
    # No toolkit or display (status 5): a notification, then the outcome as one.
    facts = _start(0.0, 4377) + [_window(0.75, 'exited', 5), (4.0, 'ready', 4377)]
    scene = Scene(facts).run(10)
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'), ('notify', 'ready')]
    # Died while starting: the same.
    facts = _start(0.0, 4377) + [_window(2.0, 'shown'), _window(3.0, 'exited', -11)]
    scene = Scene(facts).run(50)
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'), ('notify', 'failed')]
    # Clicked away: nothing more for this start; the next start by hand gets a window.
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), _window(2.0, 'closed'),
                                 _window(2.25, 'exited', 0), (5.0, 'ready', 4377)]
    facts += _start(12.0, 4421, 0) + [(14.0, 'ready', 4421)]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('open', 'starting'), ('say', 'ready')]
    # A stop while notifications stand in: "stopped" replaces "starting".
    facts = _start(0.0, 4377) + [_window(0.5, 'exited', 5), (3.0, 'unit', unit('inactive'))]
    scene = Scene(facts).run(10)
    assert scene.shown()[-1] == ('notify', 'stopped')


def test_the_log_says_when_a_click_closed_the_window():
    """After a click closed the window the outcome is not shown, and its log line says so."""
    clicked = _start(0.0, 4377) + [_window(1.0, 'shown'), _window(2.0, 'closed'),
                                   _window(2.25, 'exited', 0)]
    because = '(the splash window was closed by a click)'
    scene = Scene(clicked + [(5.0, 'ready', 4377)]).run(10)
    assert f"after 5 s; not showing 'ready' {because}." in scene.log(), scene.log()
    assert "showing 'ready'" not in scene.log().replace("not showing 'ready'", ''), scene.log()
    scene = Scene(clicked).run(50)
    assert (f"(main process '4377'); not showing 'did not start' {because}, then following its "
            f"restarts quietly.") in scene.log(), scene.log()
    scene = Scene(clicked + [(3.0, 'unit', unit('inactive'))]).run(10)
    assert 'stopped on purpose; the splash window was closed by a click already.' in scene.log()
    scene = Scene(clicked + [(3.0, 'unit', unit('failed', result='exit-code', status='1'))])
    scene.run(10)
    assert f"s after its start; not showing 'did not start' {because}." in scene.log(), \
        scene.log()
    # Without the click: shown, as the lines say.
    scene = Scene(_start(0.0, 4377) + [_window(1.0, 'shown'), (5.0, 'ready', 4377)]).run(10)
    assert "after 5 s; showing 'ready'." in scene.log(), scene.log()


def _runtime_gone(status='79'):
    return unit('failed', result='exit-code', status=status)


def test_a_missing_runtime_is_left_to_the_start_script():
    """The config service ending with 79 (no usable runtime): its start script sends its own
    notification, so the splash closes or the 'starting' notification is withdrawn, without
    'did not start'. Any other status, or one that is not the number 79, says 'did not
    start'; a working start after it gets the full splash."""
    window = _start(0.0, 4377) + [_window(1.0, 'shown'), (3.0, 'unit', _runtime_gone())]
    scene = Scene(window).run(10)
    assert scene.shown() == [('open', 'starting'), ('say', 'stopped')], scene.shown()
    assert 'the start script reported the missing Python runtime itself' in scene.log()
    assert scene.state.mode == 'idle'
    # Notifications standing in: the 'starting' one is withdrawn.
    notified = _start(0.0, 4377) + [_window(0.5, 'exited', 5), (3.0, 'unit', _runtime_gone())]
    scene = Scene(notified).run(10)
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'),
                             ('withdraw', 'starting')], scene.shown()
    # A loop already followed quietly after 'did not start' that ends with 79: nothing more.
    quiet = _start(0.0, 4377) + [_window(1.0, 'shown'), (46.0, 'unit', waiting(1)),
                                 (52.0, 'unit', _runtime_gone())]
    scene = Scene(quiet).run(60)
    assert scene.shown() == [('open', 'starting'), ('say', 'failed')], scene.shown()
    assert ('the restart loop has ended; the start script reported the missing Python '
            'runtime itself.') in scene.log(), scene.log()
    assert scene.state.mode == 'idle'
    # Another status, or one that is not the number: 'did not start' as before.
    for status in ('1', '', 'seventy-nine', '790', '-79'):
        facts = _start(0.0, 4377) + [_window(1.0, 'shown'), (3.0, 'unit', _runtime_gone(status))]
        scene = Scene(facts).run(10)
        assert scene.shown() == [('open', 'starting'), ('say', 'failed')], (status,
                                                                            scene.shown())
    # The runtime back: the next start by hand gets the full splash.
    facts = window + [_window(5.0, 'exited', 0)] + _start(20.0, 4455, 0) + [
        _window(21.0, 'shown'), (24.0, 'ready', 4455)]
    scene = Scene(facts).run(30)
    assert scene.shown() == [('open', 'starting'), ('say', 'stopped'), ('open', 'starting'),
                             ('say', 'ready')], scene.shown()


def test_a_window_that_never_maps_gives_its_outcome_as_a_notification():
    """The window was started but never came on screen; it ends (its own limit, a crash, or
    with status 0) with an outcome pending: that outcome goes to a notification."""
    for word, facts_after, value in (
            ('ready', [(5.0, 'ready', 4377)], -14),
            ('ready', [(5.0, 'ready', 4377)], 0),
            ('failed', [], -14)):
        end_at = 47.0 if word == 'failed' else 9.5
        facts = _start(0.0, 4377) + facts_after + [_window(end_at, 'exited', value)]
        scene = Scene(facts).run(60)
        assert scene.shown() == [('open', 'starting'), ('say', word), ('notify', word)], \
            (word, value, scene.shown())
        assert 'ended without being shown' in scene.log(), scene.log()
    # Shown, then the same end: nothing more (the outcome was on screen).
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), (5.0, 'ready', 4377),
                                 _window(9.5, 'exited', -14)]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]


def test_the_window_is_reopened_once_per_sequence():
    """A window that ends with status 0 while its sequence is unresolved (it was closing
    after an outcome as the next start came) is opened again once; a second such end in the
    same sequence goes to notifications. A new start by hand allows one reopen again."""
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), _window(3.0, 'exited', 0),
                                 _window(3.5, 'shown'), _window(6.25, 'exited', 0),
                                 (8.0, 'ready', 4377)]
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('open', 'starting'), ('notify', 'starting'),
                             ('notify', 'ready')], scene.shown()
    assert scene.log().count('closed as the next start came; opening it again') == 1
    # The real case, twice: 'ready' shows, the window is closing when a start by hand comes.
    facts = (_start(0.0, 4377) + [_window(1.0, 'shown'), (4.0, 'ready', 4377)]
             + _start(5.5, 4412, 0) + [_window(5.75, 'exited', 0), _window(6.5, 'shown'),
                                       (9.0, 'ready', 4412)]
             + _start(10.25, 4460, 0) + [_window(10.5, 'exited', 0), _window(11.25, 'shown'),
                                         (13.0, 'ready', 4460), _window(15.5, 'exited', 0)])
    scene = Scene(facts).run(25)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready'), ('say', 'starting'),
                             ('open', 'starting'), ('say', 'ready'), ('say', 'starting'),
                             ('open', 'starting'), ('say', 'ready')], scene.shown()
    assert scene.count('notify') == 0
    assert scene.log().count('opening it again') == 2


def _restart(when, pid, restarts):
    """An automatic restart: the unit waits, then runs with a new main process, which pokes."""
    return [(when - 1.5, 'unit', waiting(restarts - 1))] + _start(when, pid, restarts)


def test_a_window_refused_for_the_session_is_tried_again_at_the_next_start():
    """The first start of a login has no session type yet (refused: 'no-session'): a
    'starting' notification. The automatic restart that has it opens the window, and once it
    is on screen the notification is withdrawn: one 'starting' standing at a time."""
    facts = (_start(0.0, 4377) + [_window(0.25, 'refused', 'no-session')]
             + _restart(5.5, 4402, 1) + [_window(6.75, 'shown'), (9.0, 'ready', 4402)])
    scene = Scene(facts).run(20)
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'), ('open', 'starting'),
                             ('withdraw', 'starting'), ('say', 'ready')], scene.shown()
    assert "refused at an earlier start ('no-session'); trying it again" in scene.log()
    # Refused again at the second start (still no display): the notification stays, no
    # second one; the third start, which has the display, gets the window.
    facts = (_start(0.0, 4377) + [_window(0.25, 'refused', 'no-display')]
             + _restart(5.5, 4402, 1) + [_window(5.75, 'refused', 'no-display')]
             + _restart(11.25, 4419, 2) + [_window(12.5, 'shown'), (14.0, 'ready', 4419)])
    scene = Scene(facts).run(25)
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'), ('open', 'starting'),
                             ('open', 'starting'), ('withdraw', 'starting'), ('say', 'ready')], \
        scene.shown()
    assert "the 'starting' notification stays" in scene.log()
    # A third start while the window tried again is still on its way: no second window (the
    # driver refuses one), the same window gets 'ready'.
    facts = (_start(0.0, 4377) + [_window(0.25, 'refused', 'no-session')]
             + _restart(5.5, 4402, 1) + _restart(10.75, 4425, 2)
             + [_window(12.0, 'shown'), (13.5, 'ready', 4425)])
    scene = Scene(facts).run(25)
    assert scene.count('open_window') == 2, scene.shown()
    assert scene.shown()[-2:] == [('withdraw', 'starting'), ('say', 'ready')], scene.shown()
    # The tried window ends without being shown: the outcome replaces the notification.
    facts = (_start(0.0, 4377) + [_window(0.25, 'refused', 'no-session')]
             + _restart(5.5, 4402, 1) + [(8.0, 'ready', 4402), _window(9.0, 'exited', -9)])
    scene = Scene(facts).run(20)
    assert scene.shown()[-2:] == [('say', 'ready'), ('notify', 'ready')], scene.shown()
    assert scene.count('withdraw') == 0


def test_a_window_refused_for_good_stays_on_notifications():
    """No toolkit (the window program's status 5), a refusal the next start cannot cure, or
    a window that died: the sequence stays on notifications through its automatic restarts."""
    for fact in (_window(0.75, 'exited', 5), _window(0.75, 'refused', 'unusable'),
                 _window(2.0, 'exited', -11)):
        facts = (_start(0.0, 4377) + [fact] + _restart(5.5, 4402, 1) + _restart(11.0, 4417, 2)
                 + [(13.0, 'ready', 4417)])
        scene = Scene(facts).run(20)
        assert scene.shown() == [('open', 'starting'), ('notify', 'starting'),
                                 ('notify', 'ready')], (fact, scene.shown())
        assert 'trying it again' not in scene.log()


def test_a_stop_replaces_the_starting_notification():
    """The service stops while notifications stand in for an unresolved start: 'stopped'
    replaces 'starting'. With a window, after the outcome, or with nothing shown: nothing."""
    facts = _start(0.0, 4377) + [_window(0.75, 'exited', 5)]
    scene = Scene(facts).run(3)
    scene.feed(('stop', 3.0))
    assert scene.shown() == [('open', 'starting'), ('notify', 'starting'), ('notify', 'stopped')]
    assert "replacing the 'starting' notification with 'stopped'" in scene.log()
    for facts in (_start(0.0, 4377) + [_window(1.0, 'shown')],
                  _start(0.0, 4377) + [_window(0.75, 'exited', 5), (2.0, 'ready', 4377)],
                  []):
        scene = Scene(facts).run(4)
        before = scene.shown()
        scene.feed(('stop', 4.0))
        assert scene.shown() == before, before


def test_a_failed_look_after_a_poke_is_tried_again():
    """Idle, the look a poke brings could not be read: up to POKE_LOOKS looks in all, about
    1 s apart, and the first that reads finds the start. When none reads, the log says the
    start gets no splash, and no further look comes."""
    assert notice.POKE_LOOKS == 3
    facts = [(0.5, 'unit', None), (1.0, 'poke'), (2.5, 'unit', unit('active', 4377, 0)),
             _window(3.5, 'shown'), (6.0, 'ready', 4377)]
    scene = Scene(facts).run(12)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')], scene.shown()
    assert [when for when in scene.looks if when <= 3.0] == [1.0, 2.0, 3.0], scene.looks
    assert 'looking again, up to 2 more times 1 s apart' in scene.log()
    assert 'an automatic restart' not in scene.log()
    # Never readable: three looks, then none, and the log says so once.
    facts = [(0.5, 'unit', None), (1.0, 'poke'), (9.0, 'unit', unit('active', 4377, 0))]
    scene = Scene(facts).run(12)
    assert scene.looks == [1.0, 2.0, 3.0], scene.looks
    assert scene.shown() == []
    assert scene.log().count('this start gets no splash') == 1
    # At the service's own start (checking the main process it found), the poke from that
    # same process comes with a look that fails: the next look that reads stands for it.
    facts = [(0.75, 'unit', None), (1.0, 'poke'), (2.25, 'unit', unit('active', 4377, 0)),
             _window(3.5, 'shown'), (6.0, 'ready', 4377)]
    scene = Scene(facts, startup_look=unit('active', 4377, 0)).run(12)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')], scene.shown()
    assert 'a start by hand' in scene.log() and 'more times' not in scene.log()
    # Outside idle the looks go on by themselves: 'looking again' once, no retry count.
    facts = (_start(0.0, 4377) + [_window(0.5, 'shown'), (2.0, 'unit', None),
                                  (4.25, 'unit', unit('active', 4377, 0)),
                                  (6.0, 'ready', 4377)])
    scene = Scene(facts).run(12)
    assert scene.log().count("could not be read; looking again.") == 1
    assert 'more times' not in scene.log() and scene.shown()[-1] == ('say', 'ready')


def test_a_late_window_is_kept():
    """The window takes 17 s to map (a session still coming up): it is not given up, gets
    the outcome as soon as it is known, and no notification is sent."""
    facts = _start(0.0, 4377) + [(5.0, 'ready', 4377), _window(17.0, 'shown'),
                                 _window(19.25, 'exited', 0)]
    scene = Scene(facts).run(30)
    assert scene.shown() == [('open', 'starting'), ('say', 'ready')]
    assert scene.statuses() == ['splash pid=4377', 'idle']
    assert '17 s after the start' in scene.log()


def test_status_texts():
    facts = _start(0.0, 4377) + [_window(1.0, 'shown'), _window(2.0, 'closed'),
                                 _window(2.25, 'exited', 0)]
    facts += [(46.0, 'unit', waiting(1))] + _start(50.0, 4466, 1)
    scene = Scene(facts).run(60)
    assert scene.statuses() == ['splash pid=4377', 'following pid=4377', 'quiet pid=4377',
                                'quiet pid=4466']
    scene = Scene([(0.0, 'ready', 4377)], startup_look=unit('active', 4377, 3)).run(5)
    assert scene.statuses() == ['checking pid=4377', 'idle']


def test_parse_show():
    look = notice.parse_show('ActiveState=active\nSubState=running\nMainPID=4377\n'
                             'NRestarts=0\nResult=success\nExecMainStatus=0\n')
    assert (look.state, look.pid, look.restarts, look.running) == ('active', 4377, 0, True)
    look = notice.parse_show('ActiveState=activating\nSubState=auto-restart\nMainPID=0\n'
                             'NRestarts=12\nResult=exit-code\n')
    assert look.auto_restart_pending and not look.down and look.restarts == 12
    look = notice.parse_show('ActiveState=failed\nSubState=failed\nMainPID=\nNRestarts=x7\n')
    assert look.down and look.pid == 0 and look.restarts is None
    assert notice.parse_show('') is None and notice.parse_show('garbage\n') is None
    # A doubled property keeps its first value; a huge number is not a number.
    look = notice.parse_show('ActiveState=active\nActiveState=failed\nMainPID=99999999999\n')
    assert look.state == 'active' and look.pid == 0


def test_texts_and_names():
    assert notice.TEXT_STARTING == ('Toshy is starting.\nHands off the keyboard for a '
                                    'moment.\nThe keyboard will be remapped in a few seconds.')
    assert notice.TEXT_READY == 'Toshy is ready. The keyboard is remapped.'
    assert notice.TEXT_STARTING_HANDHELD == ('Toshy is starting.\nHands off the keyboard for '
                                             'a moment.\nAny external keyboards will be '
                                             'remapped in a few seconds.')
    assert notice.TEXT_READY_HANDHELD == 'Toshy is ready. Remapping any external keyboards.'
    assert notice.TEXT_FAILED == "Toshy did not start. Run 'toshy-services-log' to see why."
    assert notice.KEYMAPPER_READY_LINE == '(--) Ready to process input.'
    assert notice.VIRT_KEYBOARD_NAME == 'XWayKeyz (virtual) Keyboard'
    vendored = []
    for folder, _, files in os.walk(os.path.join(REPO_DIR, 'vendors')):
        if folder.endswith(os.path.join('src', 'xwaykeyz')) and 'input.py' in files:
            vendored.append(folder)
    assert len(vendored) == 2, vendored
    for folder in vendored:
        with open(os.path.join(folder, 'input.py'), encoding='utf-8') as input_file:
            input_text = input_file.read()
        grabs = input_text.index('await registry.autodetect()')
        assert input_text.index('info("Ready to process input.")') > grabs, folder
        with open(os.path.join(folder, 'lib', 'logger.py'), encoding='utf-8') as logger_file:
            logger_text = logger_file.read()
        assert 'def info(*args, ctx="--"):' in logger_text, folder
        assert 'print(f"({ctx})", *args' in logger_text, folder
        with open(os.path.join(folder, 'output.py'), encoding='utf-8') as output_file:
            output_text = output_file.read()
        assert 'VIRT_DEVICE_PREFIX = "XWayKeyz (virtual)"' in output_text, folder
        assert 'name=f"{VIRT_DEVICE_PREFIX} Keyboard"' in output_text, folder

# End of File #
