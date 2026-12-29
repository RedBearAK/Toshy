#!/usr/bin/env python3
"""
tests/conftest.py

The test fence: every test run under pytest is kept away from the developer's real home
folder and real desktop session, without the test opting in. A test that reaches out fails
with a message that starts with 'test fence:' and names what it tried.

What the fence does (the mechanics are in 'tests/home_fence.py'):

  - The run root. When this file is imported (before pytest imports any test module, so
    module globals computed at import, such as 'home_dir' in 'setup_toshy.py', see it), a
    folder 'toshy-test-run-<pid>-<random>' is made in the temporary folder the run started
    with. HOME, XDG_CONFIG_HOME, XDG_DATA_HOME, XDG_CACHE_HOME, XDG_STATE_HOME,
    XDG_RUNTIME_DIR and TMPDIR point inside it ('home/', 'runtime/', 'tmp/'), and so do
    tempfile.gettempdir() and pytest's 'tmp_path'. Two runs never share a root. The root is
    removed at the end of the session (also after Ctrl+C); folders a test left unreadable or
    read-only inside it are opened for that, nothing outside the root is changed, and a root
    that still cannot be removed is named in one line. A killed run leaves its root behind;
    the next run removes such a root once its 'run.lock' is free, which it is only when the
    run that made it has ended. A run locks its lock file under a temporary name and only
    then renames it to 'run.lock', holding it for its life, and does not start without it; a
    root without 'run.lock' is removed only when it is more than an hour old.
    '--basetemp' under the real home or a shared temporary folder is refused; left unset,
    'tmp_path' stays in the run root.
  - The session. DBUS_SESSION_BUS_ADDRESS and DBUS_SYSTEM_BUS_ADDRESS name sockets that do
    not exist, and DISPLAY, WAYLAND_DISPLAY, SSH_AUTH_SOCK, SUDO_ASKPASS, XDG_CURRENT_DESKTOP,
    KDE_SESSION_VERSION and the other variables in home_fence.SESSION_VARS are removed.
  - The process list. The lookups of 'env_context' (which window manager, tray or keymapper
    runs) read a '/proc' that shows only the test process. A child process that a test starts
    still sees the real one.
  - The PATH guard. A folder 'guard-bin/' is first on PATH, with a refusing stand-in for each
    tool in home_fence.GUARDED_TOOLS ('sudo', 'systemctl', 'gsettings', 'kwriteconfig6',
    'pkill', 'dracut', 'pip', the package managers, ...). A stand-in prints "test fence: a
    test tried to run the real '<tool>'", exits 97 and logs the call, and the test fails.
    Importing 'setup_toshy.py' replaces PATH, so the guard is put first again before each test.
  - Ctrl+C. Importing 'setup_toshy.py' also replaces the SIGINT and SIGTERM handlers, so that
    Ctrl+C failed one test and the run went on; pytest's own handlers are put back.
  - The in-process guard. An audit hook refuses, before it happens, a write, removal, rename,
    link or mode change under the real home, the real runtime folder or the shared temporary
    folders (outside the checkout, the test venv and the run root), a connect to a unix
    socket outside the run root, the start of a guarded tool found outside the run root, and
    a command whose arguments or HOME name a path there. The words of an 'sh -c' string and
    of an os.system() line are checked the same way, and a guarded tool named there by
    absolute path is refused too. The refused call raises home_fence.FenceViolation, and the
    test fails even when the code under test catches it.
  - Refusals outside a test. A refused call or a stand-in run while the test modules are
    imported, or in a fixture of module or session scope, fails no single test: the run
    names it at the end of collection or of the session, and the run fails.
  - The after-test check. Before the session, the Toshy paths of the REAL home are recorded
    (names, sizes, modification times, link targets of '~/.config/autostart', the top of
    '~/.config/toshy', 'toshy*' entries in '~/.local/bin', '~/.config/systemd/user' and
    '~/.local/share/applications', and others in home_fence.SNAPSHOT_FOLDERS). After each test
    they are compared, and a difference fails the test and names the path. This catches what
    a child process did, which the in-process guard does not see.
  - The environment check. After each test, the fence variables above must hold the fence's
    values again, and no session variable may be set; before each test, the module globals of
    the checkout's modules must not hold a protected path. A test that changes one and does
    not put it back fails.
  - The bytecode check. In a run started with PYTHONDONTWRITEBYTECODE=1 (or '-B'), the
    '__pycache__' folders and '.pyc' files under the checkout's 'tests/', 'app/toshy_common/',
    'app/scripts/', 'app/default-toshy-config/' and its top '__pycache__' are listed at the start and
    again at the end of the session; any new one fails the run and is named. A child started
    with '-I' ignores PYTHONDONTWRITEBYTECODE, so a test that starts one gives it '-B' too, or
    an import tree in its own scratch folder.

How a test brings its own:

  - A stand-in for a guarded tool: put it in a folder of the test's own (under 'tmp_path' or
    tempfile.mkdtemp()) and put that folder ahead of the guard on PATH, or give PATH outright
    in the child's environment, as the tests already do.
  - A home: point HOME (and the XDG variables it uses) at a folder of its own, with
    monkeypatch or in the child's environment, and put it back afterwards. Its paths are
    inside the run root, so the guards allow them.
  - A session variable (DISPLAY, XDG_CURRENT_DESKTOP, ...): set it for the test and remove it
    again (monkeypatch.setenv does both).

The fence applies to runs under pytest. A test file run as a script ('python tests/test_x.py')
does not load this file and runs without it.
"""
__version__ = '20261223'

