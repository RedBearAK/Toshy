#!/usr/bin/env bash

# Script to make Konsole terminal emulator in KDE Plasma have the settings I want


KDE_ver="$KDE_SESSION_VERSION"

# Check if we're actually in KDE
if [ -z "$KDE_ver" ]; then
    echo "KDE_SESSION_VERSION is not set or is empty. Not in KDE? Exiting."
    exit 1
else
    # Single quotes inside double quotes do not block variable expansion
    echo "Detected KDE_SESSION_VERSION: '${KDE_ver}'"
    kwriteconfig_cmd="kwriteconfig${KDE_ver}"
    kreadconfig_cmd="kreadconfig${KDE_ver}"
fi

# See if the relevant 'kwriteconfig' and 'kreadconfig' command variations are available
for config_cmd in "$kwriteconfig_cmd" "$kreadconfig_cmd"; do
    if ! command -v "$config_cmd" > /dev/null 2>&1; then
        echo "The necessary '$config_cmd' is missing."
        exit 1
    fi
done

read_setting() {
    "$kreadconfig_cmd" --file "$1" --group "$2" --key "$3"
}

# Writes one setting of the profile 'profile_path', unless it has that value, and reads it back
set_in_profile() {
    local group="$1" key="$2" value="$3"
    [ "$(read_setting "$profile_path" "$group" "$key")" = "$value" ] && return 0
    "$kwriteconfig_cmd" --file "$profile_path" --group "$group" --key "$key" "$value"
    [ "$(read_setting "$profile_path" "$group" "$key")" = "$value" ] && return 0
    echo "Could not write '${key}' to the profile '${profile_path}'."
    return 1
}

