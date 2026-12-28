#!/usr/bin/env python3
"""
tests/test_toshy_folders.py

Toshy's config folder and program folder have one definition for the shell scripts
('scripts/toshy-runtime-env.sh') and one for the Python code ('toshy_common/toshy_folders.py').
Checks that the two agree, that the setup scripts which cannot load the shell one agree with it,
that the shell one is there when Toshy's Python is not, and that no other file spells the
folders by hand.
"""
__version__ = '20261226'

import os
import re
import sys
import shutil
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, file_named, short_name     # noqa: E402
from tests.runtime_env_standins import RUNTIME_ENV_PATH, folder_lines
from toshy_common.toshy_folders import config_folder, program_folder

# They set TOSHY_PROGRAM_FOLDER themselves, as they do not need Toshy's Python.
SETUP_SCRIPTS = ('scripts/bin/toshy-systemd-setup.sh', 'scripts/bin/toshy-systemd-setup-debug.sh',
                 'scripts/toshy-desktopapps-setup.sh', 'scripts/bin/toshy-reinstall.sh',
                 'scripts/bin/toshy-remote-keys.sh')

# The files that name a folder by hand on one line each, and why.
NAMED_BY_HAND = {
    'scripts/toshy-runtime-env.sh',         # the definition for shell
    'toshy_common/toshy_folders.py',        # the definition for Python
    *SETUP_SCRIPTS,                         # compared with the definition below
    'scripts/bootstrap.sh',                 # runs by itself, before Toshy is there
    'scripts/toshy-env-dump.sh',            # looks for the path in other programs' command lines
    'setup_toshy.py',                       # the same, to stop the services
    'scripts/toshy-stop-earlier.sh',        # the same
    'scripts/toshy-start-notice.py',        # these two also work without 'toshy_common'
    'scripts/toshy-start-splash.py',
}

# Nor folders with a name that starts with a dot
NOT_SEARCHED = {'dev', 'docs', 'nix', 'tests', 'vendors', '__pycache__'}

# In shell scripts, units and desktop entries '.config/toshy/app/scripts/' is allowed: the units, the
# commands and the 'source' lines have to name it.
SHELL_RGX = re.compile(r"\.config/toshy(?![\w-])(?!/app/scripts/)")
# In Python only what builds a path: not a message that shows '~/.config/toshy' to the user.
PYTHON_RGX = re.compile(r"""['"]\.config['"]\s*[,/]\s*['"]toshy['"]|['"]/?\.config/toshy(?![\w-])|"""
                        r"""expanduser\([^)]*\.config/toshy(?![\w-])|\}/\.config/toshy(?![\w-])""")


def _bash(script_text, home):
    result = subprocess.run([shutil.which('bash'), '-c', script_text], env={'HOME': home, 'PATH': '/usr/bin:/bin'},
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    return result.returncode, result.stdout.splitlines()


SHOW_FOLDERS = 'printf "%s\\n" "$TOSHY_CONFIG_FOLDER" "$TOSHY_PROGRAM_FOLDER"\n'


def test_shell_and_python_name_the_same_folders(tmp_path):
    home = str(tmp_path / 'home of a tester')
    config_path = config_folder(home)
    expected = [config_path, program_folder(config_path)]
    assert _bash(folder_lines() + SHOW_FOLDERS, home) == (0, expected)
    # No Python runtime in this home: the file fails, and the folders are set all the same.
    assert _bash(f"source '{RUNTIME_ENV_PATH}' 2>/dev/null && exit 9\n" + SHOW_FOLDERS, home) == (0, expected)
    for script in SETUP_SCRIPTS:
        with open(file_named(script), encoding='utf-8') as script_file:
            own_lines = re.findall(r'^TOSHY_(?:CONFIG|PROGRAM)_FOLDER=.*\n', script_file.read(), re.M)
        names = [line.partition('=')[0] for line in own_lines]
        assert names in (['TOSHY_PROGRAM_FOLDER'], ['TOSHY_CONFIG_FOLDER', 'TOSHY_PROGRAM_FOLDER']), (script, names)
        printed = ''.join(f'echo "${name}"\n' for name in names)
        assert _bash(''.join(own_lines) + printed, home) == (0, expected[-len(names):]), script


def _searched_files():
    for folder, subfolders, names in os.walk(REPO_DIR):
        subfolders[:] = [name for name in subfolders if name not in NOT_SEARCHED and not name.startswith('.')]
        for name in names:
            if name.endswith(('.py', '.sh', '.service', '.desktop')) or name.startswith('tshysvc-'):
                yield os.path.join(folder, name)


def test_no_other_file_names_the_folders_by_hand():
    found = []
    for path in _searched_files():
        rgx = PYTHON_RGX if path.endswith('.py') else SHELL_RGX
        with open(path, encoding='utf-8') as source_file:
            found += [(short_name(path), number, line.strip())
                      for number, line in enumerate(source_file, 1)
                      if not line.lstrip().startswith('#') and rgx.search(line)]
    by_hand = [f"{path}:{number}: {line}" for path, number, line in found if path not in NAMED_BY_HAND]
    assert not by_hand, (
        "These lines spell Toshy's folder by hand. Use TOSHY_CONFIG_FOLDER or TOSHY_PROGRAM_FOLDER from "
        "'scripts/toshy-runtime-env.sh' in a shell script, and config_folder() or program_folder() from "
        "'toshy_common/toshy_folders.py' in Python:\n" + '\n'.join(by_hand))
    # One line in each listed file, so that a second one, or a stale entry here, is noticed too
    assert sorted(path for path, _number, _line in found) == sorted(NAMED_BY_HAND), found


# End of file #
