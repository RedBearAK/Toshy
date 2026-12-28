#!/usr/bin/env bash


# "Install" the bin commands as symlinks in user-local bin location.
#
# Exit status: 0 when done (a shell file that could not be written is named in the
# output); 3 when done, but a shell file needs a look, named in a "Needs a look:" line:
# another program changed it at the moment the script replaced it (its version is kept
# beside it), or wrote to it while the block was appended; 1 when run as root or without
# USER/HOME.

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


TOSHY_BIN="${HOME}/.config/toshy/app/scripts/bin"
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
ln -sf "${TOSHY_BIN}/toshy-tools.sh"                    "${LOCAL_BIN}/toshy-tools"
ln -sf "${TOSHY_BIN}/toshy-tweaks.sh"                   "${LOCAL_BIN}/toshy-tweaks"
ln -sf "${TOSHY_BIN}/toshy-env.sh"                      "${LOCAL_BIN}/toshy-env"
ln -sf "${TOSHY_BIN}/toshy-venv.sh"                     "${LOCAL_BIN}/toshy-venv"
ln -sf "${TOSHY_BIN}/toshy-fnmode.sh"                   "${LOCAL_BIN}/toshy-fnmode"
ln -sf "${TOSHY_BIN}/toshy-touchbar.sh"                 "${LOCAL_BIN}/toshy-touchbar"
ln -sf "${TOSHY_BIN}/toshy-devices.sh"                  "${LOCAL_BIN}/toshy-devices"
ln -sf "${TOSHY_BIN}/toshy-keycheck.sh"                 "${LOCAL_BIN}/toshy-keycheck"
ln -sf "${TOSHY_BIN}/toshy-libinput.sh"                 "${LOCAL_BIN}/toshy-libinput"
ln -sf "${TOSHY_BIN}/toshy-versions.sh"                 "${LOCAL_BIN}/toshy-versions"
ln -sf "${TOSHY_BIN}/toshy-remote-keys.sh"              "${LOCAL_BIN}/toshy-remote-keys"
ln -sf "${TOSHY_BIN}/toshy-reinstall.sh"                "${LOCAL_BIN}/toshy-reinstall"
ln -sf "${TOSHY_BIN}/toshy-xkb-check.sh"                "${LOCAL_BIN}/toshy-xkb-check"
ln -sf "${TOSHY_BIN}/toshy-machine-id.sh"               "${LOCAL_BIN}/toshy-machine-id"
ln -sf "${TOSHY_BIN}/toshy-kblayout-check.sh"           "${LOCAL_BIN}/toshy-kblayout-check"
ln -sf "${TOSHY_BIN}/toshy-window-check.sh"             "${LOCAL_BIN}/toshy-window-check"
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
echo "- toshy-tools"
echo "- toshy-tweaks"
echo "- toshy-env"
echo "- toshy-venv"
echo "- toshy-fnmode"
echo "- toshy-touchbar"
echo "- toshy-devices"
echo "- toshy-keycheck"
echo "- toshy-libinput"
echo "- toshy-versions"
echo "- toshy-remote-keys"
echo "- toshy-reinstall"
echo "- toshy-xkb-check"
echo "- toshy-machine-id"
echo "- toshy-kblayout-check"
echo "- toshy-window-check"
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

# Current generation of code that makes sure ~/.local/bin/ is in the user's PATH
#
# The script recognises only its own block, never a line the user wrote: a shell file has
# the entry when it holds the block below (start marker, body, end marker), compared line
# by line as fixed strings. A file with the user's own PATH line therefore gets one block,
# once; the block is guarded, so it changes nothing when the folder is already on PATH.
# A block written by an earlier version of this script is replaced in place by the current
# one; a block whose marker is there but whose lines were changed by hand is left alone.
# Two ways of writing: a file with no Toshy text gets the block appended in place (ADD,
# which keeps the file itself); a file with an old block is rewritten whole and swapped in
# (REPLACE), and a missing file is created the same way.


LOCAL_BIN="${HOME}/.local/bin"

# The installer passes TOSHY_INSTALLER_PATH_STATE: 'good' (PATH already has ~/.local/bin:
# add no block, only replace blocks of earlier versions) or 'fix' (add it without asking).
# Run by hand, it is unset and the checks below decide. PATH_CONFIRMED_GOOD is set once the first section below has dealt
# with the shell files (or found the folder on PATH), so the second section, which asks
# per profile file, runs only when the first one was declined.
PATH_STATE="${TOSHY_INSTALLER_PATH_STATE:-}"
PATH_CONFIRMED_GOOD=""

mkdir -p "${LOCAL_BIN}"

# Every external tool the script calls (a test holds this list equal to the tools it really
# runs), and the ones among them that only replacing an old block needs. Adding a block to
# a file, or creating one, needs the others. A file whose work needs a tool that is missing
# is named with the tool; the other files are still done.
SCRIPT_TOOLS=(mkdir ln basename dirname readlink rm grep wc head tail cksum dd
                awk tr ls cp mv mktemp chmod cat)
TOOLS_ONLY_TO_REPLACE=(awk tr ls cp mv mktemp chmod cat)
MISSING_TO_ADD=""
MISSING_TO_REPLACE=""
for tool in "${SCRIPT_TOOLS[@]}"; do
    command -v "${tool}" > /dev/null 2>&1 && continue
    MISSING_TO_REPLACE="${MISSING_TO_REPLACE:+${MISSING_TO_REPLACE}, }'${tool}'"
    case " ${TOOLS_ONLY_TO_REPLACE[*]} " in
        *" ${tool} "*) ;;
        *) MISSING_TO_ADD="${MISSING_TO_ADD:+${MISSING_TO_ADD}, }'${tool}'" ;;
    esac
done

BLOCK_START='# >>> Toshy: add ~/.local/bin to PATH >>>'
BLOCK_END='# <<< Toshy: add ~/.local/bin to PATH <<<'
# The blocks are written as they stand: the shell expands '${HOME}' and '${PATH}' when it
# reads the file. The sh block is POSIX (dash, bash, zsh, busybox ash). The fish block puts
# the folder in PATH for the session, in one form for every fish version, and never touches
# fish_user_paths in any scope (a global copy of it would hide the user's universal one).
# shellcheck disable=SC2016
SH_BLOCK="${BLOCK_START}"'
if [ -d "${HOME}/.local/bin" ]; then
    case ":${PATH}:" in
        *":${HOME}/.local/bin:"*) ;;
        *) PATH="${HOME}/.local/bin:${PATH}"; export PATH ;;
    esac
fi
'"${BLOCK_END}"
# shellcheck disable=SC2016
FISH_BLOCK="${BLOCK_START}"'
if test -d "$HOME/.local/bin"
    contains -- "$HOME/.local/bin" $PATH
    or set -gx PATH "$HOME/.local/bin" $PATH
end
'"${BLOCK_END}"
# Blocks written by earlier versions of this script, replaced by the current one when found
# whole. From f5d76ad (2025-01-24), the second section below:
# shellcheck disable=SC2016
OLD_SH_BLOCK_1='# Add ~/.local/bin to PATH if not already present
if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" != *":${HOME}/.local/bin:"* ]]; then
    PATH="${HOME}/.local/bin:${PATH}"
fi'
# From 50b50e0 (2025-06-13), the first section:
# shellcheck disable=SC2016
OLD_SH_BLOCK_2='# Add ~/.local/bin to PATH
if [ -d "${HOME}/.local/bin" ] && [[ ":${PATH}:" != *":${HOME}/.local/bin:"* ]]; then
    PATH="${HOME}/.local/bin:${PATH}"
fi'
# From 50b50e0 too. That version chose the fish block when the file's whole path held
# 'fish', so a HOME such as '/home/starfish' got it in its sh files as well: the old fish
# block is replaced in sh files too, and the old sh blocks in config.fish.
# shellcheck disable=SC2016
OLD_FISH_BLOCK_1='# Add ~/.local/bin to PATH
if test -d "$HOME/.local/bin"
    fish_add_path $HOME/.local/bin
