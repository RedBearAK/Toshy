#!/usr/bin/env python3
"""
tests/test_shared_modules_real.py

Guard: no test file puts a stand-in for 'toshy_common.logger' or 'toshy_common.proc_launcher'
in sys.modules.

The test files share one process. A stand-in left there is what every file loaded later gets,
so the result depended on the order of the files: a stand-in without info() made the import
of 'setup_toshy.py' fail in the next file. The real logger is small and has no side effects,
and pytest captures what it prints. 'proc_launcher' is loaded through
tests/proc_launcher_loader.py. A test that wants to record or silence log lines replaces the
name in the module under test (process_manager.error = ...).

  - The source of each file in tests/ has no such stand-in (a module object made under one of
    the two names, or an entry for one written to sys.modules), child scripts held in strings
    included.
  - The modules loaded right now are the real ones. pytest imports all files of a run before
    the first test, so this sees what any of them left behind, however it was written.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261225'

import os
import ast
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import SHIPPED_DIR, TESTS_DIR     # noqa: E402

from tests import proc_launcher_loader       # noqa: E402, F401

SHARED_MODULES = ('toshy_common.logger', 'toshy_common.proc_launcher')
WRITING_METHODS = ('setdefault', 'setitem', '__setitem__')


def _is_shared_name(node, constants) -> bool:
    """Whether 'node' is one of the two names, as a string or a variable that holds it"""
    if isinstance(node, ast.Name):
        return constants.get(node.id) in SHARED_MODULES
    return isinstance(node, ast.Constant) and node.value in SHARED_MODULES


def _called_name(call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')


def _stand_in_lines(source: str) -> 'list[int]':
    """The line numbers in 'source' at which a stand-in for one of the two is made or placed"""
    tree = ast.parse(source)
    constants = {target.id: node.value.value
                 for node in ast.walk(tree)
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                 for target in node.targets if isinstance(target, ast.Name)}
    lines = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            wanted = _called_name(node) in ('ModuleType',) + WRITING_METHODS
            if wanted and any(_is_shared_name(arg, constants) for arg in node.args):
                lines.add(node.lineno)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if _is_shared_name(node.slice, constants):
                lines.add(node.lineno)
        elif isinstance(node, ast.Dict):
            if any(_is_shared_name(key, constants) for key in node.keys):
                lines.add(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # One line of a child script, or a whole one
            if (any(name in node.value for name in SHARED_MODULES)
                    and ('ModuleType(' in node.value or 'sys.modules' in node.value)
                    and not _is_docstring(node, tree)):
                lines.add(node.lineno)
    return sorted(lines)


def _is_docstring(constant, tree) -> bool:
    return any(isinstance(node, ast.Expr) and node.value is constant for node in ast.walk(tree))


def test_no_stand_in_in_source():
    """No file in tests/ makes or places a stand-in for the two modules."""
    found = []
    for name in sorted(os.listdir(TESTS_DIR)):
        # This file holds the samples of the next test
        if not name.endswith('.py') or name == os.path.basename(__file__):
            continue
        with open(os.path.join(TESTS_DIR, name), encoding='utf-8') as test_file:
            found += [f"'tests/{name}' line {line}" for line in _stand_in_lines(test_file.read())]
    assert found == [], ('a stand-in for a shared module (see the top of '
                         "'tests/test_shared_modules_real.py'): " + ', '.join(found))
    return True


def test_scan_sees_each_form():
    """The scan finds each way such a stand-in has been written, and leaves the rest alone."""
    stand_ins = [
        "fake = types.ModuleType('toshy_common.logger')",
        "fake = ModuleType('toshy_common.proc_launcher')",
        "sys.modules['toshy_common.logger'] = fake",
        "sys.modules.setdefault('toshy_common.logger', fake)",
        "monkeypatch.setitem(sys.modules, 'toshy_common.proc_launcher', fake)",
        "logger_name = 'toshy_common.logger'\nsys.modules[logger_name] = fake",
        "stubs = {'psutil': fake_psutil, 'toshy_common.logger': fake}",
        '''child_lines = ["sys.modules['toshy_common.logger'] = fake", 'print()']''',
    ]
    others = [
        "fake = types.ModuleType('toshy_common.env_context')",
        "sys.modules['psutil'] = fake",
        "allowed = name in ('toshy_common.logger', 'toshy_common.toshy_folders')",
        "module = sys.modules['toshy_common.logger']",
        "from toshy_common.logger import debug\nprocess_manager.debug = record",
        "stubs = {'xwaykeyz.lib.logger': fake}",
        '"""Mentions sys.modules and toshy_common.logger."""',
    ]
    for source in stand_ins:
        assert len(_stand_in_lines(source)) == 1, source
    for source in others:
        assert _stand_in_lines(source) == [], source
    return True


def test_loaded_modules_are_real():
    """What sys.modules holds for the two is loaded from their files in toshy_common/."""
    for name in SHARED_MODULES:
        module = sys.modules[name]
        real_path = os.path.join(SHIPPED_DIR, *name.split('.')) + '.py'
        loaded_path = getattr(module, '__file__', None)
        assert loaded_path and os.path.realpath(loaded_path) == os.path.realpath(real_path), (
            f"a test file left a stand-in for '{name}' in sys.modules: {module!r}")
    return True


def main():
    test_functions = [
        test_no_stand_in_in_source,
        test_scan_sees_each_form,
        test_loaded_modules_are_real,
    ]
    passed = 0
    for test_function in test_functions:
        try:
            ok = test_function()
        except AssertionError as error:
            print(f'  {error}')
            ok = False
        print(f"[{'PASS' if ok else 'FAIL'}] {test_function.__name__}")
        passed += bool(ok)
    print(f'{passed} of {len(test_functions)} passed')
    return 0 if passed == len(test_functions) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
