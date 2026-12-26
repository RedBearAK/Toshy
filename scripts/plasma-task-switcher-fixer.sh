#!/usr/bin/env bash

# Script to make task switcher in KDE Plasma act more like macOS/GNOME task switchers.
# 
# - Use large icons for app switching, instead of window thumbnails
# - Show only one icon per "app", not one per window (makes no sense with "Large Icons")
# - Don't flash the selected window while Tabbing through task switcher icons (annoying)
# - Use alternative UI (thumbnail grid) for switching windows of current app
# 
# These task switcher fixes should be paired with the "Application Switcher" KWin script,
# otherwise they won't make that much sense (single icon per "application" when doing 
# non-grouped window switching is not sensible).
#
#
# HOW THIS IS APPLIED ON PLASMA 6, WITHOUT A LOGOUT
#
# (The same facts, with working command lines, are in 'docs/plasma-shortcuts-dbus.md' in the repository.)
#
# Switcher settings: KWin reads the '[TabBox]' and '[TabBoxAlternative]' groups of 'kwinrc'
# again on 'org.kde.KWin.reconfigure' (kwin 'src/workspace.cpp' Workspace::slotReconfigure,
# lines 1087 to 1097, emits configChanged; 'src/tabbox/tabbox.cpp' TabBox::reconfigure and
# loadConfig, lines 517 to 608). So the 'kwriteconfig6' writes plus one reconfigure make
# them live. 'DelayTime' is read only from '[TabBox]' (tabbox.cpp line 532 on master, the
# same on Plasma 5.27); loadConfig, which reads both groups, never reads it. So on Plasma 6
# this script no longer writes '[TabBoxAlternative] DelayTime'.
#
# Shortcuts: the shortcut service (kglobalacceld, D-Bus name 'org.kde.kglobalaccel') runs
# INSIDE 'kwin_wayland' on Plasma 6 Wayland (kwin 'src/globalshortcuts.cpp' line 101). On
# Plasma 6.0 to 6.7 a standalone 'kglobalacceld' also exists, for X11 sessions; on Wayland
# it exits at once because KWin already owns the name. Plasma 6.8 removed it. There is no
# 'kglobalaccel6' program on any Plasma 6 system, so the kill-and-restart of the service
# that Plasma 5 used cannot work here (it only ever ended in "You MUST log out").
#
# The service reads 'kglobalshortcutsrc' ONCE, when it starts (kglobalacceld
# 'src/kglobalacceld.cpp' line 186; GlobalShortcutsRegistry::loadSettings "isn't designed
# to be called in between"). Editing the file does nothing to the running session, and
# a KWin reconfigure does not reload it. Restarting KWin would, but it closes the user's
# application windows. So shortcuts are changed over D-Bus instead:
#
#   - 'setShortcutKeys' (with flag 4, NoAutoloading) changes the service's registry and
#     rewrites the file, but does not tell the program that owns the action. KWin's task
#     switcher keeps its own copy of its actions' keys ('src/tabbox/tabbox.cpp' lines 354
#     to 371) and refreshes it only on KGlobalAccel::globalShortcutChanged (lines 349 to
#     351). With a stale, empty copy, KWin thinks the shortcut has no modifier and skips
#     the switcher window: each press jumps straight to the next window (lines 701 to 749).
#     That was the "malfunction" seen with 'kglobalaccel-current-app.sh'.
#   - 'setForeignShortcutKeys' (what System Settings' Shortcuts page sends on Apply,
#     plasma-desktop 'kcms/keys/globalaccelmodel.cpp' line 273) changes the registry,
#     rewrites the file AND sends the 'yourShortcutsChanged' signal to the owner
#     (kglobalacceld 'src/kglobalacceld.cpp' lines 577 to 589; frameworks kglobalaccel
#     'src/kglobalaccel.cpp' lines 171 to 173 turn it into globalShortcutChanged). KWin's
#     switcher picks up the new keys at once. It also persists: the keys were the same
#     after a reboot.
#
# The calls are made by 'plasma-shortcut-keys.sh' next to this script (gdbus, else busctl,
# else python3 with the 'dbus' module; qdbus cannot pass these argument types). It sends
# every key as four integers: a shorter key struct aborts 'kwin_wayland', and with it the
# session, on KDE Frameworks before the fix of bug 524700
# (https://bugs.kde.org/show_bug.cgi?id=524700). It reads each action back with
# 'shortcutKeys', because a wrong action name is a silent no-op on the service's side.
#
# Key codes: each key is a Qt modifier mask plus a Qt key code (Qt 'qnamespace.h'):
#   Alt+Grave  134217824 = 0x08000000 (AltModifier) + 0x60 (Key_QuoteLeft)
#   Alt+Tilde  134217854 = 0x08000000 (AltModifier) + 0x7e (Key_AsciiTilde)
# Alt+Tilde is what KDE matches for Alt+Shift+Grave on a US layout; it is NOT
# Alt+Shift+Grave encoded with the Shift bit (167772256), which never matches.
#
# The Meta key tweak of the installer is a separate thing: from Plasma 6.2 on, a tap of
# Meta opening the launcher is plasmashell's global shortcut 'activate application
# launcher', and the old 'kwinrc' '[ModifierOnlyShortcuts] Meta=' key does nothing (see
# apply_tweaks_KDE() in 'setup_toshy.py').
#
# Plasma 5 ('KDE_SESSION_VERSION=5') keeps the original path of this script unchanged:
# the 'kglobalshortcutsrc' edit and the restart of the separate 'kglobalaccel5' process.