end'
# From an unreleased earlier form of the current block (between the same markers), which
# made a global fish_user_paths; config.fish only, as the kind went by the file's name then
# shellcheck disable=SC2016
OLD_FISH_BLOCK_2="${BLOCK_START}"'
if test -d "$HOME/.local/bin"
    if type -q fish_add_path
        fish_add_path -g "$HOME/.local/bin"
    else if not contains -- "$HOME/.local/bin" $PATH
        set -gx PATH "$HOME/.local/bin" $PATH
    end
end
'"${BLOCK_END}"

# Finds the blocks in a file. Lines are compared as fixed strings (no pattern is matched
# against the user's text). The blocks come in through the environment, which awk does not
# reinterpret; LC_ALL=C makes awk count and compare bytes. Never run on a file holding a NUL
# byte (awks differ on those). Prints one line, in this order of precedence:
#   'current'                  the whole current block is in the file
#   'edited'                   a current marker line outside a whole block (changed by hand)
#   'old START:LENGTH ...'     whole blocks written by an earlier version (their first line
#                              is an ordinary comment a user may have written too, so only a
#                              whole block counts), as byte ranges, each with its line end
#   'cutoff OFFSET LINE'       a block that starts with the current start marker, cut off
#                              partway and running to the end of the file (an append
#                              stopped by a full disk or a size limit), from byte OFFSET,
#                              line LINE, and nothing else of ours in the file. Only such a
#                              block counts: an old block starts with an ordinary comment,
#                              and its start followed by other text may be the user's own.
#   'none'
# A cut-off block starts with the whole start marker line; a cut inside that line leaves
# part of a comment line, which no shell reads as anything.
# shellcheck disable=SC2016
BLOCK_AWK='
function block_at(start, k,    j) {
    if (start + blen[k] - 1 > NR) return 0
    for (j = 1; j <= blen[k]; j++) if (rt[(start + j - 1) % window] != blk[k, j]) return 0
    return 1
}
# How many of the first lines of block k start at line i (all of them: the whole block)
function lines_at(i, k,    j) {
    for (j = 1; j <= blen[k] && i + j - 1 <= NR; j++) if (rt[(i + j - 1) % window] != blk[k, j]) break
    return j - 1
}
# Looks at line i (every line a block starting there needs has been read) and moves past it
# or past the block found there. Lines and their byte offsets are kept in a ring of as many
# slots as the longest block has lines (slot: line number modulo that), so awk holds only
# that window however many lines the file has; a very long line is held whole (busybox awk
# does not give back the memory of deleted array entries, so a ring, not deletion). Block
# 0 is the current one, 1 to old_count the old ones (one may start with the current marker).
function look_at(i,    k, m, best, line, next_line, cut) {
    skip = 1
    line = rt[i % window]
    if (block_at(i, 0)) { found_cur = 1; next_i = i + blen[0]; return }
    for (k = 1; k <= old_count; k++) {
        if (block_at(i, k)) {
            skip = blen[k]
            ranges = ranges " " ro[i % window] ":" (ro[(i + skip - 1) % window] + length(rt[(i + skip - 1) % window]) + 1 - ro[i % window])
            next_i = i + skip
            return
        }
    }
    cut = 0
    if (line == blk[0, 1]) {
        for (k = 0; k <= old_count; k++) {
            if (blk[k, 1] != blk[0, 1]) continue
            m = lines_at(i, k)
            if (i + m > NR) cut = 1
            else if (i + m == NR) {
                next_line = rt[(i + m) % window]
                if (length(next_line) < length(blk[k, m + 1]) && substr(blk[k, m + 1], 1, length(next_line)) == next_line) cut = 1
            }
            if (cut) break
        }
    }
    if (cut) { cut_end = 1; cut_offset = ro[i % window]; cut_line = i; skip = NR - i + 1 }
    else if (line == blk[0, 1] || line == blk[0, blen[0]]) marker = 1
    next_i = i + skip
}
BEGIN {
    blen[0] = split(ENVIRON["TOSHY_CUR"], parts, "\n")
    for (j = 1; j <= blen[0]; j++) blk[0, j] = parts[j]
    window = blen[0]
    old_count = ENVIRON["TOSHY_OLD_COUNT"] + 0
    for (k = 1; k <= old_count; k++) {
        blen[k] = split(ENVIRON["TOSHY_OLD_" k], parts, "\n")
        for (j = 1; j <= blen[k]; j++) blk[k, j] = parts[j]
        if (blen[k] > window) window = blen[k]
    }
    window = window + 1
    total = 0; next_i = 1; found_cur = 0; marker = 0; ranges = ""; cut_end = 0
}
{
    rt[NR % window] = $0; ro[NR % window] = total; total += length($0) + 1
    while (next_i + window - 1 <= NR) look_at(next_i)
}
END {
    while (next_i <= NR) look_at(next_i)
    if (found_cur) print "current"
    else if (marker) print "edited"
    else if (ranges != "" && cut_end) print "edited"
    else if (ranges != "") print "old" ranges
    else if (cut_end) print "cutoff " cut_offset " " cut_line
    else print "none"
}'

# The kind of block a file takes, by the file's own name (never by the rest of its path)
file_kind() {
    case "$(basename -- "$1")" in
        config.fish) echo "fish" ;;
        *) echo "sh" ;;
    esac
}

# The block for a file of kind "$1"
block_of_kind() {
    if [ "$1" = "fish" ]; then printf '%s' "${FISH_BLOCK}"; else printf '%s' "${SH_BLOCK}"; fi
}

# Runs BLOCK_AWK on file "$1" with the blocks of kind "$2"
run_block_awk() {
    local file="$1"
    local kind="$2"
    if [ "${kind}" = "fish" ]; then
        LC_ALL=C TOSHY_CUR="${FISH_BLOCK}" TOSHY_OLD_COUNT=4 \
            TOSHY_OLD_1="${OLD_FISH_BLOCK_1}" TOSHY_OLD_2="${OLD_SH_BLOCK_1}" \
            TOSHY_OLD_3="${OLD_SH_BLOCK_2}" TOSHY_OLD_4="${OLD_FISH_BLOCK_2}" \
            awk "${BLOCK_AWK}" "${file}"
    else
        LC_ALL=C TOSHY_CUR="${SH_BLOCK}" TOSHY_OLD_COUNT=3 \
            TOSHY_OLD_1="${OLD_SH_BLOCK_1}" TOSHY_OLD_2="${OLD_SH_BLOCK_2}" \
            TOSHY_OLD_3="${OLD_FISH_BLOCK_1}" awk "${BLOCK_AWK}" "${file}"
    fi
}

# Size of file "$1" in bytes
file_size() {
    local size
    size="$(LC_ALL=C wc -c < "$1")" || return 1
    echo $((size))
}

# Whether file "$1" holds a NUL byte. Under LC_ALL=C, tr and wc count bytes alike on GNU,
# busybox and BSD (in a UTF-8 locale, BSD tr drops everything after a byte that is not
# valid UTF-8).
has_nul_byte() {
    local size
    local without
    size="$(file_size "$1")" || return 1
    without="$(LC_ALL=C tr -d '\000' < "$1" | LC_ALL=C wc -c)" || return 1
    [ "$((without))" -ne "${size}" ]
}

# What kind of thing path "$1" is, when it exists and is neither a regular file nor a folder
special_type() {
    if [ -p "$1" ]; then echo "a named pipe"
    elif [ -c "$1" ]; then echo "a character device"
    elif [ -b "$1" ]; then echo "a block device"
    elif [ -S "$1" ]; then echo "a socket"
    else echo "not a regular file"
    fi
}

# Whether file "$1" holds any text of a Toshy block (a marker of the current block, or the
# start of the first line every earlier block had), found as fixed strings with grep; it
# fails with status 2 when the file cannot be read
has_toshy_text() {
    LC_ALL=C grep -q -F -e "${BLOCK_START}" -e "${BLOCK_END}" -e '# Add ~/.local/bin to PATH' -- "$1"
}

