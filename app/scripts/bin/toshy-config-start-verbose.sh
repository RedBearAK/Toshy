#!/usr/bin/env bash


# Start the Toshy manual script, with verbose output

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

"$HOME/.local/bin/toshy-services-stop"

# The start splash of a config-only start, if one still shows, stopped before the keymapper:
# it would show 'did not start' for the keymapper stopped here.
script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-stop-earlier.sh" && toshy_stop_config_start_splash
# The session monitor of an earlier start. This start has none: it ends with its terminal.
toshy_stop_session_monitor

pkill -f "bin/xwaykeyz"
pkill -f "bin/keyszer"
# systemctl stop xkeysnail.service
pkill -f "bin/xkeysnail"

############################  COMPANION D-BUS SERVICES  #####################################

# start KWIN D-Bus service in case we are using kwin_wayland (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-kwin-dbus-service" >/dev/null 2>&1 &

# start COSMIC D-Bus service in case we are using cosmic-comp (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-cosmic-dbus-service" >/dev/null 2>&1 &

# start Polo D-Bus service in case we are using the Polo compositor (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-polo-dbus-service" >/dev/null 2>&1 &

# start Wlroots D-Bus service in case we are using a wlroots-based WM (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-wlroots-dbus-service" >/dev/null 2>&1 &


# No pause for the D-Bus services started above: the keymapper waits for its window context
# service itself (it asks again every 0.25 s for the first 5 s, then every 3 s, and logs the
# wait only past 1 s).

# Resolve and activate the Toshy Python runtime (venv or external)
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1

# The keymapper finds "toshy_common" for the config file with this. The default config file puts
# its folder on the path itself, but a config file from another Toshy version may look elsewhere.
toshy_prepend_pythonpath "${TOSHY_PROGRAM_FOLDER}"

# overcome a possible strange and rare problem connecting to X display
if command -v xhost &> /dev/null; then
    if [[ "$XDG_SESSION_TYPE" == "x11" ]]; then
        xhost +local:
    fi
fi

# Start keymapper (xwaykeyz or keyszer) with verbose flag [-v] and anti-buffering flag [--flush]
if command -v xwaykeyz >/dev/null 2>&1; then
    xwaykeyz --flush -w -v -c "${TOSHY_CONFIG_FOLDER}/toshy_config.py"
else
    echo -e "The \"xwaykeyz\" command was not found in: \n$PATH."
    echo "Toshy config cannot be loaded until \"xwaykeyz\" is available."
    exit 1
fi
