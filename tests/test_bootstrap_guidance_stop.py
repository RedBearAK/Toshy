#!/usr/bin/env python3
"""
tests/test_bootstrap_guidance_stop.py

Checks how 'scripts/bootstrap.sh' ends after the setup script: when the setup script stops on
purpose with instructions (the SteamOS guidance, exit status 'stopped_with_guidance_status'
of 'setup_toshy.py'), the bootstrap says so and names the unpacked folder, and exits with
that status; a real failure (status 1, and 2 as Python gives for a usage error) still ends
with "Setup script execution failed." and status 1; a run that went through ends as before, also
after a Ctrl+C that the setup script outlived.
Also checks that the installer's SteamOS guidance exits with that status and that the
bootstrap's copy of the value is the same.

The bootstrap runs as a whole, with HOME in the test's own folder (so it unpacks under
'<scratch>/home/Downloads'), PATH holding a stand-in 'curl' (it copies a tarball the test
made, holding a stand-in 'setup_toshy.py' that records its arguments and exits with the
status of the case) before the system folders, and its questions answered through a
pseudo-terminal as standard input, in a session of its own so that it never reaches the
real terminal. Nothing is downloaded and the real installer never runs.

'setup_toshy.py' is imported as 'tests/test_steamos_install_route.py' does it: the
environment, print(), sys.path and sys.prefix are put back right after.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261228'

import os
import re
import pty
import sys
import glob
import shutil
import tarfile
import builtins
import tempfile
import subprocess

sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR     # noqa: E402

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


BOOTSTRAP_PATH = os.path.join(REPO_DIR, 'scripts', 'bootstrap.sh')
STOPPED_LINE = 'The Toshy setup script stopped and printed instructions above.'
FAILED_LINE = 'Setup script execution failed.'
DONE_LINE = 'Toshy bootstrap installation completed successfully!'
PAUSED_LINE = 'Installation paused.'
# Admin: yes; updated: yes; no options; continue; default branch
ANSWERS = 'y\ny\n\n\n\n'


def _run_bootstrap(setup_status, before_exit=''):
    """Run the bootstrap with a stand-in setup script that exits with 'setup_status', after the
    shell lines 'before_exit'.
    Returns (exit status, combined output, the unpacked Toshy folder or None, setup args)."""
    scratch = tempfile.mkdtemp(prefix='toshy-bootstrap-ending-')
    try:
        home = os.path.join(scratch, 'home')
        bin_dir = os.path.join(scratch, 'bin')
        source_dir = os.path.join(scratch, 'toshy-main')
        for folder in (home, bin_dir, source_dir):
            os.makedirs(folder)
        args_log = os.path.join(scratch, 'setup-args')
        setup_standin = os.path.join(source_dir, 'setup_toshy.py')
        with open(setup_standin, 'w', encoding='utf-8') as standin_file:
            standin_file.write('#!/bin/sh\n'
                                f'echo "$@" > \'{args_log}\'\n'
                                'echo "Stand-in setup script, guidance would be here."\n'
                                f'{before_exit}exit {setup_status}\n')
        os.chmod(setup_standin, 0o755)
        tarball = os.path.join(scratch, 'source.tar.gz')
        with tarfile.open(tarball, 'w:gz') as tar_file:
            tar_file.add(source_dir, arcname='toshy-main')
        curl_standin = os.path.join(bin_dir, 'curl')
        with open(curl_standin, 'w', encoding='utf-8') as standin_file:
            # The bootstrap calls: curl -fL ... -o <dest> <url>
            standin_file.write('#!/bin/sh\n'
                                'dest=""\n'
                                'while [ $# -gt 0 ]; do\n'
                                '    if [ "$1" = "-o" ]; then dest="$2"; shift; fi\n'
                                '    shift\n'
                                'done\n'
                                f'cp \'{tarball}\' "$dest"\n')
        os.chmod(curl_standin, 0o755)
        env = {'PATH': f'{bin_dir}:/usr/bin:/bin', 'HOME': home, 'USER': 'deckhand',
                'LC_ALL': 'C', 'TERM': 'dumb'}
        master_fd, slave_fd = pty.openpty()
        try:
            os.write(master_fd, ANSWERS.encode())
            result = subprocess.run(['/bin/sh', BOOTSTRAP_PATH], stdin=slave_fd,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env=env, cwd=scratch, start_new_session=True,
                                    universal_newlines=True, timeout=120)
        finally:
            os.close(slave_fd)
            os.close(master_fd)
        unpacked = glob.glob(os.path.join(home, 'Downloads', 'toshy_*', 'toshy'))
        setup_args = None
        if os.path.exists(args_log):
            with open(args_log, 'r', encoding='utf-8') as log_file:
                setup_args = log_file.read().split()
        return (result.returncode, result.stdout, unpacked[0] if len(unpacked) == 1 else None,
                setup_args)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_guidance_stop_is_told_apart():
    status, output, unpacked, setup_args = _run_bootstrap(installer.stopped_with_guidance_status)
    assert setup_args is not None and setup_args[0] == 'install', (setup_args, output)
    assert unpacked is not None, output
    assert re.search(r'/home/Downloads/toshy_\d{8}_\d{4}/toshy$', unpacked), unpacked
    assert status == installer.stopped_with_guidance_status, (status, output)
    assert STOPPED_LINE in output, output
    assert f"The unpacked Toshy folder is: '{unpacked}'" in output, output
    assert FAILED_LINE not in output and DONE_LINE not in output, output
    return True


def test_failures_keep_the_failure_message():
    for setup_status in (1, 2, 7):
        status, output, unpacked, setup_args = _run_bootstrap(setup_status)
        assert setup_args is not None, (setup_status, output)
        assert unpacked is not None, (setup_status, output)
        assert status == 1, (setup_status, status, output)
        assert FAILED_LINE in output, (setup_status, output)
        assert STOPPED_LINE not in output and DONE_LINE not in output, (setup_status, output)
    return True


def test_success_ends_as_before():
    status, output, _unpacked, setup_args = _run_bootstrap(0)
    assert setup_args is not None, output
    assert status == 0, (status, output)
    assert DONE_LINE in output, output
    assert FAILED_LINE not in output and STOPPED_LINE not in output, output
    return True


def test_ctrl_c_in_a_setup_that_finished():
    """Ctrl+C reaches the bootstrap too. When it only ended the wait for Toshy's start, the setup
    script still ends with 0, and the bootstrap does not call the installation paused."""
    ctrl_c = "trap : INT\nkill -INT 0\n"
    status, output, _unpacked, _setup_args = _run_bootstrap(0, before_exit=ctrl_c)
    assert status == 0 and DONE_LINE in output and PAUSED_LINE not in output, (status, output)
    status, output, _unpacked, _setup_args = _run_bootstrap(1, before_exit=ctrl_c)
    assert PAUSED_LINE in output, output
    assert DONE_LINE not in output and FAILED_LINE not in output, output
    return True


def test_bootstrap_and_installer_share_the_value():
    with open(BOOTSTRAP_PATH, 'r', encoding='utf-8') as script_file:
        script_text = script_file.read()
    values = re.findall(r'^SETUP_STOPPED_WITH_GUIDANCE=(\d+)$', script_text, re.MULTILINE)
    assert values == [str(installer.stopped_with_guidance_status)], values
    # A value no other exit of the installer uses
    with open(os.path.join(REPO_DIR, 'setup_toshy.py'), 'r', encoding='utf-8') as setup_file:
        setup_text = setup_file.read()
    assert installer.stopped_with_guidance_status not in (0, 1, 2)
    assert f'safe_shutdown({installer.stopped_with_guidance_status})' not in setup_text
    assert setup_text.count('safe_shutdown(stopped_with_guidance_status)') == 1
    return True


def test_steamos_guidance_exits_with_that_status():
    codes = []
    saved = (installer.safe_shutdown, installer.error, builtins.print, installer.print)

    class _Stopped(Exception):
        pass

    def _record(exit_code):
        codes.append(exit_code)
        raise _Stopped()

    try:
        installer.safe_shutdown = _record
        installer.error = lambda *args, **kwargs: None
        builtins.print = lambda *args, **kwargs: None
        installer.print = builtins.print
        try:
            installer.exit_with_steamos_guidance()
        except _Stopped:
            pass
    finally:
        installer.safe_shutdown, installer.error, builtins.print, installer.print = saved
    assert codes == [installer.stopped_with_guidance_status], codes
    return True


def main():
    tests = [
        test_guidance_stop_is_told_apart,
        test_failures_keep_the_failure_message,
        test_success_ends_as_before,
        test_ctrl_c_in_a_setup_that_finished,
        test_bootstrap_and_installer_share_the_value,
        test_steamos_guidance_exits_with_that_status,
    ]
    score = 0
    for test_func in tests:
        try:
            if test_func():
                score += 1
                print(f'PASS: {test_func.__name__}')
        except AssertionError as assert_err:
            print(f'FAIL: {test_func.__name__}: {assert_err}')
    print(f'{score}/{len(tests)} passed')
    return 0 if score == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
