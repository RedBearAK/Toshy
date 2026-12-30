#!/usr/bin/env python3
__version__ = '20261229'

import os
import re
import time
import shutil
import subprocess

from toshy_common import logger
from toshy_common.logger import *
from toshy_common.exit_statuses import UNSUPPORTED_SESSION_EXIT_STATUS



logger.VERBOSE = True
logger.FLUSH = True


# Where the process list is read from. A module attribute so that tests can point it at a fake tree.
PROC_ROOT = '/proc'

# The words detection stores when it found nothing: NONE_DETECTED for any value left empty
# (get_env_info()), WM_UNIDENTIFIED_BY_LOGIC when no window manager process was found
# (_get_window_manager()). WINDOW_MGR_PLACEHOLDERS holds every value of WINDOW_MGR that is
# not the name of a window manager; window_mgr_identified() tells the two apart.
NONE_DETECTED               = 'none_detected'
WM_UNIDENTIFIED_BY_LOGIC    = 'wm_unidentified_by_logic'
WINDOW_MGR_PLACEHOLDERS     = frozenset((NONE_DETECTED, WM_UNIDENTIFIED_BY_LOGIC))


def window_mgr_identified(window_mgr) -> "bool":
    """True when 'window_mgr' names a window manager that detection found: a string that is
    not empty and not one of WINDOW_MGR_PLACEHOLDERS once stripped and lower-cased. Anything
    else (None, a non-string, an empty or blank string, a placeholder) is False."""
    if not isinstance(window_mgr, str):
        return False
    wm_name = window_mgr.strip().casefold()
    return bool(wm_name) and wm_name not in WINDOW_MGR_PLACEHOLDERS


# The desktop and window manager names detection gives in a gamescope session ("Game Mode" on
# SteamOS and other handheld systems), whose session launcher names the desktop 'gamescope'.
GAMESCOPE_NAME              = 'gamescope'
# The status a config exits with in a gamescope session: not one of its own but the keymapper's
# "unsupported session", the only status a config's exit keeps (any other becomes 1 with a
# traceback). The config service unit lists it in 'RestartPreventExitStatus', so systemd does
# not restart the service. The name stays because config files import it from here.
GAMESCOPE_REFUSAL_STATUS    = UNSUPPORTED_SESSION_EXIT_STATUS


def is_gamescope_env(desktop_env, window_mgr) -> "bool":
    """True when the desktop or the window manager a config is about to use is 'gamescope'
    (stripped, any capitals): a session Toshy does not remap in, whatever its session type.
    Anything that is not a string counts as another name."""
    return any(isinstance(name, str) and name.strip().casefold() == GAMESCOPE_NAME
               for name in (desktop_env, window_mgr))


def unidentified_env_parts(session_type, window_mgr, check_window_mgr=True) -> "list[str]":
    """The parts of the environment a config is about to give the keymapper ('environ_api')
    that were not identified, as words for a message: [] for an x11 session, where the
    keymapper needs no window manager; otherwise 'session type' when it is not 'wayland', and
    'window manager' when 'check_window_mgr' and window_mgr_identified() is False. The
    session type is compared the way the keymapper reads it: lower-cased, not stripped, and a
    value that is not a string is no session type."""
    session_word = session_type.casefold() if isinstance(session_type, str) else ''
    if session_word == 'x11':
        return []
    unidentified_parts = []
    if session_word != 'wayland':
        unidentified_parts.append('session type')
    if check_window_mgr and not window_mgr_identified(window_mgr):
        unidentified_parts.append('window manager')
    return unidentified_parts

# The problem with the process list that was logged last ('' while it can be read), so that a
# process asking many times logs each problem once, and again only after it went away.
_proc_problem_logged = ''


def _note_proc_problem(problem):
    """Log 'problem' (empty: none) when it differs from the one logged last."""
    global _proc_problem_logged
    if problem and problem != _proc_problem_logged:
        error(f"ENV: {problem}.")
        error("ENV: Process detection is degraded: every process counts as not running, so "
                "window manager detection may be unreliable.")
    _proc_problem_logged = problem


def own_processes(proc_root=None):
    """Return '(pid folder, name)' for each live process of this user, read from 'proc_root'
    ('/proc' by default), or None when that folder cannot be listed or does not show this
    process. "This user's" means the effective uid of the process (as 'pgrep -u' matches)
    equals this process's real uid, so another user's compositor or a display manager's greeter
    cannot decide this user's environment. With '/proc' mounted 'hidepid', the listing holds
    only the processes this user may inspect: other users' processes and also this user's own
    non-dumpable ones are left out (seen with 'hidepid=2' in a container), while this process
    always sees itself, so the check for its own pid still passes. Zombies (state Z or X) and
    processes that end or cannot be read during the scan are left out. The name is the
    kernel's 'comm' (at most 15 characters), decoded leniently: a process can give itself any
    bytes as a name."""
    proc_root   = PROC_ROOT if proc_root is None else proc_root
    try:
        pid_names = [name for name in os.listdir(proc_root) if name.isdigit()]
    except OSError as list_err:
        _note_proc_problem(f"Cannot list the processes in {proc_root!a} "
                            f"({list_err.strerror or type(list_err).__name__})")
        return None
    if str(os.getpid()) not in pid_names:
        _note_proc_problem(f"{proc_root!a} does not show this process (pid {os.getpid()})")
        return None
    _note_proc_problem('')
    my_uid      = os.getuid()
    found       = []
    for pid_name in pid_names:
        pid_dir = os.path.join(proc_root, pid_name)
        try:
            with open(os.path.join(pid_dir, 'status'), 'rb') as status_file:
                status_lines = status_file.read().split(b'\n')
            with open(os.path.join(pid_dir, 'comm'), 'rb') as comm_file:
                comm_bytes = comm_file.read()
        except OSError:     # ended (FileNotFoundError, ProcessLookupError) or PermissionError
            continue
        fields = {}
        for line in status_lines:
            key, sep, value = line.partition(b':')
            if sep:
                fields[key.strip()] = value.split()
        try:
            effective_uid = int(fields[b'Uid'][1])
        except (KeyError, IndexError, ValueError):
            continue
        if effective_uid != my_uid or fields.get(b'State', [b''])[:1] in ([b'Z'], [b'X']):
            continue
        name = comm_bytes.decode('utf-8', errors='replace')
        found.append((pid_dir, name[:-1] if name.endswith('\n') else name))
    return found


class OwnProcessSnapshot:
    """This user's live processes (see own_processes()) as listed at one moment, to answer
    several names from one listing. Command lines are read only when a name longer than the
    kernel keeps is asked for, and at most once per process. A snapshot is meant for one
    detection run and is dropped after it, so a later run sees the processes of its time."""

    def __init__(self, processes):
        self.processes  = processes
        self.cmdlines   = {}

    @classmethod
    def take(cls, proc_root=None):
        """A new snapshot, or None when the process list cannot be read (logged)."""
        processes = own_processes(proc_root)
        return None if processes is None else cls(processes)

    def has_name(self, names, ignore_case):
        """True when a process has one of 'names' as its whole name, like 'pgrep -x' (with
        'ignore_case', 'pgrep -x -i'), but compared as literal text."""
        if ignore_case:
            wanted = set(name.casefold() for name in names)
            return any(proc_name.casefold() in wanted for _, proc_name in self.processes)
        wanted = set(names)
        return any(proc_name in wanted for _, proc_name in self.processes)

    def cmdline_text(self, pid_dir):
        """The process's arguments joined by spaces (as 'pgrep -f' sees them), '' when the
        command line is empty or cannot be read; read once per process."""
        if pid_dir not in self.cmdlines:
            try:
                with open(os.path.join(pid_dir, 'cmdline'), 'rb') as cmdline_file:
                    cmdline_bytes = cmdline_file.read()
            except OSError:
                cmdline_bytes = b''
            args = [arg.decode('utf-8', errors='replace') for arg in cmdline_bytes.split(b'\0')]
            self.cmdlines[pid_dir] = ' '.join(args[:-1] if args and args[-1] == '' else args)
        return self.cmdlines[pid_dir]

    def has_program(self, program_name):
        """True when a process has 'program_name' as a whole path component at the end of a
        command line argument (the program path), as 'pgrep -f "(/|^)NAME($| )"' would, but as
        literal text. For names longer than the 15 characters the kernel keeps as a name."""
        return bool(self.pids_with_program(program_name))

    def pids_with_program(self, program_name):
        """The ids of the processes that has_program() means, as a set of strings."""
        program_rgx = re.compile(r'(?:/|^)' + re.escape(program_name) + r'(?:\Z| )')
        return {os.path.basename(pid_dir) for pid_dir, _ in self.processes
                if program_rgx.search(self.cmdline_text(pid_dir))}


