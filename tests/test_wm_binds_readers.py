#!/usr/bin/env python3
"""
tests/test_wm_binds_readers.py

Focused tests for reading the launcher from the bindings that Hyprland,
i3, Sway and niri users write themselves: which commands count as a
launcher, which binding is picked, and what happens when the bindings
cannot be read or hold no launcher; and niri's own screenshot actions.

The query tools are replaced by a fake and config files are planted in a
temporary folder; no compositor is asked. The Hyprland entries follow the
format string in Hyprland's source (HyprCtl.cpp 0.50, ipc/s1/Commands.cpp).
"""
__version__ = '20261225'

import os
import sys
import types
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# Stub sibling deps BEFORE package imports (proc_launcher pulls the
# xwaykeyz logger; logger not needed in isolated tests).
_fake_proc_launcher = types.ModuleType('toshy_common.proc_launcher')
_fake_proc_launcher.launch_detached = lambda args, **kwargs: False
sys.modules['toshy_common.proc_launcher'] = _fake_proc_launcher
_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
sys.modules['toshy_common.logger'] = _fake_logger

from toshy_common.env_context import EnvironmentContext
from toshy_common.screenshots import resolve_outputs as resolve_screenshots
from toshy_common.shortcut_detect import sc_det_wm_binds
from toshy_common.shortcut_detect.sc_det_result import (
    SOURCE_DEFAULTS_TABLE,
    SOURCE_LIVE_SETTINGS,
    STATUS_DISABLED,
    STATUS_RESOLVED,
)
from toshy_common.spotlight_input import SLOT_LAUNCHER_UI, resolve_outputs
from toshy_common.spotlight_input.spli_launcher_cmds import launcher_kind


_DEFAULT    = (STATUS_RESOLVED, 'Super-d', SOURCE_DEFAULTS_TABLE)
_DISABLED   = (STATUS_DISABLED, None, SOURCE_LIVE_SETTINGS)


def _live(combo_str: str) -> tuple:
    return (STATUS_RESOLVED, combo_str, SOURCE_LIVE_SETTINGS)


def _check(label_str: str, ok: bool) -> bool:
    print(f'  [{"PASS" if ok else "FAIL"}] {label_str}')
    return ok


def _launcher(desktop_env: str, replies_dct=None, files_dct=None, signature='test',
                resolve_fn=resolve_outputs, slot_name=SLOT_LAUNCHER_UI) -> tuple:
    """Resolve a slot with fake tool replies ({tool and query: parsed
    JSON}) and files planted under XDG_CONFIG_HOME."""
    names_lst = ['XDG_CONFIG_HOME', 'HYPRLAND_INSTANCE_SIGNATURE', 'NIRI_CONFIG']
    saved_dct = {name: os.environ.pop(name, None) for name in names_lst}
    saved_tool_json = sc_det_wm_binds._tool_json
    with tempfile.TemporaryDirectory() as temp_dir:
        for rel_path, text_str in (files_dct or {}).items():
            file_path = os.path.join(temp_dir, rel_path)
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w', encoding='utf-8') as file_obj:
                file_obj.write(text_str)
        # Always named, so a config in the host's '/etc/niri' is never read.
        os.environ['NIRI_CONFIG'] = os.path.join(temp_dir, 'niri', 'config.kdl')
        os.environ['XDG_CONFIG_HOME'] = temp_dir
        if signature:
            os.environ['HYPRLAND_INSTANCE_SIGNATURE'] = signature
        replies_dct = dict(replies_dct or {})
        replies_dct.setdefault('swaymsg get_version',
            {'loaded_config_file_name': os.path.join(temp_dir, 'sway', 'config')})
        # Without '-r' i3-msg answers with the plain config text, not JSON.
        sc_det_wm_binds._tool_json = lambda args_lst: (
            None if args_lst[0] == 'i3-msg' and '-r' not in args_lst
            else replies_dct.get(f'{args_lst[0]} {args_lst[-1]}'))
        try:
            result = resolve_fn(EnvironmentContext(DESKTOP_ENV=desktop_env))[slot_name]
        finally:
            sc_det_wm_binds._tool_json = saved_tool_json
            for name, value in saved_dct.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value
    return (result.status, result.combo, result.source)


