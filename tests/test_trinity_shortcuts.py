#!/usr/bin/env python3
"""
tests/test_trinity_shortcuts.py

Tests for 'toshy_installer/trinity_shortcuts.py': the keys it adds to Trinity's Konsole and TWin,
what it leaves alone, and that removing the tweaks takes away its own keys only. Trinity's
programs are stand-ins in a scratch folder that 'TDEDIR' names. They read and write the files
below a scratch 'TDEHOME', and log each call.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261229'

import io
import os
import sys
import shutil
import tempfile
import contextlib

from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import file_named          # noqa: E402
sys.path.insert(0, os.path.dirname(file_named('toshy_common')))

from toshy_installer import trinity_shortcuts       # noqa: E402

SAME_APP = 'Walk Through Windows of Same Application'
SAME_APP_REVERSE = SAME_APP + ' (Reverse)'
REVERSE_KEYS = 'Alt+AsciiTilde;Alt+Shift+QuoteLeft'

# Reads and writes a config file the way Trinity's programs do, as far as the module needs it
STANDIN_TEXT = r'''#!%(python)s
import json, os, sys
tool = os.path.basename(sys.argv[0])
arguments = sys.argv[1:]
with open(%(log)r, 'a') as log_file:
    log_file.write(json.dumps([tool] + arguments) + '\n')
if tool in %(failing)r:
    sys.exit(3)
if tool == 'dcop':
    sys.exit(0)
options = {}
while arguments and arguments[0].startswith('--'):
    options[arguments[0][2:]] = arguments[1]
    arguments = arguments[2:]
path = os.path.join(os.environ['TDEHOME'], 'share', 'config', options['file'])
lines = open(path).read().splitlines() if os.path.exists(path) else []
header, name = '[' + options['group'] + ']', options['key'] + '='
start = lines.index(header) + 1 if header in lines else None
place = None
if start is not None:
    end = next((n for n in range(start, len(lines)) if lines[n].startswith('[')), len(lines))
    place = next((n for n in range(start, end) if lines[n].startswith(name)), None)
if tool == 'kreadconfig':
    print(lines[place][len(name):] if place is not None else '')
elif place is not None:
    lines[place] = name + arguments[0]
elif start is not None:
    lines.insert(start, name + arguments[0])
else:
    lines += [header, name + arguments[0]]
if tool == 'kwriteconfig':
    open(path, 'w').write('\n'.join(lines) + '\n')
'''


class TrinityHome:
    """A scratch Trinity: its programs, and one user's settings"""

    def __init__(self, root, failing=()):
        self.log_path = os.path.join(root, 'calls.log')
        self.config_dir = os.path.join(root, 'tdehome', 'share', 'config')
        self.bin_dir = os.path.join(root, 'trinity', 'bin')
        os.makedirs(self.config_dir)
        os.makedirs(self.bin_dir)
        for tool in ('kreadconfig', 'kwriteconfig', 'dcop'):
            path = os.path.join(self.bin_dir, tool)
            with open(path, 'w') as tool_file:
                tool_file.write(STANDIN_TEXT % dict(python=sys.executable, log=self.log_path,
                                                    failing=tuple(failing)))
            os.chmod(path, 0o755)
        self.environ = dict(os.environ, TDEDIR=os.path.dirname(self.bin_dir),
                            TDEHOME=os.path.join(root, 'tdehome'), HOME=root)
        self.skipped = []

    def write(self, file_name, text):
        with open(os.path.join(self.config_dir, file_name), 'w') as config_file:
            config_file.write(text)

    def text(self, file_name):
        path = os.path.join(self.config_dir, file_name)
        if not os.path.exists(path):
            return None
        with open(path) as config_file:
            return config_file.read()

    def entries(self, file_name):
        lines = (self.text(file_name) or '').splitlines()
        return dict(line.split('=', 1) for line in lines if '=' in line)

    def run(self, step):
        """What add_shortcuts() or remove_shortcuts() printed, error messages included"""
        output = io.StringIO()
        with mock.patch.dict(os.environ, self.environ, clear=True), \
                mock.patch.object(trinity_shortcuts, 'USUAL_BIN_DIR', '/nonexistent/bin'), \
                mock.patch.object(trinity_shortcuts, 'error', print), \
                contextlib.redirect_stdout(output):
            step(note_skipped=self.skipped.append)
        return output.getvalue()

    def add(self):
        return self.run(trinity_shortcuts.add_shortcuts)

    def remove(self):
        return self.run(trinity_shortcuts.remove_shortcuts)

    def calls(self, tool):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path) as log_file:
            return [line for line in log_file.read().splitlines() if line.startswith(f'["{tool}"')]


