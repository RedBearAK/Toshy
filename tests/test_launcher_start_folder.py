#!/usr/bin/env python3
"""
tests/test_launcher_start_folder.py

Checks that the launchers which start Python with '-m' do not load modules from the folder
the command was typed in. With '-m' Python puts the current directory first on sys.path,
ahead of PYTHONPATH and the standard library, so the launchers change to '/' first through
toshy_leave_start_folder in 'scripts/toshy-runtime-env.sh'.

- Each '-m' launcher in 'scripts/' and 'scripts/bin/' is run with a scratch HOME (the real
  'toshy-runtime-env.sh' and a stand-in interpreter that runs the real Python), from a
  folder that holds decoy 'json.py', 'subprocess.py', 'argparse.py' and a 'platform'
  package. A stand-in module under the launched name imports those modules and reports
  where they came from, os.getcwd(), sys.path[0] and its arguments.
- A fence: any script in those two folders that starts Python with '-m' or '-c' (without '-I'
  or '-P') must call toshy_leave_start_folder on an earlier line. A failure names the file
  and line.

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
from tests.shipped_paths import SHIPPED_DIR, make_program_dir, short_name     # noqa: E402

SCRIPTS_DIR = os.path.join(SHIPPED_DIR, 'scripts')
BIN_DIR = os.path.join(SCRIPTS_DIR, 'bin')
RUNTIME_ENV_PATH = os.path.join(SCRIPTS_DIR, 'toshy-runtime-env.sh')
LEAVE_CALL = 'toshy_leave_start_folder'
SOURCED_FILES = ('toshy-runtime-env.sh',)       # run by nobody: launchers load it, and the fence reads it

# A line that starts Python: the interpreter word, then options, then '-m' or '-c'. The
# options are captured so '-I' (isolated) and '-P' (safe path), which already keep the
# current directory off sys.path, can be told apart.
PYTHON_RUN_RGX = re.compile(
    r"""(?:\bpython[0-9.]*|TOSHY_PYTHON\}?)["']?      # interpreter word or variable
        (?P<opts>(?:\s+-[A-Za-z]+)*)                # options before the run mode
        \s+-(?P<mode>[mc])(?:\s+(?P<module>[\w.]+))?   # -m module, or -c
    """, re.VERBOSE)

DECOY_NAMES = ('json', 'subprocess', 'argparse', 'platform')

# The stand-in module: imports what the decoys shadow and reports what it sees.
STAND_IN_TEXT = (
    'import os, sys\n'
    'cwd_seen = os.getcwd()\n'
    'path_first = sys.path[0]\n'
    'import json, subprocess, argparse, platform\n'
    'print("cwd=" + cwd_seen)\n'
    'print("path0=" + path_first)\n'
    'for mod in (json, subprocess, argparse, platform):\n'
    '    print("module=" + mod.__name__ + "=" + mod.__file__)\n'
    'print("args=" + json.dumps(sys.argv[1:]))\n'
)


def _python_runs(file_path):
    """(line number, stripped line, match) for every unisolated '-m'/'-c' Python start."""
    found = []
    with open(file_path, 'r', encoding='utf-8', errors='replace') as script_file:
        for line_no, line_text in enumerate(script_file, start=1):
            stripped = line_text.strip()
            if stripped.startswith('#'):
                continue
            match_obj = PYTHON_RUN_RGX.search(stripped)
            if not match_obj:
                continue
            opt_letters = ''.join(match_obj.group('opts').replace('-', '').split())
            if 'I' in opt_letters or 'P' in opt_letters:
                continue
            found.append((line_no, stripped, match_obj))
    return found


def _script_paths():
    """The files in 'scripts/' and 'scripts/bin/'."""
    return [os.path.join(folder, file_name) for folder in (SCRIPTS_DIR, BIN_DIR)
            for file_name in sorted(os.listdir(folder)) if os.path.isfile(os.path.join(folder, file_name))]


def _module_launchers():
    """{file path: module} for the scripts that start Python with '-m'."""
    launchers = {}
    for file_path in _script_paths():
        if os.path.basename(file_path) in SOURCED_FILES:
            continue
        for _line_no, _stripped, match_obj in _python_runs(file_path):
            if match_obj.group('mode') == 'm' and match_obj.group('module'):
                launchers[file_path] = match_obj.group('module')
    return launchers


def _make_scratch_home(scratch_path, module_name):
    home_dir = os.path.join(scratch_path, 'home dir')
    config_dir = os.path.join(home_dir, '.config', 'toshy')
    program = make_program_dir(config_dir)
    shutil.copy(RUNTIME_ENV_PATH, os.path.join(program, 'scripts', 'toshy-runtime-env.sh'))
    # Stand-in runtime: no 'activate', so toshy-runtime-env.sh takes the external-runtime branch.
    venv_bin = os.path.join(config_dir, '.venv', 'bin')
    os.makedirs(venv_bin)
    python_path = os.path.join(venv_bin, 'python')
    with open(python_path, 'w', encoding='utf-8') as python_file:
        python_file.write(f'#!/bin/sh\nexec \'{sys.executable}\' "$@"\n')
    os.chmod(python_path, 0o755)
    # The stand-in module under the launched name, with package folders above it.
    module_parts = module_name.split('.')
    package_dir = program
    for part in module_parts[:-1]:
        package_dir = os.path.join(package_dir, part)
        os.makedirs(package_dir, exist_ok=True)
        open(os.path.join(package_dir, '__init__.py'), 'w', encoding='utf-8').close()
    with open(os.path.join(package_dir, module_parts[-1] + '.py'), 'w', encoding='utf-8') as mod_file:
        mod_file.write(STAND_IN_TEXT)
    return home_dir, config_dir


def _make_decoy_folder(scratch_path):
    start_dir = os.path.join(scratch_path, 'typed here')
    os.makedirs(os.path.join(start_dir, 'platform'))
    decoy_line = "raise SystemExit('decoy {} from the start folder was imported')\n"
    for file_rel, name in (('json.py', 'json.py'), ('subprocess.py', 'subprocess.py'),
                           ('argparse.py', 'argparse.py'),
                           (os.path.join('platform', '__init__.py'), 'platform package')):
        with open(os.path.join(start_dir, file_rel), 'w', encoding='utf-8') as decoy_file:
            decoy_file.write(decoy_line.format(name))
    # One that is not a decoy of anything imported, to keep the folder from looking uniform.
    with open(os.path.join(start_dir, 'notes.txt'), 'w', encoding='utf-8') as other_file:
        other_file.write('not a module\n')
    return start_dir


def test_module_launchers_found():
    launchers = [os.path.relpath(file_path, SCRIPTS_DIR) for file_path in _module_launchers()]
    for file_name in ('bin/toshy-detector-check.sh', 'bin/toshy-gui.sh', 'bin/toshy-kblayout-check.sh',
                        'toshy-cutefish-keys.sh'):
        assert file_name in launchers, (file_name, launchers)
    return True


def test_module_launchers_ignore_start_folder():
    launchers = _module_launchers()
    assert len(launchers) >= 3, launchers
    launch_args = ['--all', 'second arg with space']
    for file_path, module_name in launchers.items():
        rel_path = short_name(file_path)
        scratch_path = tempfile.mkdtemp(prefix='toshy_start_folder_')
        try:
            home_dir, _config_dir = _make_scratch_home(scratch_path, module_name)
            start_dir = _make_decoy_folder(scratch_path)
            run_env = {'PATH': '/usr/bin:/bin', 'HOME': home_dir, 'USER': 'someone',
                       'PYTHONDONTWRITEBYTECODE': '1'}
            proc = subprocess.run(['bash', file_path] + launch_args,
                                  cwd=start_dir, env=run_env, capture_output=True, text=True,
                                  check=False, timeout=30)
            assert proc.returncode == 0, (f"'{rel_path}'", proc.stdout, proc.stderr)
            report = dict(line.split('=', 1) for line in proc.stdout.splitlines()
                          if line.startswith(('cwd=', 'path0=')))
            assert report.get('cwd') == '/', (f"'{rel_path}'", proc.stdout)
            assert report.get('path0') == '/', (f"'{rel_path}'", proc.stdout)
            module_lines = [line for line in proc.stdout.splitlines() if line.startswith('module=')]
            assert len(module_lines) == len(DECOY_NAMES), proc.stdout
            for line in module_lines:
                assert start_dir not in line, (f"'{rel_path}'", line)
            # Some launchers pass no arguments on; the others pass them through.
            args_line = [line for line in proc.stdout.splitlines() if line.startswith('args=')]
            assert args_line, proc.stdout
            if '"$@"' in open(file_path, encoding='utf-8').read():
                assert args_line[0] == 'args=["--all", "second arg with space"]', args_line
        finally:
            shutil.rmtree(scratch_path, ignore_errors=True)
    return True


def test_fence_python_start_leaves_start_folder():
    problems = []
    scanned_cnt = 0
    for file_path in _script_paths():
        scanned_cnt += 1
        runs = _python_runs(file_path)
        if not runs:
            continue
        with open(file_path, 'r', encoding='utf-8', errors='replace') as script_file:
            call_lines = [line_no for line_no, line_text in enumerate(script_file, start=1)
                          if line_text.strip().startswith(LEAVE_CALL)
                          and not line_text.startswith(LEAVE_CALL + '()')]      # its definition
        rel_path = short_name(file_path)
        for line_no, stripped, _match_obj in runs:
            if not any(call_no < line_no for call_no in call_lines):
                problems.append(f"'{rel_path}' line {line_no}: {stripped}")
    assert scanned_cnt > 60, f'only {scanned_cnt} scripts listed in the two folders: the listing is broken'
    assert not problems, (
        "Python started with '-m' or '-c' without a '" + LEAVE_CALL + "' call before it; with "
        "'-m' or '-c' Python puts the current directory first on sys.path. Call "
        + LEAVE_CALL + " from 'scripts/toshy-runtime-env.sh' first (or add '-I' when the "
        "program needs no PYTHONPATH):\n  " + '\n  '.join(problems))
    return True


def test_fence_pattern_sees_launch_forms():
    """The fence's pattern must still recognise the launch forms it is meant to catch, and
    pass the isolated ones."""
    caught = ['exec "${TOSHY_PYTHON}" -m toshy_gui "$@"',
              '"${TOSHY_PYTHON}" -u -m toshy_common.shortcut_detect',
              'python3 -c "import sys"',
              'exec "$HOME/.config/toshy/.venv/bin/python" -B -m some_module']
    passed = ['python3 -I -c "import json"',
              '"${runtime_link}/bin/python" -I -c \'',
              '"/tmp/venv/bin/python" -I -B -m pywayland.scanner -o out',
              'exec "${TOSHY_PYTHON}" -P -m toshy_gui']
    not_matched = ['exec "${TOSHY_PYTHON}" "${HOME}/.config/toshy/toshy_tray.py"',
                   'exec "${TOSHY_PYTHON}" -u "${TOSHY_PROGRAM_FOLDER}/polo-dbus-service/${FILE_NAME}.py"']
    for line_text in caught:
        match_obj = PYTHON_RUN_RGX.search(line_text)
        assert match_obj, line_text
        assert not re.search('[IP]', match_obj.group('opts')), line_text
    for line_text in passed:
        match_obj = PYTHON_RUN_RGX.search(line_text)
        assert match_obj and re.search('[IP]', match_obj.group('opts')), line_text
    for line_text in not_matched:
        assert not PYTHON_RUN_RGX.search(line_text), line_text
    return True


def main() -> int:
    test_fns = [
        test_module_launchers_found,
        test_module_launchers_ignore_start_folder,
        test_fence_python_start_leaves_start_folder,
        test_fence_pattern_sees_launch_forms,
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
