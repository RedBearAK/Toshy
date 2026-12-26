#!/usr/bin/env python3
"""
tests/test_cosmic_compose_key.py

Tests for the COSMIC Compose key step of 'setup_toshy.py' and the module it uses,
'toshy_common/cosmic_xkb_config.py', and for 'toshy-xkb-check' outside a desktop session:

- remove_xkb_option() takes 'compose:rctrl' out of the 'options' value of COSMIC's RON file and
  leaves every other byte as it was: the option alone (then 'None'), first, in the middle, last,
  with blanks, twice, among many others, with CRLF line ends, fields in another order, with and
  without trailing commas, comments, a string that only looks like an options field. Files of
  another shape are left alone, with what was found named.
- cosmic_compose_key_step() with a scratch HOME: asks only on COSMIC when the file that applies
  holds the option; Enter removes it, writes one backup, and a second run asks nothing; 'n',
  an unreadable answer (end of input) and three answers it does not take leave the file as it
  is; a pre-answer on the command line is not asked; with no user file, COSMIC's default file
  is read (the seam is the XDG environment, as for COSMIC itself: '$XDG_DATA_HOME' and
  '$XDG_DATA_DIRS' point into the scratch folder) and the user file written from it, the
  default file untouched; a copy in an '/etc'-like folder outside those is not read; a link is
  not followed.
- The settings are read again right before the write: a change made while the question is open
  (another field, more options, the option removed, a user file that appears, a link, another
  shape) is kept or refused, never overwritten with what the first read found.
- The warning path after the step: with only the Compose option, a yes leaves nothing for the XKB
  check; with a second option that takes Right Ctrl, the XKB check still reports that one.
- The step runs after the GNOME extension step in "install" and in the questions of
  "install-user-files" and "nix-install"; the pre-answer option is on all three commands.
- 'toshy-xkb-check' with no desktop detected says that it could not check the desktop's settings
  instead of reporting no problem, and still reads COSMIC's file in the home folder; with no
  user file it reads COSMIC's default file; a file that is not UTF-8 is reported as unreadable.
- The note at the end of the uninstall names the first backup (only the note is run here: the
  uninstall itself acts on the real home folder).

'setup_toshy.py' is imported as a module as in 'tests/test_setup_gnome_ext_step.py'.

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261221'

import io
import os
import sys
import glob
import stat
import types
import shutil
import argparse
import builtins
import tempfile
import contextlib

REPO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO_DIR)
sys.dont_write_bytecode = True      # importing the installer must not leave a cache in the repo

_fake_logger = types.ModuleType('toshy_common.logger')
_fake_logger.debug = lambda *args, **kwargs: None
_fake_logger.error = lambda *args, **kwargs: None
_fake_logger.warn = lambda *args, **kwargs: None
_fake_logger.info = lambda *args, **kwargs: None
_fake_logger.VERBOSE = False
_fake_logger.FLUSH = False
_saved_logger = sys.modules.get('toshy_common.logger')
sys.modules['toshy_common.logger'] = _fake_logger

_saved_environ = dict(os.environ)
_saved_print = builtins.print
_saved_sys_path = list(sys.path)
_saved_sys_prefix = sys.prefix
import setup_toshy as installer
os.environ.clear()
os.environ.update(_saved_environ)
builtins.print = _saved_print
sys.path[:] = _saved_sys_path
sys.prefix = _saved_sys_prefix
if _saved_logger is not None:
    sys.modules['toshy_common.logger'] = _saved_logger

from toshy_common import cosmic_xkb_config as xkbcfg      # noqa: E402
from toshy_common import xkb_check                        # noqa: E402
from tests.installer_names import whole_installer     # noqa: E402
installer = whole_installer(installer)


_MISSING = object()
OPTION = 'compose:rctrl'

# What Pop!_OS's installer writes (distinst, 'set_cosmic_xkb_config()')
POP_FILE = ('(\n'
            '    rules: "",\n'
            '    model: "pc105",\n'
            '    layout: "us",\n'
            '    variant: "",\n'
            '    options: Some("lv3:ralt_switch,compose:rctrl"),\n'
            '    repeat_delay: 600,\n'
            '    repeat_rate: 25,\n'
            ')\n')


def _with_options(value_text, newline='\n'):
    """POP_FILE with another 'options' value ('None' or 'Some("...")') and line ends."""
    text = POP_FILE.replace('Some("lv3:ralt_switch,compose:rctrl")', value_text)
    return text.replace('\n', newline)


def _expect_removed(before_value, after_value, newline='\n'):
    text = _with_options(before_value, newline)
    result, new_text, _detail = xkbcfg.remove_xkb_option(text, OPTION)
    expected = _with_options(after_value, newline)
    assert result == xkbcfg.RESULT_REMOVED, (before_value, result)
    assert new_text == expected, (before_value, new_text)
    # Every other field is still there, unchanged
    for field_line in ('rules: ""', 'model: "pc105"', 'layout: "us"', 'variant: ""',
                        'repeat_delay: 600', 'repeat_rate: 25'):
        assert new_text.count(field_line) == 1, (field_line, new_text)
    return new_text


# ── The RON edit ────────────────────────────────────────────────────────────

def test_option_alone_first_middle_last():
    _expect_removed('Some("compose:rctrl")', 'None')
    _expect_removed('Some("lv3:ralt_switch,compose:rctrl")', 'Some("lv3:ralt_switch")')
    _expect_removed('Some("compose:rctrl,grp:alt_shift_toggle,lv3:ralt_switch")',
                    'Some("grp:alt_shift_toggle,lv3:ralt_switch")')
    _expect_removed('Some("caps:escape,compose:rctrl,terminate:ctrl_alt_bksp")',
                    'Some("caps:escape,terminate:ctrl_alt_bksp")')
    return True


def test_blanks_duplicates_and_near_names():
    # Blanks around items stay with the items that are kept
    _expect_removed('Some("lv3:ralt_switch, compose:rctrl ,  caps:escape")',
                    'Some("lv3:ralt_switch,  caps:escape")')
    # Blanks inside Some( ... ) are kept; the option twice goes both times
    _expect_removed('Some( "compose:rctrl,terminate:ctrl_alt_bksp, compose:rctrl" )',
                    'Some( "terminate:ctrl_alt_bksp" )')
    # Only blanks and empty items left: no option is left, so 'None'
    _expect_removed('Some(" compose:rctrl , ")', 'None')
    # Other options that use Right Ctrl, and names that only start the same, are not touched
    _expect_removed('Some("compose:rctrl-altgr,ctrl:swap_rwin_rctl,compose:rctrl,lv3:switch")',
                    'Some("compose:rctrl-altgr,ctrl:swap_rwin_rctl,lv3:switch")')
    # Case matters in XKB option names: 'Compose:RCtrl' is not the option
    text = _with_options('Some("Compose:RCtrl,caps:escape")')
    assert xkbcfg.remove_xkb_option(text, OPTION)[:2] == (xkbcfg.RESULT_NOT_PRESENT, None)
    return True


def test_varied_options_and_a_long_list():
    # Three and more different options, out of order, one repeated after a gap, one odd item
    # (an empty item between two commas)
    before = 'Some("grp:alt_shift_toggle,caps:escape,compose:rctrl,lv3:ralt_switch,,caps:escape,eurosign:e")'
    after = 'Some("grp:alt_shift_toggle,caps:escape,lv3:ralt_switch,,caps:escape,eurosign:e")'
    _expect_removed(before, after)
    names = ['grp:alt_shift_toggle', 'caps:escape', 'lv3:ralt_switch', 'eurosign:e', 'numpad:mac',
             'terminate:ctrl_alt_bksp', 'kpdl:dot']
    items = [f'{names[(index * 3) % len(names)]}' for index in range(400)]
    items.insert(171, OPTION)
    items.insert(23, 'altwin:swap_lalt_lwin')
    kept = [item for item in items if item != OPTION]
    _expect_removed(f'Some("{",".join(items)}")', f'Some("{",".join(kept)}")')
    return True


def test_line_ends_field_order_and_commas():
    # Windows line ends are kept
    new_text = _expect_removed('Some("compose:rctrl,lv3:ralt_switch")', 'Some("lv3:ralt_switch")',
                                newline='\r\n')
    assert new_text.count('\r\n') == 9 and '\n' not in new_text.replace('\r\n', '')
    # Fields in another order, no trailing comma, a struct name in front, one line
    text = 'XkbConfig(options:Some("compose:rctrl,caps:escape"),layout:"de",variant:"nodeadkeys",model:"",rules:"")'
    result, new_text, _detail = xkbcfg.remove_xkb_option(text, OPTION)
    assert result == xkbcfg.RESULT_REMOVED
    assert new_text == 'XkbConfig(options:Some("caps:escape"),layout:"de",variant:"nodeadkeys",model:"",rules:"")'
    # Options last, with a trailing comma after it
    text = '(layout: "fr", repeat_rate: 30, options: Some("compose:rctrl"),)\n'
    assert xkbcfg.remove_xkb_option(text, OPTION)[1] == '(layout: "fr", repeat_rate: 30, options: None,)\n'
    return True


def test_comments_and_lookalike_strings():
    text = ('(\n'
            '    // options: Some("compose:rctrl") was the old value\n'
            '    variant: "options: Some(\\"compose:rctrl\\")",\n'
            '    /* a /* nested */ comment */ options: Some("compose:rctrl,caps:escape"),\n'
            '    layout: "us",\n'
            ')\n')
    result, new_text, _detail = xkbcfg.remove_xkb_option(text, OPTION)
    assert result == xkbcfg.RESULT_REMOVED
    assert new_text == text.replace('options: Some("compose:rctrl,caps:escape")', 'options: Some("caps:escape")')
    return True


def test_nothing_to_do():
    for text, expected_detail in [(_with_options('None'), "'options: None'"),
                                    ('(layout: "us", variant: "")', "no 'options' field"),
                                    ('()', "no 'options' field")]:
        result, new_text, detail = xkbcfg.remove_xkb_option(text, OPTION)
        assert (result, new_text, detail) == (xkbcfg.RESULT_NO_OPTIONS, None, expected_detail), text
    result, new_text, detail = xkbcfg.remove_xkb_option(_with_options('Some("lv3:ralt_switch,caps:escape")'), OPTION)
    assert (result, new_text) == (xkbcfg.RESULT_NOT_PRESENT, None)
    assert detail == "options 'lv3:ralt_switch,caps:escape'"
    return True


def test_other_shapes_are_left_alone():
    cases = [
        ('', 'an empty file'),
        ('  \n\t\n', 'an empty file'),
        ('{ "layout": "us", "options": "compose:rctrl" }', 'no "(" opening the settings'),
        ('[ "compose:rctrl" ]', 'no "(" opening the settings'),
        ('(options: "compose:rctrl")', "an 'options' value that is not None or Some"),
        ('(options: Some(r"compose:rctrl"))', "an 'options' value that is not one string"),
        ('(options: Some("compose:rctrl\\u{2c}caps:escape"))', "an escape sequence"),
        ('(options: Some("compose:rctrl"), options: None)', "2 'options' fields"),
        ('(options: Some("compose:rctrl")) trailing words', "text after the settings"),
        ('(options: Some("compose:rctrl")', 'parentheses that do not match'),
        ('(layout: "us, options: Some(', 'a string that is not closed'),
        ('(/* options: Some("compose:rctrl") ', 'a comment that is not closed'),
    ]
    for text, expected_part in cases:
        result, new_text, detail = xkbcfg.remove_xkb_option(text, OPTION)
        assert result == xkbcfg.RESULT_UNEXPECTED and new_text is None, (text, result)
        assert expected_part in detail, (text, detail)
    return True


def test_options_list():
    assert xkbcfg.options_list(POP_FILE) == ['lv3:ralt_switch', 'compose:rctrl']
    assert xkbcfg.options_list(_with_options('Some(" caps:escape ,, eurosign:e")')) == ['caps:escape', 'eurosign:e']
    assert xkbcfg.options_list(_with_options('None')) == []
    return True


def test_user_path_follows_xdg_config_home():
    home = '/home/somebody'
    assert xkbcfg.user_xkb_config_path({}, home) == \
        '/home/somebody/.config/cosmic/com.system76.CosmicComp/v1/xkb_config'
    assert xkbcfg.user_xkb_config_path({'XDG_CONFIG_HOME': '/srv/conf'}, home) == \
        '/srv/conf/cosmic/com.system76.CosmicComp/v1/xkb_config'
    # A relative value is not used (the XDG rule)
    assert xkbcfg.user_xkb_config_path({'XDG_CONFIG_HOME': 'conf'}, home).startswith('/home/somebody/.config/')
    return True


def test_default_paths_follow_xdg_data_dirs():
    rel = 'cosmic/com.system76.CosmicComp/v1/xkb_config'
    home = '/home/somebody'
    assert xkbcfg.default_xkb_config_paths({}, home) == [
        f'/home/somebody/.local/share/{rel}', f'/usr/local/share/{rel}', f'/usr/share/{rel}']
    environ = {'XDG_DATA_HOME': '/srv/data', 'XDG_DATA_DIRS': '/opt/share:relative:/usr/share:'}
    assert xkbcfg.default_xkb_config_paths(environ, home) == [
        f'/srv/data/{rel}', f'/opt/share/{rel}', f'/usr/share/{rel}']
    # Only relative folders given: the defaults; never '/etc/cosmic'
    paths = xkbcfg.default_xkb_config_paths({'XDG_DATA_DIRS': 'share', 'XDG_DATA_HOME': 'data'}, home)
    assert paths[1:] == [f'/usr/local/share/{rel}', f'/usr/share/{rel}'] and not any(path.startswith('/etc') for path in paths)
    return True


# ── The installer step, with a scratch HOME ────────────────────────────────

class _StandIn:
    """Replace names in a module for the length of a 'with' block, then put them back."""

    def __init__(self, module, **replacements):
        self.module = module
        self.replacements = replacements
        self.saved = {}

    def __enter__(self):
        for name, value in self.replacements.items():
            self.saved[name] = getattr(self.module, name, _MISSING)
            setattr(self.module, name, value)
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved.items():
            if value is _MISSING:
                delattr(self.module, name)
            else:
                setattr(self.module, name, value)
        return False


class _Scratch:
    """A scratch HOME (and system folder) for one case: HOME points there, XDG_CONFIG_HOME is
    unset, and '$XDG_DATA_HOME' and '$XDG_DATA_DIRS' point to scratch folders: COSMIC's default
    file is looked for there ('system_path' in the second data folder)."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix='toshy-cosmic-compose-')
        self.home = os.path.join(self.root, 'home')
        os.makedirs(self.home)
        self.user_path = os.path.join(self.home, '.config', xkbcfg.COSMIC_COMP_XKB_REL_PATH)
        self.data_home = os.path.join(self.root, 'data-home')
        self.data_dirs = [os.path.join(self.root, 'local-share'), os.path.join(self.root, 'share')]
        self.system_path = os.path.join(self.data_dirs[1], xkbcfg.COSMIC_COMP_XKB_REL_PATH)
        self.etc_path = os.path.join(self.root, 'etc', xkbcfg.COSMIC_COMP_XKB_REL_PATH)
        self.saved_env = {}

    def __enter__(self):
        for name, value in (('HOME', self.home), ('XDG_CONFIG_HOME', None),
                            ('XDG_DATA_HOME', self.data_home),
                            ('XDG_DATA_DIRS', ':'.join(['relative/share'] + self.data_dirs))):
            self.saved_env[name] = os.environ.get(name)
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return self

    def __exit__(self, *exc_info):
        for name, value in self.saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        shutil.rmtree(self.root)
        return False

    def put(self, path, text, mode=0o644):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='') as file:
            file.write(text)
        os.chmod(path, mode)

    def read(self, path):
        with open(path, encoding='utf-8', newline='') as file:
            return file.read()

    def backups(self):
        return sorted(glob.glob(glob.escape(self.user_path) + '.toshy-backup-*'))

    def folder_names(self):
        return sorted(os.listdir(os.path.dirname(self.user_path)))


