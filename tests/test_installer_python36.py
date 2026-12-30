#!/usr/bin/env python3
"""
tests/test_installer_python36.py

The installer starts with the distro's own 'python3', which is 3.6 on RHEL 8 types, CentOS 7 and
Leap 15. One line of newer syntax in it, or in a module it imports, stops it there before it can
look for a newer Python. So does an import of a standard module that Python 3.6 does not have.

The parser with 'feature_version' finds most of the newer syntax. Of what it lets through, the
forms most likely to be written are looked for here: newer f-string forms, parentheses around the
parts of a 'with' line, newer '__future__' names, and the two 'subprocess' arguments that came with
3.7. The newer standard modules are in a list here (NEWER_MODULES), and their imports are found at the
level of the module, where they run at once. An import inside a function is not looked at, nor is one
that a 'try' with 'except ImportError' guards.

Not found: a few rare forms ('return *names, last'), and newer functions or names of modules that
Python 3.6 has.
"""
__version__ = '20261229'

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
# The standard modules that came after Python 3.6, with what is inside them
NEWER_MODULES = {
    'contextvars', 'dataclasses', 'importlib.resources', 'asyncio.runners',             # 3.7
    'importlib.metadata', 'multiprocessing.shared_memory', 'multiprocessing.resource_tracker',
    'asyncio.exceptions', 'unittest.async_case',                                        # 3.8
    'graphlib', 'zoneinfo', 'asyncio.threads',                                          # 3.9
    'tomllib', 'asyncio.taskgroups', 'asyncio.timeouts', 'wsgiref.types', 're._parser', # 3.11
    'annotationlib', 'compression', 'concurrent.interpreters', 'pathlib.types', 'string.templatelib',  # 3.14
}
IMPORT_ERRORS = {'ImportError', 'ModuleNotFoundError', 'Exception', 'BaseException'}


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


def _catches_import_error(handler: 'ast.ExceptHandler'):
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(name is None or getattr(name, 'id', None) in IMPORT_ERRORS for name in names)


def _newer_modules(tree: 'ast.Module'):
    """Imports of newer standard modules that run when the file is imported, except guarded ones."""
    found, waiting = [], [(node, False) for node in tree.body]
    while waiting:
        node, is_guarded = waiting.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        names = []
        if isinstance(node, ast.Import):
            names = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module] + [f'{node.module}.{name.name}' for name in node.names]
        elif isinstance(node, ast.Try):
            body_is_guarded = is_guarded or any(map(_catches_import_error, node.handlers))
            waiting += [(child, body_is_guarded) for child in node.body]
            waiting += [(child, is_guarded) for child in node.handlers + node.orelse + node.finalbody]
            continue
        newer = {module for module in NEWER_MODULES for name in names if f'{name}.'.startswith(f'{module}.')}
        if not is_guarded:
            found += [(node.lineno, f"the module '{module}', which is newer") for module in newer]
        waiting += [(child, is_guarded) for child in ast.iter_child_nodes(node)]
    return found


def newer_than_36(source: 'str'):
    """What Python 3.6 can't read in 'source', as (line, reason)."""
    try:
        tree = ast.parse(source, feature_version=OLDEST)
    except SyntaxError as syntax_err:
        return [(syntax_err.lineno, syntax_err.msg)]
    found = _new_in_fstrings(source) + _parenthesized_with(source) + _newer_modules(tree)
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
    'import os, dataclasses\n',
    'from dataclasses import dataclass, field\n',
    'from importlib import metadata\n',
    'import importlib.resources as files\n',
    'from zoneinfo._common import load_data\n',
    'if True:\n    import tomllib\n',
    'class Reader:\n    import graphlib\n',
    'try:\n    import contextvars\nexcept OSError:\n    pass\n',
    'try:\n    import tomli\nexcept ImportError:\n    import tomllib\n',
    'try:\n    import json\nexcept ImportError:\n    pass\nelse:\n    import tomllib\n',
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
    'import importlib.util, asyncio, dataclasses_of_ours\nfrom importlib import machinery\n',
    'try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\n',
    'try:\n    if True:\n        from importlib import metadata\nexcept (OSError, ModuleNotFoundError):\n    pass\n',
    'def read():\n    import tomllib\n    return tomllib\n',
])
def test_python_36_syntax_is_left_alone(source):
    assert newer_than_36(source) == []


if __name__ == '__main__':
    sys.exit(pytest.main([os.path.abspath(__file__), '-v']))

# End of file #
