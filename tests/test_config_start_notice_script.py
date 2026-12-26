#!/usr/bin/env python3
"""
tests/test_config_start_notice_script.py

'toshy-config-start' ('scripts/bin/toshy-config-start.sh') with its start splash, run for
real in a scratch home: real processes for the shell, the runner and a keymapper stand-in (a
program named 'xwaykeyz' that the script execs), with stand-ins for the window program, the
D-Bus services, 'toshy-services-stop', the runtime helper, 'pkill', 'sleep' and 'xhost'. The
runner's '/proc' is a scratch folder holding the input device list and a link to the real
'/proc/<pid>' of the shell (which becomes the keymapper). Nothing outside the scratch folder
is started, stopped or written.

  - A start: the window shows "starting" then "ready"; the keymapper's stdout and stderr are
    the file or /dev/null the script was started with; the runner is not the keymapper's
    child and ends after the outcome.
  - A keymapper that ends early: "did not start", with the config-only failure text.
  - The preference off: no window; the keymapper starts as before.
  - The central safety property: the keymapper keeps running and writing (more than a pipe
    buffer, into a pipe read by the test) after the runner and the window are killed
    (SIGKILL) or the runner is stopped (SIGTERM).
  - The keymapper's start is not delayed: with and without the runner, its start differs by
    well under a second.
  - The script stops an earlier start's runner before it stops the keymapper, and so do the
    other places that stop a running keymapper ('toshy-config-stop', the verbose start, the
    config service's script, the key check tool), all with one pattern; that pattern matches
    the runner as the script starts it (also with an interpreter not named 'python') and not
    a program that has the file open or a test's copy of the runner.
  - Ctrl+C in the terminal (SIGINT to the process group) during the start ends the keymapper
    and closes the splash with 'stopped', not 'did not start'.
"""
__version__ = '20261223'

import os
import re
import ast
import sys
import json
import time
import shutil
import signal
import sqlite3
import threading
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402
from tests.runtime_env_standins import folder_lines

SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-config-start.sh')
STOP_SCRIPT_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-config-stop.sh')
# Every script that stops a running keymapper; each stops the runner first.
RUNNER_STOP_SITES = (SCRIPT_PATH, STOP_SCRIPT_PATH,
                     os.path.join(SHIPPED_DIR, 'scripts', 'bin', 'toshy-config-start-verbose.sh'),
                     os.path.join(SHIPPED_DIR, 'scripts', 'tshysvc-config'))
KEYCHECK_PATH = os.path.join(SHIPPED_DIR, 'toshy_common', 'keycheck.py')
RUNNER_STOP_LINE = re.compile("^pkill -u \"\\$UID\" -f '([^']+)'$", re.MULTILINE)
RUNNER_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-config-start-notice.py')
NOTICE_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-start-notice.py')
PIPE_BUFFER = 65536

DEVICES = ('N: Name="AT Translated Set 2 keyboard"\nH: Handlers=sysrq kbd leds event3\n\n'
           'N: Name="XWayKeyz (virtual) Keyboard"\nH: Handlers=sysrq kbd mouse1 event19\n\n'
           'N: Name="SynPS/2 Synaptics TouchPad"\nH: Handlers=mouse0 event8\n\n')