def test_launcher_commands() -> bool:
    print('\n--- which commands are launchers ---')
    all_ok = True
    for command_str in (
            'rofi -show drun', '/usr/bin/rofi -modi "drun,emoji:x" -show combi -show-icons',
            'wofi --show drun', 'wofi --show=drun -I', 'fuzzel', 'hyprlauncher', 'walker', 'anyrun',
            'pkill rofi || rofi -show drun', 'pidof wofi && pkill wofi || wofi -S drun',
            'uwsm app -- fuzzel', 'env GTK_THEME=Dark:light exec tofi-drun --drun-launch=true',
            "sh -c 'pkill fuzzel; fuzzel'", 'qs -c noctalia-shell ipc call launcher toggle',
            'dms ipc call spotlight toggle', 'noctalia msg panel-toggle launcher'):
        all_ok &= _check(f'applications: {command_str}', launcher_kind(command_str) == 0)
    for command_str in (
            'dmenu_run', 'rofi -show run', 'bemenu-run -i',
            'dmenu_path | dmenu | xargs swaymsg exec --'):
        all_ok &= _check(f'commands: {command_str}', launcher_kind(command_str) == 1)
    for command_str in (
            '', 'kitty', '~/.config/rofi/launcher.sh', 'rofi', 'rofi -show emoji',
            'rofi -show power-menu -modi power-menu:rofi-power-menu', 'rofi -show',
            'cliphist list | wofi --dmenu | cliphist decode | wl-copy', 'fuzzel --dmenu',
            'wofi --show dmenu', 'walker -m clipboard', 'walker --modules=emojis',
            'dms ipc call clipboard toggle', 'qs ipc call launcher clipboard',
            'notify-send fuzzel', "sh -c 'unclosed", 'pkill fuzzel'):
        all_ok &= _check(f'not a launcher: {command_str!r}', launcher_kind(command_str) is None)
    return all_ok


def _hypr_bind(modmask, key_str, argument, dispatcher='exec', **changes_dct) -> dict:
    entry_dct = {
        'locked': False, 'mouse': False, 'release': False, 'repeat': False, 'longPress': False,
        'non_consuming': False, 'has_description': False, 'modmask': modmask, 'submap': '',
        'key': key_str, 'keycode': 0, 'catch_all': False, 'description': '',
        'dispatcher': dispatcher, 'arg': argument}
    entry_dct.update(changes_dct)
    return entry_dct


def test_hyprland() -> bool:
    print('\n--- Hyprland ---')
    terminal = _hypr_bind(64, 'Q', 'kitty')
    clipboard = _hypr_bind(64, 'V', 'cliphist list | wofi --dmenu | wl-copy')
    drun = _hypr_bind(64, 'R', 'wofi --show drun')
    all_ok = True
    for label_str, entries, expected in (
            ('the launcher among others', [terminal, clipboard, drun], _live('Super-R')),
            ('window rules before the command',
                [_hypr_bind(68, 'slash', '[float; center] rofi -show drun')], _live('C-Super-Slash')),
            ('bare Super tap', [terminal, _hypr_bind(64, 'SUPER_L', 'fuzzel', release=True)],
                _live('Super')),
            ('applications before commands, then fewer keys',
                [_hypr_bind(64, 'D', 'rofi -show run'), _hypr_bind(73, 'R', 'fuzzel'), drun],
                _live('Super-R')),
            ('only in a submap, on the mouse or held long',
                [terminal, _hypr_bind(0, 'R', 'fuzzel', submap='menu'),
                    _hypr_bind(64, 'mouse:274', 'fuzzel', mouse=True),
                    _hypr_bind(64, 'R', 'fuzzel', longPress=True)], _DISABLED),
            ('on a keycode', [terminal, _hypr_bind(64, '', 'fuzzel', keycode=40)], _DEFAULT),
            ('on a modifier Toshy does not send', [_hypr_bind(128, 'R', 'fuzzel')], _DEFAULT),
            ("default key runs the user's script",
                [terminal, _hypr_bind(64, 'D', '~/bin/menu.sh')], _DEFAULT),
            ('default key closes the window',
                [terminal, _hypr_bind(64, 'D', '', dispatcher='killactive')], _DISABLED),
            ('Lua config, command hidden', [_hypr_bind(64, 'R', '17',
                dispatcher='HL.Dispatcher(exec_cmd)')], _DEFAULT),
            ('no answer', None, _DEFAULT),
            ('an object', {'binds': []}, _DEFAULT),
            ('entries of another shape', [drun, ['exec']], _DEFAULT),
            ('fields of another type', [_hypr_bind('SUPER', 'R', 'fuzzel')], _DEFAULT)):
        all_ok &= _check(f'{label_str}: {expected[1]}',
            _launcher('hyprland', {'hyprctl -j': entries}) == expected)
    all_ok &= _check('session not known: default, hyprctl not asked',
        _launcher('hyprland', {'hyprctl -j': [drun]}, signature=None) == _DEFAULT)
    return all_ok


