#!/usr/bin/env bash
#
# Toshy Environment Information Collection Script
# ----------------------------------------------
# This script collects the facts Toshy uses to detect the distro, desktop, window manager and
# session, and puts them in a timestamped zip file that users can attach to GitHub issues.
#
# Such a zip becomes public, so each collector takes only what it names (a list of what to
# keep, not of what to leave out), and one last step replaces the home folder, user name, host
# name and device addresses in all files. Without that step no zip is made.
#
# Plain bash (4.2 or later) without Python, so it also works where Toshy itself does not.

# Colors for better readability
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
RESET='\033[0m'

# Create base name and timestamp for both temp dir and output file
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
ENV_DUMP_NAME="toshy_env_dump_${TIMESTAMP}"

# Determine temp directory location (XDG_RUNTIME_DIR if available, otherwise /tmp)
if [ -n "$XDG_RUNTIME_DIR" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
    TEMP_BASE_DIR="$XDG_RUNTIME_DIR"
else
    TEMP_BASE_DIR="/tmp"
fi

# Determine output location (Downloads folder if available, otherwise home directory)
if [ -d "$HOME/Downloads" ]; then
    OUTPUT_DIR="$HOME/Downloads"
else
    OUTPUT_DIR="$HOME"
fi

OUTPUT_FILE="${OUTPUT_DIR}/${ENV_DUMP_NAME}.zip"

# Introduction and explanation
echo -e "${BOLD}${BLUE}Toshy Environment Information Collection Script${RESET}"
echo
echo -e "This script collects system information that helps to find out why Toshy does not"
echo -e "detect a distro, desktop, window manager or session correctly."
echo
echo -e "The following information will be collected:"
echo -e "  ${GREEN}•${RESET} System release files (/etc/os-release, /etc/lsb-release, etc.) and kernel version"
echo -e "  ${GREEN}•${RESET} The names of all environment variables, but the values only of a few that"
echo -e "    describe the desktop session and language"
echo -e "  ${GREEN}•${RESET} The names of all running programs, but the options only of desktop programs"
echo -e "    and Toshy"
echo -e "  ${GREEN}•${RESET} Names of the X server, window manager, input devices, some user services and"
echo -e "    the programs on the session bus"
echo -e "  ${GREEN}•${RESET} What Toshy itself detects"
echo
echo -e "Your home folder, user name, full name, host name and device addresses are replaced"
echo -e "with placeholders like <user>. Please look into the zip file before you make it public:"
echo -e "names of programs, variables and devices can still tell something about you."
echo
echo -e "${YELLOW}The information will be saved to:${RESET} ${BOLD}$OUTPUT_FILE${RESET}"
echo

# Ask for confirmation
read -p "Do you want to proceed? (y/n) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo -e "${RED}Operation canceled.${RESET}"
    exit 1
fi

# Create temporary directory. The collection folder sits in a new private folder with a
# unique name (mktemp -d), so a folder or symlink someone else made at a guessable name in
# /tmp is never used.
if ! TEMP_PARENT_DIR="$(mktemp -d "${TEMP_BASE_DIR}/toshy_env_dump_XXXXXX")"; then
    echo -e "${RED}Could not create a temporary folder in '${TEMP_BASE_DIR}'.${RESET}"
    exit 1
fi
TEMP_DIR="${TEMP_PARENT_DIR}/${ENV_DUMP_NAME}"

# The collected files are removed on every way out, except when only the zip command failed.
KEEP_TEMP_DIR=''
remove_temp_dir() {
    [ -n "$KEEP_TEMP_DIR" ] || rm -rf "$TEMP_PARENT_DIR"
}
trap remove_temp_dir EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

mkdir -p "$TEMP_DIR" || exit 1
echo -e "${BLUE}Creating temporary directory at $TEMP_DIR...${RESET}"

# Where the process and device lists are read from
PROC_DIR=/proc

# Desktop, window manager and distro names, and words that say nothing about a person. A user
# or host name that is one of these is not replaced as a word, which would garble the data.
COMMON_WORDS=" acer address admin administrator antix arch archlinux asus awesome budgie cachyos cinnamon
    compiz cosmic cutefish cwc dde debian deepin dell default desktop driftwm dwm endeavouros
    enlightenment fedora framework gala gamescope garuda gentoo gnome guest home host hyprland
    i3 icewm imac kde kubuntu kwin labwc laptop lenovo linux live liveuser localhost lxde lxqt
    lubuntu macbook mango manjaro marco mate mint miriway mutter name neon niri nixos nobara
    openbox opensuse pantheon phosh pinnacle plasma polo pop pop-os qtile raspberrypi river
    root scroll session somewm steam steamdeck suse sway system systemd test thinkpad toshy
    treeland trinity twin ubuntu ukui unity user wayfire wayland wlroots wmaker x11 xfce xorg
    xubuntu xwayland zorin "

# Run a command that may be missing or hang: no input, at most 10 seconds
try_command() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "The command '$1' is not available"
        return 127
    elif command -v timeout >/dev/null 2>&1; then
        timeout 10 "$@" </dev/null
    else
        "$@" </dev/null
    fi
}