# The keymapper: notes when it started, prints its start lines (to stdout and stderr), then by
# its plan ends with status 1 after 'exit_after' seconds (a broken config), or writes without
# end in chunks of varied size (one larger than a pipe buffer), noting the total after each
# write. It ends by itself after 'max_secs' so that a failed test leaves nothing behind.
KEYMAPPER_STANDIN = r'''#!{python}
import os, sys, json, time
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, '..', 'keymapper-plan.json'), encoding='utf-8'))
with open(os.path.join(here, '..', 'keymapper-started.json'), 'w', encoding='utf-8') as note:
    json.dump({{'at': time.monotonic(), 'pid': os.getpid(), 'args': sys.argv[1:]}}, note)
print('xwaykeyz v9.99.9 (stand-in)', flush=True)
print('(--) CONFIG: stand-in', file=sys.stderr, flush=True)
began = time.monotonic()
if plan.get('exit_after') is not None:
    time.sleep(plan['exit_after'])
    print('(EE) the config could not be loaded (stand-in)', flush=True)
    sys.exit(1)
print('(--) Ready to process input.', flush=True)
total = 0
sizes = [4096, 1500, 7000, 4096, 65537 + 4096, 333, 4096, 9000]
turn = 0
while time.monotonic() - began < plan.get('max_secs', 40):
    if plan.get('write'):
        size = sizes[turn % len(sizes)]
        stream = sys.stderr if turn % 3 == 2 else sys.stdout
        stream.write(('w%07d ' % turn) + 'x' * (size - 10) + '\n')
        stream.flush()
        total += size
        turn += 1
        with open(os.path.join(here, '..', 'progress.new'), 'w') as progress:
            progress.write(str(total))
        os.replace(os.path.join(here, '..', 'progress.new'),
                   os.path.join(here, '..', 'progress'))
        time.sleep(0.01)
    else:
        time.sleep(0.1)
'''

# The window: records its arguments and words; 'shown' after 0.3 s; closes 0.3 s after an
# outcome once shown, at once on 'stopped' or on EOF without one.
WINDOW_STANDIN = r'''
import os, sys, json, time, select
root = os.environ['STANDIN_ROOT']
def note(entry):
    with open(os.path.join(root, 'window.log'), 'a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(entry) + '\n')
note({'args': sys.argv[1:], 'pid': os.getpid()})
began = time.monotonic()
shown = False
outcome = None
close_at = None
stdin_open = True
pending = b''
while time.monotonic() - began < 60:
    if not shown and time.monotonic() - began >= 0.3:
        shown = True
        print('shown', flush=True)
        note({'shown': True})
        if outcome:
            close_at = time.monotonic() + 0.3
    if close_at is not None and time.monotonic() >= close_at:
        sys.exit(0)
    if not stdin_open:
        time.sleep(0.05)
        continue
    if not select.select([0], [], [], 0.05)[0]:
        continue
    chunk = os.read(0, 4096)
    if not chunk:
        stdin_open = False
        if outcome is None:
            sys.exit(0)
        continue
    pending += chunk
    while b'\n' in pending:
        line, pending = pending.split(b'\n', 1)
        word = line.decode().strip()
        note({'word': word})
        if word == 'stopped':
            sys.exit(0)
        if word in ('ready', 'failed'):
            outcome = word
            if shown:
                close_at = time.monotonic() + 0.3
'''

RECORDER = r'''#!/bin/sh
printf '%s\n' "$(basename "$0") $*" >> "{root}/calls.log"
'''

SLEEP_STANDIN = '''#!/bin/sh
exec {python} -I -c 'import time; time.sleep(0.5)'
'''

RUNTIME_ENV = '''# stand-in for the runtime helper (sourced)
export TOSHY_PYTHON="{python}"
export PATH="{keymapper_bin}:$PATH"
'''


