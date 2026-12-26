#!/usr/bin/env python3
"""
tests/test_desktop_fallback_first_match.py

Checks the desktop fallback of environment detection ('toshy_common/env_context.py'): when no
variable names the desktop, the desktop comes from this user's running processes, from a list
of rows (a desktop and its process names) tried in order, and the first row with a running
process decides. The order keeps the results of the earlier loop, which checked every row and
let the last match win: for each subset of rows running together, the desktop and the window
manager equal a table recorded by running that earlier code. A match logs one line naming
the desktop and the process; no match logs none. Names that only look like a row's name (a
longer or shorter name, a helper program), another user's process and a zombie do not count,
and a process list that is missing or holds odd entries gives 'none_detected' without raising.

Each case runs the detector in the '_DetectionScene' of 'tests/test_cosmic_desktop_fallback.py':
a fake '/proc' tree, no desktop variable, no external command, the release file reader and the
'error' log function replaced, everything put back after the case.

Runnable standalone (accumulates a score in main) and collectable by pytest (test functions
assert, and return True for the standalone score).
"""
__version__ = '20261223'

import os
import sys
import shutil
import tempfile
import itertools

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from toshy_common import env_context                                            # noqa: E402
from tests.test_cosmic_desktop_fallback import (                                # noqa: E402
    _DetectionScene, _fake_process, OTHER_UID)


# The rows of the fallback by desktop word, in the order of the table in the code, each with
# the process names it knows.
FALLBACK_ROWS = {
    'hyprland':     ['hyprland'],
    'sway':         ['sway', 'swaywm'],
    'miracle-wm':   ['miracle-wm'],
    'gnome':        ['gnome-shell'],
    'kde':          ['plasmashell', 'kwin_ft', 'kwin_wayland', 'kwin_x11', 'kwin'],
    'cosmic':       ['cosmic-comp'],
}

# Words that identify the line a fallback match logs
FALLBACK_LINE_WORDS = 'taken from the running process'

