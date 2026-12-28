#!/usr/bin/env bash
# -*- mode: sh -*-
# vim: set ft=sh:
SCRIPT_VERSION="20261225"


# Run at login to a desktop session by the autostart entry 'Toshy_Systemd_Service_Kickstart'
# (desktops start autostart entries only in desktop sessions, after they have given the user
# manager their environment). Its jobs, in this order:
#
#   - A window context D-Bus service left 'failed' from before this login (a lingering user
#     manager ran it into its start limit before anyone logged in, or it crashed in an earlier
#     session): reset it and start it, without waiting for the start. A graphical login is
#     where such a limit is lifted. Only units that are 'failed' at that moment are touched.
#   - The config service left 'failed' from before this login (a lingering user manager keeps
#     it failed into the next login, and the session monitor restarts only what it stopped):
#     when it is loaded, enabled and has no job queued, reset it and start it the same way,
#     with a line naming its earlier result and exit status (78 and 79 too: its own checks
#     decide again for this session). An 'inactive' config service is left alone.
#   - The session environment gate ('toshy-session-env.service') was still waiting for the
#     desktop's environment when this script looked (before the two jobs above), and the config
#     service's own start is under way (a job of its own queued behind the gate, or the config
#     service already active or activating): one line says so and nothing else is done (a
#     restart now would start the config service twice). A gamescope refusal marker (see the
#     last job) is removed then, with a line: the queued start is the start it asks for.
#     Otherwise the jobs below go on as before.
#   - The session monitor is enabled but not running (systemd failed to stop or restart the
#     user services after a quick logout and login): restart all Toshy services.
#   - The config service runs, but its keymapper started with a session environment that is
#     not complete by the gate's rule ('tshysvc-session-env --judge-file' on
#     '/proc/<pid>/environ'), while the user manager's is complete now ('--check'): after a
#     soft-ready gate, or on an install without the gate. Restart the config service once in
#     this login (a marker per login session in XDG_RUNTIME_DIR), and start the window context
#     D-Bus services that are inactive (one that judged the session not its own from the
#     incomplete values gets another look). A variable the rule does not need (a late
#     DESKTOP_SESSION, a late Xwayland DISPLAY) never causes a restart; a keymapper holding
#     type 'tty' while the manager has 'wayland' does. Its line is a "Toshy start canary"
#     line: evidence of how often it still acts after the gate let the services through.
#   - Only when the start condition's refusal marker is there (Toshy was kept from starting,
#     or stopped, for a gamescope session ("Game Mode")): the session monitor runs, but the
#     config service does not (inactive, or failed with the keymapper's unsupported-
#     environment status 78), or it was reset and started by the second job. Start the window
#     context D-Bus services and the config service (after 'reset-failed' for the 78 case),
#     and remove the marker when it runs. Without the marker the script does only the jobs
#     above.
#
# Every 'systemctl' call has a time limit, and the whole script runs in the background of the
# login, so it never holds the login up.
# Why Toshy stops in Game Mode: 'docs/gamescope-sessions.md' in the Toshy repository.
# The whole login: 'docs/login-and-restart-flow.md' in the Toshy repository.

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
# kept it from starting. A notification can hang on the line this prints. With 'queued' as
# '$1': the start waits behind the session environment gate, which starts it by itself. With
# 'running': the config service was started already (by a start that had waited behind the
# session environment gate and went through before this script looked, by the session monitor
# at the change of session, or by hand), and this script only removes the marker. The marker
# holds the time of the refusal (seconds since 1970); an empty one (made by hand, or cut short)
# is said to hold no time.
started_after_gamescope() {
    local how="${1:-started}"
    local marker_path="${XDG_RUNTIME_DIR:-}/${REFUSAL_MARKER_NAME}"
    marker_present || return 0
    local refused_at refused_text
    refused_at="$(head -c 32 "$marker_path" 2>/dev/null | tr -cd '0-9')"
    rm -f "$marker_path"
    if [[ -n "$refused_at" ]]; then
        refused_text="refused at '${refused_at}'"
    else
        refused_text='its refusal marker held no time'
    fi
    if [[ "$how" == 'queued' ]]; then
        echo "Toshy login kickstart: the start of Toshy for this desktop session, after a" \
                "gamescope session kept it from starting (${refused_text}), is queued behind" \
                "the session environment gate ('${SESSION_ENV_UNIT}')."
        return 0
    fi
    if [[ "$how" == 'running' ]]; then
        echo "Toshy login kickstart: the config service was already started in this desktop" \
                "session (by a start queued behind the session environment gate, by the" \
                "session monitor, or by hand) after a gamescope session kept it from starting" \
                "(${refused_text}); removed the refusal marker."
        return 0
    fi
    echo "Toshy login kickstart: started Toshy for this desktop session after a gamescope" \
            "session kept it from starting (${refused_text})."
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
            if config_start_job_queued; then
                echo "Toshy login kickstart: the config service's start is queued behind the" \
                        "session environment gate ('${SESSION_ENV_UNIT}'); it starts when the gate" \
                        "lets it through. 'toshy-services-status' shows what it waits for."
                started_after_gamescope queued
                return 0
            fi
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
        echo "Toshy login kickstart: '${dbus_unit}' is failed (result '${result}');" \
                "resetting it and starting it."
        user_systemctl reset-failed "$dbus_unit" >/dev/null 2>&1
        user_systemctl start --no-block "$dbus_unit" >/dev/null 2>&1
    done
}

