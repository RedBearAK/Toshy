#!/usr/bin/env bash


# Where Toshy's login (autostart) entries go: the one definition for the shell scripts, which load
# this file and call toshy_autostart_folders. The Python code has its own in
# 'toshy_common/autostart_folders.py', where the reasons are; the two must agree
# ('tests/test_autostart_folders.py' compares them). Entries are always written to and removed from
# the whole list.


# Puts the folders into the array TOSHY_AUTOSTART_FOLDERS, each one once. They may not exist yet.
#   '~/.config/autostart', always and first
#   '$XDG_CONFIG_HOME/autostart', when that is an absolute path and not the private folder of a
#       snap or a Flatpak app
#   '~/.configtde/autostart' (Trinity on Q4OS), when it is there
toshy_autostart_folders() {
    local -a candidates=("$HOME/.config/autostart") real_paths=()
    local config_home="${XDG_CONFIG_HOME:-}" folder real_path known_path

    if [[ "$config_home" == /* ]]; then
        # 'readlink -m': links resolved, and nothing in the path has to exist
        real_path="$(readlink -m -- "$config_home")"
        if [[ "$real_path" != "$(readlink -m -- "$HOME/snap")"/* &&
                "$real_path" != "$(readlink -m -- "$HOME/.var/app")"/* ]]; then
            candidates+=("${config_home%/}/autostart")
        fi
    fi
    if [[ -d "$HOME/.configtde/autostart" ]]; then
        candidates+=("$HOME/.configtde/autostart")
    fi

    TOSHY_AUTOSTART_FOLDERS=()
    for folder in "${candidates[@]}"; do
        real_path="$(readlink -m -- "$folder")"
        for known_path in "${real_paths[@]}"; do
            [[ "$known_path" == "$real_path" ]] && continue 2
        done
        real_paths+=("$real_path")
        TOSHY_AUTOSTART_FOLDERS+=("$folder")
    done
}


# End of file #
