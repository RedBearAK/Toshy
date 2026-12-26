#!/usr/bin/env python3
"""
tests/test_services_queued_message.py

The end message of 'toshy-services-start' and 'toshy-services-restart' when the config
service has a job, or none, after the starts:

  - only a start, restart or reload-or-start job of the config service counts as a start
    queued behind the session environment gate, on any of its lines (a 'nop' job can be
    listed beside it). The job's type comes from 'systemctl --user list-jobs
    toshy-config.service' (lines "JOB UNIT TYPE STATE"); a stop under way, such as one from
    'toshy-services-stop' run a moment before in another terminal, is not a queued start;
  - the config service's name is the pattern of 'list-jobs', so a long list of other jobs does
    not hide its start; for a 'systemctl' that ignores the pattern the cut of 20000 bytes
    still holds;
  - a list that cannot be read, a line of another unit or of another shape counts as no start;
  - the config service inactive, failed or deactivating with no start queued and no gamescope
    reason: the message says it is not running, quotes its state, says when a stop of it is
    under way, and names 'toshy-services-log', and 'toshy-services-start' unless the config
    service is failed (a new start fails again);
  - the gamescope refusal marker counts only when the config service has no job of any type,
    as before this change;
  - the parser is the same function text in both scripts, and the login kickstart's copy
    carries the same checks;
  - the exit status stays 0, as for any start these commands make today.

The login kickstart's lines read the same way: a stop job of the config service is not a
start queued behind the gate.

Each script runs for real with '/bin/bash' in a scratch folder: a scratch home, and
stand-ins first on PATH for 'systemctl' and 'ps'. The 'systemctl' stand-in appends its
arguments to a log and answers 'list-jobs', 'is-active' and the config service's start from
files in the scratch folder; nothing outside the scratch folder is started, stopped or
written.
"""
__version__ = '20261224'

import os
import sys
import json
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, make_program_dir     # noqa: E402

SCRIPTS_BIN = os.path.join(SHIPPED_DIR, 'scripts', 'bin')

CONFIG_UNIT = 'toshy-config.service'
LIST_JOBS = ['--user', 'list-jobs', '--full', '--no-legend', '--no-pager']

# Records its arguments; answers from the files next to the log.
SYSTEMCTL_STANDIN = '''#!{python}
import os, sys, json
root = {root!r}
args = sys.argv[1:]
with open(os.path.join(root, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps(args) + '\\n')
def answer(name, default_out='', default_status=0):
    out, status = default_out, default_status
    path = os.path.join(root, 'answers', name + '.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as answer_file:
            out, status = json.load(answer_file)
    return out, status
words = [word for word in args if not word.startswith('-')]
if args[:len({list_jobs!r})] == {list_jobs!r}:
    out, status = answer('list-jobs')
    patterns = args[len({list_jobs!r}):]
    # A systemctl that honours the patterns lists only the jobs of the units they name.
    if patterns and os.path.exists(os.path.join(root, 'honour-patterns')):
        out = ''.join(line for line in out.splitlines(keepends=True)
                      if len(line.split()) > 1 and line.split()[1] in patterns)
elif words == ['is-active', {config!r}]:
    out, status = answer('is-active')
elif words == ['start', {config!r}]:
    out, status = answer('config-start')
    sys.stderr.write(out)
    out = ''
else:
    out, status = '', 0
sys.stdout.write(out)
sys.exit(status)
'''

PS_STANDIN = '#!/bin/sh\necho systemd\n'

# The gate's look: status 1, the session not ready, so the starts are queued ('--no-block').
LOOK_STANDIN = '#!/bin/sh\nexit {status}\n'

STARTED = {'toshy-services-start.sh': 'Toshy systemd services started.\n',
           'toshy-services-restart.sh': 'Toshy systemd services restarted.\n'}
QUEUED = 'Toshy systemd services queued: their start waits behind the session environment'
NOT_RUNNING = {'toshy-services-start.sh': 'Toshy systemd services started, but not the config '
                                          'service: it is not running',
               'toshy-services-restart.sh': 'Toshy systemd services restarted, but not the '
                                            'config service: it is not running'}
GAMESCOPE_LINE = "this looks like a gamescope session ('Game Mode')"
SCRIPTS = ('toshy-services-start.sh', 'toshy-services-restart.sh')


