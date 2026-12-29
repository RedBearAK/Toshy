#!/usr/bin/env python3
"""
tests/test_installer_python36.py

The installer starts with the distro's own 'python3', which is 3.6 on RHEL 8 types, CentOS 7 and
Leap 15. One line of newer syntax in it, or in a module it imports, stops it there before it can
look for a newer Python.

The parser with 'feature_version' finds most of the newer syntax. Of what it lets through, the
forms most likely to be written are looked for here: newer f-string forms, parentheses around the
parts of a 'with' line, newer '__future__' names, and the two 'subprocess' arguments that came with
3.7. A few rare forms ('return *names, last') and other newer library functions are not found.
"""
__version__ = '20261228'

import ast
import io
import os
import re
import sys
import tokenize

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import IMPORT_DIRS, REPO_DIR, file_named, short_name     # noqa: E402

OLDEST = (3, 6)
FUTURE_NAMES_37 = {'annotations'}
SUBPROCESS_ARGUMENTS_37 = {'capture_output', 'text'}
SUBPROCESS_CALLS = {'run', 'Popen', 'call', 'check_call', 'check_output'}


def _new_in_fstrings(source: 'str'):
    """Lines with an f-string that Python 3.6 can't read. The tokenizer shows the inside of an
    f-string from Python 3.12 on; before that, only '=' can get past the parser, unseen."""
    found, open_strings, previous = [], [], None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        kind = tokenize.tok_name[token.type]
        if kind == 'FSTRING_START':
            if any(token.string.lstrip('rRfF') == quotes for quotes, _depth in open_strings):
                found.append((token.start[0], 'the same quotes inside an f-string'))
            open_strings.append((token.string.lstrip('rRfF'), 0))
        elif kind == 'FSTRING_END':
            open_strings.pop()
        elif open_strings:
            quotes, depth = open_strings[-1]
            if token.string in ('(', '[', '{') and kind == 'OP':
                depth += 1
            elif token.string in (')', ']', '}') and kind == 'OP':
                if token.string == '}' and depth == 1 and previous == '=':
                    found.append((token.start[0], "'=' in an f-string"))
                depth -= 1
            elif kind == 'OP' and depth == 1 and previous == '=' and token.string in ('!', ':'):
                found.append((token.start[0], "'=' in an f-string"))
            elif kind == 'STRING' and quotes in token.string:
                found.append((token.start[0], 'the same quotes inside an f-string'))
            elif kind == 'STRING' and '\\' in token.string:
                found.append((token.start[0], 'a backslash inside the braces of an f-string'))
            elif kind == 'COMMENT' or (kind == 'NL' and len(quotes) == 1):
                found.append((token.start[0], 'a comment or a line break inside the braces of an f-string'))
            open_strings[-1] = (quotes, depth)
        previous = token.string
    return found


def _parenthesized_with(source: 'str'):
    """Lines with 'with (... as name):', which the parser accepts for every version."""
    found, depth, before = [], None, None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.OP and token.string != 'as':
            pass
        elif depth is None:
            depth = 1 if before == 'with' and token.string == '(' else None
        elif token.string in ('(', '[', '{'):
            depth += 1
        elif token.string in (')', ']', '}'):
            depth = depth - 1 or None
        elif token.string == 'as' and depth == 1:
            found.append((token.start[0], "parentheses around the parts of a 'with' line"))
        before = token.string
    return found


