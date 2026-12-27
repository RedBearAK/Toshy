#!/usr/bin/env bash


# Turn the remapping of keys from remote control programs (Deskflow, Input Leap and others)
# on or off, show how it stands, or check whether it can work here. Such programs send their keys
# through the desktop portal straight to the desktop, where Toshy does not see them; the remote
# keys helper puts them on a virtual keyboard instead. For Wayland sessions with systemd. Off
# unless the user turns it on.
#
# It is on when the helper's unit is in the user's systemd folder. No Python is needed here, so
# that turning it off works also when Toshy's Python does not.
#
# Also called with:
#   refresh         by the systemd setup scripts, so that an upgrade renews the unit files
#   after-stop      by 'toshy-remote-keys.service', each time the helper has ended
#
# Exit status: 0 done ('status': it is on and in order, or off; 'check': it can work here),
# 1 a problem ('check': it cannot, or that is not known), 2 wrong usage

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

HELPER_START="$TOSHY_PROGRAM_FOLDER/scripts/tshysvc-remote-keys"
UINPUT_DEVICE='/dev/uinput'
# Portals before the first know no settings file that could name the helper; those before the second
# look for the file with the helper's bus name only in a system folder.
OLDEST_PORTAL='1.17'
OLDEST_PORTAL_WITHOUT_SUDO='1.20.1'

PORTAL_START_LIMIT=30       # seconds
ATTACH_LIMIT=5              # seconds
PORTAL_VERSION_LIMIT=5      # seconds
HELPER_ANSWER_LIMIT=15      # seconds; the desktop's back end has 8 of them


usage() {
    echo "Usage: toshy-remote-keys on|off|status|check"
    echo "  on       Toshy remaps the keys of remote control programs (Wayland)"
    echo "  off      their keys go straight to the desktop, as without Toshy"
    echo "  status   show how it stands"
    echo "  check    look whether it can work on this system (changes nothing)"
}

there_are_user_services() {
    command -v systemctl >/dev/null 2>&1 && systemctl --user list-unit-files &>/dev/null
}

need_user_services() {
    if ! there_are_user_services; then
        echo "This needs systemd user services, which are not available here."
        exit 1
    fi
}

is_on() { [[ -e "$USER_SYSD_PATH/$UNIT" ]]; }

unit_value() { systemctl --user show --property="$1" --value "$UNIT" 2>/dev/null; }

portal_is_active() { systemctl --user --quiet is-active "$PORTAL_UNIT"; }

# --- What it needs. 'on' and 'check' both ask here.

# 'wayland', 'x11' or something else. Over ssh the terminal does not know; the user manager does.
session_type() {
    case "${XDG_SESSION_TYPE:-}" in
        wayland | x11) echo "$XDG_SESSION_TYPE" ;;
        *) systemctl --user show-environment 2>/dev/null | sed -n 's/^XDG_SESSION_TYPE=//p' ;;
    esac
}

desktop_is_known_to_systemd() { systemctl --user --quiet is-active graphical-session.target; }

# Nothing when it cannot be found out
portal_version() {
    local program version
    program="$(systemctl --user show --property=ExecStart --value "$PORTAL_UNIT" 2>/dev/null)"
    program="${program#*path=}"
    program="${program%% ;*}"
    [[ -x "$program" ]] || return 0
    version="$(timeout "$PORTAL_VERSION_LIMIT" "$program" --version 2>/dev/null)"     # 'xdg-desktop-portal 1.16.0'
    [[ "$version" =~ [0-9]+(\.[0-9]+)+ ]] && echo "${BASH_REMATCH[0]}"
}

# Is version $1 before version $2? Not when it is not known.
version_is_before() {
    [[ -n "$1" && "$1" != "$2" && "$(printf '%s\n' "$1" "$2" | sort -V | head -n 1)" == "$1" ]]
}

# ---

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
    local version
    if [[ "$(session_type)" == 'x11' ]]; then
        echo "This is an X11 session, where the remote keys helper cannot help. Nothing was changed."
        echo "Turn it on in a Wayland session."
        return 1
    fi
    if ! desktop_is_known_to_systemd; then
        echo "This desktop does not tell systemd that it runs ('graphical-session.target' is not active)."
        echo "The remote keys helper cannot work without that. Nothing was changed."
        return 1
    fi
    version="$(portal_version)"
    if version_is_before "$version" "$OLDEST_PORTAL"; then
        echo "The desktop portal here is version $version. This needs version $OLDEST_PORTAL or later."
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
        echo "If that does not help: older portals (before version $OLDEST_PORTAL_WITHOUT_SUDO)" \
                "look only in a system folder."
        echo "Put the helper's file there and start the portal again:"
        echo "    sudo install -m 644 '$SHIPPED_PORTAL_FILE' '$SYSTEM_PORTAL_FILE'"
    fi
    return 1
}


# The helper's own answers about the portal. With the settings folders and the desktop's name as the
# user manager has them, since the helper is started by it; those of this terminal may differ.
ask_helper() {
    local -a names=(XDG_CURRENT_DESKTOP XDG_CONFIG_HOME XDG_CONFIG_DIRS XDG_DATA_HOME XDG_DATA_DIRS) values
    mapfile -t values < <(systemctl --user show-environment 2>/dev/null \
        | grep -E "^($(IFS='|'; echo "${names[*]}"))=")
    env "${names[@]/#/--unset=}" "${values[@]}" timeout "$HELPER_ANSWER_LIMIT" "$HELPER_START" check 2>/dev/null
}

