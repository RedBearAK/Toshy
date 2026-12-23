#!/usr/bin/env python3
"""
tests/test_home_fence.py

Proves each layer of the test fence in 'tests/conftest.py' (mechanics in
'tests/home_fence.py'): the environment points into this run's root folder, the session bus
address is dead, a refusing stand-in is what PATH finds for a guarded tool, the in-process
guard refuses writes, removals, connects and commands that reach outside, the after-test
check names a changed path, the module globals check names a protected path, a refusal
outside any test fails the run, and two runs get different roots that are removed when the
run ends, also after Ctrl+C and with unreadable folders left inside, while a killed run's
root is removed by a later sweep only once its lock is free.

None of these tests touches the real home: a refusal is proved against a fake "real home"
in a scratch folder, or against a path that does not exist.

Only collectable by pytest: the fence exists only under pytest.
"""
__version__ = '20261223'

import io
import os
import sys
import stat
import time
import types
import pytest
import shutil
import signal
import socket
import tempfile
import contextlib
import subprocess

from tests import conftest as fence_conftest
from tests import home_fence

STATE = fence_conftest.FENCE_STATE
CHECKOUT_DIR = fence_conftest.CHECKOUT_DIR
PYTHON = sys.executable


def _under(path, root):
    return os.path.realpath(path).startswith(os.path.realpath(root) + '/')


@contextlib.contextmanager
def _live_fence_with(protected, allowed):
    """The live fence protecting 'protected' and allowing only 'allowed' for the duration,
    with what it refused taken off its list again, so this test does not fail for it."""
    fence = STATE.fence
    saved = (fence.protected_roots, fence.allowed_roots, len(fence.violations))
    fence.protected_roots = [os.path.realpath(path) for path in protected]
    fence.allowed_roots = [os.path.realpath(path) for path in allowed]
    try:
        yield fence
    finally:
        fence.protected_roots, fence.allowed_roots = saved[0], saved[1]
        del fence.violations[saved[2]:]


# ------------------------------------------------------------------------ the environment

def test_environment_points_into_run_root():
    assert os.path.isdir(STATE.run_root)
    assert not _under(STATE.run_root, STATE.real_home)
    for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME',
                 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
        assert _under(os.environ[name], STATE.run_root), (name, os.environ[name])
    assert os.path.expanduser('~') == STATE.home
    assert os.path.expanduser('~/.config/autostart').startswith(STATE.home + '/')
    assert _under(tempfile.gettempdir(), STATE.run_root), tempfile.gettempdir()
    assert os.environ['HOME'] != STATE.real_home


def test_tmp_path_is_inside_run_root(tmp_path):
    assert _under(str(tmp_path), STATE.run_root), tmp_path


def test_session_variables_removed():
    present = [name for name in home_fence.SESSION_VARS if name in os.environ]
    assert present == [], present


def test_child_process_sees_fence_home():
    result = subprocess.run(['/bin/sh', '-c', 'printf "%s|%s|%s" "$HOME" "$TMPDIR" "$DISPLAY"'],
                            capture_output=True, text=True, timeout=20)
    home_value, tmp_value, display_value = result.stdout.split('|')
    assert home_value == STATE.home and tmp_value == STATE.tmp_dir, result.stdout
    assert display_value == '', result.stdout


# ------------------------------------------------------------------------------ the session

@pytest.mark.parametrize('variable', ['DBUS_SESSION_BUS_ADDRESS', 'DBUS_SYSTEM_BUS_ADDRESS'])
def test_bus_address_is_dead(variable):
    address = os.environ[variable]
    assert address.startswith('unix:path='), address
    socket_path = address[len('unix:path='):]
    assert _under(socket_path, STATE.run_root) and not os.path.exists(socket_path), socket_path
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with pytest.raises((FileNotFoundError, ConnectionRefusedError)):
            probe.connect(socket_path)
    finally:
        probe.close()


def test_connect_outside_run_root_refused():
    """Paths that do not exist, so nothing is reached even if the guard were missing."""
    fence = STATE.fence
    refused_before = len(fence.violations)
    try:
        for address in ('/nonexistent-toshy-fence-probe/bus',
                        '/run/nonexistent-toshy-fence-probe', '\0toshy-fence-probe-abstract'):
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                with pytest.raises(home_fence.FenceViolation, match='test fence:'):
                    probe.connect(address)
            finally:
                probe.close()
        assert len(fence.violations) == refused_before + 3, fence.violations
    finally:
        del fence.violations[refused_before:]


# ---------------------------------------------------------------------------- the PATH guard