_SWAY_CONFIG = '''
# bindsym $mod+x exec fuzzel
set $mod Mod4
set $modx Mod1
set $menu "fuzzel \\
    --width 40"
bindsym $mod+Return exec foot
bindsym --locked $modx+Shift+p exec --no-startup-id $menu
bindsym --input-device=1:1:other $mod+m exec fuzzel
input type:keyboard {
    xkb_layout eu
}
mode "launch" {
    bindsym r exec fuzzel
}
'''


def test_i3_and_sway() -> bool:
    print('\n--- i3 and Sway ---')

    def _sway(text_str, **files_dct):
        return _launcher('sway', {'swaymsg get_config': {'config': text_str}},
                            {f'sway/{name}.conf': text for name, text in files_dct.items()})

    all_ok = True
    for label_str, result, expected in (
            ('variables, a joined line and options', _sway(_SWAY_CONFIG), _live('Shift-Alt-p')),
            ('bindsym block', _sway('bindsym --locked {\n Mod4+space exec wofi --show drun\n}\n'),
                _live('Super-Space')),
            ('only in a mode', _sway('mode "x" {\n bindsym Mod4+r exec fuzzel\n}\n'), _DISABLED),
            ('a later binding of the same key wins',
                _sway('bindsym Mod4+r exec fuzzel\nbindsym Mod4+R kill\n'), _DISABLED),
            ('unbound again', _sway('bindsym Mod4+r exec fuzzel\nunbindsym Mod4+r\n'), _DISABLED),
            ('on a keycode', _sway('bindcode Mod4+40 exec fuzzel\n'), _DEFAULT),
            ('included files, one including itself',
                _sway('include *.conf\nbindsym $super+o exec $menu\n',
                        first='set $super Mod4\ninclude first.conf\n', second='set $menu tofi-drun\n'),
                _live('Super-o')),
            ('include by command is not run',
                _sway('include `touch ran; echo x.conf`\nbindsym Mod4+d exec foot\n',
                        x='bindsym Mod4+r exec fuzzel\n'), _DEFAULT),
            ('stray braces', _sway('}\n}\nbindsym Mod4+g exec fuzzel\n{\n'), _live('Super-g')),
            ('no answer', _launcher('sway'), _DEFAULT),
            ('another answer', _launcher('sway', {'swaymsg get_config': {'config': 7}}), _DEFAULT)):
        all_ok &= _check(f'Sway, {label_str}: {expected[1]}', result == expected)

    def _i3(reply):
        return _launcher('i3', {'i3-msg get_config': reply})

    for label_str, reply, expected in (
            ('variables replaced by i3', {'config': 'set $mod Mod1', 'included_configs': [
                {'path': '/a', 'variable_replaced_contents': 'bindsym Mod1+Return exec xterm\n'},
                {'path': '/b', 'variable_replaced_contents':
                    'bindsym Mod1+d exec --no-startup-id dmenu_run\n'}]}, _live('Alt-d')),
            ('before 4.20', {'config': 'set $mod Mod1\nbindsym $mod+p exec "rofi -show drun"\n'},
                _live('Alt-p')),
            ('files of another shape', {'config': '', 'included_configs': [{'path': '/a'}]}, _DEFAULT),
            ('no answer', None, _DEFAULT)):
        all_ok &= _check(f'i3, {label_str}: {expected[1]}', _i3(reply) == expected)
    return all_ok


