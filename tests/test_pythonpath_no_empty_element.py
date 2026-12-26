#!/usr/bin/env python3
"""
tests/test_pythonpath_no_empty_element.py

Checks that Toshy never builds a PYTHONPATH with an empty element. Python reads an empty
element (a leading, trailing or doubled ':') as the current directory and puts every
PYTHONPATH element before the standard library, so the old 'folder:${PYTHONPATH}' with the
variable unset let a 'json.py' in the folder a command was started from replace the real
module.

- pythonpath_with_first() in 'toshy_common/pythonpath.py' on an unset, empty, single,
  multiple and colon-littered old value, and prepend_to_pythonpath() and
  setup_python_paths() on os.environ.
- toshy_prepend_pythonpath in 'scripts/toshy-runtime-env.sh', cut out of the file and run
  in bash, in sh and in dash (when installed), must give the same value as the Python
  function for the same inputs, and a Python started with that value from a folder holding
  a 'json.py' must import the real json.
- A fence over the repo's Python, shell, unit and desktop files: PYTHONPATH is set only by
  the two shared functions, and every launcher that calls the shell function sources 'toshy-runtime-env.sh' first. A failure
  names the file and line.

Runnable standalone (accumulates a score in main) and collectable by
pytest (bool-returning test functions).
"""
__version__ = '20261220'

import os
import re
import sys
import shutil
import tempfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, SHIPPED_DIR, file_named, short_name     # noqa: E402

from toshy_common.pythonpath import pythonpath_with_first, prepend_to_pythonpath

RUNTIME_ENV_PATH = os.path.join(SHIPPED_DIR, 'scripts', 'toshy-runtime-env.sh')
FUNCTION_START = 'toshy_prepend_pythonpath() {'

# (folders to put first, old value or None for unset, expected value)
CASES = [
    (['/home/someone/.config/toshy'], None, '/home/someone/.config/toshy'),
    (['/home/someone/.config/toshy'], '', '/home/someone/.config/toshy'),
    (['/home/someone/.config/toshy'], '/opt/extra', '/home/someone/.config/toshy:/opt/extra'),
    (['/cfg/toshy', '/cfg/toshy/kwin-dbus-service'], '/opt/one:/srv/two/lib:/usr/local/three',
     '/cfg/toshy:/cfg/toshy/kwin-dbus-service:/opt/one:/srv/two/lib:/usr/local/three'),
    (['/cfg/toshy'], ':', '/cfg/toshy'),
    (['/cfg/toshy'], ':::', '/cfg/toshy'),
    (['/cfg/toshy'], ':/opt/lead', '/cfg/toshy:/opt/lead'),
    (['/cfg/toshy'], '/opt/trail:', '/cfg/toshy:/opt/trail'),
    (['/cfg/toshy'], '/opt/one::/opt/two:::/opt/three:', '/cfg/toshy:/opt/one:/opt/two:/opt/three'),
    # A folder already first, or later in the old value, is not added again; the rest keep order.
    (['/cfg/toshy'], '/cfg/toshy', '/cfg/toshy'),
    (['/cfg/toshy'], '/cfg/toshy:', '/cfg/toshy'),
    (['/cfg/toshy', '/home/someone/.local/lib/python3.13/site-packages'],
     '/cfg/toshy:/opt/user:/home/someone/.local/lib/python3.13/site-packages::/srv/other',
     '/cfg/toshy:/home/someone/.local/lib/python3.13/site-packages:/opt/user:/srv/other'),
    (['/cfg/toshy/polo-dbus-service', '/cfg/toshy'], '/opt/z:/cfg/toshy:/opt/a:/opt/z',
     '/cfg/toshy/polo-dbus-service:/cfg/toshy:/opt/z:/opt/a'),
    # The same folder twice in the given list, and odd but legal folder names.
    (['/cfg/toshy', '/cfg/toshy'], None, '/cfg/toshy'),
    (['/home/some one/.config/toshy'], '/opt/with space:/opt/star*dir:/opt/q?[x]',
     '/home/some one/.config/toshy:/opt/with space:/opt/star*dir:/opt/q?[x]'),
    (['/cfg/toshy'], '/opt/star*dir:/opt/stardir:/opt/star*dir', '/cfg/toshy:/opt/star*dir:/opt/stardir'),
    # An explicit relative element the user put there is theirs to keep.
    (['/cfg/toshy'], '.:/opt/one', '/cfg/toshy:.:/opt/one'),
]