def own_process_named(names, ignore_case, proc_root=None):
    """OwnProcessSnapshot.has_name() on a new snapshot; None when the list cannot be read."""
    snapshot = OwnProcessSnapshot.take(proc_root)
    return None if snapshot is None else snapshot.has_name(names, ignore_case)


def own_process_with_program(program_name, proc_root=None):
    """OwnProcessSnapshot.has_program() on a new snapshot; None when the list cannot be read."""
    snapshot = OwnProcessSnapshot.take(proc_root)
    return None if snapshot is None else snapshot.has_program(program_name)


def own_pids_with_program(program_name, proc_root=None):
    """OwnProcessSnapshot.pids_with_program() on a new snapshot; empty when the list cannot be
    read."""
    snapshot = OwnProcessSnapshot.take(proc_root)
    return set() if snapshot is None else snapshot.pids_with_program(program_name)


def open_paths(pid, proc_root=None):
    """The paths of what process 'pid' of this user has open, as a set; empty when that cannot be
    read."""
    fd_dir = os.path.join(PROC_ROOT if proc_root is None else proc_root, pid, 'fd')
    paths = set()
    try:
        for fd_name in os.listdir(fd_dir):
            try:
                paths.add(os.readlink(os.path.join(fd_dir, fd_name)))
            except OSError:     # closed since the listing
                continue
    except OSError:
        pass
    return paths


def _matches_whole_name(name_rgx, text):
    """True when the regex 'name_rgx' matches a whole name in 'text', or a whole part
    of one between separators, ignoring case. Digits may follow the name, letters may not."""
    return re.search(r'(?<![a-z0-9])(?:' + name_rgx + r')(?![a-z])', text, re.I) is not None


# Distro IDs that get the version 'arch_btw' when the release files give no version.
# Keep in step with distro_groups_map['arch-based'] in 'setup_toshy.py': when an ID is
# added there, add it here too ('tests/test_arch_distro_lists_in_step.py' checks this).
ARCH_DISTRO_IDS = [
    'arch',
    'archarm',
    'arcolinux',
    'artix',
    'cachyos',
    'endeavouros',
    'garuda',
    'manjaro',
    'omarchy',
]

# Debian derivatives that keep Debian's own '/etc/os-release' ('ID=debian') and name themselves
# only in '/etc/lsb-release'. Keys are 'DISTRIB_ID' values (case ignored), values the distro ID
# that replaces 'debian'. Only 'debian' is ever replaced, so an 'lsb-release' with one of these
# names on any other distro changes nothing. Seen on antiX 26.1 and MX Linux 25.3.
DEBIAN_LSB_DISTRIB_IDS = {
    'antix':    'antix',
    'mx':       'mxlinux',
}



#############################  ENVIRONMENT  ##############################
###                                                                    ###
###                                                                    ###
###      ███████ ███    ██ ██    ██ ██ ██████   ██████  ███    ██      ###
###      ██      ████   ██ ██    ██ ██ ██   ██ ██    ██ ████   ██      ###
###      █████   ██ ██  ██ ██    ██ ██ ██████  ██    ██ ██ ██  ██      ###
###      ██      ██  ██ ██  ██  ██  ██ ██   ██ ██    ██ ██  ██ ██      ###
###      ███████ ██   ████   ████   ██ ██   ██  ██████  ██   ████      ###
###                                                                    ###
###                                                                    ###
##########################################################################
# Set up some useful environment variables