def _run_step(answers=None, desktop='cosmic', pre_answer=None):
    """Run cosmic_compose_key_step() once; 'answers' is the list of what the user types (an
    EOFError instance stands for the end of input). Returns (questions asked, printed text)."""
    asked = []
    answers = list(answers or [])

    def fake_input(prompt):
        asked.append(prompt)
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):        # the user changes something while the question is open
            return answer()
        return answer

    errors = []
    fake_cnfg = types.SimpleNamespace(separator='-' * 20, cosmic_compose_removal_wanted=pre_answer)
    fake_env = types.SimpleNamespace(DESKTOP_ENV=desktop)
    printed = io.StringIO()
    with _StandIn(installer, cnfg=fake_cnfg, env_ctx=fake_env, input=fake_input,
                  error=lambda message, *args, **kwargs: errors.append(str(message)),
                  debug=lambda *args, **kwargs: None), \
            contextlib.redirect_stdout(printed):
        installer.cosmic_compose_key_step()
    return asked, printed.getvalue() + '\n'.join(errors)


QUESTION = 'Remove the Compose key from Right Ctrl? [Y/n]: '


def test_step_enter_removes_once_with_one_backup():
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE, mode=0o640)
        asked, text = _run_step([''])
        assert asked == [QUESTION], asked
        assert scratch.read(scratch.user_path) == POP_FILE.replace(
            'Some("lv3:ralt_switch,compose:rctrl")', 'Some("lv3:ralt_switch")')
        assert stat.S_IMODE(os.stat(scratch.user_path).st_mode) == 0o640
        backups = scratch.backups()
        assert len(backups) == 1 and scratch.read(backups[0]) == POP_FILE, backups
        assert f"'{backups[0]}'" in text and f"Removed 'compose:rctrl' from COSMIC's keyboard settings in '{scratch.user_path}'" in text, text
        assert "Pop!_OS installer sets this" in text and 'Special Character Entry > Compose key' in text
        # No temporary file is left next to it
        assert scratch.folder_names() == sorted(['xkb_config', os.path.basename(backups[0])])
        # A second run finds nothing to do: no question, no second backup
        asked, text = _run_step([])
        assert asked == [] and scratch.backups() == backups
    return True


