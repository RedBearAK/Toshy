#!/usr/bin/env bash
#
# dev/gnome-extension-test/check_gnome_source.sh
#
# For a new GNOME beta: is everything Toshy's GNOME Shell extension uses still in the source?
#
#   check_gnome_source.sh <work folder> <last good tag> <new tag, or 'main'>
#   check_gnome_source.sh ~/.cache/gnome-source 51.2 52.beta
#
# It downloads the history of gnome-shell and mutter into the work folder (about 70 MB, file
# contents as needed), looks for each thing in the new version, and shows which of the files
# concerned have changed since the last good one. Exit status 1: something is missing.
#
# After that, for the beta:
#   1. read the porting guide: https://gjs.guide/extensions/ (Upgrading)
#   2. run the tests in its shell: run_releases.py --work <folder> next
#   3. all good: add that one version to 'shell-version' in the newest folder of
#      'app/gnome-extension', and nothing beyond it. Repeat with the final release.
#   4. a break that a small check in the code covers: add the check to every copy, test the
#      oldest and the newest release of each
#   5. any other break: end the list of the newest copy at its last good version, copy the folder
#      to 'from-<new version>', adapt that, and start its list there

set -euo pipefail

if [[ $# -ne 3 ]]; then
    sed -n '3,12s/^# \{0,1\}//p' "$0"
    exit 2
fi

mkdir -p "$1"
work=$(cd "$1" && pwd)
old_tag=$2
new_tag=$3
missing=0

get_source() {
    local folder="$work/$1"
    if [[ ! -d $folder ]]; then
        echo "Downloading the history of '$1' into '$folder'..."
        git clone --quiet --filter=blob:none --no-checkout "https://gitlab.gnome.org/GNOME/$1.git" "$folder"
    else
        echo "Updating the history of '$1' in '$folder'..."
        git -C "$folder" fetch --quiet --tags origin
    fi
}

# The commit a tag, or 'main', stands for in one of the two projects
commit_of() {
    git -C "$work/$1" rev-parse --verify --quiet "refs/tags/$2^{commit}" ||
        git -C "$work/$1" rev-parse --verify --quiet "refs/remotes/origin/$2^{commit}" || {
            echo "'$1' has no tag or branch '$2'" >&2
            exit 2
        }
}

# look <project> <file> <what it is for> <pattern>...
look() {
    local project=$1 file=$2 purpose=$3 text new old pattern
    shift 3
    new=$(commit_of "$project" "$new_tag")
    old=$(commit_of "$project" "$old_tag")
    if ! text=$(git -C "$work/$project" show "$new:$file" 2>/dev/null); then
        echo "MISSING  $purpose: '$project' has no '$file' any more"
        missing=1
        return
    fi
    for pattern in "$@"; do
        if grep -qE -- "$pattern" <<<"$text"; then
            echo "ok       $purpose: '$pattern' in '$file'"
        else
            echo "MISSING  $purpose: '$pattern' in '$file'"
            missing=1
        fi
    done
    if ! git -C "$work/$project" diff --quiet "$old" "$new" -- "$file"; then
        echo "         changed since $old_tag: git -C '$work/$project' diff $old_tag $new_tag -- $file"
    fi
}

get_source mutter
get_source gnome-shell
echo

look mutter src/core/display.c 'the focused window' '"focus-window"'
look mutter src/meta/window.h 'class and title' 'meta_window_get_wm_class' 'meta_window_get_title'
look mutter clutter/clutter/clutter-stage.c 'focused notification' '"key-focus"'
# The answer 'notification' is right only while mutter holds keys back from windows by the same value
look mutter src/core/events.c 'no key for a window then' 'IS_KEY_EVENT .*!stage_has_key_focus' \
    'clutter_stage_get_key_focus'
look gnome-shell js/ui/main.js 'who has the keyboard' 'export let actionMode'
look gnome-shell src/shell-action-modes.h 'who has the keyboard' SHELL_ACTION_MODE_NORMAL \
    SHELL_ACTION_MODE_OVERVIEW SHELL_ACTION_MODE_SYSTEM_MODAL SHELL_ACTION_MODE_POPUP
look gnome-shell js/ui/extensionSystem.js 'how an extension is loaded' 'extension\.js' 'stateObj\.enable\(' \
    'stateObj\.disable\(' "'shell-version'"
look gnome-shell js/ui/messageTray.js 'focused notification' 'grab_key_focus'

echo
if [[ $missing -eq 0 ]]; then
    echo "Everything is still there in $new_tag. Now the porting guide, and 'run_releases.py --work <folder> next'."
else
    echo "Something is missing in $new_tag: read the file named above before running the tests."
fi
exit "$missing"

# End of file #
