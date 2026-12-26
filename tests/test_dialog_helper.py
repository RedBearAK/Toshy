#!/usr/bin/env python3
"""
tests/test_dialog_helper.py

Checks 'toshy_common/dialog_helper.py' and the dialog call sites that use it, against stand-in
dialog programs only. Each test makes its own folder with tempfile.mkdtemp(), writes stand-ins
named 'zenity', 'zenity-gtk', 'qarma', 'kdialog' or 'xmessage' there (small Python programs
that record their arguments and can answer '--help-info', exit with a status, hang or kill
themselves), and makes that folder the whole PATH while it runs. No real dialog tool or
'notify-send' is ever started; the suite's fence refuses them besides.

  - Tool order per installed set (several sets, and irregular ones: only xmessage, qarma with
    a zenity that cannot run, a zenity killed on its probe): zenity before qarma for markup
    and plain dialogs alike, kdialog after the zenity family for markup and plain text (both
    configs show the context dialog with it), and the PLAIN_TEXT_ONLY rule through a custom
    order.
  - A 'zenity' or 'zenity-gtk' that is qarma (its '--help-info' names qarma, or it is a link
    to the installed qarma), alone and beside other tools, gets qarma's arguments for markup
    and plain text, and both configs set 'zenity_is_qarma' and log it; a real zenity, or one
    whose probe says nothing, in the same places keeps zenity's arguments.
  - A probe slower than its limit is not kept: zenity stays chosen, without its icon on that
    call and with it from the next; a probe that always hangs keeps zenity without its icon,
    each probe bounded, at most one background probe at a time.
  - The argument list per tool and kind (icon option from the probe, '--no-markup' before
    '--text' for qarma, '<qt>' and '<br>' for kdialog, plain text for xmessage). For kdialog
    markup: the spaces its message box would collapse as '&nbsp;' (single spaces between
    words kept, tags untouched, escaped values kept escaped), and '--geometry' from the text
    (floor, the measured context text, cap for thousands of lines or characters).
  - Hostile text: values and titles starting with '-', holding '<b>', '&', newlines, NUL,
    backslashes, lone surrogates, or far past the length limits; in both configs, also in a
    non-UTF-8 locale, where arrows and guillemets turn into '<' and '>' before escaping.
  - A hanging tool (blocking call and probe), a tool that kills itself, error statuses, no
    tool, bad arguments: a DialogResult every time, never an exception.
  - Detached calls never probe and never wait; the background probe fills the cache. A
    caller that exits right after the call still gets its dialog (20 runs, in a Python
    without the keymapper's modules, like the installer), and the dialog outlives it. A tool
    that cannot be executed gives no_tool or failed, and the context dialog's fallback line.
  - Against main: the context dialog of both configs and the XKB warning (both used the
    config's zenity-gtk, qarma, zenity) give main's argument list with zenity, zenity-gtk
    plus zenity, all three, or qarma alone installed (with qarma, the helper adds only
    '--selectable-labels' where offered, and '--no-markup' for plain text). With qarma and
    zenity both installed they differ on purpose: zenity now shows them, with main's zenity
    arguments, and the older names follow. The installer's reminder, plain 'zenity' on main,
    gives main's list where zenity is the first zenity-family tool installed, and now follows
    the shared order where there are others or none. The references are frozen copies of
    main's code.
  - Each tool, of every family, is started under its own name: a compiled stand-in records
    the argv[0] it was given and the file that ran, for the probe, the blocking start and the
    detached start, with a same-named stand-in in a folder later on PATH that must not run.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261223'

import os
import sys
import json
import time
import types
import shutil
import signal
import tempfile
import textwrap
import contextlib
import subprocess
import importlib.util

REPO_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from toshy_common import dialog_helper
from toshy_common import runtime_utils
from toshy_common import terminal_utils

CONFIG_DIR = os.path.join(REPO_DIR, 'default-toshy-config')
CONFIG_FILES = ('toshy_config.py', 'toshy_config_barebones.py')
CALLS_LOG = 'calls.log'
PROBES_LOG = 'probes.log'
WAIT_LIMIT_S = 15

HELP_ZENITY_FOUR = ('Info options\n  --text=TEXT            Set the dialog text\n'
                    '  --icon=ICON-NAME       Set the dialog icon\n  --no-wrap\n  --no-markup\n')
HELP_ZENITY_THREE = ('Info options\n  --text=TEXT\n  --icon-name=ICON-NAME  Set the dialog icon\n'
                     '  --no-wrap\n  --no-markup\n  --ellipsize\n')
HELP_QARMA_SELECTABLE = ('Info options\n  --text=TEXT\n  --icon-name=ICON-NAME\n  --no-wrap\n'
                         '  --no-markup\n  --ellipsize\n  --selectable-labels    QARMA ONLY!\n')
HELP_QARMA_OLDER = 'Info options\n  --text=TEXT\n  --icon-name=ICON-NAME\n  --no-wrap\n'
HELP_NO_ICON = 'Info options\n  --text=TEXT\n  --no-wrap\n'

STAND_IN_TEXT = '''#!{python} -I
import os, sys, json, time, signal
here = os.path.dirname(os.path.abspath(__file__))
name = os.path.basename(__file__)
with open(os.path.join(here, name + '.json'), encoding='utf-8') as setup_file:
    setup = json.load(setup_file)
args = sys.argv[1:]
if args[:1] == ['--help-info']:
    with open(os.path.join(here, '{probes_log}'), 'a', encoding='utf-8') as probes_file:
        probes_file.write(json.dumps({{'tool': name, 'pid': os.getpid()}}) + '\\n')
    behaviour = setup.get('help', 'answer')
    slow_marker = os.path.join(here, name + '.slow-done')
    if behaviour == 'slow-once' and not os.path.exists(slow_marker):
        open(slow_marker, 'w').close()
        time.sleep(30)
    if behaviour == 'hang':
        time.sleep(120)
    if behaviour == 'die':
        os.kill(os.getpid(), signal.SIGKILL)
    if behaviour.startswith('exit:'):
        sys.exit(int(behaviour[5:]))
    sys.stdout.write(setup.get('help_text', ''))
    sys.exit(0)
with open(os.path.join(here, '{calls_log}'), 'a', encoding='utf-8') as log_file:
    log_file.write(json.dumps({{'tool': name, 'args': args, 'cwd': os.getcwd(),
                               'pid': os.getpid()}}) + '\\n')
behaviour = setup.get('run', 'exit:0')
if behaviour == 'linger':
    time.sleep(2)
    with open(os.path.join(here, '{calls_log}'), 'a', encoding='utf-8') as log_file:
        log_file.write(json.dumps({{'tool': name, 'finished': True}}) + '\\n')
    sys.exit(0)
if behaviour == 'hang':
    time.sleep(120)
if behaviour == 'die':
    os.kill(os.getpid(), signal.SIGKILL)
sys.exit(int(behaviour[5:]))
'''


###################################################################################################
##  Stand-ins and helpers

def _write_stand_in(tools_dir, tool_name, help_text='', help_behaviour='answer',
                    run_behaviour='exit:0'):
    tool_path = os.path.join(tools_dir, tool_name)
    with open(tool_path, 'w', encoding='utf-8') as tool_file:
        tool_file.write(STAND_IN_TEXT.format(python=sys.executable, calls_log=CALLS_LOG,
                                             probes_log=PROBES_LOG))
    os.chmod(tool_path, 0o755)
    with open(tool_path + '.json', 'w', encoding='utf-8') as setup_file:
        json.dump({'help': help_behaviour, 'help_text': help_text, 'run': run_behaviour},
                  setup_file)
    return tool_path


@contextlib.contextmanager
def _scratch():
    scratch_dir = tempfile.mkdtemp(prefix='dialog-helper-test-')
    try:
        tools_dir = os.path.join(scratch_dir, 'tools')
        os.makedirs(tools_dir)
        yield scratch_dir, tools_dir
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)


@contextlib.contextmanager
def _only_on_path(tools_dir):
    """PATH is the stand-in folder alone while the block runs; the probe cache is empty."""
    old_path = os.environ.get('PATH')
    os.environ['PATH'] = tools_dir
    with dialog_helper._probe_cache_lock:
        dialog_helper._probe_cache.clear()
    try:
        yield
    finally:
        if old_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = old_path
        with dialog_helper._probe_cache_lock:
            dialog_helper._probe_cache.clear()


@contextlib.contextmanager
def _captured_logs():
    """The helper's debug and error lines, as ('debug' or 'error', text)."""
    lines = []
    old_debug, old_error = dialog_helper.debug, dialog_helper.error
    dialog_helper.debug = lambda *args, **kwargs: lines.append(
        ('debug', ' '.join(str(arg) for arg in args)))
    dialog_helper.error = lambda *args, **kwargs: lines.append(
        ('error', ' '.join(str(arg) for arg in args)))
    try:
        yield lines
    finally:
        dialog_helper.debug, dialog_helper.error = old_debug, old_error


def _read_calls(tools_dir):
    calls_path = os.path.join(tools_dir, CALLS_LOG)
    if not os.path.exists(calls_path):
        return []
    with open(calls_path, encoding='utf-8') as calls_file:
        return [json.loads(line) for line in calls_file if line.strip()]


def _wait_for(condition, limit_s=WAIT_LIMIT_S):
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


def _wait_for_calls(tools_dir, count=1):
    assert _wait_for(lambda: len(_read_calls(tools_dir)) >= count), \
        f'stand-in not called {count} time(s) within {WAIT_LIMIT_S} s'
    return _read_calls(tools_dir)


def _tool(name, path='/stand-in/' + 'tool', icon_option=None, takes_selectable=False):
    return dialog_helper.DialogTool(name, path, dialog_helper.TOOL_FAMILIES[name], icon_option,
                                    takes_selectable)


###################################################################################################
##  Order