def _has_empty_element(value):
    return value == '' or '' in value.split(':')


def test_function_cases():
    for folders, old_value, expected in CASES:
        built = pythonpath_with_first(folders, old_value)
        assert built == expected, (folders, old_value, built, expected)
        assert not _has_empty_element(built), (folders, old_value, built)
    return True


def test_prepend_on_environ():
    saved = os.environ.get('PYTHONPATH')
    try:
        os.environ.pop('PYTHONPATH', None)
        prepend_to_pythonpath('/cfg/toshy', '/cfg/toshy/cosmic-dbus-service')
        assert os.environ['PYTHONPATH'] == '/cfg/toshy:/cfg/toshy/cosmic-dbus-service'
        # A child started by a child: the second program prepends to what it inherited.
        prepend_to_pythonpath('/cfg/toshy', '/home/someone/.local/lib/site-packages')
        assert os.environ['PYTHONPATH'] == ('/cfg/toshy:/home/someone/.local/lib/site-packages:'
                                            '/cfg/toshy/cosmic-dbus-service')
        os.environ['PYTHONPATH'] = '::/opt/user::'
        prepend_to_pythonpath('/cfg/toshy')
        assert os.environ['PYTHONPATH'] == '/cfg/toshy:/opt/user'
        return True
    finally:
        if saved is None:
            os.environ.pop('PYTHONPATH', None)
        else:
            os.environ['PYTHONPATH'] = saved


def test_setup_python_paths_leaves_no_empty_element():
    from toshy_common import runtime_utils
    saved_env = {name: os.environ.get(name) for name in ('PYTHONPATH', 'PATH')}
    saved_sys_path = list(sys.path)
    try:
        os.environ.pop('PYTHONPATH', None)
        runtime_utils.setup_python_paths('/cfg/toshy')
        built = os.environ['PYTHONPATH']
        assert built.split(':')[0] == '/cfg/toshy', built
        assert not _has_empty_element(built), built
        return True
    finally:
        sys.path[:] = saved_sys_path
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _function_text():
    with open(RUNTIME_ENV_PATH, 'r', encoding='utf-8') as env_file:
        env_lines = env_file.read().split('\n')
    start_idx = env_lines.index(FUNCTION_START)
    end_idx = env_lines.index('}', start_idx)
    return '\n'.join(env_lines[start_idx:end_idx + 1])


def _shells():
    shells = [['bash', '-c'], ['sh', '-c'], ['bash', '--posix', '-c']]
    if shutil.which('dash'):
        shells.append(['dash', '-c'])
    return shells


def _run_shell_function(shell_cmd, folders, old_value):
    """Run the function in 'shell_cmd' and return the exported PYTHONPATH, or None when
    the function left it unexported."""
    runner_text = (_function_text() + '\n'
                   'toshy_prepend_pythonpath "$@"\n'
                   'env | grep -q "^PYTHONPATH=" || { printf "not-exported"; exit 0; }\n'
                   'printf "%s" "${PYTHONPATH}"\n'
                   'for leftover in _toshy_pp_new _toshy_pp_list _toshy_pp_item; do\n'
                   '    eval "[ -z \\"\\${${leftover}+set}\\" ]" || printf "\\nleftover %s" "${leftover}"\n'
                   'done\n')
    run_env = {'PATH': '/usr/bin:/bin'}
    if old_value is not None:
        run_env['PYTHONPATH'] = old_value
    proc = subprocess.run(shell_cmd + [runner_text, 'runner'] + list(folders), env=run_env,
                            capture_output=True, text=True, check=False, timeout=20)
    assert proc.returncode == 0, (shell_cmd, proc.stderr)
    return proc.stdout


