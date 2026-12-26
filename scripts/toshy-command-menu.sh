#!/usr/bin/env bash
# shellcheck disable=SC2034,SC2154
# SC2034, SC2154: variables are shared with the commands that source this file.


# The menu of the commands 'toshy-tools' and 'toshy-tweaks' (in the folder 'bin' beside this
# file). Sourced, never run. Plain bash (4.2 or later): it has to work when the Toshy Python
# runtime is broken.
#
# The command sets these, then calls 'load_rows' with its table and 'command_menu_main "$@"':
#   script_dir      folder that the files of the table are relative to
#   command_name    what the user types
#   entry_word      what an entry is called: 'tool', 'tweak'
#   list_title      heading of the list
#   run_help        help text for running one entry by name
#   other_command   the command that 't' in the menu changes to; its file is in 'script_dir'
#
# A row of the table is
#   name | file, relative to 'script_dir' | what it does, in plain words
# Rows starting with '=' are headings.
#
# Exit status of the command: that of the entry, for '<command> <name>'; 2 for an unknown name
# or option; 126 for a file that is not executable, 127 for one that is missing.

names=()
files=()
listing=""

load_rows() {
    local row name file description line
    for row in "$@"; do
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
}

# Called with the name of the chosen entry when 'run_command' holds what is about to run: the
# file and its arguments. A command that has to ask first defines its own after sourcing this
# file; it may change 'run_command', and when it returns non-zero nothing is run.
before_run() {
    return 0
}

print_list() {
    printf '\n%s\n%s\n' "${list_title}" "${listing}"
}

print_help() {
    echo "Usage:"
    printf '  %-33s%s\n' \
        "${command_name}" "show the menu (only the list, if not in a terminal)" \
        "${command_name} <name> [arguments]" "${run_help}" \
        "${command_name} --list" "list the ${entry_word}s" \
        "${command_name} --help" "show this help"
    print_list
}

# check_file <what it is> <path>: returns 127 or 126, after saying why, when it cannot be run
check_file() {
    if [[ ! -f "$2" ]]; then
        echo "ERROR: The file of $1 is missing: '$2'" >&2
        return 127
    elif [[ ! -x "$2" ]]; then
        echo "ERROR: The file of $1 is not executable: '$2'" >&2
        return 126
    fi
}

# Sets 'tool_name' and 'tool_path' from a number of the list or a name, with or without
# 'toshy-' in front. Returns the exit status for an entry that cannot be run, after saying why.
find_tool() {
    local wanted="$1" idx
    tool_name=""
    tool_path=""
    for idx in "${!names[@]}"; do
        if [[ "${wanted}" == "$((idx + 1))" || "${wanted#toshy-}" == "${names[idx]}" ]]; then
            tool_name="${names[idx]}"
            tool_path="${script_dir}/${files[idx]}"
            break
        fi
    done
    if [[ -z "${tool_path}" ]]; then
        echo "There is no ${entry_word} '${wanted}'. '${command_name} --list' shows them all." >&2
        return 2
    fi
    check_file "this ${entry_word}" "${tool_path}"
}

# prepare_entry [arguments]: sets 'run_command' for the entry that 'find_tool' found
prepare_entry() {
    run_command=("${tool_path}" "$@")
    before_run "${tool_name}"
}

# The menu has the terminal's second screen, as editors do, so that lists do not pile up. What
# an entry shows goes to the normal screen and is still there after the menu has ended.
on_menu_screen=""
menu_screen() {
    # A text console and GNU screen may have no second one, and would only clear the first
    [[ "${TERM:-dumb}" == @(dumb|linux) || -n "${STY:-}" ]] && return
    on_menu_screen=yes
    printf '\e[?1049h\e[H\e[2J'
}

normal_screen() {
    [[ -n "${on_menu_screen}" ]] && printf '\e[?1049l'
    on_menu_screen=""
}

leave_menu() {
    # bash 4.2 does not undo 'read -s' when a trap ends the script
    [[ -n "${tty_state:-}" ]] && stty "${tty_state}" 2>/dev/null
    echo
    exit "${1:-0}"
}

run_menu() {
    local choice status tty_state other_path="${script_dir}/${other_command}.sh"
    local question="Number or name of a ${entry_word}, 't' for ${other_command}, or 'q' to quit: "
    trap normal_screen EXIT
    while true; do
        trap 'leave_menu 130' INT
        menu_screen
        print_list
        # Asked again without the list after a wrong or empty answer
        while true; do
            read -r -p "${question}" choice || leave_menu
            [[ "${choice}" == [qQ] ]] && exit 0
            if [[ "${choice}" == [tT] ]]; then
                # In place of this menu, so going back and forth does not stack them up
                check_file "'${other_command}'" "${other_path}" || continue
                normal_screen
                exec "${other_path}"
            fi
            [[ -n "${choice}" ]] && find_tool "${choice}" && break
        done

        normal_screen
        printf '\n--- %s %s ---\n' "${command_name}" "${tool_name}"
        tty_state="$(stty -g 2>/dev/null)"
        if prepare_entry; then
            # Ctrl+C reaches the tool and this script. A trap that does nothing keeps the menu
            # alive; unlike an ignored signal, it is not passed on to the tool.
            trap ':' INT
            echo
            "${run_command[@]}"
            status=$?
            trap 'leave_menu 130' INT
            # A tool that was stopped halfway may leave the terminal without echo.
            [[ -n "${tty_state}" ]] && stty "${tty_state}" 2>/dev/null
            printf '\n'
            (( status == 0 )) || echo "(The ${entry_word} ended with exit status ${status}.)"
        fi
        read -r -s -n 1 -p "Press any key to return to the menu: " || leave_menu
        # The rest of a key that sends several characters, such as an arrow key
        while read -r -s -n 1 -t 0.05; do :; done
        echo
    done
}

command_menu_main() {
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
            prepare_entry "$@" || exit
            exec "${run_command[@]}"
            ;;
    esac
}

# End of file #
