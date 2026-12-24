#!/usr/bin/env bash


# Start Toshy Polo D-Bus service, after terminating existing
# processes and activating Python virtual environment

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

TOSHY_CFG="${HOME}/.config/toshy"
TOSHY_POLO="${TOSHY_CFG}/polo-dbus-service"
FILE_NAME="toshy_polo_dbus_service"

pkill -f "${FILE_NAME}"

# No pause for the stopped instance to end: the service asks for its bus name without
# replacing the owner, so while an old instance still holds the name this one waits in the
# bus's queue and takes the name when the old one's connection closes.

# Resolve and activate the Toshy Python runtime (venv or external). With no usable runtime the
# helper says why; exit 79, which the unit lists in RestartPreventExitStatus (no restart loop).
# shellcheck disable=SC1091
source "$HOME/.config/toshy/scripts/toshy-runtime-env.sh" || exit 79

# start the script that will create the D-Bus object/interface
# use "-u" option on Python to enable unbuffered output mode
exec "${TOSHY_PYTHON}" -u "${TOSHY_POLO}/${FILE_NAME}.py"

# End of file #
