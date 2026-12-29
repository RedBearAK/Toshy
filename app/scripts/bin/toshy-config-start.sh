#!/usr/bin/env bash


# Start the Toshy manual script

show_usage() {
    echo "Usage: toshy-config-start [--background | --foreground]"
    echo
    echo "  --background  Start Toshy apart from this terminal, which can then be closed. Says"
    echo "                whether the keymapper got ready. This is what happens in a terminal."
    echo "  --foreground  Stay and become the keymapper, with its messages here. Ctrl+C or closing"
    echo "                the terminal stops it. This is what happens without a terminal."
}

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

script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# For toshy_systemd_lacks_user_services(), true on CentOS 7. Without the file, the answer is no.
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-user-services.sh" 2>/dev/null

# Run this script again with '--foreground' in a session of its own, wait until its keymapper is
# ready, and return 0 only then. Closing a terminal sends SIGHUP to the programs of its session,
# so a process in another session, with nothing open on the terminal, does not notice. ('nohup'
# only has SIGHUP ignored, also by every program that the keymapper starts later.)
start_in_background() {
    local log_file pid status waited=0 limit=30
    log_file="$HOME/.local/state"
    [[ "${XDG_STATE_HOME:-}" == /* ]] && log_file="$XDG_STATE_HOME"
    log_file+="/toshy/config-start.log"
    # A new file for each start: a keymapper that still ends keeps writing to the old one
    if ! { mkdir -p "${log_file%/*}" && rm -f "$log_file" && ( umask 077; : > "$log_file" ); }; then
        log_file="$(mktemp)" || return 1
    fi

    echo "Starting Toshy in the background. Its messages go to '${log_file}'."
    if [[ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
        echo "This terminal does not belong to a desktop session (no DISPLAY or WAYLAND_DISPLAY), so"
        echo "Toshy will not see its windows. Run this in a terminal of the desktop session instead."
    fi
    echo "Waiting for the keymapper to be ready, for up to ${limit} s..."
    trap 'echo; echo "Not waiting any longer. To stop Toshy: toshy-config-stop"; exit 130' INT
    # In a script, a command started with '&' is not a process group leader. So 'setsid' does not
    # fork, and '$!' stays the process id through every 'exec', up to the keymapper.
    if command -v setsid >/dev/null 2>&1; then
        setsid "$BASH" "$script_path" --foreground </dev/null >>"$log_file" 2>&1 &
    else
        trap '' HUP
        "$BASH" "$script_path" --foreground </dev/null >>"$log_file" 2>&1 &
        trap - HUP
    fi
    pid=$!

    SECONDS=0
    while (( SECONDS < limit )); do
        if ! kill -0 "$pid" 2>/dev/null; then
            wait "$pid"
            status=$?
            echo "Toshy did not start, or was stopped (exit status ${status}). The end of the log:"
            tail -n 15 "$log_file"
            return $(( status == 0 ? 1 : status ))
        fi
        if grep -qs 'Ready to process input' "$log_file"; then
            echo "Toshy is running, and keeps running when this terminal is closed."
            # Without systemd, the session monitor started below ends it at the logout.
            if [[ -r /proc/1/comm ]] && [[ "$(< /proc/1/comm)" == 'systemd' ]] \
                    && ! toshy_systemd_lacks_user_services 2>/dev/null; then
                echo "It may also keep running after a logout, unlike the Toshy services."
                echo "To go back to the services: toshy-services-start"
            fi
            echo "To stop it: toshy-config-stop"
            return 0
        fi
        if (( SECONDS >= waited + 10 )); then
            waited=$SECONDS
            echo "Still waiting for the keymapper (process '${pid}') to be ready, ${waited} s of ${limit} s."
        fi
        sleep 0.2
    done
    echo "The keymapper (process '${pid}') runs, but is not ready after ${limit} s. It is left running."
    echo "What it waits for may be in the log. To stop it: toshy-config-stop"
    return 1
}

case "$#:${1:-}" in
    0:)
        # A caller without a terminal (a login autostart entry, a supervisor) keeps the process
        if [[ -t 0 || -t 1 || -t 2 ]]; then
            start_in_background
            exit
        fi
        ;;
    1:--background)     start_in_background; exit ;;
    1:--foreground)     ;;
    1:-h|1:--help)      show_usage; exit 0 ;;
    *)                  show_usage >&2; exit 2 ;;
esac

# Set by the session monitor of systems without systemd when it starts the keymapper again after
# another user's turn at the screen: this session's virtual terminal. There is no splash then,
# and no program started below inherits it.
session_return="${TOSHY_SESSION_RETURN:-}"
unset TOSHY_SESSION_RETURN
[[ "$session_return" =~ ^tty[0-9]+$ ]] || session_return=''

"$HOME/.local/bin/toshy-services-stop"

############################  COMPANION D-BUS SERVICES  #####################################

# start KWIN D-Bus service in case we are using kwin_wayland (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-kwin-dbus-service" >/dev/null 2>&1 &

# start COSMIC D-Bus service in case we are using cosmic-comp (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-cosmic-dbus-service" >/dev/null 2>&1 &

# start Polo D-Bus service in case we are using the Polo compositor (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-polo-dbus-service" >/dev/null 2>&1 &

# start Wlroots D-Bus service in case we are using a wlroots-based WM (it will stop itself if not)
nohup "${HOME}/.local/bin/toshy-wlroots-dbus-service" >/dev/null 2>&1 &


# No pause for the D-Bus services started above: the keymapper waits for its window context
# service itself (it asks again every 0.25 s for the first 5 s, then every 3 s, and logs the
# wait only past 1 s).

# Resolve and activate the Toshy Python runtime (venv or external)
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1

# The keymapper finds "toshy_common" for the config file with this. The default config file puts
# its folder on the path itself, but a config file from another Toshy version may look elsewhere.
toshy_prepend_pythonpath "${TOSHY_PROGRAM_FOLDER}"

# overcome a possible strange and rare problem connecting to X display
if command -v xhost &> /dev/null; then
    if [[ "$XDG_SESSION_TYPE" == "x11" ]]; then
        xhost +local:
    fi
fi

# The start splash of an earlier config-only start, if one still shows (see below), stopped
# before the keymapper: it would show 'did not start' for the keymapper stopped here. Matched
# by its whole command line (see the helper), so that a program with the file open is not
# signalled. 'toshy-config-start-verbose', 'toshy-config-stop', 'tshysvc-config' and
# 'toshy_common/keycheck.py' stop it in the same way.
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-stop-earlier.sh" && toshy_stop_config_start_splash
# The session monitor of an earlier start, stopped before its keymapper: each start brings its own
toshy_stop_session_monitor

# Stopped only here, right before the new keymapper: of two starts at nearly the same moment,
# the later one stops the keymapper of the other.
pkill -f "bin/xwaykeyz"
pkill -f "bin/keyszer"
# systemctl stop xkeysnail.service
pkill -f "bin/xkeysnail"

if command -v xwaykeyz >/dev/null 2>&1; then
    # The start splash ('start_splash' preference): a program beside the keymapper, never
    # between it and its output. It is given the process id the keymapper gets here ('exec'
    # keeps the shell's '$$') and only reads /proc. Started from a subshell, so it is not a
    # child of the keymapper, with no input; the keymapper's stdout and stderr are not
    # touched, and nothing here waits for it. Missing or failing, it changes nothing.
    start_notice="${TOSHY_PROGRAM_FOLDER}/scripts/toshy-config-start-notice.py"
    if [[ -n "${TOSHY_PYTHON:-}" ]] && [[ -f "$start_notice" ]] && [[ -z "$session_return" ]]; then
        ( cd / && exec "${TOSHY_PYTHON}" -I -u "$start_notice" --pid="$$" </dev/null & )
    fi
    # Without systemd, and on CentOS 7, the session monitor ends the keymapper at the logout, and
    # stops it while another session is in front. Started like the splash, for the same process id;
    # missing or failing, it changes nothing either.
    session_monitor="${TOSHY_PROGRAM_FOLDER}/scripts/toshy-session-monitor-no-systemd.py"
    if [[ -n "${TOSHY_PYTHON:-}" ]] && [[ -f "$session_monitor" ]] \
            && [[ -r /proc/1/comm ]] && { [[ "$(< /proc/1/comm)" != 'systemd' ]] \
                || toshy_systemd_lacks_user_services 2>/dev/null; }; then
        ( cd / && exec "${TOSHY_PYTHON}" -I -u "$session_monitor" --pid="$$" \
                    ${session_return:+--screen="$session_return"} </dev/null & )
    fi
    # '--flush': each message is in the log at once (start_in_background() looks for one)
    exec xwaykeyz --flush -w -c "${TOSHY_CONFIG_FOLDER}/toshy_config.py"
else
    echo -e "The \"xwaykeyz\" command was not found in: \n$PATH."
    echo "Toshy config cannot be loaded until \"xwaykeyz\" is available."
    exit 1
fi
