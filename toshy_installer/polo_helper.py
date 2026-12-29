#!/usr/bin/env python3
"""
toshy_installer/polo_helper.py

The installer's part for the Polo window information helper. Only 'setup_toshy.py' uses this
module. It is not a program, and it is not installed with Toshy.

What the helper is: Polo (the MATE Wayland compositor) tells only a trusted program which
window has the focus. That program must be started by Polo itself from an autostart entry, be
owned by root together with all the code it loads, and be on Polo's list of trusted components.
Toshy's helper, 'toshy-window-info' (its source is in 'app/polo-provider/'), is such a program. This
module installs, checks and removes three things for it:

  - the root-owned files:   '/usr/local/libexec/toshy-provider' (the helper) and
                            '/usr/local/lib/toshy-provider' (its copy of pywayland and cffi)
  - the autostart entry:    '~/.config/autostart/Toshy_Polo_Window_Info.desktop', per user (and a
                            copy where 'autostart_folders.py' names other folders)
  - the trusted entry:      the helper's name in Polo's GSettings list, per user

The installer uses only the names in __all__ below, always through the module
('polo_helper.polo_helper_step(...)'); everything else here is internal. They are, in the order
the commands run them:

  set_up()                          every command that looks at the environment, right after it
                                    did; before any other function here

  "install"
    check_polo_window_info()        asks the user, before anything is changed
    polo_helper_step()              installs or updates the root-owned files if the user agreed,
                                    then judges what is on disk and makes this user's two
                                    entries follow that verdict
    polo_helper_needs_relogin()     at the end: is a new login needed to start the helper?

  "apply-tweaks", "install-user-files", "nix-install"
    polo_helper_step()              judges and sets the entries only, and installs nothing
                                    ("nix-install" asks polo_helper_needs_relogin() as well)

  "remove-tweaks" and "uninstall"
    polo_gsettings_schema_installed(), polo_update_trusted_components()
                                    takes the helper off Polo's list

  "uninstall"
    uninstall_polo_window_info()    removes the autostart entry
    polo_ask_remove_helper_folders()    asks about the root-owned files
    polo_remove_helper_folders()    removes them, as the last step that needs admin rights

How polo_helper_step() installs (install_polo_window_info()): check the sources, the Toshy venv
and the system's Python; look at what is installed now; prepare the new files in a temporary
folder of this user; compare; only if something differs, run the elevated step, a small program
that root's Python runs from its command line (polo_elevated_program); judge the result.

Two rules hold everywhere: the user's entries follow the verdict on the files on disk
(polo_helper_status() and polo_entries_table), never the hope that an install worked; and root
touches only folders it has opened and checked itself.

What the module needs from the installer comes in through set_up(), and only there. It never
imports 'setup_toshy': that file runs as '__main__', so an import would run a second copy of it
with settings of its own. It must load on Python 3.6 or later before Toshy's venv exists, so it
imports only the standard library, 'toshy_common.logger', 'toshy_common.toshy_folders' and
'toshy_common.autostart_folders'.
print() is the installer's own, which flushes: 'setup_toshy.py' puts it in place of the built-in
one.
"""
__version__ = '20261229'

import os
import re
import sys
import json
import stat
import errno
import shutil
import signal
import string
import hashlib
import tempfile
import subprocess
import importlib.util

from subprocess import DEVNULL, PIPE

from toshy_common.logger import debug, error
from toshy_common.autostart_folders import autostart_folders
from toshy_common.toshy_folders import program_folder

# What 'setup_toshy.py' may use (see above). 'tests/test_installer_parts.py' holds both sides to it.
__all__ = [
    'set_up',
    'check_polo_window_info',
    'polo_helper_step',
    'polo_helper_needs_relogin',
    'polo_gsettings_schema_installed',
    'polo_update_trusted_components',
    'uninstall_polo_window_info',
    'polo_ask_remove_helper_folders',
    'polo_remove_helper_folders',
]


###################################################################################################
##  WHAT THE INSTALLER HANDS OVER
###################################################################################################

class NotHandedOver:
    """Holds the place of a name that set_up() fills. Any use of it stops with an error that
    says what is wrong, instead of going on with a missing value."""

    def __init__(self, name):
        self.__dict__['_name'] = name       # past __setattr__() below

    def _stop(self, *_args, **_kwargs):
        raise RuntimeError(f"The installer used 'toshy_installer/polo_helper.py' before calling its "
                            f"set_up(): '{self._name}' is missing.")

    __getattr__ = __setattr__ = __call__ = __fspath__ = __str__ = _stop


cnfg                                = NotHandedOver('cnfg')
env_ctx                             = NotHandedOver('env_ctx')
this_file_name                      = NotHandedOver('this_file_name')
autostart_dir_path                  = NotHandedOver('autostart_dir_path')
polo_tmp_dir                        = NotHandedOver('polo_tmp_dir')
safe_shutdown                       = NotHandedOver('safe_shutdown')
ensure_XDG_autostart_dir_exists     = NotHandedOver('ensure_XDG_autostart_dir_exists')
call_attn_to_pwd_prompt_if_needed   = NotHandedOver('call_attn_to_pwd_prompt_if_needed')