def test_shell_function_matches_python():
    for shell_cmd in _shells():
        for folders, old_value, expected in CASES:
            built = _run_shell_function(shell_cmd, folders, old_value)
            assert built == expected, (shell_cmd[0], folders, old_value, built, expected)
    return True


def test_shell_value_keeps_current_directory_off_sys_path():
    """End to end: a launcher's value, with PYTHONPATH unset before, started from a folder
    that holds a 'json.py', must import the standard json, not the one in that folder."""
    scratch_path = tempfile.mkdtemp(prefix='toshy_pythonpath_')
    try:
        start_dir = os.path.join(scratch_path, 'started here')
        config_dir = os.path.join(scratch_path, 'config', 'toshy')
        script_dir = os.path.join(scratch_path, 'script')
        for folder in (start_dir, config_dir, script_dir):
            os.makedirs(folder)
        with open(os.path.join(start_dir, 'json.py'), 'w', encoding='utf-8') as decoy_file:
            decoy_file.write("raise SystemExit('decoy json.py from the start folder was imported')\n")
        script_path = os.path.join(script_dir, 'show_json.py')
        with open(script_path, 'w', encoding='utf-8') as script_file:
            script_file.write('import json\nimport os\nimport sys\n'
                              'print(json.__file__)\nprint(os.getcwd() in sys.path)\n')
        runner_text = (_function_text() + '\n'
                       'toshy_prepend_pythonpath "$1"\n'
                       'exec "$2" -B "$3"\n')
        proc = subprocess.run(['bash', '-c', runner_text, 'runner', config_dir, sys.executable,
                               script_path],
                              cwd=start_dir, env={'PATH': '/usr/bin:/bin'}, capture_output=True,
                              text=True, check=False, timeout=30)
        assert proc.returncode == 0, proc.stderr
        json_file, cwd_on_path = proc.stdout.split('\n')[:2]
        assert not json_file.startswith(start_dir), json_file
        assert cwd_on_path == 'False', proc.stdout
        return True
    finally:
        shutil.rmtree(scratch_path, ignore_errors=True)


# The only places allowed to set PYTHONPATH: the two shared functions. (Removing it, as the
# installer does before its pip steps, is not setting it and is not matched.)
ALLOWED_SITES = {
    ('toshy_common/pythonpath.py', "os.environ['PYTHONPATH'] = pythonpath_with_first(folders, os.environ.get('PYTHONPATH'))"),
    ('scripts/toshy-runtime-env.sh', 'PYTHONPATH="${_toshy_pp_new}"'),
}
SKIPPED_DIRS = {'.git', 'vendors', 'tests', 'assets', '__pycache__', '.venv', 'node_modules'}
SCANNED_SUFFIXES = ('.py', '.sh', '.service', '.desktop', '.bash', '.nix')
SETTER_RGX = re.compile(
    r"""(?:
        \bPYTHONPATH\s*\+?=                         # shell assignment, export, unit Environment=, keyword arg
      | (['"])PYTHONPATH\1\s*\]\s*\+?=               # os.environ['PYTHONPATH'] =
      | (['"])PYTHONPATH\2\s*:                       # {'PYTHONPATH': ...}
      | (?:putenv|setdefault)\(\s*(['"])PYTHONPATH\3 # os.putenv / os.environ.setdefault
    )""", re.VERBOSE)