KDE_ver="$KDE_SESSION_VERSION"

# Check if we're actually in KDE
if [ -z "$KDE_ver" ]; then
    echo "KDE_SESSION_VERSION is not set or is empty. Not in KDE? Exiting."
    exit 1
else
    # Single quotes inside double quotes do not block variable expansion
    echo "Detected KDE_SESSION_VERSION: '${KDE_ver}'"
    kwriteconfig_cmd="kwriteconfig${KDE_ver}"
fi

# See if the relevant 'kwriteconfig' command variation is available
if ! command -v "$kwriteconfig_cmd" > /dev/null 2>&1; then
    echo "The necessary '$kwriteconfig_cmd' is missing. Cannot fix Plasma task switcher."
    exit 1
fi

echo "Making Plasma task switcher behave like macOS/GNOME."


# In "Main" tab:

# Enable "Only one window per application" (makes only a single icon appear for each "application")
"$kwriteconfig_cmd" --file kwinrc --group TabBox --key ApplicationsMode 1

# Disable "Show selected window" (stops flashing each window on the screen as you Alt+Tab)
"$kwriteconfig_cmd" --file kwinrc --group TabBox --key HighlightWindows 'false'

# Set the dialog to use "Large Icons" visual UI, instead of window previews
"$kwriteconfig_cmd" --file kwinrc --group TabBox --key LayoutName 'big_icons'

# Set the delay for showing the task switcher dialog to zero milliseconds
"$kwriteconfig_cmd" --file kwinrc --group TabBox --key DelayTime 0

# Enable putting minimized/hidden apps at the end of the switching dialog
"$kwriteconfig_cmd" --file kwinrc --group TabBox --key OrderMinimizedMode 1

# In "Alternative" tab:

# DO NOT enable "Only one window per application"
# (we want individual window previews in current app)

# Disable "Show selected window" (stops flashing each window on the screen as you Alt+Grave)
"$kwriteconfig_cmd" --file kwinrc --group TabBoxAlternative --key HighlightWindows 'false'

# Set the dialog to use "Thumbnail Grid" visual UI, instead of "Large Icons" (from "Main" tab)
"$kwriteconfig_cmd" --file kwinrc --group TabBoxAlternative --key LayoutName 'thumbnail_grid'

# Set the delay for showing the task switcher dialog to zero milliseconds.
# Plasma 5 path only, unchanged. KWin reads 'DelayTime' only from '[TabBox]' (written above),
# never from '[TabBoxAlternative]' (kwin 'src/tabbox/tabbox.cpp' TabBox::reconfigure), so
# Plasma 6 does without this write.
if [ "$KDE_ver" = "5" ]; then
    "$kwriteconfig_cmd" --file kwinrc --group TabBoxAlternative --key DelayTime 0
fi

# Enable putting minimized/hidden apps at the end of the switching dialog
"$kwriteconfig_cmd" --file kwinrc --group TabBoxAlternative --key OrderMinimizedMode 1


# Disable the Highlight Window Desktop Effect
"$kwriteconfig_cmd" --file kwinrc --group Plugins --key highlightwindowEnabled 'false'


# Shorten some commands by putting repetetive strings in variables
sc_wtwoca="Walk Through Windows of Current Application"
alt="Alternative"
rev="(Reverse)"


# Define an array of potential dbus command utilities
dbus_commands=("gdbus" "qdbus" "qdbus-qt6" "qdbus6" "qdbus-qt5" "dbus-send")