def set_up(*, cnfg, env_ctx, this_file_name, autostart_dir_path, polo_tmp_dir, safe_shutdown,
            ensure_XDG_autostart_dir_exists, call_attn_to_pwd_prompt_if_needed):
    """
    Take what this module needs from the installer, under the names the installer uses:
        cnfg                    the settings object. The same object, not a copy: the user's
                                answers are read from it and 'cnfg.polo_...' results stored in it
        env_ctx                 the detected environment. The installer replaces this object each
                                time it detects, and has to call set_up() again then
        this_file_name          the installer's file name, for commands shown to the user
        autostart_dir_path      this user's autostart folder
        polo_tmp_dir            function: the installer's temporary folder, or OSError
        safe_shutdown           function: end the installer with an exit status
        ensure_XDG_autostart_dir_exists     function: create the autostart folder if missing
        call_attn_to_pwd_prompt_if_needed   function: point out a coming password prompt
    """
    globals().update(
        cnfg                                = cnfg,
        env_ctx                             = env_ctx,
        this_file_name                      = this_file_name,
        autostart_dir_path                  = autostart_dir_path,
        polo_tmp_dir                        = polo_tmp_dir,
        safe_shutdown                       = safe_shutdown,
        ensure_XDG_autostart_dir_exists     = ensure_XDG_autostart_dir_exists,
        call_attn_to_pwd_prompt_if_needed   = call_attn_to_pwd_prompt_if_needed,
    )


###################################################################################################
##  THE QUESTION, ASKED UP FRONT
###################################################################################################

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
    print("to trusted programs, and Toshy needs them to remap keys there. The installer can:")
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
        print("Skipping Polo window information support. Toshy will NOT remap any keys in Polo.")
    else:
        error("Invalid input. Run the installer and try again.")
        safe_shutdown(1)


###################################################################################################
##  THE HELPER: ITS FILES, THE CHECKS, THE INSTALL, THE USER'S ENTRIES, THE REMOVAL
###################################################################################################

# Polo (MATE on Wayland) offers its window information protocol only to a program that Polo
# starts itself from an autostart entry, that is a root-owned file run directly, that has only
# root-owned code loaded, and whose program name is on Polo's GSettings list of trusted
# components. Toshy installs a small root-owned helper for that ('app/polo-provider/' in the repo),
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
    """Path of the state file the helper publishes (see 'app/polo-provider/')."""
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
    src_path    = os.path.join(program_folder(cnfg.toshy_dir_path), 'desktop-files', polo_autostart_file_name)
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
    src_path    = os.path.join(program_folder(cnfg.toshy_dir_path), 'desktop-files', polo_autostart_file_name)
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
    src_dir         = src_dir or os.path.join(program_folder(cnfg.toshy_dir_path), polo_src_dir_name)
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
    src_dir         = os.path.join(program_folder(cnfg.toshy_dir_path), polo_src_dir_name)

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


def polo_other_autostart_paths():
    """The helper's entry in the user's other autostart folders: a session whose XDG_CONFIG_HOME
    is not '~/.config' reads its entries there ('toshy_common/autostart_folders.py')"""
    return [os.path.join(folder, polo_autostart_file_name) for folder in autostart_folders()[1:]]


def polo_sync_other_autostart_entries():
    """Make the helper's entry in the user's other autostart folders the same as the one in
    'autostart_dir_path': a copy of it when that one is ours, else none. Prints only problems."""
    other_paths = polo_other_autostart_paths()
    if not other_paths:
        return
    main_path   = os.path.join(autostart_dir_path, polo_autostart_file_name)
    is_ours     = polo_autostart_entry_state()[0] == 'ours'
    for other_path in other_paths:
        try:
            if os.path.lexists(other_path):
                os.remove(other_path)
            if is_ours:
                os.makedirs(os.path.dirname(other_path), exist_ok=True)
                shutil.copyfile(main_path, other_path)
        except OSError as file_err:
            error(f"Problem with the autostart entry {other_path!a}: {polo_os_error_desc(file_err)}")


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
                or any(map(os.path.lexists, [autostart_path, *polo_other_autostart_paths()]))
                or trusted is not False):
            return
        print(f'\n\n§  Checking the installed Polo window information helper...\n{cnfg.separator}')
        status = polo_helper_status(paths)
    polo_reconcile_entries(status, answer, install_offered)
    polo_sync_other_autostart_entries()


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
            copy_hint = (f"copying {os.path.join(program_folder(cnfg.toshy_dir_path), 'desktop-files', polo_autostart_file_name)!a} "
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
    installed Polo D-Bus service's own reader ('app/polo-dbus-service/toshy_polo_state.py'): a valid
    state file, its pid a running 'toshy-window-info', and a status other than 'unavailable'."""
    module_path = os.path.join(program_folder(cnfg.toshy_dir_path), 'polo-dbus-service', 'toshy_polo_state.py')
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
    dest_paths      = [os.path.join(autostart_dir_path, polo_autostart_file_name),
                        *polo_other_autostart_paths()]
    dest_paths      = [dest_path for dest_path in dest_paths if os.path.lexists(dest_path)]
    if not dest_paths:
        return

    print(f'\n\n§  Removing the Polo window information helper autostart entry...\n{cnfg.separator}')
    for dest_path in dest_paths:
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

# End of file #