import os
import inspect
import sys
import atexit
import pytest
import signal
import tempfile

CHECKOUT_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if CHECKOUT_DIR not in sys.path:
    sys.path.insert(0, CHECKOUT_DIR)

from tests import home_fence        # noqa: E402

FENCE_STATE = home_fence.start_run(CHECKOUT_DIR)
atexit.register(home_fence.end_run, FENCE_STATE)
SNAPSHOT_STATE = {'before': home_fence.take_snapshot(FENCE_STATE.real_home)}
# Bytecode already in the checkout when the run started (a developer's own) is left out of
# the bytecode check; the check runs only when this process writes no bytecode itself.
BYTECODE_BEFORE = (home_fence.bytecode_listing(CHECKOUT_DIR)
                   if sys.flags.dont_write_bytecode else None)
REPORTED_GLOBALS = set()
# How far the refused calls and the guard log have been looked at, and what was found outside
# a test (at import, in a fixture of wider scope); the session fails for the latter.
FENCE_LEDGER = {'violations_seen': 0, 'log_seen': 0}
OUTSIDE_TEST_LINES = []
# Importing 'setup_toshy.py' installs its own SIGINT and SIGTERM handlers, which turn Ctrl+C
# into a SystemExit that pytest reports as one failed test and then carries on. The handlers
# pytest started with are put back after each test module is imported and before each test,
# so Ctrl+C stops the run and the run root is removed.
STARTING_HANDLERS = {signum: signal.getsignal(signum) for signum in (signal.SIGINT,
                                                                     signal.SIGTERM)}


def _fence_env_drift() -> 'list[str]':
    """Fence variables that do not hold the fence's value, and session variables that are
    set, each put right again. One line for each."""
    lines = []
    for name, value in FENCE_STATE.fence_env.items():
        current = os.environ.get(name)
        if current != value:
            lines.append(f"{name}='{current}' (the fence's value is '{value}')")
            os.environ[name] = value
    for name in home_fence.SESSION_VARS:
        if name in os.environ:
            lines.append(f"{name}='{os.environ.pop(name)}' (the fence removes it)")
    if tempfile.tempdir != FENCE_STATE.tmp_dir:
        lines.append(f"tempfile.tempdir='{tempfile.tempdir}' (the fence's value is "
                     f"'{FENCE_STATE.tmp_dir}')")
        tempfile.tempdir = FENCE_STATE.tmp_dir
    return lines


def _guard_path_first() -> None:
    os.environ['PATH'] = home_fence.guarded_path(os.environ.get('PATH', os.defpath),
                                                 FENCE_STATE.guard_dir)


def _starting_handlers_back() -> None:
    for signum, handler in STARTING_HANDLERS.items():
        if handler is not None and signal.getsignal(signum) is not handler:
            signal.signal(signum, handler)


def _new_real_globals() -> 'list[str]':
    found = home_fence.real_path_globals(FENCE_STATE.fence, CHECKOUT_DIR)
    new_found = [line for line in found if line not in REPORTED_GLOBALS]
    REPORTED_GLOBALS.update(new_found)
    return new_found


def _guard_log_size() -> 'int':
    try:
        return os.path.getsize(FENCE_STATE.violation_log)
    except OSError:
        return 0


def _unattributed_since_last_look() -> 'list[str]':
    """Refused calls and guard stand-in runs since the last look that no test has reported
    (an import during collection, a fixture of module or session scope, a hook): one line
    each, and the look moves on."""
    violations = FENCE_STATE.fence.violations
    seen_count = min(FENCE_LEDGER['violations_seen'], len(violations))
    log_offset = min(FENCE_LEDGER['log_seen'], _guard_log_size())
    lines = list(violations[seen_count:]) + _guard_log_since(log_offset)
    _ledger_up_to_date()
    return lines


def _ledger_up_to_date() -> None:
    FENCE_LEDGER['violations_seen'] = len(FENCE_STATE.fence.violations)
    FENCE_LEDGER['log_seen'] = _guard_log_size()


def _guard_log_since(offset: 'int') -> 'list[str]':
    try:
        with open(FENCE_STATE.violation_log, 'rb') as log_file:
            log_file.seek(offset)
            text = log_file.read().decode('utf-8', 'replace')
    except OSError:
        return []
    return [f"a test ran the guard's stand-in for the real tool: '{line}'"
            for line in text.splitlines() if line]


@pytest.fixture(scope='session')
def own_process_list(tmp_path_factory):
    """A '/proc' that lists no process but this one."""
    proc_root = tmp_path_factory.mktemp('own-process-list')
    os.symlink(f'/proc/{os.getpid()}', proc_root / str(os.getpid()))
    return str(proc_root)


