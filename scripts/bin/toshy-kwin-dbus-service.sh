#!/usr/bin/env bash


# Start Toshy Kwin D-Bus service, after terminating existing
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
TOSHY_KWIN="${TOSHY_CFG}/kwin-dbus-service"
FILE_NAME="toshy_kwin_dbus_service"

pkill -f "${FILE_NAME}"

# A pause for the stopped instance to end, kept here (the other three launchers have none):
# the KWin script setup started below asks the bus name whether the service already holds a
# window, and an old instance still holding the name would answer for this one, which then
# starts without a window and without the reload that would give it one.
sleep 0.5

# Resolve and activate the Toshy Python runtime (venv or external). With no usable runtime the
# helper says why; exit 79, which the unit lists in RestartPreventExitStatus (no restart loop).
# shellcheck disable=SC1091
source "$HOME/.config/toshy/scripts/toshy-runtime-env.sh" || exit 79

# start the script (unattached) that will deal with KWin script setup and kickstart
nohup "${TOSHY_PYTHON}" "${TOSHY_KWIN}/toshy_kwin_script_setup.py" &

# start the script that will create the D-Bus object/interface
# use "-u" option on Python to enable unbuffered output mode
exec "${TOSHY_PYTHON}" -u "${TOSHY_KWIN}/${FILE_NAME}.py"