# Copy the system release files
collect_release_files() {
    local file
    echo -e "${BLUE}Collecting system release files...${RESET}"

    for file in /etc/os-release /etc/lsb-release /etc/arch-release /etc/fedora-release \
                /etc/debian_version /etc/redhat-release; do
        if [ -f "$file" ]; then
            cat "$file" > "$TEMP_DIR/etc_${file##*/}.txt" 2>/dev/null ||
                echo "Could not read $file" > "$TEMP_DIR/etc_${file##*/}.txt"
        fi
    done
    uname -srvm > "$TEMP_DIR/kernel.txt" 2>&1
}

# Print what may be told about one environment variable: the value for the names below, which
# describe the session, else only that it is set. No prefixes such as 'XDG_*' or 'LC_*' here:
# activation tokens and session cookies have such names, and users add their own.
describe_variable() {
    local name="$1" value="$2"
    case "$name" in
        XDG_CURRENT_DESKTOP|XDG_SESSION_DESKTOP|XDG_SESSION_TYPE|XDG_SESSION_CLASS|\
        XDG_SESSION_ID|XDG_SEAT|XDG_VTNR|XDG_MENU_PREFIX|XDG_RUNTIME_DIR|\
        XDG_CACHE_HOME|XDG_CONFIG_HOME|XDG_DATA_HOME|XDG_STATE_HOME|\
        DESKTOP_SESSION|GDMSESSION|WINDOWMANAGER|DISPLAY|WAYLAND_DISPLAY|\
        KDE_FULL_SESSION|KDE_SESSION_VERSION|CINNAMON_VERSION|WAYFIRE_CONFIG_FILE|\
        GNOME_SHELL_SESSION_MODE|GNOME_DESKTOP_SESSION_ID|MATE_DESKTOP_SESSION_ID|\
        QT_QPA_PLATFORM|QT_QPA_PLATFORMTHEME|GDK_BACKEND|WLR_BACKENDS|\
        GTK_IM_MODULE|QT_IM_MODULE|XMODIFIERS|\
        XKB_DEFAULT_LAYOUT|XKB_DEFAULT_MODEL|XKB_DEFAULT_OPTIONS|XKB_DEFAULT_VARIANT|\
        LANG|LANGUAGE|LC_ALL|LC_CTYPE|LC_MESSAGES)
            if [ -z "$value" ]; then
                echo "$name is set, but empty"
            elif [[ $value == *[[:cntrl:]]* ]]; then
                echo "$name is set (value with control characters not shown)"
            elif [ "$name" = DISPLAY ] && [[ ! $value =~ ^(localhost|unix)?:[0-9.]+$ ]]; then
                echo "$name is set (value that names another computer not shown)"
            else
                echo "$name=$value"
            fi ;;
        *)
            echo "$name is set" ;;
    esac
}

