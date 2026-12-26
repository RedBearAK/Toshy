#!/usr/bin/env bash
# shellcheck disable=SC2034
VERSION='20261225'


# One command for Toshy's checks and reports: a menu in the terminal, or one tool by name.
# Plain bash on purpose: it has to work when the Toshy Python runtime is broken. (The menu
# for preferences and services is 'toshy-terminal-menu'.)
#
# Exit status: that of the tool, for 'toshy-tools <name>'; 2 for an unknown name or option;
# 126 for a tool that is not executable, 127 for one that is missing.

# To add a tool, add a row; nothing else needs editing. A row is
#   name | file, relative to the folder of this script | what it does, in plain words
# and the description says when a tool changes something, needs a password, or runs on
# until it is stopped. Rows starting with '=' are headings.
TOOLS=(
    "= What Toshy sees"
    "env             | toshy-env.sh              | Distro, desktop and window manager Toshy detects"
    "versions        | toshy-versions.sh         | Versions of the parts of Toshy"
    "window-check    | toshy-window-check.sh     | Class and title of the focused window (Wayland)"
    "machine-id      | toshy-machine-id.sh       | ID for limiting a keymap to this computer"
    "devices         | toshy-devices.sh          | Input devices the keymapper can see"
    "= Keyboard and touchpad"
    "keycheck        | toshy-keycheck.sh         | What a pressed key turns into (asks, STOPS Toshy)"
    "kblayout-check  | toshy-kblayout-check.sh   | Keyboard layout in use, followed until Ctrl+C"
    "xkb-check       | toshy-xkb-check.sh        | Keyboard (XKB) options that may disturb Toshy"
    "detector-check  | toshy-detector-check.sh   | Desktop shortcuts Toshy found (asks which kind)"
    "libinput        | toshy-libinput.sh         | Touchpad while typing (own menu, can install a fix)"
    "= Services"
    "services-status | toshy-services-status.sh  | State of the Toshy services"
    "services-log    | toshy-services-log.sh     | Log of the Toshy services, followed until Ctrl+C"
    "= Reports"
    "env-dump        | ../toshy-env-dump.sh      | Save system details in a zip file (asks first)"
    "perf-test       | ../toshy-perf-test.sh     | Keymapper CPU use while you type (needs 'perf')"
)

# The tools are found beside this script, wherever it was started from or linked to.
if ! script_path="$(readlink -f -- "${BASH_SOURCE[0]}")" || [[ "${script_path}" != /* ]]; then
    echo "ERROR: Cannot find the folder of '${BASH_SOURCE[0]}'." >&2
    exit 1
fi
script_dir="${script_path%/*}"

names=()
files=()
listing=""
for row in "${TOOLS[@]}"; do
    if [[ "${row}" == "="* ]]; then
        listing+=$'\n'"  ${row#= }"$'\n'
        continue
    fi
    IFS='|' read -r name file description <<< "${row}"
    # The words of a row are padded with spaces to line up; names and files hold none.
    names+=("${name// /}")
    files+=("${file// /}")
    printf -v line '  %3d  %-15s %s\n' "${#names[@]}" "${names[-1]}" "${description# }"
    listing+="${line}"
done

print_list() {
    printf '\nToshy checks and reports\n%s\n' "${listing}"
}

print_help() {
    echo "Usage:"
    echo "  toshy-tools                      show the menu (only the list, if not in a terminal)"
    echo "  toshy-tools <name> [arguments]   run one tool; the exit status is the tool's"
    echo "  toshy-tools --list               list the tools"
    echo "  toshy-tools --help               show this help"
    print_list
}

# Sets 'tool_path' from a number of the list or a name, with or without 'toshy-' in front.
# Returns the exit status for a tool that cannot be run, after saying why.
find_tool() {
    local wanted="$1" idx
    tool_path=""
    for idx in "${!names[@]}"; do
        if [[ "${wanted}" == "$((idx + 1))" || "${wanted#toshy-}" == "${names[idx]}" ]]; then
            tool_path="${script_dir}/${files[idx]}"
            break
        fi
    done
    if [[ -z "${tool_path}" ]]; then
        echo "There is no tool '${wanted}'. 'toshy-tools --list' shows them all." >&2
        return 2
    elif [[ ! -f "${tool_path}" ]]; then
        echo "ERROR: The file of this tool is missing: '${tool_path}'" >&2
        return 127
    elif [[ ! -x "${tool_path}" ]]; then
        echo "ERROR: The file of this tool is not executable: '${tool_path}'" >&2
        return 126
    fi
}

leave_menu() {
    # bash 4.2 does not undo 'read -s' when a trap ends the script
    [[ -n "${tty_state:-}" ]] && stty "${tty_state}" 2>/dev/null
    echo
    exit "${1:-0}"
}

run_menu() {
    local choice status tty_state
    while true; do
        trap 'leave_menu 130' INT
        print_list
        # Asked again without the list after a wrong or empty answer
        while true; do
            read -r -p "Number or name of a tool, or 'q' to quit: " choice || leave_menu
            [[ "${choice}" == [qQ] ]] && exit 0
            [[ -n "${choice}" ]] && find_tool "${choice}" && break
        done

        tty_state="$(stty -g 2>/dev/null)"
        # Ctrl+C reaches the tool and this script. A trap that does nothing keeps the menu
        # alive; unlike an ignored signal, it is not passed on to the tool.
        trap ':' INT
        echo
        "${tool_path}"
        status=$?
        trap 'leave_menu 130' INT
        # A tool that was stopped halfway may leave the terminal without echo.
        [[ -n "${tty_state}" ]] && stty "${tty_state}" 2>/dev/null

        printf '\n'
        (( status == 0 )) || echo "(The tool ended with exit status ${status}.)"
        read -r -s -n 1 -p "Press any key to return to the menu: " || leave_menu
        # The rest of a key that sends several characters, such as an arrow key
        while read -r -s -n 1 -t 0.05; do :; done
        echo
    done
}

case "${1:-}" in
    -h|--help)  print_help ;;
    -l|--list)  print_list ;;
    -*)
        echo "Unknown option: '$1'" >&2
        print_help >&2
        exit 2
        ;;
    "")
        if [[ -t 0 && -t 1 ]]; then
            run_menu
        else
            print_list
        fi
        ;;
    *)
        find_tool "$1" || exit
        shift
        exec "${tool_path}" "$@"
        ;;
esac

# End of file #
