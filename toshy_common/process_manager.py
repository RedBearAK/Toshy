#!/usr/bin/env python3
__version__ = '20261213'

import os
import sys
import errno
import time
import fcntl
import psutil
import stat
import signal

from toshy_common.logger import debug, error


# Where the per-user folder is made when XDG_RUNTIME_DIR cannot be used, and where process
# details are read. Module constants so the tests can point them elsewhere.
shared_tmp_root     = '/tmp'
proc_root           = '/proc'
# A PID is a few digits; a lockfile longer than this is not one of ours
LOCKFILE_READ_LIMIT = 32


def _folder_problem(path: str, euid: int) -> 'str | None':
    """None when 'path' is a real folder (not a symlink) owned by 'euid'; else a short reason
    (outside text in it shown with ascii(), so it can always be printed)."""
    try:
        folder_stat = os.lstat(path)
    except OSError as os_err:
        return ascii(str(os_err))
    if stat.S_ISLNK(folder_stat.st_mode):
        return 'it is a symlink'
    if not stat.S_ISDIR(folder_stat.st_mode):
        return 'it is not a folder'
    if folder_stat.st_uid != euid:
        return f'it is owned by UID {folder_stat.st_uid}, not {euid}'
    return None


def _own_private_folder(path: str, euid: int) -> 'str | None':
    """Create 'path' with mode 700 if missing. None when it is then a real folder owned by
    'euid' (its mode is set to 700: only its owner can have changed it); else a reason."""
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as os_err:
        return f'could not create it: {str(os_err)!a}'
    problem = _folder_problem(path, euid)
    if problem is None:
        try:
            os.chmod(path, 0o700)
        except OSError as os_err:
            return f'could not set its mode to 700: {str(os_err)!a}'
    return problem


def lock_base_dir(user_id: str) -> 'tuple[str | None, str | None]':
    """
    The per-user folder that holds the lockfiles, as (folder, None), or (None, reason) when
    none can be used. The same folder for every process of this user, so a new instance finds
    the running one:
      1. XDG_RUNTIME_DIR, when it is an absolute path to a real folder owned by this user.
      2. Otherwise '/tmp/toshy_uid<uid>', made with mode 700 if missing and used only when it
         is a real folder owned by this user (another user can create that name first).
    """
    euid            = os.geteuid()
    runtime_dir     = os.environ.get('XDG_RUNTIME_DIR') or ''
    if os.path.isabs(runtime_dir) and _folder_problem(runtime_dir, euid) is None:
        return runtime_dir, None
    user_tmp_dir    = os.path.join(shared_tmp_root, f'toshy_uid{user_id}')
    problem         = _own_private_folder(user_tmp_dir, euid)
    if problem is not None:
        return None, f"{user_tmp_dir!a}: {problem}"
    return user_tmp_dir, None


def cmdline_names_component(args: 'list[str]', component_name: str) -> bool:
    """
    True when a process command line 'args' runs the given Toshy component, as launched by
    'toshy-tray.sh' ('<python> .../toshy_tray.py') and 'toshy-gui.sh' ('<python> -m toshy_gui',
    '--tk' for the tkinter version), or a GUI main file run directly. The interpreter path
    (argv[0]) is not looked at, so a wrapper that changes it does not matter.
    """
    names           = [os.path.basename(arg) for arg in args]
    if component_name == 'tray':
        return 'toshy_tray.py' in names
    gui_module      = False
    for index, arg in enumerate(args):
        if arg in ('-mtoshy_gui', '-mtoshy_gui.__main__'):
            gui_module = True
        elif arg == '-m' and index + 1 < len(args) and \
                args[index + 1] in ('toshy_gui', 'toshy_gui.__main__'):
            gui_module = True
    # As argparse in 'toshy_gui/__main__.py' reads them: '--tk' and '--gtk4' (which wins
    # over '--tk') may be shortened to any unambiguous prefix ('--verbose' is the third option)
    tk_given        = any(arg in ('--t', '--tk') for arg in args)
    gtk4_given      = any(arg in ('--g', '--gt', '--gtk', '--gtk4') for arg in args)
    tk_chosen       = tk_given and not gtk4_given
    if component_name == 'gui':
        return 'main_tkinter.py' in names or (gui_module and tk_chosen)
    if component_name == 'gui-gtk4':
        return 'main_gtk4.py' in names or (gui_module and not tk_chosen)
    return False