# Whether files or streams "$1" and "$2" hold the same bytes (cksum: a CRC and the length;
# coreutils, busybox and BSD all have it, and it reads any byte, NUL included)
same_bytes() {
    local first
    local second
    first="$(LC_ALL=C cksum < "$1")" || return 1
    second="$(LC_ALL=C cksum < "$2")" || return 1
    [ "${first}" = "${second}" ]
}

# Classifies file "$1", read as kind "$2" (current, edited, 'old RANGES', 'cutoff OFFSET
# LINE', none, nul, tools, or unreadable), with the over-1-MiB
# notice on stderr. A file with no text of a Toshy block is 'none' from grep alone (the
# block is then appended, which needs neither awk nor a NUL-free file); the others are
# read with awk, so 'tools' means a tool that needs is missing.
classify_file() {
    local file="$1"
    local kind="$2"
    local state
    local size
    if [ -n "${MISSING_TO_ADD}" ]; then
        echo "tools"
        return 0
    fi
    if ! size="$(file_size "${file}" 2>/dev/null)"; then
        echo "unreadable"
        return 0
    fi
    has_toshy_text "${file}" 2>/dev/null
    case $? in
        0) ;;
        1) echo "none"; return 0 ;;
        *) echo "unreadable"; return 0 ;;
    esac
    if [ -n "${MISSING_TO_REPLACE}" ]; then
        # Without the tools that read a block, a file with the current start marker counts
        # as having the block; any other Toshy text cannot be checked
        if LC_ALL=C grep -q -F -e "${BLOCK_START}" -- "${file}" 2>/dev/null; then
            echo "current"
        else
            echo "tools"
        fi
        return 0
    fi
    if has_nul_byte "${file}" 2>/dev/null; then
        echo "nul"
        return 0
    fi
    if [ "${size}" -gt 1048576 ]; then
        echo "Checking '${file}' ($((size / 1048576)) MiB) for the Toshy block..." >&2
    fi
    if state="$(run_block_awk "${file}" "${kind}" 2>/dev/null)" && [ -n "${state}" ]; then
        echo "${state}"
    else
        echo "unreadable"
    fi
}

# Prints the state of file "$1" read as kind "$2" (by default the kind of its own name):
# missing (also a link whose target does not exist: for the shells that is a missing file),
# current, edited, 'old RANGES', none, special (a pipe, device or socket: never opened), nul
# (holds a NUL byte: never changed), or unreadable (never taken as lacking the block)
block_state() {
    local file="$1"
    local kind="${2:-$(file_kind "$1")}"
    if [ ! -e "${file}" ]; then
        echo "missing"
    elif [ ! -f "${file}" ] && [ ! -d "${file}" ]; then
        echo "special"
    elif [ -f "${file}" ]; then
        classify_file "${file}" "${kind}"
    else
        echo "none"
    fi
}

