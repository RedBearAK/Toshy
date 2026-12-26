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
              JSON): every file, variables replaced.
    Sway      'swaymsg -r -t get_config': the main file only, as written;
              'include' and 'set' are followed here.
    niri      The config file and its includes; niri has no request for
              the bindings.

A reader returns None when the bindings could not be read or understood
(no tool, no answer in time, unknown format): callers then use their
default. Bindings that are not a plain key press in the default mode
(submaps, modes, mouse, one device) are left out. A command bound to a
key that cannot be named (a keycode, an unknown keysym) is kept with
combo None. No command found in a binding is ever run.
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


def unmatched_result(binds_lst: 'list[WMBind]', default_combo: 'str | None', what_str: str
                        ) -> 'tuple | None':
    """For bindings that were read but hold nothing recognised as
    what_str. None (use the default) when the default combo runs some
    command, such as the user's own script, or a command sits on a key
    that could not be named; else a STATUS_DISABLED result, so a combo
    that is not bound is not sent."""
    for bind in binds_lst:
        if bind.action != ACTION_EXEC:
            continue
        if bind.combo is None or bind.combo.lower() == (default_combo or '').lower():
            return None
    return (STATUS_DISABLED, None, '', f'no {what_str} found in the bindings')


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
        combo_str = None
        if key_str and not modmask & ~sum(_HYPR_MOD_BITS_DCT):
            combo_str = _combo([name for bit, name in _HYPR_MOD_BITS_DCT.items() if modmask & bit],
                                key_str)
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


def _included_lines(pattern_str: str, base_dir: str) -> 'list[tuple[str, str]]':
    """Lines of the files a Sway 'include' names, with their folder. Sway
    expands the words like a shell; command substitution is not done."""
    if '`' in pattern_str or '$(' in pattern_str:
        return []
    try:
        words_lst = shlex.split(pattern_str)
    except ValueError:
        return []
    lines_lst = []
    for word_str in words_lst:
        word_str = os.path.join(base_dir, os.path.expandvars(os.path.expanduser(word_str)))
        for file_path in sorted(glob.glob(word_str))[:_MAX_INCLUDED_FILES]:
            lines_lst.extend(_i3_lines(_file_text(file_path) or '', os.path.dirname(file_path)))
    return lines_lst


def _i3_lines(text_str: str, base_dir: 'str | None') -> 'list[tuple[str, str | None]]':
    return [(line.strip(), base_dir) for line in _rgx_i3_line_join.sub('', text_str).splitlines()]


def parse_i3_config(text_str: str, base_dir: 'str | None' = None) -> 'list[WMBind]':
    """Bindings of the default mode in an i3 or Sway config. 'include' is
    followed only when base_dir (the folder of the main file) is given.
    A later binding of the same key replaces an earlier one, as in Sway."""
    pending = deque(_i3_lines(text_str, base_dir))
    variables_dct = {}
    binds_dct = {}
    blocks_lst = []         # one entry per open '{': True for a 'bindsym {' block
    includes_left = _MAX_INCLUDED_FILES

    def _expand(value_str: str) -> str:
        for name_str in sorted(variables_dct, key=len, reverse=True):
            value_str = value_str.replace(name_str, variables_dct[name_str])
        return value_str

    while pending:
        line, line_dir = pending.popleft()
        if not line or line.startswith('#'):
            continue
        if line == '}':
            if blocks_lst:
                blocks_lst.pop()
            continue
        if blocks_lst and blocks_lst[-1]:
            line = f'bindsym {line}'

        is_bind_block = bool(_rgx_i3_bind_block.match(line))
        bind_match = None if is_bind_block else _rgx_i3_bind.match(line)
        if bind_match is None and line.endswith('{'):
            blocks_lst.append(is_bind_block and all(blocks_lst))
            continue
        if not all(blocks_lst):
            continue            # inside a mode, bar or device block

        if bind_match is not None:
            kind_str, options_str, keys_str, command_str = bind_match.groups()
            if '--input-device' in options_str:
                continue
            combo_str = None
            keys_str = _expand(keys_str)
            if kind_str == 'sym':
                *mods_lst, key_str = keys_str.split('+')
                combo_str = _combo(mods_lst, key_str)
            command_str = _expand(command_str).strip()
            exec_match = _rgx_i3_exec.match(command_str)
            if exec_match is not None:
                bind = WMBind(combo_str, ACTION_EXEC, _strip_quotes(exec_match.group(1).strip()))
            else:
                bind = WMBind(combo_str, command_str.split()[0], command_str)
            binds_dct[(combo_str or f'{kind_str} {keys_str}').lower()] = bind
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
        if include_match is not None and line_dir is not None and includes_left > 0:
            includes_left -= 1
            pending.extendleft(reversed(
                _included_lines(_expand(include_match.group(1)), line_dir)))

    return list(binds_dct.values())


def read_i3_binds() -> 'list[WMBind] | None':
    reply = _tool_json(['i3-msg', '-r', '-t', 'get_config'])
    if not isinstance(reply, dict):
        return None
    # Since i3 4.20: the main file first, then each included one.
    files_lst = reply.get('included_configs')
    texts_lst = [file_dct.get('variable_replaced_contents') for file_dct in files_lst
                    if isinstance(file_dct, dict)] if isinstance(files_lst, list) else []
    if not texts_lst:
        texts_lst = [reply.get('config')]
    if not all(isinstance(text_str, str) for text_str in texts_lst):
        return None
    return parse_i3_config('\n'.join(texts_lst))


def read_sway_binds() -> 'list[WMBind] | None':
    reply = _tool_json(['swaymsg', '-r', '-t', 'get_config'])
    if not isinstance(reply, dict) or not isinstance(reply.get('config'), str):
        return None
    version_dct = _tool_json(['swaymsg', '-r', '-t', 'get_version'])
    main_path = version_dct.get('loaded_config_file_name') if isinstance(version_dct, dict) else None
    base_dir = os.path.dirname(main_path) if isinstance(main_path, str) else '/etc/sway'
    return parse_i3_config(reply['config'], base_dir)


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
            binds_dct[(combo_str or keys_str).lower()] = WMBind(combo_str, action, argument)
    return list(binds_dct.values())

# End of file #
