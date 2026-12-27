#!/usr/bin/env bash


# Restart the Toshy manual script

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


"$HOME/.local/bin/toshy-config-stop"

# No pause: 'toshy-config-start' stops the services and any keymapper again itself, and the
# keymapper retries a grab that the stopped one still holds.
exec "$HOME/.local/bin/toshy-config-start" --background
