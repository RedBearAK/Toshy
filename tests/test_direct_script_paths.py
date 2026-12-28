#!/usr/bin/env python3
"""
tests/test_direct_script_paths.py

Toshy's scripts are in '~/.config/toshy/app/scripts'. The link '~/.config/toshy/scripts' to that
folder is there only for launchers that users made themselves; nothing of Toshy's own may need it.

- No file that Toshy ships, no document and no installer file names the link's address, except for
  the lines that make the link or say what it is for.
- An install of this checkout from which the link was deleted: every terminal command, every path
  in the systemd units and the login entries leads to a file, and two commands run.
"""
__version__ = '20261228'

import os
import re
import sys
import subprocess

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.shipped_paths import REPO_DIR, short_name                    # noqa: E402
from tests.test_login_entries_after_copy import _Update, installer      # noqa: E402

SEARCHED = ('app', 'dev', 'docs', 'nix', 'scripts', 'toshy_installer', 'setup_toshy.py', 'README.md')

# The config folder, written out or by the names that the scripts and the installer have for it,
# with 'scripts' right after it
LINK_RGX = re.compile(
    r"""(?:\.config/+toshy"""
    r"""|\.config['"]\s*[,/]\s*['"]toshy"""
    r"""|\bTOSHY_CONFIG_FOLDER\}?"""
    r"""|\bcnfg\.toshy_dir_path\}?"""
    r"""|\bconfig_folder(?:_path\b|\([^()]*\))\}?)"""
    r"""['"]?\s*[,/]*\s*['"]?/*scripts(?![\w-])""")

# (file, line): why it names the link
ALLOWED = {
    ('setup_toshy.py', "scripts_link_path = os.path.join(cnfg.toshy_dir_path, 'scripts')"):
        "the backup keeps the link as a link",
}


def _searched_files():
    for name in SEARCHED:
        path = os.path.join(REPO_DIR, name)
        assert os.path.exists(path), path
        if os.path.isfile(path):
            yield path
        for folder, subfolders, names in os.walk(path):
            subfolders[:] = [subfolder for subfolder in subfolders if subfolder != '__pycache__']
            yield from (os.path.join(folder, file_name) for file_name in names)


def test_nothing_of_toshys_own_names_the_link():
    found = set()
    scanned = 0
    for path in _searched_files():
        with open(path, encoding='utf-8', errors='replace') as file:
            found.update((short_name(path), line.strip()) for line in file if LINK_RGX.search(line))
        scanned += 1
    assert scanned > 300, scanned
    by_link = sorted(found - set(ALLOWED))
    assert not by_link, (
        "These lines go through the link '~/.config/toshy/scripts', which is only for users' own launchers. "
        "Use '~/.config/toshy/app/scripts':\n" + '\n'.join(f'{name}: {line}' for name, line in by_link))
    assert not set(ALLOWED) - found, f'no longer needed in ALLOWED: {sorted(set(ALLOWED) - found)}'


@pytest.mark.parametrize('line, names_link', [
    ('source "$HOME/.config/toshy/scripts/toshy-runtime-env.sh" || exit 1', True),
    ('ExecStart=%h/.config/toshy/scripts/tshysvc-config', True),
    ('# Exec=/bin/sh -c "~/.config/toshy/scripts/toshy-login-kickstart.sh"', True),
    ('TOSHY_BIN="${HOME}/.config/toshy/scripts"', True),
    ('"${TOSHY_CONFIG_FOLDER}/scripts/toshy-env-dump.sh"', True),
    ('"$TOSHY_CONFIG_FOLDER"/scripts/tshysvc-sessmon', True),
    ("os.path.join(home_dir, '.config', 'toshy', 'scripts', 'bin')", True),
    ("home / '.config' / 'toshy' / 'scripts'", True),
    ("os.path.join(config_folder(), 'scripts')", True),
    ("path = f'{cnfg.toshy_dir_path}/scripts/bin'", True),
    ('source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1', False),
    ('"${TOSHY_PROGRAM_FOLDER}/scripts/toshy_versions.py"', False),
    ("os.path.join(program_folder(cnfg.toshy_dir_path), 'scripts', 'bin')", False),
    ("os.path.join(home_dir, '.local', 'share', 'kwin', 'scripts')", False),
    ('~/.config/toshy/scripts-of-mine/start.sh', False),
    ('# Repo location: toshy/app/scripts/toshy-app-start.sh', False),
])
def test_the_search_sees_each_form(line, names_link):
    assert bool(LINK_RGX.search(line)) == names_link


