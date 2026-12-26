#!/usr/bin/env bash


# Start the Toshy manual script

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

# The start splash of an earlier config-only start, if one still shows (see below), stopped
# before the keymapper: it would show 'did not start' for the keymapper stopped here. Matched
# by the end of its command line ('<python> -I -u <path> --pid=<pid>'), so that a program with
# the file open is not signalled; not by the interpreter, which an external runtime's wrapper
# can name otherwise. The same pattern is in 'toshy-config-start-verbose',
# 'toshy-config-stop', 'tshysvc-config' and 'toshy_common/keycheck.py' (a test compares them).
pkill -u "$UID" -f '/scripts/toshy-config-start-notice\.py --pid=[0-9]+$'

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
source "$HOME/.config/toshy/scripts/toshy-runtime-env.sh" || exit 1

# The keymapper finds "toshy_common" for the config file with this. The default config file puts
# its folder on the path itself, but a config file from another Toshy version may look elsewhere.
toshy_prepend_pythonpath "${TOSHY_PROGRAM_FOLDER}"

# overcome a possible strange and rare problem connecting to X display
if command -v xhost &> /dev/null; then
    if [[ "$XDG_SESSION_TYPE" == "x11" ]]; then
        xhost +local:
    fi
fi

if command -v xwaykeyz >/dev/null 2>&1; then
    # The start splash ('start_splash' preference): a program beside the keymapper, never
    # between it and its output. It is given the process id the keymapper gets here ('exec'
    # keeps the shell's '$$') and only reads /proc. Started from a subshell, so it is not a
    # child of the keymapper, with no input; the keymapper's stdout and stderr are not
    # touched, and nothing here waits for it. Missing or failing, it changes nothing.
    start_notice="${TOSHY_PROGRAM_FOLDER}/scripts/toshy-config-start-notice.py"
    if [[ -n "${TOSHY_PYTHON:-}" ]] && [[ -f "$start_notice" ]]; then
        ( cd / && exec "${TOSHY_PYTHON}" -I -u "$start_notice" --pid="$$" </dev/null & )
    fi
    exec xwaykeyz -w -c "${TOSHY_CONFIG_FOLDER}/toshy_config.py"
else
    echo -e "The \"xwaykeyz\" command was not found in: \n$PATH."
    echo "Toshy config cannot be loaded until \"xwaykeyz\" is available."
    exit 1
fi