class EnvironmentInfo:
    def __init__(self):
        self.DISTRO_NAME                    = None
        self.DISTRO_ID                      = None
        self.DISTRO_VER                     = None
        self.VARIANT_ID                     = None
        self.SESSION_TYPE                   = None
        self.DESKTOP_ENV                    = None
        self.DE_MAJ_VER                     = None
        self.WINDOW_MGR                     = None
        # self.WDW_MGR_VER                    = None        # Just in case we need it later

        # Split parts version information
        self.distro_mjr_ver                 = None
        self.distro_mnr_ver                 = None
        # self.de_major_ver                   = None        # Just in case we need it later
        # self.de_minor_ver                   = None        # Just in case we need it later

        self.env_info_dct: "dict[str, str]"   = {}
        # One snapshot of this user's processes for the length of a get_env_info() call
        self._snapshot_in_use               = False
        self._process_snapshot              = None
        self.release_files: "dict[str, str]"  = self.read_release_files()

    def get_env_info(self):
        """Primary method to get complete environment info"""

        # Call methods to harvest environment info and populate the instance variables.
        # As of 2026-03-11 there are eight different bits of primary info to generate.
        # Every process check in this call answers from one listing of this user's processes,
        # taken at the first check and dropped at the end, so the next call lists them anew.
        self._snapshot_in_use = True
        try:
            self._get_distro_name()
            self._get_distro_id()
            self._get_distro_version()
            self._get_variant_id()
            self._get_session_type()
            self._get_desktop_environment()
            self._get_desktop_env_version()
            # Last, because its search starts from the desktop environment, although the output
            # shows the window manager beside the session type.
            self._get_window_manager()
            # self.get_window_manager_version()             # Just in case we need it later
        finally:
            self._snapshot_in_use = False
            self._process_snapshot = None

        # Every value leaves detection as a non-empty, stripped, lower-case string, so
        # consumers can compare it with lower-case words. This runs after all the steps
        # above, so each of them still sees the values as they were first stored.
        for attr_name in (  'DISTRO_NAME', 'DISTRO_ID', 'DISTRO_VER', 'VARIANT_ID',
                            'SESSION_TYPE', 'DESKTOP_ENV', 'DE_MAJ_VER', 'WINDOW_MGR',
                            'distro_mjr_ver', 'distro_mnr_ver'):
            attr_value = getattr(self, attr_name)
            attr_value = attr_value.strip().casefold() if isinstance(attr_value, str) else ''
            if not attr_value:
                attr_value = 'no_mnr_ver' if attr_name == 'distro_mnr_ver' else NONE_DETECTED
            setattr(self, attr_name, attr_value)

        # Collect all info into a dictionary
        self.env_info_dct = {
            'DISTRO_NAME':      self.DISTRO_NAME,
            'DISTRO_ID':        self.DISTRO_ID,
            'DISTRO_VER':       self.DISTRO_VER,
            'VARIANT_ID':       self.VARIANT_ID,
            'SESSION_TYPE':     self.SESSION_TYPE,
            'DESKTOP_ENV':      self.DESKTOP_ENV,
            'DE_MAJ_VER':       self.DE_MAJ_VER,
            'WINDOW_MGR':       self.WINDOW_MGR,
            # 'WDW_MGR_VER':      self.WDW_MGR_VER,         # Just in case we need it later
        }

        # Add split parts version info
        self.env_info_dct.update({
            'distro_mjr_ver':   self.distro_mjr_ver,
            'distro_mnr_ver':   self.distro_mnr_ver,
            # 'de_major_ver':     self.de_major_ver,        # Just in case we need it later
            # 'de_minor_ver':     self.de_minor_ver,        # Just in case we need it later
        })

        return self.env_info_dct

    def read_release_files(self) -> "dict[str, str]":
        paths = [
            '/etc/os-release', '/etc/lsb-release', '/etc/arch-release'
        ]
        contents = {}
        for path in paths:
            if os.path.isfile(path):
                with open(path, 'r', encoding='UTF-8') as file:
                    contents[path] = file.read().splitlines()
        return contents

    def _own_process_snapshot(self):
        """The process snapshot of the running get_env_info() call (taken at its first process
        check), or a new one when no such call runs. None when the list cannot be read."""
        if not self._snapshot_in_use:
            return OwnProcessSnapshot.take()
        if self._process_snapshot is None:
            self._process_snapshot = OwnProcessSnapshot.take() or False     # False: unreadable
        return self._process_snapshot or None

    def is_process_running(self, process_name):
        """
        Utility function to check if a process of this user with a specific name is running.
        Processes of other users (another user's session, a display manager's greeter) do not
        count. Names of up to 15 characters are compared with the kernel's process name, whole
        and ignoring case; longer names, which the kernel cuts to 15 characters, are looked for
        as the program at the end of a path in the command line.

        On NixOS, binaries are wrapped (e.g., gnome-shell → .gnome-shell-wrapped),
        and process names are truncated to 15 chars by the kernel (.gnome-shell-wr).
        This function handles both standard and NixOS wrapped process names using
        exact matching to avoid false positives.

        During a get_env_info() call every check answers from the one listing that call takes
        (see OwnProcessSnapshot); a check outside it lists the processes itself.

        When the process list cannot be read (see own_processes(), which logs why), the answer
        is unknown and is reported as False ("not running").
        """
        KERNEL_COMM_LEN = 15  # Linux kernel TASK_COMM_LEN is 16, but includes null terminator

        def _get_nixos_wrapped_name(name):
            """
            Generate the NixOS-wrapped process name as it would appear in the kernel's
            process table (truncated to 15 characters).

            NixOS uses wrapProgram which creates: .{basename}-wrapped
            The kernel then truncates to TASK_COMM_LEN (15 chars).

            Args:
                process_name: Original process name (e.g., 'gnome-shell')

            Returns:
                The wrapped name truncated to 15 chars (e.g., '.gnome-shell-wr')
            """
            wrapped = f'.{name}-wrapped'
            return wrapped[:KERNEL_COMM_LEN]

        if len(process_name) <= KERNEL_COMM_LEN:
            names = [process_name]
            # On NixOS, also the wrapped binary's name
            if self.DISTRO_ID == 'nixos':
                names.append(_get_nixos_wrapped_name(process_name))
            snapshot = self._own_process_snapshot()
            return snapshot is not None and snapshot.has_name(names, ignore_case=True)

        # For long names (>15 chars), look at the command line
        snapshot = self._own_process_snapshot()
        return snapshot is not None and snapshot.has_program(process_name)

    def _safe_cmd_output(self, command_list, context="command"):
        """Run a command and return decoded stripped output, or None on failure.
        Catches missing commands and process errors with a calm log message."""
        cmd_name = command_list[0] if command_list else "<empty>"
        try:
            output = subprocess.check_output(command_list)
            return output.decode().strip()
        except FileNotFoundError as file_err:
            error(f"Command '{cmd_name}' not found while checking {context}:\n\t{file_err}")
            return None
        except subprocess.CalledProcessError as proc_err:
            error(f"Error obtaining {context}: {proc_err}")
            return None

####################################################################################################
##                                                                                                ##
##     ██████  ██ ███████ ████████ ██████   ██████      ███    ██  █████  ███    ███ ███████      ##
##     ██   ██ ██ ██         ██    ██   ██ ██    ██     ████   ██ ██   ██ ████  ████ ██           ##
##     ██   ██ ██ ███████    ██    ██████  ██    ██     ██ ██  ██ ███████ ██ ████ ██ █████        ##
##     ██   ██ ██      ██    ██    ██   ██ ██    ██     ██  ██ ██ ██   ██ ██  ██  ██ ██           ##
##     ██████  ██ ███████    ██    ██   ██  ██████      ██   ████ ██   ██ ██      ██ ███████      ##
##                                                                                                ##
####################################################################################################

# Distro name is not that useful for installing, since installer decisions are usually
# based on the distro ID, a more standardized label for the distro like "fedora".
# But this may be useful for some distro variants that require some special behavior
# from the config but don't adequately identify themselves in the "ID=" field any
# differently from the base distro. Example: NebiOS 10.2, still shows "ubuntu" as
# its ID, but shows "10.2" as the distro version, which makes no sense. 

    def _get_distro_name(self):
        """Get the distro display name from os-release NAME= field.
        Stored casefolded for easy comparison and use in config file.
        Available before _get_distro_id() for distro ID correction."""

        if self.release_files.get('/etc/os-release'):
            for line in self.release_files['/etc/os-release']:
                if line.startswith('NAME='):
                    self.DISTRO_NAME = line.split('=')[1].strip().strip('"')
                    break

        if not self.DISTRO_NAME and self.release_files.get('/etc/lsb-release'):
            for line in self.release_files['/etc/lsb-release']:
                if line.startswith('DISTRIB_ID='):
                    self.DISTRO_NAME = line.split('=')[1].strip().strip('"')
                    break

        if not self.DISTRO_NAME:
            self.DISTRO_NAME = 'none_detected'

        if isinstance(self.DISTRO_NAME, str):
            self.DISTRO_NAME = self.DISTRO_NAME.casefold()

