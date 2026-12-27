#!/usr/bin/env python3
"""
tests/test_stdio_fence.py

Tests for 'toshy_common/stdio_fence.py', the fence that keeps print() and the loggers from raising
UnicodeEncodeError on a string with bytes that are not valid UTF-8 (a lone surrogate, as Python carries
them from an environment value, a path or a process's command line).

- A child Python calls harden_stdio() and prints a message with such strings under a UTF-8 locale with
  PYTHONIOENCODING and PYTHONUTF8 unset, with PYTHONIOENCODING=utf-8:strict, and under the C locale; it
  must exit 0 with the strings escaped. The same child without the call must fail, so the test proves
  the call is what prevents it. The same runs with the copy in the Polo provider, and with a stream that
  has no reconfigure(), the way Python 3.6's has none (one call there, with text pending before it, so
  the new wrapper must be right the first time and must keep the order of the output).
- CPython opens stderr with 'backslashreplace', so stderr does not raise by default; the fence also
  covers a stderr that something made strict, which a variant sets up (as the original stream) before
  the fence runs.
- Every Toshy program (a file with a main guard or a '__main__.py' outside tests, vendors, dev scratch
  and archives, plus the programs listed in EXTRA_ENTRY_POINTS) calls harden_stdio() before its first
  output. This is a source check, and it can be fooled: it sees only output calls by name at module
  level (print, the logger functions, write and the like), not output through a function defined in the
  file and called before the fence, an alias of print, output while another module is being imported, or
  a program started some other way (no main guard and not in the list).

Runnable standalone (accumulates a score in main) and collectable by pytest (bool-returning test
functions).
"""
__version__ = '20261213'

import os
import io
import ast
import sys
import subprocess

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, file_named, short_name     # noqa: E402

from toshy_common import stdio_fence

PROVIDER_PATH = os.path.join(SHIPPED_DIR, 'polo-provider', 'toshy-window-info')

# Four kinds of text in one message: a byte 0xFF from a path (os.fsdecode gives U+DCFF), a lone high
# surrogate that even 'surrogateescape' cannot encode, ordinary non-ASCII text, and plain ASCII.
MESSAGE_CODE = "'state: ' + os.fsdecode(b'/tmp/st\\xff') + ' | half: \\ud83d | caf\\xe9 | done'"
EXPECTED_ESCAPES = (b"/tmp/st\\udcff", b"\\ud83d", b"done")

CHILD_TEMPLATE = '''
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, {toshy_dir!r})
{setup}
{fence}
print({message})
sys.stderr.write({message} + '\\n')
'''

LOAD_HELPER = "from toshy_common.stdio_fence import harden_stdio"
LOAD_PROVIDER_COPY = '''
import importlib.util, importlib.machinery
loader = importlib.machinery.SourceFileLoader('provider_under_test', {path!r})
spec = importlib.util.spec_from_loader(loader.name, loader)
provider = importlib.util.module_from_spec(spec)
loader.exec_module(provider)
harden_stdio = provider.harden_stdio
'''.format(path=PROVIDER_PATH)
# A text wrapper without reconfigure(), as on Python 3.6, put in place as the original stream.
NO_RECONFIGURE_STREAM = '''
import io
class OldWrapper(io.TextIOWrapper):
    reconfigure = property(lambda self: (_ for _ in ()).throw(AttributeError('reconfigure')))
sys.stdout.flush()
sys.stdout = sys.__stdout__ = OldWrapper(sys.stdout.detach(), encoding='utf-8', errors='strict')
sys.stdout.write('pending before the fence | ')
'''
PENDING_TEXT = b'pending before the fence | state: '
# A stderr made strict by something before the fence runs, still the original stream.
STRICT_STDERR = '''
import io
sys.stderr.flush()
sys.stderr = sys.__stderr__ = io.TextIOWrapper(sys.stderr.detach(), encoding='utf-8', errors='strict',
                                               line_buffering=True)
'''


def _child_env(variant: str) -> 'dict[str, str]':
    env = dict(os.environ)
    for name in ('PYTHONIOENCODING', 'PYTHONUTF8', 'LANG', 'LC_ALL', 'LC_CTYPE'):
        env.pop(name, None)
    if variant == 'utf8-locale':
        env['LANG'] = env['LC_ALL'] = 'en_US.UTF-8'
    elif variant == 'forced-strict':
        env['LC_ALL'] = 'C.UTF-8'
        env['PYTHONIOENCODING'] = 'utf-8:strict'
    elif variant == 'c-locale':
        env['LC_ALL'] = 'C'
    return env


def _run_child(variant: str, setup: str, with_fence: bool, calls: int = 2) -> 'subprocess.CompletedProcess':
    fence = '\n'.join(['harden_stdio()'] * calls) if with_fence else 'pass'
    script = CHILD_TEMPLATE.format(toshy_dir=SHIPPED_DIR, setup=setup, fence=fence, message=MESSAGE_CODE)
    return subprocess.run([sys.executable, '-c', script], env=_child_env(variant),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)