def test_step_answer_words():
    for answers, removed in [(['y'], True), (['YES '], True), (['n'], False), (['No'], False),
                                (['maybe', 'y'], True), (['x', 'q', 'n'], False),
                                (['x', 'q', 'what'], False), ([EOFError()], False)]:
        with _Scratch() as scratch:
            scratch.put(scratch.user_path, POP_FILE)
            asked, text = _run_step(answers)
            assert len(asked) == len(answers), (answers, asked)
            assert (scratch.read(scratch.user_path) != POP_FILE) == removed, answers
            assert (len(scratch.backups()) == 1) == removed, answers
            if not removed:
                assert "Leaving 'compose:rctrl' in COSMIC's keyboard settings." in text, text
                assert scratch.folder_names() == ['xkb_config'], scratch.folder_names()
            if isinstance(answers[0], EOFError):
                assert "'--remove-cosmic-compose-key=yes' or '=no'" in text, text
    return True


def test_step_pre_answer_is_not_asked():
    for pre_answer in (True, False):
        with _Scratch() as scratch:
            scratch.put(scratch.user_path, POP_FILE)
            asked, text = _run_step([], pre_answer=pre_answer)
            assert asked == []
            assert (scratch.read(scratch.user_path) != POP_FILE) == pre_answer
            answer_word = 'yes' if pre_answer else 'no'
            assert f"pre-answered '{answer_word}' on the command line" in text, text
    return True