# The desktop and window manager that the code before the first-match loop (every row checked,
# the last match wins, rows in the order cosmic, kde, gnome, miracle-wm, sway, hyprland) gives
# for each subset of rows running together, with the processes '_subset_processes()' builds for
# it. Recorded by running that code; the key lists the rows in FALLBACK_ROWS order.
RECORDED_RESULTS = {
    ():                                                           ('none_detected', 'wm_unidentified_by_logic'),
    ('hyprland',):                                                ('hyprland', 'hyprland'),
    ('sway',):                                                    ('sway', 'sway'),
    ('miracle-wm',):                                              ('miracle-wm', 'miracle-wm'),
    ('gnome',):                                                   ('gnome', 'gnome-shell'),
    ('kde',):                                                     ('kde', 'wm_unidentified_by_logic'),
    ('cosmic',):                                                  ('cosmic', 'cosmic-comp'),
    ('hyprland', 'sway'):                                         ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm'):                                   ('hyprland', 'hyprland'),
    ('hyprland', 'gnome'):                                        ('hyprland', 'hyprland'),
    ('hyprland', 'kde'):                                          ('hyprland', 'hyprland'),
    ('hyprland', 'cosmic'):                                       ('hyprland', 'hyprland'),
    ('sway', 'miracle-wm'):                                       ('sway', 'sway'),
    ('sway', 'gnome'):                                            ('sway', 'gnome-shell'),
    ('sway', 'kde'):                                              ('sway', 'sway'),
    ('sway', 'cosmic'):                                           ('sway', 'cosmic-comp'),
    ('miracle-wm', 'gnome'):                                      ('miracle-wm', 'miracle-wm'),
    ('miracle-wm', 'kde'):                                        ('miracle-wm', 'miracle-wm'),
    ('miracle-wm', 'cosmic'):                                     ('miracle-wm', 'miracle-wm'),
    ('gnome', 'kde'):                                             ('gnome', 'gnome-shell'),
    ('gnome', 'cosmic'):                                          ('gnome', 'gnome-shell'),
    ('kde', 'cosmic'):                                            ('kde', 'cosmic-comp'),
    ('hyprland', 'sway', 'miracle-wm'):                           ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'gnome'):                                ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'kde'):                                  ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'cosmic'):                               ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'gnome'):                          ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'kde'):                            ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'cosmic'):                         ('hyprland', 'hyprland'),
    ('hyprland', 'gnome', 'kde'):                                 ('hyprland', 'hyprland'),
    ('hyprland', 'gnome', 'cosmic'):                              ('hyprland', 'hyprland'),
    ('hyprland', 'kde', 'cosmic'):                                ('hyprland', 'hyprland'),
    ('sway', 'miracle-wm', 'gnome'):                              ('sway', 'sway'),
    ('sway', 'miracle-wm', 'kde'):                                ('sway', 'miracle-wm'),
    ('sway', 'miracle-wm', 'cosmic'):                             ('sway', 'sway'),
    ('sway', 'gnome', 'kde'):                                     ('sway', 'kwin_wayland'),
    ('sway', 'gnome', 'cosmic'):                                  ('sway', 'sway'),
    ('sway', 'kde', 'cosmic'):                                    ('sway', 'kwin_x11'),
    ('miracle-wm', 'gnome', 'kde'):                               ('miracle-wm', 'miracle-wm'),
    ('miracle-wm', 'gnome', 'cosmic'):                            ('miracle-wm', 'miracle-wm'),
    ('miracle-wm', 'kde', 'cosmic'):                              ('miracle-wm', 'miracle-wm'),
    ('gnome', 'kde', 'cosmic'):                                   ('gnome', 'gnome-shell'),
    ('hyprland', 'sway', 'miracle-wm', 'gnome'):                  ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'miracle-wm', 'kde'):                    ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'miracle-wm', 'cosmic'):                 ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'gnome', 'kde'):                         ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'gnome', 'cosmic'):                      ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'kde', 'cosmic'):                        ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'gnome', 'kde'):                   ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'gnome', 'cosmic'):                ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'kde', 'cosmic'):                  ('hyprland', 'hyprland'),
    ('hyprland', 'gnome', 'kde', 'cosmic'):                       ('hyprland', 'hyprland'),
    ('sway', 'miracle-wm', 'gnome', 'kde'):                       ('sway', 'sway'),
    ('sway', 'miracle-wm', 'gnome', 'cosmic'):                    ('sway', 'gnome-shell'),
    ('sway', 'miracle-wm', 'kde', 'cosmic'):                      ('sway', 'sway'),
    ('sway', 'gnome', 'kde', 'cosmic'):                           ('sway', 'kwin_wayland'),
    ('miracle-wm', 'gnome', 'kde', 'cosmic'):                     ('miracle-wm', 'miracle-wm'),
    ('hyprland', 'sway', 'miracle-wm', 'gnome', 'kde'):           ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'miracle-wm', 'gnome', 'cosmic'):        ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'miracle-wm', 'kde', 'cosmic'):          ('hyprland', 'hyprland'),
    ('hyprland', 'sway', 'gnome', 'kde', 'cosmic'):               ('hyprland', 'hyprland'),
    ('hyprland', 'miracle-wm', 'gnome', 'kde', 'cosmic'):         ('hyprland', 'hyprland'),
    ('sway', 'miracle-wm', 'gnome', 'kde', 'cosmic'):             ('sway', 'sway'),
    ('hyprland', 'sway', 'miracle-wm', 'gnome', 'kde', 'cosmic'): ('hyprland', 'hyprland'),
}


def _row_subsets():
    """Every subset of the rows as a tuple of words in FALLBACK_ROWS order, the empty one first."""
    row_words = list(FALLBACK_ROWS)
    return [subset for size in range(len(row_words) + 1)
            for subset in itertools.combinations(row_words, size)]


def _subset_processes(subset_number, subset):
    """The fake processes for one subset: one process per row, its name chosen by the subset's
    number so that the subsets together use each of a row's names, pids in an order that is
    not the rows' order, and two unrelated processes (one with a near name) around them."""
    processes = [(7001 + subset_number, 'pipewire', {}),
                 (9050, 'swaybg', {})]
    for row_index, row_word in enumerate(subset):
        names = FALLBACK_ROWS[row_word]
        name = names[(subset_number + row_index) % len(names)]
        pid = 2000 + ((subset_number * 7 + row_index * 389) % 997)
        pid = pid + 1000 if pid == os.getpid() else pid
        processes.append((pid, name, {}))
    return processes