# Distro and desktop with their versions, as Toshy sees them
system_name() {
    local found value words=''
    found="$(PYTHONDONTWRITEBYTECODE=1 timeout "$HELPER_ANSWER_LIMIT" \
        "$TOSHY_PROGRAM_FOLDER/scripts/bin/toshy-env.sh" 2>/dev/null)"
    for value in DISTRO_NAME DISTRO_VER DESKTOP_ENV DE_MAJ_VER; do
        value="$(sed -n "s/^[[:space:]]*${value}[[:space:]]*= '\(.*\)'.*/\1/p" <<< "$found")"
        case "$value" in
            '' | None | none_detected | no_logic_* | *_check_err | arch_btw) ;;     # it was not found
            *) words+="${words:+ }$value" ;;
        esac
    done
    echo "${words:-not known}"
}

# Can the helper work here? Changes nothing. For reports of testers too, so nothing private: no
# name of the user or the computer, and no path in the home folder.
check_system() {
    local wayland systemd version portal remote keyboard sudo answers own_settings='' answer status=0

    echo "Looking at the versions here, and asking the desktop about remote control" \
            "(for up to $(( PORTAL_VERSION_LIMIT + 2 * HELPER_ANSWER_LIMIT )) s) ..."
    echo

    case "$(session_type)" in
        wayland) wayland='yes' ;;
        x11) wayland='no (this is an X11 session)' ;;
        *) wayland='not known (no desktop session found)' ;;
    esac

    if ! there_are_user_services; then
        systemd='no (no systemd user services)'
    elif ! desktop_is_known_to_systemd; then
        systemd="no ('graphical-session.target' is not active)"
    else
        systemd='yes'
    fi

    version="$(portal_version)"
    portal="${version:-not known}"
    if version_is_before "$version" "$OLDEST_PORTAL"; then
        portal="no ($version is too old, $OLDEST_PORTAL or later is needed)"
    fi

    # Only with the desktop there: the question may start its back end
    if [[ "$systemd" != 'yes' ]]; then
        remote='not known (no desktop to ask)'
    else
        answers="$(ask_helper)" || status=$?
        remote="$(sed -n 's/^remote-control: //p' <<< "$answers")"
        own_settings="$(sed -n 's/^own-settings: //p' <<< "$answers")"
        if [[ -z "$remote" ]]; then
            case "$status" in
                79) remote="not known (Toshy's Python does not start)" ;;
                124) remote="not known (no answer within $HELPER_ANSWER_LIMIT s)" ;;
                *) remote='not known (the question failed)' ;;
            esac
        fi
    fi

    if [[ -w "$UINPUT_DEVICE" ]]; then
        keyboard='yes'
    elif [[ -e "$UINPUT_DEVICE" ]]; then
        keyboard="no (no write access to '$UINPUT_DEVICE')"
    else
        keyboard="no (there is no '$UINPUT_DEVICE')"
    fi

    if [[ -e "$SYSTEM_PORTAL_FILE" ]]; then
        sudo='no (the file is there already)'
    elif [[ -z "$version" ]]; then
        sudo='not known'
    elif version_is_before "$version" "$OLDEST_PORTAL_WITHOUT_SUDO"; then
        sudo="yes (portals before $OLDEST_PORTAL_WITHOUT_SUDO look only in a system folder)"
    else
        sudo='no'
    fi

    printf '%-32s%s\n' \
        'Distro and desktop:' "$(system_name)" \
        'Wayland session:' "$wayland" \
        'systemd user session:' "$systemd" \
        'Desktop portal version:' "$portal" \
        'Remote control in the portal:' "$remote" \
        'Virtual keyboard possible:' "$keyboard" \
        "Extra 'sudo' step needed:" "$sudo"
    [[ -z "$own_settings" ]] \
        || printf '%-32s%s\n' 'Your own portal settings file:' 'needs one more line'
    echo

    # A portal version that is not known keeps 'on' from nothing either
    status=0
    for answer in "$wayland" "$systemd" "$portal" "$remote" "$keyboard"; do
        [[ "$answer" != no\ * ]] || status=1
    done
    if [[ "$status" -ne 0 ]]; then
        echo "This system cannot use the remote keys helper as it is."
    elif [[ "$wayland$remote" == *'not known'* ]]; then
        echo "It is not known whether this system can use the remote keys helper."
        status=1
    elif [[ "$sudo" == yes* || -n "$own_settings" ]]; then
        echo "This system can use the remote keys helper, after a step that 'toshy-remote-keys on' shows."
    else
        echo "This system can use the remote keys helper."
    fi
    if is_on; then
        echo "It is turned on already. How it stands:  toshy-remote-keys status"
    fi
    return "$status"
}


if [[ $# -ne 1 ]]; then
    usage
    exit 2
fi

case "$1" in
    on)
        need_user_services
        if ! turn_on; then
            is_on || echo "To see what this system has and what is missing:  toshy-remote-keys check"
            exit 1
        fi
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
    check)
        check_system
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
