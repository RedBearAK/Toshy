#!/usr/bin/env python3
"""
tests/test_gamescope_service_scripts.py

Runs the real scripts that keep Toshy out of gamescope sessions ("Game Mode") and start it in
the next desktop session, with stand-in 'loginctl' and 'systemctl' programs
(tests/gamescope_standins.py) answering from session facts recorded in a SteamOS guest:

  - 'scripts/tshysvc-session-check', the units' start condition: exit 1 (skip) in a gamescope
    session, with no display session on a system with gamescope sessions, and in a desktop
    session whose environment still names gamescope; exit 0 in a desktop session. A refusal
    leaves the marker file (mode 600, the time). When the runtime helper fails (a stand-in
    that says why, the real one with no Python, no helper file): exit 0 with no marker, the
    helper's message and one line of its own, traces or not. When the check runs but fails (a
    crashing interpreter, the time limit's status): exit 1 on a system with gamescope session
    or unit files, exit 0 without them. On machines without any gamescope trace (KDE, GNOME, X11 Xfce, a TTY, no
    desktop variables) it exits 0 without starting Python or asking logind. Decoy modules in
    the folder it was started from are not imported.
  - 'scripts/toshy-login-kickstart.sh': only with the refusal marker (a regular file, not a
    link) and the session monitor running, starts the D-Bus and config services when the
    config service is inactive or failed with status 78 (after 'reset-failed'), leaves one
    failed otherwise alone, removes the marker and says so once (also when the config service
    runs already). Without the marker it does only what the old login entry did, also with
    the config service inactive or failed with 78. Restarts everything when the monitor is not
    running; does nothing when the monitor is not enabled; ends within its time limits when
    'systemctl' hangs.
  - 'scripts/tshysvc-sessmon' over a sequence of sessions (a stand-in 'sleep' advances the
    stand-ins at each 2-second sleep and stops the monitor after the last): Desktop to Game
    Mode stops the services at the change and leaves the refusal marker; Game Mode to Desktop stops nothing; a failed read
    in a session already judged stops nothing; a read failing at the change is asked again
    and stops when it answers; a failing runtime helper is no answer and stops nothing; another user taking the seat, as before.
  - 'toshy-services-start' and 'toshy-services-restart' say that the config service did not
    start in a gamescope session, and nothing more in a desktop session.
  - Every unit that must not run in Game Mode carries the start condition.

Each run gets its own scratch HOME, XDG_RUNTIME_DIR, XDG_DATA_DIRS and PATH (only stand-ins
and named system tools), so nothing reaches the real session or user manager.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261224'

import os
import sys
import json
import stat
import time
import shutil
import tempfile
import subprocess

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.abspath(os.path.join(TESTS_DIR, '..'))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gamescope_standins as standins      # noqa: E402

SCRIPTS_DIR = os.path.join(REPO_DIR, 'scripts')
BIN_DIR = os.path.join(SCRIPTS_DIR, 'bin')
UNITS_DIR = os.path.join(REPO_DIR, 'systemd-user-service-units')
SESSION_CHECK = os.path.join(SCRIPTS_DIR, 'tshysvc-session-check')
KICKSTART = os.path.join(SCRIPTS_DIR, 'toshy-login-kickstart.sh')
SESSMON_SCRIPT = os.path.join(SCRIPTS_DIR, 'tshysvc-sessmon')
SYSTEM_TOOLS = ('timeout', 'grep', 'head', 'cut', 'cat', 'touch', 'dirname', 'mkdir', 'rm',
                'date', 'tr', 'bash')
MARKER_NAME = 'toshy-gamescope-refusal'
# The system folders the session check looks in, besides XDG_DATA_DIRS and HOME.
SYSTEM_TRACE_GLOBS = ('/usr/local/share/wayland-sessions/gamescope*.desktop',
                      '/usr/share/wayland-sessions/gamescope*.desktop',
                      '/usr/local/share/xsessions/gamescope*.desktop',
                      '/usr/share/xsessions/gamescope*.desktop',
                      '/etc/systemd/user/gamescope-session*',
                      '/usr/local/share/systemd/user/gamescope-session*',
                      '/usr/share/systemd/user/gamescope-session*',
                      '/usr/local/lib/systemd/user/gamescope-session*',
                      '/usr/lib/systemd/user/gamescope-session*',
                      '/lib/systemd/user/gamescope-session*')

SLEEP_STANDIN = '''#!/bin/sh
here="$(dirname "$0")"
if [ "$1" = "2" ]; then
    tick=$(cat "$here/tick" 2>/dev/null || echo 0)
    tick=$((tick + 1))
    echo "$tick" > "$here/tick"
    if [ "$tick" -ge "$(cat "$here/ticks")" ]; then
        kill -TERM "$PPID"
    fi
fi
exit 0
'''


def _write_program(program_path, program_text):
    with open(program_path, 'w', encoding='utf-8') as program_file:
        program_file.write(program_text)
    os.chmod(program_path, 0o755)


def _system_has_traces():
    """True when this machine itself has gamescope session or unit files (the fast-path
    cases cannot be shown here then)."""
    import glob
    return any(glob.glob(pattern) for pattern in SYSTEM_TRACE_GLOBS)


class _ScriptHome:
    """A scratch HOME with the real runtime helper, a runtime whose 'python' logs its calls
    and runs this interpreter, 'toshy_common' linked from the checkout, logging stand-ins in
    '~/.local/bin', and a 'tools' folder (with '~/.local/bin', the only PATH) holding the
    stand-in 'loginctl', 'systemctl', 'sleep', 'whoami', 'ps' and links to SYSTEM_TOOLS."""

    def __init__(self, world, config=None, session_files=None, unit_files=(),
                 python_text=None, with_runtime=True, runtime_text=None, with_python=True):
        self.root = tempfile.mkdtemp(prefix='toshy-gamescope-scripts-')
        self.home = os.path.join(self.root, 'home')
        self.config_dir = os.path.join(self.home, '.config', 'toshy')
        self.local_bin = os.path.join(self.home, '.local', 'bin')
        self.runtime_dir = os.path.join(self.root, 'runtime')
        self.tools = os.path.join(self.root, 'tools')
        self.share = os.path.join(self.root, 'share')
        self.log_dir = os.path.join(self.root, 'log')
        for folder in (os.path.join(self.config_dir, 'scripts'),
                       os.path.join(self.config_dir, '.venv', 'bin'), self.local_bin,
                       self.runtime_dir, self.tools, self.share, self.log_dir):
            os.makedirs(folder, exist_ok=True)
        os.chmod(self.runtime_dir, 0o700)
        helper_path = os.path.join(self.config_dir, 'scripts', 'toshy-runtime-env.sh')
        if runtime_text is not None:
            with open(helper_path, 'w', encoding='utf-8') as helper_file:
                helper_file.write(runtime_text)
        elif with_runtime:
            shutil.copy(os.path.join(SCRIPTS_DIR, 'toshy-runtime-env.sh'), helper_path)
        shutil.copy(SESSION_CHECK, os.path.join(self.config_dir, 'scripts',
                                                'tshysvc-session-check'))
        if python_text is None:
            python_text = (f'#!/bin/sh\necho "python $*" >> "{self.log_dir}/python.log"\n'
                           f'exec \'{sys.executable}\' "$@"\n')
        if with_python:
            _write_program(os.path.join(self.config_dir, '.venv', 'bin', 'python'),
                           python_text)
        os.symlink(os.path.join(REPO_DIR, 'toshy_common'),
                   os.path.join(self.config_dir, 'toshy_common'))
        for marker in ('toshy-service-config.start', 'toshy-service-sessmon.start'):
            open(os.path.join(self.runtime_dir, marker), 'w').close()
        standins.write_standins(self.tools, world, config)
        _write_program(os.path.join(self.tools, 'sleep'), SLEEP_STANDIN)
        with open(os.path.join(self.tools, 'ticks'), 'w', encoding='utf-8') as ticks_file:
            ticks_file.write('1000000')
        _write_program(os.path.join(self.tools, 'whoami'), '#!/bin/sh\necho toshytester\n')
        _write_program(os.path.join(self.tools, 'ps'), '#!/bin/sh\necho systemd\n')
        for tool_name in SYSTEM_TOOLS:
            tool_path = shutil.which(tool_name, path='/usr/bin:/bin')
            assert tool_path, tool_name
            os.symlink(tool_path, os.path.join(self.tools, tool_name))
        logged = ['xwaykeyz', 'pkill', 'xhost', 'toshy-services-stop', 'toshy-services-restart',
                  'toshy-kwin-dbus-service', 'toshy-cosmic-dbus-service',
                  'toshy-polo-dbus-service', 'toshy-wlroots-dbus-service']
        for prog_name in logged:
            _write_program(os.path.join(self.local_bin, prog_name),
                           f'#!/bin/sh\necho "{prog_name} $*" >> "{self.log_dir}/programs.log"\n'
                           'exit 0\n')
        standins.write_session_files(self.share, session_files or {})
        for unit_name in unit_files:
            unit_path = os.path.join(self.share, 'systemd', 'user', unit_name)
            os.makedirs(os.path.dirname(unit_path), exist_ok=True)
            open(unit_path, 'w').close()

    def env(self, session_env):
        child_env = {'HOME': self.home, 'USER': 'toshytester',
                     'PATH': f'{self.tools}:{self.local_bin}',
                     'XDG_RUNTIME_DIR': self.runtime_dir, 'XDG_DATA_DIRS': self.share,
                     'PYTHONDONTWRITEBYTECODE': '1'}
        child_env.update(session_env)
        return child_env

    def run(self, script_path, session_env, cwd=None, timeout=60):
        started = time.monotonic()
        proc = subprocess.run(['/bin/bash', script_path], cwd=cwd or self.root,
                              env=self.env(session_env), capture_output=True, text=True,
                              timeout=timeout)
        return proc.returncode, proc.stdout + proc.stderr, time.monotonic() - started

    def read_log(self, log_name):
        log_path = os.path.join(self.log_dir, log_name)
        return open(log_path, encoding='utf-8').read() if os.path.exists(log_path) else ''

    def marker_path(self):
        return os.path.join(self.runtime_dir, MARKER_NAME)

    def write_marker(self, marker_text='1766400000\n'):
        with open(self.marker_path(), 'w', encoding='utf-8') as marker_file:
            marker_file.write(marker_text)

    def calls(self, prog=None):
        return [call for call in standins.read_calls(self.tools)
                if prog is None or call['prog'] == prog]

    def state_changes(self):
        """[(tick, 'verb unit')] of the state-changing 'systemctl' calls, in order. '--no-block'
        (the session monitor's restarts do not wait behind the session environment gate) is
        left out of the words, like '--user'."""
        changes = []
        for call in self.calls('systemctl'):
            words = [word for word in call['args'] if word not in ('--user', '--no-block')]
            if words[:1] in (['stop'], ['start'], ['restart'], ['reset-failed']):
                changes.append((call['tick'], ' '.join(words)))
        return changes

    def config_state(self):
        with open(os.path.join(self.tools, 'config.json'), encoding='utf-8') as config_file:
            return json.load(config_file)

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


def _game_world(**changes):
    # switch-2-gamemode-12s.txt
    world = standins.guest_world('84', 'gamescope', [['gamescope-session.service', 'activating']],
                                 standins.GAME_ENV)
    world.update(changes)
    return world


def _desktop_world(env=None, **changes):
    # switch-5-back-to-desktop-45s.txt
    world = standins.guest_world('118', 'KDE', [], env or standins.PLASMA_ENV)
    world.update(changes)
    return world


def _ordinary_world(desktop='KDE', session_type='wayland'):
    return {'display': '3', 'sessions': {'3': standins.seat_session(desktop, session_type)},
            'units': [], 'env': {}, 'unit_files': []}


GNOME_ENV = {'XDG_CURRENT_DESKTOP': 'GNOME', 'XDG_SESSION_DESKTOP': 'gnome',
             'DESKTOP_SESSION': 'gnome', 'XDG_SESSION_TYPE': 'wayland'}
XFCE_ENV = {'XDG_CURRENT_DESKTOP': 'XFCE', 'XDG_SESSION_DESKTOP': 'xfce',
            'DESKTOP_SESSION': 'xfce', 'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'}
PLASMA_X11_ENV = {'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':1'}


# The session check (the units' start condition).

def test_session_check_verdicts():
    """Skip (exit 1, marker) in Game Mode, with no display session on a system with gamescope
    sessions, and in a desktop session with the gamescope environment; start (exit 0, no
    marker) in a desktop session."""
    chimera_world = _ordinary_world('gamescope-session-steam', 'x11')
    cases = [
        # (label, world, environment, session files, unit files, status, words)
        ('Game Mode', _game_world(), standins.GAME_ENV, standins.STEAMOS_SESSION_FILES, (),
         1, "session '84' is a gamescope session"),
        ('no display session', standins.guest_world('', '', [], standins.PLASMA_ENV),
         standins.PLASMA_ENV, standins.STEAMOS_SESSION_FILES, (), 1,
         'gamescope sessions installed'),
        ('stale environment', _desktop_world(), standins.GAME_ENV,
         standins.STEAMOS_SESSION_FILES, (), 1, "still names desktop 'gamescope'"),
        ('LightDM name, unit file only', chimera_world, {'XDG_SESSION_TYPE': 'x11'}, {},
         ('gamescope-session-plus@.service',), 1, "(desktop 'gamescope-session-steam')"),
        ('Desktop Mode', _desktop_world(), standins.PLASMA_ENV, standins.STEAMOS_SESSION_FILES,
         (), 0, "session '118' is a desktop session"),
        ('Desktop Mode, X11', _desktop_world(), PLASMA_X11_ENV, standins.STEAMOS_SESSION_FILES,
         ('gamescope-session.target',), 0, "desktop 'KDE'"),
    ]
    for label, world, session_env, session_files, unit_files, expected, words in cases:
        home = _ScriptHome(world, session_files=session_files, unit_files=unit_files)
        try:
            status, output, _ = home.run(SESSION_CHECK, session_env)
            assert status == expected, (label, status, output)
            assert words in output, (label, output)
            has_marker = os.path.exists(home.marker_path())
            assert has_marker is (expected == 1), (label, has_marker)
            if expected == 1:
                assert 'Toshy starts at the next login to a desktop session' in output, output
                mode = stat.S_IMODE(os.stat(home.marker_path()).st_mode)
                assert mode == 0o600, (label, oct(mode))
                marker_text = open(home.marker_path(), encoding='utf-8').read().strip()
                assert marker_text.isdigit() and abs(int(marker_text) - time.time()) < 120, \
                    (label, marker_text)
            assert 'python -m toshy_common.gamescope_session check-start' in \
                home.read_log('python.log'), (label, home.read_log('python.log'))
        finally:
            home.close()
    return True


# A runtime helper that fails the way the other runtime checks do: a message, then status 1.
FAILING_HELPER = """# stand-in runtime helper
echo "Toshy runtime error: the Python at '/opt/toshy-runtime/bin/python' does not start." >&2
echo "  Run 'toshy-reinstall' to repair the runtime." >&2
return 1
"""


def test_session_check_without_runtime():
    """The runtime helper fails (a stand-in that says why and returns 1, the real helper with
    no Python, a missing helper file): no verdict on the session, with or without gamescope
    traces. Exit 0, no marker, the helper's own message and one line saying the service will
    report it. 'toshy-services-restart' then prints no gamescope line."""
    cases = [
        # (label, helper text, with helper, with python, session files, unit files, env)
        ('stand-in helper fails, session files', FAILING_HELPER, True, True,
         standins.STEAMOS_SESSION_FILES, (), standins.GAME_ENV),
        ('stand-in helper fails, no traces', FAILING_HELPER, True, True, {}, (),
         {'DESKTOP_SESSION': 'gamescope-wayland'}),
        ('real helper, no Python, unit file', None, True, False, {},
         ('gamescope-session-plus@.service',), standins.PLASMA_ENV),
        ('no helper file, session files', None, False, True,
         standins.STEAMOS_SESSION_FILES, ('gamescope-session.target',), standins.GAME_ENV),
    ]
    for label, helper_text, with_helper, with_python, session_files, unit_files, \
            session_env in cases:
        home = _ScriptHome(_game_world(), session_files=session_files, unit_files=unit_files,
                           runtime_text=helper_text, with_runtime=with_helper,
                           with_python=with_python)
        try:
            status, output, elapsed = home.run(SESSION_CHECK, session_env)
            assert status == 0, (label, status, output)
            assert not os.path.exists(home.marker_path()), label
            assert ("cannot check for a gamescope session without Toshy's Python runtime; "
                    "leaving the start to the service") in ' '.join(output.split()), \
                (label, output)
            assert 'this system has gamescope sessions' not in output, (label, output)
            assert home.read_log('python.log') == '', (label, home.read_log('python.log'))
            if helper_text is not None:
                assert "does not start." in output and "toshy-reinstall" in output, output
            elif with_helper:
                assert 'no usable Python runtime found' in output, (label, output)
            else:
                assert 'toshy-runtime-env.sh' in output, (label, output)
            assert elapsed < 20, (label, elapsed)
            restart_status, restart_output, _ = home.run(
                os.path.join(BIN_DIR, 'toshy-services-restart.sh'), session_env)
            assert restart_status == 0, (label, restart_output)
            assert 'looks like a gamescope session' not in restart_output, (label,
                                                                            restart_output)
        finally:
            home.close()
    return True


def test_session_check_could_not_run():
    """The runtime helper works but the check does not: the interpreter crashes, or ends as
    the time limit ends it (status 124). Skip, with the marker, when the system has gamescope
    session or unit files; start when it has none."""
    crashing = '#!/bin/sh\nkill -9 $$\n'
    timed_out = '#!/bin/sh\necho "python $*" >&2\nexit 124\n'
    cases = [
        # (label, python text, session files, unit files, environment, status)
        ('time limit, session files', timed_out, standins.STEAMOS_SESSION_FILES, (),
         standins.PLASMA_ENV, 1),
        ('crash, unit file', crashing, {}, ('gamescope-session.service',),
         standins.GAME_ENV, 1),
        ('crash, no traces, gamescope environment', crashing, {}, (), standins.GAME_ENV, 0),
        ('time limit, no traces, Steam session name', timed_out, {}, (),
         {'DESKTOP_SESSION': 'gamescope-wayland'}, 0),
    ]
    for label, python_text, session_files, unit_files, session_env, expected in cases:
        home = _ScriptHome(_desktop_world(), session_files=session_files, unit_files=unit_files,
                           python_text=python_text)
        try:
            status, output, elapsed = home.run(SESSION_CHECK, session_env)
            assert status == expected, (label, status, output)
            assert 'the check could not run' in output, (label, output)
            assert 'without Toshy' not in output, (label, output)
            if expected == 1:
                assert 'this system has gamescope sessions' in output, (label, output)
                assert os.path.exists(home.marker_path()), label
            else:
                assert 'starts as before' in output, (label, output)
                assert not os.path.exists(home.marker_path()), label
            assert elapsed < 20, (label, elapsed)
        finally:
            home.close()
    return True


def test_session_check_fast_path():
    """No gamescope session or unit file anywhere and no environment naming gamescope: exit
    0, silent, without starting Python or asking logind or systemd, in KDE, GNOME, X11 Xfce,
    TTY and bare environments."""
    if _system_has_traces():
        print('NOTE: this machine has gamescope session files; fast path not checked here')
        return True
    cases = [
        ('KDE Wayland', _ordinary_world(), {'XDG_CURRENT_DESKTOP': 'KDE',
                                            'XDG_SESSION_TYPE': 'wayland'}),
        ('GNOME', _ordinary_world('GNOME'), GNOME_ENV),
        ('X11 Xfce', _ordinary_world('XFCE', 'x11'), XFCE_ENV),
        ('TTY session', _ordinary_world('', 'tty'), {'XDG_SESSION_TYPE': 'tty'}),
        ('nothing set', {'display': '', 'sessions': {}}, {}),
        ('Plasma files only, long XDG_DATA_DIRS', _ordinary_world(),
         {'XDG_CURRENT_DESKTOP': 'KDE:Plasma',
          'XDG_DATA_DIRS': ':'.join(f'/nonexistent/share{index}' for index in range(40))}),
    ]
    for label, world, session_env in cases:
        home = _ScriptHome(world, session_files={'wayland-sessions/plasma.desktop':
                                                 '[Desktop Entry]\nDesktopNames=KDE\n'})
        try:
            status, output, elapsed = home.run(SESSION_CHECK, session_env)
            assert (status, output) == (0, ''), (label, status, output)
            assert home.read_log('python.log') == '', (label, home.read_log('python.log'))
            assert home.calls() == [], (label, home.calls())
            assert not os.path.exists(home.marker_path()), label
            assert elapsed < 5, (label, elapsed)
        finally:
            home.close()
    return True


def test_session_check_ignores_start_folder():
    """Started from a folder of decoy modules, the check still runs (from '/')."""
    home = _ScriptHome(_game_world(), session_files=standins.STEAMOS_SESSION_FILES)
    try:
        decoy_dir = os.path.join(home.root, 'typed here')
        os.makedirs(os.path.join(decoy_dir, 'toshy_common'))
        for decoy_name in ('json.py', 'subprocess.py', 'select.py', 'signal.py',
                           os.path.join('toshy_common', '__init__.py')):
            with open(os.path.join(decoy_dir, decoy_name), 'w', encoding='utf-8') as decoy:
                decoy.write(f"raise SystemExit('decoy {decoy_name} was imported')\n")
        status, output, _ = home.run(SESSION_CHECK, standins.GAME_ENV, cwd=decoy_dir)
        assert status == 1 and 'decoy' not in output, output
        assert "session '84' is a gamescope session" in output, output
    finally:
        home.close()
    return True


def test_units_carry_the_start_condition():
    """Every Toshy unit but the session monitor has the start condition, pointing at the
    script, which is executable; the config unit stops restarts on 78 only."""
    condition = '%h/.config/toshy/scripts/tshysvc-session-check'
    unit_names = sorted(name for name in os.listdir(UNITS_DIR) if name.endswith('.service'))
    assert 'toshy-config.service' in unit_names and len(unit_names) >= 6, unit_names
    for unit_name in unit_names:
        with open(os.path.join(UNITS_DIR, unit_name), encoding='utf-8') as unit_file:
            lines = [line.strip() for line in unit_file]
        conditions = [line.partition('=')[2] for line in lines
                      if line.startswith('ExecCondition=')]
        if unit_name == 'toshy-session-monitor.service':
            assert conditions == [], (unit_name, conditions)
            continue
        assert conditions == [condition], (unit_name, conditions)
        if unit_name == 'toshy-config.service':
            prevent_words = ' '.join(line.partition('=')[2] for line in lines
                                     if line.startswith('RestartPreventExitStatus=')).split()
            assert '78' in prevent_words and '75' not in prevent_words, lines
            assert not any(line.startswith('SuccessExitStatus=') for line in lines), lines
    assert os.access(SESSION_CHECK, os.X_OK), SESSION_CHECK
    assert os.access(KICKSTART, os.X_OK), KICKSTART
    entry_path = os.path.join(REPO_DIR, 'desktop', 'Toshy_Systemd_Service_Kickstart.desktop')
    with open(entry_path, encoding='utf-8') as entry_file:
        exec_lines = [line.strip() for line in entry_file if line.startswith('Exec=')]
    assert exec_lines == ['Exec=/bin/sh -c "~/.config/toshy/scripts/toshy-login-kickstart.sh"'], \
        exec_lines
    return True


# The login kickstart.

def _run_kickstart(world, config, marker='plain'):
    """Run the kickstart; 'marker' is 'plain' (a marker file), 'link' (a link to one) or
    None."""
    home = _ScriptHome(world, config=config)
    try:
        if marker == 'plain':
            home.write_marker()
        elif marker == 'link':
            target_path = os.path.join(home.root, 'elsewhere')
            with open(target_path, 'w', encoding='utf-8') as target_file:
                target_file.write('1766400000\n')
            os.symlink(target_path, home.marker_path())
        status, output, elapsed = home.run(KICKSTART, {}, timeout=90)
        return dict(status=status, output=output, elapsed=elapsed,
                    changes=[change for _, change in home.state_changes()],
                    programs=home.read_log('programs.log'),
                    marker=os.path.lexists(home.marker_path()), config=home.config_state())
    finally:
        home.close()


DBUS_STARTS = ['start toshy-kwin-dbus.service', 'start toshy-cosmic-dbus.service',
               'start toshy-polo-dbus.service', 'start toshy-wlroots-dbus.service']
ALL_STARTS = DBUS_STARTS + ['start toshy-config.service']


def test_kickstart_starts_a_skipped_config():
    """Monitor running and the refusal marker there: config service inactive (skipped in Game
    Mode): the D-Bus services and the config service are started, the marker removed and said
    so once; failed (with 78 or any other status): reset and started first (the kickstart's
    revival of a config left failed before the login), then the same; running already: the
    marker removed with a line that says the config service was already started, nothing
    started. Without the marker (an ordinary machine), or with a link in its place: nothing
    for an inactive one, only the revival for a failed one."""
    desktop = _desktop_world()
    revived = ['reset-failed toshy-config.service', 'start toshy-config.service']
    cases = [
        # (label, config, marker, expected changes, marker removed and said)
        ('inactive after Game Mode', {'state': 'inactive', 'status': '0'}, 'plain',
         ALL_STARTS, True),
        ('failed 78 after Game Mode', {'state': 'failed', 'status': '78'}, 'plain',
         revived + ALL_STARTS, True),
        ('active', {'state': 'active', 'status': '0'}, 'plain', [], True),
        ('activating', {'state': 'activating', 'status': '0'}, 'plain', [], True),
        ('failed 1', {'state': 'failed', 'status': '1'}, 'plain', revived + ALL_STARTS, True),
        ('failed 203', {'state': 'failed', 'status': '203'}, 'plain', revived + ALL_STARTS,
         True),
        ('inactive, no marker', {'state': 'inactive', 'status': '0'}, None, [], False),
        ('failed 78, no marker', {'state': 'failed', 'status': '78'}, None, revived, False),
        ('inactive, marker is a link', {'state': 'inactive', 'status': '0'}, 'link', [], False),
    ]
    for label, config, marker, expected, removed in cases:
        result = _run_kickstart(desktop, config, marker)
        assert result['status'] == 0, (label, result)
        assert result['changes'] == expected, (label, result['changes'], result['output'])
        said = result['output'].count('after a gamescope session kept it from starting')
        assert said == (1 if removed else 0), (label, result['output'])
        revive_line = (f"'toshy-config.service' was left failed before this login (result "
                       f"'exit-code', status '{config['status']}'); resetting it and starting it.")
        assert result['output'].count(revive_line) == (1 if expected[:2] == revived else 0), \
            (label, result['output'])
        if removed:
            assert "(refused at '1766400000')" in result['output'], result['output']
            # Started here, or found running already (the marker is all that goes then).
            already = config['state'] in ('active', 'activating')
            started_line = 'started Toshy for this desktop session after a gamescope'
            running_line = ('the config service was already started in this desktop session '
                            '(by a start queued behind the session environment gate, by the '
                            'session monitor, or by hand) after a gamescope session')
            assert (started_line in result['output']) is (not already), (label, result)
            assert (running_line in result['output']) is already, (label, result)
            assert ('removed the refusal marker' in result['output']) is already, (label, result)
        assert result['marker'] is (marker is not None and not removed), (label, result)
        assert result['programs'] == '', (label, result['programs'])
    # Still skipped (the environment has not caught up): said, the marker stays.
    result = _run_kickstart(_desktop_world(refuse=True), {'state': 'inactive', 'status': '0'})
    assert result['changes'] == ALL_STARTS, result
    assert "the config service is 'inactive' after the start" in result['output'], result
    assert result['marker'] is True, result
    return True


def test_kickstart_monitor_not_running_or_not_enabled():
    """Monitor enabled but not running: 'toshy-services-restart' as before (then the marker
    goes when the config runs). Monitor not enabled: nothing at all."""
    for marker in ('plain', None):
        result = _run_kickstart(_desktop_world(sessmon='inactive'), {'state': 'inactive',
                                                                      'status': '0'}, marker)
        assert result['programs'] == 'toshy-services-restart \n', result
        assert result['changes'] == [], result
    result = _run_kickstart(_desktop_world(sessmon='failed'), {'state': 'active', 'status': '0'})
    assert result['programs'] == 'toshy-services-restart \n', result
    assert result['marker'] is False, result
    for config in ({'state': 'inactive', 'status': '0'}, {'state': 'failed', 'status': '78'}):
        result = _run_kickstart(_desktop_world(sessmon='disabled'), config)
        assert result['programs'] == '' and result['changes'] == [], result
        assert result['output'].count('\n') == 1, result['output']
    return True


def test_kickstart_with_hung_systemctl():
    """Every 'systemctl' call hangs: the script ends after its own time limit, having
    started nothing."""
    result = _run_kickstart(_desktop_world(broken={'systemctl': 'sleep'}),
                            {'state': 'inactive', 'status': '0'})
    assert result['status'] == 0, result
    assert result['changes'] == [] and result['programs'] == '', result
    assert result['elapsed'] < 25, result['elapsed']
    return True


# The helper commands.

def test_helpers_say_why_nothing_started():
    """'toshy-services-start' and '-restart': in Game Mode (the start skipped, the marker
    there) one line says so; in a desktop session it is not printed."""
    for helper_name in ('toshy-services-start.sh', 'toshy-services-restart.sh'):
        for world, with_marker, said in ((_game_world(refuse=True), True, True),
                                         (_desktop_world(), True, False),
                                         (_desktop_world(), False, False),
                                         (_game_world(refuse=True), False, False)):
            home = _ScriptHome(world, config={'state': 'inactive', 'status': '0'})
            try:
                if with_marker:
                    home.write_marker()
                status, output, _ = home.run(os.path.join(BIN_DIR, helper_name), {})
                assert status == 0, (helper_name, output)
                found = "this looks like a gamescope session ('Game Mode')" in output
                assert found is said, (helper_name, said, output)
                started = [change for _, change in home.state_changes()]
                assert 'start toshy-config.service' in started, (helper_name, started)
            finally:
                home.close()
    return True


# The session monitor over sequences of sessions.

def _run_sessmon(phases, config, session_files=None, runtime_text=None):
    """Run the monitor through 'phases' (one per 2-second sleep; the first two cover its
    start). Returns (output, {tick: [config service verbs]}, final config, all calls)."""
    home = _ScriptHome({'phases': phases}, config=config, session_files=session_files,
                       runtime_text=runtime_text)
    try:
        with open(os.path.join(home.tools, 'ticks'), 'w', encoding='utf-8') as ticks_file:
            ticks_file.write(str(len(phases)))
        status, output, _ = home.run(SESSMON_SCRIPT, {}, timeout=120)
        assert status in (143, -15), (status, output)
        verbs = {}
        for tick, change in home.state_changes():
            verb, _, unit_name = change.partition(' ')
            if unit_name == 'toshy-config.service':
                verbs.setdefault(tick, []).append(verb)
        calls = home.calls()
        calls.append({'tick': None, 'prog': 'marker', 'args': [str(os.path.exists(
            home.marker_path()))]})
        return output, verbs, home.config_state(), calls
    finally:
        home.close()


def _desktop_reads(calls):
    return [call['tick'] for call in calls if call['prog'] == 'loginctl'
            and call['args'][:1] == ['show-session'] and call['args'][2:] == ['-p', 'Id', '-p',
                                                                               'Desktop']]


def test_sessmon_desktop_to_game():
    """At the change to the Game Mode session the services are stopped; the monitor's own
    start right after is skipped by the start condition and stays skipped."""
    phases = [_desktop_world()] * 4 + [_game_world(refuse=True)] * 5
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'active', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES)
    assert verbs == {4: ['stop'], 5: ['restart']}, (verbs, output)
    assert final['state'] == 'inactive', final
    assert "session '84' is a gamescope session" in output, output
    assert _desktop_reads(calls) == [2, 4], calls
    assert calls[-1] == {'tick': None, 'prog': 'marker', 'args': ['True']}, calls[-1]
    return True


def test_sessmon_game_to_desktop():
    """Boot into Game Mode (the config skipped), then a desktop session: nothing is stopped
    or started by the monitor (the login kickstart starts Toshy)."""
    phases = [_game_world(refuse=True)] * 4 + [_desktop_world(standins.GAME_ENV)] * 2 + \
        [_desktop_world()] * 3
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'inactive', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES)
    assert verbs == {}, (verbs, output)
    assert final['state'] == 'inactive', final
    assert _desktop_reads(calls) == [2, 4], calls
    return True


def test_sessmon_failed_read_in_a_known_session():
    """A desktop session judged at its start; later reads fail or hang: no stop, and the
    session is not asked about again."""
    broken = _desktop_world(broken={'show-session-desktop': 'fail', 'show-user': 'sleep'})
    phases = [_desktop_world()] * 3 + [broken] * 3 + [_desktop_world()] * 2
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'active', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES)
    assert verbs == {}, (verbs, output)
    assert final['state'] == 'active', final
    assert _desktop_reads(calls) == [2], calls
    assert calls[-1]['args'] == ['False'], calls[-1]
    return True


def test_sessmon_read_fails_at_the_change():
    """The read about the new Game Mode session fails twice, then answers: the monitor says
    once what it waits for, asks on each loop, and stops when the answer comes. A desktop
    session whose read fails at its start is never stopped."""
    game_unread = _game_world(refuse=True, broken={'show-session-desktop': 'Id=84\nId=84\n'})
    phases = [_desktop_world()] * 3 + [game_unread] * 2 + [_game_world(refuse=True)] * 3
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'active', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES)
    assert verbs == {5: ['stop'], 6: ['restart']}, (verbs, output)
    assert output.count("Waiting for an answer whether the new display session '84'") == 1, \
        output
    assert _desktop_reads(calls) == [2, 3, 4, 5], calls
    desktop_unread = _desktop_world(broken={'show-session-desktop': 'fail'})
    phases = [_game_world(refuse=True)] * 3 + [desktop_unread] * 4 + [_desktop_world()] * 2
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'inactive', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES)
    assert verbs == {}, (verbs, output)
    assert _desktop_reads(calls) == [2, 3, 4, 5, 6, 7], calls
    return True


def test_sessmon_runtime_helper_fails():
    """Desktop to Game Mode with a runtime helper that fails: no answer, never 'gamescope'.
    Nothing is stopped by the session-change check, no marker is left, and the wait message
    carries the helper's own message."""
    phases = [_desktop_world()] * 3 + [_game_world(refuse=True)] * 4
    output, verbs, final, calls = _run_sessmon(phases, {'state': 'active', 'status': '0'},
                                               standins.STEAMOS_SESSION_FILES,
                                               runtime_text=FAILING_HELPER)
    assert verbs == {}, (verbs, output)
    assert final['state'] == 'active', final
    assert calls[-1]['args'] == ['False'], calls[-1]
    assert output.count("Waiting for an answer whether the new display session '84'") == 1, \
        output
    assert 'does not start.' in output, output
    return True


def test_sessmon_other_user_takes_the_seat():
    """Another user's session on the seat (ours inactive): stopped and started again as
    before, on a system with gamescope sessions and on an ordinary GNOME one."""
    for session_files, base in ((standins.STEAMOS_SESSION_FILES, _desktop_world()),
                                ({}, _ordinary_world('GNOME'))):
        display = base['display']
        inactive = json.loads(json.dumps(base))
        inactive['sessions'][display]['Active'] = 'no'
        phases = [base] * 4 + [inactive] * 2 + [base] * 3
        output, verbs, final, _ = _run_sessmon(phases, {'state': 'active', 'status': '0'},
                                               session_files)
        assert verbs == {4: ['stop'], 6: ['restart']}, (session_files != {}, verbs, output)
        assert final['state'] == 'active', final
    return True


def main() -> int:
    test_fns = [
        test_session_check_verdicts,
        test_session_check_without_runtime,
        test_session_check_could_not_run,
        test_session_check_fast_path,
        test_session_check_ignores_start_folder,
        test_units_carry_the_start_condition,
        test_kickstart_starts_a_skipped_config,
        test_kickstart_monitor_not_running_or_not_enabled,
        test_kickstart_with_hung_systemctl,
        test_helpers_say_why_nothing_started,
        test_sessmon_desktop_to_game,
        test_sessmon_game_to_desktop,
        test_sessmon_failed_read_in_a_known_session,
        test_sessmon_read_fails_at_the_change,
        test_sessmon_runtime_helper_fails,
        test_sessmon_other_user_takes_the_seat,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
        except KeyboardInterrupt:
            raise
        except SystemExit as exit_err:
            print(f'FAIL {test_fn.__name__}: ended in SystemExit with exit code {exit_err.code!r}')
            results_lst.append(False)
        except BaseException as test_exc:
            print(f'FAIL {test_fn.__name__}: raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'{passed_cnt}/{len(results_lst)} tests passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