####################################################################################################
##                                                                                                ##
##                ██████  ██ ███████ ████████ ██████   ██████      ██ ██████                      ##
##                ██   ██ ██ ██         ██    ██   ██ ██    ██     ██ ██   ██                     ##
##                ██   ██ ██ ███████    ██    ██████  ██    ██     ██ ██   ██                     ##
##                ██   ██ ██      ██    ██    ██   ██ ██    ██     ██ ██   ██                     ##
##                ██████  ██ ███████    ██    ██   ██  ██████      ██ ██████                      ##
##                                                                                                ##
####################################################################################################

    def _get_distro_id(self):
        """logic to set self.DISTRO_ID"""
        _distro_id          = ""

        if _distro_id == "" and self.release_files.get('/etc/os-release'):
            for prefix in ['ID=', 'NAME=', 'PRETTY_NAME=']:
                for line in self.release_files['/etc/os-release']:
                    if line.startswith(prefix):
                        _distro_id = line.split('=')[1].strip().strip('"')
                        break
                if _distro_id != "":
                    break

        if _distro_id == "" and self.release_files.get('/etc/lsb-release'):
            for prefix in ['DISTRIB_ID=', 'DISTRIB_DESCRIPTION=']:
                for line in self.release_files['/etc/lsb-release']:
                    if line.startswith(prefix):
                        _distro_id = line.split('=')[1].strip().strip('"')
                        break
                if _distro_id != "":
                    break

        if _distro_id == "" and self.release_files.get('/etc/arch-release'):
            _distro_id = 'arch'

        distro_names = {            # simplify distro names to an ID, if necessary
            'Debian.*':             'debian',
            # 'elementary':           'eos',
            'Fedora.*':             'fedora',
            'LMDE.*':               'lmde',
            'Manjaro':              'manjaro',
            'KDE.*Neon':            'neon',
            'Linux.*Mint':          'mint',
            'NebiOS':               'nebios',
            'openSUSE.*Tumbleweed': 'opensuse-tumbleweed',
            'Peppermint.*':         'peppermint',
            'Pop!_OS':              'pop',
            'Red.*Hat.*':           'rhel',
            'Rocky.*':              'rocky',
            'Ubuntu':               'ubuntu',
            'Ultramarine.*Linux':   'ultramarine',
            'Zorin.*':              'zorin',
        }

        # if the regex string from dict key is in the distro name name retrieved, 
        # replace with corresponding simplified dict value for simpler matching
        for k, v in distro_names.items():
            # debug(f'{k = :<10} {v = :<10}')
            if re.search(k, _distro_id, re.I):
                self.DISTRO_ID = v
                break

        # If distro name not found in list, just show original name
        if not self.DISTRO_ID:
            self.DISTRO_ID = _distro_id

        # filter distro name to lower case if string (not `None`)
        if isinstance(self.DISTRO_ID, str):
            self.DISTRO_ID = self.DISTRO_ID.casefold()

        # Correct DISTRO_ID when os-release ID= is too generic.
        # Some derivatives (e.g., NebiOS) use 'ubuntu' as their ID
        # but have a distinct NAME= that better identifies the distro.
        # Add more 'elif' branches as needed to catch other distros.
        if self.DISTRO_ID == 'ubuntu' and 'nebios' in self.DISTRO_NAME:
            debug(f"DISTRO_ID is '{self.DISTRO_ID}' but DISTRO_NAME "
                    f"contains 'nebios'. Overriding DISTRO_ID to 'nebios'.")
            self.DISTRO_ID = 'nebios'

        # antiX and MX Linux ship Debian's os-release unchanged; 'DISTRIB_ID' in
        # '/etc/lsb-release' is the only file that names them.
        elif self.DISTRO_ID == 'debian':
            lsb_distrib_id = self._lsb_release_value('DISTRIB_ID').casefold()
            if lsb_distrib_id in DEBIAN_LSB_DISTRIB_IDS:
                debug(f"DISTRO_ID is 'debian' but '/etc/lsb-release' has DISTRIB_ID "
                        f"'{lsb_distrib_id}'. Overriding DISTRO_ID to "
                        f"'{DEBIAN_LSB_DISTRIB_IDS[lsb_distrib_id]}'.")
                self.DISTRO_ID = DEBIAN_LSB_DISTRIB_IDS[lsb_distrib_id]

    def _lsb_release_value(self, key):
        """The value of the first 'key=' line in '/etc/lsb-release', without the quotes and
        spaces around it, or '' when there is none."""
        for line in self.release_files.get('/etc/lsb-release') or []:
            name, equals_sign, value = line.strip().partition('=')
            if equals_sign and name.strip() == key:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                    value = value[1:-1]
                return value.strip()
        return ''

####################################################################################################
##                                                                                                ##
##           ██████  ██ ███████ ████████ ██████   ██████      ██    ██ ███████ ██████             ##
##           ██   ██ ██ ██         ██    ██   ██ ██    ██     ██    ██ ██      ██   ██            ##
##           ██   ██ ██ ███████    ██    ██████  ██    ██     ██    ██ █████   ██████             ##
##           ██   ██ ██      ██    ██    ██   ██ ██    ██      ██  ██  ██      ██   ██            ##
##           ██████  ██ ███████    ██    ██   ██  ██████        ████   ███████ ██   ██            ##
##                                                                                                ##
####################################################################################################

    def _get_distro_version(self):
        """logic to set self.DISTRO_VER"""

        if self.release_files.get('/etc/os-release'):
            for line in self.release_files['/etc/os-release']:
                line: str
                if line.startswith('VERSION_ID='):
                    self.DISTRO_VER = line.split('=')[1].strip().strip('"')
                    break
        elif self.release_files.get('/etc/lsb-release'):
            for line in self.release_files['/etc/lsb-release']:
                line: str
                if line.startswith('DISTRIB_RELEASE='):
                    self.DISTRO_VER = line.split('=')[1].strip().strip('"')
                    break

        if not self.DISTRO_VER:
            if self.DISTRO_ID in ARCH_DISTRO_IDS:
                self.DISTRO_VER = 'arch_btw'
            else:
                self.DISTRO_VER = 'none_detected'

        # Parse out major and minor distro version (DISTRO_VER is never empty here)
        distro_ver_parts        = self.DISTRO_VER.split('.')
        self.distro_mjr_ver     = distro_ver_parts[0]
        self.distro_mnr_ver     = distro_ver_parts[1] if len(distro_ver_parts) > 1 else 'no_mnr_ver'


####################################################################################################
##                                                                                                ##
##             ██    ██  █████  ██████  ██  █████  ███    ██ ████████     ██ ██████               ##
##             ██    ██ ██   ██ ██   ██ ██ ██   ██ ████   ██    ██        ██ ██   ██              ##
##             ██    ██ ███████ ██████  ██ ███████ ██ ██  ██    ██        ██ ██   ██              ##
##              ██  ██  ██   ██ ██   ██ ██ ██   ██ ██  ██ ██    ██        ██ ██   ██              ##
##               ████   ██   ██ ██   ██ ██ ██   ██ ██   ████    ██        ██ ██████               ##
##                                                                                                ##
####################################################################################################

    def _get_variant_id(self):
        """logic to set self.VARIANT_ID, if variant info available"""

        if self.release_files.get('/etc/os-release'):
            for line in self.release_files['/etc/os-release']:
                line: str
                if line.startswith('VARIANT_ID='):
                    self.VARIANT_ID = line.split('=')[1].strip().strip('"')
                    break
        elif self.release_files.get('/etc/lsb-release'):
            for line in self.release_files['/etc/lsb-release']:
                line: str
                if line.startswith('DISTRIB_DESCRIPTION='):
                    self.VARIANT_ID = line.split('=')[1].strip().strip('"')
                    break

