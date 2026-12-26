#!/usr/bin/env python3
"""
tests/test_setup_polo_interrupted_steps.py

What an elevated step of 'toshy_installer/polo_helper.py' leaves when it stops partway, and what
the installer then makes of it. The fence: the step's test-only fault seam ('--test-fault <kind> <n>', honoured
only when the step does not run as root) stops it at its n-th change to the file system, as a
full disk, a Ctrl+C or a refusal would, for every n until the step completes, in install mode
and in remove mode. After each stop the real user-side route runs on what the step left: the
modes are those the installer can read, the status gives no administrator's reason, a user whose
helper is intact keeps both entries, the next install completes with the canonical layout, and
the next uninstall completes. Then the user-side gate's line between a state the step repairs and
one an administrator must look at (polo_replace_state_error()). The step runs as this user with
the tests' owner override; owners are stood in as root, so real-root rows in a container check
what ownership changes. The installer is imported through the Polo provider setup test module.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261213'

import os
import sys
import stat
import types
import shutil
import tempfile
import contextlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

from tests.test_setup_polo_provider import (installer, _StandIn, _CommandRun,     # noqa: E402
                                            _RootOwnedOs, _Messages, _change_protocol, _time_limit)

FAULT_KINDS = ['enospc', 'interrupt', 'refused']
EXTRA_NAME = 'zz_old_extra.py'
STOP_STATUSES = {}      # (mode, status after the stop): count, for the PASS lines


def _unreadable_modes(paths):
    """Paths under the top folders that the installer could not read as another account, or
    that group or others can write."""
    found = []
    for top_dir in (paths['libexec_dir'], paths['lib_dir']):
        if not os.path.lexists(top_dir):
            continue
        for dir_path, dir_names, file_names in os.walk(top_dir):
            for path in [dir_path] + [os.path.join(dir_path, name) for name in file_names]:
                path_stat = os.lstat(path)
                mode = stat.S_IMODE(path_stat.st_mode)
                needed = 0o005 if stat.S_ISDIR(path_stat.st_mode) else 0o004
                if mode & 0o022 or mode & needed != needed:
                    found.append((path, oct(mode)))
    return found


def _canonical(manifest, leftovers=True):
    """The manifest without the step's leftover names (and what is below them)."""
    names = installer.polo_layout_leftover_names
    return {key: entry for key, entry in manifest.items()
            if not any(part in names for part in key.split(os.sep)[2:3])} if leftovers else manifest


def _uninstall(run, extra_args=None):
    """Uninstall's Polo part with this run's stand-ins, answering yes."""
    run.cnfg = types.SimpleNamespace(separator='-' * 20, priv_elev_cmd=run.priv_elev_cmd,
                                     toshy_dir_path=run.toshy_dir, venv_path=run.venv_path)
    replacements = dict(run.replacements(), input=lambda prompt='': 'y')
    if extra_args is not None:
        replacements['polo_elevated_test_args'] = extra_args
    run.messages = _Messages()
    replacements['error'] = run.messages.error
    with _StandIn(**replacements), contextlib.redirect_stdout(run.messages.printed):
        removal = installer.polo_ask_remove_helper_folders()
        assert removal, run.messages.text()
        installer.polo_remove_helper_folders(removal)
    return run.messages.text()


def _stopped(text, kind, number):
    """Whether the step's messages show the fault at change 'number' (a refusal is shown as its
    own line, the other kinds by the seam's line)."""
    return (f'test fault {kind} at operation {number}' in text or
            (kind == 'refused' and f'test refusal at operation {number}' in text))


def _fault_args(kind, number):
    return ['--test-fault', kind, str(number), '--test-owner-uid', str(os.getuid())]


def _after_stop(run, canonical, case):
    """The user-side route on what a stopped step left. A stopped install never takes the old
    helper away: it is current or older (root's, passing its checks, content not this
    version's), and this user's entries stay. A stopped removal may have taken the program away
    (then the entries go, as for any helper that fails its checks)."""
    paths = run.paths()
    assert _unreadable_modes(paths) == [], (case, _unreadable_modes(paths))
    run.run('apply-tweaks', 'not-asked')
    text = run.messages.text()
    assert 'An administrator' not in text, (case, text)
    status = run.status()
    assert not getattr(status[1], 'admin_path', None), (case, status)
    STOP_STATUSES[(case[0], status[0])] = STOP_STATUSES.get((case[0], status[0]), 0) + 1
    if case[0] == 'install':
        assert status[0] in ('current', 'older'), (case, status)
    if status[0] in ('current', 'older'):
        assert run.entries() == (True, True), (case, text)
    if status[0] == 'older':
        assert 'Run the installer again to update it.' in text, (case, text)
    run.run('install', 'yes')
    assert _canonical(installer.polo_build_manifest(run.prefix), leftovers=False) == canonical, \
        (case, run.messages.text())
    assert run.status()[0] == 'current', case
    assert run.entries() == (True, True), case
    _uninstall(run)
    assert not any(os.path.lexists(paths[key]) for key in ('libexec_dir', 'lib_dir')), case


