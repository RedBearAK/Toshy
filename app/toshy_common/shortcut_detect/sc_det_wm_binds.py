#!/usr/bin/env python3
"""
toshy_common/shortcut_detect/sc_det_wm_binds.py

Reader mechanics for window managers and compositors whose users write
their own key bindings. Each reader turns the answer of its compositor
into one list of WMBind (combo, action, argument); what a command means
is decided by the feature packages.

Where the bindings come from (checked against the sources, 2026-12):
    Hyprland  'hyprctl binds -j'. Gives the command for hyprland.conf
              (up to 0.56). For a Lua config it names only the
              dispatcher, 'HL.Dispatcher(exec_cmd)', so nothing is read.
    i3        'i3-msg -r -t get_config' (without '-r' the answer is not
              JSON): every file, variables replaced. Needs i3 4.20.
    Sway      'swaymsg -r -t get_config': the main file only, as written;
              'include' and 'set' are followed here.
    niri      The config file and its includes; niri has no request for
              the bindings.

A reader returns None when the bindings could not be read or understood
(no tool, no answer in time, unknown format): callers then use their
default. The list is not complete: bindings that are not a plain key
press in the default mode (submaps, modes, mouse, one device) or whose
key cannot be named (a keycode, an unknown keysym) are left out. No
command found in a binding is ever run.
"""
__version__ = '20261225'

import os
import glob
import json
import shlex
import subprocess

from collections import deque, namedtuple

from toshy_common.shortcut_detect.sc_det_accel import normalize_gtk_accel
from toshy_common.shortcut_detect.sc_det_result import STATUS_DISABLED
from toshy_common.shortcut_detect.sc_det_wm_binds_rgx import (
    _rgx_hypr_exec_rules,
    _rgx_i3_bind,
    _rgx_i3_bind_block,
    _rgx_i3_command,
    _rgx_i3_exec,
    _rgx_i3_include,
    _rgx_i3_line_join,
    _rgx_i3_set,
    _rgx_i3_unbind,
    _rgx_kdl_escape,
    _rgx_kdl_token,
)


# action is ACTION_EXEC for a shell command (argument: the command line),
# otherwise the compositor's own name for it.
WMBind = namedtuple('WMBind', ('combo', 'action', 'argument'))

ACTION_EXEC = 'exec'

# Actions that can open a launcher. Hyprland's 'global' hands the key to a
# program, such as a desktop shell.
_COMMAND_ACTIONS = {ACTION_EXEC, 'global'}

_TOOL_TIMEOUT_SEC   = 2
_MAX_INCLUDED_FILES = 100
_MAX_INCLUDE_DEPTH  = 10    # niri's own limit


def _combo(mods_lst: 'list[str]', key_str: str) -> 'str | None':
    """Combo string for modifier and keysym names, or None. The Super key
    alone, or with itself as the modifier, is a bare Super tap."""
    key_str = key_str.strip()
    if key_str.lower() in ('super_l', 'super_r') and all(
            mod_str.lower() in ('super', 'mod4', 'win') for mod_str in mods_lst):
        mods_lst = []
    return normalize_gtk_accel(''.join(f'<{mod_str.strip()}>' for mod_str in mods_lst) + key_str)


def _tool_json(args_lst: 'list[str]'):
    """Parsed JSON output of a query tool, or None on any failure."""
    try:
        proc = subprocess.run(args_lst, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=_TOOL_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout.decode('utf-8', 'replace'))
    except (ValueError, RecursionError):
        return None


def _file_text(file_path: str) -> 'str | None':
    try:
        with open(file_path, 'r', encoding='utf-8', errors='replace') as file_obj:
            return file_obj.read()
    except (OSError, ValueError):
        return None


def default_taken_result(binds_lst: 'list[WMBind]', default_combo: 'str | None'
                            ) -> 'tuple | None':
    """For bindings that hold nothing recognised: a STATUS_DISABLED result
    when the default combo was seen bound to something that is not a
    command (sending it would, say, close the window), else None: use the
    default."""
    actions_lst = [bind.action for bind in binds_lst
                    if bind.combo.lower() == (default_combo or '').lower()]
    if not actions_lst or _COMMAND_ACTIONS.intersection(actions_lst):
        return None
    return (STATUS_DISABLED, None, '', f"'{default_combo}' is bound to '{actions_lst[0]}'")


