#!/usr/bin/env bash


# Show the status of the Toshy systemd services (session monitor and config).

# Check if the script is being run as root
if [[ $EUID -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# # Check if $USER and $HOME environment variables are not empty
# if [[ -z $USER ]] || [[ -z $HOME ]]; then
#     echo "\$USER and/or \$HOME environment variables are not set. We need them."
#     exit 1
# fi


# Check if systemd is actually the init system
if [[ $(ps -p 1 -o comm=) == "systemd" ]]; then
    # systemd is the init system, proceed
    :
else
    # systemd is NOT the init system, exit with message
    echo "Init system is not 'systemd'..."
    exit 0
fi


# Get out of here if systemctl is not available
if command -v systemctl >/dev/null 2>&1; then
    # systemctl is installed, proceed
    :
else
    # no systemctl found, exit silently
    exit 0
fi

# This script is pointless if the system doesn't support "user" systemd services (e.g., CentOS 7)
if ! systemctl --user list-unit-files &>/dev/null; then
    echo "ERROR: Systemd user services are probably not supported here."
    echo
    exit 1
fi


export SYSTEMD_PAGER=""

echo -e "\nCurrent status of Toshy systemd services..."
echo "--------------------------------------------------------------------------------"

# The session environment gate ('toshy-session-env.service'): while it waits, the other units
# wait behind it. Say so first, with what it waits for (one look by its script, no waiting).
# An install from before the gate has neither the unit nor the script: nothing is said.
SESSION_ENV_UNIT='toshy-session-env.service'
SESSION_ENV_SCRIPT="$HOME/.config/toshy/scripts/tshysvc-session-env"
gate_state="$(systemctl --user is-active "$SESSION_ENV_UNIT" 2>/dev/null)"
if [[ "$gate_state" == 'activating' ]]; then
    gate_text='(its script could not be asked what is missing)'
    if [[ -x "$SESSION_ENV_SCRIPT" ]]; then
        if command -v timeout >/dev/null 2>&1; then
            gate_text="$(timeout -k 1 10 "$SESSION_ENV_SCRIPT" --check 2>/dev/null)"
        else
            gate_text="$("$SESSION_ENV_SCRIPT" --check 2>/dev/null)"
        fi
    fi
    gate_line="WAITING: the Toshy services wait for the desktop session ('${SESSION_ENV_UNIT}'"
    gate_line+=" is still activating) and start by themselves when it arrives;"
    printf '%s\n' "${gate_line} ${gate_text:-(no answer from its script)}"
    echo "--------------------------------------------------------------------------------"
fi
if [[ -f "$HOME/.config/systemd/user/${SESSION_ENV_UNIT}" ]] \
        || systemctl --user cat "$SESSION_ENV_UNIT" >/dev/null 2>&1; then
    # Not enabled for login: the units below pull it in at their start.
    systemctl --user status "$SESSION_ENV_UNIT"
    echo "--------------------------------------------------------------------------------"
fi

systemctl --user status toshy-cosmic-dbus.service

echo "--------------------------------------------------------------------------------"

systemctl --user status toshy-polo-dbus.service

echo "--------------------------------------------------------------------------------"

systemctl --user status toshy-kwin-dbus.service

echo "--------------------------------------------------------------------------------"

systemctl --user status toshy-wlroots-dbus.service

echo "--------------------------------------------------------------------------------"

systemctl --user status toshy-session-monitor.service

echo "--------------------------------------------------------------------------------"

systemctl --user status toshy-config.service

echo "--------------------------------------------------------------------------------"

# The start notice runs from the first start of the config service on (it is not enabled).
systemctl --user status toshy-start-notice.service

echo "--------------------------------------------------------------------------------"

cat <<EOF
Use 'toshy-services-disable' to disable Toshy services autostart at login.
Use 'toshy-services-enable' to (re)enable Toshy services autostart at login.
Use 'toshy-systemd-remove' to uninstall/remove Toshy services.
Use 'toshy-systemd-setup' to install/reinstall Toshy services.

EOF
