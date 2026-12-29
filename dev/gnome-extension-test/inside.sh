#!/usr/bin/env bash
# Runs in the container: private home, runtime folder and buses, an X server for the shells that need one.
# Usage: inside.sh <test file>
export HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/xdg-run XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=GNOME LANG=C.UTF-8 LC_ALL=C.UTF-8
export LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1 PYTHONDONTWRITEBYTECODE=1
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" /tmp/.X11-unix; chmod 700 "$XDG_RUNTIME_DIR"; chmod 1777 /tmp/.X11-unix 2>/dev/null
dbus-daemon --session --address=unix:path=/tmp/stand-in-system-bus --fork
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=/tmp/stand-in-system-bus
if command -v Xvfb >/dev/null; then Xvfb :99 -screen 0 1280x800x24 +extension GLX >/out/xvfb.log 2>&1 & fi
# Settings must outlive a shell restart: a key file where GLib has that backend, dconf otherwise.
export GSETTINGS_BACKEND=keyfile
gsettings set org.gnome.shell disable-user-extensions false 2>/dev/null
ls "$HOME/.config/glib-2.0/settings/keyfile" >/dev/null 2>&1 || unset GSETTINGS_BACKEND
echo "settings backend: ${GSETTINGS_BACKEND:-dconf}"
cd /tests && timeout 1200 dbus-run-session -- python3 "$1"
status=$?
echo "test exit status $status"
exit $status

# End of file #