def test_guard_stand_ins_are_found_first():
    assert os.environ['PATH'].split(os.pathsep)[0] == STATE.guard_dir
    for tool_name in ('sudo', 'systemctl', 'gsettings', 'kwriteconfig6', 'pkill', 'dracut',
                      'qdbus6', 'pip', 'zypper', 'notify-send'):
        assert shutil.which(tool_name) == os.path.join(STATE.guard_dir, tool_name), tool_name
    missing = [name for name in home_fence.GUARDED_TOOLS
               if not os.access(os.path.join(STATE.guard_dir, name), os.X_OK)]
    assert missing == [], missing


def test_guard_stand_in_refuses_and_is_logged():
    guard_path = os.path.join(STATE.guard_dir, 'systemctl')
    assert shutil.which('systemctl') == guard_path, 'not run: the guard is not first on PATH'
    log_size = os.path.getsize(STATE.violation_log)
    try:
        result = subprocess.run([guard_path, '--user', 'daemon-reload'], capture_output=True,
                                text=True, timeout=20)
        assert result.returncode == home_fence.GUARD_EXIT_CODE, result
        assert "test fence: a test tried to run the real 'systemctl'" in result.stderr, result
        lines = fence_conftest._guard_log_since(log_size)
        assert lines == ["a test ran the guard's stand-in for the real tool: "
                         "'systemctl --user daemon-reload'"], lines
    finally:
        os.truncate(STATE.violation_log, log_size)


