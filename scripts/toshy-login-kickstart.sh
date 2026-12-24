#!/usr/bin/env bash
# -*- mode: sh -*-
# vim: set ft=sh:
SCRIPT_VERSION="20261223"


# Run at login to a desktop session by the autostart entry 'Toshy_Systemd_Service_Kickstart'
# (desktops start autostart entries only in desktop sessions, after they have given the user
# manager their environment). Its jobs, in this order:
#
#   - A window context D-Bus service left 'failed' from before this login (a lingering user
#     manager ran it into its start limit before anyone logged in, or it crashed in an earlier
#     session): reset it and start it, without waiting for the start. A graphical login is
#     where such a limit is lifted. Only units that are 'failed' at that moment are touched.
#   - The session environment gate ('toshy-session-env.service') still waits for the
#     desktop's environment: the start is under way, so one line says so and nothing else is
#     done (a restart now would start the config service twice).
#   - The session monitor is enabled but not running (systemd failed to stop or restart the
#     user services after a quick logout and login): restart all Toshy services.
#   - The config service runs, but its keymapper started before the session's environment was
#     complete: a session variable that the user manager has now (session type, display,
#     desktop name) is missing from the keymapper's own environment ('/proc/<pid>/environ'),
#     after a soft-ready gate or on an install without the gate. Restart the config service
#     once in this login (a marker per login session in XDG_RUNTIME_DIR), and start the
#     window context D-Bus services that are inactive (one that judged the session not its
#     own from the incomplete values gets another look). A value that only differs is left
#     alone.
#   - Only when the start condition's refusal marker is there (Toshy was kept from starting,
#     or stopped, for a gamescope session ("Game Mode")): the session monitor runs, but the
#     config service does not (inactive, or failed with the keymapper's unsupported-
#     environment status 78). Start the window context D-Bus services and the config service
#     (after 'reset-failed' for the 78 case), and remove the marker when it runs. A config
#     service that failed for another reason is left alone. Without the marker the script
#     does only the jobs above.
#
# Every 'systemctl' call has a time limit, and the whole script runs in the background of the
# login, so it never holds the login up.
# Why Toshy stops in Game Mode: 'systemd-user-service-units/README_gamescope_sessions.md'.

echo "Toshy login kickstart ($SCRIPT_VERSION)"

CALL_TIMEOUT_SECS=10
CONFIG_UNIT='toshy-config.service'
SESSMON_UNIT='toshy-session-monitor.service'
DBUS_UNITS=(toshy-kwin-dbus.service toshy-cosmic-dbus.service toshy-polo-dbus.service
            toshy-wlroots-dbus.service)
SESSION_ENV_UNIT='toshy-session-env.service'
UNSUPPORTED_ENV_STATUS=78
REFUSAL_MARKER_NAME='toshy-gamescope-refusal'      # written by 'tshysvc-session-check'

user_systemctl() {
    if command -v timeout >/dev/null 2>&1; then
        timeout "$CALL_TIMEOUT_SECS" systemctl --user "$@"
    else
        systemctl --user "$@"
    fi
}

# Whether the refusal marker is there: a regular file (not a link) owned by this user.
marker_present() {
    local marker_path="${XDG_RUNTIME_DIR:-}/${REFUSAL_MARKER_NAME}"
    [[ -n "${XDG_RUNTIME_DIR:-}" && -f "$marker_path" && ! -L "$marker_path" && -O "$marker_path" ]]
}

# The one place that knows Toshy was started for a desktop session after a gamescope session
# kept it from starting. A notification can hang on the line this prints.
started_after_gamescope() {
    local marker_path="${XDG_RUNTIME_DIR:-}/${REFUSAL_MARKER_NAME}"
    marker_present || return 0
    local refused_at
    refused_at="$(head -c 32 "$marker_path" 2>/dev/null | tr -cd '0-9')"
    rm -f "$marker_path"
    echo "Toshy login kickstart: started Toshy for this desktop session after a gamescope" \
            "session kept it from starting (refused at '${refused_at}')."
}

# After a start: say whether the config service runs now, and if so, hand on to
# started_after_gamescope().
report_config_start() {
    local config_state
    config_state="$(user_systemctl is-active "$CONFIG_UNIT" 2>/dev/null)"
    case "$config_state" in
        active|activating|reloading)
            started_after_gamescope
            ;;
        *)
            echo "Toshy login kickstart: the config service is '${config_state:-unknown}'" \
                    "after the start; 'toshy-services-log' shows why."
            ;;
    esac
}