@pytest.fixture(autouse=True)
def process_list_fence(own_process_list, monkeypatch):
    """Code under test finds no program that happens to run on this machine, such as a real
    keymapper or the stand-in of another test run. A test that needs processes sets a
    PROC_ROOT of its own."""
    for name in ('toshy_common.env_context', 'app.toshy_common.env_context'):
        if getattr(sys.modules.get(name), 'PROC_ROOT', None) == '/proc':
            monkeypatch.setattr(sys.modules[name], 'PROC_ROOT', own_process_list)


@pytest.fixture(autouse=True)
def home_fence_check():
    """Before each test: the fence's environment and the guard first on PATH. After it: no
    refused call, no change to the real Toshy paths, the environment as the fence left it."""
    fence = FENCE_STATE.fence
    before_lines = _fence_env_drift()
    _guard_path_first()
    _starting_handlers_back()
    before_lines += [f'a module global holds a protected path: {line}'
                     for line in _new_real_globals()]
    if before_lines:
        pytest.fail('test fence: found before this test (left by a module import or an '
                    'earlier test):\n  ' + '\n  '.join(before_lines), pytrace=False)
    OUTSIDE_TEST_LINES.extend(_unattributed_since_last_look())
    log_offset = _guard_log_size()
    refused_count = len(fence.violations)
    yield
    after_lines = list(fence.violations[refused_count:])
    after_lines += _guard_log_since(log_offset)
    _ledger_up_to_date()
    snapshot_after = home_fence.take_snapshot(FENCE_STATE.real_home)
    changes = home_fence.snapshot_changes(SNAPSHOT_STATE['before'], snapshot_after)
    if changes:
        SNAPSHOT_STATE['before'] = snapshot_after
        after_lines += [f'a real path changed during this test: {line}' for line in changes]
    after_lines += [f'left changed by this test: {line}' for line in _fence_env_drift()]
    after_lines += [f'a module global holds a protected path: {line}'
                    for line in _new_real_globals()]
    if after_lines:
        pytest.fail('test fence:\n  ' + '\n  '.join(after_lines), pytrace=False)


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    """Many test files also run as plain scripts, where a test answers True or False. pytest
    itself only warns about a returned value, so a False would count as passed."""
    if inspect.iscoroutinefunction(pyfuncitem.obj) or inspect.isasyncgenfunction(pyfuncitem.obj):
        return None         # pytest's own caller refuses these
    argnames = pyfuncitem._fixtureinfo.argnames
    result = pyfuncitem.obj(**{name: pyfuncitem.funcargs[name] for name in argnames})
    if result is False:
        pytest.fail('the test returned False (see its [FAIL] lines)', pytrace=False)
    return True


def pytest_collectreport(report):
    """Test modules are imported during collection, and importing 'setup_toshy.py' replaces
    PATH and the signal handlers: after each module, the guard goes first on PATH again and
    the handlers go back."""
    _guard_path_first()
    _starting_handlers_back()


def _write_lines(session, heading: 'str', lines: 'list[str]') -> None:
    reporter = session.config.pluginmanager.get_plugin('terminalreporter')
    for text in [heading] + [f'  {line}' for line in lines]:
        if reporter is not None:
            reporter.write_line(text)
        else:
            print(text, file=sys.stderr)


def _fail_session(session) -> None:
    if session.exitstatus in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_collection_finish(session):
    """Refused calls and guard stand-in runs while the test modules were imported: no test
    reports them, so they are named here and the session fails at its end."""
    lines = _unattributed_since_last_look()
    if lines:
        OUTSIDE_TEST_LINES.extend(lines)
        _write_lines(session, 'test fence: refused while the test modules were imported:',
                     lines)


def pytest_sessionfinish(session, exitstatus):
    """Compare the real Toshy paths once more for the whole session (collection included),
    and fail the session for refused calls and guard stand-in runs that no test reported."""
    changes = home_fence.snapshot_changes(SNAPSHOT_STATE['before'],
                                          home_fence.take_snapshot(FENCE_STATE.real_home))
    if changes:
        _write_lines(session, 'test fence: a real path changed outside a test:', changes)
        _fail_session(session)
    if BYTECODE_BEFORE is not None:
        new_bytecode = sorted(home_fence.bytecode_listing(CHECKOUT_DIR) - BYTECODE_BEFORE)
        if new_bytecode:
            _write_lines(session, "test fence: bytecode appeared in the checkout during the run "
                         "(a child started with '-I' needs '-B' too):",
                         [f"'{path}'" for path in new_bytecode])
            _fail_session(session)
    OUTSIDE_TEST_LINES.extend(_unattributed_since_last_look())
    if OUTSIDE_TEST_LINES:
        _write_lines(session, 'test fence: refused outside a test (at import, or in a fixture '
                     'of module or session scope), so the run fails:', OUTSIDE_TEST_LINES)
        _fail_session(session)
    if FENCE_STATE.swept_roots:
        _write_lines(session, 'test fence: removed the roots of earlier runs:',
                     [f"'{path}'" for path in FENCE_STATE.swept_roots])


def pytest_unconfigure(config):
    home_fence.end_run(FENCE_STATE)

# End of file #