# Reset and start the config service when it is 'failed' now, loaded, enabled and has no job
# queued, with one line naming its result and exit status. Its 'Restart=always' restarts it
# after a crash or a signal, so it stays failed only after the statuses 78 and 79 of
# 'RestartPreventExitStatus=', its start limit, or a stop that failed; a lingering user manager
# keeps that into the next login, and the session monitor restarts only what it stopped
# itself. The unit's own checks decide again for this session. A config service in any other state (an 'inactive' one can be a stop by
# hand), not enabled, or with a job queued (a start that will run by itself) is left alone.
# The start does not wait ('--no-block'): it may queue behind the session environment gate.
# Sets CONFIG_REVIVED to 'true' when it started it.
CONFIG_REVIVED='false'
start_failed_config() {
    local props prop_name prop_value load_state='' active_state='' result='' main_status=''
    local file_state=''
    props="$(user_systemctl show -p LoadState -p ActiveState -p Result -p ExecMainStatus \
                -p UnitFileState "$CONFIG_UNIT" 2>/dev/null | head -c 2000)"
    while IFS='=' read -r prop_name prop_value; do
        [[ "$prop_value" =~ ^[A-Za-z0-9_-]{0,40}$ ]] || prop_value='(unreadable)'
        case "$prop_name" in
            LoadState)          load_state="$prop_value" ;;
            ActiveState)        active_state="$prop_value" ;;
            Result)             result="$prop_value" ;;
            ExecMainStatus)     main_status="$prop_value" ;;
            UnitFileState)      file_state="$prop_value" ;;
        esac
    done <<< "$props"
    if [[ "$load_state" != 'loaded' || "$active_state" != 'failed' \
            || "$file_state" != 'enabled' ]]; then
        return 0
    fi
    if config_job_queued; then
        return 0
    fi
    echo "Toshy login kickstart: '${CONFIG_UNIT}' is failed (result '${result}', status" \
            "'${main_status}'); resetting it and starting it."
    user_systemctl reset-failed "$CONFIG_UNIT" >/dev/null 2>&1
    user_systemctl start --no-block "$CONFIG_UNIT" >/dev/null 2>&1
    CONFIG_REVIVED='true'
}

# The session environment gate's script: its judge modes give the one rule of a complete
# session environment, shared with the gate and the config service's first-start pause.
SESSION_ENV_SCRIPT="$HOME/.config/toshy/app/scripts/tshysvc-session-env"
ENV_RESTART_MARKER_PREFIX='toshy-kickstart-env-restart'

# A command with the time limit of the 'systemctl' calls, when 'timeout' is there.
limited() {
    if command -v timeout >/dev/null 2>&1; then
        timeout "$CALL_TIMEOUT_SECS" "$@"
    else
        "$@"
    fi
}

