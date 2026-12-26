#!/usr/bin/env python3
"""
tests/test_polo_dbus_service.py

Tests for the Toshy Polo D-Bus service's reader of the state file published by
the Polo provider 'toshy-window-info' ('polo-dbus-service/toshy_polo_state.py'),
which answers 'GetActiveWindow' in a Polo (MATE on Wayland) session.

The reader module uses only the standard library, so these tests import it
directly: no D-Bus, no pywayland, no compositor. The service script itself is
not imported (it connects to D-Bus and renames its process when it runs).

Runnable standalone (accumulates a score in main) and collectable by
pytest (test functions assert, and return True for the standalone score).
"""
__version__ = '20261213'

import os
import sys
import json
import time
import atexit
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

sys.path.insert(0, os.path.join(SHIPPED_DIR, 'polo-dbus-service'))

import toshy_polo_state as polo_state

LOG_PFX = 'TOSHY_POLO_DBUS_SVC'
PROBLEM_START = 'No Polo window information: '


class LogRecorder:
    def __init__(self):
        self.info_lines = []
        self.error_lines = []

    def info(self, text):
        self.info_lines.append(text)

    def error(self, text):
        self.error_lines.append(text)


def _report(label_str: str, ok: bool) -> bool:
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label_str}")
    return ok


# The reader requires that the provider pid runs a program named 'toshy-window-info', so the
# states below name a long-lived stand-in process with that name in its command line.
STAND_IN_ARGS = [sys.executable, '-c', 'import time; time.sleep(600)', 'stand-in/toshy-window-info']
STAND_IN_READY_SECS = 30
_stand_in_procs = []

# The command line check as the reader does it, kept before any test replaces it in the module
_runs_provider = polo_state.pid_runs_provider


def _start_stand_in(args: 'list[str]') -> 'subprocess.Popen':
    """Start a stand-in and wait until its '/proc/<pid>/cmdline' names the provider. Popen can
    return before the new program's command line is in place (it still shows the parent's, or
    nothing), and a reader asked in that window rightly answers that the pid is not the provider."""
    stand_in = subprocess.Popen(args)
    deadline = time.monotonic() + STAND_IN_READY_SECS
    while not _runs_provider(stand_in.pid):
        exit_status = stand_in.poll()
        if exit_status is not None or time.monotonic() > deadline:
            stand_in.kill()
            stand_in.wait()
            ending = 'still running' if exit_status is None else f'exited with status {exit_status}'
            raise AssertionError(f"stand-in pid {stand_in.pid} did not show '{polo_state.PROVIDER_NAME}' "
                                 f"in '/proc/{stand_in.pid}/cmdline' within {STAND_IN_READY_SECS} s "
                                 f"({ending})")
        time.sleep(0.005)
    return stand_in


def _stand_in_pid() -> int:
    if not _stand_in_procs:
        stand_in = _start_stand_in(STAND_IN_ARGS)
        _stand_in_procs.append(stand_in)
        atexit.register(lambda: (stand_in.kill(), stand_in.wait()))
    return _stand_in_procs[0].pid


def _state(**changes) -> dict:
    content = {
        'format': 1, 'provider_pid': _stand_in_pid(), 'provider_version': '20261129',
        'pywayland_version': '0.4.19', 'status': 'active', 'reason': '',
        'app_id': 'org.mate.Terminal', 'title': 'Terminal', 'window_pid': 2345,
        'updated_unix': 1764400000.123,
    }
    content.update(changes)
    return content


def _write_atomic(path: str, content) -> None:
    """Publish like the provider: temporary file in the same folder, then os.replace."""
    text = content if isinstance(content, str) else json.dumps(content)
    temp_path = path + '.tmp'
    with open(temp_path, 'w', encoding='utf-8') as temp_file:
        temp_file.write(text)
    os.replace(temp_path, path)


def _reader(folder: str):
    log = LogRecorder()
    path = os.path.join(folder, 'state.json')
    return polo_state.PoloStateReader(path, LOG_PFX, log.info, log.error), path, log


def _strings_only(answer) -> bool:
    return (isinstance(answer, dict) and sorted(answer) == ['app_id', 'problem', 'title']
            and all(type(value) is str for value in answer.values()))


