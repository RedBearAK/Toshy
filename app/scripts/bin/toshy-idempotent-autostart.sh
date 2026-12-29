#!/usr/bin/env bash


# Idempotent login autostart for the Toshy config process.
#
# Meant to be run from an XDG autostart entry at every login, on every
# kind of system. It does nothing when systemd is the init system (the
# systemd user services own startup there, whether enabled or not), except
# on CentOS 7, where systemd has no user services. And it does nothing
# when the keymapper is already running in this login session.
# Otherwise it hands off to 'toshy-config-start', which does the actual
# (re)start and replaces a keymapper of another session, normally one that has ended.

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

# For toshy_systemd_lacks_user_services(), true on CentOS 7. Without the file, the answer is no.
script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-user-services.sh" 2>/dev/null

# Same init system test as toshy_common/runtime_utils.py (is_init_systemd)
if [[ -r /proc/1/comm ]] && [[ "$(< /proc/1/comm)" == "systemd" ]] \
        && ! toshy_systemd_lacks_user_services 2>/dev/null; then
    echo "Init system is systemd. Leaving startup to the Toshy systemd services."
    exit 0
fi

# Without pgrep we cannot tell whether the keymapper is running, so do not risk
# handing off to a command that would stop and restart a running keymapper.
if ! command -v pgrep >/dev/null 2>&1; then
    echo "The 'pgrep' command was not found. Cannot check for a running keymapper. Doing nothing."
    exit 1
fi

# Without systemd, nothing ends the keymapper at logout. Returns 0 when process "$1" surely belongs
# to another login session than this script: both have the variable, and the values differ. The
# address of the session bus is new for each session, or a fixed path; then the session ID may
# tell. DISPLAY does not: ':0' and ':0.0' are the same, and the next session gets the same one.
# A shell without a display (ssh, a text console) is no desktop login, and never replaces anything.
is_from_another_session() {
    local name theirs ours
    [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] || return 1
    for name in DBUS_SESSION_BUS_ADDRESS XDG_SESSION_ID; do
        theirs="$( { tr '\0' '\n' < "/proc/$1/environ" | LC_ALL=C sed -n "s/^${name}=//p"; } 2>/dev/null )"
        theirs="${theirs%%,guid=*}"
        ours="${!name:-}"
        ours="${ours%%,guid=*}"
        [[ -n "$theirs" && -n "$ours" && "$theirs" != "$ours" ]] && return 0
    done
    return 1
}

# Same process pattern that 'toshy-config-stop' uses to find the keymapper
found_text="No Toshy keymapper process found."
for keymapper_pid in $(pgrep -u "$USER" -f "/bin/xwaykeyz"); do
    if ! is_from_another_session "$keymapper_pid"; then
        echo "Toshy keymapper process is already running. Nothing to do."
        exit 0
    fi
    found_text="The Toshy keymapper process belongs to another login session."
done

echo "$found_text Starting Toshy config..."
exec "$HOME/.local/bin/toshy-config-start"