def test_guard_stand_in_logs_with_quote_in_folder_name(tmp_path):
    """A temporary folder whose name holds a single quote: the stand-in still logs to the
    right file."""
    quoted_folder = tmp_path / "it's a run root"
    guard_dir = quoted_folder / 'guard-bin'
    log_path = quoted_folder / 'fence-violations.log'
    home_fence.write_guard_folder(str(guard_dir), str(log_path))
    result = subprocess.run([str(guard_dir / 'sudo'), '-n', 'true'], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == home_fence.GUARD_EXIT_CODE, result
    assert log_path.read_text() == 'sudo -n true\n'


def test_own_stand_in_ahead_of_guard_is_used(tmp_path, monkeypatch):
    own_bin = tmp_path / 'own-bin'
    own_bin.mkdir()
    stand_in = own_bin / 'gsettings'
    stand_in.write_text('#!/bin/sh\necho own-stand-in\n')
    stand_in.chmod(0o755)
    monkeypatch.setenv('PATH', f'{own_bin}{os.pathsep}{os.environ["PATH"]}')
    result = subprocess.run(['gsettings', 'get', 'org.gnome.desktop.interface', 'gtk-theme'],
                            capture_output=True, text=True, timeout=20)
    assert result.stdout == 'own-stand-in\n', result


# ------------------------------------------------------------------- the in-process guard

def test_writes_under_protected_folder_refused(tmp_path):
    fake_home = tmp_path / 'fake-real-home'
    autostart = fake_home / '.config' / 'autostart'
    autostart.mkdir(parents=True)
    kept_entry = autostart / 'Toshy_Tray.desktop'
    kept_entry.write_text('[Desktop Entry]\n')
    own_folder = tmp_path / 'own'
    own_folder.mkdir()
    with _live_fence_with([fake_home], [CHECKOUT_DIR, sys.prefix]) as fence:
        refusals = [
            lambda: open(autostart / 'Toshy_New.desktop', 'w'),
            lambda: open(kept_entry, 'a'),
            lambda: os.open(autostart / 'other', os.O_WRONLY | os.O_CREAT),
            lambda: os.remove(kept_entry),
            lambda: os.rename(kept_entry, own_folder / 'moved'),
            lambda: os.symlink('/dev/null', autostart / 'link'),
            lambda: os.mkdir(fake_home / '.local'),
            lambda: os.chmod(kept_entry, 0o600),
            lambda: shutil.rmtree(autostart),
            lambda: subprocess.run(['rm', '-f', str(kept_entry)], timeout=20),
            lambda: subprocess.run(['/bin/true'], env={'HOME': str(fake_home)}, timeout=20),
            lambda: os.system(f"rm -f '{kept_entry}'"),
        ]
        refused_before = len(fence.violations)
        for index, refused_call in enumerate(refusals):
            with pytest.raises(home_fence.FenceViolation, match='test fence:'):
                refused_call()
            assert len(fence.violations) == refused_before + index + 1, index
        with open(kept_entry) as entry_file:          # reading is allowed
            assert entry_file.read() == '[Desktop Entry]\n'
    assert sorted(os.listdir(autostart)) == ['Toshy_Tray.desktop']
    assert kept_entry.read_text() == '[Desktop Entry]\n'
    assert not (fake_home / '.local').exists() and os.listdir(own_folder) == []


def test_link_from_own_folder_into_protected_folder(tmp_path):
    """A write through a link (a folder link or a file link) from the test's own folder into a
    protected one is refused; removing or renaming the link itself is not."""
    fake_home = tmp_path / 'fake-real-home'
    (fake_home / '.config').mkdir(parents=True)
    target_file = fake_home / '.config' / 'kwinrc'
    target_file.write_text('[Plugins]\n')
    own_folder = tmp_path / 'own'
    own_folder.mkdir()
    (own_folder / 'config-link').symlink_to(fake_home / '.config')
    (own_folder / 'kwinrc-link').symlink_to(target_file)
    with _live_fence_with([fake_home], [CHECKOUT_DIR, own_folder]):
        for refused_call in (lambda: open(own_folder / 'config-link' / 'kwinrc', 'a'),
                             lambda: open(own_folder / 'kwinrc-link', 'w'),
                             lambda: os.remove(own_folder / 'config-link' / 'kwinrc'),
                             lambda: os.chmod(own_folder / 'kwinrc-link', 0o600)):
            with pytest.raises(home_fence.FenceViolation, match='test fence:'):
                refused_call()
        os.rename(own_folder / 'kwinrc-link', own_folder / 'renamed-link')
        os.remove(own_folder / 'renamed-link')
        os.remove(own_folder / 'config-link')
    assert target_file.read_text() == '[Plugins]\n'
    assert sorted(os.listdir(own_folder)) == []


def test_refused_call_fails_test_even_when_caught(tmp_path):
    """Code under test that swallows the refusal does not hide it: the refusal is on the
    fence's list, which the after-test check reads."""
    fake_home = tmp_path / 'fake-real-home'
    fake_home.mkdir()
    fence = STATE.fence
    with _live_fence_with([fake_home], [CHECKOUT_DIR]):
        before = len(fence.violations)
        try:
            open(fake_home / 'swallowed', 'w')
        except Exception:
            pass
        assert len(fence.violations) == before + 1
        assert "'" + str(fake_home / 'swallowed') + "'" in fence.violations[-1]


def test_real_tool_outside_run_root_refused(tmp_path):
    """A separate Fence with a fake run root: nothing is run, only checked."""
    system_bin = tmp_path / 'system-bin'
    system_bin.mkdir()
    for tool_name in ('systemctl', 'sudo', 'kwriteconfig6'):
        tool_path = system_bin / tool_name
        tool_path.write_text('#!/bin/sh\nexit 0\n')
        tool_path.chmod(0o755)
    run_root = tmp_path / 'fake-run-root'
    (run_root / 'own-bin').mkdir(parents=True)
    own_tool = run_root / 'own-bin' / 'sudo'
    own_tool.write_text('#!/bin/sh\nexit 0\n')
    own_tool.chmod(0o755)
    fence = home_fence.Fence([tmp_path / 'fake-home'], [CHECKOUT_DIR], str(run_root), '')
    for args in ((None, [str(system_bin / 'systemctl'), '--user', 'stop', 'toshy-config'], None,
                  None),
                 (None, ['kwriteconfig6', '--file', 'kwinrc'], None, {'PATH': str(system_bin)}),
                 (None, 'sudo', None, {'PATH': str(system_bin)})):
        with pytest.raises(home_fence.FenceViolation, match="tried to run the real"):
            fence.check('subprocess.Popen', args)
    fence.check('subprocess.Popen', (None, ['sudo', '-n', 'true'], None,
                                     {'PATH': f'{run_root / "own-bin"}:{system_bin}'}))
    fence.check('subprocess.Popen', (None, ['ls', '-l'], None, {'PATH': str(system_bin)}))
    assert len(fence.violations) == 3, fence.violations


def test_shell_command_strings_are_checked(tmp_path):
    """The words of an 'sh -c' string and of an os.system() line: protected paths, and the
    program of each command (a guarded tool by name through the child's PATH, or by absolute
    path anywhere). A separate Fence: nothing is run, only checked."""
    fake_home = tmp_path / 'fake-real-home'
    system_bin = tmp_path / 'system-bin'
    run_root = tmp_path / 'fake-run-root'
    for folder in (fake_home / '.config', system_bin, run_root):
        folder.mkdir(parents=True)
    for tool_name in ('systemctl', 'sudo', 'kwriteconfig6'):
        (system_bin / tool_name).write_text('#!/bin/sh\nexit 0\n')
        (system_bin / tool_name).chmod(0o755)
    fence =home_fence.Fence([fake_home], [CHECKOUT_DIR], str(run_root), '')
    system_path = {'PATH': str(system_bin)}
    refused = [
        ('subprocess.Popen', ('/bin/sh', ['/bin/sh', '-c', f'rm -rf {fake_home}/.config'],
                              None, None)),
        ('subprocess.Popen', ('/bin/sh', ['/bin/sh', '-c',
                                          f'{system_bin}/systemctl --user stop toshy-config'],
                              None, None)),
        ('subprocess.Popen', (None, ['bash', '-ec', 'cd /opt && QT_QPA=offscreen kwriteconfig6 '
                                     '--file kwinrc'], None, system_path)),
        ('subprocess.Popen', (None, ['sh', '-c', f'echo hello >{fake_home}/.config/out'], None,
                              None)),
        ('subprocess.Popen', (None, ['dash', '-c', 'true; ( sudo -n true )'], None,
                              system_path)),
        ('subprocess.Popen', (None, ['sh', '-c', f'cp x "{fake_home}/.config/y" && echo "oops'],
                              None, None)),
        ('os.system', (f'true && {system_bin}/sudo -n true',)),
        ('os.system', (f'touch {fake_home}/.config/marker',)),
    ]
    for event, args in refused:
        with pytest.raises(home_fence.FenceViolation, match='test fence:'):
            fence.check(event, args)
    allowed = [
        ('subprocess.Popen', (None, ['/bin/sh', '-c', 'printf "%s|%s" "$HOME" "$TMPDIR"'], None,
                              None)),
        ('subprocess.Popen', (None, ['sh', '-c', f'ls {run_root} | sort -r'], None, None)),
        ('subprocess.Popen', (None, ['sh', '-c', 'echo systemctl sudo'], None, system_path)),
        ('subprocess.Popen', (None, ['sh', str(run_root / 'script.sh')], None, system_path)),
        ('os.system', (f'ls -l {run_root} > /dev/null',)),
    ]
    for event, args in allowed:
        fence.check(event, args)
    assert len(fence.violations) == len(refused), fence.violations


def test_shell_true_command_refused_in_process(tmp_path):
    fake_home = tmp_path / 'fake-real-home'
    (fake_home / '.config').mkdir(parents=True)
    kept_file = fake_home / '.config' / 'kwinrc'
    kept_file.write_text('[Plugins]\n')
    with _live_fence_with([fake_home], [CHECKOUT_DIR, sys.prefix]):
        with pytest.raises(home_fence.FenceViolation, match='test fence:'):
            subprocess.run(f'rm -f {kept_file}', shell=True, timeout=20)
    assert kept_file.read_text() == '[Plugins]\n'


# ---------------------------------------------------------------------- the after-test check

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_snapshot_check_names_each_change(tmp_path):
    fake_home = tmp_path / 'fake-real-home'
    _write(fake_home / '.config/autostart/Toshy_Tray.desktop', 'tray\n')
    _write(fake_home / '.config/autostart/ulauncher.desktop', 'other\n')
    _write(fake_home / '.config/toshy/toshy_config.py', 'config\n')
    _write(fake_home / '.config/toshy/toshy_user_preferences.sqlite', 'db\n')
    _write(fake_home / '.local/bin/toshy-config-start', 'start\n')
    _write(fake_home / '.local/bin/unrelated-tool', 'other\n')
    _write(fake_home / '.config/systemd/user/toshy-config.service', 'unit\n')
    os.symlink('/opt/old-target', fake_home / '.config/autostart/Toshy_Config_Autostart.desktop')
    before = home_fence.take_snapshot(str(fake_home))
    assert home_fence.snapshot_changes(before, home_fence.take_snapshot(str(fake_home))) == []

    # Changes a test must not make, of three kinds, and two it may (not Toshy's, or live).
    os.remove(fake_home / '.config/autostart/Toshy_Tray.desktop')
    _write(fake_home / '.local/bin/toshy-new-command', 'new\n')
    os.remove(fake_home / '.config/autostart/Toshy_Config_Autostart.desktop')
    os.symlink('/opt/new-target', fake_home / '.config/autostart/Toshy_Config_Autostart.desktop')
    _write(fake_home / '.config/toshy/toshy_config.py', 'config changed, longer\n')
    _write(fake_home / '.local/bin/unrelated-tool', 'other, changed\n')
    _write(fake_home / '.config/toshy/toshy_user_preferences.sqlite', 'db written by tray\n')
    _write(fake_home / '.config/toshy/toshy_user_preferences.sqlite-journal', 'transient\n')
    changes = home_fence.snapshot_changes(before, home_fence.take_snapshot(str(fake_home)))
    assert changes == [
        f"'{fake_home}/.config/autostart/Toshy_Config_Autostart.desktop' changed",
        f"'{fake_home}/.config/autostart/Toshy_Tray.desktop' disappeared",
        f"'{fake_home}/.config/toshy/toshy_config.py' changed",
        f"'{fake_home}/.local/bin/toshy-new-command' appeared",
    ], changes


def test_snapshot_of_real_home_is_taken():
    snapshot = fence_conftest.SNAPSHOT_STATE['before']
    autostart = os.path.join(STATE.real_home, '.config', 'autostart')
    assert autostart in snapshot
    assert all(path.startswith(STATE.real_home + '/') for path in snapshot), list(snapshot)[:3]


# ------------------------------------------------------------------ the module globals check

def test_module_global_holding_protected_path_is_named(tmp_path):
    fake_home = tmp_path / 'fake-real-home'
    fake_home.mkdir()
    module_name = 'toshy_common.fence_probe_module'
    probe = types.ModuleType(module_name)
    probe.__file__ = os.path.join(CHECKOUT_DIR, 'toshy_common', 'fence_probe_module.py')
    probe.home_dir = str(fake_home)
    probe.autostart_dir_path = str(fake_home / '.config' / 'autostart')
    probe.app_dirs = {'config_dir': str(fake_home / '.config' / 'toshy'), 'other': 7}
    probe.harmless = '/usr/share/toshy'
    sys.modules[module_name] = probe
    try:
        fence = home_fence.Fence([fake_home], [CHECKOUT_DIR], str(tmp_path / 'root'), '')
        found = home_fence.real_path_globals(fence, CHECKOUT_DIR)
    finally:
        del sys.modules[module_name]
    assert sorted(found) == sorted([
        f"{module_name}.home_dir = '{fake_home}'",
        f"{module_name}.autostart_dir_path = '{fake_home}/.config/autostart'",
        f"{module_name}.app_dirs['config_dir'] = '{fake_home}/.config/toshy'",
    ]), found


def test_installer_globals_point_into_fence_home():
    if 'setup_toshy' not in sys.modules:
        fake_logger = types.ModuleType('toshy_common.logger')
        for name in ('debug', 'error', 'warn', 'info'):
            setattr(fake_logger, name, lambda *args, **kwargs: None)
        fake_logger.VERBOSE = False
        fake_logger.FLUSH = False
        # In place outright: another test file's stub logger may lack names the installer
        # imports. The old entry goes back afterwards.
        saved_logger = sys.modules.get('toshy_common.logger')
        sys.modules['toshy_common.logger'] = fake_logger
        saved = (dict(os.environ), list(sys.path), sys.prefix)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                import setup_toshy              # noqa: F401
        finally:
            os.environ.clear()
            os.environ.update(saved[0])
            sys.path[:] = saved[1]
            sys.prefix = saved[2]
            if saved_logger is None:
                sys.modules.pop('toshy_common.logger', None)
            else:
                sys.modules['toshy_common.logger'] = saved_logger
    installer = sys.modules['setup_toshy']
    assert installer.home_dir == STATE.home, installer.home_dir
    for name in ('autostart_dir_path', 'trash_dir', 'home_local_bin'):
        assert getattr(installer, name).startswith(STATE.home + '/'), name
    assert home_fence.real_path_globals(STATE.fence, CHECKOUT_DIR) == []


REACHING_OUT_TESTS = """
import os, subprocess
def test_child_changes_real_path():
    subprocess.run(['/bin/sh', '-c', 'mkdir -p "$FENCE_PROBE_REAL/.local/bin" && '
                    ': > "$FENCE_PROBE_REAL/.local/bin/toshy-probe-command"'], check=True)
def test_runs_guarded_tool():
    subprocess.run(['pkill', '-f', 'toshy-probe-nothing'])
def test_swallows_refusal():
    try:
        open(os.path.join(os.environ['FENCE_PROBE_REAL'], 'swallowed'), 'w')
    except Exception:
        pass
def test_leaves_session_variable():
    os.environ['DISPLAY'] = ':7'
def test_stays_inside(tmp_path):
    (tmp_path / 'own-file').write_text('fine')
"""


def test_fixture_fails_tests_that_reach_out(tmp_path):
    """A pytest session with the fence loaded as a plugin and a fake "real home": each probe
    test that reaches out fails with a message naming what it did; the one that stays inside
    passes. The child's real home is a scratch folder here."""
    fake_real_home = tmp_path / 'child-real-home'
    (fake_real_home / '.config' / 'autostart').mkdir(parents=True)
    test_file = tmp_path / 'reaching_out_probe.py'
    test_file.write_text(REACHING_OUT_TESTS)
    env = dict(os.environ, HOME=str(fake_real_home), FENCE_PROBE_REAL=str(fake_real_home),
               PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([PYTHON, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p',
                             'tests.conftest', '--rootdir', str(tmp_path), '-rfE',
                             str(test_file)], cwd=CHECKOUT_DIR, env=env, capture_output=True,
                            text=True, timeout=120)
    output = result.stdout + result.stderr
    assert '5 passed, 4 errors' in output, output
    expected = [
        f"a real path changed during this test: '{fake_real_home}/.local/bin/"
        "toshy-probe-command' appeared",
        "a test ran the guard's stand-in for the real tool: 'pkill -f toshy-probe-nothing'",
        f"a test tried to open '{fake_real_home}/swallowed' for writing",
        "left changed by this test: DISPLAY=':7' (the fence removes it)",
    ]
    for line in expected:
        assert line in output, (line, output)
    assert not (fake_real_home / 'swallowed').exists()


OUTSIDE_TEST_PROBE = """
import os, subprocess, pytest
try:
    open(os.path.join(os.environ['FENCE_PROBE_REAL'], 'import-swallowed'), 'w')
except Exception:
    pass
subprocess.run(['pkill', '-f', 'toshy-probe-import'])
@pytest.fixture(scope='module')
def module_fixture():
    yield
    try:
        os.mkdir(os.path.join(os.environ['FENCE_PROBE_REAL'], 'teardown-swallowed'))
    except Exception:
        pass
def test_inside(module_fixture, tmp_path):
    (tmp_path / 'own-file').write_text('fine')
def test_also_inside(tmp_path):
    (tmp_path / 'other-file').write_text('also fine')
"""


def test_refusals_outside_tests_fail_the_run(tmp_path):
    """A refusal swallowed at import, a guard stand-in run at import, and a refusal swallowed
    in a module fixture's teardown: no test fails for them, so the run names them and fails."""
    fake_real_home = tmp_path / 'child-real-home'
    (fake_real_home / '.config').mkdir(parents=True)
    test_file = tmp_path / 'outside_test_probe.py'
    test_file.write_text(OUTSIDE_TEST_PROBE)
    env = dict(os.environ, HOME=str(fake_real_home), FENCE_PROBE_REAL=str(fake_real_home),
               PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([PYTHON, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p',
                             'tests.conftest', '--rootdir', str(tmp_path), str(test_file)],
                            cwd=CHECKOUT_DIR, env=env, capture_output=True, text=True,
                            timeout=120)
    output = result.stdout + result.stderr
    assert result.returncode == pytest.ExitCode.TESTS_FAILED, output
    assert '2 passed' in output, output
    for line in ('test fence: refused while the test modules were imported:',
                 f"a test tried to open '{fake_real_home}/import-swallowed' for writing",
                 "a test ran the guard's stand-in for the real tool: "
                 "'pkill -f toshy-probe-import'",
                 f"a test tried 'os.mkdir' on '{fake_real_home}/teardown-swallowed'",
                 'test fence: refused outside a test'):
        assert line in output, (line, output)
    assert os.listdir(fake_real_home) == ['.config']


# ---------------------------------------------------------- run roots, parallel and leftovers

CHILD_RUN = """
import os, sys
sys.path.insert(0, sys.argv[1])
from tests import home_fence
state = home_fence.start_run(sys.argv[1])
print(state.run_root, flush=True)
sys.stdin.readline()
home_fence.end_run(state)
print('ended', flush=True)
"""


def _start_child_run(tmp_path, label):
    script = tmp_path / f'child_run_{label}.py'
    script.write_text(CHILD_RUN)
    child = subprocess.Popen([PYTHON, '-B', '-I', str(script), CHECKOUT_DIR],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    return child, child.stdout.readline().strip()


def test_parallel_runs_get_own_roots_and_sweep_is_safe(tmp_path):
    first, first_root = _start_child_run(tmp_path, 'first')
    second, second_root = _start_child_run(tmp_path, 'second')
    try:
        assert first_root and second_root and first_root != second_root
        for root in (first_root, second_root):
            assert os.path.basename(root).startswith(home_fence.RUN_ROOT_PREFIX), root
            assert _under(root, STATE.tmp_dir), root
            assert os.path.isfile(os.path.join(root, home_fence.LOCK_FILE_NAME)), root
        parent = os.path.dirname(first_root)

        # Decoys: one fresh root without a lock (a run between its mkdtemp and its lock), one
        # old one, a name of another kind, and a link with the run-root name.
        fresh_unlocked = os.path.join(parent, home_fence.RUN_ROOT_PREFIX + 'fresh')
        fresh_new_lock = os.path.join(parent, home_fence.RUN_ROOT_PREFIX + 'starting')
        old_unlocked = os.path.join(parent, home_fence.RUN_ROOT_PREFIX + 'old')
        other_name = os.path.join(parent, 'toshy-kde-fixer-test-kept')
        link_name = os.path.join(parent, home_fence.RUN_ROOT_PREFIX + 'link')
        for folder in (fresh_unlocked, fresh_new_lock, old_unlocked, other_name):
            os.mkdir(folder)
        # A run that has made its lock under the temporary name and not yet renamed it.
        open(os.path.join(fresh_new_lock, home_fence.LOCK_FILE_NAME
                          + home_fence.NEW_LOCK_SUFFIX), 'w').close()
        os.symlink(other_name, link_name)
        two_hours_ago = time.time() - 7200
        os.utime(old_unlocked, (two_hours_ago, two_hours_ago))

        removed = home_fence.sweep_stale_roots(parent)
        assert removed == [old_unlocked], removed
        # The age rule by its limit: a root just younger than it is kept.
        assert home_fence.sweep_stale_roots(
            parent, now=os.stat(fresh_new_lock).st_mtime
            + home_fence.STALE_UNLOCKED_SECS - 5) == []
        assert os.path.isdir(first_root) and os.path.isdir(second_root)

        second.kill()
        second.wait(timeout=20)
        assert os.path.isdir(second_root)           # a killed run leaves its root behind
        removed = home_fence.sweep_stale_roots(parent)
        assert removed == [second_root], removed
        assert os.path.isdir(first_root)
        for kept in (fresh_unlocked, fresh_new_lock, other_name, link_name):
            assert os.path.lexists(kept), kept

        first.stdin.write('\n')
        first.stdin.flush()
        assert first.stdout.readline().strip() == 'ended'
        first.wait(timeout=20)
        assert not os.path.exists(first_root)       # a run that ends removes its root
    finally:
        for child in (first, second):
            if child.poll() is None:
                child.kill()
                child.wait(timeout=20)


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_remove_tree_unsealed_folders_and_never_the_parent(tmp_path, capsys):
    """Unreadable and read-only folders a test left inside a root are opened and removed;
    the folder that holds the root (a user-owned TMPDIR here) keeps its mode, also when the
    root is missing or cannot be removed."""
    parent = tmp_path / 'fake-tmp-parent'
    parent.mkdir()
    parent.chmod(0o755)

    assert home_fence._remove_tree(str(parent / 'toshy-test-run-gone')) is True
    assert _mode(parent) == 0o755

    root = parent / 'toshy-test-run-sealed'
    sealed = root / 'tmp' / 'sealed'
    (sealed / 'inner' / 'deeper').mkdir(parents=True)
    (sealed / 'inner' / 'deeper' / 'file').write_text('deep')
    (sealed / 'note').write_text('sealed')
    (root / 'read-only').mkdir()
    (root / 'read-only' / 'kept').write_text('ro')
    (root / 'home').mkdir()
    (sealed / 'inner').chmod(0)
    sealed.chmod(0)
    (root / 'read-only').chmod(0o555)
    assert home_fence._remove_tree(str(root)) is True
    assert not os.path.lexists(root)
    assert _mode(parent) == 0o755

    stuck_root = parent / 'toshy-test-run-stuck'
    stuck_root.mkdir()
    (stuck_root / 'file').write_text('x')
    parent.chmod(0o555)                         # the root's own entry cannot be removed
    try:
        assert home_fence._remove_tree(str(stuck_root)) is False
        assert _mode(parent) == 0o555
    finally:
        parent.chmod(0o755)
    assert os.path.isdir(stuck_root)
    error_text = capsys.readouterr().err
    assert error_text == (f"test fence: could not remove the run root '{stuck_root}'; it can "
                          "be removed by hand\n"), error_text


START_RUN_PROBE = """
import os, sys, types, fcntl
sys.path.insert(0, sys.argv[1])
from tests import home_fence
mode, parent = sys.argv[2], sys.argv[3]
real_flock = fcntl.flock
calls = []
def injected_flock(fd, operation):
    if not calls:
        calls.append(fd)
        if mode == 'sweep-at-lock':
            # Another run that starts at this instant sweeps the shared temporary folder.
            print('swept', home_fence.sweep_stale_roots(parent), flush=True)
        elif mode == 'lock-refused':
            raise BlockingIOError(11, 'Resource temporarily unavailable')
    return real_flock(fd, operation)
if mode != 'plain':
    home_fence.fcntl = types.SimpleNamespace(flock=injected_flock, LOCK_EX=fcntl.LOCK_EX,
                                             LOCK_NB=fcntl.LOCK_NB)
try:
    state = home_fence.start_run(sys.argv[1])
except RuntimeError as error:
    print('start_run raised:', error, flush=True)
    sys.exit(3)
print('root', state.run_root, 'kept', os.path.isdir(state.run_root),
      'swept', state.swept_roots, flush=True)
home_fence.end_run(state)
print('ended, root gone', not os.path.exists(state.run_root), flush=True)
"""


def _run_start_probe(tmp_path, mode, parent):
    script = tmp_path / 'start_run_probe.py'
    script.write_text(START_RUN_PROBE)
    env = dict(os.environ, TMPDIR=str(parent))
    return subprocess.run([PYTHON, '-B', '-I', str(script), CHECKOUT_DIR, mode, str(parent)],
                          env=env, capture_output=True, text=True, timeout=60)


def test_start_run_removes_leftover_with_unreadable_folder(tmp_path):
    parent = tmp_path / 'fake-tmp-parent'
    leftover = parent / (home_fence.RUN_ROOT_PREFIX + '4242-leftover')
    sealed = leftover / 'tmp' / 'pytest-of-user' / 'sealed'
    (sealed / 'inner').mkdir(parents=True)
    (sealed / 'inner' / 'file').write_text('left')
    (leftover / home_fence.LOCK_FILE_NAME).write_text('')
    sealed.chmod(0)
    result = _run_start_probe(tmp_path, 'plain', parent)
    assert result.returncode == 0, result
    assert 'Traceback' not in result.stderr, result.stderr
    assert f"'{leftover}'" in result.stdout and 'ended, root gone True' in result.stdout, result
    assert not os.path.lexists(leftover)
    assert os.listdir(parent) == []


def test_sweep_between_lock_creation_and_locking_keeps_root(tmp_path):
    """Another run sweeps at the instant this run locks its lock file: it sees no 'run.lock'
    yet (a fresh root, kept) and the starting run keeps its root."""
    parent = tmp_path / 'fake-tmp-parent'
    parent.mkdir()
    result = _run_start_probe(tmp_path, 'sweep-at-lock', parent)
    assert result.returncode == 0, result
    assert 'swept []' in result.stdout and ' kept True ' in result.stdout, result
    assert 'ended, root gone True' in result.stdout, result


def test_start_run_refuses_to_go_on_without_its_lock(tmp_path):
    parent = tmp_path / 'fake-tmp-parent'
    parent.mkdir()
    result = _run_start_probe(tmp_path, 'lock-refused', parent)
    assert result.returncode == 3, result
    assert 'start_run raised: test fence: could not hold the lock' in result.stdout, result


INTERRUPTED_TEST = """
import os, sys, time, signal
# What importing 'setup_toshy.py' does: Ctrl+C becomes a SystemExit.
signal.signal(signal.SIGINT, lambda signum, frame: sys.exit(1))
def test_waits_for_interrupt():
    print('FENCE_PROBE_HOME=' + os.environ['HOME'], flush=True)
    time.sleep(60)
"""


def test_interrupted_pytest_run_removes_its_root(tmp_path):
    """A pytest session with the fence loaded as a plugin, stopped with SIGINT (Ctrl+C) after
    a test module replaced the SIGINT handler the way 'setup_toshy.py' does. The child run
    protects this run's temporary folder, so it reports its root on its output."""
    test_file = tmp_path / 'interrupted_probe.py'
    test_file.write_text(INTERRUPTED_TEST)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    child = subprocess.Popen([PYTHON, '-m', 'pytest', '-q', '-s', '-p', 'no:cacheprovider',
                              '-p', 'tests.conftest', '--rootdir', str(tmp_path), str(test_file)],
                             cwd=CHECKOUT_DIR, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    try:
        seen_lines = []
        child_home = None
        while child_home is None:
            line = child.stdout.readline()
            assert line, 'the child run ended before its test started: ' + ''.join(seen_lines)
            seen_lines.append(line)
            if 'FENCE_PROBE_HOME=' in line:
                child_home = line.split('FENCE_PROBE_HOME=', 1)[1].strip()
        child_root = os.path.dirname(child_home)
        assert os.path.basename(child_root).startswith(home_fence.RUN_ROOT_PREFIX), child_home
        assert os.path.isdir(child_root)
        child.send_signal(signal.SIGINT)
        output, _unused = child.communicate(timeout=60)
        assert 'KeyboardInterrupt' in output, output
        assert not os.path.exists(child_root), output
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=20)

# End of file #