####################################################################################################
##                                                                                                ##
##  ███████ ███████ ███████ ███████ ██  ██████  ███    ██     ████████ ██    ██ ██████  ███████   ##
##  ██      ██      ██      ██      ██ ██    ██ ████   ██        ██     ██  ██  ██   ██ ██        ##
##  ███████ █████   ███████ ███████ ██ ██    ██ ██ ██  ██        ██      ████   ██████  █████     ##
##       ██ ██           ██      ██ ██ ██    ██ ██  ██ ██        ██       ██    ██      ██        ##
##  ███████ ███████ ███████ ███████ ██  ██████  ██   ████        ██       ██    ██      ███████   ##
##                                                                                                ##
####################################################################################################

    def _get_session_type(self):
        """logic to set self.SESSION_TYPE"""
        valid_session_types = ['x11', 'wayland']
        # Strip and lower-case first, so a value like 'Wayland' is accepted as it is
        self.SESSION_TYPE   = (os.environ.get("XDG_SESSION_TYPE") or '').strip().casefold() or None

        if not self.SESSION_TYPE:  # Why isn't XDG_SESSION_TYPE set? This shouldn't happen.
            error(f'ENV: XDG_SESSION_TYPE should really be set. Not a graphical environment?')

        if self.SESSION_TYPE not in valid_session_types or self.SESSION_TYPE == 'tty':
            # This is seen sometimes in situations like starting a window manager
            # or desktop environment session from a TTY, without using a login
            # manager like GDM or SDDM. This is not good. Treat as error. 
            if self.SESSION_TYPE:
                error(f"ENV: XDG_SESSION_TYPE is '{self.SESSION_TYPE}', not 'x11' or 'wayland'. Why?")

            # We need to check in some other way whether we are in Wayland or X11
            # Usually for Wayland there will be: WAYLAND_DISPLAY=wayland-[number]
            wayland_display = os.environ.get('WAYLAND_DISPLAY')
            if wayland_display and wayland_display.startswith('wayland'):
                self.SESSION_TYPE = 'wayland'

            # If the Wayland display variable was not set or not 'wayland*', 
            # then check for the usual X11 display variable.
            elif os.environ.get('DISPLAY'):
                self.SESSION_TYPE = 'x11'

        if self.SESSION_TYPE not in valid_session_types:
            # Deal with archaic distros like antiX that fail to set XDG_SESSION_TYPE
            time.sleep(3)

            # Match the 'ps ax' lines here, not with 'ps ax | grep -c' minus one for grep:
            # grep is in the listing only if it started before 'ps' read the process
            # table, so the count could be 0, and 0 - 1 = -1 counted as found.
            try:
                ps_output = subprocess.check_output(['ps', 'ax']).decode(errors='replace')
            except (FileNotFoundError, subprocess.CalledProcessError) as ps_err:
                error(f"ENV: Could not list processes with 'ps ax': {ps_err}")
                ps_output = ''
            ps_lines_lst = ps_output.casefold().splitlines()

            if any('xorg' in line for line in ps_lines_lst):
                self.SESSION_TYPE = 'x11'

            if any('wayland' in line for line in ps_lines_lst):
                self.SESSION_TYPE = 'wayland'

        if isinstance(self.SESSION_TYPE, str):
            self.SESSION_TYPE = self.SESSION_TYPE.strip().casefold()

        # Report what was found, or 'none_detected', instead of stopping here.
        # Toshy can only work in X11 or Wayland sessions, so say so loudly.
        if not self.SESSION_TYPE:
            error(f'\n\nENV: Detecting session type failed, nothing found. '
                    f'Toshy needs an X11 or Wayland session.\n')
            self.SESSION_TYPE = 'none_detected'
        elif self.SESSION_TYPE not in valid_session_types:
            error(f"\n\nENV: Unknown session type: '{self.SESSION_TYPE}'. "
                    f"Toshy needs an X11 or Wayland session.\n")

####################################################################################################
##                                                                                                ##
##    ██████  ███████ ███████ ██   ██ ████████  ██████  ██████      ███████ ███    ██ ██    ██    ##
##    ██   ██ ██      ██      ██  ██     ██    ██    ██ ██   ██     ██      ████   ██ ██    ██    ##
##    ██   ██ █████   ███████ █████      ██    ██    ██ ██████      █████   ██ ██  ██ ██    ██    ##
##    ██   ██ ██           ██ ██  ██     ██    ██    ██ ██          ██      ██  ██ ██  ██  ██     ##
##    ██████  ███████ ███████ ██   ██    ██     ██████  ██          ███████ ██   ████   ████      ##
##                                                                                                ##
####################################################################################################

    def _get_desktop_environment(self):
        """logic to set self.DESKTOP_ENV and self.DE_MAJ_VER"""
        _desktop_env        = ""

        _desktop_env = (
            os.environ.get("XDG_CURRENT_DESKTOP") or
            os.environ.get("XDG_SESSION_DESKTOP") or
            os.environ.get("DESKTOP_SESSION")
        )

        # If it's a colon-separated list in XDG_CURRENT_DESKTOP,
        # the first entry is the primary desktop environment
        if _desktop_env and ':' in _desktop_env:
            _desktop_env = _desktop_env.split(':')[0]

        # Check for Qtile if the environment variables were not set/empty
        if not _desktop_env and self.is_qtile_running():
            _desktop_env = 'qtile'

        if not _desktop_env:
            _desktop_env = None
            error("ERR: DE not found in XDG_SESSION_DESKTOP, XDG_CURRENT_DESKTOP or DESKTOP_SESSION.")
            error("ERR: Config file may not be able to adapt automatically to Desktop Environment.")

        # This check is what handles Unity; the table below has no row for it. It comes
        # before the table so Unity wins over another key in the same string ('gnome-unity',
        # or 'ubuntu-unity', which would otherwise match 'Ubuntu'). It uses the same
        # whole-name rule as the table ('Unity7' and 'unity-2d' match, 'Community' does not).
        if _desktop_env and _matches_whole_name('Unity', _desktop_env):
            self.DESKTOP_ENV = 'unity'

        # Produce a simplified desktop environment name
        desktop_env_names = {
            'AnduinOS':                 'gnome',
            'Budgie':                   'budgie',
            'Cinnamon':                 'cinnamon',
            'COSMIC':                   'cosmic',
            'Cutefish':                 'cutefish',
            'cwc':                      'cwc',
            'DDE':                      'dde',
            'Deepin':                   'deepin',
            'default':                  'trinity',      # strange thing encountered on Q4OS
            'driftwm':                  'driftwm',
            'Enlightenment':            'enlightenment',
            'gamescope':                'gamescope',    # Game Mode session (SteamOS and others)
            'GNOME':                    'gnome',
            'Hyprland':                 'hyprland',
            'i3':                       'i3',
            'i3wm':                     'i3',
            'IceWM':                    'icewm',
            'KDE':                      'kde',
            'LXDE':                     'lxde',
            'LXQt':                     'lxqt',
            'mango':                    'mango',
            'MATE':                     'mate',
            'Miracle-WM':               'miracle-wm',
            'Miriway':                  'miriway',
            'NebiDE':                   'nebide',   # NebiOS Wayfire-based DE
            'Niri':                     'niri',
            'Pantheon':                 'pantheon',
            'Phosh':                    'phosh',    # mobile shell on the 'phoc' compositor
            'Pinnacle':                 'pinnacle',
            'Plasma':                   'kde',
            'plasmawayland':            'kde',      # DESKTOP_SESSION for Plasma 5 Wayland
            'plasmax11':                'kde',      # DESKTOP_SESSION for Plasma 6 X11
            'pop':                      'pop',      # System76 changed DE name on 22.04 LTS to 'pop'?
            'Qtile':                    'qtile',
            'qtilewaylan':              'qtile',    # actual value in real life (typo in Qtile code?)
            'qtilewayland':             'qtile',    # might appear if they fix the typo
            'qtilex11':                 'qtile',
            'scroll':                   'scroll',
            'somewm':                   'somewm',
            'Sway':                     'sway',
            'SwayWM':                   'sway',
            'Treeland':                 'dde',      # DDE's own Wayland compositor
            'Trinity':                  'trinity',
            'UKUI':                     'ukui',     # Ubuntu Kylin desktop shell
            'Ubuntu':                   'gnome',    # "Ubuntu" in XDG_CURRENT_DESKTOP, but DE is GNOME
            'Wayfire':                  'wayfire',
            'WindowMaker':              'wmaker',
            'Xfce':                     'xfce',
            'Zorin':                    'gnome',    # Hopefully Zorin OS will only call GNOME "zorin"
        }

        # A key must match a whole name, or a whole part of one between separators like
        # '-', '/' or '_' ('X-Cinnamon', 'gnome-xorg', '/usr/share/xsessions/plasma'),
        # so a short key like 'pop', 'i3' or 'MATE' cannot match inside a longer word.
        # Digits may follow a key ('cinnamon2d', 'xfce4'), letters may not.
        if not self.DESKTOP_ENV:
            for k, v in desktop_env_names.items():
                # debug(f'{k = :<10} {v = :<10}')
                if _desktop_env is None: break  # watch out for NoneType here
                if _matches_whole_name(k, _desktop_env):
                    self.DESKTOP_ENV = v
                if self.DESKTOP_ENV:
                    break

        # Correct misidentified DE when Wayfire socket is present.
        # Some distros (e.g., NebiOS) set XDG_CURRENT_DESKTOP to "GNOME"
        # despite using Wayfire as the compositor.
        if os.environ.get('WAYFIRE_SOCKET') and self.DESKTOP_ENV not in ['wayfire', 'nebide']:
            prev_de = self.DESKTOP_ENV or _desktop_env or '<unset>'
            debug(f"WAYFIRE_SOCKET is set but DE was identified as '{prev_de}'. "
                    f"Overriding to 'wayfire'.")
            self.DESKTOP_ENV = 'wayfire'

        # Detect NebiDE when Wayfire config file path indicates it.
        # NebiDE is a Wayfire-based DE that may not identify itself
        # in the standard XDG desktop environment variables, in NebiOS.
        if self.DESKTOP_ENV == 'wayfire':
            wayfire_config = os.environ.get('WAYFIRE_CONFIG_FILE', '')
            if 'nebide' in wayfire_config.casefold():
                self.DESKTOP_ENV = 'nebide'

        # say DE should be added to list only if it isn't None
        if not self.DESKTOP_ENV and _desktop_env is not None:
            error(f'DE or window manager not in desktop_env_names list! Should fix this.'
                    f"\n\t'{_desktop_env}'")
            # Store the name as found, lower-cased like every mapped name
            self.DESKTOP_ENV = _desktop_env.strip().casefold()

        # do this only if DESKTOP_ENV is still None after the above step
        if not self.DESKTOP_ENV:
            # Find the desktop from this user's running processes
            def check_process(names):
                """The first of 'names' that a live process of this user has as its whole name
                (case as written), or None when none has or the process list cannot be read."""
                snapshot = self._own_process_snapshot()
                if snapshot is None:
                    return None
                for name in names:
                    if snapshot.has_name([name], ignore_case=False):
                        return name
                return None

            # The rows are tried in this order and the first row with a running process decides
            # the desktop: the order is the priority when processes of more than one row run (a
            # nested compositor, a second session). This order keeps the results of the earlier
            # loop, which checked every row and let the last match win, with the rows in the
            # reverse order. 'cosmic-comp' is COSMIC's compositor, the name the window manager
            # table knows it by.
            processes = [
                ('hyprland',    ['hyprland']),
                ('sway',        ['sway', 'swaywm']),
                ('miracle-wm',  ['miracle-wm']),
                ('gnome',       ['gnome-shell']),
                ('kde',         ['plasmashell', 'kwin_ft', 'kwin_wayland', 'kwin_x11', 'kwin']),
                ('cosmic',      ['cosmic-comp']),
            ]

            for desktop_env, process_names in processes:
                found_name = check_process(process_names)
                if found_name:
                    error(f"ENV: Desktop '{desktop_env}' taken from the running process "
                            f"'{found_name}', as no variable named the desktop.")
                    self.DESKTOP_ENV = desktop_env
                    break   # The first row with a running process decides

        # If nothing found, set a default value
        if not self.DESKTOP_ENV:
            self.DESKTOP_ENV = 'none_detected'

    def is_qtile_running(self):
        """Utility function to detect Qtile if the usual environment vars are not set/empty"""
        xdg_cache_home      = os.environ.get('XDG_CACHE_HOME', os.path.expanduser('~/.cache'))
        display             = os.environ.get('DISPLAY')
        wayland_display     = os.environ.get('WAYLAND_DISPLAY')
        desktop_session     = os.environ.get('DESKTOP_SESSION')

        socket_paths = []
        
        if display:
            socket_paths.append(os.path.join(xdg_cache_home, f'qtile/qtilesocket.{display}'))
        
        if wayland_display:
            socket_paths.append(os.path.join(xdg_cache_home, f'qtile/qtilesocket.{wayland_display}'))

        if desktop_session and 'qtile' in desktop_session:
            return True

        for socket_path in socket_paths:
            if os.path.exists(socket_path):
                return True

        return False