def test_step_writes_user_file_from_system_file():
    system_text = POP_FILE.replace('layout: "us"', 'layout: "pt"').replace('\n', '\r\n')
    with _Scratch() as scratch:
        scratch.put(scratch.system_path, system_text)
        asked, text = _run_step([''])
        assert asked == [QUESTION]
        assert scratch.read(scratch.system_path) == system_text
        assert scratch.read(scratch.user_path) == system_text.replace(
            'Some("lv3:ralt_switch,compose:rctrl")', 'Some("lv3:ralt_switch")')
        assert stat.S_IMODE(os.stat(scratch.user_path).st_mode) == 0o644
        assert scratch.backups() == []
        assert f"in '{scratch.system_path}'." in text and f"with everything else kept, in '{scratch.user_path}'." in text, text
    # The data home comes first: its file is the one read (here without the option)
    with _Scratch() as scratch:
        scratch.put(scratch.system_path, POP_FILE)
        home_text = _with_options('Some("caps:escape,lv3:ralt_switch")')
        scratch.put(os.path.join(scratch.data_home, xkbcfg.COSMIC_COMP_XKB_REL_PATH), home_text)
        asked, _text = _run_step([])
        assert asked == [] and not os.path.exists(scratch.user_path)
    # A copy outside the data folders (as Pop!_OS's '/etc/cosmic' one) is not read
    with _Scratch() as scratch:
        scratch.put(scratch.etc_path, POP_FILE)
        asked, _text = _run_step([])
        assert asked == [] and not os.path.exists(scratch.user_path)
    # The user's own file wins: without the option there, the default file does not matter
    with _Scratch() as scratch:
        scratch.put(scratch.system_path, POP_FILE)
        own_text = _with_options('Some("caps:escape")')
        scratch.put(scratch.user_path, own_text)
        asked, _text = _run_step([])
        assert asked == [] and scratch.read(scratch.user_path) == own_text
    # Neither file: nothing to do
    with _Scratch() as scratch:
        asked, _text = _run_step([])
        assert asked == [] and not os.path.exists(scratch.user_path)
    return True