# Reset and start each window context D-Bus service that is 'failed' now, one line each. A
# unit in any other state (active, activating, inactive, or one that cannot be read) is left
# alone. The start does not wait ('--no-block'): it may queue behind the session environment
# gate.
start_failed_companions() {
    local dbus_unit props prop_name prop_value load_state active_state result
    for dbus_unit in "${DBUS_UNITS[@]}"; do
        props="$(user_systemctl show -p LoadState -p ActiveState -p Result "$dbus_unit" \
                    2>/dev/null | head -c 2000)"
        load_state=''
        active_state=''
        result=''
        while IFS='=' read -r prop_name prop_value; do
            [[ "$prop_value" =~ ^[A-Za-z0-9_-]{0,40}$ ]] || prop_value='(unreadable)'
            case "$prop_name" in
                LoadState)      load_state="$prop_value" ;;
                ActiveState)    active_state="$prop_value" ;;
                Result)         result="$prop_value" ;;
            esac
        done <<< "$props"
        if [[ "$load_state" != 'loaded' || "$active_state" != 'failed' ]]; then
            continue
        fi
        echo "Toshy login kickstart: '${dbus_unit}' was left failed before this login" \
                "(result '${result}'); resetting it and starting it."
        user_systemctl reset-failed "$dbus_unit" >/dev/null 2>&1
        user_systemctl start --no-block "$dbus_unit" >/dev/null 2>&1
    done
}

# The session variables the keymapper's detection reads, compared by config_env_lacks().
SESSION_VARS=(XDG_SESSION_TYPE WAYLAND_DISPLAY DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_DESKTOP
              DESKTOP_SESSION)
ENV_RESTART_MARKER_PREFIX='toshy-kickstart-env-restart'

