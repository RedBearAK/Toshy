#!/usr/bin/env bash

# Script to create a KWin event that will get the KWin script to start working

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

sleep 3
# check that there is a valid display, otherwise wait a bit longer before showing dialog
if [[ -z "${DISPLAY}" && -z "${WAYLAND_DISPLAY}" ]]; then
    sleep 6
fi

# ---- No dialog when the window context service already holds a window ----
#
# The dialog exists only to make a window event, so that the context service learns the
# active window. The caller names its service in the first argument: 'kwin' (the KWin
# script's service, 'org.toshy.Plasma') or 'wlroots' ('org.toshy.Wlroots'). Its
# 'GetActiveWindow' reply (an a{sv} of strings, read with 'busctl --json=short' and parsed
# strictly) holds a window when any field differs from the service's placeholder for it.
# The KWin service also sends a boolean 'has_window', which then decides instead of the
# fields; without it (an older service, still running during an update) the fields decide.
# Anything else is doubt: no or another argument, no 'busctl' or 'timeout', no answer, a
# placeholder reply, or a reply that does not parse. On doubt while a start splash is up
# (the start notice service, START_NOTICE_UNIT, is active and its status text begins with
# 'splash '), wait for the splash to end, asking the context service again every
# SERVICE_ASK_SECS, then ask once more after SETTLE_SECS: the splash's close
# hands the focus back, which is the window event. The dialog shows only if it is still
# doubt. With no splash running, the dialog shows after that one question. The splash
# itself counts as a window when the service reports it (class 'app.toshy.startsplash'):
# the service learned it from a window event, so it works.

CONTEXT_SERVICE="${1:-}"
# The start notice service's unit: NOTICE_UNIT in 'toshy-start-notice.py', which publishes
# 'splash pid=N' as the unit's status text while its window is up (a test holds the names
# and the bound to the service's own).
START_NOTICE_UNIT='toshy-start-notice.service'
SPLASH_WAIT_MAX_SECS=80         # the service's LIMIT_SECS (45) and FAILED_SHOW_SECS (10), a
                                # window that maps late, and a margin
SERVICE_ASK_SECS=2
WAIT_REPORT_SECS=10
SETTLE_SECS=1
CALL_LIMIT_SECS=2

# The services start this script with its output discarded, so each line also goes to the
# journal ('journalctl --user -t toshy-kwin-kickstart') where 'logger' is present.
kickstart_log() {
    echo "Toshy KWin script kickstart: $*"
    if command -v logger &> /dev/null; then
        timeout 2 logger -t toshy-kwin-kickstart -- "$*" &> /dev/null
    fi
}

