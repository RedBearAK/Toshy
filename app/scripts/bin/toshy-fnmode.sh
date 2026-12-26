#!/usr/bin/env bash

# Script to change the function keys mode of keyboards that use `hid_apple` device driver

SCRIPT_VERSION='20261221'


safe_shutdown() {
    local exit_code=0
    if [[ -n $1 ]]; then
        exit_code=$1
    fi
    # invalidate sudo ticket on the way out
    sudo -k > /dev/null
    # give the shell prompt some room after script is done
    echo ""
    # shellcheck disable=SC2086
    exit "$exit_code"
}

trap 'safe_shutdown 130' SIGINT
trap 'safe_shutdown 143' SIGTERM
trap 'safe_shutdown $?' EXIT

sudo_cmd="sudo"

# Check if the script is being run as root, avoid unnecessary use of 'sudo'
if [[ $EUID -eq 0 ]]; then
    # echo "Running script as root"
    sudo_cmd=""
fi

modprobe_dir="/etc/modprobe.d"
conf_file="$modprobe_dir/hid_apple.conf"
fnmode_file="/sys/module/hid_apple/parameters/fnmode"
os_release_file="/etc/os-release"
ostree_booted_file="/run/ostree-booted"
# Searched after the user's PATH for the initramfs tools: the sbin folders of sudo's usual
# 'secure_path', which a non-root user's PATH often lacks ('update-initramfs' is in '/usr/sbin').
initramfs_tool_dirs="/usr/local/sbin:/usr/sbin:/sbin"

if [[ -f "$fnmode_file" ]]; then
    curr_fnmode=$(<${fnmode_file})
else
    curr_fnmode="N/A"
    echo ""
    echo "ERROR: Unable to read current function keys mode:"
    echo "        '$fnmode_file' is not a valid file."
fi

curr_mode_str="Current function keys mode for the 'hid_apple' driver:"
var_make_persistent="false"
new_fnmode=""

# echo valid choices text block to terminal
fn_show_valid_choices() {
    echo "Valid choices for function keys mode are (default mode marked with '*'):"
    echo "  0 = disabled   [F-keys are _ONLY_ F-keys, no media/hardware functions]"
    echo "  1 = fkeyslast  [Media/hardware keys first, F-keys when Fn key is held]"
    echo "  2 = fkeysfirst [F-keys first, media/hardware keys when Fn key is held]"
    echo "  3 = auto*      [Usually defaults to acting like mode: '1' (fkeyslast)]"
    echo ""
}

# shellcheck disable=SC2086
fn_show_help() {
    echo ""
    echo "Usage: $(basename $0) [--option] [mode]"
    echo ""
    echo "Changes the function keys mode of Apple keyboards that use the"
    echo "'hid_apple' device driver. Interactive prompts will be shown"
    echo "if no options or arguments are provided."
    echo ""
    echo "Requires superuser privileges to modify the mode."
    echo ""
    echo "Options:"
    echo "  -P, --persistent    Make the mode change persistent across reboots."
    echo "  -i, --info          Show current live and persistent state, and exit."
    echo "  -V, --version       Show the version of this script and exit."
    echo "  -h, --help          Show this help message and exit."
    echo ""
    echo "Arguments:"
    echo "  mode     Desired function keys mode (see below for valid modes)."
    echo ""
    fn_show_valid_choices
}

fn_fnmode_str() {
    case "$1" in
        0) echo "disabled" ;;
        1) echo "fkeyslast" ;;
        2) echo "fkeysfirst" ;;
        3) echo "auto" ;;
    esac
}

fn_show_info() {
    local mode_str=""
    mode_str=$(fn_fnmode_str "${curr_fnmode}")
    if [[ -n "${mode_str}" ]]; then
        echo -e "\n${curr_mode_str}\n  '${curr_fnmode}' (${mode_str})"
    else
        echo -e "\n${curr_mode_str} '${curr_fnmode}'"
    fi
    if [[ -s "$conf_file" ]]; then
        conf_file_txt="$(nl -n ln ${conf_file} | awk '{$1=sprintf("  Line %02d:", $1); print $0}')"
    elif [[ -f "$conf_file" ]]; then
        conf_file_txt="  File is empty."
    else
        conf_file_txt="  File does not exist."
    fi
    echo ""
    echo -e "Current contents of '${conf_file}':\n${conf_file_txt}"
}

