#!/usr/bin/env python3
"""
tests/test_shipped_paths.py

'tests/shipped_paths.py' is the one place in 'tests/' that says where Toshy's shipped files are.
Checks what it answers, also for a program folder that is not the config folder, and that no
test file spells such a path itself: a folder of the repository found from the test's own
'__file__', a shipped name joined to REPO_DIR, TESTS_DIR or a stand-in config folder, or a path
in one string.

The scan reads the test files' code, not their comments and docstrings. It does not follow a
folder through variables other than those named in ROOT_NAMES.
"""
__version__ = '20261226'

import os
import re
import ast
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import shipped_paths     # noqa: E402
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, SHIPPED_NAMES, TESTS_DIR     # noqa: E402

BOOT_LINE = 'sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))'

# Folders that a shipped name must not be joined to
ROOT_NAMES = {'REPO_DIR', 'TESTS_DIR', 'CHECKOUT_DIR', 'repo', 'repo_dir', 'checkout', 'checkout_dir',
              'source_dir', 'this_file_dir', 'config_dir', 'toshy_dir', 'toshy_dir_path', 'toshy'}
# In one string: '.config/toshy/<shipped name>'. The 'scripts' address stays valid (see the helper).
STRING_RGX = re.compile(r'\.config/toshy/(?:' + '|'.join(
    re.escape(name) for name in sorted(SHIPPED_NAMES - {'scripts'})) + r')(?![\w-])')

# (file, what the scan reports): why the test spells it
ALLOWED = {
    ('test_bootstrap_guidance_stop.py', "'scripts' joined to REPO_DIR"):
        "'scripts/bootstrap.sh' is not a shipped file: the install command downloads it",
    ('test_standard_reinstall.py', "'scripts' joined to REPO_DIR"): 'the same',
    ('test_app_folder_install.py', "'scripts' joined to REPO_DIR"): 'the same',
    ('test_app_folder_install.py', "'scripts' joined to toshy_dir"): 'the link there is what it tests',
    ('test_config_folder_link.py', "'default-toshy-config' joined to toshy_dir"):
        'what an older install left in the config folder',
    ('test_login_entries_after_copy.py', "'scripts' joined to toshy_dir"): 'the same',
    ('test_login_entries_after_copy.py', "'toshy_tray.py' joined to toshy_dir"): 'the same',
    ('test_gamescope_start_look.py', "'scripts' joined to config_dir"): 'the address that stays valid',
    ('test_launcher_start_folder.py', "'.config/toshy/toshy_tray.py' in a string"):
        'a sample line for a pattern, not a path that is used',
    ('test_program_finds_its_place.py', "'scripts' joined to toshy_dir"):
        'its own layout, in which the program folder never is the config folder: the link in that folder',
    ('test_program_finds_its_place.py', "'toshy_common' joined to toshy_dir"):
        'the same layout: a decoy where the program must not look',
    ('test_kwin_load_by_path.py', "'kwin-dbus-service' joined to toshy_dir"):
        'in a child script, which gets SHIPPED_DIR as that argument',
}


def _last_name(node):
    """'REPO_DIR' for REPO_DIR and for module.REPO_DIR, else ''."""
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ''


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ''


def _docstrings(tree):
    kinds = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, kinds) and node.body and isinstance(node.body[0], ast.Expr)}


def _joined_parts(node):
    """The parts of os.path.join(...) or of a / b / c; none for anything else."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'join':
        return node.args
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return (_joined_parts(node.left) or [node.left]) + [node.right]
    return []


def _hand_spelled(source):
    """What a test file's text spells itself, one line of text for each."""
    found = []
    tree = ast.parse(source)
    skipped = _docstrings(tree)
    for node in ast.walk(tree):
        parts = _joined_parts(node)
        words = [_text(part).split('/')[0] for part in parts]
        for index, word in enumerate(words):
            if word not in SHIPPED_NAMES or index == 0:
                continue
            if _last_name(parts[index - 1]) in ROOT_NAMES:
                found.append(f"'{word}' joined to {_last_name(parts[index - 1])}")
            elif words[max(0, index - 2):index] == ['.config', 'toshy'] and word != 'scripts':
                found.append(f"'{word}' joined to '.config', 'toshy'")
            elif '__file__' in ast.unparse(parts[index - 1]) or words[index - 1] == '..':
                found.append(f"'{word}' joined to a folder found from '__file__'")
        text = _text(node)
        if text and id(node) not in skipped:
            found += [f"'{match}' in a string" for match in STRING_RGX.findall(text)]
            # A child script in a string is code too
            if '\n' in text and '.join(' in text:
                try:
                    found += _hand_spelled(text)
                except SyntaxError:
                    pass        # a shell script, or a template
        if isinstance(node, ast.Assign) and _last_name(node.targets[0]) in ('REPO_DIR', 'SHIPPED_DIR'):
            found.append(f'{_last_name(node.targets[0])} defined again')
    return found