def test_step_leaves_other_cases_alone():
    # Not COSMIC
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        asked, _text = _run_step([], desktop='gnome')
        assert asked == [] and scratch.read(scratch.user_path) == POP_FILE
    # A file of another shape: named, not asked, not changed
    with _Scratch() as scratch:
        odd_text = '{ "options": "compose:rctrl" }\n'
        scratch.put(scratch.user_path, odd_text)
        asked, text = _run_step([])
        assert asked == [] and scratch.read(scratch.user_path) == odd_text
        assert f"'{scratch.user_path}' is not in the form the" in text and 'no "(" opening the settings' in text, text
    # A link (a file managed by another tool): not followed, not changed
    with _Scratch() as scratch:
        target_path = os.path.join(scratch.root, 'managed-xkb_config')
        scratch.put(target_path, POP_FILE)
        os.makedirs(os.path.dirname(scratch.user_path))
        os.symlink(target_path, scratch.user_path)
        asked, text = _run_step([])
        assert asked == [] and scratch.read(target_path) == POP_FILE and os.path.islink(scratch.user_path)
        assert 'are a link or not a plain file' in text, text
    return True


# Options the user sets in COSMIC Settings while the question is open: a near name of the
# target first, one option repeated after a gap, the target in the middle
CHANGED_OPTIONS = 'Some("compose:rctrl-altgr,lv3:ralt_switch,compose:rctrl,caps:escape,lv3:ralt_switch,eurosign:e")'
CHANGED_KEPT = 'Some("compose:rctrl-altgr,lv3:ralt_switch,caps:escape,lv3:ralt_switch,eurosign:e")'


def test_step_reads_again_after_the_question():
    # Another field and more options changed while the question is open: the change is kept,
    # only the target option goes, and the backup holds the changed file
    changed_text = _with_options(CHANGED_OPTIONS).replace('layout: "us"', 'layout: "us,de"')
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        def edit_then_yes():
            scratch.put(scratch.user_path, changed_text)
            return ''
        asked, text = _run_step([edit_then_yes])
        assert asked == [QUESTION], asked
        assert scratch.read(scratch.user_path) == changed_text.replace(CHANGED_OPTIONS, CHANGED_KEPT), text
        backups = scratch.backups()
        assert len(backups) == 1 and scratch.read(backups[0]) == changed_text, backups
    # The option removed by the user meanwhile: nothing written, no backup
    removed_text = _with_options('Some("caps:escape,lv3:ralt_switch,eurosign:e")')
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        def remove_then_yes():
            scratch.put(scratch.user_path, removed_text)
            return 'y'
        asked, text = _run_step([remove_then_yes])
        assert scratch.read(scratch.user_path) == removed_text and scratch.backups() == []
        assert scratch.folder_names() == ['xkb_config'], scratch.folder_names()
        assert "changed in the meantime and no longer hold 'compose:rctrl'" in text, text
        assert 'Removed ' not in text, text
    return True


