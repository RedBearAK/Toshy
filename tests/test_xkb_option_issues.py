"""Tests for how 'toshy_common/xkb_check.py' judges XKB options.

The expected values come from keymaps compiled with libxkbcommon from xkeyboard-config 2.48:
whether each Ctrl key still gives Ctrl when pressed alone and held with a letter, and whether
Ctrl + left Shift (the Shift key Toshy presses for its own outputs) still gives both.

- Options that take a Ctrl key away are reported for that key, also when the name does not say
  which one ('lv3:switch' is the right Ctrl key).
- Layout toggles on two keys are not reported as taking Ctrl; those on Ctrl + left Shift are
  reported for the Shift, the others get a note in the report of 'toshy-xkb-check'.
- Options that move Left Ctrl to Caps Lock get a note too: the key chosen as Ctrl works.
- Options that only make another key a Ctrl key, or change its third level, are not reported.
- Unknown options that name a Ctrl key are reported.
"""

import io
import os
import sys
import types
import contextlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR               # noqa: E402,F401

from toshy_common import xkb_check                        # noqa: E402

RIGHT, LEFT, SHIFT = 'Right Ctrl', 'Left Ctrl', 'Left Shift, while Ctrl is held'


def _checker(options, *more_sources):
    checker = xkb_check.XKBOptionsCheck.__new__(xkb_check.XKBOptionsCheck)
    checker.env_ctx = types.SimpleNamespace(DESKTOP_ENV='xfce', SESSION_TYPE='x11', WINDOW_MGR='xfwm4')
    checker.findings, checker.notes, checker.sources_read, checker.sources_unreadable = [], [], [], []
    checker.session_checked = True
    for source in ('/etc/default/keyboard', *more_sources):
        checker._analyze_options(options, source)
    return checker


def _keys(options):
    return [(finding['option'], finding['key_name']) for finding in _checker(options).get_findings()]


def _report(checker):
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        checker.print_report()
    return printed.getvalue()


def test_options_that_take_a_ctrl_key():
    expected = {
        'compose:rctrl':                    [RIGHT],
        'ctrl:rctrl_ralt':                  [RIGHT],
        'ctrl:swap_ralt_rctl':              [RIGHT],
        'ctrl:swap_rwin_rctl':              [RIGHT],
        'grp:rctrl_switch':                 [RIGHT],
        'grp:rctrl_toggle':                 [RIGHT],
        'korean:rctrl_hangul':              [RIGHT],
        'korean:rctrl_hanja':               [RIGHT],
        'lv3:switch':                       [RIGHT],
        'lv5:rctrl_switch':                 [RIGHT],
        'compose:lctrl':                    [LEFT],
        'ctrl:lctrl_meta':                  [LEFT],
        'ctrl:swap_lalt_lctl':              [LEFT],
        'ctrl:swap_lalt_lctl_lwin':         [LEFT],
        'ctrl:swap_lwin_lctl':              [LEFT],
        'grp:lctrl_toggle':                 [LEFT],
        'altwin:ctrl_alt_win':              [RIGHT, LEFT],
        'grp:ctrl_select':                  [RIGHT, LEFT],
        'grp:lctrl_rctrl_switch':           [RIGHT, LEFT],
    }
    for option, key_names in expected.items():
        assert _keys(option) == [(option, key_name) for key_name in key_names], option


def test_toggles_on_ctrl_and_left_shift():
    for option in ('grp:lctrl_lshift_toggle', 'grp:ctrl_shift_toggle', 'grp:ctrl_shift_toggle_bidir'):
        assert _keys(option) == [(option, SHIFT)], option


def test_other_toggles_on_two_keys_get_a_note():
    for option in ('grp:rctrl_rshift_toggle', 'grp:rctrl_ralt_toggle', 'grp:lctrl_lalt_toggle',
                    'grp:ctrl_alt_toggle', 'grp:ctrl_alt_toggle_bidir', 'grp:lctrl_lwin_toggle',
                    'grp:lctrl_lwin_rctrl_menu', 'grp:ctrl_space_toggle'):
        checker = _checker(option, 'setxkbmap -query')
        assert checker.get_findings() == [], option
        assert len(checker.notes) == 1 and f"'{option}'" in checker.notes[0], (option, checker.notes)