def newer_than_36(source: 'str'):
    """What Python 3.6 can't read in 'source', as (line, reason)."""
    try:
        tree = ast.parse(source, feature_version=OLDEST)
    except SyntaxError as syntax_err:
        return [(syntax_err.lineno, syntax_err.msg)]
    found = _new_in_fstrings(source) + _parenthesized_with(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == '__future__':
            found += [(node.lineno, f"'{name.name}' from '__future__'")
                        for name in node.names if name.name in FUTURE_NAMES_37]
        elif isinstance(node, ast.Call) and getattr(node.func, 'attr', None) in SUBPROCESS_CALLS:
            if getattr(node.func.value, 'id', None) == 'subprocess':
                found += [(node.lineno, f"'{keyword.arg}' in a 'subprocess' call")
                            for keyword in node.keywords if keyword.arg in SUBPROCESS_ARGUMENTS_37]
    return sorted(found)


def _module_file(module_name: 'str'):
    for folder in IMPORT_DIRS:
        path = os.path.join(folder, *module_name.split('.'))
        for candidate in (path + '.py', os.path.join(path, '__init__.py')):
            if os.path.isfile(candidate):
                return candidate
    return None


def installer_files():
    """'setup_toshy.py' and every file of Toshy's that it imports, directly or not. The last one
    is loaded by its path, in 'polo_helper.py'."""
    found, waiting = [], [os.path.join(REPO_DIR, 'setup_toshy.py'),
                            file_named('polo-dbus-service/toshy_polo_state.py')]
    while waiting:
        path = waiting.pop()
        if path is None or path in found:
            continue
        found.append(path)
        with open(path, encoding='utf-8') as source_file:
            source = source_file.read()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                waiting += [_module_file(name.name) for name in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{short_name(path)}:{node.lineno}: relative import, not followed here"
                waiting.append(_module_file(node.module))
                waiting += [_module_file(f'{node.module}.{name.name}') for name in node.names]
    return sorted(found)


@pytest.mark.parametrize('path', installer_files(), ids=short_name)
def test_python_36_can_read_the_installer(path):
    with open(path, encoding='utf-8') as source_file:
        found = newer_than_36(source_file.read())
    assert not found, '\n'.join(f"{short_name(path)}:{line}: {reason}" for line, reason in found)


def test_the_modules_of_the_installer_are_found():
    names = {short_name(path) for path in installer_files()}
    assert {'setup_toshy.py', 'toshy_installer/polo_helper.py', 'toshy_common/env_context.py',
            'toshy_common/dialog_helper.py'} <= names, sorted(names)


@pytest.mark.parametrize('source', [
    'match word:\n    case "a":\n        pass\n',
    'if (size := len(word)) > 3:\n    pass\n',
    'def f(a, /, b):\n    pass\n',
    'from __future__ import annotations\n',
    'import subprocess\nsubprocess.run(["ls"], capture_output=True)\n',
    'import subprocess\nsubprocess.Popen(["ls"], text=True)\n',
    'with (open(a) as one, open(b) as two):\n    pass\n',
    'print(f"{\n    word}")\n',
    'try:\n    pass\nexcept* OSError:\n    pass\n',
    'print(f"{word=}")\n',
    'print(f"{word=!r:>9} and {other}")\n',
    'print(f"{names["first"]}")\n',
    'print(f"{chr(10).join(names) + "\\n"}")\n',
    "print(f'{sep.join(\"\\n\")}')\n",
])
def test_newer_syntax_is_found(source):
    if re.search(r'f["\'].*=[!}]', source) and sys.version_info < (3, 12):
        pytest.skip("the tokenizer shows the inside of f-strings from Python 3.12 on")
    assert newer_than_36(source), source


@pytest.mark.parametrize('source', [
    'print(f"{a == b} {a != b!r} {names[\'x\']:>{width}} {{x=}} x= {f(key=1)}")\n',
    "print(f'''{names['x']} and {names[\"y\"]}''')\n",
    'import subprocess\nsubprocess.run(["ls"], universal_newlines=True, stdout=subprocess.PIPE)\n',
    'with (open(a)) as one, open((b)) as two:\n    pass\n',
    'name: str = "x"\nbig = 1_000\nshow(text="x")\n',
])
def test_python_36_syntax_is_left_alone(source):
    assert newer_than_36(source) == []


if __name__ == '__main__':
    sys.exit(pytest.main([os.path.abspath(__file__), '-v']))

# End of file #
