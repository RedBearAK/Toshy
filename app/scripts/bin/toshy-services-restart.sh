#!/usr/bin/env bash


# Restart the Toshy services. First stop session monitor so that it doesn't 
# restart config, then restart config, then start session monitor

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

show_progress() {
    echo -n "  ."
}

# The session environment gate ('toshy-session-env.service') holds the services until the
# user manager has the desktop session's environment, with no time limit. One look by its
# script first ('tshysvc-session-env --before-start'): unless the session is fully ready, the
# script prints one line on what the gate waits for or settles on, and the units start without
# waiting for them ('--no-block'), so this command never sits behind the gate. An install from
# before the gate has no such script: the units start as they always did.
# Status 80: the units' own session check says this is a gamescope session ("Game Mode"), where
# their start condition skips the gate and the units; the script prints nothing then, the
# units are started all the same (their condition decides and leaves the refusal marker), and
# the lines at the end say that they do not start in this session.
SESSION_ENV_SCRIPT="$HOME/.config/toshy/app/scripts/tshysvc-session-env"
GAMESCOPE_STATUS=80             # GAMESCOPE_EXIT_STATUS in 'toshy_common/exit_statuses.py'
START_ARGS=()
GAMESCOPE_SESSION='no'
if [[ -x "$SESSION_ENV_SCRIPT" ]]; then
    gate_look=("$SESSION_ENV_SCRIPT" --before-start)
    command -v timeout >/dev/null 2>&1 && gate_look=(timeout -k 1 10 "${gate_look[@]}")
    # The look runs in the background and is waited on, so that Ctrl+C or a stop signal ends
    # the look at once and this command before it changes anything: 'timeout' puts itself in a
    # process group of its own, out of reach of the terminal's Ctrl+C, and bash runs a trap
    # only once a foreground child has returned. 'timeout' passes the TERM on to the look.
    gate_look_pid=''
    gate_look_interrupted() {
        [[ -n "$gate_look_pid" ]] && kill -TERM "$gate_look_pid" 2>/dev/null
        echo
        echo "Interrupted; the Toshy services were not stopped or started."
        exit "$1"
    }
    trap 'gate_look_interrupted 130' INT
    trap 'gate_look_interrupted 143' TERM
    "${gate_look[@]}" </dev/null &
    gate_look_pid=$!
    wait "$gate_look_pid"
    gate_status=$?
    trap - INT TERM
    if [[ $gate_status -ne 0 ]]; then
        START_ARGS=(--no-block)
    fi
    [[ $gate_status -eq $GAMESCOPE_STATUS ]] && GAMESCOPE_SESSION='yes'
    if [[ $gate_status -ne 0 && $gate_status -ne 1 && $gate_status -ne 3 \
            && $gate_status -ne $GAMESCOPE_STATUS ]]; then
        gate_note="Could not ask whether the desktop session is ready (status ${gate_status});"
        printf '%s\n' "${gate_note} starting the Toshy services without waiting for them."
    fi
fi

echo -e "\nRestarting Toshy systemd services..."

# Ran into a bunch of errors for some reason when running this script on Deepin for
# the first time after a fresh Toshy install on fresh VM, so to prevent...
systemctl --user daemon-reload


# Every unit that waits behind the session environment gate is stopped before the gate: a
# stop of the gate while it waits releases the starts queued behind it, and a unit started
# that way would only be killed again by its own stop here (the config service then reads
# 'failed'). The session monitor goes first, so that it does not restart the config service.
systemctl --user stop toshy-session-monitor.service
show_progress
systemctl --user stop toshy-config.service
show_progress
systemctl --user stop toshy-cosmic-dbus.service
show_progress
systemctl --user stop toshy-polo-dbus.service
show_progress
systemctl --user stop toshy-kwin-dbus.service
show_progress
systemctl --user stop toshy-wlroots-dbus.service
show_progress

# The session environment gate looks at the session again at this restart: stopped here, the
# units started below pull it in afresh. (It would stay active otherwise while the start
# notice, which wants it, runs; and a new login in the same user manager would not be checked.)
systemctl --user stop toshy-session-env.service >/dev/null 2>&1

# A D-Bus service that ran out of starts at a slow login (its unit's start limit) stays
# failed, and systemd refuses a new start until the limit's interval has passed. Clear that,
# so a restart (by hand, or by the login kickstart at a later login) always starts them.
systemctl --user reset-failed toshy-cosmic-dbus.service toshy-polo-dbus.service \
    toshy-kwin-dbus.service toshy-wlroots-dbus.service >/dev/null 2>&1

# No pauses between the stops above and the starts below: each 'systemctl --user stop' returns
# when the unit's processes have ended, the companion services do not wait for each other,
# and the keymapper asks again for its window context service until that one owns its bus
# name.
systemctl --user start "${START_ARGS[@]}" toshy-cosmic-dbus.service
show_progress
systemctl --user start "${START_ARGS[@]}" toshy-polo-dbus.service
show_progress
systemctl --user start "${START_ARGS[@]}" toshy-kwin-dbus.service
show_progress
systemctl --user start "${START_ARGS[@]}" toshy-wlroots-dbus.service
show_progress

systemctl --user start "${START_ARGS[@]}" toshy-config.service
show_progress