def test_step_user_file_appears_during_the_question():
    # Only COSMIC's default file at first; a user file holding the option and a second layout
    # appears meanwhile: that file is edited (not replaced by the default file's text), with a copy
    appeared_text = (POP_FILE.replace('layout: "us"', 'layout: "us,ru"')
                        .replace('Some("lv3:ralt_switch,compose:rctrl")', 'Some("grp:win_space_toggle,compose:rctrl,caps:escape")'))
    with _Scratch() as scratch:
        scratch.put(scratch.system_path, POP_FILE)
        def appear_then_yes():
            scratch.put(scratch.user_path, appeared_text)
            return ''
        asked, text = _run_step([appear_then_yes])
        assert asked == [QUESTION], asked
        assert "You have no settings file of your own yet." in text, text
        assert scratch.read(scratch.user_path) == appeared_text.replace(
            'Some("grp:win_space_toggle,compose:rctrl,caps:escape")', 'Some("grp:win_space_toggle,caps:escape")'), text
        backups = scratch.backups()
        assert len(backups) == 1 and scratch.read(backups[0]) == appeared_text, backups
        assert scratch.read(scratch.system_path) == POP_FILE
    # A user file without the option appears meanwhile: nothing written, no backup
    own_text = _with_options('Some("caps:escape,eurosign:e,caps:escape")').replace('layout: "us"', 'layout: "fi"')
    with _Scratch() as scratch:
        scratch.put(scratch.system_path, POP_FILE)
        def appear_without_then_yes():
            scratch.put(scratch.user_path, own_text)
            return 'yes'
        asked, text = _run_step([appear_without_then_yes])
        assert scratch.read(scratch.user_path) == own_text and scratch.backups() == []
        assert "changed in the meantime and no longer hold 'compose:rctrl'" in text, text
    return True


def test_step_refuses_a_link_or_shape_that_appears_during_the_question():
    # The user file becomes a link meanwhile: refused, nothing written through it
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        target_path = os.path.join(scratch.root, 'dotfiles-xkb_config')
        scratch.put(target_path, POP_FILE)
        def link_then_yes():
            os.remove(scratch.user_path)
            os.symlink(target_path, scratch.user_path)
            return ''
        asked, text = _run_step([link_then_yes])
        assert asked == [QUESTION]
        assert os.path.islink(scratch.user_path) and scratch.read(target_path) == POP_FILE
        assert scratch.backups() == [] and 'are a link or not a plain file' in text, text
        assert 'Removed ' not in text, text
    # The file takes another shape meanwhile: left alone, the shape named
    odd_text = '(options: Some("compose:rctrl"), layout: "us", options: None)\n'
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        def reshape_then_yes():
            scratch.put(scratch.user_path, odd_text)
            return 'y'
        asked, text = _run_step([reshape_then_yes])
        assert scratch.read(scratch.user_path) == odd_text and scratch.backups() == []
        assert f"'{scratch.user_path}' is not in the form the" in text and "2 'options' fields" in text, text
    return True


def test_warning_path_after_the_step():
    """What the config service's XKB check sees after the step: nothing after a yes when the
    Compose option was the only issue; the other option still, when there is a second one."""
    def findings():
        checker = xkb_check.XKBOptionsCheck.__new__(xkb_check.XKBOptionsCheck)
        checker.env_ctx = types.SimpleNamespace(DESKTOP_ENV='cosmic', SESSION_TYPE='wayland', WINDOW_MGR='cosmic-comp')
        checker.findings, checker.notes, checker.sources_read = [], [], []
        checker.desktop_detected = True
        checker._check_etc_default_keyboard = lambda: None     # the host's own file
        checker.check_for_issues()
        return [finding['option'] for finding in checker.get_findings()]

    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        assert findings() == ['compose:rctrl']
        _run_step(['y'])
        assert findings() == []
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, _with_options('Some("ctrl:rctrl_ralt,compose:rctrl,caps:escape")'))
        _run_step([''])
        assert findings() == ['ctrl:rctrl_ralt']
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        _run_step(['n'])
        assert findings() == ['compose:rctrl']
    return True


# ── Where the step runs, and its option ────────────────────────────────────

class _Reached(Exception):
    pass


def _stop():
    raise _Reached()


def _run_with_stubs(run_fn, stubs):
    reached = []
    saved = {name: getattr(installer, name) for name in stubs}
    saved_env = installer.env_ctx
    saved_cnfg = getattr(installer, 'cnfg', _MISSING)
    installer.cnfg = installer.InstallerSettings()
    try:
        installer.env_ctx = saved_env.replace(DESKTOP_ENV='cosmic', SESSION_TYPE='wayland', DISTRO_ID='pop')
        for name, stub_fn in stubs.items():
            def recorder(*args, name=name, stub_fn=stub_fn, **kwargs):
                reached.append(name)
                return stub_fn()
            setattr(installer, name, recorder)
        try:
            run_fn()
        except _Reached:
            pass
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        installer.env_ctx = saved_env
        if saved_cnfg is _MISSING:
            del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
    return reached


