#!/usr/bin/env python3
"""
tests/test_gnome_extension_copies.py

The copies of Toshy's own GNOME Shell extension in 'app/gnome-extension', one folder for each range
of GNOME releases, read as text: what they share stays the same, their version lists fit together,
and the code uses nothing of the shell beyond the few things known to be safe. How they behave is
tested in real shells, see 'dev/gnome-extension-test/run_releases.py'.
"""
__version__ = '20261229'

import os
import re
import sys
import json

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

COPIES_DIR      = os.path.join(SHIPPED_DIR, 'gnome-extension')
FOLDER_START    = 'from-'
COMMON_START    = '// The same text in both copies from here to "end of common part"; a test compares them.\n'
COMMON_END      = '\n// End of common part.\n'
OLD_RELEASES    = ['3.32', '3.34', '3.36', '3.38']      # then 40, 41 and so on


def release_key(release: str) -> 'tuple[int, ...]':
    return tuple(int(part) for part in release.split('.'))


COPIES = sorted((name for name in os.listdir(COPIES_DIR) if name.startswith(FOLDER_START)),
                key=lambda name: release_key(name[len(FOLDER_START):]))


def read(copy: str, name: str) -> str:
    with open(os.path.join(COPIES_DIR, copy, name), encoding='utf-8') as handle:
        return handle.read()


def metadata(copy: str) -> dict:
    return json.loads(read(copy, 'metadata.json'))


def common_part(copy: str) -> str:
    code = read(copy, 'extension.js')
    assert code.count(COMMON_START) == 1 and code.count(COMMON_END) == 1, f"no common part in '{copy}'"
    return code[code.index(COMMON_START):code.index(COMMON_END)]


def code_without_comments(copy: str) -> str:
    """The copies have whole-line comments and comments after a statement, and no '//' in the code."""
    return re.sub(r'(^|\s)//.*|/\*.*?\*/', '', read(copy, 'extension.js'))


def test_each_folder_holds_the_two_files():
    assert COPIES == ['from-3.32', 'from-45']
    assert sorted(os.listdir(COPIES_DIR)) == sorted(COPIES)
    for copy in COPIES:
        assert sorted(os.listdir(os.path.join(COPIES_DIR, copy))) == ['extension.js', 'metadata.json']


def test_common_part_is_the_same_text():
    first, *others = COPIES
    for copy in others:
        assert common_part(copy) == common_part(first), f"'{copy}' differs from '{first}'"


def test_interface_is_parsed_once():
    """Parsed in enable(), the extension stopped answering after some unlocks, see the comment there."""
    for copy in COPIES:
        assert code_without_comments(copy).count('INTERFACE_XML') == 2, copy
        assert '\nconst INTERFACE_INFO = Gio.DBusInterfaceInfo.new_for_xml(INTERFACE_XML);\n' in common_part(copy)


def test_version_lists_have_no_overlap_and_no_gap():
    listed = [release for copy in COPIES for release in metadata(copy)['shell-version']]
    newest = int(listed[-1])
    assert listed == OLD_RELEASES + [str(number) for number in range(40, newest + 1)]


def test_folder_is_named_after_its_first_release():
    for copy in COPIES:
        assert copy == FOLDER_START + metadata(copy)['shell-version'][0]


def test_metadata_is_the_same_but_for_the_versions():
    """No 'version' key: without one GNOME's updater never replaces the extension from its site."""
    for copy in COPIES:
        data = metadata(copy)
        assert set(data) == {'uuid', 'name', 'description', 'url', 'shell-version'}
        assert data['uuid'] == 'window-info@toshy.app'
        del data['shell-version']
        first = metadata(COPIES[0])
        del first['shell-version']
        assert data == first


@pytest.mark.parametrize('newer_syntax', [r'\?\.(?!\d)', r'\?\?', r'\|\|=', r'&&=', r'^\s*(import|export)\b'])
def test_oldest_copy_has_no_syntax_its_shell_cannot_read(newer_syntax: str):
    """The JavaScript engine of GNOME 3.32 is SpiderMonkey 60."""
    assert not re.search(newer_syntax, code_without_comments('from-3.32'), re.M)


def test_nothing_else_of_the_shell_is_used():
    """A native assertion in the shell can't be caught and ends a Wayland session. The calls about
    geometry have done that to other extensions, so whatever is new here is to be thought about."""
    for copy in COPIES:
        code = code_without_comments(copy)
        assert set(re.findall(r'\bglobal\.([\w.]+)', code)) == {'display.focus_window', 'stage.key_focus'}
        assert set(re.findall(r'\bwindow\.(\w+)', code)) == {'get_wm_class', 'get_title'}
        assert set(re.findall(r'\bMain\.(\w+)', code)) - {'js'} == {'actionMode'}
        assert not re.search(r'rect(?!ion)|work_?area|monitor|geometry|maximized|position|size', code, re.I)


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))

# End of file #