def _is_placeholder(answer) -> bool:
    """The placeholders, with a 'problem' entry saying why there is no window information."""
    return (_strings_only(answer) and answer['app_id'] == polo_state.ERR_NO_POLO_APP_CLASS
            and answer['title'] == polo_state.ERR_NO_POLO_WDW_TITLE
            and answer['problem'].startswith(PROBLEM_START))


def _logged_problem(error_line: str) -> str:
    """The problem text of an error line, without the log prefix."""
    return error_line[len(f'{LOG_PFX}: '):]


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    child.wait()
    return child.pid


def _answer_for(content) -> 'tuple[dict, list]':
    with tempfile.TemporaryDirectory() as folder:
        reader, path, log = _reader(folder)
        _write_atomic(path, content)
        return reader.get_active_window(), log.error_lines


def test_active_state() -> bool:
    print('\n--- fresh active state gives the window ---')
    answer, errors = _answer_for(_state())
    all_ok = _report('answer is app_id and title of the window',
                     answer == {'app_id': 'org.mate.Terminal', 'title': 'Terminal', 'problem': ''})
    all_ok = _report('answer holds only strings', _strings_only(answer)) and all_ok
    all_ok = _report('problem entry is empty', answer['problem'] == '') and all_ok
    all_ok = _report('no problem logged', errors == []) and all_ok
    assert all_ok
    return all_ok


def test_no_window_state() -> bool:
    print('\n--- no_window gives empty strings ---')
    answer, errors = _answer_for(_state(status='no_window', app_id='', title='', window_pid=0))
    all_ok = _report('answer is empty strings, problem entry empty',
                     answer == {'app_id': '', 'title': '', 'problem': ''})
    # Leftover values in a no_window file are not used
    answer, _ = _answer_for(_state(status='no_window', app_id='leftover', title='leftover'))
    all_ok = _report('leftover app_id/title ignored for no_window',
                     answer == {'app_id': '', 'title': '', 'problem': ''}) and all_ok
    all_ok = _report('no problem logged', errors == []) and all_ok
    assert all_ok
    return all_ok


def test_unavailable_each_reason() -> bool:
    print('\n--- unavailable gives the placeholders and names the reason ---')
    all_ok = True
    for reason in ('global_missing', 'no_wayland', 'protocol_modules', 'pywayland_missing',
                   'some_future_reason', ''):
        answer, errors = _answer_for(_state(status='unavailable', reason=reason, app_id='', title=''))
        all_ok = _report(f"reason '{reason}': placeholder answer", _is_placeholder(answer)) and all_ok
        all_ok = _report(f"reason '{reason}': one line naming the reason and the state file",
                         len(errors) == 1 and f"reason '{reason}'" in errors[0]
                         and 'state.json' in errors[0] and 'trusted-components' in errors[0]) and all_ok
        all_ok = _report(f"reason '{reason}': problem entry is the logged text",
                         len(errors) == 1 and answer['problem'] == _logged_problem(errors[0])) and all_ok
        hint = polo_state.REASON_HINTS.get(reason)
        if hint:
            all_ok = _report(f"reason '{reason}': reason hint included", hint in errors[0]) and all_ok
    assert all_ok
    return all_ok


def test_missing_file() -> bool:
    print('\n--- missing file gives the placeholders ---')
    with tempfile.TemporaryDirectory() as folder:
        reader, path, log = _reader(folder)
        answer = reader.get_active_window()
        all_ok = _report('placeholder answer', _is_placeholder(answer))
        all_ok = _report('one line saying the file is missing',
                         len(log.error_lines) == 1 and 'is missing' in log.error_lines[0]
                         and f"'{path}'" in log.error_lines[0]) and all_ok
        all_ok = _report('problem entry is the logged text',
                         answer['problem'] == _logged_problem(log.error_lines[0])
                         and 'is missing' in answer['problem']) and all_ok
        all_ok = _report('nothing was read', reader.read_count == 0) and all_ok
        # The file appears later: picked up on the next call
        _write_atomic(path, _state())
        answer = reader.get_active_window()
        all_ok = _report('file appearing later is picked up',
                         answer == {'app_id': 'org.mate.Terminal', 'title': 'Terminal', 'problem': ''}) and all_ok
        all_ok = _report('one line saying the provider is available',
                         len(log.info_lines) == 1 and 'is available' in log.info_lines[0]) and all_ok
    assert all_ok
    return all_ok