# The file path "$1" names, through any symbolic links (plain 'readlink' in a loop: it is
# the same on GNU, busybox and BSD, and it works for a link whose target does not exist)
real_path() {
    local path="$1"
    local target
    local hops=0
    while [ -L "${path}" ]; do
        hops=$((hops + 1))
        [ "${hops}" -gt 40 ] && return 1
        target="$(readlink -- "${path}")" || return 1
        case "${target}" in
            /*) path="${target}" ;;
            *) path="$(dirname -- "${path}")/${target}" ;;
        esac
    done
    printf '%s' "${path}"
}

# The tags in the names of the script's own files beside a startup file, each name being
# the file's own name, hidden, then '.<tag>.' and six characters from mktemp:
#   TEMP_TAG  the new text, the copy as read, the second name of the old file during the
#             rename, the name a hard link among the listed names is re-linked through, and
#             (with 'probe.' before the six characters) the two files 'mv --exchange' is
#             tried on (a run that is stopped can leave up to three per file, four while
#             re-linking; the next run removes them)
#   KEPT_TAG  the old file with another program's change, kept for the user (never removed,
#             unless empty: a run stopped before moving the file there leaves it so)
TEMP_TAG='toshy-path'
KEPT_TAG='toshy-kept'

# Real path "$1" with its folder written without links or '..' when the folder exists, so
# two names that lead to one missing file give the same text
canonical_path() {
    local folder
    folder="$(dirname -- "$1")"
    if [ -d "${folder}" ] && folder="$(cd -P -- "${folder}" 2>/dev/null && pwd -P)"; then
        printf '%s/%s' "${folder%/}" "$(basename -- "$1")"
    else
        printf '%s' "$1"
    fi
}

# Whether real paths "$1" and "$2" are one file: the same device and inode when both exist
# (a hard link included), the same canonical path when neither does
same_file() {
    if [ -e "$1" ] || [ -e "$2" ]; then
        [ "$1" -ef "$2" ]
    else
        [ "$1" = "$2" ]
    fi
}

# The start of the names of temporary files beside real file "$1": the file's own name,
# hidden ('.bashrc.toshy-path.', '.config.fish.toshy-path.')
temp_prefix() {
    local name
    name="$(basename -- "$1")"
    case "${name}" in
        .*) printf '%s/%s.%s.' "$(dirname -- "$1")" "${name}" "${TEMP_TAG}" ;;
        *) printf '%s/.%s.%s.' "$(dirname -- "$1")" "${name}" "${TEMP_TAG}" ;;
    esac
}

# Mode, owner and group of file "$1" as 'ls -ln' shows them
file_attributes() {
    # shellcheck disable=SC2012  # only the leading fields are used, never the name
    LC_ALL=C ls -ln -- "$1" | awk '{ print $1, $3, $4 }'
}

# The reason in the first line of a failed command's error text, without the prefixes
# ('script: line 12: /path: Permission denied' gives 'Permission denied')
error_reason() {
    local text="$1"
    text="${text%%$'\n'*}"
    text="${text##*: }"
    printf '%s' "${text:-unknown error}"
}

FILES_ADDED=0
FILES_PRESENT=0
FILES_UPDATED=0
FILES_FAILED=0
# Files whose old block was left as it is (it still works, except in dash for some)
FILES_OLD_LEFT=0
# Files that need a look, and why (another program changed one while it was replaced, its
# version kept beside it; or wrote to one while the block was appended)
FILES_TO_CHECK=()
FILES_TO_CHECK_WHY=()
FILE_LOOK_REASON=""
# Hard links among the listed names that could not be given the new file
RELINK_FAILED=()

# Ends the run: exit status 3 when a file needs a look, after naming it once more
finish() {
    local index
    if [ ${#FILES_TO_CHECK[@]} -gt 0 ]; then
        for index in "${!FILES_TO_CHECK[@]}"; do
            echo "Needs a look: '${FILES_TO_CHECK[index]}' (${FILES_TO_CHECK_WHY[index]})"
        done
        exit 3
    fi
    exit 0
}

# Temporary files of the write in progress, removed when the run ends or is stopped. A
# replaced file is never written in place; an append that is stopped is checked and cut
# back by the next steps of the same run only, never by this.
TEMP_FILES=()
# shellcheck disable=SC2329  # run by the EXIT trap below
remove_temp_files() {
    [ ${#TEMP_FILES[@]} -gt 0 ] && rm -f -- "${TEMP_FILES[@]}"
    TEMP_FILES=()
}
# The script had no EXIT handling before this: the trap below is its only one
trap remove_temp_files EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Removes temporary files an earlier run left beside the real file of "$1" when it was
# stopped (named as temp_prefix gives, plus six characters; regular files owned by the user)
remove_stale_temp_files() {
    local real
    local leftover
    real="$(real_path "$1")" || return 0
    local prefix
    prefix="$(temp_prefix "${real}")"
    for leftover in "${prefix}"?????? "${prefix}probe."??????; do
        if [ -f "${leftover}" ] && [ ! -L "${leftover}" ] && [ -O "${leftover}" ] &&
                rm -f -- "${leftover}"; then
            echo "Removed '${leftover}', left by an earlier run that was stopped"
        fi
    done
    # A kept name is made empty first and then given the kept file: an empty one is what a
    # run stopped in between leaves (a kept file with content is the user's, never removed)
    for leftover in "${prefix%."${TEMP_TAG}".}.${KEPT_TAG}."??????; do
        if [ -f "${leftover}" ] && [ ! -L "${leftover}" ] && [ -O "${leftover}" ] &&
                [ ! -s "${leftover}" ] && rm -f -- "${leftover}"; then
            echo "Removed '${leftover}', an empty file left by an earlier run that was stopped"
        fi
    done
}

# Splices file "$1" into "$2": the current block of kind "$3" in place of the first old
# block, and none for the others, at the byte ranges "$4" (head and tail copy the user's
# bytes, so they never pass through awk). Each copied stretch of the user's bytes and the
# block are compared (with cksum) as they are written, and each old range must hold exactly an
# old block.
splice_old_blocks() {
    local source="$1"
    local target="$2"
    local kind="$3"
    local ranges="$4"
    local range
    local start
    local length
    local position=0
    local written=0
    local first="yes"
    local size
    size="$(file_size "${source}")" || return 1
    : > "${target}" || return 1
    for range in ${ranges}; do
        start="${range%%:*}"
        length="${range#*:}"
        [ $((start + length)) -gt "${size}" ] && length=$((size - start))
        [ "${start}" -lt "${position}" ] && return 1
        LC_ALL=C tail -c +$((position + 1)) "${source}" | LC_ALL=C head -c $((start - position)) >> "${target}" || return 1
        if ! same_bytes <(LC_ALL=C tail -c +$((position + 1)) "${source}" | LC_ALL=C head -c $((start - position))) \
                <(LC_ALL=C tail -c +$((written + 1)) "${target}"); then
            return 1
        fi
        case "$(LC_ALL=C tail -c +$((start + 1)) "${source}" | LC_ALL=C head -c "${length}"; printf 'x')" in
            "${OLD_SH_BLOCK_1}"?x|"${OLD_SH_BLOCK_2}"?x|"${OLD_FISH_BLOCK_1}"?x|"${OLD_SH_BLOCK_1}x"|"${OLD_SH_BLOCK_2}x"|"${OLD_FISH_BLOCK_1}x") ;;
            "${OLD_FISH_BLOCK_2}"?x|"${OLD_FISH_BLOCK_2}x") [ "${kind}" = "fish" ] || return 1 ;;
            *) return 1 ;;
        esac
        if [ "${first}" = "yes" ]; then
            written="$(file_size "${target}")" || return 1
            printf '%s\n' "$(block_of_kind "${kind}")" >> "${target}" || return 1
            same_bytes <(LC_ALL=C tail -c +$((written + 1)) "${target}") \
                <(printf '%s\n' "$(block_of_kind "${kind}")") || return 1
            first=""
        fi
        position=$((start + length))
        written="$(file_size "${target}")" || return 1
    done
    LC_ALL=C tail -c +$((position + 1)) "${source}" >> "${target}" || return 1
    same_bytes <(LC_ALL=C tail -c +$((position + 1)) "${source}") \
        <(LC_ALL=C tail -c +$((written + 1)) "${target}")
}

# Whether 'mv --exchange' (GNU coreutils 9.5 and later) swaps two files in the folder of
# real file "$1", tried on two scratch files of the script's own there (never judged by a
# version: the file system has a say too), once per folder and run
EXCHANGE_FOLDER=""
EXCHANGE_WORKS=""
exchange_available() {
    local folder
    local one
    local two=""
    local count="${#TEMP_FILES[@]}"
    folder="$(dirname -- "$1")"
    if [ "${folder}" != "${EXCHANGE_FOLDER}" ]; then
        EXCHANGE_FOLDER="${folder}"
        EXCHANGE_WORKS="no"
        if one="$(mktemp "$(temp_prefix "$1")probe.XXXXXX" 2>/dev/null)"; then
            TEMP_FILES+=("${one}")
            if two="$(mktemp "$(temp_prefix "$1")probe.XXXXXX" 2>/dev/null)"; then
                TEMP_FILES+=("${two}")
                if printf 'one' > "${one}" && printf 'two' > "${two}" &&
                        mv --exchange --no-target-directory -- "${one}" "${two}" \
                            > /dev/null 2>&1 &&
                        [ "$(cat -- "${one}")" = "two" ] && [ "$(cat -- "${two}")" = "one" ]; then
                    EXCHANGE_WORKS="yes"
                fi
            fi
            rm -f -- "${one}" ${two:+"${two}"}
            TEMP_FILES=("${TEMP_FILES[@]:0:${count}}")
        fi
    fi
    [ "${EXCHANGE_WORKS}" = "yes" ]
}

# Links each other listed name of file "$1" (real file "$2"), the hard links "${@:3}", to
# the new file in turn, through a temporary name beside it and a rename
relink_extras() {
    local file="$1"
    local real="$2"
    local extra
    local relink
    for extra in "${@:3}"; do
        if ! { relink="$(mktemp "$(temp_prefix "${extra}")XXXXXX" 2>/dev/null)" &&
                TEMP_FILES+=("${relink}") && rm -f -- "${relink}" &&
                ln -- "${real}" "${relink}" 2>/dev/null &&
                mv -f -- "${relink}" "${extra}" 2>/dev/null; }; then
            echo "Could not give '${extra}' the new text too (it is a hard link to '${file}'): it still holds the old text"
            RELINK_FAILED+=("${extra}")
        fi
    done
}

# Another program wrote file "$1" (real file "$2") at the moment the new content was
# put in its place, so its version is only in the file now reachable by name "$3".
# That name is kept (renamed to one the next run does not clear) and given to the user.
keep_changed_file() {
    local file="$1"
    local real="$2"
    local watch="$3"
    local kept
    local name
    local others=()
    local prefix
    local note=""
    for name in "${TEMP_FILES[@]}"; do
        [ "${name}" = "${watch}" ] || others+=("${name}")
    done
    TEMP_FILES=("${others[@]}")
    prefix="$(temp_prefix "${real}")"
    if kept="$(mktemp "${prefix%."${TEMP_TAG}".}.${KEPT_TAG}.XXXXXX" 2>/dev/null)" &&
            mv -f -- "${watch}" "${kept}" 2>/dev/null; then
        watch="${kept}"
    else
        [ -n "${kept}" ] && rm -f -- "${kept}"
        note=" (move it elsewhere: the next run removes files named like it)"
    fi
    echo "Another program changed '${file}' while the script was replacing it: the file now"
    echo "has the Toshy PATH block but not that change. The file as the other program left it"
    echo "is kept as '${watch}'${note}; compare the two and keep what is needed."
}

# Appends the block of kind "$3" to file "$1" (real file "$2") in place, as one write of
# the whole text (the separating newline and the block) by dd to a descriptor opened for
# append. Nothing is replaced: owner, group, mode, ACLs, extended attributes, hard links and
# open descriptors stay as they are. The write counts only when the file then is its old
# bytes, unchanged (cksum before and after), followed by exactly the text. A write cut
# short (a full disk, a size limit) leaves part of the text: when the old bytes are
# unchanged and what follows them is a strict start of the text, the file is cut back to
# its old size (dd, which truncates at 'seek' on GNU, busybox and BSD) and checked to be its
# old bytes again. Anything else after it (another program wrote to the file at the same
# moment) is never cut back: the file is named for a look (status 3). One moment is open:
# after a write cut short, a program that appends to the file between the check of what
# follows the old bytes and the cut-back loses what it wrote in that moment.
# Returns 0 (added), 1 (not added, file as it was), 3 (needs a look, said why).
append_block() {
    local file="$1"
    local real="$2"
    local kind="$3"
    local text
    local old_size
    local old_sum
    local new_size
    local error_text
    local written
    local lines
    text=$'\n'"$(block_of_kind "${kind}")"$'\n'
    if [ -d "${real}" ]; then
        echo "Could not write '${file}': Is a directory$(describe_unwritable "${file}")"
        return 1
    fi
    if [ ! -w "${real}" ]; then
        if [ -O "${real}" ]; then
            echo "Could not write '${file}': it is read-only; left as it was"
        else
            echo "Could not write '${file}': it is owned by another user and not writable by you; left as it was"
        fi
        return 1
    fi
    if ! old_size="$(file_size "${real}")" || ! old_sum="$(LC_ALL=C cksum < "${real}")"; then
        echo "Could not read '${file}'; left as it was"
        return 1
    fi
    # One write: dd reads the whole text as one block (a here-string, which bash puts in a
    # file or a pipe before dd starts, so one read gets all of it) and writes it as one
    # block (POSIX: with 'bs=' each block read is written as one block) to its standard
    # output, which the shell opened for append. The builtin printf and echo were seen
    # splitting such a write in two. The here-string's own newline ends the text.
    error_text="$( { dd bs="${#text}" count=1 2>&1 >> "${real}" <<< "${text%$'\n'}" ||
                        echo "dd: failed"; } 2>&1 )"
    case "${error_text}" in
        *"dd: failed"*) ;;
        *) error_text="" ;;
    esac
    new_size="$(file_size "${real}")"
    written=$((new_size - old_size))
    if [ "$(LC_ALL=C head -c "${old_size}" "${real}" | LC_ALL=C cksum)" != "${old_sum}" ]; then
        FILE_LOOK_REASON="another program changed it while the block was being added"
        echo "Another program changed '${file}' while the Toshy PATH block was being added: check that the file holds what it should."
        return 3
    fi
    if [ -z "${error_text}" ] && [ "${written}" = "${#text}" ] &&
            same_bytes <(LC_ALL=C tail -c +$((old_size + 1)) "${real}") <(printf '%s' "${text}"); then
        return 0
    fi
    if [ "${written}" -ge 0 ] && [ "${written}" -lt "${#text}" ] &&
            same_bytes <(LC_ALL=C tail -c +$((old_size + 1)) "${real}") <(printf '%s' "${text:0:${written}}"); then
        if [ "${written}" -gt 0 ]; then
            dd if=/dev/null of="${real}" bs=1 seek="${old_size}" count=0 2>/dev/null
            if [ "$(file_size "${real}")" != "${old_size}" ] ||
                    [ "$(LC_ALL=C cksum < "${real}")" != "${old_sum}" ]; then
                lines="$(LC_ALL=C head -c "${old_size}" "${real}" | LC_ALL=C wc -l)"
                FILE_LOOK_REASON="a cut-off Toshy PATH block is at its end"
                echo "Could not write '${file}': $(error_reason "${error_text:-the write was cut short}"), and the part written could not be removed: delete everything after its first ${old_size} bytes (from line $((lines + 1)), the empty line before the cut-off block, to the end)."
                return 3
            fi
        fi
        echo "Could not write '${file}': $(error_reason "${error_text:-the write was cut short}"); left as it was"
        return 1
    fi
    FILE_LOOK_REASON="another program wrote to it while the block was being added"
    echo "Another program wrote to '${file}' while the Toshy PATH block was being added: check that the file holds what it should, and the block once."
    return 3
}

# Removes the cut-off block of ours that runs from byte "$3" (line "$4") to the end of file
# "$1" (real file "$2"), left by an append that was cut short: only when the bytes before
# it are unchanged and what follows them is still exactly the cut-off text checked
remove_cut_off_block() {
    local file="$1"
    local real="$2"
    local offset="$3"
    local line="$4"
    local size
    local head_sum
    local tail_sum
    size="$(file_size "${real}")" || return 1
    head_sum="$(LC_ALL=C head -c "${offset}" "${real}" | LC_ALL=C cksum)" || return 1
    tail_sum="$(LC_ALL=C tail -c +$((offset + 1)) "${real}" | LC_ALL=C cksum)" || return 1
    # The state was read from the file as it is now; it must not have changed since
    [ "$(classify_file "${real}" "$(file_kind "${file}")" 2>/dev/null)" = "cutoff ${offset} ${line}" ] || return 1
    [ "$(file_size "${real}")" = "${size}" ] || return 1
    [ "$(LC_ALL=C tail -c +$((offset + 1)) "${real}" | LC_ALL=C cksum)" = "${tail_sum}" ] || return 1
    dd if=/dev/null of="${real}" bs=1 seek="${offset}" count=0 2>/dev/null
    [ "$(file_size "${real}")" = "${offset}" ] &&
        [ "$(LC_ALL=C cksum < "${real}")" = "${head_sum}" ]
}

# Creates missing file "$1" (real file "$2") empty, by an exclusive create (noclobber: it
# fails if a file appeared there meanwhile), and appends the block of kind "$3" to it
create_by_append() {
    local error_text
    if ! error_text="$( { set -o noclobber; : > "$2"; } 2>&1 )"; then
        if [ -e "$2" ]; then
            echo "Could not write '$1': it was created by something else while the script was working; left as it was"
        else
            echo "Could not write '$1': $(error_reason "${error_text}")$(describe_unwritable "$1")"
        fi
        return 1
    fi
    append_block "$1" "$2" "$3"
}

# Replaces the old blocks of file "$1" (state "$2": 'old RANGES') with the current one, or
# creates missing file "$1" (state 'missing'), without writing into the file: the whole new
# content is made in a temporary file beside the real file (through any links), checked,
# flushed and exchanged with it (or renamed over it), so the file holds either its old or
# its new content at every moment. Prints the reason and returns 1 when that is not possible
# or fails; the file is then left as it was. Returns 2 when the block was written but
# another program's change was caught in the old file (named by then).
write_block() {
    local file="$1"
    local state="$2"
    local kind="$3"
    local real="$4"
    local extras=("${@:5}")
    local extra
    local old_ranges=()
    local folder
    local block
    local snapshot=""
    local new_text
    local error_text
    local links
    local size
    local new_size
    local watch=""
    block="$(block_of_kind "${kind}")"
    if [ -z "${real}" ]; then
        echo "Could not write '${file}': its links could not be followed; left as it was"
        return 1
    fi
    folder="$(dirname -- "${real}")"
    if [ -d "${real}" ]; then
        echo "Could not write '${file}': Is a directory$(describe_unwritable "${file}")"
        return 1
    fi
    if [ ! -d "${folder}" ]; then
        echo "Could not write '${file}': No such file or directory$(describe_unwritable "${file}")"
        return 1
    fi
    if [ -e "${real}" ]; then
        if [ ! -O "${real}" ]; then
            echo "Could not write '${file}': it is owned by another user (a new file would change its owner); left as it was"
            return 1
        fi
        # shellcheck disable=SC2012  # only the link count is used, never the name
        links="$(LC_ALL=C ls -ln -- "${real}" | awk '{ print $2 }')"
        # Hard links among the listed names are given the new file too; any other name
        # would be split from it
        if [ "${links}" != "$((1 + ${#extras[@]}))" ]; then
            echo "Could not write '${file}': it has ${links} hard links (a new file would split it from its other names); left as it was"
            return 1
        fi
        if [ ! -w "${real}" ]; then
            echo "Could not write '${file}': it is read-only; left as it was"
            return 1
        fi
    fi
    for extra in "${real}" "${extras[@]}"; do
        folder="$(dirname -- "${extra}")"
        if [ ! -w "${folder}" ]; then
            echo "Could not write '${file}': the folder '${folder}' is not writable, which replacing the file needs; left as it was"
            return 1
        fi
    done
    folder="$(dirname -- "${real}")"
    # Tried before any file of this run exists here, so a stopped run leaves no more of them
    [ -e "${real}" ] && exchange_available "${real}"
    if ! new_text="$(mktemp "$(temp_prefix "${real}")XXXXXX" 2>&1)"; then
        echo "Could not write '${file}': $(error_reason "${new_text}"); left as it was"
        return 1
    fi
    TEMP_FILES+=("${new_text}")
    if [ -e "${real}" ]; then
        if ! snapshot="$(mktemp "$(temp_prefix "${real}")XXXXXX" 2>&1)"; then
            echo "Could not write '${file}': $(error_reason "${snapshot}"); left as it was"
            remove_temp_files
            return 1
        fi
        TEMP_FILES+=("${snapshot}")
        # The copy of the file as read, and a copy carrying its mode, owner and group
        if ! error_text="$( { cp -p -- "${real}" "${snapshot}" && cp -p -- "${real}" "${new_text}"; } 2>&1 )"; then
            echo "Could not write '${file}': $(error_reason "${error_text}"); left as it was"
            remove_temp_files
            return 1
        fi
        if [ "$(file_attributes "${new_text}")" != "$(file_attributes "${real}")" ]; then
            # shellcheck disable=SC2012  # only the group field is used, never the name
            if [ "$(file_attributes "${new_text}" | awk '{ print $3 }')" != "$(file_attributes "${real}" | awk '{ print $3 }')" ]; then
                echo "Could not update the Toshy PATH block in '${file}': a new file could not be given its group, '$(LC_ALL=C ls -l -- "${real}" | awk '{ print $4 }')' (you are not in it); left as it was"
            else
                echo "Could not write '${file}': a new file could not be given its mode, owner and group; left as it was"
            fi
            remove_temp_files
            return 1
        fi
        # The state of the copy decides (the file may have changed since it was checked)
        state="$(classify_file "${snapshot}" "${kind}" 2>/dev/null)"
    else
        chmod "$(printf '%o' $(( 0666 & ~8#$(umask) )))" "${new_text}"
    fi
    size=0
    case "${state}" in
        old\ *)
            # Each old block costs a few dozen milliseconds: say so when there are many
            read -r -a old_ranges <<< "${state#old }"
            if [ "${#old_ranges[@]}" -gt 50 ]; then
                echo "Replacing ${#old_ranges[@]} old Toshy PATH blocks in '${file}'..." >&2
            fi
            if ! error_text="$(splice_old_blocks "${snapshot}" "${new_text}" "${kind}" "${state#old }" 2>&1)"; then
                echo "Could not update the Toshy PATH block in '${file}': ${error_text:-the new text did not check out}; left as it was"
                remove_temp_files
                return 1
            fi
            ;;
        missing)
            if ! error_text="$( { printf '\n%s\n' "${block}" > "${new_text}"; } 2>&1 )" ||
                    ! same_bytes "${new_text}" <(printf '\n%s\n' "${block}"); then
                echo "Could not write '${file}': $(error_reason "${error_text:-the new text did not check out}"); left as it was"
                remove_temp_files
                return 1
            fi
            ;;
        *)
            # The copy is no longer in a state this writes (the file changed meanwhile)
            echo "Could not write '${file}': it changed while the script was working on it; left as it was"
            remove_temp_files
            return 1
            ;;
    esac
    # The new text was checked byte by byte above (the user's bytes and the block), so it
    # needs no second pass of the block check, which takes long on big files with some awks
    new_size="$(file_size "${new_text}")"
    # A per-file flush: 'dd conv=fsync' with no input (GNU, busybox and BSD dd have it)
    dd if=/dev/null of="${new_text}" conv=notrunc,fsync 2>/dev/null
    if [ -n "${snapshot}" ]; then
        if exchange_available "${real}"; then
            if ! same_bytes "${snapshot}" "${real}"; then
                echo "Could not write '${file}': it changed while the script was working on it; left as it was"
                remove_temp_files
                return 1
            fi
            # An atomic exchange: the new text takes the real name, and whatever was at that
            # name at that instant (the file as checked, or another program's version, written
            # into it or renamed over it meanwhile) takes the temporary name, where it is
            # compared with the copy as read. A program that opened the file before and
            # writes to it after the exchange writes into the old file, now gone: that
            # write is not seen (the same holds after a rename on the other path).
            error_text="$(mv --exchange --no-target-directory -- "${new_text}" "${real}" 2>&1)" || {
                echo "Could not write '${file}': $(error_reason "${error_text}"); left as it was"
                remove_temp_files
                return 1
            }
            relink_extras "${file}" "${real}" "${extras[@]}"
            if ! same_bytes "${snapshot}" "${new_text}"; then
                keep_changed_file "${file}" "${real}" "${new_text}"
                remove_temp_files
                return 2
            fi
        else
            # Without an atomic exchange (busybox, BSD, coreutils before 9.5): a second name
            # for the file as it is now (a hard link) catches a write into it between the
            # check above and the rename, and the name is checked to still lead to that file
            # just before the rename. A program that saves by renaming its own file over the
            # name between that last test and the rename is not seen: that moment cannot be
            # closed without an exchange. Without hard links (ln fails) neither kind of change
            # is seen between the content check and the rename.
            watch=""
            if watch="$(mktemp "$(temp_prefix "${real}")XXXXXX" 2>/dev/null)"; then
                TEMP_FILES+=("${watch}")
                rm -f -- "${watch}"
                if ! ln -- "${real}" "${watch}" 2>/dev/null; then
                    # The name is not ours any more (ln does not replace a file)
                    unset 'TEMP_FILES[${#TEMP_FILES[@]}-1]'
                    watch=""
                fi
            else
                watch=""
            fi
            if ! same_bytes "${snapshot}" "${real}" ||
                    { [ -n "${watch}" ] && ! [ "${real}" -ef "${watch}" ]; }; then
                echo "Could not write '${file}': it changed while the script was working on it; left as it was"
                remove_temp_files
                return 1
            fi
            error_text="$(mv -f -- "${new_text}" "${real}" 2>&1)" || {
                echo "Could not write '${file}': $(error_reason "${error_text}"); left as it was"
                remove_temp_files
                return 1
            }
            relink_extras "${file}" "${real}" "${extras[@]}"
            if [ -n "${watch}" ] && ! same_bytes "${snapshot}" "${watch}"; then
                keep_changed_file "${file}" "${real}" "${watch}"
                remove_temp_files
                return 2
            fi
        fi
    else
        # A hard link to the new name fails if a file appeared there meanwhile. Where the
        # file system has no hard links, the file is created empty by an exclusive create
        # (noclobber: it too fails if a file appeared there) and the block appended to it.
        if ! error_text="$(ln -- "${new_text}" "${real}" 2>&1)"; then
            if [ -e "${real}" ]; then
                echo "Could not write '${file}': it was created by something else while the script was working; left as it was"
                remove_temp_files
                return 1
            fi
            remove_temp_files
            create_by_append "${file}" "${real}" "${kind}"
            return $?
        fi
    fi
    remove_temp_files
    if [ "$(file_size "${real}" 2>/dev/null)" != "${new_size}" ]; then
        echo "Could not confirm the Toshy PATH block in '${file}' after writing it"
        return 1
    fi
    return 0
}

# What a path that could not be written is, to go with the error the write gave
describe_unwritable() {
    local file="$1"
    local target
    if [ -d "${file}" ]; then
        printf ' (it is a folder)'
    elif [ -L "${file}" ] && [ ! -e "${file}" ]; then
        target="$(real_path "${file}")"
        if [ ! -d "$(dirname -- "${target}")" ]; then
            printf " (it is a link to '%s', whose folder does not exist)" "${target}"
        fi
    fi
}

# Gives file "$1" the current block of kind "$3", by its state "$2", or says why the file is
# left; "$4" is its real path and any further arguments the real paths of other listed
# names that are hard links to it
apply_block() {
    local file="$1"
    local state="$2"
    local kind="$3"
    local real="$4"
    local error_text
    local status
    local cut_offset
    local cut_line
    FILE_LOOK_REASON="another program changed it while it was replaced"
    case "${state}" in
        old\ *)
            if [ -n "${MISSING_TO_REPLACE}" ]; then
                echo "Could not update the Toshy PATH block in '${file}': replacing an old block needs ${MISSING_TO_REPLACE}, not installed; the old block was left as it is"
                FILES_OLD_LEFT=$((FILES_OLD_LEFT + 1))
                return 0
            fi
            write_block "${file}" "${state}" "${@:3}"
            case $? in
                0)  echo "Updated the Toshy PATH block in '${file}'"
                    FILES_UPDATED=$((FILES_UPDATED + 1)) ;;
                2)  echo "Updated the Toshy PATH block in '${file}', which needs a look (see above)"
                    FILES_UPDATED=$((FILES_UPDATED + 1))
                    FILES_TO_CHECK+=("${file}"); FILES_TO_CHECK_WHY+=("${FILE_LOOK_REASON}") ;;
                *)  echo "The old Toshy PATH block in '${file}' was left as it is"
                    FILES_OLD_LEFT=$((FILES_OLD_LEFT + 1))
                    if [ "${kind}" = "sh" ]; then
                        echo "It works in bash and zsh but not in dash; to replace it by hand, use this line:"
                        # shellcheck disable=SC2016
                        echo '    export PATH="$HOME/.local/bin:$PATH"'
                    fi ;;
            esac ;;
        special)
            echo "'${file}' is $(special_type "${file}"), not a regular file; leaving it"
            FILES_FAILED=$((FILES_FAILED + 1)) ;;
        nul)
            echo "'${file}' holds NUL bytes and Toshy PATH text, so it is not a text file the script can safely change; leaving it"
            FILES_FAILED=$((FILES_FAILED + 1)) ;;
        tools)
            if [ -n "${MISSING_TO_ADD}" ]; then
                echo "Could not write '${file}': ${MISSING_TO_ADD} not installed, which the script needs to check and change it; left as it was"
            else
                echo "Could not check the Toshy PATH text in '${file}': that needs ${MISSING_TO_REPLACE}, not installed; the file was left as it is (an old block in it stays as it is)"
            fi
            FILES_FAILED=$((FILES_FAILED + 1)) ;;
        unreadable)
            error_text="$( { : < "${file}"; } 2>&1 )"
            echo "Could not read '${file}': $(error_reason "${error_text:-the check with awk failed}"); leaving it"
            FILES_FAILED=$((FILES_FAILED + 1)) ;;
        *)
            if [ "${state}" = "missing" ] && [ -n "${MISSING_TO_ADD}" ]; then
                echo "Could not write '${file}': ${MISSING_TO_ADD} not installed, which the script needs to create it; left as it was"
                FILES_FAILED=$((FILES_FAILED + 1))
                return 0
            fi
            case "${state}" in
                cutoff\ *)
                    read -r cut_offset cut_line <<< "${state#cutoff }"
                    set -- "${cut_offset}" "${cut_line}"
                    if ! remove_cut_off_block "${file}" "${real}" "$1" "$2"; then
                        echo "Could not write '${file}': its end holds a Toshy PATH block cut off partway (from line $2), which changed while the script was removing it; left as it is"
                        FILES_FAILED=$((FILES_FAILED + 1))
                        return 0
                    fi
                    echo "Removed the Toshy PATH block cut off partway at the end of '${file}' (from line $2), left by a write that was cut short"
                    append_block "${file}" "${real}" "${kind}" ;;
                none)
                    append_block "${file}" "${real}" "${kind}" ;;
                missing)
                    # Without the tools a new file is made with, it is created empty and
                    # the block appended
                    if [ -n "${MISSING_TO_REPLACE}" ]; then
                        create_by_append "${file}" "${real}" "${kind}"
                    else
                        write_block "${file}" "${state}" "${@:3}"
                    fi ;;
                *)
                    write_block "${file}" "${state}" "${@:3}" ;;
            esac
            status=$?
            case ${status} in
                0)  echo "Added the Toshy PATH block to '${file}'"
                    FILES_ADDED=$((FILES_ADDED + 1)) ;;
                2)  echo "Added the Toshy PATH block to '${file}', which needs a look (see above)"
                    FILES_ADDED=$((FILES_ADDED + 1))
                    FILES_TO_CHECK+=("${file}"); FILES_TO_CHECK_WHY+=("${FILE_LOOK_REASON}") ;;
                3)  FILES_FAILED=$((FILES_FAILED + 1))
                    FILES_TO_CHECK+=("${file}"); FILES_TO_CHECK_WHY+=("${FILE_LOOK_REASON}") ;;
                *)  FILES_FAILED=$((FILES_FAILED + 1)) ;;
            esac ;;
    esac
}

# Whether a missing file "$1" is created. bash login shells read the first of
# .bash_profile, .bash_login and .profile that exists, so creating either of the first two
# would stop them reading .profile: those two are written only when they exist. Creating
# .profile, .bashrc or .zprofile changes no other file a shell reads.
created_when_missing() {
    case "${1##*/}" in
        .profile|.bashrc|.zprofile) return 0 ;;
        *) return 1 ;;
    esac
}

