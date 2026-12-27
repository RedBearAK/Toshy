#!/usr/bin/env python3
"""
tests/gamescope_standins.py

Stand-in 'loginctl' and 'systemctl' programs for the gamescope session tests, and the session
facts they answer from. Not a test module.

The stand-ins are one Python program, installed under both names in a folder of the test's
own. It reads 'world.json' next to it and logs each call to 'calls.log' (one JSON line: the
tick, the program and its arguments). A world is either one set of facts or, with 'phases',
a list of them chosen by the number in the file 'tick' (the session monitor's test advances
it with a stand-in 'sleep'). The facts of a phase:

    display     the user's display session id ('' for none)
    sessions    {id: {'Desktop', 'Type', 'Class', 'State', 'Active', 'Seat' (none if left out)}}
    units       [[unit name, ActiveState]] of the loaded 'gamescope-session*' user units
    env         the user manager's environment {name: value}
    unit_files  ['name state'] lines of 'systemctl --user list-unit-files'
    refuse      True when a start of the config service is skipped by the units' start
                condition (it stays inactive)
    sessmon     the session monitor's state ('active' when not given; 'disabled' for a
                monitor that is not enabled)
    broken      {part: 'fail' | 'sleep' | 'kill-caller' | text}: that part exits 1, sleeps
                30 seconds, kills the program that called it, or prints the text instead
                (parts: 'show-user', 'show-session', 'show-session-desktop' (a 'show-session'
                asking for exactly 'Id' and 'Desktop'), 'units', 'show-environment',
                'list-unit-files', 'config', and 'systemctl' for every 'systemctl' call)

The config service's state lives in 'config.json' ({'state', 'status'}; a 'show' of it gives
those with LoadState 'loaded', UnitFileState 'enabled' and Result 'exit-code' for a failed one,
'success' otherwise, and no Job): 'stop' makes it
inactive with status 0, 'start' and 'restart' active with status 0 (or leave it inactive when
the phase refuses), 'reset-failed' makes a failed one inactive.

Session facts trimmed from the outputs recorded in a SteamOS guest (Valve's image, 3.8.14 and
3.9.10) on 2026-12-22, in the investigation's 'guest-output' folder; each constant names its
file.
"""
__version__ = '20261227'

import os
import sys
import json

# The user manager's environment in Game Mode: mode-1-boot.txt, switch-2-gamemode-12s.txt
# (XDG_DATA_DIRS, XDG_RUNTIME_DIR and the seat paths left out).
GAME_ENV = {
    'DESKTOP_SESSION':      'gamescope-wayland',
    'XDG_CURRENT_DESKTOP':  'gamescope',
    'XDG_SESSION_CLASS':    'user',
    'XDG_SESSION_DESKTOP':  'gamescope',
    'XDG_SESSION_ID':       '84',
    'XDG_SESSION_TYPE':     'x11',
    'XDG_VTNR':             '1',
}

# The same in Desktop Mode: mode-3-desktop.txt, switch-5-back-to-desktop-45s.txt.
PLASMA_ENV = {
    'DESKTOP_SESSION':      'plasma',
    'DISPLAY':              ':0',
    'KDE_FULL_SESSION':     'true',
    'KDE_SESSION_VERSION':  '6',
    'WAYLAND_DISPLAY':      'wayland-0',
    'XDG_CURRENT_DESKTOP':  'KDE',
    'XDG_SESSION_DESKTOP':  'KDE',
    'XDG_SESSION_ID':       '118',
    'XDG_SESSION_TYPE':     'wayland',
}

# Valve's user unit files (the guest's 'gamescope-session.service' and '.target').
STEAMOS_UNIT_FILES = ['gamescope-session.service static', 'gamescope-session.target static']

# The manager session and the ssh session that every guest listing shows next to the seat
# session (mode-1-boot.txt: sessions 2 and 31).
OTHER_SESSIONS = {
    '2':    {'Desktop': '', 'Type': 'unspecified', 'Class': 'manager', 'State': 'active',
             'Active': 'yes'},
    '31':   {'Desktop': '', 'Type': 'tty', 'Class': 'user', 'State': 'active', 'Active': 'yes'},
}