# No pause before the end message's reads of the config service below either: a plain start
# returns once the service has started, and a start with '--no-block' returns with its job
# queued behind the gate, which the reads report as queued.
systemctl --user start toshy-session-monitor.service
show_progress

# The types of the config service's jobs, one per line ('start', 'stop', 'nop', ...), from
# 'systemctl --user list-jobs', whose lines are "JOB UNIT TYPE STATE". The config service's
# name is passed as the pattern, so the jobs of other units cannot push its lines past the
# cut below; each line's unit is still checked, for a 'systemctl' that lists every job
# anyway. '--no-legend' leaves out the header and footer, '--full' keeps unit names whole,
# and a line of another unit or of another shape is passed over. Prints nothing when the
# config service has no job or the list cannot be read.
# Keep in step with the copies in 'scripts/bin/toshy-services-start.sh' and
# 'scripts/toshy-login-kickstart.sh'.
config_job_types() {
    local job_list job_id job_unit job_type job_rest
    job_list="$(SYSTEMD_COLORS=0 systemctl --user list-jobs --full --no-legend --no-pager \
                    toshy-config.service 2>/dev/null | head -c 20000; exit "${PIPESTATUS[0]}")" \
        || return 0
    while read -r job_id job_unit job_type job_rest; do
        if [[ "$job_id" =~ ^[1-9][0-9]{0,9}$ && "$job_unit" == 'toshy-config.service' \
                && "$job_type" =~ ^[a-z-]{1,40}$ && -n "$job_rest" ]]; then
            printf '%s\n' "$job_type"
        fi
    done <<< "$job_list"
    return 0
}
# Whether the config service has a start queued: a start that waits behind the session
# environment gate, from any of its jobs (a unit can show a 'nop' job beside its real one).
# The lines below say "queued" then, not "did not start". A stop under way (from
# 'toshy-services-stop' run a moment before) is not a start: it cancels the start above or
# stops the config service again right after it.
config_jobs="$(config_job_types)"
config_start_job='no'
config_stop_job='no'
while read -r config_job; do
    case "$config_job" in
        start|restart|reload-or-start) config_start_job='yes' ;;
        stop)                          config_stop_job='yes' ;;
    esac
done <<< "$config_jobs"
# In a gamescope session the starts above are queued behind the gate's start condition for a
# moment before it skips them: not a start that waits for the gate, so not looked for.
config_queued='no'
if [[ "$GAMESCOPE_SESSION" == 'no' && "$config_start_job" == 'yes' ]]; then
    config_queued='yes'
fi
config_state="$(systemctl --user is-active toshy-config.service 2>/dev/null | head -c 200)"

# The units' start condition skips the config service in a gamescope session ("Game Mode")
# without a word on this terminal: say so here, when the session check said so before the
# starts, or when the config service is inactive and the refusal marker is there. A job of
# the config service still listed (a start queued behind the gate, a stop under way) means
# it was not refused just now (the marker can be left from an earlier session), so the
# marker alone counts only when the config service has no job of any type.
refusal_said='no'
if [[ "$GAMESCOPE_SESSION" == 'yes' ]] || [[ -z "$config_jobs" \
        && "$config_state" == "inactive" \
        && -n "${XDG_RUNTIME_DIR}" && -f "${XDG_RUNTIME_DIR}/toshy-gamescope-refusal" ]]; then
    refusal_said='yes'
    echo -e "\nThe config service did not start: this looks like a gamescope session ('Game Mode')." \
            "\nToshy starts at the next login to a desktop session ('toshy-services-log' shows why)."
fi

# The config service not running after its start, with no start queued and no gamescope
# reason given above: say so, with its state, and whether a stop of it is under way. A
# failed config service fails again on a new start, so the advice to start it is left out.
config_down_note=''
config_down_advice="'toshy-services-log' shows why; 'toshy-services-start' starts it."
if [[ "$refusal_said" == 'no' && "$config_queued" == 'no' ]]; then
    case "$config_state" in
        inactive|failed|deactivating)
            config_down_note="state '${config_state}'"
            if [[ "$config_stop_job" == 'yes' && "$config_start_job" == 'no' ]]; then
                config_down_note+=", a stop of it under way"
            fi
            [[ "$config_state" == 'failed' ]] && config_down_advice="'toshy-services-log' shows why."
            ;;
    esac
fi

# The keymapper's problem with ignoring the first modifier key press after startup
# was fixed in 'xwaykeyz' 1.5.4, so we don't need to have these reminders anymore!
# echo -e "\nToshy systemd services restarted.\n\nRemember to tap a modifier key before trying shortcuts!\n"
if [[ "$GAMESCOPE_SESSION" == 'yes' ]]; then
    echo -e "  done.\nToshy systemd services not started: they do not start in this gamescope" \
            "session ('Game Mode') and start at the next login to a desktop session.\n"
elif [[ "$config_queued" == 'yes' ]]; then
    echo -e "  done.\nToshy systemd services queued: their start waits behind the session environment" \
            "gate ('toshy-session-env.service') and goes on by itself when the gate lets it" \
            "through ('toshy-services-status' shows what it waits for).\n"
elif [[ -n "$config_down_note" ]]; then
    echo -e "  done.\nToshy systemd services restarted, but not the config service: it is not" \
            "running (${config_down_note}). ${config_down_advice}\n"
else
    echo -e "  done.\nToshy systemd services restarted.\n"
fi
