#!/usr/bin/env python3
"""
tests/shipped_paths.py

One place for the tests to find Toshy's files. "Shipped" is what the installer copies to the
user's machine: 'toshy_common', 'toshy_gui', 'scripts', 'assets', 'default-toshy-config', the
D-Bus services and the rest. SHIPPED_DIR below says where the repository keeps it; when it moves,
that line is the one to change.

A test file starts with these two lines, and then runs under pytest and as a plain script from
any folder:

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tests.shipped_paths import SHIPPED_DIR     # noqa: E402

The import also puts the two folders Toshy's modules are imported from on sys.path (the
repository for 'setup_toshy', 'toshy_installer' and 'tests', and SHIPPED_DIR for 'toshy_common'
and 'toshy_gui'). A child script held in a string gets IMPORT_DIRS from its test.

  In the repository:
    os.path.join(SHIPPED_DIR, 'scripts', ...)   a shipped file
    os.path.join(REPO_DIR, 'setup_toshy.py')    a file that is not shipped: the installer,
                                                'scripts/bootstrap.sh', 'nix', 'vendors', 'dev'
    short_name(path), file_named(name)          how messages and tables here call a file
    shipped_dir_in(checkout)                    SHIPPED_DIR in a test's own stand-in checkout
    make_shipped_dir(checkout)                  the same, created, with what the copy step names

  In a stand-in install, where 'config_dir' is a test's own '.config/toshy':
    program_dir(config_dir)                     where Toshy's own files go
    make_program_dir(config_dir)                the same, created, with its 'scripts' folder
    the address '.config/toshy/scripts/...'     stays valid: units, desktop entries and older
                                                instructions use it

'tests/test_shipped_paths.py' looks for test files that spell these paths themselves.
"""
__version__ = '20261226'

import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TESTS_DIR)
SHIPPED_DIR = os.path.join(REPO_DIR, 'app')
# What the installer copies to the user's machine, by its name in SHIPPED_DIR. A new name there
# fails 'tests/test_installer_parts.py' until it is added here.
SHIPPED_NAMES = {
    'assets', 'cinnamon-extension', 'config-folder-README', 'cosmic-dbus-service',
    'default-toshy-config', 'desktop-files', 'kwin-dbus-service', 'kwin-script',
    'polo-dbus-service', 'polo-provider', 'remotekeys', 'scripts',
    'systemd-user-service-units', 'toshy_common', 'toshy_gui', 'toshy_tray.py', 'wlroots-dbus-service',
}

IMPORT_DIRS = list(dict.fromkeys([SHIPPED_DIR, REPO_DIR]))

for _folder in reversed(IMPORT_DIRS):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

from toshy_common import toshy_folders      # noqa: E402


def short_name(path: 'str') -> 'str':
    """A file of the repository by its name inside SHIPPED_DIR ('scripts/tshysvc-config'), or
    inside REPO_DIR when it is not shipped ('nix/toshy-runtime.nix'). 'path' is absolute."""
    path = os.path.abspath(path)
    inside_shipped = os.path.commonpath([path, SHIPPED_DIR]) == SHIPPED_DIR
    return os.path.relpath(path, SHIPPED_DIR if inside_shipped else REPO_DIR)


def file_named(name: 'str') -> 'str':
    """The absolute path of the file or folder that short_name() calls 'name'."""
    shipped_path = os.path.join(SHIPPED_DIR, name)
    return shipped_path if os.path.lexists(shipped_path) else os.path.join(REPO_DIR, name)


def shipped_dir_in(checkout: 'str | os.PathLike') -> 'str':
    """Where a stand-in for the repository in the folder 'checkout' keeps the shipped files."""
    return os.path.normpath(os.path.join(checkout, os.path.relpath(SHIPPED_DIR, REPO_DIR)))


def make_shipped_dir(checkout: 'str | os.PathLike') -> 'str':
    """Create shipped_dir_in(checkout) and the files that the installer's copy step asks for by name,
    but no default config, and return it."""
    folder = shipped_dir_in(checkout)
    for file_path in (os.path.join(folder, 'config-folder-README'), os.path.join(folder, 'scripts', 'tshysvc-config'),
                      os.path.join(checkout, 'scripts', 'bootstrap.sh')):
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'w', encoding='utf-8') as stand_in_file:
            stand_in_file.write(f"stand-in for '{os.path.basename(file_path)}'\n")
    return folder


def program_dir(config_dir: 'str | os.PathLike') -> 'str':
    """Where Toshy's own files go in an install whose config folder is 'config_dir'."""
    return toshy_folders.program_folder(os.fspath(config_dir))


def make_program_dir(config_dir: 'str | os.PathLike') -> 'str':
    """Create program_dir(config_dir) with an empty 'scripts' folder, and return it. When it is
    not the config folder itself, 'scripts' in the config folder is a link to that folder."""
    folder = program_dir(config_dir)
    scripts_dir = os.path.join(folder, 'scripts')
    os.makedirs(scripts_dir, exist_ok=True)
    fixed_address = os.path.join(os.fspath(config_dir), 'scripts')
    if not os.path.lexists(fixed_address):
        os.symlink(os.path.relpath(scripts_dir, os.fspath(config_dir)), fixed_address)
    return folder


# End of file #