# Functions to handle KWin reconfiguration with different dbus utilities
reconfigure_kwin() {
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


# Plasma 6: write the in-app switching shortcuts to 'kglobalshortcutsrc'. Used only when
# the shortcut service cannot be reached over D-Bus; the file is read when the session
# starts, so these keys take effect at the next login.
write_shortcuts_to_rc_file() {
    local kgsrc="kglobalshortcutsrc"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca}" \
        "none,Alt+\`,${sc_wtwoca}"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${rev}" \
        "none,Alt+~,${sc_wtwoca} ${rev}"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${alt}" \
        "Alt+\`,none,${sc_wtwoca} ${alt}"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${alt} ${rev}" \
        "Alt+~,none,${sc_wtwoca} ${alt} ${rev}"
}


# Plasma 6: make the settings written above live, and set the four "Walk Through Windows
# of Current Application" shortcuts in the running shortcut service. See the header.
apply_plasma6_live() {
    local cmd reconfigured=false

    # 1. Make KWin read the '[TabBox]' and '[TabBoxAlternative]' settings again.
    for cmd in "${dbus_commands[@]}"; do
        if command -v "${cmd}" &> /dev/null; then
            echo "Refreshing KWin configuration using $cmd."
            if reconfigure_kwin "${cmd}" &> /dev/null; then
                reconfigured=true
            fi
            break
        fi
    done

    # The "Highlight Window" effect is NOT unloaded live: its '[Plugins]' key above takes
    # effect at the next login, as before. Unloading it at once was tried in a guest: it
    # also switches off the Task Manager's "Highlight windows when hovering over task
    # tooltips" option (off by default), so it stays an open question whether to touch it.

    # 2. The four in-app switching shortcuts, through 'plasma-shortcut-keys.sh', which
    # calls 'setForeignShortcutKeys' (never 'setShortcutKeys': see the header), sends four
    # integers per key (bug 524700) and reads the keys back. The main ones are cleared
    # (no keys at all, not a key of zeros), so Alt+Grave and Alt+Tilde belong to the
    # "Alternative" ones and open that switcher's thumbnail grid.
    local script_dir helper
    script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    helper="${script_dir}/plasma-shortcut-keys.sh"

    local -a action_names=(
        "${sc_wtwoca}"
        "${sc_wtwoca} ${rev}"
        "${sc_wtwoca} ${alt}"
        "${sc_wtwoca} ${alt} ${rev}"
    )
    local -a action_keys=(
        ""                  # none
        ""                  # none
        "134217824"         # Alt+Grave: 0x08000000 (Alt) + 0x60 (Key_QuoteLeft)
        "134217854"         # Alt+Tilde: 0x08000000 (Alt) + 0x7e (Key_AsciiTilde)
    )
    local -a action_labels=("none" "none" "Alt+\`" "Alt+~")

    local idx name read_back helper_rc shortcuts_live=true mismatch=false
    for idx in "${!action_names[@]}"; do
        name="${action_names[$idx]}"
        if [ ! -x "$helper" ]; then
            echo "The helper '${helper}' is missing or not executable."
            helper_rc=2
        elif [ -n "${action_keys[$idx]}" ]; then
            read_back=$("$helper" set kwin "$name" "${action_keys[$idx]}")
            helper_rc=$?
        else
            read_back=$("$helper" set kwin "$name")
            helper_rc=$?
        fi
        case "$helper_rc" in
            0)
                echo "Shortcut '${name}': set to ${action_labels[$idx]}, read back" \
                    "'${read_back//$'\n'/ }'."
                ;;
            3)
                # The helper printed what it asked for and what came back.
                mismatch=true
                ;;
            *)
                shortcuts_live=false
                break
                ;;
        esac
    done

    if ! $shortcuts_live; then
        write_shortcuts_to_rc_file
        echo "Could not set the shortcuts in the running shortcut service over D-Bus."
        echo "They were written to 'kglobalshortcutsrc' instead, which Plasma 6 reads only"
        echo "when the session starts: they take effect at the next login."
    fi

    if $reconfigured; then
        echo "KWin reloaded the task switcher settings. (The 'Highlight Window' effect goes off"
        echo "at the next login; the task switcher itself no longer highlights windows.)"
    else
        echo "KWin did not take the reconfigure call: the task switcher settings take"
        echo "effect at the next login."
    fi

    if $mismatch; then
        echo "Some shortcuts did not take the keys (see above). They can be set by hand in"
        echo "System Settings > Keyboard > Shortcuts > KWin."
        return 1
    fi

    if $shortcuts_live && $reconfigured; then
        echo "Finished: the task switcher acts more like macOS/GNOME now, no logout needed."
    else
        echo "Finished fixing Plasma task switcher to act more like macOS/GNOME."
    fi
    return 0
}


if [ "$KDE_ver" = "6" ]; then
    apply_plasma6_live
    exit $?
fi


# Plasma 5 from here on (Plasma 6 has returned above). This is the original path of this
# script: write the shortcuts to 'kglobalshortcutsrc' and restart the separate
# 'kglobalaccel5' process so it reads the file again.
if [ "$KDE_ver" = "5" ]; then

    kgsrc="kglobalshortcutsrc"

    # Change original shortcuts in "Main" tab to disable them and
    # allow the alternative GUI instead of "Large Icons" which we
    # use for grouped "app switching" like macOS or GNOME
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca}" \
        "none,Alt+\`,${sc_wtwoca}"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${rev}" \
        "none,Alt+~,${sc_wtwoca} ${rev}"

    # Set the same shortcuts from "Main" tab in the "Alternative" tab to
    # enable the alternate GUI and see thumbnails for windows of the current app.
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${alt}" \
        "Alt+\`,none,${sc_wtwoca} ${alt}"
    "$kwriteconfig_cmd" --file "$kgsrc" --group kwin --key "${sc_wtwoca} ${alt} ${rev}" \
        "Alt+~,none,${sc_wtwoca} ${alt} ${rev}"

    # Allow a little time for RC files to be written and available for 'kglobalaccel' restart.
    sleep 0.5

    kglobalaccel_cmd="kglobalaccel${KDE_ver}"
    kstart_cmd="kstart${KDE_ver}"

    if command -v "$kglobalaccel_cmd" >/dev/null 2>&1; then
        echo "Attempting to restart $kglobalaccel_cmd..."
        
        # Check if the process is running before trying to kill it
        if pgrep "$kglobalaccel_cmd" >/dev/null 2>&1; then
            echo "Found running $kglobalaccel_cmd, attempting to stop it..."
            
            # Try SIGTERM first
            if killall -TERM "$kglobalaccel_cmd" >/dev/null 2>&1; then
                echo "Successfully sent TERM signal to $kglobalaccel_cmd."
                sleep 2
            else
                # If TERM fails, try SIGKILL
                echo "TERM signal failed, trying KILL signal..."
                if killall -KILL "$kglobalaccel_cmd" >/dev/null 2>&1; then
                    echo "Successfully sent KILL signal to $kglobalaccel_cmd."
                    sleep 2
                else
                    echo "Failed to kill $kglobalaccel_cmd. Will try to restart anyway."
                fi
            fi
        else
            echo "$kglobalaccel_cmd does not appear to be running."
        fi
        
        # Start the process
        if command -v "$kstart_cmd" >/dev/null 2>&1; then
            echo "Starting $kglobalaccel_cmd with $kstart_cmd..."
            "$kstart_cmd" --windowclass kglobalaccel --no-startup-id "$kglobalaccel_cmd" >/dev/null 2>&1
            echo "Attempted to restart $kglobalaccel_cmd."
        else
            # Fallback approach
            echo "Starting $kglobalaccel_cmd directly..."
            nohup "$kglobalaccel_cmd" >/dev/null 2>&1 &
            echo "Attempted to restart $kglobalaccel_cmd."
        fi
        
        echo "If global shortcuts do not work, please log out and back in."
    else
        echo "The $kglobalaccel_cmd command is not available."
        echo "You MUST log out to activate modified shortcuts."
    fi

else
    echo "KDE version is not recognized. Avoiding change of keyboard shortcuts."
    exit 1
fi


# Give a little time to make sure files are actually written and 
# available for KWin reconfigure.
sleep 0.5


# Unquoted 'true' and 'false' values are built-in commands in bash, 
# returning 0 or 1 exit status.
# So they can sort of be treated like Python's 'True' or 'False' in 
# simple 'if' conditionals.
dbus_cmd_found=false

# Iterate through the dbus_commands array
for cmd in "${dbus_commands[@]}"; do
    if command -v "${cmd}" &> /dev/null; then
        dbus_cmd_found=true
        echo "Refreshing KWin configuration using $cmd."
        reconfigure_kwin "${cmd}" &> /dev/null
        sleep 0.5
        # Break out of the loop once a command is found and executed
        break
    fi
done

if ! $dbus_cmd_found; then
    echo "No suitable DBus utility found. KWin configuration may need manual reloading."
fi


echo "Finished fixing Plasma task switcher to act more like macOS/GNOME."