# Whether a startup file that the user's login shell reads has a Toshy block now, read back
# from the files. The shell is the one in $SHELL, which bash fills from the passwd entry when
# it is unset. bash reads .bashrc, and as a login shell only the first of .bash_profile,
# .bash_login and .profile that exists (also when it cannot open that one); a shell not
# listed here is taken to read .profile.
user_shell_has_block() {
    local file
    local files=("${HOME}/.profile")
    case "${SHELL##*/}" in
        bash)
            files=("${HOME}/.bashrc")
            for file in "${HOME}/.bash_profile" "${HOME}/.bash_login" "${HOME}/.profile"; do
                [ -e "${file}" ] && files+=("${file}") && break
            done ;;
        zsh)  files=("${HOME}/.zshrc" "${HOME}/.zprofile") ;;
        fish) files=("${HOME}/.config/fish/config.fish") ;;
    esac
    for file in "${files[@]}"; do
        case "$(block_state "${file}" 2>/dev/null)" in
            current|edited|old\ *) return 0 ;;
        esac
    done
    return 1
}

# When files were tried (a question declined tries none) and no file the user's shell reads
# has the block, the line to add by hand
# shellcheck disable=SC2016
show_manual_line_if_needed() {
    local file=".profile"
    local line='export PATH="$HOME/.local/bin:$PATH"'
    [ $((FILES_FAILED + FILES_ADDED + FILES_UPDATED)) -gt 0 ] || return 0
    user_shell_has_block && return 0
    case "${SHELL##*/}" in
        bash) file=".bashrc" ;;
        zsh)  file=".zshrc" ;;
        fish) file=".config/fish/config.fish"; line='set -gx PATH "$HOME/.local/bin" $PATH' ;;
    esac
    echo "No startup file that your shell ('${SHELL##*/}') reads has the Toshy PATH block."
    echo "To put ~/.local/bin on PATH, add this line to '~/${file}' (or to the settings of"
    echo "the program that manages that file), then open a new terminal:"
    echo "    ${line}"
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

