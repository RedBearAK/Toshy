#!/usr/bin/env bash


# Stop the Toshy manual script

# Check if the script is being run as root
if [[ $EUID -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $USER and $HOME environment variables are not empty
if [[ -z $USER ]] || [[ -z $HOME ]]; then
    echo "\$USER and/or \$HOME environment variables are not set. We need them."
    exit 1
fi

echo "Stopping Toshy manual config script..."

# The start splash of a config-only start, if one still shows, stopped first: stopped after
# the keymapper, it could show 'did not start' for this stop (the pattern is the one in
# 'toshy-config-start').
pkill -u "$UID" -f '/scripts/toshy-config-start-notice\.py --pid=[0-9]+$'

# A 'toshy-config-start' shell still in its pause before it becomes the keymapper ('exec'),
# stopped before the keymapper so that it cannot start a new one after this stop. Matched by
# its whole command line, 'bash <path>/toshy-config-start' (the command run by name or path:
# from a terminal, by 'toshy-config-restart' through 'nohup', by the login autostart) or
# 'bash <path>/toshy-config-start.sh' (the script itself), the path without spaces: a program
# that has the file open, a shell whose '-c' string names it, or a file with a longer name is
# not signalled.
pkill -u "$UID" -f '^([^ ]*/)?bash ([^ -][^ ]*/)?toshy-config-start(\.sh)?$'

pkill -f "/bin/keyszer"
pkill -f "/bin/xwaykeyz"
# This also kills config process of systemd service. Should avoid:
# pkill -f "toshy_config"
