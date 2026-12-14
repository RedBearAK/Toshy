#!/usr/bin/env bash


# "Install" the bin commands as symlinks in user-local bin location.

# Check if the script is being run as root
if [[ ${EUID} -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $USER and $HOME environment variables are not empty
if [[ -z ${USER} ]] || [[ -z ${HOME} ]]; then
    echo "\$USER and/or \$HOME environment variables are not set. We need them."
    exit 1
fi


TOSHY_BIN="${HOME}/.config/toshy/scripts/bin"
LOCAL_BIN="${HOME}/.local/bin"

echo -e "\nInstalling Toshy terminal commands..."

mkdir -p "${LOCAL_BIN}"

ln -sf "${TOSHY_BIN}/toshy-share.sh"                    "${LOCAL_BIN}/toshy-share"
ln -sf "${TOSHY_BIN}/toshy-systemd-setup.sh"            "${LOCAL_BIN}/toshy-systemd-setup"
ln -sf "${TOSHY_BIN}/toshy-systemd-remove.sh"           "${LOCAL_BIN}/toshy-systemd-remove"
ln -sf "${TOSHY_BIN}/toshy-services-status.sh"          "${LOCAL_BIN}/toshy-services-status"
ln -sf "${TOSHY_BIN}/toshy-services-disable.sh"         "${LOCAL_BIN}/toshy-services-disable"
ln -sf "${TOSHY_BIN}/toshy-services-enable.sh"          "${LOCAL_BIN}/toshy-services-enable"
ln -sf "${TOSHY_BIN}/toshy-services-restart.sh"         "${LOCAL_BIN}/toshy-services-restart"
ln -sf "${TOSHY_BIN}/toshy-services-start.sh"           "${LOCAL_BIN}/toshy-services-start"
ln -sf "${TOSHY_BIN}/toshy-services-stop.sh"            "${LOCAL_BIN}/toshy-services-stop"
ln -sf "${TOSHY_BIN}/toshy-services-log.sh"             "${LOCAL_BIN}/toshy-services-log"
ln -sf "${TOSHY_BIN}/toshy-config-start.sh"             "${LOCAL_BIN}/toshy-config-start"
ln -sf "${TOSHY_BIN}/toshy-config-stop.sh"              "${LOCAL_BIN}/toshy-config-stop"
ln -sf "${TOSHY_BIN}/toshy-config-restart.sh"           "${LOCAL_BIN}/toshy-config-restart"
ln -sf "${TOSHY_BIN}/toshy-idempotent-autostart.sh"     "${LOCAL_BIN}/toshy-idempotent-autostart"
ln -sf "${TOSHY_BIN}/toshy-config-start-verbose.sh"     "${LOCAL_BIN}/toshy-debug"
ln -sf "${TOSHY_BIN}/toshy-tray.sh"                     "${LOCAL_BIN}/toshy-tray"
ln -sf "${TOSHY_BIN}/toshy-gui.sh"                      "${LOCAL_BIN}/toshy-gui"
ln -sf "${TOSHY_BIN}/toshy-terminal-menu.sh"            "${LOCAL_BIN}/toshy-terminal-menu"
ln -sf "${TOSHY_BIN}/toshy-env.sh"                      "${LOCAL_BIN}/toshy-env"
ln -sf "${TOSHY_BIN}/toshy-venv.sh"                     "${LOCAL_BIN}/toshy-venv"
ln -sf "${TOSHY_BIN}/toshy-fnmode.sh"                   "${LOCAL_BIN}/toshy-fnmode"
ln -sf "${TOSHY_BIN}/toshy-touchbar.sh"                 "${LOCAL_BIN}/toshy-touchbar"
ln -sf "${TOSHY_BIN}/toshy-devices.sh"                  "${LOCAL_BIN}/toshy-devices"
ln -sf "${TOSHY_BIN}/toshy-keycheck.sh"                 "${LOCAL_BIN}/toshy-keycheck"
ln -sf "${TOSHY_BIN}/toshy-libinput.sh"                 "${LOCAL_BIN}/toshy-libinput"
ln -sf "${TOSHY_BIN}/toshy-versions.sh"                 "${LOCAL_BIN}/toshy-versions"
ln -sf "${TOSHY_BIN}/toshy-reinstall.sh"                "${LOCAL_BIN}/toshy-reinstall"
ln -sf "${TOSHY_BIN}/toshy-xkb-check.sh"                "${LOCAL_BIN}/toshy-xkb-check"
ln -sf "${TOSHY_BIN}/toshy-machine-id.sh"               "${LOCAL_BIN}/toshy-machine-id"
ln -sf "${TOSHY_BIN}/toshy-kblayout-check.sh"           "${LOCAL_BIN}/toshy-kblayout-check"
ln -sf "${TOSHY_BIN}/toshy-detector-check.sh"           "${LOCAL_BIN}/toshy-detector-check"
ln -sf "${TOSHY_BIN}/toshy-kwin-dbus-service.sh"        "${LOCAL_BIN}/toshy-kwin-dbus-service"
ln -sf "${TOSHY_BIN}/toshy-cosmic-dbus-service.sh"      "${LOCAL_BIN}/toshy-cosmic-dbus-service"
ln -sf "${TOSHY_BIN}/toshy-polo-dbus-service.sh"        "${LOCAL_BIN}/toshy-polo-dbus-service"
ln -sf "${TOSHY_BIN}/toshy-wlroots-dbus-service.sh"     "${LOCAL_BIN}/toshy-wlroots-dbus-service"


echo ""
echo "Finished installing Toshy terminal commands:"
echo ""
echo "- toshy-share"
echo "- toshy-systemd-setup"
echo "- toshy-systemd-remove"
echo "- toshy-services-status"
echo "- toshy-services-disable"
echo "- toshy-services-enable"
echo "- toshy-services-restart"
echo "- toshy-services-start"
echo "- toshy-services-stop"
echo "- toshy-services-log"
echo "- toshy-config-start"
echo "- toshy-config-stop"
echo "- toshy-config-restart"
echo "- toshy-idempotent-autostart"
echo "- toshy-debug"
echo "- toshy-tray"
echo "- toshy-gui"
echo "- toshy-terminal-menu"
echo "- toshy-env"
echo "- toshy-venv"
echo "- toshy-fnmode"
echo "- toshy-touchbar"
echo "- toshy-devices"
echo "- toshy-keycheck"
echo "- toshy-libinput"
echo "- toshy-versions"
echo "- toshy-reinstall"
echo "- toshy-xkb-check"
echo "- toshy-machine-id"
echo "- toshy-kblayout-check"
echo "- toshy-detector-check"
echo "- toshy-kwin-dbus-service"
echo "- toshy-cosmic-dbus-service"
echo "- toshy-polo-dbus-service"
echo "- toshy-wlroots-dbus-service"
echo ""
echo "The commands may not be available until you close the current terminal, or "
echo "run 'hash -r', or source your shell RC file to refresh executable hash table."
echo ""




####################################################################################################
####################################################################################################
####################################################################################################
####################################################################################################

# Current generation of code that tries to make sure ~/.local/bin/ is in the user's PATH


LOCAL_BIN="${HOME}/.local/bin"

# The installer passes TOSHY_INSTALLER_PATH_STATE: 'good' (PATH already has ~/.local/bin,
# skip this part) or 'fix' (add it without asking). Run by hand, it is unset and the
# checks below decide. PATH_CONFIRMED_GOOD tells the second section below to skip too.
PATH_STATE="${TOSHY_INSTALLER_PATH_STATE:-}"
PATH_CONFIRMED_GOOD=""

# Exit early if path is already confirmed good
[ "${PATH_STATE}" = "good" ] && exit 0

mkdir -p "${LOCAL_BIN}"

# The path in a form for 'grep -E': every regex metacharacter escaped with a backslash, so
# a HOME with '.', '+', '(', '[', '$' or the like matches only itself
ere_literal() {
    local text="$1"
    local result=""
    local char
    local index
    for (( index = 0; index < ${#text}; index++ )); do
        char="${text:index:1}"
        case "${char}" in
            '.'|'['|']'|"\\"|'('|')'|'*'|'+'|'?'|'{'|'}'|'|'|'^'|'$')
                result+="\\${char}" ;;
            *)
                result+="${char}" ;;
        esac
    done
    printf '%s' "${result}"
}

# After '.local/bin' in a shell file, a whole PATH entry is any number of slashes, then a
# character that ends a shell word or a PATH entry (one of : ; " ' ) } < > | &, backquote,
# space, tab or CR), a backslash, the end of the line, or '${PATH:+:' or '${PATH+:' (a
# double or single quote may stand before that ':'). Those count because the expansion
# itself supplies the ':' after the folder; '$PATH', '${PATH}' and '${PATH:-x}' do not,
# since they join 'bin' to the first entry of PATH. 'bin/' counts; 'bin-old', 'binx',
# 'bin/sub' and 'bin$suffix' do not.
# The two kinds of error are not equal: a form this check does not recognise costs one
# extra block, which adds the folder only when PATH lacks it, while a form wrongly
# recognised leaves the Toshy commands off PATH. So it accepts only spellings that
# certainly end the entry.
# shellcheck disable=SC2016  # '${PATH' is meant literally: the text in the file
LOCAL_BIN_END='/*('$'[;:"\')}` \t\r<>|&]''|\\|\$\{PATH:?\+'$'["\']''?:|$)'
# shellcheck disable=SC2016  # '${HOME}' is meant literally: the text in the file
LOCAL_BIN_BRACED_RGX='PATH=.*\$\{HOME\}/\.local/bin'"${LOCAL_BIN_END}"
LOCAL_BIN_FULL_RGX="PATH=.*$(ere_literal "${LOCAL_BIN}")${LOCAL_BIN_END}"
LOCAL_BIN_FISH_RGX='fish_add_path.*\.local/bin'"${LOCAL_BIN_END}"

# True when the file "$1" has a line that sets PATH with ~/.local/bin as a whole entry,
# written as '${HOME}/.local/bin' or as the full path; with "$2" set, a fish_add_path line
# counts too. One grep call per file, with up to three patterns.
# Why LC_ALL=C and a class of plain ASCII characters: a negated class holding a character
# class ('[^-[:alnum:]._]') made GNU grep leave its fast automaton in a UTF-8 locale and
# take seconds to minutes on one long line. Under LC_ALL=C '.' matches any byte, so a line
# with an invalid byte before the entry is still examined, and no grep has to decode the
# user's file.
file_has_local_bin_entry() {
    local file="$1"
    local with_fish="$2"
    local patterns=(-e "${LOCAL_BIN_BRACED_RGX}" -e "${LOCAL_BIN_FULL_RGX}")
    [[ -n "${with_fish}" ]] && patterns+=(-e "${LOCAL_BIN_FISH_RGX}")
    LC_ALL=C grep -q -E "${patterns[@]}" "${file}"
}

# Function to check if a file contains the PATH modification
path_contains_local_bin() {
    local file="$1"
    [ ! -f "${file}" ] && return 1

    file_has_local_bin_entry "${file}" "with_fish"
}

# Function to check if ~/.local/bin is currently in PATH (whole entries, with any number of
# trailing slashes: '~/.local/bin-old' does not count; plain string comparison). An entry
# counts when it is the folder, or the folder plus '/' with nothing but slashes after it.
is_local_bin_in_current_path() {
    local path_entry
    local path_entries
    IFS=':' read -r -a path_entries <<< "${PATH}"
    for path_entry in "${path_entries[@]}"; do
        if [[ "${path_entry}" == "${LOCAL_BIN}" ]] || {
                [[ "${path_entry}" == "${LOCAL_BIN}"/* ]] &&
                [[ "${path_entry:${#LOCAL_BIN}}" != *[!/]* ]]; }; then
            return 0
        fi
    done
    return 1
}

# Function to add path to a specified file (fails when the file cannot be written)
add_path_to_file() {
    local file="$1"

    # Special handling for fish shell
    if [[ "${file}" == *"fish"* ]]; then
        {
            echo ""
            echo "# Add ~/.local/bin to PATH"
            echo "if test -d \"\$HOME/.local/bin\""
            echo "    fish_add_path \$HOME/.local/bin"
            echo "end"
        } 2>/dev/null >> "${file}"
    else
        {
            echo ""
            echo "# Add ~/.local/bin to PATH"
            echo "if [ -d \"\${HOME}/.local/bin\" ] && [[ \":\${PATH}:\" != *\":\${HOME}/.local/bin:\"* ]]; then"
            echo "    PATH=\"\${HOME}/.local/bin:\${PATH}\""
            echo "fi"
        } 2>/dev/null >> "${file}"
    fi
}

# Main PATH setup logic
setup_path() {
    # Check if ~/.local/bin is already in current PATH
    if is_local_bin_in_current_path; then
        echo "${HOME}/.local/bin is already in PATH"
        PATH_CONFIRMED_GOOD="yes"
        return 0
    fi

    # Define all relevant shell files to check
    local shell_files=(
        "${HOME}/.profile"
        "${HOME}/.bash_profile" 
        "${HOME}/.bashrc"
        "${HOME}/.zshrc"
        "${HOME}/.zprofile"
        "${HOME}/.config/fish/config.fish"
    )
    
    # Find files that need the PATH modification
    local files_needing_path=()
    
    for file in "${shell_files[@]}"; do
        # Check all existing files, plus always include the profile files and
        # .bashrc (NixOS creates no user dotfiles, and interactive non-login
        # bash reads only .bashrc, so it must be created if absent)
        if [ -f "${file}" ] || [[ "${file}" == *"profile"* ]] || [[ "${file}" == *".bashrc" ]]; then
            if ! path_contains_local_bin "${file}"; then
                files_needing_path+=("${file}")
            fi
        fi
    done
    
    # If no files need modification, we're done
    if [ ${#files_needing_path[@]} -eq 0 ]; then
        echo "PATH is already configured in shell files"
        PATH_CONFIRMED_GOOD="yes"
        return 0
    fi
    
    # Ask once if we should add to PATH
    local response
    if [ "${PATH_STATE}" = "fix" ]; then
        response="y"
    else
        read -r -p "Add ~/.local/bin to PATH for Toshy commands? [Y/n] " response
    fi
    
    case $response in
        [Nn]* ) 
            echo "Skipped PATH configuration"
            return 0
            ;;
        * )
            # Add to all files that need it. When every one took the block, the shell
            # files are all configured now and the second section below has nothing to do.
            local added_count=0
            local failed_count=0
            for file in "${files_needing_path[@]}"; do
                if add_path_to_file "${file}"; then
                    added_count=$((added_count + 1))
                else
                    failed_count=$((failed_count + 1))
                    echo "Could not add ~/.local/bin to PATH in '${file}' (not writable?)"
                fi
            done
            if [ "${added_count}" -gt 0 ]; then
                echo "Added ~/.local/bin to PATH in ${added_count} shell file(s)"
                echo "Restart your terminal or source your shell RC file to refresh commands"
            fi
            [ "${failed_count}" -eq 0 ] && PATH_CONFIRMED_GOOD="yes"
            ;;
    esac
}

# Run the setup
setup_path



####################################################################################################
####################################################################################################
####################################################################################################
####################################################################################################

# Last generation of code that tries to make sure ~/.local/bin/ is in PATH (was failing sometimes)

PROFILE="${HOME}/.profile"
BASH_PROFILE="${HOME}/.bash_profile"
LOCAL_BIN="${HOME}/.local/bin"
PATH_LINE="PATH=\"\${HOME}/.local/bin:\${PATH}\""

[ "${PATH_STATE}" = "good" ] || [ "${PATH_CONFIRMED_GOOD}" = "yes" ] && exit 0

mkdir -p "${LOCAL_BIN}"
[ ! -f "${PROFILE}" ] && touch "${PROFILE}"
[ ! -f "${BASH_PROFILE}" ] && touch "${BASH_PROFILE}"

path_contains_local_bin() {
    local file="$1"
    file_has_local_bin_entry "${file}" ""
}

# Function to add path to a specified file
add_path_to_file() {
    local file="$1"
    local file_name
    file_name="$(basename "$file")"

    if {
        echo -e "\n# Add ~/.local/bin to PATH if not already present"
        echo "if [ -d \"\${HOME}/.local/bin\" ] && [[ \":\${PATH}:\" != *\":\${HOME}/.local/bin:\"* ]]; then"
        echo "    ${PATH_LINE}"
        echo "fi"
    } 2>/dev/null >> "${file}"; then
        echo "Added PATH modification to ~/${file_name}"
    else
        echo "Could not add ~/.local/bin to PATH in ~/${file_name} (not writable?)"
    fi
}

# Handle .profile
if ! path_contains_local_bin "${PROFILE}"; then
    if [ "${PATH_STATE}" = "fix" ]; then
        response="y"
    else
        read -r -p "Add ~/.local/bin to PATH in ~/.profile? [Y/n] " response
    fi
    
    case $response in
        [Nn]* ) 
            echo "Skipped modifying ~/.profile"
            ;;
        * )
            add_path_to_file "${PROFILE}"
            ;;
    esac
fi

# Handle .bash_profile
if ! path_contains_local_bin "${BASH_PROFILE}"; then
    if [ "${PATH_STATE}" = "fix" ]; then
        response="y"
    else
        read -r -p "Add ~/.local/bin to PATH in ~/.bash_profile? [Y/n] " response
    fi
    
    case $response in
        [Nn]* ) 
            echo "Skipped modifying ~/.bash_profile"
            ;;
        * )
            add_path_to_file "${BASH_PROFILE}"
            ;;
    esac
fi

exit 0
