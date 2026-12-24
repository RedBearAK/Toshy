#!/usr/bin/env python3
"""
tests/plasma_dbus_standins.py

Stand-in programs for the tests of the Plasma shortcut scripts ('scripts/plasma-shortcut-keys.sh',
'scripts/plasma-task-switcher-fixer.sh', 'scripts/kglobalaccel-current-app.sh') and of the KDE
Meta key tweak in 'setup_toshy.py'. Nothing here talks to a real D-Bus service.

make_standin_bin() fills a folder that becomes the whole PATH of the script under test:
- 'gdbus', 'busctl' and 'python3' are one stand-in program (this file, run by the test
  interpreter through an absolute shebang) that keeps a small shortcut registry in a JSON
  state file, answers 'shortcutKeys', 'defaultShortcutKeys', 'allActionsForComponent' and
  'setForeignShortcutKeys' from it in each tool's own output format, and logs every call;
- 'kwriteconfig5', 'kwriteconfig6', 'pgrep', 'killall', 'kstart5', 'kglobalaccel5',
  'qdbus6', 'dbus-send' and 'sleep' are recorders that log their arguments and exit 0;
- plain tools the scripts need ('bash', 'grep', 'sed', 'awk', 'sort', ...) are links to the
  real ones. A real 'gdbus', 'busctl', 'python3', 'qdbus*', 'dbus-send' or 'kwriteconfig*' is
  never linked (checked), and the tests also point DBUS_SESSION_BUS_ADDRESS at a socket
  that does not exist, so a missed stand-in fails instead of reaching the desktop session.

The stand-in reads these variables:
  FAKE_PLASMA_STATE   the JSON state file: {"keys": {...}, "defaults": {...}}, each mapping
                      'component|action' to a list of keys (a key is a list of ints)
  FAKE_PLASMA_LOG     the call log, one JSON list per call: [tool, arg, arg, ...]
  FAKE_FAIL_TOOLS     comma-separated tools that fail every call (exit 1); for python3
                      every call but the 'import dbus' check
  FAKE_IGNORE_SET     '|'-separated action names whose set calls change nothing, the way
                      the real service treats a name it does not know
  FAKE_NO_DBUS_MODULE when set, 'python3 -c "import dbus"' fails
"""
__version__ = '20261223'

import os
import sys
import ast
import json
import shutil

STANDIN_TOOLS = ('gdbus', 'busctl', 'python3')
RECORDER_TOOLS = ('kwriteconfig5', 'kwriteconfig6', 'pgrep', 'killall', 'kstart5',
                    'kglobalaccel5', 'qdbus6', 'dbus-send', 'sleep')
REAL_TOOLS = ('bash', 'env', 'grep', 'sed', 'awk', 'sort', 'tr', 'cut', 'cat', 'dirname',
                'mktemp', 'rm', 'head', 'tail', 'wc')
NEVER_REAL = ('gdbus', 'busctl', 'python3', 'python', 'qdbus', 'qdbus6', 'qdbus-qt6',
                'qdbus-qt5', 'dbus-send', 'kwriteconfig5', 'kwriteconfig6', 'kstart5',
                'kglobalaccel5', 'killall', 'pgrep', 'systemctl')

RECORDER_TEXT = """#!/bin/sh
"{python}" "{standin}" --record "${{0##*/}}" "$@"
exit 0
"""


def make_standin_bin(bin_dir: 'str', tools: 'tuple' = STANDIN_TOOLS) -> 'str':
    """Fill 'bin_dir' with the stand-ins named in 'tools' (any of gdbus, busctl, python3),
    the recorders and links to the plain tools. Returns 'bin_dir'."""
    os.makedirs(bin_dir, exist_ok=True)
    standin_path = os.path.abspath(__file__)
    for tool in tools:
        assert tool in STANDIN_TOOLS, tool
        tool_path = os.path.join(bin_dir, tool)
        with open(tool_path, 'w') as tool_file:
            tool_file.write(f'#!{sys.executable}\n'
                            f'import sys\n'
                            f'sys.dont_write_bytecode = True\n'
                            f'sys.path.insert(0, {os.path.dirname(standin_path)!r})\n'
                            f'import plasma_dbus_standins\n'
                            f'sys.exit(plasma_dbus_standins.run_standin({tool!r}, sys.argv[1:]))\n')
        os.chmod(tool_path, 0o755)
    for tool in RECORDER_TOOLS:
        tool_path = os.path.join(bin_dir, tool)
        with open(tool_path, 'w') as tool_file:
            tool_file.write(RECORDER_TEXT.format(python=sys.executable, standin=standin_path))
        os.chmod(tool_path, 0o755)
    for tool in REAL_TOOLS:
        real_path = shutil.which(tool)
        assert real_path, f"'{tool}' is needed to run the scripts under test"
        os.symlink(real_path, os.path.join(bin_dir, tool))
    for name in os.listdir(bin_dir):
        path = os.path.join(bin_dir, name)
        if name in NEVER_REAL:
            assert not os.path.islink(path), f"a real '{name}' must never be on the test PATH"
    return bin_dir


def standin_env(bin_dir: 'str', state_path: 'str', log_path: 'str', **extra) -> 'dict':
    """An environment holding only what the scripts need, with the stand-ins as PATH."""
    env = {
        'PATH': bin_dir,
        'HOME': os.path.dirname(state_path),
        'XDG_RUNTIME_DIR': os.path.dirname(state_path),
        'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent/toshy-test-no-session-bus',
        'FAKE_PLASMA_STATE': state_path,
        'FAKE_PLASMA_LOG': log_path,
        'LANG': 'C.UTF-8',
    }
    env.update({key: str(value) for key, value in extra.items()})
    return env


