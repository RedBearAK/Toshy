#!/usr/bin/env python3
__version__ = '20261225'                        # CLI option "--version" will print this out.

import os
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'     # prevent this script from creating cache files
import re
import grp
import pwd
import sys
import copy
import errno
import glob
import json
import atexit
import random
import stat
import shlex
import shutil
import signal
import string
import hashlib
import importlib.util
import zipfile
import argparse
import builtins
import datetime
import platform
import tempfile
import textwrap
import subprocess
import selectors
import time

from subprocess import DEVNULL, PIPE

# Type hints are about to become a problem due to issues between <3.9 and >3.15 Python releases.
# So we will have to remove many or most of them to retain 3.8-3.15+ compatibility.
# from typing import Dict, List, Tuple, Optional

# local imports
from toshy_common.stdio_fence import harden_stdio
harden_stdio()      # first, before any output: no message can raise UnicodeEncodeError
from toshy_common import logger
from toshy_common import dialog_helper
from toshy_common import gnome_ext_install
from toshy_common import cosmic_xkb_config
from toshy_common import desktop_session_startup
from toshy_common.env_context import (EnvironmentContext, detect_environment, detect_own_session,
                                        is_gamescope_env, window_mgr_identified)
from toshy_common.logger import debug, error, warn, info

logger.FLUSH = True

# Save the original print function
original_print = builtins.print

# Override the print function
def print(*args, **kwargs):
    # Set flush to True, to force logging to be in correct order.
    # Some terminals do weird buffering, causing out-of-order logs.
    kwargs['flush'] = True
    original_print(*args, **kwargs)  # Call the original print

# Replace the built-in print with our custom print (where flush is always True)
builtins.print = print


def is_script_running_as_root():
    """Utility function to catch the user running the entire script as superuser/root,
        which is undesirable since it is so user-oriented in nature. A simple check of
        EUID == 0 does not cover non-sudo setups well."""

    # Check environment indicators first (most reliable)
    env_indicators = [
        # Direct privilege elevation indicators
        'SUDO_USER' in os.environ,
        'DOAS_USER' in os.environ,

        # Root user indicators
        os.environ.get('USER')      == 'root',
        os.environ.get('LOGNAME')   == 'root',
        os.environ.get('HOME')      == '/root',
    ]

    if any(env_indicators):
        return True

    # Fall back to UID checks if environment doesn't indicate elevation
    return os.geteuid() == 0 or os.getuid() == 0


if is_script_running_as_root():
    print()
    error("This setup script should not be run as root/superuser. Exiting.\n")
    sys.exit(1)


def signal_handler(sig, frame):
    """Handle signals like Ctrl+C"""
    if sig in (signal.SIGINT, signal.SIGQUIT):
        # Perform any cleanup code here before exiting
        # traceback.print_stack(frame)
        print('\n')
        debug(f'SIGINT or SIGQUIT received. Exiting.\n')
        sys.exit(1)
    if sig == signal.SIGTERM:
        # Exit through sys.exit() so the atexit cleanup runs (it removes a private temporary
        # folder, see decide_installer_tmp_dir()). The handling of SIGHUP, SIGUSR1 and
        # SIGUSR2 is not changed here.
        sys.exit(1)


if platform.system() != 'Linux':
    error(f'Toshy is only meant to run on Linux. Detected: {platform.system()}. Exiting.')
    sys.exit(1)

signal.signal(signal.SIGINT,    signal_handler)
signal.signal(signal.SIGQUIT,   signal_handler)
signal.signal(signal.SIGTERM,   signal_handler)
signal.signal(signal.SIGHUP,    signal_handler)
signal.signal(signal.SIGUSR1,   signal_handler)
signal.signal(signal.SIGUSR2,   signal_handler)

original_PATH_str       = os.getenv('PATH')
if original_PATH_str is None:
    print()
    error(f"ERROR: PATH variable is not set. This is abnormal. Exiting.")
    print()
    sys.exit(1)


# TODO: Integrate this into the rest of the setup script?
def get_linux_app_dirs(app_name):
    # Default XDG directories
    def_xdg_data_home       = os.path.join(os.environ['HOME'], '.local', 'share')
    def_xdg_config_home     = os.path.join(os.environ['HOME'], '.config')
    def_xdg_cache_home      = os.path.join(os.environ['HOME'], '.cache')
    def_xdg_state_home      = os.path.join(os.environ['HOME'], '.local', 'state')

    # Actual XDG directories on system
    xdg_data_home           = os.environ.get('XDG_DATA_HOME',   def_xdg_data_home)
    xdg_config_home         = os.environ.get('XDG_CONFIG_HOME', def_xdg_config_home)
    xdg_cache_home          = os.environ.get('XDG_CACHE_HOME',  def_xdg_cache_home)
    xdg_state_home          = os.environ.get('XDG_STATE_HOME',  def_xdg_state_home)

    app_dirs = {
        'data_dir':         os.path.join(xdg_data_home,     app_name),
        'config_dir':       os.path.join(xdg_config_home,   app_name),
        'cache_dir':        os.path.join(xdg_cache_home,    app_name),
        'log_dir':          os.path.join(xdg_state_home,    app_name)
    }

    return app_dirs

# Example usage
app_name = 'toshy'
app_dirs = get_linux_app_dirs(app_name)
# print(app_dirs)


home_dir                = os.path.expanduser('~')

# This was being defined several times in different functions, for some reason. Moved to global.
autostart_dir_path      = os.path.join(home_dir, '.config', 'autostart')

trash_dir               = os.path.join(home_dir, '.local', 'share', 'Trash')
this_file_path          = os.path.realpath(__file__)
this_file_dir           = os.path.dirname(this_file_path)
this_file_name          = os.path.basename(__file__)
if trash_dir in this_file_path or '/trash/' in this_file_path.lower():
    print()
    error(f"Path to this file:\n\t{this_file_path}")
    error(f"You probably did not intend to run this from the TRASH. See path. Exiting.")
    print()
    sys.exit(1)

home_local_bin          = os.path.join(home_dir, '.local', 'bin')

# Where the per-user temporary folder is made when XDG_RUNTIME_DIR cannot be used, and
# the system folders a private fallback folder may be made in (after TMPDIR, if absolute;
# never the current folder). See installer_tmp_dir(). Module constants so the tests can
# point them elsewhere.
shared_tmp_root         = '/tmp'
fallback_tmp_parents    = ['/tmp', '/var/tmp']
reboot_marker_name      = 'toshy_installer_says_reboot'

# The keymapper's devices, module constants so the tests can point them at scratch files.
uinput_dev_path         = '/dev/uinput'
input_dev_dir           = '/dev/input'

# The Nix store, which holds every runtime the Home Manager module links, and the file in a
# runtime that names the Toshy revision it was built from ('sourceRevisionFile' in
# 'nix/toshy-runtime.nix'). Module constants so the tests can point them elsewhere.
nix_store_dir           = '/nix/store'
runtime_revision_relpath = os.path.join('share', 'toshy', 'source-revision')
# The longest wait for 'git rev-parse' on this folder, in seconds.
tree_revision_timeout_s = 10

# set a standard path for duration of script run, to avoid issues with user customized paths
os.environ['PATH']      = '/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin'

# NixOS keeps essentially nothing in the FHS locations above ('/usr/bin' has
# only 'env'); the real system binaries (bash, pgrep, etc.) live in the
# system profile. Append the Nix-style locations when they exist, so child
# processes and 'env'-based shebang lookups keep working under the
# sanitized PATH. Appending (not prepending) preserves the existing
# resolution order everywhere else.
for _nix_style_bin_dir in ['/run/wrappers/bin', '/run/current-system/sw/bin']:
    if os.path.isdir(_nix_style_bin_dir):
        os.environ['PATH'] += f':{_nix_style_bin_dir}'

# Also retain any Nix store entries from the original PATH: the Toshy Nix
# runtime wrapper prefixes tool locations there (procps, glib, zenity,
# etc.), which the sanitized PATH would otherwise discard. Store paths are
# root-owned and immutable, and these are appended, so retaining them
# cannot reintroduce the user-writable shadowing this sanitization
# prevents.
if original_PATH_str:
    for _orig_path_entry in original_PATH_str.split(':'):
        if _orig_path_entry.startswith('/nix/store/'):
            os.environ['PATH'] += f':{_orig_path_entry}'

# deactivate Python virtual environment, if one is active, to avoid issues with sys.executable
if sys.prefix != sys.base_prefix:
    os.environ["VIRTUAL_ENV"] = ""
    sys.path = [p for p in sys.path if not p.startswith(sys.prefix)]
    sys.prefix = sys.base_prefix


def path_has_folder(path_str: str, folder: str) -> bool:
    """True when 'folder' is one whole entry of the PATH-style 'path_str' (a trailing slash on
    the entry is allowed): '~/.local/bin-old' is not '~/.local/bin'."""
    return folder in [path_entry.rstrip('/') for path_entry in path_str.split(':')]


home_local_bin_in_path = None
if path_has_folder(original_PATH_str, home_local_bin):
    home_local_bin_in_path = True
else:
    debug("Home user local bin not part of PATH string.")
# install_bin_commands() passes the answer to the bincommands script in its environment

# system Python version
py_ver_mjr, py_ver_mnr  = sys.version_info[:2]
py_interp_ver_tup       = (py_ver_mjr, py_ver_mnr)
py_pkg_ver_str          = f'{py_ver_mjr}{py_ver_mnr}'


class InstallerSettings:
    """Set up variables for necessary information to be used by all functions"""

    def __init__(self) -> None:
        sep_reps                    = 80
        self.sep_char               = '='
        self.separator              = self.sep_char * sep_reps

        self.valid_KDE_vers         = ['6', '5', '4', '3']

        self.systemctl_present      = shutil.which('systemctl') is not None
        self.init_system            = None

        self.pkgs_for_distro: 'list[str] | None'    = None

        self.priv_elev_cmd          = None
        self.first_priv_elev_done   = False     # For secondary password prompts after timeouts
        self.qdbus_cmd              = self.find_qdbus_command()

        # current stable Python release version (TODO: update when needed):
        # 3.11 Release Date: Oct. 24, 2022
        self.curr_py_rel_ver_mjr    = 3
        self.curr_py_rel_ver_mnr    = 11
        self.curr_py_rel_ver_tup    = (self.curr_py_rel_ver_mjr, self.curr_py_rel_ver_mnr)
        self.curr_py_rel_ver_str    = f'{self.curr_py_rel_ver_mjr}.{self.curr_py_rel_ver_mnr}'

        self.py_interp_ver_str      = f'{py_ver_mjr}.{py_ver_mnr}'
        self.py_interp_path         = shutil.which('python3')

        self.toshy_dir_path         = os.path.join(home_dir, '.config', 'toshy')
        self.db_file_name           = 'toshy_user_preferences.sqlite'
        self.db_file_path           = os.path.join(self.toshy_dir_path, self.db_file_name)
        self.backup_succeeded       = None
        self.config_backup_dir_path: 'str | None' = None    # this run's backup folder, if made
        self.db_copy_made_this_run  = False     # backup_toshy_config() copied the db this run
        self.existing_cfg_data      = None
        self.existing_cfg_slices    = None
        # The existing config file as a symbolic link, if it was one (backup_toshy_config()):
        # its target, and 'read', 'dangling' or 'unread'. carried_cfg_names: the names of the
        # customizations written into the new config (install_toshy_files()).
        self.linked_cfg_target      = None
        self.linked_cfg_state       = None
        self.carried_cfg_names      = None
        # The command that is running and the options the user gave it, for advice that
        # tells the user to run a command again (set in main()).
        self.command_name           = None
        self.given_options          = []
        self.venv_path              = os.path.join(self.toshy_dir_path, '.venv')
        # This was changed to a property method that re-evaluates on each access:
        # self.venv_cmd_lst           = [self.py_interp_path, '-m', 'venv', self.venv_path]

        self.keymapper_tmp_path     = os.path.join(this_file_dir, 'keymapper-temp')

        self.keymapper_branch       = 'main'        # new branch when switched to 'xwaykeyz'
        self.keymapper_dev_branch   = 'dev_beta'    # branch to test new keymapper features
        self.keymapper_cust_branch  = None          # Ref (branch/tag/commit) from CLI flag arg

        self.keymapper_url          = 'https://github.com/RedBearAK/xwaykeyz.git'

        self.input_group            = 'input'
        self.user_name              = pwd.getpwuid(os.getuid()).pw_name

        self.autostart_tray_icon    = True
        self.unprivileged_user      = False
        self.admin_capable_answer   = None      # 'y'/'n' from CLI latch or early question

        self.prep_only              = None
        self.nix_install            = None      # "nix-install" command (Nix on a non-NixOS distro)
        # "--allow-revision-mismatch" of "nix-install" and "install-user-files", and the line
        # for the closing message when that option let a mismatch through
        self.allow_revision_mismatch    = None
        self.revision_mismatch_note     = None

        # option flags for the "install" command:
        self.override_distro        = None      # will be a string if not None
        self.barebones_config       = None
        self.barebones_replace_ok   = None      # "YES" to replacing a non-barebones config, given early

        self.skip_native            = None
        self.skip_update_check      = None

        self.fancy_pants            = None
        self.no_dbus_python         = None
        self.use_dev_keymapper      = None

        self.app_switcher           = None      # Install/upgrade Application Switcher KWin script

        # Install the root-owned Polo window information helper (MATE on Polo, asked up front).
        # None: not asked (not relevant, or no admin rights), True: user agreed, False: user declined.
        self.polo_window_info_wanted = None
        self.polo_helper_ready      = None      # True once the helper and its autostart entry are in place
        self.polo_entries_reconciled = False    # True once this command set the user's Polo entries
        self.polo_relogin_needed    = None      # True when the helper starts only at the next login

        # Take the Compose key off Right Ctrl in COSMIC's keyboard settings (asked up front).
        # None: ask, True/False: pre-answered on the command line ('--remove-cosmic-compose-key').
        self.cosmic_compose_removal_wanted = None

        self.tweak_applied          = None
        self.remind_extensions      = None
        self.enabled_gnome_exts     = None
        self.skip_gnome_exts        = None      # '--skip-gnome-extensions': do not ask GNOME Shell to install any
        self.gnome_wc_ext_active    = None      # True once GNOME Shell reported a window context extension running
        self.dwt_quirk_installed    = None      # True when this run installed the quirk
        self.should_reboot          = None
        # Why a reboot (or a new login) is due, words of reboot_reason_lines in the order they
        # came up. Set through add_reboot_reason(), which also sets should_reboot.
        self.reboot_reasons         = []
        # Shell files the bincommands script named in "Needs a look:" lines (exit status 3)
        self.rc_files_to_check      = []

        self.reboot_ascii_art       = textwrap.dedent("""
            ██████      ███████     ██████       ██████       ██████      ████████     ██ 
            ██   ██     ██          ██   ██     ██    ██     ██    ██        ██        ██ 
            ██████      █████       ██████      ██    ██     ██    ██        ██        ██ 
            ██   ██     ██          ██   ██     ██    ██     ██    ██        ██           
            ██   ██     ███████     ██████       ██████       ██████         ██        ██ 
            """)

    @property
    def venv_cmd_lst(self):
        # Originally a class instance attribute variable:
        # self.venv_cmd_lst           = [self.py_interp_path, '-m', 'venv', self.venv_path]
        # Needs to re-evaluate itself when accessed, in case Python interpreter path changed:

        is_AerynOS_based     = env_ctx.DISTRO_ID in distro_groups_map['aerynos-based']

        # Absolute paths: the command runs from '/' (see setup_python_vir_env()).
        py_interp_path = self.py_interp_path
        if py_interp_path:
            py_interp_path = os.path.abspath(py_interp_path)
        venv_path = os.path.abspath(self.venv_path)

        # Add '--copies' flag to avoid using symlinks to system Python interpreter, and
        # hopefully prevent Toshy from breaking when user does a dist-upgrade.
        # (Didn't work for that purpose, but still a good idea for other reasons.)

        if is_AerynOS_based:
            # Use 'virtualenv' on AerynOS (formerly Serpent OS) because 'ensurepip' missing,
            # which is a dependency for the 'venv' module.
            return [py_interp_path, '-m', 'virtualenv', '--copies', venv_path]

        return [py_interp_path, '-m', 'venv', '--copies', venv_path]

    # @property
    # def keymapper_clone_cmd(self):
    #     # Originally a class instance attribute variable:
    #     # self.keymapper_clone_cmd    = f'git clone -b {self.keymapper_branch} {self.keymapper_url}'

    #     if self.use_dev_keymapper:
    #         if self.keymapper_cust_branch:
    #             _km_branch = self.keymapper_cust_branch
    #         else:
    #             _km_branch = self.keymapper_dev_branch
    #     else:
    #         _km_branch = self.keymapper_branch

    #     _clone_cmd = f'git clone -b {_km_branch} {self.keymapper_url}'
    #     print(f"Keymapper clone command:\n  {_clone_cmd}")
    #     return _clone_cmd

    def detect_elevation_command(self):
        """Detect the appropriate privilege elevation command"""
        # Order of preference for elevation commands
        known_privilege_elevation_cmds = ["sudo", "doas", "run0", "sudo-rs"]
        print()
        print(f"Checking for the following commands:\n  {known_privilege_elevation_cmds}")

        for cmd in known_privilege_elevation_cmds:
            if shutil.which(cmd):
                cnfg.priv_elev_cmd = cmd
                print(f"Using the '{cmd}' command for privilege elevation (if needed).")
                return

        # If no elevation command found
        error("No known privilege elevation command found. Cannot continue.")
        safe_shutdown(1)

    def find_qdbus_command(self):
        # List of qdbus command names by preference
        commands = ['qdbus6', 'qdbus-qt6', 'qdbus-qt5', 'qdbus']
        for command in commands:
            if shutil.which(command):
                return command

        # Fallback to 'qdbus' if none of the preferred options are found
        return 'qdbus'


def safe_shutdown(exit_code: int):
    """do some stuff on the way out"""
    # good place to do some file cleanup?

    # Only sudo has a standard way to invalidate tickets
    if cnfg.priv_elev_cmd in ['sudo', 'sudo-rs']:
        # invalidate the sudo ticket, don't leave system in "superuser" state
        subprocess.run([cnfg.priv_elev_cmd, '-k'])
    print()                         # avoid crowding the prompt on exit
    sys.exit(exit_code)


def command_is_missing(cmd_lst, env=None):
    """True when the program that 'cmd_lst' starts cannot be found: a path (every call site
    gives an absolute one) that does not exist, or a bare name that is not on the PATH the
    call uses. A FileNotFoundError for any other reason (a missing 'cwd', a script whose '#!'
    interpreter is missing) is not this case."""
    program = cmd_lst[0]
    if os.sep in program:
        return not os.path.exists(program)
    search_path = (env if env is not None else os.environ).get('PATH', os.defpath)
    return shutil.which(program, path=search_path) is None


# Tasks that run_unless_missing() skipped because their command was missing, in order. A
# task's closing line compares the length before and after, so a run that skipped
# something does not end with a success line.
skipped_tasks_lst               = []


def run_unless_missing(call, cmd_lst, task: 'str', **kwargs):
    """Call 'call(cmd_lst, **kwargs)' (subprocess.run, Popen or check_output) exactly as
    given and return what it returns. When the program itself is not installed (or already
    removed), print that 'task' was skipped, naming the command, add 'task' to
    skipped_tasks_lst, and return None instead of raising. Every other error, a non-zero
    exit included, passes through unchanged. Use this for any command that may be absent
    on some supported system."""
    try:
        return call(cmd_lst, **kwargs)
    except FileNotFoundError:
        if not command_is_missing(cmd_lst, env=kwargs.get('env')):
            raise
    print(f"Skipped {task}: command {cmd_lst[0]!a} not found.")
    skipped_tasks_lst.append(task)
    return None


def skipped_tasks_since(skipped_count: 'int'):
    """The tasks skipped since skipped_tasks_lst had 'skipped_count' entries."""
    return skipped_tasks_lst[skipped_count:]


# Limit script to operating on Python 3.6 or later (e.g. CentOS 7, Leap, RHEL 8, etc.)
if py_interp_ver_tup < (3, 6):
    print()
    error(f"Python version is older than 3.6. This is untested and probably will not work.")
    safe_shutdown(1)


def show_reboot_prompt():
    """show the big ASCII reboot prompt"""
    print()
    print()
    print()
    print(cnfg.separator)
    print(cnfg.separator)
    print(cnfg.reboot_ascii_art)
    print(cnfg.separator)
    print(cnfg.separator)


# The detected environment, set by get_environment_info(). Every field is None until
# then, and nothing reads them before that.
env_ctx = EnvironmentContext()


def get_environment_info():
    """Get the necessary info from the environment evaluation module"""
    print(f'\n§  Getting environment information...\n{cnfg.separator}')

    known_init_systems = {
        'systemd':              'Systemd',
        'init':                 'SysVinit',
        'upstart':              'Upstart',
        'openrc':               'OpenRC',
        'runit':                'Runit',
        'dinit':                'Dinit',
        'initng':               'Initng',
    }

    try:
        with open('/proc/1/comm', 'r') as f:
            cnfg.init_system = f.read().strip()
    except (PermissionError, FileNotFoundError, OSError) as init_check_err:
        error(f'ERROR: Problem when checking init system:\n\t{init_check_err}')

    if cnfg.init_system:
        if cnfg.init_system in known_init_systems:
            init_sys_full_name = known_init_systems[cnfg.init_system]
            print(f"The active init system is: '{cnfg.init_system}' ({init_sys_full_name})")
        else:
            print(f"Init system process unknown: '{cnfg.init_system}'")
    else:
        error("ERROR: Init system (process 1) could not be determined. (See above error.)")
    print()   # blank line after init system message

    if cnfg.prep_only and not os.environ.get('XDG_SESSION_DESKTOP'):
        # su-ing to an admin user will show no graphical environment info
        # we don't care what it is, just that it is set to avoid errors in detect_environment()
        os.environ['XDG_SESSION_DESKTOP'] = 'gnome'

    if cnfg.prep_only and not os.environ.get('XDG_SESSION_TYPE'):
        # su-ing to an admin user will show no graphical environment info
        # we don't care what it is, just that it is set to avoid errors in detect_environment()
        os.environ['XDG_SESSION_TYPE'] = 'x11'

    # Every field comes back as a non-empty string, with the distro version already split
    # into major and minor parts, and mapped names and the window manager name lower-cased.
    global env_ctx
    env_ctx = detect_environment()

    if cnfg.override_distro:
        env_ctx = env_ctx.replace(DISTRO_ID=str(cnfg.override_distro).casefold())

    debug('Toshy installer sees this environment:'
        f"\n\t DISTRO_ID        = '{env_ctx.DISTRO_ID}'"
        f"\n\t DISTRO_VER       = '{env_ctx.DISTRO_VER}'"
        f"\n\t VARIANT_ID       = '{env_ctx.VARIANT_ID}'"
        f"\n\t SESSION_TYPE     = '{env_ctx.SESSION_TYPE}'"
        f"\n\t DESKTOP_ENV      = '{env_ctx.DESKTOP_ENV}'"
        f"\n\t DE_MAJ_VER       = '{env_ctx.DE_MAJ_VER}'"
        f"\n\t WINDOW_MGR       = '{env_ctx.WINDOW_MGR}'"
        '', ctx='EV')


def md_wrap(text: str, width: int = 80):
    """
    Process and wrap text as if written in Markdown style, where double newlines signify
    paragraph breaks. Single newlines are treated as a space for better formatting, unless
    they are part of a paragraph break. Text is wrapped to the specified width (characters).

    Text blocks can be indented like the surrounding code. The indenting will be removed.

    Args:
        text (str):     The input text to wrap and print.
        width (int):    The maximum width of the wrapped text, default is 80.
    """
    # Dedent the text to remove any common leading whitespace
    text = textwrap.dedent(text)

    # Detect and store any trailing spaces preceding the final newline
    trailing_spaces = re.findall(r' +\n$', text)
    if trailing_spaces:
        # Extract the spaces from the list (only one element expected)
        trailing_spaces = trailing_spaces[0][:-1]  # Remove the newline character
    else:
        trailing_spaces = ''

    # Replace explicit double newlines with a placeholder to preserve them
    text = text.replace('\n\n', '\uffff')
    # Replace single newlines (which are for code readability) with a space
    text = text.replace('\n', ' ')
    # Convert the placeholders back to double newlines
    text = text.replace('\uffff', '\n\n')

    # Wrap each paragraph separately to maintain intended formatting
    paragraphs = text.split('\n\n')

    # Join the string back together, applying wrap width.
    wrapped_text = '\n\n'.join(textwrap.fill(paragraph, width=width) for paragraph in paragraphs)
    # Clean up space inserted inappropriately beginning of joined string.
    wrapped_text = re.sub(r'^[ ]+', '', wrapped_text)
    # Clean up doubled spaces from a space being left at the end of a line.
    wrapped_text = re.sub(' +', ' ', wrapped_text)

    # Append any trailing spaces that were initially present
    wrapped_text += trailing_spaces

    # Return the wrapped_text string.
    return wrapped_text


def check_term_color_code_support():
    """
    Determine if the terminal supports ANSI color codes.
    :return: True if color is probably supported, False otherwise.
    """
    color_term_checks = [
        bool(os.getenv('LS_COLORS', '')),                    # Most common - set on most Linux/Unix
        "color" in os.getenv('TERM', '').lower(),            # Very common - xterm-256color, etc.
        bool(os.getenv('COLORTERM', '')),                    # Modern terminals
        "256" in os.getenv('TERM', '').lower(),              # 256-color terminals
        os.getenv('TERM', '').lower().startswith("xterm")    # xterm variants
    ]

    return any(color_term_checks)


# Global variable to indicate that terminal supports ANSI color codes
term_supports_color_codes = check_term_color_code_support()


def fancy_str(text, color_name, *, bold=False, color_supported=term_supports_color_codes):
    """
    Return text wrapped in the specified color code.
    :param text: Text to be colorized.
    :param color_name: Natural name of the color.
    :param bold: Boolean to indicate if text should be bold.
    :return: Colorized string if terminal likely supports it, otherwise the original string.
    """
    color_codes = { 'red': '31', 'green': '32', 'yellow': '33', 'blue': '34',
                    'magenta': '35', 'cyan': '36', 'white': '37', 'default': '0'}

    if color_supported and color_name in color_codes:
        bold_code = '1;' if bold else ''
        return f"\033[{bold_code}{color_codes[color_name]}m{text}\033[0m"
    else:
        return text


def call_attn_to_pwd_prompt_if_needed():
    """Utility function to emphasize the admin/superuser password prompt"""

    if cnfg.priv_elev_cmd is None or cnfg.unprivileged_user:
        error("Attention function was called with no elevation command, or unprivileged user.")
        return  # Skip if no elevation command or in unprivileged mode (should never happen)

    if cnfg.priv_elev_cmd in ['sudo', 'doas', 'sudo-rs']:
        try:
            subprocess.run( [cnfg.priv_elev_cmd, '-n', 'true'],
                            stdout=DEVNULL, stderr=DEVNULL, check=True)
            return
        except subprocess.CalledProcessError:
            # Password is needed, show the alert
            pass

    elif cnfg.priv_elev_cmd == 'run0':
        try:
            subprocess.run( [cnfg.priv_elev_cmd, '--no-ask-password', 'true'],
                            stdout=DEVNULL, stderr=DEVNULL, check=True)
            return
        except subprocess.CalledProcessError:
            # Password is needed, show the alert
            pass

    else:
        print()
        error(f"Privilege elevation command '{cnfg.priv_elev_cmd}' is not handled in the\n"
                "      attention function. Please notify the dev to fix this error.\n")
        return

    # For 'doas' AFTER the first elevation, whether a prompt will appear is
    # unknowable: opendoas '-n' fails whenever the rule lacks 'nopass',
    # without consulting the 'persist' timestamp, and the timestamp files in
    # /run/doas are internal implementation detail not worth depending on.
    # The big banner would cry wolf on every elevated command while 'persist'
    # is quietly satisfying them (Alpine, Chimera). Print an honest one-line
    # note instead: emphasis enough for the case where the persist window
    # really has lapsed and a prompt follows.
    if cnfg.priv_elev_cmd == 'doas' and cnfg.first_priv_elev_done:
        print()
        print(fancy_str('  (A "doas" password prompt may appear...)  ', 'blue', bold=True))
        print()
        return

    # Get user attention if there is a password needed (prompt will appear after this)
    main_clr = 'blue'
    alt_clr = 'magenta'
    print()
    print(fancy_str('  -----------------------------------------  ', main_clr, bold=True))
    print(
        fancy_str('  -- ', main_clr, bold=True) +
        fancy_str('   PASSWORD REQUIRED TO CONTINUE   ', alt_clr, bold=True) +
        fancy_str(' --  ', main_clr, bold=True)
    )
    print(fancy_str('  -----------------------------------------  ', main_clr, bold=True))
    print()

    # After native package install, the sudo timestamp may have expired.
    # Block with input() so the user can return at their leisure before
    # the actual sudo prompt appears (which has its own timeout).
    #
    # NOTE: 'doas' never reaches this point (early return above). Its prompt
    # has no timeout anyway (waits indefinitely on readpassphrase), so this
    # Enter-gate would protect nothing there.
    if cnfg.first_priv_elev_done:
        input(fancy_str('  Press Enter to continue (elevated privileges expired)... ',
                            alt_clr, bold=True))
        print()


_installer_tmp_dir: 'str | None'    = None


def _folder_problem(path: str, euid: int, need_mode_700: bool) -> 'str | None':
    """None when 'path' is a real folder (not a symlink) owned by 'euid' (and, if asked, with
    mode 700); otherwise a short reason. Errors from lstat() become the reason."""
    try:
        folder_stat = os.lstat(path)
    except OSError as os_err:
        return str(os_err)
    if stat.S_ISLNK(folder_stat.st_mode):
        return 'it is a symlink'
    if not stat.S_ISDIR(folder_stat.st_mode):
        return 'it is not a folder'
    if folder_stat.st_uid != euid:
        return f'it is owned by UID {folder_stat.st_uid}, not {euid}'
    if need_mode_700 and stat.S_IMODE(folder_stat.st_mode) != 0o700:
        return f'its mode is {stat.S_IMODE(folder_stat.st_mode):o}, not 700'
    return None


def decide_installer_tmp_dir() -> 'tuple[str, bool]':
    """
    Pick the folder for the installer's temporary files, separated per user the way
    /run/user/<uid> is. Returns (folder, private), where 'private' means a folder made for
    this run only, so nothing in it carries over to a later run.
      1. XDG_RUNTIME_DIR, when it is an absolute path to a real folder owned by this user.
         (Under 'su user' without a dash it can be the other user's folder; then it is not
         used.)
      2. Otherwise '/tmp/toshy-installer-<uid>', created with mode 700 if missing, used only
         when it is a real folder owned by this user with mode 700.
      3. Otherwise a new private folder, removed at exit, made in the first usable one of
         TMPDIR (if absolute), '/tmp' and '/var/tmp'; never in the current folder.
    Raises OSError when no private folder can be made either. Paths in messages are shown
    with ascii(), so a value that is not valid UTF-8 cannot break the output.
    """
    euid            = os.geteuid()
    runtime_dir     = os.environ.get('XDG_RUNTIME_DIR') or ''
    if runtime_dir:
        if not os.path.isabs(runtime_dir):
            runtime_problem = 'it is not an absolute path'
        else:
            runtime_problem = _folder_problem(runtime_dir, euid, need_mode_700=False)
        if runtime_problem is None:
            return runtime_dir, False
        debug(f"Not using XDG_RUNTIME_DIR {runtime_dir!a}: {runtime_problem}")

    user_tmp_dir    = os.path.join(shared_tmp_root, f'toshy-installer-{euid}')
    user_problem    = None
    try:
        os.mkdir(user_tmp_dir, 0o700)
        os.chmod(user_tmp_dir, 0o700)       # in case the umask removed owner bits
    except FileExistsError:
        pass
    except OSError as os_err:
        user_problem = f'could not create it: {os_err}'
    if user_problem is None:
        user_problem = _folder_problem(user_tmp_dir, euid, need_mode_700=True)
    if user_problem is None:
        return user_tmp_dir, False

    private_dir     = _make_private_tmp_dir(euid)
    atexit.register(shutil.rmtree, private_dir, ignore_errors=True)
    warn(f"Could not use the temporary folder {user_tmp_dir!a}: {user_problem}.")
    warn(f"Using {private_dir!a} for this run only (removed at exit).")
    warn("A reboot reminder from an earlier run cannot be carried over while that folder "
            "is unusable.")
    return private_dir, True


def _make_private_tmp_dir(euid: int) -> str:
    """A new mode-700 folder in the first system temporary folder that takes one: TMPDIR
    (only if absolute), then 'fallback_tmp_parents'. Unlike tempfile.gettempdir(), never
    the current folder. Raises OSError naming each folder tried when none works."""
    candidates  = []
    tmpdir_env  = os.environ.get('TMPDIR') or ''
    if os.path.isabs(tmpdir_env):
        candidates.append(tmpdir_env)
    candidates.extend(parent for parent in fallback_tmp_parents if parent not in candidates)
    problems    = []
    for parent in candidates:
        try:
            return tempfile.mkdtemp(prefix=f'toshy-installer-{euid}-', dir=parent)
        except OSError as os_err:
            problems.append(f'{parent!a}: {os_err}')
    raise OSError(f"could not make a private folder in any of: {'; '.join(problems)}")


def installer_tmp_dir() -> str:
    """The installer's temporary folder for this run, decided once (see above)."""
    global _installer_tmp_dir
    if _installer_tmp_dir is None:
        try:
            _installer_tmp_dir = decide_installer_tmp_dir()[0]
        except OSError as os_err:
            error(f"No usable folder for temporary files (tried XDG_RUNTIME_DIR, "
                    f"{shared_tmp_root!a} and a private folder):\n\t{os_err}")
            safe_shutdown(1)
    return _installer_tmp_dir


def reboot_marker_path() -> str:
    return os.path.join(installer_tmp_dir(), reboot_marker_name)


def _reboot_marker_file_exists() -> bool:
    """The marker is a regular file owned by this user; a symlink at the name is not followed."""
    try:
        marker_stat = os.lstat(reboot_marker_path())
    except OSError:
        return False
    return stat.S_ISREG(marker_stat.st_mode) and marker_stat.st_uid == os.geteuid()


def reboot_marker_present() -> bool:
    """
    True when this user's reboot marker from an earlier run is there. A private folder made
    for this run holds no earlier marker, so there the answer is False, as on a system
    where no marker file exists; this run's own reasons still set the reboot notice.
    """
    return _reboot_marker_file_exists()


def create_reboot_marker():
    """Create the reboot marker if it is not there. Whatever else is at the name (a symlink,
    for one) is removed first, never followed. A failure to create the file is reported as a
    warning; the first call may end the run if no temporary folder is usable at all (see
    installer_tmp_dir())."""
    if _reboot_marker_file_exists():
        return
    marker_path = reboot_marker_path()
    try:
        if os.path.lexists(marker_path):
            os.unlink(marker_path)
        fd = os.open(marker_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    except OSError as os_err:
        warn(f"Could not create the reboot marker {marker_path!a}: {os_err}")


def remove_reboot_marker():
    """Remove the reboot marker (or whatever is at its name, without following it)."""
    marker_path = reboot_marker_path()
    try:
        os.unlink(marker_path)
    except OSError:
        pass


# Closing lines for each reason a reboot (or a new login) is due. Device permissions ('group',
# 'udev', and 'marker' for a marker an earlier run left, which only those two write) need the
# reboot; the others are cured by logging out and back in, as each step says.
permissions_reboot_line         = (
    'ALERT: Permissions changed. You MUST reboot for Toshy to work.',)
reboot_reason_lines             = {
    'group':        permissions_reboot_line,
    'udev':         permissions_reboot_line,
    'marker':       permissions_reboot_line,
    # The shell files read by a new terminal window get the PATH lines (bincommands setup);
    # the session's own PATH, which other programs see, changes only at the next login.
    'path':         ("ALERT: '~/.local/bin' is not in PATH in this session. Open a new",
                        'terminal window for the Toshy terminal commands to be found. If they',
                        'are still not found there, log out and back in (or reboot).'),
    'cinnamon':     ('ALERT: The Cinnamon menu hotkey (Ctrl+Escape, for Cmd+Space) takes',
                        'effect after you log out and back in (or reboot).'),
    'polo':         ('ALERT: Polo starts the window information helper at login. Log out',
                        'and back in (or reboot) for app-specific shortcuts to work.'),
}
# The reasons the reboot marker stands for: a later run before the reboot shows them again.
marker_reboot_reasons           = ('group', 'udev', 'marker')
# Added to the 'path' line on SteamOS, where the logout it offers as the fallback ends the
# desktop session.
steamos_logout_line             = (
    "On SteamOS a logout leads to Game Mode; 'Switch to Desktop' comes back.",)


def add_reboot_reason(reason_word):
    """Record a reason (a word of reboot_reason_lines) for the reboot notice."""
    cnfg.should_reboot = True
    if reason_word not in cnfg.reboot_reasons:
        cnfg.reboot_reasons.append(reason_word)


def enable_prompt_for_reboot(reason_word):
    """A device permission change ('group' or 'udev') that needs a reboot: record the reason
    and write the marker, so that a run before the reboot shows the notice too."""
    add_reboot_reason(reason_word)
    create_reboot_marker()


def reason_line_texts(reason_words):
    """The line(s) of reboot_reason_lines for each reason word, each text once."""
    shown_lines = []
    # Read leniently: the closing must print even with an incomplete environment record
    on_steamos = getattr(env_ctx, 'DISTRO_ID', None) in distro_groups_map['steamos-based']
    for reason_word in reason_words:
        reason_lines = reboot_reason_lines.get(reason_word, permissions_reboot_line)
        if reason_word == 'path' and on_steamos:
            reason_lines = reason_lines + steamos_logout_line
        for reason_line in reason_lines:
            if reason_line not in shown_lines:
                shown_lines.append(reason_line)
    return shown_lines


def show_reboot_reason_lines(lb):
    """The line(s) for each recorded reason under the reboot banner, each text once. With no
    reason recorded, the permissions line."""
    for reason_line in reason_line_texts(cnfg.reboot_reasons or ['marker']):
        print(f'{lb}  >>  {reason_line}')


def show_reason_notes(lb):
    """The lines of the reasons still recorded when the closing shows no banner (after a
    passed check only the re-login reasons, 'path' and 'cinnamon', are left), worded as notes.
    Nothing when none is left."""
    for reason_line in reason_line_texts(cnfg.reboot_reasons):
        if reason_line.startswith('ALERT: '):
            reason_line = 'NOTE: ' + reason_line[len('ALERT: '):]
        print(f'{lb}  >>  {reason_line}')


def touchpad_in_udev_db(db_text):
    """
    Read the text of 'udevadm info --export-db'. True when a device of the 'input' subsystem
    has ID_INPUT_TOUCHPAD=1, the udev property libinput itself goes by to treat a device as a
    touchpad. False when input devices are listed and none is a touchpad. None when the text
    lists no input device at all (empty, or not that output): then nothing is known.
    """
    saw_input_device = False
    for block_text in db_text.split('\n\n'):
        block_lines = set(block_line.strip() for block_line in block_text.splitlines())
        if 'E: SUBSYSTEM=input' not in block_lines:
            continue
        saw_input_device = True
        if 'E: ID_INPUT_TOUCHPAD=1' in block_lines:
            return True
    return False if saw_input_device else None


def machine_has_touchpad():
    """True or False from the udev database (read-only, no root needed), None when it cannot
    be read."""
    cmd_lst = ['udevadm', 'info', '--export-db']
    try:
        result = subprocess.run(cmd_lst, stdout=PIPE, stderr=DEVNULL, timeout=15)
    except (OSError, subprocess.SubprocessError) as run_err:
        debug(f"Could not run '{' '.join(cmd_lst)}': {run_err}")
        return None
    if result.returncode != 0:
        debug(f"'{' '.join(cmd_lst)}' exited with code {result.returncode}")
        return None
    return touchpad_in_udev_db(result.stdout.decode('utf-8', 'replace'))


def show_touchpad_quirk_notice(lb, remapping_works_now):
    """
    When this run installed the libinput disable-while-typing quirk: libinput reads its quirks
    when the compositor starts, so the quirk takes effect at the next login. It only matters
    with a touchpad, so the notice is left out when the udev database shows none, and shown
    when that cannot be checked. Not a reason for the reboot banner.
    """
    if not cnfg.dwt_quirk_installed:
        return
    if machine_has_touchpad() is False:
        return
    print(f"{lb}  >>  NOTE: The touchpad's disable-while-typing fix for Toshy's virtual")
    print(f'{lb}  >>  keyboard takes effect after you log out and back in once (or reboot).')
    if remapping_works_now:
        print(f'{lb}  >>  Keyboard remapping works now.')


def verify_device_permissions():
    """
    Check if current user can access the devices the keymapper needs.
    Returns (success: bool, error_message: str | None)
    """
    uinput_path = uinput_dev_path
    input_dir = input_dev_dir

    # Check /dev/uinput write access
    if not os.path.exists(uinput_path):
        return False, f"'{uinput_path}' does not exist"

    if not os.access(uinput_path, os.W_OK):
        return False, f"No write permission on '{uinput_path}'"

    # Check /dev/input/event* read/write access
    if not os.path.isdir(input_dir):
        return False, f"'{input_dir}' directory does not exist"

    try:
        dir_entries = os.listdir(input_dir)
    except OSError as os_err:
        return False, f"Could not list '{input_dir}': {os_err}"

    for filename in dir_entries:
        if not filename.startswith('event'):
            continue
        event_path = os.path.join(input_dir, filename)
        if os.access(event_path, os.R_OK | os.W_OK):
            return True, None

    return False, f"No accessible event devices in '{input_dir}'"


config_service_name             = 'toshy-config.service'

# How long verify_toshy_in_session() watches the config service, and how often it looks
# (seconds). A start that fails stays 'active' only until the keymapper exits
# ('tshysvc-config' sleeps up to 3 seconds on the first start of a session, then starts the
# keymapper); the unit then waits RestartSec=5 and runs ExecStartPre (up to ten half-second
# waits, 5 seconds) before the next start, all of it not 'active'. The watch lasts that whole
# restart cycle, 10 seconds: a failed start shows as 'not active' at a look or as a changed
# NRestarts count at the end. 'tests/test_reboot_decision.py' holds the length against the
# unit file and the script.
config_service_watch_secs       = 10
config_service_poll_secs        = 1
config_service_watch_sleep      = time.sleep        # replaced by the tests

# The variable a session's display needs in the systemd user manager's environment.
session_display_vars            = {'wayland': 'WAYLAND_DISPLAY', 'x11': 'DISPLAY'}

# The keymapper's virtual keyboard: it creates this uinput device before it loads the config,
# and the device goes away when the keymapper exits. Its name is VIRT_DEVICE_PREFIX plus
# ' Keyboard' in the keymapper's 'output.py', fixed there; a device counts when its name
# contains the prefix, the rule of 'toshy-libinput.sh' and of the keymapper's own device
# filter. The kernel lists the input devices in input_devices_list_path (readable by anyone,
# a module constant so the tests can point it at a scratch file).
keymapper_virtual_kbd_prefix    = 'XWayKeyz (virtual)'
keymapper_virtual_kbd_name      = f'{keymapper_virtual_kbd_prefix} Keyboard'
input_devices_list_path         = '/proc/bus/input/devices'


def systemctl_user_output(args_lst, any_exit_code=False):
    """The output of 'systemctl --user' with args_lst, or None when the command is missing,
    fails, times out or (unless any_exit_code) exits non-zero."""
    cmd_lst = ['systemctl', '--user', *args_lst]
    try:
        result = subprocess.run(cmd_lst, stdout=PIPE, stderr=DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError) as run_err:
        debug(f"Could not run '{' '.join(cmd_lst)}': {run_err}")
        return None
    if result.returncode != 0 and not any_exit_code:
        debug(f"'{' '.join(cmd_lst)}' exited with code {result.returncode}")
        return None
    return result.stdout.decode('utf-8', 'replace')


def config_service_state():
    """The config service's state as 'systemctl --user is-active' prints it ('active',
    'inactive', 'failed', 'activating'...), or None when it could not be asked. That command
    exits non-zero for every state but 'active', so its output is read whatever the code."""
    answer = systemctl_user_output(['is-active', config_service_name], any_exit_code=True)
    state_text = (answer or '').strip()
    return state_text or None


def config_service_restarts():
    """The config service's NRestarts count, or None when it cannot be read."""
    answer = systemctl_user_output(['show', '-p', 'NRestarts', '--value', config_service_name])
    count_text = (answer or '').strip()
    if not count_text or any(count_char not in '0123456789' for count_char in count_text):
        return None
    return int(count_text)


# The exit status with which the keymapper says that it has no window context method for the
# session type and window manager it runs in. The config service unit lists it in
# 'RestartPreventExitStatus', so systemd leaves the service 'failed' after one start.
keymapper_unsupported_env_status    = 78
# The exit status with which the services' launchers say that the Toshy Python runtime does not
# start (missing, or a venv whose Python a system update replaced), from the runtime helper
# 'toshy-runtime-env.sh'. Every unit whose launcher sources that helper lists it in
# 'RestartPreventExitStatus' (a test holds the launchers and units to this value).
runtime_unusable_status             = 79
# The properties config_service_exit_props() reads, and the 'ExecMainCode' of a main process
# that exited on its own (CLD_EXITED), as opposed to one killed by a signal.
config_service_exit_prop_names      = ('Result', 'ExecMainCode', 'ExecMainStatus')
exec_main_code_exited               = '1'


def config_service_exit_props():
    """The config service's 'Result', 'ExecMainCode' and 'ExecMainStatus' as a dict of the
    texts 'systemctl --user show' prints, or None when they cannot be read or the answer is
    anything but one 'Name=value' line for each of them (empty lines aside)."""
    show_args = ['show']
    for prop_name in config_service_exit_prop_names:
        show_args += ['-p', prop_name]
    answer = systemctl_user_output([*show_args, config_service_name])
    if answer is None:
        return None
    exit_props = {}
    for answer_line in answer.splitlines():
        if not answer_line:
            continue
        prop_name, equal_sign, prop_value = answer_line.partition('=')
        if (not equal_sign or prop_name not in config_service_exit_prop_names
                or prop_name in exit_props):
            debug(f"Unexpected line from 'systemctl --user show': {answer_line!r}")
            return None
        exit_props[prop_name] = prop_value
    if len(exit_props) != len(config_service_exit_prop_names):
        debug(f"'systemctl --user show' left out some of {config_service_exit_prop_names!r}")
        return None
    return exit_props


def config_service_exit_status_text():
    """The exit status of the config service's main process at its last start, as the text
    'systemctl --user show' prints it, when that process exited on its own with a failure
    ('Result=exit-code'); None when it did not, or when that cannot be read. Callers compare
    it as text with str() of a status: systemd prints the status as a plain decimal number
    without leading zeros, and int() of a very long digit string would raise."""
    exit_props = config_service_exit_props()
    if exit_props is None:
        return None
    if (exit_props['Result'] != 'exit-code'
            or exit_props['ExecMainCode'] != exec_main_code_exited):
        return None
    return exit_props['ExecMainStatus']


def runtime_unusable_text():
    """What to tell the user when the config service stopped because the Toshy Python runtime
    does not start: the service's own message says why, and the fix depends on the runtime."""
    link_path, link_state = runtime_link_state()
    if link_state != 'absent':
        fix_text = (f"The runtime comes from the Toshy runtime {runtime_link_kind(link_path)} at "
                    f"'{link_path}': run 'home-manager switch' (or rebuild the system "
                    f"that provides it), then 'toshy-services-restart'.")
    else:
        fix_text = ("Run 'toshy-reinstall' (or this installer again) to rebuild the Toshy "
                    "Python environment.")
    return (f"Toshy's Python runtime does not start, so the config service "
            f"('{config_service_name}') stopped. Run 'toshy-services-log' to read the "
            f"service's message, which says what is wrong. {fix_text}")


def unsupported_env_text():
    """What to tell the user when the keymapper does not support this session, with the
    names from the installer's own environment detection. When that detection did not
    identify the window manager, the text says so instead of naming a placeholder word."""
    cfg_file_path = os.path.join(cnfg.toshy_dir_path, 'toshy_config.py')
    if is_gamescope_env(env_ctx.DESKTOP_ENV, env_ctx.WINDOW_MGR):
        return ("This is a gamescope session ('Game Mode'), where Toshy does not remap keys, "
                "so the config service does not run here. Toshy starts at the next login to "
                "a desktop session.")
    if not window_mgr_identified(env_ctx.WINDOW_MGR):
        return (f"The keymapper has no window context method for the window manager the "
                f"config service gave it in this '{env_ctx.SESSION_TYPE}' session, so Toshy "
                f"cannot remap keys in this session. The installer could not identify the "
                f"window manager itself (detected: '{env_ctx.WINDOW_MGR}'). Run "
                f"'toshy-services-log' to see the name the keymapper was given.")
    return (f"The keymapper has no window context method for window manager "
            f"'{env_ctx.WINDOW_MGR}' in a '{env_ctx.SESSION_TYPE}' session, so Toshy cannot "
            f"remap keys in this session. If the compositor supports the wlroots "
            f"foreign-toplevel protocol ('zwlr_foreign_toplevel_manager_v1'), add "
            f"'{env_ctx.WINDOW_MGR}' to the 'wlroots_compositors' list in the config file "
            f"'{cfg_file_path}' and restart Toshy with 'toshy-services-restart'. Otherwise "
            f"the compositor needs support in the keymapper.")


# The kinds of a failed check in this session, which decide the advice in the closing lines:
# 'service' when the config service or the keymapper does not run, 'session' when the session
# itself is not ready (devices, the display variable) or the check could not be made,
# 'unsupported' when the keymapper has no window context method for this session.
check_kind_service              = 'service'
check_kind_session              = 'session'
check_kind_unsupported          = 'unsupported'
check_kind_runtime              = 'runtime'


def stopped_service_result(state_text, failed_text):
    """The result of verify_config_service_stable() for a config service found in state
    'state_text' (not 'active'): the unsupported-session text when the service is 'failed'
    because the keymapper exited with keymapper_unsupported_env_status, the runtime text when
    it is 'failed' because the launcher exited with runtime_unusable_status, else
    'failed_text' as a failure of the service kind."""
    if state_text == 'failed':
        status_text = config_service_exit_status_text()
        if status_text == str(keymapper_unsupported_env_status):
            return False, unsupported_env_text(), check_kind_unsupported
        if status_text == str(runtime_unusable_status):
            return False, runtime_unusable_text(), check_kind_runtime
    return False, failed_text, check_kind_service


class WatchDotsLine:
    """
    The line of spaced dots that verify_config_service_stable() prints during its watch, so
    the wait shows that it goes on: one dot for each whole second waited, whatever the poll
    step (a step shorter than a second gives a dot every few looks, a longer one several dots
    at once), and never more dots than the watch has seconds. Plain characters with no
    newline until end(), so a pipe or a log file gets the same line. A write that fails (a
    closed or broken stdout) stops the dots and never reaches the watch.
    """
    dot_text = '  .'

    def __init__(self, total_secs):
        self.total_secs = total_secs
        self.dots_shown = 0
        self.wrote_any = False
        self.write_failed = False

    def _write(self, out_text):
        try:
            print(out_text, end='', flush=True)
        except (OSError, ValueError):
            # ValueError: print() to a closed file object.
            self.write_failed = True
            return
        self.wrote_any = True

    def show_waited(self, waited_secs):
        """Print the dots due after 'waited_secs' seconds of the watch that are not printed
        yet."""
        try:
            # The small margin keeps a sum of fractional steps (ten of 0.1) on its second.
            whole_secs = min(int(waited_secs + 1e-6), self.total_secs)
        except (TypeError, ValueError, OverflowError):
            return
        while self.dots_shown < whole_secs and not self.write_failed:
            self.dots_shown += 1
            self._write(self.dot_text)

    def end(self):
        """End the line of dots with a newline, when any dot was printed (tried even after a
        failed dot, so a stdout that recovered goes on with a fresh line)."""
        if self.wrote_any:
            self._write('\n')
            self.wrote_any = False


def verify_config_service_stable():
    """
    (True, None, None) when the config service is active now, at each look during the watch,
    and at its end, with an unchanged NRestarts count. Otherwise (False, what failed, kind of
    failure). An answer that cannot be read is a failure of kind 'session'.
    """
    service_words = f"The config service ('{config_service_name}')"
    unasked_text = (f"Could not ask 'systemctl --user' about the config service "
                    f"('{config_service_name}'), so the installer could not check it.")
    first_state = config_service_state()
    if first_state is None:
        return False, unasked_text, check_kind_session
    if first_state != 'active':
        return stopped_service_result(first_state,
                                      f"{service_words} is '{first_state}', not 'active'.")
    restarts_before = config_service_restarts()
    if restarts_before is None:
        return False, unasked_text, check_kind_session
    print(f"Checking that '{config_service_name}' keeps running for "
            f"{config_service_watch_secs} seconds (ends early if")
    print("it stops), then looking for the keymapper's virtual keyboard...")
    waited_secs = 0
    look_state = 'active'
    dots_line = WatchDotsLine(config_service_watch_secs)
    # The dots line ends on every way out of the loop (an early end, an exception, Ctrl+C), so
    # whatever is printed next starts on a line of its own.
    try:
        while waited_secs < config_service_watch_secs:
            step_secs = min(config_service_poll_secs, config_service_watch_secs - waited_secs)
            config_service_watch_sleep(step_secs)
            waited_secs += step_secs
            dots_line.show_waited(waited_secs)
            look_state = config_service_state()
            if look_state != 'active':
                break
    finally:
        dots_line.end()
    if look_state != 'active':
        if look_state is None:
            return False, unasked_text, check_kind_session
        return stopped_service_result(look_state, (
            f"{service_words} stopped running during the check (state "
            f"'{look_state}' after about {waited_secs} seconds)."))
    restarts_after = config_service_restarts()
    if restarts_after is None:
        return False, unasked_text, check_kind_session
    if restarts_after != restarts_before:
        return False, (f"{service_words} restarted during the check (restart count "
                        f"{restarts_before}, then {restarts_after})."), check_kind_service
    print(f"'{config_service_name}' kept running for {config_service_watch_secs} seconds, "
            "without a restart.")
    return True, None, None


def virtual_kbd_in_devices_list(devices_text):
    """True when the text of '/proc/bus/input/devices' names a device ('N: Name=' line) whose
    name contains the keymapper's virtual keyboard prefix, else False."""
    name_tag = 'N: Name='
    for devices_line in devices_text.splitlines():
        if not devices_line.startswith(name_tag):
            continue
        device_name = devices_line[len(name_tag):].strip()
        if len(device_name) >= 2 and device_name[0] == device_name[-1] == '"':
            device_name = device_name[1:-1]
        if keymapper_virtual_kbd_prefix in device_name:
            return True
    return False


def keymapper_virtual_kbd_present():
    """True or False from the kernel's list of input devices, None when it cannot be read."""
    try:
        with open(input_devices_list_path, encoding='utf-8', errors='replace') as devices_file:
            devices_text = devices_file.read()
    except OSError as os_err:
        debug(f"Could not read '{input_devices_list_path}': {os_err}")
        return None
    return virtual_kbd_in_devices_list(devices_text)


def verify_display_var_in_user_manager():
    """
    The systemd user manager (which starts the config service) has the display variable of
    this session's type in its environment: WAYLAND_DISPLAY on Wayland, DISPLAY on X11.
    Another session type has nothing to check. Returns (success: bool, error_message: str | None)
    """
    var_name = session_display_vars.get(env_ctx.SESSION_TYPE)
    if var_name is None:
        return True, None
    answer = systemctl_user_output(['show-environment'])
    if answer is None:
        return False, "Could not read the systemd user manager's environment"
    for env_line in answer.splitlines():
        line_name, equal_sign, line_value = env_line.partition('=')
        if equal_sign and line_name == var_name and line_value.strip():
            return True, None
    return False, f"'{var_name}' is not in the systemd user manager's environment"


def systemd_services_in_use():
    """True when systemd is the init system and 'systemctl' is there: the install then sets
    up and starts the Toshy systemd services (setup_systemd_services), and its closing checks
    that they work (verify_toshy_in_session)."""
    return bool(cnfg.systemctl_present) and cnfg.init_system == 'systemd'


def verify_toshy_in_session():
    """
    Check that Toshy works in this session, in four steps: the keymapper's devices are usable
    now ('uaccess' or the group did its job), the systemd user manager has the session's
    display variable, the config service keeps running through the watch without a restart,
    and at the end of the watch the keymapper's virtual keyboard exists. Stops at the first
    step that fails. Returns (True, None, None), or (False, a sentence naming what failed, its
    kind: check_kind_service, check_kind_session, check_kind_unsupported or
    check_kind_runtime). Anything that
    cannot be checked fails.
    """
    perms_ok, perms_msg = verify_device_permissions()
    if not perms_ok:
        debug(f"Permission check failed: {perms_msg}")
        return False, (f"The keymapper's input devices are not usable in this session "
                        f"({perms_msg})."), check_kind_session

    display_ok, display_msg = verify_display_var_in_user_manager()
    if not display_ok:
        debug(f"Display check failed: {display_msg}")
        return False, f"{display_msg}, which the config service needs.", check_kind_session

    service_ok, service_text, service_kind = verify_config_service_stable()
    if not service_ok:
        debug(f"'{config_service_name}' is not running steadily")
        return False, service_text, service_kind

    kbd_present = keymapper_virtual_kbd_present()
    if kbd_present is None:
        return False, (f"Could not read '{input_devices_list_path}' to look for the "
                        "keymapper's virtual keyboard."), check_kind_session
    if not kbd_present:
        return False, (f"The keymapper's virtual keyboard ('{keymapper_virtual_kbd_name}') "
                        "does not exist, so the keymapper is not running."), check_kind_service
    print(f"Found the keymapper's virtual keyboard ('{keymapper_virtual_kbd_name}').")
    return True, None, None


def show_wrapped_alert(lb, alert_text):
    """alert_text as closing lines with the '>>' border, wrapped to the width of the others.
    A word longer than the width (a long path) stays whole on a line of its own."""
    for alert_line in textwrap.wrap(alert_text, width=72, break_on_hyphens=False,
                                    break_long_words=False):
        print(f'{lb}  >>  {alert_line}')


def show_service_advice_lines(lb):
    """The commands that show why the config service fails, for a failed check of the service
    kind: a reboot or a new login will not fix a failing service."""
    print(f"{lb}  >>  Run 'toshy-services-log' to see the config service's output, or")
    print(f"{lb}  >>  'toshy-debug' to run the keymapper in this terminal with verbose output.")


def show_unsupported_env_lines(lb, failed_text):
    """The closing lines for a check that found the keymapper does not support this session:
    a warning, then what to do. A reboot, a new login or the service's log does not help."""
    print(f'{lb}  >>  WARNING: The keymapper does not support this session.')
    show_wrapped_alert(lb, failed_text)


def show_runtime_unusable_lines(lb, failed_text):
    """The closing lines for a check that found the Toshy Python runtime does not start: a
    warning, then what to read and do. A reboot or a new login does not help."""
    print(f"{lb}  >>  WARNING: Toshy's Python runtime does not start.")
    show_wrapped_alert(lb, failed_text)


def show_failed_check_line(lb, failed_text, failed_kind):
    """Under the reboot banner: what the check in this session found, and for a failure of the
    service kind the commands that show why."""
    if failed_kind == check_kind_unsupported:
        show_unsupported_env_lines(lb, failed_text)
        return
    if failed_kind == check_kind_runtime:
        show_runtime_unusable_lines(lb, failed_text)
        return
    show_wrapped_alert(lb, f'Not confirmed in this session: {failed_text}')
    if failed_kind == check_kind_service:
        show_service_advice_lines(lb)


def show_unconfirmed_lines(lb, failed_text, failed_kind):
    """The closing lines when the check in this session failed and no reason for a reboot was
    recorded: a reboot is not known to help, so a warning naming what failed and what to do."""
    if failed_kind == check_kind_unsupported:
        show_unsupported_env_lines(lb, failed_text)
        return
    if failed_kind == check_kind_runtime:
        show_runtime_unusable_lines(lb, failed_text)
        return
    print(f'{lb}  >>  WARNING: Could not confirm that Toshy works in this session.')
    show_wrapped_alert(lb, failed_text)
    if failed_kind == check_kind_service:
        show_service_advice_lines(lb)
    else:
        print(f'{lb}  >>  Log out and back in (or reboot). If Toshy does not work after that,')
        print(f"{lb}  >>  run 'toshy-debug' to see the keymapper's output.")


def show_task_completed_msg(skipped_count: 'int' = None):
    """Utility function to show a standard message after each major section completes.
    With 'skipped_count' (the length of skipped_tasks_lst when the section started), a
    section that skipped a step for a missing command says so instead."""
    skipped = skipped_tasks_since(skipped_count) if skipped_count is not None else []
    if skipped:
        print(fancy_str(f'   >> Task completed, but skipped: {"; ".join(skipped)} <<   ',
                        'yellow', bold=True))
        return
    print(fancy_str('   >> Task completed successfully <<   ', 'green', bold=True))


def generate_secret_code(length: int = 4) -> str:
    """Return a random upper/lower case ASCII letters string of specified length"""
    return ''.join(random.choice(string.ascii_letters) for _ in range(length))


def dot_Xmodmap_warning():
    """Check for '.Xmodmap' file in user's home folder, show warning about mod key remaps"""

    xmodmap_file_path = os.path.join(home_dir, '.Xmodmap')

    if os.path.isfile(xmodmap_file_path):
        print()
        print(f'{cnfg.separator}')
        print(f'{cnfg.separator}')
        warn_str    = "\t WARNING: You have an '.Xmodmap' file in your home folder!!!"
        print(fancy_str(warn_str, "red"))
        print(f'   This can cause confusing PROBLEMS if you are remapping any modifier keys!')
        print(f'{cnfg.separator}')
        print(f'{cnfg.separator}')
        print()

        secret_code = generate_secret_code()

        response = input(
            f"You must take responsibility for the issues an '.Xmodmap' file may cause."
            f"\n\n\t If you understand, enter the secret code '{secret_code}': "
        )

        if response == secret_code:
            print()
            info("Good code. User has taken responsibility for '.Xmodmap' file. Proceeding...\n")
        else:
            print()
            error("Code does not match! Try the installer again after dealing with '.Xmodmap'.")
            safe_shutdown(1)


def ask_is_distro_updated():
    """Ask user if the distro has recently been updated"""
    print()
    debug('NOTICE: It is ESSENTIAL to have your system completely updated.', ctx="!!")
    print()
    response = input('Have you updated your system recently? [y/N]: ')
    if response not in ['y', 'Y']:
        print()
        error("Try the installer again after you've done a full system update. Exiting.")
        safe_shutdown(1)


def ask_for_attn_on_info():
    """
    Utility function to request confirmation of attention before
    moving on in the install process.
    """
    secret_code = generate_secret_code()

    print()
    response = input(
        f"To show that you read the info just above, enter the secret code '{secret_code}': "
    )

    if response == secret_code:
        print()
        info("Good code. User has acknowledged reading the info above. Proceeding...\n")
    else:
        print()
        error("Code does not match! Run the installer again and pay more attention...")
        safe_shutdown(1)


def get_enabled_gnome_extensions():
    """
    Get list of all enabled GNOME extensions (user and system).
    Caches result in cnfg.enabled_gnome_exts for reuse.
    """
    # Return cached result if already fetched
    if cnfg.enabled_gnome_exts is not None:
        return cnfg.enabled_gnome_exts

    gnome_ext_cmd_exists = shutil.which('gnome-extensions') is not None
    gsettings_cmd_exists = shutil.which('gsettings') is not None

    # Prefer gnome-extensions CLI - it sees both user and system extensions
    if gnome_ext_cmd_exists:
        try:
            cmd_lst = ['gnome-extensions', 'list', '--enabled']
            output = subprocess.check_output(cmd_lst, stderr=DEVNULL)
            cnfg.enabled_gnome_exts = output.decode().strip().splitlines()
            debug("Used 'gnome-extensions' to get enabled extensions list")
            return cnfg.enabled_gnome_exts
        except subprocess.CalledProcessError as proc_err:
            error(f"'gnome-extensions list --enabled' failed:\n\t{proc_err}")
    else:
        debug("Command 'gnome-extensions' not found", ctx="CG")

    # Fallback: gsettings (only sees user-enabled extensions, not system defaults)
    if gsettings_cmd_exists:
        try:
            cmd_lst = ['gsettings', 'get', 'org.gnome.shell', 'enabled-extensions']
            output = subprocess.check_output(cmd_lst, stderr=DEVNULL)
            raw_output = output.decode().strip()
            if raw_output.startswith('[') and raw_output.endswith(']'):
                raw_exts = raw_output[1:-1].split(',')
                cnfg.enabled_gnome_exts = [
                    ext.strip().strip("'") for ext in raw_exts if ext.strip()
                ]
            else:
                cnfg.enabled_gnome_exts = []
            debug("Used 'gsettings' to get enabled extensions list (user-enabled only)")
            return cnfg.enabled_gnome_exts
        except subprocess.CalledProcessError as proc_err:
            error(f"'gsettings get enabled-extensions' failed:\n\t{proc_err}")
    else:
        debug("Command 'gsettings' not found", ctx="CG")

    error("Unable to get enabled GNOME extensions: no suitable command available")
    cnfg.enabled_gnome_exts = []
    return cnfg.enabled_gnome_exts


def check_gnome_wayland_exts():
    """
    Check for installed/enabled shell extensions compatible with the keymapper,
    for supporting app-specific remapping in Wayland+GNOME sessions.
    """
    if env_ctx.DESKTOP_ENV != 'gnome':
        return

    wayland_ctx_extensions = [uuid for uuid, _name in gnome_ext_install.WINDOW_CONTEXT_EXTENSIONS]

    # Check for installed extensions
    user_ext_dir = os.path.expanduser('~/.local/share/gnome-shell/extensions')
    sys_ext_dir = '/usr/share/gnome-shell/extensions'

    installed_exts = []
    for ext_uuid in wayland_ctx_extensions:
        user_path = os.path.join(user_ext_dir, ext_uuid)
        sys_path = os.path.join(sys_ext_dir, ext_uuid)
        if os.path.exists(user_path) or os.path.exists(sys_path):
            installed_exts.append(ext_uuid)

    # Check for enabled extensions
    all_enabled_exts = get_enabled_gnome_extensions()
    enabled_exts = [ext for ext in installed_exts if ext in all_enabled_exts]

    if enabled_exts:
        print()
        print("A compatible GNOME shell extension is enabled for GNOME Wayland support. Good.")
        print(f"Enabled extension(s) found:\n  {enabled_exts}")
    elif installed_exts:
        print()
        print(cnfg.separator)
        print()
        print("A shell extension is installed for GNOME Wayland support, but it is not enabled:")
        print(f"  {installed_exts}")
        print("Enable any of the compatible GNOME shell extensions for GNOME Wayland support.")
        print("Without this, app-specific keymapping will NOT work in a GNOME Wayland session.")
        print("  (See 'Requirements' section in the Toshy README.)")
        ask_for_attn_on_info()
    else:
        print()
        print(cnfg.separator)
        print()
        print("No compatible shell extensions for GNOME Wayland session support were found...")
        print("Install any of the compatible GNOME shell extensions for GNOME Wayland support.")
        print("Without this, app-specific keymapping will NOT work in a GNOME Wayland session.")
        print("  (See 'Requirements' section in the Toshy README.)")
        ask_for_attn_on_info()


def check_gnome_indicator_ext():
    """
    Check for an installed and enabled GNOME shell extension for supporting
    the display of app indicators in the top bar.
    """
    if env_ctx.DESKTOP_ENV != 'gnome':
        return

    known_appindicator_exts = list(gnome_ext_install.KNOWN_TRAY_EXTENSIONS)

    # Check for installed extensions
    user_ext_dir = os.path.expanduser('~/.local/share/gnome-shell/extensions')
    sys_ext_dir = '/usr/share/gnome-shell/extensions'

    installed_exts = []
    for ext_uuid in known_appindicator_exts:
        user_path = os.path.join(user_ext_dir, ext_uuid)
        sys_path = os.path.join(sys_ext_dir, ext_uuid)
        if os.path.exists(user_path) or os.path.exists(sys_path):
            installed_exts.append(ext_uuid)

    # Check for enabled extensions
    all_enabled_exts = get_enabled_gnome_extensions()
    enabled_exts = [ext for ext in installed_exts if ext in all_enabled_exts]

    if enabled_exts:
        print()
        print("A compatible GNOME shell extension is enabled for system tray icons. Good.")
        print(f"Enabled extension(s) found:\n  {enabled_exts}")
    elif installed_exts:
        print()
        print(cnfg.separator)
        print()
        print("There is a system tray indicator extension installed, but it is not enabled:")
        print(f"  {installed_exts}")
        print("Without an extension enabled, the Toshy icon will NOT appear in the top bar.")
        print("  (See 'Requirements' section in the Toshy README.)")
        ask_for_attn_on_info()
    else:
        print()
        print(cnfg.separator)
        print()
        print("Install any compatible GNOME shell extension for system tray icon support.")
        print("Without an extension enabled, the Toshy icon will NOT appear in the top bar.")
        print("  (See 'Requirements' section in the Toshy README.)")
        ask_for_attn_on_info()


# How often the acknowledgement before the GNOME extension step asks again after an answer it
# does not take; then the extensions are left as they are.
GNOME_EXT_ANSWER_TRIES          = 3


def gnome_extensions_answer(response: 'str'):
    """The acknowledgement's answer: True for 'y' or 'yes' (go ahead), False for 'n', 'no', 's'
    or 'skip' (any case, blanks around ignored), None for anything else, an empty answer included
    (ask again: there is no default)."""
    word = response.strip().casefold()
    if word in ('y', 'yes'):
        return True
    if word in ('n', 'no', 's', 'skip'):
        return False
    return None


def ask_gnome_extensions_go_ahead(switch_on, install, install_if_needed):
    """Before the GNOME extension step changes anything: say what it will do and read the
    answer. Gets the lists of 'gnome_ext_install.StepPlan', (kind, name) pairs. Returns True to go
    ahead, False to leave the extensions as they are (also after too many answers it does not
    take, an empty one included: it has no default). Ctrl+C ends the installer here as at its
    other questions."""
    planned_kinds = [kind for kind, _name in switch_on + install]
    not_running = [f'no {kind} extension' for kind in (gnome_ext_install.KIND_WINDOW_CONTEXT,
                                                        gnome_ext_install.KIND_TRAY)
                    if kind in planned_kinds]
    print()
    print(cnfg.separator)
    not_running_text = ' and '.join(not_running)
    print(f"{not_running_text[:1].upper()}{not_running_text[1:]} runs in GNOME Shell.")
    print("To fix that, the installer will:")
    for kind, name in switch_on:
        print(f"  - switch on '{name}' ({kind}; installed, needs no dialog)")
    for kind, name in install:
        print(f"  - install '{name}' ({kind})")
    for kind, name in install_if_needed:
        switched_names = [switched for switched_kind, switched in switch_on if switched_kind == kind]
        print(f"  - install '{name}' ({kind}) if '{switched_names[0]}' does not start")
    if install or install_if_needed:
        print('GNOME Shell shows its own "Install Extension" dialog for each install: click')
        print("Install there to confirm it, or Cancel to skip it (after a cancelled window")
        print("context extension, the next one in the list, if any, is offered). Before each")
        print("install, the installer sends the extension's ID and the GNOME Shell version to")
        print("extensions.gnome.org, to check that a release for this version exists.")
    print()
    for _attempt in range(GNOME_EXT_ANSWER_TRIES):
        response = input("Go ahead with these GNOME Shell extension changes? [y/n]: ")
        answer = gnome_extensions_answer(response)
        if answer is not None:
            return answer
        print()
        error("Response invalid. Valid responses are 'y' or 'n'.")
        print()
    print()
    error("Response invalid. Max attempts reached, so the extensions are left as they are.")
    return False


def gnome_extensions_step():
    """On GNOME, ask GNOME Shell over D-Bus to make one window context extension and one tray
    icon extension run (enabling an installed one when none of its kind runs, else installing one,
    with GNOME Shell's dialog), then warn about what is still not running. The step first only
    looks; when it would change something, ask_gnome_extensions_go_ahead() asks the user first,
    and an 'n' there leaves the shell as it is, with the warning based on what the look found.
    Skipped with '--skip-gnome-extensions'. When the installer runs over ssh or has no display of
    its own (detect_own_session(): nobody here could answer a dialog), or GNOME Shell cannot be
    reached (no 'gdbus', no session bus), the checks of the installed extension folders run
    instead, as before."""
    if env_ctx.DESKTOP_ENV != 'gnome':
        return

    print()
    report = None
    if cnfg.skip_gnome_exts:
        print("Not asking GNOME Shell to install extensions ('--skip-gnome-extensions' was given).")
    else:
        # NixOS's GNOME Shell calls 'unzip' by its store path, so 'unzip' on PATH does not matter
        on_nixos = env_ctx.DISTRO_ID in distro_groups_map['nixos-based']
        report = gnome_ext_install.install_gnome_extensions(env_ctx.SESSION_TYPE, detect_own_session(),
                                                            confirm=ask_gnome_extensions_go_ahead,
                                                            out=print, unzip_by_full_path=on_nixos)

    if report is None or not report.ran:
        if env_ctx.SESSION_TYPE == 'wayland':
            check_gnome_wayland_exts()
        check_gnome_indicator_ext()
        return

    # After an 'n' at the acknowledgement, what the look found running
    cnfg.gnome_wc_ext_active = report.window_context_active
    wc_missing = env_ctx.SESSION_TYPE == 'wayland' and not report.window_context_active
    if not wc_missing and report.tray_active:
        return

    print()
    print(cnfg.separator)
    print()
    if wc_missing:
        print("No window context extension is running in this GNOME Wayland session.")
        print("Without one, app-specific keymapping will NOT work in a GNOME Wayland session.")
    if not report.tray_active:
        print("No tray icon extension is running, so the Toshy icon will NOT appear in the top bar.")
    print("  (See 'Requirements' section in the Toshy README.)")
    ask_for_attn_on_info()


def gnome_extensions_reminder_due():
    """True when the end of the install should remind about GNOME extensions: on GNOME Wayland,
    unless gnome_extensions_step() saw GNOME Shell report a window context extension running."""
    if cnfg.remind_extensions:
        return True
    return (env_ctx.DESKTOP_ENV == 'gnome' and env_ctx.SESSION_TYPE == 'wayland'
            and not cnfg.gnome_wc_ext_active)


def check_kde_app_switcher():
    """
    Utility function to check for the Application Switcher KWin script that enables
    grouped-application-windows task switching in KDE/KWin environments.
    """
    if not env_ctx.DESKTOP_ENV == 'kde':
        return

    script_path = os.path.expanduser('~/.local/share/kwin/scripts/applicationswitcher')

    if os.path.exists(script_path):
        print()
        print("Application Switcher KWin script is installed. Good.")
        # Reinstall/upgrade the Application Switcher KWin script to make sure it is current
        cnfg.app_switcher = True
    else:
        print()
        result = input(
            "Install a KWin script that enables macOS-like grouped window switching? [Y/n]: ")
        if result.casefold() in ['y', 'yes', '']:
            cnfg.app_switcher = True
        elif result.casefold() not in ['n', 'no']:
            error("Invalid input. Run the installer and try again.")
            safe_shutdown(1)


def check_polo_window_info():
    """
    Ask up front whether to install the root-owned helper that gives Toshy the focused
    window's name and title on the Polo compositor (MATE on Wayland). Applies only when the
    desktop is MATE and either the session runs on Polo or a 'polo' program is on the PATH
    (a MATE session that is not Polo). Stores the answer in 'cnfg.polo_window_info_wanted'.
    """
    polo_session    = env_ctx.WINDOW_MGR == 'polo'
    polo_installed  = shutil.which('polo') is not None
    if env_ctx.DESKTOP_ENV != 'mate' or (not polo_session and not polo_installed):
        # Not relevant here: a "yes" pre-answered on the command line must not install anything,
        # and a "no" stays a no (nothing is installed; this user's entries follow the helper's
        # status as polo_entries_table has it for a 'declined': kept while the helper is current
        # or older, removed when it fails a check)
        if cnfg.polo_window_info_wanted is not False:
            cnfg.polo_window_info_wanted = None
        return

    if cnfg.unprivileged_user:
        print()
        if cnfg.polo_window_info_wanted is False:
            # A no stays a no: nothing is installed, and this user's entries follow the helper's
            # status (polo_entries_table, 'declined': kept while the helper is current or older,
            # removed when it fails a check)
            print("Polo window information helper: pre-answered 'no' on the command line.")
            return
        print("Installing the Polo window information helper needs an administrator, because it")
        print("puts root-owned files under '/usr/local'. This unprivileged install does not install")
        print("or update it. An installed helper is still checked: this user's entries for it are")
        print("kept while it is current or an older version, and removed when it fails a check.")
        if cnfg.polo_window_info_wanted:
            print("The pre-answered 'yes' cannot install it without admin rights.")
        cnfg.polo_window_info_wanted = None
        return

    if cnfg.polo_window_info_wanted is not None:
        answer_str = 'yes' if cnfg.polo_window_info_wanted else 'no'
        print()
        print(f"Polo window information helper: pre-answered '{answer_str}' on the command line.")
        return

    print()
    print(cnfg.separator)
    print("Polo (the MATE Wayland compositor) shows the focused window's name and title only")
    print("to trusted programs. To make app-specific shortcuts work there, the installer can:")
    print("  - install a small Toshy helper and a copy of two Python libraries (pywayland, cffi)")
    print("    root-owned under '/usr/local'")
    print("  - add an autostart entry that lets Polo start the helper at login")
    print("  - add 'toshy-window-info' to Polo's list of trusted components, which lets that")
    print("    helper see the focused window's name and title")
    print("You will need to log out and back in once afterwards.")
    print()
    result = input("Install the Polo window information helper? [Y/n]: ")
    if result.casefold() in ['y', 'yes', '']:
        cnfg.polo_window_info_wanted = True
    elif result.casefold() in ['n', 'no']:
        cnfg.polo_window_info_wanted = False
        print("Skipping Polo window information support. App-specific shortcuts will be limited.")
    else:
        error("Invalid input. Run the installer and try again.")
        safe_shutdown(1)


# How often the Compose key question asks again after an answer it does not take; then the
# settings are left as they are.
COSMIC_COMPOSE_ANSWER_TRIES     = 3


def cosmic_compose_answer(response: 'str'):
    """The Compose key question's answer: True for Enter, 'y' or 'yes' (remove it), False for
    'n' or 'no' (any case, blanks around ignored), None for anything else (ask again)."""
    word = response.strip().casefold()
    if word in ('', 'y', 'yes'):
        return True
    if word in ('n', 'no'):
        return False
    return None


def ask_cosmic_compose_removal(user_path: 'str', source_path: 'str') -> 'bool':
    """Say what was found and ask whether to take the Compose key off Right Ctrl. Returns True
    to remove it (Enter accepts), False to leave the settings as they are (also when there is
    no answer to read, or after too many answers it does not take)."""
    print()
    print(cnfg.separator)
    print(f"COSMIC's keyboard settings put the Compose key on Right Ctrl (XKB option "
            f"'{cosmic_xkb_config.COMPOSE_RCTRL_OPTION}'),")
    print(f"in {message_path(source_path)}.")
    print("The Pop!_OS installer sets this for every new user. Toshy needs Right Ctrl as a")
    print("modifier: with the Compose key there, the shortcuts Toshy sends through Right Ctrl")
    print("(such as Cmd+A, Cmd+C, Cmd+V or Cmd+S in apps, and Cmd+T in a terminal) do not work.")
    print("Removing it changes only that one option, and Right Ctrl works as Ctrl again.")
    if source_path == user_path:
        print("A copy of the file as it is now is kept next to it.")
    else:
        print("You have no settings file of your own yet. One will be written from that file,")
        print(f"with everything else kept, in {message_path(user_path)}.")
    print("To use a Compose key, choose another key afterwards in COSMIC Settings: Input devices >")
    print("Keyboard > Special Character Entry > Compose key (the Menu key is free with Toshy).")
    print()
    for _attempt in range(COSMIC_COMPOSE_ANSWER_TRIES):
        try:
            response = input("Remove the Compose key from Right Ctrl? [Y/n]: ")
        except EOFError:
            print()
            print("No answer could be read, so COSMIC's keyboard settings are left as they are")
            print("('--remove-cosmic-compose-key=yes' or '=no' answers this question in advance).")
            return False
        answer = cosmic_compose_answer(response)
        if answer is not None:
            return answer
        print()
        error("Response invalid. Valid responses are 'y' or 'n' (or Enter for 'y').")
        print()
    print()
    error("Response invalid. Max attempts reached, so COSMIC's keyboard settings are left as they are.")
    return False


def write_cosmic_xkb_config(user_path: 'str', source_path: 'str', new_text: 'str') -> 'bool':
    """Write 'new_text' to the user's COSMIC keyboard settings file: first a copy of the file
    as it is (when the user has one) under a name no earlier copy has, then the new text to a
    temporary file in the same folder, renamed over the file. Reads the file back. Returns True
    when the file now holds 'new_text'."""
    folder = os.path.dirname(user_path)
    try:
        if source_path == user_path:
            stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
            backup_path = free_sibling_path(f'{user_path}.toshy-backup-{stamp}')
            shutil.copy2(user_path, backup_path)
            print(f"Kept a copy of the file as it was: {message_path(backup_path)}")
            file_mode = stat.S_IMODE(os.stat(user_path).st_mode)
        else:
            os.makedirs(folder, exist_ok=True)
            file_mode = 0o644
        # COSMIC's own writes use the same prefix: its file watcher ignores such names.
        tmp_fd, tmp_path = tempfile.mkstemp(prefix='.atomicwrite-toshy-', dir=folder)
        try:
            with os.fdopen(tmp_fd, 'wb') as tmp_file:
                tmp_file.write(new_text.encode('utf-8'))
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.chmod(tmp_path, file_mode)
            os.replace(tmp_path, user_path)
        except BaseException:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
        with open(user_path, 'r', encoding='utf-8', newline='') as check_file:
            written_text = check_file.read()
    except OSError as os_err:
        error(f"Could not write COSMIC's keyboard settings file {message_path(user_path)}: {os_err}")
        return False
    if written_text != new_text:
        error(f"COSMIC's keyboard settings file {message_path(user_path)} does not hold what was "
                f"written; check it in COSMIC Settings (Input devices > Keyboard).")
        return False
    return True


def find_cosmic_compose_option(user_path: 'str', option: 'str'):
    """Read the COSMIC keyboard settings that apply to this user and look for 'option': the
    user's own file when there is one (refused when it is a link or not a plain file), or else
    the first of COSMIC's default files that exists. Returns None when the settings cannot be
    used (a link, an unreadable file, a file of another shape; the reason is printed here).
    Otherwise returns (source_path, result, new_text, detail) as remove_xkb_option() gives them,
    with 'source_path' None (and RESULT_NO_OPTIONS) when there is no file at all."""
    if os.path.lexists(user_path):
        if os.path.islink(user_path) or not os.path.isfile(user_path):
            print()
            print(f"COSMIC's keyboard settings {message_path(user_path)} are a link or not a plain file")
            print("(managed by another tool?), so the installer does not check or change them.")
            return None
        source_path = user_path
    else:
        source_path = next((path for path in cosmic_xkb_config.default_xkb_config_paths()
                            if os.path.isfile(path)), None)
        if source_path is None:
            return (None, cosmic_xkb_config.RESULT_NO_OPTIONS, None, 'no settings file')
    try:
        with open(source_path, 'r', encoding='utf-8', newline='') as source_file:
            text = source_file.read()
    except (OSError, UnicodeDecodeError) as read_err:
        print()
        error(f"Could not read COSMIC's keyboard settings file {message_path(source_path)}: {read_err}")
        return None
    result, new_text, detail = cosmic_xkb_config.remove_xkb_option(text, option)
    if result == cosmic_xkb_config.RESULT_UNEXPECTED:
        print()
        print(f"COSMIC's keyboard settings file {message_path(source_path)} is not in the form the")
        print(f"installer knows ({detail}), so it was not checked for '{option}' and was left as it is.")
        return None
    return (source_path, result, new_text, detail)


def cosmic_compose_key_step():
    """On COSMIC: when the keyboard settings that apply to this user put the Compose key on
    Right Ctrl ('compose:rctrl'; Pop!_OS's installer sets it for every new user), say so and
    offer to remove that one option (default yes), before anything else is installed. Only the
    user's own file under '~/.config/cosmic' is written, never a system file: when the user has
    no file of their own, it is written from COSMIC's default file without the option (when that
    one holds it; Pop!_OS's copy in '/etc/cosmic' is not read by the compositor).
    The settings are read again right before the write, so a change made in COSMIC Settings
    while the question was open is kept (and a user file that appeared meanwhile is edited,
    with a copy kept, not replaced).
    COSMIC applies the change at once. On a 'no' the settings stay as they are, and the
    config service's XKB warning still tells about the option when Toshy starts."""
    if env_ctx.DESKTOP_ENV != 'cosmic':
        return
    option = cosmic_xkb_config.COMPOSE_RCTRL_OPTION
    user_path = cosmic_xkb_config.user_xkb_config_path()
    found = find_cosmic_compose_option(user_path, option)
    if found is None:
        return
    source_path, result, _new_text, detail = found
    if result != cosmic_xkb_config.RESULT_REMOVED:
        if source_path is not None:
            debug(f"COSMIC's keyboard settings in {message_path(source_path)} do not set '{option}' ({detail}).")
        return

    if cnfg.cosmic_compose_removal_wanted is not None:
        answer_str = 'yes' if cnfg.cosmic_compose_removal_wanted else 'no'
        print()
        print(f"Compose key on Right Ctrl in COSMIC: found in {message_path(source_path)}; "
                f"pre-answered '{answer_str}' on the command line.")
        wanted = cnfg.cosmic_compose_removal_wanted
    else:
        wanted = ask_cosmic_compose_removal(user_path, source_path)
    if not wanted:
        print()
        print(f"Leaving '{option}' in COSMIC's keyboard settings. Toshy warns about it when it starts;")
        print("'toshy-xkb-check' shows the details.")
        return

    # Read again: the settings may have been changed in COSMIC Settings while the question
    # was open, and only that fresh text is written back.
    found = find_cosmic_compose_option(user_path, option)
    if found is None:
        return
    source_path, result, new_text, detail = found
    if result != cosmic_xkb_config.RESULT_REMOVED:
        print()
        print("COSMIC's keyboard settings changed in the meantime and no longer hold "
                f"'{option}' ({detail}),")
        print("so they were left as they are.")
        return
    print()
    if write_cosmic_xkb_config(user_path, source_path, new_text):
        print(f"Removed '{option}' from COSMIC's keyboard settings in {message_path(user_path)}.")
        print("COSMIC applies the change at once; no logout is needed.")


def ask_admin_capability():
    """Ask the admin-capability question early in the install, prep-only or nix-install
    sequence (hoisted out of elevate_privileges), unless the answer
    was latched by bootstrap via the hidden '--admin-capable' argument. Handles
    the unprivileged-install acknowledgment gate on a "no" answer."""

    if cnfg.admin_capable_answer is None:
        print()     # blank line to separate
        max_attempts = 3

        # Ask politely if user is admin to avoid causing an "incident" report unnecessarily
        # Keep this prompt's wording in sync with the same question in bootstrap.sh.
        for _ in range(max_attempts):
            response = input(
                f'Can user "{cnfg.user_name}" run admin commands (via sudo/doas/run0)? [y/n]: ')
            if response.casefold() in ['y', 'n']:
                cnfg.admin_capable_answer = response.casefold()
                break
            else:
                print()
                error("Response invalid. Valid responses are 'y' or 'n'.")
                print()     # blank line for separation, then continue loop
        else:   # this "else" belongs to the "for" loop
            print()
            error('Response invalid. Max attempts reached.')
            safe_shutdown(1)

    if cnfg.admin_capable_answer == 'y':
        return

    # The answer was "no" from here on down.
    if cnfg.nix_install:
        # Not "a user with access": the system steps set up the group for the user who runs
        # it, and the user files go into that user's home, so an admin cannot run it for them.
        print()
        error('The "nix-install" command sets up udev rules and the "input" group for the user')
        error('who runs it, which needs "sudo/doas/run0" rights for that user. Nothing was')
        error('changed. Without those rights, this installs only the user files:')
        print(f"\n    {this_file_word()} install-user-files{given_options_text('install-user-files')}\n")
        error('The udev rules and the "input" group membership then need an admin.')
        safe_shutdown(1)

    if cnfg.prep_only:
        print()
        error('The "prep-only" command performs privileged system setup, so it')
        error('can only be used by a user with "sudo/doas/run0" access.')
        safe_shutdown(1)

    secret_code = generate_secret_code()
    print('\n\n')
    print(fancy_str(
        'ALERT!  ALERT!  ALERT!  ALERT!  ALERT!  ALERT!  ALERT!  ALERT!  ALERT!  ALERT!\n',
        color_name='red', bold=True))
    md_wrapped_str = md_wrap(f"""
    The secret code for this run is "{secret_code}". You will need this.

    It is possible to install as an unprivileged user, but only after an
    admin user first runs the full install or a "prep-only" sequence.
    The admin user must install from a full desktop session, or from
    a "su --login adminuser" shell instance. The admin user can do
    just the "prep" steps with:

    ./{this_file_name} prep-only

    ... instead of using:

    ./{this_file_name} install

    Use the "prep-only" command if it is not desired that Toshy
    should also run when the admin user logs into a desktop session.
    When using "su --login adminuser", that user will also need to
    download an independent copy of the Toshy zip file to install from,
    using a "wget" or "curl" command. Or use "sudo/doas/run0" to copy
    the zip file from the unprivileged user's Downloads folder.
    See the Wiki for a better example of the full "prep-only" sequence
    with a separate admin user.
    """)
    print(md_wrapped_str)
    print()
    md_wrapped_str = md_wrap(width=55, text="""
    If you understand everything written above or already took care
    of prepping the system and want to proceed with an unprivileged
    install, enter the secret code:
    """)
    response = input(md_wrapped_str)
    if response == secret_code:
        # set a flag to bypass functions that do system "prep" work with elevated privileges
        cnfg.unprivileged_user = True
        print()
        print("Good code. Continuing with an unprivileged install of Toshy user components...")
    else:
        print()
        error('Code does not match! Try the installer again after installing Toshy \n'
                '     first using an admin user that has access to "sudo/doas/run0".')
        safe_shutdown(1)


def elevate_privileges():
    """Establish the privilege elevation ticket. The capability question itself
    is asked earlier by ask_admin_capability() (or latched from bootstrap), so
    reaching this function means the user claimed admin capability."""

    cnfg.detect_elevation_command()     # Get the actual command for elevated privileges

    # Do this here, only if the privilege elevation command is 'sudo':
    # Invalidate any `sudo` ticket that might be hanging around, to maximize
    # the length of time before `sudo` might demand the password again
    if cnfg.priv_elev_cmd == 'sudo':
        try:
            subprocess.run(['sudo', '-k'], check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f"ERROR: 'sudo' found, but 'sudo -k' did not work. Very strange.\n{proc_err}")

    call_attn_to_pwd_prompt_if_needed()
    try:
        # Establish the elevation ticket with a no-op command. Must not invoke
        # 'bash' here: this runs BEFORE native package install, and busybox
        # distros like Alpine have no bash until Toshy's package list installs
        # it. The message itself needs no elevation, so print it from Python.
        cmd_lst = [cnfg.priv_elev_cmd, 'true']
        subprocess.run(cmd_lst, check=True)
        print('\nUsing elevated privileges...')
        cnfg.first_priv_elev_done = True
    except subprocess.CalledProcessError as proc_err:
        print()
        prep_cmd_name = None
        if cnfg.prep_only or cnfg.nix_install:
            prep_cmd_name = 'nix-install' if cnfg.nix_install else 'prep-only'
            print()
            error(f'ERROR: Problem invoking "{cnfg.priv_elev_cmd}" command. Not an admin user?')
            error(f'Only a user with "{cnfg.priv_elev_cmd}" access can use "{prep_cmd_name}" command.')
        error(f'Problem invoking the "{cnfg.priv_elev_cmd}" command.')
        if prep_cmd_name is None:
            # Answering "n" leads to the unprivileged install, which these commands do not have.
            print('Try answering "n" to admin question next time.')
        safe_shutdown(1)


#####################################################################################################
###   START OF NATIVE PACKAGE INSTALLER SECTION
#####################################################################################################


distro_groups_map = {

    # NOTE:
    # Attempted to add and test KaOS Linux. This was a waste of time.
    # KaOS is NOT compatible with this project, because its repos are limited to a
    # narrow set of packages. As of December 2026:
    # - GTK3 and GTK4 are packaged, but no package provides an AppIndicator library
    #   (tray icon), 'libadwaita' (preferences app), 'zenity' or 'evtest'.
    # - Its Python is built without Tk, so the Tk preferences app cannot run either.
    # - The default desktop is now Niri (no longer Plasma) and the init is dinit.

    'aerynos-based': [
        'aerynos',
    ],

    'alpine-based': [
        'alpine',
    ],

    'alt-based': [
        'altlinux',
    ],

    # When adding an ID here, add it to ARCH_DISTRO_IDS in 'toshy_common/env_context.py'
    # too, which gives these distros the version 'arch_btw' when they report none.
    'arch-based': [
        'arch',
        'archarm',
        'arcolinux',
        'artix',                # Arch, but no systemd
        'cachyos',
        'endeavouros',
        'garuda',
        'manjaro',
        'omarchy',
    ],

    'chimera-based': [
        'chimera',
    ],

    # The 'linuxmint' distro ID will not be shown by `toshy-env`, environment module
    # normalizes to 'mint' for matching in the config file.
    'debian-based': [
        'antix',                # Debian, but no systemd (os-release says 'debian')
        'debian',
        'deepin',
        'devuan',               # Debian, but no systemd
        'kali',
        'linuxmint',
        'lmde',
        'mxlinux',              # Debian, systemd optional (os-release says 'debian')
        'peppermint',
        'pikaos',               # Debian-based gaming distro
        'q4os',
    ],

    # NOTE: RHEL, Fedora standard and Fedora immutables all have separate distro ID lists
    'fedora-based': [
        'fedora',
        'fedoralinux',
        'nobara',
        'ultramarine',
    ],

    # NOTE: RHEL, Fedora standard and Fedora immutables all have separate distro ID lists
    # Fedora immutables using rpm-ostree, not standard Fedora
    'fedora-immutables': [
        'bazzite',
        'kinoite',
        'silverblue',
    ],

    'gentoo-based': [
        'calculate',
        'gentoo',
        'redcore',
    ],

    # NOTE: Use "tumbleweed-based" entry for Tumbleweed, "microos-based" for Aeon/Kalpa distro types
    'leap-based': [
        'leap',                     # in case OpenSUSE distros drop the "opensuse-"
        'opensuse-leap',
    ],

    'mageia-based': [
        'mageia',
    ],

    'mandriva-based': [
        'openmandriva',
    ],

    # NOTE: Use "leap-based" entry for Leap, "tumbleweed-based" for Tumbleweed
    'microos-based': [
        'opensuse-aeon',
        'opensuse-kalpa',
        'opensuse-microos',
    ],

    # Counted as supported, but installed via its own dedicated path
    # (Nix flake; see nix/README.md). Native packages come from the flake.
    'nixos-based': [
        'nixos',
    ],

    # PCLinuxOS says 'ID_LIKE="mandriva"', but its packages and names are its own (and it
    # has no systemd), so it has its own group rather than a place in 'mandriva-based'.
    'pclinuxos-based': [
        'pclinuxos',
    ],

    # NOTE: RHEL, Fedora standard and Fedora immutables all have separate distro ID lists
    'rhel-based': [
        'almalinux',
        'centos',
        'eurolinux',
        'oreon',
        'rhel',
        'rocky',
    ],

    'solus-based': [
        'solus',
    ],

    # Counted as supported, but installed via its own dedicated path: Nix with Home
    # Manager in the home partition, which a SteamOS update keeps (see nix/README.md).
    # Not 'arch-based': the pacman route needs the read-only system disabled, and an
    # update removes what it installed.
    'steamos-based': [
        'steamos',
    ],

    # NOTE: Use "leap-based" entry for Leap, "microos-based" for Aeon/Kalpa distro types
    'tumbleweed-based': [
        'opensuse-slowroll',        # minor variation of Tumbleweed with "slow" package updates
        'opensuse-tumbleweed',
        'slowroll',                 # in case OpenSUSE distros drop the "opensuse-"
        'tumbleweed',               # in case OpenSUSE distros drop the "opensuse-"
    ],

    'ubuntu-based': [
        'elementary',
        'mint',
        'nebios',
        'neon',
        'pop',
        'tuxedo',
        'ubuntu',
        'zorin',
    ],

    'void-based': [
        'void',
    ],

}


# Distros counted as supported but installed via their own dedicated path
# rather than the normal native-package + venv sequence. Marked with a '^'
# footnote in the 'list-distros' index output.
distros_with_own_install_path_lst = [
    'nixos',
    'steamos',
]


# Checklist of distro type representatives with
# '/usr/bin/gdbus' pre-installed in clean VM.
# Verification that 'gdbus' is the most reliable
# alternative for D-Bus commands in terminals,
# vs using 'qdbus' (name and availability varies),
# or 'dbus-send' (less capable, difficult to use).
#
# - AlmaLinux 8.x                               [Provided by 'glib2']
# - AlmaLinux 9.x                               [Provided by 'glib2']
# - CentOS 7                                    [Provided by 'glib2']
# - Fedora                                      [Provided by 'glib2']
# - KDE Neon User Edition (Ubuntu 22.04 LTS)    [Provided by 'libglib2.0-bin']
# - Manjaro KDE (Arch-based)                    [Provided by 'glib2']
# - OpenMandriva Lx 5.0 (Plasma Slim)           [Provided by 'glib2.0-common']
# - openSUSE Leap 15.6                          [Provided by 'glib2-tools']
# - Ubuntu 20.04 LTS                            [Provided by 'libglib2.0-bin']
# - Void Linux (rolling)                        [Provided by 'glib']
#
# - NixOS 25.11 (Plasma 6, clean VM)            [NOT present in base install]
#   (No FHS paths at all, and the base system profile does not include the
#   glib CLI tools. Toshy's Nix runtime wrapper bundles 'glib' on PATH, so
#   'gdbus' is guaranteed for Toshy's own processes. See nix/README.md.)
#


pkg_groups_map = {

    # TODO: Verify the correct package for libinput quirks support
    'aerynos-based': [
        'cairo-gobject-devel',
        'clang',
        'curl',
        'evtest',
        'git',
        'glib2-devel',
        'libayatana-appindicator',
        'libxkbcommon-devel',
        'python-cairo-devel',
        'python-dbus-devel',
        'python-devel',
        'python-evdev',
        'python-pip',
        'python-pkgconfig',
        'python-pygobject-devel',
        'python-setuptools',
        'python-virtualenv',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'zenity',
    ],

    # NOTE: The 'shadow' package provides 'groupadd'/'usermod', which are not
    # in Alpine's busybox base install. Desktop setups often pull it in as a
    # dependency, but headless/minimal installs will not have it, so it must
    # be listed here for the group management logic to work everywhere.
    # NOTE: 'bash' is also not in the busybox base install, and everything in
    # 'scripts/bin/' legitimately assumes bash post-install. Nothing that runs
    # BEFORE this package list installs may invoke bash (see the POSIX-sh
    # 'scripts/bootstrap.sh' and the no-op ticket in elevate_privileges()).
    'alpine-based': [
        'bash',
        'cairo-dev',
        'dbus-dev',
        'evtest',
        'gcc',
        'git',
        'gobject-introspection-dev',
        'libayatana-appindicator-dev',
        'libinput',
        'libnotify',
        'libxkbcommon-dev',
        'linux-headers',
        'musl-dev',
        'pkgconf',
        'py3-dbus',
        'py3-evdev',
        'py3-pip',
        'py3-setuptools',
        'python3-dev',
        'shadow',
        'unzip',
        'wayland-dev',
        'wayland-protocols',
        'zenity',
    ],

    # Names checked against the ALT p11 package index. 'libwayland-client-devel' pulls in
    # 'wayland-devel' (the scanner). ALT ships Python's 'sqlite3' module separately.
    'alt-based': [
        'evtest',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator-gtk3',
        'libcairo-devel',
        'libcairo-gobject-devel',
        'libdbus-devel',
        'libinput-tools',
        'libnotify',
        'libsystemd-devel',
        'libwayland-client-devel',
        'libxkbcommon-devel',
        'python3-dev',
        'python3-module-dbus',
        'python3-module-pip',
        'python3-modules-sqlite3',
        'python3-modules-tkinter',
        'unzip',
        'wayland-protocols',
        'xset',
        'zenity',
    ],

    'arch-based': [
        'cairo',
        'dbus',
        'evtest',
        'gcc',
        'git',
        'gobject-introspection',
        'libappindicator-gtk3',
        'libinput-tools',
        'libnotify',
        'libxkbcommon',
        'pkg-config',
        'python',
        'python-dbus',
        'python-pip',
        'systemd',
        'tk',
        'unzip',
        'wayland',
        'wayland-protocols',
        'zenity',
    ],

    # NOTE: 'bash' is not part of Chimera's base install ('base-full' does not pull it in).
    # Toshy's scripts need bash, see the Alpine note above.
    'chimera-based': [
        'bash',
        'cairo-devel',
        'clang',
        'cmake',
        'dbus-devel',
        'git',
        'gobject-introspection-devel',
        'libayatana-appindicator-devel',
        # 'libinput-devel',                 # Not needed for DWT quirks file, toshy-libinput tool
        'libnotify',
        'libxkbcommon-devel',
        'pkgconf',
        'python-dbus',
        'python-devel',
        'python-evdev',
        'python-pip',
        'unzip',
        'wayland-devel',
        'wayland-protocols',
        'zenity',
    ],

    # Need the KWin addons package for "Large Icons" task switcher UI on stock Debian.
    # Handled with a distro quirks handler for Debian-KDE systems.
    #   'kwin-addons',
    # Some GTK packages separately handled with distro quirks handlers for Debian and
    # Ubuntu systems, due to needing to assess availability on the system:
    #   'gir1.2-adw-1', 'gir1.2-gtk-4.0',
    #   'libgirepository1.0-dev', 'libgirepository-2.0-dev',
    'debian-based': [
        'curl',
        'git',
        'gir1.2-ayatanaappindicator3-0.1',
        # New Ayatana appindicator glib package will be needed at some point:
        # Ref: https://github.com/AyatanaIndicators/libayatana-appindicator-glib
        # 'gir1.2-ayatanaappindicatorglib-2.0',
        'input-utils',
        'libcairo2-dev',
        'libdbus-1-dev',
        'libinput-tools',
        'libjpeg-dev',
        'libnotify-bin',
        'libsystemd-dev',
        'libwayland-dev',
        'libxkbcommon-dev',
        'python3-dbus',
        'python3-dev',
        'python3-pip',
        'python3-tk',
        'python3-venv',
        'unzip',
        'wayland-protocols',
        'zenity',
    ],

    # NOTE: Do not add 'gnome-shell-extension-appindicator' to Fedora/RHELs.
    #       This will install extension but requires logging out of GNOME to activate.
    #       Also, installing DE-specific packages is probably a bad idea.
    'fedora-based': [
        'cairo-devel',
        'cairo-gobject-devel',
        'dbus-daemon',
        'dbus-devel',
        'evtest',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator-gtk3',
        'libinput-utils',
        'libjpeg-turbo-devel',
        'libnotify',
        'libxkbcommon-devel',
        'python3-dbus',
        'python3-devel',
        'python3-pip',
        'python3-tkinter',
        'systemd-devel',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'xset',
        'zenity',
    ],

    # NOTE: Do not add 'gnome-shell-extension-appindicator' to Fedora/RHELs.
    #       This will install extension but requires logging out of GNOME to activate.
    #       Also, installing DE-specific packages is probably a bad idea.
    'fedora-immutables': [
        'cairo-devel',
        'cairo-gobject-devel',
        'dbus-daemon',
        'dbus-devel',
        'evtest',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator-gtk3',
        'libinput-utils',
        'libjpeg-turbo-devel',
        'libnotify',
        'libxkbcommon-devel',
        'python3-dbus',
        'python3-devel',
        'python3-pip',
        'python3-tkinter',
        'systemd-devel',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'xset',
        'zenity',
    ],

    # Leaving out Python tkinter because it's only needed for obsolete GUI app version.
    'gentoo-based': [
        'app-arch/unzip',
        'app-misc/evtest',
        'dev-libs/gobject-introspection',
        'dev-libs/libayatana-appindicator',
        'dev-libs/libinput',
        'dev-libs/wayland',
        'dev-libs/wayland-protocols',
        'dev-vcs/git',
        'gnome-extra/zenity',
        'gui-libs/gtk',
        'gui-libs/libadwaita',
        'x11-apps/xset',
        'x11-libs/gtk+',
        'x11-libs/libnotify',
        'x11-libs/libxkbcommon',
        'x11-misc/xdg-utils',
    ],

    # TODO: update Leap Python package versions as it makes newer Python available
    # NOTE: These 'python311' names are for Leap 15.x. On Leap 16 and later the Leap quirks
    # handler swaps them for the system 'python3' names (see is_Leap_16_or_later()).
    'leap-based': [
        'cairo-devel',
        'dbus-1-devel',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator3-devel',
        'libinput-tools',
        'libnotify-tools',
        'libxkbcommon-devel',
        'python311',
        'python311-dbus-python-devel',
        'python311-devel',
        'python311-tk',
        'systemd-devel',
        'tk',
        'typelib-1_0-AyatanaAppIndicator3-0_1',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'zenity',
    ],

    'mageia-based': [
        'cairo-devel',
        'dbus-devel',
        'evtest',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator-gtk3',
        'lib64ayatanaappindicator3-gir0.1',
        'lib64cairo-gir1.0',
        'libinput-tools',
        'libnotify',
        'libxkbcommon-devel',
        'python3-dbus',
        'python3-devel',
        'python3-pip',
        'python3-tkinter',
        'systemd-devel',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'xset',
        'zenity',
    ],

    # TODO: Verify the correct package for libinput quirks support
    'mandriva-based': [
        'cairo-devel',
        'dbus-daemon',
        'dbus-devel',
        'git',
        'gobject-introspection-devel',
        'gtk4-devel',
        'lib64adwaita-devel',
        'lib64ayatana-appindicator3_1',
        'lib64ayatana-appindicator3-gir0.1',
        'lib64cairo-gobject2',
        'lib64python-devel',
        'lib64systemd-devel',
        'lib64wayland-devel',
        'lib64xkbcommon-devel',
        'libnotify',
        'python-dbus',
        'python-dbus-devel',
        'python-ensurepip',
        'python3-pip',
        'task-devel',
        'tkinter',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'xset',
        'zenity',
    ],

    # NOTE: This is a copy of Tumbleweed-based package list! For use with 'transactional-update'.
    # But this needs to use the versioned package names because we are checking with 'rpm -q'.
    'microos-based': [
        'cairo-devel',
        'dbus-1-daemon',
        'dbus-1-devel',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator3-devel',
        'libinput-tools',
        'libnotify-tools',
        'libxkbcommon-devel',
        f'python{py_pkg_ver_str}-dbus-python-devel',
        # 'python3-dbus-python-devel',
        f'python{py_pkg_ver_str}-devel',
        # 'python3-devel',
        f'python{py_pkg_ver_str}-tk',
        # 'python3-tk',
        'systemd-devel',
        'tk',
        'typelib-1_0-AyatanaAppIndicator3-0_1',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'zenity',
    ],

    # NixOS: no native package list; all runtime dependencies are provided
    # by the Nix flake (nix/toshy-runtime.nix). See nix/README.md. The
    # sentinel entry guarantees a loud failure if any future code path
    # consumes this list directly.
    'nixos-based': [
        'NIXOS-PKGS-COME-FROM-NIX-FLAKE-SEE-nix-README',
    ],

    # SteamOS: no native package list, as for NixOS; the runtime comes from the Nix
    # flake through Home Manager. 'install' stops with exit_with_steamos_guidance().
    'steamos-based': [
        'STEAMOS-PKGS-COME-FROM-NIX-FLAKE-SEE-nix-README',
    ],

    # Names checked against the PCLinuxOS 2026.12 repos with dnf. The AppIndicator, GTK-4 and
    # libadwaita libraries ship their typelibs in the library package. No 'evtest' package
    # exists there. 'lib64glib2.0-devel' has 'girepository-2.0.pc' for newer PyGObject builds.
    'pclinuxos-based': [
        'gcc',
        'git',
        'lib64adwaita1_0',
        'lib64ayatana-appindicator3_1',
        'lib64cairo-devel',
        'lib64dbus-1-devel',
        'lib64girepository-devel',
        'lib64glib2.0-devel',
        'lib64gtk+4_1',
        'lib64python3-devel',
        'lib64wayland-devel',
        'lib64xkbcommon-devel',
        'libinput-tools',
        'libnotify',
        'pkgconf-pkg-config',
        'python3-dbus',
        'python3-pip',
        'tkinter3',
        'unzip',
        'wayland-protocols-devel',
        'xset',
        'zenity',
    ],

    # NOTE: Do not add 'gnome-shell-extension-appindicator' to Fedora/RHELs.
    #       This will install extension but requires logging out of GNOME to activate.
    #       Also, installing DE-specific packages is probably a bad idea.
    'rhel-based': [
        'cairo-devel',
        'cairo-gobject-devel',
        'dbus-daemon',
        'dbus-devel',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator-gtk3',
        'libinput-utils',
        'libjpeg-turbo-devel',
        'libnotify',
        'libxkbcommon-devel',
        'python3-dbus',
        'python3-devel',
        'python3-pip',
        'python3-tkinter',
        'systemd-devel',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        # The 'xdg-open' and 'xdg-mime' utils were missing on CentOS Stream 10,
        # necessitating adding 'xdg-utils' as dependency. Very unusual.
        'xdg-utils',
        'xset',
        'zenity',
    ],

    'solus-based': [
        'gcc',
        'git',
        'libayatana-appindicator',
        'libcairo-devel',
        'libinput',
        'libnotify',
        'libxkbcommon-devel',
        'pip',
        'python3-dbus',
        'python3-devel',
        'python3-tkinter',
        # Solus 4.8 suddenly switched to "Polaris" repo, changed
        # package name from 'python-dbus-devel' to 'python3-dbus-devel'.
        # Solus distro quirks handler will check for available packages.
        'python3-dbus-devel',
        'python-gobject-devel',
        'systemd-devel',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'zenity',
    ],

    # NOTE: for openSUSE (Tumbleweed, not applicable to Leap):
    # How to get rid of the need to use specific version numbers in packages:
    # pkgconfig(packagename)>=N.nn (version symbols optional)
    # How to query a package to see what the equivalent pkgconfig(packagename) syntax would be:
    # rpm -q --provides packagename | grep -i pkgconfig
    'tumbleweed-based': [
        'cairo-devel',
        'dbus-1-daemon',
        'dbus-1-devel',
        'gcc',
        'git',
        'gobject-introspection-devel',
        'libappindicator3-devel',
        'libinput-tools',
        'libnotify-tools',
        'libxkbcommon-devel',
        # f'python{py_pkg_ver_str}-dbus-python-devel',
        'python3-dbus-python-devel',
        # f'python{py_pkg_ver_str}-devel',
        'python3-devel',
        # f'python{py_pkg_ver_str}-tk',
        'python3-tk',
        'systemd-devel',
        'tk',
        'typelib-1_0-AyatanaAppIndicator3-0_1',
        'unzip',
        'wayland-devel',
        'wayland-protocols-devel',
        'zenity',
    ],

    # Separately handled with distro quirks handlers for Debian and Ubuntu systems, due
    # to needing to assess availability on the system:
    # 'gir1.2-adw-1', 'gir1.2-gtk-4.0',
    # 'libgirepository1.0-dev', 'libgirepository-2.0-dev',
    'ubuntu-based': [
        'curl',
        'git',
        'gir1.2-ayatanaappindicator3-0.1',
        # New Ayatana appindicator glib package will be needed at some point:
        # Ref: https://github.com/AyatanaIndicators/libayatana-appindicator-glib
        # 'gir1.2-ayatanaappindicatorglib-2.0',
        'input-utils',
        'libcairo2-dev',
        'libdbus-1-dev',
        'libinput-tools',
        'libjpeg-dev',
        'libnotify-bin',
        'libsystemd-dev',
        'libwayland-dev',
        'libxkbcommon-dev',
        'python3-dbus',
        'python3-dev',
        'python3-pip',
        'python3-tk',
        'python3-venv',
        'unzip',
        'wayland-protocols',
        'zenity',
    ],

    # NOTE: Void's 'base-system' pulls in 'bash', but the official container images and
    # other minimal installs do not have it. Toshy's scripts need bash, see the Alpine note.
    'void-based': [
        'bash',
        'cairo-devel',
        'curl',
        'dbus-devel',
        'evtest',
        'gcc',
        'git',
        'libayatana-appindicator-devel',
        'libgirepository-devel',
        'libinput',
        'libnotify',
        'libxkbcommon-devel',
        'pkg-config',
        'python3-dbus',
        'python3-devel',
        'python3-pip',
        'python3-pkgconfig',
        'python3-tkinter',
        'unzip',
        'wayland-devel',
        'wayland-protocols',
        'wget',
        'xset',
        'zenity',
    ],

}

# Group-level extras: applied to every distro in the named group, before any
# distro-specific tweaks below.
extra_pkgs_for_distro_group_map = {
    # Add a 2-tuple (2 quoted items in parentheses, separated by a comma) with
    # group name, major version (or None) as the dict key, and
    # then a list (in brackets) of packages to be added as the dict value...
    # ('group_name', '9'): ['pkg1', 'pkg2', ...],
    # ('group_name', None): ['pkg1', 'pkg2', ...],
}

# Group-level removes: applied to every distro in the named group, before any
# distro-specific tweaks below.
remove_pkgs_for_distro_group_map = {
    # Add a 2-tuple (2 quoted items in parentheses, separated by a comma) with
    # group name, major version (or None) as the dict key, and
    # then a list (in brackets) of packages to be removed as the dict value...
    # ('group_name', '9'): ['pkg1', 'pkg2', ...],
    # ('group_name', None): ['pkg1', 'pkg2', ...],
}

# Distro-specific extras: applied only to the match distro ID, after group
# tweaks above
extra_pkgs_for_distro_id_map = {
    # Add a 2-tuple (2 quoted items in parentheses, separated by a comma) with
    # distro name (ID), major version (or None) as the dict key, and
    # then a list (in brackets) of packages to be added as the dict value...
    # ('distro_id', '22'): ['pkg1', 'pkg2', ...],
    # ('distro_id', None): ['pkg1', 'pkg2', ...],
}

# Distro-specific removes: applied only to the match distro ID, after group
# tweaks above
remove_pkgs_for_distro_id_map = {
    # Add a 2-tuple (2 quoted items in parentheses, separated by a comma) with
    # distro name (ID), major version (or None) as the dict key, and
    # then a list (in brackets) of packages to be removed as the dict value...
    # ('distro_id', '22'): ['pkg1', 'pkg2', ...],
    # ('distro_id', None): ['pkg1', 'pkg2', ...],
    ('centos', '7'): [
        'dbus-daemon',
        'gnome-shell-extension-appindicator',
        'libinput-utils',
    ],
    ('deepin', None): [
        'input-utils',
    ],
}

pip_pkgs   = [

    ############################################################################################
    # First section are packages needed directly by one or more Toshy components.

    "dbus-python",              # Python bindings for D-Bus IPC comms with desktop environments
    "lockfile",                 # Makes it easier to keep multiple apps/icons from appearing
    "psutil",                   # For checking running processes (window manager, KVM apps, ect.)

    # NOTE:
    # Pygobject was pinned to 3.44.1 (or earlier) in Python quirks handlers, to get through
    # the install on RHEL 8.x and clones, and earlier CentOS [Stream] distros. This started
    # causing installation problems in late 2025 distro releases (Debian/Ubuntu mainly).
    # Now it needs to be pinned for some distro versions to <=3.50.0, to allow it to still
    # work with systems that do not have girepository 2.0 packages yet.
    "pygobject",                # Python bindings for GObject/GTK (for tray icon and notifications)

    # NOTE: This was too much of a sledgehammer, changing both "program" and "command" strings
    # "setproctitle",             # Allows changing how the process looks in "top" apps

    "sv_ttk",                   # Modern-ish dark/light theme for tkinter GUI preferences app
    "systemd-python",           # Provides bindings to interact with systemd services and journal
    "tk",                       # For GUI preferences app
    "watchdog",                 # For setting observers on log files, preferences db file, etc.

    # NOTE: Version 1.5 of 'xkbcommon' introduced breaking API changes: XKB_CONTEXT_NO_SECURE_GETENV
    # https://github.com/sde1000/python-xkbcommon/issues/23
    # Need to pin version to less than v1.1 to avoid errors installing 'xkbcommon' on older distros.
    # TODO: Revisit this pinning in... 2028.
    "xkbcommon<1.1",            # Python binding for libxkbcommon (keyboard mapping library)

    # NOTE: WE CANNOT USE `xkbregistry` DUE TO CONFUSION AMONG SUPPORTING NATIVE PACKAGES
    # "xkbregistry",

    ############################################################################################
    # Everything below here is just to make the keymapper (xwaykeyz) install smoother, preventing
    # any terminal output that the user might mistake for an "error".

    "anyascii",                 # Transliterate Unicode to ASCII for non-US layout output fallback
    "appdirs",                  # Get appropriate platform-specific directories for app data/config
    "evdev",                    # Interface with Linux input system for keyboard/mouse event handling
    "i3ipc",                    # Interface with i3/sway window managers via their IPC protocol
    "inotify-simple",           # Monitor filesystem events
    "ordered-set",              # Set implementation that preserves insertion order (for key combos)

    # TODO: Check on 'python-xlib' project yearly to see if this bug is fixed:
    #   [AttributeError: 'BadRRModeError' object has no attribute 'sequence_number']
    # If the bug is fixed, remove pinning to v0.31 here.
    # But it does not appear that the bug is ever likely to be fixed.
    "python-xlib==0.31",        # Python interface to X11 library for X11 session support

    # NOTE: Capped at the newest tested release. The 0.4.19 scanner changed its output format, and
    # the generated protocol modules Toshy ships ('wlroots-dbus-service/protocols',
    # 'cosmic-dbus-service/protocols', 'polo-provider/protocols_scanner_*') are tied to the
    # library version.
    # Raise the cap only after testing a new release with the shipped modules. No lower bound on
    # purpose: old interpreters must still be able to install whatever release they can get.
    # Keep in step with 'pywaylandMaxVersion' in 'nix/toshy-runtime.nix' (the Nix runtime's guard).
    "pywayland<=0.4.19",        # Python bindings for Wayland display protocol
    "six"                       # Python 2/3 compatibility library (dependency for other packages)

]


def get_supported_distro_ids_lst():
    """Helper function to return the full list of distro IDs."""
    distro_list = []

    for group in distro_groups_map.values():
        distro_list.extend(group)

    return sorted(distro_list)


def get_supported_distro_ids_idx() -> str:
    """Utility function to return list of available distro names (IDs)"""
    distro_list: 'list[str]' = []

    for group in distro_groups_map.values():
        distro_list.extend(group)

    sorted_distro_list = sorted(distro_list)
    prev_char: str = sorted_distro_list[0][0]
    # start index with the initial letter
    distro_index = "\t" + prev_char.upper() + ": "
    line_length = len(distro_index)             # initial line length

    for distro in sorted_distro_list:
        if distro[0] != prev_char:
            distro_index = distro_index[:-2]    # remove last comma and space
            line_length -= 2
            distro_index += "\n\t" + distro[0].upper() + ": "
            line_length = len(distro[0]) + 2    # reset line length
            prev_char = distro[0]

        # Mark distros that use their own dedicated install path
        if distro in distros_with_own_install_path_lst:
            distro = distro + '^'

        next_distro_with_comma = distro + ", "
        if line_length + len(next_distro_with_comma) > 80:
            distro_index += "\n\t    "          # insert newline and tab/spaces for continuation
            line_length = len("\t    ")         # reset line length to indent size

        distro_index += next_distro_with_comma
        line_length += len(next_distro_with_comma)

    return distro_index[:-2]  # remove the last comma and space


def get_supported_distro_ids_cnt() -> int:
    """Utility function to return the total count of supported distro IDs."""
    return len(get_supported_distro_ids_lst())


def get_supported_distro_types_cnt() -> int:
    """Utility function to return the total count of supported distro types (not individual IDs)"""
    return len(distro_groups_map.keys())


def get_supported_pkg_managers_cnt() -> int:
    """Utility function to return the total count of package manager methods available."""
    return len([
        method for method in dir(PackageInstallDispatcher)
        if method.startswith('install_on_') and method.endswith('_distro')
    ])


def exit_with_invalid_distro_error(pkg_mgr_err=None):
    """Utility function to show error message and exit when distro is not valid"""
    print()
    error(f'ERROR: Installer does not know how to handle distro: "{env_ctx.DISTRO_ID}"')
    if pkg_mgr_err:
        error('ERROR: No valid package manager logic was encountered for this distro.')
    # print()
    # print(f'Try some options in "./{this_file_name} --help".')
    print()
    print(
        f'Try one of these with "--override-distro" option:'
        f'\n\n{get_supported_distro_ids_idx()}'
    )
    safe_shutdown(1)


def exit_with_nixos_guidance():
    """Utility function to show guidance and exit when running on NixOS"""
    print()
    error('ERROR: The standard install sequence cannot work on NixOS.')
    print()
    print(
        'NixOS has no supported package manager logic, and system-level setup\n'
        '(udev rules, groups, uinput module) must be managed declaratively in\n'
        'the NixOS system configuration, along with a Nix-provided Python\n'
        'runtime linked at:  ~/.local/state/toshy/runtime\n'
        '\n'
        'Once the runtime and system pieces are in place, set up all of the\n'
        f"user-level files with:  {this_file_word()} install-user-files"
        f"{given_options_text('install-user-files')}\n"
    )
    safe_shutdown(1)


# The exit status of a run that stopped on purpose, changed nothing and printed what to do
# instead (exit_with_steamos_guidance()). 'scripts/bootstrap.sh' tells it apart from a
# failure (status 1, or Python's own 1 for an uncaught exception, 2 for a usage error).
stopped_with_guidance_status    = 5


def exit_with_steamos_guidance():
    """Show the SteamOS install route and exit with stopped_with_guidance_status, from
    'install' on SteamOS (ID 'steamos', not overridden with '--override-distro'). Changes
    nothing."""
    scaffold_path = os.path.join(this_file_dir, 'nix', 'steamos-scaffold.sh')
    readme_path = os.path.join(this_file_dir, 'nix', 'README.md')
    print()
    error('ERROR: The standard install sequence does not apply on SteamOS. Nothing was changed.')
    print()
    print(
        "It installs native packages, which on SteamOS needs the read-only system turned\n"
        "off, and the next SteamOS update removes them again. Toshy installs on SteamOS\n"
        "with Nix instead: the Toshy runtime, the user files and the services then live in\n"
        "the home partition, which a SteamOS update keeps, and the read-only system stays\n"
        "as it is. It needs a password for your user, for sudo (SteamOS has none at first;\n"
        "set one with 'passwd').\n"
        "\n"
        "Start with this script, which writes a Home Manager configuration for Toshy and\n"
        "prints the remaining steps in order:\n"
        f"\n    bash {shell_word(scaffold_path)}\n"
        "\n"
        "If the Toshy runtime from Home Manager is in place already, the last step is:\n"
        f"\n    {this_file_word()} nix-install\n"
        "\n"
        f"The \"SteamOS\" section of {message_path(readme_path)} has the details.\n"
    )
    safe_shutdown(stopped_with_guidance_status)


def is_dnf_repo_enabled(repo_name):
    """
    Utility function that checks if a specified DNF repository is present and enabled.
    """
    try:
        native_pkg_installer.check_for_pkg_mgr_cmd('dnf')
        cmd_lst = ["dnf", "repolist", "enabled"]
        result = subprocess.run(cmd_lst, stdout=PIPE, stderr=PIPE,
                                universal_newlines=True, check=True)
        return repo_name.casefold() in result.stdout.casefold()
    except subprocess.CalledProcessError as proc_err:
        error(f"There was a problem checking if {repo_name} repo is enabled:\n{proc_err}")
        safe_shutdown(1)


def is_Leap_16_or_later():
    """True on openSUSE Leap 16 and later. Leap 15.x has Python 3.6 as its system 'python3', so
    Toshy uses the separate 'python311' packages there; Leap 16.0 has Python 3.13 as its system
    'python3' and no 'python311' packages. The major version is compared as a number; a version
    that is not a number is treated as Leap 15.x, as before."""
    if env_ctx.DISTRO_ID not in distro_groups_map['leap-based']:
        return False
    try:
        return int(env_ctx.distro_mjr_ver) >= 16
    except (TypeError, ValueError):
        return False


class DistroQuirksHandler:
    """
    Utility class to contain static methods for prepping specific distro variants that
    need some additional prep work before invoking the native package installer.
    """

    @staticmethod
    def add_available_deb_pkgs(pkg_list: list, description: str = "optional packages"):
        """
        Check which packages from a list exist in repos and add them to the install list.
        Provides informative output about what was found/not found.

        Args:
            pkg_list: List of package names to check
            description: Description for logging (e.g., "GTK4 GUI support packages")
        """
        if not pkg_list:
            return

        print(f"Checking availability of {description}...")

        available = []
        unavailable = []

        for pkg in pkg_list:
            if DistroQuirksHandler.deb_pkg_exists_in_repos(pkg):
                available.append(pkg)
            else:
                unavailable.append(pkg)

        if available:
            print(f"  Found and adding: {', '.join(available)}")
            cnfg.pkgs_for_distro += available

        if unavailable:
            print(f"  Not available (skipping): {', '.join(unavailable)}")

    @staticmethod
    def deb_pkg_exists_in_repos(pkg_name: str) -> bool:
        """
        Check if a package exists in Debian/Ubuntu repositories.

        Args:
            pkg_name: Package name to check (e.g., 'libgirepository-2.0-dev')

        Returns:
            True if package exists in repos, False otherwise
        """
        deb_distros = (
            distro_groups_map.get('debian-based', []) +
            distro_groups_map.get('ubuntu-based', [])
        )

        if env_ctx.DISTRO_ID not in deb_distros:
            return True  # Not a Debian/Ubuntu system, assume package handling is fine

        try:
            result = subprocess.run(
                ['apt-cache', 'show', pkg_name],
                stdout=DEVNULL, stderr=DEVNULL,
                timeout=5
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    @staticmethod
    def update_centos_repos_to_vault():
        """
        CentOS 7 was end of life on June 30, 2024
        Centos Stream 8 was end of builds on May 31, 2024

        https://mirrorlist.centos.org suddenly ceased to exist, making it impossible
        to install Toshy with the current setup.
        We need to fix the repos to continue being able to
        install on CentOS 7 and CentOS Stream 8

        Online advice for fixing this issue manually:
        sed -i s/mirror.centos.org/vault.centos.org/g /etc/yum.repos.d/*.repo
        sed -i s/^#.*baseurl=http/baseurl=http/g /etc/yum.repos.d/*.repo
        sed -i s/^mirrorlist=http/#mirrorlist=http/g /etc/yum.repos.d/*.repo
        """

        print('Updating CentOS repos to use the CentOS Vault...')
        call_attn_to_pwd_prompt_if_needed()
        repo_files              = glob.glob('/etc/yum.repos.d/*.repo')
        commands                = []

        # Keep statically using 'sudo' here because this is only used on old CentOS distros
        # No need to adapt to doas/run0 or Chimera's BSD userland utilities
        commands += [
            f"sudo sed -i 's/mirror.centos.org/vault.centos.org/g' {file_path}"
            for file_path in repo_files ]
        commands += [
            f"sudo sed -i 's/^#.*baseurl=http/baseurl=http/g' {file_path}"
            for file_path in repo_files ]
        commands += [
            f"sudo sed -i 's/^\\(mirrorlist=http\\)/#\\1/' {file_path}"
            for file_path in repo_files ]

        for command in commands:
            try:
                subprocess.run(command, shell=True, check=True)
                # print(f"Executed: {command}")
            except subprocess.CalledProcessError as e:
                print(f"Failed to execute: {command}\nError: {e}")
                safe_shutdown(1)  # Ensure safe_shutdown is adequately defined

        print("All repository files updated successfully.")

        # Now that repo URLs have been changed, we need to clear and refresh the cache
        # Seems unlikely that 'yum' would be removed, but 'dnf' is not pre-installed on CentOS 7.
        # We'll check for both before attempting to refresh caches, just to be safe.

        if shutil.which('yum'):
            try:
                subprocess.run([cnfg.priv_elev_cmd, 'yum', 'clean', 'all'], check=True)
                subprocess.run([cnfg.priv_elev_cmd, 'yum', 'makecache'], check=True)
                print("Yum cache has been refreshed.")
            except subprocess.CalledProcessError as e:
                error(f"Failed to refresh yum cache: \n\t{e}")
                safe_shutdown(1)

        if shutil.which('dnf'):
            try:
                subprocess.run([cnfg.priv_elev_cmd, 'dnf', 'clean', 'all'], check=True)
                subprocess.run([cnfg.priv_elev_cmd, 'dnf', 'makecache'], check=True)
                print("DNF cache has been refreshed.")
            except subprocess.CalledProcessError as e:
                error(f"Failed to refresh dnf cache: \n\t{e}")
                safe_shutdown(1)

    @staticmethod
    def handle_quirks_Alpine():
        """
        Guard clause for Alpine Linux: verify that eudev (not busybox mdev)
        is the active device manager before installing anything.

        Stock Alpine uses busybox mdev, which silently ignores everything in
        '/etc/udev/rules.d', so Toshy's udev rules (and therefore device
        access) would appear to install fine but never take effect. Alpine's
        'setup-desktop' script normally switches the system to eudev, so a
        typical desktop install passes this check without ever noticing it.

        Detect-only (not auto-fix): switching a system's device manager
        touches the sysinit runlevel, which is a bigger intervention than the
        installer should make on the user's behalf. When mdev is detected,
        bail out loudly with the exact one-line fix.
        """
        print('Doing prep/checks for Alpine-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['alpine-based']:
            error('Alpine quirks handler called, but this is not Alpine-based?')
            safe_shutdown(1)

        # Installer usually runs as a normal user, and sbin dirs are often
        # not in a non-root user's PATH, so give which() an explicit path.
        sbin_aware_path     = '/usr/sbin:/sbin:/usr/bin:/bin'
        udevadm_cmd         = shutil.which('udevadm', path=sbin_aware_path)

        # Check whether a 'udev' service is registered in any OpenRC runlevel
        # ('setup-devd udev' adds udev/udev-trigger/udev-settle to sysinit).
        udev_svc_registered = False
        try:
            result = subprocess.run(['rc-update', 'show', '-v'],
                                    stdout=PIPE, stderr=PIPE, universal_newlines=True)
            for line in result.stdout.splitlines():
                # Line format: " udev | sysinit" (service name is first token)
                fields = line.split('|')
                if not fields or not fields[0].strip() == 'udev':
                    continue
                if len(fields) > 1 and fields[1].strip():
                    udev_svc_registered = True
                    break
        except FileNotFoundError:
            # No 'rc-update' means this is not an OpenRC system after all;
            # leave the flag False and let the guard below explain.
            pass

        if udevadm_cmd and udev_svc_registered:
            print('Device manager check passed: eudev appears to be active.')
            return

        print()
        error('ERROR: Alpine appears to be using busybox mdev, not eudev.')
        error('Toshy requires udev rules support, which mdev does not provide.')
        error('The udev rules would install without error but never take effect.')
        error('')
        error('To switch this system to eudev, run this command and reboot:')
        error(f'    {cnfg.priv_elev_cmd} setup-devd udev')
        error('')
        error('Then re-run the Toshy setup script.')
        safe_shutdown(1)

    @staticmethod
    def handle_quirks_Arch():
        print('Doing prep/checks for Arch-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['arch-based']:
            error('Arch quirks handler called, but this is not Arch-based?')
            safe_shutdown(1)

        # The libinput CLI tools (libinput list-devices/debug-events and the
        # 'libinput-quirks' helper) were split out of the base 'libinput' package
        # into a separate 'libinput-tools' package around libinput 1.30. On a
        # lagging Arch derivative (e.g. older Manjaro) that package may not exist
        # as an install target yet, and a missing target aborts the whole batch
        # install. Pre-split, those same tools still ship inside 'libinput', which
        # is already present as a dependency of any graphical session. So we try
        # to install the separate package on its own first; if it can't be
        # installed, we drop it and continue. The runtime check in
        # 'toshy-libinput.sh' is the real backstop that warns loudly if the CLI
        # tools turn out to be genuinely missing later.
        libinput_tools_pkg = 'libinput-tools'

        if libinput_tools_pkg not in cnfg.pkgs_for_distro:
            return

        # Already installed? Leave it in the list; the main run skips installed pkgs.
        is_installed = subprocess.run(
            ['pacman', '-Q', libinput_tools_pkg], stdout=DEVNULL, stderr=DEVNULL
        ).returncode == 0
        if is_installed:
            return

        print(f"Attempting to install separate '{libinput_tools_pkg}' package...")
        cmd_lst = [cnfg.priv_elev_cmd, 'pacman', '-S', '--noconfirm', libinput_tools_pkg]
        result = subprocess.run(cmd_lst, stdout=DEVNULL, stderr=DEVNULL)

        if result.returncode == 0:
            # Installed cleanly; main run excludes it via the installed-pkg check.
            print(f"Installed '{libinput_tools_pkg}' successfully.")
            return

        # Could not install it — most likely not packaged yet on a lagging distro.
        # Drop it so the main batch install does not abort on a missing target.
        cnfg.pkgs_for_distro.remove(libinput_tools_pkg)
        print()
        print(fancy_str(
            f"  WARNING: Could not install '{libinput_tools_pkg}' — continuing without it.  ",
            'red', bold=True))
        print("  This package may not exist yet on a lagging Arch-based distro. The libinput")
        print("  CLI tools ship inside the base 'libinput' package on such systems (already")
        print("  present as a dependency). The Toshy libinput script will warn you later if")
        print("  the tools turn out to be genuinely missing. Continuing the install...")
        print()

    @staticmethod
    def handle_quirks_CentOS_7():
        print('Doing prep/checks for CentOS 7...')

        # Avoid trying to install 'python3-dbus' (native pkg) and 'dbus-python' (pip pkg)
        cnfg.pkgs_for_distro = [pkg for pkg in cnfg.pkgs_for_distro if 'dbus' not in pkg]
        cnfg.no_dbus_python = True

        native_pkg_installer.check_for_pkg_mgr_cmd('yum')
        yum_cmd_lst = [cnfg.priv_elev_cmd, 'yum', 'install', '-y']
        if py_interp_ver_tup >= (3, 8):
            print(f"Good, Python version is 3.8 or later: "
                    f"'{cnfg.py_interp_ver_str}'")
        else:
            # Check for SCL repo file presence
            scl_repo_files = [  '/etc/yum.repos.d/CentOS-SCLo-scl.repo',
                                '/etc/yum.repos.d/CentOS-SCLo-scl-rh.repo']
            scl_repo_present = all(os.path.exists(repo) for repo in scl_repo_files)

            if not scl_repo_present:
                try:
                    # This will install repo files that need to be fixed post-CentOS 7 EOL
                    scl_repo = ['centos-release-scl']
                    subprocess.run(yum_cmd_lst + scl_repo, check=True)
                    DistroQuirksHandler.update_centos_repos_to_vault()
                except subprocess.CalledProcessError as proc_err:
                    error(f'ERROR: (CentOS 7-specific) Problem installing SCL repo.\n\t')
                    safe_shutdown(1)

            try:
                py38_pkgs = [   'rh-python38',
                                'rh-python38-python-devel',
                                'rh-python38-python-tkinter',
                                'rh-python38-python-wheel-wheel'    ]
                subprocess.run(yum_cmd_lst + py38_pkgs, check=True)
                #
                # set new Python interpreter version and path to reflect what was installed
                cnfg.py_interp_path     = '/opt/rh/rh-python38/root/usr/bin/python3.8'
                cnfg.py_interp_ver_str  = '3.8'
                # avoid using systemd packages/services for CentOS 7
                cnfg.systemctl_present = False
            except subprocess.CalledProcessError as proc_err:
                print()
                error(f'ERROR: (CentOS 7-specific) Problem installing/enabling Python 3.8:'
                        f'\n\t{proc_err}')
                safe_shutdown(1)
        # use yum to install dnf package manager
        try:
            subprocess.run(yum_cmd_lst + ['dnf'], check=True)
        except subprocess.CalledProcessError as proc_err:
            print()
            error(f'ERROR: Failed to install DNF package manager.\n\t{proc_err}')
            safe_shutdown(1)

    @staticmethod
    def handle_quirks_CentOS_Stream_8():
        print('Doing prep/checks for CentOS Stream 8...')

        # Tell user to handle this with external script
        # self.update_centos_repos_to_vault()

        min_mnr_ver = cnfg.curr_py_rel_ver_mnr - 3           # check up to 2 vers before current
        max_mnr_ver = cnfg.curr_py_rel_ver_mnr + 3           # check up to 3 vers after current
        py_minor_ver_rng = range(max_mnr_ver, min_mnr_ver, -1)
        if py_interp_ver_tup < cnfg.curr_py_rel_ver_tup:
            print(f"Checking for appropriate Python version on system...")
            for check_py_minor_ver in py_minor_ver_rng:
                if shutil.which(f'python3.{check_py_minor_ver}'):
                    cnfg.py_interp_path = shutil.which(f'python3.{check_py_minor_ver}')
                    cnfg.py_interp_ver_str = f'3.{check_py_minor_ver}'
                    print(f'Found Python version {cnfg.py_interp_ver_str} available.')
                    break
            else:
                error(  f'ERROR: Did not find any appropriate Python interpreter version.')
                safe_shutdown(1)
        try:
            # for dbus-python
            subprocess.run([cnfg.priv_elev_cmd, 'dnf', 'install', '-y',
                            f'python{cnfg.py_interp_ver_str}-devel'], check=True)
            # for Toshy Preferences GUI app
            subprocess.run([cnfg.priv_elev_cmd, 'dnf', 'install', '-y',
                            f'python{cnfg.py_interp_ver_str}-tkinter'], check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f'ERROR: Problem installing necessary packages on CentOS Stream 8:'
                    f'\n\t{proc_err}')
            safe_shutdown(1)

    @staticmethod
    def handle_quirks_Chimera():
        """
        Detect Ayatana AppIndicator package availability on Chimera Linux and
        bail with clear manual recovery instructions if the package is not
        visible to apk.

        Why this is detect-only (not auto-fix):

        The 'libayatana-appindicator-devel' package was demoted from Chimera's
        'main/' repository to 'user/' following the upstream library
        deprecation in March 2025. Enabling the 'user/' repo via the
        'chimera-repo-user' metapackage gains visibility, but on Chimera that
        alone is not enough — package conflicts arise that require a full
        'apk upgrade' (and typically a reboot) to resolve cleanly. The Toshy
        installer should not be performing a full system upgrade and reboot
        on the user's behalf, so when the package is missing, this handler
        bails out with manual instructions.

        A successor library named 'libayatana-appindicator-glib' is on the
        horizon as a replacement. Chimera may eventually package it under
        either '-glib-devel' (matching their existing '-devel' convention)
        or just '-glib' (matching upstream verbatim). Both names are probed
        here as fallbacks ahead of any name change.
        """
        print('Doing prep/checks for Chimera-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['chimera-based']:
            error('Chimera quirks handler called, but this is not Chimera-based?')
            safe_shutdown(1)

        # Candidate package names in preference order:
        #   1. Original/current Chimera name
        #   2. Speculative successor with '-devel' suffix (Chimera convention)
        #   3. Speculative successor without suffix (matches upstream naming)
        appindicator_candidates = [
            'libayatana-appindicator-devel',
            'libayatana-appindicator-glib-devel',
            'libayatana-appindicator-glib',
        ]

        # The placeholder name in 'pkgs_for_distro' that gets swapped if the
        # resolved package name differs from the original.
        placeholder_pkg = 'libayatana-appindicator-devel'

        # File installed by the 'chimera-repo-user' metapackage. Its presence
        # indicates the user/ repo is already enabled.
        user_repo_marker = '/usr/lib/apk/repositories.d/11-repo-user.list'

        def apk_pkg_available(pkg_name):
            """Return True if pkg_name is visible to apk in any enabled repo."""
            cmd_lst = ['apk', 'search', '-e', pkg_name]
            try:
                result = subprocess.run(cmd_lst, stdout=PIPE, stderr=PIPE,
                                        universal_newlines=True, timeout=10)
            except (subprocess.TimeoutExpired, FileNotFoundError) as probe_err:
                print(f"  apk search for '{pkg_name}' failed: {probe_err}")
                return False
            # 'apk search -e' prints '<pkg_name>-<version>' on a hit, exits 0
            # in either case. Match the prefix to avoid accidental partial hits.
            for line in result.stdout.splitlines():
                if line.startswith(f'{pkg_name}-'):
                    return True
            return False

        def find_first_available(candidates):
            """Probe candidates in order, return first visible name or None."""
            for pkg in candidates:
                if apk_pkg_available(pkg):
                    return pkg
            return None

        def substitute_in_pkg_list(found_pkg):
            """Swap the placeholder name for the resolved name, if different."""
            if found_pkg == placeholder_pkg:
                return
            print(f"  Substituting '{found_pkg}' for '{placeholder_pkg}' in "
                    f"package list.")
            print('  NOTE: This is a speculative substitution — the successor '
                    'library may have API differences that affect runtime. If '
                    'the GUI tray icon misbehaves, this is a likely culprit.')
            cnfg.pkgs_for_distro = [
                found_pkg if pkg == placeholder_pkg else pkg
                for pkg in cnfg.pkgs_for_distro
            ]

        def print_candidates_tried():
            """Print the candidate package list that was probed."""
            print('  Candidate package names probed (in order):')
            for pkg in appindicator_candidates:
                print(f'    - {pkg}')

        def prompt_for_secret_code(secret_code):
            """
            Prompt the user to enter the secret code shown earlier in the
            message. Used as a "did you actually read this" gate. Returns
            after printing acknowledgement; does NOT shut down — the caller
            is responsible for that, since both branches still bail.
            """
            print()
            response = input(
                "Enter the secret code shown above to confirm you've "
                "read these instructions: "
            )
            if response == secret_code:
                print()
                info('Code matches. Follow the recovery steps above, '
                        'then re-run the Toshy installer.')
            else:
                print()
                error('Code does not match! Re-read the instructions above '
                        'and try the installer again.')

        def bail_user_repo_not_enabled():
            """
            User repo is not enabled — print full manual recovery sequence and
            bail. Includes 'apk upgrade' and reboot because enabling the user
            repo on Chimera typically surfaces conflicts that need a full
            upgrade to resolve cleanly.
            """
            secret_code = generate_secret_code()

            error('Required AppIndicator package not available in current repos.')
            print('')
            print('  This is a known issue specific to Chimera Linux:')
            print('')
            print("  Chimera's packaging policy split moved the AppIndicator")
            print("  library from the 'main/' repository to the 'user/'")
            print('  repository, following the upstream library deprecation in')
            print("  March 2025. Chimera's 'user/' repo is not enabled by")
            print('  default after a fresh install.')
            print('')
            print('  Additionally, simply enabling the user repository is not')
            print('  enough on Chimera — package conflicts arise that require')
            print("  a full 'apk upgrade' (and probably a reboot) to resolve")
            print('  cleanly. The Toshy installer should not be performing a')
            print("  full system upgrade and reboot on your behalf, so manual")
            print('  intervention is required.')
            print('')
            print(f"  >> Secret code for this run: '{secret_code}' "
                    "(you'll be prompted for it below) <<")
            print('')
            print('  To resolve, run these steps in order, then re-run the')
            print('  Toshy installer:')
            print('')
            print(f'    {cnfg.priv_elev_cmd} apk add chimera-repo-user')
            print(f'    {cnfg.priv_elev_cmd} apk update')
            print(f'    {cnfg.priv_elev_cmd} apk upgrade')
            print(f'    {cnfg.priv_elev_cmd} reboot')
            print('')
            print_candidates_tried()
            prompt_for_secret_code(secret_code)
            safe_shutdown(1)

        def bail_user_repo_enabled_but_missing():
            """
            User repo IS enabled but no candidate package is visible. Likely
            stale indexes or pending upgrades; could also indicate further
            packaging changes upstream of this handler.
            """
            secret_code = generate_secret_code()

            error('Required AppIndicator package not available, '
                    'despite user repo being enabled.')
            print('')
            print('  This issue stems from Chimera-specific packaging policies')
            print('  and recent changes around the AppIndicator library, not')
            print('  from a problem with Toshy itself.')
            print('')
            print('  The Chimera user repository is already enabled, but no')
            print('  AppIndicator package is visible. This may indicate stale')
            print('  package indexes, pending upgrades blocking visibility, or')
            print("  further changes to Chimera's AppIndicator packaging since")
            print('  this installer was last updated.')
            print('')
            print(f"  >> Secret code for this run: '{secret_code}' "
                    "(you'll be prompted for it below) <<")
            print('')
            print('  Try the following steps, then re-run the Toshy installer:')
            print('')
            print(f'    {cnfg.priv_elev_cmd} apk update')
            print(f'    {cnfg.priv_elev_cmd} apk upgrade')
            print(f'    {cnfg.priv_elev_cmd} reboot')
            print('')
            print_candidates_tried()
            print('')
            print('  If none of these candidates are available after the steps')
            print('  above, the upstream packaging may have changed further.')
            print('  Please file a Toshy issue including the output of:')
            print('    apk search libayatana-appindicator')
            prompt_for_secret_code(secret_code)
            safe_shutdown(1)

        # Probe with current repo configuration.
        print('  Probing apk for AppIndicator package availability...')
        found = find_first_available(appindicator_candidates)
        if found is not None:
            print(f"  Found '{found}' in currently enabled repos.")
            substitute_in_pkg_list(found)
            return

        # If we get here we're about to show a bail message, so flush the visual field:
        print('\n' * 10, end='')
        print('=' * 80)
        print()
        # Nothing visible — pick the appropriate bail message based on whether
        # the user repo is already enabled or not.
        if os.path.exists(user_repo_marker):
            bail_user_repo_enabled_but_missing()
        else:
            bail_user_repo_not_enabled()

    @staticmethod
    def handle_quirks_Debian():
        print('Doing prep/checks for Debian-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['debian-based']:
            error('Debian quirks handler called, but this is not Debian-based?')
            safe_shutdown(1)

        # Check for and add optional packages for GTK4 GUI support
        gtk4_packages = [
            'gir1.2-adw-1',             # For Adwaita/GTK4 GUI (Debian 12+, Ubuntu 22.04+)
            'gir1.2-gtk-4.0',           # For GTK4 GUI support (Debian 11+, Ubuntu 21.10+)
            'libgirepository1.0-dev',   # For PyGObject with girepository-1.0 (Debian <13, Ubuntu <24.04)
            'libgirepository-2.0-dev',  # For PyGObject with girepository-2.0 (Debian 13+, Ubuntu 24.04+)
        ]
        DistroQuirksHandler.add_available_deb_pkgs(gtk4_packages, "GTK4 GUI support packages")

        # The KWin script step needs 'kpackagetool6' (or '5'), which Plasma here pulls in
        # only as a Recommends: a desktop installed without recommends lacks it.
        if env_ctx.DESKTOP_ENV == 'kde' and env_ctx.DE_MAJ_VER in ['5', '6']:
            DistroQuirksHandler.add_available_deb_pkgs([f'kpackagetool{env_ctx.DE_MAJ_VER}'],
                                                        "the KWin script install tool")

        # This quirk is just for stock Debian with KDE, so it only checks for 'debian' as
        # distro ID, instead of DISTRO_ID in "debian-based". antiX and MX Linux use Debian's
        # own KDE packages and were detected as 'debian' until they got their own IDs.
        if env_ctx.DISTRO_ID in ['debian', 'antix', 'mxlinux'] and env_ctx.DESKTOP_ENV == 'kde':
            # Need to add 'kwin-addons' package to get "Large Icons" task switcher UI in KDE
            cnfg.pkgs_for_distro += ['kwin-addons']

    @staticmethod
    def handle_quirks_Leap():
        print('Doing prep/checks for Leap-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['leap-based']:
            error('Leap quirks handler called, but this is not Leap-based?')
            safe_shutdown(1)

        if is_Leap_16_or_later():
            # The Leap package list names the 'python311' packages that Leap 15.x needs.
            # Leap 16 and later use the system 'python3' packages instead.
            leap_15_py_prefix = 'python311'
            print(f"Leap 16 or later: using the system 'python3' packages "
                    f"instead of the '{leap_15_py_prefix}' ones.")
            cnfg.pkgs_for_distro = [
                'python3' + pkg[len(leap_15_py_prefix):]
                if pkg == leap_15_py_prefix or pkg.startswith(leap_15_py_prefix + '-')
                else pkg
                for pkg in cnfg.pkgs_for_distro
            ]

    @staticmethod
    def handle_quirks_RHEL_8_and_9():
        print('Doing prep/checks for RHEL 8/9 type distro...')

        def get_newest_python_version():
            """Utility function to find the latest Python available on RHEL 8 and 9 distro types"""
            # TODO: Add higher version if ever necessary (keep minimum 3.8)
            potential_versions = ['3.17', '3.16', '3.15', '3.14', '3.13',
                                    '3.12', '3.11', '3.10', '3.9', '3.8']

            for version in potential_versions:
                # check if the version is already installed
                if shutil.which(f'python{version}'):
                    cnfg.py_interp_path     = f'/usr/bin/python{version}'
                    cnfg.py_interp_ver_str  = version
                    break
                # try to install the corresponding packages
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']
                pkg_lst = [
                    f'python{version}',
                    f'python{version}-devel',
                    f'python{version}-pip',
                    f'python{version}-tkinter'
                ]
                try:
                    subprocess.run(cmd_lst + pkg_lst, check=True)
                    # if the installation succeeds, set the interpreter path and version
                    cnfg.py_interp_path     = f'/usr/bin/python{version}'
                    cnfg.py_interp_ver_str  = version
                    break
                except subprocess.CalledProcessError:
                    print(f'No match for potential Python version {version}.')
                    # if the installation fails, continue loop and check for next version in list
                    continue
            # NOTE: This 'else' is part of the 'for' loop above, not an 'if' condition! Don't indent!
            else:
                # if no suitable version was found, print an error message and exit
                error('ERROR: Did not find any appropriate Python interpreter version.')
                safe_shutdown(1)

            # Mitigate a RHEL 8.x problem reported by a user in these Toshy issue threads:
            # https://github.com/RedBearAK/toshy/issues/278 (Unprivileged user install on RHEL 8)
            # https://github.com/RedBearAK/toshy/issues/289 (Unable to install on RHEL 8)
            # Remove generically versioned pkgs "python3-devel", "python3-pip", "python3-tkinter",
            # but "python3-dbus" is the only "dbus" package available, so leave it.
            # Should prevent the installer from installing an older "python36-devel" package
            # alongside the newer python{version}-devel and related packages.
            # This function also used in RHEL 9, but this mitigation should be harmless.
            pkgs_to_remove = ["python3-devel", "python3-pip", "python3-tkinter"]
            cnfg.pkgs_for_distro = [pkg for pkg in cnfg.pkgs_for_distro if pkg not in pkgs_to_remove]

        is_CentOS               = env_ctx.DISTRO_ID == 'centos'

        is_RHEL_8               = (env_ctx.DISTRO_ID in distro_groups_map['rhel-based']
                                    and env_ctx.distro_mjr_ver in ['8'])
        is_RHEL_9               = (env_ctx.DISTRO_ID in distro_groups_map['rhel-based']
                                    and env_ctx.distro_mjr_ver in ['9'])

        if is_RHEL_8 and not is_CentOS:

            # for libappindicator-gtk3: sudo dnf install -y epel-release
            if not is_dnf_repo_enabled("epel"):
                try:
                    cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y', 'epel-release']
                    print("Installing and enabling EPEL repository...")
                    subprocess.run(cmd_lst, check=True)
                    cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'makecache']
                    subprocess.run(cmd_lst, check=True)
                except subprocess.CalledProcessError as proc_err:
                    print()
                    error(f'ERROR: Problem while adding "epel-release" repo.\n\t{proc_err}')
                    safe_shutdown(1)
            else:
                print("EPEL repository is already enabled.")

            # Why were we doing this AFTER the 'epel-release' install?
            # Because in RHEL 8 distros the 'epel-release' package installs '/usr/bin/crb' command!
            # Also the repo ends up being named 'powertools' for some reason.
            print("Enabling CRB (CodeReady Builder) repo...")
            if not is_dnf_repo_enabled('powertools'):
                # enable CRB repo on RHEL 8.x distros, but not CentOS Stream 8:
                cmd_lst = [cnfg.priv_elev_cmd, '/usr/bin/crb', 'enable']
                try:
                    subprocess.run(cmd_lst, check=True)
                    print("CRB (CodeReady Builder) repo now enabled. (Repo name: 'powertools'.)")
                except subprocess.CalledProcessError as proc_err:
                    print()
                    error(f'ERROR: Problem while enabling CRB repo.\n\t{proc_err}')
                    safe_shutdown(1)
            else:
                print("CRB (CodeReady Builder) repo is already enabled. (Repo name: 'powertools'.)")

            # Get a much newer Python version than the default 3.6 currently on RHEL 8 and clones
            get_newest_python_version()

        elif is_RHEL_9:

            print("Enabling CRB (CodeReady Builder) repo...")
            if not is_dnf_repo_enabled('crb'):
                # enable "CodeReady Builder" repo for 'gobject-introspection-devel' only on
                # RHEL 9.x and CentOS Stream 9:
                # sudo dnf config-manager --set-enabled crb
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'config-manager', '--set-enabled', 'crb']
                try:
                    subprocess.run(cmd_lst, check=True)
                    print("CRB (CodeReady Builder) repo now enabled.")
                except subprocess.CalledProcessError as proc_err:
                    print()
                    error(f'ERROR: Problem while enabling CRB repo:\n\t{proc_err}')
                    safe_shutdown(1)
            else:
                print("CRB (CodeReady Builder) repo is already enabled.")

            # for libappindicator-gtk3: sudo dnf install -y epel-release
            print("Installing and enabling EPEL repository...")
            if not is_dnf_repo_enabled("epel"):
                try:
                    cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y', 'epel-release']
                    subprocess.run(cmd_lst, check=True)
                    print("EPEL repository is now enabled.")
                    cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'makecache']
                    subprocess.run(cmd_lst, check=True)
                except subprocess.CalledProcessError as proc_err:
                    print()
                    error(f'ERROR: Problem while adding "epel-release" repo.\n\t{proc_err}')
                    safe_shutdown(1)
            else:
                print("EPEL repository is already enabled.")

            # Get a much newer Python version than the default 3.9 currently on
            # CentOS Stream 9, RHEL 9 and clones
            get_newest_python_version()

    @staticmethod
    def handle_quirks_RHEL_10():
        print('Doing prep/checks for RHEL 10 type distro...')

        print("Enabling CRB (CodeReady Builder) repo...")
        if not is_dnf_repo_enabled('crb'):
            try:
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'config-manager', '--set-enabled', 'crb']
                subprocess.run(cmd_lst, check=True)
                print("CRB (CodeReady Builder) repo now enabled.")
            except subprocess.CalledProcessError as proc_err:
                print()
                error(f'ERROR: Problem while enabling CRB repo:\n\t{proc_err}')
                safe_shutdown(1)
        else:
            print(f"CRB (CodeReady Builder) repo is already enabled.")

        # Command to install EPEL release package:
        # sudo dnf install https://dl.fedoraproject.org/pub/epel/epel-release-latest-10.noarch.rpm
        epel_10_rpm_url = 'https://dl.fedoraproject.org/pub/epel/epel-release-latest-10.noarch.rpm'

        # # DOES NOT WORK! The package is not found (yet)
        # # Normal 'epel-release' install command should work now on AlmaLinux 10, so
        # # we will substitute the standard package name for the URL. (Since June 2025)
        # if env_ctx.DISTRO_ID in ['almalinux']:
        #     epel_10_rpm = 'epel-release'
        #     print("Using standard 'epel-release' package install command...")
        # else:
        #     epel_10_rpm = epel_10_rpm_url
        #     print("Using URL at fedoraproject.org to install 'epel-release' package...")

        print("Installing and enabling EPEL 10 repository...")
        if not is_dnf_repo_enabled("epel"):
            try:
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y', epel_10_rpm_url]
                subprocess.run(cmd_lst, check=True)
                print("EPEL repository is now enabled.")
            except subprocess.CalledProcessError as proc_err:
                error(f"Problem installing the EPEL 10 repository:\n{proc_err}")
                safe_shutdown(1)
        else:
            print("EPEL repository is already enabled.")

        # The 'xset' command does not appear to be provided by any available
        # package in RHEL 10 distro types (e.g. AlmaLinux 10):
        pkgs_to_remove = ["xset"]
        cnfg.pkgs_for_distro = [pkg for pkg in cnfg.pkgs_for_distro if pkg not in pkgs_to_remove]

    @staticmethod
    def handle_quirks_Solus():
        print('Doing prep/checks for Solus-based distros...')

        result_new_pkg_name = subprocess.run(
            ['eopkg', 'search', '--no-color', 'python3-dbus-devel'],
            stdout=PIPE, stderr=PIPE, universal_newlines=True
        )

        result_old_pkg_name = subprocess.run(
            ['eopkg', 'search', '--no-color', 'python-dbus-devel'],
            stdout=PIPE, stderr=PIPE, universal_newlines=True
        )

        if result_new_pkg_name.stdout.startswith('python3-dbus-devel'):
            # New pkg name is available, no quirk to handle, so leave.
            print("Using new package name 'python3-dbus-devel'...")
            return

        elif result_old_pkg_name.stdout.startswith('python-dbus-devel'):
            # We got here because the new pkg name is not available,
            # and the older one is available, so substitute.
            print("Using old package name 'python-dbus-devel'...")
            cnfg.pkgs_for_distro = [
                'python-dbus-devel' if pkg == 'python3-dbus-devel' else pkg
                for pkg in cnfg.pkgs_for_distro
            ]
            return

        else:
            # We didn't find either pkg name and return, so we don't know what to do...
            error("Neither python3-dbus-devel nor python-dbus-devel found in Solus repos")
            print('Cannot continue due to missing package. Exiting...')
            safe_shutdown(1)

    @staticmethod
    def handle_quirks_Ubuntu():
        print('Doing prep/checks for Ubuntu-based distros...')

        # Make sure we only handle these quirks in the correct distros
        if env_ctx.DISTRO_ID not in distro_groups_map['ubuntu-based']:
            error('Ubuntu distro quirks handler called, but this is not Ubuntu-based?')
            safe_shutdown(1)

        # Check for and add optional packages for GTK4 GUI support
        gtk4_packages = [
            'gir1.2-adw-1',             # For Adwaita/GTK4 GUI (Debian 12+, Ubuntu 22.04+)
            'gir1.2-gtk-4.0',           # For GTK4 GUI support (Debian 11+, Ubuntu 21.10+)
            'libgirepository1.0-dev',   # For PyGObject with girepository-1.0 (Debian <13, Ubuntu <24.04)
            'libgirepository-2.0-dev',  # For PyGObject with girepository-2.0 (Debian 13+, Ubuntu 24.04+)
        ]
        DistroQuirksHandler.add_available_deb_pkgs(gtk4_packages, "GTK4 GUI support packages")

        # The KWin script step needs 'kpackagetool6' (or '5'), which Plasma here pulls in
        # only as a Recommends: a desktop installed without recommends lacks it.
        if env_ctx.DESKTOP_ENV == 'kde' and env_ctx.DE_MAJ_VER in ['5', '6']:
            DistroQuirksHandler.add_available_deb_pkgs([f'kpackagetool{env_ctx.DE_MAJ_VER}'],
                                                        "the KWin script install tool")


class NativePackageInstaller:
    """Object to handle tasks related to installing native packages"""
    def __init__(self) -> None:
        pass

    def check_for_pkg_mgr_cmd(self, pkg_mgr_cmd: str):
        """Make sure native package installer command exists before using it, or exit"""
        call_attn_to_pwd_prompt_if_needed()
        if not shutil.which(pkg_mgr_cmd):
            print()
            error(f'Package manager command ({pkg_mgr_cmd}) not available. Unable to continue.')
            safe_shutdown(1)

    def exit_with_pkg_install_error(self, proc_err):
        """shutdown with error message if there is a problem with installing package list"""
        print()
        error(f'ERROR: Problem installing package list for distro type:\n\t{proc_err}')
        safe_shutdown(1)

    def show_pkg_install_success_msg(self):
        # Have something come out even if package list is empty (like Arch after initial run)
        print('All necessary native distro packages are installed.')

    def install_pkg_list(self, cmd_lst, pkg_lst):
        """Install packages using the given package manager command list and package list."""

        # Extract the package manager command to check
        pkg_mgr_cmd = next((cmd for cmd in cmd_lst if cmd != 'sudo'), None)
        # If we couldn't extract the command, exit with an error
        if not pkg_mgr_cmd:
            error(f'No valid package manager command in provided command list:\n\t{cmd_lst}')
            safe_shutdown(1)

        call_attn_to_pwd_prompt_if_needed()
        self.check_for_pkg_mgr_cmd(pkg_mgr_cmd)

        # Execute the package installation command
        try:
            subprocess.run(cmd_lst + pkg_lst, check=True)
            # self.show_pkg_install_success_msg()
        except subprocess.CalledProcessError as proc_err:
            self.exit_with_pkg_install_error(proc_err)


def print_skipping_installed_pkg(pkg_name):
    """
    Utility function to print a formatted terminal message about
    skipping an already installed package. Used by multiple dispatched
    installer methods in PackageInstallDispatcher utility class.
    """
    print(fancy_str(f"  Skipping installed package: {pkg_name}", "green"))


class PackageInstallDispatcher:
    """
    Utility class to hold the static methods that will optionally invoke any necessary
    distro quirks handling, and then proceed to prep for and finally invoke the correct
    NativePackageInstaller command to install the appropriate support package list for
    the detected Linux distro.
    """

    ###########################################################################
    ###  TRANSACTIONAL-UPDATE DISTROS  ########################################
    ###########################################################################
    @staticmethod
    def install_on_transupd_distro():
        """utility function that gets dispatched for distros that use Transactional-Update"""

        def print_incomplete_setup_warning():
            """utility function to print the warning about rebooting and running setup again"""
            print()
            print('###############################################################################')
            print('############       WARNING: Toshy setup is NOT yet complete!       ############')
            print('###########      This distro type uses "transactional-update".      ###########')
            print('##########   You MUST reboot now to make native packages available.  ##########')
            print('#########  After REBOOTING, run the Toshy setup script a second time. #########')
            print('###############################################################################')

        if env_ctx.DISTRO_ID in distro_groups_map['microos-based']:
            print('Distro is openSUSE MicroOS/Aeon/Kalpa immutable. Using "transactional-update".')

            call_attn_to_pwd_prompt_if_needed()

            # Filter out packages that are already installed
            filtered_pkg_lst = []
            for pkg in cnfg.pkgs_for_distro:
                result = subprocess.run(["rpm", "-q", pkg], stdout=PIPE, stderr=PIPE)
                if result.returncode != 0:
                    filtered_pkg_lst.append(pkg)
                else:
                    print_skipping_installed_pkg(pkg)

            if filtered_pkg_lst:
                print(f'Packages left to install:\n{filtered_pkg_lst}')
                cmd_lst = [cnfg.priv_elev_cmd, 'transactional-update', '--non-interactive', 'pkg', 'in']
                native_pkg_installer.install_pkg_list(cmd_lst, filtered_pkg_lst)
                # might as well take care of user group and udev here, if rebooting is necessary.
                verify_user_groups()
                install_udev_rules()
                show_reboot_prompt()
                print_incomplete_setup_warning()
                safe_shutdown(0)
            else:
                print('All needed packages are already available. Continuing setup...')

    ###########################################################################
    ###  RPM-OSTREE DISTROS  ##################################################
    ###########################################################################
    @staticmethod
    def install_on_rpmostree_distro():
        """utility function that gets dispatched for distros that use RPM-OSTree"""
        if fedora_atomic_check()[0] == FEDORA_ROUTE_RPM_OSTREE:
            print('Distro is Fedora-type immutable. Using "rpm-ostree" instead of DNF.')

            call_attn_to_pwd_prompt_if_needed()

            # Filter out packages that are already installed
            filtered_pkg_lst = []
            for pkg in cnfg.pkgs_for_distro:
                result = subprocess.run(["rpm", "-q", pkg], stdout=PIPE, stderr=PIPE)
                if result.returncode != 0:
                    filtered_pkg_lst.append(pkg)
                else:
                    print_skipping_installed_pkg(pkg)

            if filtered_pkg_lst:
                if shutil.which('bootc') and booted_from_container_image():
                    # bootc marks a deployment with layered packages "incompatible" and its
                    # 'upgrade' (also the one its automatic update timer runs) then refuses.
                    # A deployment from an ostree ref (stock Silverblue) is never bootc's to
                    # upgrade, so the note would only confuse there.
                    print("Note: this system boots from a container image. Once packages are "
                            "layered, 'bootc upgrade' (and bootc's automatic updates) refuse to "
                            "run until 'rpm-ostree reset' removes them. Update this system with "
                            "'rpm-ostree upgrade' instead.")
                cmd_lst = [cnfg.priv_elev_cmd, 'rpm-ostree', 'install', '--idempotent',
                            '--allow-inactive', '--apply-live', '-y']
                native_pkg_installer.install_pkg_list(cmd_lst, filtered_pkg_lst)

    ###########################################################################
    ###  DNF DISTROS  #########################################################
    ###########################################################################
    @staticmethod
    def install_on_dnf_distro():
        """Utility function that gets dispatched for distros that use DNF package manager."""
        call_attn_to_pwd_prompt_if_needed()

        def install_on_fedora_based():
            # Fedora atomic systems never get here: install_distro_pkgs() sends them to
            # install_on_rpmostree_distro(), or (no 'rpm-ostree') to the image build, by
            # what fedora_atomic_check() decides.
            cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']
            native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

        def install_on_mageia_based():
            cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']
            native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

        # Define helper functions for specific distro installations
        def install_on_mandriva_based():
            cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']
            native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

        def install_on_pclinuxos_based():
            cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']
            native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

        def install_on_rhel_based():

            is_CentOS_7         = env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver == '7'
            is_CentOS_Stream_8  = env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver == '8'

            is_RHEL_8_or_9      = (env_ctx.DISTRO_ID in distro_groups_map['rhel-based']
                                    and env_ctx.distro_mjr_ver in ['8', '9'])
            is_RHEL_10          = (env_ctx.DISTRO_ID in distro_groups_map['rhel-based']
                                    and env_ctx.distro_mjr_ver in ['10'])

            # Native package install command can immediately proceed after prepping CentOS 7, so
            # this block that was all "if" layers has been changed to if/elif/elif logic. The
            # handling of CentOS Stream 8 was logically embedded in the RHEL 8/9 elif branch.
            # Changed because order-sensitive "if" layers could be broken by re-ordering.

            if True is False: pass

            elif is_CentOS_7:
                # Do prep steps specific to CentOS 7, then proceed to native install command
                DistroQuirksHandler.handle_quirks_CentOS_7()
            elif is_RHEL_8_or_9:
                if is_CentOS_Stream_8:
                    # Special prep steps must happen on CentOS Stream 8 before general RHEL 8 prep
                    DistroQuirksHandler.handle_quirks_CentOS_Stream_8()
                # Do prep steps for general RHEL 8/9 type distros (CentOS, AlmaLinux, Rocky, etc.)
                DistroQuirksHandler.handle_quirks_RHEL_8_and_9()
            elif is_RHEL_10:
                # Do prep steps for general RHEL 10 type distros (CentOS, AlmaLinux, Rocky, etc.)
                DistroQuirksHandler.handle_quirks_RHEL_10()

            # Package version repo conflict issues on CentOS 10 made installing difficult
            if env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver == '10':
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y', '--nobest']
            else:
                cmd_lst = [cnfg.priv_elev_cmd, 'dnf', 'install', '-y']

            native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

        # Dispatch installation sub-function based on DNF distro type
        if True is False:
            pass

        elif env_ctx.DISTRO_ID in distro_groups_map['fedora-based']:
            print("Calling installer dispatcher sub-method:"
                    f"\n  {install_on_fedora_based.__name__}")
            install_on_fedora_based()
        elif env_ctx.DISTRO_ID in distro_groups_map['mageia-based']:
            print("Calling installer dispatcher sub-method:"
                    f"\n  {install_on_mageia_based.__name__}")
            install_on_mageia_based()
        elif env_ctx.DISTRO_ID in distro_groups_map['mandriva-based']:
            print("Calling installer dispatcher sub-method:"
                    f"\n  {install_on_mandriva_based.__name__}")
            install_on_mandriva_based()
        elif env_ctx.DISTRO_ID in distro_groups_map['pclinuxos-based']:
            print("Calling installer dispatcher sub-method:"
                    f"\n  {install_on_pclinuxos_based.__name__}")
            install_on_pclinuxos_based()
        elif env_ctx.DISTRO_ID in distro_groups_map['rhel-based']:
            print("Calling installer dispatcher sub-method:"
                    f"\n  {install_on_rhel_based.__name__}")
            install_on_rhel_based()

        else:
            error(f"Distro {env_ctx.DISTRO_ID} is not supported by this installation script.")
            safe_shutdown(1)

    ###########################################################################
    ###  ZYPPER DISTROS  ######################################################
    ###########################################################################
    @staticmethod
    def install_on_zypper_distro():
        """utility function that gets dispatched for distros that use Zypper package manager"""
        native_pkg_installer.check_for_pkg_mgr_cmd('zypper')
        call_attn_to_pwd_prompt_if_needed()
        if env_ctx.DISTRO_ID in distro_groups_map['leap-based']:
            DistroQuirksHandler.handle_quirks_Leap()
        cmd_lst = [cnfg.priv_elev_cmd, 'zypper', '--non-interactive', 'install']
        native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

    ###########################################################################
    ###  APT DISTROS  #########################################################
    ###########################################################################
    @staticmethod
    def install_on_apt_distro():
        """utility function that gets dispatched for distros that use APT package manager"""

        # Install has been failing on several Debian/Ubuntu distros with broken dependencies.
        # So far: Deepin 25 alpha/preview, Linux Lite 7.2, Ubuntu Kylin 23.10, Zorin OS 16.x
        # There is no safe way to overcome the issue automatically. Repos are broken.

        # 'apt' command warns about "unstable CLI interface", so let's try 'apt-get'
        pkg_mgr_cmd = 'apt-get'
        native_pkg_installer.check_for_pkg_mgr_cmd(pkg_mgr_cmd)
        call_attn_to_pwd_prompt_if_needed()

        if env_ctx.DISTRO_ID in distro_groups_map['ubuntu-based']:
            DistroQuirksHandler.handle_quirks_Ubuntu()

        elif env_ctx.DISTRO_ID in distro_groups_map['debian-based']:
            DistroQuirksHandler.handle_quirks_Debian()

        cmd_lst = [cnfg.priv_elev_cmd, pkg_mgr_cmd, 'install', '-y']
        native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

    ###########################################################################
    ###  PACMAN DISTROS  ######################################################
    ###########################################################################
    @staticmethod
    def install_on_pacman_distro():
        """utility function that gets dispatched for distros that use Pacman package manager"""
        native_pkg_installer.check_for_pkg_mgr_cmd('pacman')
        call_attn_to_pwd_prompt_if_needed()

        # Resolve the libinput-tools / libinput package split before the batch install
        DistroQuirksHandler.handle_quirks_Arch()

        def is_pkg_installed_pacman(package):
            """utility function to help avoid 'reinstalling' existing packages on Arch"""
            result = subprocess.run(['pacman', '-Q', package], stdout=DEVNULL, stderr=DEVNULL)
            return result.returncode == 0

        pkgs_to_install = []
        for pkg in cnfg.pkgs_for_distro:
            if not is_pkg_installed_pacman(pkg):
                pkgs_to_install.append(pkg)
            else:
                print_skipping_installed_pkg(pkg)

        if pkgs_to_install:
            cmd_lst = [cnfg.priv_elev_cmd, 'pacman', '-S', '--noconfirm']
            native_pkg_installer.install_pkg_list(cmd_lst, pkgs_to_install)

    ###########################################################################
    ###  EMERGE DISTROS  ######################################################
    ###########################################################################
    @staticmethod
    def install_on_emerge_distro():
        """utility function that gets dispatched for distros that use emerge package manager"""

        native_pkg_installer.check_for_pkg_mgr_cmd('emerge')
        call_attn_to_pwd_prompt_if_needed()

        # Ensure required USE flags are set before emerging
        pkg_use_file = '/etc/portage/package.use/python-appindicator-introspection'

        use_flags_needed = {
            'dev-libs/libayatana-appindicator': 'introspection',
        }

        for pkg, flags in use_flags_needed.items():
            use_line = f'{pkg} {flags}'
            already_set = False
            if os.path.isfile(pkg_use_file):
                with open(pkg_use_file, 'r') as f:
                    for line in f:
                        if line.strip() == use_line:
                            already_set = True
                            break
            if not already_set:
                print(f"Setting USE flag for emerge: {use_line}")
                subprocess.run(
                    [cnfg.priv_elev_cmd, 'bash', '-c',
                        f'echo "{use_line}" >> {pkg_use_file}'],
                    check=True)

        equery_cmd              = shutil.which('equery')
        qlist_cmd               = shutil.which('qlist')

        def is_pkg_installed_emerge(package):
            """utility function to check if a package is already installed on Gentoo"""
            if qlist_cmd:
                # 'qlist' does not require superuser privileges, unlike 'equery'
                cmd_lst         = ['qlist', '-Iv', package]
                result          = subprocess.run(cmd_lst, stdout=DEVNULL, stderr=DEVNULL)
                return result.returncode == 0
            if equery_cmd:
                cmd_lst         = [cnfg.priv_elev_cmd, 'equery', 'list', package]
                result          = subprocess.run(cmd_lst, stdout=DEVNULL, stderr=DEVNULL)
                return result.returncode == 0
            return False

        pkgs_to_install = []
        if qlist_cmd or equery_cmd:
            if not qlist_cmd and equery_cmd:
                # 'equery' throws a big exception/traceback if run without superuser priveleges !!!
                call_attn_to_pwd_prompt_if_needed()
            for pkg in cnfg.pkgs_for_distro:
                if is_pkg_installed_emerge(pkg):
                    print_skipping_installed_pkg(pkg)
                else:
                    print(f'Package not installed, queuing: {pkg}')
                    pkgs_to_install.append(pkg)
        else:
            print('Unable to check for installed packages. Commands "qlist", "equery" not found.')
            pkgs_to_install     = list(cnfg.pkgs_for_distro)

        if pkgs_to_install:
            cmd_lst             = [cnfg.priv_elev_cmd, 'emerge', '--ask=n', '--quiet-build']
            native_pkg_installer.install_pkg_list(cmd_lst, pkgs_to_install)

    ###########################################################################
    ###  EOPKG DISTROS  #######################################################
    ###########################################################################
    @staticmethod
    def install_on_eopkg_distro():
        """utility function that gets dispatched for distros that use Eopkg package manager"""

        # Package name shifted on Solus 4.8, to 'python3-dbus-devel',
        # in migration from "Shannon" to "Polaris" repos.
        # Quirks handler checks for both new and old package names.
        if env_ctx.DISTRO_ID in distro_groups_map['solus-based']:
            DistroQuirksHandler.handle_quirks_Solus()

        native_pkg_installer.check_for_pkg_mgr_cmd('eopkg')
        call_attn_to_pwd_prompt_if_needed()

        dev_cmd_lst = [cnfg.priv_elev_cmd, 'eopkg', 'install', '-y', '-c']
        dev_pkg_lst = ['system.devel']
        print('Installing Solus system development prerequisites first...')
        native_pkg_installer.install_pkg_list(dev_cmd_lst, dev_pkg_lst)
        print('Now installing primary native package list for Solus...')
        cmd_lst = [cnfg.priv_elev_cmd, 'eopkg', 'install', '-y']
        native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

    ###########################################################################
    ###  MOSS DISTROS  ########################################################
    ###########################################################################
    @staticmethod
    def install_on_moss_distro():
        """utility function that gets dispatched for distros that use Moss package manager"""
        native_pkg_installer.check_for_pkg_mgr_cmd('moss')
        call_attn_to_pwd_prompt_if_needed()
        cmd_lst = [cnfg.priv_elev_cmd, 'moss', 'install', '--yes-all']
        native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

    ###########################################################################
    ###  XBPS DISTROS  ########################################################
    ###########################################################################
    @staticmethod
    def install_on_xbps_distro():
        """utility function that gets dispatched for distros that use xbps-install package manager"""
        native_pkg_installer.check_for_pkg_mgr_cmd('xbps-install')
        call_attn_to_pwd_prompt_if_needed()

        cmd_lst = [cnfg.priv_elev_cmd, 'xbps-install', '-Sy']
        native_pkg_installer.install_pkg_list(cmd_lst, cnfg.pkgs_for_distro)

    ###########################################################################
    ###  NIXOS (GUARD ONLY)  ##################################################
    ###########################################################################
    @staticmethod
    def install_on_nix_distro():
        """Guard method for NixOS: the normal native-package sequence never
        applies (the installer exits with guidance long before dispatch), so
        reaching this method means a sequencing bug. Fail loudly."""
        print()
        error('ERROR: The native package installer was dispatched for NixOS.')
        error('NixOS uses its own dedicated install path and should never')
        error('reach this point. See "nix/README.md" in the Toshy repo, and')
        error('please report this as an installer sequencing bug.')
        safe_shutdown(1)

    ###########################################################################
    ###  APK DISTROS  #########################################################
    ###########################################################################
    @staticmethod
    def install_on_apk_distro():
        """utility function that gets dispatched for distros that use APK package manager"""
        native_pkg_installer.check_for_pkg_mgr_cmd('apk')
        call_attn_to_pwd_prompt_if_needed()

        # Quirks handler guards against busybox mdev being the active device
        # manager (udev rules would be silently ignored), before anything installs.
        if env_ctx.DISTRO_ID in distro_groups_map['alpine-based']:
            DistroQuirksHandler.handle_quirks_Alpine()

        # Quirks handler resolves AppIndicator package name and enables user
        # repo if needed, before main install logic runs.
        if env_ctx.DISTRO_ID in distro_groups_map['chimera-based']:
            DistroQuirksHandler.handle_quirks_Chimera()

        def get_installed_packages_apk():
            """Get set of installed package names from apk"""
            try:
                # Using universal_newlines for Python 3.6 compatibility
                result = subprocess.run(['apk', 'list', '--installed', '--manifest'],
                                        stdout=PIPE, stderr=PIPE, universal_newlines=True, check=True)
                installed_packages = set()
                for line in result.stdout.splitlines():
                    if line.strip():
                        # With --manifest, format is: package-name version
                        pkg_name = line.split()[0]
                        installed_packages.add(pkg_name)
                return installed_packages
            except subprocess.CalledProcessError:
                return set()

        installed_packages = get_installed_packages_apk()
        pkgs_to_install = []

        for pkg in cnfg.pkgs_for_distro:
            if pkg not in installed_packages:
                pkgs_to_install.append(pkg)
            else:
                print_skipping_installed_pkg(pkg)

        if pkgs_to_install:
            # Install packages with --no-cache to avoid prompts about cache management
            cmd_lst = [cnfg.priv_elev_cmd, 'apk', 'add', '--no-cache', '--no-interactive']
            native_pkg_installer.install_pkg_list(cmd_lst, pkgs_to_install)


# Written by ostree's initramfs step on every system booted from an ostree deployment
# (Fedora Atomic desktops, CoreOS, IoT, bootc images). A module value so tests can point it
# at a file of their own.
ostree_booted_path = '/run/ostree-booted'

# The routes fedora_atomic_check() decides between.
FEDORA_ROUTE_RPM_OSTREE     = 'rpm-ostree'      # image-based, packages layered with 'rpm-ostree'
FEDORA_ROUTE_IMAGE_BUILD    = 'image-build'     # image-based, packages only from the image build
FEDORA_ROUTE_DNF            = 'dnf'             # package-based (or an override says so)
FEDORA_ROUTE_NONE           = 'not-fedora'      # not a Fedora-family distro ID


def fedora_atomic_check() -> 'tuple[str, str]':
    """Decide how this system gets its native packages if it is Fedora-family: layered with
    'rpm-ostree' (with the 'fedora-immutables' package list), only from the image build (an
    image-based system with no 'rpm-ostree', such as a bootc image), or with 'dnf'. Returns
    (route, reason): one of the FEDORA_ROUTE_* values, and one line for the installer's output.
    Every place that treats Fedora atomic systems differently asks this function.

    Fedora Atomic desktops (Silverblue, Kinoite, Sericea, Onyx, COSMIC) keep 'ID=fedora' in
    os-release and name themselves only in VARIANT_ID, so a list of IDs cannot find them.
    A Fedora-family ID on a system booted from ostree can: that is what the system is,
    whatever its variant is called. With 'rpm-ostree' there, packages are layered. Without
    it there is no way to add packages that survive a reboot: on a bootc system 'dnf' refuses
    a persistent install and offers only '--transient', which is lost at the next reboot, so
    the packages have to come from the image build. A distro ID in the 'fedora-immutables'
    list (Bazzite's own ID, or one given with '--override-distro') decides by itself, and any
    other '--override-distro' value is taken as given, without looking at the system.
    """
    distro_id = env_ctx.DISTRO_ID
    if distro_id in distro_groups_map['fedora-immutables']:
        return FEDORA_ROUTE_RPM_OSTREE, (f"distro ID '{distro_id}' is in the Fedora atomic "
                                            "list: using 'rpm-ostree'")
    if distro_id not in distro_groups_map['fedora-based']:
        return FEDORA_ROUTE_NONE, f"distro ID '{distro_id}' is not a Fedora-family ID"
    if cnfg.override_distro:
        return FEDORA_ROUTE_DNF, (f"distro ID '{distro_id}' was given with '--override-distro', "
                                    "so the system is not checked for ostree: using 'dnf'")
    if not os.path.exists(ostree_booted_path):
        return FEDORA_ROUTE_DNF, (f"distro ID '{distro_id}' and no '{ostree_booted_path}': "
                                    "a package-based system, using 'dnf'")
    seen = (f"distro ID '{distro_id}' (VARIANT_ID '{env_ctx.VARIANT_ID}'), "
            f"'{ostree_booted_path}' exists")
    rpm_ostree_path = shutil.which('rpm-ostree')
    if not rpm_ostree_path:
        bootc_path = shutil.which('bootc')
        managed_by = f", 'bootc' is at '{bootc_path}'" if bootc_path else ''
        return FEDORA_ROUTE_IMAGE_BUILD, (f"{seen}{managed_by} and no 'rpm-ostree' command "
                                            "was found: an image-based system whose packages "
                                            "can only come from its image build")
    return FEDORA_ROUTE_RPM_OSTREE, (f"{seen} and 'rpm-ostree' is at '{rpm_ostree_path}': "
                                        "an image-based system, using 'rpm-ostree'")


def is_fedora_atomic() -> 'bool':
    """True when fedora_atomic_check() finds an image-based Fedora system, whether its
    packages are layered with 'rpm-ostree' or come only from the image build."""
    return fedora_atomic_check()[0] in (FEDORA_ROUTE_RPM_OSTREE, FEDORA_ROUTE_IMAGE_BUILD)


# The distro groups whose systems get their packages with the system image (read-only or
# transactional), not from a package command run on the system itself.
image_based_distro_groups   = ('steamos-based', 'fedora-immutables', 'microos-based')


def on_image_based_system() -> 'bool':
    """True on SteamOS, openSUSE MicroOS/Aeon/Kalpa and a Fedora atomic system (by
    is_fedora_atomic()): the systems the installer already treats as image-based. False
    when the distro ID is not known."""
    distro_id = getattr(env_ctx, 'DISTRO_ID', None)
    if not distro_id:
        return False
    if any(distro_id in distro_groups_map[group_name] for group_name in image_based_distro_groups):
        return True
    return is_fedora_atomic()


# Seconds 'rpm-ostree status' gets to answer before booted_from_container_image() gives up.
# A module value so tests can shorten it.
rpm_ostree_status_timeout_s = 10


def booted_from_container_image() -> 'bool':
    """True when 'rpm-ostree status --json' says the booted deployment comes from a container
    image (it has a 'container-image-reference'). Only such a deployment is one 'bootc upgrade'
    and bootc's automatic update timer can upgrade, and layering packages makes bootc refuse
    it. A deployment from an ostree ref (stock Silverblue 45 installed from its ISO, which
    ships 'bootc') has an 'origin' instead, and 'bootc upgrade' refuses it with "No image
    source specified", layered or not. Readable without root, unlike 'bootc status'.
    No answer in time, a non-zero exit or output that is not the expected JSON counts as
    False: the note this decides is advice, and bootc's own refusal names 'rpm-ostree reset'.
    """
    try:
        result = subprocess.run(['rpm-ostree', 'status', '--json'], stdout=PIPE,
                                stderr=DEVNULL, timeout=rpm_ostree_status_timeout_s)
        if result.returncode != 0:
            return False
        status = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    if not isinstance(status, dict) or not isinstance(status.get('deployments'), list):
        return False
    for deployment in status['deployments']:
        if isinstance(deployment, dict) and deployment.get('booted') is True:
            image_ref = deployment.get('container-image-reference')
            return isinstance(image_ref, str) and bool(image_ref.strip())
    return False


def pkgs_missing_from_image() -> 'list[str]':
    """The packages of the 'fedora-immutables' list (built as the native package step builds
    it, without its output) that 'rpm -q' does not find on this system."""
    pkg_lst = build_distro_pkg_list('fedora-immutables', report=lambda *args, **kwargs: None)
    return [pkg for pkg in pkg_lst
            if subprocess.run(['rpm', '-q', pkg], stdout=DEVNULL, stderr=DEVNULL).returncode]


def exit_with_image_build_guidance(reason: 'str', missing_pkgs: 'list[str]'):
    """Stop on an image-based system that has no 'rpm-ostree' and lacks packages Toshy needs:
    say what the system is, why the installer will not install packages on it, and the ways
    forward, with the package list for the image build."""
    pkg_words = ' '.join(missing_pkgs)
    print()
    error("This is an image-based Fedora-family system without 'rpm-ostree' (a bootc image, "
            "for example). Unable to continue.")
    error(f"Fedora atomic check: {reason}.")
    error("The installer does not install native packages here: there is no 'rpm-ostree' to "
            "layer them, and 'dnf' can only put them in a temporary overlay that is lost at "
            "the next reboot.")
    error(f"The image lacks {len(missing_pkgs)} package(s) Toshy needs. Ways forward:")
    error("  1. Add them to the image build, for example with this Containerfile line:")
    print(f"       RUN dnf install -y {pkg_words}")
    error("     Boot the new image (on a bootc system: 'bootc switch' to it, or 'bootc "
            "upgrade', then reboot) and run the installer again: it finds the packages and "
            "goes on.")
    error("  2. If the image provides them in another way (other package names), run the "
            "installer again with '--skip-native'.")
    error("Nothing was changed.")
    safe_shutdown(1)


def refuse_missing_fedora_pkg_mgr():
    """Stop before the first change to the system (the GNOME extension step) when the
    package manager the native package step would use on a Fedora-family system is not
    there, instead of stopping at that step with the extensions already installed. An
    image-based system without 'rpm-ostree' goes on only when its image already has every
    package Toshy needs."""
    fedora_family = (distro_groups_map['fedora-based'] +
                        distro_groups_map['fedora-immutables'])
    if cnfg.skip_native or cnfg.unprivileged_user or env_ctx.DISTRO_ID not in fedora_family:
        return
    route, reason = fedora_atomic_check()
    if route == FEDORA_ROUTE_IMAGE_BUILD:
        missing_pkgs = pkgs_missing_from_image()
        if missing_pkgs:
            exit_with_image_build_guidance(reason, missing_pkgs)
        return
    pkg_mgr_cmd = 'rpm-ostree' if route == FEDORA_ROUTE_RPM_OSTREE else 'dnf'
    if shutil.which(pkg_mgr_cmd):
        return
    print()
    error(f"Package manager command '{pkg_mgr_cmd}' not available. Unable to continue.")
    error(f"Fedora atomic check: {reason}.")
    error("Nothing was changed. See the '--override-distro' and '--skip-native' options "
            "in the '--help' output.")
    safe_shutdown(1)


class PackageManagerGroups:
    """Container for package manager distro groupings and dispatch map"""

    def __init__(self):
        # Initialize empty package manager distro lists
        self.apk_distros        = []    # 'apk':                    Alpine/Chimera
        self.apt_distros        = []    # 'apt':                    Debian/Ubuntu
        self.dnf_distros        = []    # 'dnf':                    Fedora/Mageia/OpenMandriva/PCLinuxOS/RHEL
        self.emerge_distros     = []    # 'emerge':                 Gentoo
        self.eopkg_distros      = []    # 'eopkg':                  Solus
        self.moss_distros       = []    # 'moss':                   AerynOS (was Serpent OS)
        self.nix_distros        = []    # 'nix':                    NixOS (guard only)
        self.pacman_distros     = []    # 'pacman':                 Arch (BTW)
        self.rpmostree_distros  = []    # 'rpm-ostree':             Fedora atomic/immutables
        self.transupd_distros   = []    # 'transactional-update':   openSUSE Aeon/Kalpa/MicroOS
        self.xbps_distros       = []    # 'xbps-install':           Void
        self.zypper_distros     = []    # 'zypper':                 openSUSE Tumbleweed/Leap
        # Initialize empty package manager dispatch map
        self.dispatch_map       = None
        # Dispatch map method ensures lists are populated before creating map
        self.create_dispatch_map()

    def populate_lists(self):
        """Populate package manager distro lists from distro_groups_map"""

        try:

            # 'apk': Alpine/Chimera
            self.apk_distros            += distro_groups_map['alpine-based']
            self.apk_distros            += distro_groups_map['chimera-based']

            # 'apt': Debian/Ubuntu, ALT Linux (uses APT-RPM)
            self.apt_distros            += distro_groups_map['alt-based']
            self.apt_distros            += distro_groups_map['debian-based']
            self.apt_distros            += distro_groups_map['ubuntu-based']

            # 'dnf': Fedora/RHEL/OpenMandriva/PCLinuxOS
            self.dnf_distros            += distro_groups_map['fedora-based']
            self.dnf_distros            += distro_groups_map['mageia-based']
            self.dnf_distros            += distro_groups_map['mandriva-based']
            self.dnf_distros            += distro_groups_map['pclinuxos-based']
            self.dnf_distros            += distro_groups_map['rhel-based']

            # 'emerge': Gentoo
            self.emerge_distros         += distro_groups_map['gentoo-based']

            # 'eopkg': Solus
            self.eopkg_distros          += distro_groups_map['solus-based']

            # 'moss': AerynOS (was Serpent OS)
            self.moss_distros           += distro_groups_map['aerynos-based']

            # 'nix': NixOS (guard only; NixOS uses its own dedicated install path)
            self.nix_distros            += distro_groups_map['nixos-based']

            # 'pacman': Arch, BTW
            self.pacman_distros         += distro_groups_map['arch-based']

            # 'rpm-ostree': Fedora atomic/immutables
            self.rpmostree_distros      += distro_groups_map['fedora-immutables']

            # 'transactional-update': openSUSE MicroOS/Aeon/Kalpa
            self.transupd_distros       += distro_groups_map['microos-based']

            # 'xbps-install': Void
            self.xbps_distros           += distro_groups_map['void-based']

            # 'zypper': openSUSE Tumbleweed/Leap
            self.zypper_distros         += distro_groups_map['leap-based']
            self.zypper_distros         += distro_groups_map['tumbleweed-based']

        except (KeyError, TypeError) as key_err:
            error(f'Problem setting up package manager distro lists:\n\t{key_err}')
            safe_shutdown(1)

    def create_dispatch_map(self):
        """Create mapping of distro lists to their installer methods"""
        self.populate_lists()       # Make sure lists contain correct info before creating map
        self.dispatch_map = {
            tuple(self.apk_distros):        PackageInstallDispatcher.install_on_apk_distro,
            tuple(self.apt_distros):        PackageInstallDispatcher.install_on_apt_distro,
            tuple(self.dnf_distros):        PackageInstallDispatcher.install_on_dnf_distro,
            tuple(self.emerge_distros):     PackageInstallDispatcher.install_on_emerge_distro,
            tuple(self.eopkg_distros):      PackageInstallDispatcher.install_on_eopkg_distro,
            tuple(self.moss_distros):       PackageInstallDispatcher.install_on_moss_distro,
            tuple(self.nix_distros):        PackageInstallDispatcher.install_on_nix_distro,
            tuple(self.pacman_distros):     PackageInstallDispatcher.install_on_pacman_distro,
            tuple(self.rpmostree_distros):  PackageInstallDispatcher.install_on_rpmostree_distro,
            tuple(self.transupd_distros):   PackageInstallDispatcher.install_on_transupd_distro,
            tuple(self.xbps_distros):       PackageInstallDispatcher.install_on_xbps_distro,
            tuple(self.zypper_distros):     PackageInstallDispatcher.install_on_zypper_distro,
        }


def build_distro_pkg_list(pkg_group: 'str', report=print) -> 'list[str]':
    """The native package list for 'pkg_group' with the extras and removals for this
    distro and version applied. 'report' prints the steps (a no-op to build it quietly)."""
    # Use local variable for pkg list construction, to reduce type ambiguity
    local_pkgs_for_distro = copy.copy(pkg_groups_map[pkg_group])

    if not isinstance(local_pkgs_for_distro, list):
        error(f"Expected list for pkgs_for_distro, got "
                f"{type(local_pkgs_for_distro).__name__}.")
        safe_shutdown(1)

    # Add extra packages for the distro group and version
    for version in [env_ctx.distro_mjr_ver, None]:
        group_key = (pkg_group, version)
        if group_key in extra_pkgs_for_distro_group_map:
            report(f"Group key {group_key} matched in 'extra_pkgs_for_distro_group_map'.")
            local_pkgs_for_distro.extend(extra_pkgs_for_distro_group_map[group_key])
            report("Added package(s) to queue:")
            for pkg in extra_pkgs_for_distro_group_map[group_key]:
                report(f"\t'{pkg}'")
            report("All necessary extra group packages added to queue. Continuing...")

    # Remove packages for the distro group and version
    for version in [env_ctx.distro_mjr_ver, None]:
        group_key = (pkg_group, version)
        if group_key in remove_pkgs_for_distro_group_map:
            report(f"Group key {group_key} matched in 'remove_pkgs_for_distro_group_map'.")
            for pkg in remove_pkgs_for_distro_group_map[group_key]:
                if pkg in local_pkgs_for_distro:
                    local_pkgs_for_distro.remove(pkg)
                    report(f"Removing '{pkg}' from package list.")
            report("All incompatible group packages removed from package list. Continuing...")

    # Add extra packages for specific distros and versions
    for version in [env_ctx.distro_mjr_ver, None]:
        distro_key = (env_ctx.DISTRO_ID, version)
        if distro_key in extra_pkgs_for_distro_id_map:
            report(f"Distro key {distro_key} matched in 'extra_pkgs_for_distro_id_map'.")
            local_pkgs_for_distro.extend(extra_pkgs_for_distro_id_map[distro_key])
            report("Added package(s) to queue:")
            for pkg in extra_pkgs_for_distro_id_map[distro_key]:
                report(f"\t'{pkg}'")
            report("All necessary extra distro packages added to queue. Continuing...")

    # Remove packages for specific distros and versions
    for version in [env_ctx.distro_mjr_ver, None]:
        distro_key = (env_ctx.DISTRO_ID, version)
        if distro_key in remove_pkgs_for_distro_id_map:
            report(f"Distro key {distro_key} matched in 'remove_pkgs_for_distro_id_map'.")
            for pkg in remove_pkgs_for_distro_id_map[distro_key]:
                if pkg in local_pkgs_for_distro:
                    local_pkgs_for_distro.remove(pkg)
                    report(f"Removing '{pkg}' from package list.")
            report("All incompatible distro packages removed from package list. Continuing...")

    # Filter out systemd packages if systemctl is not present
    local_pkgs_for_distro = [
        pkg for pkg in local_pkgs_for_distro
        if cnfg.systemctl_present or 'systemd' not in pkg
    ]

    return local_pkgs_for_distro


def install_distro_pkgs():
    """Install needed packages from list for distro type"""
    print(f'\n\n§  Installing native packages for this distro type...\n{cnfg.separator}')

    # Fedora Atomic desktops keep the 'fedora' distro ID, so the ID alone cannot pick their
    # package list or package manager: fedora_atomic_check() decides for both.
    fedora_route, fedora_route_reason = fedora_atomic_check()
    if fedora_route != FEDORA_ROUTE_NONE:
        print(f"Fedora atomic check: {fedora_route_reason}.")

    if fedora_route == FEDORA_ROUTE_IMAGE_BUILD:
        # refuse_missing_fedora_pkg_mgr() stopped earlier unless the image has them all
        missing_pkgs = pkgs_missing_from_image()
        if missing_pkgs:
            exit_with_image_build_guidance(fedora_route_reason, missing_pkgs)
        print("The image already has every native package Toshy needs. Nothing to install.")
        show_task_completed_msg()
        return

    pkg_group = 'fedora-immutables' if fedora_route == FEDORA_ROUTE_RPM_OSTREE else None
    if pkg_group is None:
        for group, distros in distro_groups_map.items():
            if env_ctx.DISTRO_ID in distros:
                pkg_group = group
                break

    if pkg_group is None:
        print()
        print(f"ERROR: No list of packages found for this distro: '{env_ctx.DISTRO_ID}'")
        print(f'Installation cannot proceed without a list of packages. Sorry.')
        print(f'Try some options in "./{this_file_name} --help"')
        safe_shutdown(1)

    cnfg.pkgs_for_distro = build_distro_pkg_list(pkg_group)

    def call_installer_method(installer_method):
        """Utility function to call the installer function and handle post-call tasks."""
        if callable(installer_method):  # Ensure the passed method is callable
            print(f"Calling installer dispatcher method:\n  {installer_method.__name__}")
            installer_method()  # Call the function
            native_pkg_installer.show_pkg_install_success_msg()
            show_task_completed_msg()
        else:
            obj_name = getattr(installer_method, "__name__", str(installer_method))
            error(f"The provided installer_method argument is not a callable:\n {obj_name}")
            safe_shutdown(1)

    if fedora_route == FEDORA_ROUTE_RPM_OSTREE:
        call_installer_method(PackageInstallDispatcher.install_on_rpmostree_distro)
        return

    pkg_mgr_groups = PackageManagerGroups()

    # Determine the correct installation class method
    for distro_list, installer_method in pkg_mgr_groups.dispatch_map.items():
        if env_ctx.DISTRO_ID in distro_list:
            call_installer_method(installer_method)
            return
    # exit message in case there is no package manager distro list with distro name inside
    exit_with_invalid_distro_error(pkg_mgr_err=True)


#####################################################################################################
###   END OF NATIVE PACKAGE INSTALLER SECTION
#####################################################################################################


# The folder whose files '/etc/rc.modules' (run by 'rc.sysinit') reads, with '/etc/modprobe.preload',
# to load modules at boot on PCLinuxOS (SysVinit, Mandriva lineage); no boot script there reads
# '/etc/modules'. A stock PCLinuxOS initrd loads uinput already (its mkinitrd loads every module
# listed in 'modules.devname'); this file keeps the boot load from depending on how the initrd
# was built. Module-level so tests can point it at a scratch folder.
modprobe_preload_dir            = '/etc/modprobe.preload.d'


def configure_uinput_preload(preload_dir_path: 'str') -> 'bool':
    """Name 'uinput' in a file of its own, 'uinput', in 'preload_dir_path' (see
    'modprobe_preload_dir'). Returns True when that file names the module afterwards, False
    when the folder is missing or the file could not be checked or written. Checks and writes
    through the privilege command; changes nothing when the file already names the module."""
    if not isinstance(preload_dir_path, str) or not os.path.isdir(preload_dir_path):
        return False
    preload_conf_path = os.path.join(preload_dir_path, 'uinput')
    call_attn_to_pwd_prompt_if_needed()
    # List-form, NOT 'shell=True', to keep the doas 'persist' ticket valid (see comment in
    # file_contains_uinput in setup_uinput_module).
    try:
        check_result = subprocess.run([cnfg.priv_elev_cmd, 'grep', '-q', '-x', 'uinput',
                                        preload_conf_path], stdout=DEVNULL, stderr=DEVNULL)
    except OSError as os_err:
        error(f"Could not check '{preload_conf_path}':\n\t{os_err}")
        return False
    if check_result.returncode == 0:
        print(f"Already configured for modprobe.preload: '{preload_conf_path}'")
        return True
    try:
        subprocess.run([cnfg.priv_elev_cmd, 'tee', preload_conf_path], input='uinput\n',
                        universal_newlines=True, stdout=DEVNULL, check=True)
    except (subprocess.CalledProcessError, OSError) as write_err:
        error(f"Failed to write '{preload_conf_path}':\n\t{write_err}")
        return False
    print(f"Configured uinput for modprobe.preload: '{preload_conf_path}'")
    return True


def setup_uinput_module():
    """Load the uinput module and ensure it's persistent across reboots"""
    print(f'\n\n§  Checking status of "uinput" kernel module...\n{cnfg.separator}')

    # Step 1: Make sure uinput is loaded right now
    try:
        subprocess.check_output("lsmod | grep uinput", shell=True)
        print('The "uinput" module is already loaded.')
    except subprocess.CalledProcessError:
        print('The "uinput" module is not loaded, loading now...')
        call_attn_to_pwd_prompt_if_needed()
        try:
            subprocess.run([cnfg.priv_elev_cmd, 'modprobe', 'uinput'], check=True)
            print('Successfully loaded the "uinput" module.')
        except subprocess.CalledProcessError as proc_err:
            error(f"Failed to load the uinput module:\n\t{proc_err}")
            error(f'ERROR: Install failed.')
            safe_shutdown(1)

    # Step 2: Detect which init systems are available (not just currently running)
    # This matters for dual-init distros like MX Linux where user can choose at boot

    systemd_available = (
        cnfg.systemctl_present or
        os.path.exists('/lib/systemd/systemd') or
        os.path.exists('/usr/lib/systemd/systemd')
    )

    # Known dual-init distros that support both systemd and SysVinit
    dual_init_distros = ['mxlinux', 'antix']
    is_dual_init = env_ctx.DISTRO_ID in dual_init_distros

    # SysVinit is relevant if /etc/modules exists OR this is a known dual-init distro
    sysvinit_relevant = os.path.isfile('/etc/modules') or is_dual_init

    # Step 3: Check existing configurations and set up persistence
    print('Checking uinput module persistence configuration...')

    modules_load_dir    = '/etc/modules-load.d'
    uinput_conf_path    = os.path.join(modules_load_dir, 'uinput.conf')
    etc_modules_path    = '/etc/modules'

    systemd_configured  = False
    sysvinit_configured = False

    call_attn_to_pwd_prompt_if_needed()

    # Helper to check if uinput is configured in a file
    def file_contains_uinput(filepath, pattern='^uinput$'):
        """Check if file contains uinput configuration"""
        if not os.path.isfile(filepath):
            return False
        try:
            # List-form on purpose, NOT 'shell=True': opendoas keys its
            # 'persist' timestamp on the parent process's PID and start time
            # (see timestamp_path() in opendoas timestamp.c). A shell layer
            # gives doas a brand-new '/bin/sh' parent on every call, so the
            # ticket never matches and doas re-prompts for the password each
            # time (Alpine, Chimera). Direct exec keeps this Python process
            # as the stable parent. Same reasoning for other elevated
            # commands below and in install_udev_rules().
            cmd_lst = [cnfg.priv_elev_cmd, 'grep', '-q', pattern, filepath]
            subprocess.run(cmd_lst, check=True)
            return True
        except subprocess.CalledProcessError:
            return False

    # Helper to write uinput to a config file
    def write_uinput_config(filepath, append=False):
        """Write uinput to config file, optionally appending"""
        # List-form + 'input=' instead of a shell pipeline, to keep the doas
        # 'persist' ticket valid (see comment in file_contains_uinput above).
        cmd_lst = [cnfg.priv_elev_cmd, 'tee']
        if append:
            cmd_lst += ['-a']
        cmd_lst += [filepath]
        subprocess.run(cmd_lst, input='uinput\n', universal_newlines=True,
                        stdout=DEVNULL, check=True)

    # Check and configure systemd-style persistence
    if systemd_available:
        # Create the directory if it doesn't exist (handles AerynOS and similar)
        if not os.path.isdir(modules_load_dir):
            print(f"Creating directory: '{modules_load_dir}'")
            try:
                cmd_lst = [cnfg.priv_elev_cmd, 'mkdir', '-p', modules_load_dir]
                subprocess.run(cmd_lst, check=True)
            except subprocess.CalledProcessError as proc_err:
                error(f"Problem creating {modules_load_dir} directory:\n\t{proc_err}")
                # Don't exit - try sysvinit fallback if available

        if os.path.isdir(modules_load_dir):
            if file_contains_uinput(uinput_conf_path, 'uinput'):
                print(f'Already configured for systemd/OpenRC: {uinput_conf_path}')
                systemd_configured = True
            else:
                try:
                    write_uinput_config(uinput_conf_path, append=False)
                    print(f'Configured uinput for systemd/OpenRC: {uinput_conf_path}')
                    systemd_configured = True
                except subprocess.CalledProcessError as proc_err:
                    error(f"Failed to create {uinput_conf_path}:\n\t{proc_err}")

    # Check and configure SysVinit-style persistence
    if sysvinit_relevant:
        # For dual-init distros, create /etc/modules if it doesn't exist
        if is_dual_init and not os.path.isfile(etc_modules_path):
            print(f"Creating file for dual-init compatibility: '{etc_modules_path}'")
            try:
                # List-form for doas 'persist' consistency (see comment in
                # file_contains_uinput above). Currently only reachable on
                # sudo-based dual-init distros, but this uses the generic
                # elevation command, so it should not carry the shell layer.
                cmd_lst = [cnfg.priv_elev_cmd, 'touch', etc_modules_path]
                subprocess.run(cmd_lst, check=True)
            except subprocess.CalledProcessError as proc_err:
                error(f"Problem creating {etc_modules_path}:\n\t{proc_err}")

        if os.path.isfile(etc_modules_path):
            if file_contains_uinput(etc_modules_path):
                print(f'Already configured for SysVinit: {etc_modules_path}')
                sysvinit_configured = True
            else:
                try:
                    write_uinput_config(etc_modules_path, append=True)
                    print(f'Configured uinput for SysVinit: {etc_modules_path}')
                    sysvinit_configured = True
                except subprocess.CalledProcessError as proc_err:
                    error(f"Failed to update {etc_modules_path}:\n\t{proc_err}")

    # PCLinuxOS reads '/etc/modprobe.preload.d' at boot, not '/etc/modules' (see modprobe_preload_dir)
    preload_configured  = False
    if not systemd_available:
        preload_configured = configure_uinput_preload(modprobe_preload_dir)

    # Step 4: Report final status
    if systemd_configured or sysvinit_configured or preload_configured:
        print("Module is available now and configured to load automatically after reboots.")
        if is_dual_init:
            configured_locations = []
            if systemd_configured:
                configured_locations.append('systemd')
            if sysvinit_configured:
                configured_locations.append('SysVinit')
            print(f"  Dual-init distro: configured for {' and '.join(configured_locations)}")
    else:
        warn("WARNING: Could not configure the uinput module to load at boot!")
        warn("You may need to manually load the uinput module after each reboot.")
        warn("You can do this with: sudo modprobe uinput")

    show_task_completed_msg()


def reload_udev_rules():
    """utility function to reload udev rules in case of changes to rules file"""
    try:
        call_attn_to_pwd_prompt_if_needed()
        cmd_lst_reload                 = [cnfg.priv_elev_cmd, 'udevadm', 'control', '--reload-rules']
        subprocess.run(cmd_lst_reload, check=True)
        cmd_lst_trigger                 = [cnfg.priv_elev_cmd, 'udevadm', 'trigger']
        subprocess.run(cmd_lst_trigger, check=True)
        print('Reloaded the "udev" rules successfully.')
    except subprocess.CalledProcessError as proc_err:
        print(f'Failed to reload "udev" rules:\n\t{proc_err}')
        enable_prompt_for_reboot('udev')


def file_matches_with_privileges(file_path: 'str', wanted: 'bytes') -> 'tuple[bool | None, str]':
    """Compare a file the user cannot read (a folder only root may search, such as the
    'drwx------' '/etc/udev/rules.d' of antiX, or a file only root may read) with the wanted
    content, through the privilege command and 'cmp', which reads the wanted content from
    stdin. Only the exit status of 'cmp' counts, so a notice the privilege command prints on
    stdout cannot change the answer, as it could when the file was read with 'cat'. Returns
    (True, '') when the file holds the wanted content, (False, '') when it differs, and
    (None, error text) when the file is missing or cannot be read even with privileges, or
    the privilege command itself failed; a caller never takes None as "the content is
    right". 'cmp -s' prints nothing, not even its own errors, so exit status 1 counts as
    "differs" only with nothing on stderr: the privilege command also exits with 1 when it
    fails (a wrong password, 'cmp' not installed) and says why on stderr."""
    call_attn_to_pwd_prompt_if_needed()
    # List-form, NOT 'shell=True', to keep the doas 'persist' ticket valid (see comment
    # in file_contains_uinput in setup_uinput_module).
    cmd_lst = [cnfg.priv_elev_cmd, 'cmp', '-s', '-', file_path]
    result = subprocess.run(cmd_lst, input=wanted, stdout=DEVNULL, stderr=PIPE)
    err_text = result.stderr.decode('utf-8', errors='replace').strip()
    if result.returncode == 0:
        return True, ''
    if result.returncode == 1 and not err_text:
        return False, ''
    if not err_text:
        err_text = (f"'cmp' exited with status {result.returncode}: the file is missing "
                    f"or cannot be read")
    return None, err_text


# The udev rules folder, module-level so tests can point it at a scratch folder.
udev_rules_dir                  = '/etc/udev/rules.d'


def install_udev_rules():
    """Set up `udev` rules file to give user/keymapper process access to uinput"""
    print(f'\n\n§  Installing "udev" rules file for keymapper...\n{cnfg.separator}')

    rules_dir                   = udev_rules_dir

    # systemd init systems can use the 'uaccess' tag to set owner of device to current user,
    # but this also requires the rules file to be lexically earlier than '73-'. Trying '70-'.
    rules_file                  = '70-toshy-keymapper-input.rules'
    rules_file_path             = os.path.join(rules_dir, rules_file)

    # older DEPRECATED '90-' rules file name, must be removed if found
    old_rules_file              = '90-toshy-keymapper-input.rules'          # DEPRECATED
    old_rules_file_path         = os.path.join(rules_dir, old_rules_file)

    # Check if the /etc/udev/rules.d directory exists, if not, create it
    if not os.path.exists(rules_dir):
        print(f"Creating directory: '{rules_dir}'")
        try:
            call_attn_to_pwd_prompt_if_needed()
            cmd_lst = [cnfg.priv_elev_cmd, 'mkdir', '-p', rules_dir]
            subprocess.run(cmd_lst, check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f"Problem while creating udev rules folder:\n\t{proc_err}")
            safe_shutdown(1)

    setfacl_path                = shutil.which('setfacl')
    acl_rule                    = ''

    if setfacl_path is not None:
        acl_rule                = f', RUN+="{setfacl_path} -m g::rw /dev/uinput"'
    new_rules_content           = (
        'SUBSYSTEM=="input", GROUP="input", MODE="0660", TAG+="uaccess"\n'
        'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", ' # No line break here!
        f'TAG+="uaccess"{acl_rule}\n'
    )

    def rules_file_missing_or_content_differs(after_write=False):
        try:
            with open(rules_file_path, 'r') as file:
                return file.read() != new_rules_content
        except (FileNotFoundError, NotADirectoryError):
            return True
        except PermissionError:
            # The user may not search the folder (antiX ships it 'drwx------ root root')
            # or read the file, so 'missing' and 'unreadable' look the same from here.
            # Compare it with privileges; a file that cannot be read even so "differs".
            matches, err_text = file_matches_with_privileges(rules_file_path,
                                                                new_rules_content.encode())
            if matches is None:
                if after_write:
                    error(f"Could not read '{rules_file_path}' back with "
                            f"'{cnfg.priv_elev_cmd}':\n\t{err_text or 'No error output'}")
                return True
            return not matches
        except IOError as io_err:
            error(f"Error reading file '{rules_file_path}':\n\t{io_err}")
            error("Rules file exists but cannot be read. File corrupted?")
            safe_shutdown(1)

    # Only write the file if it doesn't exist or its contents are different from current rule
    if rules_file_missing_or_content_differs():
        # List-form, NOT 'shell=True', to keep the doas 'persist' ticket
        # valid (see comment in file_contains_uinput in setup_uinput_module).
        # No stdout redirect: tee echoing the rules content is intentional,
        # displaying it under the header printed just below.
        cmd_lst                 = [cnfg.priv_elev_cmd, 'tee', rules_file_path]
        try:
            call_attn_to_pwd_prompt_if_needed()
            print(f'Using these "udev" rules for "uinput" device: ')
            print()
            subprocess.run(cmd_lst, input=new_rules_content.encode(), check=True)
            if not rules_file_missing_or_content_differs(after_write=True):
                print()
                print(f'Toshy "udev" rules file successfully installed.')
                reload_udev_rules()
            else:
                error(f'Toshy "udev" rules file install failed.')
                safe_shutdown(1)
        except subprocess.CalledProcessError as proc_err:
            print()
            error(f'ERROR: Problem while installing "udev" rules file for keymapper.\n')
            err_output: bytes = proc_err.output  # Type hinting the error output variable
            # Deal with possible 'NoneType' error output
            error(f'Command output:\n{err_output.decode() if err_output else "No error output"}')
            print()
            error(f'ERROR: Toshy install failed.')
            safe_shutdown(1)
    else:
        print(f'Correct "udev" rules already in place.')

    # remove older '90-' rules file (cannot use 'uaccess' tag unless processed earlier than '73-')
    if os.path.exists(old_rules_file_path):
        try:
            call_attn_to_pwd_prompt_if_needed()
            print(f'Removing old udev rules file: {old_rules_file}')
            subprocess.run([cnfg.priv_elev_cmd, 'rm', old_rules_file_path], check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f'ERROR: Problem while removing old udev rules file:\n\t{proc_err}')

    show_task_completed_msg()


def install_libinput_dwt_quirk():
    """
    Install the libinput disable-while-typing (DWT) quirk for the xwaykeyz
    virtual keyboard.

    Marks the virtual keyboard as 'internal' so libinput can pair it with the
    internal touchpad for disable-while-typing (palm rejection). Harmless on
    desktops (no touchpad means DWT has nothing to pair with). Or if an external
    physical keyboard is used at the same time as an internal touchpad, the
    external physical keyboard will be treated like an internal keyboard as
    its input gets sent through the virtual keyboard device. So, this is
    potentially beneficial even for the edge case with an external keyboard.

    Idempotent — the underlying script checks whether the quirk is already
    installed and exits cleanly if so.
    """
    print(f'\n\n§  Installing libinput disable-while-typing quirk for virtual keyboard...\n'
            f'{cnfg.separator}')

    script_path = os.path.join(this_file_dir, 'scripts', 'bin', 'toshy-libinput.sh')

    if not os.path.isfile(script_path):
        error(f'Cannot find toshy-libinput.sh at: {script_path}')
        print('Skipping DWT quirk installation.')
        return

    # Check if already installed (no elevation needed, exit code 0 = installed)
    cmd_lst     = ['bash', script_path, 'check-quirk']
    skipped_count = len(skipped_tasks_lst)
    result      = run_unless_missing(subprocess.run, cmd_lst, 'the libinput DWT quirk',
                                        stdout=PIPE, stderr=PIPE, universal_newlines=True)
    if result is None:
        print('Continuing with setup...')
        show_task_completed_msg(skipped_count)
        return

    if result.returncode == 0:
        print('DWT quirk is already installed. Nothing to do.')
        show_task_completed_msg()
        return

    # Install the quirk (elevated so the script sees EUID 0 and runs directly). On an
    # image-based system, the script leaves out its package install hints.
    cmd_lst     = [cnfg.priv_elev_cmd, 'bash', script_path, 'install-quirk']
    if on_image_based_system():
        cmd_lst.append('--image-based-system')
    result      = subprocess.run(cmd_lst, universal_newlines=True)

    if result.returncode != 0:
        error('Failed to install the libinput DWT quirk.')
        print('You can install it manually later with: toshy-libinput install-quirk')
        print('Continuing with setup...')
        return

    # If we get here it means we installed the libinput quirk. It takes effect when the
    # compositor starts again (log out and back in, or reboot), and only matters with a
    # touchpad: the closing lines show a notice for it (show_touchpad_quirk_notice), not
    # the reboot banner.
    cnfg.dwt_quirk_installed    = True

    show_task_completed_msg()


# Paths of the group files, module-level so tests can point them at scratch files.
etc_group_path                  = '/etc/group'
lib_group_path                  = '/usr/lib/group'


def group_exists_in_etc_group(group_name):
    """Utility function to check if the group exists in /etc/group file, as the shadow tools
    ('groupadd', 'usermod') see it: a line, split on '\n' only, that starts with the name
    and ':' at column 0. A CR is data here, as it is to those tools."""
    try:
        with open(etc_group_path, 'rb') as f:
            etc_group_bytes = f.read()
    except FileNotFoundError:
        error(f'Warning: /etc/group file not found. Cannot add "{group_name}" group.')
        safe_shutdown(1)
    name_prefix = group_name.encode('utf-8') + b':'
    return any(line.startswith(name_prefix) for line in etc_group_bytes.split(b'\n'))


def group_exists_in_usr_lib_group(group_name):
    """Utility function to check if the group exists in the image-provided '/usr/lib/group'
    file (Fedora atomic and bootc systems, read through 'nss-altfiles', which skips
    whitespace before the name as glibc does). Only decides whether the image-based route
    runs; the GID comes from the system resolver, or from lib_group_file_gid() when the
    resolver does not report the group."""
    try:
        with open(lib_group_path, 'rb') as f:
            lib_group_bytes = f.read()
    except OSError:
        return False
    name_prefix = group_name.encode('utf-8') + b':'
    return any(line.lstrip(b' \t\v\f\r').startswith(name_prefix)
                for line in lib_group_bytes.split(b'\n'))


def etc_group_lines_hidden_from_shadow(group_name):
    """'/etc/group' lines (line number, text) that the system resolver reads as 'group_name'
    but the shadow tools do not: whitespace before the name, which glibc skips and
    'groupadd' and 'usermod' do not. Only used to explain a failure."""
    try:
        with open(etc_group_path, 'rb') as f:
            etc_group_bytes = f.read()
    except OSError:
        return []
    name_prefix = group_name.encode('utf-8') + b':'
    return [(line_nbr, line.decode('utf-8', errors='replace'))
            for line_nbr, line in enumerate(etc_group_bytes.split(b'\n'), start=1)
            if not line.startswith(name_prefix)
            and line.lstrip(b' \t\v\f\r').startswith(name_prefix)]


def explain_hidden_group_lines(group_name):
    """Name each '/etc/group' line that probably explains a group the shadow tools cannot
    see. Returns True when one was named."""
    hidden_lines = etc_group_lines_hidden_from_shadow(group_name)
    for line_nbr, line in hidden_lines:
        error(f"'/etc/group' line {line_nbr} ({line!a}) has whitespace before the name "
                f"{group_name!a}. The shadow tools ('groupadd', 'usermod') do not read it as "
                "that group, while glibc does. Remove that whitespace, then run the installer "
                "again.")
    return bool(hidden_lines)


# Highest GID accepted: 4294967295 is (gid_t) -1, which means "no group" to the tools.
lib_group_gid_max               = 4294967294

# Host tools that answer group questions are taken from these folders only: the installer's
# own Python can be a Nix build that cannot load the host's NSS modules ('nss-altfiles'),
# so neither it nor a child of the same interpreter can stand in for the host's resolver.
host_tool_dirs                  = ['/usr/bin', '/bin', '/usr/sbin', '/sbin']
host_tool_timeout_secs          = 10        # limit for one answer
host_tool_notice_secs           = 2         # a longer wait is announced
host_tool_reap_secs             = 2         # wait for a killed tool to exit
host_tool_exit_grace_secs       = 0.5       # read left in the pipe after the tool exited
host_tool_poll_secs             = 0.1       # how often a running tool's exit is checked
host_tool_output_max            = 1024 * 1024   # bytes of output read from one answer
host_tools_timed_out            = set()     # tools that hit the limit once: not asked again


def ascii_digits_value(text: 'str', max_digits: 'int' = 10):
    """int(text) when text is 1 to max_digits ASCII digits, else None ('²' and other
    Unicode digits are refused: str.isdigit() accepts them and int() does not)."""
    if not 1 <= len(text) <= max_digits or any(char not in '0123456789' for char in text):
        return None
    return int(text)


def gid_from_field(gid_field):
    """The GID in a group entry's GID field (str or bytes): ASCII digits only, leading
    zeros allowed and read as decimal, value 0 to lib_group_gid_max. 0 is returned (the
    callers refuse it by name); anything else is None."""
    if isinstance(gid_field, bytes):
        try:
            gid_field = gid_field.decode('ascii')
        except UnicodeDecodeError:
            return None
    if gid_field == '' or any(char not in '0123456789' for char in gid_field):
        return None
    gid_nbr = ascii_digits_value(gid_field.lstrip('0') or '0')
    if gid_nbr is None or gid_nbr > lib_group_gid_max:
        return None
    return gid_nbr


def composed_group_line(group_name: 'str', gid_nbr: 'int'):
    """The line the installer appends to '/etc/group': composed from the wanted name, the
    password field 'x' and the GID, with no members. No text of the source entry is
    copied. Members of the image's line keep the group through the system's own lookup
    (initgroups asks every source), and 'usermod -aG' adds the user to this line."""
    return f'{group_name}:x:{gid_nbr}:'.encode('ascii')


def gid_zero_message(group_name: 'str'):
    return (f"Group {group_name!a} has GID 0, the GID of the 'root' group. The installer "
            "does not add a user to a group with GID 0 (it would give them root's group). "
            f"Give {group_name!a} its own GID, then run the installer again.")


class HostAnswer:
    """The host resolver's answer to one question. 'state' is 'present', 'absent' or
    'unknown' (with 'reason'; 'asked' says whether the tool ran and answered, in a form
    that could not be used). A group answer fills name and gid (the member field is not
    read); a user answer fills gids (the user's group IDs as a login would get them)."""
    def __init__(self, state, name=None, gid=None, gids=(), reason='', asked=True):
        self.state      = state
        self.name       = name
        self.gid        = gid
        self.gids       = set(gids)
        self.reason     = reason
        self.asked      = asked

    def __repr__(self):
        return (f'HostAnswer({self.state!r}, name={self.name!r}, gid={self.gid!r}, '
                f'gids={sorted(self.gids)!r}, reason={self.reason!r}, asked={self.asked!r})')


def stop_tool_group(proc):
    """Kill the tool's whole process group (it was started in a session of its own), so no
    child of it outlives the question, then close the pipe and wait for the tool to exit
    for host_tool_reap_secs at most."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.stdout.close()
    try:
        proc.wait(timeout=host_tool_reap_secs)
    except subprocess.TimeoutExpired:
        pass


def run_host_tool(cmd_lst: 'list', shown_cmd: 'str', tool_name: 'str'):
    """Run a host tool in a session of its own, with limits on time and output size that
    hold on every Python version. Its output is read in pieces, with a notice after
    host_tool_notice_secs. When the tool has exited, what its pipe still holds is read for
    host_tool_exit_grace_secs at most and the answer is used, even if a child of it keeps
    the pipe open. A tool still running at host_tool_timeout_secs, or that writes more than
    host_tool_output_max bytes, is stopped; its process group is killed in every case, so
    nothing it started is left running. stderr goes to DEVNULL, so it cannot fill up and
    block the tool. Returns (exit code, stdout bytes, None), or (None, reason, asked):
    'asked' is True when the tool answered (too much), False when it could not be run or
    did not answer in time."""
    try:
        proc = subprocess.Popen(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL,
                                start_new_session=True)
    except OSError as os_err:
        return None, f"{shown_cmd!a} could not run: {os_err.strerror}", False
    started = time.monotonic()
    chunks = []
    read_total = 0
    noticed = False
    exited_at = None
    failure = None
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            now = time.monotonic()
            if exited_at is None and proc.poll() is not None:
                exited_at = now
            if exited_at is not None:
                if now - exited_at >= host_tool_exit_grace_secs:
                    break
                wake_at = exited_at + host_tool_exit_grace_secs
            else:
                if now - started >= host_tool_timeout_secs:
                    failure = 'timeout'
                    break
                if not noticed and now - started >= host_tool_notice_secs:
                    print(f"Waiting for {shown_cmd!a} to answer "
                            f"(up to {host_tool_timeout_secs} s)...")
                    noticed = True
                wake_at = min(started + (host_tool_timeout_secs if noticed
                                            else min(host_tool_notice_secs,
                                                    host_tool_timeout_secs)),
                                now + host_tool_poll_secs)
            if not selector.select(timeout=max(wake_at - now, 0)):
                continue
            data = os.read(proc.stdout.fileno(), 65536)
            if not data:
                # End of output: the answer is complete once the tool has exited.
                try:
                    proc.wait(timeout=max(host_tool_timeout_secs - (time.monotonic() - started), 0))
                except subprocess.TimeoutExpired:
                    failure = 'timeout'
                break
            chunks.append(data)
            read_total += len(data)
            if read_total > host_tool_output_max:
                failure = 'size'
                break
    stop_tool_group(proc)
    if failure is None:
        return proc.returncode, b''.join(chunks), None
    if failure == 'size':
        return None, (f"{shown_cmd!a} wrote more than {host_tool_output_max} bytes of output "
                        "and was stopped"), True
    host_tools_timed_out.add(tool_name)
    warn(f"{shown_cmd!a} did not answer within {host_tool_timeout_secs} s. Further checks "
            f"with {tool_name!a} are skipped in this run.")
    return None, f"{shown_cmd!a} did not answer within {host_tool_timeout_secs} s", False


def ask_host_resolver(question: 'str', key: 'str', tool_dirs: 'list' = None):
    """Ask the host's resolver, through 'getent group <key>' (question 'group', key a name
    or a decimal GID) or 'id -G -- <key>' (question 'user_gids', key a user name). The tools
    are looked up in 'tool_dirs' only (host_tool_dirs by default). Without the tool, this
    process's own lookup is used instead (said at debug level). Returns a HostAnswer. Of a
    group entry only the name and the GID field are read: three or more fields, the GID
    read by gid_from_field()."""
    tool_name = 'getent' if question == 'group' else 'id'
    tool_path = shutil.which(tool_name, path=os.pathsep.join(tool_dirs or host_tool_dirs))
    if tool_path is None:
        debug(f"No '{tool_name}' in {tool_dirs or host_tool_dirs}: asking this process's "
                "resolver instead.")
        return ask_process_resolver(question, key)
    if tool_name in host_tools_timed_out:
        return HostAnswer('unknown', asked=False, reason=f"{tool_name!a} did not answer earlier "
                                                            "in this run")
    if key == '' or key.startswith('-'):
        # musl's and Chimera's 'getent' do not accept '--', so no key may look like an option.
        return HostAnswer('unknown', asked=False, reason=f'cannot ask about {key!a}')
    if question == 'group':
        cmd_lst = [tool_path, 'group', key]
    else:
        cmd_lst = [tool_path, '-G', '--', key]
    shown_cmd = ' '.join([tool_name] + cmd_lst[1:])
    returncode, stdout, asked = run_host_tool(cmd_lst, shown_cmd, tool_name)
    if returncode is None:
        return HostAnswer('unknown', asked=asked, reason=stdout)
    output = os.fsdecode(stdout).strip('\n')
    shown_output = output[:200] + ('...' if len(output) > 200 else '')
    unusable = HostAnswer('unknown', reason=f"{shown_cmd!a} answered with exit code "
                                            f"{returncode} and output {shown_output!a}")
    if question == 'group':
        # 'getent' exits 2 when the key is not found (glibc, musl and Chimera alike).
        if returncode == 2:
            return HostAnswer('absent')
        fields = output.split('\n', 1)[0].split(':', 3)
        gid_nbr = gid_from_field(fields[2]) if len(fields) >= 3 else None
        if returncode != 0 or gid_nbr is None:
            return unusable
        return HostAnswer('present', name=fields[0], gid=gid_nbr)
    gid_values = [ascii_digits_value(gid_text) for gid_text in output.split()]
    if (returncode != 0 or not gid_values
            or any(gid is None or gid > lib_group_gid_max for gid in gid_values)):
        return unusable
    return HostAnswer('present', gids=gid_values)


def ask_process_resolver(question: 'str', key: 'str'):
    """ask_host_resolver() without the host tool: this process's own lookup."""
    try:
        if question == 'group':
            gid_nbr = ascii_digits_value(key)
            group_info = grp.getgrgid(gid_nbr) if gid_nbr is not None else grp.getgrnam(key)
            return HostAnswer('present', name=group_info.gr_name, gid=group_info.gr_gid)
        pw_gid = pwd.getpwnam(key).pw_gid
        return HostAnswer('present', gids=os.getgrouplist(key, pw_gid))
    except KeyError:
        return HostAnswer('absent')
    except (OSError, OverflowError, ValueError) as lookup_err:
        return HostAnswer('unknown', reason=f'lookup failed: {lookup_err!a}')


def user_in_group_on_host(group_name: 'str', user_name: 'str'):
    """True or False when the host resolver answers, else a HostAnswer that says why not."""
    group_answer = ask_host_resolver('group', group_name)
    if group_answer.state != 'present':
        return group_answer
    user_answer = ask_host_resolver('user_gids', user_name)
    if user_answer.state != 'present':
        # Never 'absent' here: that answer is about the group.
        return HostAnswer('unknown', asked=user_answer.asked,
                            reason=user_answer.reason or f'no user {user_name!a}')
    return group_answer.gid in user_answer.gids


def etc_group_gid(group_name: 'str'):
    """The GID of the first '/etc/group' line for 'group_name' at column 0 (as the shadow
    tools read it), or None. Only a second source for the GID 0 check when the resolver
    cannot answer."""
    try:
        with open(etc_group_path, 'rb') as f:
            etc_group_bytes = f.read()
    except OSError:
        return None
    name_prefix = group_name.encode('utf-8') + b':'
    for line in etc_group_bytes.split(b'\n'):
        if line.startswith(name_prefix):
            fields = line.rstrip(b'\r').split(b':', 3)
            return gid_from_field(fields[2]) if len(fields) >= 3 else None
    return None


def group_has_gid_zero(group_name: 'str'):
    """True when the resolver reports 'group_name' with GID 0, or cannot answer and
    '/etc/group' holds it with GID 0."""
    answer = ask_host_resolver('group', group_name)
    if answer.state == 'present':
        return answer.gid == 0
    return answer.state == 'unknown' and etc_group_gid(group_name) == 0


def resolver_phrase(answer: 'HostAnswer', group_name: 'str'):
    """How a non-present answer about 'group_name' reads in a message."""
    if answer.state == 'absent':
        return f"The system resolver does not report group {group_name!a}"
    if answer.asked:
        return (f"The system resolver's answer about group {group_name!a} could not be used "
                f"({answer.reason})")
    return f"The system resolver could not be asked about group {group_name!a} ({answer.reason})"


def lib_group_file_gid(group_name: 'str'):
    """The GID '/usr/lib/group' gives 'group_name', read as the resolvers read the file:
    lines whose name (the bytes before the first ':', with nothing before them) is the
    group's, in file order; a line whose GID field cannot be read (gid_from_field()) is
    skipped, as glibc, musl and nss-altfiles skip it. Returns (GID or None, skipped lines),
    each skipped line as (line number, its GID field cut to 40 characters). The member
    field is never read. GID None with no skipped lines: the file has no line for it."""
    try:
        with open(lib_group_path, 'rb') as f:
            lib_group_bytes = f.read()
    except OSError:
        return None, []
    skipped = []
    for line_nbr, line in enumerate(lib_group_bytes.split(b'\n'), start=1):
        fields = line.rstrip(b'\r').split(b':', 3)
        if len(fields) < 2 or fields[0] != group_name.encode('utf-8'):
            continue
        gid_field = fields[2] if len(fields) >= 3 else b''
        gid_nbr = gid_from_field(gid_field)
        if gid_nbr is None:
            skipped.append((line_nbr, os.fsdecode(gid_field[:40])
                            + ('...' if len(gid_field) > 40 else '')))
            continue
        return gid_nbr, skipped
    return None, skipped


def entry_to_copy(group_name: 'str', lib_lists_group: 'bool'):
    """What to do for a group the image-based route handles, as (action, line or None,
    [(level, text)]): action 'copy' with the composed line to append to '/etc/group'
    (composed_group_line(): no text of the source is copied), 'stop', or 'groupadd' (no
    source has the group). The GID comes from the host resolver's answer for the name or,
    when the resolver does not report it, from '/usr/lib/group' (lib_group_file_gid()).
    GID 0 stops the install. A GID that another group already holds is used with a
    warning: that clash exists before the installer runs, and the user needs the GID that
    owns the devices."""
    answer = ask_host_resolver('group', group_name)
    if answer.state == 'present' and answer.name != group_name:
        answer = HostAnswer('unknown', reason=f"'getent group {group_name}' answered with "
                                                f"group name {answer.name!a}")
    messages = []
    if answer.state == 'present':
        gid_nbr = answer.gid
        source = f"the system reports group {group_name!a} with GID {gid_nbr}"
    elif lib_lists_group:
        phrase = resolver_phrase(answer, group_name)
        gid_nbr, skipped = lib_group_file_gid(group_name)
        for line_nbr, gid_text in skipped:
            messages.append(('warn', f"'/usr/lib/group' line {line_nbr} for group "
                                        f"{group_name!a} has a GID field that cannot be read "
                                        f"({gid_text!a}): skipping it, as the system does."))
        if gid_nbr is None and skipped:
            lines = ', '.join(str(line_nbr) for line_nbr, _ in skipped)
            return 'stop', None, messages + [
                ('error', f"{phrase}. No '/usr/lib/group' line for it has a GID that can be "
                            f"read (lines {lines}).")]
        if gid_nbr is None:
            return 'groupadd', None, messages + [
                ('print', f"{phrase}, and no '/usr/lib/group' line starts with that name. "
                            "Creating it with 'groupadd'.")]
        messages.append(('warn', f"{phrase}. Using GID {gid_nbr} from '/usr/lib/group'."))
        source = f"'/usr/lib/group' gives group {group_name!a} GID {gid_nbr}"
    else:
        if answer.state == 'absent':
            text = f"Group {group_name!a} is not known to the system."
        else:
            text = (f"{resolver_phrase(answer, group_name)}, and '/usr/lib/group' does not "
                    "list it.")
        return 'groupadd', None, [('print', text + " Creating it with 'groupadd'.")]
    if gid_nbr == 0:
        return 'stop', None, messages + [('error', f"{source[0].upper()}{source[1:]}. "
                                                    + gid_zero_message(group_name))]
    owner = ask_host_resolver('group', str(gid_nbr))
    if owner.state == 'present' and owner.name != group_name:
        messages.append(('warn', f"GID {gid_nbr} of group {group_name!a} is also held by group "
                                    f"{owner.name!a}. Using it anyway (the devices belong to "
                                    f"that GID); tools will show the name {owner.name!a} for it."))
    return 'copy', composed_group_line(group_name, gid_nbr), messages


def run_group_command(cmd_lst: 'list', **kwargs):
    """subprocess.run(cmd_lst, check=True, **kwargs), stopping the install with a message
    naming the command when it cannot be started (a missing privilege command or tool)."""
    try:
        return subprocess.run(cmd_lst, check=True, **kwargs)
    except OSError as os_err:
        print()
        error(f"ERROR: Could not run {cmd_lst[0]!a} ({os_err.strerror}): "
                f"{' '.join(cmd_lst)!a}")
        safe_shutdown(1)


def create_group(group_name):
    """Utility function to create the specified group if it does not already exist."""
    if group_exists_in_etc_group(group_name):
        print(f'Group "{group_name}" already exists.')
        return

    def run_groupadd():
        try:
            run_group_command([cnfg.priv_elev_cmd, 'groupadd', group_name])
            print(f'Group "{group_name}" created successfully.')
        except subprocess.CalledProcessError as proc_err:
            print()
            error(f'ERROR: Problem when trying to create "input" group.\n')
            err_output: bytes = proc_err.output  # Type hinting the error output variable
            # Deal with possible 'NoneType' error output
            error(f'Command output:\n{err_output.decode() if err_output else "No error output"}')
            explain_hidden_group_lines(group_name)
            safe_shutdown(1)

    print(f'Creating "{group_name}" group...')
    call_attn_to_pwd_prompt_if_needed()
    # Image-based Fedora systems (fedora_atomic_check() finds those that keep the 'fedora'
    # distro ID, with or without 'rpm-ostree') have split group files: the group may exist
    # only in '/usr/lib/group', so 'groupadd' fails ("already exists"). A system that
    # fedora_atomic_check() does not count (an '--override-distro', another distro) still
    # gets this route when '/usr/lib/group' lists the group.
    lib_lists_group = group_exists_in_usr_lib_group(group_name)
    if not (is_fedora_atomic() or lib_lists_group):
        run_groupadd()
        return

    # Special handling for Fedora immutable distributions
    # https://docs.fedoraproject.org/en-US/fedora-silverblue/troubleshooting/
    # Copy the group into '/etc/group', or usermod will fail.
    action, entry, messages = entry_to_copy(group_name, lib_lists_group)
    for level, text in messages:
        {'error': error, 'warn': warn, 'print': print}[level](text)
    if action == 'stop':
        error(f"Cannot add group {group_name!a} to '/etc/group'. Fix the entry named "
                "above (on image-based systems it comes from the system image), then run the "
                "installer again.")
        safe_shutdown(1)
    if action == 'groupadd':
        run_groupadd()
        return

    # Start on a fresh line when '/etc/group' does not end with a newline, or the composed
    # line would be glued to the last entry. Appended in place ('tee -a' opens the file
    # for appending), never rewritten; list form keeps the doas ticket valid.
    with open(etc_group_path, 'rb') as f:
        etc_group_bytes = f.read()
    bytes_to_add = b'\n' if etc_group_bytes and not etc_group_bytes.endswith(b'\n') else b''
    bytes_to_add += entry + b'\n'
    try:
        run_group_command([cnfg.priv_elev_cmd, 'tee', '-a', etc_group_path],
                            input=bytes_to_add, stdout=DEVNULL)
    except subprocess.CalledProcessError as proc_err:
        error(f"Problem adding '{group_name}' group to system.\n\t{proc_err}")
        safe_shutdown(1)

    # The line counts only when the shadow tools find it in '/etc/group' (usermod runs
    # next) and the host resolver returns the group with the GID that was written.
    expected_gid = int(entry.split(b':')[2])
    answer = ask_host_resolver('group', group_name)
    if (not group_exists_in_etc_group(group_name) or answer.state == 'absent'
            or (answer.state == 'present' and answer.gid != expected_gid)):
        found = f'GID {answer.gid}' if answer.state == 'present' else 'nothing'
        error(f"Appended {entry.decode('ascii')!a} to '/etc/group', but the system does not "
                f"report group {group_name!a} with GID {expected_gid} (it resolves {found}). "
                "The appended line stays in '/etc/group'.")
        if not explain_hidden_group_lines(group_name):
            error(f"Check the {group_name!a} lines in '/etc/group', then run the installer "
                    "again.")
        safe_shutdown(1)
    if answer.state != 'present':
        warn(f"Could not check that the system now resolves group {group_name!a} "
                f"({answer.reason or 'not reported'}). Check with 'getent group {group_name}'.")
    print(f"Added '{group_name}' group to system.")


def add_user_to_group(group_name: str, user_name: str) -> None:
    """Utility function to add a user to a system group, handling errors appropriately.
    The membership is then checked with the host resolver, because 'usermod' can exit 0
    without changing anything (a group it does not find in '/etc/group')."""
    cmd_lst = [cnfg.priv_elev_cmd, 'usermod', '-aG', group_name, user_name]
    if group_has_gid_zero(group_name):
        print()
        error(f"ERROR: {gid_zero_message(group_name)}")
        safe_shutdown(1)
    try:
        call_attn_to_pwd_prompt_if_needed()
        run_group_command(cmd_lst)
    except subprocess.CalledProcessError as proc_err:
        print()
        error(f'ERROR: Problem when trying to add user "{user_name}" to '
                f'group "{group_name}".\n')
        err_output: bytes = proc_err.output
        error(f'Command output:\n{err_output.decode() if err_output else "No error output"}')
        print()
        error('ERROR: Install failed.')
        safe_shutdown(1)

    membership = user_in_group_on_host(group_name, user_name)
    if membership is False:
        print()
        error(f"ERROR: {' '.join(cmd_lst[1:])!a} reported success, but the system does not "
                f"list user {user_name!a} in group {group_name!a}.")
        if not explain_hidden_group_lines(group_name):
            error(f"Check the {group_name!a} lines in '/etc/group' (and '/usr/lib/group' on "
                    "image-based systems), then run the installer again.")
        error('ERROR: Install failed.')
        safe_shutdown(1)
    if membership is not True:
        warn(f"Could not check that user {user_name!a} is now in group {group_name!a} "
                f"({membership.reason or 'not reported'}). After logging in again, "
                f"'id {user_name}' should list {group_name!a}.")

    print(f'User "{user_name}" added to group "{group_name}".')
    enable_prompt_for_reboot('group')


def warn_if_missing_input_group():
    """Passive check that warns (but does not fix) if the user does not appear
    to be a member of the 'input' group. Used by the user-files-only sequence,
    where system-level setup is the responsibility of external management.
    Asks the host resolver (this sequence often runs on a Nix Python, which cannot
    see groups from the host's NSS modules). A group with GID 0 is warned about first.
    Returns True if a warning was issued, False if membership looks OK or could not be
    checked (said in one line)."""
    if group_has_gid_zero(cnfg.input_group):
        error(gid_zero_message(cnfg.input_group))
        return True
    membership = user_in_group_on_host(cnfg.input_group, cnfg.user_name)
    if isinstance(membership, HostAnswer) and membership.state == 'absent':
        error("Group 'input' does not exist on this system.")
        error("System-level setup (udev rules, groups) must be handled externally.")
        if env_ctx.DISTRO_ID != 'nixos':
            nix_install_hint()
        return True
    if isinstance(membership, HostAnswer):
        warn(f"Could not check that user {cnfg.user_name!a} is in the 'input' group "
                f"({membership.reason or 'not reported'}). Check with 'id {cnfg.user_name}' "
                "after logging in again.")
        return False
    if membership is False:
        error(f"User '{cnfg.user_name}' does not appear to be in the 'input' group")
        error("(or the membership is not active yet in this session).")
        error("Toshy will not function until group membership and udev rules are")
        error("in place, managed externally (e.g. in the NixOS system config).")
        if env_ctx.DISTRO_ID != 'nixos':
            nix_install_hint()
        return True
    return False


# SteamOS keeps only the files of '/etc' that a keep list names when it applies an update
# (Valve's '/usr/lib/rauc/atomic-update-keep.conf', and '*.conf' drop-ins in this folder).
# Toshy's files there would be gone after each update: the keymapper still works without
# them (the "input" group lives in '/etc/group', which is kept, and SteamOS's own rules give
# the session user access to '/dev/uinput'), but the libinput quirk and the rest would be
# lost. None of these files belongs to a package, so keeping them shadows no update.
steamos_keep_list_path      = '/etc/atomic-update.conf.d/toshy.conf'
steamos_kept_files          = [
    '/etc/udev/rules.d/70-toshy-keymapper-input.rules',
    '/etc/modules-load.d/uinput.conf',
    '/etc/libinput/local-overrides.quirks',
]


def steamos_keep_list_text():
    """The text of Toshy's SteamOS keep list file: a comment, then one path per line."""
    return (
        '# Written by the Toshy installer ("nix-install"). Keeps these Toshy files in /etc\n'
        '# when SteamOS applies an update. Removing this file lets the next update drop them.\n'
        + ''.join(f'{kept_path}\n' for kept_path in steamos_kept_files)
    )


def install_steamos_keep_list():
    """On SteamOS, write Toshy's keep list ('steamos_keep_list_path') so that an OS update keeps
    the files the system steps wrote into '/etc'. Elsewhere, do nothing. A failure is reported
    and the install goes on: Toshy works without the list, and only those files would be lost
    at the next update. Returns True when the file holds the list afterwards."""
    if env_ctx.DISTRO_ID not in distro_groups_map['steamos-based']:
        return False
    print(f'\n\n§  Keeping the Toshy files in /etc across SteamOS updates...\n{cnfg.separator}')
    keep_text = steamos_keep_list_text()

    def keep_list_matches():
        try:
            with open(steamos_keep_list_path, 'r', encoding='utf-8') as keep_file:
                return keep_file.read() == keep_text
        except (OSError, UnicodeDecodeError):
            return False

    if keep_list_matches():
        print(f'The keep list {message_path(steamos_keep_list_path)} is already in place.')
        return True
    call_attn_to_pwd_prompt_if_needed()
    try:
        subprocess.run([cnfg.priv_elev_cmd, 'mkdir', '-p', os.path.dirname(steamos_keep_list_path)],
                        check=True)
        subprocess.run([cnfg.priv_elev_cmd, 'tee', steamos_keep_list_path], input=keep_text.encode(),
                        stdout=DEVNULL, check=True)
    except (subprocess.CalledProcessError, OSError) as write_err:
        error(f'Could not write the keep list {message_path(steamos_keep_list_path)}: {write_err}')
    if keep_list_matches():
        print(f'Wrote {message_path(steamos_keep_list_path)}: a SteamOS update keeps these files:')
        for kept_path in steamos_kept_files:
            print(f'    {message_path(kept_path)}')
        return True
    warn(f'The keep list {message_path(steamos_keep_list_path)} is not in place. Toshy works '
            'without it, but the next SteamOS update removes the Toshy files in /etc (the '
            'libinput quirk among them); running "nix-install" again after an update puts '
            'them back.')
    return False


def remove_steamos_keep_list():
    """On SteamOS, remove Toshy's keep list file ('steamos_keep_list_path') and nothing else
    (not its folder, which SteamOS owns). Elsewhere, do nothing. A failure is reported."""
    if env_ctx.DISTRO_ID not in distro_groups_map['steamos-based']:
        return
    was_there = os.path.lexists(steamos_keep_list_path)
    try:
        subprocess.run([cnfg.priv_elev_cmd, 'rm', '-f', steamos_keep_list_path], check=True)
    except (subprocess.CalledProcessError, OSError) as proc_err:
        error(f'Problem removing the Toshy keep list {message_path(steamos_keep_list_path)}:'
                f'\n\t{proc_err}')
        return
    if was_there and not os.path.lexists(steamos_keep_list_path):
        print(f'Removed the SteamOS keep list {message_path(steamos_keep_list_path)} with the '
                'rules file.')


def report_steamos_keep_list_kept():
    """On SteamOS, when the uninstall keeps the udev rules file: one line saying that the keep
    list stays with it (when it is there). Elsewhere, nothing."""
    if env_ctx.DISTRO_ID not in distro_groups_map['steamos-based']:
        return
    if os.path.lexists(steamos_keep_list_path):
        print(f'Kept the SteamOS keep list {message_path(steamos_keep_list_path)}, with the '
                'rules file it keeps across updates.')


def print_uninstall_leftovers():
    """After an uninstall where a Home Manager runtime link exists (any distro) or on SteamOS:
    what the uninstall did not remove, with the command for each. It runs none of them.
    Elsewhere (an ordinary venv install), nothing."""
    link_path, link_state = runtime_link_state()
    # Read leniently: an unset or unknown distro ID lists the items as on any other distro
    distro_id = getattr(env_ctx, 'DISTRO_ID', None)
    on_steamos = distro_id in distro_groups_map['steamos-based']
    on_nixos = distro_id in distro_groups_map['nixos-based']
    if link_state == 'absent' and not on_steamos:
        return
    xdg_config_home = os.environ.get('XDG_CONFIG_HOME', '')
    config_home = (xdg_config_home if os.path.isabs(xdg_config_home)
                    else os.path.join(home_dir, '.config'))
    hm_dir = os.path.join(config_home, 'home-manager')

    def show_text(text, first='    '):
        print(textwrap.fill(text, width=80, initial_indent=first, subsequent_indent='    ',
                            break_long_words=False, break_on_hyphens=False))

    def show_command(command_text):
        print(f'        {command_text}')

    print()
    print('Not removed by this uninstall (nothing below was run for you):')
    # The scaffold's 'home.nix' holds no Toshy line; a configuration of the user's own may.
    show_text(f"The Toshy lines of your Home Manager configuration in "
                f"{message_path(os.path.join(hm_dir, 'flake.nix'))}: the 'toshy' input, the "
                f"word 'toshy' in the arguments of 'outputs' (if it is there), "
                f"'toshy.homeModules.toshy' and 'services.toshy.enable' (in "
                f"{message_path(os.path.join(hm_dir, 'home.nix'))} if you added one there). "
                f"Remove them, then run:", first='  - ')
    show_command('home-manager switch')
    if link_state != 'absent':
        show_text(f'That also removes the runtime link {message_path(link_path)}.')
    show_text('The Toshy runtime in the Nix store. After the switch above, this frees what '
                'nothing else uses:', first='  - ')
    show_command('nix-collect-garbage -d')
    show_text("Removing Nix itself is the Nix installer's own uninstall procedure.")
    if on_steamos:
        libinput_script = os.path.join(cnfg.toshy_dir_path, 'scripts', 'bin',
                                        'toshy-libinput.sh')
        show_text(f"The 'uinput' line in {message_path('/etc/modules-load.d/uinput.conf')} "
                    f"and the '[XWayKeyz Virtual Keyboard]' section in "
                    f"{message_path('/etc/libinput/local-overrides.quirks')}, which the "
                    f"uninstall leaves on every distro. The section, with the script still in "
                    f"the Toshy folder:", first='  - ')
        show_command(f"bash '{libinput_script}' remove-quirk")
        show_text("The module file, if 'uinput' is its only line:")
        show_command("sudo rm '/etc/modules-load.d/uinput.conf'")
        if os.path.lexists(steamos_keep_list_path):
            show_text(f'The keep list {message_path(steamos_keep_list_path)} keeps these files '
                        'across SteamOS updates, with the rules file. To let the next update '
                        'drop them:')
            show_command(f"sudo rm '{steamos_keep_list_path}'")
        else:
            show_text('No keep list names them now, so the next SteamOS update removes them.')
    rules_path = os.path.join(udev_rules_dir, '70-toshy-keymapper-input.rules')
    if on_nixos:
        # The NixOS module ('nix/nixos-module.nix') owns both, the rules in a read-only store
        # path: no command here removes either.
        if (os.path.lexists(rules_path)
                or user_in_group_on_host(cnfg.input_group, cnfg.user_name) is True):
            show_text(f"The Toshy udev rules and your membership of the '{cnfg.input_group}' "
                        "group, which come from the NixOS module. They go away when "
                        "'services.toshy' is removed from your NixOS configuration and the "
                        "system is rebuilt.", first='  - ')
    elif os.path.lexists(rules_path):
        show_text(f'The udev rules file {message_path(rules_path)}, which is still there. '
                    'To remove it and reload the rules:', first='  - ')
        show_command(f"sudo rm '{rules_path}'")
        show_command('sudo udevadm control --reload-rules')
    print_desktop_leftovers(config_home, show_text, show_command,
                            list_input_group=not on_nixos)


# The markers of the block the terminal commands step ('scripts/toshy-bincommands-setup.sh')
# writes into the shell files, and the files it writes it into.
path_block_start_line       = '# >>> Toshy: add ~/.local/bin to PATH >>>'
path_block_end_line         = '# <<< Toshy: add ~/.local/bin to PATH <<<'
path_block_file_names       = ['.profile', '.bash_profile', '.bash_login', '.bashrc', '.zshrc',
                                '.zprofile', os.path.join('.config', 'fish', 'config.fish')]


def kde_config_value(file_path, group_name, key_name):
    """The value of 'key_name' in '[group_name]' of the KDE config file 'file_path' (the
    last one when it is there twice), or None when the file, the group or the key is not
    there or the file cannot be read. Read only; the file is decoded leniently."""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='replace') as config_file:
            config_lines = config_file.read().splitlines()
    except OSError:
        return None
    found_value = None
    in_group = False
    for config_line in config_lines:
        line_text = config_line.strip()
        if line_text.startswith('['):
            in_group = (line_text == f'[{group_name}]')
            continue
        if not in_group or '=' not in line_text:
            continue
        line_key, line_value = line_text.split('=', 1)
        if line_key.strip() == key_name:
            found_value = line_value
    return found_value


def print_desktop_leftovers(config_home, show_text, show_command, list_input_group=True):
    """For print_uninstall_leftovers(): the desktop changes of the install that the uninstall
    leaves, each only when it is there now, with the command or the place of the setting.
    Runs none of them. 'show_text' and 'show_command' print a list item and a command.
    'list_input_group' False leaves out the 'input' group item (on NixOS the caller lists
    it with the rules, as the NixOS module's)."""
    kwinrc_path         = os.path.join(config_home, 'kwinrc')
    shortcuts_path      = os.path.join(config_home, 'kglobalshortcutsrc')
    kdeglobals_path     = os.path.join(config_home, 'kdeglobals')
    de_maj_ver          = getattr(env_ctx, 'DE_MAJ_VER', None)
    plasma_ver          = de_maj_ver if de_maj_ver in ('5', '6') else '6'
    kwriteconfig_cmd    = f'kwriteconfig{plasma_ver}'

    # The application switcher KWin script (install_app_switcher_kwin_script(), from the
    # vendored install script): its package folder and its "Enabled" key in 'kwinrc'
    switcher_name       = 'applicationswitcher'
    switcher_dir        = os.path.join(home_dir, '.local', 'share', 'kwin', 'scripts', switcher_name)
    switcher_key        = f'{switcher_name}Enabled'
    switcher_dir_there  = os.path.isdir(switcher_dir)
    switcher_key_there  = kde_config_value(kwinrc_path, 'Plugins', switcher_key) is not None
    if switcher_dir_there or switcher_key_there:
        show_text(f"The KWin script '{switcher_name}' (grouped window switching)"
                    + (f' in {message_path(switcher_dir)}' if switcher_dir_there else '')
                    + (f", and its key '{switcher_key}' in {message_path(kwinrc_path)}"
                        if switcher_key_there else '')
                    + '. To remove it:', first='  - ')
        if switcher_dir_there:
            show_command(f'kpackagetool{plasma_ver} -t KWin/Script -r {switcher_name}')
        if switcher_key_there:
            show_command(f'{kwriteconfig_cmd} --file kwinrc --group Plugins --key '
                            f'{switcher_key} --delete')

    # The task switcher settings and shortcuts ('scripts/plasma-task-switcher-fixer.sh'); the
    # uninstall deletes only '[TabBox] ApplicationsMode'
    alt_layout = kde_config_value(kwinrc_path, 'TabBoxAlternative', 'LayoutName')
    alt_shortcut = kde_config_value(shortcuts_path, 'kwin',
                                    'Walk Through Windows of Current Application Alternative')
    if alt_layout == 'thumbnail_grid' or (alt_shortcut or '').startswith('Alt+`'):
        show_text(f"The task switcher settings in {message_path(kwinrc_path)} (groups 'TabBox' "
                    f"and 'TabBoxAlternative', and the Highlight Window effect turned off) and "
                    f"the 'Walk Through Windows of Current Application' shortcuts in "
                    f"{message_path(shortcuts_path)}. Change them back in System Settings, "
                    f"under Window Management > Task Switcher and Keyboard > Shortcuts > KWin.",
                    first='  - ')

    # Plasma's single click setting (apply_tweaks_KDE())
    if (kde_config_value(kdeglobals_path, 'KDE', 'SingleClick') or '').strip() == 'false':
        show_text(f"'SingleClick=false' in group 'KDE' of {message_path(kdeglobals_path)} "
                    "(files and folders open with a double click). To go back to Plasma's "
                    "default:", first='  - ')
        show_command(f'{kwriteconfig_cmd} --file kdeglobals --group KDE --key SingleClick --delete')

    # The PATH block of the terminal commands step
    block_files = []
    for file_name in path_block_file_names:
        file_path = os.path.join(home_dir, file_name)
        try:
            with open(file_path, 'r', encoding='utf-8', errors='replace') as shell_file:
                if path_block_start_line in shell_file.read().splitlines():
                    block_files.append(file_path)
        except OSError:
            continue
    if block_files:
        show_text(f"The lines from '{path_block_start_line}' to '{path_block_end_line}' in "
                    + ', '.join(message_path(file_path) for file_path in block_files)
                    + ", which put '~/.local/bin' in PATH. Delete them with an editor if no "
                    "other program needs that folder in PATH.", first='  - ')

    # The "input" group membership (verify_user_groups())
    if list_input_group and user_in_group_on_host(cnfg.input_group, cnfg.user_name) is True:
        show_text(f"Your membership of the '{cnfg.input_group}' group, which the install adds "
                    "when you are not a member yet. Other programs may need it too. To leave "
                    "the group (from the next login on):", first='  - ')
        show_command(f"sudo gpasswd -d '{cnfg.user_name}' {cnfg.input_group}")


def verify_user_groups():
    """
    Check if the 'input' group exists and user is in group.
    Also check other groups like 'systemd-journal' in
    special cases, like openSUSE Tumbleweed and Leap, and Solus.
    """
    print(f'\n\n§  Checking if user is in correct group(s)...\n{cnfg.separator}')

    # Handle 'input' group
    create_group(cnfg.input_group)
    if user_in_group_on_host(cnfg.input_group, cnfg.user_name) is not True:
        add_user_to_group(cnfg.input_group, cnfg.user_name)
    else:
        print(f'User "{cnfg.user_name}" is a member of group "{cnfg.input_group}".')

    # Handle 'systemd-journal' group for specific distributions
    systemd_journal_grp_distros = [
        *distro_groups_map['debian-based'],
        *distro_groups_map['leap-based'],
        *distro_groups_map['microos-based'],
        *distro_groups_map['rhel-based'],
        *distro_groups_map['solus-based'],
        *distro_groups_map['tumbleweed-based'],
    ]

    if env_ctx.DISTRO_ID in systemd_journal_grp_distros:
        sysd_jrnl_group = 'systemd-journal'
        create_group(sysd_jrnl_group)
        if user_in_group_on_host(sysd_jrnl_group, cnfg.user_name) is not True:
            add_user_to_group(sysd_jrnl_group, cnfg.user_name)
        else:
            print(f'User "{cnfg.user_name}" is a member of group "{sysd_jrnl_group}".')

    show_task_completed_msg()


# def clone_keymapper_branch():
#     """Clone the keymapper repo and check out the designated ref (branch/tag/commit)"""
#     print(f'\n\n§  Cloning keymapper repo...\n{cnfg.separator}')

#     # Check if `git` command exists. If not, exit script with error.
#     has_git = shutil.which('git')
#     if not has_git:
#         print(f'ERROR: "git" is not installed, for some reason. Cannot continue.')
#         safe_shutdown(1)

#     if os.path.exists(cnfg.keymapper_tmp_path):
#         # force a fresh copy of keymapper every time script is run
#         try:
#             shutil.rmtree(cnfg.keymapper_tmp_path)
#         except (OSError, PermissionError, FileNotFoundError) as file_err:
#             error(f"Problem removing existing '{cnfg.keymapper_tmp_path}' folder:\n\t{file_err}")

#     # Resolve which ref to check out. Default is the stable branch. The
#     # '--dev-keymapper' flag selects the dev branch, or any ref (branch,
#     # tag, or commit SHA) when given an explicit value.
#     if cnfg.use_dev_keymapper:
#         if cnfg.keymapper_cust_branch:
#             _km_ref = cnfg.keymapper_cust_branch
#         else:
#             _km_ref = cnfg.keymapper_dev_branch
#     else:
#         _km_ref = cnfg.keymapper_branch

#     # Full clone (no '-b'), so any commit in history is reachable for the
#     # checkout. A SHA cannot be supplied to 'git clone -b', and bisect-style
#     # installs need the full history present.
#     _clone_cmd_lst = ['git', 'clone', cnfg.keymapper_url, cnfg.keymapper_tmp_path]
#     print(f"Keymapper clone command:\n  {' '.join(_clone_cmd_lst)}")
#     try:
#         subprocess.run(_clone_cmd_lst, check=True)
#     except subprocess.CalledProcessError as proc_err:
#         print()
#         error(f'Problem while cloning keymapper repo from GitHub:\n\t{proc_err}')
#         safe_shutdown(1)

#     # Check out the resolved ref. Passed as a list element (never split), so a
#     # ref containing quotes/spaces survives intact.
#     _checkout_cmd_lst = ['git', 'checkout', _km_ref]
#     print(f"Keymapper checkout command:\n  git checkout {_km_ref}")
#     try:
#         subprocess.run(_checkout_cmd_lst, cwd=cnfg.keymapper_tmp_path, check=True)
#     except subprocess.CalledProcessError as proc_err:
#         print()
#         error(f"Problem checking out keymapper ref '{_km_ref}':\n\t{proc_err}")
#         safe_shutdown(1)

#     show_task_completed_msg()


def resolve_keymapper_ref():
    """Resolve which keymapper ref to install. Default is the stable branch.
    The '--dev-keymapper' flag selects the dev branch, or any ref (branch,
    tag, or commit SHA) when given an explicit value."""
    if cnfg.use_dev_keymapper:
        if cnfg.keymapper_cust_branch:
            return cnfg.keymapper_cust_branch
        return cnfg.keymapper_dev_branch
    return cnfg.keymapper_branch


def preflight_keymapper_source():
    """Verify that the keymapper source will be obtainable, BEFORE any
    destructive steps run (config folder replacement). A failure after the
    config tree is replaced would leave new config files coupled to the old
    keymapper still in the venv until a rerun succeeds, so fail fast here.

    Vendored refs: verify the vendored folder is present and populated.
    Custom refs: verify 'git' exists and the remote is reachable; branch and
    tag refs are verified to exist on the remote. Commit SHAs cannot be
    listed by 'git ls-remote', so for SHA-like refs only remote reachability
    is verified (the clone itself remains the real test)."""

    keymapper_ref = resolve_keymapper_ref()

    vendored_folder_for_ref = {
        cnfg.keymapper_branch:      'xwaykeyz-main',
        cnfg.keymapper_dev_branch:  'xwaykeyz-dev_beta',
    }
    vendored_folder_name = vendored_folder_for_ref.get(keymapper_ref)

    if vendored_folder_name:
        vendored_dir_path = os.path.join(this_file_dir, 'vendors', vendored_folder_name)
        if os.path.isfile(os.path.join(vendored_dir_path, 'pyproject.toml')):
            return      # vendored source present; nothing else to verify
        warn(f"Vendored keymapper source not found: '{vendored_folder_name}'")
        warn('Will need to clone the keymapper from the remote repo instead.')

    # Custom ref, or vendored copy missing: the clone fallback will run later,
    # so its prerequisites get verified now.
    if not shutil.which('git'):
        print()
        error('ERROR: A keymapper clone will be needed, but "git" is not installed.')
        error('Install "git" (or restore the vendored keymapper folder) and retry.')
        safe_shutdown(1)

    looks_like_sha = bool(re.fullmatch(r'[0-9a-fA-F]{7,40}', keymapper_ref))
    probe_ref = 'HEAD' if looks_like_sha else keymapper_ref
    cmd_lst = ['git', 'ls-remote', '--exit-code', cnfg.keymapper_url, probe_ref]
    try:
        subprocess.run(cmd_lst, check=True, stdout=DEVNULL, stderr=DEVNULL, timeout=30)
    except subprocess.TimeoutExpired:
        print()
        error(f'ERROR: Timed out checking the keymapper remote repo:')
        error(f'    {cnfg.keymapper_url}')
        error('Check the network connection and retry.')
        safe_shutdown(1)
    except subprocess.CalledProcessError:
        print()
        if looks_like_sha:
            error(f'ERROR: The keymapper remote repo is not reachable:')
            error(f'    {cnfg.keymapper_url}')
        else:
            error(f"ERROR: Keymapper ref '{keymapper_ref}' was not found on the remote")
            error(f'repo (or the repo is unreachable):')
            error(f'    {cnfg.keymapper_url}')
        error('Nothing has been modified. Fix the ref or connection and retry.')
        safe_shutdown(1)


def prep_keymapper_files():
    """Stage the keymapper source files that `pip` will install later.

    Prefers the vendored copy of the keymapper that ships inside the Toshy repo,
    so that installing from a release zip (or any checkout) works with no network
    access. Falls back to cloning from GitHub only when a custom ref is requested,
    or when the expected vendored copy is somehow missing.

    Nothing is installed here. The files are staged into 'cnfg.keymapper_tmp_path'
    for 'install_pip_packages()' to install into the venv.
    """
    print(f'\n\n§  Prepping keymapper files...\n{cnfg.separator}')

    keymapper_ref = resolve_keymapper_ref()

    # Map the branches that have vendored copies onto their folder names. Any ref
    # that is not a key here (an arbitrary branch, tag, or commit SHA) must be
    # fetched from the remote repo.
    vendored_folder_for_ref = {
        cnfg.keymapper_branch:      'xwaykeyz-main',
        cnfg.keymapper_dev_branch:  'xwaykeyz-dev_beta',
    }

    vendored_folder_name = vendored_folder_for_ref.get(keymapper_ref)

    # Always start from a clean temp folder, no matter which source is used.
    remove_keymapper_tmp_folder()

    if vendored_folder_name:
        vendored_dir_path = os.path.join(this_file_dir, 'vendors', vendored_folder_name)

        if os.path.isfile(os.path.join(vendored_dir_path, 'pyproject.toml')):
            print(f"Using vendored keymapper source: '{vendored_folder_name}'")
            try:
                shutil.copytree(vendored_dir_path, cnfg.keymapper_tmp_path)
                show_task_completed_msg()
                return
            except (OSError, PermissionError, shutil.Error) as file_err:
                error(f'Problem copying vendored keymapper source:\n\t{file_err}')
                safe_shutdown(1)

        warn(f"Vendored keymapper source not found: '{vendored_folder_name}'")
        warn('Falling back to cloning the keymapper repo from GitHub.')

    clone_keymapper_ref(keymapper_ref)
    show_task_completed_msg()


def remove_keymapper_tmp_folder():
    """Remove any existing temporary keymapper folder, to force a fresh copy."""
    if not os.path.exists(cnfg.keymapper_tmp_path):
        return
    try:
        shutil.rmtree(cnfg.keymapper_tmp_path)
    except (OSError, PermissionError, FileNotFoundError) as file_err:
        error(f"Problem removing existing '{cnfg.keymapper_tmp_path}' folder:\n\t{file_err}")


def clone_keymapper_ref(keymapper_ref):
    """Clone the keymapper repo and check out the given ref (branch/tag/commit)."""
    print(f'Cloning keymapper repo to get ref: {keymapper_ref}')

    # Check if `git` command exists. If not, exit script with error.
    if not shutil.which('git'):
        print(f'ERROR: "git" is not installed, for some reason. Cannot continue.')
        safe_shutdown(1)

    # Full clone (no '-b'), so any commit in history is reachable for the
    # checkout. A SHA cannot be supplied to 'git clone -b', and bisect-style
    # installs need the full history present.
    clone_cmd_lst = ['git', 'clone', cnfg.keymapper_url, cnfg.keymapper_tmp_path]
    print(f"Keymapper clone command:\n  {' '.join(clone_cmd_lst)}")

    try:
        subprocess.run(clone_cmd_lst, check=True)
    except subprocess.CalledProcessError as proc_err:
        print()
        error(f'Problem while cloning keymapper repo from GitHub:\n\t{proc_err}')
        safe_shutdown(1)

    # Check out the resolved ref.
    checkout_cmd_lst = ['git', '-C', cnfg.keymapper_tmp_path, 'checkout', keymapper_ref]
    print(f"Keymapper checkout command:\n  {' '.join(checkout_cmd_lst)}")

    try:
        subprocess.run(checkout_cmd_lst, check=True)
    except subprocess.CalledProcessError as proc_err:
        print()
        error(f"Problem checking out keymapper ref '{keymapper_ref}':\n\t{proc_err}")
        safe_shutdown(1)


def config_text_position(config_text, text_index):
    """Line and column (both counted from 1, the column in characters) of a character in a
    config text from read_config_source(), whose line ends are already '\\n', so lines are
    counted as Python source counts them (LF, CRLF and CR)."""
    line_number = config_text.count('\n', 0, text_index) + 1
    column_number = text_index - (config_text.rfind('\n', 0, text_index) + 1) + 1
    return f'line {line_number}, column {column_number}'


def read_config_source(file_path):
    """Read an existing Toshy config for carrying its customizations over, without
    interpreting its encoding. The keymapper compiles the file's bytes as UTF-8, joined to a
    header line of its own ('cli.py', eval_config()), so a coding line has no effect, and
    nothing decided here can make a file load that did not. The bytes are decoded as UTF-8
    with 'surrogateescape', which keeps each byte that is not valid UTF-8 as a surrogate
    (U+DC80 to U+DCFF) for write_config_text() to write back unchanged; a null byte is kept
    as it is. Line ends become '\\n' (CRLF and CR included), as reading in text mode does. A
    leading UTF-8 byte order mark is dropped, since the keymapper cannot load a file that
    starts with one.
    Returns (text, read_problem, mark_dropped): text is None only when the file cannot be
    read at all, and read_problem then says why."""
    try:
        with open(file_path, 'rb') as file:
            source_bytes = file.read()
    except OSError as read_err:
        return None, f'It could not be read: {read_err}', False
    source_text = source_bytes.decode('utf-8', 'surrogateescape')
    mark_dropped = source_text.startswith('\ufeff')
    if mark_dropped:
        source_text = source_text[1:]
    return source_text.replace('\r\n', '\n').replace('\r', '\n'), None, mark_dropped


# Characters the keymapper cannot compile, in a config text from read_config_source(): bytes
# that are not valid UTF-8 (kept as surrogates) and null bytes.
# Characters in a config text from read_config_source() that the keymapper may not compile:
# (description, pattern, what the keymapper does with them). Measured through the keymapper's
# header-and-compile shape on Python 3.10 to 3.14: a byte that is not valid UTF-8 compiles in
# a comment before 3.14 and nowhere from 3.14 on; a null byte compiles nowhere.
CONFIG_BYTE_KINDS = (
    ('bytes that are not valid UTF-8', re.compile('[\udc80-\udcff]'),
        ['The keymapper refuses such a config on Python 3.14 and later, and on earlier',
         'versions unless the bytes are only in comments; fixing them is the remedy',
         'either way.']),
    ('null bytes', re.compile('\0'),
        ['The keymapper refuses a config with a null byte anywhere in it; fixing them is',
         'the remedy.']),
)


def config_byte_report(config_text):
    """Message lines about the bytes of an old config that the keymapper may not compile:
    each kind of CONFIG_BYTE_KINDS once, with its first position. Empty when the text holds
    neither. carried_byte_report() says, after the merge, whether any reached the new config."""
    report_lines = []
    for kind_text, kind_rgx, _ in CONFIG_BYTE_KINDS:
        first_match = kind_rgx.search(config_text)
        if first_match is None:
            continue
        byte_value = ord(first_match.group()) & 0xff
        report_lines.append(f'It holds {kind_text}; the first is at')
        report_lines.append(f'{config_text_position(config_text, first_match.start())} '
                            f'(byte 0x{byte_value:02x}).')
    return report_lines


def carried_byte_report(config_text, existing_slices, written_names):
    """Message lines, for each kind of CONFIG_BYTE_KINDS in the old config text, on whether
    the customizations written into the new config (written_names, as merge_slices() reports
    them) hold such bytes, and on customizations that hold some but had no place in the new
    config. Empty when the old text holds neither kind."""
    report_lines = []
    for kind_text, kind_rgx, refusal_lines in CONFIG_BYTE_KINDS:
        if kind_rgx.search(config_text) is None:
            continue
        holding_names = [slice_name for slice_name, slice_text in (existing_slices or {}).items()
                         if kind_rgx.search(slice_text)]
        written_holding = sorted(name for name in holding_names if name in written_names)
        dropped_holding = sorted(name for name in holding_names if name not in written_names)
        if written_holding:
            names_text = ', '.join(message_path(name) for name in written_holding)
            report_lines.append(f'Customizations carried into the new config hold {kind_text}')
            report_lines.append(f'({names_text}).')
            report_lines.extend(refusal_lines)
        else:
            report_lines.append(f'No customization carried into the new config holds {kind_text},')
            report_lines.append('so the ones in the old config need no action.')
        if dropped_holding:
            names_text = ', '.join(message_path(name) for name in dropped_holding)
            report_lines.append(f'The customizations {names_text} hold some too, but the new config')
            report_lines.append('has no place for them, so they were not carried over.')
    return report_lines


def is_barebones_config_file() -> bool:
    """
    Determines whether the existing Toshy configuration file is of the
    'barebones' type by reading and checking its contents.

    :param config_directory: The directory where the configuration file is located.
    :return: True if the config is of the 'barebones' type, False otherwise.
    """
    cfg_file_name               = 'toshy_config.py'
    cfg_file_path               = os.path.join(cnfg.toshy_dir_path, cfg_file_name)

    if os.path.isfile(cfg_file_path):
        cnfg.existing_cfg_data, read_problem, _ = read_config_source(cfg_file_path)
        if cnfg.existing_cfg_data is None:
            print(f'Problem reading config file {message_path(cfg_file_path)}: {read_problem}')
            return False

        pattern = r'###  SLICE_MARK_(?:START|END): (\w+)  ###.*'
        matches = re.findall(pattern, cnfg.existing_cfg_data)

        if 'barebones_user_cfg' in matches:
            return True
        elif any('barebones' in slice_name for slice_name in matches):
            return True
    else:
        print(f"No existing config file found at '{cfg_file_path}'.")
        return False


def extract_slices(data: str):
    """Utility function to store user content slices from existing config file data"""
    slices_dct = {}
    pattern_start               = r'###  SLICE_MARK_START: (\w+)  ###.*'
    pattern_end                 = r'###  SLICE_MARK_END: (\w+)  ###.*'
    matches_start               = list(re.finditer(pattern_start, data))
    matches_end                 = list(re.finditer(pattern_end, data))
    if len(matches_start) != len(matches_end):
        raise ValueError(   f'Mismatched slice markers in config file:'
                            f'\n\t{matches_start}, {matches_end}')
    for begin, end in zip(matches_start, matches_end):
        slice_name = begin.group(1)
        if end.group(1) != slice_name:
            raise ValueError(f'Mismatched slice markers in config file:\n\t{slice_name}')
        slice_start             = begin.end()
        slice_end               = end.start()
        slices_dct[slice_name]  = data[slice_start:slice_end]

    # Fix some deprecated variable names here, now that slice contents are
    # in memory, prior to merging slices back into new config file.
    # Using a List of Tuples instead of a dict to guarantee processing order.
    deprecated_object_names_ordered_LoT = [
        ('OVERRIDE_DISTRO_NAME  ', 'OVERRIDE_DISTRO_ID    '),
        ('DISTRO_NAME  ', 'DISTRO_ID    '),
        ('OVERRIDE_DISTRO_NAME', 'OVERRIDE_DISTRO_ID'),
        ('DISTRO_NAME', 'DISTRO_ID'),
        ('Keyszer-specific config settings', 'Keymapper-specific config settings'),
        # Add more tuples as needed for other deprecated object names or strings
    ]

    for slice_name, content in slices_dct.items():
        for deprecated_name, new_name in deprecated_object_names_ordered_LoT:
            content = content.replace(deprecated_name, new_name)
        slices_dct[slice_name] = content

    # Logic to update deprecated slice names using a list of tuples (for exact ordering)
    deprecated_slice_names_ordered_LoT = [
        # Make 'keyszer_api' slice name generic; 'keyszer' was replaced with 'xwaykeyz'
        ('keyszer_api', 'keymapper_api'),
        # Add more tuples as needed for other deprecated slice names
    ]

    updated_slices_dct = {}
    for slice_name, content in slices_dct.items():
        for deprecated_name, new_name in deprecated_slice_names_ordered_LoT:
            if slice_name == deprecated_name:
                slice_name = new_name
                break
        updated_slices_dct[slice_name] = content

    slices_dct = updated_slices_dct

    # Protect the barebones config file if a slice tagged with "barebones" found,
    if 'barebones_user_cfg' in slices_dct or any('barebones' in key for key in slices_dct):
        cnfg.barebones_config = True
        print(f'Found "barebones" type config file. Will upgrade with same type.')
    # Confirm replacement of regular config file with barebones config if CLI option is used
    # and there is a non-barebones existing config file.
    elif cnfg.barebones_config:
        if cnfg.barebones_replace_ok:
            # Already confirmed before the system steps ("nix-install"): do not ask again.
            return {}
        for attempt in range(3):
            response = input(
                f'\n'
                f'ALERT:\n'
                f'Existing config file is not a barebones config, but the barebones CLI \n'
                f'option was specified. Do you want to proceed and replace the existing \n'
                f'config with a barebones config? This will discard all existing settings. \n'
                f'A timestamped backup of the existing config folder will still be made. \n'
                f'Enter "YES" to proceed or "N" to exit:'
            )
            if response.lower() not in ['n', 'yes']: continue
            if response.lower() == 'yes':
                # User confirmed to replace the existing config with a barebones config.
                # So, return an empty slices dictionary.
                cnfg.barebones_replace_ok = True
                return {}
            elif response.lower() == 'n':
                print(f'User chose to exit installer...')
                safe_shutdown(0)
        # If user didn't confirm after 3 attempts, exit the program.
        print('User input invalid. Exiting...')
        safe_shutdown(1)
    #
    return slices_dct


def ask_barebones_question_early():
    """For "nix-install": ask the question that extract_slices() asks when '--barebones-config'
    meets an existing config that is not a barebones config, before the admin question instead of
    after the system steps. A "YES" is latched, so backup_toshy_config() does not ask again; "N"
    exits here, before anything is changed. Asks nothing in the cases where extract_slices()
    would not ask (no flag, a config that cannot be read at all, a barebones config,
    mismatched slice markers)."""
    if not cnfg.barebones_config:
        return
    cfg_file_path = os.path.join(cnfg.toshy_dir_path, 'toshy_config.py')
    if not os.path.isfile(cfg_file_path):
        return
    cfg_data, _, _ = read_config_source(cfg_file_path)
    if cfg_data is None:
        # Cannot be read at all: backup_toshy_config() says so and carries nothing over, and
        # extract_slices() is not reached to ask either.
        return
    slice_names = re.findall(r'###  SLICE_MARK_START: (\w+)  ###.*', cfg_data)
    if any('barebones' in slice_name for slice_name in slice_names):
        return      # a barebones config: extract_slices() keeps its type without asking
    try:
        extract_slices(cfg_data)
    except ValueError:
        return      # mismatched markers: backup_toshy_config() reports them as before


def write_config_text(file_path, config_text):
    """Write a config file as UTF-8. 'surrogateescape' writes back the bytes of an old config
    that is not UTF-8 (kept as surrogates by read_config_source()) as they were."""
    with open(file_path, 'w', encoding='UTF-8', errors='surrogateescape') as file:
        file.write(config_text)


def merge_slices(data: str, slices, used_names=None) -> str:
    """Utility function to merge stored slices into new config file data. The names of the
    slices taken from 'slices' are appended to 'used_names' when it is a list."""
    pattern_start   = r'###  SLICE_MARK_START: (\w+)  ###.*'
    pattern_end     = r'###  SLICE_MARK_END: (\w+)  ###.*'
    matches_start   = list(re.finditer(pattern_start, data))
    matches_end     = list(re.finditer(pattern_end, data))
    data_slices     = []
    previous_end    = 0
    for begin, end in zip(matches_start, matches_end):
        slice_name = begin.group(1)
        if end.group(1) != slice_name:
            raise ValueError(f'Mismatched slice markers in config file:\n\t{slice_name}')
        slice_start     = begin.end()
        slice_end       = end.start()
        # add the part of the data before the slice, and the slice itself
        data_slices.extend([data[previous_end:slice_start],
                            slices.get(slice_name, data[slice_start:slice_end])])
        if used_names is not None and slice_name in slices:
            used_names.append(slice_name)
        previous_end = slice_end
    # add the part of the data after the last slice
    data_slices.append(data[previous_end:])
    #
    return "".join(data_slices)


def backup_toshy_config():
    """Backup existing Toshy config folder"""
    print(f'\n\n§  Backing up existing Toshy config folder...\n{cnfg.separator}')

    timestamp = datetime.datetime.now().strftime('_%Y%m%d_%H%M%S')
    toshy_cfg_bkups_base_dir  = os.path.join(home_dir, '.config', 'toshy_config_backups')
    toshy_cfg_bkup_timestamp_dir  = os.path.realpath(
        os.path.join(toshy_cfg_bkups_base_dir, 'toshy' + timestamp))

    if not os.path.exists(cnfg.toshy_dir_path):
        print(f'No existing Toshy folder to backup.')
        cnfg.backup_succeeded = True
    else:
        cfg_file_name           = 'toshy_config.py'
        cfg_file_path           = os.path.join(cnfg.toshy_dir_path, cfg_file_name)

        cfg_was_read, read_problem, mark_dropped = False, None, False
        # Kept in a local name: the settings are only written to for a link (tests build
        # settings objects with only the fields they use).
        cfg_is_link = os.path.islink(cfg_file_path)
        if cfg_is_link:
            # Read through the link like a file (below), and backed up with the content it
            # leads to; the user is told after the backup and again at the end.
            cnfg.linked_cfg_state = 'unread'
            try:
                cnfg.linked_cfg_target = os.readlink(cfg_file_path)
            except OSError:
                cnfg.linked_cfg_target = None
        if os.path.isfile(cfg_file_path):
            # Any report about the file is printed after the backup below, which keeps the
            # file as it is.
            cfg_was_read = True
            cnfg.existing_cfg_data, read_problem, mark_dropped = read_config_source(cfg_file_path)
            if cnfg.existing_cfg_data is not None:
                print(f'Prepared existing config file data for merging into new config.')
            if cnfg.existing_cfg_data is not None:
                try:
                    cnfg.existing_cfg_slices = extract_slices(cnfg.existing_cfg_data)
                except ValueError as value_err:
                    error(f'Problem extracting marked slices from existing config.\n\t{value_err}')
        else:
            print(f"No existing config file found at '{cfg_file_path}'.")

        if os.path.isfile(cnfg.db_file_path):
            db_backup_path = os.path.join(installer_tmp_dir(), cnfg.db_file_name)
            try:
                os.unlink(db_backup_path)
            except (FileNotFoundError, PermissionError, OSError): pass
            try:
                shutil.copy(cnfg.db_file_path, db_backup_path)
                cnfg.db_copy_made_this_run = True
            except (FileNotFoundError, PermissionError, OSError) as file_err:
                error(f"Problem copying preferences db file to {installer_tmp_dir()!a}:"
                        f"\n\t{str(file_err)!a}")
        else:
            print(f'No existing preferences db file found in {cnfg.toshy_dir_path}.')
        try:
            # Define the ignore function
            def ignore_venv(dirname, filenames):
                return ['.venv'] if '.venv' in filenames else []
            # Copy files recursively from source to destination
            shutil.copytree(cnfg.toshy_dir_path, toshy_cfg_bkup_timestamp_dir, ignore=ignore_venv,
                            copy_function=copy_for_backup)
        except shutil.Error as copy_error:
            print(f"Failed to copy directory: {copy_error}")
            safe_shutdown(1)
        except OSError as os_error:
            print(f"Failed to copy directory: {os_error}")
            safe_shutdown(1)
        print(f"Backup completed to '{toshy_cfg_bkup_timestamp_dir}'")
        cnfg.config_backup_dir_path = toshy_cfg_bkup_timestamp_dir
        if cfg_was_read and cnfg.existing_cfg_data is None:
            error(f'Problem reading the existing config file {message_path(cfg_file_path)}:')
            error(f'\t{read_problem}')
            error('Its customizations are not carried over to the new config file. The file is')
            error(f'kept unchanged in the backup: {message_path(toshy_cfg_bkup_timestamp_dir)}')
        elif cfg_was_read:
            mark_lines = (['It started with a UTF-8 byte order mark, which the keymapper cannot',
                            'load; the mark was dropped.'] if mark_dropped else [])
            byte_lines = config_byte_report(cnfg.existing_cfg_data)
            if byte_lines:
                warn(f'The existing config file {message_path(cfg_file_path)}:')
                for report_line in byte_lines + mark_lines:
                    warn(f'\t{report_line}')
                warn(f'The original is kept in the backup: {message_path(toshy_cfg_bkup_timestamp_dir)}')
            elif mark_lines:
                print(f'The existing config file {message_path(cfg_file_path)}:')
                for report_line in mark_lines:
                    print(f'\t{report_line}')
        if cfg_is_link:
            if not os.path.exists(cfg_file_path):
                cnfg.linked_cfg_state = 'dangling'
            elif cnfg.existing_cfg_data is not None:
                cnfg.linked_cfg_state = 'read'
            for notice_line in linked_cfg_notice_lines(after_install=False):
                warn(notice_line)
        cnfg.backup_succeeded = True
    show_task_completed_msg()


def copy_for_backup(src_path, dst_path):
    """The copy function of the config folder backup: shutil.copy2(), which copies what a
    symbolic link leads to, except for a link whose target does not exist, which is copied
    as a link with the same target instead of stopping the backup."""
    if os.path.islink(src_path) and not os.path.exists(src_path):
        os.symlink(os.readlink(src_path), dst_path)
        return dst_path
    return shutil.copy2(src_path, dst_path)


def linked_cfg_notice_lines(after_install):
    """The lines that tell the user the existing config file was a symbolic link (see
    backup_toshy_config()): after the backup (after_install False) and in the closing output
    (True). Empty when it was not a link."""
    link_state = getattr(cnfg, 'linked_cfg_state', None)
    if link_state is None:
        return []
    cfg_file_path = os.path.join(cnfg.toshy_dir_path, 'toshy_config.py')
    link_target = cnfg.linked_cfg_target
    target_text = (message_path(link_target) if link_target is not None
                    else 'a target that could not be read')
    if after_install:
        # The file's name only, to keep the closing lines short; the full path was given
        # after the backup.
        notice_lines = ["The config file 'toshy_config.py' was a symbolic link to",
                        f'    {target_text}.']
        if link_state == 'dangling':
            notice_lines += ['That target did not exist, so no customizations were carried over.',
                             'The installer put an ordinary file with the new config in its place.']
        elif link_state == 'unread':
            notice_lines += ['Its content could not be read, so no customizations were carried',
                             'over. The installer put an ordinary file with the new config in its',
                             "place and did not change the link's target."]
        elif cnfg.carried_cfg_names:
            notice_lines += ['The installer put an ordinary file in its place, with the marked',
                             'customizations carried over as usual, and did not change the',
                             "link's target."]
        else:
            notice_lines += ['The installer put an ordinary file with the new config in its place',
                             '(no marked customizations were carried over) and did not change the',
                             "link's target."]
        notice_lines += ['A dotfiles manager such as Home Manager may refuse to replace that file',
                         'on its next run until it is moved away or the manager is told to',
                         'overwrite it.']
        return notice_lines
    notice_lines = [f'The config file {message_path(cfg_file_path)} is a symbolic link to',
                    f'    {target_text}.']
    if link_state == 'dangling':
        notice_lines += ['That target does not exist, so there are no customizations to carry',
                         'over; the backup keeps the link as it is. The install puts an ordinary',
                         'file with the new config in place of the link.']
    elif link_state == 'unread':
        notice_lines += ['Its content could not be read, so its customizations are not carried',
                         'over. The install puts an ordinary file with the new config in place',
                         "of the link and does not change the link's target."]
    else:
        notice_lines += ['Its content was read and is kept in the backup. The install puts an',
                         'ordinary file in place of the link, with the marked customizations',
                         "carried over as usual, and does not change the link's target."]
    notice_lines += ['A dotfiles manager such as Home Manager may refuse to replace the new',
                     'file on its next run until it is moved away or the manager is told to',
                     'overwrite it.']
    return notice_lines


def show_linked_cfg_file_reminder(lb):
    """The end-of-install lines for a config file that was a symbolic link, if it was one."""
    notice_lines = linked_cfg_notice_lines(after_install=True)
    for line_index, notice_line in enumerate(notice_lines):
        prefix = 'ALERT: ' if line_index == 0 else ''
        print(f'{lb}  >>  {prefix}{notice_line}')


def _pasteable_path(path: str) -> str:
    """The path quoted for a shell, to paste into a command; ascii() when it holds bytes
    that are not valid UTF-8 (then it cannot be printed as it is)"""
    quoted = shlex.quote(path)
    try:
        quoted.encode('utf-8')
    except UnicodeEncodeError:
        return ascii(path)
    return quoted


def newest_backup_with_db() -> 'str | None':
    """The newest backup folder that holds a preferences db file: backup folders are named
    'toshy_YYYYMMDD_HHMMSS' (see backup_toshy_config()), so the last name in sorted order
    is the newest"""
    backups_base_dir = os.path.join(home_dir, '.config', 'toshy_config_backups')
    try:
        names = sorted(os.listdir(backups_base_dir), reverse=True)
    except OSError:
        return None
    for name in names:
        if re.fullmatch(r'toshy_\d{8}_\d{6}', name) is None:
            continue
        backup_dir = os.path.join(backups_base_dir, name)
        if os.path.isfile(os.path.join(backup_dir, cnfg.db_file_name)):
            return backup_dir
    return None


def show_unrestored_db_copy(db_backup_path: str):
    """Tell the user about a preferences db copy in the temporary folder that this run did
    not make (left by an earlier run that did not finish, or could not remove it): it is
    not restored and is left in place, and here is how to put it back by hand"""
    db_target_path = os.path.join(cnfg.toshy_dir_path, cnfg.db_file_name)
    warn(f"A preferences db copy left by an earlier run (one that did not finish, or could "
            f"not remove the copy) was found at {db_backup_path!a} and was not restored "
            f"(it is left in place).")
    backup_dir = newest_backup_with_db()
    if backup_dir is not None:
        warn(f"The newest backup folder holding a preferences db file is {backup_dir!a}.")
    else:
        backups_base_dir = os.path.join(home_dir, '.config', 'toshy_config_backups')
        warn(f"Backups of the config folder are kept in {backups_base_dir!a}.")
    warn(f"To use the copy, stop Toshy and run:\n\t"
            f"cp -- {_pasteable_path(db_backup_path)} {_pasteable_path(db_target_path)}")


def install_toshy_files():
    """Install Toshy files"""
    print(f'\n\n§  Installing Toshy files...\n{cnfg.separator}')
    if not cnfg.backup_succeeded:
        error(f'Backup of Toshy config folder failed? Bailing out.')
        safe_shutdown(1)
    keymapper_tmp_dir           = os.path.basename(cnfg.keymapper_tmp_path)
    try:
        if os.path.exists(cnfg.toshy_dir_path):
            try:
                shutil.rmtree(cnfg.toshy_dir_path)
            except (OSError, PermissionError, FileNotFoundError) as file_err:
                error(f'Problem removing existing Toshy config folder after backup:\n\t{file_err}')
        patterns_to_ignore = [
            '.git',
            '.git_hooks',
            '.git_hooks_install.sh',
            '.github',
            '.gitignore',
            '__pycache__',
            'CONTRIBUTING.md',
            'DO_NOT_USE_requirements.txt',
            'flake.lock',
            'flake.nix',
            'nix',
            keymapper_tmp_dir,
            'kwin-application-switcher',
            'LICENSE',
            'packages.json',
            'prep_centos_before_setup.sh',
            'pyrightconfig.json',
            'README.md',
            'requirements.txt',
            'reset_dev_beta.sh',
            'ruff.toml',
            'sync_vendors.sh',
            this_file_name,
            'tests',
            'vendors',
        ]
        # must use list unpacking (*) ignore_patterns() requires individual pattern arguments
        ignore_fn = shutil.ignore_patterns(*patterns_to_ignore)
        # Copy files recursively from source to destination
        shutil.copytree(this_file_dir, cnfg.toshy_dir_path, ignore=ignore_fn)
    except shutil.Error as copy_error:
        error(f"Failed to copy directory: {copy_error}")
    except OSError as os_error:
        error(f"Failed to create backup directory: {os_error}")
    if cnfg.barebones_config is True:
        toshy_default_cfg_barebones = os.path.join(
            cnfg.toshy_dir_path, 'default-toshy-config', 'toshy_config_barebones.py')
        toshy_new_cfg = os.path.join(
            cnfg.toshy_dir_path, 'toshy_config.py')
        shutil.copy(toshy_default_cfg_barebones, toshy_new_cfg)
        print(f'Installed default "barebones" Toshy config file.')
    else:
        toshy_default_cfg = os.path.join(
            cnfg.toshy_dir_path, 'default-toshy-config', 'toshy_config.py')
        toshy_new_cfg = os.path.join(
            cnfg.toshy_dir_path, 'toshy_config.py')
        shutil.copy(toshy_default_cfg, toshy_new_cfg)
        print(f'Installed default Toshy config file.')
    print(f"Toshy files installed in '{cnfg.toshy_dir_path}'.")

    # Copy the existing user prefs database file back, only when this run made the copy: a
    # copy left in the temporary folder by an earlier run (one that ended early, or whose
    # removal below failed) is never restored, so a later fresh install (config folder
    # removed by hand) does not bring back an old database; such a copy is left in place and
    # the user is told how to restore it by hand. Once restored (copied, same size), this
    # run's copy is removed.
    db_backup_path = os.path.join(installer_tmp_dir(), cnfg.db_file_name)
    if cnfg.db_copy_made_this_run and os.path.isfile(db_backup_path):
        restore_problem = None
        try:
            shutil.copy(db_backup_path, cnfg.toshy_dir_path)
            restored_size = os.path.getsize(cnfg.db_file_path)
            copy_size = os.path.getsize(db_backup_path)
            if restored_size != copy_size:
                restore_problem = (f'the restored file has {restored_size} bytes, '
                                    f'the copy {copy_size}')
        except (FileExistsError, FileNotFoundError, PermissionError, OSError) as file_err:
            restore_problem = str(file_err)
        if restore_problem is None:
            print('Copied preferences db file from existing config folder.')
            try:
                os.unlink(db_backup_path)
            except OSError as file_err:
                error(f"Problem removing the preferences db copy {db_backup_path!a} (a later "
                        f"run will not use it):\n\t{str(file_err)!a}")
        else:
            error(f"Could not restore the preferences db file into {cnfg.toshy_dir_path!a}:"
                    f"\n\t{restore_problem!a}")
            # This run made the copy, so it also backed up the config folder (a failed
            # backup ends the run)
            error(f"The preferences db file is in this run's backup of the config folder: "
                    f"{cnfg.config_backup_dir_path!a}")
    elif os.path.isfile(db_backup_path):
        show_unrestored_db_copy(db_backup_path)

    # Apply user customizations to the new config file.
    new_cfg_file = os.path.join(cnfg.toshy_dir_path, 'toshy_config.py')
    merged_names, written_names = [], []
    if cnfg.existing_cfg_slices is not None:
        try:
            with open(new_cfg_file, 'r', encoding='UTF-8') as file:
                new_cfg_data = file.read()
        except (FileNotFoundError, PermissionError, OSError) as file_err:
            error(f'Problem reading new config file:\n\t{file_err}')
            safe_shutdown(1)
        merged_cfg_data = None
        try:
            merged_cfg_data = merge_slices(new_cfg_data, cnfg.existing_cfg_slices, merged_names)
        except ValueError as value_err:
            error(f'Problem when merging user customizations with new config file:\n\t{value_err}')
        if merged_cfg_data is not None:
            try:
                write_config_text(new_cfg_file, merged_cfg_data)
            except (FileNotFoundError, PermissionError, OSError) as file_err:
                error(f'Problem writing to new config file:\n\t{file_err}')
                safe_shutdown(1)
            print(f"Existing user customizations applied to the new config file.")
            written_names = merged_names
    cnfg.carried_cfg_names = written_names
    report_carried_bytes(written_names)
    show_task_completed_msg()


def report_carried_bytes(written_names):
    """Warn, after the new config is written, whether the customizations written into it
    (written_names) hold bytes of the old config that the keymapper may not compile."""
    if cnfg.existing_cfg_data is None:
        return
    report_lines = carried_byte_report(
        cnfg.existing_cfg_data, cnfg.existing_cfg_slices, written_names)
    if report_lines:
        warn('About the customizations of the existing config file:')
        for report_line in report_lines:
            warn(f'\t{report_line}')


class PythonVenvQuirksHandler():
    """Object to contain methods for prepping specific distro variants that
        need some extra work while installing the Python virtual environment"""

    def get_glib_version(self):
        """
        Get installed GLib version via pkg-config.
        Returns tuple (major, minor) or None if check fails.
        """
        for cmd in ['pkg-config', 'pkgconf']:
            if not shutil.which(cmd):
                continue
            try:
                result = subprocess.run(
                    [cmd, '--modversion', 'glib-2.0'],
                    stdout=PIPE, stderr=PIPE, universal_newlines=True, timeout=5
                )
                if result.returncode == 0:
                    version_str = result.stdout.strip()
                    parts = version_str.split('.')
                    if len(parts) >= 2:
                        return (int(parts[0]), int(parts[1]))
            except (subprocess.TimeoutExpired, ValueError, OSError):
                continue
        return None

    def should_pin_pygobject(self):
        """
        Determine if PyGObject should be pinned to <=3.50.0.
        PyGObject >= 3.51.0 requires GLib >= 2.80 (girepository-2.0).
        Returns True if pinning needed, False if system supports PyGObject 3.51+.
        """

        print('Checking if PyGObject should be pinned to <=3.50.0 ...')

        # First check to see if distro-specific handler already pinned PyGObject,
        # probably to an earlier version than 3.50.0.
        pinned_pkgs = [pkg for pkg in pip_pkgs if pkg.startswith('pygobject<=')]
        if pinned_pkgs:
            print(f'  PyGObject already pinned: {pinned_pkgs}')
            return False

        glib_version = self.get_glib_version()

        if glib_version is None:
            print('  Could not determine GLib version, should pin PyGObject<=3.50.0')
            return True

        major, minor = glib_version
        if (major, minor) < (2, 80):
            print(f'  GLib {major}.{minor} < 2.80, should pin PyGObject<=3.50.0')
            return True

        print(f'  GLib {major}.{minor} >= 2.80, no PyGObject pinning needed')
        return False

    def handle_venv_quirks_CentOS_7(self):
        print('Handling Python virtual environment quirks in CentOS 7...')
        # Avoid using systemd packages/services for CentOS 7
        cnfg.systemctl_present = False
        global pip_pkgs

        # Path where Python 3.8 should have been installed by this point
        rh_python38 = '/opt/rh/rh-python38/root/usr/bin/python3.8'
        if os.path.isfile(rh_python38) and os.access(rh_python38, os.X_OK):
            print("Good, Python version 3.8 is installed.")
        else:
            error("Error: Python version 3.8 is not installed. ")
            error("Failed to install Toshy from admin user first?")
            safe_shutdown(1)

        # Pin 'evdev' pip package to version 1.6.1 for CentOS 7 to
        # deal with ImportError and undefined symbol UI_GET_SYSNAME
        pip_pkgs = [pkg if pkg != "evdev" else "evdev==1.6.1" for pkg in pip_pkgs]

        # Pin 'pygobject' to <=3.44.1 for CentOS 7 compatibility
        pip_pkgs = [pkg if pkg != "pygobject" else "pygobject<=3.44.1" for pkg in pip_pkgs]
        print('  PyGObject pinned to <=3.44.1 for compatibility with distro')

    def handle_venv_quirks_CentOS_Stream_8(self):
        print('Handling Python virtual environment quirks in CentOS Stream 8...')

        # TODO: Add higher version if ever necessary (keep minimum 3.8)
        min_mnr_ver = cnfg.curr_py_rel_ver_mnr - 3           # check up to 2 vers before current
        max_mnr_ver = cnfg.curr_py_rel_ver_mnr + 3           # check up to 3 vers after current

        py_minor_ver_rng = range(max_mnr_ver, min_mnr_ver, -1)
        if py_interp_ver_tup < cnfg.curr_py_rel_ver_tup:
            print(f"Checking for appropriate Python version on system...")
            for check_py_minor_ver in py_minor_ver_rng:
                if shutil.which(f'python3.{check_py_minor_ver}'):
                    cnfg.py_interp_path = shutil.which(f'python3.{check_py_minor_ver}')
                    cnfg.py_interp_ver_str = f'3.{check_py_minor_ver}'
                    print(f'Found Python version {cnfg.py_interp_ver_str} available.')
                    break
            else:
                error(  f'ERROR: Did not find any appropriate Python interpreter version.')
                safe_shutdown(1)

        # Pin 'pygobject' to <=3.44.1 for CentOS Stream 8 compatibility
        global pip_pkgs
        pip_pkgs = [pkg if pkg != "pygobject" else "pygobject<=3.44.1" for pkg in pip_pkgs]
        print('  PyGObject pinned to <=3.44.1 for compatibility with distro')

    def handle_venv_quirks_Leap(self):
        print('Handling Python virtual environment quirks in Leap...')
        if is_Leap_16_or_later():
            # Leap 16 and later: the system Python is current, use it as on Tumbleweed.
            return
        # Change the Python interpreter path to use current release version from pkg list
        # if distro is openSUSE Leap type (instead of using old 3.6 Python version).
        if shutil.which(f'python{cnfg.curr_py_rel_ver_str}'):
            cnfg.py_interp_path = shutil.which(f'python{cnfg.curr_py_rel_ver_str}')
            cnfg.py_interp_ver_str = cnfg.curr_py_rel_ver_str
        else:
            print(  f'Current stable Python release version '
                    f'({cnfg.curr_py_rel_ver_str}) not found. ')
            safe_shutdown(1)

    def handle_venv_quirks_OpenMandriva(self):
        print('Handling Python virtual environment quirks in OpenMandriva...')
        # We need to run the exact same command twice on OpenMandriva, for unknown reasons.
        # So this instance of the command is just "prep" for the seemingly duplicate
        # command that follows it in setup_python_vir_env(). From '/', as there.
        subprocess.run(cnfg.venv_cmd_lst, check=True, cwd='/')

    def handle_venv_quirks_RHEL(self):
        print('Handling Python virtual environment quirks in RHEL-type distros...')
        # TODO: Add higher version if ever necessary (keep minimum 3.8)
        potential_versions = ['3.17', '3.16', '3.15', '3.14', '3.13',
                                '3.12', '3.11', '3.10', '3.9', '3.8']
        for version in potential_versions:
            # check if the version is already installed
            if shutil.which(f'python{version}'):
                cnfg.py_interp_path     = shutil.which(f'python{version}')
                cnfg.py_interp_ver_str  = version
                break

        # Pin 'pygobject' to <=3.44.1 for RHEL 8.x compatibility
        # Only needed for RHEL 8, not 9+
        if env_ctx.distro_mjr_ver == '8':
            global pip_pkgs
            pip_pkgs = [pkg if pkg != "pygobject" else "pygobject<=3.44.1" for pkg in pip_pkgs]
            print('  PyGObject pinned to <=3.44.1 for compatibility with distro')


# This FAILED to solve the issue of venv breaking when system Python version changes. Unused.
# def create_virtualenv_with_bootstrap():
#     """Creates a virtual environment using virtualenv installed in a temporary bootstrap venv.

#     Args:
#         python_interpreter: Path to Python interpreter to use
#         target_venv_path: Path where the final virtualenv should be created

#     This approach uses a temporary bootstrap venv to install virtualenv, then uses
#     that to create a more robust final virtual environment with better isolation.
#     """

#     python_interpreter          = cnfg.py_interp_path
#     target_venv_path            = cnfg.venv_path
#     bootstrap_venv_path         = f"{target_venv_path}_bootstrap"

#     try:
#         # Create bootstrap venv
#         print("Creating bootstrap Python environment...")
#         bootstrap_venv_cmd      = [python_interpreter, '-m', 'venv', bootstrap_venv_path]
#         subprocess.run(bootstrap_venv_cmd, check=True)

#         # Handle OpenMandriva's odd need for double venv creation to overcome a bug where
#         # the venv is only partially populated with the necessary components.
#         if env_ctx.DISTRO_ID == 'openmandriva':
#             print("Handling OpenMandriva venv creation quirk...")
#             subprocess.run(bootstrap_venv_cmd, check=True)  # Second run, same command!

#         # Install 'virtualenv' in bootstrap venv, to be used to create final venv
#         print("Installing 'virtualenv' in bootstrap environment...")
#         bootstrap_pip_cmd       = os.path.join(bootstrap_venv_path, 'bin', 'pip')
#         # Upgrading pip avoids notice about newer version of pip being available
#         subprocess.run([bootstrap_pip_cmd, 'install', '--upgrade', 'pip'], check=True)
#         subprocess.run([bootstrap_pip_cmd, 'install', '--upgrade', 'virtualenv'], check=True)

#         # Use bootstrap's virtualenv to create final venv
#         virtualenv_cmd_path     = os.path.join(bootstrap_venv_path, 'bin', 'virtualenv')
#         final_venv_cmd_lst      = [
#             virtualenv_cmd_path,
#             '--copies',                 # Use copies instead of symlinks
#             '--download',               # Download latest pip/setuptools
#             '--always-copy',            # Copy all files, never symlink
#             '--no-periodic-update',     # Prevent automatic updates
#             target_venv_path
#         ]

#         print(f'Creating final virtual environment...')
#         print(f'Full command: {" ".join(final_venv_cmd_lst)}')
#         subprocess.run(final_venv_cmd_lst, check=True)

#     except subprocess.CalledProcessError as proc_err:
#         error(f"Failed during bootstrap/virtualenv creation: {proc_err}")
#         if os.path.exists(bootstrap_venv_path):
#             shutil.rmtree(bootstrap_venv_path)
#         safe_shutdown(1)

#     finally:
#         # Clean up bootstrap venv
#         print("Cleaning up bootstrap environment...")
#         if os.path.exists(bootstrap_venv_path):
#             shutil.rmtree(bootstrap_venv_path)


def setup_python_vir_env():
    """Setup a virtual environment to install Python packages"""
    venv_quirks_handler = PythonVenvQuirksHandler()

    print(f'\n\n§  Setting up the Python virtual environment...\n{cnfg.separator}')

    # Create the virtual environment if it doesn't exist, while handling any
    # venv quirks/prep that is sometimes necessary.
    if not os.path.exists(cnfg.venv_path):

        print(f"Using Python version: '{cnfg.py_interp_ver_str}'")

        # Define clear condition variables with short names
        is_CentOS_7             = env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver == '7'
        is_CentOS_8             = env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver == '8'
        is_CentOS_7_or_8        = env_ctx.DISTRO_ID == 'centos' and env_ctx.distro_mjr_ver in ['7', '8']
        is_Leap_based           = env_ctx.DISTRO_ID in distro_groups_map['leap-based']
        is_RHEL_based           = env_ctx.DISTRO_ID in distro_groups_map['rhel-based']

        # Order of elifs is very delicate unless conditions are 100% mutually exclusive,
        # but the venv quirks handlers are set up to be independent (unlike distro quirks).
        if True is False: pass  # Dummy 'if' to equalize all 'elif' branches below

        elif is_CentOS_7:
            venv_quirks_handler.handle_venv_quirks_CentOS_7()

        elif is_CentOS_8:
            venv_quirks_handler.handle_venv_quirks_CentOS_Stream_8()

        elif is_Leap_based:
            venv_quirks_handler.handle_venv_quirks_Leap()

        elif is_RHEL_based and not is_CentOS_7_or_8:
            venv_quirks_handler.handle_venv_quirks_RHEL()

        # Pin PyGObject if GLib is too old (< 2.80) for PyGObject >= 3.51.0
        # Some distros also might have venv quirks handlers that pin PyGObject if
        # they don't have appropriate girepository 2.0 support packages available.
        # RHEL 8 and related are already pinning to <=3.44.1, so we must do this
        # check after the distro-specific handlers run above, pinning only if
        # necessary, and only if not already pinned.
        if venv_quirks_handler.should_pin_pygobject():
            global pip_pkgs
            pip_pkgs = [pkg if pkg != "pygobject" else "pygobject<=3.50.0" for pkg in pip_pkgs]

        try:
            # This FAILED to solve issue of venv breaking when system Python version changes.
            # # Use a bootstrap venv with virtualenv to create final venv
            # create_virtualenv_with_bootstrap()

            print(f'Full venv command: {" ".join(cnfg.venv_cmd_lst)}')
            # From '/': with '-m' Python puts the working folder first on the module path,
            # so a stray 'venv.py' or 'virtualenv.py' in the folder the installer was started
            # from would run instead. The command's paths are absolute.
            subprocess.run(cnfg.venv_cmd_lst, check=True, cwd='/')

            if env_ctx.DISTRO_ID in ['openmandriva']:
                venv_quirks_handler.handle_venv_quirks_OpenMandriva()

        except subprocess.CalledProcessError as proc_err:
            error(f'ERROR: Problem creating the Python virtual environment:\n\t{proc_err}')
            safe_shutdown(1)

    # We do not need to "activate" the venv right now, just create it
    print(f'Python virtual environment setup complete.')
    print(f"Location: '{cnfg.venv_path}'")
    show_task_completed_msg()


# Headers that some distros keep in a subfolder of '/usr/include' instead of in it directly
# (openSUSE Leap and Tumbleweed, and the MicroOS family that shares Tumbleweed's packages).
# The pip builds of 'xkbcommon' and 'pywayland' include them as '<xkbcommon/xkbcommon.h>' and
# '<wayland-client-core.h>', so the subfolder must be on C_INCLUDE_PATH there.
# Each entry: (subfolder of the include root, header path the build includes).
moved_header_dirs_lst = [
    ('libxkbcommon',    os.path.join('xkbcommon', 'xkbcommon.h')),
    ('wayland',         'wayland-client-core.h'),
]


def add_moved_header_dirs_to_C_INCLUDE_PATH(include_root: str = '/usr/include'):
    """Put on C_INCLUDE_PATH each subfolder from 'moved_header_dirs_lst' that holds its header
    while the include root itself does not, so the pip builds find it. Decided from the files
    on this system, not from the distro ID. An existing C_INCLUDE_PATH value is kept, after
    the added folders; a folder already on it is not added again."""
    added_dirs = []
    for sub_dir, header in moved_header_dirs_lst:
        moved_dir = os.path.join(include_root, sub_dir)
        if (os.path.isfile(os.path.join(moved_dir, header))
                and not os.path.isfile(os.path.join(include_root, header))):
            added_dirs.append(moved_dir)

    existing_value = os.environ.get('C_INCLUDE_PATH', '')
    existing_dirs = existing_value.split(':') if existing_value else []
    added_dirs = [d for d in added_dirs if d not in existing_dirs]
    if not added_dirs:
        return

    os.environ['C_INCLUDE_PATH'] = ':'.join(added_dirs + existing_dirs)
    print(f"C_INCLUDE_PATH updated: {os.environ['C_INCLUDE_PATH']!a}")


def clear_PYTHONPATH_for_pip():
    """Remove PYTHONPATH from the installer's environment, so a value the user had set cannot
    reach pip in the venv or anything the installer starts later. Prints a line only when a
    non-empty value was removed (an empty value adds nothing to the module path)."""
    old_value = os.environ.pop('PYTHONPATH', None)
    if old_value:
        print(f"Cleared PYTHONPATH for the pip steps (was '{old_value}').")


def install_pip_packages():
    """Install `pip` packages in the prepped Python virtual environment"""
    print(f'\n\n§  Installing/upgrading Python venv packages...\n{cnfg.separator}')

    global pip_pkgs

    venv_python_cmd = os.path.join(cnfg.venv_path, 'bin', 'python')
    venv_pip_cmd    = os.path.join(cnfg.venv_path, 'bin', 'pip')

    # Configure build paths to use venv's Python
    # Will this help avoid build issues when venv Python and system Python are different versions?

    # '-I': with '-c' Python puts the working folder first on the module path, and the folder
    # the installer was started from could hold a stray 'sysconfig.py'. These lines need
    # nothing from the environment.
    include_path = subprocess.check_output(
        [venv_python_cmd, '-I', '-c', 'import sysconfig; print(sysconfig.get_path("include"))'],
        universal_newlines=True
    ).strip()

    lib_path = subprocess.check_output(
        [venv_python_cmd, '-I', '-c',
            'import sysconfig; print(sysconfig.get_config_var("LIBDIR"))'],
        universal_newlines=True
    ).strip()

    clear_PYTHONPATH_for_pip()

    print(f"Setting CFLAGS to: -I{include_path}")
    os.environ['CFLAGS'] = f"-I{include_path}"

    print(f"Setting LDFLAGS to: -L{lib_path}")
    os.environ['LDFLAGS'] = f"-L{lib_path}"

    # Also when the venv already exists (a reinstall), so it is not left to the venv quirks
    add_moved_header_dirs_to_C_INCLUDE_PATH()

    # Bypass the install of 'dbus-python' pip package if option passed to 'install' command.
    # Diminishes peripheral app functionality and disables some Wayland methods, but
    # allows installing Toshy even when 'dbus-python' build throws errors during install.
    if cnfg.no_dbus_python:
        pip_pkgs = [pkg for pkg in pip_pkgs if pkg != "dbus-python"]

        # We also need to remove the 'dbus-python' dependency line from the keymapper's
        # 'pyproject.toml' file before proceeding with pip_pkgs install sequence.
        # File will be at: ./keymapper-temp/pyproject.toml
        # Make backup with a filename that will be ignored and edit original in place.
        toml_file_path = os.path.join(this_file_dir, cnfg.keymapper_tmp_path, 'pyproject.toml')
        backup_path = toml_file_path + ".bak"

        try:
            shutil.copyfile(toml_file_path, backup_path)

            # Read the original file and filter out the specified dependency
            with open(toml_file_path, "r") as file:
                lines = file.readlines()

            # Write the changes back to the original file
            with open(toml_file_path, "w") as file:
                for line in lines:
                    if 'dbus-python' not in line:
                        file.write(line)
        except FileNotFoundError:
            print('\n\n')
            print(f"Error: The file '{toml_file_path}' does not exist.")
            print('\n\n')
        except IOError as e:
            print('\n\n')
            print(f"IO error occurred:\n\t{str(e)}")
            print('\n\n')

    # Filter out systemd packages if no 'systemctl' present
    filtered_pip_pkgs   = [
        pkg for pkg in pip_pkgs
        if cnfg.systemctl_present or 'systemd' not in pkg
    ]

    commands        = [
        [venv_python_cmd, '-m', 'pip', 'install', '--upgrade', 'pip'],
        [venv_pip_cmd, 'install', '--upgrade', 'wheel'],
        [venv_pip_cmd, 'install', '--upgrade', 'setuptools'],
        [venv_pip_cmd, 'install', '--upgrade', 'pillow'],
        [venv_pip_cmd, 'install', '--upgrade'] + filtered_pip_pkgs
    ]
    for command in commands:
        # From '/': 'python -m pip' puts the working folder first on the module path, where a
        # stray 'pip' module would be run instead. The commands name packages only, no
        # relative paths, so the folder changes nothing else for them.
        result = subprocess.run(command, cwd='/')
        if result.returncode != 0:
            error(f'Problem installing/upgrading Python packages. Installer exiting.')
            safe_shutdown(1)
    if os.path.exists(cnfg.keymapper_tmp_path):
        result = subprocess.run([venv_pip_cmd, 'install', '--upgrade', cnfg.keymapper_tmp_path])
        if result.returncode != 0:
            error(f'Problem installing/upgrading keymapper utility.')
            safe_shutdown(1)
    else:
        error(f'Temporary keymapper clone folder missing. Unable to install keymapper.')
        safe_shutdown(1)
    show_task_completed_msg()


###################################################################################################
##  POLO WINDOW INFORMATION HELPER - START
###################################################################################################

# Polo (MATE on Wayland) offers its window information protocol only to a program that Polo
# starts itself from an autostart entry, that is a root-owned file run directly, that has only
# root-owned code loaded, and whose program name is on Polo's GSettings list of trusted
# components. Toshy installs a small root-owned helper for that ('polo-provider/' in the repo),
# which publishes the focused window in a state file that the rest of Toshy reads.

polo_install_prefix         = '/usr/local'
polo_trusted_component      = 'toshy-window-info'
polo_gsettings_schema       = 'org.mate.polo.session'
polo_gsettings_key          = 'trusted-components'
polo_autostart_file_name    = 'Toshy_Polo_Window_Info.desktop'
polo_src_dir_name           = 'polo-provider'
polo_site_pkg_dir_names     = ['pywayland', 'pywayland.libs', 'cffi', 'cffi.libs', 'pycparser']
polo_dist_info_rgx          = re.compile(r'^(pywayland|cffi|pycparser)-[^/]+\.dist-info$')
polo_cffi_backend_rgx       = re.compile(r'^_cffi_backend[^/]*\.so$')

# Asks the venv's own Python where the packages the helper needs really are.
polo_venv_query_code        = '''
import json, os, sys
found = {}
for name in ("pywayland", "cffi", "_cffi_backend", "pycparser"):
    try:
        module = __import__(name)
    except Exception:
        continue
    module_file = getattr(module, "__file__", None)
    if module_file:
        found[name] = os.path.realpath(module_file)
pywayland_module = sys.modules.get("pywayland")
print(json.dumps({
    "version": "%d.%d" % sys.version_info[:2],
    "prefix": os.path.realpath(sys.prefix),
    "base_executable": getattr(sys, "_base_executable", "") or "",
    "modules": found,
    "pywayland_version": getattr(pywayland_module, "__version__", "") or "",
}))
'''

# The names the helper's layout puts directly in each top folder: the current layout's, those of
# earlier released layouts (the same so far: 'protocols_scanner_0418' and '_0419' since the helper
# was added), and the elevated step's own temporary names. The elevated step deletes or replaces
# only a top folder whose entries all have these names (an empty one passes); a test checks that
# every top-level name of the staged tree is here.
polo_layout_top_names       = {
    'libexec_dir':  [polo_trusted_component, f'.{polo_trusted_component}.new',
                        'protocols_scanner_0418', 'protocols_scanner_0419'],
    'lib_dir':      ['site', '.site.new', '.site.old'],
}
# The elevated step's temporary names, each with the name it stands for. Walks count the paths
# below a leftover of an interrupted run under that name, so a tree accepted within the limits
# stays within them while it is renamed aside and removed.
polo_layout_leftover_names  = {
    '.site.new':                        'site',
    '.site.old':                        'site',
    f'.{polo_trusted_component}.new':   polo_trusted_component,
}


def polo_install_paths(prefix=polo_install_prefix):
    """Return the folders and the helper path that the Polo helper install owns under 'prefix'."""
    libexec_dir             = os.path.join(prefix, 'libexec', 'toshy-provider')
    lib_dir                 = os.path.join(prefix, 'lib', 'toshy-provider')
    return {
        'libexec_dir':      libexec_dir,
        'lib_dir':          lib_dir,
        'site_dir':         os.path.join(lib_dir, 'site'),
        'provider_path':    os.path.join(libexec_dir, polo_trusted_component),
    }


def polo_state_file_path():
    """Path of the state file the helper publishes (see 'polo-provider/')."""
    # The helper's rule: XDG_RUNTIME_DIR only when it is an absolute path
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR', '')
    if not os.path.isabs(runtime_dir):
        runtime_dir = '/run/user/{}'.format(os.getuid())
    return os.path.join(runtime_dir, 'toshy-window-info', 'state.json')


def polo_sha256_of_bytes(data):
    return hashlib.sha256(data).hexdigest()


# What a walk of the helper's folders reads at most. The real tree (pywayland 0.4.19, cffi 2.1.1,
# pycparser 3.12, Python 3.13) is in brackets: past a limit the walk stops and names the path and
# the limit, instead of reading on (PoloTreeProblem).
polo_walk_depth_limit           = 16                    # folders below a top folder [3]
polo_walk_folder_entries_limit  = 1000                  # entries in one folder [59]
polo_walk_total_entries_limit   = 5000                  # entries in both folders [about 180 installed]
polo_walk_path_bytes_limit      = 512                   # bytes of a path below a top folder [74]
polo_manifest_file_limit        = 16 * 1024 * 1024      # bytes of one file [about 0.35 MiB]
polo_manifest_total_limit       = 64 * 1024 * 1024      # bytes of all files [about 3.3 MiB]


class PoloTreeProblem(Exception):
    """Something in a helper tree that is not read: a file that is not a regular file (for
    example a named pipe or a device put there after the ownership walk), or a tree past one of
    the walk's limits. Its text is the reason, naming the path."""


class PoloTreeBudget:
    """What one walk over both of the helper's folders may still read: entries and bytes."""

    def __init__(self):
        self.entries_left   = polo_walk_total_entries_limit
        self.bytes_left     = polo_manifest_total_limit


class PoloAdminReason(str):
    """A problem with the installed helper that only an administrator can fix by hand (the
    installer refuses to replace or read what it names): the text, with the path
    ('admin_path') and what must be done ('admin_fix', completing "An administrator must
    first ...") for the advice that goes with it."""
    admin_path  = None
    admin_fix   = ''


def polo_admin_reason(text, admin_path=None, admin_fix=''):
    """'text' as a PoloAdminReason (plain text when there is no 'admin_path')."""
    if admin_path is None:
        return str(text)
    reason              = PoloAdminReason(text)
    reason.admin_path   = admin_path
    reason.admin_fix    = admin_fix
    return reason


def polo_walk_tree(root_dir, budget=None, walk_error=None, root_rel_path='', skip=None):
    """Yield (path, lstat() result) for 'root_dir' and everything under it: the folder first,
    then each folder's entries sorted by name, depth first. Iterative, with an explicit stack, so
    the depth of a tree cannot exhaust Python's recursion (os.walk() recurses before Python 3.12),
    and a folder is listed only when lstat() shows a real folder (a link is not followed).
    Raises PoloTreeProblem past polo_walk_depth_limit, polo_walk_folder_entries_limit,
    polo_walk_path_bytes_limit or the entries left in 'budget' (a PoloTreeBudget), without
    reading further. A folder that cannot be listed or a path that cannot be looked at goes to
    'walk_error' (raised when that is None). Depth and path bytes count from the top folder:
    'root_dir' itself, or, for a source that the staging copies, the top folder it will be
    copied into, with 'root_rel_path' its place below it (for example 'site/pywayland'), so that
    a source within the limits stays within them once staged. Below a top folder, a leftover
    name of the elevated step counts as the name it stands for (polo_layout_leftover_names). A
    name for which 'skip' returns true is neither counted nor walked (what the staging copy
    leaves out)."""
    budget          = budget or PoloTreeBudget()
    root_bytes      = len(os.fsencode(root_dir)) - (len(os.fsencode(os.sep + root_rel_path))
                                                    if root_rel_path else 0)
    root_depth      = len(root_rel_path.split(os.sep)) if root_rel_path else 0
    where           = " below the helper's top folder once installed" if root_rel_path else f" below {root_dir!a}"

    def on_error(os_err):
        if walk_error is None:
            raise os_err
        walk_error(os_err)

    try:
        root_stat = os.lstat(root_dir)
    except OSError as os_err:
        on_error(os_err)
        return
    if len(os.fsencode(root_dir)) - root_bytes > polo_walk_path_bytes_limit:
        raise PoloTreeProblem(f"{root_dir!a} is longer than {polo_walk_path_bytes_limit} bytes{where}, "
                                "longer than a path of the helper can be")
    yield root_dir, root_stat
    if not stat.S_ISDIR(root_stat.st_mode):
        return
    if root_depth > polo_walk_depth_limit:
        raise PoloTreeProblem(f"{root_dir!a} is nested more than {polo_walk_depth_limit} folders deep"
                                f"{where}, deeper than the helper's folders go")
    stack = [(root_dir, root_depth, 0)]
    while stack:
        dir_path, depth, extra_bytes = stack.pop()
        names = []
        try:
            with os.scandir(dir_path) as dir_entries:
                for dir_entry in dir_entries:
                    if skip is not None and skip(dir_entry.name):
                        continue
                    names.append(dir_entry.name)
                    if len(names) > polo_walk_folder_entries_limit:
                        raise PoloTreeProblem(f"{dir_path!a} holds more than {polo_walk_folder_entries_limit} "
                                                "entries, more than a folder of the helper can")
        except OSError as os_err:
            on_error(os_err)
            continue
        budget.entries_left -= len(names)
        if budget.entries_left < 0:
            raise PoloTreeProblem(f"the helper's folders hold more than {polo_walk_total_entries_limit} "
                                    f"entries (at {dir_path!a}), more than the helper can")
        sub_dirs = []
        for name in sorted(names):
            path = os.path.join(dir_path, name)
            name_extra = extra_bytes
            if dir_path == root_dir and not root_rel_path and name in polo_layout_leftover_names:
                name_extra = (len(os.fsencode(name)) -
                                len(os.fsencode(polo_layout_leftover_names[name])))
            if len(os.fsencode(path)) - root_bytes - name_extra > polo_walk_path_bytes_limit:
                raise PoloTreeProblem(f"{path!a} is longer than {polo_walk_path_bytes_limit} bytes{where}, "
                                        "longer than a path of the helper can be")
            try:
                path_stat = os.lstat(path)
            except OSError as os_err:
                on_error(os_err)
                continue
            yield path, path_stat
            if stat.S_ISDIR(path_stat.st_mode):
                if depth + 1 > polo_walk_depth_limit:
                    raise PoloTreeProblem(f"{path!a} is nested more than {polo_walk_depth_limit} folders "
                                            f"deep{where}, deeper than the helper's folders go")
                sub_dirs.append((path, name_extra))
        stack.extend((sub_dir, depth + 1, sub_extra) for sub_dir, sub_extra in reversed(sub_dirs))


def polo_file_type_desc(mode):
    """'a named pipe (FIFO)', 'a socket' and so on, for a file mode from lstat() or fstat()."""
    for type_test, type_desc in [(stat.S_ISFIFO, 'a named pipe (FIFO)'), (stat.S_ISSOCK, 'a socket'),
                                    (stat.S_ISCHR, 'a character device'), (stat.S_ISBLK, 'a block device'),
                                    (stat.S_ISLNK, 'a symbolic link'), (stat.S_ISDIR, 'a folder'),
                                    (stat.S_ISREG, 'a regular file')]:
        if type_test(mode):
            return type_desc
    return 'a special file'


def polo_open_regular_file(file_path, dir_fd=None):
    """Open 'file_path' for reading without following a symbolic link (O_NOFOLLOW) and without
    waiting on a named pipe or a device (O_NONBLOCK), then refuse what the descriptor shows is
    not a regular file, so a file swapped after the ownership walk cannot make the read block.
    With 'dir_fd', the file is its last name in that open folder. Returns a binary file object.
    Raises PoloTreeProblem, or OSError for a read error."""
    open_flags = (os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY |
                    getattr(os, 'O_CLOEXEC', 0))
    open_name = file_path if dir_fd is None else os.path.basename(file_path)
    try:
        file_fd = os.open(open_name, open_flags, dir_fd=dir_fd)
    except OSError:
        # A link (ELOOP) or a socket (ENXIO) cannot be opened: say what it is, not the errno
        try:
            path_mode = os.stat(open_name, dir_fd=dir_fd, follow_symlinks=False).st_mode
        except OSError:
            path_mode = None
        if path_mode is not None and not stat.S_ISREG(path_mode):
            raise PoloTreeProblem(f"{file_path!a} is {polo_file_type_desc(path_mode)}, "
                                    "not a regular file, when its content is read") from None
        raise
    try:
        file_mode = os.fstat(file_fd).st_mode
        if not stat.S_ISREG(file_mode):
            raise PoloTreeProblem(f"{file_path!a} is {polo_file_type_desc(file_mode)}, "
                                    "not a regular file, when its content is read")
        return os.fdopen(file_fd, 'rb')
    except BaseException:
        os.close(file_fd)
        raise


def polo_file_entry(file_path, split_shebang=False, budget=None):
    """Describe one file for the manifest. For the helper script the first line (the shebang)
    is kept apart from the rest, so a different interpreter shows up as its own difference.
    Reads at most polo_manifest_file_limit bytes, and at most the bytes left in 'budget' (a
    PoloTreeBudget for the whole manifest). Raises PoloTreeProblem for a file that is not a
    regular file or is past a limit, OSError for a read error."""
    left = polo_manifest_total_limit if budget is None else budget.bytes_left
    with polo_open_regular_file(file_path) as file:
        data = file.read(min(polo_manifest_file_limit, left) + 1)
    if len(data) > polo_manifest_file_limit:
        raise PoloTreeProblem(f"{file_path!a} is larger than {polo_manifest_file_limit // 1024 // 1024} "
                                "MiB, more than a file of the helper can be")
    if len(data) > left:
        raise PoloTreeProblem(f"the helper's files add up to more than "
                                f"{polo_manifest_total_limit // 1024 // 1024} MiB (at {file_path!a}), "
                                "more than the helper can be")
    if budget is not None:
        budget.bytes_left -= len(data)
    if split_shebang:
        first_line, _, body = data.partition(b'\n')
        return ('script', first_line.decode('utf-8', 'replace'), len(body),
                polo_sha256_of_bytes(body))
    return ('file', len(data), polo_sha256_of_bytes(data))


def polo_tree_manifest(root_dir, rel_prefix, script_rel_path=None, budget=None):
    """Map 'rel_prefix/relative path' to a description of each folder, file and symbolic link
    under 'root_dir' (polo_walk_tree()). Returns an empty dict when 'root_dir' does not exist.
    Raises OSError when a file cannot be read or a folder cannot be listed, PoloTreeProblem as
    polo_walk_tree() and polo_file_entry()."""
    manifest = {}
    budget = budget or PoloTreeBudget()
    if not os.path.lexists(root_dir):
        return manifest
    if os.path.islink(root_dir) or not os.path.isdir(root_dir):
        manifest[rel_prefix] = ('not-a-folder',)
        return manifest
    for path, path_stat in polo_walk_tree(root_dir, budget=budget):
        rel_path = rel_prefix if path == root_dir else os.path.join(rel_prefix,
                                                                    os.path.relpath(path, root_dir))
        if stat.S_ISDIR(path_stat.st_mode):
            manifest[rel_path] = ('dir',)
        elif stat.S_ISLNK(path_stat.st_mode):
            manifest[rel_path] = ('link', os.readlink(path))
        else:
            manifest[rel_path] = polo_file_entry(path, budget=budget,
                                                    split_shebang=rel_path == script_rel_path)
    return manifest


def polo_build_manifest(prefix):
    """Manifest of the Polo helper layout under 'prefix' (the real prefix or a staging folder),
    with one PoloTreeBudget for both folders."""
    paths           = polo_install_paths(prefix)
    script_rel_path = os.path.join('libexec', 'toshy-provider', polo_trusted_component)
    manifest        = {}
    budget          = PoloTreeBudget()
    manifest.update(polo_tree_manifest(paths['libexec_dir'], os.path.join('libexec', 'toshy-provider'),
                                        script_rel_path=script_rel_path, budget=budget))
    manifest.update(polo_tree_manifest(paths['lib_dir'], os.path.join('lib', 'toshy-provider'),
                                        budget=budget))
    return manifest


def polo_manifest_entries_match(wanted_entry, installed_entry):
    """True when two manifest entries describe the same thing (for the helper script: the same
    shebang line and the same content after it)."""
    return wanted_entry == installed_entry


def polo_manifest_differences(wanted, installed):
    """Return readable differences between the wanted and the installed manifest (empty list
    when they match)."""
    differences = []
    for rel_path in sorted(set(wanted) | set(installed)):
        wanted_entry    = wanted.get(rel_path)
        installed_entry = installed.get(rel_path)
        if wanted_entry is None:
            differences.append(f"not part of this version: {rel_path!a}")
        elif installed_entry is None:
            differences.append(f"not installed yet: {rel_path!a}")
        elif polo_manifest_entries_match(wanted_entry, installed_entry):
            continue
        elif wanted_entry[0] == 'script' and installed_entry[0] == 'script' \
                and wanted_entry[1] != installed_entry[1]:
            differences.append(f"interpreter line differs: {rel_path!a} "
                                f"({installed_entry[1]!a} becomes {wanted_entry[1]!a})")
        else:
            differences.append(f"content differs: {rel_path!a}")
    return differences


def polo_tree_ownership_problems(root_dirs, read_errors=None):
    """Walk each folder (polo_walk_tree(), one PoloTreeBudget for all): every folder and file
    must be owned by root:root and must not be writable by group or others; nothing but folders
    and regular files (no symbolic links, which the install never creates, no named pipes,
    sockets or devices) and no '__pycache__' folders. Only names and lstat() are used, no
    content. A tree past a walk limit adds that problem and ends the walk. A folder that cannot
    be listed, or a path that cannot be looked at, raises OSError, unless 'read_errors' is a
    list: then the error is added to it and the walk goes on."""
    walk_error  = None if read_errors is None else read_errors.append
    budget      = PoloTreeBudget()
    problems    = []
    for root_dir in root_dirs:
        if os.path.islink(root_dir) or not os.path.isdir(root_dir):
            problems.append(f"{root_dir!a} is missing or is not a folder")
            continue
        try:
            for path, path_stat in polo_walk_tree(root_dir, budget=budget, walk_error=walk_error):
                if stat.S_ISLNK(path_stat.st_mode):
                    problems.append(f"{path!a} is a symbolic link")
                    continue
                if not (stat.S_ISDIR(path_stat.st_mode) or stat.S_ISREG(path_stat.st_mode)):
                    problems.append(f"{path!a} is {polo_file_type_desc(path_stat.st_mode)}, "
                                    "not a file or folder")
                    continue
                if path_stat.st_uid != 0 or path_stat.st_gid != 0:
                    problems.append(f"{path!a} is owned by uid {path_stat.st_uid}, "
                                    f"gid {path_stat.st_gid}, not root:root")
                if path_stat.st_mode & 0o022:
                    problems.append(f"{path!a} is writable by group or others "
                                    f"(mode {oct(stat.S_IMODE(path_stat.st_mode))})")
                if stat.S_ISDIR(path_stat.st_mode) and os.path.basename(path) == '__pycache__':
                    problems.append(f"{path!a} is a cache folder that should not be there")
        except PoloTreeProblem as tree_problem:
            # The elevated step does not remove a tree past the walk's limits either
            problems.append(polo_admin_reason(str(tree_problem), root_dir,
                                                f"remove {root_dir!a} by hand: the installer does not "
                                                "remove a tree past the limits of its walk"))
            break
    return problems


def polo_os_error_desc(os_err):
    """Describe a file error with the path it names, for example "'<path>': Permission denied"."""
    if getattr(os_err, 'filename', None):
        return f"{os_err.filename!a}: {os_err.strerror or os_err}"
    return str(os_err)


polo_unreadable_msg         = (f"Check the permissions under '{polo_install_prefix}/libexec/toshy-provider' and\n"
                                f"'{polo_install_prefix}/lib/toshy-provider' (or remove those folders), then run "
                                "the installer again.")


def polo_unknown_top_name(top_dir, key):
    """The name of an entry in the top folder 'top_dir' that is not in polo_layout_top_names[key],
    or None (also when the folder cannot be listed: the ownership walk reports that). Reads at
    most one entry more than the layout has names, however many the folder holds."""
    try:
        with os.scandir(top_dir) as entries:
            for entry in entries:
                if entry.name not in polo_layout_top_names[key]:
                    return entry.name
    except OSError:
        return None
    return None


def polo_existing_paths_problem(paths, prefix=polo_install_prefix):
    """Check that the helper's folders are exactly the expected paths and, where they exist,
    real folders owned by root (not symbolic links) holding only names of the helper's layout
    (polo_layout_top_names), and that an existing helper is a regular file. Returns a
    description of the first problem (a PoloAdminReason naming the path that an administrator
    must fix or remove by hand), or None."""
    expected = polo_install_paths(prefix)

    def by_hand(text, path):
        return polo_admin_reason(text, path, f"fix or remove {path!a} by hand: the installer "
                                                "refuses to replace it")
    for key in ['libexec_dir', 'lib_dir']:
        path = paths.get(key)
        if path != expected[key]:
            return f"{path!a} is not the expected path {expected[key]!a}"
        if not os.path.lexists(path):
            continue
        if os.path.islink(path):
            return by_hand(f"{path!a} is a symbolic link", path)
        if not os.path.isdir(path):
            return by_hand(f"{path!a} is not a folder", path)
        if os.lstat(path).st_uid != 0:
            return by_hand(f"{path!a} is not owned by root, so this installer did not create it", path)
        unknown_name = polo_unknown_top_name(path, key)
        if unknown_name is not None:
            entry_path = os.path.join(path, unknown_name)
            return polo_admin_reason(f"{path!a} holds {unknown_name!a}, which is not a name of the "
                                        "helper's layout", entry_path,
                                        f"move or remove {entry_path!a} by hand: the installer "
                                        "deletes only what it recognises as the helper's")
    provider_path = paths.get('provider_path')
    if provider_path != expected['provider_path']:
        return f"{provider_path!a} is not the expected path {expected['provider_path']!a}"
    if os.path.lexists(provider_path):
        provider_stat = os.lstat(provider_path)
        if not stat.S_ISREG(provider_stat.st_mode):
            return by_hand(f"{provider_path!a} is not a regular file", provider_path)
    return None


def polo_read_pyvenv_cfg(venv_path):
    """Return the 'key = value' pairs of the venv's 'pyvenv.cfg' (empty dict if unreadable)."""
    cfg_values = {}
    try:
        with open(os.path.join(venv_path, 'pyvenv.cfg'), 'r', encoding='utf-8') as file:
            for line in file:
                key, sep, value = line.partition('=')
                if sep:
                    cfg_values[key.strip().casefold()] = value.strip()
    except OSError:
        pass
    return cfg_values


def polo_resolve_base_interpreter(venv_path, venv_info):
    """Return the real path of the system interpreter the venv was created from, or None."""
    cfg_values      = polo_read_pyvenv_cfg(venv_path)
    candidates      = []
    if cfg_values.get('executable'):
        candidates.append(cfg_values['executable'])
    if cfg_values.get('home'):
        candidates.append(os.path.join(cfg_values['home'], f"python{venv_info.get('version')}"))
        candidates.append(os.path.join(cfg_values['home'], 'python3'))
    if venv_info.get('base_executable'):
        candidates.append(venv_info['base_executable'])
    venv_real_path  = os.path.realpath(venv_path)
    for candidate in candidates:
        real_path = os.path.realpath(candidate)
        if real_path.startswith(venv_real_path + os.sep):
            continue    # the venv's own copy, not the system interpreter
        if os.path.isfile(real_path):
            return real_path
    return None


polo_min_python_version     = (3, 8)    # the helper needs 3.8+, and pywayland 0.4.17+ needs 3.8


def polo_python_version_problem(version_str):
    """Returns why Python 'version_str' ("major.minor") cannot run the helper, or None."""
    try:
        version_tpl = tuple(int(part) for part in str(version_str).split('.')[:2])
    except ValueError:
        version_tpl = ()
    min_str = '.'.join(str(part) for part in polo_min_python_version)
    if len(version_tpl) != 2:
        return "the Python version of the Toshy venv ('{}') is not known".format(version_str)
    if version_tpl < polo_min_python_version:
        return ("the Toshy venv uses Python '{}', but the helper needs Python {} or newer"
                .format(version_str, min_str))
    return None


def polo_interpreter_file_problem(interp_path):
    """Polo trusts the helper only if its interpreter is a root-owned regular file that group and
    others cannot write. Returns why 'interp_path' is not, or None."""
    try:
        interp_stat = os.stat(interp_path)
    except OSError as os_err:
        return f"the interpreter {interp_path!a} cannot be read ({polo_os_error_desc(os_err)})"
    if not stat.S_ISREG(interp_stat.st_mode):
        return f"the interpreter {interp_path!a} is not a regular file"
    if interp_stat.st_uid != 0:
        return f"the interpreter {interp_path!a} is not owned by root"
    if interp_stat.st_mode & 0o022:
        return f"the interpreter {interp_path!a} is writable by group or others"
    return None


polo_step_min_python_version = (3, 6)    # the elevated step runs on Python 3.6 or newer


def polo_interpreter_problem(interp_path, venv_version_str=None):
    """The one check of an interpreter that runs the helper or the elevated step, for the install
    and for uninstall: a root-owned regular file that group and others cannot write
    (polo_interpreter_file_problem()), with no white space in its path, that is a Python: run
    here, as this user and never as root, with '-I -c' it must print its version, which must be
    'venv_version_str' (the install: the Toshy venv's) or, without one, 3.6 or newer, which the
    elevated step needs (uninstall). Returns why 'interp_path' is unsuitable, or None."""
    if not interp_path:
        return "the system Python that the Toshy venv was created from could not be found"
    if any(char.isspace() for char in interp_path):
        return f"the interpreter path {interp_path!a} contains white space"
    file_problem = polo_interpreter_file_problem(interp_path)
    if file_problem:
        return file_problem
    cmd_lst = [interp_path, '-I', '-c', 'import sys; print("%d.%d" % sys.version_info[:2])']
    try:
        result = subprocess.run(cmd_lst, stdout=PIPE, stderr=PIPE, universal_newlines=True,
                                timeout=30)
    except (OSError, subprocess.SubprocessError) as run_err:
        return f"the interpreter {interp_path!a} could not be run ({run_err!a})"
    reported = result.stdout.strip() if result.returncode == 0 else ''
    if venv_version_str is not None:
        if reported != venv_version_str:
            return (f"the interpreter {interp_path!a} reports version {reported!a}, "
                    f"but the Toshy venv uses Python {venv_version_str!a}")
        return None
    try:
        version_tpl = tuple(int(part) for part in reported.split('.'))
    except ValueError:
        version_tpl = ()
    if len(version_tpl) != 2 or version_tpl < polo_step_min_python_version:
        min_str = '.'.join(str(part) for part in polo_step_min_python_version)
        return (f"the interpreter {interp_path!a} does not report a Python version of {min_str} "
                f"or newer (it printed {reported!a})")
    return None


def polo_readable(text):
    """'text' from outside the program (a command's output, an error text with a path in it)
    made safe to print: what UTF-8 cannot encode is written as a backslash escape, while line
    breaks and other characters stay as they are."""
    return text.encode('utf-8', 'backslashreplace').decode('utf-8')


polo_venv_query_timeout     = 60


def polo_query_venv(venv_python_path):
    """Ask the venv's own Python where pywayland and cffi are. Returns a dict, or None after
    reporting why not."""
    cmd_lst = [venv_python_path, '-I', '-c', polo_venv_query_code]
    print(f"Asking the venv Python {venv_python_path!a} where pywayland and cffi are (waits for "
            f"it to finish, at most {polo_venv_query_timeout} seconds)...")
    try:
        result = subprocess.run(cmd_lst, stdout=PIPE, stderr=PIPE, universal_newlines=True,
                                errors='backslashreplace', timeout=polo_venv_query_timeout)
        if result.returncode != 0:
            query_problem = result.stderr.strip()
        else:
            return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as query_err:
        query_problem = str(query_err)
    error(f"Asking the venv Python {venv_python_path!a} about its packages failed:\n\t" +
            polo_readable(query_problem).replace('\n', '\n\t'))
    return None


def polo_collect_site_items(venv_info, venv_path):
    """Return (list of paths to copy from the venv's site folders, problem or None)."""
    modules         = venv_info.get('modules') or {}
    for required_name in ['pywayland', 'cffi', '_cffi_backend']:
        if required_name not in modules:
            return [], f"the Toshy venv has no usable {required_name!a} module"
    site_dirs       = []
    for name, module_file in sorted(modules.items()):
        if name == '_cffi_backend':
            site_dir = os.path.dirname(module_file)
        else:
            site_dir = os.path.dirname(os.path.dirname(module_file))   # <site>/<pkg>/__init__.py
        if site_dir not in site_dirs:
            site_dirs.append(site_dir)
    venv_real_path  = os.path.realpath(venv_path)
    items_by_name   = {}
    for site_dir in site_dirs:
        if not site_dir.startswith(venv_real_path + os.sep):
            return [], f"the folder {site_dir!a} is outside the Toshy venv {venv_real_path!a}"
        for name in sorted(os.listdir(site_dir)):
            full_path = os.path.join(site_dir, name)
            wanted = (
                (name in polo_site_pkg_dir_names and os.path.isdir(full_path)) or
                (polo_dist_info_rgx.match(name) and os.path.isdir(full_path)) or
                (polo_cffi_backend_rgx.match(name) and os.path.isfile(full_path))
            )
            if not wanted:
                continue
            if name in items_by_name and items_by_name[name] != full_path:
                return [], f"{name!a} is present in two site folders of the venv"
            items_by_name[name] = full_path
    return [items_by_name[name] for name in sorted(items_by_name)], None


polo_stage_ignore_fn        = shutil.ignore_patterns('__pycache__', '*.pyc')


def polo_stage_skips(name):
    """True for a name the staging copy leaves out (polo_stage_ignore_fn)."""
    return bool(polo_stage_ignore_fn('', [name]))


def polo_check_source_tree(src_path, budget, rel_path):
    """Before 'src_path' (a file or a folder of this Toshy folder or its venv) is copied into the
    staging folder: walk it (polo_walk_tree()) and refuse a symbolic link or a special file,
    which copytree() would follow or block on and the installed helper may not hold, and a file
    or files past polo_manifest_file_limit or the bytes left in 'budget' (from lstat(), before
    anything is copied). 'rel_path' is where it goes below its top folder ('site/<name>' or
    '<name>'), so depth and path bytes count as they will once staged. Raises PoloTreeProblem,
    OSError when it cannot be walked."""
    for path, path_stat in polo_walk_tree(src_path, budget=budget, root_rel_path=rel_path,
                                            skip=polo_stage_skips):
        if not (stat.S_ISDIR(path_stat.st_mode) or stat.S_ISREG(path_stat.st_mode)):
            raise PoloTreeProblem(f"{path!a} is {polo_file_type_desc(path_stat.st_mode)}, which the "
                                    "helper's copy cannot hold")
        if stat.S_ISREG(path_stat.st_mode):
            if path_stat.st_size > polo_manifest_file_limit:
                raise PoloTreeProblem(f"{path!a} is larger than {polo_manifest_file_limit // 1024 // 1024} "
                                        "MiB, more than a file of the helper can be")
            budget.bytes_left -= path_stat.st_size
            if budget.bytes_left < 0:
                raise PoloTreeProblem(f"the helper's files add up to more than "
                                        f"{polo_manifest_total_limit // 1024 // 1024} MiB (at {path!a}), "
                                        "more than the helper can be")


def polo_stage_files(stage_prefix, src_dir, site_item_paths, interp_path):
    """Lay out the helper under 'stage_prefix' exactly as it will be installed under the real
    prefix, with the helper's first line pointing at 'interp_path'. Each folder or file copied
    is walked first (polo_check_source_tree(), one PoloTreeBudget for all), so the copy is
    within the walk's limits; then the staged tree is counted as the elevated step counts it
    (its entries and its files' bytes, in a new PoloTreeBudget), so that a tree the step would
    refuse for its size is refused here, before elevation, and one it accepts is accepted here.
    Raises PoloTreeProblem, OSError, ValueError or shutil.Error."""
    paths           = polo_install_paths(stage_prefix)
    ignore_fn       = polo_stage_ignore_fn
    source_budget   = PoloTreeBudget()
    os.makedirs(paths['libexec_dir'])
    os.makedirs(paths['site_dir'])

    script_src_path = os.path.join(src_dir, polo_trusted_component)
    with polo_open_regular_file(script_src_path) as file:
        script_data = file.read(polo_manifest_file_limit + 1)
    if len(script_data) > polo_manifest_file_limit:
        raise PoloTreeProblem(f"{script_src_path!a} is larger than {polo_manifest_file_limit // 1024 // 1024} "
                                "MiB, more than a file of the helper can be")
    if not script_data.startswith(b'#!'):
        raise ValueError(f"{script_src_path!a} has no '#!' line")
    _, _, script_body = script_data.partition(b'\n')
    with open(paths['provider_path'], 'wb') as file:
        file.write(f'#!{interp_path} -I\n'.encode() + script_body)

    for name in sorted(os.listdir(src_dir)):
        full_path = os.path.join(src_dir, name)
        if name.startswith('protocols_scanner_') and os.path.isdir(full_path) \
                and not os.path.islink(full_path):
            polo_check_source_tree(full_path, source_budget, name)
            shutil.copytree(full_path, os.path.join(paths['libexec_dir'], name), ignore=ignore_fn)

    for item_path in site_item_paths:
        dest_path = os.path.join(paths['site_dir'], os.path.basename(item_path))
        polo_check_source_tree(item_path, source_budget, os.path.join('site', os.path.basename(item_path)))
        if os.path.isdir(item_path):
            shutil.copytree(item_path, dest_path, ignore=ignore_fn)
        else:
            shutil.copy2(item_path, dest_path)

    staged_budget   = PoloTreeBudget()
    for root_dir in [paths['libexec_dir'], paths['lib_dir']]:
        for path, path_stat in polo_walk_tree(root_dir, budget=staged_budget):
            if stat.S_ISDIR(path_stat.st_mode):
                os.chmod(path, 0o755)
                continue
            staged_budget.bytes_left -= path_stat.st_size
            if staged_budget.bytes_left < 0:
                raise PoloTreeProblem(f"the helper's files add up to more than "
                                        f"{polo_manifest_total_limit // 1024 // 1024} MiB (at {path!a}), "
                                        "more than the helper can be")
            os.chmod(path, 0o755 if path_stat.st_mode & 0o111 else 0o644)
    os.chmod(paths['provider_path'], 0o755)


def polo_signal_running_provider(provider_path, after_msg):
    """Ask a running helper to exit (after an update, so that Polo starts the newly installed
    file in its place; or at uninstall). Signals only the pid from the helper's state file, only
    if that process belongs to this user and runs 'provider_path', and only once (repeated
    exits stop Polo's restarts). 'after_msg' is printed after the signal was sent."""
    state_path = polo_state_file_path()
    try:
        with open(state_path, 'r', encoding='utf-8') as file:
            state_data = json.load(file)
    except FileNotFoundError:
        print(f"No helper state file '{state_path}'. No running helper to restart.")
        return
    except (OSError, ValueError) as read_err:
        print(f"Could not read the helper state file '{state_path}' ({read_err}). "
                "Not signalling anything.")
        return

    provider_pid = state_data.get('provider_pid') if isinstance(state_data, dict) else None
    if not isinstance(provider_pid, int) or isinstance(provider_pid, bool) or provider_pid <= 1:
        print(f"The helper state file '{state_path}' names no valid pid. Not signalling anything.")
        return

    try:
        with open(f'/proc/{provider_pid}/cmdline', 'rb') as file:
            cmdline_args = [arg.decode('utf-8', 'replace') for arg in file.read().split(b'\0')]
        proc_owner_uid = os.stat(f'/proc/{provider_pid}').st_uid
    except OSError:
        print(f"The helper (pid {provider_pid}) is not running. Nothing to restart.")
        return

    if provider_path not in cmdline_args or proc_owner_uid != os.getuid():
        print(f"Process {provider_pid} is not this user's '{provider_path}'. Not signalling it.")
        return

    try:
        os.kill(provider_pid, signal.SIGTERM)
        print(f"Asked the running helper (pid {provider_pid}) to exit. {after_msg}")
    except OSError as kill_err:
        print(f"Could not signal the helper (pid {provider_pid}): {kill_err}")


def polo_autostart_entry_state():
    """What is at this user's autostart entry path for the helper: ('ours', '') for a regular
    file (not a link) with the content Toshy installs, ('absent', '') for nothing, or ('other',
    what it is) for anything else (a folder, a link, a file that cannot be read or holds other
    content). Only 'ours' counts as an entry Polo will start the helper from."""
    src_path    = os.path.join(cnfg.toshy_dir_path, 'desktop', polo_autostart_file_name)
    dest_path   = os.path.join(autostart_dir_path, polo_autostart_file_name)
    if not os.path.lexists(dest_path):
        return 'absent', ''
    if os.path.islink(dest_path):
        return 'other', "it is a symbolic link"
    if not os.path.isfile(dest_path):
        return 'other', "it is not a regular file"
    try:
        with open(src_path, 'rb') as file:
            entry_data = file.read()
        with open(dest_path, 'rb') as file:
            if file.read() != entry_data:
                return 'other', "its content is not the entry Toshy installs"
    except OSError as file_err:
        return 'other', f"it cannot be read ({polo_os_error_desc(file_err)})"
    return 'ours', ''


def polo_write_autostart_entry():
    """Copy the helper's autostart entry into the autostart folder as a real file, unless it is
    already there (polo_autostart_entry_state() 'ours'). Polo judges a user's entry by the
    program on its 'Exec=' line, so the file is copied, not linked. Prints nothing. Returns
    ('written' or 'unchanged', ''), or ('error', what went wrong)."""
    src_path    = os.path.join(cnfg.toshy_dir_path, 'desktop', polo_autostart_file_name)
    dest_path   = os.path.join(autostart_dir_path, polo_autostart_file_name)
    if polo_autostart_entry_state()[0] == 'ours':
        return 'unchanged', ''
    tmp_path    = dest_path + '.tmp'
    try:
        with open(src_path, 'rb') as file:
            entry_data = file.read()
        ensure_XDG_autostart_dir_exists()
        if os.path.islink(dest_path):
            os.remove(dest_path)
        with open(tmp_path, 'wb') as file:
            file.write(entry_data)
        os.replace(tmp_path, dest_path)
        return 'written', ''
    except OSError as file_err:
        try:
            if os.path.isfile(tmp_path) and not os.path.islink(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return 'error', polo_os_error_desc(file_err)


def polo_current_helper_inputs(src_dir):
    """Check what the helper this source tree would install is made from: its source in
    'src_dir', the Toshy venv's Python version, the root-owned system interpreter and the venv's
    pywayland and cffi. Returns (interpreter path, site items), or None after reporting why not."""
    if not os.path.isfile(os.path.join(src_dir, polo_trusted_component)):
        error(f"The helper source folder {src_dir!a} is missing or incomplete.")
        return None

    venv_python     = os.path.join(cnfg.venv_path, 'bin', 'python')
    venv_info       = polo_query_venv(venv_python)
    if venv_info is None:
        return None

    version_problem = polo_python_version_problem(venv_info.get('version'))
    if version_problem:
        error(f"Cannot install the helper: {version_problem}.")
        return None

    interp_path     = polo_resolve_base_interpreter(cnfg.venv_path, venv_info)
    interp_problem  = polo_interpreter_problem(interp_path, venv_info.get('version'))
    if interp_problem:
        error(f"Polo would not trust the helper: {interp_problem}.")
        print("The helper must run on a root-owned system Python of the same version as the")
        print("Toshy venv. Create the venv with the distro's Python to get Polo support.")
        return None
    print(f"Helper interpreter: {interp_path!a} (pywayland {venv_info.get('pywayland_version')!a})")

    site_items, site_problem = polo_collect_site_items(venv_info, cnfg.venv_path)
    if site_problem:
        error(f"Cannot copy the libraries the helper needs: {site_problem}.")
        return None
    return interp_path, site_items


polo_check_timeout          = 30


def polo_tmp_dir():
    """installer_tmp_dir() without its exit: raises OSError when no folder for temporary files
    can be used, so the status can say so instead of stopping the installer."""
    global _installer_tmp_dir
    if _installer_tmp_dir is None:
        _installer_tmp_dir = decide_installer_tmp_dir()[0]
    return _installer_tmp_dir


# Errors while reading the installed helper that are evidence about it: this user cannot read
# it, so Polo cannot run it for this user either. Any other error (EIO, ENOMEM, ESTALE, EMFILE,
# EINTR, and ENOENT or ENOTDIR from a file that went away during the check, as with an install
# running at the same time) says nothing about the files and leaves the status unknown.
polo_permission_errnos      = (errno.EACCES, errno.EPERM)
polo_vanished_errnos        = (errno.ENOENT, errno.ENOTDIR)


def polo_replace_state_error(os_err, paths):
    """Whether 'os_err', an error reading the installed helper, is one the elevated step repairs
    by replacing the tree, so that the install hands the tree to it and the status does not ask
    an administrator: permission denied (polo_permission_errnos) at
        - a top folder itself,
        - a name in the libexec top folder other than the helper program (the protocol folders,
          which every install rebuilds), or
        - a leftover name of the step (polo_layout_leftover_names) in either top folder, or
          anything below one,
    where that path and every folder from the top folder down to it are owned by root and not
    writable by group or others. That is where an install or an uninstall that stopped partway
    could leave a folder this user cannot read. No other account can make such a state: it can
    neither create nor chown anything as root, nor add a name to a folder only root can write.
    And the step does with it only what it does with any tree it replaces. An unreadable entry
    anywhere else stays a reason for an administrator (polo_read_error_status())."""
    err_path = getattr(os_err, 'filename', None)
    if os_err.errno not in polo_permission_errnos or not err_path:
        return False
    for key in ('libexec_dir', 'lib_dir'):
        top_dir = paths[key]
        if err_path != top_dir and not err_path.startswith(top_dir + os.sep):
            continue
        rel_parts = err_path[len(top_dir) + 1:].split(os.sep) if err_path != top_dir else []
        if rel_parts and rel_parts[0] not in polo_layout_leftover_names and \
                not (key == 'libexec_dir' and len(rel_parts) == 1 and rel_parts[0] != polo_trusted_component):
            return False
        path = top_dir
        for part in [''] + rel_parts:
            path = os.path.join(path, part) if part else path
            try:
                path_stat = os.lstat(path)
            except OSError:
                return False
            if path_stat.st_uid != 0 or path_stat.st_mode & 0o022:
                return False
        return True
    return False


def polo_read_error_status(os_err):
    """The status for an error while reading the installed helper (polo_permission_errnos)."""
    err_path = getattr(os_err, 'filename', None)
    if os_err.errno in polo_permission_errnos:
        paths = polo_install_paths()
        # The install reads the installed files as this user and skips what it cannot read
        return 'against', polo_admin_reason(
            f"this user cannot read {err_path!a}, so the helper cannot be loaded or checked for "
            "this user", err_path,
            f"make {err_path!a} readable for this user, or remove {paths['libexec_dir']!a} and "
            f"{paths['lib_dir']!a}: the installer does not replace a helper it cannot read")
    if os_err.errno in polo_vanished_errnos:
        return 'unknown', (f"a file disappeared while the helper was being checked ({err_path!a}), "
                            "possibly an install running at the same time; run the command again")
    return 'unknown', f"its files could not be read: {polo_os_error_desc(os_err)}"


def polo_check_problem(paths):
    """Run the installed helper's self-check, printing only the line that says what it waits
    for. Returns ('passed', ''), ('failed', reason) when it ran and reported a failure, or
    ('not-run', reason) when it could not be run or did not finish, which says nothing about the
    helper. The only place that runs it."""
    check_env = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
    print(f"Running the installed helper's self-check {paths['provider_path']!a} with '--check' "
            f"(waits for it to finish, at most {polo_check_timeout} seconds)...")
    try:
        result = subprocess.run([paths['provider_path'], '--check'], stdout=PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True,
                                errors='backslashreplace', timeout=polo_check_timeout,
                                env=check_env)
    except subprocess.TimeoutExpired:
        return 'not-run', f"its self-check did not finish within {polo_check_timeout} seconds"
    except (OSError, subprocess.SubprocessError) as run_err:
        return 'not-run', f"its self-check could not be run: {polo_readable(str(run_err))}"
    if result.returncode == 0:
        return 'passed', ''
    last_lines = result.stdout.strip().splitlines()[-1:]
    return 'failed', (f"its self-check failed (exit status {result.returncode})" +
                        (f": {last_lines[0]}" if last_lines else ''))


def polo_root_only_problem(path, path_stat):
    """Why 'path' (with 'path_stat', from the descriptor that is read) is not owned by root or is
    writable by group or others, or None."""
    if path_stat.st_uid != 0:
        return f"{path!a} is owned by uid {path_stat.st_uid}, not by root"
    if path_stat.st_mode & 0o022:
        return f"{path!a} is writable by group or others"
    return None


def polo_shebang_interpreter(provider_path):
    """The interpreter on the installed helper's first line, which the install writes as
    '#!<absolute path> -I', read so that only root can have written it: the helper's folder (the
    libexec top folder) is opened without following a link at its name, and its descriptor must
    show a folder owned by root that group and others cannot write; the helper is opened in it
    without following a link, and its descriptor must show a regular file with the same owner
    and modes. The line read is the content of that descriptor. Returns (path, None), or (None,
    why not). Raises OSError when the helper cannot be read, PoloTreeProblem when it is not a
    regular file. The status (after its ownership walk) and uninstall's choice of interpreter
    (polo_removal_interpreter()) both read the line here."""
    top_dir = os.path.dirname(provider_path)
    top_fd = os.open(top_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW |
                                getattr(os, 'O_CLOEXEC', 0))
    try:
        top_problem = polo_root_only_problem(top_dir, os.fstat(top_fd))
        if top_problem:
            return None, top_problem
        file = polo_open_regular_file(provider_path, dir_fd=top_fd)
    finally:
        os.close(top_fd)
    with file:
        file_problem = polo_root_only_problem(provider_path, os.fstat(file.fileno()))
        if file_problem:
            return None, file_problem
        first_line = file.readline(4096).decode('utf-8', 'replace').rstrip('\n')
    interp_path = first_line[2:-3] if first_line.startswith('#!') and first_line.endswith(' -I') else ''
    if not os.path.isabs(interp_path) or any(char.isspace() for char in interp_path):
        return None, (f"its first line {first_line!a} is not the '#!<python> -I' line "
                        "the installer writes")
    return interp_path, None


def polo_count_suffix(items):
    return f" (and {len(items) - 1} more)" if len(items) > 1 else ''


def polo_helper_status(paths=None, src_dir=None):
    """Judge the installed helper from what is on disk, without the Toshy venv and without admin
    rights. Returns one of:
        ('absent', '')          neither of the helper's folders exists
        ('current', '')         the helper program and its protocol modules equal this source
                                tree's (with the interpreter on the installed first line), that
                                interpreter is a root-owned regular file, every installed file and
                                folder is root-owned and not writable by group or others, and
                                '--check' passes
        ('older', reason)       all of that, but the program or its protocol modules differ from
                                this source tree's: it stays in use, with this user's entries as
                                they are, until an install replaces it
        ('against', reason)     evidence against it: a bad layout (polo_existing_paths_problem()),
                                a wrong owner, mode or type anywhere in the tree from the top
                                folders down, a tree past a walk limit (polo_walk_tree()), a
                                missing program or interpreter, a first line that is not the
                                helper's, a file or folder this user cannot read
                                (polo_permission_errnos), a file that is not a regular file or
                                is larger than a helper's files can be when its content is read
                                (PoloTreeProblem), or a '--check' that ran and failed
        ('unknown', reason)     no evidence either way: this source tree has no usable helper to
                                compare with or cannot be staged, a read error that is not a
                                permission error, or '--check' could not be run or did not finish
    The checks that need no content (owners, modes and types) run first, so an error while
    reading content cannot hide them. The copy of pywayland and cffi is not compared with the
    venv here: '--check' shows that it loads, and only the install step needs the venv."""
    paths           = paths or polo_install_paths()
    src_dir         = src_dir or os.path.join(cnfg.toshy_dir_path, polo_src_dir_name)
    if not any(os.path.lexists(paths[key]) for key in ('libexec_dir', 'lib_dir')):
        return 'absent', ''
    if not os.path.isfile(os.path.join(src_dir, polo_trusted_component)):
        return 'unknown', f"this Toshy folder has no helper to compare it with ({src_dir!a})"
    try:
        layout_problem  = polo_existing_paths_problem(paths)
    except OSError as read_err:
        return polo_read_error_status(read_err)
    if layout_problem:
        return 'against', polo_admin_reason(f"unexpected file layout: {layout_problem}",
                                            getattr(layout_problem, 'admin_path', None),
                                            getattr(layout_problem, 'admin_fix', ''))
    read_errors     = []
    owner_problems  = polo_tree_ownership_problems([paths['libexec_dir'], paths['lib_dir']],
                                                    read_errors=read_errors)
    if owner_problems:
        return 'against', polo_admin_reason(f"{owner_problems[0]}{polo_count_suffix(owner_problems)}",
                                            getattr(owner_problems[0], 'admin_path', None),
                                            getattr(owner_problems[0], 'admin_fix', ''))
    other_errors    = [read_err for read_err in read_errors if not polo_replace_state_error(read_err, paths)]
    if other_errors:
        return polo_read_error_status(other_errors[0])
    if read_errors:
        # Left by an install or uninstall that stopped partway: the helper cannot be judged, so
        # the entries stay as they are, and the next install replaces it
        return 'unknown', (f"an install or uninstall that did not finish left "
                            f"{read_errors[0].filename!a}, which this user cannot read; the next "
                            "install replaces it")
    try:
        if not os.path.lexists(paths['provider_path']):
            return 'against', f"the helper program {paths['provider_path']!a} is missing"
        interp_path, line_problem = polo_shebang_interpreter(paths['provider_path'])
        if line_problem:
            return 'against', line_problem
        try:
            os.stat(interp_path)
        except (FileNotFoundError, NotADirectoryError):
            return 'against', f"its interpreter {interp_path!a} does not exist"
        interp_problem  = polo_interpreter_file_problem(interp_path)
        if interp_problem:
            return 'against', interp_problem
        installed_manifest  = polo_build_manifest(polo_install_prefix)
    except PoloTreeProblem as tree_problem:
        return 'against', str(tree_problem)
    except OSError as read_err:
        return polo_read_error_status(read_err)
    stage_dir       = None
    try:
        stage_dir       = tempfile.mkdtemp(prefix='toshy-polo-check-', dir=polo_tmp_dir())
        polo_stage_files(stage_dir, src_dir, [], interp_path)
        wanted_manifest = polo_build_manifest(stage_dir)
    except PoloTreeProblem as tree_problem:
        return 'unknown', f"this Toshy folder's helper could not be prepared for comparing: {tree_problem}"
    except (OSError, ValueError, shutil.Error) as stage_err:
        stage_desc = polo_os_error_desc(stage_err) if isinstance(stage_err, OSError) else f"{stage_err!a}"
        return 'unknown', f"this Toshy folder's helper could not be prepared for comparing: {stage_desc}"
    finally:
        if stage_dir:
            shutil.rmtree(stage_dir, ignore_errors=True)
    libexec_key     = os.path.join('libexec', 'toshy-provider')
    # A leftover of a step that stopped partway is not part of the helper: the next install
    # removes it, and the helper beside it is judged as it is
    leftover_keys   = tuple(os.path.join(libexec_key, name) for name in polo_layout_leftover_names)
    differences     = polo_manifest_differences(
                        {key: entry for key, entry in wanted_manifest.items() if key.startswith(libexec_key)},
                        {key: entry for key, entry in installed_manifest.items()
                            if key.startswith(libexec_key) and not key.startswith(leftover_keys)})
    check_kind, check_reason = polo_check_problem(paths)
    if check_kind == 'failed':
        return 'against', check_reason
    if check_kind != 'passed':
        return 'unknown', check_reason
    if differences:
        # "Differs" cannot tell older from tampered-by-root or newer (another user's Toshy may
        # have installed a newer helper than this folder's). Root-owned is the trust rule, so all
        # three are "older" for this purpose: the tree passed every ownership and layout check
        # above and its own '--check', and only an install replaces it.
        return 'older', (f"it differs from the helper in this Toshy folder (it may be older or "
                            f"newer): {differences[0]}{polo_count_suffix(differences)}")
    return 'current', ''


# The elevated step. Root acts only on folders it has opened and verified itself: the program
# below runs as root ('-I -S': no environment, no user or system site folder, so no '.pth' file
# runs), opens each of the helper's top folders without following a link at its own name, checks
# the descriptor (the folder the user-side check examined, by device and inode, or a folder this
# step has just created; owned by root), and makes every change relative to such descriptors. A
# name that changed under it ends the step with one line on stderr starting with 'refused: ' and
# exit status 3. It uses only calls that take a folder descriptor on Python 3.6.
#   install <prefix> <stage folder> <stage owner uid> <libexec identity> <lib identity>
#   remove  <prefix> <libexec identity> <lib identity>
# An identity is 'absent' or '<st_dev>:<st_ino>'. The tests add '--test-owner-uid <uid>' (and
# may put '--test-pass-fds <read fd> <write fd>' before it, see after_pass()), which the program
# honours only when it is not running as root, so that it can run as a user.
polo_elevated_program_body  = r'''
import errno, os, stat, sys

NAME            = 'toshy-provider'
HELPER          = 'toshy-window-info'
CLOEXEC         = getattr(os, 'O_CLOEXEC', 0)
DIR_AS_GIVEN    = os.O_RDONLY | os.O_DIRECTORY | CLOEXEC
DIR_PINNED      = DIR_AS_GIVEN | os.O_NOFOLLOW
FILE_READ       = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | CLOEXEC
FILE_NEW        = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | CLOEXEC
CHANGED_ERRNOS  = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EISDIR, errno.ENOTEMPTY,
                    errno.EEXIST, errno.EPERM)


class Refused(Exception):
    pass


PASS_HOOK       = None
FAULT           = None      # tests only: (kind, operation number), see change()
CHANGES         = [0]


def change():
    """Called before each operation that changes the file system (create, write, chown, chmod,
    rename, unlink, rmdir). Tests only ('--test-fault <kind> <n>', honoured only when not running
    as root): at the n-th such operation, stop as a full disk ('enospc'), a Ctrl+C ('interrupt')
    or a refusal ('refused') would, so that a test can look at what every stop leaves behind."""
    if FAULT is None:
        return
    CHANGES[0] += 1
    if CHANGES[0] != FAULT[1]:
        return
    sys.stderr.write('test fault %s at operation %d\n' % (FAULT[0], CHANGES[0]))
    if FAULT[0] == 'enospc':
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    if FAULT[0] == 'interrupt':
        raise KeyboardInterrupt()
    raise Refused('test refusal at operation %d' % CHANGES[0])


def after_pass(where):
    """Tests only ('--test-pass-fds <read fd> <write fd>', honoured only when not running as
    root): report the folder a removal pass has just gone over, then wait for the test's go-ahead
    (one byte, or the end of the pipe), so that a test can add an entry between two passes as
    another account would."""
    if PASS_HOOK is not None:
        os.write(PASS_HOOK[1], (where + '\n').encode('utf-8', 'surrogateescape'))
        os.read(PASS_HOOK[0], 1)


class Budget(object):
    def __init__(self):
        self.entries    = TOTAL_ENTRIES
        self.size       = TOTAL_BYTES


def identity(st):
    return '%d:%d' % (st.st_dev, st.st_ino)


def kind(mode):
    for test, desc in ((stat.S_ISLNK, 'a symbolic link'), (stat.S_ISFIFO, 'a named pipe (FIFO)'),
                        (stat.S_ISSOCK, 'a socket'), (stat.S_ISCHR, 'a character device'),
                        (stat.S_ISBLK, 'a block device'), (stat.S_ISDIR, 'a folder'),
                        (stat.S_ISREG, 'a regular file')):
        if test(mode):
            return desc
    return 'a special file'


def quoted(path):
    return "'%s'" % path


def rel_below(rel, name):
    """The path of 'name' below the top folder, 'name' in the folder at 'rel'. A leftover name
    of this step right below the top counts as the name it stands for (LEFTOVERS), so a tree
    accepted within the limits can be renamed aside and removed."""
    if not rel:
        return LEFTOVERS.get(name, name)
    return rel + '/' + name


def check_place(where, rel, depth, is_dir, budget):
    """The walk's limits, counted from the top folder ('rel' is the path below it)."""
    budget.entries -= 1
    if budget.entries < 0:
        raise Refused('the trees hold more than %d entries (at %s)' % (TOTAL_ENTRIES, quoted(where)))
    if len(os.fsencode('/' + rel)) > PATH_BYTES:
        raise Refused('%s is longer than %d bytes below its top folder' % (quoted(where), PATH_BYTES))
    if is_dir and depth > DEPTH:
        raise Refused('%s is nested more than %d folders deep' % (quoted(where), DEPTH))


def list_dir(dir_fd, where):
    """The names in the folder 'dir_fd', sorted, reading at most FOLDER_ENTRIES + 1 of them.
    os.listdir() reads a whole folder, and os.scandir() takes a descriptor only from Python 3.7,
    so the step changes its working folder to the descriptor and scans '.' (a new descriptor of
    the same folder each time: one listed again through the same descriptor can show stale
    names, seen on overlayfs with Python 3.6)."""
    os.fchdir(dir_fd)
    names = []
    with os.scandir('.') as entries:
        for entry in entries:
            names.append(entry.name)
            if len(names) > FOLDER_ENTRIES:
                raise Refused('%s holds more than %d entries' % (quoted(where), FOLDER_ENTRIES))
    return sorted(names)


def lock_dir(dir_fd):
    """Owned by root, mode 0755, before its entries are removed: from here on no other account
    can add, rename or remove an entry in it, also not through a descriptor of the folder that
    it opened earlier (each such change is checked against the folder's owner and mode at that
    moment). Mode 0700 would only hide the names from other accounts, the installer's own
    check included, which then could not read what an interrupted removal left."""
    change()
    os.fchown(dir_fd, OWNER[0], OWNER[1])
    change()
    os.fchmod(dir_fd, 0o755)


def remove_entry(dir_fd, name, where, rel, depth, budget):
    """Remove 'name' in the folder 'dir_fd' without following a link. Returns False when the
    name changed while it was being removed (the caller's next pass looks again)."""
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    check_place(where, rel, depth, stat.S_ISDIR(st.st_mode), budget)
    try:
        if not stat.S_ISDIR(st.st_mode):
            change()
            os.unlink(name, dir_fd=dir_fd)
            return True
        sub_fd = os.open(name, DIR_PINNED, dir_fd=dir_fd)
        try:
            if identity(os.fstat(sub_fd)) != identity(st):
                return False
            lock_dir(sub_fd)
            empty_dir(sub_fd, where, rel, depth, budget, ())
        finally:
            os.close(sub_fd)
        change()
        os.rmdir(name, dir_fd=dir_fd)
    except OSError as os_err:
        if os_err.errno in CHANGED_ERRNOS:
            return False
        raise
    return True


def empty_dir(dir_fd, where, rel, depth, budget, keep):
    """Remove everything in the folder 'dir_fd' except the names in 'keep'. A folder whose
    entries keep changing (another account writing into a folder it can write) is given up
    after REMOVE_PASSES passes, and the walk's limits bound each pass."""
    for _pass in range(REMOVE_PASSES):
        names = [name for name in list_dir(dir_fd, where) if name not in keep]
        if not names:
            return
        for name in names:
            remove_entry(dir_fd, name, where + '/' + name, rel_below(rel, name), depth + 1, budget)
        after_pass(where)
    if [name for name in list_dir(dir_fd, where) if name not in keep]:
        raise Refused('%s still changed after %d passes over it: another account may be writing '
                        'into it' % (quoted(where), REMOVE_PASSES))


def check_known_names(top_fd, where, known):
    """Root deletes or replaces only what it recognises as the helper's: every entry of the top
    folder must have a name of the helper's layout (KNOWN_LIBEXEC, KNOWN_LIB)."""
    for name in list_dir(top_fd, where):
        if name not in known:
            raise Refused("%s holds %s, which is not a name of the helper's layout, so it is not "
                            "the helper's to delete" % (quoted(where), quoted(name[:100])))


def measure_dir(dir_fd, where, rel, depth, budget, content=False):
    """Walk the folder 'dir_fd' without changing it, applying the walk's limits, so that what the
    step would refuse is refused before anything changes: an old tree it could not remove, or
    (with 'content') a staged tree it could not copy (a file that is not a regular file or
    folder, a file past FILE_BYTES, files past TOTAL_BYTES)."""
    for name in list_dir(dir_fd, where):
        name_where = where + '/' + name
        name_rel = rel_below(rel, name)
        try:
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        check_place(name_where, name_rel, depth + 1, stat.S_ISDIR(st.st_mode), budget)
        if stat.S_ISDIR(st.st_mode):
            sub_fd = open_pinned(dir_fd, name, name_where)
            try:
                measure_dir(sub_fd, name_where, name_rel, depth + 1, budget, content)
            finally:
                os.close(sub_fd)
        elif content:
            if not stat.S_ISREG(st.st_mode):
                raise Refused('%s is %s, not a file or folder' % (quoted(name_where), kind(st.st_mode)))
            if st.st_size > FILE_BYTES:
                raise Refused('%s is larger than %d bytes' % (quoted(name_where), FILE_BYTES))
            budget.size -= st.st_size
            if budget.size < 0:
                raise Refused('the files add up to more than %d bytes (at %s)'
                                % (TOTAL_BYTES, quoted(name_where)))


def remove_pinned_name(dir_fd, name, where, budget):
    """Remove 'name' (a leftover) inside a pinned top folder."""
    if not remove_entry(dir_fd, name, where + '/' + name, rel_below('', name), 1, budget):
        raise Refused('%s changed while it was being removed' % quoted(where + '/' + name))


def new_dir(parent_fd, name, where):
    """Create 'name' in a pinned folder, with its final mode 0755 (the umask is 022), and open
    it: empty, this step's own. A parent with the set-group-ID bit (Debian's root:staff 2775
    '<prefix>/lib') passes on its group and that bit: both are set back at once, to OWNER's
    group (root's, but for the tests' override) and 0755."""
    change()
    os.mkdir(name, 0o755, dir_fd=parent_fd)
    dir_fd = open_pinned(parent_fd, name, where)
    dir_st = os.fstat(dir_fd)
    if dir_st.st_uid != os.geteuid() or stat.S_IMODE(dir_st.st_mode) & 0o777 != 0o755 or list_dir(dir_fd, where):
        os.close(dir_fd)
        raise Refused('%s is not the empty folder this step created' % quoted(where))
    if (dir_st.st_uid, dir_st.st_gid) != OWNER:
        change()
        os.fchown(dir_fd, OWNER[0], OWNER[1])
    if stat.S_IMODE(dir_st.st_mode) != 0o755:
        change()
        os.fchmod(dir_fd, 0o755)
    return dir_fd


def open_pinned(parent_fd, name, where):
    try:
        return os.open(name, DIR_PINNED, dir_fd=parent_fd)
    except OSError as os_err:
        raise Refused('%s cannot be opened as a folder without following a link (%s)'
                        % (quoted(where), os_err.strerror))


def copy_file(src_fd, dst_fd, name, where, budget, dst_name=None):
    try:
        in_fd = os.open(name, FILE_READ, dir_fd=src_fd)
    except OSError as os_err:
        raise Refused('%s cannot be opened as a regular file without following a link (%s)'
                        % (quoted(where), os_err.strerror))
    try:
        in_st = os.fstat(in_fd)
        if not stat.S_ISREG(in_st.st_mode):
            raise Refused('%s is %s, not a regular file' % (quoted(where), kind(in_st.st_mode)))
        if in_st.st_size > FILE_BYTES:
            raise Refused('%s is larger than %d bytes' % (quoted(where), FILE_BYTES))
        if budget.size - in_st.st_size < 0:
            raise Refused('the files add up to more than %d bytes (at %s)' % (TOTAL_BYTES, quoted(where)))
        change()
        out_fd = os.open(dst_name or name, FILE_NEW, 0o755 if in_st.st_mode & 0o111 else 0o644, dir_fd=dst_fd)
        try:
            out_st = os.fstat(out_fd)
            if (out_st.st_uid, out_st.st_gid) != OWNER:
                change()
                os.fchown(out_fd, OWNER[0], OWNER[1])
            copied = 0
            while True:
                chunk = os.read(in_fd, 1024 * 1024)
                if not chunk:
                    break
                copied += len(chunk)
                budget.size -= len(chunk)
                if copied > FILE_BYTES:
                    raise Refused('%s is larger than %d bytes' % (quoted(where), FILE_BYTES))
                if budget.size < 0:
                    raise Refused('the files add up to more than %d bytes (at %s)'
                                    % (TOTAL_BYTES, quoted(where)))
                while chunk:
                    change()
                    chunk = chunk[os.write(out_fd, chunk):]
        finally:
            os.close(out_fd)
    finally:
        os.close(in_fd)


def copy_tree(src_fd, dst_fd, src_where, rel, depth, budget):
    """Copy the staged folder 'src_fd' into the new folder 'dst_fd' (this step's own), folders
    and regular files only, not following a link."""
    for name in list_dir(src_fd, src_where):
        where = src_where + '/' + name
        name_rel = (rel + '/' + name).lstrip('/')
        st = os.stat(name, dir_fd=src_fd, follow_symlinks=False)
        check_place(where, name_rel, depth + 1, stat.S_ISDIR(st.st_mode), budget)
        if stat.S_ISREG(st.st_mode):
            copy_file(src_fd, dst_fd, name, where, budget)
        elif stat.S_ISDIR(st.st_mode):
            sub_src_fd = open_pinned(src_fd, name, where)
            try:
                if identity(os.fstat(sub_src_fd)) != identity(st):
                    raise Refused('%s changed while it was being copied' % quoted(where))
                sub_dst_fd = new_dir(dst_fd, name, where)
                try:
                    copy_tree(sub_src_fd, sub_dst_fd, where, name_rel, depth + 1, budget)
                finally:
                    os.close(sub_dst_fd)
            finally:
                os.close(sub_src_fd)
        else:
            raise Refused('%s is %s, not a file or folder' % (quoted(where), kind(st.st_mode)))


def open_parent(prefix, sub, create):
    """The folder that holds a top folder ('<prefix>/lib' or '<prefix>/libexec'), opened as
    given: the system resolves the folders above. Created (by name in '<prefix>', as root) when
    'create' is set and it is missing. None when it is missing and 'create' is not set."""
    try:
        prefix_fd = os.open(prefix, DIR_AS_GIVEN)
    except OSError as os_err:
        raise Refused('%s cannot be opened as a folder (%s)' % (quoted(prefix), os_err.strerror))
    try:
        try:
            return os.open(sub, DIR_AS_GIVEN, dir_fd=prefix_fd)
        except FileNotFoundError:
            if not create:
                return None
        try:
            change()
            os.mkdir(sub, 0o755, dir_fd=prefix_fd)
        except FileExistsError:
            pass
        try:
            return os.open(sub, DIR_AS_GIVEN, dir_fd=prefix_fd)
        except OSError as os_err:
            raise Refused('%s cannot be opened as a folder (%s)'
                            % (quoted(prefix + '/' + sub), os_err.strerror))
    finally:
        os.close(prefix_fd)


def pin_top(parent_fd, where, want):
    """Open the top folder 'where' (named NAME in 'parent_fd', None when that folder is
    missing) and check it: the folder with identity 'want' that the user-side check examined,
    owned by root. For 'absent', check that it still is absent and return None: it is created
    (create_top()) only after every check. Returns its descriptor, or None."""
    if want == 'absent':
        if parent_fd is not None:
            try:
                os.stat(NAME, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            raise Refused('%s appeared after the check' % quoted(where))
        return None
    if parent_fd is None:
        raise Refused('%s is not the folder that was checked' % quoted(where))
    top_fd = open_pinned(parent_fd, NAME, where)
    top_st = os.fstat(top_fd)
    if identity(top_st) != want:
        os.close(top_fd)
        raise Refused('%s is not the folder that was checked' % quoted(where))
    if top_st.st_uid != OWNER[0]:
        os.close(top_fd)
        raise Refused('%s is owned by uid %d, not by root' % (quoted(where), top_st.st_uid))
    return top_fd


def pin_stage(stage, stage_uid, where):
    head, tail = os.path.split(stage.rstrip('/'))
    head_fd = os.open(head or '/', DIR_AS_GIVEN)
    try:
        stage_fd = open_pinned(head_fd, tail, where)
    finally:
        os.close(head_fd)
    stage_st = os.fstat(stage_fd)
    if stage_st.st_uid != stage_uid or stat.S_IMODE(stage_st.st_mode) != 0o700:
        os.close(stage_fd)
        raise Refused('the staging folder %s is not owned by uid %d with mode 0o700 (uid %d, mode %s)'
                        % (quoted(where), stage_uid, stage_st.st_uid, oct(stat.S_IMODE(stage_st.st_mode))))
    return stage_fd


def open_path_in(dir_fd, names, where):
    """Open the folders 'names' one below the other from 'dir_fd', each without following a link."""
    fd = os.dup(dir_fd)
    for name in names:
        where = where + '/' + name
        try:
            next_fd = open_pinned(fd, name, where)
        finally:
            os.close(fd)
        fd = next_fd
    return fd


def create_top(prefix, sub, where):
    """Create the absent top folder 'where' (and '<prefix>/<sub>' when missing) after the checks.
    Another process creating it first is refused: what this step created by then is an empty
    folder, root's and 0755, which the next run accepts."""
    parent_fd = open_parent(prefix, sub, True)
    try:
        return new_dir(parent_fd, NAME, where)
    except FileExistsError:
        raise Refused('%s appeared after the check' % quoted(where))
    finally:
        os.close(parent_fd)


def settle_top(top_fd):
    """Owned by root, mode 0755: from here on only root can change its entries (a top folder
    that group or others could write is repaired this way, as main's 'chmod -R go-w' did)."""
    change()
    os.fchown(top_fd, OWNER[0], OWNER[1])
    change()
    os.fchmod(top_fd, 0o755)


def install(prefix, stage, stage_uid, libexec_want, lib_want):
    """Install the staged helper. Every check that can refuse comes before the first change:
    the staging folder, both top folders (each pinned, or found still absent), their names, the
    old trees' and the staged trees' limits, types and sizes. Then, in this order: a missing
    top folder is created; the top folders are settled; the leftovers of an interrupted run are
    removed;
    the new site is built as '.site.new' and the libexec side is replaced around the old helper,
    the new helper copied as its '.new' name; 'site' is swapped for '.site.new'; the helper is
    renamed over the old one; the old site ('.site.old') is removed. What can still stop it after
    the first change (an I/O error, or another account racing a folder of the old tree that it
    can write) leaves the helper's names in one of these states, each of which the next run's
    checks accept and its install repairs. At every moment, every path this step has created or
    kept is owned by root, not writable by group or others, and readable by the installer's own
    check as the invoking user: folders are created 0755 and files with their final mode."""
    libexec_where   = prefix + '/libexec/' + NAME
    lib_where       = prefix + '/lib/' + NAME
    stage_site_where = stage + '/lib/' + NAME + '/site'
    stage_exec_where = stage + '/libexec/' + NAME
    stage_fd        = pin_stage(stage, stage_uid, stage)
    stage_site_fd   = open_path_in(stage_fd, ['lib', NAME, 'site'], stage)
    stage_exec_fd   = open_path_in(stage_fd, ['libexec', NAME], stage)
    check_known_names(stage_exec_fd, stage_exec_where, KNOWN_LIBEXEC)
    tops            = {}
    for sub, want, where in (('libexec', libexec_want, libexec_where), ('lib', lib_want, lib_where)):
        parent_fd = open_parent(prefix, sub, False)
        try:
            tops[sub] = pin_top(parent_fd, where, want)
        finally:
            if parent_fd is not None:
                os.close(parent_fd)

    # The checks, nothing changed yet
    old_budget      = Budget()
    for sub, where, known in (('libexec', libexec_where, KNOWN_LIBEXEC), ('lib', lib_where, KNOWN_LIB)):
        if tops[sub] is not None:
            check_known_names(tops[sub], where, known)
    for sub, where in (('libexec', libexec_where), ('lib', lib_where)):
        if tops[sub] is not None:
            measure_dir(tops[sub], where, '', 0, old_budget)
    stage_budget    = Budget()
    check_place(stage_site_where, 'site', 1, True, stage_budget)
    measure_dir(stage_site_fd, stage_site_where, 'site', 1, stage_budget, content=True)
    measure_dir(stage_exec_fd, stage_exec_where, '', 0, stage_budget, content=True)

    # The changes
    for sub, where in (('libexec', libexec_where), ('lib', lib_where)):
        if tops[sub] is None:
            tops[sub] = create_top(prefix, sub, where)
    lib_fd          = tops['lib']
    exec_fd         = tops['libexec']
    for top_fd in tops.values():
        settle_top(top_fd)
    removal_budget  = Budget()
    empty_dir(lib_fd, lib_where, '', 0, removal_budget, ('site',))
    budget          = Budget()
    new_site_fd = new_dir(lib_fd, '.site.new', lib_where + '/.site.new')
    try:
        check_place(stage_site_where, 'site', 1, True, budget)
        copy_tree(stage_site_fd, new_site_fd, stage_site_where, 'site', 1, budget)
    finally:
        os.close(new_site_fd)
    empty_dir(exec_fd, libexec_where, '', 0, removal_budget, (HELPER,))
    for name in list_dir(stage_exec_fd, stage_exec_where):
        if name == HELPER:
            continue
        where = stage_exec_where + '/' + name
        st = os.stat(name, dir_fd=stage_exec_fd, follow_symlinks=False)
        check_place(where, name, 1, stat.S_ISDIR(st.st_mode), budget)
        if not stat.S_ISDIR(st.st_mode):
            copy_file(stage_exec_fd, exec_fd, name, where, budget)
            continue
        src_fd = open_pinned(stage_exec_fd, name, where)
        try:
            dst_fd = new_dir(exec_fd, name, libexec_where + '/' + name)
            try:
                copy_tree(src_fd, dst_fd, where, name, 1, budget)
            finally:
                os.close(dst_fd)
        finally:
            os.close(src_fd)
    check_place(stage_exec_where + '/' + HELPER, HELPER, 1, False, budget)
    copy_file(stage_exec_fd, exec_fd, HELPER, stage_exec_where + '/' + HELPER, budget, '.' + HELPER + '.new')

    # The swaps: the new site, then the helper, renamed over the old one so that a running
    # helper keeps its file until it exits; last the old site
    try:
        change()
        os.rename('site', '.site.old', src_dir_fd=lib_fd, dst_dir_fd=lib_fd)
    except FileNotFoundError:
        pass
    change()
    os.rename('.site.new', 'site', src_dir_fd=lib_fd, dst_dir_fd=lib_fd)
    change()
    os.rename('.' + HELPER + '.new', HELPER, src_dir_fd=exec_fd, dst_dir_fd=exec_fd)
    if '.site.old' in list_dir(lib_fd, lib_where):
        remove_pinned_name(lib_fd, '.site.old', lib_where, removal_budget)


def remove(prefix, libexec_want, lib_want):
    pinned = []
    try:
        for sub, want in (('libexec', libexec_want), ('lib', lib_want)):
            where = prefix + '/' + sub + '/' + NAME
            if want == 'absent':
                continue
            parent_fd = open_parent(prefix, sub, False)
            if parent_fd is None:
                raise Refused('%s is not the folder that was checked' % quoted(where))
            try:
                top_fd = pin_top(parent_fd, where, want)
            except Refused:
                os.close(parent_fd)
                raise
            pinned.append((parent_fd, top_fd, where))
            check_known_names(top_fd, where, KNOWN_LIBEXEC if sub == 'libexec' else KNOWN_LIB)
        measure_budget = Budget()
        for _parent_fd, top_fd, where in pinned:
            measure_dir(top_fd, where, '', 0, measure_budget)
        budget = Budget()
        for parent_fd, top_fd, where in pinned:
            lock_dir(top_fd)
            empty_dir(top_fd, where, '', 0, budget, ())
            # There is no rmdir by descriptor: the emptied top folder is removed by its name in
            # the parent, after that name is opened again and found to be the pinned folder.
            # What remains is the moment between that comparison and rmdir(): only an account
            # that can rename entries in the parent can use it, and that account could remove
            # an empty folder there itself.
            try:
                name_fd = os.open(NAME, DIR_PINNED, dir_fd=parent_fd)
            except OSError:
                name_fd = None     # gone, a link or not a folder: not the pinned folder
            same = False
            if name_fd is not None:
                try:
                    same = identity(os.fstat(name_fd)) == identity(os.fstat(top_fd))
                finally:
                    os.close(name_fd)
            if not same:
                raise Refused('%s was replaced while it was being removed' % quoted(where))
            try:
                change()
                os.rmdir(NAME, dir_fd=parent_fd)
            except OSError as os_err:
                if os_err.errno not in CHANGED_ERRNOS:
                    raise
            if os.fstat(top_fd).st_nlink != 0:
                raise Refused('%s was replaced while it was being removed' % quoted(where))
    finally:
        for parent_fd, top_fd, _where in pinned:
            os.close(top_fd)
            os.close(parent_fd)


def main(args):
    global OWNER, PASS_HOOK, FAULT
    OWNER = (0, 0)
    if len(args) >= 2 and args[-2] == '--test-owner-uid':
        if os.geteuid() != 0:
            OWNER = (int(args[-1]), os.getegid())
        args = args[:-2]
    if len(args) >= 3 and args[-3] == '--test-pass-fds':
        if os.geteuid() != 0:
            PASS_HOOK = (int(args[-2]), int(args[-1]))
        args = args[:-3]
    if len(args) >= 3 and args[-3] == '--test-fault':
        if os.geteuid() != 0:
            FAULT = (args[-2], int(args[-1]))
        args = args[:-3]
    os.umask(0o022)
    os.chdir('/')
    try:
        if args[:1] == ['install'] and len(args) == 6:
            install(args[1], args[2], int(args[3]), args[4], args[5])
        elif args[:1] == ['remove'] and len(args) == 4:
            remove(args[1], args[2], args[3])
        else:
            raise Refused('unexpected arguments %r' % (args,))
    except Refused as refusal:
        sys.stderr.write('refused: %s\n' % refusal)
        return 3
    except OSError as os_err:
        sys.stderr.write('failed: %s\n' % os_err)
        return 4
    except KeyboardInterrupt:
        sys.stderr.write('interrupted\n')
        return 130
    return 0


sys.exit(main(sys.argv[1:]))
'''

# Passes over a folder that the elevated step removes before it gives up because the folder
# keeps changing (another account writing into a folder that it can write)
polo_elevated_remove_passes = 3

polo_elevated_program       = (f"DEPTH = {polo_walk_depth_limit}\n"
                                f"FOLDER_ENTRIES = {polo_walk_folder_entries_limit}\n"
                                f"TOTAL_ENTRIES = {polo_walk_total_entries_limit}\n"
                                f"PATH_BYTES = {polo_walk_path_bytes_limit}\n"
                                f"FILE_BYTES = {polo_manifest_file_limit}\n"
                                f"TOTAL_BYTES = {polo_manifest_total_limit}\n"
                                f"REMOVE_PASSES = {polo_elevated_remove_passes}\n"
                                f"KNOWN_LIBEXEC = {polo_layout_top_names['libexec_dir']!r}\n"
                                f"KNOWN_LIB = {polo_layout_top_names['lib_dir']!r}\n"
                                f"LEFTOVERS = {polo_layout_leftover_names!r}\n"
                                + polo_elevated_program_body)

# Only the tests put '--test-owner-uid <uid>' here (see the program's arguments above)
polo_elevated_test_args     = []


def polo_elevated_cmd(interp_path, step_args):
    """The command that runs the elevated step with the root-owned interpreter 'interp_path'."""
    return ([cnfg.priv_elev_cmd, interp_path, '-I', '-S', '-c', polo_elevated_program] +
            list(step_args) + polo_elevated_test_args)


def polo_top_identities(paths):
    """'<st_dev>:<st_ino>' of each top folder as lstat() shows it, or 'absent'. Raises OSError
    when one cannot be looked at."""
    identities = {}
    for key in ('libexec_dir', 'lib_dir'):
        try:
            top_stat = os.lstat(paths[key])
        except FileNotFoundError:
            identities[key] = 'absent'
        else:
            identities[key] = f"{top_stat.st_dev}:{top_stat.st_ino}"
    return identities


# The end of the elevated step's own messages shown when it fails: lines, and characters per line
polo_script_msg_lines       = 10
polo_script_msg_chars       = 300


def polo_step_msg(line):
    """One line of the elevated step's messages, escaped and at most polo_script_msg_chars long
    before escaping: a longer line keeps its start and its end (the path, and the reason)."""
    if len(line) > polo_script_msg_chars:
        half = polo_script_msg_chars // 2
        line = f"{line[:half]} ... {line[-half:]}"
    return f"\t{line!a}"


polo_step_exit_statuses     = (0, 3, 4, 130)    # the elevated step's own: done, refused, failed, interrupted


def polo_run_elevated_step(cmd_lst, what):
    """Run the elevated step (elevation must be possible). Its messages go into a pipe, the
    elevation command's password prompt to the terminal. On a failure, prints what failed, the
    exit status and the end of the messages (bounded, escaped); a refusal ('refused: ...') is
    printed as its own line. An exit status that is not one of the step's own, without a line of
    the step's, means the elevation command did not run the step (a declined or failed password).
    Returns 'done', 'refused', 'failed' (the step ran and stopped), or 'not-run'."""
    try:
        call_attn_to_pwd_prompt_if_needed()
        result = subprocess.run(cmd_lst, stderr=PIPE, universal_newlines=True,
                                errors='backslashreplace')
    except OSError as run_err:
        error(f"Problem {what}: {cmd_lst[0]!a} could not be run: {polo_os_error_desc(run_err)}")
        return 'not-run'
    step_msgs = result.stderr.strip().splitlines()[-polo_script_msg_lines:]
    if result.returncode == 0:
        for line in step_msgs:
            print(polo_step_msg(line))
        return 'done'
    refusals = [line for line in step_msgs if line.startswith('refused: ')]
    if refusals:
        error(f"Problem {what}: the elevated step refused to go on:")
        print(polo_step_msg(refusals[-1][len('refused: '):]))
        return 'refused'
    step_ran = (result.returncode in polo_step_exit_statuses or
                any(line.startswith('failed: ') for line in step_msgs))
    if step_ran:
        error(f"Problem {what}: the elevated step exited with status {result.returncode}" +
                (", its last messages:" if step_msgs else "."))
    else:
        error(f"Problem {what}: the elevation command {cmd_lst[0]!a} did not run the step "
                f"(exit status {result.returncode})" + (", its last messages:" if step_msgs else "."))
    for line in step_msgs:
        print(polo_step_msg(line))
    return 'failed' if step_ran else 'not-run'


def install_polo_window_info():
    """Install the root-owned Polo window information helper and its root-owned copy of pywayland
    and cffi from the Toshy venv, unless the installed files already match. Skips (with a message)
    instead of installing anything Polo would refuse to trust. Returns the helper's status
    afterwards (polo_helper_status()), whatever happened: the user's entries follow it."""
    print(f'\n\n§  Installing the Polo window information helper...\n{cnfg.separator}')

    paths           = polo_install_paths()
    src_dir         = os.path.join(cnfg.toshy_dir_path, polo_src_dir_name)

    def skip_install():
        print("Skipping the install of the Polo window information helper. The rest of Toshy is "
                "not affected.")
        return polo_helper_status(paths, src_dir)

    helper_inputs   = polo_current_helper_inputs(src_dir)
    if helper_inputs is None:
        return skip_install()
    interp_path, site_items = helper_inputs

    # A top folder that is a link, not a folder or not owned by root is left to an administrator
    # (the elevated step would refuse it too)
    try:
        paths_problem   = polo_existing_paths_problem(paths)
        identities      = polo_top_identities(paths)
    except OSError as read_err:
        error(f"Could not check the folders of the installed helper: {polo_os_error_desc(read_err)}")
        return skip_install()
    if paths_problem:
        error(f"Unexpected file layout under {polo_install_prefix!a}: {paths_problem}.")
        return skip_install()

    # The checks that need no content come first: a tree with a wrong owner, mode or file type is
    # replaced without being read, so whoever could put a named pipe or a device there cannot make
    # the read block
    owner_problems      = []
    installed_manifest  = {}
    if any(os.path.lexists(paths[key]) for key in ('libexec_dir', 'lib_dir')):
        read_errors     = []
        owner_problems  = polo_tree_ownership_problems([paths['libexec_dir'], paths['lib_dir']],
                                                        read_errors=read_errors)
        # What an install or uninstall that stopped partway left is replaced without being read
        replace_errors  = [read_err for read_err in read_errors if polo_replace_state_error(read_err, paths)]
        read_errors     = [read_err for read_err in read_errors if read_err not in replace_errors]
        try:
            if read_errors and not owner_problems:
                raise read_errors[0]
            owner_problems += [f"{read_err.filename!a} cannot be read by this user: an install or "
                                "uninstall that did not finish left it, and the step replaces it"
                                for read_err in replace_errors]
            if not owner_problems:
                installed_manifest = polo_build_manifest(polo_install_prefix)
            # The elevated step acts only on the top folders examined here
            identities_after = polo_top_identities(paths)
            replaced = [paths[key] for key in identities if identities_after[key] != identities[key]]
            if replaced:
                raise OSError(errno.ENOENT, "it was replaced while the helper was being read", replaced[0])
        except PoloTreeProblem as tree_problem:
            owner_problems  = [str(tree_problem)]
        except OSError as read_err:
            error(f"Could not read the installed helper: {polo_os_error_desc(read_err)}")
            if read_err.errno in polo_vanished_errnos:
                print("A file disappeared while the installed helper was being read, possibly an "
                        "install running at the same time. Run the installer again.")
            else:
                print(polo_unreadable_msg)
            return skip_install()
    # A tree past a walk limit is one the elevated step refuses as well: no password is asked
    # for a known refusal, and the closing status gives the administrator's advice
    known_refusals      = [problem for problem in owner_problems if getattr(problem, 'admin_path', None)]
    if known_refusals:
        error(f"Not installing the helper: {known_refusals[0]}. The installer does not replace "
                "such a tree, so the elevated step is not run.")
        return skip_install()
    was_installed      = bool(installed_manifest) or bool(owner_problems)
    # In the installer's own temporary folder (this user's, mode 700); mkdtemp() makes the
    # staging folder itself mode 700, as the elevated step requires. Removed below on every way
    # out, a signal's included (the installer's handlers exit through sys.exit()).
    try:
        stage_dir       = tempfile.mkdtemp(prefix='toshy-polo-stage-', dir=polo_tmp_dir())
    except OSError as tmp_err:
        error(f"No folder to prepare the helper files in: {polo_os_error_desc(tmp_err)}")
        return skip_install()
    try:
        try:
            polo_stage_files(stage_dir, src_dir, site_items, interp_path)
        except PoloTreeProblem as tree_problem:
            error(f"Cannot install the helper: {tree_problem}.")
            return skip_install()
        except (OSError, ValueError, shutil.Error) as stage_err:
            error(f"Problem preparing the helper files in {stage_dir!a}:\n\t{stage_err!a}")
            return skip_install()
        try:
            wanted_manifest = polo_build_manifest(stage_dir)
        except (OSError, PoloTreeProblem) as stage_err:
            stage_desc = polo_os_error_desc(stage_err) if isinstance(stage_err, OSError) else str(stage_err)
            error(f"Could not read the prepared helper files: {stage_desc}")
            return skip_install()
        # Not compared when the installed tree was not read: it is replaced either way
        differences     = [] if owner_problems else polo_manifest_differences(wanted_manifest,
                                                                                installed_manifest)

        if not differences and not owner_problems:
            print(f"The installed helper in '{paths['libexec_dir']}' is up to date. Nothing to install.")
            up_to_date = True
        else:
            up_to_date = False
            if was_installed:
                print("The installed helper differs from this version:")
                for difference in (differences + owner_problems)[:10]:
                    print(f"    {difference}")
                if len(differences + owner_problems) > 10:
                    print(f"    ... and {len(differences + owner_problems) - 10} more")
            print(f"Installing the helper into '{paths['libexec_dir']}' and "
                    f"'{paths['lib_dir']}' (needs elevated privileges)...")
            # Run by the helper's own interpreter, checked above as a root-owned regular file
            cmd_lst = polo_elevated_cmd(interp_path, ['install', polo_install_prefix, stage_dir,
                                                        str(os.getuid()), identities['libexec_dir'],
                                                        identities['lib_dir']])
            step_outcome = polo_run_elevated_step(cmd_lst, "installing the Polo helper files")
            if step_outcome != 'done':
                status = skip_install()
                # What the step refused may be what the status now finds (a name that is not the
                # helper's, an owner other than root, a tree past a walk limit): then a rerun
                # cannot help, and the closing status gives the administrator's advice
                if getattr(status[1], 'admin_path', None):
                    pass
                elif step_outcome == 'refused':
                    print("Run the installer again. If this repeats, an administrator must look at "
                            "the folder named above; report it on the GitHub repo if it is not "
                            "clear why.")
                else:
                    print("Run the installer again. If this repeats, report it on the GitHub repo.")
                return status
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    # Also when up to date: a helper that failed in an earlier run must not be trusted on a rerun
    status = polo_helper_status(paths, src_dir)
    if status[0] == 'unknown':
        error(f"The installed Polo helper could not be verified: {status[1]}.")
        return status
    if status[0] != 'current':
        error("The installed Polo helper did not pass verification (the reason follows).")
        print("Run the installer again to repair it; if this repeats, report it on the GitHub repo.")
        return status
    if was_installed and not up_to_date:
        polo_signal_running_provider(paths['provider_path'],
                                        "Polo starts the new version in its place.")
    return status


def polo_answer():
    """The user's answer to the Polo question in this command: 'declined' for a no (answered or
    given with '--polo-window-info no'), on every route and with or without admin rights; 'yes'
    for a yes with admin rights; 'not-asked' otherwise (not relevant here, a command that does
    not ask, or no admin rights without a no: nobody said no, so the entries follow the helper's
    status as they do for 'apply-tweaks')."""
    if cnfg.polo_window_info_wanted is False:
        return 'declined'
    if cnfg.polo_window_info_wanted and not cnfg.unprivileged_user:
        return 'yes'
    return 'not-asked'


# What this user's autostart entry and trusted entry should be, by the helper's status and the
# answer: 'present', 'absent', or 'keep' (leave as it is). Trust follows the checked status. An
# older helper ('older': root's, passing every check, content not this version's) keeps the
# entries as they are, also after a "no": as for a current helper, a "no" declines the install
# and does not withdraw what the user has.
polo_entries_table = {
    ('current', 'yes'):         ('present', 'present'),
    ('current', 'not-asked'):   ('keep',    'present'),
    ('current', 'declined'):    ('keep',    'keep'),
    ('older', 'yes'):           ('keep',    'keep'),
    ('older', 'not-asked'):     ('keep',    'keep'),
    ('older', 'declined'):      ('keep',    'keep'),
    ('against', 'yes'):         ('absent',  'absent'),
    ('against', 'not-asked'):   ('absent',  'absent'),
    ('against', 'declined'):    ('absent',  'absent'),
    ('absent', 'yes'):          ('absent',  'absent'),
    ('absent', 'not-asked'):    ('absent',  'absent'),
    ('absent', 'declined'):     ('absent',  'absent'),
    ('unknown', 'yes'):         ('keep',    'keep'),
    ('unknown', 'not-asked'):   ('keep',    'keep'),
    ('unknown', 'declined'):    ('keep',    'keep'),
}


def polo_trusted_entry_state():
    """(True or False, '') for whether the helper is in Polo's trusted components, or (None, the
    reason) when the list could not be read. Without Polo's settings schema there is no list and
    so no entry."""
    if not polo_gsettings_schema_installed():
        return False, ''
    try:
        return polo_trusted_component in polo_parse_gvariant_str_array(polo_gsettings_get_trusted()), ''
    except (OSError, ValueError, subprocess.SubprocessError) as read_err:
        return None, polo_readable(str(read_err))


def polo_change_trusted(add):
    """Add the helper to (add=True) or remove it from (add=False) Polo's trusted components,
    keeping every other entry, without printing. Writes only when the list changes, then reads it
    back. Returns ('changed', ''), ('unchanged', ''), ('no-schema', ''), ('read-error', reason)
    or ('error', reason)."""
    list_desc  = f"Polo's trusted components ('{polo_gsettings_schema}' '{polo_gsettings_key}')"
    if not polo_gsettings_schema_installed():
        return 'no-schema', ''
    try:
        current_text = polo_gsettings_get_trusted()
        new_text, changed = polo_edit_trusted_list_text(current_text, add)
    except (OSError, ValueError, subprocess.SubprocessError) as read_err:
        return 'read-error', f"Could not read {list_desc}: {polo_readable(str(read_err))}"
    if not changed:
        return 'unchanged', ''
    try:
        subprocess.run(['gsettings', 'set', polo_gsettings_schema, polo_gsettings_key, new_text],
                        check=True, timeout=30)
        reread_text = polo_gsettings_get_trusted()
        reread_items = polo_parse_gvariant_str_array(reread_text)
    except (OSError, ValueError, subprocess.SubprocessError) as write_err:
        return 'error', f"Problem changing {list_desc}: {polo_readable(str(write_err))}"
    if reread_items != polo_parse_gvariant_str_array(new_text):
        return 'error', (f"{list_desc} did not keep the change. It reads: {polo_readable(reread_text)}. "
                            "Is a D-Bus session running? Without one, 'gsettings' cannot store settings.")
    return 'changed', ''


def polo_helper_step(install_now, install_offered):
    """The Polo part of a command, run once per command: install the helper when 'install_now'
    and the user agreed with admin rights, otherwise judge the installed one; then set this
    user's autostart entry and trusted entry from the helper's status (polo_reconcile_entries()).
    Silent when there is no helper and no entry of ours. 'install_offered' tells whether
    './setup_toshy.py install' can install the helper for this command's user."""
    cnfg.polo_entries_reconciled = True
    answer          = polo_answer()
    if install_now and answer == 'yes':
        status = install_polo_window_info()
    else:
        paths           = polo_install_paths()
        autostart_path  = os.path.join(autostart_dir_path, polo_autostart_file_name)
        trusted, _      = polo_trusted_entry_state()
        if not (any(os.path.lexists(paths[key]) for key in ('libexec_dir', 'lib_dir'))
                or os.path.lexists(autostart_path) or trusted is not False):
            return
        print(f'\n\n§  Checking the installed Polo window information helper...\n{cnfg.separator}')
        status = polo_helper_status(paths)
    polo_reconcile_entries(status, answer, install_offered)


def polo_reconcile_entries(status, answer, install_offered):
    """Make this user's autostart entry and Polo trusted entry for the helper what
    polo_entries_table says for the helper's status and the answer, changing only what differs,
    then report it (polo_report_entries()). The autostart entry counts as present only when it is
    ours (polo_autostart_entry_state()). A trusted list that cannot be read is reported and left
    alone. The root-owned files are not touched."""
    autostart_path  = os.path.join(autostart_dir_path, polo_autostart_file_name)
    autostart_wanted, trust_wanted = polo_entries_table[(status[0], answer)]
    autostart_state = polo_autostart_entry_state()
    trusted_now, read_problem = polo_trusted_entry_state()
    changes, problems, notes = [], [], []
    still_started   = ''        # why Polo still starts the helper after a removal that failed
    write_failed    = False

    if autostart_wanted == 'present' and autostart_state[0] != 'ours':
        result, detail = polo_write_autostart_entry()
        if result == 'written':
            changes.append(('written', f"Installed autostart entry {autostart_path!a}."))
        elif result == 'error':
            problems.append(f"Could not write the autostart entry {autostart_path!a}: {detail}. "
                            "Polo will not start the helper at login without it.")
            write_failed = True
        autostart_state = polo_autostart_entry_state()
    elif autostart_wanted == 'absent' and autostart_state[0] != 'absent':
        try:
            os.remove(autostart_path)
            changes.append(('removed-autostart', f"Removed autostart entry {autostart_path!a}."))
        except OSError as file_err:
            problems.append(f"Could not remove the autostart entry {autostart_path!a}: "
                            f"{polo_os_error_desc(file_err)}.")
            if polo_autostart_entry_state()[0] == 'ours':
                still_started = polo_os_error_desc(file_err)
            else:
                notes.append(f"What remains at {autostart_path!a} is not Toshy's autostart entry "
                                f"({polo_autostart_entry_state()[1]}).")
        autostart_state = polo_autostart_entry_state()

    entry_desc = f"'{polo_trusted_component}'"
    if read_problem:
        problems.append(f"Could not read Polo's trusted components, so the helper's entry there "
                        f"was not changed: {read_problem}")
        if trust_wanted == 'absent':
            notes.append(f"Remove {entry_desc} with 'dconf-editor' or 'gsettings' instead, keeping "
                            "the other entries.")
    elif trust_wanted != 'keep' and trusted_now != (trust_wanted == 'present'):
        add = trust_wanted == 'present'
        result, detail = polo_change_trusted(add)
        if result == 'changed':
            trusted_now = add
            changes.append(('added' if add else 'removed-trust',
                            f"{'Added' if add else 'Removed'} {entry_desc} "
                            f"{'to' if add else 'from'} Polo's trusted components."))
        elif result == 'no-schema' and add:
            notes.append(f"Polo's settings schema '{polo_gsettings_schema}' was not found, so "
                            f"{entry_desc} could not be added to its trusted components. Once it "
                            f"is available, run './{this_file_name} apply-tweaks'.")
        elif result in ('error', 'read-error'):
            problems.append(detail)

    usable          = autostart_state[0] == 'ours'
    cnfg.polo_helper_ready = (status[0] == 'current' and answer == 'yes' and usable
                                and trusted_now is True)
    polo_report_entries(status, changes, problems, notes, autostart_state, trusted_now,
                        install_offered, still_started, write_failed)


def polo_report_entries(status, changes, problems, notes, autostart_state, trusted_now,
                        install_offered, still_started, write_failed):
    """The report of polo_reconcile_entries(): one line for the helper's status, one per change
    made, per problem and per note, the present state when nothing changed, what Polo no longer
    does for what was removed (or still does, when a removal failed), the log-out line only when
    the helper is now trusted and has our autostart entry and this run changed either, that
    Polo will not start a trusted helper without our autostart entry, and, once, the
    administrator's advice whenever the status is against for something only an administrator
    can fix (PoloAdminReason)."""
    paths           = polo_install_paths()
    state, reason   = status
    if state == 'current':
        print(f"The installed Polo helper {paths['provider_path']!a} is current and passed its check.")
    elif state == 'older':
        print(f"The installed Polo helper {paths['provider_path']!a} is not this version ({reason}): "
                "it stays in use until the update succeeds, and this user's entries for it are left "
                "as they are. " + ("An administrator's next install updates it." if cnfg.unprivileged_user
                                    else "Run the installer again to update it."))
    elif state == 'against':
        print(f"The installed Polo helper {paths['provider_path']!a} is not trusted: {reason}.")
    elif state == 'absent':
        print(f"The Polo helper is not installed in {paths['libexec_dir']!a}.")
    else:
        print(f"The installed Polo helper {paths['provider_path']!a} cannot be judged, so this user's "
                f"entries for it are left as they are: {reason}.")
    kinds           = [kind for kind, _line in changes]
    for _kind, line in changes:
        print(line)
    for problem in problems:
        error(problem)
    for note in notes:
        print(note)
    autostart_desc  = {'ours': 'present', 'absent': 'absent'}.get(
                        autostart_state[0], f"not usable ({autostart_state[1]})")
    if changes and autostart_state[0] == 'other':
        print(f"This user's autostart entry "
                f"{os.path.join(autostart_dir_path, polo_autostart_file_name)!a} is not usable: "
                f"{autostart_state[1]}.")
    if not changes:
        trusted_desc = {True: 'is in', False: 'is not in', None: 'may or may not be in'}[trusted_now]
        print(f"No change for this user: the autostart entry is {autostart_desc}, "
                f"and the helper {trusted_desc} Polo's trusted components.")
    removed         = [what for kind, what in [('removed-autostart', 'starts'), ('removed-trust', 'trusts')]
                        if kind in kinds]
    if removed:
        # Nothing here stops a running helper: Polo started it for this session and reads its
        # autostart entries and trusted list only when a session starts
        print(f"Polo no longer {' or '.join(removed)} the helper for this user." +
                ("" if state == 'absent' else " Its installed files stay, and a helper Polo already "
                    "started keeps running until this user logs out."))
    if still_started:
        print(f"Polo still starts the helper at login for this user: its autostart entry could not "
                f"be removed ({still_started}).")
    if state == 'against' and getattr(reason, 'admin_path', None):
        # Whether or not an entry was removed now: only an administrator can make it current
        print(f"An administrator must first {reason.admin_fix}.")
    elif removed and not still_started:
        if install_offered:
            print(f"To install a current helper, run './{this_file_name} install' as a user with admin "
                    "rights in a MATE session on a machine with Polo, and answer yes for the Polo helper.")
        else:
            print("This command does not install the Polo helper, which needs root-owned files; "
                    f"'./{this_file_name} install' puts them in place where it is supported.")
    if trusted_now is True and ('added' in kinds or 'written' in kinds):
        if autostart_state[0] == 'ours':
            print("Polo reads its trusted components and autostart entries when a session starts: "
                    "log out and back in once.")
        elif not write_failed:
            print(f"Polo will not start the helper at login until this user has its autostart entry "
                    f"(now {autostart_desc}).")
            copy_hint = (f"copying {os.path.join(cnfg.toshy_dir_path, 'desktop', polo_autostart_file_name)!a} "
                            f"into {autostart_dir_path!a} gives this user the entry an install would")
            # Only the install asks for admin rights; 'apply-tweaks' does not know whether this
            # user has them
            if install_offered and not cnfg.unprivileged_user:
                print(f"Adding it with './{this_file_name} install' needs admin rights: if this user "
                        f"has them, run it as this user and answer yes for the Polo helper; if not, "
                        f"{copy_hint}.")
            else:
                print(f"This command does not add it, and an install from another account adds "
                        f"only that account's entry. {copy_hint[0].upper()}{copy_hint[1:]}.")


def polo_helper_trusted():
    """True when the helper is on Polo's trusted components list as it reads now."""
    return polo_trusted_entry_state()[0] is True


def polo_helper_live():
    """True when the helper runs in this session and publishes window information, judged by the
    installed Polo D-Bus service's own reader ('polo-dbus-service/toshy_polo_state.py'): a valid
    state file, its pid a running 'toshy-window-info', and a status other than 'unavailable'."""
    module_path = os.path.join(cnfg.toshy_dir_path, 'polo-dbus-service', 'toshy_polo_state.py')
    try:
        module_spec = importlib.util.spec_from_file_location('toshy_polo_state', module_path)
        state_module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(state_module)
    except Exception as import_err:
        debug(f"Could not load the Polo state reader '{module_path}': {import_err}")
        return False
    reader = state_module.PoloStateReader(polo_state_file_path(), 'Polo helper check', debug, debug)
    reader.get_active_window()
    return reader.last_problem == ''


def polo_helper_needs_relogin():
    """True when the session runs on Polo, the helper was installed (or found up to date) in this
    run and is trusted, but no live helper runs yet: Polo starts it only when a session starts.
    Derived from the current state, so it holds until a login starts the helper."""
    if env_ctx.WINDOW_MGR != 'polo' or not cnfg.polo_helper_ready:
        return False
    return polo_helper_trusted() and not polo_helper_live()


def polo_parse_gvariant_str_array(text):
    """Parse the GVariant text of a string array as 'gsettings get' prints it, for example
    "@as []", "[]" or "['one', \"it's\"]". Returns a list of strings; raises ValueError."""
    src         = text.strip()
    if src.startswith('@as'):
        src = src[3:].lstrip()
    length      = len(src)
    simple_escapes = {'\\': '\\', "'": "'", '"': '"', 'n': '\n', 't': '\t', 'r': '\r',
                        'a': '\a', 'b': '\b', 'f': '\f', 'v': '\v'}

    def skip_space(idx):
        while idx < length and src[idx].isspace():
            idx += 1
        return idx

    if not src.startswith('['):
        raise ValueError(f"not a string array: '{text.strip()}'")
    items       = []
    idx         = skip_space(1)
    if idx < length and src[idx] == ']':
        idx += 1
    else:
        while True:
            idx = skip_space(idx)
            if idx >= length or src[idx] not in ('"', "'"):
                raise ValueError(f"expected a quoted string at position {idx}: '{text.strip()}'")
            quote_char = src[idx]
            idx += 1
            chars = []
            while True:
                if idx >= length:
                    raise ValueError(f"unterminated string: '{text.strip()}'")
                char = src[idx]
                if char == '\\':
                    idx += 1
                    if idx >= length:
                        raise ValueError(f"unterminated escape: '{text.strip()}'")
                    esc_char = src[idx]
                    if esc_char in simple_escapes:
                        chars.append(simple_escapes[esc_char])
                        idx += 1
                    elif esc_char in ('u', 'U'):
                        hex_len = 4 if esc_char == 'u' else 8
                        hex_str = src[idx + 1:idx + 1 + hex_len]
                        if len(hex_str) != hex_len or \
                                any(c not in string.hexdigits for c in hex_str):
                            raise ValueError(f"bad unicode escape: '{text.strip()}'")
                        chars.append(chr(int(hex_str, 16)))
                        idx += 1 + hex_len
                    else:
                        chars.append(esc_char)
                        idx += 1
                elif char == quote_char:
                    idx += 1
                    break
                else:
                    chars.append(char)
                    idx += 1
            items.append(''.join(chars))
            idx = skip_space(idx)
            if idx < length and src[idx] == ',':
                idx += 1
                continue
            if idx < length and src[idx] == ']':
                idx += 1
                break
            raise ValueError(f"expected ',' or ']' at position {idx}: '{text.strip()}'")
    if src[idx:].strip():
        raise ValueError(f"unexpected text after the array: '{text.strip()}'")
    return items


def polo_quote_gvariant_str(value):
    """Quote one string as GVariant text (single quotes, backslash escapes)."""
    out_chars = []
    for char in value:
        if char == '\\':
            out_chars.append('\\\\')
        elif char == "'":
            out_chars.append("\\'")
        elif char == '\n':
            out_chars.append('\\n')
        elif char == '\t':
            out_chars.append('\\t')
        elif ord(char) < 0x20 or ord(char) == 0x7f:
            out_chars.append('\\u%04x' % ord(char))
        else:
            out_chars.append(char)
    return "'" + ''.join(out_chars) + "'"


def polo_format_gvariant_str_array(items):
    """GVariant text for a string array, '@as []' when empty."""
    if not items:
        return '@as []'
    return '[' + ', '.join(polo_quote_gvariant_str(item) for item in items) + ']'


def polo_edit_trusted_list_text(current_text, add, entry=polo_trusted_component):
    """Add 'entry' to (add=True) or remove every copy of it from (add=False) the string array in
    'current_text', keeping all other entries and their order. Returns (new text, changed).
    Raises ValueError when 'current_text' cannot be parsed."""
    items = polo_parse_gvariant_str_array(current_text)
    if add:
        if entry in items:
            return current_text, False
        new_items = items + [entry]
    else:
        if entry not in items:
            return current_text, False
        new_items = [item for item in items if item != entry]
    return polo_format_gvariant_str_array(new_items), True


def polo_gsettings_schema_installed():
    """True if 'gsettings' exists and lists Polo's session settings schema."""
    if shutil.which('gsettings') is None:
        return False
    try:
        result = subprocess.run(['gsettings', 'list-schemas'], stdout=PIPE, stderr=DEVNULL,
                                universal_newlines=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return polo_gsettings_schema in result.stdout.split()


def polo_gsettings_get_trusted():
    """Return the current GVariant text of Polo's trusted components list."""
    result = subprocess.run(['gsettings', 'get', polo_gsettings_schema, polo_gsettings_key],
                            stdout=PIPE, stderr=PIPE, universal_newlines=True, timeout=30)
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or f'exit status {result.returncode}')
    return result.stdout.strip()


def polo_update_trusted_components(add):
    """Add the helper to (add=True) or remove it from (add=False) Polo's trusted components,
    keeping every other entry, and say what happened (polo_change_trusted() does the work)."""
    entry_desc = f"'{polo_trusted_component}'"
    list_desc  = f"Polo's trusted components ('{polo_gsettings_schema}' '{polo_gsettings_key}')"
    result, detail = polo_change_trusted(add)
    if result == 'no-schema':
        if add:
            print(f"Polo's settings schema '{polo_gsettings_schema}' was not found, so "
                    f"{entry_desc} could not be added to its trusted components.")
            print("Once Polo's settings schema is available, add it by running this from the "
                    "Toshy download folder:")
            print(f"    ./{this_file_name} apply-tweaks")
        else:
            print(f"Polo's settings schema '{polo_gsettings_schema}' was not found. "
                    "No trusted components entry to remove.")
    elif result == 'read-error':
        error(detail)
        print("Change it with 'dconf-editor' or 'gsettings' instead, keeping the other entries.")
    elif result == 'error':
        error(detail)
    elif result == 'unchanged':
        print(f"{entry_desc} is {'already' if add else 'not'} in {list_desc}."
                f"{'' if add else ' Nothing to remove.'}")
    elif add:
        print(f"Added {entry_desc} to {list_desc}.")
        print("Polo reads this list when a session starts: log out and back in once.")
    else:
        print(f"Removed {entry_desc} from {list_desc}.")


def uninstall_polo_window_info():
    """Remove the Polo helper's autostart entry (no elevation needed). The root-owned folders
    are handled at the end of the uninstall by polo_ask_remove_helper_folders() and
    polo_remove_helper_folders(), so that a failed elevation cannot stop the rest of the
    uninstall. The trusted components entry is removed by remove_desktop_tweaks()."""
    dest_path       = os.path.join(autostart_dir_path, polo_autostart_file_name)
    if not os.path.lexists(dest_path):
        return

    print(f'\n\n§  Removing the Polo window information helper autostart entry...\n{cnfg.separator}')
    try:
        os.remove(dest_path)
        print(f"Removed autostart entry '{dest_path}'.")
    except OSError as file_err:
        error(f"Problem removing autostart entry '{dest_path}':\n\t{file_err}")


# The helper is signalled only after its folders are gone: while its files are in place, Polo
# would just start it again for the rest of the session.
polo_keeps_running_msg      = ("A running helper keeps running until the next logout. It will not be "
                                "started after that, because its autostart entry is gone.")


def polo_folders_above_problem(top_dir):
    """Why the folders above the top folder 'top_dir' (from '/' down to its parent, links
    resolved) do not leave the helper to root, or None: each must be owned by root and not
    writable by others unless it is sticky (as '/tmp' is: others cannot rename what they do not
    own there). Writable by its group is accepted: accounts that can write the folders above the
    helper count as root for trust (Debian's root:staff '/usr/local', mode 2775)."""
    parent_real = os.path.realpath(os.path.dirname(top_dir))
    folder = os.sep
    for part in [''] + [part for part in parent_real.split(os.sep) if part]:
        folder = os.path.join(folder, part)
        folder_stat = os.lstat(folder)
        if folder_stat.st_uid != 0:
            return f"{folder!a}, a folder above the helper, is owned by uid {folder_stat.st_uid}, not by root"
        if folder_stat.st_mode & 0o002 and not folder_stat.st_mode & stat.S_ISVTX:
            return f"{folder!a}, a folder above the helper, is writable by others"
    return None


def polo_removal_interpreter(paths):
    """An interpreter for the elevated removal step that only root can have chosen: the one the
    installed helper names on its first line, when the folders above the libexec top folder
    leave it to root (polo_folders_above_problem()), the line is read as only root can have
    written it (polo_shebang_interpreter()) and the interpreter passes polo_interpreter_problem()
    (the install's check of its interpreter); else the one running this installer, if it passes
    polo_interpreter_problem(). Returns (path, None), or (None, why neither)."""
    candidate = None
    try:
        helper_problem = polo_folders_above_problem(paths['libexec_dir'])
        if not helper_problem:
            candidate, line_problem = polo_shebang_interpreter(paths['provider_path'])
            helper_problem = line_problem or polo_interpreter_problem(candidate)
    except (OSError, PoloTreeProblem) as read_err:
        helper_problem = f"the installed helper's first line cannot be read ({read_err!a})"
    if not helper_problem:
        return candidate, None
    problems = [helper_problem]
    candidate = os.path.realpath(sys.executable) if sys.executable else ''
    problems.append(polo_interpreter_problem(candidate) if candidate
                    else "the Python running this installer is not known")
    if not problems[-1]:
        return candidate, None
    return None, '; '.join(problems)


def polo_ask_remove_helper_folders():
    """Ask whether to remove the root-owned helper folders. Returns what the removal needs (the
    interpreter and the identity of each top folder examined here), or an empty dict when there
    are no folders, when they look unexpected, when no root-owned interpreter can run the
    removal, or when the answer is no."""
    paths           = polo_install_paths()
    folders_present = [path for path in [paths['libexec_dir'], paths['lib_dir']]
                        if os.path.lexists(path)]
    if not folders_present:
        return {}

    print(f'\n\n§  Removing the Polo window information helper folders...\n{cnfg.separator}')
    try:
        paths_problem   = polo_existing_paths_problem(paths)
        identities      = polo_top_identities(paths)
    except OSError as read_err:
        paths_problem   = f"the folders could not be looked at ({polo_os_error_desc(read_err)})"
    if paths_problem:
        error(f"Not removing anything under {polo_install_prefix!a}: {paths_problem}.")
        if getattr(paths_problem, 'admin_path', None):
            print(f"An administrator must first {paths_problem.admin_fix}.")
        print(polo_keeps_running_msg)
        return {}
    interp_path, interp_problem = polo_removal_interpreter(paths)
    if interp_path is None:
        error(f"Not removing the Polo helper folders: no root-owned Python to run the removal "
                f"step ({interp_problem}).")
        print(f"An administrator can remove {paths['libexec_dir']!a} and {paths['lib_dir']!a} by hand.")
        print(polo_keeps_running_msg)
        return {}

    print("Other user accounts that use Toshy in a Polo session share this helper, and lose")
    print("window information on Polo too until Toshy is installed again.")
    response = input(f"Remove the root-owned Polo helper folders '{paths['libexec_dir']}' "
                        f"and '{paths['lib_dir']}'? [y/N]: ")
    if response.lower() != 'y':
        print("Leaving the Polo helper folders in place.")
        print(polo_keeps_running_msg)
        return {}
    return {'interp_path': interp_path, 'identities': identities}


def polo_remove_helper_folders(removal):
    """Remove the folders examined by polo_ask_remove_helper_folders() ('removal', what it
    returned) with the elevated step's remove mode (elevation must already be established), then
    ask a running helper to exit. The running process keeps working without its files; Polo's
    relaunch of the removed file then fails."""
    paths       = polo_install_paths()
    identities  = removal['identities']
    cmd_lst     = polo_elevated_cmd(removal['interp_path'], ['remove', polo_install_prefix,
                                                                identities['libexec_dir'],
                                                                identities['lib_dir']])
    polo_run_elevated_step(cmd_lst, "removing the Polo helper folders")
    still_present = [path for path in [paths['libexec_dir'], paths['lib_dir']] if os.path.lexists(path)]
    if still_present:
        error(f"These folders are still present: {still_present}")
        print(polo_keeps_running_msg)
        return
    print("Removed the Polo helper folders.")
    polo_signal_running_provider(paths['provider_path'],
                                    "Its files are gone, so Polo cannot start it again.")


###################################################################################################
##  POLO WINDOW INFORMATION HELPER - END
###################################################################################################


def install_bin_commands():
    """Install the convenient terminal commands (symlinks to scripts) to manage Toshy"""
    print(f'\n\n§  Installing Toshy terminal commands...\n{cnfg.separator}')

    if not home_local_bin_in_path:
        # Without this the just-installed commands would not resolve, so it is
        # done unconditionally (idempotent; performed by the bincommands script
        # when it gets TOSHY_INSTALLER_PATH_STATE=fix). Requires a re-login to take effect.
        print('The "~/.local/bin" folder is not in PATH. It will be added to the shell files '
                'if they lack it.')
        print('(Takes effect in a new terminal window; for other programs, after logging out '
                'and back in.)')
        add_reboot_reason('path')

    # Tell the script whether PATH already has '~/.local/bin' ('good': add no block, only
    # replace blocks of earlier versions, each named) or must get it ('fix': add it without
    # asking). Run by hand, it checks for itself.
    script_env  = dict(os.environ)
    script_env['TOSHY_INSTALLER_PATH_STATE'] = 'good' if home_local_bin_in_path else 'fix'
    script_path = os.path.join(cnfg.toshy_dir_path, 'scripts', 'toshy-bincommands-setup.sh')
    # The script's output is passed on line by line as it comes, byte for byte; its "Needs a
    # look:" lines are also kept (decoded as file names are, so any byte survives), to be
    # repeated after it and at the end of the install
    needs_look_prefix = 'Needs a look: '
    files_to_check = []
    try:
        proc = subprocess.Popen([script_path], env=script_env, stdout=subprocess.PIPE)
        for raw_line in proc.stdout:
            pass_script_output_on(raw_line)
            line = os.fsdecode(raw_line)
            if line.startswith(needs_look_prefix):
                files_to_check.append(rc_file_from_needs_look_line(line))
        proc.stdout.close()
        return_code = proc.wait()
    except OSError as os_err:
        print()
        error(f'Problem while installing terminal commands:\n\t{os_err}')
        safe_shutdown(1)
    if return_code == 3:
        # Done, but a shell file needs a look: not a reason to stop the install
        cnfg.rc_files_to_check.extend(files_to_check)
        print()
        warn(rc_files_to_check_msg(files_to_check))
    elif return_code != 0:
        print()
        error(f'Problem while installing terminal commands:\n\t'
                f'{script_path!a} exited with status {return_code}')
        safe_shutdown(1)
    show_task_completed_msg()


def pass_script_output_on(raw_line):
    """Writes a line of a script's output (bytes) to stdout unchanged, as the script would
    have written it itself; a stdout without a byte buffer gets it decoded in its own
    encoding, with any byte that does not fit shown as an escape"""
    sys.stdout.flush()
    stream = getattr(sys.stdout, 'buffer', None)
    if stream is not None:
        stream.write(raw_line)
        stream.flush()
    else:
        encoding = getattr(sys.stdout, 'encoding', None) or 'ascii'
        sys.stdout.write(raw_line.decode(encoding, 'backslashreplace'))
        sys.stdout.flush()


def rc_file_from_needs_look_line(line):
    """The file name from the script's line "Needs a look: '<file>' (...)", or the line
    itself (stripped) when it does not have that shape"""
    text = line.rstrip('\n')[len('Needs a look: '):]
    if text.startswith("'") and "' (" in text:
        return text[1:text.rindex("' (")]
    return text


def rc_files_to_check_msg(files_to_check):
    """One line naming the shell files the bincommands script says need a look (at most
    three names, each shortened to 200 characters); the reason is in its own lines above"""
    shown = ', '.join(f'{name[:200]!a}' for name in files_to_check[:3])
    if len(files_to_check) > 3:
        shown += f' and {len(files_to_check) - 3} more'
    if not shown:
        shown = 'see the lines above'
    return ('A shell file needs a look after the PATH block was written, for the reason '
            'given in the lines above: ' + shown)


def show_rc_files_reminder(lb):
    """The end-of-install line for shell files that need a look, if any (read with getattr:
    the tests of the closing banners build settings objects with only the fields they use)"""
    files_to_check = getattr(cnfg, 'rc_files_to_check', None)
    if files_to_check:
        print(f'{lb}  >>  ALERT: {rc_files_to_check_msg(files_to_check)}')


def replace_home_in_file(filename):
    """
    Utility function to replace '$HOME' in '.desktop' files with actual home path.
    Shell script takes care of desktop app install, but this is still used in
    placing other '.desktop' files.
    """
    # Read in the file
    with open(filename, 'r') as file:
        file_data = file.read()
    # Replace the target string
    file_data = file_data.replace('$HOME', home_dir)
    # Write the file out again
    with open(filename, 'w') as file:
        file.write(file_data)


def install_desktop_apps():
    """
    Install the convenient desktop apps to manage Toshy. Script now also takes care of
    installing app icons, and replacing the '$HOME' placeholder in the desktop files.
    """
    print(f'\n\n§  Installing Toshy desktop apps...\n{cnfg.separator}')
    script_path = os.path.join(cnfg.toshy_dir_path, 'scripts', 'toshy-desktopapps-setup.sh')

    try:
        subprocess.run([script_path], check=True)
    except subprocess.CalledProcessError as proc_err:
        print()
        error(f'Problem installing Toshy desktop apps:\n\t{proc_err}')
        safe_shutdown(1)

    # SHELL SCRIPT NOW TAKES CARE OF THIS INTERNALLY:
    # desktop_files_path  = os.path.join(home_dir, '.local', 'share', 'applications')
    # tray_desktop_file   = os.path.join(desktop_files_path, 'Toshy_Tray.desktop')
    # # DEPRECATED (name caused generic Wayland icon in Plasma)
    # # gui_desktop_file    = os.path.join(desktop_files_path, 'Toshy_GUI.desktop')
    # # Desktop file name must match app class for icon to work in Plasma
    # gui_desktop_file    = os.path.join(desktop_files_path, 'app.toshy.preferences.desktop')
    # replace_home_in_file(tray_desktop_file)
    # replace_home_in_file(gui_desktop_file)

    show_task_completed_msg()


def do_kwin_reconfigure():
    """Utility function to run the KWin reconfigure command"""

    commands = ['gdbus', 'dbus-send', cnfg.qdbus_cmd]

    for cmd in commands:
        if shutil.which(cmd):
            break
    else:
        error(f'No expected D-Bus command available. Cannot do KWin reconfigure.')
        return

    # gdbus call --session --dest org.kde.KWin --object-path /KWin --method org.kde.KWin.reconfigure
    if shutil.which('gdbus'):
        try:
            cmd_lst = [ 'gdbus', 'call', '--session',
                        '--dest', 'org.kde.KWin',
                        '--object-path', '/KWin',
                        '--method', 'org.kde.KWin.reconfigure']
            subprocess.run(cmd_lst, check=True, stderr=DEVNULL, stdout=DEVNULL)
            return
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem using "gdbus" to do KWin reconfigure.\n\t{proc_err}')

    # dbus-send --type=method_call --dest=org.kde.KWin /KWin org.kde.KWin.reconfigure
    if shutil.which('dbus-send'):
        try:
            cmd_lst = [ 'dbus-send', '--type=method_call',
                        '--dest=org.kde.KWin', '/KWin',
                        'org.kde.KWin.reconfigure']
            subprocess.run(cmd_lst, check=True, stderr=DEVNULL, stdout=DEVNULL)
            return
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem using "dbus-send" to do KWin reconfigure.\n\t{proc_err}')

    # qdbus org.kde.KWin /KWin reconfigure
    if shutil.which(cnfg.qdbus_cmd):
        try:
            cmd_lst = [cnfg.qdbus_cmd, 'org.kde.KWin', '/KWin', 'reconfigure']
            subprocess.run(cmd_lst, check=True, stderr=DEVNULL, stdout=DEVNULL)
            return
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem using "{cnfg.qdbus_cmd}" to do KWin reconfigure.\n\t{proc_err}')

    error(f'Failed to do KWin reconfigure. No available D-Bus utility worked.')


def get_kwin_script_index(script_name):
    """Utility function to get the index of a loaded KWin script"""

    kwin_dest               = "org.kde.KWin"
    kwin_script_iface       = "org.kde.kwin.Scripting"

    qdbus_idx_cmd         = ( f"qdbus {kwin_dest} /Scripting "
                                f"{kwin_script_iface}.loadScript {script_name}")
    dbus_send_idx_cmd     = ( f"dbus-send --print-reply --dest={kwin_dest} /Scripting "
                                f"{kwin_script_iface}.loadScript string:{script_name}")
    gdbus_idx_cmd         = ( f"gdbus call --session --dest {kwin_dest} --object-path /Scripting "
                                f"--method {kwin_script_iface}.loadScript {script_name}")

    try:
        if shutil.which('qdbus'):
            return subprocess.check_output(qdbus_idx_cmd, shell=True).strip().decode('utf-8')
        elif shutil.which('dbus-send'):
            return subprocess.check_output(dbus_send_idx_cmd, shell=True).strip().decode('utf-8')
        elif shutil.which('gdbus'):
            output = subprocess.check_output(gdbus_idx_cmd, shell=True).strip().decode('utf-8')
            # Extracting the numeric part from the tuple-like string
            script_index = output.strip("()").split(',')[0]
            return script_index
        else:
            error("No suitable D-Bus utility found to get script index.")
            return None
    except subprocess.CalledProcessError as proc_err:
        error(f"An error occurred while getting the script index: {proc_err}")
        return None


def run_kwin_script(script_name):
    """Utility function to run an already loaded and enabled KWin script"""

    kwin_dest               = "org.kde.KWin"
    kwin_script_iface       = "org.kde.kwin.Script"

    script_index            = get_kwin_script_index(script_name)
    if not script_index:
        error(f"Unable to run KWin script. No index returned.")
        return

    qdbus_run_cmd           = ( f"qdbus {kwin_dest} /{script_index} {kwin_script_iface}.run")
    dbus_send_run_cmd       = ( f"dbus-send --type=method_call --dest={kwin_dest} "
                            f"/{script_index} {kwin_script_iface}.run")
    gdbus_run_cmd           = ( f"gdbus call --session --dest {kwin_dest} --object-path "
                            f"/{script_index} --method {kwin_script_iface}.run")

    try:
        if shutil.which('qdbus'):
            subprocess.run(qdbus_run_cmd, shell=True, check=True)
        elif shutil.which('dbus-send'):
            subprocess.run(dbus_send_run_cmd, shell=True, check=True)
        elif shutil.which('gdbus'):
            subprocess.run(gdbus_run_cmd, shell=True, check=True)
        else:
            error("No suitable D-Bus utility found to run KWin script.")
    except subprocess.CalledProcessError as proc_err:
        error(f"An error occurred while executing the run command: {proc_err}")


def setup_kwin_dbus_script():
    """Install the KWin script to notify D-Bus service about window focus changes"""
    print(f'\n\n§  Setting up the Toshy KWin script...\n{cnfg.separator}')
    skipped_count = len(skipped_tasks_lst)

    if env_ctx.DESKTOP_ENV == 'kde':
        KDE_ver = env_ctx.DE_MAJ_VER
    else:
        error("ERROR: Asked to install Toshy KWin script, but DE is not KDE.")
        return

    if KDE_ver not in cnfg.valid_KDE_vers:
        error("ERROR: Toshy KWin script cannot be installed.")
        error(f"KDE major version invalid: '{KDE_ver}'")
        return

    if KDE_ver in ['4', '3']:
        print(f'KDE {KDE_ver} is not Wayland compatible. Toshy KWin script unnecessary.')
        return

    kpackagetool_cmd        = f'kpackagetool{KDE_ver}'
    kwriteconfig_cmd        = f'kwriteconfig{KDE_ver}'

    # Checked before anything is changed: the script cannot be installed without the package
    # tool, nor enabled without 'kwriteconfig' (installed but not enabled, it never loads).
    # This step runs only on KDE (callers check DESKTOP_ENV, and it returns above otherwise).
    # On X11 window context comes from X itself, so the script is skipped there. In any other
    # session (Wayland, or a session type that was not detected) the keymapper needs it, so a
    # missing tool stops the install, the same way a failed script install does below.
    missing_tools = [cmd for cmd in (kpackagetool_cmd, kwriteconfig_cmd) if not shutil.which(cmd)]
    if missing_tools:
        missing_text = ' and '.join(f"{cmd!a}" for cmd in missing_tools)
        noun, pronoun = ('Command', 'it') if len(missing_tools) == 1 else ('Commands', 'them')
        error(f"{noun} {missing_text} not found. The Toshy KWin script cannot be installed "
                f"and enabled without {pronoun}.")
        if env_ctx.SESSION_TYPE == 'x11':
            print("Skipped the Toshy KWin script (not needed in an X11 session). A Plasma "
                    f"Wayland session needs it: install the package that provides {missing_text}, "
                    "then run the installer again.")
            skipped_tasks_lst.append('the Toshy KWin script')
            show_task_completed_msg(skipped_count)
            return
        error("The KWin script is needed for app-specific shortcuts outside X11 (session type: "
                f"{env_ctx.SESSION_TYPE!a}). Install the package that provides {missing_text}, "
                "then run the installer again.")
        safe_shutdown(1)

    kwin_script_name        = 'toshy-dbus-notifyactivewindow'
    kwin_script_path        = os.path.join( cnfg.toshy_dir_path,
                                            'kwin-script',
                                            # f'kde{KDE_ver}',
                                            'kde5_kde6_merged',
                                            kwin_script_name)
    kwin_script_tmp_file    = os.path.join(installer_tmp_dir(), f'{kwin_script_name}.kwinscript')
    curr_script_path        = os.path.join( home_dir,
                                            '.local',
                                            'share',
                                            'kwin',
                                            'scripts',
                                            kwin_script_name)

    # Create a zip file (overwrite if it exists)
    with zipfile.ZipFile(kwin_script_tmp_file, 'w') as zipf:
        # Add main.js to the kwinscript package
        zipf.write(os.path.join(kwin_script_path, 'contents', 'code', 'main.js'),
                                arcname='contents/code/main.js')
        # Add metadata.desktop to the kwinscript package
        zipf.write(os.path.join(kwin_script_path, 'metadata.json'), arcname='metadata.json')

    # Try to unload existing KWin script from memory (not the same as uninstalling script files).
    # Critical step if KWin script has changed, such as new D-Bus address.
    # gdbus call --session --dest org.kde.KWin --object-path /Scripting \
                            # --method org.kde.kwin.Scripting.unloadScript "${script_name}"
    cmd_lst = [
        'gdbus', 'call', '--session',
        '--dest', 'org.kde.KWin',
        '--object-path', '/Scripting',
        '--method', 'org.kde.kwin.Scripting.unloadScript',
        kwin_script_name
    ]
    try:
        print(f"Trying to unload existing Toshy KWin script...")
        if run_unless_missing(subprocess.run, cmd_lst, 'unloading the existing Toshy KWin script',
                                check=True, stderr=DEVNULL, stdout=DEVNULL) is not None:
            print(f"Unloaded existing Toshy KWin script.")
    except subprocess.CalledProcessError as proc_err:
        error(f"Problem while trying to unload existing Toshy KWin script:\n\t{proc_err}")
        error("You may need to remove existing Toshy KWin script and restart Toshy.")

    # Try to remove existing KWin script, only if it exists
    if os.path.exists(curr_script_path):
        # Try to remove any installed KWin script entirely
        process = subprocess.Popen(
            [kpackagetool_cmd, '-t', 'KWin/Script', '-r', kwin_script_name],
            stdout=PIPE, stderr=PIPE)
        out, err = process.communicate()
        out = out.decode('utf-8')
        err = err.decode('utf-8')
        result = subprocess.CompletedProcess(   args=process.args,
                                                returncode=process.returncode,
                                                stdout=out, stderr=err)

        if result.returncode != 0:
            error("Problem while uninstalling existing Toshy KWin script.")
            try:
                shutil.rmtree(curr_script_path)
                print(f'Removed existing Toshy KWin script folder (if any).')
            except (FileNotFoundError, PermissionError) as file_err:
                error(f'Problem removing existing Toshy KWin script folder:\n\t{file_err}')
                # safe_shutdown(1)
        else:
            print("Successfully removed existing Toshy KWin script.")

    # Install the KWin script
    cmd_lst = [kpackagetool_cmd, '-t', 'KWin/Script', '-i', kwin_script_tmp_file]
    process = subprocess.Popen(cmd_lst, stdout=PIPE, stderr=PIPE)
    out, err = process.communicate()
    out = out.decode('utf-8')
    err = err.decode('utf-8')
    result = subprocess.CompletedProcess(   args=process.args,
                                            returncode=process.returncode,
                                            stdout=out, stderr=err)

    if result.returncode != 0:
        error(f"Error installing the Toshy KWin script. The error was:\n\t{result.stderr}")
        safe_shutdown(1)
    else:
        print("Successfully installed the Toshy KWin script.")

    # Remove the temporary kwinscript file
    try:
        os.remove(kwin_script_tmp_file)
    except (FileNotFoundError, PermissionError): pass

    # Enable the KWin script
    cmd_lst = [kwriteconfig_cmd, '--file', 'kwinrc', '--group', 'Plugins', '--key',
            f'{kwin_script_name}Enabled', 'true']
    process = subprocess.Popen(cmd_lst, stdout=PIPE, stderr=PIPE)
    out, err = process.communicate()
    out = out.decode('utf-8')
    err = err.decode('utf-8')
    result = subprocess.CompletedProcess(   args=process.args,
                                            returncode=process.returncode,
                                            stdout=out, stderr=err)

    if result.returncode != 0:
        error(f"Error enabling the Toshy KWin script. The error was:\n\t{result.stderr}")
    else:
        print("Successfully enabled the Toshy KWin script.")

    # Try to get KWin to notice and activate the script on its own, now that it's in RC file
    do_kwin_reconfigure()

    show_task_completed_msg(skipped_count)


def import_sqlite3_module():
    """Import Python's 'sqlite3' module for the steps that read the preferences database.
    ALT Linux ships the module in a separate package ('python3-modules-sqlite3'), which its
    native package list installs, so an import at the top of this file would stop the installer
    on a stock ALT system before it could install that package. Returns the module, or None
    after an error message naming what is missing."""
    try:
        import sqlite3
        return sqlite3
    except ImportError as import_err:
        error(f"Python's 'sqlite3' module is not available, so the Toshy preferences database "
                f"cannot be read:\n\t{import_err}")
        error("Install the distro package that provides it (on ALT Linux: "
                "'python3-modules-sqlite3'). Toshy itself needs it to keep its preferences.")
        return None


def ensure_XDG_autostart_dir_exists():
    """Utility function to make sure XDG autostart directory exists"""
    # autostart_dir_path      = os.path.join(home_dir, '.config', 'autostart')
    if not os.path.isdir(autostart_dir_path):
        try:
            os.makedirs(autostart_dir_path, exist_ok=True)
        except (PermissionError, NotADirectoryError) as file_err:
            error(f"Problem trying to make sure '{autostart_dir_path}' exists.\n\t{file_err}")
            safe_shutdown(1)


def cleanup_legacy_kwin_dbus_autostart():
    """Clean up an older method of launching the KWin D-Bus window context service"""

    # Nothing to clean up if autostart folder doesn't exist
    if not os.path.exists(autostart_dir_path):
        return

    # try to delete old desktop entry file that would have been installed by older setup script
    autostart_dbus_dt_file = os.path.join(autostart_dir_path, 'Toshy_KWin_DBus_Service.desktop')
    if os.path.isfile(autostart_dbus_dt_file):
        try:
            os.unlink(autostart_dbus_dt_file)
            print(f'Removed older KWin D-Bus desktop entry autostart.')
        except (PermissionError, OSError) as e:
            debug(f'Problem removing old D-Bus service desktop entry autostart:\n\t{e}')


def setup_systemd_services():
    """Invoke the systemd setup script to install the systemd service units"""
    print(f'\n\n§  Setting up the Toshy systemd services...\n{cnfg.separator}')
    if systemd_services_in_use():
        script_path = os.path.join(cnfg.toshy_dir_path, 'scripts', 'bin', 'toshy-systemd-setup.sh')
        subprocess.run([script_path])
        print(f'Finished setting up Toshy systemd services.')
    else:
        print(f'System does not seem to be using "systemd" as init system.')
    show_task_completed_msg()


def autostart_systemd_kickstarter():
    """Install the desktop file that will make sure the systemd services are restarted
    after a short logout-login sequence, when systemd fails to stop the user services"""

    ensure_XDG_autostart_dir_exists()

    svcs_kick_dt_file_name  = 'Toshy_Systemd_Service_Kickstart.desktop'
    toshy_dt_files_path     = os.path.join(cnfg.toshy_dir_path, 'desktop')
    svcs_kick_dt_file       = os.path.join(toshy_dt_files_path, svcs_kick_dt_file_name)
    # autostart_dir_path      = os.path.join(home_dir, '.config', 'autostart')
    dest_link_file          = os.path.join(autostart_dir_path, svcs_kick_dt_file_name)

    cmd_lst                 = ['ln', '-sf', svcs_kick_dt_file, dest_link_file]
    try:
        subprocess.run(cmd_lst, check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem while setting up systemd kickstarter:\n\t{proc_err}')
        safe_shutdown(1)


def autostart_config_nonsystemd():
    """Install (or remove) the desktop entry that starts the config process at login on
    systems without systemd. The entry runs 'toshy-idempotent-autostart', which does
    nothing when systemd is the init system or the keymapper is already running, so it
    is installed on every system when the user preference allows it."""
    print(f'\n\n§  Setting up config autostart for non-systemd systems...\n{cnfg.separator}')

    # Path to the database file
    toshy_cfg_dir_path          = os.path.join(home_dir, '.config', 'toshy')
    prefs_db_file_name          = 'toshy_user_preferences.sqlite'
    prefs_db_file_path          = os.path.join(toshy_cfg_dir_path, prefs_db_file_name)

    autostart_preference        = True  # Default to autostarting the config process

    # Check if the database file exists
    sqlite3 = None
    if os.path.isfile(prefs_db_file_path):
        sqlite3 = import_sqlite3_module()
        if sqlite3 is None:
            print("Defaulting to enabling config autostart for non-systemd systems.")

    if sqlite3 is not None:
        try:
            sql_query = ("SELECT value FROM config_preferences "
                            "WHERE name = 'autostart_config_nonsystemd'")

            with sqlite3.connect(prefs_db_file_path) as cnxn:
                cursor = cnxn.cursor()
                cursor.execute(sql_query)
                row = cursor.fetchone()

            if row is not None:
                # Convert the string value to a boolean
                autostart_preference = row[0].lower() == 'true'

        except sqlite3.Error as db_err:
            error(f"Could not read config autostart preference from database:\n\t{db_err}")
            print("Defaulting to enabling config autostart for non-systemd systems.")

    cfg_autostart_dt_file_name  = 'Toshy_Config_Autostart.desktop'
    toshy_dt_files_path         = os.path.join(cnfg.toshy_dir_path, 'desktop')
    cfg_autostart_dt_file       = os.path.join(toshy_dt_files_path, cfg_autostart_dt_file_name)
    dest_link_file              = os.path.join(autostart_dir_path, cfg_autostart_dt_file_name)

    if autostart_preference is True:
        ensure_XDG_autostart_dir_exists()
        cmd_lst                 = ['ln', '-sf', cfg_autostart_dt_file, dest_link_file]
        try:
            subprocess.run(cmd_lst, check=True)
            print('Toshy config will start at login on systems without systemd.')
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem while setting up config autostart:\n\t{proc_err}')
            safe_shutdown(1)
    else:
        cmd_lst                 = ['rm', '-f', dest_link_file]
        try:
            subprocess.run(cmd_lst, check=True)
            print("Toshy config autostart is disabled by user preference. Entry removed.")
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem removing config autostart entry:\n\t{proc_err}')

    # antiX's desktop-session runs no XDG autostart entries unless the user turns them on,
    # but runs the user's '~/.desktop-session/startup' script: add or remove Toshy's block there.
    report_desktop_session_startup(
        *desktop_session_startup.sync_startup_block(autostart_preference, home_dir))

    show_task_completed_msg()


def report_desktop_session_startup(outcome: 'str', message: 'str'):
    """Show the outcome of desktop_session_startup.sync_startup_block(), unless there is no
    desktop-session startup script at all (every system but antiX and its kin)."""
    if outcome == desktop_session_startup.REFUSED:
        warn(message)
    elif outcome != desktop_session_startup.ABSENT:
        print(message)


def autostart_tray_icon():
    """Set up the tray icon to autostart at login"""
    print(f'\n\n§  Setting up tray icon to load automatically at login...\n{cnfg.separator}')

    # Path to the database file
    toshy_cfg_dir_path          = os.path.join(home_dir, '.config', 'toshy')
    prefs_db_file_name          = 'toshy_user_preferences.sqlite'
    prefs_db_file_path          = os.path.join(toshy_cfg_dir_path, prefs_db_file_name)

    autostart_preference        = True  # Default to autostarting tray icon

    # Check if the database file exists
    sqlite3 = None
    if os.path.isfile(prefs_db_file_path):
        sqlite3 = import_sqlite3_module()
        if sqlite3 is None:
            print("Defaulting to enabling autostart of tray icon.")

    if sqlite3 is not None:
        try:
            sql_query = "SELECT value FROM config_preferences WHERE name = 'autoload_tray_icon'"

            with sqlite3.connect(prefs_db_file_path) as cnxn:
                cursor = cnxn.cursor()
                cursor.execute(sql_query)
                row = cursor.fetchone()

            if row is not None:
                # Convert the string value to a boolean
                autostart_preference = row[0].lower() == 'true'

        except sqlite3.Error as db_err:
            error(f"Could not read tray icon autostart preference from database:\n\t{db_err}")
            print("Defaulting to enabling autostart of tray icon.")

    if autostart_preference is True:
        tray_dt_file_name       = 'Toshy_Tray.desktop'
        home_apps_path          = os.path.join(home_dir, '.local', 'share', 'applications')
        tray_dt_file_path       = os.path.join(home_apps_path, tray_dt_file_name)
        home_autostart_path     = os.path.join(home_dir, '.config', 'autostart')
        tray_link_file_path     = os.path.join(home_autostart_path, tray_dt_file_name)
        try:
            ensure_XDG_autostart_dir_exists()
            cmd_lst                 = ['ln', '-sf', tray_dt_file_path, tray_link_file_path]
            subprocess.run(cmd_lst, check=True)
            print(f'Toshy tray icon should appear in system tray at each login.')
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem while setting up tray icon autostart:\n\t{proc_err}')
            safe_shutdown(1)
    else:
        cnfg.autostart_tray_icon = False    # to disable setup from starting the tray icon
        print("Toshy tray icon autostart is disabled by user preference. Skipping.")

    show_task_completed_msg()



###################################################################################################
##  TWEAKS UTILITY FUNCTIONS - START
###################################################################################################


def apply_tweaks_Cinnamon():
    """Utility function to add desktop tweaks to Cinnamon"""

    cmd_lst         = ['bash', './install.sh']
    dir_path        = os.path.join(this_file_dir, 'cinnamon-extension')

    try:
        if run_unless_missing(subprocess.run, cmd_lst, 'the Cinnamon extension install',
                                cwd=dir_path, check=True):
            print(f'Installed Cinnamon extension for window context.')
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem while installing Cinnamon extension:\n\t{proc_err}')

    # Try to auto-configure the Cinnamon menu applet hotkey (Cmd+Space ->
    # Ctrl+Escape) by rebinding the menu applet's 'overlay-key' primary.
    # Only if that fails do we fall back to the manual reminder dialog.
    overlay_ok, reloaded = _set_cinnamon_menu_overlay_key()
    if overlay_ok:
        if reloaded:
            print('Set Cinnamon menu hotkey to Ctrl+Escape (for Cmd+Space) '
                    'and reloaded the menu applet. Should work immediately.')
        else:
            # File written correctly but the running applet could not be
            # reloaded live; Cinnamon re-reads its settings on next login.
            add_reboot_reason('cinnamon')
            print('Set Cinnamon menu hotkey to Ctrl+Escape (for Cmd+Space). '
                    'Takes effect after logout/reboot.')
    else:
        # Auto-config did not confirm success; fall back to the manual
        # instructions so the user can still fix it by hand.
        _show_cinnamon_menu_hotkey_reminder()


def _reload_cinnamon_menu_applet() -> bool:
    """Ask a running Cinnamon to reload the menu applet so it re-reads its
    settings and re-registers the overlay-key grab, avoiding a logout.
    Cinnamon's applet SettingsBase has no file monitor, so an out-of-band
    write is invisible to the running applet until it reloads.

    Cascades gdbus -> dbus-send -> qdbus (using cnfg.qdbus_cmd, the
    already-resolved variant name), mirroring do_kwin_reconfigure().
    Method: org.Cinnamon.ReloadXlet(uuid, type) on /org/Cinnamon.
    Returns True as soon as one utility dispatches without error."""
    dbus_dest   = 'org.Cinnamon'
    dbus_path   = '/org/Cinnamon'
    dbus_method = 'org.Cinnamon.ReloadXlet'
    xlet_uuid   = 'menu@cinnamon.org'
    xlet_type   = 'APPLET'

    commands = ['gdbus', 'dbus-send', cnfg.qdbus_cmd]
    for cmd in commands:
        if shutil.which(cmd):
            break
    else:
        error('No expected D-Bus command available. Cannot reload Cinnamon menu applet.')
        return False

    if shutil.which('gdbus'):
        try:
            cmd_lst = ['gdbus', 'call', '--session',
                        '--dest', dbus_dest,
                        '--object-path', dbus_path,
                        '--method', dbus_method,
                        xlet_uuid, xlet_type]
            subprocess.run(cmd_lst, check=True, stdout=DEVNULL, stderr=DEVNULL, timeout=10)
            return True
        except (subprocess.SubprocessError, OSError) as proc_err:
            error(f'Problem using "gdbus" to reload Cinnamon menu applet.\n\t{proc_err}')

    if shutil.which('dbus-send'):
        try:
            # --print-reply is essential: without it dbus-send is
            # fire-and-forget and exits 0 even if the method call fails,
            # which would falsely report success and skip the reboot
            # prompt the user actually needs.
            cmd_lst = ['dbus-send', '--session', '--print-reply',
                        '--type=method_call',
                        f'--dest={dbus_dest}', dbus_path, dbus_method,
                        f'string:{xlet_uuid}', f'string:{xlet_type}']
            subprocess.run(cmd_lst, check=True, stdout=DEVNULL, stderr=DEVNULL, timeout=10)
            return True
        except (subprocess.SubprocessError, OSError) as proc_err:
            error(f'Problem using "dbus-send" to reload Cinnamon menu applet.\n\t{proc_err}')

    if shutil.which(cnfg.qdbus_cmd):
        try:
            cmd_lst = [cnfg.qdbus_cmd, dbus_dest, dbus_path, dbus_method,
                        xlet_uuid, xlet_type]
            subprocess.run(cmd_lst, check=True, stdout=DEVNULL, stderr=DEVNULL, timeout=10)
            return True
        except (subprocess.SubprocessError, OSError) as proc_err:
            error(f'Problem using "{cnfg.qdbus_cmd}" to reload Cinnamon menu applet.\n\t{proc_err}')

    error('Failed to reload Cinnamon menu applet. No available D-Bus utility worked.')
    return False


def remove_tweaks_Cinnamon():
    """Utility function to remove the tweaks applied to Cinnamon: restore
    the menu applet's overlay-key primary to Super_L, but only where it is
    still our Ctrl+Escape binding (a user's own later choice is left
    alone). Mirror image of the apply-time auto-config."""
    changed = _rebind_cinnamon_overlay_primary(
        _CINN_OVERLAY_DEFAULT, only_if_primary=_CINN_OVERLAY_TARGET)
    if changed:
        _reload_cinnamon_menu_applet()
        print('Restored Cinnamon menu hotkey to default (Super_L).')
    else:
        print('Cinnamon menu hotkey left as-is '
                '(not our binding, or no menu applet found).')


# Cinnamon menu applet overlay-key: the launcher hotkey lives in the menu
# applet's per-instance Spices JSON (NOT a gsettings schema):
#   ~/.config/cinnamon/spices/menu@cinnamon.org/<instance-id>.json
# (legacy: ~/.cinnamon/configs/menu@cinnamon.org/). Value is a
# '::'-separated alternate list; default 'Super_L::Super_R'. Toshy sets
# the primary alternate to <Primary>Escape so Cmd+Space -> Ctrl+Escape
# opens the menu, preserving any secondary.
_CINN_OVERLAY_TARGET    = '<Primary>Escape'
_CINN_OVERLAY_DEFAULT   = 'Super_L'
_CINN_MENU_UUID         = 'menu@cinnamon.org'


def _cinn_overlay_instance_files() -> 'list[str]':
    """Menu applet instance JSON files (current Spices dir first, legacy
    configs dir as fallback), or [] if none found."""
    config_home = os.environ.get('XDG_CONFIG_HOME', '') or os.path.join(home_dir, '.config')
    candidate_dirs_lst = [
        os.path.join(config_home, 'cinnamon', 'spices', _CINN_MENU_UUID),
        os.path.join(home_dir, '.cinnamon', 'configs', _CINN_MENU_UUID),
    ]
    for spices_dir in candidate_dirs_lst:
        if not os.path.isdir(spices_dir):
            continue
        json_files_lst = [os.path.join(spices_dir, name)
                            for name in sorted(os.listdir(spices_dir))
                            if name.endswith('.json')]
        if json_files_lst:
            return json_files_lst
    return []


def _rebind_cinnamon_overlay_primary(new_primary, only_if_primary=None) -> bool:
    """Set the overlay-key primary alternate to new_primary in every menu
    instance, preserving any secondary. If only_if_primary is given, an
    instance is changed only when its current primary equals it (used by
    restore so a user's own later choice is not clobbered). Atomic write
    per file. Returns True if any file changed."""
    changed_any = False

    for file_path in _cinn_overlay_instance_files():
        try:
            with open(file_path, 'r', encoding='utf-8') as file_obj:
                data_dct = json.load(file_obj)
        except (OSError, ValueError):
            continue

        key_obj = data_dct.get('overlay-key')
        if not isinstance(key_obj, dict) or 'value' not in key_obj:
            continue

        current_value = str(key_obj['value'])
        alternates_lst = current_value.split('::')
        if only_if_primary is not None and alternates_lst[0] != only_if_primary:
            continue

        alternates_lst[0] = new_primary
        new_value = '::'.join(alternates_lst)
        if new_value == current_value:
            continue        # idempotent no-op

        key_obj['value'] = new_value

        dir_name = os.path.dirname(file_path)
        tmp_fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix='.tmp')
        try:
            with os.fdopen(tmp_fd, 'w', encoding='utf-8') as tmp_obj:
                json.dump(data_dct, tmp_obj, indent=4)
                tmp_obj.write('\n')
            os.replace(tmp_path, file_path)
            changed_any = True
        except OSError as write_err:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            error(f'Problem writing Cinnamon menu overlay-key:\n\t{write_err}')

    return changed_any


def _set_cinnamon_menu_overlay_key() -> 'tuple[bool, bool]':
    """Rebind the menu applet overlay-key primary to Ctrl+Escape, then
    confirm the on-disk value and attempt a live applet reload. Returns
    (confirmed, reloaded): confirmed is True only if every instance now
    leads with the intended binding; reloaded is True if the live reload
    dispatched OK (so the caller can skip the reboot prompt)."""
    _rebind_cinnamon_overlay_primary(_CINN_OVERLAY_TARGET)

    # Confirm: every menu instance must now lead with the target binding.
    # No instance files means we cannot confirm -> report failure so the
    # manual dialog handles it.
    instance_files_lst = _cinn_overlay_instance_files()
    if not instance_files_lst:
        return (False, False)

    confirmed_cnt = 0
    for file_path in instance_files_lst:
        try:
            with open(file_path, 'r', encoding='utf-8') as file_obj:
                data_dct = json.load(file_obj)
        except (OSError, ValueError):
            return (False, False)
        key_obj = data_dct.get('overlay-key')
        if not isinstance(key_obj, dict) or 'value' not in key_obj:
            # Not a menu instance settings file (mirrors the rebind
            # function's leniency); a stray JSON must not fail the check.
            continue
        first_alt = str(key_obj['value']).split('::')[0]
        if first_alt != _CINN_OVERLAY_TARGET:
            return (False, False)
        confirmed_cnt += 1

    if confirmed_cnt == 0:
        return (False, False)

    # Written and confirmed; attempt the live reload (via setup's own
    # cnfg.qdbus_cmd-based cascade) so the running applet re-registers the
    # hotkey without requiring a logout.
    reloaded = _reload_cinnamon_menu_applet()
    return (True, reloaded)


gnome_terminal_keybindings_schema = 'org.gnome.Terminal.Legacy.Keybindings'


def gsettings_relocatable_schema_listed(schema: 'str'):
    """True if 'gsettings list-relocatable-schemas' lists 'schema', False if it does not, and
    None when that cannot be told ('gsettings' missing, failing or timing out). A relocatable
    schema (one set with a ':/path/' suffix) never appears in 'gsettings list-schemas'."""
    if shutil.which('gsettings') is None:
        return None
    try:
        result = subprocess.run(['gsettings', 'list-relocatable-schemas'], stdout=PIPE,
                                stderr=DEVNULL, universal_newlines=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return schema in result.stdout.split()


def set_gnome_terminal_prefs_keybinding():
    """Bind Ctrl+comma (what Cmd+comma sends in terminals) to GNOME Terminal's preferences
    dialog, which has no shortcut by default. Skipped with a note when GNOME Terminal's
    settings schema is not installed (current GNOME releases ship Ptyxis or Console instead)."""
    # gsettings set org.gnome.Terminal.Legacy.Keybindings:/org/gnome/terminal/legacy/keybindings/ \
    # preferences '<Control>comma'
    if gsettings_relocatable_schema_listed(gnome_terminal_keybindings_schema) is False:
        print(f"GNOME Terminal is not installed (no '{gnome_terminal_keybindings_schema}' "
                "schema). Skipped its preferences keybinding.")
        return
    cmd_path = f'{gnome_terminal_keybindings_schema}:/org/gnome/terminal/legacy/keybindings/'
    prefs_binding = '<Control>comma'
    cmd_lst = ['gsettings', 'set', cmd_path, 'preferences', prefs_binding]
    try:
        if run_unless_missing(subprocess.run, cmd_lst, 'the GNOME Terminal preferences keybinding',
                                check=True):
            print(f'Set a keybinding for GNOME Terminal preferences.')
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem while setting the GNOME Terminal preferences keybinding.\n\t{proc_err}')


def apply_tweaks_GNOME():
    """Utility function to add desktop tweaks to GNOME"""

    # TODO: Find out if toggle-overview will be dropped(!) at some point.

    # Disable GNOME 'overlay-key' binding to Meta/Super/Win/Cmd.
    # Interferes with some Meta/Super/Win/Cmd shortcuts.
    # gsettings set org.gnome.mutter overlay-key ''
    cmd_lst = ['gsettings', 'set', 'org.gnome.mutter', 'overlay-key', '']
    if run_unless_missing(subprocess.run, cmd_lst, 'the GNOME overview Super key tweak'):
        print(f'Disabled Super key opening GNOME overview. (Use Cmd+Space instead.)')

    # On GNOME 45 and later 'toggle-overview' is disabled, so we need to differentiate versions.
    # GNOME 44 and earlier will remap Cmd+Space to Super+S to match default 'toggle-overview'.
    # GNOME 45 and later reassigned Super+S to the 'Quick Settings' panel.
    # So we need to set a new shortcut for 'toggle-overview' on GNOME 45 and later.
    pre_GNOME_45_vers = ['44', '43', '42', '41', '40', '3']

    if env_ctx.DE_MAJ_VER not in pre_GNOME_45_vers:
        # It's unset, so we define the shortcut we want to set: Shift+Ctrl+Space
        overview_binding = "['<Shift><Control>space']"
        cmd_lst = ['gsettings', 'set', 'org.gnome.shell.keybindings',
                    'toggle-overview', overview_binding]
        try:
            if run_unless_missing(subprocess.run, cmd_lst, 'the GNOME "toggle-overview" shortcut',
                                    check=True):
                print(f'Set "toggle-overview" shortcut to "{overview_binding}".')
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem while setting the "toggle-overview" shortcut.\n\t{proc_err}')

    set_gnome_terminal_prefs_keybinding()

    # Enable "Expandable folders" in Nautilus
    # dconf write /org/gnome/nautilus/list-view/use-tree-view true
    cmd_path = '/org/gnome/nautilus/list-view/use-tree-view'
    cmd_lst = ['dconf', 'write', cmd_path, 'true']
    tree_view_done = run_unless_missing(subprocess.run, cmd_lst, 'the Nautilus "Expandable folders" tweak')

    # Set default view option in Nautilus to "list-view"
    # dconf write /org/gnome/nautilus/preferences/default-folder-viewer "'list-view'"
    cmd_path = '/org/gnome/nautilus/preferences/default-folder-viewer'
    cmd_lst = ['dconf', 'write', cmd_path, "'list-view'"]
    list_view_done = run_unless_missing(subprocess.run, cmd_lst, 'the Nautilus "List view" tweak')

    if tree_view_done and list_view_done:
        print(f'Set Nautilus default to List view with "Expandable folders" enabled.')


def remove_tweaks_GNOME():
    """Utility function to remove the tweaks applied to GNOME"""
    if run_unless_missing(subprocess.run, ['gsettings', 'reset', 'org.gnome.mutter', 'overlay-key'],
                            'removing the GNOME overview Super key tweak'):
        print(f'Removed tweak to disable GNOME "overlay-key" binding to Meta/Super.')

    # gsettings reset org.gnome.desktop.wm.keybindings switch-applications
    apps_reset = run_unless_missing(subprocess.run, ['gsettings', 'reset',
                    'org.gnome.desktop.wm.keybindings', 'switch-applications'],
                    'resetting the GNOME "switch-applications" shortcut')
    # gsettings reset org.gnome.desktop.wm.keybindings switch-group
    group_reset = run_unless_missing(subprocess.run, ['gsettings', 'reset',
                    'org.gnome.desktop.wm.keybindings', 'switch-group'],
                    'resetting the GNOME "switch-group" shortcut')
    if apps_reset and group_reset:
        print(f'Removed tweak to enable more Mac-like task switching')


def install_app_switcher_kwin_script():
    """Install the 'Application Switcher' KWin script.

    Prefers the vendored copy that ships inside the Toshy repo (no network),
    and falls back to cloning the upstream branch only if the vendored copy
    is missing. The upstream 'install.sh' handles kpackagetool install/upgrade,
    enabling the script, and its own KWin reconfigure.
    """

    switcher_title      = 'KWin Application Switcher'

    print(f'Installing "Application Switcher" KWin script...')

    # Vendored copy is the default source. Synced by 'scripts/sync_vendors.sh'
    # from the 'main' branch of the repo below.
    switcher_dir_name   = 'kwin-application-switcher'
    vendored_dir_path   = os.path.join(this_file_dir, 'vendors', switcher_dir_name)
    vendored_script     = os.path.join(vendored_dir_path, 'install.sh')

    if os.path.isfile(vendored_script):
        print(f'Using vendored copy of {switcher_title}.')
        try:
            run_unless_missing(subprocess.run, ['bash', './install.sh'],
                                f'installing {switcher_title}', cwd=vendored_dir_path, check=True)
        except subprocess.CalledProcessError as proc_err:
            warn(f'Something went wrong installing {switcher_title}.\n\t{proc_err}')
        return

    # Fallback: vendored copy absent (unusual checkout). Clone from upstream.
    warn(f'Vendored copy of {switcher_title} not found. Falling back to cloning.')

    # TODO: Revert to nclarius repo if/when these changes are merged there.
    # The 'main' branch of this fork carries the merged API variations for KDE 5 and 6
    # (formerly the 'kde6_kde5_merged' branch, with the fixes from 'grouping_fix'):
    # 'https://github.com/RedBearAK/kwin-application-switcher/tree/main'
    switcher_branch     = 'main'
    switcher_repo       = 'https://github.com/RedBearAK/kwin-application-switcher.git'

    switcher_dir_path   = os.path.join(this_file_dir, switcher_dir_name)
    switcher_cloned     = False

    git_clone_cmd_lst   = ['git', 'clone', '--branch']
    branch_args_lst     = [switcher_branch, switcher_repo, switcher_dir_path]

    # git should be installed by this point? Not necessarily.
    if not shutil.which('git'):
        error(f"Unable to clone {switcher_title}. Install 'git' and try again.")
        return

    if os.path.exists(switcher_dir_path):
        try:
            shutil.rmtree(switcher_dir_path)
        except (FileNotFoundError, PermissionError, OSError) as file_err:
            warn(f'Problem removing existing switcher clone folder:\n\t{file_err}')

    try:
        subprocess.run(git_clone_cmd_lst + branch_args_lst, check=True)
        switcher_cloned = True
    except subprocess.CalledProcessError as proc_err:
        warn(f'Problem while cloning the {switcher_title} branch:\n\t{proc_err}')

    if not switcher_cloned:
        warn(f'Unable to install {switcher_title}. Clone did not succeed.')
        return

    try:
        run_unless_missing(subprocess.run, ['bash', './install.sh'],
                            f'installing {switcher_title}', cwd=switcher_dir_path, check=True)
    except subprocess.CalledProcessError as proc_err:
        warn(f'Something went wrong installing {switcher_title}.\n\t{proc_err}')


# Plasma's application launcher shortcut, and the key a tap of Meta sends. From Plasma 6.2
# on, KWin's modifier-only shortcuts are gone (kwin 'src/modifier_only_shortcuts.cpp' exists
# up to Plasma/6.1) and a tap of Meta opening the launcher is an ordinary global shortcut of
# plasmashell: 'activate application launcher', default keys Meta and Alt+F1 (seen on Plasma
# 6.6.6 and 6.8.4). There the 'kwinrc' '[ModifierOnlyShortcuts] Meta=' key does nothing.
# A key is four integers, one per chord ('scripts/plasma-shortcut-keys.sh'); Meta alone is
# Qt::Key_Meta (0x01000022 = 16777250) with no modifier bit and no further chords.
PLASMA_LAUNCHER_COMPONENT   = 'plasmashell'
PLASMA_LAUNCHER_ACTION      = 'activate application launcher'
QT_KEY_META_ALONE           = '16777250,0,0,0'


def run_plasma_shortcut_keys(mode: 'str', component: 'str', action: 'str',
                                keys_lst: 'list[str]' = None):
    """Run 'scripts/plasma-shortcut-keys.sh' (the helper the task switcher fixer uses too):
    'get', 'get-default' or 'set' the keys of a Plasma global shortcut through the shortcut
    service on D-Bus. Returns (exit status, keys, messages): keys is the list the helper
    printed (one 'a,b,c,d' text per key; for 'set', the keys read back), messages its
    standard error; (None, [], '') when the helper is missing or could not run. The
    messages are not printed here: a caller that cares reports them with its failure."""
    helper_path = os.path.join(this_file_dir, 'scripts', 'plasma-shortcut-keys.sh')
    if not os.path.isfile(helper_path):
        return None, [], ''
    cmd_lst = ['bash', helper_path, mode, component, action] + list(keys_lst or [])
    try:
        proc = subprocess.run(cmd_lst, stdout=PIPE, stderr=PIPE, universal_newlines=True,
                                timeout=120)
    except (OSError, subprocess.SubprocessError) as run_err:
        return None, [], str(run_err)
    keys_out_lst = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, keys_out_lst, proc.stderr.strip()


# Where the Meta key tweak belongs on this system, as plasma_launcher_meta_route() finds it.
LAUNCHER_ROUTE_SHORTCUT     = 'launcher-shortcut'       # Meta is a default launcher key
LAUNCHER_ROUTE_KWINRC       = 'kwinrc-key'              # it is not: older Plasma
LAUNCHER_ROUTE_UNREADABLE   = 'shortcut-unreadable'     # the shortcut could not be read


def plasma_launcher_meta_route():
    """Where a tap of Meta opening the application launcher is decided on this system.
    Returns (route, current keys of plasmashell's 'activate application launcher'):
    - LAUNCHER_ROUTE_SHORTCUT: Meta is one of that shortcut's DEFAULT keys (Plasma 6.2 and
      later); the keys are its current keys;
    - LAUNCHER_ROUTE_KWINRC: Plasma 5, without asking the service; or the defaults were read
      and hold no bare Meta (Plasma 6.0 and 6.1). KWin's '[ModifierOnlyShortcuts]' key
      decides there; the keys are empty;
    - LAUNCHER_ROUTE_UNREADABLE: the shortcut service or the helper could not be read (no
      session bus, no D-Bus tool), so either could be true; the keys are empty.

    The default keys are the test, not the current ones: after the tweak the current keys
    no longer hold Meta, and the removal must still know that Meta belongs here."""
    # Plasma 5's Meta key is KWin's modifier-only shortcut in 'kwinrc' (launcher route: 6.2+).
    if env_ctx.DE_MAJ_VER == '5':
        return LAUNCHER_ROUTE_KWINRC, []
    status, default_keys_lst, _ = run_plasma_shortcut_keys(
        'get-default', PLASMA_LAUNCHER_COMPONENT, PLASMA_LAUNCHER_ACTION)
    if status != 0:
        return LAUNCHER_ROUTE_UNREADABLE, []
    if QT_KEY_META_ALONE not in default_keys_lst:
        return LAUNCHER_ROUTE_KWINRC, []
    status, current_keys_lst, _ = run_plasma_shortcut_keys(
        'get', PLASMA_LAUNCHER_COMPONENT, PLASMA_LAUNCHER_ACTION)
    if status != 0:
        return LAUNCHER_ROUTE_UNREADABLE, []
    return LAUNCHER_ROUTE_SHORTCUT, current_keys_lst


def apply_tweaks_KDE():
    """Utility function to add desktop tweaks to KDE"""

    if env_ctx.DESKTOP_ENV == 'kde':
        KDE_ver = env_ctx.DE_MAJ_VER
    else:
        error("ERROR: Asked to apply KDE tweaks, but DE is not KDE.")
        return

    # check that major release ver from env module is rational
    if KDE_ver not in cnfg.valid_KDE_vers:
        error("ERROR: Desktop tweaks for KDE cannot be applied.")
        error(f"KDE major version invalid: '{KDE_ver}'")
        return

    if KDE_ver in ['4', '3']:
        print(f'No tweaks available for KDE {KDE_ver}. Skipping.')
        return

    kwriteconfig_cmd    = f'kwriteconfig{KDE_ver}'

    # The Meta key tweak. With Toshy, a GUI app gets Meta from the physical Ctrl key on a Mac
    # or Windows keyboard (the "Control" key of macOS), and the keymapper sends Meta combos
    # for several shortcuts. A tap of that key alone must not open the application launcher
    # the way it does by default in Plasma; Cmd+Space (Alt+Space for KRunner) opens a
    # launcher instead, as on macOS.
    #
    # Plasma 6.2 and later: Meta is a key of plasmashell's 'activate application launcher'
    # global shortcut. Remove just that key in the running shortcut service (live, and the
    # service saves it), keeping every other key the shortcut has (Alt+F1 by default).
    # Plasma 5, 6.0 and 6.1: KWin's modifier-only shortcut, cleared in 'kwinrc'.
    # Documentation on the use of Meta key in KDE:
    # https://userbase.kde.org/Plasma/Tips#Windows.2FMeta_Key
    # When the shortcut cannot be read, the 'kwinrc' key is still written (right on older
    # Plasma), and the message says that Plasma 6.2 and later may need another run.
    meta_route, launcher_keys_lst = plasma_launcher_meta_route()
    if meta_route == LAUNCHER_ROUTE_SHORTCUT:
        keys_without_meta_lst = [key for key in launcher_keys_lst if key != QT_KEY_META_ALONE]
        if keys_without_meta_lst == launcher_keys_lst:
            print('Meta key already does not open application menu. (Use Cmd+Space instead.)')
        else:
            status, _, messages = run_plasma_shortcut_keys('set', PLASMA_LAUNCHER_COMPONENT,
                                            PLASMA_LAUNCHER_ACTION, keys_without_meta_lst)
            if status == 0:
                print('Disabled Meta key opening application menu. (Use Cmd+Space instead.)')
            else:
                error(f"Could not remove the Meta key from Plasma's "
                        f"'{PLASMA_LAUNCHER_ACTION}' shortcut (helper exit status {status}).")
                if messages:
                    error(f'\t{messages}')
    else:
        kwinrc_written = run_unless_missing(subprocess.run, [kwriteconfig_cmd,
                            '--file', 'kwinrc', '--group', 'ModifierOnlyShortcuts',
                            '--key', 'Meta', ''], 'the KDE Meta key tweak', check=True)
        if meta_route == LAUNCHER_ROUTE_KWINRC:
            if kwinrc_written:
                print(f'Disabled Meta key opening application menu. (Use Cmd+Space instead.)')
        else:
            written_note = ''
            if kwinrc_written:
                written_note = ("Wrote the Meta key setting to 'kwinrc' (read by Plasma 6.1 "
                                "and earlier), but ")
            warn(f"{written_note}Plasma's '{PLASMA_LAUNCHER_ACTION}' shortcut could not be "
                    f"read (no session bus, or no D-Bus tool).")
            print('On Plasma 6.2 and later, a tap of Meta keeps opening the application '
                    'launcher until the tweaks are applied again from inside the desktop '
                    'session, by running this from the Toshy download folder:')
            print(f'    ./{this_file_name} apply-tweaks')

    # Run reconfigure command
    do_kwin_reconfigure()

    if cnfg.fancy_pants or cnfg.app_switcher:

        install_app_switcher_kwin_script()

        do_kwin_reconfigure()

        fix_task_switcher_cmd = [
            os.path.join(this_file_dir, 'scripts', 'plasma-task-switcher-fixer.sh')]
        try:
            subprocess.run(fix_task_switcher_cmd, check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem fixing the Plasma task switcher via script.\n\t{proc_err}')

        # Disable single click to open/launch files/folders:
        # kwriteconfig5 --file kdeglobals --group KDE --key SingleClick false
        SingleClick_cmd         = [ kwriteconfig_cmd,
                                    '--file', 'kdeglobals',
                                    '--group', 'KDE',
                                    '--key', 'SingleClick', 'false']
        if run_unless_missing(subprocess.run, SingleClick_cmd, 'the KDE single-click tweak',
                                check=True):
            print('Disabled single-click to open/launch files/folders')


def remove_tweaks_KDE():
    """Utility function to remove the tweaks applied to KDE"""

    if env_ctx.DESKTOP_ENV == 'kde':
        KDE_ver = env_ctx.DE_MAJ_VER
    else:
        error("ERROR: Asked to remove KDE tweaks, but DE is not KDE.")
        return

    # check that major release ver from env module is rational
    if KDE_ver not in cnfg.valid_KDE_vers:
        error("ERROR: Desktop tweaks for KDE cannot be removed.")
        error(f"KDE major version invalid: '{KDE_ver}'")
        return

    if KDE_ver in ['4', '3']:
        print('No tweaks were applied for KDE 4 or 3. Nothing to remove.')
        return

    kwriteconfig_cmd    = f'kwriteconfig{KDE_ver}'

    # Re-enable Meta key opening the application menu. Plasma 6.2 and later: put Meta back
    # among the keys of plasmashell's 'activate application launcher' shortcut, first as in
    # its defaults, keeping the other keys (see apply_tweaks_KDE). The 'kwinrc' key below is
    # deleted on every version: older Plasma reads it, and on 6.2 and later it is a leftover.
    # "Re-enabled" is printed only when the shortcut holds Meta, or on the 'kwinrc' route.
    meta_route, launcher_keys_lst = plasma_launcher_meta_route()
    meta_on_launcher = False
    if meta_route == LAUNCHER_ROUTE_SHORTCUT:
        if QT_KEY_META_ALONE in launcher_keys_lst:
            meta_on_launcher = True
        else:
            status, _, messages = run_plasma_shortcut_keys('set', PLASMA_LAUNCHER_COMPONENT,
                            PLASMA_LAUNCHER_ACTION, [QT_KEY_META_ALONE] + launcher_keys_lst)
            if status == 0:
                meta_on_launcher = True
            else:
                error(f"Could not put the Meta key back on Plasma's "
                        f"'{PLASMA_LAUNCHER_ACTION}' shortcut (helper exit status {status}).")
                if messages:
                    error(f'\t{messages}')
    meta_reset = run_unless_missing(subprocess.run, [kwriteconfig_cmd,
                    '--file', 'kwinrc',
                    '--group', 'ModifierOnlyShortcuts',
                    '--key', 'Meta', '--delete'],
                    'removing the KDE Meta key tweak', check=True)
    # Disable the "Only one window per application" task switcher option
    switcher_reset = run_unless_missing(subprocess.run, [kwriteconfig_cmd,
                    '--file', 'kwinrc',
                    '--group', 'TabBox',
                    '--key', 'ApplicationsMode', '--delete'],
                    'removing the KDE task switcher tweak', check=True)

    # Run reconfigure command
    do_kwin_reconfigure()
    if meta_on_launcher or (meta_route == LAUNCHER_ROUTE_KWINRC and meta_reset):
        print(f'Re-enabled Meta key opening application menu.')
    elif meta_route == LAUNCHER_ROUTE_UNREADABLE:
        removed_note = ''
        if meta_reset:
            removed_note = ("Removed the Meta key setting from 'kwinrc' (read by Plasma 6.1 "
                            "and earlier), but ")
        warn(f"{removed_note}Plasma's '{PLASMA_LAUNCHER_ACTION}' shortcut could not be read "
                f"(no session bus, or no D-Bus tool), so Meta was not put back on it.")
        print("On Plasma 6.2 and later, if a tap of Meta does not open the application "
                "launcher, add Meta back to 'Activate Application Launcher' in System Settings "
                "> Keyboard > Shortcuts, or run this from the Toshy download folder inside the "
                "desktop session:")
        print(f'    ./{this_file_name} remove-tweaks')
    if switcher_reset:
        print(f'Disabled "Only one window per application" task switcher option.')


def install_coding_font():
    """Utility function to take care of installing the terminal/coding font"""

    print(f'Installing terminal/coding font "FantasqueSansMNoLig Nerd Font": ', flush=True)

    # Install Fantasque Sans Mono Nerd Font
    # (variant with no ligatures, large line height, no "loop K").
    # Created from spinda no-ligatures fork by processing with Nerd Font script.
    # Original repo: https://github.com/spinda/fantasque-sans-ligatures
    font_file               = 'FantasqueSansMNoLig_Nerd_Font.zip'
    # Direct raw host avoids the github.com -> raw.githubusercontent.com redirect hop.
    font_url    = 'https://raw.githubusercontent.com/RedBearAK/FantasqueSansMNoLigNerdFont/main'
    font_link               = f'{font_url}/{font_file}'
    zip_path                = os.path.join(installer_tmp_dir(), font_file)

    print(f'  Downloading… ', end='', flush=True)

    curl_path               = shutil.which('curl')
    wget_path               = shutil.which('wget')

    if not curl_path and not wget_path:
        error("\nERROR: Neither the 'curl' nor 'wget' utils are available. Cannot download font.")
        return

    # Flags below are supported by all curl versions we care about. The newer
    # '--retry-all-errors' (curl >= 7.71) is added separately so it can be
    # dropped on older curl. '-f' makes curl fail on HTTP errors instead of
    # saving an error page that would later crash the zip extractor.
    curl_base_cmd = [
        '-fL', '--retry', '5', '--retry-delay', '2',
        '--connect-timeout', '20', '-o', zip_path, font_link,
    ]

    font_downloaded = False

    if curl_path:
        # curl exits 2 on an unrecognized command-line option, and only then.
        # Real transfer failures use other codes (22 for HTTP errors under -f,
        # 6/7/28 for resolve/connect/timeout), so an exit of 2 specifically
        # means this curl is too old for '--retry-all-errors'; retry without it.
        curl_result = subprocess.run(
            [curl_path, '--retry-all-errors', *curl_base_cmd],
            stdout=DEVNULL, stderr=DEVNULL,
        )
        if curl_result.returncode == 2:
            curl_result = subprocess.run(
                [curl_path, *curl_base_cmd],
                stdout=DEVNULL, stderr=DEVNULL,
            )
        font_downloaded = curl_result.returncode == 0

    if not font_downloaded and wget_path:
        wget_result = subprocess.run(
            [wget_path, '--tries=5', '--waitretry=2', '--timeout=20',
                '-O', zip_path, font_link],
            stdout=DEVNULL, stderr=DEVNULL,
        )
        font_downloaded = wget_result.returncode == 0

    if not font_downloaded or not os.path.isfile(zip_path):
        error("\nERROR: Failed to download the coding font. Skipping font install.")
        return

    # Validate the archive before trusting it. A truncated transfer or an
    # unexpected error page must never reach the extractor.
    if not zipfile.is_zipfile(zip_path):
        error("\nERROR: Downloaded font file is not a valid zip archive. Skipping font install.")
        return

    print(f'Unzipping… ', end='', flush=True)

    final_folder_name       = None
    fallback_folder_name    = font_file.rsplit('.', 1)[0]
    local_fonts_dir         = os.path.join(home_dir, '.local', 'share', 'fonts')
    extract_dir             = f'{local_fonts_dir}/' # extract directly to local fonts folder

    try:
        # Open the zip file and check if it has a top-level directory
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:

            # Thorough integrity check: CRC every entry before extracting.
            first_bad_entry = zip_ref.testzip()
            if first_bad_entry is not None:
                error(f"\nERROR: Font archive is corrupt (bad entry: '{first_bad_entry}'). "
                        f"Skipping font install.")
                return

            # Get the first part of each path in the zip file
            top_dirs = {name.split('/')[0] for name in zip_ref.namelist()}

            if len(top_dirs) > 1:
                # Set the final folder name to the fallback from zip file name
                final_folder_name = fallback_folder_name
                # If the zip doesn't have a consistent top-level directory,
                # adjust extract_dir and create one
                extract_dir = os.path.join(extract_dir, fallback_folder_name)
            else:
                # Get the single top directory name
                final_folder_name = list(top_dirs)[0]

            os.makedirs(extract_dir, exist_ok=True)

            # Never extract directly onto existing font files. Running apps
            # (Konsole, etc.) mmap active font files, and truncate-and-rewrite
            # of the same inode makes them read garbage or take a SIGBUS.
            # Extract into a hidden temp dir INSIDE the fonts tree (same
            # filesystem, so rename is atomic; leading dot hides partial
            # files from fontconfig), then os.replace() each file into place.
            # The old inode survives for any process still mapping it.
            tmp_extract_dir = tempfile.mkdtemp(
                dir=local_fonts_dir, prefix='.toshy_font_tmp_')

            try:
                zip_ref.extractall(tmp_extract_dir)

                for walk_root, _walk_dirs, walk_files in os.walk(tmp_extract_dir):
                    rel_dir     = os.path.relpath(walk_root, tmp_extract_dir)
                    dest_dir    = os.path.normpath(os.path.join(extract_dir, rel_dir))
                    os.makedirs(dest_dir, exist_ok=True)
                    for file_name in walk_files:
                        # os.replace() is an atomic rename on the same
                        # filesystem and raises OSError (EXDEV) rather than
                        # silently degrading to copy+delete like shutil.move().
                        os.replace(
                            os.path.join(walk_root, file_name),
                            os.path.join(dest_dir, file_name)
                        )
            finally:
                shutil.rmtree(tmp_extract_dir, ignore_errors=True)

    except zipfile.BadZipFile as zip_err:
        error(f"\nERROR: Could not read the font archive: {zip_err}. Skipping font install.")
        return

    print(f'Refreshing font cache… ', end='', flush=True)

    # Update the font cache after putting the font files in place
    # Any open applications will still need to be restarted to see a new font
    cmd_lst = ['fc-cache', '-f', '-v']
    try:
        if run_unless_missing(subprocess.run, cmd_lst, 'refreshing the font cache',
                                stdout=DEVNULL, stderr=DEVNULL):
            print(f'Done.', flush=True)
    except subprocess.CalledProcessError as proc_err:
        error(f"\nERROR: Problem while attempting to refresh font cache:\n  {proc_err}")

    final_folder_path = os.path.join(extract_dir, final_folder_name)
    print(f"Installed font into location:\n  '{final_folder_path}'")
    print(  "If font files were updated, running apps keep using the old version.\n"
            "  Restart terminals/browsers to pick up the new font files.")


def _show_cinnamon_menu_hotkey_reminder():
    """
    Show a reminder about configuring the Cinnamon menu hotkey for Cmd+Space.

    Checks the menu applet instance settings (current Spices path, legacy
    path fallback, via _cinn_overlay_instance_files) and shows manual
    instructions only if no instance is bound to Ctrl+Escape in either
    GTK spelling ('<Primary>Escape' as we write it, '<Control>Escape' as
    older manual configuration produced). Defaults to showing the
    reminder if the settings cannot be read.
    """
    needs_reminder = True  # Default to showing reminder if checks fail

    for config_file in _cinn_overlay_instance_files():
        try:
            with open(config_file, 'r', encoding='utf-8') as file_obj:
                config = json.load(file_obj)
        except (json.JSONDecodeError, OSError):
            continue

        overlay_key_value = ''
        if 'overlay-key' in config and isinstance(config['overlay-key'], dict):
            overlay_key_value = str(config['overlay-key'].get('value', ''))

        # Already configured for Toshy if any alternate is Ctrl+Escape.
        if ('<Primary>Escape' in overlay_key_value
                or '<Control>Escape' in overlay_key_value):
            needs_reminder = False
            break

    if not needs_reminder:
        return

    reminder_text = (
        "Cinnamon Menu Hotkey Setup\n"
        "\n"
        "To make Cmd+Space open the Cinnamon app menu:\n"
        "\n"
        "1. Right-click the menu icon in the panel\n"
        "2. Select 'Configure...'\n"
        "3. Go to the 'Behavior' tab\n"
        "4. Click on one of the 'Keyboard shortcut' fields\n"
        "5. Press Cmd+Space (will display as 'Ctrl+Escape')\n"
        "6. Close the configuration window\n"
        "\n"
        "You can replace either shortcut slot, or clear one first."
    )

    print()
    print('=' * 60)
    print(reminder_text)
    print('=' * 60)
    print()

    # Show a dialog too (detached, never raises): zenity, or another dialog tool where
    # zenity is missing. Without one, the terminal reminder above is enough.
    dialog_helper.show_dialog(  dialog_helper.KIND_INFO, 'Toshy Setup', reminder_text,
                                width=450, height=300)


###################################################################################################
##  TWEAKS UTILITY FUNCTIONS - END
###################################################################################################


def apply_desktop_tweaks(polo_install_offered=True):
    """
    Fix things like Meta key activating overview in GNOME or KDE Plasma
    and fix the Unicode sequences in KDE Plasma

    TODO: These tweaks should probably be done at startup of the config
            instead of (or in addition to) here in the installer.
    """

    # Window information is needed with a barebones config too, so this comes before the
    # barebones early return below. It has its own section when it has anything to say.
    if not cnfg.polo_entries_reconciled:
        polo_helper_step(install_now=False, install_offered=polo_install_offered)

    print(f'\n\n§  Applying any known desktop environment tweaks...\n{cnfg.separator}')
    skipped_count = len(skipped_tasks_lst)

    if cnfg.barebones_config or is_barebones_config_file():
        print('Not applying tweaks due to barebones config flag or file.')
        show_task_completed_msg()
        return

    if cnfg.fancy_pants:
        print(f'Fancy-Pants install invoked. Additional steps will be taken.')

    if env_ctx.DESKTOP_ENV == 'cinnamon':
        print(f'Applying Cinnamon desktop tweaks...')
        apply_tweaks_Cinnamon()
        cnfg.tweak_applied = True

    if env_ctx.DESKTOP_ENV == 'gnome':
        print(f'Applying GNOME desktop tweaks...')
        apply_tweaks_GNOME()
        cnfg.tweak_applied = True

    if env_ctx.DESKTOP_ENV == 'kde':
        print(f'Applying KDE Plasma desktop tweaks...')
        apply_tweaks_KDE()
        cnfg.tweak_applied = True

    # General (not DE specific) "fancy pants" additions:
    if cnfg.fancy_pants:
        print(f'Initiating DE-agnostic Fancy-Pants option(s)...')

        try:
            install_coding_font()
            cnfg.tweak_applied = True
        except Exception as e:
            error(f'Some problem occurred attempting to install the font: \n\t{e}')

    if not cnfg.tweak_applied:
        print(f'If nothing printed, no tweaks available for "{env_ctx.DESKTOP_ENV}" yet.')

    show_task_completed_msg(skipped_count)


def remove_desktop_tweaks():
    """Undo the relevant desktop tweaks"""

    print(f'\n\n§  Removing any applied desktop environment tweaks...\n{cnfg.separator}')
    skipped_count = len(skipped_tasks_lst)

    # Polo's trusted list entry is not a keymapper tweak, so it is removed even when the
    # barebones early return below applies. Never 'gsettings reset': that drops other entries.
    if polo_gsettings_schema_installed():
        polo_update_trusted_components(add=False)

    if cnfg.barebones_config or is_barebones_config_file():
        print('Not removing tweaks due to barebones config flag or file.')
        show_task_completed_msg()
        return

    # if GNOME, re-enable `overlay-key`
    # gsettings reset org.gnome.mutter overlay-key
    if env_ctx.DESKTOP_ENV == 'gnome':
        print(f'Removing GNOME desktop tweaks...')
        remove_tweaks_GNOME()

    if env_ctx.DESKTOP_ENV == 'kde':
        print(f'Removing KDE Plasma desktop tweaks...')
        remove_tweaks_KDE()

    if env_ctx.DESKTOP_ENV == 'cinnamon':
        print(f'Removing Cinnamon desktop tweaks...')
        remove_tweaks_Cinnamon()

    if skipped_tasks_since(skipped_count):
        print('Removed the known desktop tweaks applied by installer that could be removed.')
    else:
        print('Removed known desktop tweaks applied by installer.')
    show_task_completed_msg(skipped_count)


def remove_kwin_script_without_kpackagetool(kwin_script_name, kpackagetool_cmd, kwriteconfig_cmd):
    """Uninstall fallback when the KWin package tool is missing: remove the installed script's
    folder directly and delete its "Enabled" key from 'kwinrc'. The two commands are None
    when the KDE version could not be detected."""
    reset_task = "resetting the Toshy KWin script's key in 'kwinrc'"
    if kpackagetool_cmd is None:
        print("The KDE version could not be detected, so the KWin package tool is not known. "
                "Removing the Toshy KWin script folder directly.")
    else:
        print(f"Command {kpackagetool_cmd!a} not found. Removing the Toshy KWin script folder "
                "directly.")
    script_dir = os.path.join(home_dir, '.local', 'share', 'kwin', 'scripts', kwin_script_name)
    if os.path.isdir(script_dir):
        try:
            shutil.rmtree(script_dir)
            print(f"Removed the Toshy KWin script folder {script_dir!a}.")
        except OSError as os_err:
            error(f"Problem removing the Toshy KWin script folder {script_dir!a}: "
                    f"{os_err.strerror}")
    else:
        print(f"No Toshy KWin script folder at {script_dir!a}.")
    if kwriteconfig_cmd is None:
        print(f"Skipped {reset_task}: the KDE version could not be detected.")
        skipped_tasks_lst.append(reset_task)
        return
    cmd_lst = [kwriteconfig_cmd, '--file', 'kwinrc', '--group', 'Plugins',
                '--key', f'{kwin_script_name}Enabled', '--delete']
    try:
        if run_unless_missing(subprocess.run, cmd_lst, reset_task, check=True):
            print("Reset the Toshy KWin script's key in 'kwinrc'.")
    except subprocess.CalledProcessError as proc_err:
        error(f"Problem resetting the Toshy KWin script's key in 'kwinrc':\n\t{proc_err}")


def unload_kwin_script_by_path():
    """Have the running KWin drop the Toshy KWin script. The KWin D-Bus service loads it by its
    path, on any desktop where KWin runs the Wayland session, so removing the installed script
    does not end it: it would run on, reporting to nobody, until the next login. The names are
    the two in 'kwin-dbus-service/toshy_kwin_script_loader.py'. Runs after the service was
    stopped, which would otherwise load the script again after a restart of KWin."""
    for kwin_script_name in ('toshy-dbus-notifyactivewindow',
                                'toshy-dbus-notifyactivewindow-by-path'):
        cmd_lst = ['gdbus', 'call', '--session', '--timeout', '5', '--dest', 'org.kde.KWin',
                    '--object-path', '/Scripting',
                    '--method', 'org.kde.kwin.Scripting.unloadScript', kwin_script_name]
        try:
            if run_unless_missing(subprocess.run, cmd_lst, 'unloading the Toshy KWin script',
                                    check=True, stderr=DEVNULL, stdout=DEVNULL) is None:
                return
        except subprocess.CalledProcessError:
            print("KWin did not answer, so a running Toshy KWin script stays loaded until the "
                    "next login.")
            return
    print("Unloaded the Toshy KWin script from KWin (if it was loaded).")


def installed_or_shipped_script(installed_path, *shipped_parts):
    """Path of a script the uninstall runs: the installed copy, or, when that copy (or the
    config folder it points into) is gone, the copy shipped beside this installer. The
    scripts used this way (the two stop scripts and the three removal scripts) work from
    $HOME alone, so either copy does the same job."""
    if os.path.exists(installed_path):
        return installed_path
    return os.path.join(this_file_dir, *shipped_parts)


# The D-Bus services that 'toshy-config-start' starts in the background on systems without
# systemd ('toshy-config-stop' does not stop them). The KWin one is stopped after the KDE step.
nonsystemd_dbus_service_scripts = [
    os.path.join('cosmic-dbus-service', 'toshy_cosmic_dbus_service.py'),
    os.path.join('polo-dbus-service', 'toshy_polo_dbus_service.py'),
    os.path.join('wlroots-dbus-service', 'toshy_wlroots_dbus_service.py'),
]


def regex_literal(text):
    """Write 'text' as a POSIX extended regular expression that matches it literally, the form
    'pkill -f' reads in procps-ng and busybox: each ERE special character is escaped with a
    backslash, which POSIX defines for all of them. ']' and '}' are not special outside a
    bracket or an interval, which the escaped '[' and '{' never open, so they stay as they are."""
    return ''.join('\\' + char if char in '.[\\()*+?{|^$' else char for char in text)


def nonsystemd_dbus_service_pattern(script_path):
    """The 'pkill -f' pattern for a service started from 'script_path': the whole command line
    the launcher ('scripts/bin/toshy-*-dbus-service.sh') runs, '"${TOSHY_PYTHON}" -u <script>',
    where TOSHY_PYTHON is always '<runtime folder>/bin/python'. Anchored at the end, with the
    interpreter and '-u' before the path, so that another program with that path on its command
    line (an editor that has the script open) is not signalled."""
    return '^.*/bin/python -u ' + regex_literal(script_path) + '$'


def nonsystemd_dbus_service_paths(script_rel_path):
    """The forms in which a service script's path appears on the service's command line: as the
    launcher ('scripts/bin/toshy-*-dbus-service.sh') writes it, "${HOME}/.config/toshy/...", and
    as the Toshy folder's normalized path, when that differs (a HOME ending in a slash)."""
    forms = []
    home_env = os.environ.get('HOME', '')
    if home_env:
        forms.append(home_env + '/.config/toshy/' + script_rel_path.replace(os.sep, '/'))
    normalized = os.path.join(cnfg.toshy_dir_path, script_rel_path)
    if normalized not in forms:
        forms.append(normalized)
    return forms


def stop_nonsystemd_dbus_services():
    """Stop this user's Toshy D-Bus services started by 'toshy-config-start', each matched by
    its whole command line (nonsystemd_dbus_service_pattern(), with 'pkill -u <uid> -f', which
    procps-ng and busybox both take; run on Fedora, Debian and Alpine). Exit status 1 only means
    none was running. Without 'pkill' (Chimera's base install has none), run_unless_missing()
    reports the step as skipped, naming the services."""
    service_names = [os.path.basename(rel_path) for rel_path in nonsystemd_dbus_service_scripts]
    task = "stopping the Toshy D-Bus services " + ', '.join(f"{name!a}" for name in service_names)
    for script_rel_path in nonsystemd_dbus_service_scripts:
        stopped = False
        for script_path in nonsystemd_dbus_service_paths(script_rel_path):
            cmd_lst = ['pkill', '-u', str(os.getuid()), '-f', nonsystemd_dbus_service_pattern(script_path)]
            try:
                result = run_unless_missing(subprocess.run, cmd_lst, task, stdout=DEVNULL,
                                            stderr=PIPE, universal_newlines=True, errors='replace')
            except OSError as run_err:
                error(f"Could not run 'pkill' to stop the Toshy D-Bus services: {run_err!a}")
                return
            if result is None:
                return
            if result.returncode == 0:
                stopped = True
            elif result.returncode != 1:
                error(f"Problem stopping the D-Bus service {script_path!a} (exit status "
                        f"{result.returncode}): {result.stderr.strip()!a}")
        if stopped:
            print(f"Stopped the D-Bus service "
                    f"{os.path.join(cnfg.toshy_dir_path, script_rel_path)!a}.")


def print_cosmic_compose_backup_note():
    """At the end of the uninstall: when the installer took the Compose key off Right Ctrl in
    COSMIC (a backup of the keyboard settings exists), say that it stays off and name the first
    backup, the settings as they were before Toshy."""
    cosmic_backups = sorted(glob.glob(glob.escape(cosmic_xkb_config.user_xkb_config_path())
                                        + '.toshy-backup-*'))
    if cosmic_backups:
        print("The Compose key the installer took off Right Ctrl in COSMIC stays off. The keyboard")
        print(f"settings as they were before are kept in {message_path(cosmic_backups[0])}.")


def reload_user_manager_after_removal():
    """After the uninstall removed the Toshy unit files and autostart entries: one 'systemctl
    --user daemon-reload', so that the user manager drops the units that the autostart
    generator made from the removed entries. The remove script ('toshy-systemd-remove.sh')
    reloads too, but before the autostart entries are removed here. A failure (no user manager
    to reach, in an ssh login without one) is one line; nothing after it depends on it."""
    cmd_lst = ['systemctl', '--user', 'daemon-reload']
    try:
        result = subprocess.run(cmd_lst, stdout=DEVNULL, stderr=PIPE, universal_newlines=True,
                                errors='replace', timeout=30)
    except (OSError, subprocess.SubprocessError) as run_err:
        print(f"Could not reload the systemd user manager after removing the Toshy autostart "
                f"entries: {run_err!a}")
        return
    if result.returncode != 0:
        print(f"Could not reload the systemd user manager after removing the Toshy autostart "
                f"entries (exit status {result.returncode}): {result.stderr.strip()[:300]!a}")


def uninstall_toshy():
    print(f'\n\n§  Uninstalling Toshy...\n{cnfg.separator}')

    # confirm if user really wants to uninstall
    response = input("\nThis will completely uninstall Toshy. Are you sure? [y/N]: ")
    if response not in ['y', 'Y']:
        print(f"\nToshy uninstall cancelled.")
        safe_shutdown(0)
    else:
        print(f'\nToshy uninstall proceeding...\n')

    get_environment_info()
    skipped_count = len(skipped_tasks_lst)

    pieces_found = toshy_pieces_in_home()
    if not pieces_found:
        print("Found no Toshy commands, launchers, autostart entries, services or KWin script "
                "in this home (already uninstalled?). The steps below make sure.")

    remove_desktop_tweaks()     # also removes the Polo helper from Polo's trusted components

    uninstall_polo_window_info()    # autostart entry only; the root-owned folders come last

    # stop Toshy manual script if it is running
    # Commands and scripts below may be gone already (a second uninstall, or an install that
    # stopped early): each missing one is reported and skipped, and the rest still runs.
    toshy_cfg_stop_cmd = installed_or_shipped_script(
                                os.path.join(home_local_bin, 'toshy-config-stop'),
                                'scripts', 'bin', 'toshy-config-stop.sh')
    run_unless_missing(subprocess.run, [toshy_cfg_stop_cmd], 'stopping the Toshy config')

    if cnfg.systemctl_present and cnfg.init_system == 'systemd':
        # stop Toshy systemd services if they are running
        toshy_svcs_stop_cmd = installed_or_shipped_script(
                                    os.path.join(home_local_bin, 'toshy-services-stop'),
                                    'scripts', 'bin', 'toshy-services-stop.sh')
        run_unless_missing(subprocess.run, [toshy_svcs_stop_cmd], 'stopping the Toshy services')
        # run the systemd-remove script
        sysd_rm_cmd = installed_or_shipped_script(
            os.path.join(cnfg.toshy_dir_path, 'scripts', 'bin', 'toshy-systemd-remove.sh'),
            'scripts', 'bin', 'toshy-systemd-remove.sh')
        run_unless_missing(subprocess.run, [sysd_rm_cmd], 'removing the Toshy services')
    else:
        print(f'System does not seem to be using "systemd". Skipping removal of services.')
        # Without systemd, 'toshy-config-start' starts these with 'nohup' and nothing stops them
        stop_nonsystemd_dbus_services()

    if env_ctx.DESKTOP_ENV in ['kde', 'plasma']:
        # unload/uninstall/remove KWin script(s)
        kwin_script_name = 'toshy-dbus-notifyactivewindow'
        KDE_ver = env_ctx.DE_MAJ_VER
        kpackagetool_cmd = f'kpackagetool{KDE_ver}'
        if KDE_ver not in cnfg.valid_KDE_vers:
            # No program is named after an undetected version; the folder is still removed.
            remove_kwin_script_without_kpackagetool(kwin_script_name, None, None)
        elif shutil.which(kpackagetool_cmd):
            try:
                cmd_lst = [kpackagetool_cmd, '-t', 'KWin/Script', '-r', kwin_script_name]
                subprocess.run(cmd_lst, check=True, stderr=PIPE, universal_newlines=True,
                                errors='replace')
                print("Successfully removed the Toshy D-Bus NotifyActiveWindow KWin script.")
            except subprocess.CalledProcessError as proc_err:
                # The package tool fails for a script that is not installed (a second
                # uninstall): with no script folder that is nothing to remove.
                script_dir = os.path.join(home_dir, '.local', 'share', 'kwin', 'scripts',
                                            kwin_script_name)
                if not os.path.lexists(script_dir):
                    print("The Toshy KWin script is not installed: nothing to remove.")
                else:
                    error(f'Problem removing Toshy KWin script {kwin_script_name}:\n\t{proc_err}'
                            f'\n\t{(proc_err.stderr or "").strip()!a}')
        else:
            # Without the package tool, remove the script folder directly (as the install
            # step does when the tool fails) and reset its "Enabled" key in 'kwinrc'.
            remove_kwin_script_without_kpackagetool(kwin_script_name, kpackagetool_cmd,
                                                    f'kwriteconfig{KDE_ver}')

    # kill the KWin D-Bus service script, which also runs outside of KDE where the window manager is
    # 'kwin_wayland' (LXQt). Before the unload below: a running service can load the script again
    if env_ctx.DESKTOP_ENV in ['kde', 'plasma'] or env_ctx.WINDOW_MGR == 'kwin_wayland':
        cmd_lst = ['pkill', '-u', cnfg.user_name, '-f', 'toshy_kwin_dbus_service']
        stop_by_pkill(cmd_lst, 'the Toshy KWin D-Bus service script')

    if env_ctx.WINDOW_MGR == 'kwin_wayland':
        unload_kwin_script_by_path()

    # try to remove the KDE D-Bus service autostart file
    # autostart_dir_path  = os.path.join(home_dir, '.config', 'autostart')
    dbus_svc_dt_file    = os.path.join(autostart_dir_path, 'Toshy_KWin_DBus_Service.desktop')
    dbus_svc_rm_cmd     = ['rm', '-f', dbus_svc_dt_file]
    try:
        # do not pass as list (brackets) since it is already a list
        subprocess.run(dbus_svc_rm_cmd, check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy KWin D-Bus service autostart:\n\t{proc_err}')

    # try to remove the systemd services kickstart autostart file
    # autostart_dir_path  = os.path.join(home_dir, '.config', 'autostart')
    svcs_kick_dt_file   = os.path.join(autostart_dir_path, 'Toshy_Systemd_Service_Kickstart.desktop')
    svcs_kick_rm_cmd    = ['rm', '-f', svcs_kick_dt_file]
    try:
        # do not pass as list (brackets) since it is already a list
        subprocess.run(svcs_kick_rm_cmd, check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy systemd services kickstart autostart:\n\t{proc_err}')

    # try to remove the non-systemd config autostart file
    cfg_autostart_dt_file   = os.path.join(autostart_dir_path, 'Toshy_Config_Autostart.desktop')
    cfg_autostart_rm_cmd    = ['rm', '-f', cfg_autostart_dt_file]
    try:
        # do not pass as list (brackets) since it is already a list
        subprocess.run(cfg_autostart_rm_cmd, check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy config autostart entry:\n\t{proc_err}')

    # remove Toshy's block from antiX's desktop-session startup script
    report_desktop_session_startup(*desktop_session_startup.sync_startup_block(False, home_dir))

    # terminate the tray icon process
    stop_tray_cmd = ['pkill', '-u', cnfg.user_name, '-f', 'toshy_tray']
    stop_by_pkill(stop_tray_cmd, 'the tray icon process')

    # remove the tray icon autostart file
    old_tray_autostart_file     = os.path.join(autostart_dir_path, 'Toshy_Tray.desktop')
    tray_autostart_rm_cmd       = ['rm', '-f', old_tray_autostart_file]
    try:
        # do not pass as list (brackets) since it is already a list
        subprocess.run(tray_autostart_rm_cmd, check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy tray icon autostart:\n\t{proc_err}')

    # run the desktopapps-remove script
    apps_rm_cmd = installed_or_shipped_script(
        os.path.join(cnfg.toshy_dir_path, 'scripts', 'toshy-desktopapps-remove.sh'),
        'scripts', 'toshy-desktopapps-remove.sh')
    try:
        run_unless_missing(subprocess.run, [apps_rm_cmd], 'removing the Toshy desktop apps',
                            check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy desktop apps:\n\t{proc_err}')

    # run the bincommands-remove script
    bin_rm_cmd = installed_or_shipped_script(
        os.path.join(cnfg.toshy_dir_path, 'scripts', 'toshy-bincommands-remove.sh'),
        'scripts', 'toshy-bincommands-remove.sh')
    try:
        run_unless_missing(subprocess.run, [bin_rm_cmd], 'removing the Toshy bin commands',
                            check=True)
    except subprocess.CalledProcessError as proc_err:
        error(f'Problem removing Toshy bin commands apps:\n\t{proc_err}')

    if cnfg.systemctl_present and cnfg.init_system == 'systemd':
        reload_user_manager_after_removal()

    # Steps that need elevation come last, so a failed elevation cannot stop the steps above.
    # One elevation serves both when both answers are yes.
    polo_folders_to_remove = polo_ask_remove_helper_folders()
    if env_ctx.DISTRO_ID == 'nixos':
        # The NixOS module owns the rules file, in a read-only store path.
        print('On NixOS the Toshy "udev" rules come from the NixOS module and go away when '
                '"services.toshy" is disabled and the system is rebuilt.')
        response_rm_udev_rules = 'n'
    else:
        response_rm_udev_rules = input('Remove the Toshy "udev/uinput" rules file? [y/N]: ')
    if polo_folders_to_remove or response_rm_udev_rules.lower() == 'y':
        elevate_privileges()
    if polo_folders_to_remove:
        polo_remove_helper_folders(polo_folders_to_remove)
    if response_rm_udev_rules.lower() == 'y':
        # define the udev rules file path
        udev_rules_file = '/etc/udev/rules.d/70-toshy-keymapper-input.rules'
        # remove the 'udev' rules file
        try:
            subprocess.run([cnfg.priv_elev_cmd, 'rm', '-f', udev_rules_file], check=True)
        except subprocess.CalledProcessError as proc_err:
            error(f'Problem removing Toshy udev rules file:\n\t{proc_err}')
        # On SteamOS, also the keep list that kept the rules file across OS updates
        remove_steamos_keep_list()
        # refresh the active 'udev' rules
        reload_udev_rules()
    else:
        report_steamos_keep_list_kept()

    print_uninstall_closing(skipped_count, nothing_found=not pieces_found)


def toshy_pieces_in_home():
    """The paths in the home that the uninstall removes and that are there now: the 'toshy-*'
    commands in '~/.local/bin' (dangling links included), the Toshy autostart entries, app
    launchers, icons and systemd user units, the KWin script folder, and the antiX startup
    script when it holds the Toshy block. Not the '~/.config/toshy' folder, which the
    uninstall keeps."""
    local_share = os.path.join(home_dir, '.local', 'share')
    patterns = [os.path.join(home_local_bin, 'toshy-*'),
                os.path.join(autostart_dir_path, 'Toshy_*.desktop'),
                os.path.join(local_share, 'applications', 'Toshy_*.desktop'),
                os.path.join(local_share, 'applications', 'app.toshy.*.desktop'),
                os.path.join(local_share, 'icons', 'toshy_app_icon_*.svg'),
                os.path.join(local_share, 'icons', 'hicolor', 'scalable', 'apps',
                                'toshy_app_icon_*.svg'),
                os.path.join(home_dir, '.config', 'systemd', 'user', 'toshy-*.service'),
                os.path.join(local_share, 'kwin', 'scripts', 'toshy-dbus-notifyactivewindow')]
    found = []
    for pattern in patterns:
        found.extend(glob.glob(glob.escape(os.path.dirname(pattern)) + os.sep
                                + os.path.basename(pattern)))
    startup_path = desktop_session_startup.startup_file_path(home_dir)
    try:
        with open(startup_path, 'r', encoding='utf-8', errors='replace') as startup_file:
            if desktop_session_startup.BLOCK_BEGIN_PREFIX in startup_file.read():
                found.append(startup_path)
    except OSError:
        pass
    return found


def stop_by_pkill(cmd_lst, what: 'str'):
    """Run the 'pkill' command 'cmd_lst' that stops 'what', and say in one line how it went:
    stopped, not running (status 1), or the problem. Without 'pkill', run_unless_missing()
    reports the step as skipped."""
    try:
        result = run_unless_missing(subprocess.run, cmd_lst, f'stopping {what}')
    except OSError as run_err:
        error(f"Could not run 'pkill' to stop {what}: {run_err!a}")
        return
    if result is None:
        return
    if result.returncode == 0:
        print(f'Stopped {what}.')
    elif result.returncode == 1:
        print(f'{what[0].upper()}{what[1:]} was not running.')
    else:
        error(f'Problem stopping {what} (pkill exit status {result.returncode}).')


def print_uninstall_closing(skipped_count, nothing_found=False):
    """The closing lines of an uninstall: how it went (with the tasks skipped since
    'skipped_count'; 'nothing_found' when toshy_pieces_in_home() found nothing at the start),
    what stays, and where to report problems."""
    print()
    print()
    print(cnfg.separator)
    skipped = skipped_tasks_since(skipped_count)
    if skipped:
        print(f'Toshy uninstall finished, but skipped: {"; ".join(skipped)}.')
        print('Install the missing commands named above and run the uninstall again to '
                'finish those steps. Reboot if indicated above with ASCII banner.')
    elif nothing_found:
        print('Toshy uninstall complete: nothing of Toshy was left in this home to remove.')
    else:
        print('Toshy uninstall complete. Reboot if indicated above with ASCII banner.')
    print("The '~/.config/toshy' folder with your settings has NOT been removed.")
    print_uninstall_leftovers()
    print_cosmic_compose_backup_note()
    print('Please report any problems or leftover files/commands on the GitHub repo:')
    print('  https://github.com/RedBearAK/toshy/issues/')
    print(cnfg.separator)
    print()


def print_install_finished_lines(lb: 'str', closing: 'str'):
    """The install's closing line: 'Toshy install complete.' plus 'closing', or, when any
    task was skipped in this run for a missing command, the skipped tasks and what to do."""
    if skipped_tasks_lst:
        print(f'{lb}  Toshy install finished, but skipped: {"; ".join(skipped_tasks_lst)}.')
        print(f'{lb}  Install the missing commands named above and run the installer again '
                'to finish those steps.')
        print(f'{lb}  {closing}')
    else:
        print(f'{lb}  Toshy install complete. {closing}')


def finish_install_with_reboot_check():
    """Final part of an install that sets up both the system and the user files. Where this
    run set up the systemd services, check that Toshy works in this session; then decide
    whether the reasons recorded in this run (and a marker from an earlier one) still need a
    reboot or a new login, and show the closing message with a line for each reason, what the
    check found when it failed, and the tray icon started when no banner is due. Shared by
    "install" and "nix-install"."""

    if reboot_marker_present():
        add_reboot_reason('marker')

    # None: not checked, on a system where this run set up no systemd services. There the
    # closing is decided by the recorded reasons alone.
    check_passed, failed_text, failed_kind = None, None, None
    if systemd_services_in_use():
        print(f'\n\n§  Checking that Toshy works in this session...\n{cnfg.separator}')
        check_passed, failed_text, failed_kind = verify_toshy_in_session()
        if not check_passed and failed_kind in (check_kind_unsupported, check_kind_runtime):
            print(textwrap.fill(failed_text, width=80, break_on_hyphens=False,
                                break_long_words=False))
        elif not check_passed:
            print(textwrap.fill(f'Could not confirm that Toshy works: {failed_text}',
                                width=80, break_on_hyphens=False))

    if check_passed:
        print()     # Blank line to separate from the check's output.
        print("Verified in this session: the input devices are usable now, and the Toshy")
        print(f"config service ('{config_service_name}') is running.")
        # The device permissions are fine now: their reasons and the marker go. The re-login
        # reasons ('path', 'cinnamon') are left and shown as notes; the check says nothing
        # about them.
        if any(reason_word in marker_reboot_reasons for reason_word in cnfg.reboot_reasons):
            remove_reboot_marker()
        cnfg.reboot_reasons = [reason_word for reason_word in cnfg.reboot_reasons
                                if reason_word not in marker_reboot_reasons]
        cnfg.should_reboot  = False

    # Decided after the check above, so that working device permissions cannot cancel it.
    # Derived from the session's state, so it comes back on every run until a login starts
    # the helper.
    cnfg.polo_relogin_needed    = polo_helper_needs_relogin()
    if cnfg.polo_relogin_needed:
        add_reboot_reason('polo')

    if cnfg.should_reboot:
        # create reboot reminder temp file, in case installer is run again before a reboot
        # (only for device permissions: the other reasons are derived again on the next run)
        if any(reason_word in marker_reboot_reasons for reason_word in cnfg.reboot_reasons):
            create_reboot_marker()
        lb = cnfg.sep_char * 2      # shorter variable name for left border chars
        show_reboot_prompt()
        print_install_finished_lines(lb, 'Report issues on the GitHub repo.')
        print(f'{lb}  https://github.com/RedBearAK/toshy/issues/')
        show_reboot_reason_lines(lb)
        if check_passed is False:
            show_failed_check_line(lb, failed_text, failed_kind)
        show_revision_mismatch_line(lb)
        show_touchpad_quirk_notice(lb, remapping_works_now=False)
        show_rc_files_reminder(lb)
        show_linked_cfg_file_reminder(lb)
        print(cnfg.separator)
        print(cnfg.separator)
        print()
    else:

        # Do not (re)start the tray icon here unless user preference allows it
        if cnfg.autostart_tray_icon:
            # Try to start the tray icon immediately, if reboot is not indicated
            tray_icon_cmd = [os.path.join(home_dir, '.local', 'bin', 'toshy-tray')]
            # Try to launch the tray icon in a separate process not linked to current shell
            # Also, suppress output that might confuse the user
            subprocess.Popen(tray_icon_cmd, close_fds=True, stdout=DEVNULL, stderr=DEVNULL)

        lb = cnfg.sep_char * 2      # shorter variable name for left border chars

        print()
        print()
        print()
        print(cnfg.separator)
        print(cnfg.separator)
        if check_passed is False:
            # No reason for a reboot was recorded, so a reboot is not known to help: no banner,
            # and a warning that names what failed instead.
            print_install_finished_lines(lb, 'Report issues on the GitHub repo.')
        else:
            print_install_finished_lines(lb, 'Rebooting should not be necessary.')
            print(f'{lb}  Report issues on the GitHub repo.')
        print(f'{lb}  https://github.com/RedBearAK/toshy/issues/')
        if check_passed is False:
            show_unconfirmed_lines(lb, failed_text, failed_kind)
        show_reason_notes(lb)
        show_revision_mismatch_line(lb)
        show_touchpad_quirk_notice(lb, remapping_works_now=bool(check_passed))
        show_rc_files_reminder(lb)
        show_linked_cfg_file_reminder(lb)
        print(cnfg.separator)
        print(cnfg.separator)
        print()
        if env_ctx.SESSION_TYPE == 'wayland' and env_ctx.DESKTOP_ENV == 'kde':
            print(f'Switch to a different window ONCE to get KWin script to start working!')

    def print_gnome_extensions_alert():
        print(f'You MUST install GNOME EXTENSIONS if using Wayland+GNOME! See Toshy README.')

    if gnome_extensions_reminder_due():
        print_gnome_extensions_alert()


def run_install_sequence(cnfg: InstallerSettings):
    """Main installer function to call specific functions in proper sequence"""

    if not cnfg.prep_only:
        # Before any question, and once for the whole sequence (the prep-only run gets it
        # further down): on SteamOS this command does not apply, unless the distro is
        # overridden, which get_environment_info() applies to the ID.
        get_environment_info()
        if env_ctx.DISTRO_ID in distro_groups_map['steamos-based']:
            exit_with_steamos_guidance()

        # Before any question: this command builds a venv, and the launchers use the runtime
        # link instead whenever one exists (even a dangling one). Deliberately does not read
        # TOSHY_RUNTIME_DIR, which 'source toshy-venv' exports with the venv's path.
        link_path, link_state = runtime_link_state()
        if link_state != 'absent':
            if env_ctx.DISTRO_ID == 'nixos':
                exit_with_nixos_guidance()
            print()
            error(f"ERROR: Found a Toshy runtime {runtime_link_kind(link_path)} at "
                    f"{message_path(link_path)}.")
            error("The 'install' command sets Toshy up with a Python venv, which is not used")
            error('while it exists. Nothing was changed.')
            print()
            print(
                'To stay on the Nix runtime, run (needs sudo/doas/run0 rights):\n'
                f"\n    {this_file_word()} nix-install{given_options_text('nix-install')}\n"
                '\n'
                'Without those rights, this installs only the user files for that runtime;\n'
                'the udev rules and the "input" group membership need an admin:\n'
                f"\n    {this_file_word()} install-user-files{given_options_text('install-user-files')}\n"
                '\n'
                'To use the normal install instead, disable "services.toshy" in Home Manager\n'
                "and run 'home-manager switch', which removes a link it made there (remove a\n"
                'folder or file there, or a link it did not make, yourself),\n'
                'then run:\n'
                f"\n    {this_file_word()} install{given_options_text('install')}\n"
            )
            safe_shutdown(1)

        if config_folder_state(cnfg.toshy_dir_path)[0] not in ('absent', 'folder'):
            # As above: on NixOS the guidance for NixOS comes first.
            if env_ctx.DISTRO_ID == 'nixos':
                exit_with_nixos_guidance()
            refuse_unless_real_config_folder()

    ask_admin_capability()

    if not cnfg.prep_only:
        dot_Xmodmap_warning()

    # ask_is_distro_updated()
    #
    # Skip the "system updated?" prompt when bootstrap already handled it
    # (--skip-update-check), or on a reinstall (existing ~/.config/toshy folder).
    # A fresh install run directly from the zip still gets asked.
    if cnfg.skip_update_check:
        debug('Skipping "system updated?" prompt: handled by bootstrap (--skip-update-check).')
    elif os.path.exists(cnfg.toshy_dir_path):
        debug('Skipping "system updated?" prompt: existing Toshy config found (reinstall).')
    else:
        ask_is_distro_updated()

    if cnfg.prep_only:
        get_environment_info()

    if env_ctx.DISTRO_ID == 'nixos':
        exit_with_nixos_guidance()

    # 'prep-only' reaches this first (a normal install stopped at the top): before elevation.
    if env_ctx.DISTRO_ID in distro_groups_map['steamos-based']:
        exit_with_steamos_guidance()

    if env_ctx.DISTRO_ID not in get_supported_distro_ids_lst():
        exit_with_invalid_distro_error()

    refuse_missing_fedora_pkg_mgr()

    if not cnfg.prep_only:

        gnome_extensions_step()

        cosmic_compose_key_step()

        app_switcher_kwin_compat = env_ctx.DESKTOP_ENV == 'kde' and env_ctx.DE_MAJ_VER in ['5', '6']
        if app_switcher_kwin_compat and not cnfg.fancy_pants:
            # Need to limit this check to the versions of KDE Plasma
            # that are actually compatible with the KWin script (5/6).
            check_kde_app_switcher()

        check_polo_window_info()

    if not cnfg.unprivileged_user:
        elevate_privileges()

    if not cnfg.skip_native and not cnfg.unprivileged_user:
        # This will also be skipped if user proceeds with
        # "unprivileged_user" install sequence.
        install_distro_pkgs()

    if not cnfg.unprivileged_user:
        # These things require 'sudo/sudo-rs/doas/run0' (admin user)
        # Allow them to be skipped to support non-admin users
        # (An admin user would need to first do the "prep-only" command to support this)

        setup_uinput_module()

        install_libinput_dwt_quirk()

        install_udev_rules()
        if not cnfg.prep_only:
            # We don't need to check the user group for admin doing prep-only command.
            verify_user_groups()

    if cnfg.prep_only:
        print()
        print('########################################################################')
        print('FINISHED with prep-only tasks. Unprivileged users can now install Toshy.')
        show_touchpad_quirk_notice(cnfg.sep_char * 2, remapping_works_now=False)
        safe_shutdown(0)

    elif not cnfg.prep_only:
        preflight_keymapper_source()

        backup_toshy_config()
        install_toshy_files()

        prep_keymapper_files()
        setup_python_vir_env()
        install_pip_packages()

        # Needs the venv's pywayland and cffi. Right after it, the user's entries follow the
        # helper's status, so that a later step cannot leave them stale.
        polo_helper_step(install_now=True, install_offered=True)

        install_bin_commands()
        install_desktop_apps()

        # The KWin D-Bus service loads the shipped script by path; the installed copy is what its
        # fallback (the script setup) works with
        if env_ctx.DESKTOP_ENV in ['kde', 'plasma']:
            setup_kwin_dbus_script()

        # Some users might still have an older KWin D-Bus service desktop autostart file
        cleanup_legacy_kwin_dbus_autostart()

        setup_systemd_services()

        autostart_systemd_kickstarter()

        autostart_config_nonsystemd()

        autostart_tray_icon()
        apply_desktop_tweaks()

        # Removed the GNOME extensions checks, which happen earlier/elsewhere now.

        finish_install_with_reboot_check()

    safe_shutdown(0)


def ask_user_files_questions():
    """The desktop checks and questions that come before the user-level install steps, shared
    by "install-user-files" and "nix-install" (which asks them before elevating). Needs
    get_environment_info() to have run first."""

    gnome_extensions_step()

    cosmic_compose_key_step()

    app_switcher_kwin_compat = env_ctx.DESKTOP_ENV == 'kde' and env_ctx.DE_MAJ_VER in ['5', '6']
    if app_switcher_kwin_compat and not cnfg.fancy_pants:
        # Need to limit this check to the versions of KDE Plasma
        # that are actually compatible with the KWin script (5/6).
        check_kde_app_switcher()


def install_user_files_steps():
    """The user-level install steps shared by "install-user-files" and "nix-install": config
    folder, terminal commands, desktop entries, services, autostart and desktop tweaks. All of
    them run as the invoking user. Needs ask_user_files_questions() to have run first."""

    backup_toshy_config()
    install_toshy_files()

    install_bin_commands()
    install_desktop_apps()

    # The KWin D-Bus service loads the shipped script by path; the installed copy is what its
    # fallback (the script setup) works with
    if env_ctx.DESKTOP_ENV in ['kde', 'plasma']:
        setup_kwin_dbus_script()

    # Some users might still have an older KWin D-Bus service desktop autostart file
    cleanup_legacy_kwin_dbus_autostart()

    setup_systemd_services()

    autostart_systemd_kickstarter()

    autostart_config_nonsystemd()

    # The Polo window information helper (install_polo_window_info) is not installed here: it needs
    # root-owned files under '/usr/local'. The tweaks step still sets this user's entries for an
    # installed helper from its status.

    autostart_tray_icon()
    apply_desktop_tweaks(polo_install_offered=False)


def run_user_files_sequence(cnfg: InstallerSettings):
    """Set up only the user-level files and services for Toshy.

    Installs no native packages, creates no Python virtual environment, and
    makes no system-level changes (udev rules, groups, uinput module). Meant
    for systems where the Python runtime and system setup are managed
    externally, such as NixOS with a Nix-provided runtime linked at one of
    the places of runtime_link_places() (by default '~/.local/state/toshy/runtime').
    (Absent that link, launchers still expect the default venv location.)
    """

    # A venv inside the config folder can only have been created by the normal
    # install path, meaning the keymapper and all pip dependencies live in a
    # layer this command never updates. Shipping new user files against a stale
    # runtime is a version-coupling trap, so refuse outright.
    # NOTE: If this gate is ever relaxed, the venv MUST be stashed aside around
    # backup/install below: install_toshy_files() removes the whole config
    # folder, and backups deliberately exclude the venv. Without a stash this
    # command would delete the venv and leave nothing to recreate it.
    # The folder itself is checked first, since this gate looks inside it.
    refuse_unless_real_config_folder()
    venv_dir_path = os.path.join(cnfg.toshy_dir_path, '.venv')
    if os.path.isdir(venv_dir_path):
        print()
        error(f'ERROR: Found a Python venv inside the Toshy config folder:')
        error(f'    {venv_dir_path}')
        print()
        print(
            'This system appears to use the normal install path. The venv holds\n'
            'the keymapper and all Python dependencies, and this command would\n'
            'not update any of that, leaving new user files coupled to a stale\n'
            'runtime. Run the full install instead:\n'
            f"\n    {this_file_word()} install{given_options_text('install')}\n"
        )
        safe_shutdown(1)

    # With no venv allowed, the runtime must already be provided externally,
    # or everything this command installs (services, launchers, autostart)
    # would be inert. Mirror the launcher seam's resolution: the env var
    # first, then the state-dir link — where a link that exists in any form
    # (even dangling) counts as "configured" and must be valid.
    runtime_dir_path = os.environ.get('TOSHY_RUNTIME_DIR')
    runtime_src_desc = 'TOSHY_RUNTIME_DIR environment variable'
    if not runtime_dir_path:
        runtime_link_path, runtime_link_status = runtime_link_state()
        if runtime_link_status != 'absent':
            runtime_dir_path = runtime_link_path
            runtime_src_desc = (f'runtime {runtime_link_kind(runtime_link_path)}: '
                                f"{message_path(runtime_link_path)}")

    if not runtime_dir_path:
        print()
        error(f'ERROR: No externally managed Python runtime was found.')
        print()
        print(
            'This command installs only user-level files, and requires the\n'
            'runtime to already exist. It looked for the TOSHY_RUNTIME_DIR\n'
            'environment variable, then for a runtime link at:\n'
            '\n' + ''.join(f'    {message_path(link_path)}\n'
                            for link_path in runtime_link_places()) +
            '\n'
            'On NixOS, a missing link means the Nix flake / home-manager module\n'
            'that is responsible for creating it has not been applied, or did\n'
            'not work. Set that up first, then run this command again.\n'
            '\n'
            'On other distros, this is probably not the command you want:\n'
            f"\n    {this_file_word()} install{given_options_text('install')}\n"
        )
        safe_shutdown(1)

    runtime_python_path = os.path.join(runtime_dir_path, 'bin', 'python')
    if not os.access(runtime_python_path, os.X_OK):
        print()
        error(f'ERROR: The external runtime is configured but broken.')
        error(f'    Selected via: {runtime_src_desc}')
        error(f'    Expected interpreter at: {message_path(runtime_python_path)}')
        print()
        print(
            'This usually means a dangling symlink or a path that is not a\n'
            'Python environment. Fix the external runtime setup (on NixOS,\n'
            're-apply the flake / home-manager configuration) before\n'
            'installing the user-level files.\n'
        )
        safe_shutdown(1)

    # Before the revision gate, whose advice differs on NixOS (env_ctx.DISTRO_ID).
    get_environment_info()

    check_runtime_revision(runtime_dir_path)

    dot_Xmodmap_warning()

    # Deliberately no supported-distro gate here: nothing below involves a
    # native package manager, so unknown distro IDs (e.g. 'nixos') are fine.

    ask_user_files_questions()
    install_user_files_steps()

    input_group_warned = warn_if_missing_input_group()

    tray_restarted = False
    if not input_group_warned and cnfg.autostart_tray_icon:
        # Replace any running tray instance with the freshly installed one. The
        # tray app itself terminates a pre-existing instance on startup (via
        # ProcessManager), so launching it is the whole "restart" mechanism.
        tray_icon_cmd = [os.path.join(home_dir, '.local', 'bin', 'toshy-tray')]
        subprocess.Popen(tray_icon_cmd, close_fds=True, stdout=DEVNULL, stderr=DEVNULL)
        tray_restarted = True

    lb = cnfg.sep_char * 2      # shorter variable name for left border chars

    print()
    print(cnfg.separator)
    print(cnfg.separator)
    print(f'{lb}  Toshy user-files setup complete. Report issues on the GitHub repo.')
    print(f'{lb}  https://github.com/RedBearAK/toshy/issues/')
    print(f'{lb}  >>  REMINDER: This command did NOT set up a Python runtime, udev')
    print(f'{lb}  >>  rules, or group membership. Those are managed externally.')
    if input_group_warned:
        print(f'{lb}  >>  Once group membership and udev rules are in place, you must')
        print(f'{lb}  >>  log out and back in (or reboot) before Toshy can work.')
    if tray_restarted:
        print(f'{lb}  Tray icon has been (re)started with the updated files.')
    elif cnfg.autostart_tray_icon:
        print(f'{lb}  Tray icon will appear at the next login. (Or run "toshy-tray" now.)')
    show_revision_mismatch_line(lb)
    show_rc_files_reminder(lb)
    show_linked_cfg_file_reminder(lb)
    print(cnfg.separator)
    print(cnfg.separator)
    print()

    if env_ctx.SESSION_TYPE == 'wayland' and env_ctx.DESKTOP_ENV == 'kde':
        print(f'Switch to a different window ONCE to get KWin script to start working!')

    if gnome_extensions_reminder_due():
        print(f'You MUST install GNOME EXTENSIONS if using Wayland+GNOME! See Toshy README.')

    safe_shutdown(0)


# Options that "install", "install-user-files" and "nix-install" all take, so that advice
# naming one of these commands after another can carry them over.
SHARED_INSTALL_OPTIONS = ('--barebones-config', '--fancy-pants', '--skip-gnome-extensions',
                            '--remove-cosmic-compose-key')
# The option of the two commands that compare the runtime's revision with this folder's
# (check_runtime_revision()), carried over between those two only.
REVISION_CHECK_OPTIONS = ('--allow-revision-mismatch',)
REVISION_CHECK_COMMANDS = ('install-user-files', 'nix-install')


def given_cli_options(args):
    """The options the user gave on the command line, as (option, value or None) pairs in the
    order of the install command's options. Leaves out the options that only 'bootstrap.sh'
    passes ('--admin-capable', '--skip-update-check')."""
    given_options = []
    if getattr(args, 'override_distro', None):
        given_options.append(('--override-distro', args.override_distro))
    for dest_name, option_name in ( ('barebones_config',    '--barebones-config'),
                                    ('skip_native',         '--skip-native'),
                                    ('no_dbus_python',      '--no-dbus-python')):
        if getattr(args, dest_name, False):
            given_options.append((option_name, None))
    dev_keymapper = getattr(args, 'dev_keymapper', False)
    if dev_keymapper:
        given_options.append(('--dev-keymapper', None if dev_keymapper is True else dev_keymapper))
    if getattr(args, 'fancy_pants', False):
        given_options.append(('--fancy-pants', None))
    if getattr(args, 'skip_gnome_extensions', False):
        given_options.append(('--skip-gnome-extensions', None))
    if getattr(args, 'polo_window_info', None):
        given_options.append(('--polo-window-info', args.polo_window_info))
    if getattr(args, 'remove_cosmic_compose_key', None):
        given_options.append(('--remove-cosmic-compose-key', args.remove_cosmic_compose_key))
    if getattr(args, 'allow_revision_mismatch', False):
        given_options.append(('--allow-revision-mismatch', None))
    return given_options


def shell_word(word_text):
    """A word for a command line that the user pastes: shlex.quote() when every character is
    printable and the output streams can encode it as it is; otherwise (a newline, a TAB, an
    escape or another control character, or a byte that is not valid in the locale's
    encoding, which Python keeps as a surrogate) the $'...' quoting of its bytes, with each
    byte that is not printable ASCII written as three-digit octal \\ooo, so the word pastes
    exactly, survives a terminal, and printing it cannot raise. Octal, not \\xHH: FreeBSD sh
    lets \\x take in the hex digits that follow. bash, zsh, dash 0.5.13, busybox ash and
    FreeBSD sh read the form; dash before 0.5.13 (Debian 13 has 0.5.12) does not, and takes
    the word literally with a leading '$', so the command fails without running anything
    else."""
    for stream in (sys.stdout, sys.stderr):
        try:
            word_text.encode(getattr(stream, 'encoding', None) or 'ascii')
        except (UnicodeEncodeError, LookupError):
            break
    else:
        if word_text.isprintable():
            return shlex.quote(word_text)
    escaped_text = ''.join(chr(word_byte) if 0x20 <= word_byte < 0x7f and word_byte not in b"'\\"
                           else f'\\{word_byte:03o}' for word_byte in os.fsencode(word_text))
    return f"$'{escaped_text}'"


def this_file_word():
    """The running script's absolute path as one shell word, for command lines meant to be
    copied (the user's shell may be in another folder, for example after bootstrap). Built
    at print time by shell_word(), for the streams in use then."""
    return shell_word(this_file_path)


def given_options_text(command_name):
    """The options the user gave, as text to append to a command line in advice that names
    'command_name': all of them when it is the command that is running, else only the
    SHARED_INSTALL_OPTIONS (and the REVISION_CHECK_OPTIONS between the
    REVISION_CHECK_COMMANDS). An option with a value is one word, '--option=value', so a value
    that starts with a dash pastes as a value. Empty, or starting with a space."""
    option_words = []
    for option_name, option_value in cnfg.given_options:
        carried_over = option_name in SHARED_INSTALL_OPTIONS or (
            option_name in REVISION_CHECK_OPTIONS and command_name in REVISION_CHECK_COMMANDS)
        if command_name != cnfg.command_name and not carried_over:
            continue
        if option_value is None:
            option_words.append(option_name)
        else:
            option_words.append(f'{option_name}={option_value}')
    return ''.join(f' {shell_word(option_word)}' for option_word in option_words)


def nix_install_hint():
    """Print the advice of the "input" group warning of "install-user-files" on a distro other
    than NixOS: "nix-install" sets up the udev rules and the group, but it uses only the
    runtime link. Names it as it would run in the state found here, or says what it needs."""
    nix_install_cmd = f"{this_file_word()} nix-install{given_options_text('nix-install')}"
    link_path, link_state = runtime_link_state()
    if link_state == 'absent':
        error("With Nix on a distro other than NixOS, 'nix-install' sets them up once the")
        error("runtime link from the Home Manager module exists. No runtime link was found")
        error(f'at {runtime_link_places_text()}.')
        return
    if link_state == 'broken':
        error("With Nix on a distro other than NixOS, 'nix-install' sets them up once the")
        error(f"runtime {runtime_link_kind(link_path)} {message_path(link_path)} leads to a usable")
        error(f"{message_path(os.path.join(link_path, 'bin', 'python'))}.")
        return
    env_runtime_dir = os.environ.get('TOSHY_RUNTIME_DIR')
    if env_runtime_dir and os.path.realpath(env_runtime_dir) != os.path.realpath(link_path):
        # "nix-install" refuses while this variable leads elsewhere than the link.
        nix_install_cmd = f'env -u TOSHY_RUNTIME_DIR {nix_install_cmd}'
    error("With Nix on a distro other than NixOS, this command sets them up. Run it as")
    error('your own user; it needs sudo/doas/run0 rights for that user:')
    print(f'    {nix_install_cmd}')


def runtime_link_kind(link_path):
    """What is at a runtime link place, for messages: 'link' for a symbolic link (dangling or
    not), 'folder' for a real folder, 'file' for anything else."""
    if os.path.islink(link_path):
        return 'link'
    if os.path.isdir(link_path):
        return 'folder'
    return 'file'


def runtime_link_places():
    """The places where the launcher seam ('scripts/toshy-runtime-env.sh') looks for the Home
    Manager runtime link, in order: '$XDG_STATE_HOME/toshy/runtime' when XDG_STATE_HOME is
    set to an absolute path other than '~/.local/state', then '~/.local/state/toshy/runtime',
    where the Home Manager module writes the link. A relative or empty XDG_STATE_HOME is
    ignored, as the XDG base directory spec says."""
    default_link_path   = os.path.join(home_dir, '.local', 'state', 'toshy', 'runtime')
    state_home          = os.environ.get('XDG_STATE_HOME', '')
    if not state_home.startswith('/'):
        return [default_link_path]
    xdg_link_path       = os.path.join(state_home.rstrip('/') or '/', 'toshy', 'runtime')
    if xdg_link_path == default_link_path:
        return [default_link_path]
    return [xdg_link_path, default_link_path]


def message_path(path_text):
    """A path for a message, in single quotes. A path that the output stream cannot encode
    as it is (a byte that is not valid in the locale's encoding, which Python keeps as a
    surrogate) is shown in Python's ascii() form instead, with such characters escaped,
    so that printing it cannot raise."""
    for stream in (sys.stdout, sys.stderr):
        stream_encoding = getattr(stream, 'encoding', None) or 'ascii'
        try:
            path_text.encode(stream_encoding)
        except (UnicodeEncodeError, LookupError):
            return ascii(path_text)
    return f"'{path_text}'"


def runtime_link_places_text():
    """The places of runtime_link_places() for a message, quoted and joined with 'or'."""
    return ' or '.join(message_path(link_path) for link_path in runtime_link_places())


def runtime_link_state():
    """The Home Manager runtime link, tested as the launcher seam tests it
    ('scripts/toshy-runtime-env.sh'): the first place of runtime_link_places() where anything
    exists, even a dangling link, is the link; it is valid when '<link>/bin/python' is
    executable. Returns (link_path, state) with state 'absent', 'broken' or 'valid'; when
    absent, link_path is the first place looked at."""
    link_places = runtime_link_places()
    found_places = [link_path for link_path in link_places if os.path.lexists(link_path)]
    if not found_places:
        return link_places[0], 'absent'
    link_path = found_places[0]
    if not os.access(os.path.join(link_path, 'bin', 'python'), os.X_OK):
        return link_path, 'broken'
    return link_path, 'valid'


# A full commit hash (SHA-1 or SHA-256) as the runtime's revision file holds it, with an
# optional line end; the word the runtime build writes when its source has no commit; and a
# full commit hash as 'git rev-parse' prints it.
runtime_revision_rgx    = re.compile(rb'([0-9a-f]{40}|[0-9a-f]{64})(\r\n|\r|\n)?')
runtime_no_revision_rgx = re.compile(rb'unknown(\r\n|\r|\n)?')
git_commit_hash_rgx     = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')


def path_inside_dir(path_text, dir_path):
    """True when the resolved 'path_text' is 'dir_path' or lies inside it (both resolved)."""
    dir_real_path = os.path.realpath(dir_path)
    return os.path.commonpath([os.path.realpath(path_text), dir_real_path]) == dir_real_path


def runtime_source_revision(runtime_dir_path):
    """The Toshy revision the runtime at 'runtime_dir_path' was built from, as its revision
    file names it: ('rev', the full lowercase commit hash), or ('unknown', the reason as a
    phrase) when the runtime is not in the Nix store, has no such file (built before the file
    existed), has one that leads out of the store, is not a regular file, cannot be read, says
    'unknown' (a source without a commit: uncommitted changes or a 'path:' input), or holds
    anything else. Reads at most 101 bytes, from a regular file only."""
    if not path_inside_dir(runtime_dir_path, nix_store_dir):
        return 'unknown', (f'the runtime {message_path(runtime_dir_path)} is not in the Nix store '
                            f'{message_path(nix_store_dir)}')
    rev_path = os.path.join(runtime_dir_path, runtime_revision_relpath)
    if not os.path.lexists(rev_path):
        return 'unknown', ('the runtime records no revision (it was built from a Toshy revision '
                            'from before the runtime recorded one)')
    rev_real_path = os.path.realpath(rev_path)
    if not path_inside_dir(rev_real_path, nix_store_dir):
        return 'unknown', (f"the runtime's revision file leads out of the Nix store, to "
                            f'{message_path(rev_real_path)}')
    try:
        # O_NONBLOCK: a FIFO in its place cannot block the open; O_NOFOLLOW: the path was
        # resolved above, so a link that appears in between is refused.
        rev_fd = os.open(rev_real_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as open_err:
        return 'unknown', f"the runtime's revision file could not be opened ({open_err.strerror})"
    try:
        if not stat.S_ISREG(os.fstat(rev_fd).st_mode):
            return 'unknown', "the runtime's revision file is not a regular file"
        rev_bytes = os.read(rev_fd, 101)
    except OSError as read_err:
        return 'unknown', f"the runtime's revision file could not be read ({read_err.strerror})"
    finally:
        os.close(rev_fd)
    rev_match = runtime_revision_rgx.fullmatch(rev_bytes)
    if rev_match:
        return 'rev', rev_match.group(1).decode('ascii')
    if runtime_no_revision_rgx.fullmatch(rev_bytes):
        return 'unknown', ('the runtime was built from a source without a commit (uncommitted '
                            "changes or a 'path:' input)")
    return 'unknown', "the runtime's revision file holds no commit hash"


def tree_source_revision():
    """The commit of the Toshy folder this script runs from: ('rev', the full commit hash
    that HEAD names) when the folder is the top of a git checkout and 'git rev-parse' answers
    within tree_revision_timeout_s; ('unknown', the reason as a phrase) otherwise. A folder
    unpacked from a download (the bootstrap, a tarball) has no '.git' and records no
    revision. Uncommitted changes are not looked at."""
    tree_dir = this_file_dir
    if not os.path.lexists(os.path.join(tree_dir, '.git')):
        return 'unknown', (f'the Toshy folder {message_path(tree_dir)} is not a git checkout '
                            '(a downloaded copy records no revision)')
    git_path = shutil.which('git')
    if git_path is None:
        return 'unknown', "'git' was not found on the installer's search path"
    # Variables such as GIT_DIR in the user's shell would make git answer for another folder.
    git_env = {env_name: env_value for env_name, env_value in os.environ.items()
                if not env_name.startswith('GIT_')}
    try:
        git_result = subprocess.run([git_path, '-C', tree_dir, 'rev-parse', '--show-toplevel',
                                        'HEAD'], stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL,
                                    env=git_env, timeout=tree_revision_timeout_s)
    except subprocess.TimeoutExpired:
        return 'unknown', f"'git rev-parse' gave no answer within {tree_revision_timeout_s} s"
    except OSError as git_err:
        return 'unknown', f"'git' could not be started ({git_err.strerror})"
    if git_result.returncode != 0:
        return 'unknown', (f"'git rev-parse' found no commit in {message_path(tree_dir)} "
                            f'(exit status {git_result.returncode})')
    git_lines = os.fsdecode(git_result.stdout[:8192]).splitlines()
    if len(git_lines) != 2:
        return 'unknown', "'git rev-parse' gave an answer of an unexpected shape"
    git_top, head_rev = git_lines
    if not git_top.startswith('/') or os.path.realpath(git_top) != os.path.realpath(tree_dir):
        return 'unknown', (f'the Toshy folder {message_path(tree_dir)} is not the top of its git '
                            'checkout')
    if not git_commit_hash_rgx.fullmatch(head_rev):
        return 'unknown', "'git rev-parse' gave no full commit hash"
    return 'rev', head_rev


def check_runtime_revision(runtime_dir_path):
    """Gate of "nix-install" and "install-user-files", before anything is changed: the runtime
    runs the user files this command installs, so both must come from the same Toshy
    revision. When the runtime's revision (runtime_source_revision()) and this folder's
    (tree_source_revision()) are both known and differ, exits with both named and the
    commands that bring this folder to the runtime's revision; with
    '--allow-revision-mismatch' warns instead and keeps a line for the closing message. When
    one side is not known, says in one line why they were not compared and returns."""
    print(f"\n§  Comparing the Toshy revisions of the runtime and of this folder...\n"
            f"{cnfg.separator}")
    runtime_word, runtime_detail = runtime_source_revision(runtime_dir_path)
    tree_word, tree_detail = None, None
    if runtime_word == 'rev':
        tree_word, tree_detail = tree_source_revision()
    if runtime_word != 'rev' or tree_word != 'rev':
        why_text = runtime_detail if runtime_word != 'rev' else tree_detail
        print(textwrap.fill(f'Revisions not compared: {why_text}.', width=80,
                            break_on_hyphens=False, break_long_words=False))
        return
    runtime_rev, tree_rev = runtime_detail, tree_detail
    if runtime_rev == tree_rev:
        print(f"The runtime and this folder are both at Toshy revision '{runtime_rev[:12]}'.")
        return
    # On NixOS (where "nix-install" refuses before this gate), "install-user-files" runs
    # through the wrapper with the runtime's python, as run_nix_install_sequence() advises
    # there: a NixOS without 'python3' on PATH cannot start this script by its shebang.
    # The README section for updating the runtime differs there too.
    on_nixos = getattr(env_ctx, 'DISTRO_ID', None) == 'nixos'
    if on_nixos and cnfg.command_name == 'install-user-files':
        command_text = (
            f"bash {shell_word(os.path.join(this_file_dir, 'nix', 'install-user-files.sh'))}"
            f"{given_options_text('install-user-files')}")
    else:
        command_text = (f'{this_file_word()} {cnfg.command_name}'
                        f'{given_options_text(cnfg.command_name)}')
    update_section_name = 'Upgrading' if on_nixos else 'Updating or switching branch'
    readme_path = os.path.join(this_file_dir, 'nix', 'README.md')
    runtime_real_path = os.path.realpath(runtime_dir_path)
    if cnfg.allow_revision_mismatch:
        warn(f"WARNING: The runtime is at Toshy revision '{runtime_rev[:12]}', this folder at "
                f"'{tree_rev[:12]}'.")
        warn("Going on, as '--allow-revision-mismatch' asks: the runtime will run user files "
                "of another revision.")
        cnfg.revision_mismatch_note = (f"Runtime revision '{runtime_rev[:12]}', user files of "
                                        f"revision '{tree_rev[:12]}' (allowed by option).")
        return
    print()
    error('ERROR: The Toshy runtime and this Toshy folder come from different revisions.')
    error('Nothing was changed.')
    print()
    print(
        f"    Runtime:      '{runtime_rev[:12]}', {message_path(runtime_dir_path)}\n"
        f"                  (leads to {message_path(runtime_real_path)})\n"
        f"    This folder:  '{tree_rev[:12]}', {message_path(this_file_dir)}\n"
        '\n'
        'The runtime runs the user files this command installs, so both must come from\n'
        "the same revision. To bring this folder to the runtime's revision and install\n"
        'from it, run these commands (each runs only when the one before it succeeded):\n'
        f'\n    cd {shell_word(this_file_dir)} &&'
        '\n    git fetch origin &&'
        f'\n    git checkout --detach {runtime_rev} &&'
        f'\n    {command_text}\n'
        '\n'
        'If git refuses the checkout because of local changes in this folder, commit or\n'
        "stash them ('git stash') and run the commands again.\n"
        '\n'
        'To move the runtime to another revision instead (an update, or a switch of\n'
        f'branch), follow the section "{update_section_name}" of:\n'
        f'\n    {message_path(readme_path)}\n'
        '\n'
        'To install from this folder anyway (for development), add the option\n'
        "'--allow-revision-mismatch'.\n"
    )
    safe_shutdown(1)


def show_revision_mismatch_line(lb):
    """The closing message's line for a revision mismatch that '--allow-revision-mismatch'
    let through (check_runtime_revision()); nothing otherwise."""
    mismatch_note = getattr(cnfg, 'revision_mismatch_note', None)
    if isinstance(mismatch_note, str) and mismatch_note:
        print(f'{lb}  >>  {mismatch_note}')


def free_sibling_path(path):
    """Return 'path' if nothing exists there yet, otherwise the first of 'path-2',
    'path-3' and so on that does not exist."""
    candidate = path
    counter = 2
    while os.path.lexists(candidate):
        candidate = f'{path}-{counter}'
        counter += 1
    return candidate


def config_folder_state(folder_path):
    """What is at the place of the Toshy config folder: ('absent', None) when nothing is
    there, ('folder', None) for a real folder, ('link', target) for a symbolic link of any
    kind (to a folder, to a file, or dangling), with the target as the link holds it, and
    ('other', None) for anything else (a plain file, a device, a socket)."""
    if os.path.islink(folder_path):
        try:
            return 'link', os.readlink(folder_path)
        except OSError:
            return 'link', None
    if not os.path.lexists(folder_path):
        return 'absent', None
    if os.path.isdir(folder_path):
        return 'folder', None
    return 'other', None


def refuse_unless_real_config_folder():
    """Gate of "install", "install-user-files" and "nix-install", run before anything is
    changed: the install removes the config folder and copies a new one in its place
    (install_toshy_files()), which cannot work through a symbolic link or over a file. Exits
    with a message when something other than a real folder is at that place; returns when
    there is a real folder or nothing."""
    folder_path = cnfg.toshy_dir_path
    folder_state, link_target = config_folder_state(folder_path)
    if folder_state in ('absent', 'folder'):
        return
    print()
    if folder_state == 'link':
        if link_target is None:
            error(f'ERROR: The Toshy config folder {message_path(folder_path)} is a symbolic link.')
        elif os.path.exists(folder_path):
            error(f'ERROR: The Toshy config folder {message_path(folder_path)} is a symbolic link')
            error(f'to {message_path(link_target)}.')
        else:
            error(f'ERROR: The Toshy config folder {message_path(folder_path)} is a symbolic link')
            error(f'to {message_path(link_target)}, which does not exist.')
    else:
        error(f'ERROR: {message_path(folder_path)}, the place of the Toshy config folder,')
        error('is not a folder.')
    error('Nothing was changed.')
    print()
    if folder_state == 'link':
        remedy_text = ('Put a real folder in place of the link (a copy of the folder it leads\n'
                        'to keeps your settings), then run this command again.')
    else:
        remedy_text = 'Move it away, then run this command again.'
    print(
        'The installer replaces this folder on every install (after a backup), so it\n'
        'cannot install through a link or over a file.\n'
        '\n' + remedy_text + '\n'
        '\n'
        'With a dotfiles manager (Home Manager, stow, chezmoi), keep your own files\n'
        'outside this folder, or link single files into it instead of the whole folder.\n'
    )
    safe_shutdown(1)


def run_nix_install_sequence(cnfg: InstallerSettings):
    """Install Toshy with Nix on a distro other than NixOS, in one run: the system steps of
    "install" (uinput module, libinput quirk, udev rules, "input" group membership), then the
    user files as "install-user-files" installs them, then the closing of "install". Uses
    only the runtime link from the Home Manager module. Installs no native packages and
    creates no venv.

    The gates below run in a fixed order before the admin question and elevation. Each one
    prints only its own message, and a run that stops at one has changed nothing."""

    get_environment_info()

    # Deliberately no supported-distro gate: nothing here uses a native package manager.

    if env_ctx.DISTRO_ID == 'nixos':
        print()
        error('ERROR: "nix-install" is for Nix on a distro other than NixOS. Nothing was changed.')
        print()
        print(
            'On NixOS, the system layer (udev rules, groups, uinput module) comes\n'
            'from the NixOS module in this repo ("nix/nixos-module.nix"), and the\n'
            'runtime from the Home Manager module. Once both are applied, set up\n'
            'the user-level files with:\n'
            f"\n    bash {shell_word(os.path.join(this_file_dir, 'nix', 'install-user-files.sh'))}"
            f"{given_options_text('install-user-files')}\n"
            '\nSee "nix/README.md" for the full setup.\n'
        )
        safe_shutdown(1)

    link_path, link_state = runtime_link_state()

    env_runtime_dir = os.environ.get('TOSHY_RUNTIME_DIR')
    if env_runtime_dir and os.path.realpath(env_runtime_dir) != os.path.realpath(link_path):
        print()
        error(f"ERROR: TOSHY_RUNTIME_DIR is set in this shell to {message_path(env_runtime_dir)}.")
        if link_state == 'absent':
            error(f'This command uses only the runtime link at {runtime_link_places_text()}.')
        else:
            error(f"This command uses only the runtime {runtime_link_kind(link_path)} "
                    f"{message_path(link_path)}.")
        error('Nothing was changed.')
        print()
        print(
            "(Toshy's launchers and 'source toshy-venv' export this variable.)\n"
            'Run this command without it:\n'
            f"\n    env -u TOSHY_RUNTIME_DIR {this_file_word()} nix-install{given_options_text('nix-install')}\n"
        )
        safe_shutdown(1)

    if link_state == 'absent':
        print()
        error(f'ERROR: No Toshy runtime link at {runtime_link_places_text()}.')
        error('Nothing was changed.')
        print()
        print(
            'Enable "services.toshy" in your Home Manager configuration (see\n'
            '"nix/README.md"), then run:\n'
            '\n    home-manager switch'
            f"\n    {this_file_word()} nix-install{given_options_text('nix-install')}\n"
        )
        safe_shutdown(1)

    if link_state == 'broken':
        print()
        error(f"ERROR: The runtime {runtime_link_kind(link_path)} {message_path(link_path)} "
                "has no usable")
        error(f"{message_path(os.path.join(link_path, 'bin', 'python'))}. Nothing was changed.")
        print()
        print(
            'Apply your Home Manager configuration again, then run this command again:\n'
            '\n    home-manager switch'
            f"\n    {this_file_word()} nix-install{given_options_text('nix-install')}\n"
        )
        safe_shutdown(1)

    # Before the venv gate, which looks inside the folder.
    refuse_unless_real_config_folder()

    venv_dir_path = os.path.join(cnfg.toshy_dir_path, '.venv')
    if os.path.isdir(venv_dir_path):
        venv_moved_path = free_sibling_path(
                            os.path.join(os.path.dirname(cnfg.toshy_dir_path), 'toshy-venv-old'))
        print()
        error(f"ERROR: Found a Python venv in the Toshy config folder: '{venv_dir_path}'")
        print()
        print(
            'Installing the user files replaces this folder and does not carry the venv\n'
            'over. Nothing was changed. Move the venv out of the config folder, then run\n'
            'this command again:\n'
            f'\n    mv {shlex.quote(venv_dir_path)} {shlex.quote(venv_moved_path)}'
            f"\n    {this_file_word()} nix-install{given_options_text('nix-install')}\n"
        )
        safe_shutdown(1)

    check_runtime_revision(link_path)

    dot_Xmodmap_warning()

    ask_user_files_questions()
    ask_barebones_question_early()

    ask_admin_capability()
    elevate_privileges()

    setup_uinput_module()
    install_libinput_dwt_quirk()
    install_udev_rules()
    verify_user_groups()
    install_steamos_keep_list()

    install_user_files_steps()

    finish_install_with_reboot_check()

    safe_shutdown(0)


def main():
    """Deal with CLI arguments given to installer script"""
    parser = argparse.ArgumentParser(
        description='Toshy Installer - commands are mutually exclusive',
        epilog=f'Check install options with "./{this_file_name} install --help"',
        allow_abbrev=False
    )

    parser.add_argument(
        '--version',
        action='version',
        version=f'%(prog)s version: {__version__}',
        help='Show the version of the installer and exit'
    )

    subparsers = parser.add_subparsers(dest='command', help='Available commands')


    subparser_install           = subparsers.add_parser(
        'install',
        help='Install Toshy (see options to modify install actions)'
    )

    subparser_install.add_argument(
        '--override-distro',
        type=str,
        help=f'Override auto-detection of distro. See "list-distros" command.'
    )
    subparser_install.add_argument(
        '--barebones-config',
        action='store_true',
        help='Install with mostly empty/blank keymapper config file.'
    )
    subparser_install.add_argument(
        '--skip-native',
        action='store_true',
        help='Skip the install of native packages (for debugging installer).'
    )
    subparser_install.add_argument(
        '--no-dbus-python',
        action='store_true',
        help='Avoid installing "dbus-python" pip package (breaks some stuff).'
    )
    subparser_install.add_argument(
        '--dev-keymapper',
        nargs='?',          # Makes the argument optional
        const=True,         # Value if flag is present but no branch specified
        default=False,
        metavar='REF',
        help='Install the development branch of the keymapper. '
                'Optionally specify a branch, tag, or commit SHA.'
    )
    subparser_install.add_argument(
        '--fancy-pants',
        action='store_true',
        help='See README for more info on this option.'
    )
    subparser_install.add_argument(
        '--skip-gnome-extensions',
        action='store_true',
        help='Do not ask GNOME Shell to install or enable the GNOME Shell extensions Toshy uses.'
    )
    subparser_install.add_argument(
        '--remove-cosmic-compose-key',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # pre-answers the COSMIC Compose key question (unattended installs)
    )
    subparser_install.add_argument(
        '--skip-update-check',
        action='store_true',
        help=argparse.SUPPRESS,     # internal handshake from bootstrap.sh (hidden)
    )

    subparser_install.add_argument(
        '--admin-capable',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # internal latch, passed by bootstrap.sh
    )

    subparser_install.add_argument(
        '--polo-window-info',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # pre-answers the Polo helper question (unattended installs)
    )

    revision_mismatch_help      = (
        'Install even when the runtime (from its "share/toshy/source-revision" file) and this '
        'folder (its git HEAD) are at different Toshy revisions. For development; the '
        'mismatch is shown as a warning and in the closing message.'
    )

    subparser_user_files        = subparsers.add_parser(
        'install-user-files',
        help='Install only user-level files/services (runtime/system managed externally)'
    )

    subparser_user_files.add_argument(
        '--barebones-config',
        action='store_true',
        help='Install with mostly empty/blank keymapper config file.'
    )
    subparser_user_files.add_argument(
        '--fancy-pants',
        action='store_true',
        help='See README for more info on this option.'
    )
    subparser_user_files.add_argument(
        '--skip-gnome-extensions',
        action='store_true',
        help='Do not ask GNOME Shell to install or enable the GNOME Shell extensions Toshy uses.'
    )
    subparser_user_files.add_argument(
        '--remove-cosmic-compose-key',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # pre-answers the COSMIC Compose key question (unattended installs)
    )
    subparser_user_files.add_argument(
        '--allow-revision-mismatch',
        action='store_true',
        help=revision_mismatch_help
    )

    nix_install_desc            = (
        'For Nix on a distro other than NixOS: needs the runtime link from the Toshy '
        'Home Manager module. Sets up the system layer (udev rules, uinput, libinput quirk, '
        'input group) '
        'and the user files in one run. No native packages, no venv. '
        '(NixOS: use the NixOS module and install-user-files.)'
    )
    subparser_nix_install       = subparsers.add_parser(
        'nix-install',
        help=nix_install_desc,
        description=nix_install_desc
    )

    subparser_nix_install.add_argument(
        '--barebones-config',
        action='store_true',
        help='Install with mostly empty/blank keymapper config file.'
    )
    subparser_nix_install.add_argument(
        '--fancy-pants',
        action='store_true',
        help='See README for more info on this option.'
    )
    subparser_nix_install.add_argument(
        '--skip-gnome-extensions',
        action='store_true',
        help='Do not ask GNOME Shell to install or enable the GNOME Shell extensions Toshy uses.'
    )
    subparser_nix_install.add_argument(
        '--remove-cosmic-compose-key',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # pre-answers the COSMIC Compose key question (unattended installs)
    )
    subparser_nix_install.add_argument(
        '--allow-revision-mismatch',
        action='store_true',
        help=revision_mismatch_help
    )

    subparser_list_distros      = subparsers.add_parser(
        'list-distros',
        help='Display list of distros to use with "--override-distro"'
    )

    subparser_show_env          = subparsers.add_parser(
        'show-env',
        help='Show the environment the installer detects, and exit'
    )


    subparser_apply_tweaks      = subparsers.add_parser(
        'apply-tweaks',
        help='Apply desktop environment tweaks only, no install '
                '(also adds an installed Polo helper to Polo\'s trusted components)'
    )

    subparser_apply_tweaks.add_argument(
        '--fancy-pants',
        action='store_true',
        help='See README for more info on this option.'
    )

    subparser_remove_tweaks     = subparsers.add_parser(
        'remove-tweaks',
        help='Remove desktop environment tweaks only, no install '
                '(also removes the Polo helper from Polo\'s trusted components)'
    )

    subparser_install_font      = subparsers.add_parser(
        'install-font',
        help='Install Fantasque Sans Mono coding/terminal font'
    )

    subparser_prep_only         = subparsers.add_parser(
        'prep-only',
        help='Do only prep steps that require admin privileges, no install'
    )

    subparser_prep_only.add_argument(
        '--admin-capable',
        choices=['yes', 'no'],
        help=argparse.SUPPRESS      # internal latch, passed by bootstrap.sh
    )

    subparser_uninstall         = subparsers.add_parser(
        'uninstall',
        help='Uninstall Toshy'
    )


    args = parser.parse_args()

    cnfg.command_name   = args.command
    cnfg.given_options  = given_cli_options(args)

    # show help output if no command given
    if args.command is None:
        parser.print_help()
        safe_shutdown(0)

    elif args.command == 'prep-only':
        cnfg.prep_only = True
        if args.admin_capable:
            cnfg.admin_capable_answer = 'y' if args.admin_capable == 'yes' else 'n'

        run_install_sequence(cnfg)
        safe_shutdown(0)    # redundant, but that's OK

    elif args.command == 'install':
        if args.override_distro:
            cnfg.override_distro = args.override_distro

        if args.barebones_config:
            cnfg.barebones_config = True

        if args.skip_native:
            cnfg.skip_native = True

        if args.admin_capable:
            cnfg.admin_capable_answer = 'y' if args.admin_capable == 'yes' else 'n'

        if args.polo_window_info:
            cnfg.polo_window_info_wanted = args.polo_window_info == 'yes'

        if args.skip_update_check:
            cnfg.skip_update_check = True

        if args.no_dbus_python:
            cnfg.no_dbus_python = True

        if args.dev_keymapper:
            cnfg.use_dev_keymapper = True
            if isinstance(args.dev_keymapper, str):
                cnfg.keymapper_cust_branch = args.dev_keymapper

        if args.fancy_pants:
            cnfg.fancy_pants = True

        if args.skip_gnome_extensions:
            cnfg.skip_gnome_exts = True

        if args.remove_cosmic_compose_key:
            cnfg.cosmic_compose_removal_wanted = args.remove_cosmic_compose_key == 'yes'
        run_install_sequence(cnfg)
        safe_shutdown(0)    # redundant, but that's OK

    elif args.command == 'install-user-files':
        if args.barebones_config:
            cnfg.barebones_config = True

        if args.fancy_pants:
            cnfg.fancy_pants = True

        if args.skip_gnome_extensions:
            cnfg.skip_gnome_exts = True

        if args.remove_cosmic_compose_key:
            cnfg.cosmic_compose_removal_wanted = args.remove_cosmic_compose_key == 'yes'

        if args.allow_revision_mismatch:
            cnfg.allow_revision_mismatch = True

        run_user_files_sequence(cnfg)
        safe_shutdown(0)    # redundant, but that's OK

    elif args.command == 'nix-install':
        cnfg.nix_install = True

        if args.barebones_config:
            cnfg.barebones_config = True

        if args.fancy_pants:
            cnfg.fancy_pants = True

        if args.skip_gnome_extensions:
            cnfg.skip_gnome_exts = True

        if args.remove_cosmic_compose_key:
            cnfg.cosmic_compose_removal_wanted = args.remove_cosmic_compose_key == 'yes'

        if args.allow_revision_mismatch:
            cnfg.allow_revision_mismatch = True

        run_nix_install_sequence(cnfg)
        safe_shutdown(0)    # redundant, but that's OK

    elif args.command == 'list-distros':
        print(
            f'Index of distro IDs known to the Toshy installer:\n'
            f'\n(These can be tried with the "--override-distro" flag on unknown variants.)\n'
            f'\n{get_supported_distro_ids_idx()}\n'
            f'\n Total supported package managers:      {get_supported_pkg_managers_cnt()}'
            f'\n Total supported basic distro types:    {get_supported_distro_types_cnt()}'
            f'\n Total supported popular distro IDs:    {get_supported_distro_ids_cnt()} *'
            f'\n'
            f'\n * Number of supported variants of base distros is higher than IDs.'
            f'\n   Many variants still use the same distro ID as their base distro.'
            f'\n'
            f'\n ^ Distro uses its own dedicated install path.'
            f'\n   See distro-specific docs (e.g. "nix/README.md" for NixOS).'
        )
        safe_shutdown(0)

    elif args.command == 'show-env':
        get_environment_info()
        safe_shutdown(0)

    elif args.command == 'apply-tweaks':
        if args.fancy_pants:
            cnfg.fancy_pants = True
        get_environment_info()
        apply_desktop_tweaks()
        if cnfg.should_reboot:
            lb = cnfg.sep_char * 2      # shorter variable name for left border chars
            show_reboot_prompt()
            print(f'{lb}  Tweaks application complete. Report issues on the GitHub repo.')
            print(f'{lb}  https://github.com/RedBearAK/toshy/issues/')
            show_reboot_reason_lines(lb)
            print(cnfg.separator)
            print(cnfg.separator)
            print()
        safe_shutdown(0)

    elif args.command == 'remove-tweaks':
        get_environment_info()
        remove_desktop_tweaks()
        safe_shutdown(0)

    elif args.command == 'install-font':
        print(f'\n§  Installing coding/terminal font...\n{cnfg.separator}')
        skipped_count = len(skipped_tasks_lst)
        install_coding_font()
        show_task_completed_msg(skipped_count)
        safe_shutdown(0)

    elif args.command == 'uninstall':
        uninstall_toshy()
        safe_shutdown(0)


if __name__ == '__main__':

    print()   # blank line in terminal to start things off

    # create the configuration settings class instance
    cnfg                        = InstallerSettings()

    # create the native package installer class instance
    native_pkg_installer        = NativePackageInstaller()

    # main() will parse the CLI arguments and dispatch the install sequence if appropriate
    main()

# End of file #