def _check_variant(variant: str, setup: str, calls: int = 2) -> bool:
    without = _run_child(variant, setup, with_fence=False)
    if variant == 'utf8-locale' and without.returncode == 0:
        # The locale is not installed here, so Python fell back to a lenient handler; the
        # 'forced-strict' variant covers the same ground with an explicit strict handler.
        print(f"note: 'en_US.UTF-8' gives no strict stdout here; variant '{variant}' not conclusive")
        return True
    assert without.returncode != 0, f'{variant}: without the fence the child should fail'
    assert b'UnicodeEncodeError' in without.stderr, f'{variant}: {without.stderr[-300:]!r}'
    with_fence = _run_child(variant, setup, with_fence=True, calls=calls)
    assert with_fence.returncode == 0, f'{variant}: exit {with_fence.returncode}: {with_fence.stderr[-300:]!r}'
    for expected in EXPECTED_ESCAPES:
        assert expected in with_fence.stdout, f'{variant}: {expected!r} not in {with_fence.stdout!r}'
        assert expected in with_fence.stderr, f'{variant}: {expected!r} not in {with_fence.stderr!r}'
    return True


def test_helper_under_utf8_locale():
    return _check_variant('utf8-locale', LOAD_HELPER)


def test_helper_overrides_explicit_strict():
    result = _check_variant('forced-strict', LOAD_HELPER)
    child = _run_child('forced-strict', LOAD_HELPER, with_fence=True)
    assert 'café'.encode('utf-8') in child.stdout, 'the encoding asked for (UTF-8) must be kept'
    return result


def test_helper_under_c_locale():
    return _check_variant('c-locale', LOAD_HELPER)


def test_helper_without_reconfigure():
    result = _check_variant('forced-strict', LOAD_HELPER + '\n' + NO_RECONFIGURE_STREAM, calls=1)
    child = _run_child('forced-strict', LOAD_HELPER + '\n' + NO_RECONFIGURE_STREAM, with_fence=True, calls=1)
    assert child.stdout.startswith(PENDING_TEXT), f'text written before the fence lost or moved: {child.stdout!r}'
    return result


def test_helper_with_strict_stderr():
    return _check_variant('forced-strict', LOAD_HELPER + '\n' + STRICT_STDERR)


def test_provider_copy():
    return (_check_variant('utf8-locale', LOAD_PROVIDER_COPY) and _check_variant('forced-strict', LOAD_PROVIDER_COPY)
            and _check_variant('forced-strict', LOAD_PROVIDER_COPY + '\n' + STRICT_STDERR))


def test_odd_streams_left_alone():
    saved = (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__)
    try:
        # A strict text wrapper that is not the original stream: replaced by someone else, not ours.
        replaced = io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='strict')
        sys.stdout, sys.stderr = replaced, None
        stdio_fence.harden_stdio()
        assert sys.stdout is replaced and sys.stderr is None
        assert replaced.errors == 'strict', f'a replaced stream was changed to {replaced.errors!r}'
        binary = io.BytesIO()
        sys.stdout = sys.__stdout__ = binary
        stdio_fence.harden_stdio()
        assert sys.stdout is binary
        closed = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
        closed.close()
        sys.stdout = sys.__stdout__ = closed
        stdio_fence.harden_stdio()
        assert sys.stdout is closed
    finally:
        sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__ = saved
    return True


# ---- every program calls the fence before its first output ----

EXCLUDED_DIRS = ('tests', 'vendors', 'dev', '.git')
EXTRA_ENTRY_POINTS = (
    'polo-provider/toshy-window-info',          # no '.py' suffix
    'scripts/toshy_versions.py',                # a script without a main guard
    'default-toshy-config/toshy_config.py',     # run inside the keymapper's process
    'default-toshy-config/toshy_config_barebones.py',
)
NOT_FENCED = {
    'scripts/plasma_shortcuts_converter.py':
        'a stand-alone converter run by hand, outside Toshy\'s package path; it prints its own argument',
    'remotekeys/remotekeys.py':
        'imports nothing of Toshy; it prints to stderr only, where Python escapes what cannot be encoded',
    'remotekeys/portal_check.py':
        'imports nothing of Toshy; it writes bytes, encoded with an escape for what cannot be',
}
# Output before the fence that is allowed: the keymapper loads the config, and the config can import
# 'toshy_common' only after it has put its own folder on sys.path. The keymapper's own fence is a separate
# change in xwaykeyz; until a keymapper with it is installed, output before the config's fence call is
# as on main.
OUTPUT_BEFORE_FENCE_ALLOWED = (
    'default-toshy-config/toshy_config.py',
    'default-toshy-config/toshy_config_barebones.py',
)
OUTPUT_NAMES = {'print', 'debug', 'info', 'warn', 'warning', 'error', 'log', 'critical', 'exception',
                'write', 'writelines', 'print_exc', 'say'}