fn_msg_initramfs_tool() {
    echo "Trying initramfs update with '$1' (distro ID: '$2')."
}

fn_msg_initramfs_not_updated() {
    echo "The setting was written to '${conf_file}', but the initramfs image was not"
    echo "updated, so the setting may not apply at boot until the initramfs is regenerated."
}

fn_write_dracut_conf() {
    local dracut_conf_dir="/etc/dracut.conf.d"
    local drct_hidapple_conf_file="${dracut_conf_dir}/hid_apple.conf"
    if [[ ! -d "$dracut_conf_dir" ]]; then
        ${sudo_cmd} mkdir -p "$dracut_conf_dir"
    fi
    # dracut parser wants spaces around the " <value> " given to 'install_items+='
    local drct_ins_str='install_items+=" /etc/modprobe.d/hid_apple.conf "'
    echo "${drct_ins_str}" | ${sudo_cmd} tee "$drct_hidapple_conf_file" > /dev/null
}

# Prints the absolute path of the first executable file named "$1" in the user's PATH, then in
# 'initramfs_tool_dirs'; prints nothing and returns 1 when there is none. The tool is then run by
# that path: 'sudo <name>' would look the name up again in sudo's own 'secure_path' (or in the
# user's PATH where none is set), which can find another file than this lookup, or none at all
# (openSUSE's sudoers ends with a 'secure_path' that has no '/usr/local/sbin').
fn_find_tool() {
    local tool_name="$1"
    local search_dirs=()
    local search_dir
    IFS=':' read -ra search_dirs <<< "${PATH}:${initramfs_tool_dirs}"
    for search_dir in "${search_dirs[@]}"; do
        # only absolute folders: an empty or relative entry names the current folder
        [[ "$search_dir" == /* ]] || continue
        if [[ -f "${search_dir}/${tool_name}" && -x "${search_dir}/${tool_name}" ]]; then
            echo "${search_dir}/${tool_name}"
            return 0
        fi
    done
    return 1
}

# The initramfs tool is chosen by what the system has, not by distro ID: lists of IDs kept
# missing distros (CachyOS, Garuda, Artix), and Fedora Atomic desktops keep 'ID=fedora'.
# The distro ID is read only to show it in the messages.
fn_update_initramfs() {
    local dist_id
    local tool_path
    # do not forget to strip any quotes around distro ID
    dist_id=$(awk -F= '/^ID=/ { gsub(/"/, "", $2); print tolower($2)}' "$os_release_file" 2> /dev/null)
    wait_msg="Please WAIT (initramfs update can take some time to complete)..."
    if [[ -e "$ostree_booted_file" ]]; then
        # Image-based (ostree) system, such as a Fedora Atomic desktop or Bazzite: the initramfs
        # belongs to the deployment and 'dracut --force' cannot replace it. Without 'rpm-ostree'
        # (a bootc image, for example) the initramfs comes only from the image build.
        # 'initramfs-etc' adds the file to the image's own initramfs in a new deployment, which
        # takes effect at the next reboot, and keeps it in later deployments. Tracking a file
        # that is already tracked does nothing ("No changes."), so '--force-sync' is given every
        # time: it brings a changed file in, and works whether or not the file was tracked.
        # ('rpm-ostree initramfs --enable' would make every later update rebuild the initramfs
        # on this machine, which took about 45 s more per update in a Silverblue 45 VM.)
        if ! tool_path=$(fn_find_tool rpm-ostree); then
            echo ""
            echo "This system boots from an ostree image ('${ostree_booted_file}' exists),"
            echo "but no 'rpm-ostree' command was found to update its initramfs."
            fn_msg_initramfs_not_updated
            return 1
        fi
        echo -e "\n$(fn_msg_initramfs_tool "$tool_path" "$dist_id")"
        echo -e "\n${wait_msg}\n"
        ${sudo_cmd} "$tool_path" initramfs-etc --force-sync --track=/etc/modprobe.d/hid_apple.conf ||
            { echo ""; fn_msg_initramfs_not_updated; return 1; }
        echo ""
        echo "The setting is in the initramfs of a new deployment, which starts at the next reboot."
    elif tool_path=$(fn_find_tool update-initramfs); then
        # Debian family. Checked first: it is the command the distro's own kernel packages call,
        # whether initramfs-tools or dracut builds the image, while a 'dracut' command can be
        # installed there without being the builder. In case dracut is behind it, dracut is
        # given the same config file as in the dracut branch below.
        if fn_find_tool dracut > /dev/null; then
            fn_write_dracut_conf
        fi
        echo -e "\n$(fn_msg_initramfs_tool "$tool_path" "$dist_id")"
        echo -e "\n${wait_msg}\n"
        # redirect stdout but not stderr to quiet this down
        ${sudo_cmd} "$tool_path" -u > /dev/null || { echo ""; fn_msg_initramfs_not_updated; return 1; }
    elif tool_path=$(fn_find_tool mkinitcpio); then
        # Arch family. Checked before dracut: an installed mkinitcpio brings its own pacman hooks,
        # which rebuild the boot images on every kernel update, so it is the builder even when
        # dracut is installed too. Arch-based distros that build with dracut (EndeavourOS)
        # do not install mkinitcpio.
        echo -e "\n$(fn_msg_initramfs_tool "$tool_path" "$dist_id")"
        echo -e "\n${wait_msg}\n"
        ${sudo_cmd} "$tool_path" -P || { echo ""; fn_msg_initramfs_not_updated; return 1; }
    elif tool_path=$(fn_find_tool dracut-rebuild); then
        # Arch-based distros that build with dracut (EndeavourOS's 'eos-dracut', Garuda's
        # 'garuda-dracut-support'): their pacman hook writes '/boot/initramfs-<pkgbase>.img' for
        # each kernel, the files the boot loader loads, while a plain 'dracut --force' would
        # write '/boot/initramfs-<kernel version>.img', which nothing boots. 'dracut-rebuild'
        # runs that hook for every installed kernel. It reads the same dracut config file.
        fn_write_dracut_conf
        echo -e "\n$(fn_msg_initramfs_tool "$tool_path" "$dist_id")"
        echo -e "\n${wait_msg}\n"
        ${sudo_cmd} "$tool_path" || { echo ""; fn_msg_initramfs_not_updated; return 1; }
    elif tool_path=$(fn_find_tool dracut); then
        # Fedora/RHEL and openSUSE.
        fn_write_dracut_conf
        echo -e "\n$(fn_msg_initramfs_tool "$tool_path" "$dist_id")"
        echo -e "\n${wait_msg}\n"
        # dracut log level 3 = show only warnings or errors/failures
        ${sudo_cmd} "$tool_path" -L3 --force || { echo ""; fn_msg_initramfs_not_updated; return 1; }
    else
        echo ""
        echo "No initramfs tool was found (looked for 'update-initramfs', 'mkinitcpio'"
        echo "and 'dracut' in PATH and in '${initramfs_tool_dirs}'; distro ID: '${dist_id}')."
        fn_msg_initramfs_not_updated
        echo "Please manually update your initramfs image."
        return 1
    fi
    return 0
}

fn_make_fnmode_persistent() {
    local new_fnmode_arg="$1"
    local options_rgx="^options hid_apple fnmode=[0-3]$"
    local options_sub="options hid_apple fnmode=${new_fnmode_arg}"
    local modprobe_dir="/etc/modprobe.d"
    local conf_file="${modprobe_dir}/hid_apple.conf"
    # If the persistent flag is true, make the change persistent
    if [[ "${var_make_persistent}" == "true" ]]; then
        # Check if the /etc/modprobe.d directory exists
        if [[ -d "${modprobe_dir}" ]]; then
            # Check if the /etc/modprobe.d/hid_apple.conf file exists, create it if not
            if [[ ! -f "${conf_file}" ]]; then
                ${sudo_cmd} touch "${conf_file}"
            fi
            # Look for the options hid_apple fnmode=X line in the file
            if grep -q "${options_rgx}" "${conf_file}"; then
                # If found, modify the X to match the new fnmode
                ${sudo_cmd} sed -ri "s/${options_rgx}/${options_sub}/" "${conf_file}"
            else
                # If not found, append the whole line to the file
                echo "${options_sub}" | ${sudo_cmd} tee -a "${conf_file}" > /dev/null
            fi
            if ! fn_update_initramfs; then
                echo ""
                echo "ERROR: Non-zero return status from attempt to update initramfs. Exiting."
                safe_shutdown 1
            fi
            echo "Success! The fnmode change should now persist across reboots."
        else
            echo ""
            echo "WARNING: Could not make the change persistent."
            echo "The '${modprobe_dir}' directory does not exist."
        fi
    else
        echo ""
        echo "The fnmode change is active, but will not persist across reboots."
        echo ""
    fi
}

fn_update_fnmode() {
    local new_fnmode_arg="$1"
    if [[ $new_fnmode_arg =~ ^[0-3]$ ]]; then
        echo ""
        if echo "${new_fnmode_arg}" | ${sudo_cmd} tee "${fnmode_file}" > /dev/null; then
            # Read back the value from the file
            local post_update_fnmode=""
            post_update_fnmode=$(<$fnmode_file)
            if [[ "$post_update_fnmode" == "$new_fnmode_arg" ]]; then
                update_msg="ACTION: Function keys mode for 'hid_apple' updated to:"
                local mode_str=""
                mode_str=$(fn_fnmode_str "$new_fnmode_arg")
                echo -e "\n${update_msg} '${new_fnmode_arg}' (${mode_str})"
                # Make change persistent if desired
                fn_make_fnmode_persistent "${new_fnmode_arg}"
            else
                echo -e "\nFailed to update function keys mode for 'hid_apple'."
                echo "Current value is: '$post_update_fnmode'"
                safe_shutdown 1
            fi
        else
            echo -e "\nFailed to update function keys mode for 'hid_apple'."
            safe_shutdown 1
        fi
    else
        echo -e "\nInvalid input. Please enter a number from 0 to 3."
        safe_shutdown 1
    fi
}

fn_check_preconditions() {
    # Check if the hid_apple module is loaded
    if ! lsmod | grep -q '^hid_apple'; then
        echo ""
        echo "ERROR: The 'hid_apple' module is not loaded. The script cannot proceed."
        echo "        It is unlikely that any attached keyboard device uses 'hid_apple'."
        safe_shutdown 1
    fi
    # Check if the fnmode file exists (unlikely if 'hid_apple' module is loaded)
    if [[ ! -f "$fnmode_file" ]]; then
        echo ""
        echo "ERROR: The script cannot proceed. Reason:"
        echo "        '$fnmode_file' does not exist."
        safe_shutdown 1
    fi
}

# Stop here when sourced: the tests source this script to call its functions
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi

while (( $# )); do
    case "$1" in
        -h|--help)
            fn_show_help
            safe_shutdown
            ;;
        -i|--info)
            fn_show_info
            safe_shutdown
            ;;
        -V|--version)
            echo ""
            echo "toshy-fnmode version ${SCRIPT_VERSION}"
            safe_shutdown
            ;;
        -P|--persistent)
            var_make_persistent="true"
            shift
            ;;
        [0-3])
            new_fnmode="$1"
            shift
            ;;
        *)
            echo "Unknown option: $1"
            fn_show_help
            safe_shutdown 1
            ;;
    esac
done

if [[ -n "${new_fnmode}" ]]; then
    fn_check_preconditions
    new_fnmode_str=$(fn_fnmode_str "${new_fnmode}")
    updating_msg="Updating function keys mode for 'hid_apple' devices to:"
    echo ""
    echo "${updating_msg} '${new_fnmode}' (${new_fnmode_str})"
    fn_update_fnmode "${new_fnmode}"
    safe_shutdown
fi

# Check that a mode argument follows the use of persistent option
if [[ "${var_make_persistent}" == "true" && -z "${new_fnmode}" ]]; then
    echo ""
    echo "ERROR: When the persistent option is used, a mode argument must be provided."
    fn_show_help
    safe_shutdown 1
fi

# Check preconditions here in the case where no arguments were passed and 
# the script is about to start showing the interactive prompts:
fn_check_preconditions

fn_show_info

echo ""
fn_show_valid_choices
read -rp "Enter your desired mode [0/1/2/3]: " resp_to_fnmode_prompt
fn_update_fnmode "$resp_to_fnmode_prompt"
# echo ""
read -rp "Make the mode change persistent (update initramfs)? [y/N]: " resp_to_persist_prompt
if [[ "$resp_to_persist_prompt" =~ ^[yY]$ ]]; then
    var_make_persistent="true"
    fn_make_fnmode_persistent "$resp_to_fnmode_prompt"
elif [[ "$resp_to_persist_prompt" =~ ^[nN]$ ]]; then
    echo ""
    echo "Response was: '${resp_to_persist_prompt}'. Change will NOT be made persistent."
else
    echo ""
    echo "Input invalid: '${resp_to_persist_prompt}'. Change will NOT be made persistent."
fi
safe_shutdown