# Collect the environment variables. The kernel's copy ends each entry with a NUL, so the lines
# of a multi-line value cannot pass for variables.
collect_env_vars() {
    local entry
    echo -e "${BLUE}Collecting environment variables...${RESET}"

    while IFS= read -r -d '' entry; do
        [[ $entry =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || continue
        describe_variable "${entry%%=*}" "${entry#*=}"
    done < "/proc/$$/environ" | LC_ALL=C sort > "$TEMP_DIR/environment_variables.txt"
}

# True for the programs whose options are listed. Not among them: 'gamescope' and 'cage', whose
# command line holds the whole command line of the program they start.
is_desktop_program() {
    case "$1" in
        # 'gnome-session-inhibit' also starts another program; the kernel cuts names at 15 characters
        gnome-session-i*) return 1 ;;
        Xorg|X|Xwayland|xwayland-satellite|xwaykeyz|keyszer|\
        gnome-shell|gnome-session*|mutter|plasmashell|startplasma*|plasma_session|ksmserver|\
        kwin|kwin_*|deepin-kwin*|treeland|dde-session|cinnamon|cinnamon-session*|\
        cutefish-compos*|cutefish-session|cosmic-comp|cosmic-session|budgie-wm|budgie-panel|mate-session|marco|polo|\
        xfce4-session|xfwm4|xfwl4|lxsession|lxqt-session|openbox|labwc|gala|unity|compiz|\
        ukwm|ukui-session|kylin-wlcom|twin|enlightenment|phoc|phosh|\
        Hyprland|hyprland|sway|swaywm|scroll|i3|niri|niri-session|river|wayfire|weston|\
        miracle-wm|miriway|miriway-shell|qtile|awesome|bspwm|dwm|dwl|xmonad*|icewm|\
        icewm-session|fluxbox|fvwm*|wmaker|cwc|driftwm|mango|pinnacle|somewm)
            return 0 ;;
    esac
    return 1
}

# True when the arguments are a Python or shell that runs one of Toshy's own programs
is_toshy_command() {
    local toshy_dir="${HOME%/}/.config/toshy/"
    case "${1##*/}" in
        python*|bash|sh) shift ;;
        *) return 1 ;;
    esac
    while [[ ${1:-} == -* ]]; do
        case "$1" in
            -m) [[ ${2:-} == toshy_* ]]; return ;;
            -*c*) return 1 ;;
        esac
        shift
    done
    [[ ${1:-} == "$toshy_dir"* ]]
}

# Print a command line up to the first argument that does not look like an option, a path, a
# display or a plain word, or that starts another command or names a secret
print_safe_arguments() {
    local arg
    for arg in "$@"; do
        if [[ $arg == -- || ! $arg =~ ^([-/:][A-Za-z0-9_./:,=+-]*|[A-Za-z0-9_.-]+)$ ]]; then
            printf ' <more not shown>'
            return
        fi
        case "${arg,,}" in
            *token*|*passw*|*secret*|*cookie*|*key=*|*apikey*|*api-key*)
                printf ' <more not shown>'
                return ;;
        esac
        printf ' %s' "$arg"
    done
}