def _report(label, passed):
    print(f"  {'PASS' if passed else 'FAIL'}: {label}")
    return passed


def _finish(test_name, results_lst):
    assert all(results_lst), f'{test_name}: {results_lst.count(False)} check(s) failed'
    return True


def _fallback_lines(error_lines):
    return [line for line in error_lines if FALLBACK_LINE_WORDS in line]


def test_every_subset_of_rows_keeps_the_recorded_result() -> bool:
    print('test_every_subset_of_rows_keeps_the_recorded_result')
    results_lst = []
    subsets = _row_subsets()
    results_lst.append(_report(f"{len(subsets)} subsets, all recorded",
                               len(subsets) == 2 ** len(FALLBACK_ROWS)
                               and set(subsets) == set(RECORDED_RESULTS)))
    for subset_number, subset in enumerate(subsets):
        with _DetectionScene(processes=_subset_processes(subset_number, subset)) as scene:
            info = env_context.EnvironmentInfo().get_env_info()
            logged = _fallback_lines(scene.error_lines)
        found = (info['DESKTOP_ENV'], info['WINDOW_MGR'])
        expected = RECORDED_RESULTS.get(subset)
        lines_right = len(logged) == (1 if subset else 0)
        if found != expected or not lines_right:
            results_lst.append(_report(f"{subset}: {found}, recorded {expected}, "
                                       f"fallback lines {logged}", False))
    results_lst.append(_report("every subset gives the recorded desktop and window manager "
                               "and logs one fallback line when a row matched",
                               len(results_lst) == 1))
    return _finish('test_every_subset_of_rows_keeps_the_recorded_result', results_lst)


def test_each_name_alone_gives_its_row() -> bool:
    print('test_each_name_alone_gives_its_row')
    results_lst = []
    for row_word, names in FALLBACK_ROWS.items():
        for name in names:
            with _DetectionScene(processes=[(3100 + len(name), name, {})]) as scene:
                env_getter = env_context.EnvironmentInfo()
                env_getter._get_desktop_environment()
                logged = _fallback_lines(scene.error_lines)
            results_lst.append(_report(
                f"'{name}' alone: {env_getter.DESKTOP_ENV!r}, logged {logged}",
                env_getter.DESKTOP_ENV == row_word and len(logged) == 1
                and f"'{row_word}'" in logged[0] and f"'{name}'" in logged[0]))
    return _finish('test_each_name_alone_gives_its_row', results_lst)


def test_near_names_and_other_users_do_not_count() -> bool:
    print('test_near_names_and_other_users_do_not_count')
    results_lst = []
    near_names = [(401, 'hyprctl', {}), (402, 'swayidle', {}), (403, 'sway-session', {}),
                  (404, 'miracle', {}), (405, 'gnome-shell-cal', {}), (406, 'hyprpaper', {}),
                  (407, 'kwin_wayland_wr', {}), (408, 'kwin_', {}), (409, 'cosmic-comp2', {})]
    cases = [
        # Near names only, among them names of rows above 'kde', and one real 'kwin_x11'
        # after a gap of unrelated pids: the KDE row decides.
        ('near names with one real kwin_x11', near_names + [
            (6200, 'firefox', {}), (88, 'kwin_x11', {})], 'kde'),
        # Another user's 'hyprland' and a zombie 'sway' rank above GNOME but do not count
        ("another user's hyprland, a zombie sway, and gnome-shell", [
            (510, 'hyprland', {'uid': OTHER_UID}),
            (511, 'sway', {'state': 'Z (zombie)'}),
            (512, 'gnome-shell', {}),
            (513, 'plasmashell', {'uid': OTHER_UID})], 'gnome'),
        ('near names only', near_names, 'none_detected'),
    ]
    for case_name, processes, expected in cases:
        with _DetectionScene(processes=processes) as scene:
            env_getter = env_context.EnvironmentInfo()
            env_getter._get_desktop_environment()
            logged = _fallback_lines(scene.error_lines)
        results_lst.append(_report(
            f"{case_name}: {env_getter.DESKTOP_ENV!r}, fallback lines {len(logged)}",
            env_getter.DESKTOP_ENV == expected
            and len(logged) == (0 if expected == 'none_detected' else 1)))
    return _finish('test_near_names_and_other_users_do_not_count', results_lst)