def test_install_stopped_at_every_change():
    """An install over an older helper (a protocol file and the site folder differ) stopped at each of its changes in turn by each fault kind: see the module's text."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    stops = 0
    try:
        with _time_limit(1500, 'install stopped at every change'):
            run = _CommandRun(work_dir, trusted_text="['mate-panel']")
            run.run('install', 'yes')
            canonical = installer.polo_build_manifest(run.prefix)
            for kind in FAULT_KINDS:
                number = 0
                while True:
                    number += 1
                    case = ('install', kind, number)
                    if not os.path.lexists(run.paths()['provider_path']):
                        run.run('install', 'yes')
                    assert run.entries() == (True, True), case
                    # The helper in place is an older one: a protocol file and the site differ
                    _change_protocol(run.paths())
                    with open(os.path.join(run.paths()['site_dir'], EXTRA_NAME), 'w') as file:
                        file.write('old = 1\n')
                    run.extra_replacements['polo_elevated_test_args'] = _fault_args(kind, number)
                    try:
                        run.run('install', 'yes')
                    finally:
                        del run.extra_replacements['polo_elevated_test_args']
                    if not _stopped(run.messages.text(), kind, number):
                        # Fewer changes than 'number': the step completed
                        assert number > 5, (case, run.messages.text())
                        assert _canonical(installer.polo_build_manifest(run.prefix), leftovers=False) == canonical
                        break
                    stops += 1
                    _after_stop(run, canonical, case)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    counts = sorted((status, count) for (mode, status), count in STOP_STATUSES.items() if mode == 'install')
    print(f'PASS test_install_stopped_at_every_change ({stops} stops; status after them: {counts})')
    return True


def test_uninstall_stopped_at_every_change():
    """An uninstall stopped at each of its changes in turn by each fault kind: see the
    module's text."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    stops = 0
    try:
        with _time_limit(1500, 'uninstall stopped at every change'):
            run = _CommandRun(work_dir, trusted_text="['mate-panel']")
            run.run('install', 'yes')
            canonical = installer.polo_build_manifest(run.prefix)
            for kind in FAULT_KINDS:
                number = 0
                while True:
                    number += 1
                    case = ('remove', kind, number)
                    if not os.path.lexists(run.paths()['provider_path']):
                        run.run('install', 'yes')
                    printed = _uninstall(run, _fault_args(kind, number))
                    if not _stopped(printed, kind, number):
                        assert number > 5, (case, printed)
                        assert 'Removed the Polo helper folders.' in printed, (case, printed)
                        break
                    stops += 1
                    _after_stop(run, canonical, case)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    counts = sorted((status, count) for (mode, status), count in STOP_STATUSES.items() if mode == 'remove')
    print(f'PASS test_uninstall_stopped_at_every_change ({stops} stops; status after them: {counts})')
    return True


