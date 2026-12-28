#!/usr/bin/env python3
"""
tests/test_installer_pkg_lock_wait.py

Checks how the installer's native package step waits when another program (often the desktop's
own update check soon after login) keeps the package system locked, for the package managers that
have no usable wait of their own: 'zypper' and 'rpm-ostree'.

- the same command runs again until the lock is gone, with a line about the wait before each pause
- the wait has a limit, and the installer then stops with the package manager's error
- any other failure, and any failure of another package manager, stops the installer at once
- the package manager is found behind every elevation command, not only behind 'sudo'

No package manager is run: 'subprocess.run' of the installer module is a stand-in that plays a
list of exit statuses, and the clock is one that only the installer's pauses, and a time per
try that a test can set, move forward.
('apt-get' has an option of its own: see 'tests/test_installer_apt_lock_wait.py'.)

'setup_toshy.py' is imported as a module the same way 'tests/test_installer_gtk4_packages.py'
does it: the environment, print(), sys.path and sys.prefix are put back right after the import.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261228'

import os
import sys
import json
import types
import builtins

from unittest import mock

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402, F401 (puts Toshy's folders on sys.path)

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix


PKG_LIST = ['git', 'libinput-tools', 'python3-devel']
ZYPPER = ['zypper', '--non-interactive', 'install']
RPM_OSTREE = ['rpm-ostree', 'install', '--idempotent', '-y']
IDLE = json.dumps({'deployments': [], 'transaction': None})
BUSY = json.dumps({'deployments': [], 'transaction': ['refresh-md', ':1.140', '/org/x']})


class _Stopped(Exception):
    """Stands for the exit that safe_shutdown() does"""


def _install(command, exit_statuses, elevation='sudo', ostree_answers=(), try_s=0):
    """Run the package step. 'exit_statuses' are played in order, the last one again and again;
    the same goes for 'ostree_answers', the outputs of 'rpm-ostree status --json'. Returns the
    install commands that ran, the pauses, the printed text and whether the installer stopped."""
    ran, pauses, printed = [], [], []
    statuses, answers = list(exit_statuses), list(ostree_answers)

    def run(cmd, check=False, **kwargs):
        if cmd == ['rpm-ostree', 'status', '--json']:
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            return types.SimpleNamespace(returncode=0, stdout=answer)
        # the package manager's own message has to reach the terminal
        assert not {'stdout', 'stderr', 'capture_output'} & set(kwargs), kwargs
        ran.append(list(cmd))
        assert len(ran) < 100, 'the wait has no end'
        status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
        if check and status:
            raise installer.subprocess.CalledProcessError(status, cmd)
        return types.SimpleNamespace(returncode=status)

    def shutdown(status):
        raise _Stopped(status)

    def show(*args, **kwargs):
        printed.append(' '.join(str(arg) for arg in args))

    fake_subprocess = types.SimpleNamespace(
        run=run, CalledProcessError=installer.subprocess.CalledProcessError,
        SubprocessError=installer.subprocess.SubprocessError)
    replaced = dict(
        cnfg=types.SimpleNamespace(priv_elev_cmd=elevation),
        call_attn_to_pwd_prompt_if_needed=lambda: None,
        subprocess=fake_subprocess,
        shutil=types.SimpleNamespace(which=lambda name: f'/usr/bin/{name}'),
        time=types.SimpleNamespace(monotonic=lambda: 1000.5 + sum(pauses) + try_s * len(ran), sleep=pauses.append),
        safe_shutdown=shutdown, print=show, error=show)
    stopped = False
    with mock.patch.multiple(installer, create=True, **replaced):
        try:
            installer.NativePackageInstaller().install_pkg_list([elevation, *command], PKG_LIST)
        except _Stopped:
            stopped = True
    return ran, pauses, '\n'.join(printed), stopped


def test_zypper_runs_again_until_the_lock_is_gone():
    for elevation in ['sudo', 'doas', 'run0', 'sudo-rs']:
        ran, pauses, printed, stopped = _install(ZYPPER, [7, 7, 7, 0], elevation)
        assert not stopped, (elevation, printed)
        assert ran == [[elevation, *ZYPPER, *PKG_LIST]] * 4, (elevation, ran)
        assert pauses == [10, 10, 10], (elevation, pauses)
        for waited in ['(0 of at most 300', '(10 of at most 300', '(20 of at most 300']:
            assert printed.count(waited) == 1, (elevation, waited, printed)
        assert "'zypper'" in printed and f"'{elevation}'" not in printed, printed
    return True


def test_the_wait_ends_at_its_limit():
    # with 7 seconds per try the last pause is shorter, and the last try ends past the limit
    for command, answers, try_s, last_pause, ended_at in [
            (ZYPPER, [], 0, 10, 300), (RPM_OSTREE, [BUSY], 0, 10, 300), (ZYPPER, [], 7, 4, 307)]:
        ran, pauses, printed, stopped = _install(
            command, [7], ostree_answers=answers, try_s=try_s)
        assert stopped, printed
        assert pauses[-1] == last_pause and set(pauses[:-1]) == {10}, (try_s, pauses)
        assert len(ran) == len(pauses) + 1, (try_s, pauses, len(ran))
        assert f'after {ended_at} seconds. Giving up.' in printed, (try_s, printed)
        assert 'Problem installing package list' in printed, printed
    return True


def test_another_error_stops_at_once():
    for label, command, statuses, answers, runs in [
            ('zypper, package not found', ZYPPER, [104], [], 1),
            ('zypper, another error after the wait', ZYPPER, [7, 7, 4], [], 3),
            ('dnf with the same number', ['dnf', 'install', '-y'], [7], [], 1),
            ('pacman', ['pacman', '-S', '--noconfirm'], [1], [], 1),
            ('rpm-ostree, nothing else running', RPM_OSTREE, [1], [IDLE], 1),
            ('rpm-ostree, no readable status', RPM_OSTREE, [1], ['not json'], 1),
            ('rpm-ostree, status is a list', RPM_OSTREE, [1], ['[1, 2, 3]'], 1)]:
        ran, pauses, printed, stopped = _install(command, statuses, ostree_answers=answers)
        assert stopped, label
        assert len(ran) == runs and len(pauses) == runs - 1, (label, ran, pauses)
        assert 'Giving up' not in printed, (label, printed)
    return True


def test_rpm_ostree_waits_while_a_transaction_runs():
    ran, pauses, printed, stopped = _install(RPM_OSTREE, [1, 1, 0], ostree_answers=[BUSY])
    assert not stopped, printed
    assert ran == [['sudo', *RPM_OSTREE, *PKG_LIST]] * 3, ran
    assert len(pauses) == 2 and "'rpm-ostree'" in printed, (pauses, printed)
    return True


def main():
    tests = [
        test_zypper_runs_again_until_the_lock_is_gone,
        test_the_wait_ends_at_its_limit,
        test_another_error_stops_at_once,
        test_rpm_ostree_waits_while_a_transaction_runs,
    ]
    passed = 0
    for test in tests:
        try:
            result = test()
        except AssertionError as assert_err:
            print(f'  {assert_err!a}')
            result = False
        print(f"{'PASS' if result else 'FAIL'}: {test.__name__}")
        passed += bool(result)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