def test_tool_order_per_installed_set():
    """The first usable tool of DIALOG_TOOL_ORDER wins: zenity-gtk, zenity, then qarma;
    kdialog after them for markup and plain text, xmessage last."""
    cases = [
        # (stand-ins: name -> (help text, help behaviour)), markup, expected tool
        ({'zenity': (HELP_ZENITY_FOUR, 'answer'), 'qarma': (HELP_QARMA_OLDER, 'answer'),
          'kdialog': ('', 'answer'), 'xmessage': ('', 'answer')}, True, 'zenity'),
        ({'zenity-gtk': (HELP_ZENITY_THREE, 'answer'), 'zenity': (HELP_QARMA_OLDER, 'answer'),
          'kdialog': ('', 'answer')}, False, 'zenity-gtk'),
        ({'kdialog': ('', 'answer'), 'xmessage': ('', 'answer')}, True, 'kdialog'),
        ({'kdialog': ('', 'answer'), 'xmessage': ('', 'answer')}, False, 'kdialog'),
        ({'kdialog': ('', 'answer')}, True, 'kdialog'),
        ({'xmessage': ('', 'answer'), 'zenity': (HELP_NO_ICON, 'answer')}, False, 'zenity'),
        # irregular sets
        ({'xmessage': ('', 'answer')}, True, 'xmessage'),
        ({'qarma': (HELP_QARMA_SELECTABLE, 'answer'), 'zenity': ('', 'exit:127')}, True, 'qarma'),
        ({'zenity': ('', 'exit:127'), 'kdialog': ('', 'answer')}, False, 'kdialog'),
        ({'zenity': ('', 'exit:127'), 'kdialog': ('', 'answer')}, True, 'kdialog'),
        ({'zenity': ('', 'exit:127')}, True, None),
        ({'zenity': ('', 'die'), 'xmessage': ('', 'answer')}, False, 'zenity'),
        ({'zenity': ('', 'exit:1'), 'xmessage': ('', 'answer')}, True, 'zenity'),
        ({}, True, None),
    ]
    for stand_ins, markup, expected in cases:
        with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
                _captured_logs():
            for tool_name, (help_text, help_behaviour) in stand_ins.items():
                _write_stand_in(tools_dir, tool_name, help_text, help_behaviour)
            found = dialog_helper.find_dialog_tool(markup=markup)
            found_name = found.name if found else None
            assert found_name == expected, (sorted(stand_ins), found_name, expected)
            if found and found.name == 'zenity' and stand_ins['zenity'][1] in ('exit:1', 'die'):
                assert found.icon_option is None, found     # usable, but without an icon

    # A custom order that keeps kdialog to plain text: the PLAIN_TEXT_ONLY rule still works.
    plain_kdialog_order = tuple(
        (name, dialog_helper.PLAIN_TEXT_ONLY if name == 'kdialog' else rule)
        for name, rule in dialog_helper.DIALOG_TOOL_ORDER)
    with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
        _write_stand_in(tools_dir, 'kdialog')
        _write_stand_in(tools_dir, 'xmessage')
        assert dialog_helper.find_dialog_tool(True, plain_kdialog_order).name == 'xmessage'
        assert dialog_helper.find_dialog_tool(False, plain_kdialog_order).name == 'kdialog'
        assert dialog_helper.find_dialog_tool(True).name == 'kdialog'
    return True


def test_order_constant_names_known_tools():
    """Every tool in the order has a family, the zenity family comes first (zenity before
    qarma), kdialog sits just before xmessage for markup and plain text, and xmessage is
    last."""
    names = [tool_name for tool_name, _rule in dialog_helper.DIALOG_TOOL_ORDER]
    assert names == ['zenity-gtk', 'zenity', 'qarma', 'kdialog', 'xmessage'], names
    for tool_name, text_rule in dialog_helper.DIALOG_TOOL_ORDER:
        assert tool_name in dialog_helper.TOOL_FAMILIES, tool_name
        assert text_rule in (dialog_helper.ANY_TEXT, dialog_helper.PLAIN_TEXT_ONLY), text_rule
    rules = dict(dialog_helper.DIALOG_TOOL_ORDER)
    assert rules['kdialog'] == dialog_helper.ANY_TEXT, rules
    return True


def test_zenity_comes_before_qarma():
    """The maintainer's decision: with qarma and zenity both installed, a markup dialog and
    a plain dialog both go to zenity (zenity 4.2 shows the context dialog as written; qarma
    1.1.1 wraps it despite '--no-wrap', collapses runs of spaces and ignores '--title')."""
    installed_sets = [
        {'qarma': HELP_QARMA_SELECTABLE, 'zenity': HELP_ZENITY_FOUR},
        {'qarma': HELP_QARMA_OLDER, 'zenity': HELP_ZENITY_THREE, 'kdialog': '', 'xmessage': ''},
        {'xmessage': '', 'qarma': HELP_QARMA_SELECTABLE, 'zenity': HELP_NO_ICON},
    ]
    for stand_ins in installed_sets:
        for markup, text in ((True, '<b>Class:</b>   \'app\'\n<i>end</i>'),
                             (False, 'Plain   text\nsecond line')):
            with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs():
                for tool_name, help_text in stand_ins.items():
                    _write_stand_in(tools_dir, tool_name, help_text)
                result = dialog_helper.show_dialog(dialog_helper.KIND_INFO, 'Toshy Order',
                                                   text, markup=markup, detached=False,
                                                   wait_timeout_s=WAIT_LIMIT_S)
                calls = _read_calls(tools_dir)
                assert result.dialog_started, (sorted(stand_ins), markup, result)
                assert [call['tool'] for call in calls] == ['zenity'], (sorted(stand_ins),
                                                                        markup, calls)
    return True


def _link_stand_in(tools_dir, link_name, target_name):
    """A link 'link_name -> target_name' in tools_dir. The stand-in reads its setup by the
    name it was started under, so the link gets a copy of the target's setup."""
    link_path = os.path.join(tools_dir, link_name)
    os.symlink(target_name, link_path)
    shutil.copyfile(os.path.join(tools_dir, target_name + '.json'), link_path + '.json')
    return link_path


def _install_set(tools_dir, stand_ins):
    """stand_ins: name -> help text, or ('link', target name) for a link to another
    stand-in (written after the plain ones)."""
    for tool_name, help_text in stand_ins.items():
        if not isinstance(help_text, tuple):
            _write_stand_in(tools_dir, tool_name, help_text)
    for tool_name, help_text in stand_ins.items():
        if isinstance(help_text, tuple):
            _link_stand_in(tools_dir, tool_name, help_text[1])


MARKUP_SAMPLE = '<b>Class:</b>   \'app\'\n<i>end</i>'
PLAIN_SAMPLE = 'Plain   text\nsecond <line> & more'

# A 'zenity' (or 'zenity-gtk') that is really qarma: (stand-ins, the tool chosen, whether it
# answers with '--selectable-labels').
QARMA_NAMED_ZENITY_SETS = [
    ({'zenity': HELP_QARMA_SELECTABLE}, 'zenity', True),
    # a wrapper script named 'zenity', no 'qarma' installed
    ({'xmessage': '', 'zenity': HELP_QARMA_SELECTABLE, 'kdialog': ''}, 'zenity', True),
    # a link 'zenity -> qarma' to an older qarma whose help does not name itself: only the
    # same-file signal tells
    ({'qarma': HELP_QARMA_OLDER, 'zenity': ('link', 'qarma'), 'xmessage': ''}, 'zenity', False),
    # a link to a qarma that names itself
    ({'qarma': HELP_QARMA_SELECTABLE, 'zenity': ('link', 'qarma')}, 'zenity', True),
    # 'zenity-gtk' as qarma, with a real zenity next to it
    ({'zenity': HELP_ZENITY_FOUR, 'zenity-gtk': HELP_QARMA_SELECTABLE}, 'zenity-gtk', True),
]

# A real zenity in the same positions keeps zenity's arguments: (stand-ins, the tool chosen).
REAL_ZENITY_SETS = [
    ({'zenity': HELP_ZENITY_FOUR}, 'zenity'),
    ({'xmessage': '', 'zenity': HELP_ZENITY_THREE, 'kdialog': ''}, 'zenity'),
    ({'qarma': HELP_QARMA_SELECTABLE, 'zenity': HELP_ZENITY_FOUR, 'xmessage': ''}, 'zenity'),
    # 'zenity-gtk' real, 'zenity' qarma: zenity-gtk is first and keeps zenity's shape
    ({'zenity-gtk': HELP_ZENITY_FOUR, 'zenity': HELP_QARMA_SELECTABLE}, 'zenity-gtk'),
    # empty or missing probe output: the name's family
    ({'zenity': ''}, 'zenity'),
    ({'zenity': HELP_NO_ICON, 'qarma': ''}, 'zenity'),
]


def _shown_args(stand_ins, markup, text):
    """Install the set, show one blocking dialog, return (tool name, its arguments)."""
    with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
        _install_set(tools_dir, stand_ins)
        result = dialog_helper.show_dialog(dialog_helper.KIND_INFO, 'Toshy Family', text,
                                           markup=markup, detached=False,
                                           wait_timeout_s=WAIT_LIMIT_S)
        assert result.dialog_started, (sorted(stand_ins), markup, result)
        calls = _read_calls(tools_dir)
        assert len(calls) == 1, calls
        return calls[0]['tool'], calls[0]['args'], result.tool.family


def test_qarma_under_the_name_zenity_gets_qarma_arguments():
    """A 'zenity' or 'zenity-gtk' that is qarma (its '--help-info' names qarma, or it is the
    same file as the installed qarma) gets qarma's arguments: '<br>' for newlines in markup,
    '--no-markup' before '--text' for plain text, '--selectable-labels' where offered."""
    for stand_ins, expected_tool, selectable in QARMA_NAMED_ZENITY_SETS:
        tool_name, args, family = _shown_args(stand_ins, True, MARKUP_SAMPLE)
        assert (tool_name, family) == (expected_tool, 'qarma'), (sorted(stand_ins), tool_name,
                                                                 family)
        assert args[-1] == '--text=' + MARKUP_SAMPLE.replace('\n', '<br>'), (stand_ins, args)
        assert '--no-markup' not in args, args
        assert ('--selectable-labels' in args) == selectable, (stand_ins, args)

        tool_name, args, family = _shown_args(stand_ins, False, PLAIN_SAMPLE)
        assert (tool_name, family) == (expected_tool, 'qarma'), (sorted(stand_ins), tool_name)
        assert args[-2:] == ['--no-markup', '--text=' + PLAIN_SAMPLE], (stand_ins, args)
        assert ('--selectable-labels' in args) == selectable, (stand_ins, args)
    return True


def test_real_zenity_keeps_zenity_arguments():
    """A real zenity in the same positions (and one whose probe says nothing) keeps zenity's
    arguments: real newlines, plain text escaped, no qarma options."""
    for stand_ins, expected_tool in REAL_ZENITY_SETS:
        tool_name, args, family = _shown_args(stand_ins, True, MARKUP_SAMPLE)
        assert (tool_name, family) == (expected_tool, 'zenity'), (sorted(stand_ins), tool_name,
                                                                  family)
        assert args[-1] == '--text=' + MARKUP_SAMPLE, (stand_ins, args)

        tool_name, args, family = _shown_args(stand_ins, False, PLAIN_SAMPLE)
        assert (tool_name, family) == (expected_tool, 'zenity'), (sorted(stand_ins), tool_name)
        assert args[-1] == ('--text=Plain   text\nsecond &lt;line&gt; &amp; more'), args
        for qarma_option in ('--no-markup', '--selectable-labels'):
            assert qarma_option not in args, (stand_ins, args)
    return True


def test_qarma_marker_not_in_zenity_help():
    """The marker is absent from the zenity fixtures and present in qarma's."""
    marker = dialog_helper.QARMA_HELP_MARKER
    for help_text in (HELP_ZENITY_FOUR, HELP_ZENITY_THREE, HELP_NO_ICON):
        assert marker not in help_text.lower(), help_text
    assert marker in HELP_QARMA_SELECTABLE.lower()
    return True


###################################################################################################
##  Arguments

