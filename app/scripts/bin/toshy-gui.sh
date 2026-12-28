#!/usr/bin/env bash


# Start Toshy GUI app after activating venv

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


# Set the process name for the Toshy Preferences GUI app launcher process
# echo "toshy-pref-stub" > /proc/$$/comm
# REMOVING: This seems to confuse systemd and cause error messages in the journal

# Resolve and activate the Toshy Python runtime (venv or external)
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1

script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-app-start.sh" || exit 1

# Original exec command before modularising toshy_gui app package:
# exec "${TOSHY_PYTHON}" "$HOME/.config/toshy/toshy_gui.py"

# Launch GUI app as a Python "module":
toshy_prepend_pythonpath "${TOSHY_PROGRAM_FOLDER}"
toshy_leave_start_folder || exit 1
toshy_run_app gui "Starting Toshy Preferences. An open window of the same version (GTK-4 or Tkinter) is replaced." \
    "${TOSHY_PYTHON}" -m toshy_gui "$@"