# Finds the file of the default profile the way Konsole does: 'profile_path' is empty when
# Konsole uses its built-in profile, which has no file.
find_default_profile() {
    local folder candidate default_file system_folders
    profile_path=''
    default_file="$(read_setting konsolerc "Desktop Entry" "DefaultProfile")" || {
        echo "Could not read the name of the default profile from 'konsolerc'."
        return 1
    }
    [ -n "$default_file" ] || return 0
    if [[ "$default_file" == */* ]]; then
        echo "The default profile in 'konsolerc' is not a plain file name: '${default_file}'"
        return 1
    fi

    IFS=':' read -r -a system_folders <<< "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    for folder in "$data_home" "${system_folders[@]}"; do
        candidate="${folder%/}/konsole/${default_file}"
        # Of two files with this name Konsole uses the one whose path sorts last. That is mostly
        # the system's, even when the user has a copy.
        if [[ "$folder" == /* && "$default_file" == *.profile && -f "$candidate" \
                && "$candidate" > "$profile_path" ]]; then
            profile_path="$candidate"
        fi
    done
    if [ -z "$profile_path" ]; then
        echo "The default profile '${default_file}' does not exist, so Konsole uses its built-in one."
    fi
}

# Makes a profile that takes all other settings from 'parent', and makes it the default. One
# that an earlier run made is used again; any other file with the name is left alone.
use_new_profile() {
    local parent="$1" name='Toshy' number=1
    profile_path="${user_folder}/${name}.profile"
    while [ -e "$profile_path" ] || [ -L "$profile_path" ]; do
        [ -w "$profile_path" ] &&
            [ "$(read_setting "$profile_path" "General" "Parent")" = "$parent" ] && break
        number=$((number + 1))
        name="Toshy ${number}"
        profile_path="${user_folder}/${name}.profile"
    done

    # Konsole ignores a profile without a name, and saves it as '<name>.profile'
    mkdir -p "$user_folder" &&
        set_in_profile "General" "Parent" "$parent" &&
        set_in_profile "General" "Name" "$name" &&
        turn_off_in_profile &&
        "$kwriteconfig_cmd" --file konsolerc --group "Desktop Entry" \
            --key "DefaultProfile" "${name}.profile" ||
        return 1
    echo "Konsole's default profile is now '${name}'. Its other settings are those of '${parent_name}'."
}

turn_off_in_profile() {
    # Word mode draws a long run of characters such as '=' as one piece, which can end up
    # shorter or longer than the same number of other characters: boxed text looks misaligned.
    set_in_profile "Appearance" "WordMode" 'false' || return 1
    # While a program uses the kitty keyboard protocol, Konsole ignores its own key bindings. The
    # multiplexer 'herdr' uses it, but hands Shift+Enter to Claude Code as a plain Enter. With
    # the protocol off, a key binding for Shift+Enter that sends '\E\r' gives the newline.
    set_in_profile "Terminal Features" "KittyKeyboardEnabled" 'false'
}

# These two settings are kept in each profile, not in 'konsolerc'. Only the default is changed.
set_up_default_profile() {
    local data_home="${XDG_DATA_HOME:-}" user_folder profile_path parent_name other
    [[ "$data_home" == /* ]] || data_home="${HOME}/.local/share"
    data_home="${data_home%/}"
    user_folder="${data_home}/konsole"

    if [ "$(read_setting konsolerc "LightDarkTheme" "SyncProfileWithSystemTheme")" = 'true' ]; then
        echo "Konsole is set to choose its profile by the light or dark theme, not by the default."
        return 1
    fi

    find_default_profile || return 1
    if [ -z "$profile_path" ]; then
        parent_name='Built-in'
        use_new_profile 'FALLBACK/' || return 1
    else
        parent_name="$(read_setting "$profile_path" "General" "Name")"
        if [ ! -r "$profile_path" ] || [ -z "$parent_name" ]; then
            echo "Konsole's default profile cannot be read or has no name: '${profile_path}'"
            return 1
        elif [[ "$profile_path" != "$user_folder"/* ]]; then
            use_new_profile "$profile_path" || return 1
        elif [ ! -w "$profile_path" ]; then
            echo "Konsole's default profile is write-protected: '${profile_path}'"
            return 1
        else
            turn_off_in_profile || return 1
        fi
    fi

    echo "Turned off in the profile '${profile_path}':"
    echo "  - Word mode, which can make boxed text look misaligned"
    echo "  - Kitty keyboard protocol (Konsole 26.08 and later), which can bypass Konsole's"
    echo "    own key bindings, such as one for Shift+Enter"
    echo "Programs that use that protocol then see keys such as Ctrl+Enter as a plain Enter, and"
    echo "without Word mode a font may no longer show its ligatures."
    echo "To turn them on again: Settings > Manage Profiles, edit the profile, then"
    echo "Appearance > Complex Text Layout > Word mode, and Advanced > Kitty keyboard protocol."
    for other in "$user_folder"/*.profile; do
        if [ -f "$other" ] && [ "$other" != "$profile_path" ]; then
            echo "Your other profiles have their own settings and were not changed."
            break
        fi
    done
}

# Only try to do this in KDE 5 or 6
if [ "$KDE_ver" = "5" ] || [ "$KDE_ver" = "6" ]; then

    echo "Setting up Konsole the way I like it..."

    # Any command below that fails is noted, and the others still run
    write_failed=''
    trap 'write_failed=yes' ERR

    # [TabBar]
    # ExpandTabWidth=true
    # TabBarPosition=Bottom

    "$kwriteconfig_cmd" --file konsolerc --group "TabBar" --key "ExpandTabWidth" 'true'
    "$kwriteconfig_cmd" --file konsolerc --group "TabBar" --key "TabBarPosition" 'Bottom'

    if ! set_up_default_profile; then
        write_failed=yes
        echo "Word mode and the Kitty keyboard protocol were not both turned off."
    fi

    # Konsole reads these settings only when it starts, and has no call to read them again.
    # 'New Window' opens a window of the same process; it does not write its old values back.
    # Its dialog for a profile does: it saves all the values that were in the file at the start.
    echo "Konsole uses these settings when it is started. One that is running now keeps the old"
    echo "ones, also in windows opened from it, until all its windows are closed. Do not edit the"
    echo "profile in it before that: this can write the old ones back."

    if [ -n "$write_failed" ]; then
        echo "Finished, but some settings could not be written."
        exit 1
    fi

    echo "Finished."

fi