def test_arguments_per_tool_and_kind():
    """The exact list for each family and kind."""
    build = dialog_helper.build_dialog_args
    zenity_four = _tool('zenity', '/opt/bin/zenity', '--icon=')
    zenity_three = _tool('zenity-gtk', '/usr/bin/zenity-gtk', '--icon-name=')
    qarma = _tool('qarma', '/usr/bin/qarma', '--icon-name=', takes_selectable=True)
    kdialog = _tool('kdialog', '/usr/bin/kdialog')
    xmessage = _tool('xmessage', '/usr/X11/bin/xmessage')
    markup_text = '<tt><b>Class:</b> &apos;x&apos;\nsecond line\n<i>hint</i></tt>'
    plain_text = 'Line one\n\n    indented line'

    assert build(zenity_four, 'warning', 'Toshy XKB Warning', plain_text, width=450,
                 icon_name='toshy_app_icon_rainbow') == [
        '/opt/bin/zenity', '--warning', '--icon=toshy_app_icon_rainbow',
        '--title=Toshy XKB Warning', '--text=' + plain_text, '--width=450']
    assert build(zenity_three, 'info', 'Toshy Context Info', markup_text, markup=True,
                 no_wrap=True, icon_name='toshy_app_icon_rainbow', display_timeout_s=4) == [
        '/usr/bin/zenity-gtk', '--info', '--no-wrap', '--icon-name=toshy_app_icon_rainbow',
        '--title=Toshy Context Info', '--text=' + markup_text, '--timeout=4']
    assert build(qarma, 'info', 'Toshy Context Info', markup_text, markup=True, no_wrap=True,
                 icon_name='toshy_app_icon_rainbow') == [
        '/usr/bin/qarma', '--info', '--no-wrap', '--icon-name=toshy_app_icon_rainbow',
        '--title=Toshy Context Info', '--selectable-labels',
        '--text=' + markup_text.replace('\n', '<br>')]
    assert build(qarma, 'warning', 'Toshy Setup', plain_text, width=450, height=300) == [
        '/usr/bin/qarma', '--warning', '--title=Toshy Setup', '--selectable-labels',
        '--no-markup', '--text=' + plain_text, '--width=450', '--height=300']
    assert build(kdialog, 'info', 'Toshy Context Info', markup_text, markup=True,
                 no_wrap=True, icon_name='toshy_app_icon_rainbow', width=450) == [
        '/usr/bin/kdialog', '--title=Toshy Context Info', '--icon=toshy_app_icon_rainbow',
        '--geometry', '400x200',
        '--msgbox=<qt><tt><b>Class:</b>&nbsp;&apos;x&apos;<br>second line<br>'
        '<i>hint</i></tt></qt>']
    assert build(kdialog, 'warning', 'Toshy XKB Warning', 'a < b & c\nnext') == [
        '/usr/bin/kdialog', '--title=Toshy XKB Warning',
        '--sorry=<qt>a &lt; b &amp; c<br>next</qt>']
    assert build(xmessage, 'info', 'Toshy Context Info', markup_text, markup=True,
                 display_timeout_s=7, icon_name='toshy_app_icon_rainbow') == [
        '/usr/X11/bin/xmessage', '-title', 'Toshy Context Info', '-timeout', '7',
        "Class: 'x'\nsecond line\nhint"]
    assert build(xmessage, 'warning', 'Toshy XKB Warning', plain_text) == [
        '/usr/X11/bin/xmessage', '-title', 'Toshy XKB Warning', plain_text]
    return True


def test_size_and_timeout_hints_are_checked():
    """Hints that are not positive whole numbers are left out; large ones are capped; an icon
    name that is not a plain theme name is left out."""
    build = dialog_helper.build_dialog_args
    zenity = _tool('zenity', '/usr/bin/zenity', '--icon=')
    with _captured_logs():
        for bad_value in (0, -3, 'wide', 4.5, True, None):
            argv = build(zenity, 'info', 'T', 'x', width=bad_value, height=bad_value,
                         display_timeout_s=bad_value)
            assert argv == ['/usr/bin/zenity', '--info', '--title=T', '--text=x'], (bad_value,
                                                                                   argv)
        argv = build(zenity, 'info', 'T', 'x', width=99999, display_timeout_s=10 ** 7)
        assert '--width=10000' in argv and '--timeout=3600' in argv, argv
        for bad_icon in ('-x', '../icon', 'icon name', '<b>', 'ok\n', '', 'x' * 200):
            argv = build(zenity, 'info', 'T', 'x', icon_name=bad_icon)
            assert not any(arg.startswith('--icon') for arg in argv), (bad_icon, argv)
    return True


###################################################################################################
##  Hostile text

HOSTILE_VALUES = [
    '--title=evil',                                 # an option
    '-display :9',                                  # an X toolkit option
    '+rv',                                          # an X toolkit '+' option
    "<b>bold</b> & <span foreground='red'>x</span>",
    'Line one\nLine two\r\tafter tab',
    'C:\\users\\Name\\n\\101',                      # backslash sequences
    'nul\x00byte and escape \x1b[31m',
    'lone \udc80 surrogate and \ud800 high',
    'Ünïcödé 🌹 & <i>',
    'x' * 50000,                                    # far past every limit
]


def test_escape_markup_values():
    """escape_markup() cuts, replaces and escapes so the value cannot open markup, break a
    line, carry NUL or a surrogate."""
    for value in HOSTILE_VALUES + [None, 12, b'bytes<']:
        escaped = dialog_helper.escape_markup(value)
        assert '<' not in escaped and '>' not in escaped, escaped
        assert '&' not in escaped.replace('&amp;', '').replace('&lt;', '').replace('&gt;', ''), \
            escaped
        assert not any(ord(char) < 0x20 or 0xd800 <= ord(char) <= 0xdfff for char in escaped), \
            repr(escaped)
        assert len(escaped) <= dialog_helper.MAX_VALUE_CHARS * 5, len(escaped)
    assert dialog_helper.escape_markup('a\nb') == 'a\\nb'
    assert dialog_helper.escape_markup('a\x00b') == 'a\\x00b'
    assert dialog_helper.escape_markup('<b>&') == '&lt;b&gt;&amp;'
    assert dialog_helper.escape_markup('plain-value_1.2') == 'plain-value_1.2'

    class Unprintable:
        def __str__(self):
            raise RuntimeError('no text')

    assert dialog_helper.escape_markup(Unprintable()) == dialog_helper.REPLACEMENT_CHAR
    return True


def _check_hostile_argv(tool, argv, title, markup):
    assert argv[0] == tool.path, argv
    for argument in argv:
        assert '\x00' not in argument, repr(argument)
        assert not any(0xd800 <= ord(char) <= 0xdfff for char in argument), repr(argument)
        os.fsencode(argument)
        assert len(argument) < 131072 // 4, len(argument)
    if tool.family in ('zenity', 'qarma', 'kdialog'):
        # Every argument is one '--option' or '--option=value' token, except the digits
        # after kdialog's '--geometry'.
        options = list(argv[1:])
        if '--geometry' in options:
            assert tool.family == 'kdialog' and markup, argv
            size = options.pop(options.index('--geometry') + 1)
            width_text, _sep, height_text = size.partition('x')
            assert width_text.isdigit() and height_text.isdigit(), size
        assert all(argument.startswith('--') for argument in options), argv
        title_args = [argument for argument in argv if argument.startswith('--title=')]
        assert len(title_args) == 1 and '\n' not in title_args[0], title_args
        assert len(title_args[0]) <= len('--title=') + dialog_helper.MAX_TITLE_CHARS
    else:
        assert argv[1] == '-title', argv
        assert argv[-1][:1] not in ('-', '+'), argv
        assert '\n' not in argv[2], argv


def test_hostile_titles_and_text_build_safe_arguments():
    """Each hostile value as title, as plain text and inside markup text, for every family."""
    tools = [_tool('zenity', '/usr/bin/zenity', '--icon='),
             _tool('qarma', '/usr/bin/qarma', '--icon-name=', takes_selectable=True),
             _tool('kdialog', '/usr/bin/kdialog'), _tool('xmessage', '/usr/bin/xmessage')]
    with _captured_logs():
        for tool in tools:
            for value in HOSTILE_VALUES:
                plain_argv = dialog_helper.build_dialog_args(tool, 'warning', value, value)
                _check_hostile_argv(tool, plain_argv, value, False)
                markup_text = f"<tt><b>Title:</b> '{dialog_helper.escape_markup(value)}'\n</tt>"
                markup_argv = dialog_helper.build_dialog_args(tool, 'info', value, markup_text,
                                                              markup=True, no_wrap=True)
                _check_hostile_argv(tool, markup_argv, value, True)
                shown = markup_argv[-1]
                if tool.family in ('zenity', 'qarma', 'kdialog'):
                    # The value's own tags stay escaped; only the caller's tags are tags.
                    assert '<span' not in shown and '<b>bold' not in shown, shown
                if tool.family == 'zenity':
                    assert '<b>bold' not in plain_argv[-1], plain_argv

    # Backslashes: doubled for zenity and kdialog (both read escape sequences), kept for
    # qarma (which reads none under its own name) and xmessage.
    windows_path = 'C:\\users\\Name'
    expected_shown = {'zenity': 'C:\\\\users\\\\Name', 'kdialog': 'C:\\\\users\\\\Name',
                      'qarma': windows_path, 'xmessage': windows_path}
    for tool in tools:
        argv = dialog_helper.build_dialog_args(tool, 'info', 'T', windows_path)
        assert expected_shown[tool.family] in argv[-1], (tool.family, argv)

    # Markup text past the length limit is shown as plain text, cut.
    long_markup = '<tt>' + '<b>x</b> &amp; y\n' * 3000 + '</tt>'
    argv = dialog_helper.build_dialog_args(tools[0], 'info', 'T', long_markup, markup=True)
    assert '<b>' not in argv[-1] and len(argv[-1]) < dialog_helper.MAX_TEXT_CHARS * 2 + 20
    return True


def test_kdialog_markup_keeps_spaces_exactly():
    """kdialog markup: each space at the start of a line, right after a tag or after another
    space becomes '&nbsp;' (on the escaped text, between tags only); a value's escaping, its
    own runs of spaces and its leading space are kept; a tag with spaces inside is untouched."""
    esc = dialog_helper.escape_markup
    kdialog = _tool('kdialog', '/usr/bin/kdialog')
    context_text = (
        "<tt><b>Class:</b> 'app' \n"
        "<b> \u2022 DISTRO_ID ____</b> 'fedora' \n"
        "  two leading\n"
        "[   ] and [ X ]  double  and   triple\n"
        f"<b>Title:</b> '{esc(' a & b <c>   end')}' \n"
        f"<b>Dev:</b>{esc(' kb')}\n"
        "<i>one two three</i>\n"
        '<span  foreground="red">a  b</span>\n'
        "</tt>")
    argv = dialog_helper.build_dialog_args(kdialog, 'info', 'Toshy Context Info', context_text,
                                           markup=True, no_wrap=True,
                                           icon_name='toshy_app_icon_rainbow')
    assert argv == [
        '/usr/bin/kdialog', '--title=Toshy Context Info', '--icon=toshy_app_icon_rainbow',
        '--geometry', '507x260',
        "--msgbox=<qt><tt><b>Class:</b>&nbsp;'app' <br>"
        "<b>&nbsp;\u2022 DISTRO_ID ____</b>&nbsp;'fedora' <br>"
        "&nbsp;&nbsp;two leading<br>"
        "[ &nbsp;&nbsp;] and [ X ] &nbsp;double &nbsp;and &nbsp;&nbsp;triple<br>"
        "<b>Title:</b>&nbsp;' a &amp; b &lt;c&gt; &nbsp;&nbsp;end' <br>"
        "<b>Dev:</b>&nbsp;kb<br>"
        "<i>one two three</i><br>"
        '<span  foreground="red">a &nbsp;b</span><br>'
        "</tt></qt>"], argv

    # A single space between words, after punctuation or an entity is never converted.
    for words in ('one two three', 'a, b; c', 'x &amp; y', '\u00e9t\u00e9 \u6f22\u5b57 ok',
                  'tab\tthen word'):
        shown = dialog_helper.build_dialog_args(kdialog, 'info', 'T', words, markup=True)[-1]
        assert shown == '--msgbox=<qt>' + words + '</qt>', (words, shown)
    shown = dialog_helper.build_dialog_args(kdialog, 'info', 'T', 'tab\t word', markup=True)[-1]
    assert shown == '--msgbox=<qt>tab\t&nbsp;word</qt>', shown

    # Plain kdialog text is unchanged: no '&nbsp;', no '--geometry'.
    argv = dialog_helper.build_dialog_args(kdialog, 'warning', 'T', '  indented  text\nnext')
    assert argv == ['/usr/bin/kdialog', '--title=T',
                    '--sorry=<qt>  indented  text<br>next</qt>'], argv
    return True