def write_program(path, text, executable=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as out_file:
        out_file.write(text)
    if executable:
        os.chmod(path, 0o755)


class Scratch:
    """A scratch home with a recording, answering 'systemctl' stand-in."""

    def __init__(self, root):
        self.root = str(root)
        self.home = os.path.join(self.root, 'home')
        self.runtime = os.path.join(self.root, 'runtime')
        self.bin = os.path.join(self.root, 'bin')
        os.makedirs(self.runtime, mode=0o700)
        os.makedirs(self.home)
        write_program(os.path.join(self.bin, 'systemctl'),
                      SYSTEMCTL_STANDIN.format(python=sys.executable, root=self.root,
                                               list_jobs=LIST_JOBS, config=CONFIG_UNIT))
        write_program(os.path.join(self.bin, 'ps'), PS_STANDIN)
        self.env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'HOME': self.home,
                    'USER': 'toshytester', 'LANG': 'C.UTF-8', 'XDG_RUNTIME_DIR': self.runtime,
                    'DBUS_SESSION_BUS_ADDRESS': f'unix:path={self.root}/no-bus'}

    def answer(self, name, out, status=0):
        path = os.path.join(self.root, 'answers', name + '.json')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as answer_file:
            json.dump([out, status], answer_file)

    def look(self, status):
        program = make_program_dir(os.path.join(self.home, '.config', 'toshy'))
        write_program(os.path.join(program, 'scripts', 'tshysvc-session-env'),
                      LOOK_STANDIN.format(status=status))

    def honour_patterns(self):
        with open(os.path.join(self.root, 'honour-patterns'), 'w', encoding='utf-8'):
            pass

    def refusal_marker(self):
        with open(os.path.join(self.runtime, 'toshy-gamescope-refusal'), 'w',
                  encoding='utf-8') as marker_file:
            marker_file.write('1766000000\n')

    def run(self, script_name):
        return subprocess.run(['/bin/bash', os.path.join(SCRIPTS_BIN, script_name)],
                              env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)

    def calls(self):
        try:
            with open(os.path.join(self.root, 'calls.log'), encoding='utf-8') as log_file:
                return [json.loads(line) for line in log_file if line.strip()]
        except FileNotFoundError:
            return []


def assert_not_running_line(script_name, result, state, detail, label):
    """The "not running" line quotes 'detail' and names 'toshy-services-log'; it says that
    'toshy-services-start' starts the config service unless the config service is failed."""
    line = next(line for line in result.stdout.splitlines()
                if NOT_RUNNING[script_name] in line)
    if state == 'failed':
        assert line.endswith(f"it is not running {detail}. 'toshy-services-log' shows why."), (
            label, line)
        assert 'toshy-services-start' not in line, (label, line)
    else:
        assert line.endswith(f"it is not running {detail}. 'toshy-services-log' shows why; "
                             "'toshy-services-start' starts it."), (label, line)


def ending(script_name, result):
    """Which closing line the run printed: 'started', 'queued', 'not-running' or 'gamescope'
    (its 'not started' line), exactly one of them."""
    out = result.stdout
    found = []
    if STARTED[script_name] in out:
        found.append('started')
    if QUEUED in out:
        found.append('queued')
    if NOT_RUNNING[script_name] in out:
        found.append('not-running')
    if 'Toshy systemd services not started: they do not start in this gamescope' in out:
        found.append('gamescope')
    assert len(found) == 1, (found, out)
    return found[0]