# Listed names grouped by the real file they lead to: GROUP_REALS holds each group's real
# path (empty when its links could not be followed), GROUP_NAMES its listed names in list
# order and GROUP_PATHS its distinct real paths (more than one: hard links), one per line.
# Stale temporary files beside each real file are removed on the way.
GROUP_REALS=()
GROUP_NAMES=()
GROUP_PATHS=()
build_file_groups() {
    local file
    local real
    local group
    local index
    for file in "$@"; do
        remove_stale_temp_files "${file}"
        if real="$(real_path "${file}")"; then
            real="$(canonical_path "${real}")"
        else
            real=""
        fi
        group=""
        if [ -n "${real}" ]; then
            for index in "${!GROUP_REALS[@]}"; do
                if [ -n "${GROUP_REALS[index]}" ] && same_file "${GROUP_REALS[index]}" "${real}"; then
                    group="${index}"
                    break
                fi
            done
        fi
        if [ -z "${group}" ]; then
            GROUP_REALS+=("${real}")
            GROUP_NAMES+=("${file}")
            GROUP_PATHS+=("${real}")
        else
            GROUP_NAMES[group]+=$'\n'"${file}"
            case $'\n'"${GROUP_PATHS[group]}"$'\n' in
                *$'\n'"${real}"$'\n'*) ;;
                *) GROUP_PATHS[group]+=$'\n'"${real}" ;;
            esac
        fi
    done
}