def test_unparsable_and_bad_shapes() -> bool:
    print('\n--- unparsable or wrongly shaped files give the placeholders ---')
    all_ok = True
    for label, content, expected_text in (
            ('truncated JSON', '{"format": 1, "status": "act', 'cannot be parsed'),
            ('empty file', '', 'cannot be parsed'),
            ('not UTF-8', '\udcff', None),
            ('JSON list', '[1, 2]', 'does not hold a JSON object'),
            ('JSON string', '"active"', 'does not hold a JSON object'),
            ('unknown status', json.dumps(_state(status='focused')), "unknown status 'focused'"),
            ('status not a string', json.dumps(_state(status=['active'])), 'unknown status'),
            ('provider_pid missing', json.dumps({k: v for k, v in _state().items() if k != 'provider_pid'}),
             'no valid provider_pid'),
            ('provider_pid a string', json.dumps(_state(provider_pid=str(_stand_in_pid()))), 'no valid provider_pid'),
            ('provider_pid zero', json.dumps(_state(provider_pid=0)), 'no valid provider_pid'),
            ('provider_pid true', json.dumps(_state(provider_pid=True)), 'no valid provider_pid'),
            ('provider_pid huge', json.dumps(_state(provider_pid=2 ** 80)), 'is not running')):
        if label == 'not UTF-8':
            with tempfile.TemporaryDirectory() as folder:
                reader, path, log = _reader(folder)
                with open(path, 'wb') as raw_file:
                    raw_file.write(b'\xff\xfe{"format": 1}')
                answer, errors = reader.get_active_window(), log.error_lines
            expected_text = 'cannot be parsed'
        else:
            answer, errors = _answer_for(content)
        all_ok = _report(f'{label}: placeholder answer', _is_placeholder(answer)) and all_ok
        all_ok = _report(f"{label}: logged '{expected_text}'",
                         len(errors) == 1 and expected_text in errors[0]) and all_ok
    assert all_ok
    return all_ok


def test_parse_failures_recover() -> bool:
    print('\n--- files that fail to parse never raise, and a good file afterwards is read ---')
    all_ok = True
    deep_text = '[' * 60000
    all_ok = _report('nested test file is 60000 characters, under the size limit',
                     len(deep_text) == 60000 and len(deep_text) <= polo_state.STATE_MAX_BYTES) and all_ok
    for label, content, expected_text in (
            ('60000 nested brackets', deep_text, 'cannot be parsed'),
            ('top-level list', '[{"format": 1}]', 'does not hold a JSON object'),
            ('top-level string', '"state"', 'does not hold a JSON object'),
            ('top-level number', '12345', 'does not hold a JSON object')):
        with tempfile.TemporaryDirectory() as folder:
            reader, path, log = _reader(folder)
            _write_atomic(path, content)
            try:
                answers = [reader.get_active_window() for _ in range(3)]
                raised = ''
            except Exception as reader_exc:     # RecursionError for the nested file before the fix
                answers, raised = [], type(reader_exc).__name__
            all_ok = _report(f'{label}: no exception{" (raised " + raised + ")" if raised else ""}',
                             not raised) and all_ok
            all_ok = _report(f'{label}: placeholder answer on every call',
                             len(answers) == 3 and all(_is_placeholder(answer) for answer in answers)) and all_ok
            all_ok = _report(f"{label}: one line saying '{expected_text}'",
                             len(log.error_lines) == 1 and expected_text in log.error_lines[0]) and all_ok
            all_ok = _report(f'{label}: never says the file was not read yet',
                             not any('was not read yet' in line for line in log.error_lines)) and all_ok
            _write_atomic(path, _state())
            try:
                recovered = reader.get_active_window()
            except Exception:
                recovered = None
            all_ok = _report(f'{label}: good file written afterwards is picked up',
                             recovered == {'app_id': 'org.mate.Terminal', 'title': 'Terminal', 'problem': ''}) and all_ok
    assert all_ok
    return all_ok


