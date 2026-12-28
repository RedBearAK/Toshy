#!/usr/bin/env bash
# shellcheck disable=SC2034
VERSION='20261225'


# Run the Toshy keycheck module: interactively show the identity of
# each key pressed, and what remapped it (modmap/multi-purpose modmap).
# WARNING: Stops the Toshy services; the tool explains and asks first.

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

exec "${TOSHY_PYTHON}" "${TOSHY_PROGRAM_FOLDER}/toshy_common/keycheck.py" "$@"
