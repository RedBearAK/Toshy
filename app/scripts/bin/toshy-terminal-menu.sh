#!/usr/bin/env bash
# shellcheck disable=SC2034
VERSION='20261225'


# Run the Toshy terminal menu: a terminal-based counterpart to the tray
# icon menu, for systems without GTK or with misbehaving tray menus.
# Shows live service status and allows changing all Toshy preferences.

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


# Resolve and activate the Toshy Python runtime (venv or external)
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1

# Need PYTHONPATH update to allow absolute imports from "toshy_common" package
toshy_prepend_pythonpath "${TOSHY_PROGRAM_FOLDER}"

exec "${TOSHY_PYTHON}" \
    "${TOSHY_PROGRAM_FOLDER}/toshy_common/terminal_menu/tmenu_main.py" "$@"