# Prints why the running keymapper's environment needs a restart: one line from the gate's
# script on what the keymapper's environment ('/proc/<pid>/environ') lacks by the gate's rule,
# printed only when the user manager's environment is complete by that rule now. Status 1 with
# nothing printed otherwise, and whenever anything cannot be read or judged (no gate script,
# the config service not active, no main process, a process not of this user's, a judge
# status other than 0, 1 and 3).
config_env_incomplete() {
    local props prop_name prop_value config_state='' main_pid='' verdict judge_status
    [[ -x "$SESSION_ENV_SCRIPT" ]] || return 1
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
    limited "$SESSION_ENV_SCRIPT" --check </dev/null >/dev/null 2>&1 || return 1
    verdict="$(limited "$SESSION_ENV_SCRIPT" --judge-file "$environ_path" </dev/null 2>/dev/null)"
    judge_status=$?
    [[ $judge_status -eq 1 || $judge_status -eq 3 ]] || return 1
    printf '%s\n' "${verdict:-(no verdict text)}"
}

# The marker that this login session had its restart for an incomplete environment already,
# or '' when there is no session id or runtime folder of this user's to keep it in.
env_restart_marker() {
    local session_id="${XDG_SESSION_ID:-}" folder="${XDG_RUNTIME_DIR:-}"
    [[ "$session_id" =~ ^[A-Za-z0-9_-]{1,64}$ ]] || return 0
    [[ "$folder" == /* && -d "$folder" && ! -L "$folder" && -O "$folder" ]] || return 0
    printf '%s\n' "${folder%/}/${ENV_RESTART_MARKER_PREFIX}.${session_id}"
}

# Restart the config service once in this login when its keymapper's environment is not
# complete by the gate's rule and the user manager's is, and give the inactive window context
# D-Bus services another look first. The marker counts only as a regular file of this user's
# (not a link); anything else at its path means no restart. Returns 0 when it restarted, 1
# when nothing was done.
restart_config_with_complete_env() {
    local verdict marker dbus_unit unit_state unit_file_state
    verdict="$(config_env_incomplete)" || return 1
    marker="$(env_restart_marker)"
    if [[ -n "$marker" ]]; then
        if [[ -f "$marker" && ! -L "$marker" && -O "$marker" ]]; then
            echo "Toshy login kickstart: the keymapper's environment is still not complete" \
                    "(${verdict}), but this login had its restart for that already" \
                    "('${marker}'); left as it is."
            return 1
        fi
        if [[ -e "$marker" || -L "$marker" ]]; then
            echo "Toshy login kickstart: the keymapper's environment is not complete, but" \
                    "'${marker}' is there and is not a regular file of this user's, so a" \
                    "restart could not be kept to once per login; left as it is."
            return 1
        fi
        if ! ( set -C; : > "$marker" ) 2>/dev/null; then
            echo "Toshy login kickstart: the keymapper's environment is not complete, but the" \
                    "marker '${marker}' could not be made, so a restart could not be kept to" \
                    "once per login; left as it is."
            return 1
        fi
    fi
    echo "Toshy start canary: the login kickstart found the keymapper started with an" \
            "environment that is not complete (${verdict}), while the user manager's is" \
            "complete now; restarting the config service once."
    for dbus_unit in "${DBUS_UNITS[@]}"; do
        unit_state="$(user_systemctl is-active "$dbus_unit" 2>/dev/null)"
        unit_file_state="$(user_systemctl is-enabled "$dbus_unit" 2>/dev/null)"
        if [[ "$unit_state" == 'inactive' && "$unit_file_state" == 'enabled' ]]; then
            echo "Toshy login kickstart: starting '${dbus_unit}' (inactive) for another look" \
                    "at the complete session."
            user_systemctl start --no-block "$dbus_unit" >/dev/null 2>&1
        fi
    done
    user_systemctl restart --no-block "$CONFIG_UNIT" >/dev/null 2>&1
    return 0
}

# Whether the config service has a job of any kind (a start, a stop, ...): left alone then.
config_job_queued() {
    local config_job
    config_job="$(user_systemctl show -p Job "$CONFIG_UNIT" 2>/dev/null | head -c 200)"
    [[ "$config_job" =~ ^Job=[1-9][0-9]{0,9}([[:space:]]|$) ]]
}

# The types of the config service's jobs, one per line ('start', 'stop', 'nop', ...), from
# 'list-jobs', whose lines are "JOB UNIT TYPE STATE". The config service's name is passed as
# the pattern, so the jobs of other units cannot push its lines past the cut below; each
# line's unit is still checked, for a 'systemctl' that lists every job anyway. A line of
# another unit or of another shape is passed over. Prints nothing when the config service
# has no job or the list cannot be read.
# Keep in step with the copies in 'scripts/bin/toshy-services-start.sh' and
# 'scripts/bin/toshy-services-restart.sh'.
config_job_types() {
    local job_list job_id job_unit job_type job_rest
    job_list="$(SYSTEMD_COLORS=0 user_systemctl list-jobs --full --no-legend --no-pager \
                    "$CONFIG_UNIT" 2>/dev/null | head -c 20000; exit "${PIPESTATUS[0]}")" \
        || return 0
    while read -r job_id job_unit job_type job_rest; do
        if [[ "$job_id" =~ ^[1-9][0-9]{0,9}$ && "$job_unit" == "$CONFIG_UNIT" \
                && "$job_type" =~ ^[a-z-]{1,40}$ && -n "$job_rest" ]]; then
            printf '%s\n' "$job_type"
        fi
    done <<< "$job_list"
    return 0
}

# Whether a start job of the config service is queued (a start that waits behind the gate),
# from any of its jobs (a unit can show a 'nop' job beside its real one): a stop under way is
# not a start, and a list that cannot be read counts as no start.
config_start_job_queued() {
    local job_type
    while read -r job_type; do
        case "$job_type" in
            start|restart|reload-or-start) return 0 ;;
        esac
    done <<< "$(config_job_types)"
    return 1
}

# Whether the config service's own start is under way: a job of its own queued (a start that
# waits behind the gate), or the config service already active or activating. The session
# monitor running does not count: it starts the config service only at a session change, so
# a gate pulled in by a companion alone would leave the config service unstarted.
config_start_coming() {
    local config_state
    config_state="$(user_systemctl is-active "$CONFIG_UNIT" 2>/dev/null)"
    case "$config_state" in
        active|activating) return 0 ;;
    esac
    config_start_job_queued
}

sleep 5

if [[ "$(ps -p 1 -o comm= 2>/dev/null)" != *systemd* ]]; then
    exit 0
fi
if ! user_systemctl is-enabled "$SESSMON_UNIT" >/dev/null 2>&1; then
    exit 0
fi

# The gate's state before anything here starts a unit (a companion's start pulls the gate in).
gate_state_before="$(user_systemctl is-active "$SESSION_ENV_UNIT" 2>/dev/null)"

start_failed_companions
start_failed_config

if [[ "$gate_state_before" == 'activating' ]] && config_start_coming; then
    echo "Toshy login kickstart: the session environment gate ('${SESSION_ENV_UNIT}') still" \
            "waits for the desktop's environment, and the config service's start is under" \
            "way or queued behind it; the Toshy services start when it is ready." \
            "'toshy-services-status' shows what it waits for."
    # The session monitor (enabled, checked above) is not behind the gate: a monitor that is
    # down would stay down for this login, since this path leaves before the check below.
    # Started without waiting; it waits for the session by itself.
    sessmon_state="$(user_systemctl is-active "$SESSMON_UNIT" 2>/dev/null | head -c 200)"
    case "$sessmon_state" in
        active|activating|reloading) ;;
        *)
            echo "Toshy login kickstart: the session monitor ('${SESSMON_UNIT}') is not running;" \
                    "starting it without waiting for it."
            user_systemctl start --no-block "$SESSMON_UNIT" >/dev/null 2>&1
            ;;
    esac
    started_after_gamescope queued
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

config_state=''
config_status=''
if [[ "$CONFIG_REVIVED" == 'true' ]]; then
    # Reset and started above: the window context D-Bus services follow, as for a skipped one.
    config_state='revived'
else
    config_props="$(user_systemctl show -p ActiveState -p ExecMainStatus "$CONFIG_UNIT" \
                        2>/dev/null)"
    while IFS='=' read -r prop_name prop_value; do
        case "$prop_name" in
            ActiveState)        config_state="$prop_value" ;;
            ExecMainStatus)     config_status="$prop_value" ;;
        esac
    done <<< "$config_props"
fi

case "$config_state" in
    revived)
        ;;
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
        # Started already (a start queued behind the gate, the session monitor or the user):
        # only the marker goes.
        started_after_gamescope running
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