def _run(cmd_lst, home, **more_env):
    """Run a command of the scratch install with nothing of this session in its environment"""
    env = {'HOME': home, 'USER': 'toshytester', 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', **more_env}
    return subprocess.run(cmd_lst, env=env, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=60)


def test_an_install_works_without_the_link():
    with _Update(config_entry_wanted=True) as update:
        installer.this_file_dir = REPO_DIR
        assert update.run('install') == 'next step', update.output.getvalue()
        home, toshy_dir = update.home, update.toshy_dir
        assert ' ' in home      # none of this may split it
        os.unlink(os.path.join(toshy_dir, 'scripts'))
        scripts_dir = os.path.join(toshy_dir, 'app', 'scripts')

        # The terminal commands. 'good': the shell's startup files are left alone.
        result = _run([os.path.join(scripts_dir, 'toshy-bincommands-setup.sh')], home,
                      TOSHY_INSTALLER_PATH_STATE='good')
        assert result.returncode == 0, result.stdout
        local_bin = os.path.join(home, '.local', 'bin')
        commands = sorted(os.listdir(local_bin))
        assert len(commands) >= 39 and {'toshy-config-start', 'toshy-tray', 'toshy-debug'} <= set(commands), commands
        assert [name for name in commands if not os.access(os.path.join(local_bin, name), os.X_OK)] == []

        # The units and the login entries, comments left out
        units_dir = os.path.join(toshy_dir, 'app', 'systemd-user-service-units')
        text_files = [os.path.join(units_dir, name) for name in sorted(os.listdir(units_dir))
                      if name.endswith(('.service', '.conf'))]
        text_files += [os.path.join(update.autostart, name) for name in sorted(os.listdir(update.autostart))]
        programs = {}
        for path in text_files:
            with open(path, encoding='utf-8') as file:
                lines = [line for line in file if re.match(r'(?:Exec\w*|TryExec)=', line)]
            programs[os.path.basename(path)] = re.findall(
                r'(?:%h|~|\$HOME)/(\.config/toshy/[\w./-]+|\.local/bin/[\w./-]+)', ''.join(lines))
        services = [name for name in programs if name.endswith('.service')]
        assert len(services) >= 9 and all(programs[name] for name in services), programs
        assert programs['Toshy_Systemd_Service_Kickstart.desktop'], programs
        assert programs['Toshy_Config_Autostart.desktop'], programs
        missing = [(name, program) for name, found in programs.items() for program in found
                   if not os.access(os.path.join(home, program), os.X_OK)]
        assert missing == []

        # Two commands that only read, through their 'source' line and the runtime it finds
        python_path = os.path.join(toshy_dir, '.venv', 'bin', 'python')
        os.makedirs(os.path.dirname(python_path), exist_ok=True)
        with open(python_path, 'w', encoding='utf-8') as file:
            file.write(f'#!/bin/sh\nexec \'{sys.executable}\' "$@"\n')
        os.chmod(python_path, 0o755)
        for name, pattern in (('toshy-machine-id', r'^\(ID\) '), ('toshy-versions', r'^ *Versions Script ')):
            result = _run([os.path.join(local_bin, name)], home, PYTHONDONTWRITEBYTECODE='1')
            assert result.returncode == 0, (name, result.stdout)
            assert re.search(pattern, result.stdout, re.MULTILINE), (name, result.stdout)
            assert 'No such file' not in result.stdout, (name, result.stdout)
        assert not os.path.lexists(os.path.join(toshy_dir, 'scripts'))      # nothing made it again


# End of file #