_NIRI_CONFIG = r'''
input { keyboard { xkb { layout "us"; }; }; /* mod-key "Shift" */ }
include "extra/keys.kdl"
include optional=true "missing.kdl"
binds {
    // Mod+A { spawn "fuzzel"; }
    /-Mod+B { spawn "fuzzel"; }
    Mod+T hotkey-overlay-title="A \"terminal\" }" { spawn "alacritty"; }
    Mod+V { spawn-sh r#"cliphist list | fuzzel --dmenu | "wl-copy""#; }
    Mod+Shift+Slash repeat=false { spawn \
        "fuzzel" "--prompt" "a b"; }
}
'''


def test_niri() -> bool:
    print('\n--- niri ---')

    def _niri(text_str, **files_dct):
        planted_dct = {f'niri/extra/{name}.kdl': text for name, text in files_dct.items()}
        planted_dct['niri/config.kdl'] = text_str
        return _launcher('niri', files_dct=planted_dct)

    all_ok = True
    for label_str, result, expected in (
            ('comments, strings, a joined line',
                _niri(_NIRI_CONFIG, keys='// nothing\n'), _live('Shift-Super-Slash')),
            ('from an included file',
                _niri(_NIRI_CONFIG, keys='binds { Mod+Space { spawn-sh "fuzzel"; } }'),
                _live('Super-Space')),
            ('a later binding of the same key wins',
                _niri('include "extra/keys.kdl"\nbinds { mod+space { close-window; }; }',
                        keys='binds { Mod+Space { spawn "fuzzel"; }; }'), _DISABLED),
            ('another Mod key',
                _niri('binds { Mod+P { spawn "fuzzel"; }; }\ninput { mod-key "Alt"; }'), _live('Alt-P')),
            ("default key runs the user's script",
                _niri('binds { Mod+D { spawn "menu.sh"; }; }'), _DEFAULT),
            ('a key Toshy does not know',
                _niri('binds { Mod+WheelScrollUp { spawn "fuzzel"; }; }'), _DEFAULT),
            ('file including itself',
                _niri('include "extra/loop.kdl"', loop='include "loop.kdl"\n'), _DEFAULT),
            ('open block', _niri('binds { Mod+P { spawn "fuzzel"; }'), _DEFAULT),
            ('one brace too many', _niri('binds { Mod+P { spawn "fuzzel"; }; } }'), _DEFAULT),
            ('open string', _niri('binds { Mod+P { spawn "fuzzel; }; }'), _DEFAULT),
            ('no file', _launcher('niri'), _DEFAULT)):
        all_ok &= _check(f'{label_str}: {expected[1]}', result == expected)
    return all_ok


def test_niri_screenshots() -> bool:
    print('\n--- niri screenshot actions ---')
    config_str = '''binds {
        Mod+Shift+S { screenshot show-pointer=false; }
        Mod+S { screenshot; }
        Ctrl+Print { spawn "my-shot.sh"; }
        Alt+Print { close-window; }
    }'''
    all_ok = True
    for slot_name, files_dct, expected in (
            ('area_to_file', {'niri/config.kdl': config_str}, _live('Super-S')),
            ('interactive_ui', {'niri/config.kdl': config_str}, _live('Super-S')),
            ('fullscreen_to_clipboard', {'niri/config.kdl': config_str},
                (STATUS_RESOLVED, 'C-Print', SOURCE_DEFAULTS_TABLE)),
            ('window_to_file', {'niri/config.kdl': config_str}, _DISABLED),
            ('area_to_file', {}, (STATUS_RESOLVED, 'Print', SOURCE_DEFAULTS_TABLE))):
        all_ok &= _check(f'{slot_name}: {expected[1]} ({expected[2]})',
            _launcher('niri', files_dct=files_dct, resolve_fn=resolve_screenshots,
                        slot_name=slot_name) == expected)
    return all_ok


def main():
    results_lst = [
        test_launcher_commands(),
        test_hyprland(),
        test_i3_and_sway(),
        test_niri(),
        test_niri_screenshots(),
    ]
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