def test_kdialog_window_size():
    """'--geometry' for kdialog markup: the floor for a short text, at least the measured
    640x600 for the context text (29 lines counting the closing tag, longest 52 characters),
    the cap for thousands of lines or one line of thousands of characters, wide characters
    counted twice. Bounded for text past the length limit."""
    size = dialog_helper.kdialog_window_size
    assert size('<b>ok</b>') == (dialog_helper.KDIALOG_MIN_WIDTH_PX,
                                 dialog_helper.KDIALOG_MIN_HEIGHT_PX)
    measured_rows = (['<b>Input keyboard name:</b> &apos;AT Translated Set 2 keyboard&apos; ']
                     + [f'<b> \u2022 ROW_{index:02d} ____________</b> &apos;v{index}&apos; '
                        for index in range(20)]
                     + ['', '<i>Select text with mouse. Triple-click to select all. </i>']
                     + ['<b> __________________________________________________ </b>'] * 5)
    measured_text = '<tt>' + '\n'.join(measured_rows) + '\n</tt>'
    assert measured_text.count('\n') + 1 == 29, measured_text.count('\n')
    assert max(len(line) for line in
               dialog_helper.markup_to_plain(measured_text).split('\n')) == 52
    width, height = size(measured_text)
    assert width >= 640 and height >= 600, (width, height)
    assert width < dialog_helper.KDIALOG_MAX_WIDTH_PX, width
    assert height < dialog_helper.KDIALOG_MAX_HEIGHT_PX, height

    many_lines = '\n'.join(('x', 'yz', '<b>abc</b>', '', 'q')[index % 5] if index != 777
                           else 'one different line' for index in range(4000))
    assert len(many_lines) < dialog_helper.MAX_TEXT_CHARS
    assert size(many_lines) == (dialog_helper.KDIALOG_MIN_WIDTH_PX,
                                dialog_helper.KDIALOG_MAX_HEIGHT_PX)
    long_line = ''.join(('ab', 'c ', 'def ', '&amp;')[index % 4] for index in range(3000)) + 'Z'
    assert size(long_line) == (dialog_helper.KDIALOG_MAX_WIDTH_PX,
                               dialog_helper.KDIALOG_MIN_HEIGHT_PX)
    wide_line = '\u6f22' * 40       # 80 columns
    assert size(wide_line)[0] == (dialog_helper.KDIALOG_WIDTH_EXTRA_PX
                                  + dialog_helper.KDIALOG_PX_PER_CHAR * 80)
    # Far past the length limit, and not text at all: capped or floored, never raising.
    started = time.monotonic()
    assert size('\n'.join(['row of text'] * 300000)) == (
        dialog_helper.KDIALOG_MIN_WIDTH_PX, dialog_helper.KDIALOG_MAX_HEIGHT_PX)
    assert size('w' * 10 ** 6) == (dialog_helper.KDIALOG_MAX_WIDTH_PX,
                                   dialog_helper.KDIALOG_MIN_HEIGHT_PX)
    assert size(None) == (dialog_helper.KDIALOG_MIN_WIDTH_PX, dialog_helper.KDIALOG_MIN_HEIGHT_PX)
    assert time.monotonic() - started < 10

    # Through the builder: the geometry arguments sit before the text, digits only.
    kdialog = _tool('kdialog', '/usr/bin/kdialog')
    argv = dialog_helper.build_dialog_args(kdialog, 'info', 'T', many_lines, markup=True)
    assert argv[2:4] == ['--geometry', '{}x{}'.format(*size(many_lines))], argv[:4]
    argv = dialog_helper.build_dialog_args(kdialog, 'info', 'T', long_line, markup=True)
    assert argv[2:4] == ['--geometry', '1200x200'], argv[:4]

    # Spaces at the length limit stay under the kernel's limit for one argument (128 KiB);
    # one past the limit is shown as plain text, without '&nbsp;' or '--geometry'.
    at_limit = ' ' * dialog_helper.MAX_TEXT_CHARS
    argv = dialog_helper.build_dialog_args(kdialog, 'info', 'T', at_limit, markup=True)
    assert argv[-1].count('&nbsp;') == dialog_helper.MAX_TEXT_CHARS, len(argv[-1])
    assert len(os.fsencode(argv[-1])) < 131072, len(os.fsencode(argv[-1]))
    argv = dialog_helper.build_dialog_args(kdialog, 'info', 'T', at_limit + ' ', markup=True)
    assert '&nbsp;' not in argv[-1] and '--geometry' not in argv, argv[:4]
    return True


def test_hostile_title_reaches_the_tool_as_one_argument():
    """Through a real (stand-in) process: a title starting with '-' and holding a newline and
    a quote arrives as one argument, with no shell in between."""
    title = "-x '; touch pwned' <b>\n$(id)"
    with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
        _write_stand_in(tools_dir, 'kdialog')
        result = dialog_helper.show_dialog('info', title, 'body `id` $HOME', detached=False,
                                           wait_timeout_s=WAIT_LIMIT_S)
        assert result.status == dialog_helper.STATUS_CLOSED, result
        calls = _read_calls(tools_dir)
        assert calls[0]['args'] == result.argv[1:], (calls, result.argv)
        assert calls[0]['args'][0] == "--title=-x '; touch pwned' <b> $(id)", calls
        assert not os.path.exists(os.path.join(scratch_dir, 'pwned'))
    return True


###################################################################################################
##  Outcomes

def test_hanging_tool_is_killed_at_the_wait_limit():
    with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
            _captured_logs() as log_lines:
        _write_stand_in(tools_dir, 'xmessage', run_behaviour='hang')
        started = time.monotonic()
        result = dialog_helper.show_dialog('warning', 'T', 'text', detached=False,
                                           wait_timeout_s=2)
        elapsed = time.monotonic() - started
        assert result.status == dialog_helper.STATUS_TIMED_OUT, result
        assert elapsed < 10, elapsed
        assert result.dialog_started, result
        pid = _read_calls(tools_dir)[0]['pid']
        try:
            os.kill(pid, 0)
            alive = True
        except ProcessLookupError:
            alive = False
        assert not alive, pid
        assert any(level == 'error' and 'still open' in text for level, text in log_lines)
    return True


@contextlib.contextmanager
def _probe_limit(limit_s):
    old_limit = dialog_helper.PROBE_TIMEOUT_S
    dialog_helper.PROBE_TIMEOUT_S = limit_s
    try:
        yield
    finally:
        dialog_helper.PROBE_TIMEOUT_S = old_limit


def _no_probe_running():
    with dialog_helper._probe_cache_lock:
        return not dialog_helper._probes_running


def _probe_count(tools_dir):
    probes_path = os.path.join(tools_dir, PROBES_LOG)
    if not os.path.exists(probes_path):
        return 0
    with open(probes_path, encoding='utf-8') as probes_file:
        return sum(1 for line in probes_file if line.strip())


def _has_icon(argv):
    return any(argument.startswith('--icon') for argument in argv)


def test_slow_first_probe_is_not_kept():
    """A first '--help-info' slower than the limit (load at login), then normal answers:
    zenity is chosen every time, without its icon on the slow call and with it from the
    next call on; also with xmessage installed."""
    for other_tools in ((), ('xmessage',), ('kdialog', 'xmessage')):
        with _probe_limit(1), _scratch() as (_scratch_dir, tools_dir), \
                _only_on_path(tools_dir), _captured_logs() as log_lines:
            zenity_path = _write_stand_in(tools_dir, 'zenity', HELP_ZENITY_FOUR,
                                          help_behaviour='slow-once')
            for tool_name in other_tools:
                _write_stand_in(tools_dir, tool_name)
            first = dialog_helper.find_dialog_tool(markup=True)
            assert first.name == 'zenity' and first.icon_option is None, (other_tools, first)
            assert dialog_helper._cached_probe(zenity_path) is None
            assert any('using it without its icon for now' in text
                       for _level, text in log_lines), log_lines
            second = dialog_helper.find_dialog_tool(markup=True)
            assert second.name == 'zenity' and second.icon_option == '--icon=', second
            result = dialog_helper.show_dialog('info', 'T', 'x', icon_name='toshy_app_icon_rainbow')
            assert result.tool.name == 'zenity' and _has_icon(result.argv), result.argv
            _wait_for_calls(tools_dir)

    # At config load: prepare_dialog_tools() meets the slow probe, the background probe it
    # starts gets the answer, and the next detached dialog has the icon.
    for other_tools in ((), ('xmessage',)):
        with _probe_limit(1), _scratch() as (_scratch_dir, tools_dir), \
                _only_on_path(tools_dir), _captured_logs():
            zenity_path = _write_stand_in(tools_dir, 'zenity', HELP_ZENITY_FOUR,
                                          help_behaviour='slow-once')
            for tool_name in other_tools:
                _write_stand_in(tools_dir, tool_name)
            prepared = dialog_helper.prepare_dialog_tools()
            assert prepared.name == 'zenity', prepared
            assert _wait_for(lambda: dialog_helper._cached_probe(zenity_path) is not None)
            assert _wait_for(_no_probe_running)
            result = dialog_helper.show_dialog('info', 'T', 'x', icon_name='toshy_app_icon_rainbow')
            assert result.tool.name == 'zenity' and _has_icon(result.argv), result.argv
            _wait_for_calls(tools_dir)
    return True