def write_state(state_path: 'str', keys: 'dict' = None, defaults: 'dict' = None):
    with open(state_path, 'w') as state_file:
        json.dump({'keys': keys or {}, 'defaults': defaults or {}}, state_file)


def read_state(state_path: 'str') -> 'dict':
    with open(state_path) as state_file:
        return json.load(state_file)


def read_log(log_path: 'str') -> 'list':
    if not os.path.exists(log_path):
        return []
    with open(log_path) as log_file:
        return [json.loads(line) for line in log_file if line.strip()]


# ---- the stand-in program ----------------------------------------------------------------

def _log_call(argv_lst):
    with open(os.environ['FAKE_PLASMA_LOG'], 'a') as log_file:
        log_file.write(json.dumps(argv_lst) + '\n')


def _load():
    with open(os.environ['FAKE_PLASMA_STATE']) as state_file:
        return json.load(state_file)


def _save(state):
    with open(os.environ['FAKE_PLASMA_STATE'], 'w') as state_file:
        json.dump(state, state_file)


def _ignored(action):
    return action in os.environ.get('FAKE_IGNORE_SET', '').split('|')


def _service(method, component, action, keys=None):
    """The registry: returns the keys for a read, None for a set or another method."""
    state = _load()
    name = f'{component}|{action}'
    if method == 'shortcutKeys':
        return state['keys'].get(name, [])
    if method == 'defaultShortcutKeys':
        return state['defaults'].get(name, [])
    if method == 'setForeignShortcutKeys':
        if not _ignored(action) and (name in state['keys'] or name in state['defaults']):
            state['keys'][name] = [list(key) for key in keys]
            _save(state)
        return None
    return None


def _all_actions(component):
    state = _load()
    names = sorted(set(state['keys']) | set(state['defaults']))
    return [[component, name.split('|', 1)[1], 'KWin', name.split('|', 1)[1]]
            for name in names if name.split('|', 1)[0] == component]


def _gvariant_keys(keys):
    if not keys:
        return '@a(ai) []'
    return '[' + ', '.join(f'([{", ".join(str(v) for v in key)}],)' for key in keys) + ']'


def _gdbus(args):
    options, positional = {}, []
    idx = 1     # args[0] is 'call'
    while idx < len(args):
        arg = args[idx]
        if arg.startswith('--') and '=' in arg:
            key, value = arg[2:].split('=', 1)
            options[key] = value
        elif arg in ('--session',):
            options['session'] = True
        elif arg.startswith('--'):
            options[arg[2:]] = args[idx + 1]
            idx += 1
        else:
            positional.append(arg)
        idx += 1
    method = options.get('method', '').rsplit('.', 1)[-1]
    if method == 'allActionsForComponent':
        component = ast.literal_eval(positional[0])[0]
        print(f'({_all_actions(component)!r},)')
        return 0
    if method in ('shortcutKeys', 'defaultShortcutKeys'):
        component, action = ast.literal_eval(positional[0])[:2]
        print(f'({_gvariant_keys(_service(method, component, action))},)')
        return 0
    if method in ('setForeignShortcutKeys', 'setShortcutKeys'):
        component, action = ast.literal_eval(positional[0])[:2]
        keys_text = positional[1].replace('@a(ai)', '').strip()
        keys = [list(item[0]) for item in ast.literal_eval(keys_text)]
        if method == 'setForeignShortcutKeys':
            _service(method, component, action, keys)
            print('()')
        else:
            print(f'({_gvariant_keys(keys)},)')
        return 0
    print('()')
    return 0


def _busctl(args):
    words = [arg for arg in args if not arg.startswith('--')]
    # call dest path iface method signature values...
    method, values = words[4], words[6:]
    component, action = values[1], values[2]
    if method in ('shortcutKeys', 'defaultShortcutKeys'):
        keys = _service(method, component, action)
        print('a(ai) ' + ' '.join([str(len(keys))] + [' '.join([str(len(key))] +
                                    [str(v) for v in key]) for key in keys]))
        return 0
    if method == 'setForeignShortcutKeys':
        rest = [int(v) for v in values[5:]]
        count, pos, keys = rest[0], 1, []
        for _ in range(count):
            size = rest[pos]
            keys.append(rest[pos + 1:pos + 1 + size])
            pos += size + 1
        _service(method, component, action, keys)
        return 0
    return 0


def _python3(args):
    if args[:2] == ['-c', 'import dbus']:
        return 1 if os.environ.get('FAKE_NO_DBUS_MODULE') else 0
    if args[0] != '-c':
        return 2
    mode, method, component, action = args[2:6]
    if mode == 'read':
        for key in _service(method, component, action):
            print(','.join(str(v) for v in key))
        return 0
    keys = [[int(v) for v in key.split(',')] for key in args[10:]]
    _service('setForeignShortcutKeys', component, action, keys)
    return 0


def run_standin(tool: 'str', args: 'list') -> 'int':
    """Act as 'tool' (gdbus, busctl or python3) called with 'args'. A leading '-I' of a
    python3 call is dropped before the call is logged (the scripts give it to every 'python3
    -c'; 'tests/test_installer_venv_start_folder.py' checks it)."""
    if tool == 'python3' and args[:1] == ['-I']:
        args = args[1:]
    _log_call([tool] + args)
    import_check = tool == 'python3' and args[:2] == ['-c', 'import dbus']
    if tool in os.environ.get('FAKE_FAIL_TOOLS', '').split(',') and not import_check:
        sys.stderr.write(f'{tool}: stand-in told to fail\n')
        return 1
    return {'gdbus': _gdbus, 'busctl': _busctl, 'python3': _python3}[tool](args)


if __name__ == '__main__' and sys.argv[1:2] == ['--record']:
    _log_call(sys.argv[2:])
    sys.exit(0)

# End of file #
