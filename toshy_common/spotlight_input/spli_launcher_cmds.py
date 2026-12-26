#!/usr/bin/env python3
"""
toshy_common/spotlight_input/spli_launcher_cmds.py

Recognises an application launcher among the commands that users bind in
their window manager, and picks the binding to use.

Only a command that opens a list of applications or programs counts. The
same tools also serve as clipboard, emoji, window or power menus; those
read their entries from a pipe or a dmenu option, or name another mode,
and are not taken. An unknown command, such as a script, is not guessed.

With several launcher bindings the first by this order is used:
    1. a combo, or a tap of Super, before a key of its own (XF86Search)
    2. a list of applications before a list of commands ('run' modes)
    3. fewer keys in the combo
    4. earlier in the config
"""
__version__ = '20261225'

import os
import shlex

from toshy_common.shortcut_detect.sc_det_wm_binds import ACTION_EXEC


_APPS       = 0
_COMMANDS   = 1

# Programs that open one kind of list, whatever their options.
_FIXED_LAUNCHERS_DCT = {
    'bemenu-run':       _COMMANDS,
    'dmenu_path':       _COMMANDS,          # 'dmenu_path | dmenu | xargs ...'
    'dmenu_run':        _COMMANDS,
    'tofi-run':         _COMMANDS,
    'wmenu-run':        _COMMANDS,
    'i3-dmenu-desktop': _APPS,
    'j4-dmenu-desktop': _APPS,
    'lxqt-runner':      _APPS,
    'nwg-drawer':       _APPS,
    'tofi-drun':        _APPS,
    'xfce4-appfinder':  _APPS,
}

# Programs with other uses: the options that name the mode, and whether
# the program opens its application list when none is given.
_MODAL_LAUNCHERS_DCT = {
    'anyrun':           ((), True),
    'fuzzel':           ((), True),
    'hyprlauncher':     ((), True),
    'rofi':             (('-show',), False),
    'walker':           (('-m', '--modules', '--provider', '-s', '--set'), True),
    'wofi':             (('-S', '--show'), True),
}
_MODE_KINDS_DCT = {
    'applications':         _APPS,
    'combi':                _APPS,
    'desktopapplications':  _APPS,
    'drun':                 _APPS,
    'run':                  _COMMANDS,
}
# Entries come from standard input, or the program does not open at all.
_NOT_A_LAUNCHER_OPTIONS = {'-d', '-dmenu', '--dmenu', '--dmenu0', '--daemon',
                            '--gapplication-service'}

# Desktop shells (DankMaterialShell, Noctalia) open their launcher by a
# message, such as 'dms ipc call spotlight toggle'. More words after these
# mean another list ('launcher clipboard') or a search.
_SHELL_PROGRAMS = {'dms', 'noctalia', 'noctalia-shell', 'qs', 'quickshell'}
_SHELL_LAUNCHER_ENDINGS = {
    ('call', 'launcher', 'open'),   ('call', 'launcher', 'toggle'),
    ('call', 'spotlight', 'open'),  ('call', 'spotlight', 'toggle'),
    ('msg', 'panel-toggle', 'launcher'),
}

# Words in front of the program that only start it.
_WRAPPER_WORDS = {'--', '--no-startup-id', 'app', 'app2unit', 'env', 'exec', 'nohup', 'setsid',
                    'uwsm', 'uwsm-app'}

_SHELL_OPERATORS = {'&&', '||', ';', '&'}


def _program_kind(words_lst: 'list[str]') -> 'int | None':
    """Kind of list one simple command opens, or None."""
    words_lst = list(words_lst)
    while words_lst and (words_lst[0] in _WRAPPER_WORDS
                            or '=' in words_lst[0].partition('/')[0]):
        words_lst.pop(0)
    if not words_lst:
        return None
    program, args_lst = os.path.basename(words_lst[0]), words_lst[1:]

    if program in _FIXED_LAUNCHERS_DCT:
        return _FIXED_LAUNCHERS_DCT[program]

    if program in _SHELL_PROGRAMS:
        return _APPS if tuple(args_lst[-3:]) in _SHELL_LAUNCHER_ENDINGS else None

    if program not in _MODAL_LAUNCHERS_DCT or _NOT_A_LAUNCHER_OPTIONS.intersection(args_lst):
        return None
    mode_options, opens_without_mode = _MODAL_LAUNCHERS_DCT[program]
    for idx, arg_str in enumerate(args_lst):
        option_str, has_value, mode_str = arg_str.partition('=')
        if option_str not in mode_options:
            continue
        if not has_value:
            mode_str = args_lst[idx + 1] if idx + 1 < len(args_lst) else ''
        return _MODE_KINDS_DCT.get(mode_str.partition(',')[0].lower())
    return _APPS if opens_without_mode else None


def launcher_kind(command_str: str, _nested: bool = False) -> 'int | None':
    """Kind of list a command line opens (applications sort before
    commands), or None when it is not known to be a launcher."""
    try:
        lexer = shlex.shlex(command_str, posix=True, punctuation_chars=';&|')
        lexer.whitespace_split = True
        lexer.commenters = ''
        words_lst = list(lexer)
    except ValueError:
        return None

    # Of a pipe only the first command counts: the others are fed their entries.
    simple_cmds_lst = [[]]
    is_fed = False
    for word_str in words_lst:
        if word_str in ('|', '|&'):
            is_fed = True
        elif word_str in _SHELL_OPERATORS:
            is_fed = False
            simple_cmds_lst.append([])
        elif not is_fed:
            simple_cmds_lst[-1].append(word_str)

    for simple_cmd_lst in simple_cmds_lst:
        if not _nested and len(simple_cmd_lst) == 3 and simple_cmd_lst[1] in ('-c', '-lc') \
                and os.path.basename(simple_cmd_lst[0]) in ('sh', 'bash', 'zsh', 'fish'):
            kind = launcher_kind(simple_cmd_lst[2], _nested=True)
        else:
            kind = _program_kind(simple_cmd_lst)
        if kind is not None:
            return kind
    return None


def pick_launcher_bind(binds_lst):
    """The WMBind to use as the launcher, or None."""
    ranked_lst = []
    for idx, bind in enumerate(binds_lst):
        if bind.action != ACTION_EXEC:
            continue
        kind = launcher_kind(bind.argument)
        if kind is not None:
            keys_cnt = bind.combo.count('-')
            is_lone_key = keys_cnt == 0 and bind.combo != 'Super'
            ranked_lst.append(((is_lone_key, kind, keys_cnt, idx), bind))
    return min(ranked_lst)[1] if ranked_lst else None

# End of file #