# The first listed name of group "$1" (the one messages name)
group_first_name() {
    printf '%s' "${GROUP_NAMES[$1]%%$'\n'*}"
}

# The kind of block group "$1" takes: the kind of its names, or 'mixed' when a fish config
# and a POSIX shell file lead to the same file
group_kind() {
    local name
    local kind=""
    while IFS= read -r name; do
        if [ -n "${kind}" ] && [ "${kind}" != "$(file_kind "${name}")" ]; then
            echo "mixed"
            return 0
        fi
        kind="$(file_kind "${name}")"
    done <<< "${GROUP_NAMES[$1]}"
    echo "${kind}"
}

# The state of group "$1" (as block_state gives it, read as the group's kind), 'mixed', or
# 'skip' for a missing file that is not created. A missing real file is created only when
# every listed name that leads to it is one created_when_missing creates: a link named
# .bash_profile to a missing file is never created through, so bash keeps reading .profile.
group_state() {
    local group="$1"
    local real="${GROUP_REALS[group]}"
    local kind
    local name
    kind="$(group_kind "${group}")"
    if [ "${kind}" = "mixed" ]; then
        echo "mixed"
        return 0
    fi
    if [ -z "${real}" ]; then
        echo "none"
        return 0
    fi
    if [ ! -e "${real}" ]; then
        while IFS= read -r name; do
            if ! created_when_missing "${name}"; then
                echo "skip"
                return 0
            fi
        done <<< "${GROUP_NAMES[group]}"
        echo "missing"
        return 0
    fi
    block_state "${real}" "${kind}"
}