# Collect the process list, without kernel threads
collect_process_list() {
    local proc_path pid key value name parent uids uid owner arg args
    echo -e "${BLUE}Collecting process information...${RESET}"

    {
        echo "PID PARENT OWNER PROGRAM [: COMMAND LINE, for desktop programs and Toshy]"
        for proc_path in "$PROC_DIR"/[0-9]*; do
            pid="${proc_path##*/}"
            name='' parent='' uids=''
            while IFS=$'\t' read -r key value; do
                case "$key" in
                    Name:) name="$value" ;;
                    PPid:) parent="$value" ;;
                    Uid:)  uids="$value"; break ;;
                esac
            done 2>/dev/null < "$proc_path/status"
            [ -n "$uids" ] || continue      # gone since the folder was listed
            IFS=$'\t' read -r _ uid _ <<< "$uids"      # real, effective, ...
            case "$uid" in
                0)      owner=root ;;
                "$EUID") owner=this-user ;;
                *)      owner=other ;;
            esac
            args=()
            while IFS= read -r -d '' arg; do
                args+=("$arg")
            done 2>/dev/null < "$proc_path/cmdline"
            # A kernel thread
            [ ${#args[@]} -eq 0 ] && [[ $parent == 2 || $name == kthreadd ]] && continue
            printf '%s %s %s %s' "$pid" "$parent" "$owner" "${name//[[:cntrl:]]/?}"
            if [ ${#args[@]} -gt 0 ] &&
                    { is_desktop_program "$name" || is_desktop_program "${args[0]##*/}" ||
                      is_toshy_command "${args[@]}"; }; then
                printf ' :'
                print_safe_arguments "${args[@]}"
            fi
            echo
        done 2>/dev/null | sort -n
    } > "$TEMP_DIR/process_list.txt"
}

# Collect what the X server, the input devices and the user services tell
collect_command_outputs() {
    local window_id output unit load active sub
    echo -e "${BLUE}Collecting system command outputs...${RESET}"

    # Named properties only: the root window also holds X resources and the sound server's
    # cookie, and other windows have titles.
    if [ -n "$DISPLAY" ]; then
        {
            echo "--- X server ---"
            try_command xdpyinfo 2>/dev/null |
                grep -E '^(version number|vendor|X\.Org version|XFree86 version)|^ +XWAYLAND$'
            echo "--- Window manager ---"
            output="$(try_command xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null)"
            if [[ $output =~ (0x[0-9a-fA-F]+) ]]; then
                window_id="${BASH_REMATCH[1]}"
                try_command xprop -id "$window_id" _NET_WM_NAME WM_CLASS 2>/dev/null
            else
                echo "No answer from 'xprop' about the window manager"
            fi
        } > "$TEMP_DIR/x11.txt"
    fi

    # Without the lines that hold addresses, serial numbers and port paths
    if ! grep -E '^([INHB]:|$)' "$PROC_DIR/bus/input/devices" \
            > "$TEMP_DIR/input_devices.txt" 2>/dev/null; then
        echo "Could not read the list of input devices" > "$TEMP_DIR/input_devices.txt"
    fi

    # Without the descriptions, which can be a whole command line
    if output="$(try_command systemctl --user list-units --type=service,target --plain \
                --no-legend --no-pager 'toshy*' '*session*' '*display*' '*x11*' '*wayland*' \
                '*wm*' '*compositor*' '*desktop*' '*window*' 2>/dev/null)"; then
        while read -r unit load active sub _; do
            [ -n "$unit" ] && echo "$unit $load $active $sub"
        done <<< "$output" > "$TEMP_DIR/user_services.txt"
    else
        echo "No answer from 'systemctl --user'" > "$TEMP_DIR/user_services.txt"
    fi
}

# Collect the well-known names on the session bus. The connections (':1.23') and what 'busctl'
# tells about their owners are left out. So is any long part of a name: Firefox puts its whole
# profile path there, as base64, which no replacement of names would find.
collect_dbus_info() {
    local output name pid
    echo -e "${BLUE}Collecting D-Bus information...${RESET}"

    if output="$(try_command busctl --user list --no-legend --no-pager 2>/dev/null)"; then
        while read -r name pid _; do
            # '-' for the process: a service that could be started, but does not run
            [[ -z $name || $name == :* || $pid == - ]] || echo "$name"
        done <<< "$output"
    elif output="$(try_command dbus-send --session --dest=org.freedesktop.DBus --print-reply \
            /org/freedesktop/DBus org.freedesktop.DBus.ListNames 2>/dev/null)"; then
        while read -r _ name; do
            [[ $name =~ ^\"([^:\"][^\"]*)\"$ ]] && echo "${BASH_REMATCH[1]}"
        done <<< "$output"
    else
        echo "No answer from the session bus"
    fi | LC_ALL=C sed -E 's/[^. ]{41,}/<long part not shown>/g' > "$TEMP_DIR/session_bus_names.txt"
}

# Collect what Toshy itself detects: the table at the end of the output of 'toshy-env'
collect_toshy_detection() {
    local env_tool
    echo -e "${BLUE}Asking Toshy what it detects...${RESET}"

    env_tool="$(dirname "${BASH_SOURCE[0]}")/bin/toshy-env.sh"
    try_command "$env_tool" 2>/dev/null | grep -E "^[[:space:]]+[A-Z_]+ += '" \
        > "$TEMP_DIR/toshy_detection.txt" ||
        echo "Toshy's own detection gave no answer" > "$TEMP_DIR/toshy_detection.txt"
}

# Print a text as a pattern for 'sed -E' that matches just that text
sed_literal() {
    local text="$1" char index
    for (( index = 0; index < ${#text}; index++ )); do
        char="${text:index:1}"
        case "$char" in
            [][\\.*^$+?\(\)\{\}\|/]) printf '\\%s' "$char" ;;
            *) printf '%s' "$char" ;;
        esac
    done
}

# True for a name that is replaced wherever it stands as a word: at least 3 characters, not
# just digits, and neither a common word nor a word of the distro's own name
is_distinct_name() {
    local name="${1,,}" release_words
    [[ ${#name} -ge 3 && $name == *[!0-9]* && $name != *[[:cntrl:]]* ]] || return 1
    [[ ${COMMON_WORDS//[[:space:]]/ } != *" $name "* ]] || return 1
    release_words="$(cat "$TEMP_DIR"/etc_*.txt 2>/dev/null)"
    release_words="${release_words,,}"
    [[ " ${release_words//[!a-z0-9]/ } " != *" $name "* ]]
}

# Replace the home folder, the user's and the host's names and device addresses in all collected
# files. Any failure is returned, and then there must be no zip.
mask_private_names() {
    local rules='' home_path name file full_name host_name name_parts
    local word_start='(^|[^A-Za-z0-9])' word_end='($|[^A-Za-z0-9])'
    echo -e "${BLUE}Replacing private names...${RESET}"

    # The home folder, also as the path behind a link
    for home_path in "${HOME%/}" "$(cd -P "$HOME" 2>/dev/null && pwd -P)"; do
        [[ $home_path == /?* ]] || continue
        rules+="s/$(sed_literal "$home_path")(\$|[^A-Za-z0-9._-])/<home>\\1/g"$'\n'
    done
    # Other places with a user's name in the path
    rules+="s/\\/(home|media)\\/[^][:space:]\\/:;,\"'<>)]+/\\/\\1\\/<user>/g"$'\n'
    # Device names such as "Anna's Keyboard", and Bluetooth or network addresses
    rules+="s/^(N: Name=\").*('|"$'\xe2\x80\x99'")s( |"$'\xc2\xa0'")/\\1<owner>\\2s /"$'\n'
    rules+="s/(^|[^0-9A-Fa-f])([0-9A-Fa-f]{2}[:_-]){5}[0-9A-Fa-f]{2}/\\1<address>/g"$'\n'

    # The longer of two overlapping names comes first. Each rule stands twice, as neighbouring
    # words share the character between them.
    full_name="$(getent passwd "$EUID" 2>/dev/null)"
    IFS=: read -r _ _ _ _ full_name _ <<< "$full_name"
    full_name="${full_name%%,*}"
    read -r -a name_parts <<< "$full_name"
    host_name="$(uname -n 2>/dev/null)"
    for name in "host:$host_name" "host:$HOSTNAME" "host:${host_name%%.*}" \
                "host:${HOSTNAME%%.*}" "user:$full_name" "user:$(id -un 2>/dev/null)" \
                "user:$USER" "user:$LOGNAME" "user:$SUDO_USER" "${name_parts[@]/#/user:}"; do
        is_distinct_name "${name#*:}" || continue
        name="s/${word_start}$(sed_literal "${name#*:}")${word_end}/\\1<${name%%:*}>\\2/gI"
        rules+="$name"$'\n'"$name"$'\n'
    done

    for file in "$TEMP_DIR"/*.txt; do
        LC_ALL=C sed -E -e "$rules" "$file" > "$file.masked" || return 1
        mv -f "$file.masked" "$file" || return 1
    done
}

# Create README file, after the masking: it holds nothing that is not in the masked files
create_readme() {
    local file about
    echo -e "${BLUE}Creating README file...${RESET}"

    {
        echo "=== Toshy Environment Information Collection ==="
        echo "Collection date: $(date -u '+%Y-%m-%d %H:%M UTC')"
        echo "Collection script version: 2.0.0"
        echo
        echo "Information to find out why Toshy does not detect a distro, desktop, window"
        echo "manager or session correctly."
        echo
        echo "--- Key Environment Variables ---"
        grep -E '^(XDG_(SESSION_TYPE|CURRENT_DESKTOP|SESSION_DESKTOP)|DESKTOP_SESSION|DISPLAY|WAYLAND_DISPLAY|KDE_SESSION_VERSION|GNOME_SHELL_SESSION_MODE|HYPRLAND_INSTANCE_SIGNATURE)(=| )' \
            "$TEMP_DIR/environment_variables.txt" || echo "None of them is set"
        echo
        echo "--- Files ---"
        for file in "$TEMP_DIR"/*.txt; do
            file="${file##*/}"
            case "$file" in
                README.txt)                 continue ;;
                etc_*)                      about="System release file" ;;
                kernel.txt)                 about="Kernel name, version and architecture" ;;
                environment_variables.txt)  about="Names of all variables, values only of some that describe the session" ;;
                process_list.txt)           about="Names of all programs, command lines only of desktop programs and Toshy" ;;
                x11.txt)                    about="X server vendor and version, window manager name" ;;
                input_devices.txt)          about="Input devices, without addresses, serial numbers and ports" ;;
                user_services.txt)          about="State of user services for the session and Toshy" ;;
                session_bus_names.txt)      about="Names of programs on the session bus" ;;
                toshy_detection.txt)        about="What Toshy itself detects" ;;
                *)                          about="" ;;
            esac
            echo "- $file: $about"
        done
        echo
        echo "The home folder, user name, full name, host name and device addresses were replaced"
        echo "with placeholders like <user>. A name that is very short or a common word (such as"
        echo "a desktop's name) is replaced only in home folder paths."
        echo
        echo "Please look through the files before you attach the zip file to a public issue."
    } > "$TEMP_DIR/README.txt"
}