@contextlib.contextmanager
def _trinity(failing=()):
    root = tempfile.mkdtemp(prefix='toshy-trinity-')
    try:
        yield TrinityHome(root, failing)
    finally:
        shutil.rmtree(root)


def test_no_files_yet():
    """A new user: Konsole gets its keys, and TWin's own defaults are enough"""
    with _trinity() as home:
        home.add()
        assert home.entries('konsolerc') == {
            'edit_copy': 'Ctrl+Insert', 'close_session': 'Ctrl+Shift+W', 'find_history': 'Ctrl+Alt+F',
            'bigger_font': 'Ctrl+Shift+Equal', 'smaller_font': 'Ctrl+Minus'}, home.text('konsolerc')
        assert home.text('kdeglobals') is None and not home.calls('dcop')
        home.remove()
        assert set(home.entries('konsolerc').values()) == {''}, home.text('konsolerc')
        assert home.text('toshyrc') is None
    return True


def test_twin_action_without_a_key():
    """Q4OS turns both actions off with 'none', and that is what comes back"""
    before = ('[General]\nfixed=Droid Sans Mono,9\n[Global Shortcuts]\n'
                f'Kill Window=Alt+Shift+K\n{SAME_APP}=none\n{SAME_APP_REVERSE}=none\n'
                'Window Close=default(Alt+F4)\n')
    with _trinity() as home:
        home.write('kdeglobals', before)
        home.add()
        entries = home.entries('kdeglobals')
        assert entries[SAME_APP] == 'Alt+QuoteLeft', entries
        assert entries[SAME_APP_REVERSE] == REVERSE_KEYS, entries
        assert len(home.calls('dcop')) == 1
        home.remove()
        assert home.text('kdeglobals') == before, home.text('kdeglobals')
        assert len(home.calls('dcop')) == 2
    return True


def test_empty_values_are_the_defaults():
    with _trinity() as home:
        home.write('konsolerc', '[Shortcuts]\nedit_paste=\nfind_history=\n')
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=\n{SAME_APP_REVERSE}=none\n')
        home.add()
        assert home.entries('konsolerc')['find_history'] == 'Ctrl+Alt+F'
        assert home.entries('konsolerc')['edit_paste'] == ''
        assert home.entries('kdeglobals') == {SAME_APP: '', SAME_APP_REVERSE: REVERSE_KEYS}
    return True


def test_keys_of_the_user_are_kept():
    """Ours is added beside them where there is room, to a TWin action not at all"""
    with _trinity() as home:
        home.write('konsolerc', '[Shortcuts]\nedit_copy=Win+C\nbigger_font=Win+B;F9\n'
                                'close_session=none\nsmaller_font=default(Ctrl+F7)\n')
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=Win+Tab\n{SAME_APP_REVERSE}=none\n')
        output = home.add()
        entries = home.entries('konsolerc')
        assert entries['edit_copy'] == 'Win+C;Ctrl+Insert', entries
        assert entries['bigger_font'] == 'Win+B;F9', entries
        assert entries['close_session'] == 'Ctrl+Shift+W', entries
        assert entries['smaller_font'] == 'Ctrl+F7;Ctrl+Minus', entries
        assert home.entries('kdeglobals')[SAME_APP] == 'Win+Tab'
        assert "Left out Ctrl+Shift+Equal for 'Enlarge Font in Konsole'" in output, output
        assert 'has a key of your own (Win+Tab)' in output, output
        home.remove()
        entries = home.entries('konsolerc')
        assert entries['edit_copy'] == 'Win+C' and entries['bigger_font'] == 'Win+B;F9', entries
        assert entries['close_session'] == '' and entries['smaller_font'] == 'Ctrl+F7', entries
        assert home.entries('kdeglobals') == {SAME_APP: 'Win+Tab', SAME_APP_REVERSE: 'none'}
    return True


