#!/usr/bin/env python3
"""
toshy_installer/logout_delay.py

The installer's part for the question whether a user's background services end right at logout.
Only 'setup_toshy.py' uses this module. It is not a program, and it is not installed with Toshy.

systemd-logind keeps a user's service manager (user@.service) for 10 seconds after the user's last
logout (UserStopDelaySec in logind.conf, if systemd has it). A login to another desktop within that time
meets the old manager, with the variables of the previous desktop. With 0 it ends right at logout.

The setting holds for the whole computer, so it goes into a file of Toshy's own (DROP_IN_PATH), and
these rules hold:

  - The file is there: the answer was yes. An update brings it up to date without asking.
  - A no is remembered in the user's state folder, so that updates don't ask again.
  - A setting in anybody else's file is left alone, and so is a value that is not systemd's default.
  - systemd-logind is only ever reloaded. A restart can end the sessions that are running.
  - Where Game Mode is installed, nothing is asked: a switch between Game Mode and Desktop Mode is a
    logout and a login within a second, and the services go on through it only because of the delay.
  - Nothing here ends the install: a failure is reported, and the install goes on.

'run_elevated' is a function of the installer that runs a command list with admin rights and returns
what subprocess.run() does.
"""
__version__ = '20261229'

import os
import re
import glob
import shutil
import subprocess

from subprocess import DEVNULL, PIPE

from toshy_common import gamescope_session
from toshy_common.logger import error, warn

# What 'setup_toshy.py' may use
__all__ = ['OPTION', 'NOTHING', 'file_is_there', 'decide', 'carry_out', 'remove', 'remove_commands', 'forget_no']

OPTION                  = '--end-services-at-logout'
UNIT                    = 'systemd-logind.service'
DEFAULT_DELAY_USEC      = 10 * 1000 * 1000
NEVER_USEC              = 2 ** 64 - 1
QUERY_TIMEOUT_S         = 10

# What decide() found: what carry_out() has to do
APPLY                   = 'apply'
REMOVE                  = 'remove'
NOTHING                 = 'nothing'

# Paths, module-level so that tests can point them at a scratch folder.
DROP_IN_PATH            = '/etc/systemd/logind.conf.d/50-toshy-user-stop-delay.conf'
# As systemd reads them: the main file is the weakest. Of the files in the folders '*.conf.d' the
# last by name counts, and a file hides those of the same name in the folders after it.
MAIN_CONF_PATHS         = ('/etc/systemd/logind.conf', '/run/systemd/logind.conf',
                            '/usr/local/lib/systemd/logind.conf', '/usr/lib/systemd/logind.conf',
                            '/lib/systemd/logind.conf')

DROP_IN_TEXT            = (
    '# Written by the Toshy installer: the background services of a user end right at logout,\n'
    '# not 10 seconds later. The next Toshy install overwrites changes made here. To set another\n'
    "# time, use a file with a later name, such as '90-local.conf': it wins over this one.\n"
    '# The Toshy uninstaller removes this file.\n'
    '[Login]\n'
    'UserStopDelaySec=0\n'
)
# At the end of the file when the installer made the folder too, so that the uninstall may remove it
FOLDER_NOTE             = '# The folder of this file was made by the Toshy installer too.\n'

SECTION_RGX             = re.compile(r'\s*\[(.*)\]\s*$')
SETTING_RGX             = re.compile(r'\s*UserStopDelaySec\s*=')


def _state_file_path():
    """Where a no is remembered: beside the installer's other notes, which an update keeps."""
    state_home = os.environ.get('XDG_STATE_HOME', '')
    if not os.path.isabs(state_home):
        state_home = os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(state_home, 'toshy', 'toshy-end-services-at-logout')


def _no_is_remembered():
    try:
        with open(_state_file_path(), 'r', encoding='utf-8', errors='replace') as state_file:
            return state_file.read(100).strip() == 'no'
    except OSError:
        return False


def _remember_no():
    state_path = _state_file_path()
    try:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, 'w', encoding='utf-8') as state_file:
            state_file.write('no\n')
    except OSError as os_err:
        error(f"Could not write the file {state_path!a}, so the next update asks again: {os_err.strerror}")


def forget_no():
    """Forget a remembered no (after a yes, and at the uninstall)."""
    try:
        os.unlink(_state_file_path())
    except FileNotFoundError:
        pass
    except OSError as os_err:
        error(f"Could not remove the file {_state_file_path()!a}: {os_err.strerror}")