####################################################################################################
##                                                                                                ##
##          ██████  ███████     ██    ██ ███████ ██████  ███████ ██  ██████  ███    ██            ##
##          ██   ██ ██          ██    ██ ██      ██   ██ ██      ██ ██    ██ ████   ██            ##
##          ██   ██ █████       ██    ██ █████   ██████  ███████ ██ ██    ██ ██ ██  ██            ##
##          ██   ██ ██           ██  ██  ██      ██   ██      ██ ██ ██    ██ ██  ██ ██            ##
##          ██████  ███████       ████   ███████ ██   ██ ███████ ██  ██████  ██   ████            ##
##                                                                                                ##
####################################################################################################

    def _get_desktop_env_version(self):
        """logic to set self.DE_MAJ_VER"""
        # Desktop environments for which we need the major version:
        # - GNOME
        # - KDE Plasma
        # - LXQt

        if self.DESKTOP_ENV == 'gnome':
            self.DE_MAJ_VER = self.get_gnome_version()
        elif self.DESKTOP_ENV == 'kde':
            self.DE_MAJ_VER = self.get_kde_version()
        elif self.DESKTOP_ENV == 'lxqt':
            self.DE_MAJ_VER = self.get_lxqt_version()
        elif self.DESKTOP_ENV == 'none_detected':
            # No desktop was found, so there is no desktop to lack version logic for
            self.DE_MAJ_VER = 'none_detected'

        if not self.DE_MAJ_VER:
            self.DE_MAJ_VER = 'no_logic_for_de'

    def get_gnome_version(self):
        cmd_lst = ["gnome-shell", "--version"]
        output = self._safe_cmd_output(cmd_lst, context="GNOME version")
        if output is None:
            return 'gnome_ver_check_err'
        # Use regular expression to extract the major version number
        match = re.search(r"GNOME Shell (\d+)\.", output)
        if match:
            return match.group(1)
        return 'gnome_ver_check_err'

    def get_kde_version(self):
        KDE_session_ver = os.environ.get('KDE_SESSION_VERSION')
        if KDE_session_ver is None:
            error(f"KDE_SESSION_VERSION was not set.")
        elif KDE_session_ver in ['3', '4', '5', '6']:
            return KDE_session_ver
        else:
            error(f"KDE_SESSION_VERSION contains unrecognized value: '{KDE_session_ver}'")
        if shutil.which("kpackagetool6"): # or shutil.which("kwriteconfig6"):
            return '6'
        elif shutil.which("kpackagetool5"): # or shutil.which("kwriteconfig5"):
            return '5'
        elif shutil.which("kpackagetool"): # or shutil.which("kwriteconfig"): 
            # In KDE 4, these tools don't have a version number in their name
            # Additional check for KDE 4 versioning can be done here if necessary
            return '4'
        # no 'kpackagetool' command in KDE 3?
        return 'kde_ver_check_err'

    def get_lxqt_version(self):
        cmd_lst = ["lxqt-session", "--version"]
        output = self._safe_cmd_output(cmd_lst, context="LXQt version")
        if output is None:
            return 'lxqt_ver_check_err'
        match = re.search(r"lxqt-session (\d+\.\d+\.\d+)", output)
        if match:
            return match.group(1).split('.')[0]
        return 'lxqt_ver_check_err'

