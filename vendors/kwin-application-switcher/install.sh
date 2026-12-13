#!/usr/bin/env bash


# This script will install the KWin script found in the folder designated in '$script_path'.
# That folder holds only the files KWin needs (the metadata file and contents/), because
# kpackagetool copies the whole folder it is given. Run this script from the repo root.

exit_w_error() {
    local msg="$1"
    echo -e "\nERROR: ${msg} \nExiting...\n"
    exit 1
}

# Ask KWin to unload the running copy of the script. This runs once the new files
# are in place, so the reconfigure that follows loads the new version instead of
# keeping the old code until logout.
# This never prompts and never stops the installation: it only says what happened.
unload_kwin_script() {
    # Same order of D-Bus utilities as the reconfigure section below
    local unload_commands=("gdbus" "qdbus6" "qdbus-qt6" "qdbus-qt5" "qdbus" "dbus-send")
    local unload_cmd=""
    local output=""
    local call_status=0
    local result="unexpected"
    local reason=""
    local cmd=""

    for cmd in "${unload_commands[@]}"; do
        if command -v "${cmd}" &> /dev/null; then
            unload_cmd="${cmd}"
            break
        fi
    done

    case "${unload_cmd}" in
        gdbus)
            output=$(gdbus call --session --dest org.kde.KWin --object-path /Scripting \
                        --method org.kde.kwin.Scripting.unloadScript "${script_name}" 2>&1)
            call_status=$?
            [[ "$output" == "(true,)" ]] && result="unloaded"
            [[ "$output" == "(false,)" ]] && result="not_loaded"
            ;;
        qdbus6 | qdbus-qt6 | qdbus-qt5 | qdbus)
            output=$("${unload_cmd}" org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript \
                        "${script_name}" 2>&1)
            call_status=$?
            [[ "$output" == "true" ]] && result="unloaded"
            [[ "$output" == "false" ]] && result="not_loaded"
            ;;
        dbus-send)
            output=$(dbus-send --session --print-reply --type=method_call --dest=org.kde.KWin \
                        /Scripting org.kde.kwin.Scripting.unloadScript string:"${script_name}" 2>&1)
            call_status=$?
            [[ "$output" == *"boolean true"* ]] && result="unloaded"
            [[ "$output" == *"boolean false"* ]] && result="not_loaded"
            ;;
    esac

    # Keep any reply on the one line this function prints
    output="${output//$'\n'/ }"

    if [[ "${unload_cmd}" == "" ]]; then
        reason="no D-Bus utility found"
    elif [[ ${call_status} -ne 0 ]]; then
        reason="'${unload_cmd}' call failed: ${output}"
        result="failed"
    else
        reason="unexpected reply from '${unload_cmd}': ${output}"
    fi

    if [[ "${result}" == "unloaded" ]]; then
        echo "The running copy of KWin script '${script_name}' was unloaded so the new version gets loaded."
    elif [[ "${result}" == "not_loaded" ]]; then
        echo "KWin script '${script_name}' was not loaded, nothing to unload."
    else
        echo "Could not unload KWin script '${script_name}' (${reason}), the previous version may stay active until you log out and back in."
    fi

    return 0
}

install_w_kpackagetool6() {
    if ! command -v kpackagetool6 &> /dev/null; then
        exit_w_error "The 'kpackagetool6' command was not found. Cannot install KWin script."
    fi
    echo "Installing KWin script: '${script_name}'"
    if ! kpackagetool6 --type="${script_type}" --install "${script_path}" &> /dev/null; then
        kpackagetool6 --type="${script_type}" --upgrade "${script_path}"
    fi
}

install_w_kpackagetool5() {
    if ! command -v kpackagetool5 &> /dev/null; then
        exit_w_error "The 'kpackagetool5' command was not found. Cannot install KWin script."
    fi
    echo "Installing KWin script: '${script_name}'"
    if ! kpackagetool5 --type="${script_type}" --install "${script_path}" &> /dev/null; then
        kpackagetool5 --type="${script_type}" --upgrade "${script_path}"
    fi
}

KDE_ver=${KDE_SESSION_VERSION:-0}   # Default to zero value if environment variable not set
script_type="KWin/Script"
script_path="./package"
script_name=""