def test_step_order_in_both_sequences():
    def run_install():
        installer.cnfg.prep_only = False
        installer.cnfg.skip_update_check = True
        installer.run_install_sequence(installer.cnfg)
    stubs = {
        'runtime_link_state':           lambda: ('/nonexistent/toshy-runtime', 'absent'),
        'config_folder_state':          lambda: ('folder', None),
        'ask_admin_capability':         lambda: None,
        'dot_Xmodmap_warning':          lambda: None,
        'get_environment_info':         lambda: None,
        'get_supported_distro_ids_lst': lambda: ['pop', 'ubuntu', 'fedora'],
        'refuse_missing_fedora_pkg_mgr': lambda: None,
        'gnome_extensions_step':        lambda: None,
        'cosmic_compose_key_step':      lambda: None,
        'check_kde_app_switcher':       _stop,
        'check_polo_window_info':       _stop,
        'elevate_privileges':           _stop,
    }
    reached = _run_with_stubs(run_install, stubs)
    assert reached[-3:] == ['gnome_extensions_step', 'cosmic_compose_key_step', 'check_polo_window_info'], reached
    question_stubs = {'gnome_extensions_step': lambda: None, 'cosmic_compose_key_step': lambda: None,
                        'check_kde_app_switcher': _stop}
    reached = _run_with_stubs(installer.ask_user_files_questions, question_stubs)
    assert reached == ['gnome_extensions_step', 'cosmic_compose_key_step'], reached
    return True


def test_option_on_three_commands():
    runners = {'install': 'run_install_sequence', 'install-user-files': 'run_user_files_sequence',
                'nix-install': 'run_nix_install_sequence'}
    saved = {name: getattr(installer, name) for name in runners.values()}
    saved_argv = list(sys.argv)
    saved_cnfg = getattr(installer, 'cnfg', _MISSING)
    installer.cnfg = installer.InstallerSettings()
    seen = []
    try:
        for name in runners.values():
            def runner(cnfg, name=name):
                seen.append((name, cnfg.cosmic_compose_removal_wanted, list(cnfg.given_options)))
                raise _Reached()
            setattr(installer, name, runner)
        for command in ('install', 'nix-install', 'install-user-files'):
            for given in (['--remove-cosmic-compose-key=no'], ['--remove-cosmic-compose-key', 'yes'], []):
                installer.cnfg.cosmic_compose_removal_wanted = None
                sys.argv = ['setup_toshy.py', command] + given
                try:
                    installer.main()
                except _Reached:
                    pass
    finally:
        for name, value in saved.items():
            setattr(installer, name, value)
        sys.argv = saved_argv
        if saved_cnfg is _MISSING:
            del installer.cnfg
        else:
            installer.cnfg = saved_cnfg
    assert [answer for _name, answer, _opts in seen] == [False, True, None] * 3, seen
    assert [name for name, _answer, _opts in seen] == (['run_install_sequence'] * 3 + ['run_nix_install_sequence'] * 3
                                                        + ['run_user_files_sequence'] * 3), seen
    assert seen[0][2] == [('--remove-cosmic-compose-key', 'no')] and seen[2][2] == [], seen
    args = argparse.Namespace(remove_cosmic_compose_key='yes', fancy_pants=True)
    assert installer.given_cli_options(args) == [('--fancy-pants', None), ('--remove-cosmic-compose-key', 'yes')]
    assert '--remove-cosmic-compose-key' in installer.SHARED_INSTALL_OPTIONS
    return True


# ── toshy-xkb-check outside a desktop session ──────────────────────────────

def _report(desktop, user_text=None, x_server_options=None, prepare=None):
    """Run the check and its report against a scratch HOME; 'x_server_options' stands for
    what 'setxkbmap -query' answers (None: no X server answers). 'prepare' gets the scratch
    folder before the check, to put other files there."""
    with _Scratch() as scratch:
        if user_text is not None:
            scratch.put(scratch.user_path, user_text)
        if prepare is not None:
            prepare(scratch)
        fake_env = types.SimpleNamespace(DESKTOP_ENV=desktop, SESSION_TYPE='none_detected' if desktop == 'none_detected' else 'wayland',
                                        WINDOW_MGR='none_detected')
        with _StandIn(xkb_check, detect_environment=lambda: fake_env):
            checker = xkb_check.XKBOptionsCheck()
        checker._check_etc_default_keyboard = lambda: None     # the host's own file
        def fake_query():
            if x_server_options is not None:
                checker.sources_read.append('setxkbmap -query')
                checker._analyze_options(x_server_options, 'setxkbmap -query')
        checker._check_setxkbmap_query = fake_query             # not the host's own X server
        fake_which = lambda name: '/usr/bin/setxkbmap' if name == 'setxkbmap' else None
        with _StandIn(xkb_check, shutil=types.SimpleNamespace(which=fake_which)):
            checker.check_for_issues()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            checker.print_report()
        return checker, printed.getvalue(), scratch.user_path