def test_no_test_file_spells_a_shipped_path():
    found = set()
    scanned = 0
    for name in sorted(os.listdir(TESTS_DIR)):
        if name.endswith('.py') and name not in ('shipped_paths.py', os.path.basename(__file__)):
            with open(os.path.join(TESTS_DIR, name), encoding='utf-8') as test_file:
                found.update((name, line) for line in _hand_spelled(test_file.read()))
            scanned += 1
    assert scanned > 100, scanned
    by_hand = sorted(found - set(ALLOWED))
    assert not by_hand, (
        "These test files spell the path of a shipped file. Use SHIPPED_DIR, file_named(), program_dir() "
        "or make_program_dir() from 'tests/shipped_paths.py', or add the case to ALLOWED with its reason:\n"
        + '\n'.join(f"'{name}': {line}" for name, line in by_hand))
    assert not set(ALLOWED) - found, f'no longer needed in ALLOWED: {sorted(set(ALLOWED) - found)}'


@pytest.mark.parametrize('source', [
    "path = os.path.join(REPO_DIR, 'scripts', 'bin')",
    "path = os.path.join(tools_test.REPO_DIR, 'scripts/tshysvc-config')",
    "path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'polo-dbus-service')",
    "path = Path(__file__).resolve().parents[1] / 'default-toshy-config' / 'toshy_config.py'",
    "path = os.path.join(home, '.config', 'toshy', 'toshy_common')",
    "path = home / '.config' / 'toshy' / 'assets'",
    "path = f'{home}/.config/toshy/toshy_tray.py'",
    "REPO_DIR = os.path.join(TESTS_DIR, '..')",
    "CHILD = '''\nimport os\npath = os.path.join(repo_dir, 'kwin-script')\n'''",
])
def test_the_scan_sees_each_form(source):
    assert len(set(_hand_spelled(source))) == 1, _hand_spelled(source)


@pytest.mark.parametrize('source', [
    "path = os.path.join(SHIPPED_DIR, 'scripts', 'bin')",
    "path = os.path.join(program_dir(config_dir), 'toshy_common')",
    "path = os.path.join(REPO_DIR, 'nix', 'README.md')",
    "path = os.path.join(home, '.local', 'share', 'kwin', 'scripts')",
    "unit = '%h/.config/toshy/scripts/tshysvc-session-env'",
    "path = os.path.join(home, '.config', 'toshy', 'toshy_config.py')",
    "def check():\n    '''Reads '~/.config/toshy/toshy_tray.py'.'''",
])
def test_the_scan_passes_others_by(source):
    assert _hand_spelled(source) == []


def test_each_file_that_runs_alone_starts_with_the_two_lines():
    """The two lines come before the first import of Toshy's modules or of another test file."""
    needs_path = re.compile(r'^(?:from|import) (?:toshy_|setup_toshy|tests|test_|xwaykeyz)', re.M)
    late = []
    for name in sorted(os.listdir(TESTS_DIR)):
        # The fence's own test works only under pytest
        if not re.fullmatch(r'test_\w+\.py', name) or name == 'test_home_fence.py':
            continue
        with open(os.path.join(TESTS_DIR, name), encoding='utf-8') as test_file:
            code = test_file.read()
        first = needs_path.search(code)
        if first and not 0 <= code.find(BOOT_LINE) < first.start():
            late.append(name)
    assert not late, f"'{BOOT_LINE}' is missing, or comes too late, in: {late}"


def test_repository_answers():
    assert SHIPPED_NAMES <= set(os.listdir(SHIPPED_DIR)), sorted(SHIPPED_NAMES - set(os.listdir(SHIPPED_DIR)))
    for name, folder in (('scripts/tshysvc-config', SHIPPED_DIR), ('toshy_common/logger.py', SHIPPED_DIR),
                         ('setup_toshy.py', REPO_DIR), ('scripts/bootstrap.sh', REPO_DIR)):
        path = shipped_paths.file_named(name)
        assert path == os.path.join(folder, name) and os.path.isfile(path), path
        assert shipped_paths.short_name(path) == name, path
    assert shipped_paths.shipped_dir_in(REPO_DIR) == SHIPPED_DIR
    assert set(shipped_paths.IMPORT_DIRS) == {REPO_DIR, SHIPPED_DIR} <= set(sys.path)


@pytest.mark.parametrize('program_name', ['', 'program', 'deeper/program'])
def test_stand_in_install(tmp_path, monkeypatch, program_name):
    """Toshy's files go where the definition says, and '<config folder>/scripts' reaches them."""
    monkeypatch.setattr(shipped_paths.toshy_folders, 'program_folder',
                        lambda config_dir: os.path.join(config_dir, program_name).rstrip('/'))
    config_dir = tmp_path / 'home dir' / '.config' / 'toshy'
    folder = shipped_paths.make_program_dir(config_dir)
    assert folder == shipped_paths.program_dir(config_dir) == str(config_dir / program_name)
    with open(os.path.join(folder, 'scripts', 'some-command'), 'w') as script_file:
        script_file.write('stand-in\n')
    assert (config_dir / 'scripts' / 'some-command').read_text() == 'stand-in\n'
    assert os.path.islink(config_dir / 'scripts') == bool(program_name)
    assert shipped_paths.make_program_dir(config_dir) == folder     # a second call changes nothing


# End of file #