def write_program(path, text, executable=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as program_file:
        program_file.write(text)
    if executable:
        os.chmod(path, 0o755)


def read_text(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as text_file:
            return text_file.read()
    except OSError:
        return ''


def pids_with(fragment):
    """The processes whose command line holds 'fragment' (a path inside the scratch folder,
    which no other process names)."""
    found = []
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open(f'/proc/{name}/cmdline', 'rb') as cmdline_file:
                cmdline = cmdline_file.read().decode('utf-8', 'replace')
        except OSError:
            continue
        if fragment in cmdline:
            found.append(int(name))
    return found


def parent_of(pid):
    stat = read_text(f'/proc/{pid}/stat')
    fields = stat.rpartition(')')[2].split()
    return int(fields[1]) if len(fields) > 1 else None


def alive(pid):
    state = read_text(f'/proc/{pid}/stat').rpartition(')')[2].split()[:1]
    return bool(state) and state[0] not in ('Z', 'X')


class Home:
    """A scratch home with Toshy's start pieces, and one run of 'toshy-config-start'."""

    def __init__(self, root, keymapper_plan=None, with_runner=True):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.bin = os.path.join(self.root, 'bin')
        self.keymapper_bin = os.path.join(self.root, 'keymapper-bin')
        self.proc = os.path.join(self.root, 'proc')
        self.toshy = os.path.join(self.home, '.config', 'toshy')
        program = make_program_dir(self.toshy)
        scripts = os.path.join(program, 'scripts')
        local_bin = os.path.join(self.home, '.local', 'bin')
        python = sys.executable
        recorder = RECORDER.format(root=self.root)
        for name in ('pkill', 'xhost'):
            write_program(os.path.join(self.bin, name), recorder)
        write_program(os.path.join(self.bin, 'sleep'), SLEEP_STANDIN.format(python=python))
        for name in ('toshy-services-stop', 'toshy-kwin-dbus-service',
                     'toshy-cosmic-dbus-service', 'toshy-polo-dbus-service',
                     'toshy-wlroots-dbus-service'):
            write_program(os.path.join(local_bin, name), recorder)
        write_program(os.path.join(scripts, 'toshy-runtime-env.sh'),
                      folder_lines() + RUNTIME_ENV.format(python=python,
                                                          keymapper_bin=self.keymapper_bin),
                      executable=False)
        write_program(os.path.join(self.toshy, 'toshy_config.py'), '# stand-in\n', False)
        write_program(os.path.join(self.keymapper_bin, 'xwaykeyz'),
                      KEYMAPPER_STANDIN.format(python=python))
        self.runner_path = os.path.join(scripts, 'toshy-config-start-notice.py')
        if with_runner:
            runner_text = read_text(RUNNER_PATH)
            assert runner_text.count("\nPROC_DIR = '/proc'") == 1
            write_program(self.runner_path, runner_text.replace(
                "\nPROC_DIR = '/proc'", f"\nPROC_DIR = {self.proc!r}"), executable=False)
            shutil.copy(NOTICE_PATH, os.path.join(scripts, 'toshy-start-notice.py'))
            common = os.path.join(program, 'toshy_common')
            os.makedirs(common)
            for name in ('__init__.py', 'stdio_fence.py'):
                shutil.copy(os.path.join(SHIPPED_DIR, 'toshy_common', name), common)
            write_program(os.path.join(scripts, 'toshy-start-splash.py'), WINDOW_STANDIN,
                          executable=False)
        write_program(os.path.join(self.proc, 'bus', 'input', 'devices'), DEVICES, False)
        with open(os.path.join(self.root, 'keymapper-plan.json'), 'w') as plan_file:
            json.dump(keymapper_plan or {}, plan_file)
        self.env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': self.home,
                    'USER': 'toshytester', 'LANG': 'C.UTF-8', 'STANDIN_ROOT': self.root,
                    'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-standin',
                    'DBUS_SESSION_BUS_ADDRESS': f'unix:path={self.root}/no-bus'}
        self.shell = None
        self.drained = 0
        self.drain_thread = None

    def preference(self, value):
        with sqlite3.connect(os.path.join(self.toshy, 'toshy_user_preferences.sqlite')) as cnxn:
            cnxn.execute('CREATE TABLE config_preferences (name TEXT PRIMARY KEY, value TEXT)')
            cnxn.execute('INSERT INTO config_preferences VALUES (?, ?)',
                         ('start_splash', value))

    def start(self, output='file', own_group=False):
        """Run the script with its stdout and stderr to a file, /dev/null or a pipe that a
        thread of the test reads (as a terminal or a log reader would); in a process group
        of its own when 'own_group' (as a terminal's foreground job is)."""
        self.output_path = os.path.join(self.root, 'start-output.log')
        if output == 'file':
            out = open(self.output_path, 'wb')
        elif output == 'null':
            out = subprocess.DEVNULL
        else:
            out = subprocess.PIPE
        self.began = time.monotonic()
        self.shell = subprocess.Popen(['/bin/bash', SCRIPT_PATH], env=self.env, cwd=self.root,
                                      stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.STDOUT, start_new_session=own_group)
        # The runner reads '/proc/<pid>' of the shell (the keymapper after 'exec') here.
        os.symlink(f'/proc/{self.shell.pid}', os.path.join(self.proc, str(self.shell.pid)))
        if output == 'file':
            out.close()
        if output == 'pipe':
            self.drain_thread = threading.Thread(target=self._drain, daemon=True)
            self.drain_thread.start()

    def _drain(self):
        while True:
            chunk = os.read(self.shell.stdout.fileno(), 65536)
            if not chunk:
                return
            self.drained += len(chunk)

    def started(self):
        text = read_text(os.path.join(self.root, 'keymapper-started.json'))
        return json.loads(text) if text else None

    def progress(self):
        text = read_text(os.path.join(self.root, 'progress'))
        return int(text) if text.isdigit() else 0

    def window_log(self):
        text = read_text(os.path.join(self.root, 'window.log'))
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    def words(self):
        return [entry['word'] for entry in self.window_log() if 'word' in entry]

    def window_pids(self):
        return [entry['pid'] for entry in self.window_log() if 'pid' in entry]

    def runner_pids(self):
        return pids_with(self.runner_path)

    def wait_for(self, check, what, limit=20):
        deadline = time.monotonic() + limit
        while not check():
            assert time.monotonic() < deadline, f'no {what} in {limit} s: {self.report()}'
            time.sleep(0.05)

    def report(self):
        return (f"calls: {read_text(os.path.join(self.root, 'calls.log'))!r}; window: "
                f"{self.window_log()}; output: {read_text(self.output_path)[-2000:]!r}")

    def close(self):
        pids = self.runner_pids() + self.window_pids()
        if self.shell is not None and self.shell.poll() is None:
            pids.append(self.shell.pid)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if self.shell is not None:
            try:
                self.shell.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if self.shell.stdout is not None:
                if self.drain_thread is not None:
                    self.drain_thread.join(timeout=5)
                self.shell.stdout.close()


def test_a_start_shows_ready_and_the_output_stays_where_it_went(tmp_path):
    for output in ('file', 'null'):
        home = Home(tmp_path / output)
        try:
            home.start(output)
            home.wait_for(home.started, 'keymapper start')
            pid = home.shell.pid
            assert home.started()['pid'] == pid, home.report()
            expected = home.output_path if output == 'file' else '/dev/null'
            for fd in ('1', '2'):
                assert os.readlink(f'/proc/{pid}/fd/{fd}') == expected, (fd, home.report())
            home.wait_for(home.runner_pids, 'the runner', limit=5)
            runner = home.runner_pids()[0]
            assert parent_of(runner) != pid, home.report()
            home.wait_for(lambda: home.words() == ['ready'], "'ready'", limit=25)
            # It ends once the window has closed; the keymapper runs on.
            home.wait_for(lambda: not home.runner_pids(), 'the runner ending', limit=10)
            assert home.shell.poll() is None and alive(pid), home.report()
            if output == 'file':
                text = read_text(home.output_path)
                assert 'xwaykeyz v9.99.9 (stand-in)' in text, home.report()
                assert '(--) CONFIG: stand-in' in text, home.report()
                assert 'Toshy config-only start notice: waiting up to 45 s' in text, \
                    home.report()
        finally:
            home.close()


def test_a_keymapper_that_ends_early_gives_did_not_start(tmp_path):
    home = Home(tmp_path, keymapper_plan={'exit_after': 1.5})
    try:
        home.start()
        home.wait_for(lambda: home.words() == ['failed'], "'did not start'", limit=15)
        args = home.window_log()[0]['args']
        assert "--text-failed=Toshy did not start. Run 'toshy-debug' to see why." in args, args
        assert home.shell.wait(timeout=5) == 1
        home.wait_for(lambda: not home.runner_pids(), 'the runner ending', limit=10)
        assert 'ended' in read_text(home.output_path), home.report()
    finally:
        home.close()


def test_preference_off_starts_the_keymapper_without_a_window(tmp_path):
    home = Home(tmp_path)
    home.preference('false')
    try:
        home.start()
        home.wait_for(home.started, 'keymapper start')
        home.wait_for(lambda: 'switched off' in read_text(home.output_path), 'the log line',
                      limit=10)
        time.sleep(0.5)
        assert home.window_log() == [] and home.runner_pids() == [], home.report()
        assert home.shell.poll() is None, home.report()
    finally:
        home.close()


def test_the_keymapper_survives_the_runner_and_the_window(tmp_path):
    # Killed outright (both), and stopped (the runner only, SIGTERM).
    for how in ('kill', 'term'):
        home = Home(tmp_path / how, keymapper_plan={'write': True})
        try:
            home.start(output='pipe')
            home.wait_for(lambda: any(entry.get('shown') for entry in home.window_log()),
                          'the window')
            runners = home.runner_pids()
            assert runners, home.report()
            if how == 'kill':
                for pid in runners + home.window_pids():
                    os.kill(pid, signal.SIGKILL)
            else:
                for pid in runners:
                    os.kill(pid, signal.SIGTERM)
            home.wait_for(lambda: not home.runner_pids(), 'the runner gone', limit=5)
            before = home.progress()
            time.sleep(2.5)
            after = home.progress()
            assert home.shell.poll() is None and alive(home.shell.pid), home.report()
            assert after - before > 3 * PIPE_BUFFER, (before, after)
            assert home.drained > after - PIPE_BUFFER * 2, (home.drained, after)
        finally:
            home.close()


def test_the_runner_does_not_delay_the_keymapper(tmp_path):
    took = {}
    for turn, with_runner in enumerate((True, False, False, True, False)):
        home = Home(tmp_path / f'run-{turn}', with_runner=with_runner)
        try:
            home.start()
            home.wait_for(home.started, 'keymapper start')
            took.setdefault(with_runner, []).append(home.started()['at'] - home.began)
            if with_runner:
                home.wait_for(home.runner_pids, 'the runner', limit=5)
        finally:
            home.close()
    assert abs(min(took[True]) - min(took[False])) < 1.0, took


def test_the_script_stops_an_earlier_runner_first(tmp_path):
    home = Home(tmp_path)
    try:
        home.start()
        home.wait_for(home.started, 'keymapper start')
        calls = read_text(os.path.join(home.root, 'calls.log')).splitlines()
        runner_stop = f'pkill -u {os.getuid()} -f {runner_pattern()}'
        assert runner_stop in calls, calls
        assert calls.index(runner_stop) < calls.index('pkill -f bin/xwaykeyz'), calls
    finally:
        home.close()


def runner_pattern():
    """The runner's stop pattern as 'toshy-config-start' has it."""
    found = RUNNER_STOP_LINE.findall(read_text(SCRIPT_PATH))
    assert len(found) == 1, found
    return found[0]


def test_every_stop_site_uses_the_one_runner_pattern():
    """Each script that stops a running keymapper stops the runner first, with the pattern of
    'toshy-config-start'; the key check tool has the same pattern as a constant and uses it
    first in its stop of the keymapper."""
    pattern = runner_pattern()
    for path in RUNNER_STOP_SITES:
        text = read_text(path)
        runner_lines = [found for found in RUNNER_STOP_LINE.findall(text)
                        if 'toshy-config-start-notice' in found]
        assert runner_lines == [pattern], path
        keymapper_at = min(text.index(form) for form in ('pkill -f "bin/xwaykeyz"',
                                                         'pkill -f "/bin/xwaykeyz"')
                           if form in text)
        assert RUNNER_STOP_LINE.search(text).start() < keymapper_at, path
    tree = ast.parse(read_text(KEYCHECK_PATH))
    values = [ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign)
              and [getattr(target, 'id', None) for target in node.targets]
              == ['_CONFIG_START_NOTICE_PATTERN']]
    assert values == [pattern], values
    stop = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == 'kill_stale_keymapper_processes')
    assert '_CONFIG_START_NOTICE_PATTERN' in ast.unparse(stop.body[0])


