#!/usr/bin/env bash
# shellcheck disable=SC2034
VERSION='20261225'


# One command for Toshy's checks and reports: a menu in the terminal, or one tool by name.
# Plain bash on purpose: it has to work when the Toshy Python runtime is broken. (The menu
# for preferences and services is 'toshy-terminal-menu'.)
#
# Exit status: that of the tool, for 'toshy-tools <name>'; 2 for an unknown name or option;
# 126 for a tool that is not executable, 127 for one that is missing.

# To add a tool, add a row; nothing else needs editing. A row is
#   name | file, relative to the folder of this script | what it does, in plain words
# and the description says when a tool changes something, needs a password, or runs on
# until it is stopped. Rows starting with '=' are headings.
TOOLS=(
    "= What Toshy sees"
    "env             | toshy-env.sh              | Distro, desktop and window manager Toshy detects"
    "versions        | toshy-versions.sh         | Versions of the parts of Toshy"
    "window-check    | toshy-window-check.sh     | Class and title of the focused window (Wayland)"
    "machine-id      | toshy-machine-id.sh       | ID for limiting a keymap to this computer"
    "devices         | toshy-devices.sh          | Input devices the keymapper can see"
    "= Keyboard and touchpad"
    "keycheck        | toshy-keycheck.sh         | What a pressed key turns into (asks, STOPS Toshy)"
    "kblayout-check  | toshy-kblayout-check.sh   | Keyboard layout in use, followed until Ctrl+C"
    "xkb-check       | toshy-xkb-check.sh        | Keyboard (XKB) options that may disturb Toshy"
    "detector-check  | toshy-detector-check.sh   | Desktop shortcuts Toshy found (asks which kind)"
    "libinput        | toshy-libinput.sh         | Touchpad while typing (own menu, can install a fix)"
    "= Services"
    "services-status | toshy-services-status.sh  | State of the Toshy services"
    "services-log    | toshy-services-log.sh     | Log of the Toshy services, followed until Ctrl+C"
    "= Reports"
    "env-dump        | ../toshy-env-dump.sh      | Save system details in a zip file (asks first)"
    "perf-test       | ../toshy-perf-test.sh     | Keymapper CPU use while you type (needs 'perf')"
)

# The menu is found beside this script, wherever it was started from or linked to.
if ! script_path="$(readlink -f -- "${BASH_SOURCE[0]}")" || [[ "${script_path}" != /* ]]; then
    echo "ERROR: Cannot find the folder of '${BASH_SOURCE[0]}'." >&2
    exit 1
fi
script_dir="${script_path%/*}"
# shellcheck source=scripts/toshy-command-menu.sh
source "${script_dir}/../toshy-command-menu.sh" || exit 1

command_name="toshy-tools"
entry_word="tool"
other_command="toshy-tweaks"
list_title="Toshy checks and reports"
run_help="run one tool; the exit status is the tool's"

load_rows "${TOOLS[@]}"
command_menu_main "$@"

# End of file #
