#!/usr/bin/env bash


# Set up the Toshy systemd services (session monitor and config).
#
# Enables and starts them. With '--keep-autostart-off', which the installer gives, services that
# are installed and switched off (the "Autostart Toshy" setting) are started, but not enabled.

# Check if the script is being run as root
if [[ $EUID -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $USER and $HOME environment variables are not empty
if [[ -z $USER ]] || [[ -z $HOME ]]; then
    echo "\$USER and/or \$HOME environment variables are not set. We need them."
    exit 1
fi

# Get out of here if systemctl is not available
if command -v systemctl >/dev/null 2>&1; then
    # systemd is installed, proceed
    :
else
    # no systemd found, exit (but with message for this script)
    echo "There is no 'systemctl' on this system. Nothing to do."
    exit 0
fi


# This script is pointless if the system doesn't support "user" systemd services (e.g., CentOS 7)
if ! systemctl --user list-unit-files &>/dev/null; then
    echo "ERROR: Systemd user services are probably not supported here."
    echo
    exit 1
fi


LOCAL_BIN_PATH="$HOME/.local/bin"
USER_SYSD_PATH="$HOME/.config/systemd/user"
# The same folder as in 'toshy-runtime-env.sh', which this script does not load: that file looks
# for Toshy's Python, which is not needed here ('tests/test_toshy_folders.py' compares the two)
TOSHY_PROGRAM_FOLDER="$HOME/.config/toshy/app"
SYSD_UNIT_PATH="$TOSHY_PROGRAM_FOLDER/systemd-user-service-units"

DELAY=0.5

export PATH="$LOCAL_BIN_PATH:$PATH"

# The user's autostart folders, in TOSHY_AUTOSTART_FOLDERS
script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-autostart-folders.sh" || exit 1
toshy_autostart_folders

echo -e "\nSetting up Toshy service unit files in '$USER_SYSD_PATH'..."

mkdir -p "$USER_SYSD_PATH"
mkdir -p "${TOSHY_AUTOSTART_FOLDERS[@]}"

# Asked before the units are removed. Only a clear answer counts as the user's choice: the two
# units that stand for "Autostart Toshy" (AUTOSTART_SERVICES in 'autostart_manager.py') are both
# there and both 'disabled'. Anything else (a first install, a unit that is missing after a
# removal that stopped halfway, 'linked', 'masked', no answer) enables them as usual.
AUTOSTART_STAYS_OFF='no'
if [[ "${1-}" == '--keep-autostart-off' ]]; then
    AUTOSTART_STAYS_OFF='yes'
    for service_name in "toshy-config.service" "toshy-session-monitor.service"; do
        unit_file_state="$(systemctl --user is-enabled "$service_name" 2>/dev/null)"
        if [[ ! -f "$USER_SYSD_PATH/$service_name" || "$unit_file_state" != 'disabled' ]]; then
            AUTOSTART_STAYS_OFF='no'
        fi
    done
fi

# Stop, disable, and remove existing unit files
eval "$LOCAL_BIN_PATH/toshy-systemd-remove"

cp -f "$SYSD_UNIT_PATH/toshy-cosmic-dbus.service"           "$USER_SYSD_PATH/"
cp -f "$SYSD_UNIT_PATH/toshy-polo-dbus.service"             "$USER_SYSD_PATH/"
cp -f "$SYSD_UNIT_PATH/toshy-kwin-dbus.service"              "$USER_SYSD_PATH/"
cp -f "$SYSD_UNIT_PATH/toshy-wlroots-dbus.service"          "$USER_SYSD_PATH/"
cp -f "$SYSD_UNIT_PATH/toshy-config.service"                "$USER_SYSD_PATH/"
cp -f "$SYSD_UNIT_PATH/toshy-session-monitor.service"       "$USER_SYSD_PATH/"
# Not enabled or started here: the config service starts it at each start of the keymapper.
cp -f "$SYSD_UNIT_PATH/toshy-start-notice.service"          "$USER_SYSD_PATH/"
# Not enabled or started here: the units that want it pull it in at their start.
cp -f "$SYSD_UNIT_PATH/toshy-session-env.service"           "$USER_SYSD_PATH/"

# Off unless the user turned it on; then only its unit files are renewed ('toshy-remote-keys').
"$TOSHY_PROGRAM_FOLDER/scripts/bin/toshy-remote-keys.sh" refresh

for autostart_folder in "${TOSHY_AUTOSTART_FOLDERS[@]}"; do
    cp -f "$TOSHY_PROGRAM_FOLDER/desktop-files/Toshy_Import_Vars.desktop"   "$autostart_folder/"
done

# No pauses between the 'systemctl' calls up to the status display: each one returns when its
# job is done ('daemon-reload' when the manager has reloaded, a plain 'start' when the unit
# runs) or, for a start with '--no-block' (below), once its job is queued behind the session
# environment gate; the companion services do not wait for each other, and the keymapper asks
# again for its window context service until that one owns its bus name. The pauses in the
# status display stay: they give the services a moment, so a quick failure shows in the status
# printed last.

# Give systemd user services access to environment variables like:
# XDG_SESSION_TYPE XDG_SESSION_DESKTOP XDG_CURRENT_DESKTOP
# Do this BEFORE daemon-reload? Maybe not necessary. 
# But silence errors (e.g., "XDG_SESSION_DESKTOP not set, ignoring")
vars_to_import="KDE_SESSION_VERSION XDG_SESSION_TYPE XDG_SESSION_DESKTOP XDG_CURRENT_DESKTOP DESKTOP_SESSION DISPLAY WAYLAND_DISPLAY"
# shellcheck disable=SC2086
systemctl --user import-environment $vars_to_import >/dev/null 2>&1

echo -e "\nIssuing systemctl daemon-reload..."

systemctl --user daemon-reload

service_names=(
    "toshy-cosmic-dbus.service"
    "toshy-polo-dbus.service"
    "toshy-kwin-dbus.service"
    "toshy-wlroots-dbus.service"
    "toshy-config.service"
    "toshy-session-monitor.service"
)

# Before the look below, which can take some seconds and can be interrupted: units left behind
# not enabled would look switched off by the user to the next update.
if [[ "$AUTOSTART_STAYS_OFF" != 'yes' ]]; then
    for service_name in "${service_names[@]}"; do
        systemctl --user reenable "$service_name"
    done
fi

# The session environment gate ('toshy-session-env.service') holds the services until the
# user manager has the desktop session's environment, with no time limit. One look by its
# script first ('tshysvc-session-env --before-start'): unless the session is fully ready, the
# script prints one line on what the gate waits for or settles on, and the units start without
# waiting for them ('--no-block'), so this command never sits behind the gate. An install from
# before the gate has no such script: the units start as they always did.
# Status 80: the units' own session check says this is a gamescope session ("Game Mode"), where
# their start condition skips the gate and the units; the script prints nothing then, the
# units are started all the same (their condition decides and leaves the refusal marker), and
# the lines at the end say that they do not start in this session.
SESSION_ENV_SCRIPT="$HOME/.config/toshy/app/scripts/tshysvc-session-env"
GAMESCOPE_STATUS=80             # GAMESCOPE_EXIT_STATUS in 'toshy_common/exit_statuses.py'
START_ARGS=()
GAMESCOPE_SESSION='no'
if [[ -x "$SESSION_ENV_SCRIPT" ]]; then
    gate_look=("$SESSION_ENV_SCRIPT" --before-start)
    command -v timeout >/dev/null 2>&1 && gate_look=(timeout -k 1 10 "${gate_look[@]}")
    # The look runs in the background and is waited on, so that Ctrl+C or a stop signal ends
    # the look at once and this command before it changes anything: 'timeout' puts itself in a
    # process group of its own, out of reach of the terminal's Ctrl+C, and bash runs a trap
    # only once a foreground child has returned. 'timeout' passes the TERM on to the look.
    gate_look_pid=''
    gate_look_interrupted() {
        [[ -n "$gate_look_pid" ]] && kill -TERM "$gate_look_pid" 2>/dev/null
        echo
        # Run by hand, this script would switch autostart on
        next_command="'toshy-systemd-setup' again"
        [[ "$AUTOSTART_STAYS_OFF" == 'yes' ]] && next_command="'toshy-services-start'"
        echo "Interrupted; the Toshy unit files are in place, but the services were not started" \
                "(run ${next_command})."
        exit "$1"
    }
    trap 'gate_look_interrupted 130' INT
    trap 'gate_look_interrupted 143' TERM
    "${gate_look[@]}" </dev/null &
    gate_look_pid=$!
    wait "$gate_look_pid"
    gate_status=$?
    trap - INT TERM
    if [[ $gate_status -ne 0 ]]; then
        START_ARGS=(--no-block)
    fi
    [[ $gate_status -eq $GAMESCOPE_STATUS ]] && GAMESCOPE_SESSION='yes'
    if [[ $gate_status -ne 0 && $gate_status -ne 1 && $gate_status -ne 3 \
            && $gate_status -ne $GAMESCOPE_STATUS ]]; then
        gate_note="Could not ask whether the desktop session is ready (status ${gate_status});"
        printf '%s\n' "${gate_note} starting the Toshy services without waiting for them."
    fi
fi

echo -e "\nStarting Toshy systemd services..."

for service_name in "${service_names[@]}"; do
    if [[ "$service_name" == "toshy-session-monitor.service" ]]; then
        systemctl --user start "$service_name"
    else
        systemctl --user start "${START_ARGS[@]}" "$service_name"
    fi
done

export SYSTEMD_PAGER=""

echo -e "\nDisplaying status of Toshy systemd services...\n"

systemctl --user status toshy-cosmic-dbus.service
echo ""

sleep $DELAY

systemctl --user status toshy-polo-dbus.service
echo ""

sleep $DELAY

systemctl --user status toshy-kwin-dbus.service
echo ""

sleep $DELAY

systemctl --user status toshy-wlroots-dbus.service
echo ""

sleep $DELAY

systemctl --user status toshy-session-monitor.service
echo ""

sleep $DELAY

systemctl --user status toshy-config.service

sleep $DELAY

echo -e "\nFinished installing Toshy systemd services.\n"

# In a gamescope session ("Game Mode") the units' start condition skipped them, as the session
# check said before the starts.
if [[ "$GAMESCOPE_SESSION" == 'yes' && "$AUTOSTART_STAYS_OFF" == 'yes' ]]; then
    echo -e "Toshy systemd services not started: they do not start in this gamescope" \
            "session ('Game Mode').\n"
elif [[ "$GAMESCOPE_SESSION" == 'yes' ]]; then
    echo -e "The config service did not start: this looks like a gamescope session ('Game Mode')." \
            "\nToshy starts at the next login to a desktop session ('toshy-services-log' shows why)."
    echo -e "\nToshy systemd services not started: they do not start in this gamescope" \
            "session ('Game Mode') and start at the next login to a desktop session.\n"
fi

if [[ "$AUTOSTART_STAYS_OFF" == 'yes' ]]; then
    echo -e "'Autostart Toshy' stays switched off, as it was. To switch it on, run" \
            "'toshy-services-enable' or use the tray icon menu.\n"
fi

# The keymapper's problem with ignoring the first modifier key press after startup
# was fixed in 'xwaykeyz' 1.5.4, so we don't need to have these reminders anymore!
# echo -e "\nHINT: In X11, tap a modifier key before trying shortcuts.\n"