###################################################################################################
###  HYPRLAND
###################################################################################################

# Bits of 'modmask' (HL_MODIFIER_* in Hyprland's IKeyboard.hpp).
_HYPR_MOD_BITS_DCT = {1: 'Shift', 4: 'Ctrl', 8: 'Alt', 64: 'Super'}

# What a Lua config gives as the dispatcher: a dispatcher object or a function.
_HYPR_LUA_PREFIXES = ('HL.Dispatcher(', 'function:')


def read_hyprland_binds() -> 'list[WMBind] | None':
    # Without the variable hyprctl cannot know the session, as in the keymapper.
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        return None
    entries_lst = _tool_json(['hyprctl', 'binds', '-j'])
    if not isinstance(entries_lst, list):
        return None

    binds_lst = []
    for entry in entries_lst:
        if not isinstance(entry, dict):
            return None
        modmask, dispatcher = entry.get('modmask'), entry.get('dispatcher')
        key_str, argument = entry.get('key'), entry.get('arg')
        if not isinstance(modmask, int) or not all(
                isinstance(value, str) for value in (dispatcher, key_str, argument)):
            return None
        if dispatcher.startswith(_HYPR_LUA_PREFIXES):
            return None
        if any(entry.get(flag) for flag in ('submap', 'mouse', 'longPress', 'catch_all')):
            continue
        if modmask & ~sum(_HYPR_MOD_BITS_DCT):
            continue
        combo_str = _combo([name for bit, name in _HYPR_MOD_BITS_DCT.items() if modmask & bit],
                            key_str)
        if combo_str is None:
            continue
        if dispatcher in ('exec', 'execr'):
            dispatcher, argument = ACTION_EXEC, _rgx_hypr_exec_rules.sub('', argument)
        binds_lst.append(WMBind(combo_str, dispatcher, argument))
    return binds_lst


###################################################################################################
###  I3 AND SWAY
###################################################################################################

def _strip_quotes(text_str: str) -> str:
    if len(text_str) > 1 and text_str[0] == text_str[-1] and text_str[0] in '"\'' \
            and text_str[0] not in text_str[1:-1]:
        return text_str[1:-1]
    return text_str


def _included_paths(pattern_str: str, base_dir: str) -> 'list[str]':
    """Files a Sway 'include' names. Sway expands the words like a shell;
    command substitution is not done."""
    if '`' in pattern_str or '$(' in pattern_str:
        return []
    try:
        words_lst = shlex.split(pattern_str)
    except ValueError:
        return []
    paths_lst = []
    for word_str in words_lst:
        word_str = os.path.join(base_dir, os.path.expandvars(os.path.expanduser(word_str)))
        paths_lst.extend(sorted(glob.glob(word_str)))
    return paths_lst


def _i3_lines(text_str: str, base_dir: 'str | None') -> 'list[tuple[str, str | None]]':
    """The lines with their folder, trailing backslashes joined."""
    return [(line.strip(), base_dir) for line in _rgx_i3_line_join.sub('', text_str).splitlines()]


def _i3_bind(combo_str: str, commands_str: str) -> WMBind:
    """commands_str: one or more commands, separated by ';' or ','."""
    commands_lst = [text_str.strip() for text_str in _rgx_i3_command.findall(commands_str)]
    exec_matches = [match for match in map(_rgx_i3_exec.match, commands_lst) if match]
    if not exec_matches:
        return WMBind(combo_str, commands_str.partition(' ')[0], commands_str)
    return WMBind(combo_str, ACTION_EXEC,
                    ' ; '.join(_strip_quotes(match.group(1)) for match in exec_matches))


