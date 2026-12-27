#!/usr/bin/env bash


# Remove the Toshy bin command symlinks from user-local bin location.

# Check if the script is being run as root
if [[ ${EUID} -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $USER and $HOME environment variables are not empty
if [[ -z ${USER} ]] || [[ -z ${HOME} ]]; then
    echo "\$USER and/or \$HOME environment variables are not set. We need them."
    exit 1
fi

LOCAL_BIN="${HOME}/.local/bin"


echo -e "\nRemoving Toshy terminal commands..."

rm -f "${LOCAL_BIN}/toshy-share"
rm -f "${LOCAL_BIN}/toshy-systemd-setup"
rm -f "${LOCAL_BIN}/toshy-systemd-remove"
rm -f "${LOCAL_BIN}/toshy-services-status"
rm -f "${LOCAL_BIN}/toshy-services-disable"
rm -f "${LOCAL_BIN}/toshy-services-enable"
rm -f "${LOCAL_BIN}/toshy-services-restart"
rm -f "${LOCAL_BIN}/toshy-services-start"
rm -f "${LOCAL_BIN}/toshy-services-stop"
rm -f "${LOCAL_BIN}/toshy-services-log"
rm -f "${LOCAL_BIN}/toshy-config-start"
rm -f "${LOCAL_BIN}/toshy-config-stop"
rm -f "${LOCAL_BIN}/toshy-config-restart"
rm -f "${LOCAL_BIN}/toshy-idempotent-autostart"
rm -f "${LOCAL_BIN}/toshy-debug"
rm -f "${LOCAL_BIN}/toshy-tray"
rm -f "${LOCAL_BIN}/toshy-gui"
rm -f "${LOCAL_BIN}/toshy-terminal-menu"
rm -f "${LOCAL_BIN}/toshy-tools"
rm -f "${LOCAL_BIN}/toshy-tweaks"
rm -f "${LOCAL_BIN}/toshy-env"
rm -f "${LOCAL_BIN}/toshy-venv"
rm -f "${LOCAL_BIN}/toshy-fnmode"
rm -f "${LOCAL_BIN}/toshy-touchbar"
rm -f "${LOCAL_BIN}/toshy-devices"
rm -f "${LOCAL_BIN}/toshy-keycheck"
rm -f "${LOCAL_BIN}/toshy-libinput"
rm -f "${LOCAL_BIN}/toshy-versions"
rm -f "${LOCAL_BIN}/toshy-remote-keys"
rm -f "${LOCAL_BIN}/toshy-reinstall"
rm -f "${LOCAL_BIN}/toshy-xkb-check"
rm -f "${LOCAL_BIN}/toshy-machine-id"
rm -f "${LOCAL_BIN}/toshy-kblayout-check"
rm -f "${LOCAL_BIN}/toshy-window-check"
rm -f "${LOCAL_BIN}/toshy-detector-check"
rm -f "${LOCAL_BIN}/toshy-kwin-dbus-service"
rm -f "${LOCAL_BIN}/toshy-cosmic-dbus-service"
rm -f "${LOCAL_BIN}/toshy-polo-dbus-service"
rm -f "${LOCAL_BIN}/toshy-wlroots-dbus-service"

# Deprecated command names: no longer installed by the setup script, but
# keep removing leftovers from older installs for a while. (Deprecated 2026-07)
rm -f "${LOCAL_BIN}/toshy-config-start-verbose"
rm -f "${LOCAL_BIN}/toshy-config-verbose-start"


# The logs of 'toshy-config-start', its session monitor, 'toshy-tray' and 'toshy-gui', which are not
# in Toshy's own folder
STATE_DIR="${HOME}/.local/state/toshy"
[[ "${XDG_STATE_HOME:-}" == /* ]] && STATE_DIR="${XDG_STATE_HOME}/toshy"
rm -f "${STATE_DIR}/config-start.log" "${STATE_DIR}/tray.log" "${STATE_DIR}/gui.log"
rm -f "${STATE_DIR}/session-monitor.log" "${STATE_DIR}/session-monitor.log.old"
rmdir "${STATE_DIR}" 2>/dev/null

echo ""
echo "Finished removing Toshy terminal commands:"
echo ""
echo "- toshy-share"
echo "- toshy-systemd-setup"
echo "- toshy-systemd-remove"
echo "- toshy-services-status"
echo "- toshy-services-disable"
echo "- toshy-services-enable"
echo "- toshy-services-start"
echo "- toshy-services-restart"
echo "- toshy-services-stop"
echo "- toshy-services-log"
echo "- toshy-config-start"
echo "- toshy-config-stop"
echo "- toshy-config-restart"
echo "- toshy-idempotent-autostart"
echo "- toshy-debug"
echo "- toshy-tray"
echo "- toshy-gui"
echo "- toshy-terminal-menu"
echo "- toshy-tools"
echo "- toshy-tweaks"
echo "- toshy-env"
echo "- toshy-venv"
echo "- toshy-fnmode"
echo "- toshy-touchbar"
echo "- toshy-devices"
echo "- toshy-keycheck"
echo "- toshy-libinput"
echo "- toshy-versions"
echo "- toshy-remote-keys"
echo "- toshy-reinstall"
echo "- toshy-xkb-check"
echo "- toshy-machine-id"
echo "- toshy-kblayout-check"
echo "- toshy-window-check"
echo "- toshy-detector-check"
echo "- toshy-kwin-dbus-service"
echo "- toshy-cosmic-dbus-service"
echo "- toshy-polo-dbus-service"
echo "- toshy-wlroots-dbus-service"
echo ""
echo "The commands will still be available until you close the current terminal, or "
echo "run 'hash -r', or source your shell RC file to refresh executable hash table."
echo ""