def test_too_large_file() -> bool:
    print('\n--- a file over the size limit is not parsed ---')
    big_title = 'x' * (polo_state.STATE_MAX_BYTES + 10)
    answer, errors = _answer_for(_state(title=big_title))
    all_ok = _report('placeholder answer', _is_placeholder(answer))
    all_ok = _report('logged the size limit', len(errors) == 1 and 'larger than' in errors[0]) and all_ok
    # Exactly at the limit is still read
    at_limit = json.dumps(_state(title=''))
    at_limit = json.dumps(_state(title='y' * (polo_state.STATE_MAX_BYTES - len(at_limit))))
    all_ok = _report('test file is exactly at the limit',
                     len(at_limit.encode()) == polo_state.STATE_MAX_BYTES) and all_ok
    answer, errors = _answer_for(at_limit)
    all_ok = _report('file exactly at the limit is read', answer['app_id'] == 'org.mate.Terminal'
                     and errors == []) and all_ok
    assert all_ok
    return all_ok


def test_wrong_format() -> bool:
    print('\n--- format other than the integer 1 gives the placeholders ---')
    all_ok = True
    for label, value in (('format 2', 2), ('format "1"', '1'), ('format true', True),
                         ('format 1.0', 1.0), ('format null', None)):
        answer, errors = _answer_for(_state(format=value))
        all_ok = _report(f'{label}: placeholder answer', _is_placeholder(answer)) and all_ok
        all_ok = _report(f'{label}: logged the format', len(errors) == 1 and 'has format' in errors[0]) and all_ok
    answer, errors = _answer_for({k: v for k, v in _state().items() if k != 'format'})
    all_ok = _report('format missing: placeholder answer', _is_placeholder(answer)) and all_ok
    assert all_ok
    return all_ok


def test_dead_provider_pid() -> bool:
    print('\n--- dead provider_pid makes the file stale ---')
    dead_pid = _dead_pid()
    all_ok = _report(f'pid {dead_pid} is really gone', not os.path.exists(f'/proc/{dead_pid}'))
    for status in ('active', 'no_window'):
        answer, errors = _answer_for(_state(provider_pid=dead_pid, status=status))
        all_ok = _report(f'{status} with dead pid: placeholder answer', _is_placeholder(answer)) and all_ok
        all_ok = _report(f'{status} with dead pid: logged stale and the pid',
                         len(errors) == 1 and 'is stale' in errors[0] and str(dead_pid) in errors[0]) and all_ok
        all_ok = _report(f'{status} with dead pid: problem entry is the logged text',
                         len(errors) == 1 and answer['problem'] == _logged_problem(errors[0])) and all_ok
    # A provider that dies while its file stays unchanged is noticed without a re-read
    with tempfile.TemporaryDirectory() as folder:
        reader, path, log = _reader(folder)
        child = _start_stand_in(STAND_IN_ARGS[:2] + ['import time; time.sleep(30)'] + STAND_IN_ARGS[3:])
        try:
            _write_atomic(path, _state(provider_pid=child.pid))
            first = reader.get_active_window()
        finally:
            child.kill()
            child.wait()
        second = reader.get_active_window()
        all_ok = _report('alive provider: window answer', first['app_id'] == 'org.mate.Terminal') and all_ok
        all_ok = _report('same file after the provider died: placeholder answer',
                         _is_placeholder(second)) and all_ok
        all_ok = _report('file read once for both calls', reader.read_count == 1) and all_ok
    assert all_ok
    return all_ok


