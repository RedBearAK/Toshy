#!/usr/bin/env bash


# Stop, disable, and remove the systemd service unit files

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

# Get out of here if systemctl is not available
if command -v systemctl >/dev/null 2>&1; then
    # systemd is installed, proceed
    :
else
    # no systemd found, exit (but with message for this script)
    echo "There is no 'systemctl' on this system. Nothing to do."
    exit 0
fi


# This script is pointless if the system doesn't support "user" systemd services (e.g., CentOS 7)
if ! systemctl --user list-unit-files &>/dev/null; then
    echo "ERROR: Systemd user services are probably not supported here."
    echo
    exit 1
fi



LOCAL_BIN_PATH="$HOME/.local/bin"
USER_SYSD_PATH="$HOME/.config/systemd/user"

export PATH="$LOCAL_BIN_PATH:$PATH"

# The user's autostart folders, in TOSHY_AUTOSTART_FOLDERS
script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-autostart-folders.sh" || exit 1
toshy_autostart_folders

echo -e "\nRemoving Toshy systemd services...\n"

# Not among them: the units of 'toshy-remote-keys'. Their being there is the user's choice, and
# the setup script, which runs this one first, must not undo it. 'toshy-remote-keys off' removes
# them, also at an uninstall.

# systemctl "disable" automatically deletes all symlinks (might be bug)


# Include "toshy-kde-dbus.service" to clean up from previous installations
# The session monitor goes first, so that it does not start again what is stopped after it
# (it starts the companions and the config service when a session it stopped them for turns
# active again).
service_names=(
    "toshy-session-monitor.service"
    "toshy-cosmic-dbus.service"
    "toshy-polo-dbus.service"
    "toshy-kde-dbus.service"
    "toshy-kwin-dbus.service"
    "toshy-wlroots-dbus.service"
    "toshy-config.service"
)

# Each unit is stopped whatever 'is-active' says: a unit whose start is queued behind the
# session environment gate is 'inactive', and only a stop cancels its queued start. They are
# stopped before the gate below, so stopping the gate never releases a queued start.
for service_name in "${service_names[@]}"; do
    if [ -f "$USER_SYSD_PATH/$service_name" ]; then
        systemctl --user stop "$service_name" >/dev/null 2>&1
        if systemctl --user --quiet is-enabled "$service_name"; then
            systemctl --user disable "$service_name"
        fi
        rm -f "$USER_SYSD_PATH/$service_name"
    fi
done

# The start notice unit is static (no [Install] section): stopped and removed, never
# enabled or disabled.
notice_unit="toshy-start-notice.service"
if [ -f "$USER_SYSD_PATH/$notice_unit" ]; then
    systemctl --user stop "$notice_unit" >/dev/null 2>&1
    rm -f "$USER_SYSD_PATH/$notice_unit"
fi

# The session environment gate unit is static too: stopped and removed, last, after every
# unit that waits behind it. (It stops by itself once no unit that wants it runs; stopping it
# here also ends a wait.)
gate_unit="toshy-session-env.service"
if [ -f "$USER_SYSD_PATH/$gate_unit" ]; then
    systemctl --user stop "$gate_unit" >/dev/null 2>&1
    rm -f "$USER_SYSD_PATH/$gate_unit"
fi

for autostart_folder in "${TOSHY_AUTOSTART_FOLDERS[@]}"; do
    if [ -f "$autostart_folder/Toshy_Import_Vars.desktop" ]; then
        rm -f "$autostart_folder/Toshy_Import_Vars.desktop"
    fi
done

# No pauses: 'stop' returns when the unit's processes have ended, and 'disable' when its
# links are gone and the manager has reloaded.
systemctl --user daemon-reload

# A unit that ended 'failed' (a gate stopped while it waited by a gate script from before
# its clean stop, a config service left failed) stays listed as 'not-found failed' once its
# file is gone, until its failure is reset. Errors are ignored: a unit that is not loaded
# has nothing to reset.
for service_name in "${service_names[@]}" "$notice_unit" "$gate_unit"; do
    systemctl --user reset-failed "$service_name" >/dev/null 2>&1
done

echo -e "\nFinished removing Toshy systemd services.\n"