def test_undo_keeps_a_key_that_was_there_before():
    """The same keys as ours, set by the user, in the order Trinity writes them"""
    with _trinity() as home:
        home.write('konsolerc', '[Shortcuts]\nedit_copy=Ctrl+Insert;F6\n'
                                'find_history=Alt+Ctrl+F\nbigger_font=Ctrl+Plus;F11\n')
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=Alt+QuoteLeft\n'
                                    f'{SAME_APP_REVERSE}=Alt+AsciiTilde\n')
        output = home.add()
        assert output.count('Already set') == 5, output
        home.remove()
        entries = home.entries('konsolerc')
        assert entries['edit_copy'] == 'Ctrl+Insert;F6', entries
        assert entries['find_history'] == 'Alt+Ctrl+F' and entries['bigger_font'] == 'Ctrl+Plus;F11'
        assert home.entries('kdeglobals') == {SAME_APP: 'Alt+QuoteLeft',
                                                SAME_APP_REVERSE: 'Alt+AsciiTilde'}
    return True


def test_a_second_install_and_later_changes():
    """Nothing is added twice, the note survives, and a key set in between stays"""
    with _trinity() as home:
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=none\n{SAME_APP_REVERSE}=none\n')
        home.add()
        first = [home.text(name) for name in ('konsolerc', 'kdeglobals', 'toshyrc')]
        writes = len(home.calls('kwriteconfig'))
        assert home.add().count('Already set') == len(trinity_shortcuts.shortcuts_lst)
        assert [home.text(name) for name in ('konsolerc', 'kdeglobals', 'toshyrc')] == first
        assert len(home.calls('kwriteconfig')) == writes
        # Konsole's dialog writes the modifiers in its own order; the user replaced one key
        home.write('konsolerc', '[Shortcuts]\nedit_copy=F6;Ctrl+Insert\nfind_history=Alt+Ctrl+F\n'
                                'close_session=Win+W\n')
        home.remove()
        assert home.entries('konsolerc') == {'edit_copy': 'F6', 'find_history': '',
                                                'close_session': 'Win+W'}, home.text('konsolerc')
        assert home.text('toshyrc') is None
        assert 'nothing to remove' in home.remove()
    return True


def test_a_key_the_user_took_away_stays_away():
    """In the next install. After an undo, which drops the note, it is added again"""
    with _trinity() as home:
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=none\n{SAME_APP_REVERSE}=none\n')
        home.add()
        entries = home.entries('konsolerc')
        home.write('konsolerc', '[Shortcuts]\nedit_copy=Win+C\nsmaller_font=none\nfind_history=\n'
                                f"close_session={entries['close_session']}\n")
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=none\n{SAME_APP_REVERSE}=F8\n')
        note, before = home.text('toshyrc'), home.text('konsolerc')
        output = home.add()
        assert output.count('Left as it is') == 6, output
        assert home.text('konsolerc') == before, home.text('konsolerc')
        assert home.entries('kdeglobals') == {SAME_APP: 'none', SAME_APP_REVERSE: 'F8'}
        assert home.text('toshyrc') == note
        home.remove()
        assert home.entries('konsolerc') == {'edit_copy': 'Win+C', 'smaller_font': 'none',
                                                'find_history': '', 'close_session': ''}
        home.add()
        assert home.entries('konsolerc')['smaller_font'] == 'Ctrl+Minus'
    return True


def test_a_key_that_could_not_be_added_is_tried_again():
    with _trinity() as home:
        home.write('konsolerc', '[Shortcuts]\nedit_copy=F6\n')
        os.chmod(os.path.join(home.config_dir, 'konsolerc'), 0o444)
        assert 'Could not change' in home.add()
        os.chmod(os.path.join(home.config_dir, 'konsolerc'), 0o644)
        home.add()
        assert home.entries('konsolerc')['edit_copy'] == 'F6;Ctrl+Insert', home.text('konsolerc')
    return True


