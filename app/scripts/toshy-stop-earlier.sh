#!/usr/bin/env bash
# Repo location: toshy/app/scripts/toshy-stop-earlier.sh

# Sourced-only helper for the scripts that stop an earlier copy of one of Toshy's own programs
# before they start a new one. It only defines functions. Each program is recognised by the whole
# command line that Toshy starts it with, so an editor that has the file open, or a program of
# the same name in another folder, is not signalled:
#
#   <anything>/bin/python -u <home>/.config/toshy/app/<service folder>/<file>.py
#   <anything>/bin/python -I -u <home>/.config/toshy/app/scripts/toshy-config-start-notice.py --pid=<pid>
#   <anything>/bin/python -I -u <home>/.config/toshy/app/scripts/toshy-session-monitor-no-systemd.py --pid=<pid>
#       (or with ' --screen=tty<number>' at the end)
#
# A program started by an older version keeps running through an update, so its forms match too:
#   - without 'app/': Toshy's files were directly in the config folder before 2026-12-26
#   - a service without '-u' (before 2025-12-20), or as a bare 'python3' (before 2025-02-22)
#
# The interpreter is not compared further. The one of a Nix runtime is a wrapper script: the
# command line first reads '<shell> -e <home>/.local/state/toshy/runtime/bin/python -u ...' and
# then '/nix/store/<name>/bin/python -u ...'.
#
# The scripts source this file from its place beside them ('../' from 'bin'), not from the
# config folder: the uninstall can run the copy of 'toshy-config-stop' in the repository.
#
# 'nonsystemd_dbus_service_pattern()' in 'setup_toshy.py' is the same rule for the uninstall; a
# test compares them.


# Guard: this file must be sourced, not executed.
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "toshy-stop-earlier.sh is meant to be sourced by other scripts, not executed." >&2
    exit 1
fi


# Print "$1" as an extended regular expression that matches it literally, in the form that both
# 'pkill' from procps and the one from busybox read.
toshy_regex_literal() {
    local text="$1" escaped='' char idx
    for (( idx = 0; idx < ${#text}; idx++ )); do
        char="${text:idx:1}"
        case "$char" in
            '.'|'['|"\\"|'('|')'|'*'|'+'|'?'|'{'|'|'|'^'|'$')   escaped+="\\${char}" ;;
            *)                                                  escaped+="$char" ;;
        esac
    done
    printf '%s' "$escaped"
}

# Print the pattern for Toshy's own program "$1" (its path in the program folder), with "$2" the
# pattern of the interpreter's options and "$3" the pattern of the program's arguments. The home
# folder is taken as $HOME has it, with or without slashes at its end, and as its real path when
# $HOME goes through a link.
toshy_own_program_pattern() {
    local home="${HOME:-}" real_home homes
    if [[ "$home" != /* ]]; then
        echo "HOME is not an absolute path: '${home}'." >&2
        return 1
    fi
    real_home="$(cd -P -- "$home" >/dev/null 2>&1 && pwd -P)"
    while [[ "$home" == */ ]]; do home="${home%/}"; done
    homes="$(toshy_regex_literal "$home")"
    if [[ "$real_home" == /?* && "$real_home" != "$home" ]]; then
        homes="(${homes}|$(toshy_regex_literal "$real_home"))"
    fi
    printf '%s' "^(.*/bin/)?python3?${2} ${homes}/+\\.config/toshy/(app/)?$(toshy_regex_literal "$1")${3}\$"
}

# Send the stop signal to this user's processes that match toshy_own_program_pattern(). Returns
# the status of 'pkill': 0 when something was signalled, 1 when nothing was running.
toshy_stop_own_program() {
    local pattern
    if ! command -v pkill >/dev/null 2>&1; then
        echo "The 'pkill' command was not found: an earlier '${1##*/}' is not stopped." >&2
        return 127
    fi
    pattern="$(toshy_own_program_pattern "$@")" || return 2
    pkill -u "$UID" -f "$pattern"
}

# Stop the D-Bus service "$1", such as 'kwin-dbus-service/toshy_kwin_dbus_service.py'.
toshy_stop_earlier_service() {
    toshy_stop_own_program "$1" '( -u)?' ''
}

# Stop the start splash of an earlier config-only start ('toshy-config-start').
toshy_stop_config_start_splash() {
    toshy_stop_own_program 'scripts/toshy-config-start-notice.py' ' -I -u' ' --pid=[0-9]+'
}

# Stop the session monitor of an earlier config-only start, which exists only without systemd
# and on CentOS 7.
toshy_stop_session_monitor() {
    toshy_stop_own_program 'scripts/toshy-session-monitor-no-systemd.py' ' -I -u' \
        ' --pid=[0-9]+( --screen=tty[0-9]+)?'
}

# End of file #