def parse_i3_config(text_str: str, main_path: 'str | None' = None) -> 'list[WMBind]':
    """Bindings of the default mode in an i3 or Sway config. 'include' is
    followed only when main_path (the file the text came from) is given,
    and takes each file once, as Sway does. A later binding of the same
    key replaces an earlier one, as in Sway."""
    # (line, its folder), or (None, path) for an included file.
    pending = deque(_i3_lines(text_str, main_path and os.path.dirname(main_path)))
    seen_paths = {os.path.realpath(main_path)} if main_path else set()
    variables_dct = {}
    binds_dct = {}
    blocks_lst = []         # one entry per open '{': True for a 'bindsym {' block

    def _expand(value_str: str) -> str:
        for name_str in sorted(variables_dct, key=len, reverse=True):
            value_str = value_str.replace(name_str, variables_dct[name_str])
        return value_str

    while pending:
        line, line_dir = pending.popleft()
        if line is None:
            real_path = os.path.realpath(line_dir)
            if real_path not in seen_paths and len(seen_paths) <= _MAX_INCLUDED_FILES:
                seen_paths.add(real_path)
                pending.extendleft(reversed(
                    _i3_lines(_file_text(real_path) or '', os.path.dirname(real_path))))
            continue
        if not line or line.startswith('#'):
            continue
        if line == '}':
            if blocks_lst:
                blocks_lst.pop()
            continue
        if blocks_lst and blocks_lst[-1]:
            line = f'bindsym {line}'
        elif line.startswith('$'):
            line = _expand(line)        # '$bindsym $mod+d ...', as in Manjaro Sway

        is_bind_block = bool(_rgx_i3_bind_block.match(line))
        bind_match = None if is_bind_block else _rgx_i3_bind.match(line)
        if bind_match is None and line.endswith('{'):
            blocks_lst.append(is_bind_block and all(blocks_lst))
            continue
        if not all(blocks_lst):
            continue            # inside a mode, bar or device block

        if bind_match is not None:
            options_str, keys_str, commands_str = bind_match.groups()
            *mods_lst, key_str = _expand(keys_str).split('+')
            combo_str = _combo(mods_lst, key_str)
            if combo_str is not None and '--input-device' not in options_str:
                binds_dct[combo_str.lower()] = _i3_bind(combo_str, _expand(commands_str).strip())
            continue

        set_match = _rgx_i3_set.match(line)
        if set_match is not None:
            variables_dct[set_match.group(1)] = _strip_quotes(_expand(set_match.group(2)).strip())
            continue
        unbind_match = _rgx_i3_unbind.match(line)
        if unbind_match is not None:
            *mods_lst, key_str = _expand(unbind_match.group(1)).split('+')
            binds_dct.pop((_combo(mods_lst, key_str) or '').lower(), None)
            continue
        include_match = _rgx_i3_include.match(line)
        if include_match is not None and line_dir is not None:
            pending.extendleft((None, path_str) for path_str in reversed(
                _included_paths(_expand(include_match.group(1)), line_dir)))

    return list(binds_dct.values())


def read_i3_binds() -> 'list[WMBind] | None':
    reply = _tool_json(['i3-msg', '-r', '-t', 'get_config'])
    if not isinstance(reply, dict):
        return None
    # The main file first, then each included one.
    files_lst = reply.get('included_configs')
    if not isinstance(files_lst, list) or not files_lst:
        return None
    texts_lst = [file_dct.get('variable_replaced_contents') for file_dct in files_lst
                    if isinstance(file_dct, dict)]
    if not all(isinstance(text_str, str) for text_str in texts_lst):
        return None
    return parse_i3_config('\n'.join(texts_lst))


def read_sway_binds() -> 'list[WMBind] | None':
    reply = _tool_json(['swaymsg', '-r', '-t', 'get_config'])
    if not isinstance(reply, dict) or not isinstance(reply.get('config'), str):
        return None
    version_dct = _tool_json(['swaymsg', '-r', '-t', 'get_version'])
    main_path = version_dct.get('loaded_config_file_name') if isinstance(version_dct, dict) else None
    if not isinstance(main_path, str):
        main_path = '/etc/sway/config'
    return parse_i3_config(reply['config'], main_path)


###################################################################################################
###  NIRI
###################################################################################################