def seat_session(desktop, session_type='wayland', state='active', active='yes'):
    return {'Desktop': desktop, 'Type': session_type, 'Class': 'user', 'State': state,
            'Active': active, 'Seat': 'seat0'}


def guest_world(display, desktop, units, env, session_type='wayland'):
    """A world of the SteamOS guest: the seat session 'display' with 'desktop', the manager
    and ssh sessions, Valve's unit files."""
    sessions = dict(OTHER_SESSIONS)
    if display:
        sessions[display] = seat_session(desktop, session_type)
    return {'display': display, 'sessions': sessions, 'units': units, 'env': dict(env),
            'unit_files': list(STEAMOS_UNIT_FILES)}


STANDIN_TEXT = r'''#!{python}
import os, sys, json, time
here = os.path.dirname(os.path.abspath(__file__))
prog = os.path.basename(sys.argv[0])
args = sys.argv[1:]

def read_json(name, default):
    try:
        with open(os.path.join(here, name), encoding='utf-8') as json_file:
            return json.load(json_file)
    except (OSError, ValueError):
        return default

world = read_json('world.json', {{}})
try:
    with open(os.path.join(here, 'tick'), encoding='utf-8') as tick_file:
        tick = int(tick_file.read().strip() or 0)
except (OSError, ValueError):
    tick = 0
phases = world.get('phases')
phase = phases[min(tick, len(phases) - 1)] if phases else world
with open(os.path.join(here, 'calls.log'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps({{'tick': tick, 'prog': prog, 'args': args}}) + '\n')

def part(name, normal_text):
    broken = phase.get('broken', {{}}).get(name)
    if broken == 'fail':
        sys.exit(1)
    if broken == 'sleep':
        time.sleep(30)
        sys.exit(0)
    if broken == 'kill-caller':
        os.kill(os.getppid(), 9)
        sys.exit(0)
    sys.stdout.write(broken if isinstance(broken, str) else normal_text)
    sys.exit(0)

def props_wanted():
    return [args[index + 1] for index, word in enumerate(args[:-1]) if word == '-p']

sessions = phase.get('sessions', {{}})
display = phase.get('display', '')
config_path = os.path.join(here, 'config.json')
config = read_json('config.json', {{'state': 'active', 'status': '0'}})

if prog == 'loginctl':
    if args[:1] == ['show-user']:
        part('show-user', display + '\n')
    if args[:1] == ['show-session'] and len(args) > 1:
        session = sessions.get(args[1])
        if session is None:
            sys.exit(1)
        values = dict(session, Id=args[1])
        if props_wanted() == ['Id', 'Desktop']:
            part('show-session-desktop', f'Id={{args[1]}}\nDesktop={{values.get("Desktop", "")}}\n')
        if '--value' in args:
            part('show-session', ''.join(values.get(name, '') + '\n' for name in props_wanted()))
        part('show-session', ''.join(f'{{name}}={{values.get(name, "")}}\n'
                                     for name in props_wanted()))
    if args == ['session-status']:
        if not display:
            sys.exit(1)
        print(f'{{display}} - toshytester (1000)')
        sys.exit(0)
    if args[:1] == ['list-sessions']:
        for session_id in sessions:
            print(f'{{session_id}} 1000 toshytester seat0 1 user tty1 no -')
        sys.exit(0)
    sys.exit(2)

if prog == 'systemctl':
    words = [word for word in args if word != '--user']
    if 'systemctl' in phase.get('broken', {{}}):
        part('systemctl', '')
    sessmon = phase.get('sessmon', 'active')
    if words == ['is-enabled', 'toshy-session-monitor.service']:
        print('disabled' if sessmon == 'disabled' else 'enabled')
        sys.exit(1 if sessmon == 'disabled' else 0)
    if words == ['is-active', 'toshy-session-monitor.service']:
        print(sessmon)
        sys.exit(0 if sessmon == 'active' else 3)
    if words[:1] == ['show'] and words[-1:] == ['gamescope-session*']:
        part('units', '\n'.join(f'Id={{name}}\nActiveState={{state}}\n'
                                 for name, state in phase.get('units', [])))
    if words == ['show-environment']:
        part('show-environment', ''.join(f'{{name}}={{value}}\n'
                                         for name, value in phase.get('env', {{}}).items()))
    if words[:1] == ['list-unit-files']:
        part('list-unit-files', ''.join(line + '\n' for line in phase.get('unit_files', [])))
    if words[:1] == ['show'] and words[-1:] == ['toshy-config.service']:
        result = 'exit-code' if config['state'] == 'failed' else 'success'
        part('config', f"LoadState=loaded\nActiveState={{config['state']}}\nResult={{result}}\n"
                       f"ExecMainStatus={{config['status']}}\nUnitFileState=enabled\n")
    if words == ['is-active', 'toshy-config.service']:
        print(config['state'])
        sys.exit(0 if config['state'] == 'active' else 3)
    if words[:1] in (['stop'], ['start'], ['restart'], ['reset-failed'], ['daemon-reload']):
        if 'toshy-config.service' in words[1:]:
            if words[0] == 'reset-failed':
                if config['state'] == 'failed':
                    config = dict(config, state='inactive')
            elif words[0] == 'stop':
                config = {{'state': 'inactive', 'status': '0'}}
            elif phase.get('refuse'):
                if words[0] == 'restart' or config['state'] not in ('active', 'activating'):
                    config = {{'state': 'inactive', 'status': '0'}}
            else:
                config = {{'state': 'active', 'status': '0'}}
            with open(config_path, 'w', encoding='utf-8') as config_file:
                json.dump(config, config_file)
        sys.exit(0)
    sys.exit(2)
sys.exit(2)
'''


