#!/usr/bin/env python3
"""
tests/kwin_reload_standins.py

Stand-in D-Bus tools for the tests of 'kwin-dbus-service/toshy_kwin_script_reload.py' and
of the reload step in 'kwin-dbus-service/toshy_kwin_script_setup.py'. Nothing here talks to
a real D-Bus service.

make_standin_bin() fills a folder with 'dbus-send', 'gdbus' and 'qdbus', each this file run
by the test interpreter through an absolute shebang. The stand-in reads the call from its
arguments in that tool's own form, logs it to the call log (one JSON list per call:
[tool, method, arg, ...]) and answers from the scenario file, in that tool's output format.

The scenario file (JSON) holds:
  "answers"         method name -> list of answers, used in turn; the last one repeats.
                    An answer is a list: ["ok", value], ["error", text] (exit 1, text on
                    stderr), ["timeout"] (sleeps far past any caller's limit) or
                    ["garbage", text] (exit 0, text on stdout as it is).
  "window_after_start"
                    a resource class: once start() was called, GetActiveWindow answers it
                    instead of its own answers (the reloaded script's report).
  "unload_lag"      how many isScriptLoaded calls after an unloadScript still answer true
                    (KWin drops an unloaded script only on its next event loop pass).
The state between calls (answers used, start seen, unload lag left) is in the state file.

Variables: FAKE_KWIN_SCENARIO (scenario file), FAKE_KWIN_STATE (state file),
FAKE_KWIN_LOG (call log).
"""
__version__ = '20261225'

import os
import sys
import json
import time

STANDIN_TOOLS = ('dbus-send', 'gdbus', 'qdbus')
PLASMA_CAPTION = 'Konsole \u2014 a "quoted" title'


def make_standin_bin(bin_dir: 'str') -> 'str':
    os.makedirs(bin_dir, exist_ok=True)
    standin_path = os.path.abspath(__file__)
    for tool in STANDIN_TOOLS:
        tool_path = os.path.join(bin_dir, tool)
        with open(tool_path, 'w') as tool_file:
            tool_file.write(f'#!{sys.executable}\n'
                            f'import sys\n'
                            f'sys.dont_write_bytecode = True\n'
                            f'sys.path.insert(0, {os.path.dirname(standin_path)!r})\n'
                            f'import kwin_reload_standins\n'
                            f'sys.exit(kwin_reload_standins.run_standin({tool!r}, sys.argv[1:]))\n')
        os.chmod(tool_path, 0o755)
    return bin_dir


def parse_call(tool: 'str', args: 'list') -> 'tuple':
    """(destination, object path, method, method arguments) from a tool's arguments."""
    if tool == 'dbus-send':
        dest = next(arg.split('=', 1)[1] for arg in args if arg.startswith('--dest='))
        plain = [arg for arg in args if not arg.startswith('--')]
        path, member = plain[0], plain[1]
        values = [arg.split(':', 1)[1] for arg in plain[2:]]
    elif tool == 'gdbus':
        assert args[0] == 'call', args
        dest = args[args.index('--dest') + 1]
        path = args[args.index('--object-path') + 1]
        member_index = args.index('--method') + 1
        member = args[member_index]
        values = args[member_index + 1:]
    else:
        dest, path, member = args[0], args[1], args[2]
        values = args[3:]
    return dest, path, member.rsplit('.', 1)[-1], values


def format_scalar(tool: 'str', value) -> 'str':
    if isinstance(value, bool):
        text, dbus_type = ('true' if value else 'false'), 'boolean'
    else:
        text, dbus_type = str(int(value)), 'int32'
    if tool == 'dbus-send':
        return (f'method return time=1766450000.1 sender=:1.7 -> destination=:1.99 serial=41 '
                f'reply_serial=2\n   {dbus_type} {text}\n')
    if tool == 'gdbus':
        return f'({text},)\n'
    return f'{text}\n'


