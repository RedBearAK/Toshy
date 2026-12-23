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

pkill -f "/bin/keyszer"
pkill -f "/bin/xwaykeyz"
pkill -f "toshy-config-start"
# This also kills config process of systemd service. Should avoid:
# pkill -f "toshy_config"
