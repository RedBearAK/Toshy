#!/usr/bin/env python3
__version__ = '20261201'

import os
import re
import time
import shutil
import subprocess

from toshy_common import logger
from toshy_common.logger import *



logger.VERBOSE = True
logger.FLUSH = True


def _matches_whole_name(name_rgx, text):
    """True when the regex 'name_rgx' matches a whole name in 'text', or a whole part
    of one between separators, ignoring case. Digits may follow the name, letters may not."""
    return re.search(r'(?<![a-z0-9])(?:' + name_rgx + r')(?![a-z])', text, re.I) is not None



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
        self.release_files: "dict[str, str]"  = self.read_release_files()

    def get_env_info(self):
        """Primary method to get complete environment info"""

        # Call methods to harvest environment info and populate the instance variables.
        # As of 2026-03-11 there are eight different bits of primary info to generate.
        self._get_distro_name()
        self._get_distro_id()
        self._get_distro_version()
        self._get_variant_id()
        self._get_session_type()
        self._get_desktop_environment()
        self._get_desktop_env_version()
        self._get_window_manager()
        # self.get_window_manager_version()                 # Just in case we need it later

        # Every value leaves detection as a non-empty, stripped, lower-case string, so
        # consumers can compare it with lower-case words. This runs after all the steps
        # above, so each of them still sees the values as they were first stored.
        for attr_name in (  'DISTRO_NAME', 'DISTRO_ID', 'DISTRO_VER', 'VARIANT_ID',
                            'SESSION_TYPE', 'DESKTOP_ENV', 'DE_MAJ_VER', 'WINDOW_MGR',
                            'distro_mjr_ver', 'distro_mnr_ver'):
            attr_value = getattr(self, attr_name)
            attr_value = attr_value.strip().casefold() if isinstance(attr_value, str) else ''
            if not attr_value:
                attr_value = 'no_mnr_ver' if attr_name == 'distro_mnr_ver' else 'none_detected'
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

    def is_process_running(self, process_name):
        """
        Utility function to check if a process with a specific name is running.
        For names >15 chars, uses pgrep -f with careful pattern matching to avoid false positives.

        On NixOS, binaries are wrapped (e.g., gnome-shell → .gnome-shell-wrapped),
        and process names are truncated to 15 chars by the kernel (.gnome-shell-wr).
        This function handles both standard and NixOS wrapped process names using
        exact matching to avoid false positives.
        """
        KERNEL_COMM_LEN = 15  # Linux kernel TASK_COMM_LEN is 16, but includes null terminator
        use_pgrep_i = True

        distros_without_pgrep_i = [
            # Tuple format is (distro_id, major_version)
            ('centos', '7'),    # CentOS 7.x pgrep doesn't support -i flag
            # ('rhel', '7'),    # Add other distros as needed
        ]

        for distro_tup in distros_without_pgrep_i:
            if distro_tup == (self.DISTRO_ID, self.distro_mjr_ver):
                use_pgrep_i = False
                break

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

        def _build_pgrep_cmd(name, use_full_match=False):
            """Build pgrep command with appropriate flags."""
            if use_full_match:
                # For long names, use -f with careful pattern matching
                pattern = f'(/|^){name}($| )'
                return ['pgrep', '-f', pattern]
            # Standard exact match for short names
            cmd = ['pgrep', '-x']
            if use_pgrep_i:
                cmd.append('-i')
            cmd.append(name)
            return cmd

        pgrep_missing_warned = False

        def _run_pgrep(cmd):
            """Execute pgrep command and return True if process found."""
            nonlocal pgrep_missing_warned
            try:
                result = subprocess.check_output(cmd)
                return bool(result.strip())
            except subprocess.CalledProcessError:
                return False
            except FileNotFoundError:
                # 'pgrep' itself is missing from PATH (seen with externally
                # managed runtimes on NixOS). Degrade to "process not found"
                # instead of crashing, but say so loudly, once.
                if not pgrep_missing_warned:
                    pgrep_missing_warned = True
                    error("The 'pgrep' command is missing from PATH. Process detection")
                    error("is degraded; window manager detection may be unreliable.")
                return False

        if len(process_name) <= KERNEL_COMM_LEN:
            # Standard exact match for short names
            cmd = _build_pgrep_cmd(process_name)
            if _run_pgrep(cmd):
                return True

            # On NixOS, try the wrapped binary pattern with exact matching
            if self.DISTRO_ID == 'nixos':
                wrapped_name = _get_nixos_wrapped_name(process_name)
                cmd = _build_pgrep_cmd(wrapped_name)
                if _run_pgrep(cmd):
                    return True

            return False

        # For long names (>15 chars), use -f with careful pattern matching
        cmd = _build_pgrep_cmd(process_name, use_full_match=True)
        return _run_pgrep(cmd)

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

        arch_distros = [
            'arch',
            'arcolinux',
            'endeavouros',
            'garuda',
            'manjaro',
        ]

        if not self.DISTRO_VER:
            if self.DISTRO_ID in arch_distros:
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
        self.SESSION_TYPE   = os.environ.get("XDG_SESSION_TYPE") or None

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

            xorg_check_p1 = subprocess.Popen(['ps', 'ax'], stdout=subprocess.PIPE)
            xorg_check_p2 = subprocess.Popen(
                                        ['grep', '-i', '-c', 'xorg'], 
                                        stdin=xorg_check_p1.stdout, 
                                        stdout=subprocess.PIPE)
            xorg_check_p1.stdout.close()  # Allow p1 to receive a SIGPIPE if p2 exits.
            xorg_check_output = xorg_check_p2.communicate()[0]
            xorg_count = int(xorg_check_output.decode()) - 1

            if xorg_count:
                self.SESSION_TYPE = 'x11'

            wayland_check_p1 = subprocess.Popen(['ps', 'ax'], stdout=subprocess.PIPE)
            wayland_check_p2 = subprocess.Popen(
                                            ['grep', '-i', '-c', 'wayland'], 
                                            stdin=wayland_check_p1.stdout, 
                                            stdout=subprocess.PIPE)
            wayland_check_p1.stdout.close()  # Allow p1 to receive a SIGPIPE if p2 exits.
            wayland_check_output = wayland_check_p2.communicate()[0]
            wayland_count = int(wayland_check_output.decode()) - 1

            if wayland_count:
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

        # Unity wins over any other name in the same string, matched by the same
        # whole-name rule as the table below ('Unity7' and 'unity-2d', not 'Community')
        if _desktop_env and _matches_whole_name('Unity', _desktop_env):
            self.DESKTOP_ENV = 'unity'

        # Produce a simplified desktop environment name
        desktop_env_names = {
            'AnduinOS':                 'gnome',
            'Budgie':                   'budgie',
            'Cinnamon':                 'cinnamon',
            'COSMIC':                   'cosmic',
            'Cutefish':                 'cutefish',
            'DDE':                      'dde',
            'Deepin':                   'deepin',
            'default':                  'trinity',      # strange thing encountered on Q4OS
            'Enlightenment':            'enlightenment',
            'GNOME':                    'gnome',
            'Hyprland':                 'hyprland',
            'i3':                       'i3',
            'i3wm':                     'i3',
            'IceWM':                    'icewm',
            'KDE':                      'kde',
            'LXDE':                     'lxde',
            'LXQt':                     'lxqt',
            'MATE':                     'mate',
            'Miracle-WM':               'miracle-wm',
            'miracle-wm:mir':           'miracle-wm',
            'Miriway':                  'miriway',
            'NebiDE':                   'nebide',   # NebiOS Wayfire-based DE
            'Niri':                     'niri',
            'Pantheon':                 'pantheon',
            'Plasma':                   'kde',
            'plasmawayland':            'kde',      # DESKTOP_SESSION for Plasma 5 Wayland
            'plasmax11':                'kde',      # DESKTOP_SESSION for Plasma 6 X11
            'pop':                      'pop',      # System76 changed DE name on 22.04 LTS to 'pop'?
            'qtile:wlroots':            'qtile',
            'Qtile':                    'qtile',
            'qtilewaylan':              'qtile',    # actual value in real life (typo in Qtile code?)
            'qtilewayland':             'qtile',    # might appear if they fix the typo
            'qtilex11':                 'qtile',
            'Sway':                     'sway',
            'SwayWM':                   'sway',
            'Trinity':                  'trinity',
            'UKUI':                     'ukui',     # Ubuntu Kylin desktop shell
            'Unity':                    'unity',    # keep above "Ubuntu" to always catch 'unity' first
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
            # Doublecheck the desktop environment by checking for identifiable running processes
            def check_process(names, desktop_env):
                # nonlocal DESKTOP_ENV
                for name in names:
                    command = f"pgrep -x {name}"
                    try:
                        subprocess.check_output(command, shell=True)
                        if self.DESKTOP_ENV != desktop_env:
                            error(  f"Desktop may be misidentified: '{self.DESKTOP_ENV}'\n"
                                    f"'{desktop_env}' was detected and will be used instead.")
                            self.DESKTOP_ENV = desktop_env
                        break  # Stop checking if any of the processes are found
                    except subprocess.CalledProcessError:
                        pass

            processes = {
                'kde':          ['plasmashell', 'kwin_ft', 'kwin_wayland', 'kwin_x11', 'kwin'],
                'gnome':        ['gnome-shell'],
                'miracle-wm':   ['miracle-wm'],
                'sway':         ['sway', 'swaywm'],
                'hyprland':     ['hyprland'],
            }

            for desktop_env, process_names in processes.items():
                if check_process(process_names, desktop_env):
                    break   # Stop this loop when some process is found by exact match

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
            'cutefish':         ['kwin', 'kwin_x11'],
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
            'ukui':             ['ukwm'],
            'unity':            ['compiz'],
            'wayfire':          ['wayfire'],
            'wmaker':           ['wmaker'],
            # TODO: xfwl4 may not supported by keymapper yet (as of 2026-11-14). Remove this comment
            # when it is supported. 
            'xfce':             ['xfwm4', 'labwc', 'wayfire', 'xfwl4'],

        }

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
            self.WINDOW_MGR = 'wm_unidentified_by_logic'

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


if __name__ == "__main__":
    env_info_getter = EnvironmentInfo()
    _env_info = env_info_getter.get_env_info()
    print('')
    debug(  f'Toshy env_context module sees this environment:'
            f'\n\t\t DISTRO_NAME     = \'{_env_info["DISTRO_NAME"]}\''
            f'\n\t\t DISTRO_ID       = \'{_env_info["DISTRO_ID"]}\''
            f'\n\t\t DISTRO_VER      = \'{_env_info["DISTRO_VER"]}\''
            f'\n\t\t VARIANT_ID      = \'{_env_info["VARIANT_ID"]}\''
            f'\n\t\t SESSION_TYPE    = \'{_env_info["SESSION_TYPE"]}\''
            f'\n\t\t DESKTOP_ENV     = \'{_env_info["DESKTOP_ENV"]}\''
            f'\n\t\t DE_MAJ_VER      = \'{_env_info["DE_MAJ_VER"]}\''
            f'\n\t\t WINDOW_MGR      = \'{_env_info["WINDOW_MGR"]}\''
            # f'\n\t\t WDW_MGR_VER     = \'{_env_info["WDW_MGR_VER"]}\''
            f'\n', ctx="EV")