if [ ! -d "${script_path}" ]; then
    exit_w_error "No KWin script folder found: '${script_path}' in '${PWD}'. Run this script from the repo root."
fi

if [ -f "${script_path}/metadata.json" ]; then
    # The "P" option for grep causes a problem on Chimera Linux, which uses BSD utils
    # script_name=$(grep -oP '"Id":\s*"[^"]*' "${script_path}/metadata.json" | grep -oP '[^"]*$')
    script_name=$(grep '"Id":' "${script_path}/metadata.json" | sed 's/.*"Id":[[:space:]]*"\([^"]*\).*/\1/')
elif [ -f "${script_path}/metadata.desktop" ]; then
    script_name=$(grep '^X-KDE-PluginInfo-Name=' "${script_path}/metadata.desktop" | cut -d '=' -f2)
    echo "FYI: 'metadata.desktop' files are deprecated. Use 'metadata.json' format."
else
    exit_w_error "No suitable metadata file found in '${script_path}' ('metadata.json' or 'metadata.desktop'). Unable to get script name."
fi

if [ "$script_name" == "" ]; then
    exit_w_error "Failed to parse KWin script name from metadata file."
fi

if [[ ${KDE_ver} -eq 0 ]]; then
    echo "KDE_SESSION_VERSION environment variable was not set."
    exit_w_error "Cannot install '${script_name}' KWin script."
elif [[ ${KDE_ver} -eq 6 ]]; then
    if ! install_w_kpackagetool6; then
        exit_w_error "Problem installing '${script_name}' with kpackagetool6."
    fi
    if ! command -v kwriteconfig6 &> /dev/null; then
        exit_w_error "The 'kwriteconfig6' command was not found. Cannot enable KWin script."
    fi
    kwriteconfig6 --file kwinrc --group Plugins --key "$script_name"Enabled true
elif [[ ${KDE_ver} -eq 5 ]]; then
    if ! install_w_kpackagetool5; then
        exit_w_error "Problem installing '${script_name}' with kpackagetool5."
    fi
    if ! command -v kwriteconfig5 &> /dev/null; then
        exit_w_error "The 'kwriteconfig5' command was not found. Cannot enable KWin script."
    fi
    kwriteconfig5 --file kwinrc --group Plugins --key "$script_name"Enabled true
else
    echo "KDE_SESSION_VERSION had a value, but that value was unrecognized: '${KDE_ver}'"
    exit_w_error "This script is meant to run only on KDE 5 or 6."
fi

unload_kwin_script

sleep 0.5

# We need to gracefully cascade through common D-Bus utils to 
# find one that is available to use for the KWin reconfigure 
# command. Sometimes 'qdbus' is not available. Start with 'gdbus'.

# Extended array of D-Bus command names with prioritized qdbus variants
dbus_commands=("gdbus" "qdbus6" "qdbus-qt6" "qdbus-qt5" "qdbus" "dbus-send")

# Functions to handle reconfiguration with different dbus utilities
reconfigure() {
    case "$1" in
        gdbus)
            gdbus call --session --dest org.kde.KWin --object-path /KWin --method org.kde.KWin.reconfigure
            ;;
        qdbus6 | qdbus-qt6 | qdbus-qt5 | qdbus)
            "$1" org.kde.KWin /KWin reconfigure
            ;;
        dbus-send)
            dbus-send --session --type=method_call --dest=org.kde.KWin /KWin org.kde.KWin.reconfigure
            ;;
        *)
            echo "Unsupported DBus utility: $1" >&2
            return 1
            ;;
    esac
}

# Unquoted 'true' and 'false' values are built-in commands in bash, 
# returning 0 or 1 exit status.
# So they can sort of be treated like Python's 'True' or 'False' in 'if' conditions.
dbus_cmd_found=false

# Iterate through the dbus_commands array
for cmd in "${dbus_commands[@]}"; do
    if command -v "${cmd}" &> /dev/null; then
        dbus_cmd_found=true
        echo "Refreshing KWin configuration using $cmd."
        reconfigure "${cmd}" &> /dev/null
        sleep 0.5
        # Break out of the loop once a command is found and executed
        break
    fi
done

if ! $dbus_cmd_found; then
    echo "No suitable DBus utility found. KWin configuration may need manual reloading."
fi


echo "Finished installing KWin script: '${script_name}'"
