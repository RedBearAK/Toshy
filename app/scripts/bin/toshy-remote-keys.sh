#!/usr/bin/env bash


# Turn the remapping of keys from remote control programs (Deskflow, Input Leap and others)
# on or off, or show how it stands. Such programs send their keys through the desktop portal
# straight to the desktop, where Toshy does not see them; the remote keys helper puts them on a
# virtual keyboard instead. For Wayland sessions with systemd. Off unless the user turns it on.
#
# It is on when the helper's unit is in the user's systemd folder. No Python is needed here, so
# that turning it off works also when Toshy's Python does not.
#
# Also called with:
#   refresh         by the systemd setup scripts, so that an upgrade renews the unit files
#   after-stop      by 'toshy-remote-keys.service', each time the helper has ended
#
# Exit status: 0 done ('status': it is on and in order, or off), 1 a problem, 2 wrong usage

# shellcheck disable=SC2034
VERSION='20261227'

# Check if the script is being run as root
if [[ $EUID -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $HOME environment variable is not empty
if [[ -z $HOME ]]; then
    echo "\$HOME environment variable is not set. We need it."
    exit 1
fi


UNIT='toshy-remote-keys.service'
PORTAL_UNIT='xdg-desktop-portal.service'
USER_SYSD_PATH="$HOME/.config/systemd/user"
PORTAL_DROP_IN_FOLDER="$USER_SYSD_PATH/${PORTAL_UNIT}.d"
DROP_IN='toshy-remote-keys.conf'
# The same folder as in 'toshy-runtime-env.sh', which this script does not load: that file looks
# for Toshy's Python, which is not needed here
TOSHY_PROGRAM_FOLDER="$HOME/.config/toshy/app"
SHIPPED_UNITS="$TOSHY_PROGRAM_FOLDER/systemd-user-service-units"
SHIPPED_PORTAL_FILE="$TOSHY_PROGRAM_FOLDER/remotekeys/remotekeys.portal"
SYSTEM_PORTAL_FILE='/usr/share/xdg-desktop-portal/portals/remotekeys.portal'
# The helper's own folder: its files for the portal, a marker that is there while the portal that
# runs uses the helper, and a list of the open sessions
RUNTIME_FOLDER="${XDG_RUNTIME_DIR:-/run/user/$EUID}/remotekeys"
ATTACHED_MARKER="$RUNTIME_FOLDER/portal-attached"

PORTAL_START_LIMIT=30       # seconds
ATTACH_LIMIT=5              # seconds


usage() {
    echo "Usage: toshy-remote-keys on|off|status"
    echo "  on       Toshy remaps the keys of remote control programs (Wayland)"
    echo "  off      their keys go straight to the desktop, as without Toshy"
    echo "  status   show how it stands"
}

need_user_services() {
    if ! command -v systemctl >/dev/null 2>&1 || ! systemctl --user list-unit-files &>/dev/null; then
        echo "This needs systemd user services, which are not available here."
        exit 1
    fi
}

is_on() { [[ -e "$USER_SYSD_PATH/$UNIT" ]]; }

unit_value() { systemctl --user show --property="$1" --value "$UNIT" 2>/dev/null; }

portal_is_active() { systemctl --user --quiet is-active "$PORTAL_UNIT"; }

# Portals before version 1.17 know no settings file that could name the helper. False when the
# version cannot be found out.
portal_is_too_old() {
    local program version major minor
    program="$(systemctl --user show --property=ExecStart --value "$PORTAL_UNIT" 2>/dev/null)"
    program="${program#*path=}"
    program="${program%% ;*}"
    [[ -x "$program" ]] || return 1
    version="$(timeout 5 "$program" --version 2>/dev/null)"     # 'xdg-desktop-portal 1.16.0'
    [[ "$version" =~ ([0-9]+)\.([0-9]+) ]] || return 1
    major="${BASH_REMATCH[1]}" minor="${BASH_REMATCH[2]}"
    (( major < 1 || (major == 1 && minor < 17) )) || return 1
    echo "The desktop portal here is version $major.$minor. This needs version 1.17 or later."
}

copy_units() {
    mkdir -p "$USER_SYSD_PATH" "$PORTAL_DROP_IN_FOLDER" \
        && cp -f "$SHIPPED_UNITS/toshy-remote-keys-portal.conf" "$PORTAL_DROP_IN_FOLDER/$DROP_IN" \
        && cp -f "$SHIPPED_UNITS/$UNIT" "$USER_SYSD_PATH/$UNIT" \
        && systemctl --user daemon-reload
}

# The links that the helper made for the portal, and only those: a file or link of the user's own
# in the same place stays. Their folders go too when nothing else is in them.
remove_links() {
    local link removed='no'
    local config_folder="${XDG_CONFIG_HOME:-$HOME/.config}/xdg-desktop-portal"
    local data_folder="${XDG_DATA_HOME:-$HOME/.local/share}/xdg-desktop-portal"
    for link in "$config_folder"/{,*-}portals.conf "$data_folder/portals/remotekeys.portal"; do
        [[ -L "$link" ]] || continue
        case "$(readlink "$link")" in
            */remotekeys/portals.conf | */remotekeys/remotekeys.portal)
                rm -f "${link:?}"
                removed='yes' ;;
        esac
    done
    if [[ "$removed" == 'yes' ]]; then
        rmdir "${config_folder:?}" "${data_folder:?}/portals" "${data_folder:?}" 2>/dev/null
    fi
    return 0
}

remove_portal_files() {
    rm -f "${RUNTIME_FOLDER:?}/portals.conf" "${RUNTIME_FOLDER:?}/remotekeys.portal"
}

# The portal reads its files only when it starts, and one that uses the helper would go on calling
# it. So whenever the helper has ended, a portal that used it is started again. While it is on, the
# portal's unit wants the helper, which so comes back with it; after too many starts systemd leaves
# the helper out, and the portal goes by the desktop's own files.
# Not when the portal is about to be stopped anyway, as at a logout ('--job-mode=fail').
restart_portal_that_used_it() {
    [[ -e "$ATTACHED_MARKER" ]] || return 0
    rm -f "${ATTACHED_MARKER:?}"
    echo "The remote keys helper has ended. Starting the desktop portal again ..."
    systemctl --user --no-block --job-mode=fail try-restart "$PORTAL_UNIT"
}

# After a crash. A back end may keep the sessions, and show that remote control is active.
close_left_sessions() {
    local back_end session
    [[ -e "$RUNTIME_FOLDER/sessions" ]] || return 0
    while read -r back_end session; do
        busctl --user --auto-start=no --expect-reply=no call \
                "$back_end" "$session" org.freedesktop.impl.portal.Session Close
    done < "$RUNTIME_FOLDER/sessions"
    rm -f "${RUNTIME_FOLDER:?}/sessions"
}

take_away() {
    rm -f "${PORTAL_DROP_IN_FOLDER:?}/${DROP_IN:?}"
    rmdir "${PORTAL_DROP_IN_FOLDER:?}" 2>/dev/null  # only when it is empty
    systemctl --user daemon-reload                  # first, so that the portal no longer wants it
    systemctl --user stop "$UNIT" 2>/dev/null       # its 'after-stop' sees to the portal
    remove_portal_files
    restart_portal_that_used_it                     # when that did not run
    rm -f "${USER_SYSD_PATH:?}/${UNIT:?}"
    remove_links
    systemctl --user daemon-reload
    systemctl --user reset-failed "$UNIT" 2>/dev/null
    return 0
}

turn_on() {
    if [[ "${XDG_SESSION_TYPE:-}" == 'x11' ]]; then
        echo "This is an X11 session, where the remote keys helper cannot help. Nothing was changed."
        echo "Turn it on in a Wayland session."
        return 1
    fi
    if ! systemctl --user --quiet is-active graphical-session.target; then
        echo "This desktop does not tell systemd that it runs ('graphical-session.target' is not active)."
        echo "The remote keys helper cannot work without that. Nothing was changed."
        return 1
    fi
    if portal_is_too_old; then
        echo "It is not possible on this system. Nothing was changed."
        return 1
    fi
    if ! copy_units; then
        echo "Could not put the unit files into '$USER_SYSD_PATH'."
        take_away
        return 1
    fi
    echo "Starting the remote keys helper (for up to 12 s) ..."
    systemctl --user reset-failed "$UNIT" 2>/dev/null
    systemctl --user start "$UNIT"
    if [[ "$(unit_value ActiveState)" != 'active' ]]; then
        echo "It did not start, so it stays off."
        show_last_message
        take_away
        return 1
    fi
    if portal_is_active && [[ ! -e "$ATTACHED_MARKER" ]]; then
        echo "Starting the desktop portal again, so that it finds the helper" \
                "(for up to $PORTAL_START_LIMIT s) ..."
        timeout "$PORTAL_START_LIMIT" systemctl --user restart "$PORTAL_UNIT"
        local count
        for (( count = 0; count < ATTACH_LIMIT * 10; count++ )); do
            [[ -e "$ATTACHED_MARKER" ]] && break
            sleep 0.1
        done
    fi
    echo
    show_status || return 1
    echo
    echo "Remote control programs that were running have to be started again."
}

show_last_message() {
    echo "The helper's last message: $(unit_value StatusText)"
    echo "Its messages: journalctl --user -t toshy-remote-keys"
}

show_status() {
    if ! is_on; then
        echo "Remote keys: OFF. Keys of remote control programs go straight to the desktop."
        if [[ -e "$SYSTEM_PORTAL_FILE" ]]; then
            echo "A file from an earlier use is left, without effect. To remove it:"
            echo "    sudo rm '$SYSTEM_PORTAL_FILE'"
        fi
        return 0
    fi
    if [[ "$(unit_value ActiveState)" != 'active' ]]; then
        echo "Remote keys: ON, but the helper does not run. The desktop's own remote control is used."
        show_last_message
        echo "To start it again:  toshy-remote-keys on"
        return 1
    fi
    if [[ -e "$ATTACHED_MARKER" ]]; then
        echo "Remote keys: ON. Toshy remaps the keys of programs with remote control."
        echo "The helper says: $(unit_value StatusText)"
        return 0
    fi
    if ! portal_is_active; then
        echo "Remote keys: ON. The desktop portal, which starts when a program needs it, does not run yet."
        return 0
    fi
    echo "Remote keys: ON, but the desktop portal does not use the helper."
    show_last_message
    echo "To have the portal look for it again:  systemctl --user restart $PORTAL_UNIT"
    if [[ ! -e "$SYSTEM_PORTAL_FILE" ]]; then
        echo "If that does not help: older portals (before version 1.20.1) look only in a system folder."
        echo "Put the helper's file there and start the portal again:"
        echo "    sudo install -m 644 '$SHIPPED_PORTAL_FILE' '$SYSTEM_PORTAL_FILE'"
    fi
    return 1
}


if [[ $# -ne 1 ]]; then
    usage
    exit 2
fi

case "$1" in
    on)
        need_user_services
        turn_on
        ;;
    off)
        need_user_services
        if is_on || [[ -e "$PORTAL_DROP_IN_FOLDER/$DROP_IN" ]]; then
            take_away
        else
            remove_links
        fi
        show_status
        ;;
    status)
        need_user_services
        show_status
        ;;
    refresh)
        need_user_services
        if is_on; then
            copy_units && echo "Remote keys are on: renewed the helper's unit files." \
                    "A new version of it runs from the next login on."
        fi
        ;;
    after-stop)
        remove_portal_files
        restart_portal_that_used_it
        close_left_sessions
        ;;
    -h|--help)
        usage
        ;;
    *)
        usage
        exit 2
        ;;
esac