def format_void(tool: 'str') -> 'str':
    if tool == 'dbus-send':
        return ('method return time=1766450000.2 sender=:1.7 -> destination=:1.99 serial=42 '
                'reply_serial=2\n')
    if tool == 'gdbus':
        return '()\n'
    return ''


def format_window(tool: 'str', resource_class: 'str') -> 'str':
    return format_entries(tool, [
        ('caption', PLASMA_CAPTION), ('resource_class', resource_class),
        ('resource_name', resource_class.rsplit('.', 1)[-1].lower()),
        ('has_window', resource_class != 'NO_DATA')])


def format_entries(tool: 'str', entries: 'list') -> 'str':
    """A GetActiveWindow reply (strings and booleans) with the entries in the given order"""
    if tool == 'dbus-send':
        lines = ['method return time=1766450000.3 sender=:1.9 -> destination=:1.99 serial=8 '
                 'reply_serial=2', '   array [']
        for key, value in entries:
            shown = str(value).lower() if isinstance(value, bool) else f'"{value}"'
            dbus_type = 'boolean' if isinstance(value, bool) else 'string'
            lines += ['      dict entry(', f'         string "{key}"',
                      f'         variant             {dbus_type} {shown}', '      )']
        lines.append('   ]')
        return '\n'.join(lines) + '\n'
    if tool == 'gdbus':
        parts = []
        for key, value in entries:
            if isinstance(value, bool):
                quoted = str(value).lower()
            else:
                quoted = f'"{value}"' if "'" in value else f"'{value}'"
            parts.append(f"'{key}': <{quoted}>")
        return '({' + ', '.join(parts) + '},)\n'
    return ''.join(f'{key}: {str(value).lower() if isinstance(value, bool) else value}\n'
                   for key, value in entries)


def _load_json(path: 'str', default):
    try:
        with open(path) as json_file:
            return json.load(json_file)
    except (OSError, ValueError):
        return default


def run_standin(tool: 'str', args: 'list') -> 'int':
    scenario = _load_json(os.environ['FAKE_KWIN_SCENARIO'], {})
    state_path = os.environ['FAKE_KWIN_STATE']
    state = _load_json(state_path, {'used': {}, 'started': False, 'lag_left': 0})
    dest, path, method, values = parse_call(tool, args)
    with open(os.environ['FAKE_KWIN_LOG'], 'a') as log_file:
        log_file.write(json.dumps([tool, method, path] + values) + '\n')

    answers = scenario.get('answers', {}).get(method) or [['ok', None]]
    used = state['used'].get(method, 0)
    answer = answers[min(used, len(answers) - 1)]
    state['used'][method] = used + 1

    if method == 'GetActiveWindow' and state['started'] and scenario.get('window_after_start'):
        answer = ['ok', scenario['window_after_start']]
    if method == 'unloadScript' and answer[0] == 'ok' and answer[1] in (None, True):
        state['lag_left'] = int(scenario.get('unload_lag', 0))
    if method == 'isScriptLoaded' and answer[0] == 'ok' and answer[1] is None:
        answer = ['ok', state['lag_left'] > 0]
        state['lag_left'] = max(0, state['lag_left'] - 1)
    if method == 'start' and answer[0] == 'ok':
        state['started'] = True

    with open(state_path, 'w') as state_file:
        json.dump(state, state_file)

    kind = answer[0]
    if kind == 'timeout':
        time.sleep(30)
        return 0
    if kind == 'error':
        sys.stderr.write(answer[1] + '\n')
        return 1
    if kind == 'garbage':
        sys.stdout.write(answer[1])
        return 0
    value = answer[1]
    if method == 'GetActiveWindow':
        sys.stdout.write(format_window(tool, value if value is not None else 'NO_DATA'))
    elif method == 'start':
        sys.stdout.write(format_void(tool))
    elif method == 'loadScript':
        sys.stdout.write(format_scalar(tool, 4 if value is None else value))
    else:
        sys.stdout.write(format_scalar(tool, True if value is None else value))
    return 0


# End of file #