####################################################################################################
##                                                                                                ##
##       ██     ██ ██ ███    ██ ██████   ██████  ██     ██     ███    ███  ██████  ██████         ##
##       ██     ██ ██ ████   ██ ██   ██ ██    ██ ██     ██     ████  ████ ██       ██   ██        ##
##       ██  █  ██ ██ ██ ██  ██ ██   ██ ██    ██ ██  █  ██     ██ ████ ██ ██   ███ ██████         ##
##       ██ ███ ██ ██ ██  ██ ██ ██   ██ ██    ██ ██ ███ ██     ██  ██  ██ ██    ██ ██   ██        ##
##        ███ ███  ██ ██   ████ ██████   ██████   ███ ███      ██      ██  ██████  ██   ██        ##
##                                                                                                ##
####################################################################################################

    def _get_window_manager(self):
        """
        logic to set self.WINDOW_MGR
        Useful in environments like LXQt that can have various window managers.
        The value is always lower-case: a found name is stored lower-cased, like the desktop
        name, and nothing found gives 'wm_unidentified_by_logic'.
        """

        # Common "desktop environments" mapped to likely actual "window manager" process names
        de_wm_map = {

            # Older KDE may just use 'kwin' process name
            'kde': [
                'kwin_wayland',
                'kwin_x11', 
                'kwin', 
            ],

            # Older GNOME may have 'mutter' integrated into 'gnome-shell' process
            # On NixOS, 'mutter' observed as window manager process in Wayland session, 2026-02-02
            'gnome': [
                'mutter',
                'gnome-shell',
            ],

            # LXQt often uses OpenBox, but can use a number of different WMs in X11 or Wayland
            'lxqt': [
                # X11/Xorg window manager
                'openbox',
                # Wayland compositors
                'labwc',
                'sway',
                'hyprland',
                'kwin_wayland',
                'wayfire',
                'river',
                'niri',
                'miriway',
                'miriway-shell',    # (actual process name for miriway)
            ],

            # Deepin Desktop Environment (as "dde")
            'dde': [
                'deepin-kwin_wayland',  # This might never exist (too long? over 15 characters)
                'deepin-kwin_x11',
                'deepin-kwin',
                'treeland',             # New in Deepin 25?
            ],

            # Deepin Desktop Environment (as "deepin", not confirmed but possible)
            'deepin': [
                'deepin-kwin_wayland',  # This might never exist (too long? over 15 characters)
                'deepin-kwin_x11',
                'deepin-kwin',
                'treeland',             # New in Deepin 25?
            ],

            'awesome':          ['awesome'],
            'budgie':           ['budgie-wm', 'labwc'],
            'cinnamon':         ['cinnamon'],
            'cosmic':           ['cosmic-comp'],
            # Cutefish 1.0 and later has its own compositor (kernel name 'cutefish-compos'), older
            # versions run KWin. Both have the same desktop name.
            'cutefish':         ['cutefish-compositor', 'kwin', 'kwin_x11'],
            'dwm':              ['dwm'],
            'enlightenment':    ['enlightenment'],
            'hyprland':         ['Hyprland'],           # Capitalization important
            'i3':               ['i3'],
            'i3-gaps':          ['i3'],
            'icewm':            ['icewm'],
            'labwc':            ['labwc'],
            'lxde':             ['openbox'],
            # Polo (MATE on Wayland, process name 'polo') is supported through the keymapper's
            # ('wayland', 'polo') provider and the Toshy Polo D-Bus service, fed by the trusted
            # Toshy provider 'toshy-window-info'. See https://github.com/KeremSoke/polo/issues/7
            # Polo does not run 'marco' (it skips the session's window manager component).
            'mate':             ['marco', 'polo', 'wayfire'],
            'miracle-wm':       ['miracle-wm'],
            'miriway':          ['miriway-shell', 'miriway'],
            'nebide':           ['wayfire'],
            'niri':             ['niri'],
            'openbox':          ['openbox'],
            'pantheon':         ['gala'],
            'pop':              ['gnome-shell'],
            'qtile':            ['qtile'],
            'river':            ['river'],
            'sway':             ['sway'],
            'trinity':          ['twin'],
            'ukui':             ['ukwm', 'kylin-wlcom'],
            'unity':            ['compiz'],
            'wayfire':          ['wayfire'],
            'wmaker':           ['wmaker'],
            'xfce':             ['xfwm4', 'labwc', 'wayfire', 'xfwl4'],

            # At the end, so that in the search over the whole map below every name above wins:
            # some of these are common words that another program could have as its name.
            'cwc':              ['cwc'],
            'driftwm':          ['driftwm'],
            'mango':            ['mango'],
            'phosh':            ['phoc'],
            'pinnacle':         ['pinnacle'],
            'scroll':           ['scroll'],
            'somewm':           ['somewm'],

        }

        # A gamescope session's compositor is gamescope by definition of the session, also
        # while it is starting or has crashed. Not in de_wm_map: the search over the whole map
        # below would then name a gamescope window run inside a desktop session.
        if self.DESKTOP_ENV == GAMESCOPE_NAME:
            self.WINDOW_MGR = GAMESCOPE_NAME
            return

        # Deepin's compositor 'treeland' normally runs once for all users, as the system user
        # 'dde', so it is not among this user's processes. The session's name is the proof:
        # 'XDG_SESSION_DESKTOP' stays 'Treeland' when DDE sets 'XDG_CURRENT_DESKTOP' to 'DDE'.
        if self.DESKTOP_ENV in ('dde', 'deepin'):
            session_names = [(os.environ.get(var_name) or '').strip().casefold()
                                for var_name in ('XDG_SESSION_DESKTOP', 'XDG_CURRENT_DESKTOP')]
            if 'treeland' in session_names:
                self.WINDOW_MGR = 'treeland'
                return

        # First try to limit search for window managers associated with desktop environment
        if self.DESKTOP_ENV and self.DESKTOP_ENV in de_wm_map:
            possible_wms = de_wm_map[self.DESKTOP_ENV]
            for wm in possible_wms:
                if self.is_process_running(wm):
                    self.WINDOW_MGR = wm.strip().casefold()
                    return

        if self.DESKTOP_ENV and self.DESKTOP_ENV == 'lxqt' and not self.WINDOW_MGR:
            self.get_lxqt_window_manager()
            if self.WINDOW_MGR:
                return

        # Iterate through whole dictionary if desktop environment not found in de_wm_map
        for DE, process_names in de_wm_map.items():
            if not isinstance(process_names, list):
                process_names = [process_names]  # Ensure we can iterate
            for process_name in process_names:
                if self.is_process_running(process_name):
                    self.WINDOW_MGR = process_name.strip().casefold()
                    return

        # If nothing found, set a default value
        if not self.WINDOW_MGR:
            self.WINDOW_MGR = WM_UNIDENTIFIED_BY_LOGIC

    def get_lxqt_window_manager(self):
        """Further steps to identify possible LXQt window manager"""
        # If DE is LXQt and WM still not found after above search, try checking its config file:
        # cat ~/.config/lxqt/session.conf | grep WindowManager
        config_path = os.path.expanduser('~/.config/lxqt/session.conf')
        try:
            with open(config_path, 'r') as config_file:
                for line in config_file:
                    if line.startswith('window_manager=') or line.startswith('compositor='):
                        # Typically the line would be like "window_manager=openbox\n"
                        wm_name = os.path.basename(line.strip().split('=')[1])
                        if wm_name == 'miriway' and self.is_process_running('miriway-shell'):
                            self.WINDOW_MGR = 'miriway-shell'
                            return
                        elif self.is_process_running(wm_name):
                            self.WINDOW_MGR = wm_name.strip().casefold()
                            return
                        else:
                            # Fallback to checking other known WMs in case config is outdated
                            break
        except FileNotFoundError:
            # Handle cases where the config file does not exist
            print(f"Could not find LXQt config file at: {config_path}")

