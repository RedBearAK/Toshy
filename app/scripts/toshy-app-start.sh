#!/usr/bin/env bash
# Repo location: toshy/app/scripts/toshy-app-start.sh

# Sourced-only helper for the launchers of the two desktop apps ('toshy-tray' and 'toshy-gui').
# It only defines functions. Typed in a terminal, the app is started apart from it, so that the
# terminal can be closed. Everywhere else the launcher becomes the app, as a desktop expects.
#
# The launchers source this file from its place beside them ('../' from 'bin').


# Guard: this file must be sourced, not executed.
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "toshy-app-start.sh is meant to be sourced by other scripts, not executed." >&2
    exit 1
fi


# Whether the launcher was typed in a terminal of a desktop session. Without a display (over ssh,
# for one) the app cannot open, and takes some seconds to say so: that is best seen in place. The
# text console (such as '/dev/tty1') does not count: a desktop started from there with 'startx'
# hands it on to every app it launches.
toshy_app_in_terminal() {
    local fd
    [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] || return 1
    for fd in 0 1 2; do
        if [[ -t "$fd" ]]; then
            case "$(readlink "/proc/$$/fd/${fd}")" in
                /dev/tty[0-9]*|/dev/console)    ;;
                *)                              return 0 ;;
            esac
        fi
    done
    return 1
}

# Start the command "$3"... in a session of its own, with its output in the log "$1".log, and
# watch it for a moment: an app that cannot start has to say so here. "$2" is what to say first.
# Returns 0 when it runs, or the exit status of an app that ended.
toshy_app_start_apart() {
    local name="$1" start_text="$2" log_file pid status limit=3
    shift 2
    log_file="$HOME/.local/state"
    [[ "${XDG_STATE_HOME:-}" == /* ]] && log_file="$XDG_STATE_HOME"
    log_file+="/toshy/${name}.log"
    # A new file for each start: an app that is being replaced keeps writing to the old one
    if ! { mkdir -p "${log_file%/*}" && rm -f "$log_file" && ( umask 077; : > "$log_file" ); }; then
        log_file="$(mktemp)" || log_file='/dev/null'
    fi

    echo "$start_text"
    echo "Its messages go to '${log_file}'. Watching for up to ${limit} s whether it ends early..."
    # In a script, a command started with '&' is not a process group leader. So 'setsid' does not
    # fork, and '$!' is the process id of the app. The app leaves the terminal's session, whose
    # programs get SIGHUP when the terminal is closed.
    if command -v setsid >/dev/null 2>&1; then
        setsid "$@" </dev/null >>"$log_file" 2>&1 &
    else
        trap '' HUP
        "$@" </dev/null >>"$log_file" 2>&1 &
        trap - HUP
    fi
    pid=$!
    trap 'echo; kill -0 "$pid" 2>/dev/null && echo "Not watching any longer. The app keeps running."; exit 130' INT

    SECONDS=0
    while (( SECONDS < limit )); do
        if ! kill -0 "$pid" 2>/dev/null; then
            wait "$pid"
            status=$?
            echo "The app ended (exit status ${status}). The end of its messages:"
            tail -n 40 "$log_file"
            return "$status"
        fi
        sleep 0.1
    done
    echo "It has started, and keeps running when this terminal is closed. If it goes away, that"
    echo "file may say why."
    echo "To keep it in the terminal instead, with its messages: toshy-${name} --foreground"
}

# Run the app "$1" ('tray' or 'gui') with the command "$3"..., apart from the terminal or in place
# of this shell. '--foreground' and '--background' choose, and are not passed on.
toshy_run_app() {
    local name="$1" start_text="$2" arg mode=''
    local -a command_line=()
    shift 2
    for arg in "$@"; do
        case "$arg" in
            --foreground|--background)  mode="${arg#--}" ;;
            # The help is for reading here
            -h|--help)                  mode='foreground'; command_line+=("$arg") ;;
            *)                          command_line+=("$arg") ;;
        esac
    done
    if [[ -z "$mode" ]] && toshy_app_in_terminal; then
        mode='background'
    fi
    if [[ "$mode" == 'background' ]]; then
        toshy_app_start_apart "$name" "$start_text" "${command_line[@]}"
        exit
    fi
    exec "${command_line[@]}"
}

# End of file #