def _query(cmd_lst):
    """What a command prints that only reads something, or None when it fails or is not there."""
    try:
        result = subprocess.run(cmd_lst, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, universal_newlines=True,
                                errors='replace', timeout=QUERY_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _unit_property(name):
    """A property of systemd-logind's unit, or None."""
    for line in (_query(['systemctl', 'show', UNIT, '-p', name]) or '').splitlines():
        if line.startswith(f'{name}='):
            return line.split('=', 1)[1].strip()
    return None


def _delay_in_use():
    """The delay that systemd-logind uses now, in microseconds. None when there is no answer:
    systemd-logind doesn't run (elogind has the same name on the bus, and is not asked), or it is
    older than the setting and doesn't know the property."""
    if _unit_property('ActiveState') != 'active':
        return None
    answer = (_query(['busctl', 'get-property', 'org.freedesktop.login1', '/org/freedesktop/login1',
                        'org.freedesktop.login1.Manager', 'UserStopDelayUSec']) or '').split()
    if len(answer) == 2 and answer[0] == 't' and answer[1].isdigit():
        return int(answer[1])
    return None


def _delay_words(delay_usec):
    if delay_usec == 0:
        return 'right at logout'
    if delay_usec >= NEVER_USEC:
        return 'not at all after a logout'
    return f'{delay_usec / 1000000:g} seconds after the last logout'


def _sets_the_delay(file_path):
    """Whether a logind config file has the setting. One that can't be read counts as without."""
    in_login = False
    try:
        with open(file_path, 'r', encoding='utf-8', errors='replace') as conf_file:
            for line in conf_file:
                section = SECTION_RGX.match(line)
                if section:
                    in_login = section.group(1) == 'Login'
                elif in_login and SETTING_RGX.match(line):
                    return True
    except OSError:
        pass
    return False


def _others_with_the_setting():
    """The files of others that have the setting, the strongest one last."""
    drop_ins = {}
    for main_path in reversed(MAIN_CONF_PATHS):
        for file_path in glob.glob(os.path.join(glob.escape(f'{main_path}.d'), '*.conf')):
            drop_ins[os.path.basename(file_path)] = file_path
    main_path = next((path for path in MAIN_CONF_PATHS if os.path.exists(path)), None)
    in_order = ([main_path] if main_path else []) + [drop_ins[name] for name in sorted(drop_ins)]
    return [path for path in in_order if path != DROP_IN_PATH and _sets_the_delay(path)]


def file_is_there():
    """Whether Toshy's file is there. A link of that name is somebody else's."""
    return os.path.isfile(DROP_IN_PATH) and not os.path.islink(DROP_IN_PATH)


def _read_drop_in():
    """The text of Toshy's file, or None when it is missing or can't be read."""
    try:
        with open(DROP_IN_PATH, 'r', encoding='utf-8', errors='replace') as drop_in_file:
            return drop_in_file.read()
    except OSError:
        return None


def _drop_in_is_right():
    try:
        mode_is_right = os.stat(DROP_IN_PATH).st_mode & 0o777 == 0o644
    except OSError:
        return False
    return mode_is_right and _read_drop_in() in (DROP_IN_TEXT, DROP_IN_TEXT + FOLDER_NOTE)


def _cannot_be_written():
    """Whether the config folder is on a read-only file system, or Toshy's file is a link, which
    somebody else made."""
    folder = os.path.dirname(DROP_IN_PATH)
    while not os.path.isdir(folder):
        folder = os.path.dirname(folder)
    try:
        read_only = bool(os.statvfs(folder).f_flag & os.ST_RDONLY)
    except OSError:
        read_only = True
    return read_only or os.path.islink(DROP_IN_PATH)


def decide(init_system, pre_answer, ask):
    """What this run does about the setting: APPLY, REMOVE or NOTHING. Asks when that is open, and
    changes nothing on the system. 'pre_answer' is True, False or None (not given), and ask()
    returns the same, None when it got no answer."""
    delay_usec = _delay_in_use() if init_system == 'systemd' else None
    reason = None
    if delay_usec is None:
        reason = 'systemd-logind is not running here, or does not have this setting'
    elif _cannot_be_written():
        reason = f"'{DROP_IN_PATH}' cannot be written here"
    if reason:
        if pre_answer is not None:
            print()
            print(f"'{OPTION}' has no effect: {reason}.")
        return NOTHING

    if file_is_there():
        return REMOVE if pre_answer is False else APPLY
    if pre_answer is False:
        _remember_no()
        print()
        print(f"'{OPTION}=no': nothing to change. Background services of a user end "
                f'{_delay_words(delay_usec)}.')
        return NOTHING

    others = _others_with_the_setting()
    if others:
        if pre_answer:
            print()
            print(f"'{OPTION}=yes' has no effect: the time is already set in '{others[-1]}'.")
        return NOTHING

    if pre_answer:
        if gamescope_session.installed_traces():
            print()
            warn('Game Mode is installed here: with this setting, a switch between Game Mode and '
                    'Desktop Mode ends all background services.')
    else:
        if delay_usec != DEFAULT_DELAY_USEC or gamescope_session.installed_traces():
            return NOTHING
        if _no_is_remembered():
            return NOTHING
        pre_answer = ask()
        if pre_answer is None:
            return NOTHING
        if not pre_answer:
            _remember_no()
            return NOTHING
    return APPLY


def _run_step(run_elevated, cmd_lst, what, **kwargs):
    """One command with admin rights. True when it worked; else what went wrong is printed."""
    try:
        result = run_elevated(cmd_lst, stderr=PIPE, **kwargs)
    except (OSError, subprocess.SubprocessError) as run_err:
        error(f'Problem {what}: {run_err!a}')
        return False
    if result.returncode != 0:
        problem = (result.stderr or b'').decode('utf-8', errors='replace').strip()
        error(f'Problem {what} (exit status {result.returncode}): {problem[:300]!a}')
        return False
    return True


def _write_drop_in(run_elevated):
    """Write Toshy's file, and its folder when it is missing. True when it is right afterwards."""
    folder = os.path.dirname(DROP_IN_PATH)
    drop_in_text = DROP_IN_TEXT
    if not os.path.isdir(folder):
        if not _run_step(run_elevated, ['mkdir', '-p', '-m', '0755', folder], f"making the folder '{folder}'"):
            return False
        drop_in_text += FOLDER_NOTE
    elif FOLDER_NOTE in (_read_drop_in() or ''):
        drop_in_text += FOLDER_NOTE
    # The mode is set afterwards, because the user's umask can reach a command run with 'sudo'
    what = f"writing the file '{DROP_IN_PATH}'"
    if not (_run_step(run_elevated, ['tee', DROP_IN_PATH], what, input=drop_in_text.encode(), stdout=DEVNULL)
            and _run_step(run_elevated, ['chmod', '0644', DROP_IN_PATH], what)):
        return False
    # A new folder in '/etc/systemd' gets the general type of '/etc', not the one the SELinux policy names
    restorecon_path = shutil.which('restorecon') or shutil.which('restorecon', path='/usr/sbin:/sbin')
    if restorecon_path:
        _run_step(run_elevated, [restorecon_path, folder, DROP_IN_PATH],
                    f"setting the SELinux label of the file '{DROP_IN_PATH}'")
    if not _drop_in_is_right():
        error(f"The file '{DROP_IN_PATH}' does not hold what was written.")
        return False
    return True


def _reload_logind(run_elevated):
    """Have systemd-logind read its files again. False when it can't, or when that failed."""
    if _unit_property('CanReload') != 'yes':
        return False
    return _run_step(run_elevated, ['systemctl', 'reload', UNIT], 'reloading systemd-logind')


def carry_out(decision, run_elevated):
    """Do what decide() returned, and print what holds then."""
    if decision == REMOVE:
        if remove(run_elevated):
            _remember_no()
        return
    if decision != APPLY:
        return

    forget_no()
    file_was_right = _drop_in_is_right()
    if not file_was_right and not _write_drop_in(run_elevated):
        warn('Background services of a user do not end right at logout. Toshy works without that.')
        return
    if file_was_right and _delay_in_use() == 0:
        print('Background services of a user end right at logout. Already set.')
        return
    others = _others_with_the_setting()
    overriding = [path for path in others if os.path.dirname(path).endswith('.d')
                    and os.path.basename(path) > os.path.basename(DROP_IN_PATH)]
    reloaded = _reload_logind(run_elevated)
    delay_usec = _delay_in_use()
    if delay_usec == 0:
        print('Background services of a user now end right at logout.')
    elif overriding:
        warn(f"Another file overrides Toshy's '{DROP_IN_PATH}': '{overriding[-1]}'.")
    elif reloaded and delay_usec is not None:
        warn(f"Something overrides Toshy's '{DROP_IN_PATH}': background services end "
                f'{_delay_words(delay_usec)}.')
    else:
        print('Background services of a user end right at logout from the next start of this computer on.')


def remove(run_elevated):
    """Remove Toshy's file, and its folder when the installer made it and it is empty. Print what
    holds then. True when the file is gone."""
    folder = os.path.dirname(DROP_IN_PATH)
    folder_is_ours = FOLDER_NOTE in (_read_drop_in() or '')
    if not _run_step(run_elevated, ['rm', '-f', DROP_IN_PATH], f"removing the file '{DROP_IN_PATH}'"):
        return False
    print(f"Removed the file '{DROP_IN_PATH}'.")
    try:
        if folder_is_ours and not os.listdir(folder):
            _run_step(run_elevated, ['rmdir', folder], f"removing the folder '{folder}'")
    except OSError:
        pass        # not readable, or gone already
    reloaded = _reload_logind(run_elevated)
    delay_usec = _delay_in_use()
    if delay_usec is not None and (reloaded or delay_usec != 0):
        print(f'Background services of a user now end {_delay_words(delay_usec)}.')
    else:
        print('Background services of a user end right at logout until the next start of this computer.')
    return True


def remove_commands():
    """The commands that remove the file by hand, for who keeps it at the uninstall."""
    return [f"sudo rm '{DROP_IN_PATH}'", 'sudo systemctl reload systemd-logind']

# End of file #