def _entry_points() -> 'list[str]':
    found = set(EXTRA_ENTRY_POINTS)
    for folder, dirs, files in os.walk(REPO_DIR):
        dirs[:] = [d for d in dirs if d != '__pycache__' and not d.startswith('.')
                   and short_name(os.path.join(folder, d)) not in EXCLUDED_DIRS]
        for name in files:
            if not name.endswith('.py'):
                continue
            rel = short_name(os.path.join(folder, name))
            if name == '__main__.py' or _main_guard(_parse(rel)) is not None:
                found.add(rel)
    return sorted(found - set(NOT_FENCED))


def _parse(rel: str) -> 'ast.Module':
    with open(file_named(rel), encoding='utf-8') as source_file:
        return ast.parse(source_file.read(), rel)


def _main_guard(tree: 'ast.Module') -> 'ast.If | None':
    for stmt in tree.body:
        if (isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Compare)
                and isinstance(stmt.test.left, ast.Name) and stmt.test.left.id == '__name__'):
            return stmt
    return None


def _is_fence_call(stmt: 'ast.stmt') -> bool:
    return (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == 'harden_stdio')


def _ascii_text(node: 'ast.expr') -> bool:
    """A plain ASCII string constant, or an f-string made only of such constants."""
    if isinstance(node, ast.JoinedStr):
        return all(_ascii_text(part) for part in node.values)
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.isascii()


def _output_calls(stmt: 'ast.stmt') -> 'list[int]':
    """Lines of output calls that run when 'stmt' runs at module level (function bodies skipped); a call
    whose arguments are all plain ASCII string constants cannot raise and is not counted."""
    lines, pending = [], [stmt]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
            constant = all(_ascii_text(arg) for arg in node.args)
            if name in OUTPUT_NAMES and not constant:
                lines.append(node.lineno)
        pending.extend(ast.iter_child_nodes(node))
    return lines


def _fence_problem(rel: str) -> 'str | None':
    return _fence_problem_in(_parse(rel), output_allowed=rel in OUTPUT_BEFORE_FENCE_ALLOWED)


def _fence_problem_in(tree: 'ast.Module', output_allowed: bool = False) -> 'str | None':
    fence_index = next((index for index, stmt in enumerate(tree.body) if _is_fence_call(stmt)), None)
    if fence_index is None:
        guard = _main_guard(tree)
        if guard is None:
            return 'no harden_stdio() call at module level and no main guard'
        first = next((stmt for stmt in guard.body if not isinstance(stmt, (ast.Import, ast.ImportFrom))), None)
        if first is None or not _is_fence_call(first):
            return 'harden_stdio() is not the first statement of the main guard'
        fence_index = tree.body.index(guard)
    if output_allowed:
        return None
    early = [line for stmt in tree.body[:fence_index] for line in _output_calls(stmt)]
    return f'output before harden_stdio() on lines {sorted(early)}' if early else None


def test_every_program_calls_the_fence_first():
    entry_points = _entry_points()
    assert len(entry_points) >= 25, f'the entry point search found only {len(entry_points)}'
    problems = [f"'{rel}': {problem}" for rel in entry_points for problem in [_fence_problem(rel)] if problem]
    assert not problems, '\n'.join(problems)
    return True


def test_source_check_sees_a_late_fence():
    """The source check itself: a program that prints a value before the fence, or has none, is caught."""
    def check(source: str) -> 'str | None':
        problem = _fence_problem_in(ast.parse(source))
        return problem and problem.split(' ')[0]
    assert check("import os\nprint(os.environ['HOME'])\nharden_stdio()\n") == 'output'
    assert check("try:\n    import gi\nexcept ImportError as e:\n    error(f'{e}')\nharden_stdio()\n") == 'output'
    assert check("print('Starting service')\nprint(f'no values')\nharden_stdio()\n"
                 "def run():\n    print(os.getcwd())\n") is None
    assert check("import sys\nsys.stdout.write(sys.argv[1])\n") == 'no'
    assert check("print(sys.argv)\nif __name__ == '__main__':\n    from toshy_common.stdio_fence import harden_stdio\n"
                 "    harden_stdio()\n") == 'output'
    assert check("if __name__ == '__main__':\n    print(sys.argv)\n    harden_stdio()\n") == 'harden_stdio()'
    assert check("print('caf\\xe9')\nharden_stdio()\n") == 'output'
    return True


def main():
    test_fns = [
        test_helper_under_utf8_locale,
        test_helper_overrides_explicit_strict,
        test_helper_under_c_locale,
        test_helper_without_reconfigure,
        test_helper_with_strict_stderr,
        test_provider_copy,
        test_odd_streams_left_alone,
        test_every_program_calls_the_fence_first,
        test_source_check_sees_a_late_fence,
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