def test_ctrl_on_caps_lock_gets_a_note():
    for option in ('ctrl:swapcaps', 'ctrl:swapcaps_hyper', 'ctrl:swapcaps_and_switch_layout',
                    'ctrl:hyper_capscontrol', 'ctrl:grouptoggle_capscontrol', 'Ctrl:SwapCaps!2'):
        checker = _checker(option, 'setxkbmap -query')
        assert checker.get_findings() == [], option
        assert len(checker.notes) == 1, (option, checker.notes)
        assert f"'{option}' moves Left Ctrl" in checker.notes[0] and 'Ctrl+Tab' in checker.notes[0], checker.notes


def test_options_that_leave_both_ctrl_keys():
    for option in ('ctrl:nocaps', 'ctrl:menu_rctrl', 'ctrl:ralt_rctrl', 'ctrl:aa_ctrl', 'ctrl:ac_ctrl',
                    'altwin:ctrl_win', 'altwin:ctrl_rwin', 'caps:ctrl_modifier', 'caps:swapescape',
                    'compose:rctrl-altgr', 'compose:lctrl-altgr', 'compose:menu', 'lv3:ralt_switch',
                    'lv3:caps_switch_capslock_with_ctrl', 'terminate:ctrl_alt_bksp', 'grp:toggle',
                    'grp:alt_shift_toggle', 'grp:shifts_toggle', 'shift:both_capslock'):
        checker = _checker(option)
        assert (checker.get_findings(), checker.notes) == ([], []), option


def test_unknown_options():
    """Names that are in no rules list: judged by their words."""
    assert _keys('future:rctrl_compose') == [('future:rctrl_compose', RIGHT)]
    assert _keys('future:use_lctrl') == [('future:use_lctrl', LEFT)]
    assert _keys('ctrl:swap_menu_rctl') == [('ctrl:swap_menu_rctl', RIGHT)]
    assert _keys('ctrl:rctrl_altgr') == [('ctrl:rctrl_altgr', RIGHT)]
    assert _keys('ctrl:caps_lctrl') == []
    assert _keys('grp:rctrl_space_toggle') == []
    assert _keys('grp:rctrl_lshift_toggle') == [('grp:rctrl_lshift_toggle', SHIFT)]
    for odd_text in ('', ':', 'grp:', 'grp', ':::', '!2', 'ctrl:_', ' , ,'):
        assert _keys(odd_text) == [], odd_text


def test_letter_case_blanks_and_layout_numbers():
    assert _keys(' Compose:RCtrl ') == [('Compose:RCtrl', RIGHT)]
    assert _keys('grp:rctrl_toggle!2') == [('grp:rctrl_toggle!2', RIGHT)]
    assert _keys('lv3:switch!3') == [('lv3:switch!3', RIGHT)]


def test_several_options():
    mx_linux = 'grp:rctrl_rshift_toggle,terminate:ctrl_alt_bksp,grp_led:scroll'
    checker = _checker(mx_linux)
    assert checker.get_findings() == [] and checker.get_effects() == []
    text = _report(checker)
    assert 'Result: No problematic XKB options detected.' in text, text
    assert "'grp:rctrl_rshift_toggle' switches the layout" in text, text
    assert 'standard XKB assignments' not in text, text
    assert 'standard XKB assignments' in _report(_checker('caps:escape'))

    checker = _checker(mx_linux + ', compose:rctrl,ctrl:nocaps,lv3:switch,ctrl:swapcaps,ctrl:swap_lwin_lctl')
    assert [finding['option'] for finding in checker.get_findings()] == [
        'compose:rctrl', 'lv3:switch', 'ctrl:swap_lwin_lctl']
    effects = checker.get_effects()                             # one sentence per kind of issue
    assert len(effects) == 2 and 'copy' in effects[0] and 'Ctrl+Tab' in effects[1], effects
    assert len(checker.notes) == 2, checker.notes
    text = _report(checker)
    assert 'Found 3 issue(s)!' in text and all(f'Effect:       {effect}' in text for effect in effects), text


def test_fix_advice_names_the_compose_key_only_for_compose_options():
    for source in ('/home/somebody/.config/kxkbrc', 'gsettings (GNOME)',
                    '/home/somebody/.config/cosmic/com.system76.CosmicComp/v1/xkb_config'):
        for option, names_compose in (('compose:rctrl', True), ('grp:ctrl_shift_toggle', False),
                                        ('lv3:switch', False), ('Compose:LCtrl', True)):
            checker = _checker('')
            checker._analyze_options(option, source)
            text = _report(checker)
            assert 'Fix: ' in text and ('Compose' in text.split('Fix: ')[1]) == names_compose, text

# End of file #
