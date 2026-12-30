#!/usr/bin/env bash
# shellcheck disable=SC2034
VERSION='20261229'


# One command for the scripts that change settings of the desktop or the computer: a menu in
# the terminal, or one tweak by name. Either way it first shows what the tweak changes and
# asks; only 'y' or 'yes' runs it. (Checks that only look are in 'toshy-tools'.)
#
# Exit status: that of the tweak, for 'toshy-tweaks <name>'; 1 when it was not confirmed or is
# for another desktop; 2 for an unknown name or option; 126 for a tweak that is not executable,
# 127 for one that is missing.

plasma_note=""
[[ -z "${KDE_SESSION_VERSION:-}" ]] && plasma_note=" (this session is not Plasma)"
cutefish_note=""
[[ "${XDG_CURRENT_DESKTOP:-}" == [Cc]utefish ]] || cutefish_note=" (this session is not Cutefish)"

# To add a tweak, add a row here and its text in 'describe_tweak'. A row is
#   name | file, relative to the folder of this script | what it is about, in plain words
# Rows starting with '=' are headings.
TWEAKS=(
    "= KDE Plasma${plasma_note}"
    "plasma-all      | ../plasma-fixer-main.sh           | The next four together"
    "dolphin         | ../plasma-dolphin-fixer.sh        | File manager: tabs, view settings, icon sizes"
    "konsole         | ../plasma-konsole-fixer.sh        | Terminal: tab bar, Word mode, kitty keyboard"
    "krunner         | ../plasma-krunner-fixer.sh        | Search: fewer sources, no history"
    "task-switcher   | ../plasma-task-switcher-fixer.sh  | Alt+Tab by application, like macOS"
    "app-windows     | ../kglobalaccel-current-app.sh    | Alt+Grave: which switcher it opens (Plasma 6)"
    "= Cutefish${cutefish_note}"
    "cutefish-keys   | ../toshy-cutefish-keys.sh        | Stop Cutefish remapping the keys too (1.0 and later)"
    "= Apple hardware (may ask for the administrator password)"
    "fnmode          | toshy-fnmode.sh                   | Function keys or media keys first (keyboard)"
    "touchbar        | toshy-touchbar.sh                 | What the Touch Bar shows (until a restart)"
    "startup-sound   | ../set-mac-startup-sound-volume.sh | Volume of the startup chime (Intel Mac)"
)