def test_a_key_of_another_action_is_not_taken():
    with _trinity() as home:
        home.write('konsolerc', '[Shortcuts]\nrename_session=F2;Shift+Ctrl+W\nedit_copy=F6\n'
                                'clear_terminal=none\n[Other]\nedit_select_all=Ctrl+Minus\n')
        home.write('kdeglobals', '[Global Shortcuts]\nShow Taskmanager[$i]=Alt+grave\n'
                                    f'{SAME_APP}=none\n{SAME_APP_REVERSE}=none\n')
        output = home.add()
        assert 'close_session' not in home.entries('konsolerc')
        assert "Left out Ctrl+Shift+W for 'Close Session in Konsole': the action 'rename_session'" in output
        assert home.entries('konsolerc')['smaller_font'] == 'Ctrl+Minus'
        assert home.entries('kdeglobals')[SAME_APP] == 'none'
        assert home.entries('kdeglobals')[SAME_APP_REVERSE] == REVERSE_KEYS
    return True


def test_never_more_keys_than_trinity_allows():
    """Three keys would clear the shortcut"""
    for value in ('F5', 'F5;F6', 'F5;F6;F7', 'none', ''):
        with _trinity() as home:
            home.write('konsolerc', f'[Shortcuts]\nedit_copy={value}\n')
            home.add()
            keys = home.entries('konsolerc')['edit_copy'].split(';')
            kept = [key for key in value.split(';') if key not in ('none', '')]
            assert keys[:len(kept)] == kept and len(keys) <= max(len(kept), 2), (value, keys)
    return True


def test_tools_missing_or_failing():
    """The tools of a KDE on the PATH are not used, and nothing is written after a failed read"""
    with _trinity() as home:
        home.environ.update(TDEDIR='/nonexistent', PATH=home.bin_dir)
        output = home.add() + home.remove()
        assert output.count('were not found') == 2, output
        assert not home.calls('kreadconfig') and not home.calls('kwriteconfig'), output
        assert home.skipped == ['the Trinity shortcuts', 'removing the Trinity shortcuts']
    with _trinity(failing=['kreadconfig']) as home:
        home.write('konsolerc', '[Shortcuts]\nedit_copy=F6\n')
        output = home.add()
        assert 'exit status 3' in output and not home.calls('kwriteconfig'), output
        assert home.text('konsolerc') == '[Shortcuts]\nedit_copy=F6\n'
    with _trinity(failing=['dcop']) as home:
        home.write('kdeglobals', f'[Global Shortcuts]\n{SAME_APP}=none\n')
        assert 'at the next login' in home.add()
    return True


def test_a_failed_undo_can_be_repeated():
    with _trinity() as home:
        home.add()
        note = home.text('toshyrc')
        os.rename(os.path.join(home.bin_dir, 'kwriteconfig'), os.path.join(home.bin_dir, 'aside'))
        with open(os.path.join(home.bin_dir, 'kwriteconfig'), 'w') as tool_file:
            tool_file.write('#!/bin/sh\nexit 0\n')          # says it wrote, and did not
        os.chmod(os.path.join(home.bin_dir, 'kwriteconfig'), 0o755)
        assert 'did not keep the new value' in home.remove()
        assert home.text('toshyrc') == note
        os.rename(os.path.join(home.bin_dir, 'aside'), os.path.join(home.bin_dir, 'kwriteconfig'))
        home.remove()
        assert home.text('toshyrc') is None and set(home.entries('konsolerc').values()) == {''}
    return True


def main() -> int:
    test_fns = [test_fn for name, test_fn in sorted(globals().items()) if name.startswith('test_')]
    passed = 0
    for test_fn in test_fns:
        try:
            result = test_fn() is True
        except AssertionError as failure:
            result = False
            print(f'  {failure}')
        print(f"{'PASS' if result else 'FAIL'}: {test_fn.__name__}")
        passed += result
    print(f'{passed} of {len(test_fns)} passed')
    return 0 if passed == len(test_fns) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