class ProcessManager:
    """
    Manages process control, lockfiles, and signal handling for Toshy components.
    
    Usage:
        process_mgr = ProcessManager('gui', 'Toshy Preferences app')
        process_mgr.handle_existing_process()
        process_mgr.write_pid_to_lockfile()
        
        # App runs here...
        
        # Cleanup happens automatically via signal handlers
    """
    
    def __init__(self, component_name: str, pretty_name: str = None):
        """
        Initialize process manager for a specific Toshy component.
        
        Args:
            component_name: Component identifier ('gui', 'tray', 'config')
            pretty_name: Human-readable name for logging/errors
        """
        self.component_name = component_name
        self.pretty_name = pretty_name or f'Toshy {component_name.title()} app'
        
        # Set up paths. 'lock_file' is None when no safe folder for it can be used; there is
        # then no lockfile, so a running instance is not found or closed.
        self.user_id = f'{os.getuid()}'
        self.kill_fn = os.kill          # the tests put a recorder here
        self.lock_file_name = f'toshy_{self.component_name}.lock'
        self.run_tmp_dir = None
        self.toshy_run_tmp_dir = None
        self.lock_file_dir = None
        self.lock_file = None
        
        # Set up directories and permissions
        self._setup_directories()
        
        # Set up signal handlers
        self._setup_signal_handlers()

    def _setup_directories(self):
        """Find the per-user folder and create the lockfile folders in it (mode 700, each a
        real folder owned by this user). On a problem, log it once and use no lockfile."""
        base_dir, problem = lock_base_dir(self.user_id)
        if base_dir is not None:
            cache_dir = os.path.join(base_dir, 'toshy_runtime_cache')
            lock_dir = os.path.join(cache_dir, 'lock')
            for folder in [cache_dir, lock_dir]:
                folder_problem = _own_private_folder(folder, os.geteuid())
                if folder_problem is not None:
                    problem = f"{folder!a}: {folder_problem}"
                    break
        if problem is not None:
            error(f'NON-FATAL: No lockfile for {self.pretty_name}, so a running instance '
                    f'will not be closed. Folder not usable: {problem}')
            return
        self.run_tmp_dir = base_dir
        self.toshy_run_tmp_dir = cache_dir
        self.lock_file_dir = lock_dir
        self.lock_file = os.path.join(lock_dir, self.lock_file_name)

    def _setup_signal_handlers(self):
        """Set up signal handlers for clean shutdown."""
        def signal_handler(sig, frame):
            if sig in (signal.SIGINT, signal.SIGQUIT):
                # Perform any cleanup code here before exiting
                self.remove_lockfile()
                debug(f'\nSIGINT or SIGQUIT received. Exiting {self.pretty_name}.\n')
                sys.exit(0)

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGQUIT, signal_handler)

    def get_pid_from_lockfile(self):
        """
        Read PID from lockfile if it exists. The lockfile must be a regular file owned by this
        user (a symlink at the name is not followed), at most LOCKFILE_READ_LIMIT bytes, and
        hold only digits (white space around them is allowed) naming a PID above 1 that is
        not this process or its parent. Otherwise it is stale: one line says why.
        
        Returns:
            int: PID if found and valid, None otherwise
        """
        if self.lock_file is None:
            return None
        try:
            fd = os.open(self.lock_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as e:
            if e.errno == errno.ELOOP:
                return self._stale_lockfile('it is a symlink')
            debug(f'NON-FATAL: No existing lockfile or lockfile could not be read:')
            debug(ascii(str(e)))
            return None
        try:
            lock_stat = os.fstat(fd)
            if not stat.S_ISREG(lock_stat.st_mode):
                return self._stale_lockfile('it is not a regular file')
            if lock_stat.st_uid != os.geteuid():
                return self._stale_lockfile(f'it is owned by UID {lock_stat.st_uid}')
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            content = os.read(fd, LOCKFILE_READ_LIMIT + 1)
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError as e:
            debug(f'NON-FATAL: No existing lockfile or lockfile could not be read:')
            debug(ascii(str(e)))
            return None
        finally:
            os.close(fd)
        if len(content) > LOCKFILE_READ_LIMIT:
            return self._stale_lockfile(f'it is longer than {LOCKFILE_READ_LIMIT} bytes')
        text = content.strip()
        if not text or not all(48 <= byte <= 57 for byte in text):
            return self._stale_lockfile(f'its content is not a PID: {content!a}')
        pid = int(text)
        if pid <= 1 or pid in (os.getpid(), os.getppid()):
            return self._stale_lockfile(f'PID {pid} cannot be an earlier instance')
        return pid

    def _stale_lockfile(self, reason: str):
        """Log why the lockfile is not used (it is replaced when this process writes its own)."""
        debug(f"Lockfile {self.lock_file!a} treated as stale: {reason}")
        return None

    def process_problem(self, pid: int) -> 'str | None':
        """
        None when process 'pid' runs as this user and its command line runs this component
        (see cmdline_names_component()); otherwise why it is not signalled: it does not
        exist, it is another user's, it is another program, or '/proc' cannot be read.
        """
        proc_dir = os.path.join(proc_root, str(pid))
        try:
            with open(os.path.join(proc_dir, 'status'), 'rb') as status_file:
                status_lines = status_file.read(65536).splitlines()
            with open(os.path.join(proc_dir, 'cmdline'), 'rb') as cmdline_file:
                cmdline = cmdline_file.read(65536)
        except FileNotFoundError:
            return f'no process with PID {pid}'
        except OSError as os_err:
            return f'details of PID {pid} cannot be read: {str(os_err)!a}'
        uid_fields = None
        for line in status_lines:
            if line.startswith(b'Uid:'):
                uid_fields = line.split()[1:]
                break
        if not uid_fields:
            return f'no owner found for PID {pid}'
        own_uid = str(os.getuid()).encode()
        if any(field != own_uid for field in uid_fields[:2]):
            return f'PID {pid} belongs to UID {uid_fields[0].decode("ascii", "replace")!a}'
        args = [os.fsdecode(arg) for arg in cmdline.split(b'\0') if arg]
        if not cmdline_names_component(args, self.component_name):
            shown = ' '.join(args)[:120]
            return f"PID {pid} is not a {self.pretty_name} process: {shown!a}"
        return None

    def write_pid_to_lockfile(self):
        """Write current process PID to lockfile (a new file: whatever was at the name,
        a symlink for one, is removed first and never followed)."""
        if self.lock_file is None:
            return
        try:
            if os.path.lexists(self.lock_file):
                os.unlink(self.lock_file)
            fd = os.open(self.lock_file,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'w') as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                f.write(str(os.getpid()))
                f.flush()
                fcntl.flock(f, fcntl.LOCK_UN)
                debug(f'PID {os.getpid()} written to lockfile: {self.lock_file!a}')
        except (IOError, ValueError, PermissionError) as e:
            error(f'NON-FATAL: Problem writing PID to lockfile:')
            error(ascii(str(e)))

    def remove_lockfile(self):
        """Remove the lockfile if it exists."""
        if self.lock_file is None:
            return
        try:
            if os.path.lexists(self.lock_file):
                os.unlink(self.lock_file)
                debug(f'Lockfile removed: {self.lock_file!a}')
        except Exception as e:
            debug(f'NON-FATAL: Problem when trying to remove lockfile.')
            debug(ascii(str(e)))

    def terminate_process(self, pid):
        """
        Terminate a process by PID using progressively stronger signals.
        
        Args:
            pid: Process ID to terminate
            
        Raises:
            EnvironmentError: If process cannot be terminated
        """
        for sig in [signal.SIGTERM, signal.SIGKILL]:
            # Checked before each signal: the PID may have been given to another process.
            # Anything unexpected in the check means no signal: the lock is then stale, and
            # this process writes its own (a start is never blocked by it).
            try:
                problem = self.process_problem(pid)
            except Exception as check_err:
                problem = f'the check failed: {check_err!a}'
            if problem is not None and sig == signal.SIGTERM:
                debug(f"Not signalling PID {pid}, lockfile {self.lock_file!a} treated as "
                        f"stale: {problem}")
                return None
            if problem is not None:
                debug(f'PID {pid} ended or changed after SIGTERM, no SIGKILL: {problem}')
                return None
            try:
                process = psutil.Process(pid)
            except psutil.NoSuchProcess:
                debug(f'Process {pid} no longer exists')
                time.sleep(0.5)
                return None
                
            if process.status() == psutil.STATUS_ZOMBIE:
                debug(f'Process {pid} is already a zombie')
                time.sleep(0.5)
                return None
                
            debug(f'Sending signal {sig} to process {pid}')
            self.kill_fn(pid, sig)
            time.sleep(0.5)
            
        raise EnvironmentError(f'FATAL ERROR: Failed to close existing process with PID: {pid}')

    def handle_existing_process(self):
        """
        Check for existing process and terminate it if found.
        
        This ensures only one instance of the component runs at a time.
        """
        pid = self.get_pid_from_lockfile()
        if pid:
            debug(f'Lockfile names PID {pid}; closing it if it is a running '
                    f'{self.component_name} process...')
            self.terminate_process(pid)
        else:
            debug(f'No existing {self.component_name} process found')

    def set_process_name(self, process_name: str = None):
        """
        Set the process name visible in process lists.
        
        Args:
            process_name: Name to set, defaults to toshy-{component_name}-app
        """
        if process_name is None:
            process_name = f'toshy-{self.component_name}-app'
            
        try:
            with open('/proc/self/comm', 'w') as f:
                f.write(process_name)
            debug(f'Process name set to: {process_name}')
        except Exception as e:
            debug(f'NON-FATAL: Could not set process name: {str(e)!a}')

    def initialize(self):
        """
        Complete initialization: handle existing processes, write lockfile, set process name.
        
        Call this once at the start of your application.
        """
        debug(f'Initializing {self.pretty_name}...')
        self.handle_existing_process()
        self.write_pid_to_lockfile()
        self.set_process_name()
        debug(f'{self.pretty_name} initialization complete')

    def cleanup(self):
        """
        Manual cleanup method. Usually not needed due to signal handlers.
        """
        debug(f'Cleaning up {self.pretty_name}...')
        self.remove_lockfile()

# End of file #