def test_always_hanging_probe_keeps_zenity_without_icon():
    """A probe that never answers: zenity is still used, without its icon; each blocking
    probe is bounded; a burst of detached dialogs starts at most one background probe."""
    with _probe_limit(1), _scratch() as (_scratch_dir, tools_dir), \
            _only_on_path(tools_dir), _captured_logs():
        zenity_path = _write_stand_in(tools_dir, 'zenity', help_behaviour='hang')
        _write_stand_in(tools_dir, 'kdialog')
        _write_stand_in(tools_dir, 'xmessage')
        for _attempt in range(2):
            started = time.monotonic()
            tool = dialog_helper.find_dialog_tool(markup=True)
            assert time.monotonic() - started < 8, time.monotonic() - started
            assert tool.name == 'zenity' and tool.icon_option is None, tool
        assert dialog_helper._cached_probe(zenity_path) is None
        probes_before = _probe_count(tools_dir)
        assert probes_before == 2, probes_before

        burst_started = time.monotonic()
        for burst_index in range(6):
            started = time.monotonic()
            result = dialog_helper.show_dialog('info', f'T{burst_index}', 'x',
                                               icon_name='toshy_app_icon_rainbow')
            assert time.monotonic() - started < 0.9, time.monotonic() - started
            assert result.tool.name == 'zenity' and not _has_icon(result.argv), result.argv
        assert time.monotonic() - burst_started < 0.95, 'burst took longer than one probe'
        _wait_for_calls(tools_dir, 6)
        assert _wait_for(_no_probe_running)
        assert _probe_count(tools_dir) - probes_before == 1, _probe_count(tools_dir)
        assert dialog_helper._cached_probe(zenity_path) is None
    return True


def test_detached_call_never_probes_or_waits():
    """A tool not probed yet is used at once without its icon while a daemon thread probes
    it; a probe that hangs keeps nothing, so the tool stays in use."""
    with _probe_limit(1), _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
            _captured_logs():
        zenity_path = _write_stand_in(tools_dir, 'zenity', help_behaviour='hang')
        _write_stand_in(tools_dir, 'xmessage')
        started = time.monotonic()
        result = dialog_helper.show_dialog('info', 'T', 'text',
                                           icon_name='toshy_app_icon_rainbow')
        assert time.monotonic() - started < 0.9, time.monotonic() - started
        assert result.status == dialog_helper.STATUS_LAUNCHED, result
        assert result.tool.name == 'zenity' and not _has_icon(result.argv), result.argv
        _wait_for_calls(tools_dir)
        assert _wait_for(_no_probe_running)
        assert dialog_helper._cached_probe(zenity_path) is None
        second = dialog_helper.show_dialog('info', 'T', 'text')
        assert second.tool.name == 'zenity', second
        _wait_for_calls(tools_dir, 2)
        assert _wait_for(_no_probe_running)
    return True


def test_tool_that_dies_or_fails_is_reported():
    with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
            _captured_logs() as log_lines:
        _write_stand_in(tools_dir, 'kdialog', run_behaviour='die')
        result = dialog_helper.show_dialog('warning', 'T', 'x', detached=False,
                                           wait_timeout_s=WAIT_LIMIT_S)
        assert result.status == dialog_helper.STATUS_KILLED, result
        assert result.returncode == -signal.SIGKILL, result

        # Detached: the launcher thread reports it.
        del log_lines[:]
        result = dialog_helper.show_dialog('warning', 'T', 'x')
        assert result.status == dialog_helper.STATUS_LAUNCHED, result
        assert _wait_for(lambda: any('ended by signal 9' in text for _level, text in log_lines)), \
            log_lines

    for run_behaviour, blocking_status, logged_level in (
            ('exit:1', dialog_helper.STATUS_CLOSED, 'debug'),
            ('exit:5', dialog_helper.STATUS_CLOSED, 'debug'),
            ('exit:3', dialog_helper.STATUS_EXITED_NONZERO, 'error'),
            ('exit:255', dialog_helper.STATUS_EXITED_NONZERO, 'error')):
        with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
                _captured_logs() as log_lines:
            _write_stand_in(tools_dir, 'zenity', HELP_ZENITY_FOUR, run_behaviour=run_behaviour)
            result = dialog_helper.show_dialog('info', 'T', 'x', detached=False,
                                               wait_timeout_s=WAIT_LIMIT_S)
            assert result.status == blocking_status, (run_behaviour, result)
            del log_lines[:]
            dialog_helper.show_dialog('info', 'T', 'x')
            status_text = f'status {run_behaviour[5:]}'
            assert _wait_for(lambda: any(level == logged_level and status_text in text
                                         for level, text in log_lines)), (run_behaviour,
                                                                          log_lines)
    return True


def test_no_tool_and_bad_calls_return_results():
    with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
        result = dialog_helper.show_dialog('info', 'T', 'x')
        assert result.status == dialog_helper.STATUS_NO_TOOL and not result.dialog_started
        _write_stand_in(tools_dir, 'xmessage')
        for call_kwargs in ({'kind': 'question'}, {'detached': False},
                            {'detached': False, 'wait_timeout_s': -1},
                            {'detached': False, 'wait_timeout_s': 'soon'}):
            arguments = {'kind': 'info', 'title': 'T', 'text': 'x'}
            arguments.update(call_kwargs)
            result = dialog_helper.show_dialog(**arguments)
            assert result.status == dialog_helper.STATUS_FAILED, (call_kwargs, result)
            assert not result.dialog_started
        # Odd values that are still shown: no title, bytes, a missing folder, odd order.
        result = dialog_helper.show_dialog('info', None, b'bytes', cwd='/nonexistent/folder',
                                           tool_order=(('nonsense', 'any_text'),
                                                       ('xmessage', 'any_text')),
                                           detached=False, wait_timeout_s=WAIT_LIMIT_S)
        assert result.status == dialog_helper.STATUS_CLOSED, result
        assert result.argv[1:] == ['-title', 'None', "b'bytes'"], result.argv
    return True


###################################################################################################
##  The same dialog as main (frozen copies of main's code)

def _main_zenity_choice():
    """Main's choice of tool and icon option (config, module level), with its probe."""
    zenity_is_qarma = False
    zenity_cmd = shutil.which('zenity-gtk')
    if not zenity_cmd:
        zenity_cmd = shutil.which('qarma')
        if zenity_cmd:
            zenity_is_qarma = True
    if not zenity_cmd:
        zenity_cmd = shutil.which('zenity')
    zenity_icon_option = None
    if zenity_cmd:
        try:
            zenity_help_output = subprocess.check_output([zenity_cmd, '--help-info'])
            help_text = str(zenity_help_output)
            if '--icon=' in help_text:
                zenity_icon_option = '--icon=toshy_app_icon_rainbow'
            elif '--icon-name=' in help_text:
                zenity_icon_option = '--icon-name=toshy_app_icon_rainbow'
        except subprocess.CalledProcessError:
            pass
    return zenity_cmd, zenity_is_qarma, zenity_icon_option


def _main_context_message(config_name, nwln_str, values):
    """Main's context-dialog text for this config, with main's escaping (class and title)."""
    def escape_markup(text: str):
        return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    head = (
        f"<tt>"
        f"<b>Class:</b> '{escape_markup(values['wm_class'])}' {nwln_str}"
        f"<b>Title:</b> '{escape_markup(values['wm_name'])}' {nwln_str}"
        f"{nwln_str}"
        f"<b>Input keyboard name:</b> '{values['device_name']}' {nwln_str}"
        f"<b>Device seen as type:</b> '{values['KBTYPE']}' {nwln_str}"
        f"<b>Active keybd layout:</b> '{values['layout']}' {nwln_str}"
        f"{nwln_str}"
    )
    if config_name == 'toshy_config.py':
        head += f"<b>Toshy config file sees this environment:</b>  {nwln_str}"
    else:
        head += f"<b>Toshy (barebones) config sees this environment:</b>  {nwln_str}"
    env = (
        f"<b> • DISTRO_ID ____________</b> '{values['DISTRO_ID']}' {nwln_str}"
        f"<b> • DISTRO_VER ___________</b> '{values['DISTRO_VER']}' {nwln_str}"
        f"<b> • VARIANT_ID ___________</b> '{values['VARIANT_ID']}' {nwln_str}"
        f"<b> • SESSION_TYPE _________</b> '{values['SESSION_TYPE']}' {nwln_str}"
        f"<b> • WINDOW_MGR ___________</b> '{values['WINDOW_MGR']}' {nwln_str}"
        f"<b> • DESKTOP_ENV __________</b> '{values['DESKTOP_ENV']}' {nwln_str}"
        f"<b> • DE_MAJ_VER ___________</b> '{values['DE_MAJ_VER']}' {nwln_str}"
        f"{nwln_str}"
    )
    groups = ''
    if config_name == 'toshy_config.py':
        groups = (
            f"<b>App class groups that match on this window:</b>  {nwln_str}"
            f"<b> • Terminals ____________</b> [ X ] {nwln_str}"
            f"<b> • Remotes/VMs __________</b> [   ] {nwln_str}"
            f"<b> • File Managers ________</b> [   ] {nwln_str}"
            f"<b> • Web Browsers _________</b> [   ] {nwln_str}"
            f"<b> • VSCode(s) ____________</b> [   ] {nwln_str}"
            f"<b> • Dialogs ______________</b> [ X ] {nwln_str}"
            f"{nwln_str}"
        )
    tail = (
        f"<b> __________________________________________________ </b>{nwln_str}"
        f"<i>Keyboard shortcuts (Ctrl+C/Cmd+C) may not work here.</i>{nwln_str}"
        f"<i>Select text with mouse. Triple-click to select all. </i>{nwln_str}"
        f"<i>Right-click with mouse and choose 'Copy' from menu. </i>{nwln_str}"
        f"</tt>"
    )
    return head + env + groups + tail


def _main_context_argv(zenity_cmd, zenity_icon_option, sane_message):
    zenity_cmd_lst = [  zenity_cmd, '--info', '--no-wrap',
                        '--title=Toshy Context Info',
                        '--text=' + sane_message ]
    if zenity_icon_option is not None:
        zenity_cmd_lst.insert(3, zenity_icon_option)
    return zenity_cmd_lst


def _main_xkb_argv(zenity_cmd, zenity_icon_option, xkb_text):
    _xkb_dialog_cmd = [zenity_cmd, '--warning',
                        '--title=Toshy XKB Warning',
                        f'--text={xkb_text}',
                        '--width=450']
    if zenity_icon_option:
        _xkb_dialog_cmd.append(zenity_icon_option)
    return _xkb_dialog_cmd


CONTEXT_VALUES = {
    'wm_class': 'org.kde.konsole', 'wm_name': 'Tom & Jerry <i>edit</i> — ~/src',
    'device_name': 'Apple Inc. Magic Keyboard', 'KBTYPE': 'Apple', 'layout': 'us',
    'DISTRO_ID': 'opensuse-tumbleweed', 'DISTRO_VER': '20261220', 'VARIANT_ID': 'none_detected',
    'SESSION_TYPE': 'wayland', 'DESKTOP_ENV': 'kde', 'DE_MAJ_VER': '6', 'WINDOW_MGR': 'kwin_wayland',
}


def _config_lines(config_name):
    with open(os.path.join(CONFIG_DIR, config_name), encoding='utf-8') as config_file:
        return config_file.read().split('\n')


def _dialog_section(config_name):
    """From 'def is_valid_command' to the end of notify_context(), blank-padded so line
    numbers stay true."""
    config_lines = _config_lines(config_name)
    starts = [index for index, line in enumerate(config_lines)
              if line.startswith('def is_valid_command(')]
    ends = [index for index, line in enumerate(config_lines)
            if line == '    return _notify_context']
    assert len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0], (config_name, starts, ends)
    return '\n' * starts[0] + '\n'.join(config_lines[starts[0]:ends[0] + 1])