def test_xkb_check_without_a_session():
    checker, text, user_path = _report('none_detected', _with_options('Some("caps:escape")'))
    assert 'No problematic XKB options detected' not in text, text
    assert "Result: The desktop's keyboard settings could not be checked" in text, text
    assert f"    '{user_path}'" in text and 'No desktop session was detected' in text, text
    # COSMIC's file in the home folder is read anyway, and an issue there is reported
    checker, text, user_path = _report('none_detected', POP_FILE)
    assert [finding['option'] for finding in checker.get_findings()] == ['compose:rctrl']
    assert 'Found 1 issue(s)!' in text and f'Found in:     {user_path}' in text, text
    assert 'No desktop session was detected' in text
    # Nothing readable at all
    _checker, text, _user_path = _report('none_detected')
    assert 'Nothing else could be read here.' in text, text
    # No desktop detected, but an X server answered (a window manager env_context does not
    # know): its answer is the session's, so the old result line stays and COSMIC's file is
    # not read
    _checker, text, user_path = _report('none_detected', POP_FILE, x_server_options='grp:alt_shift_toggle')
    assert 'Result: No problematic XKB options detected.' in text and 'No desktop session' not in text, text
    assert user_path not in text, text
    # In a session the old result line stays
    _checker, text, _user_path = _report('cosmic', _with_options('Some("caps:escape")'))
    assert 'Result: No problematic XKB options detected.' in text and 'No desktop session' not in text, text
    return True


def test_xkb_check_reads_the_default_file():
    """No user file: COSMIC's default file (from the XDG data folders) is the one checked."""
    for desktop in ('cosmic', 'none_detected'):
        seen = []
        def put_default(scratch):
            scratch.put(scratch.system_path, _with_options('Some("caps:escape,compose:rctrl,eurosign:e")'))
            seen.append(scratch.system_path)
        checker, text, user_path = _report(desktop, prepare=put_default)
        assert not os.path.lexists(user_path)
        assert [finding['option'] for finding in checker.get_findings()] == ['compose:rctrl'], desktop
        assert f'Found in:     {seen[0]}' in text, text
    return True


def test_xkb_check_file_that_is_not_utf8():
    """Bytes that are not UTF-8 in COSMIC's file: no exception, reported as unreadable, and no
    all-clear, in a COSMIC session and with no desktop detected."""
    for desktop in ('cosmic', 'none_detected'):
        def put_bytes(scratch):
            os.makedirs(os.path.dirname(scratch.user_path), exist_ok=True)
            with open(scratch.user_path, 'wb') as file:
                file.write(POP_FILE.encode('utf-8').replace(b'layout: "us"', b'layout: "\xff\xfe\x80us"'))
        checker, text, user_path = _report(desktop, prepare=put_bytes)
        assert checker.get_findings() == [], desktop
        assert checker.sources_unreadable == [user_path], checker.sources_unreadable
        assert f"Could not read COSMIC's keyboard settings file '{user_path}'" in text, text
        assert "Result: The desktop's keyboard settings could not be checked" in text, text
        assert 'No problematic XKB options detected' not in text, text
    return True


def test_uninstall_names_the_first_backup():
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        _run_step([''])
        first = scratch.backups()[0]
        scratch.put(scratch.user_path, POP_FILE)
        _run_step(['y'])
        assert len(scratch.backups()) == 2 and scratch.backups()[0] == first, scratch.backups()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            installer.print_cosmic_compose_backup_note()
        text = printed.getvalue()
        assert f"settings as they were before are kept in '{first}'." in text, text
    # No backup, no note
    with _Scratch() as scratch:
        scratch.put(scratch.user_path, POP_FILE)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            installer.print_cosmic_compose_backup_note()
        assert printed.getvalue() == ''
    return True


def main():
    test_fns = [
        test_option_alone_first_middle_last,
        test_blanks_duplicates_and_near_names,
        test_varied_options_and_a_long_list,
        test_line_ends_field_order_and_commas,
        test_comments_and_lookalike_strings,
        test_nothing_to_do,
        test_other_shapes_are_left_alone,
        test_options_list,
        test_user_path_follows_xdg_config_home,
        test_default_paths_follow_xdg_data_dirs,
        test_step_enter_removes_once_with_one_backup,
        test_step_answer_words,
        test_step_pre_answer_is_not_asked,
        test_step_writes_user_file_from_system_file,
        test_step_leaves_other_cases_alone,
        test_step_reads_again_after_the_question,
        test_step_user_file_appears_during_the_question,
        test_step_refuses_a_link_or_shape_that_appears_during_the_question,
        test_warning_path_after_the_step,
        test_step_order_in_both_sequences,
        test_option_on_three_commands,
        test_xkb_check_without_a_session,
        test_xkb_check_reads_the_default_file,
        test_xkb_check_file_that_is_not_utf8,
        test_uninstall_names_the_first_backup,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except AssertionError as assert_err:
            print(f'FAIL {test_fn.__name__}: {assert_err}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
