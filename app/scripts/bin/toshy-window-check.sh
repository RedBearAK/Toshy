#!/usr/bin/env bash


# Run the Toshy window check module to show which window protocols the
# Wayland compositor offers, whether Toshy can use them, and the class and
# title of the focused window as they change

# shellcheck disable=SC2034
VERSION='20261225'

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

# Started from '/', so that no file in the folder the command was typed in is
# taken for a Python module (the options take no paths)
toshy_leave_start_folder || exit 1
exec "${TOSHY_PYTHON}" -m toshy_common.window_check "$@"