def _xkb_section():
    config_lines = _config_lines('toshy_config.py')
    starts = [index for index, line in enumerate(config_lines)
              if line == '    _xkb_dialog_text = (']
    ends = [index for index, line in enumerate(config_lines)
            if line.startswith('def is_pre_GNOME_45(')]
    assert len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0], (starts, ends)
    return '\n' * starts[0] + textwrap.dedent('\n'.join(config_lines[starts[0]:ends[0]]))


def _config_namespace(scratch_dir, error_lines):
    values = CONTEXT_VALUES
    namespace = {
        'os': os, 'shutil': shutil, 'subprocess': subprocess, 'textwrap': textwrap,
        'dialog_helper': dialog_helper, 'KeyContext': object,
        'debug': lambda *args, **kwargs: None,
        'error': lambda *args, **kwargs: error_lines.append(' '.join(str(arg) for arg in args)),
        'sanitize_text': runtime_utils.sanitize_text,
        'render_pango_text': terminal_utils.render_pango_text,
        'current_layout_name': lambda: values['layout'],
        'icons_dir': os.path.join(scratch_dir, 'icons'),
        'hmp_is_dialog_closewin': lambda ctx: False, 'hmp_is_dialog_escape': lambda ctx: True,
        'hmp_is_terminal': lambda ctx: True, 'hmp_is_remote': lambda ctx: False,
        'hmp_is_filemanager': lambda ctx: False, 'hmp_is_browser': lambda ctx: False,
        'hmp_is_vscode': lambda ctx: False,
    }
    for name in ('KBTYPE', 'DISTRO_ID', 'DISTRO_VER', 'VARIANT_ID', 'SESSION_TYPE',
                 'DESKTOP_ENV', 'DE_MAJ_VER', 'WINDOW_MGR'):
        namespace[name] = values[name]
    os.makedirs(namespace['icons_dir'], exist_ok=True)
    return namespace


SAME_AS_MAIN_SETS = [
    # (stand-ins: name -> help text), what differs from main
    ({'zenity': HELP_ZENITY_FOUR}, None),
    ({'zenity': HELP_ZENITY_THREE, 'kdialog': '', 'xmessage': ''}, None),
    ({'zenity-gtk': HELP_ZENITY_FOUR, 'zenity': HELP_QARMA_OLDER}, None),
    ({'zenity': HELP_NO_ICON}, None),
    ({'qarma': HELP_QARMA_OLDER, 'zenity-gtk': HELP_ZENITY_THREE, 'zenity': HELP_ZENITY_FOUR},
     None),
    ({'qarma': HELP_QARMA_SELECTABLE}, '--selectable-labels'),
]

# Where main chose qarma and the helper now chooses zenity (zenity before qarma, on purpose).
ZENITY_BEFORE_QARMA_SETS = [
    {'qarma': HELP_QARMA_OLDER, 'zenity': HELP_ZENITY_FOUR},
    {'zenity': HELP_ZENITY_THREE, 'xmessage': '', 'qarma': HELP_QARMA_SELECTABLE},
]


def test_context_dialog_same_as_main():
    """Both configs' notify_context() through the helper, against main's argument list, for
    systems with zenity (and qarma). The working folder is the icons folder, as on main."""
    ctx = types.SimpleNamespace(wm_class=CONTEXT_VALUES['wm_class'],
                                wm_name=CONTEXT_VALUES['wm_name'],
                                device_name=CONTEXT_VALUES['device_name'])
    for config_name in CONFIG_FILES:
        for stand_ins, added_argument in SAME_AS_MAIN_SETS:
            with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs():
                for tool_name, help_text in stand_ins.items():
                    _write_stand_in(tools_dir, tool_name, help_text)
                error_lines = []
                namespace = _config_namespace(scratch_dir, error_lines)
                exec(compile(_dialog_section(config_name),
                             os.path.join(CONFIG_DIR, config_name), 'exec'), namespace)
                namespace['notify_context']()(ctx)
                calls = _wait_for_calls(tools_dir)
                assert len(calls) == 1, calls

                zenity_cmd, zenity_is_qarma, zenity_icon_option = _main_zenity_choice()
                nwln_str = '<br>' if zenity_is_qarma else '\n'
                main_message = runtime_utils.sanitize_text(
                    _main_context_message(config_name, nwln_str, CONTEXT_VALUES))
                main_argv = _main_context_argv(zenity_cmd, zenity_icon_option, main_message)
                head_argv = [os.path.join(tools_dir, calls[0]['tool'])] + calls[0]['args']
                if added_argument:
                    head_argv.remove(added_argument)
                assert head_argv == main_argv, (config_name, sorted(stand_ins), head_argv,
                                                main_argv)
                assert calls[0]['cwd'] == namespace['icons_dir'], calls[0]
                assert error_lines == [], error_lines

                # The names older user code may read keep main's values.
                assert namespace['zenity_cmd'] == zenity_cmd
                assert namespace['zenity_is_qarma'] == zenity_is_qarma
                assert namespace['zenity_icon_option'] == zenity_icon_option
                assert namespace['kdialog_cmd'] is None
                assert namespace['is_valid_command'](zenity_cmd)
    return True


def test_context_dialog_zenity_before_qarma():
    """Where qarma and zenity are both installed, both configs' context dialog now differs
    from main on purpose: main used qarma, the helper uses zenity, with the argument list
    main built for zenity. The older names follow the helper's choice."""
    ctx = types.SimpleNamespace(wm_class=CONTEXT_VALUES['wm_class'],
                                wm_name=CONTEXT_VALUES['wm_name'],
                                device_name=CONTEXT_VALUES['device_name'])
    for config_name in CONFIG_FILES:
        for stand_ins in ZENITY_BEFORE_QARMA_SETS:
            with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs():
                for tool_name, help_text in stand_ins.items():
                    _write_stand_in(tools_dir, tool_name, help_text)
                main_cmd, main_is_qarma, _main_icon = _main_zenity_choice()
                assert main_is_qarma and main_cmd == os.path.join(tools_dir, 'qarma'), main_cmd
                error_lines = []
                namespace = _config_namespace(scratch_dir, error_lines)
                exec(compile(_dialog_section(config_name),
                             os.path.join(CONFIG_DIR, config_name), 'exec'), namespace)
                namespace['notify_context']()(ctx)
                calls = _wait_for_calls(tools_dir)
                assert len(calls) == 1 and calls[0]['tool'] == 'zenity', calls

                zenity_path = os.path.join(tools_dir, 'zenity')
                icon_option = ('--icon=toshy_app_icon_rainbow'
                               if stand_ins['zenity'] == HELP_ZENITY_FOUR
                               else '--icon-name=toshy_app_icon_rainbow')
                main_message = runtime_utils.sanitize_text(
                    _main_context_message(config_name, '\n', CONTEXT_VALUES))
                main_zenity_argv = _main_context_argv(zenity_path, icon_option, main_message)
                head_argv = [zenity_path] + calls[0]['args']
                assert head_argv == main_zenity_argv, (config_name, sorted(stand_ins),
                                                       head_argv, main_zenity_argv)
                assert error_lines == [], error_lines

                assert namespace['zenity_cmd'] == zenity_path, namespace['zenity_cmd']
                assert namespace['zenity_is_qarma'] is False
                assert namespace['zenity_icon_option'] == icon_option
    return True


def test_context_dialog_qarma_under_the_name_zenity():
    """Both configs, with a 'zenity' that is qarma: the context dialog gets qarma's '<br>'
    line breaks, 'zenity_is_qarma' is True, and a log line says that 'zenity' is qarma. A
    real zenity in the same place keeps 'zenity_is_qarma' False."""
    ctx = types.SimpleNamespace(wm_class=CONTEXT_VALUES['wm_class'],
                                wm_name=CONTEXT_VALUES['wm_name'],
                                device_name=CONTEXT_VALUES['device_name'])
    config_sets = [
        ({'zenity': HELP_QARMA_SELECTABLE}, True),
        ({'qarma': HELP_QARMA_OLDER, 'zenity': ('link', 'qarma'), 'kdialog': ''}, True),
        ({'xmessage': '', 'zenity': HELP_QARMA_SELECTABLE}, True),
        ({'zenity': HELP_ZENITY_FOUR, 'qarma': HELP_QARMA_SELECTABLE}, False),
        ({'zenity': ''}, False),
    ]
    for config_name in CONFIG_FILES:
        for stand_ins, expect_qarma in config_sets:
            with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs() as log_lines:
                _install_set(tools_dir, stand_ins)
                error_lines = []
                namespace = _config_namespace(scratch_dir, error_lines)
                exec(compile(_dialog_section(config_name),
                             os.path.join(CONFIG_DIR, config_name), 'exec'), namespace)
                zenity_path = os.path.join(tools_dir, 'zenity')
                assert namespace['zenity_cmd'] == zenity_path, namespace['zenity_cmd']
                assert namespace['zenity_is_qarma'] is expect_qarma, (config_name, stand_ins)
                said_qarma = [text for _level, text in log_lines
                              if f"'{zenity_path}' is qarma under the name 'zenity'" in text]
                assert len(said_qarma) == (1 if expect_qarma else 0), log_lines

                namespace['notify_context']()(ctx)
                calls = _wait_for_calls(tools_dir)
                assert len(calls) == 1 and calls[0]['tool'] == 'zenity', calls
                text_arg = calls[0]['args'][-1]
                assert ('<br>' in text_arg) is expect_qarma, (stand_ins, text_arg)
                assert ('\n' in text_arg) is not expect_qarma, (stand_ins, text_arg)
                assert error_lines == [], error_lines
    return True


def _run_context_dialog(config_name, ctx, scratch_dir, tools_dir):
    """Run a config's notify_context() for ctx with a zenity stand-in; returns its '--text='
    argument."""
    _write_stand_in(tools_dir, 'zenity', HELP_ZENITY_FOUR)
    error_lines = []
    namespace = _config_namespace(scratch_dir, error_lines)
    exec(compile(_dialog_section(config_name), os.path.join(CONFIG_DIR, config_name), 'exec'),
         namespace)
    namespace['notify_context']()(ctx)
    text_arg = _wait_for_calls(tools_dir)[0]['args'][-1]
    assert text_arg.startswith('--text=<tt>'), text_arg
    return text_arg


def _assert_only_our_tags(text_arg):
    """No '<', '>' or bare '&' in the text other than the config's own tags and entities."""
    bare_text = text_arg
    for tag in ('<tt>', '</tt>', '<b>', '</b>', '<i>', '</i>'):
        bare_text = bare_text.replace(tag, '')
    assert '<' not in bare_text and '>' not in bare_text, bare_text
    for entity in ('&amp;', '&lt;', '&gt;'):
        bare_text = bare_text.replace(entity, '')
    assert '&' not in bare_text, bare_text