####################################################################################################
##                                                                                                ##
##    ██     ██ ██████  ██     ██     ███    ███  ██████  ██████      ██    ██ ███████ ██████     ##
##    ██     ██ ██   ██ ██     ██     ████  ████ ██       ██   ██     ██    ██ ██      ██   ██    ##
##    ██  █  ██ ██   ██ ██  █  ██     ██ ████ ██ ██   ███ ██████      ██    ██ █████   ██████     ##
##    ██ ███ ██ ██   ██ ██ ███ ██     ██  ██  ██ ██    ██ ██   ██      ██  ██  ██      ██   ██    ##
##     ███ ███  ██████   ███ ███      ██      ██  ██████  ██   ██       ████   ███████ ██   ██    ##
##                                                                                                ##
####################################################################################################

    def get_window_manager_version(self):
        """Login to set self.WDW_MGR_VER, if ever necessary"""
        # getattr() because __init__ keeps WDW_MGR_VER commented out until it is needed
        if not getattr(self, 'WDW_MGR_VER', None):
            self.WDW_MGR_VER = 'no_logic_for_wdw_mgr'


class EnvironmentContext:
    """
    Read-only result of environment detection, so consumers can write
    'env_ctx.DESKTOP_ENV' instead of unpacking the dict from get_env_info().

    Keep this a plain class with __slots__. Do not convert it to a dataclass,
    a NamedTuple with newer features, or anything else that needs Python 3.7
    or later: setup_toshy.py imports this module and must still run on 3.6.
    Assigning or deleting a field raises AttributeError, and so does
    reading a name that is not a field. Two contexts with the same field
    values compare equal and hash the same.

    copy.copy(), copy.deepcopy() and pickle do not work on it, on purpose:
    they rebuild an object by setting its attributes, which the read-only
    design refuses. They are not needed: the object never changes, so it
    can be shared as it is, and replace() gives a changed duplicate.
    """

    __slots__ = (
        'DISTRO_NAME',
        'DISTRO_ID',
        'DISTRO_VER',
        'VARIANT_ID',
        'SESSION_TYPE',
        'DESKTOP_ENV',
        'DE_MAJ_VER',
        'WINDOW_MGR',
        'distro_mjr_ver',
        'distro_mnr_ver',
    )

    def __init__(self, **field_values):
        unknown_names = set(field_values) - set(self.__slots__)
        if unknown_names:
            raise TypeError(f"Unknown EnvironmentContext field(s): {sorted(unknown_names)}")
        for field_name in self.__slots__:
            object.__setattr__(self, field_name, field_values.get(field_name))

    def __setattr__(self, name, value):
        raise AttributeError(f"EnvironmentContext is read-only, cannot set '{name}'")

    def __delattr__(self, name):
        raise AttributeError(f"EnvironmentContext is read-only, cannot delete '{name}'")

    def __repr__(self):
        fields_str = ', '.join(f'{name}={getattr(self, name)!r}' for name in self.__slots__)
        return f'EnvironmentContext({fields_str})'

    def _field_values(self):
        return tuple(getattr(self, name) for name in self.__slots__)

    def __eq__(self, other):
        """Two contexts are equal when all their fields are equal"""
        if not isinstance(other, EnvironmentContext):
            return NotImplemented
        return self._field_values() == other._field_values()

    def __hash__(self):
        # Defining __eq__ alone would make the class unhashable. The fields
        # cannot change, so a hash over the same fields keeps it usable in
        # sets and as a dict key.
        return hash(self._field_values())

    def as_dict(self) -> "dict[str, str | None]":
        """Return the fields as a new dict with the same keys as get_env_info()"""
        return {name: getattr(self, name) for name in self.__slots__}

    def replace(self, **changes) -> "EnvironmentContext":
        """
        Return a new EnvironmentContext with the given fields changed and the
        rest copied, for places where the value in effect differs from the
        detected one. Unknown field names raise TypeError, as the constructor does.
        """
        field_values = self.as_dict()
        field_values.update(changes)
        return EnvironmentContext(**field_values)

    @classmethod
    def from_mapping(cls, mapping) -> "EnvironmentContext":
        """
        Build an EnvironmentContext from any mapping (a get_env_info() dict, a
        config's globals()), taking only the field names and ignoring other
        keys. A missing key gives None.
        """
        return cls(**{name: mapping.get(name) for name in cls.__slots__})


def detect_environment() -> "EnvironmentContext":
    """Run EnvironmentInfo detection and return the result as an EnvironmentContext"""
    env_info_dct: "dict[str, str]"   = EnvironmentInfo().get_env_info()
    return EnvironmentContext.from_mapping(env_info_dct)


# Words for detect_own_session()
OWN_SESSION_LOCAL_DISPLAY   = 'local_display'
OWN_SESSION_OVER_SSH        = 'over_ssh'
OWN_SESSION_NO_DISPLAY      = 'no_display'


def detect_own_session(environ=None) -> "str":
    """
    Whether this process runs in a graphical session of its own, from its own environment
    alone: 'over_ssh' when 'SSH_CONNECTION', 'SSH_CLIENT' or 'SSH_TTY' is set, else
    'local_display' when 'WAYLAND_DISPLAY' or 'DISPLAY' is set, else 'no_display' (a TTY).
    Empty values count as unset. Unlike SESSION_TYPE, this never guesses from the process
    list: over ssh or on a TTY, a desktop session of the same user may well be running, but
    nobody at this terminal sees its screen.
    """
    environ = os.environ if environ is None else environ

    def is_set(name):
        return bool((environ.get(name) or '').strip())

    if any(is_set(name) for name in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY')):
        return OWN_SESSION_OVER_SSH
    if any(is_set(name) for name in ('WAYLAND_DISPLAY', 'DISPLAY')):
        return OWN_SESSION_LOCAL_DISPLAY
    return OWN_SESSION_NO_DISPLAY


def in_another_users_shell(proc_root=None) -> "bool":
    """
    Whether a process above this one belongs to a user who is neither this one nor root: a
    shell that 'su' or 'sudo -u' opened in that user's session, whose display the environment
    may still name. False when the processes above cannot be read ('hidepid').
    """
    proc_root = PROC_ROOT if proc_root is None else proc_root
    pid = str(os.getpid())
    for _ in range(100):
        try:
            with open(os.path.join(proc_root, pid, 'status'), 'rb') as status_file:
                fields = dict(line.split(b':', 1) for line in status_file if b':' in line)
            real_uid = int(fields[b'Uid'].split()[0])
            pid = str(int(fields[b'PPid']))
        except (OSError, KeyError, IndexError, ValueError):
            return False
        if real_uid not in (0, os.getuid()):
            return True
    return False


if __name__ == "__main__":
    from toshy_common.stdio_fence import harden_stdio
    harden_stdio()  # first, before any output: no message can raise UnicodeEncodeError
    env_ctx = detect_environment()
    print('')
    debug(  f'Toshy env_context module sees this environment:'
            f'\n\t\t DISTRO_NAME     = \'{env_ctx.DISTRO_NAME}\''
            f'\n\t\t DISTRO_ID       = \'{env_ctx.DISTRO_ID}\''
            f'\n\t\t DISTRO_VER      = \'{env_ctx.DISTRO_VER}\''
            f'\n\t\t VARIANT_ID      = \'{env_ctx.VARIANT_ID}\''
            f'\n\t\t SESSION_TYPE    = \'{env_ctx.SESSION_TYPE}\''
            f'\n\t\t WINDOW_MGR      = \'{env_ctx.WINDOW_MGR}\''
            # f'\n\t\t WDW_MGR_VER     = \'{env_ctx.WDW_MGR_VER}\''
            f'\n\t\t DESKTOP_ENV     = \'{env_ctx.DESKTOP_ENV}\''
            f'\n\t\t DE_MAJ_VER      = \'{env_ctx.DE_MAJ_VER}\''
            f'\n', ctx="EV")

# End of file #