def test_toshy_config_stop_stops_the_runner_before_the_keymapper(tmp_path):
    home = Home(tmp_path)
    result = subprocess.run(['/bin/bash', STOP_SCRIPT_PATH], env=home.env, cwd=home.root,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    assert result.returncode == 0, result
    calls = read_text(os.path.join(home.root, 'calls.log')).splitlines()
    assert calls[0] == f'pkill -u {os.getuid()} -f {runner_pattern()}', calls
    assert 'pkill -f /bin/xwaykeyz' in calls[1:], calls


SLEEPER = 'import time\ntime.sleep(30)\n'


def test_the_runner_pattern_finds_the_runner_and_no_decoy(tmp_path):
    """The real 'pgrep' (it only reads) with the pattern: it finds the runner the script
    started, and one started by an interpreter named otherwise (an external runtime's
    wrapper); it finds none of the decoys: a program with the runner's file open, a test's
    wrapper that runs a copy of it, a copy outside a 'scripts' folder, a path with a suffix,
    a runner with an argument after '--pid'."""
    pgrep = shutil.which('pgrep')
    assert pgrep, 'pgrep is needed for this test'
    pattern = runner_pattern()
    home = Home(tmp_path / 'start')
    other = os.path.join(str(tmp_path), 'other-home', '.config', 'toshy', 'scripts')
    elsewhere = os.path.join(str(tmp_path), 'elsewhere', 'toshy-scripts')
    for folder in (other, elsewhere):
        write_program(os.path.join(folder, 'toshy-config-start-notice.py'), SLEEPER, False)
    other_runner = os.path.join(other, 'toshy-config-start-notice.py')
    write_program(other_runner + '.orig', SLEEPER, False)
    wrapper = os.path.join(str(tmp_path), 'wrapper.py')
    write_program(wrapper, SLEEPER, False)
    renamed = os.path.join(str(tmp_path), 'runtime', 'bin', 'toshy-runtime-entry')
    os.makedirs(os.path.dirname(renamed))
    os.symlink(sys.executable, renamed)
    started = []

    def launch(args):
        proc = subprocess.Popen(args, cwd=str(tmp_path), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        started.append(proc)
        return proc.pid

    try:
        home.start()
        home.wait_for(home.runner_pids, 'the runner', limit=10)
        wanted = set(home.runner_pids())
        wanted.add(launch([renamed, '-I', '-u', other_runner, '--pid=4127']))
        decoys = {
            launch([sys.executable, '-I', '-c', SLEEPER, home.runner_path]),
            launch([sys.executable, '-I', wrapper, other_runner, str(tmp_path / 'proc'), '',
                    '--pid=4127']),
            launch([sys.executable, '-I', '-u',
                    os.path.join(elsewhere, 'toshy-config-start-notice.py'), '--pid=4127']),
            launch([sys.executable, '-I', '-u', other_runner + '.orig', '--pid=4127']),
            launch([sys.executable, '-I', '-u', other_runner, '--pid=4127', '--limit=9']),
        }
        time.sleep(0.5)
        result = subprocess.run([pgrep, '-u', str(os.getuid()), '-f', pattern],
                                capture_output=True, text=True, timeout=10)
        found = {int(word) for word in result.stdout.split()} & (wanted | decoys)
        assert found == wanted, (found, wanted, decoys, result)
    finally:
        for proc in started:
            proc.kill()
            proc.wait(timeout=5)
        home.close()


def test_ctrl_c_during_the_start_closes_the_splash(tmp_path):
    """SIGINT to the script's process group (a Ctrl+C in its terminal) while the window shows
    'starting': the keymapper ends, and the runner closes the window with 'stopped' instead
    of showing 'did not start'."""
    home = Home(tmp_path)
    try:
        home.start(own_group=True)
        home.wait_for(lambda: any(entry.get('shown') for entry in home.window_log()),
                      'the window')
        home.wait_for(home.runner_pids, 'the runner', limit=5)
        assert home.words() == [], home.report()
        os.killpg(home.shell.pid, signal.SIGINT)
        assert home.shell.wait(timeout=10) != 0, home.report()
        home.wait_for(lambda: not home.runner_pids(), 'the runner ending', limit=10)
        time.sleep(0.3)
        assert home.words() == ['stopped'], home.report()
        assert 'stopped; closing the splash.' in read_text(home.output_path), home.report()
    finally:
        home.close()

# End of File #
