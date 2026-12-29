__version__ = '20261226'

# Where Toshy's two folders are: their one definition for the Python code. The shell scripts have
# theirs in 'scripts/toshy-runtime-env.sh' (TOSHY_CONFIG_FOLDER and TOSHY_PROGRAM_FOLDER); the two
# must agree.
#
#   config folder:  what belongs to the user: 'toshy_config.py', the preferences database and the
#                   Python environment ('.venv')
#   program folder: 'app' in the config folder, a copy of 'app' in the repository: Toshy's own
#                   files, which every install replaces ('toshy_common', 'scripts', 'assets', ...)
#
# The systemd units, the login entries, the commands in '~/.local/bin' and the 'source' lines of the
# shell scripts name the scripts by hand, as '~/.config/toshy/app/scripts/...'. All other
# code asks for the folder it means here; 'tests/test_toshy_folders.py' lists the files that still
# name a folder themselves.
#
# 'scripts' in the config folder is a link to the program folder's 'scripts'. The installer makes it
# only for the users' own launchers and habits, from when the scripts were there. Nothing of Toshy's
# own goes through it ('tests/test_direct_script_paths.py'). It is deprecated since January 2027 and
# goes later that year; but commands and units installed by v26.12.5 or older lead through it until
# an update has made them again, so that has to come right after the new files first.
#
# A module that only needs its neighbours finds them from its own path ('__file__') instead.
#
# The D-Bus services and the installer import this early, so it keeps to the standard library and
# has no side effects at import.

import os


def config_folder(home_dir: 'str | None' = None) -> 'str':
    """The user's config folder, in 'home_dir' or, without it, in the home of this user"""
    return os.path.join(home_dir or os.path.expanduser('~'), '.config', 'toshy')


def program_folder(config_folder_path: 'str | None' = None) -> 'str':
    """The folder with Toshy's own files that belongs to 'config_folder_path' or, without it, to
    config_folder()"""
    return os.path.join(config_folder_path or config_folder(), 'app')


# End of file #
