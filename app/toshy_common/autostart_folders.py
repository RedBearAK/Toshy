__version__ = '20261229'

# Where Toshy's login (autostart) entries go: the one definition for the Python code. The shell
# scripts have theirs in 'scripts/toshy-autostart-folders.sh'; the two must agree
# ('tests/test_autostart_folders.py' compares them).
#
# A desktop reads '$XDG_CONFIG_HOME/autostart', which is '~/.config/autostart' nearly everywhere.
# Q4OS sets the variable to '~/.configtde' in its Trinity session only, so a program outside that
# session (over ssh, in another desktop) does not see it there.
#
# Entries are always written to and removed from the whole list, so that no folder is left with an
# entry that another one lacks. Whether an entry is wanted is never read from the folders, but from
# the user's preferences.
#
# The installer imports this early, so it keeps to the standard library and has no side effects at
# import.

import os


def _is_below(path: 'str', folder: 'str') -> 'bool':
    """Whether 'path' is inside 'folder', links resolved. Neither has to exist."""
    return os.path.realpath(path).startswith(os.path.realpath(folder).rstrip('/') + '/')


def autostart_folders(home_dir: 'str | None' = None, environ=None) -> 'list[str]':
    """This user's autostart folders, which may not exist yet, each one once:
        '~/.config/autostart', always and first
        '$XDG_CONFIG_HOME/autostart', when that is an absolute path. Not the private folder of a
            snap or a Flatpak app (a terminal, say), which no desktop reads
        '~/.configtde/autostart' (Trinity on Q4OS), when it is there"""
    home_dir    = home_dir or os.path.expanduser('~')
    config_home = (os.environ if environ is None else environ).get('XDG_CONFIG_HOME', '')
    candidates  = [os.path.join(home_dir, '.config', 'autostart')]
    if os.path.isabs(config_home) and not any(
            _is_below(config_home, os.path.join(home_dir, *sandbox))
            for sandbox in (('snap',), ('.var', 'app'))):
        candidates.append(os.path.join(config_home, 'autostart'))
    trinity_folder = os.path.join(home_dir, '.configtde', 'autostart')
    if os.path.isdir(trinity_folder):
        candidates.append(trinity_folder)

    folders, real_paths = [], set()
    for folder in candidates:
        if os.path.realpath(folder) not in real_paths:
            real_paths.add(os.path.realpath(folder))
            folders.append(folder)
    return folders


# End of file #