def test_provider_identity() -> bool:
    print('\n--- a live pid must also be the provider; the check is cached by /proc identity ---')
    # A live process that is not the provider (this test process): stale
    answer, errors = _answer_for(_state(provider_pid=os.getpid()))
    all_ok = _report('live pid that is not the provider: placeholder answer', _is_placeholder(answer))
    all_ok = _report('live pid that is not the provider: logged stale and the pid',
                     len(errors) == 1 and 'is stale' in errors[0] and str(os.getpid()) in errors[0]) and all_ok
    saved_identity, saved_runs = polo_state.proc_identity, polo_state.pid_runs_provider
    cmdline_checks = []

    def counting_runs(pid):
        cmdline_checks.append(pid)
        return saved_runs(pid)
    try:
        # '/proc/<pid>' cannot be checked: stale
        polo_state.proc_identity = lambda pid: None
        answer, errors = _answer_for(_state())
        all_ok = _report('pid whose /proc folder cannot be checked: placeholder answer',
                         _is_placeholder(answer) and 'is stale' in errors[0]) and all_ok
        polo_state.proc_identity = saved_identity

        # '/proc/<pid>/cmdline' cannot be read: stale
        def refusing_open(path, *args, **kwargs):
            if str(path).startswith('/proc/'):
                raise PermissionError(13, 'Permission denied', path)
            return open(path, *args, **kwargs)
        polo_state.open = refusing_open
        try:
            answer, errors = _answer_for(_state())
        finally:
            del polo_state.open
        all_ok = _report('pid whose command line cannot be read: placeholder answer',
                         _is_placeholder(answer) and 'is stale' in errors[0]) and all_ok

        # The command line is read once per file read and when the /proc identity changes
        polo_state.pid_runs_provider = counting_runs
        with tempfile.TemporaryDirectory() as folder:
            reader, path, log = _reader(folder)
            _write_atomic(path, _state())
            answers = [reader.get_active_window() for _ in range(1000)]
            all_ok = _report('1000 calls on one file: provider answer each time',
                             all(answer['app_id'] == 'org.mate.Terminal' for answer in answers)) and all_ok
            all_ok = _report('1000 calls on one file: one command line check', len(cmdline_checks) == 1) and all_ok
            pid, identity = reader.provider_identity
            reader.provider_identity = (pid, (identity[0] + 1, identity[1]))
            reader.get_active_window()
            all_ok = _report('changed /proc identity: checked again', len(cmdline_checks) == 2) and all_ok
            _write_atomic(path, _state(app_id='other', title='Other'))
            reader.get_active_window()
            all_ok = _report('replaced file: checked again', len(cmdline_checks) == 3) and all_ok
            all_ok = _report('no problem logged', log.error_lines == []) and all_ok
        stand_in_identity = polo_state.proc_identity(_stand_in_pid())
        all_ok = _report('/proc identity of a live process is stable',
                         stand_in_identity is not None
                         and polo_state.proc_identity(_stand_in_pid()) == stand_in_identity) and all_ok
        all_ok = _report('two processes have different /proc identities',
                         polo_state.proc_identity(os.getpid()) != stand_in_identity) and all_ok
    finally:
        polo_state.proc_identity, polo_state.pid_runs_provider = saved_identity, saved_runs
    assert all_ok
    return all_ok


def test_pid_reuse_during_command_line_read() -> bool:
    print('\n--- a pid reused while its command line is read counts as not running ---')
    saved_identity, saved_runs = polo_state.proc_identity, polo_state.pid_runs_provider
    events = []
    identities = iter([('old process', 1), ('new process', 2)])

    def changing_identity(pid):
        identity = next(identities, ('new process', 2))
        events.append(('identity', identity))
        return identity

    def provider_command_line(pid):
        events.append(('command line', pid))
        return True
    try:
        polo_state.proc_identity = changing_identity
        polo_state.pid_runs_provider = provider_command_line
        with tempfile.TemporaryDirectory() as folder:
            reader, path, log = _reader(folder)
            _write_atomic(path, _state())
            answer = reader.get_active_window()
    finally:
        polo_state.proc_identity, polo_state.pid_runs_provider = saved_identity, saved_runs
    all_ok = _report('identity read, command line read, identity read again',
                     [kind for kind, _ in events] == ['identity', 'command line', 'identity'])
    all_ok = _report('changed identity: placeholder answer', _is_placeholder(answer)) and all_ok
    all_ok = _report('changed identity: logged stale',
                     len(log.error_lines) == 1 and 'is stale' in log.error_lines[0]) and all_ok
    all_ok = _report('changed identity: nothing cached', reader.provider_identity is None) and all_ok
    assert all_ok
    return all_ok