def test_gate_replace_state_and_administrator_line():
    """The user-side gate: a folder this user cannot read (mode 000 here; owners stood in as
    root) at a top folder, a protocol folder in the libexec top folder, or a leftover name is a
    state the step repairs: the status is 'unknown' without an administrator's reason, the
    entries stay, and an install hands the tree to the step. The same folder inside 'site' keeps
    the administrator's reason, and the install does not run the step. A leftover owned by
    another account, or in a top folder that group can write, is not such a state either (the
    ownership walk already reports those as problems the install replaces)."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        with _time_limit(300, 'gate'):
            run = _CommandRun(work_dir, trusted_text="['mate-panel']")
            run.run('install', 'yes')
            paths = run.paths()
            protocol_dir = [os.path.join(paths['libexec_dir'], name) for name in os.listdir(paths['libexec_dir'])
                            if name.startswith('protocols_scanner_')][0]
            leftover_dir = os.path.join(paths['lib_dir'], '.site.new')
            inner_dir = os.path.join(paths['site_dir'], 'pywayland')
            cases = [('top', paths['lib_dir'], None, True), ('protocol-folder', protocol_dir, None, True),
                     ('leftover', leftover_dir, None, True), ('in-site', inner_dir, None, False),
                     ('leftover-foreign', leftover_dir, 'foreign', False),
                     ('leftover-group-writable-top', leftover_dir, 'group', False),
                     ('helper-program', paths['provider_path'], None, False)]
            for name, path, variant, replace in cases:
                if path == leftover_dir:
                    os.mkdir(leftover_dir, 0o755)
                if variant == 'foreign':
                    run.foreign[leftover_dir] = (1000, 1000)
                if variant == 'group':
                    os.chmod(paths['lib_dir'], 0o775)
                os.chmod(path, 0o000)
                try:
                    with _StandIn(os=_RootOwnedOs(run.foreign)):
                        assert installer.polo_replace_state_error(
                            PermissionError(13, 'Permission denied', path), paths) == replace, name
                    if variant or path == paths['provider_path']:
                        continue
                    status = run.status()
                    if replace:
                        assert status[0] == 'unknown' and not getattr(status[1], 'admin_path', None), (name, status)
                    else:
                        assert status[0] == 'against', (name, status)
                    step_calls = []
                    run.extra_replacements['polo_run_elevated_step'] = (
                        lambda cmd_lst, what: step_calls.append(what) or False)
                    run.run('install', 'yes')
                    text = run.messages.text()
                    del run.extra_replacements['polo_run_elevated_step']
                    if replace:
                        assert step_calls == ['installing the Polo helper files'], (name, text)
                        assert 'An administrator' not in text, (name, text)
                        assert run.entries() == (True, True), (name, text)
                    else:
                        assert 'An administrator must first' in text, (name, text)
                finally:
                    os.chmod(path, 0o755)
                    os.chmod(paths['lib_dir'], 0o755)
                    run.foreign.pop(leftover_dir, None)
                    if path == leftover_dir:
                        os.rmdir(leftover_dir)
                if not replace:
                    run.run('install', 'yes')
                assert run.status()[0] == 'current', name
    finally:
        for dir_path, _dirs, _files in os.walk(work_dir):
            os.chmod(dir_path, 0o755)
        shutil.rmtree(work_dir, ignore_errors=True)
    print('PASS test_gate_replace_state_and_administrator_line')
    return True


def test_elevation_that_did_not_run_the_step():
    """The elevation command fails before the step runs (sudo's 'incorrect password attempts',
    status 1) or is missing: the message says that the elevation command did not run the step,
    then the plain advice to run the installer again, without an administrator or a folder. A
    refusal by the step still points at the folder it named."""
    work_dir = tempfile.mkdtemp(prefix='toshy-polo-test-')
    try:
        stand_in = os.path.join(work_dir, 'elevation')
        cases = [('password', '#!/bin/sh\necho "sudo: 3 incorrect password attempts" >&2\nexit 1\n'),
                 ('missing', None),
                 ('refusal', '#!/bin/sh\necho "refused: \'/the/folder\' is not the folder that was checked" >&2\n'
                             'exit 3\n')]
        for name, script in cases:
            run = _CommandRun(os.path.join(work_dir, name))
            if script is None:
                run.priv_elev_cmd = os.path.join(work_dir, 'no-such-elevation-command')
            else:
                with open(stand_in, 'w') as file:
                    file.write(script)
                os.chmod(stand_in, 0o755)
                run.priv_elev_cmd = stand_in
            with _time_limit(60, name):
                run.run('install', 'yes')
            text = run.messages.text()
            assert 'Skipping the install of the Polo window information helper' in text, (name, text)
            if name == 'refusal':
                assert 'the elevated step refused to go on:' in text, text
                assert 'an administrator must look at the folder named above' in text, text
                continue
            assert 'folder named above' not in text and 'An administrator' not in text, (name, text)
            assert 'Run the installer again. If this repeats, report it on the GitHub repo.' in text, (name, text)
            if name == 'password':
                assert f"the elevation command {stand_in!a} did not run the step (exit status 1), its last messages:" \
                    in text, text
                assert "'sudo: 3 incorrect password attempts'" in text, text
                assert 'the elevated step exited' not in text, text
            else:
                assert 'could not be run' in text, text
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    print('PASS test_elevation_that_did_not_run_the_step')
    return True


def main():
    test_fns = [
        test_install_stopped_at_every_change,
        test_uninstall_stopped_at_every_change,
        test_gate_replace_state_and_administrator_line,
        test_elevation_that_did_not_run_the_step,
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