# Exit 0 when the context service holds a window; otherwise print why not and exit 1.
context_holds_window() {
    local bus_name keys=() placeholders=() reply body key value index seen=() real=0
    local comma has_window=''
    local flag_re='^"has_window":\{"type":"b","data":(true|false)\}(,?)'
    local entry_re='^"([a-z_]{1,32})":\{"type":"s","data":"(([^"\\]|\\.)*)"\}(,?)'
    local prefix='{"type":"a{sv}","data":[{' suffix='}]}'
    case "$CONTEXT_SERVICE" in
        kwin)
            bus_name='org.toshy.Plasma'
            keys=(caption resource_class resource_name)
            placeholders=(NO_DATA NO_DATA NO_DATA) ;;
        wlroots)
            bus_name='org.toshy.Wlroots'
            keys=(app_id title)
            placeholders=(ERR_no_wlr_app_class ERR_no_wlr_wdw_title) ;;
        *)
            echo "no context service named (argument '${CONTEXT_SERVICE}')"
            return 1 ;;
    esac
    if ! command -v busctl &> /dev/null || ! command -v timeout &> /dev/null; then
        echo "no 'busctl' or 'timeout' to ask the context service"
        return 1
    fi
    reply="$(timeout -k 1 "$CALL_LIMIT_SECS" busctl --user --json=short call "$bus_name" \
        "/${bus_name//.//}" "$bus_name" GetActiveWindow 2>/dev/null | head -c 65536)"
    if [[ -z "$reply" ]]; then
        echo "no answer from '${bus_name}'"
        return 1
    fi
    if [[ "$reply" != "$prefix"*"$suffix" ]]; then
        echo "a reply from '${bus_name}' not understood"
        return 1
    fi
    body="${reply#"$prefix"}"
    body="${body%"$suffix"}"
    while [[ -n "$body" ]]; do
        key=''
        if [[ "$CONTEXT_SERVICE" == 'kwin' && -z "$has_window" && "$body" =~ $flag_re ]]; then
            has_window="${BASH_REMATCH[1]}"
            comma="${BASH_REMATCH[2]}"
        elif [[ "$body" =~ $entry_re ]]; then
            key="${BASH_REMATCH[1]}"
            value="${BASH_REMATCH[2]}"
            comma="${BASH_REMATCH[4]}"
        else
            echo "a reply from '${bus_name}' not understood"
            return 1
        fi
        body="${body:${#BASH_REMATCH[0]}}"
        if [[ "$comma" == ',' && -z "$body" ]] || [[ "$comma" != ',' && -n "$body" ]]; then
            echo "a reply from '${bus_name}' not understood"
            return 1
        fi
        [[ -z "$key" ]] && continue     # 'has_window'
        for index in "${!keys[@]}"; do
            [[ "${keys[$index]}" == "$key" ]] && break
        done
        if [[ "${keys[$index]}" != "$key" || " ${seen[*]} " == *" $key "* ]]; then
            echo "a reply from '${bus_name}' not understood"
            return 1
        fi
        seen+=("$key")
        [[ "$value" != "${placeholders[$index]}" ]] && real=1
    done
    if (( ${#seen[@]} != ${#keys[@]} )); then
        echo "a reply from '${bus_name}' not understood"
        return 1
    fi
    case "$has_window" in
        true)   real=1 ;;
        false)  real=0 ;;
    esac
    if (( real == 0 )); then
        echo "'${bus_name}' has no window yet"
        return 1
    fi
    return 0
}

# Exit 0 only when the start notice service is active and its status text begins with
# 'splash ': anything else, an unreadable or late answer included, is no splash.
splash_running() {
    local shown
    command -v systemctl &> /dev/null && command -v timeout &> /dev/null || return 1
    shown="$(timeout -k 1 "$CALL_LIMIT_SECS" systemctl --user show -p ActiveState \
        -p StatusText "$START_NOTICE_UNIT" 2>/dev/null | head -c 512)" || return 1
    shown=$'\n'"${shown}"$'\n'
    [[ "$shown" == *$'\nActiveState=active\n'* && "$shown" == *$'\nStatusText=splash '* ]]
}

if context_reason="$(context_holds_window)"; then
    kickstart_log "the context service already holds a window; no dialog."
    exit 0
fi
if splash_running; then
    kickstart_log "waiting for the start splash ('${START_NOTICE_UNIT}') to end, up to" \
        "${SPLASH_WAIT_MAX_SECS} s, asking the context service every ${SERVICE_ASK_SECS} s" \
        "(${context_reason})."
    waited_secs=0
    next_report_secs=$WAIT_REPORT_SECS
    while (( waited_secs < SPLASH_WAIT_MAX_SECS )) && splash_running; do
        sleep "$SERVICE_ASK_SECS"
        waited_secs=$((waited_secs + SERVICE_ASK_SECS))
        if context_reason="$(context_holds_window)"; then
            kickstart_log "the context service holds a window after ${waited_secs} s; no dialog."
            exit 0
        fi
        if (( waited_secs >= next_report_secs )); then
            kickstart_log "still waiting for the start splash ('${START_NOTICE_UNIT}') to end" \
                "(${waited_secs} of up to ${SPLASH_WAIT_MAX_SECS} s; ${context_reason})."
            next_report_secs=$((next_report_secs + WAIT_REPORT_SECS))
        fi
    done
    if (( waited_secs >= SPLASH_WAIT_MAX_SECS )); then
        kickstart_log "stopped waiting for the start splash after ${waited_secs} s."
    fi
    sleep "$SETTLE_SECS"
    if context_reason="$(context_holds_window)"; then
        kickstart_log "the context service holds a window after the start splash; no dialog."
        exit 0
    fi
fi
kickstart_log "showing the dialog (${context_reason})."

title="Toshy"
icon_file="${HOME}/.local/share/icons/toshy_app_icon_rainbow.svg"
icon_name="toshy_app_icon_rainbow"
time1_s=3
time2_s=4
message="Kickstarting Toshy window context."


if command -v timeout &> /dev/null; then
    timeout_cmd="timeout -k ${time2_s}s -s SIGTERM ${time1_s}s "
else
    timeout_cmd=""
fi

if command -v zenity &> /dev/null; then
    if zenity --help-info | grep -q -- '--icon='; then
        ${timeout_cmd} zenity --info --no-wrap --title="${title}" --icon="${icon_name}" \
            --text="${message}" --timeout=${time2_s} >/dev/null 2>&1
    elif zenity --help-info | grep -q -- '--icon-name='; then
        ${timeout_cmd} zenity --info --no-wrap --title="${title}" --icon-name="${icon_name}" \
            --text="${message}" --timeout=${time2_s} >/dev/null 2>&1
    else
        ${timeout_cmd} zenity --info --no-wrap --title="${title}" \
            --text="${message}" --timeout=${time2_s} >/dev/null 2>&1
    fi
    exit 0
elif command -v kdialog &> /dev/null; then
    ${timeout_cmd} kdialog --title="${title}" --icon "${icon_file}" \
        --msgbox "${message}" >/dev/null 2>&1
    exit 0
elif command -v xmessage &> /dev/null; then
    ${timeout_cmd} xmessage "${message}" -timeout ${time2_s} >/dev/null 2>&1
    exit 0
else
    echo "ERROR: Toshy cannot kickstart the KWin script. Dialog utilities unavailable."
fi
