#!/usr/bin/env bash


# Disable the Toshy services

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


echo -e "\nRe-enabling Toshy systemd services..."

# No pauses between the units: 'systemctl --user reenable' changes the unit links and reloads
# the user manager before it returns.
systemctl --user reenable toshy-cosmic-dbus.service
systemctl --user reenable toshy-polo-dbus.service
systemctl --user reenable toshy-kwin-dbus.service
systemctl --user reenable toshy-wlroots-dbus.service
systemctl --user reenable toshy-config.service
systemctl --user reenable toshy-session-monitor.service

echo -e "\nToshy systemd services re-enabled.\n"