def test_context_dialog_with_hostile_window_values():
    """Both configs: a hostile title, class and device name reach zenity escaped, on one line
    each."""
    ctx = types.SimpleNamespace(wm_class='-evil\n<b>class</b>', wm_name='a\x00b \udcff & c',
                                device_name='<span>dev</span>\\n')
    for config_name in CONFIG_FILES:
        with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
            text_arg = _run_context_dialog(config_name, ctx, scratch_dir, tools_dir)
            assert "'-evil\\\\n&lt;b&gt;class&lt;/b&gt;'" in text_arg, text_arg
            assert "'a\\\\x00b ? &amp; c'" in text_arg, text_arg
            assert "'&lt;span&gt;dev&lt;/span&gt;\\\\n'" in text_arg, text_arg
            _assert_only_our_tags(text_arg)
    return True


def test_context_dialog_uses_kdialog():
    """Both configs, with kdialog the first dialog tool installed (alone, and before
    xmessage): the context dialog is shown with kdialog, its spaces kept as '&nbsp;', a
    window of at least the measured 640x600 for the full config's text, and no fallback
    line."""
    ctx = types.SimpleNamespace(wm_class='org.kde.konsole',
                                wm_name='probe a&b <c>  q : bash \u2014 Konsole',
                                device_name='AT Translated Set 2 keyboard')
    for config_name in CONFIG_FILES:
        for stand_ins in (('kdialog',), ('xmessage', 'kdialog')):
            with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs():
                for tool_name in stand_ins:
                    _write_stand_in(tools_dir, tool_name)
                error_lines = []
                namespace = _config_namespace(scratch_dir, error_lines)
                exec(compile(_dialog_section(config_name),
                             os.path.join(CONFIG_DIR, config_name), 'exec'), namespace)
                namespace['notify_context']()(ctx)
                calls = _wait_for_calls(tools_dir)
                assert len(calls) == 1 and calls[0]['tool'] == 'kdialog', calls
                args = calls[0]['args']
                assert args[:3] == ['--title=Toshy Context Info',
                                    '--icon=toshy_app_icon_rainbow', '--geometry'], args[:4]
                # The measured 640x600 is for the full config's text; the barebones text
                # lacks the 8 lines of app class groups.
                min_height = 600 if config_name == 'toshy_config.py' else 600 - 8 * 20
                width_text, _sep, height_text = args[3].partition('x')
                assert int(width_text) >= 640 and int(height_text) >= min_height, args[3]
                shown = args[4]
                assert len(args) == 5 and shown.startswith('--msgbox=<qt><tt><b>Class:</b>'
                                                           "&nbsp;'org.kde.konsole' <br>"), shown
                assert ("<b>Title:</b>&nbsp;'probe a&amp;b &lt;c&gt; &nbsp;q : bash "
                        "\u2014 Konsole' <br>") in shown, shown
                assert "<b>&nbsp;\u2022 DISTRO_ID ____________</b>&nbsp;'" in shown, shown
                assert 'environment:</b>&nbsp;&nbsp;<br>' in shown, shown
                if config_name == 'toshy_config.py':
                    assert ('<b>&nbsp;\u2022 Remotes/VMs __________</b>&nbsp;[ &nbsp;&nbsp;] <br>'
                            in shown), shown
                assert shown.endswith('</tt></qt>'), shown
                assert '  ' not in shown, shown
                assert error_lines == [], error_lines
    return True


def test_context_dialog_in_a_non_utf8_locale():
    """Both configs, with sanitize_text() in its non-UTF-8 mode (runtime_utils decides by
    'locale_is_utf8'): arrows, guillemets, the triangular bullet and fullwidth signs in a
    window's values become ASCII before escaping, so none reaches the markup as a raw '<',
    '>' or '&'; the fixed text uses no character that sanitizing turns into one."""
    ctx = types.SimpleNamespace(wm_class='app\u2192name', wm_name='Back \u2190 \u00abquoted\u00bb '
                                '\u2023 item \uff1cwide\uff1e \uff06 \u2192 end',
                                device_name='\u00abKeyboard\u00bb')
    old_utf8 = runtime_utils.locale_is_utf8
    runtime_utils.locale_is_utf8 = False
    try:
        for config_name in CONFIG_FILES:
            with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                    _captured_logs():
                text_arg = _run_context_dialog(config_name, ctx, scratch_dir, tools_dir)
                assert "'app-&gt;name'" in text_arg, text_arg
                assert ("'Back &lt;- &lt;&lt;quoted&gt;&gt; &gt; item &lt;wide&gt; &amp; -&gt; end'"
                        in text_arg), text_arg
                assert "'&lt;&lt;Keyboard&gt;&gt;'" in text_arg, text_arg
                assert all(ord(char) < 128 for char in text_arg), text_arg
                _assert_only_our_tags(text_arg)
    finally:
        runtime_utils.locale_is_utf8 = old_utf8
    return True


MAIN_XKB_DIALOG_TEXT = (
    'WARNING: XKB configuration issue detected!\n'
    '\n'
    'Your system has XKB options that reassign modifier\n'
    'keys Toshy depends on. This WILL cause shortcuts\n'
    'like copy, paste, cut, select-all, and find to FAIL.\n'
    '\n'
    'Run this command in a terminal for details:\n'
    '\n'
    '    toshy-xkb-check'
)

MAIN_CINNAMON_REMINDER_TEXT = (
    "Cinnamon Menu Hotkey Setup\n"
    "\n"
    "To make Cmd+Space open the Cinnamon app menu:\n"
    "\n"
    "1. Right-click the menu icon in the panel\n"
    "2. Select 'Configure...'\n"
    "3. Go to the 'Behavior' tab\n"
    "4. Click on one of the 'Keyboard shortcut' fields\n"
    "5. Press Cmd+Space (will display as 'Ctrl+Escape')\n"
    "6. Close the configuration window\n"
    "\n"
    "You can replace either shortcut slot, or clear one first."
)


def test_xkb_warning_same_as_main():
    """The XKB warning: main's tool (the config's zenity-gtk, qarma, zenity), options and
    text; on main the icon option came last, the helper puts it after the kind (zenity reads
    options in any order). With qarma, the helper adds '--no-markup' (main's qarma showed the
    plain text as rich text, joining its lines) and '--selectable-labels' where offered."""
    for stand_ins, _added_argument in SAME_AS_MAIN_SETS:
        with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
            for tool_name, help_text in stand_ins.items():
                _write_stand_in(tools_dir, tool_name, help_text)
            dialog_helper.prepare_dialog_tools()
            namespace = {'dialog_helper': dialog_helper}
            exec(compile(_xkb_section(), os.path.join(CONFIG_DIR, 'toshy_config.py'), 'exec'),
                 namespace)
            call = _wait_for_calls(tools_dir)[0]
            zenity_cmd, _is_qarma, zenity_icon_option = _main_zenity_choice()
            main_argv = _main_xkb_argv(zenity_cmd, zenity_icon_option, MAIN_XKB_DIALOG_TEXT)
            head_argv = [os.path.join(tools_dir, call['tool'])] + call['args']
            if call['tool'] == 'qarma':
                assert '--no-markup' in head_argv, head_argv
                head_argv = [argument for argument in head_argv
                             if argument not in ('--no-markup', '--selectable-labels')]
            assert head_argv[:2] == main_argv[:2], (head_argv, main_argv)
            assert sorted(head_argv[2:]) == sorted(main_argv[2:]), (head_argv, main_argv)
    return True


def test_xkb_warning_zenity_before_qarma():
    """Where qarma and zenity are both installed, the XKB warning now differs from main on
    purpose: main used qarma, the helper uses zenity, with main's zenity options and text."""
    for stand_ins in ZENITY_BEFORE_QARMA_SETS:
        with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), _captured_logs():
            for tool_name, help_text in stand_ins.items():
                _write_stand_in(tools_dir, tool_name, help_text)
            main_cmd, main_is_qarma, _main_icon = _main_zenity_choice()
            assert main_is_qarma and main_cmd == os.path.join(tools_dir, 'qarma'), main_cmd
            dialog_helper.prepare_dialog_tools()
            namespace = {'dialog_helper': dialog_helper}
            exec(compile(_xkb_section(), os.path.join(CONFIG_DIR, 'toshy_config.py'), 'exec'),
                 namespace)
            call = _wait_for_calls(tools_dir)[0]
            assert call['tool'] == 'zenity', call
            zenity_path = os.path.join(tools_dir, 'zenity')
            icon_option = ('--icon=toshy_app_icon_rainbow'
                           if stand_ins['zenity'] == HELP_ZENITY_FOUR
                           else '--icon-name=toshy_app_icon_rainbow')
            main_zenity_argv = _main_xkb_argv(zenity_path, icon_option, MAIN_XKB_DIALOG_TEXT)
            head_argv = [zenity_path] + call['args']
            assert head_argv[:2] == main_zenity_argv[:2], (head_argv, main_zenity_argv)
            assert sorted(head_argv[2:]) == sorted(main_zenity_argv[2:]), (head_argv,
                                                                           main_zenity_argv)
    return True


def _import_installer():
    """'setup_toshy', imported with the real 'toshy_common.logger' when it is not loaded yet:
    other test modules leave a stand-in logger without 'warn' in sys.modules."""
    if 'setup_toshy' in sys.modules:
        return sys.modules['setup_toshy']
    logger_name = 'toshy_common.logger'
    old_logger = sys.modules.get(logger_name)
    spec = importlib.util.spec_from_file_location(
        logger_name, os.path.join(REPO_DIR, 'toshy_common', 'logger.py'))
    real_logger = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_logger)
    sys.modules[logger_name] = real_logger
    try:
        import setup_toshy
    finally:
        if old_logger is None:
            sys.modules.pop(logger_name, None)
        else:
            sys.modules[logger_name] = old_logger
    return setup_toshy


def _show_installer_reminder(stand_ins):
    """Run the installer's Cinnamon reminder with these stand-ins; returns the one call."""
    installer = _import_installer()
    old_files = installer._cinn_overlay_instance_files
    installer._cinn_overlay_instance_files = lambda: []
    try:
        with _scratch() as (_scratch_dir, tools_dir), _only_on_path(tools_dir), \
                _captured_logs(), open(os.devnull, 'w') as quiet_output, \
                contextlib.redirect_stdout(quiet_output):
            for tool_name, help_text in stand_ins.items():
                _write_stand_in(tools_dir, tool_name, help_text)
            installer._show_cinnamon_menu_hotkey_reminder()
            return _wait_for_calls(tools_dir)[0]
    finally:
        installer._cinn_overlay_instance_files = old_files


def test_installer_reminder_follows_the_shared_order():
    """Where main's plain 'zenity' was not the only choice: the reminder now follows
    DIALOG_TOOL_ORDER like every dialog (zenity-gtk before zenity), and reaches qarma,
    kdialog or xmessage where there is no zenity (main showed only the terminal text)."""
    cases = [
        ({'zenity-gtk': HELP_ZENITY_THREE, 'zenity': HELP_QARMA_OLDER}, 'zenity-gtk'),
        ({'xmessage': '', 'qarma': HELP_QARMA_SELECTABLE, 'kdialog': ''}, 'qarma'),
        ({'kdialog': '', 'xmessage': ''}, 'kdialog'),
        ({'xmessage': ''}, 'xmessage'),
    ]
    for stand_ins, expected_tool in cases:
        call = _show_installer_reminder(stand_ins)
        assert call['tool'] == expected_tool, (sorted(stand_ins), call)
    return True