def test_non_string_values() -> bool:
    print('\n--- non-string app_id/title in the file become strings ---')
    all_ok = True
    for label, value, expected in (
            ('null', None, ''), ('integer', 42, ''), ('float', 1.5, ''), ('true', True, ''),
            ('list', ['org.mate.Terminal'], ''), ('object', {'name': 'x'}, ''),
            ('NUL inside', 'ab\x00cd', 'abcd'), ('lone surrogate', '\ud800tail', '?tail'),
            ('non-ASCII', 'Fenêtre ✓', 'Fenêtre ✓')):
        answer, errors = _answer_for(_state(app_id=value, title=value))
        all_ok = _report(f'{label}: only strings', _strings_only(answer)) and all_ok
        all_ok = _report(f'{label}: value {expected!r}',
                         answer == {'app_id': expected, 'title': expected, 'problem': ''}) and all_ok
        # Lone surrogates and NUL must also survive UTF-8 encoding for D-Bus
        all_ok = _report(f'{label}: encodes as UTF-8 without NUL',
                         all('\x00' not in v and v.encode('utf-8') is not None for v in answer.values())) and all_ok
    # Missing keys
    content = {k: v for k, v in _state().items() if k not in ('app_id', 'title')}
    answer, _ = _answer_for(content)
    all_ok = _report('missing app_id/title: empty strings', answer == {'app_id': '', 'title': '', 'problem': ''}) and all_ok
    # bytes cannot come from JSON, but the conversion handles them too
    all_ok = _report('bytes are decoded with replacement',
                     polo_state.as_text(b'ab\xffc') == 'ab\ufffdc') and all_ok
    assert all_ok
    return all_ok


def test_replaced_file_is_picked_up() -> bool:
    print('\n--- a file replaced between two reads gives the new content ---')
    with tempfile.TemporaryDirectory() as folder:
        reader, path, log = _reader(folder)
        _write_atomic(path, _state(app_id='alphaterm', title='Alpha window'))
        first = reader.get_active_window()
        first_stat = os.stat(path)
        # Same size and same modification time: the new inode alone must trigger the re-read
        _write_atomic(path, _state(app_id='betaterm_', title='Beta window_'))
        os.utime(path, ns=(first_stat.st_atime_ns, first_stat.st_mtime_ns))
        second_stat = os.stat(path)
        same_but_inode = (second_stat.st_size == first_stat.st_size
                          and second_stat.st_mtime_ns == first_stat.st_mtime_ns
                          and second_stat.st_ino != first_stat.st_ino)
        second = reader.get_active_window()
        _write_atomic(path, _state(status='no_window', app_id='', title=''))
        third = reader.get_active_window()
        all_ok = _report('first answer', first == {'app_id': 'alphaterm', 'title': 'Alpha window', 'problem': ''})
        all_ok = _report('replacement differs only by inode', same_but_inode) and all_ok
        all_ok = _report('second answer after replace', second == {'app_id': 'betaterm_', 'title': 'Beta window_', 'problem': ''}) and all_ok
        all_ok = _report('third answer after replace', third == {'app_id': '', 'title': '', 'problem': ''}) and all_ok
        all_ok = _report('three reads', reader.read_count == 3) and all_ok
        # Rewritten in place (same inode) with a new modification time
        with open(path, 'w') as same_file:
            same_file.write(json.dumps(_state(app_id='gammaterm', title='Gamma')))
        os.utime(path, ns=(time.time_ns(), time.time_ns() + 5_000_000))
        fourth = reader.get_active_window()
        all_ok = _report('in-place rewrite with new mtime is picked up',
                         fourth == {'app_id': 'gammaterm', 'title': 'Gamma', 'problem': ''}) and all_ok
        all_ok = _report('no problem logged', log.error_lines == []) and all_ok
    assert all_ok
    return all_ok


def test_unchanged_file_not_reread() -> bool:
    print('\n--- an unchanged file is not read again ---')
    with tempfile.TemporaryDirectory() as folder:
        reader, path, log = _reader(folder)
        _write_atomic(path, _state())
        answers = [reader.get_active_window() for _ in range(1000)]
        all_ok = _report('1000 calls, one read', reader.read_count == 1)
        all_ok = _report('all answers equal', all(answer == answers[0] for answer in answers)) and all_ok
        all_ok = _report('available logged once', len(log.info_lines) == 1) and all_ok
        # An unchanged bad file is not re-read either
        _write_atomic(path, '{broken')
        for _ in range(100):
            reader.get_active_window()
        all_ok = _report('bad file: 100 calls, one more read', reader.read_count == 2) and all_ok
        all_ok = _report('bad file: logged once', len(log.error_lines) == 1) and all_ok
    assert all_ok
    return all_ok


