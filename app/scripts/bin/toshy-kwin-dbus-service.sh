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

FILE_NAME="toshy_kwin_dbus_service"

# Resolve and activate the Toshy Python runtime (venv or external). With no usable runtime the
# helper says why; exit 79, which the unit lists in RestartPreventExitStatus (no restart loop).
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 79

# Stop an earlier instance, by its whole command line (also one that an older version started),
# only now: the check of the runtime above can take a while, and a second start in that time
# would find nothing to stop yet. Without the helper the service still starts.
script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-stop-earlier.sh" &&
    toshy_stop_earlier_service "kwin-dbus-service/${FILE_NAME}.py"

# No pause after the stop, and no KWin script setup started here: the service waits in the
# bus's queue while an old instance still holds its bus name, and only once it has the name
# does it have KWin load the KWin script (whose first report then reaches the new instance).
# It starts the setup itself, when that brings no report.

# start the script that will create the D-Bus object/interface
# use "-u" option on Python to enable unbuffered output mode
exec "${TOSHY_PYTHON}" -u "${TOSHY_PROGRAM_FOLDER}/kwin-dbus-service/${FILE_NAME}.py"
