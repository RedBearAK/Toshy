#!/usr/bin/env python3
"""
tests/test_runtime_dead_interpreter.py

Checks the interpreter check of 'scripts/toshy-runtime-env.sh' (the seam every launcher and
service sources) and the config service's exit status when it fails. After a system update
replaces the Python a venv was made from, the venv's 'bin/python' either fails to start
(status 127, a shared library is missing) or starts as a newer version whose site-packages
folder in the venv does not exist. The seam asks the interpreter itself (it prints its
version and whether that folder exists), must then say so in a plain message with what to do
and return non-zero, and 'scripts/tshysvc-config' must exit with 79, which the config unit
lists in RestartPreventExitStatus, so the service does not restart every 5 seconds forever.
Any other answer passes, a venv of another layout (free-threaded 'lib/python3.13t', PyPy
'lib/pypy3.10') included, and an interpreter that does not answer within the time limit
passes with a message.

Each case builds a stand-in home in a scratch folder: a venv in '~/.config/toshy/.venv' (with
'pyvenv.cfg') or a runtime link at '~/.local/state/toshy/runtime' leading to a folder without
one, whose 'bin/python' is a small shell script that answers, prints nothing, hangs, or fails
with a given status. Other cases use real venvs made in the scratch folder by the Python
running the tests (and, where the machine has one, repointed to another Python version). The
seam is sourced by bash with HOME pointing there; nothing outside the scratch folder is used.

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261222'

import os
import re
import sys
import time
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

SEAM_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-runtime-env.sh')
CONFIG_SERVICE_SCRIPT = os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config')
CONFIG_UNIT_PATH = os.path.join(SHIPPED_DIR, 'systemd-user-service-units', 'toshy-config.service')
TIME_LIMIT_SECONDS = 30


class _Home:
    """A scratch folder with a stand-in home; removed afterwards."""

    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-dead-interpreter-')
        self.home = os.path.join(self.root, 'home')
        os.makedirs(self.home)
        return self

    def __exit__(self, *exc_info):
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def make_runtime(self, kind, python_body, lib_versions=()):
        """'kind' is 'venv' (in the config folder, with pyvenv.cfg) or 'link' (a runtime link
        to a folder without one). 'python_body' is the shell body of the stand-in python."""
        if kind == 'venv':
            runtime_dir = os.path.join(self.home, '.config', 'toshy', '.venv')
        else:
            runtime_dir = os.path.join(self.root, 'store', 'runtime-env')
            link_dir = os.path.join(self.home, '.local', 'state', 'toshy')
            os.makedirs(link_dir)
            os.symlink(runtime_dir, os.path.join(link_dir, 'runtime'))
        os.makedirs(os.path.join(runtime_dir, 'bin'))
        if kind == 'venv':
            with open(os.path.join(runtime_dir, 'pyvenv.cfg'), 'w') as cfg_file:
                cfg_file.write('home = /usr/bin\ninclude-system-site-packages = false\n'
                                'version = 3.13.5\n')
        for lib_version in lib_versions:
            os.makedirs(os.path.join(runtime_dir, 'lib', f'python{lib_version}', 'site-packages'))
        python_path = os.path.join(runtime_dir, 'bin', 'python')
        with open(python_path, 'w') as python_file:
            python_file.write('#!/bin/sh\n' + python_body + '\n')
        os.chmod(python_path, 0o755)
        return runtime_dir

    def env(self):
        run_env = {key: value for key, value in os.environ.items()
                    if key not in ('TOSHY_RUNTIME_DIR', 'TOSHY_PYTHON', 'XDG_STATE_HOME',
                                    'VIRTUAL_ENV', 'PYTHONPATH', 'TOSHY_RUNTIME_CHECK_SECS')}
        run_env['HOME'] = self.home
        run_env['PATH'] = '/usr/bin:/bin'
        return run_env

    def source_seam(self, extra_env=None, path_first=None):
        script = (f"source '{SEAM_PATH}'; seam_status=$?; "
                    'printf "status=%s python=%s\\n" "$seam_status" "${TOSHY_PYTHON:-}"')
        run_env = self.env()
        run_env.update(extra_env or {})
        if path_first:
            run_env['PATH'] = f"{path_first}:{run_env['PATH']}"
        proc = subprocess.run(['bash', '-c', script], env=run_env, cwd=self.root,
                                capture_output=True, text=True, timeout=TIME_LIMIT_SECONDS,
                                check=False)
        match = re.search(r'status=(\d+) python=(.*)$', proc.stdout.strip().splitlines()[-1])
        assert match, (proc.stdout, proc.stderr)
        return int(match.group(1)), match.group(2), proc.stderr


DEAD_LIBRARY_BODY = ("echo \"$0: error while loading shared libraries: libpython3.13.so.1.0: "
                        "cannot open shared object file: No such file or directory\" >&2\nexit 127")


def test_venv_python_that_does_not_start():
    with _Home() as home:
        runtime_dir = home.make_runtime('venv', DEAD_LIBRARY_BODY, lib_versions=('3.13',))
        status, python_path, stderr = home.source_seam()
        assert status != 0 and python_path == '', (status, python_path, stderr)
        assert f"the Python at '{runtime_dir}/bin/python'" in stderr, stderr
        assert 'does not start (exit status 127)' in stderr, stderr
        assert "('toshy-reinstall')" in stderr, stderr
        assert 'nix/README.md' in stderr, stderr
        # Its links are all there: no guessed cause
        assert 'no longer has' not in stderr, stderr
    # A venv with a dangling interpreter link: the cause is known
    with _Home() as home:
        runtime_dir = home.make_runtime('venv', DEAD_LIBRARY_BODY, lib_versions=('3.13',))
        os.symlink(os.path.join(home.root, 'gone', 'python3.13'),
                    os.path.join(runtime_dir, 'bin', 'python3.13'))
        status, python_path, stderr = home.source_seam()
        assert status != 0 and python_path == '', stderr
        assert 'does not start (exit status 127)' in stderr, stderr
        assert 'made from a Python that this system no longer has' in stderr, stderr
    return True


def test_venv_that_runs_as_a_newer_python():
    with _Home() as home:
        home.make_runtime('venv', 'echo "3.14 no"', lib_versions=('3.13',))
        status, python_path, stderr = home.source_seam()
        assert status != 0 and python_path == '', (status, python_path, stderr)
        assert ('now runs as Python 3.14, but the venv was made for Python 3.13'
                in stderr), stderr
        assert 'made from a Python that this system no longer has' in stderr, stderr
        assert "('toshy-reinstall')" in stderr, stderr
    return True


def test_venv_without_a_package_folder_for_its_own_python():
    """The version the interpreter reports is the one 'pyvenv.cfg' names (or that file names
    none): the venv has no package folder for it, and no update is guessed at."""
    for cfg_text in ('home = /usr/bin\nversion = 3.13.5\n',
                        'home = /usr/bin\nversion_info = 3.13.5.final.0\n',
                        'home = /usr/bin\n',
                        'version = three\n'):
        with _Home() as home:
            runtime_dir = home.make_runtime('venv', 'echo "3.13 no"', lib_versions=('3.13',))
            with open(os.path.join(runtime_dir, 'pyvenv.cfg'), 'w') as cfg_file:
                cfg_file.write(cfg_text)
            status, python_path, stderr = home.source_seam()
            assert status != 0 and python_path == '', (cfg_text, stderr)
            assert ('runs as Python 3.13, but the venv has no package folder for it'
                    in stderr), (cfg_text, stderr)
            assert 'now runs as' not in stderr and 'no longer has' not in stderr, stderr
            assert "('toshy-reinstall')" in stderr, stderr
    return True


def test_venv_that_matches_its_python():
    for version, libs in (('3.13', ('3.13',)), ('3.9', ('3.13', '3.9')), ('3.14', ('3.14',))):
        with _Home() as home:
            runtime_dir = home.make_runtime('venv', f'echo "{version} yes"', lib_versions=libs)
            status, python_path, stderr = home.source_seam()
            assert status == 0, (version, stderr)
            assert python_path == os.path.join(runtime_dir, 'bin', 'python'), python_path
            assert 'runtime error' not in stderr, stderr
    return True


def test_python_without_version_output_is_not_compared():
    # The stand-ins other tests use print nothing and exit 0; any answer but a clean
    # "X.Y no" passes, including the old version-only answer and 'unknown'
    for body in ('exit 0', 'echo not-a-version', 'echo "3.14 extra"', 'echo', 'echo 3.14',
                    'echo "3.14 unknown"', 'echo "3.14  no"', 'echo "3.14 no extra"',
                    'echo "3.x no"', 'printf "3.14 no\\n3.14 no\\n"', 'echo " 3.14 no"'):
        with _Home() as home:
            home.make_runtime('venv', body, lib_versions=('3.13',))
            status, _python_path, stderr = home.source_seam()
            assert status == 0, (body, stderr)
    return True


def test_external_runtime_that_does_not_start():
    for exit_status in (1, 127, 134):
        with _Home() as home:
            home.make_runtime('link', f'exit {exit_status}')
            status, python_path, stderr = home.source_seam()
            assert status != 0 and python_path == '', (exit_status, stderr)
            assert f'does not start (exit status {exit_status})' in stderr, stderr
            assert "('home-manager switch')" in stderr, stderr
            assert 'toshy-reinstall' not in stderr, stderr
    return True


def test_external_runtime_version_is_not_compared_with_lib_folders():
    with _Home() as home:
        home.make_runtime('link', 'echo "3.14 no"')
        status, _python_path, stderr = home.source_seam()
        assert status == 0, stderr
    return True


# A stand-in interpreter that answers as a real one would: whether the folder its layout
# reads the venv's packages from exists, under the venv it runs from.
LAYOUT_ANSWER_BODY = '''venv_dir="$(cd "$(dirname "$0")/.." && pwd)"
if [ -d "$venv_dir/{folder}" ]; then echo "{version} yes"; else echo "{version} no"; fi'''


def _make_layout_venv(home, folder, version, make_folder):
    runtime_dir = home.make_runtime(
        'venv', LAYOUT_ANSWER_BODY.format(folder=folder, version=version))
    if make_folder:
        os.makedirs(os.path.join(runtime_dir, folder))
    return runtime_dir


def test_layouts_the_interpreter_vouches_for():
    """Free-threaded and PyPy venvs have no 'lib/pythonX.Y': the interpreter's own answer
    counts. With its folder there they pass; without it they are refused."""
    for folder, version in (('lib/python3.13t/site-packages', '3.13'),
                            ('lib/pypy3.10/site-packages', '3.10'),
                            ('lib/python3.14/site-packages', '3.14')):
        with _Home() as home:
            runtime_dir = _make_layout_venv(home, folder, version, make_folder=True)
            status, python_path, stderr = home.source_seam()
            assert status == 0, (folder, stderr)
            assert python_path == os.path.join(runtime_dir, 'bin', 'python')
        with _Home() as home:
            _make_layout_venv(home, folder, version, make_folder=False)
            status, python_path, stderr = home.source_seam()
            assert status != 0 and python_path == '', (folder, stderr)
            # The stand-in venv's 'pyvenv.cfg' names 3.13
            if version == '3.13':
                assert (f'runs as Python {version}, but the venv has no package folder'
                        in stderr), stderr
            else:
                assert (f'now runs as Python {version}, but the venv was made for Python '
                        '3.13' in stderr), stderr
    return True


def _other_python():
    """Another Python 3 on this machine (a different minor version than the one running the
    tests), or None."""
    for minor in range(20, 7, -1):
        if minor == sys.version_info[1]:
            continue
        candidate = shutil.which(f'python3.{minor}', path='/usr/bin:/bin:/usr/local/bin')
        if candidate:
            return candidate, f'3.{minor}'
    return None


def test_real_venvs():
    """Venvs made by the Python running the tests: one as made passes; one whose packages
    folder is gone, and one whose interpreter links point at another Python version (as after
    an update), are refused with that version named."""
    with _Home() as home:
        venv_dir = os.path.join(home.home, '.config', 'toshy', '.venv')
        os.makedirs(os.path.dirname(venv_dir))
        subprocess.run([sys.executable, '-I', '-m', 'venv', '--without-pip', venv_dir],
                        check=True, timeout=120, cwd=home.root)
        status, python_path, stderr = home.source_seam()
        assert status == 0, stderr
        assert python_path == os.path.join(venv_dir, 'bin', 'python'), python_path
        this_version = '%d.%d' % sys.version_info[:2]
        other = _other_python()
        if other is not None:
            other_path, other_version = other
            for link_name in os.listdir(os.path.join(venv_dir, 'bin')):
                link_path = os.path.join(venv_dir, 'bin', link_name)
                if link_name.startswith('python') and os.path.islink(link_path):
                    os.remove(link_path)
                    os.symlink(other_path, link_path)
            status, python_path, stderr = home.source_seam()
            assert status != 0 and python_path == '', (other, stderr)
            assert (f'now runs as Python {other_version}, but the venv was made for Python '
                    f'{this_version}' in stderr), stderr
        else:
            lib_dir = os.path.join(venv_dir, 'lib', f'python{this_version}')
            os.rename(lib_dir, lib_dir + '-moved')
            status, python_path, stderr = home.source_seam()
            assert status != 0 and python_path == '', stderr
            assert (f'runs as Python {this_version}, but the venv has no package folder'
                    in stderr), stderr
    return True


def test_hanging_interpreter_passes_with_a_message():
    """An interpreter that does not answer within the limit is not refused: the real
    'timeout', with the limit set to 2 seconds through TOSHY_RUNTIME_CHECK_SECS."""
    if shutil.which('timeout', path='/usr/bin:/bin') is None:
        return True
    with _Home() as home:
        runtime_dir = home.make_runtime('venv', 'exec sleep 60', lib_versions=('3.13',))
        started = time.monotonic()
        status, python_path, stderr = home.source_seam({'TOSHY_RUNTIME_CHECK_SECS': '2'})
        elapsed = time.monotonic() - started
        assert status == 0, stderr
        assert python_path == os.path.join(runtime_dir, 'bin', 'python')
        assert 'did not answer' in stderr and 'within 2 seconds; starting it anyway' in stderr
        assert elapsed < 8, elapsed
    return True


def _timeout_standin(home, body):
    """A stand-in 'timeout' in its own folder (to go first on PATH) with the shell 'body'."""
    standin_dir = os.path.join(home.root, 'timeout-standin')
    os.makedirs(standin_dir, exist_ok=True)
    standin_path = os.path.join(standin_dir, 'timeout')
    with open(standin_path, 'w') as standin_file:
        standin_file.write('#!/bin/sh\n' + body + '\n')
    os.chmod(standin_path, 0o755)
    return standin_dir


def test_time_limit_whatever_status_timeout_gives():
    """Any non-zero status at or past the limit counts as no answer (BusyBox's 'timeout'
    gives 143, GNU's 124 or 137); 124 and 137 count at once too. A non-zero status before
    the limit is still a refusal."""
    limit_env = {'TOSHY_RUNTIME_CHECK_SECS': '1'}
    # The script counts in whole seconds, so with a limit of 1 an instant answer can count as late
    fast_env = {'TOSHY_RUNTIME_CHECK_SECS': '30'}
    passing = [('busybox 143 at the limit', 'sleep 1.2; exit 143'),
                ('another status at the limit', 'sleep 1.2; exit 2'),
                ('gnu 124 at once', 'exit 124'),
                ('gnu 137 at once', 'exit 137')]
    for label, body in passing:
        with _Home() as home:
            home.make_runtime('venv', 'echo "3.13 yes"', lib_versions=('3.13',))
            standin_dir = _timeout_standin(home, body)
            status, _python_path, stderr = home.source_seam(limit_env, standin_dir)
            assert status == 0, (label, stderr)
            assert 'within 1 seconds; starting it anyway' in stderr, (label, stderr)
    with _Home() as home:
        home.make_runtime('venv', 'echo "3.13 yes"', lib_versions=('3.13',))
        standin_dir = _timeout_standin(home, 'exit 143')
        status, _python_path, stderr = home.source_seam(fast_env, standin_dir)
        assert status != 0 and 'does not start (exit status 143)' in stderr, stderr
    # A fast failing interpreter under the real 'timeout' is refused
    with _Home() as home:
        home.make_runtime('venv', 'exit 1', lib_versions=('3.13',))
        status, _python_path, stderr = home.source_seam(fast_env)
        assert status != 0 and 'does not start (exit status 1)' in stderr, stderr
        assert 'did not answer' not in stderr, stderr
    return True


def test_time_limit_setting_is_strict():
    """TOSHY_RUNTIME_CHECK_SECS counts only as a whole number from 1 to 999; anything else
    leaves the 10 seconds (seen in the message of a stand-in 'timeout' that exits 124)."""
    for value, shown in (('3', '3'), ('999', '999'), ('0', '10'), ('1000', '10'),
                            ('-1', '10'), ('2.5', '10'), (' 2', '10'), ('02', '10'),
                            ('2s', '10'), ('', '10'), ('\u0663', '10')):
        with _Home() as home:
            home.make_runtime('venv', 'echo "3.13 yes"', lib_versions=('3.13',))
            standin_dir = _timeout_standin(home, 'exit 124')
            status, _python_path, stderr = home.source_seam(
                {'TOSHY_RUNTIME_CHECK_SECS': value}, standin_dir)
            assert status == 0, (value, stderr)
            assert f'within {shown} seconds;' in stderr, (value, stderr)
    return True


def _run_config_service(home):
    """Run the config service script with the repo's seam installed in the stand-in home."""
    scripts_dir = os.path.join(make_program_dir(os.path.join(home.home, '.config', 'toshy')), 'scripts')
    shutil.copy(SEAM_PATH, os.path.join(scripts_dir, 'toshy-runtime-env.sh'))
    # The script's start notice block runs 'systemctl' before the runtime check: a stand-in
    # in '~/.local/bin', which the script puts first on PATH.
    local_bin = os.path.join(home.home, '.local', 'bin')
    os.makedirs(local_bin, exist_ok=True)
    # Its exit 79 sends a notification ('tests/test_runtime_failure_notice.py'): a stand-in
    # 'notify-send' there too, so the real one is never run.
    for tool_name in ('systemctl', 'notify-send'):
        with open(os.path.join(local_bin, tool_name), 'w', encoding='utf-8') as standin_file:
            standin_file.write('#!/bin/sh\nexit 0\n')
        os.chmod(os.path.join(local_bin, tool_name), 0o755)
    runtime_dir = os.path.join(home.root, 'runtime-dir')
    os.makedirs(runtime_dir)
    # The marker that skips the script's first-start pause
    open(os.path.join(runtime_dir, 'toshy-service-config.start'), 'w').close()
    run_env = home.env()
    run_env['XDG_RUNTIME_DIR'] = runtime_dir
    run_env['XDG_SESSION_TYPE'] = 'wayland'
    proc = subprocess.run(['bash', CONFIG_SERVICE_SCRIPT], env=run_env, cwd=home.root,
                            capture_output=True, text=True, timeout=TIME_LIMIT_SECONDS,
                            check=False)
    return proc.returncode, proc.stdout + proc.stderr


def test_config_service_exits_79_on_a_dead_runtime():
    for kind, body, libs in (('venv', DEAD_LIBRARY_BODY, ('3.13',)),
                                ('venv', 'echo "3.14 no"', ('3.13',)),
                                ('link', 'exit 127', ())):
        with _Home() as home:
            home.make_runtime(kind, body, lib_versions=libs)
            status, output = _run_config_service(home)
            assert status == 79, (kind, body, status, output)
            assert 'Toshy runtime error' in output, output
    # No runtime at all: the same status
    with _Home() as home:
        status, output = _run_config_service(home)
        assert status == 79, (status, output)
        assert 'no usable Python runtime found' in output, output
    return True


def test_config_unit_does_not_restart_on_78_or_79():
    with open(CONFIG_UNIT_PATH) as unit_file:
        unit_lines = [line.strip() for line in unit_file]
    prevent_lines = [line for line in unit_lines if line.startswith('RestartPreventExitStatus=')]
    assert len(prevent_lines) == 1, prevent_lines
    assert prevent_lines[0].split('=', 1)[1].split() == ['78', '79'], prevent_lines
    assert 'Restart=always' in unit_lines
    return True


def main():
    tests = [
        test_venv_python_that_does_not_start,
        test_venv_that_runs_as_a_newer_python,
        test_venv_that_matches_its_python,
        test_python_without_version_output_is_not_compared,
        test_external_runtime_that_does_not_start,
        test_external_runtime_version_is_not_compared_with_lib_folders,
        test_layouts_the_interpreter_vouches_for,
        test_real_venvs,
        test_venv_without_a_package_folder_for_its_own_python,
        test_hanging_interpreter_passes_with_a_message,
        test_time_limit_whatever_status_timeout_gives,
        test_time_limit_setting_is_strict,
        test_config_service_exits_79_on_a_dead_runtime,
        test_config_unit_does_not_restart_on_78_or_79,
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
