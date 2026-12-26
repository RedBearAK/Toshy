__version__ = '20261225'

# Where Toshy's two folders are: their one definition for the Python code. The shell scripts have
# theirs in 'scripts/toshy-runtime-env.sh' (TOSHY_CONFIG_FOLDER and TOSHY_PROGRAM_FOLDER); the two
# must agree.
#
#   config folder:  what belongs to the user: 'toshy_config.py', the preferences database and the
#                   Python environment ('.venv')
#   program folder: Toshy's own files, which every install replaces: 'toshy_common', 'scripts',
#                   'assets', 'desktop-files' and the rest of what the installer copies
#
# They are one folder now. Code asks for the one it means, so that little else than this file and
# the shell one changes when they become two. 'tests/test_toshy_folders.py' lists the files that
# still name the folder themselves; the systemd units and the commands use its 'scripts' folder.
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
    return config_folder_path or config_folder()


# End of file #