def test_diagnostic_lines() -> bool:
    print('\n--- one line per change, a reminder at the interval, one line on recovery ---')
    saved_interval = polo_state.REMINDER_SECS
    try:
        with tempfile.TemporaryDirectory() as folder:
            reader, path, log = _reader(folder)
            for _ in range(5):
                reader.get_active_window()
            all_ok = _report('missing: one line for five calls', len(log.error_lines) == 1)
            polo_state.REMINDER_SECS = 0
            reminded = reader.get_active_window()
            all_ok = _report('reminder after the interval',
                             len(log.error_lines) == 2 and '(reminder)' in log.error_lines[1]) and all_ok
            all_ok = _report('problem entry has no reminder prefix',
                             reminded['problem'] == _logged_problem(log.error_lines[0])) and all_ok
            polo_state.REMINDER_SECS = saved_interval
            _write_atomic(path, _state(status='unavailable', reason='global_missing', app_id='', title=''))
            reader.get_active_window()
            reader.get_active_window()
            all_ok = _report('change to unavailable: one new line', len(log.error_lines) == 3) and all_ok
            _write_atomic(path, _state())
            reader.get_active_window()
            _write_atomic(path, _state(app_id='other', title='Other'))
            reader.get_active_window()
            _write_atomic(path, _state(status='no_window', app_id='', title=''))
            reader.get_active_window()
            all_ok = _report('recovery: one available line, focus changes add none',
                             len(log.info_lines) == 1 and len(log.error_lines) == 3) and all_ok
            all_ok = _report('available line names pid and versions',
                             f'pid {_stand_in_pid()}' in log.info_lines[0] and "'0.4.19'" in log.info_lines[0]) and all_ok
            reader.periodic_check()
            all_ok = _report('periodic check keeps its timer', reader.periodic_check() is True) and all_ok
    finally:
        polo_state.REMINDER_SECS = saved_interval
    assert all_ok
    return all_ok


def test_state_file_path() -> bool:
    print('\n--- state file path follows an absolute XDG_RUNTIME_DIR, else /run/user/<uid> ---')
    saved = os.environ.get('XDG_RUNTIME_DIR')
    try:
        os.environ['XDG_RUNTIME_DIR'] = '/somewhere/runtime'
        with_var = polo_state.state_file_path()
        os.environ['XDG_RUNTIME_DIR'] = 'relative/runtime'
        relative_var = polo_state.state_file_path()
        os.environ['XDG_RUNTIME_DIR'] = ''
        empty_var = polo_state.state_file_path()
        del os.environ['XDG_RUNTIME_DIR']
        without_var = polo_state.state_file_path()
    finally:
        if saved is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = saved
    all_ok = _report('with XDG_RUNTIME_DIR', with_var == '/somewhere/runtime/toshy-window-info/state.json')
    all_ok = _report('without XDG_RUNTIME_DIR',
                     without_var == f'/run/user/{os.getuid()}/toshy-window-info/state.json') and all_ok
    all_ok = _report('relative or empty XDG_RUNTIME_DIR falls back like the provider',
                     relative_var == without_var and empty_var == without_var) and all_ok
    assert all_ok
    return all_ok


def main() -> int:
    test_functions = [
        test_active_state,
        test_no_window_state,
        test_unavailable_each_reason,
        test_missing_file,
        test_unparsable_and_bad_shapes,
        test_parse_failures_recover,
        test_too_large_file,
        test_wrong_format,
        test_dead_provider_pid,
        test_provider_identity,
        test_pid_reuse_during_command_line_read,
        test_non_string_values,
        test_replaced_file_is_picked_up,
        test_unchanged_file_not_reread,
        test_diagnostic_lines,
        test_state_file_path,
    ]
    results_lst = []
    for test_function in test_functions:
        try:
            results_lst.append(test_function())
        except AssertionError:
            results_lst.append(False)
        except Exception as test_exc:
            print(f'  [FAIL] {test_function.__name__} raised {type(test_exc).__name__}: {test_exc}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