def _scanned_files():
    for dir_path, dir_names, file_names in os.walk(REPO_DIR):
        dir_names[:] = sorted(name for name in dir_names if name not in SKIPPED_DIRS)
        for file_name in sorted(file_names):
            file_path = os.path.join(dir_path, file_name)
            if file_name.endswith(SCANNED_SUFFIXES):
                yield file_path
                continue
            try:
                with open(file_path, 'rb') as probe_file:
                    first_line = probe_file.readline(200)
            except OSError:
                continue
            if first_line.startswith(b'#!') and (b'sh' in first_line or b'python' in first_line):
                yield file_path


def test_fence_no_hand_built_pythonpath():
    problems = []
    scanned_cnt = 0
    for file_path in _scanned_files():
        scanned_cnt += 1
        rel_path = short_name(file_path)
        with open(file_path, 'r', encoding='utf-8', errors='replace') as source_file:
            for line_no, line_text in enumerate(source_file, start=1):
                stripped = line_text.strip()
                if stripped.startswith('#') or not SETTER_RGX.search(stripped):
                    continue
                if (rel_path, stripped) in ALLOWED_SITES:
                    continue
                problems.append(f"'{rel_path}' line {line_no}: {stripped}")
    assert scanned_cnt > 50, f'only {scanned_cnt} files scanned: the walk is broken'
    assert not problems, (
        'PYTHONPATH set by hand; use prepend_to_pythonpath() from toshy_common/pythonpath.py '
        '(Python) or toshy_prepend_pythonpath from scripts/toshy-runtime-env.sh (shell), which '
        'never leave an empty element:\n  ' + '\n  '.join(problems))
    return True


def test_fence_allowed_sites_still_exist():
    """An allowed site that is gone or reworded must be taken off the list, not left to
    excuse a different line later."""
    for rel_path, site_text in ALLOWED_SITES:
        with open(file_named(rel_path), 'r', encoding='utf-8') as source_file:
            stripped_lines = [line.strip() for line in source_file]
        assert site_text in stripped_lines, (rel_path, site_text)
    return True


def test_fence_launchers_source_runtime_env_first():
    bin_dir = os.path.join(SHIPPED_DIR, 'scripts', 'bin')
    callers = []
    for file_name in sorted(os.listdir(bin_dir)):
        with open(os.path.join(bin_dir, file_name), 'r', encoding='utf-8') as script_file:
            script_lines = [line.strip() for line in script_file]
        call_idx = [idx for idx, line in enumerate(script_lines)
                    if line.startswith('toshy_prepend_pythonpath ')]
        if not call_idx:
            continue
        callers.append(file_name)
        source_idx = [idx for idx, line in enumerate(script_lines)
                      if line.startswith('source ') and 'toshy-runtime-env.sh' in line]
        assert source_idx and source_idx[0] < call_idx[0], (
            f"'scripts/bin/{file_name}' calls toshy_prepend_pythonpath before sourcing "
            "toshy-runtime-env.sh, where the function is defined")
    assert len(callers) >= 8, callers
    return True


def main() -> int:
    test_fns = [
        test_function_cases,
        test_prepend_on_environ,
        test_setup_python_paths_leaves_no_empty_element,
        test_shell_function_matches_python,
        test_shell_value_keeps_current_directory_off_sys_path,
        test_fence_no_hand_built_pythonpath,
        test_fence_allowed_sites_still_exist,
        test_fence_launchers_source_runtime_env_first,
    ]
    results_lst = []
    for test_fn in test_fns:
        try:
            results_lst.append(bool(test_fn()))
        except (AssertionError, subprocess.TimeoutExpired, ValueError) as test_err:
            print(f'FAIL {test_fn.__name__}: {str(test_err)[:600]}')
            results_lst.append(False)
    passed_cnt = sum(1 for result in results_lst if result)
    print(f'\nScore: {passed_cnt}/{len(results_lst)} test groups passed')
    return 0 if passed_cnt == len(results_lst) else 1


if __name__ == '__main__':
    sys.exit(main())

# End of file #