# Prints the SESSION_VARS that the user manager's environment has (a plain, safe value) and
# the running keymapper's own environment lacks (unset or empty), space-separated; status 1
# with nothing printed when nothing lacks or anything cannot be read (the config service not
# active, no main process, a process not of this user's, no answer from the user manager).
config_env_lacks() {
    local props prop_name prop_value config_state='' main_pid='' entry name value var
    props="$(user_systemctl show -p ActiveState -p MainPID "$CONFIG_UNIT" 2>/dev/null \
                | head -c 2000)"
    while IFS='=' read -r prop_name prop_value; do
        case "$prop_name" in
            ActiveState)    config_state="$prop_value" ;;
            MainPID)        main_pid="$prop_value" ;;
        esac
    done <<< "$props"
    [[ "$config_state" == 'active' && "$main_pid" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    local environ_path="/proc/${main_pid}/environ"
    [[ -O "/proc/${main_pid}" && -r "$environ_path" ]] || return 1
    local -A config_values=() manager_values=()
    while IFS= read -r -d '' entry; do
        name="${entry%%=*}"
        for var in "${SESSION_VARS[@]}"; do
            if [[ "$name" == "$var" ]]; then
                config_values[$var]="${entry#*=}"
            fi
        done
    done < "$environ_path"
    local manager_env
    manager_env="$(user_systemctl show-environment 2>/dev/null | head -c 200000)" || return 1
    [[ -n "$manager_env" ]] || return 1
    while IFS= read -r entry; do
        [[ "$entry" == *=* ]] || continue
        name="${entry%%=*}"
        value="${entry#*=}"
        [[ ${#value} -le 200 && "$value" =~ ^[A-Za-z0-9_.:/@+,-]+$ ]] || continue
        for var in "${SESSION_VARS[@]}"; do
            if [[ "$name" == "$var" ]]; then
                manager_values[$var]="$value"
            fi
        done
    done <<< "$manager_env"
    local lacking=''
    for var in "${SESSION_VARS[@]}"; do
        if [[ -n "${manager_values[$var]:-}" && -z "${config_values[$var]:-}" ]]; then
            lacking+="${lacking:+ }${var}"
        fi
    done
    [[ -n "$lacking" ]] || return 1
    echo "$lacking"
}

# The marker that this login session had its restart for incomplete values already, or ''
# when there is no session id or runtime folder of this user's to keep it in.
env_restart_marker() {
    local session_id="${XDG_SESSION_ID:-}" folder="${XDG_RUNTIME_DIR:-}"
    [[ "$session_id" =~ ^[A-Za-z0-9_-]{1,64}$ ]] || return 0
    [[ "$folder" == /* && -d "$folder" && ! -L "$folder" && -O "$folder" ]] || return 0
    echo "${folder%/}/${ENV_RESTART_MARKER_PREFIX}.${session_id}"
}

# Restart the config service once in this login when its keymapper lacks session variables
# that the user manager has now, and give the inactive window context D-Bus services another
# look first. Returns 0 when it restarted, 1 when nothing was done.
restart_config_with_complete_env() {
    local lacking marker dbus_unit unit_state unit_file_state
    lacking="$(config_env_lacks)" || return 1
    marker="$(env_restart_marker)"
    if [[ -n "$marker" ]] && ! ( set -C; : > "$marker" ) 2>/dev/null; then
        echo "Toshy login kickstart: the keymapper still lacks ${lacking}, but this login" \
                "had its restart for that already ('${marker}'); left as it is."
        return 1
    fi
    echo "Toshy login kickstart: the keymapper started before the session's environment was" \
            "complete (it lacks ${lacking}, which the user manager has now); restarting the" \
            "config service once."
    for dbus_unit in "${DBUS_UNITS[@]}"; do
        unit_state="$(user_systemctl is-active "$dbus_unit" 2>/dev/null)"
        unit_file_state="$(user_systemctl is-enabled "$dbus_unit" 2>/dev/null)"
        if [[ "$unit_state" == 'inactive' && "$unit_file_state" == 'enabled' ]]; then
            echo "Toshy login kickstart: starting '${dbus_unit}' (inactive) for another look" \
                    "at the complete session."
            user_systemctl start --no-block "$dbus_unit" >/dev/null 2>&1
        fi
    done
    sleep 0.5
    user_systemctl restart --no-block "$CONFIG_UNIT" >/dev/null 2>&1
    return 0
}

sleep 5

if [[ "$(ps -p 1 -o comm= 2>/dev/null)" != *systemd* ]]; then
    exit 0
fi
if ! user_systemctl is-enabled "$SESSMON_UNIT" >/dev/null 2>&1; then
    exit 0
fi

start_failed_companions

if [[ "$(user_systemctl is-active "$SESSION_ENV_UNIT" 2>/dev/null)" == 'activating' ]]; then
    echo "Toshy login kickstart: the session environment gate ('${SESSION_ENV_UNIT}') still" \
            "waits for the desktop's environment; the Toshy services start when it is ready." \
            "'toshy-services-status' shows what it waits for."
    exit 0
fi

if ! user_systemctl is-active "$SESSMON_UNIT" >/dev/null 2>&1; then
    echo "Toshy login kickstart: the session monitor ('${SESSMON_UNIT}') is not running;" \
            "restarting the Toshy services."
    "$HOME/.local/bin/toshy-services-restart"
    report_config_start
    exit 0
fi

if restart_config_with_complete_env; then
    started_after_gamescope
    exit 0
fi

if ! marker_present; then
    exit 0
fi

config_props="$(user_systemctl show -p ActiveState -p ExecMainStatus "$CONFIG_UNIT" 2>/dev/null)"
config_state=''
config_status=''
while IFS='=' read -r prop_name prop_value; do
    case "$prop_name" in
        ActiveState)        config_state="$prop_value" ;;
        ExecMainStatus)     config_status="$prop_value" ;;
    esac
done <<< "$config_props"

case "$config_state" in
    inactive)
        echo "Toshy login kickstart: the config service ('${CONFIG_UNIT}') is 'inactive';" \
                "starting the Toshy services."
        ;;
    failed)
        if [[ "$config_status" != "$UNSUPPORTED_ENV_STATUS" ]]; then
            exit 0
        fi
        echo "Toshy login kickstart: the config service ('${CONFIG_UNIT}') ended with status" \
                "'${config_status}' (unsupported session) earlier; starting the Toshy" \
                "services in this session."
        user_systemctl reset-failed "$CONFIG_UNIT" >/dev/null 2>&1
        ;;
    active|activating|reloading)
        # Started already (by the session monitor or the user): hand on all the same.
        started_after_gamescope
        exit 0
        ;;
    *)
        exit 0
        ;;
esac

for dbus_unit in "${DBUS_UNITS[@]}"; do
    user_systemctl start "$dbus_unit" >/dev/null 2>&1
done
sleep 0.5
user_systemctl start "$CONFIG_UNIT" >/dev/null 2>&1
report_config_start

# End of file #
