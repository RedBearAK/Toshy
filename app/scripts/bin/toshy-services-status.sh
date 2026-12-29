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


show_config_session_monitor() {
    local session_monitor
    session_monitor="$(pgrep -u "$UID" -f 'python -I -u .*/toshy-session-monitor-no-systemd\.py --pid=' 2>/dev/null)"
    echo "Session monitor of 'toshy-config-start': ${session_monitor:+running, process }${session_monitor:-not running}"
}


# Check if systemd is actually the init system
if [[ $(ps -p 1 -o comm=) == "systemd" ]]; then
    # systemd is the init system, proceed
    :
else
    # systemd is NOT the init system, exit with message
    echo "Init system is not 'systemd'..."
    show_config_session_monitor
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
    show_config_session_monitor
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
SESSION_ENV_SCRIPT="$HOME/.config/toshy/app/scripts/tshysvc-session-env"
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

# The KWin D-Bus service, which only goes on running where the window manager is 'kwin_wayland':
# while Toshy's KWin script has not reported a window to it, the keymapper passes all keys through
# unchanged. Say so once the service is older than KWIN_WAIT_SECS (the first window normally comes
# within a second or so, a little later at a login). One question with a time limit, which never
# starts the service; without a clear answer nothing is said.
KWIN_UNIT='toshy-kwin-dbus.service'
KWIN_WAIT_SECS=30
kwin_age=''
if systemctl --user is-active "$KWIN_UNIT" >/dev/null 2>&1; then
    kwin_pid="$(systemctl --user show -p MainPID "$KWIN_UNIT" 2>/dev/null)"
    kwin_age="$(ps -o etimes= -p "${kwin_pid#MainPID=}" 2>/dev/null)"
fi
if (( kwin_age >= KWIN_WAIT_SECS )); then
    kwin_reply="$(timeout -k 1 3 busctl --user --auto-start=no call \
        org.toshy.Plasma /org/toshy/Plasma org.toshy.Plasma GetActiveWindow 2>/dev/null)"
    # A window title cannot look like this: 'busctl' puts a backslash before a quote in a string
    if [[ "$kwin_reply" == *' "has_window" b false'* ]]; then
        kwin_line="WAITING: Toshy's KWin script has not reported a window to '${KWIN_UNIT}' yet, and"
        kwin_line+=" keys are not remapped until it does; focus another window, and if this line stays,"
        kwin_line+=" run 'toshy-services-restart' and look again after ${KWIN_WAIT_SECS} seconds ('toshy-services-log' shows the loading of the script)"
        printf '%s\n' "$kwin_line"
        echo "--------------------------------------------------------------------------------"
    fi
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