def write_standins(folder, world, config=None):
    """Install the stand-in 'loginctl' and 'systemctl' in 'folder' with 'world' (and the
    config service state 'config'), and clear the call log and tick."""
    os.makedirs(folder, exist_ok=True)
    program_text = STANDIN_TEXT.format(python=sys.executable)
    for prog_name in ('loginctl', 'systemctl'):
        prog_path = os.path.join(folder, prog_name)
        with open(prog_path, 'w', encoding='utf-8') as prog_file:
            prog_file.write(program_text)
        os.chmod(prog_path, 0o755)
    set_world(folder, world, config)


def set_world(folder, world, config=None):
    with open(os.path.join(folder, 'world.json'), 'w', encoding='utf-8') as world_file:
        json.dump(world, world_file)
    with open(os.path.join(folder, 'config.json'), 'w', encoding='utf-8') as config_file:
        json.dump(config or {'state': 'active', 'status': '0'}, config_file)
    for stale_name in ('calls.log', 'tick'):
        stale_path = os.path.join(folder, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)


def read_calls(folder):
    """[{'tick', 'prog', 'args'}] logged by the stand-ins, in order."""
    log_path = os.path.join(folder, 'calls.log')
    if not os.path.exists(log_path):
        return []
    with open(log_path, encoding='utf-8') as log_file:
        return [json.loads(line) for line in log_file if line.strip()]


def write_session_files(share_dir, files):
    """Session files under 'share_dir': {relative path: text}."""
    for rel_path, file_text in files.items():
        file_path = os.path.join(share_dir, rel_path)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as session_file:
            session_file.write(file_text)


# The guest's session files (sessions-files.txt), and a Plasma one.
STEAMOS_SESSION_FILES = {
    'wayland-sessions/gamescope-wayland.desktop': ('[Desktop Entry]\nEncoding=UTF-8\n'
        'Name=SteamOS (gamescope)\nExec=start-gamescope-session\nType=Application\n'
        'DesktopNames=gamescope\n'),
    'wayland-sessions/plasma.desktop': ('[Desktop Entry]\nExec=/usr/lib/plasma-dbus-run-'
        'session-if-needed /usr/bin/startplasma-wayland\nDesktopNames=KDE\nName=Plasma\n'),
    'xsessions/plasmax11.desktop': '[Desktop Entry]\nExec=startplasma-x11\nDesktopNames=KDE\n',
}


class EnvPatch:
    """Set (or with None, remove) os.environ values for a block and put them back after."""

    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for name, value in self.values.items():
            self.saved[name] = os.environ.get(name)
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return False

# End of file #