# The menu is found beside this script, wherever it was started from or linked to.
if ! script_path="$(readlink -f -- "${BASH_SOURCE[0]}")" || [[ "${script_path}" != /* ]]; then
    echo "ERROR: Cannot find the folder of '${BASH_SOURCE[0]}'." >&2
    exit 1
fi
script_dir="${script_path%/*}"
# shellcheck source=app/scripts/toshy-command-menu.sh
source "${script_dir}/../toshy-command-menu.sh" || exit 1

command_name="toshy-tweaks"
entry_word="tweak"
other_command="toshy-tools"
list_title="Toshy tweaks: each shows what it changes and asks before it runs"
run_help="run one tweak, after the same question"

# What a tweak sets, taken from its script: change both together.
describe_tweak() {
    case "$1" in
        plasma-all)
            describe_tweak dolphin
            echo
            describe_tweak konsole
            echo
            describe_tweak krunner
            echo
            describe_tweak task-switcher
            ;;
        dolphin)
            cat <<'TEXT'
Dolphin (dolphinrc):
  - closes a window with several tabs without asking
  - does not reopen the tabs of the last time
  - keeps view settings for each folder, not one for all folders
  - shows the full path in the title bar
  - preview size 32 in the Compact view and 22 in the Details view
  - icon size 22 in the Places panel, and in that of its file dialogs
  - locks the toolbars in place
  Windows that are open now keep the old settings until they are closed.
  No undo: the old values are not kept. Dolphin's own settings can change them.
TEXT
            ;;
        konsole)
            cat <<'TEXT'
Konsole (konsolerc, and the default profile):
  - puts the tab bar at the bottom of the window
  - makes the tabs fill the width of the tab bar
  - turns off Word mode, which can make boxed text look misaligned
  - turns off the Kitty keyboard protocol, which can bypass Konsole's own key bindings
  Programs that use that protocol then see keys such as Ctrl+Enter as a plain Enter, and
  without Word mode a font may no longer show its ligatures.
  Those two are changed in your default profile only. If that is the built-in one or one
  of the system, a new profile 'Toshy' with the same other settings becomes the default.
  A Konsole that is running now keeps the old settings, also in windows opened from it,
  until all its windows are closed.
  No undo: the old values are not kept. Konsole's own settings can change them.
TEXT
            ;;
        krunner)
            cat <<'TEXT'
KRunner (krunnerrc):
  - does not open when you type on the empty desktop (Plasma 6.7 and later always do)
  - keeps no history of searches
  - no longer searches browser history, browser tabs, bookmarks, recent documents,
    web shortcuts and activities
  - favorites: sessions, applications and System Settings, in place of your own list
    (Plasma 6 only)
  This applies at once.
  No undo: the old values are not kept. KRunner's own settings can change them.
TEXT
            ;;
        task-switcher)
            cat <<'TEXT'
Task switcher (kwinrc, and the shortcuts of KWin):
  - Alt+Tab: one large icon for each application, without a delay
  - Alt+Grave: a grid of thumbnails of the windows of the current application
    (Alt+Grave and Alt+Shift+Grave move to the "Alternative" shortcuts, and other keys
    set for these four shortcuts are removed)
  - minimized windows come last in both
  - windows are not highlighted while switching
  This applies at once.
  On Plasma 5 the shortcut service is restarted. This goes with the KWin script
  "Application Switcher", which the Toshy installer offers.
  No undo: the old values are not kept. System Settings can change them, under Task
  Switcher and Shortcuts.
TEXT
            ;;
        app-windows)
            cat <<'TEXT'
Switching between the windows of one application (shortcuts of KWin, Plasma 6 only):
  swap    Alt+Grave and Alt+Shift+Grave open the "Alternative" task switcher
  reset   they open the "Main" task switcher
  Other keys set for these four shortcuts are removed. 'swap' and 'reset' undo each
  other, apart from such other keys. 'task-switcher' includes 'swap'.
TEXT
            ;;
        cutefish-keys)
            cat <<'TEXT'
Keyboard settings of Cutefish 1.0 and later, as the Toshy installer sets them:
  - shortcut key "Ctrl" (the keyboard mode 'pc'), so that Cutefish stops remapping the keys
    that Toshy remaps
  - the Launchpad opens with Super+Escape (Cmd+Space with Toshy) in place of tapping Super,
    unless you have set another key for it
  This applies at once. If something changed, Toshy's config service is restarted.
  To undo it, use the Keyboard and Shortcuts pages of Cutefish's Settings. Uninstalling Toshy
  puts back what was set before Toshy first changed it.
TEXT
            ;;
        fnmode)
            cat <<'TEXT'
Function keys of keyboards that use the 'hid_apple' driver:
  - sets whether the top row acts as function keys or as media keys (you pick the mode)
  - if you want it to last, writes '/etc/modprobe.d/hid_apple.conf' (and, where dracut
    is used, '/etc/dracut.conf.d/hid_apple.conf') and rebuilds the boot image
    (initramfs); otherwise it lasts until a restart
  To undo it, run it again and pick the mode shown as current now. If you made the new
  mode last, make that one last too; the files stay.
TEXT
            ;;
        touchbar)
            cat <<'TEXT'
Touch Bar of a MacBook:
  - sets whether it shows function keys, media keys or less (you pick the mode)
  It lasts until a restart. To undo it sooner, run it again and pick the old mode.
TEXT
            ;;
        startup-sound)
            cat <<'TEXT'
Startup chime of an Intel Mac:
  - writes the volume to the firmware of the Mac (EFI variable 'SystemAudioVolume'),
    where it stays after restarts and for every installed system
  - values: a volume such as 50%, 'mute', 'unmute', or 'reset' (deletes the variable, so
    the Mac uses its default); 'info' only shows the current volume
  To undo it, run it again with the previous volume, which it shows when it is done, or
  with 'reset' if it was not set.
TEXT
            ;;
        *)
            return 1
            ;;
    esac
}

not_changed() {
    echo "Nothing was changed."
    return 1
}

# Shows what the tweak changes and asks; the menu runs 'run_command' only when this returns 0.
before_run() {
    local name="$1" value="" value_question="" answer=""

    case "${name}" in
        fnmode|touchbar)
            ;;
        startup-sound)
            value_question="Volume such as 50%, or mute, unmute, reset, info (Enter to cancel): "
            ;;
        cutefish-keys)
            if [[ -n "${cutefish_note}" ]]; then
                echo "The tweak '${name}' is for Cutefish, and this session is not Cutefish" \
                    "(XDG_CURRENT_DESKTOP is '${XDG_CURRENT_DESKTOP:-}')." >&2
                return 1
            fi
            ;;
        *)
            if [[ -z "${KDE_SESSION_VERSION:-}" ]]; then
                echo "The tweak '${name}' is for KDE Plasma, and this session is not Plasma" \
                    "(KDE_SESSION_VERSION is not set)." >&2
                return 1
            fi
            [[ "${name}" == "app-windows" ]] && value_question="swap or reset (Enter to cancel): "
            ;;
    esac

    echo
    if ! describe_tweak "${name}"; then
        echo "ERROR: There is no text about what '${name}' changes, so it is not run." >&2
        return 1
    fi
    echo

    # These two scripts only show their usage when they are given no value.
    if [[ -n "${value_question}" ]] && (( ${#run_command[@]} == 1 )); then
        read -r -p "${value_question}" value || echo
        [[ -n "${value}" ]] || { not_changed; return; }
        run_command+=("${value}")
    fi
    # Given anything else, this script does nothing and reports success.
    if [[ "${name}" == "app-windows" && ! "${run_command[*]:1}" =~ ^(swap|reset)$ ]]; then
        echo "'app-windows' takes 'swap' or 'reset', not '${run_command[*]:1}'." >&2
        return 1
    fi

    answer="${run_command[*]:1}"
    read -r -p "Run '${name}${answer:+ ${answer}}' now? [y/N]: " answer || { answer=""; echo; }
    [[ "${answer}" =~ ^[[:space:]]*[yY]([eE][sS])?[[:space:]]*$ ]] || { not_changed; return; }

    if [[ "${name}" == "startup-sound" && ${EUID} -ne 0 ]]; then
        if ! command -v sudo >/dev/null 2>&1; then
            echo "This tweak needs 'sudo', which was not found. As root, run:" >&2
            echo "  '${tool_path}' ${run_command[*]:1}" >&2
            return 1
        fi
        run_command=(sudo -- "${run_command[@]}")
    fi
}

load_rows "${TWEAKS[@]}"
command_menu_main "$@"

# End of file #