# Says, for each listed name of group "$1" after the first, that it is the same file
report_same_file_names() {
    local group="$1"
    local first
    local name
    local failed
    first="$(group_first_name "${group}")"
    while IFS= read -r name; do
        [ "${name}" = "${first}" ] && continue
        for failed in "${RELINK_FAILED[@]}"; do
            [ "${failed}" = "$(canonical_path "$(real_path "${name}")")" ] && continue 2
        done
        echo "'${name}' is the same file as '${first}'"
        FILES_PRESENT=$((FILES_PRESENT + 1))
    done <<< "${GROUP_NAMES[group]}"
}

# Gives group "$1" (state "$2") the block, written once to its real file, and reports its
# other names
apply_group() {
    local group="$1"
    local state="$2"
    local extras=()
    local path
    local before=$((FILES_ADDED + FILES_UPDATED))
    local names=""
    if [ "${state}" = "mixed" ]; then
        while IFS= read -r path; do
            names="${names:+${names} and }'${path}'"
        done <<< "${GROUP_NAMES[group]}"
        echo "${names} lead to one file, '${GROUP_REALS[group]}', which cannot hold both a fish block and a POSIX shell block; leaving it"
        FILES_FAILED=$((FILES_FAILED + 1))
        return 0
    fi
    while IFS= read -r path; do
        [ "${path}" = "${GROUP_REALS[group]}" ] || extras+=("${path}")
    done <<< "${GROUP_PATHS[group]}"
    apply_block "$(group_first_name "${group}")" "${state}" "$(group_kind "${group}")" \
        "${GROUP_REALS[group]}" "${extras[@]}"
    if [ $((FILES_ADDED + FILES_UPDATED)) -gt "${before}" ]; then
        report_same_file_names "${group}"
    fi
}

# Main PATH setup logic
setup_path() {
    # With ~/.local/bin already on PATH no block is added anywhere, but blocks of earlier
    # versions are still replaced by the current one (main's '[[' block fails in dash)
    local path_good=""
    if [ "${PATH_STATE}" = "good" ]; then
        path_good="yes"
    elif is_local_bin_in_current_path; then
        echo "${HOME}/.local/bin is already in PATH"
        path_good="yes"
    fi

    # Define all relevant shell files to check
    local shell_files=(
        "${HOME}/.profile"
        "${HOME}/.bash_profile"
        "${HOME}/.bash_login"
        "${HOME}/.bashrc"
        "${HOME}/.zshrc"
        "${HOME}/.zprofile"
        "${HOME}/.config/fish/config.fish"
    )

    # Without the tools every write needs, each file is named with them and left
    if [ -n "${MISSING_TO_ADD}" ]; then
        local name
        for name in "${shell_files[@]}"; do
            if [ -e "${name}" ] || { [ -z "${path_good}" ] && created_when_missing "${name}"; }; then
                echo "Could not write '${name}': ${MISSING_TO_ADD} not installed, which the script needs to check and change it; left as it was"
                FILES_FAILED=$((FILES_FAILED + 1))
            fi
        done
        [ -z "${path_good}" ] && show_manual_line_if_needed
        PATH_CONFIRMED_GOOD="yes"
        return 0
    fi

    # The script works on real files, not names: each listed name is followed through its
    # links, and names that lead to one file (a symbolic link, or a hard link, between two
    # of them) make one group, which is checked and written once and reported once
    build_file_groups "${shell_files[@]}"

    # Groups that need the block (none yet, or an old one), with their state
    local groups_needing_path=()
    local group_states=()
    local group
    local state
    for group in "${!GROUP_REALS[@]}"; do
        state="$(group_state "${group}")"
        if [ -n "${path_good}" ]; then
            case "${state}" in
                old\ *|tools) apply_group "${group}" "${state}" ;;
            esac
            continue
        fi
        case "${state}" in
            skip) continue ;;
            # A file that already has the block is not named, nor are its other names
            current) FILES_PRESENT=$((FILES_PRESENT + 1)) ;;
            edited)
                echo "The Toshy block in '$(group_first_name "${group}")' was changed by hand; leaving it"
                FILES_PRESENT=$((FILES_PRESENT + 1)) ;;
            *) groups_needing_path+=("${group}"); group_states+=("${state}") ;;
        esac
    done

    if [ -n "${path_good}" ]; then
        PATH_CONFIRMED_GOOD="yes"
        return 0
    fi

    # If no files need modification, we're done
    if [ ${#groups_needing_path[@]} -eq 0 ]; then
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
            local index
            for index in "${!groups_needing_path[@]}"; do
                apply_group "${groups_needing_path[index]}" "${group_states[index]}"
            done
            if [ $((FILES_ADDED + FILES_UPDATED)) -gt 0 ] && user_shell_has_block; then
                echo "Restart your terminal or source your shell RC file to refresh commands"
            fi
            show_manual_line_if_needed
            # Every file was dealt with here (failures were named), so the second section,
            # which would ask about and name the profile files again, does not run
            PATH_CONFIRMED_GOOD="yes"
            ;;
    esac
}

# Run the setup
setup_path



####################################################################################################
####################################################################################################
####################################################################################################
####################################################################################################

# Second section: when the question above was declined, ask about each profile file

PROFILE="${HOME}/.profile"
BASH_PROFILE="${HOME}/.bash_profile"

[ "${PATH_STATE}" = "good" ] || [ "${PATH_CONFIRMED_GOOD}" = "yes" ] && finish

# The same grouping by real file as above, for the two profile files
GROUP_REALS=()
GROUP_NAMES=()
GROUP_PATHS=()
build_file_groups "${PROFILE}" "${BASH_PROFILE}"
for profile_group in "${!GROUP_REALS[@]}"; do
    profile_file="$(group_first_name "${profile_group}")"
    profile_state="$(group_state "${profile_group}")"
    case "${profile_state}" in
        current|edited|skip) continue ;;
    esac
    if [ "${PATH_STATE}" = "fix" ]; then
        response="y"
    else
        read -r -p "Add ~/.local/bin to PATH in ~/$(basename -- "${profile_file}")? [Y/n] " response
    fi
    case $response in
        [Nn]* )
            echo "Skipped modifying ~/$(basename -- "${profile_file}")"
            ;;
        * )
            apply_group "${profile_group}" "${profile_state}"
            ;;
    esac
done
show_manual_line_if_needed

finish
