#!/usr/bin/env bash


# Start the config service, then the session monitor service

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


echo -e "\nStarting Toshy systemd services..."

# A D-Bus service that ran out of starts (its unit's start limit) stays failed, and systemd
# refuses a new start until the limit's interval has passed. Clear that, so a start by hand
# always starts them.
systemctl --user reset-failed toshy-cosmic-dbus.service toshy-polo-dbus.service \
    toshy-kwin-dbus.service toshy-wlroots-dbus.service >/dev/null 2>&1

systemctl --user start toshy-cosmic-dbus.service
sleep 0.1
systemctl --user start toshy-polo-dbus.service
sleep 0.1
systemctl --user start toshy-kwin-dbus.service
sleep 0.1
systemctl --user start toshy-wlroots-dbus.service
sleep 0.1
systemctl --user start toshy-config.service
sleep 0.1
systemctl --user start toshy-session-monitor.service

# The units' start condition skips the config service in a gamescope session ("Game Mode")
# without a word on this terminal: say so here. The check leaves the marker when it refuses.
if [[ "$(systemctl --user is-active toshy-config.service 2>/dev/null)" == "inactive" \
        && -n "${XDG_RUNTIME_DIR}" && -f "${XDG_RUNTIME_DIR}/toshy-gamescope-refusal" ]]; then
    echo -e "\nThe config service did not start: this looks like a gamescope session ('Game Mode')." \
            "\nToshy starts at the next login to a desktop session ('toshy-services-log' shows why)."
fi

# The keymapper's problem with ignoring the first modifier key press after startup
# was fixed in 'xwaykeyz' 1.5.4, so we don't need to have these reminders anymore!
# echo -e "\nToshy systemd services restarted.\n\nRemember to tap a modifier key before trying shortcuts!\n"
echo -e "\nToshy systemd services restarted.\n"
sleep 0.1