# Each case: label, the 'list-jobs' answer [stdout, status], the config service's state, the
# config start's answer [stderr, status], the gate's look status (None: no look script), and
# what is expected: the closing line and, for 'not-running', the words in its brackets.
CASES = [
    # A stop under way, the start cancelled by it (as seen in a Fedora KDE guest: "Job for
    # toshy-config.service canceled.", status 1), with another unit's job listed first.
    ('stop job, start cancelled',
     ['  412 toshy-start-notice.service stop waiting\n'
      '  409 toshy-config.service      stop running\n', 0],
     'deactivating', ['Job for toshy-config.service canceled.\n', 1], None,
     'not-running', "(state 'deactivating', a stop of it under way)"),
    # The start finished on a running config just before the stop reached it (status 0).
    ('stop job, start done before it',
     ['1288 toshy-config.service stop running\n', 0],
     'inactive', ['', 0], 0,
     'not-running', "(state 'inactive', a stop of it under way)"),
    # A start queued behind the gate (the look said not ready: '--no-block').
    ('start job behind the gate',
     ['2113 toshy-config.service start waiting\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    # Jobs of other units of each kind around the config's own start job.
    ('start job with other units stopping',
     ['  57 toshy-session-monitor.service stop running\n'
      '2114 toshy-config.service start waiting\n'
      '  58 toshy-kwin-dbus.service stop waiting\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    # A restart job of the config (as the login kickstart queues) ends with it running.
    ('restart job', ['  906 toshy-config.service restart waiting\n', 0],
     'activating', ['', 0], 3, 'queued', None),
    ('no job, config active', ['', 0], 'active', ['', 0], None, 'started', None),
    ('no job, config activating', ['', 0], 'activating', ['', 0], 1, 'started', None),
    ('no job, config failed', ['', 0], 'failed', ['', 1], 0,
     'not-running', "(state 'failed')"),
    # 'No jobs running.' from a systemd that prints it even with '--no-legend'.
    ('no job, config inactive, old footer', ['No jobs running.\n', 0], 'inactive',
     ['', 0], None, 'not-running', "(state 'inactive')"),
    # The list cannot be read: a start is not counted, whatever the text says.
    ('list unreadable, config inactive',
     ['3001 toshy-config.service start waiting\n', 1], 'inactive', ['', 0], 1,
     'not-running', "(state 'inactive')"),
    ('list unreadable, config active', ['', 1], 'active', ['', 0], None, 'started', None),
    # Lines of odd shapes: extra columns count; the config's name in another column, a line
    # with three columns, a coloured or zero job id and a longer unit name do not.
    ('extra columns', ['  7 toshy-config.service start waiting  (extra) column\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    ('odd lines only',
     ['31 other.service toshy-config.service waiting\n'
      '32 toshy-config.service start\n'
      '\x1b[1m33\x1b[0m toshy-config.service start running\n'
      '0 toshy-config.service start waiting\n'
      '34 toshy-config.service.d start waiting\n', 0],
     'inactive', ['', 0], 1, 'not-running', "(state 'inactive')"),
    # A 'nop' job listed before the config's start job: the start still counts.
    ('nop job then start job',
     ['  12 toshy-config.service nop running\n'
      '  13 toshy-config.service start waiting\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    # A 'nop' job alone is not a start.
    ('nop job alone', ['  19 toshy-config.service nop running\n', 0],
     'inactive', ['', 0], None, 'not-running', "(state 'inactive')"),
    ('reload-or-start job', ['  14 toshy-config.service reload-or-start waiting\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    # A start job with a stop job listed after it: queued, not "a stop under way".
    ('start job then stop line', ['  21 toshy-config.service start waiting\n'
                                  '  22 toshy-config.service stop waiting\n', 0],
     'inactive', ['', 0], 1, 'queued', None),
    # A state the script does not know as "not running" keeps the old closing line.
    ('no job, state unreadable', ['', 0], '', ['', 0], None, 'started', None),
]


@pytest.mark.parametrize('script_name', SCRIPTS)
@pytest.mark.parametrize('label, jobs, state, config_start, look, expected, detail', CASES,
                         ids=[case[0] for case in CASES])
def test_end_message_follows_the_config_job(tmp_path, script_name, label, jobs, state,
                                            config_start, look, expected, detail):
    scratch = Scratch(tmp_path)
    scratch.answer('list-jobs', *jobs)
    scratch.answer('is-active', f'{state}\n' if state else '', 0 if state == 'active' else 3)
    scratch.answer('config-start', *config_start)
    if look is not None:
        scratch.look(look)
    result = scratch.run(script_name)
    assert result.returncode == 0, (label, result.stdout, result.stderr)
    assert ending(script_name, result) == expected, (label, result.stdout)
    assert GAMESCOPE_LINE not in result.stdout, (label, result.stdout)
    if expected == 'not-running':
        assert_not_running_line(script_name, result, state, detail, label)
    calls = scratch.calls()
    assert LIST_JOBS + [CONFIG_UNIT] in calls, (label, calls)
    assert LIST_JOBS not in calls, (label, calls)
    assert ['--user', 'show', '-p', 'Job', CONFIG_UNIT] not in calls, (label, calls)


# The refusal marker there and the config service inactive: the config's jobs, the gate's
# look status, the closing line expected, the "not running" line's brackets, and whether the
# gamescope line shows.
MARKER_CASES = [
    # No job of any type: the gamescope line and the old closing line, as before.
    ('no job', '', None, 'started', None, True),
    # A stop under way: the marker may be left from an earlier session; the stop is said.
    ('stop job', '  640 toshy-config.service stop running\n', None, 'not-running',
     "(state 'inactive', a stop of it under way)", False),
    # A start queued behind the gate has not been refused.
    ('start job', '  641 toshy-config.service start waiting\n', 1, 'queued', None, False),
    # A 'nop' job is a job too: the marker does not count.
    ('nop job', '  642 toshy-config.service nop running\n', None, 'not-running',
     "(state 'inactive')", False),
]


@pytest.mark.parametrize('script_name', SCRIPTS)
@pytest.mark.parametrize('label, jobs, look, expected, detail, gamescope_line', MARKER_CASES,
                         ids=[case[0] for case in MARKER_CASES])
def test_refusal_marker_keeps_its_lines(tmp_path, script_name, label, jobs, look, expected,
                                        detail, gamescope_line):
    """The config service inactive and the gamescope refusal marker there: the marker counts
    only when the config service has no job of any type (its condition before this change);
    with a job listed, the closing line follows the job."""
    scratch = Scratch(tmp_path)
    scratch.answer('list-jobs', jobs, 0)
    scratch.answer('is-active', 'inactive\n', 3)
    if look is not None:
        scratch.look(look)
    scratch.refusal_marker()
    result = scratch.run(script_name)
    assert result.returncode == 0, (label, result.stdout, result.stderr)
    assert (GAMESCOPE_LINE in result.stdout) == gamescope_line, (label, result.stdout)
    assert ending(script_name, result) == expected, (label, result.stdout)
    if expected == 'not-running':
        assert_not_running_line(script_name, result, 'inactive', detail, label)


def long_job_list(config_line):
    """A 'list-jobs' table over 20000 bytes, padded as systemd pads it, with jobs of many
    other units of several types and name lengths (one very long name, one unit listed twice
    with a gap) and 'config_line' as its last line."""
    kinds = ('start', 'stop', 'verify-active', 'restart', 'reload')
    rows = []
    for index in range(90):
        unit = f'app-session-{index:03d}-{"abcdefg"[index % 7] * (1 + index % 4)}.service'
        rows.append((300 + index, unit, kinds[index % 5], 'waiting' if index % 3 else 'running'))
    rows.insert(47, (299, 'app-flatpak-org.example.' + 'Viewer' * 36 + '-4242.scope', 'start',
                      'running'))
    rows.insert(71, (298, rows[17][1], 'stop', 'waiting'))
    widths = [max(len(str(row[column])) for row in rows) for column in range(4)]
    table = ''.join(' '.join(str(cell).ljust(width) for cell, width in zip(row, widths))
                    .rstrip() + '\n' for row in rows)
    return table + config_line


@pytest.mark.parametrize('script_name', SCRIPTS)
def test_long_job_list_with_the_pattern_honoured(tmp_path, script_name):
    """A long list of other units' jobs ahead of the config's start job: with the config
    service's name honoured as the pattern, only its line comes back and the start is
    queued."""
    listing = long_job_list('2113 toshy-config.service start waiting\n')
    assert len(listing.encode()) > 20000
    scratch = Scratch(tmp_path)
    scratch.honour_patterns()
    scratch.answer('list-jobs', listing, 0)
    scratch.answer('is-active', 'inactive\n', 3)
    scratch.look(1)
    result = scratch.run(script_name)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ending(script_name, result) == 'queued', result.stdout
    assert LIST_JOBS + [CONFIG_UNIT] in scratch.calls()


@pytest.mark.parametrize('script_name', SCRIPTS)
def test_long_job_list_with_the_pattern_ignored(tmp_path, script_name):
    """A 'systemctl' that ignores the pattern and lists every job, the config's start job
    past the cut of 20000 bytes: the byte cut holds and the start is not counted."""
    listing = long_job_list('2113 toshy-config.service start waiting\n')
    assert listing.encode().index(b'2113 toshy-config.service') > 20000
    scratch = Scratch(tmp_path)
    scratch.answer('list-jobs', listing, 0)
    scratch.answer('is-active', 'inactive\n', 3)
    scratch.look(1)
    result = scratch.run(script_name)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ending(script_name, result) == 'not-running', result.stdout


def function_text(path, name):
    """The text of the shell function 'name' in 'path': from its 'name() {' line to the
    first line that is only '}'."""
    with open(path, encoding='utf-8') as script_file:
        lines = script_file.read().splitlines()
    start = lines.index(f'{name}() {{')
    end = lines.index('}', start)
    return '\n'.join(lines[start:end + 1])


def test_job_type_parser_copies_stay_in_step():
    """The two 'scripts/bin' copies of 'config_job_types' are the same text; the login
    kickstart's copy (its own 'systemctl' wrapper and unit variable) carries the same regular
    expressions, the same byte cut and the unit as the 'list-jobs' pattern."""
    import re
    start_copy = function_text(os.path.join(SCRIPTS_BIN, 'toshy-services-start.sh'),
                               'config_job_types')
    restart_copy = function_text(os.path.join(SCRIPTS_BIN, 'toshy-services-restart.sh'),
                                 'config_job_types')
    kickstart_copy = function_text(os.path.join(SHIPPED_DIR, 'scripts', 'toshy-login-kickstart.sh'),
                                   'config_job_types')
    assert start_copy == restart_copy
    regexes = re.findall(r'=~ (\S+)', start_copy)
    assert len(regexes) == 2, regexes
    assert re.findall(r'=~ (\S+)', kickstart_copy) == regexes, kickstart_copy
    for copy, unit in ((start_copy, 'toshy-config.service'), (kickstart_copy, '"$CONFIG_UNIT"')):
        assert 'head -c 20000' in copy, copy
        assert re.search(r'list-jobs --full --no-legend --no-pager \\\n\s+' + re.escape(unit)
                         + ' ', copy), copy
        assert '-n "$job_rest"' in copy, copy


# The login kickstart, with the stand-ins of the session environment gate's tests.

def test_kickstart_does_not_count_a_stop_job_as_a_queued_start():
    """The login kickstart restarts the services (the session monitor is not running); the
    config service is then inactive with a stop job listed: its line says the config is
    'inactive' after the start, not that its start is queued. With the gate activating at its
    first look and the config's stop job listed, it does not leave early saying the start is
    under way."""
    from tests.session_env_standins import GateWorld, step
    from tests.test_session_env_consumers import (_kickstart_world, _run_kickstart,
                                                  COMPANIONS, KDE_ENV)
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    list_jobs = 'list-jobs --full --no-legend --no-pager toshy-config.service'
    stop_jobs = ('  12 toshy-kwin-dbus.service start waiting\n'
                 '1931 toshy-config.service stop running\n')
    with GateWorld([step(0, KDE_ENV)]) as world:
        _kickstart_world(world, companions, gate_active='inactive', sessmon='inactive',
                         config_job='1931', extra={list_jobs: [stop_jobs, 0]})
        proc, calls, restarts = _run_kickstart(world)
    assert restarts == 1, (restarts, proc.stdout)
    assert "start is queued behind the" not in proc.stdout, proc.stdout
    assert "the config service is 'inactive' after the start" in proc.stdout, proc.stdout
    with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
        _kickstart_world(world, companions, gate_active='activating', sessmon='active',
                         config_job='1932',
                         extra={list_jobs: [stop_jobs.replace('1931', '1932'), 0]})
        proc, calls, restarts = _run_kickstart(world)
    assert 'still waits' not in proc.stdout, proc.stdout
    assert list_jobs.split() in calls, calls


def test_kickstart_counts_a_start_job_after_a_nop_job():
    """The login kickstart with the gate activating at its first look: a 'nop' job of the
    config service listed before its start job (or a reload-or-start job) still counts as the
    config's start under way, so it says the start still waits; a 'nop' job alone does not."""
    from tests.session_env_standins import GateWorld, step
    from tests.test_session_env_consumers import (_kickstart_world, _run_kickstart,
                                                  COMPANIONS)
    companions = {unit: ('loaded', 'active', 'success', 'enabled') for unit in COMPANIONS}
    list_jobs = 'list-jobs --full --no-legend --no-pager toshy-config.service'
    for jobs, waits in (('2210 toshy-config.service nop running\n'
                         '2211 toshy-config.service start waiting\n', True),
                        ('2212 toshy-config.service reload-or-start waiting\n', True),
                        ('2213 toshy-config.service nop running\n', False)):
        with GateWorld([step(0, ['XDG_SESSION_TYPE=tty'])]) as world:
            _kickstart_world(world, companions, gate_active='activating', sessmon='active',
                             config_job='2211', extra={list_jobs: [jobs, 0]})
            proc, calls, restarts = _run_kickstart(world)
        assert ('still waits' in proc.stdout) == waits, (jobs, proc.stdout)


# End of file #