# Run all collection functions
echo -e "${BLUE}Starting data collection...${RESET}"
collect_release_files
collect_env_vars
collect_process_list
collect_command_outputs
collect_dbus_info
collect_toshy_detection

if ! mask_private_names; then
    echo -e "${RED}Could not replace the private names, so no zip file was made.${RESET}"
    exit 1
fi
create_readme

# Create zip archive
echo -e "${BLUE}Creating zip archive at $OUTPUT_FILE...${RESET}"

# Simple and reliable zip method
current_dir=$(pwd)
cd "$TEMP_PARENT_DIR" || exit 1
zip -X -r "$OUTPUT_FILE" "$ENV_DUMP_NAME" > /dev/null    # -X: without the user ID
zip_status=$?
cd "$current_dir" || exit 1

if [ $zip_status -ne 0 ]; then
    KEEP_TEMP_DIR=yes
    echo -e "${RED}Error creating zip file. Files remain in $TEMP_DIR${RESET}"
    echo -e "${RED}Please manually zip the directory and attach it to your issue.${RESET}"
    exit 1
fi

echo -e "${GREEN}Done!${RESET}"
echo -e "Information collected and saved to: ${BOLD}$OUTPUT_FILE${RESET}"
echo -e "Please look through the files in it, then attach it to your GitHub issue."
echo -e "Thank you for helping improve Toshy!"