def test_installer_reminder_same_as_main():
    """The installer's Cinnamon reminder where zenity is the first zenity-family tool
    installed (alone, or with qarma after it): main's plain 'zenity' with these options and
    text."""
    main_args = ['--info', '--title=Toshy Setup', '--text=' + MAIN_CINNAMON_REMINDER_TEXT,
                 '--width=450', '--height=300']
    for stand_ins in ({'zenity': HELP_ZENITY_FOUR}, {'zenity': HELP_NO_ICON, 'xmessage': ''},
                      {'zenity': HELP_ZENITY_THREE, 'kdialog': '', 'xmessage': ''},
                      {'qarma': HELP_QARMA_SELECTABLE, 'zenity': HELP_ZENITY_FOUR}):
        call = _show_installer_reminder(stand_ins)
        assert call['tool'] == 'zenity', call
        assert call['args'] == main_args, call
    return True


CALLER_EXITS_AT_ONCE = textwrap.dedent('''
    import sys
    sys.modules['xwaykeyz'] = None
    sys.path.insert(0, sys.argv[1])
    from toshy_common import dialog_helper
    result = dialog_helper.show_dialog('info', 'Toshy Setup', 'reminder', width=450)
    print(result.status)
''')


def _run_caller_that_exits(tools_dir):
    child_env = dict(os.environ, PATH=tools_dir)
    return subprocess.run([sys.executable, '-B', '-I', '-c', CALLER_EXITS_AT_ONCE, REPO_DIR],
                          env=child_env, capture_output=True, text=True, timeout=60)


def test_caller_that_exits_at_once_still_starts_the_dialog():
    """20 runs of a caller (a Python without 'xwaykeyz', like the installer before the venv
    exists) that shows a detached dialog and exits right away: the tool starts every time."""
    with _scratch() as (_scratch_dir, tools_dir):
        _write_stand_in(tools_dir, 'xmessage')
        for run_index in range(20):
            completed = _run_caller_that_exits(tools_dir)
            assert completed.returncode == 0, completed.stderr
            assert completed.stdout.strip() == 'launched', completed.stdout
            assert _wait_for(lambda: len(_read_calls(tools_dir)) >= run_index + 1, 10), \
                f'run {run_index}: the dialog tool was not started'
        calls = _read_calls(tools_dir)
        assert len(calls) == 20, len(calls)
        assert all(call['args'] == ['-title', 'Toshy Setup', 'reminder'] for call in calls)
    return True


def test_detached_dialog_outlives_its_caller():
    with _scratch() as (_scratch_dir, tools_dir):
        _write_stand_in(tools_dir, 'xmessage', run_behaviour='linger')
        started = time.monotonic()
        completed = _run_caller_that_exits(tools_dir)
        assert completed.returncode == 0 and completed.stdout.strip() == 'launched', completed
        assert time.monotonic() - started < 2, 'the caller waited for the dialog'
        assert _wait_for(lambda: any(call.get('finished') for call in _read_calls(tools_dir))), \
            _read_calls(tools_dir)
    return True


def test_tool_that_cannot_be_executed():
    """A dialog tool that cannot be executed gives a result, never an exception: on PATH,
    shutil.which() passes over a file without the execute bit, a folder and a dangling
    link (no tool, or the next one); one that passes it and still fails at exec (a missing
    interpreter, a file that is no program) gives STATUS_FAILED, and so does each shape
    handed straight to the start. The context dialog's caller then logs its fallback line."""
    with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
            _captured_logs() as log_lines:
        plain_file = os.path.join(tools_dir, 'zenity')
        with open(plain_file, 'w', encoding='utf-8') as tool_file:
            tool_file.write('#!/bin/sh\nexit 0\n')
        os.chmod(plain_file, 0o644)
        os.makedirs(os.path.join(tools_dir, 'qarma'))
        os.symlink(os.path.join(scratch_dir, 'missing-program'), os.path.join(tools_dir, 'kdialog'))
        result = dialog_helper.show_dialog('info', 'T', 'x')
        assert result.status == dialog_helper.STATUS_NO_TOOL and not result.dialog_started, result
        _write_stand_in(tools_dir, 'xmessage')
        result = dialog_helper.show_dialog('info', 'T', 'x')
        assert result.tool.name == 'xmessage', result
        _wait_for_calls(tools_dir)

        for tool_path in (plain_file, os.path.join(tools_dir, 'qarma'),
                          os.path.join(tools_dir, 'kdialog')):
            tool = dialog_helper.DialogTool('xmessage', tool_path, 'xmessage')
            started, reason = dialog_helper._start_detached(tool, [tool_path, 'x'], None)
            assert started is False and reason, (tool_path, reason)

    for broken_text in ('#!/nonexistent/interpreter\n', 'no program at all\n'):
        with _scratch() as (scratch_dir, tools_dir), _only_on_path(tools_dir), \
                _captured_logs() as log_lines:
            broken_path = os.path.join(tools_dir, 'xmessage')
            with open(broken_path, 'w', encoding='utf-8') as tool_file:
                tool_file.write(broken_text)
            os.chmod(broken_path, 0o755)
            result = dialog_helper.show_dialog('warning', 'T', 'x')
            assert result.status == dialog_helper.STATUS_FAILED, (broken_text, result)
            assert not result.dialog_started and result.detail, result
            assert any(level == 'error' and 'could not be started' in text
                       for level, text in log_lines), log_lines

            error_lines = []
            namespace = _config_namespace(scratch_dir, error_lines)
            exec(compile(_dialog_section('toshy_config.py'),
                         os.path.join(CONFIG_DIR, 'toshy_config.py'), 'exec'), namespace)
            ctx = types.SimpleNamespace(wm_class='app', wm_name='title', device_name='keyboard')
            namespace['notify_context']()(ctx)
            assert any('Diagnostic dialog could not be started' in line
                       for line in error_lines), error_lines
    return True


###################################################################################################
##  Program name

ARGV_ZERO_LOG = 'argv-zero.log'

# A stand-in that can see its own argv[0]: a script cannot (the kernel puts the script path
# there for its interpreter), so this one is compiled. It writes one line per start into
# ARGV_ZERO_LOG in its own folder: argv[0], the file that ran, the first argument.
ARGV_ZERO_STAND_IN_C = r'''
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <limits.h>
int main(int argc, char **argv) {
    char self_path[PATH_MAX];
    ssize_t length = readlink("/proc/self/exe", self_path, sizeof(self_path) - 1);
    if (length <= 0) return 3;
    self_path[length] = 0;
    char log_path[PATH_MAX + 32];
    char *last_slash = strrchr(self_path, '/');
    if (last_slash == NULL) return 3;
    snprintf(log_path, sizeof(log_path), "%.*s/ARGV_ZERO_LOG",
             (int)(last_slash - self_path), self_path);
    FILE *log_file = fopen(log_path, "a");
    if (log_file == NULL) return 3;
    fprintf(log_file, "%s\t%s\t%s\n", argc > 0 ? argv[0] : "", self_path,
            argc > 1 ? argv[1] : "");
    fclose(log_file);
    if (argc > 1 && strcmp(argv[1], "--help-info") == 0)
        fputs("Info options\n  --text=TEXT\n  --icon-name=ICON-NAME\n", stdout);
    return 0;
}
'''.replace('ARGV_ZERO_LOG', ARGV_ZERO_LOG)


def _compile_argv_zero_stand_in(scratch_dir):
    """The compiled stand-in's path, or None when no C compiler is installed."""
    compiler = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
    if not compiler:
        return None
    source_path = os.path.join(scratch_dir, 'argv_zero_stand_in.c')
    binary_path = os.path.join(scratch_dir, 'argv_zero_stand_in')
    with open(source_path, 'w', encoding='utf-8') as source_file:
        source_file.write(ARGV_ZERO_STAND_IN_C)
    completed = subprocess.run([compiler, '-o', binary_path, source_path],
                               capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr
    return binary_path


def _argv_zero_lines(tools_dir):
    log_path = os.path.join(tools_dir, ARGV_ZERO_LOG)
    if not os.path.exists(log_path):
        return []
    with open(log_path, encoding='utf-8') as log_file:
        return [line.rstrip('\n').split('\t') for line in log_file if line.strip()]


def test_tools_start_under_their_own_name():
    """Every tool family, for the probe, the blocking start and the detached start: the
    program gets its bare name as argv[0] (qarma started as '/usr/bin/qarma' shows a box about
    '/usr/bin/qarmarc' first and titles the dialog with the path), and the file that runs is
    the one found first on PATH, never a same-named one in a later folder."""
    with _scratch() as (scratch_dir, _tools_dir):
        binary_path = _compile_argv_zero_stand_in(scratch_dir)
        if binary_path is None:
            print('SKIP: test_tools_start_under_their_own_name: no C compiler')
            return True
        for tool_name in ('qarma', 'zenity-gtk', 'xmessage', 'zenity', 'kdialog'):
            first_dir = os.path.join(scratch_dir, tool_name + '-first')
            later_dir = os.path.join(scratch_dir, tool_name + '-later')
            for folder in (first_dir, later_dir):
                os.makedirs(folder)
                shutil.copy2(binary_path, os.path.join(folder, tool_name))
            first_path = os.path.join(first_dir, tool_name)
            zenity_family = dialog_helper.TOOL_FAMILIES[tool_name] in ('zenity', 'qarma')
            with _only_on_path(first_dir), _captured_logs():
                os.environ['PATH'] = first_dir + os.pathsep + later_dir
                result = dialog_helper.show_dialog('info', 'Toshy Test', 'blocking',
                                                   detached=False, wait_timeout_s=WAIT_LIMIT_S)
                assert result.status == dialog_helper.STATUS_CLOSED, (tool_name, result)
                assert result.tool.path == first_path, (tool_name, result.tool)
                result = dialog_helper.show_dialog('warning', 'Toshy Test', 'detached')
                assert result.status == dialog_helper.STATUS_LAUNCHED, (tool_name, result)
                starts = 3 if zenity_family else 2
                assert _wait_for(lambda: len(_argv_zero_lines(first_dir)) >= starts), \
                    (tool_name, _argv_zero_lines(first_dir))
                assert _wait_for(_no_probe_running)
            lines = _argv_zero_lines(first_dir)
            assert len(lines) == starts, (tool_name, lines)
            for argv_zero, ran_path, _first_argument in lines:
                assert argv_zero == tool_name, (tool_name, lines)
                assert ran_path == first_path, (tool_name, lines)
            probes = [line for line in lines if line[2] == '--help-info']
            assert len(probes) == (1 if zenity_family else 0), (tool_name, lines)
            assert _argv_zero_lines(later_dir) == [], (tool_name, _argv_zero_lines(later_dir))
    return True


def main() -> int:
    tests = [value for name, value in sorted(globals().items())
             if name.startswith('test_') and callable(value)]
    passed = 0
    for test_function in tests:
        try:
            if test_function():
                passed += 1
                print(f"PASS: {test_function.__name__}")
        except Exception as test_err:
            print(f"FAIL: {test_function.__name__}: {test_err!r}")
    print(f"\n{passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == '__main__':
    sys.exit(main())


# End of file #