def test_one_line_logged_for_several_rows() -> bool:
    print('test_one_line_logged_for_several_rows')
    results_lst = []
    # Every row runs, some with more than one of their names, in no particular pid order
    processes = [(950, 'cosmic-comp', {}), (120, 'kwin', {}), (121, 'plasmashell', {}),
                 (5000, 'gnome-shell', {}), (33, 'miracle-wm', {}), (4001, 'swaywm', {}),
                 (4002, 'sway', {}), (777, 'hyprland', {}), (778, 'kwin_wayland', {})]
    with _DetectionScene(processes=processes) as scene:
        env_getter = env_context.EnvironmentInfo()
        env_getter._get_desktop_environment()
        all_lines = list(scene.error_lines)
    logged = _fallback_lines(all_lines)
    results_lst.append(_report(
        f"all rows running: {env_getter.DESKTOP_ENV!r}, fallback lines {logged}",
        env_getter.DESKTOP_ENV == 'hyprland' and len(logged) == 1
        and '\n' not in logged[0] and "'hyprland'" in logged[0]))
    results_lst.append(_report("no 'misidentified' line",
                               not any('misidentified' in line for line in all_lines)))
    return _finish('test_one_line_logged_for_several_rows', results_lst)


def test_missing_or_odd_process_list_gives_none_detected() -> bool:
    print('test_missing_or_odd_process_list_gives_none_detected')
    results_lst = []
    roots_dir = tempfile.mkdtemp(prefix='toshy_test_fallback_roots_')
    try:
        # A '/proc' that does not exist
        missing_root = os.path.join(roots_dir, 'missing')
        # A '/proc' with this process and odd entries: a folder with no files, a status with
        # no uid line, a name of undecodable bytes, an empty name, a name with a newline
        # inside, and a 'sway' that belongs to another user.
        odd_root = os.path.join(roots_dir, 'odd')
        os.mkdir(odd_root)
        _fake_process(odd_root, os.getpid(), 'python3', cmdline=['python3', '-m', 'pytest'])
        os.mkdir(os.path.join(odd_root, '41'))
        _fake_process(odd_root, 42, 'gnome-shell')
        with open(os.path.join(odd_root, '42', 'status'), 'wb') as status_file:
            status_file.write(b'Name:\tgnome-shell\nState:\tS (sleeping)\n')
        for pid, name_bytes in ((43, b'kw\xffin\n'), (44, b'\n'), (45, b'sway\nx\n')):
            _fake_process(odd_root, pid, 'placeholder')
            with open(os.path.join(odd_root, str(pid), 'comm'), 'wb') as comm_file:
                comm_file.write(name_bytes)
        _fake_process(odd_root, 46, 'sway', uid=OTHER_UID)
        for root_name, proc_root in (('missing', missing_root), ('odd entries', odd_root)):
            try:
                with _DetectionScene(proc_root=proc_root) as scene:
                    info = scene.detect()
                    logged = _fallback_lines(scene.error_lines)
                outcome = (info['DESKTOP_ENV'], len(logged))
            except Exception as raised:     # the check is that nothing raises
                outcome = repr(raised)
            results_lst.append(_report(f"{root_name} '/proc': {outcome}",
                                       outcome == ('none_detected', 0)))
    finally:
        shutil.rmtree(roots_dir)
    return _finish('test_missing_or_odd_process_list_gives_none_detected', results_lst)


def main():
    results_lst = []
    for test_func in (test_every_subset_of_rows_keeps_the_recorded_result,
                      test_each_name_alone_gives_its_row,
                      test_near_names_and_other_users_do_not_count,
                      test_one_line_logged_for_several_rows,
                      test_missing_or_odd_process_list_gives_none_detected):
        try:
            results_lst.append(test_func())
        except AssertionError as assert_err:
            print(f'  {assert_err}')
            results_lst.append(False)
    print(f'{results_lst.count(True)} of {len(results_lst)} tests passed')
    return 0 if all(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