def parse_kdl(text_str: str) -> 'list | None':
    """Parse KDL v1 into nodes [name, arguments, children]. Properties are
    left out, and so is what '/-' switches off. None for text that is not
    KDL as this parser knows it."""
    root_lst = []
    stack_lst = [root_lst]      # child lists of the open nodes
    node = None                 # the node whose line is being read
    drop_next = in_prop = False
    position = 0
    while position < len(text_str):
        match = _rgx_kdl_token.match(text_str, position)
        if match is None:
            return None
        position = match.end()
        kind = match.lastgroup
        if kind in ('space', 'comment'):
            continue
        if kind == 'drop':
            drop_next = True
        elif kind == 'end':
            if node is not None:
                node = None
                drop_next = False
        elif kind == 'open':
            if node is None:
                return None
            # A dropped block is still read, into a list nobody sees.
            stack_lst.append([] if drop_next else node[2])
            node = None
            drop_next = False
        elif kind == 'close':
            if len(stack_lst) == 1:
                return None
            stack_lst.pop()
            node = None
        elif kind == 'prop':
            if node is None:
                return None
            in_prop = True
        else:
            value_str = match.group(kind)
            if kind == 'string':
                value_str = _rgx_kdl_escape.sub(
                    lambda esc: {'n': '\n', 't': '\t', 'r': '\r'}.get(esc.group(1), esc.group(1)),
                    value_str)
            if node is None:
                node = [value_str, [], []]
                if not drop_next:
                    stack_lst[-1].append(node)
            elif not in_prop and not drop_next:
                node[1].append(value_str)
            in_prop = drop_next = False
    return root_lst if len(stack_lst) == 1 else None


def niri_config_path() -> str:
    explicit_path = os.environ.get('NIRI_CONFIG')
    if explicit_path:
        return explicit_path
    config_home = os.environ.get('XDG_CONFIG_HOME', '')
    if not config_home:
        config_home = os.path.join(os.path.expanduser('~'), '.config')
    user_path = os.path.join(config_home, 'niri', 'config.kdl')
    return user_path if os.path.exists(user_path) else '/etc/niri/config.kdl'


def _niri_nodes(file_path: str, depth: int = 1) -> 'list | None':
    """Top-level nodes of a niri config, with includes put in place."""
    text_str = _file_text(file_path)
    nodes_lst = None if text_str is None else parse_kdl(text_str)
    if nodes_lst is None:
        return None
    flat_lst = []
    for node in nodes_lst:
        if node[0] != 'include':
            flat_lst.append(node)
            continue
        if not node[1] or depth >= _MAX_INCLUDE_DEPTH:
            return None
        included_path = os.path.join(os.path.dirname(file_path), os.path.expanduser(node[1][0]))
        if not os.path.exists(included_path):
            continue        # 'optional=true', or a config niri refuses anyway
        included_lst = _niri_nodes(included_path, depth + 1)
        if included_lst is None:
            return None
        flat_lst.extend(included_lst)
    return flat_lst


def read_niri_binds() -> 'list[WMBind] | None':
    nodes_lst = _niri_nodes(niri_config_path())
    if nodes_lst is None:
        return None

    mod_key = 'Super'
    for name, _, children_lst in nodes_lst:
        if name == 'input':
            for child_name, args_lst, _ in children_lst:
                if child_name == 'mod-key' and args_lst:
                    mod_key = args_lst[0]

    binds_dct = {}
    for name, _, children_lst in nodes_lst:
        if name != 'binds':
            continue
        for keys_str, _, actions_lst in children_lst:
            if len(actions_lst) != 1:
                continue
            action, args_lst, _ = actions_lst[0]
            argument = ' '.join(args_lst)
            if action == 'spawn':
                action = ACTION_EXEC
                argument = ' '.join(shlex.quote(arg_str) for arg_str in args_lst)
            elif action == 'spawn-sh':
                action = ACTION_EXEC
            *mods_lst, key_str = keys_str.split('+')
            mods_lst = [mod_key if mod_str.strip().lower() == 'mod' else mod_str
                        for mod_str in mods_lst]
            combo_str = _combo(mods_lst, key_str)
            if combo_str is not None:
                binds_dct[combo_str.lower()] = WMBind(combo_str, action, argument)
    return list(binds_dct.values())

# End of file #
