#!/usr/bin/env bash


# Reinstall Toshy from the tracked GitHub branch.
#
# Normal distros: launches the bootstrap reinstaller (downloads a fresh
# tree and runs the full installer).
#
# Nix on a distro other than NixOS ('setup_toshy.py nix-install'): when the
# Home Manager runtime link exists, stops before the bootstrap and prints
# the update steps for that route, as one block of commands joined with
# '&&' ('setup_toshy.py install' refuses there too, so this stop comes
# before any download or question).
#
# NixOS: performs the equivalent "refresh" for a flake-managed install:
# advances the pinned toshy flake input to the current branch tip, rebuilds
# the system (which rebuilds the runtime and moves the runtime link), then
# reinstalls the user files from a source tree matching the exact locked
# revision, preserving the runtime/user-files coupling.
#
# One question chooses between the standard way (the main branch, no install
# options) and the custom one (all the questions of the bootstrap, as in a
# first install). '--standard' and '--custom' choose without it.

# shellcheck disable=SC2034
SCRIPT_VERSION='20261226'

# Prints "new" when 'nix --version' (given as the argument) is the reference
# Nix, in the plain form 'nix (Nix) X.Y.Z', at 2.19 or later, where
# 'nix flake update <input>' exists; "old" for that form below 2.19, which
# knows only 'nix flake lock --update-input'; "unknown" for anything else (a
# pre-release suffix, another implementation, output that does not parse).
nix_version_kind() {
    local version_text="$1"
    local version_re='^nix \(Nix\) ([0-9]{1,6})\.([0-9]{1,6})\.[0-9]{1,6}$'
    if [[ "$version_text" == *$'\n'* ]] || ! [[ "$version_text" =~ $version_re ]]; then
        echo unknown
        return
    fi
    local version_major="${BASH_REMATCH[1]}"
    local version_minor="${BASH_REMATCH[2]}"
    if (( 10#$version_major > 2 || (10#$version_major == 2 && 10#$version_minor >= 19) )); then
        echo new
    else
        echo old
    fi
}

# Succeeds unless the version (given as the argument) is "new" by
# nix_version_kind(), where the older spelling only repeats a real failure.
old_lock_spelling_may_help() {
    [[ "$(nix_version_kind "$1")" != new ]]
}

# Prints the command that updates the 'toshy' input of the flake in the folder
# given second, in the spelling of the Nix whose version text is given first,
# indented by the third argument; both spellings when the version is unknown.
print_flake_update_cmds() {
    local version_text="$1" flake_dir="$2" indent="$3"
    local new_cmd="nix flake update toshy --refresh --flake ${flake_dir}"
    local old_cmd="nix flake lock --update-input toshy --refresh ${flake_dir}"
    case "$(nix_version_kind "$version_text")" in
        new)    echo "${indent}${new_cmd}" ;;
        old)    echo "${indent}${old_cmd}" ;;
        *)      echo "${indent}${new_cmd}"
                echo "${indent}(Nix before 2.19: ${old_cmd})" ;;
    esac
}

# The path of the file in a runtime that names the Toshy revision it was built from
# ('sourceRevisionFile' in nix/toshy-runtime.nix).
runtime_rev_relpath='share/toshy/source-revision'

# Prints the state of the revision file of the runtime given as the argument, read by
# that runtime's python: a regular file only (anything else is never opened, so a FIFO
# cannot block), at most 101 bytes (a bound on memory and time only: anything longer
# than a hash and its line end is "malformed" whether read in full or not); one word
# and, for "rev" and "unreadable", a detail: "absent", "unreadable <reason>",
# "rev <hash>" (a full lowercase commit hash, the whole file, with an optional LF, CRLF
# or CR), "unknown", or "malformed". A python that gives no answer is "unreadable".
read_runtime_rev_state() {
    local runtime_dir="$1" rev_state
    rev_state="$("${runtime_dir}/bin/python" -I -c '
import os, re, stat, sys
rev_path = sys.argv[1]
if not os.path.lexists(rev_path):
    print("absent"); sys.exit()
try:
    rev_stat = os.stat(rev_path)
except OSError as stat_err:
    print("unreadable", stat_err.strerror); sys.exit()
if not stat.S_ISREG(rev_stat.st_mode):
    print("unreadable", "not a regular file"); sys.exit()
try:
    with open(rev_path, "rb") as rev_file:
        rev_bytes = rev_file.read(101)
except OSError as read_err:
    print("unreadable", read_err.strerror); sys.exit()
rev_match = re.fullmatch(rb"([0-9a-f]{40}|[0-9a-f]{64})(\r\n|\r|\n)?", rev_bytes)
if rev_match:
    print("rev", rev_match.group(1).decode("ascii"))
elif re.fullmatch(rb"unknown(\r\n|\r|\n)?", rev_bytes):
    print("unknown")
else:
    print("malformed")
' "${runtime_dir}/${runtime_rev_relpath}" 2>/dev/null)"
    if [[ -z "$rev_state" ]]; then
        rev_state='unreadable the runtime python gave no answer'
    fi
    printf '%s\n' "$rev_state"
}

# The same folders as in 'toshy-runtime-env.sh', which this script does not load: that file looks
# for Toshy's Python, and a reinstall has to work without one ('tests/test_toshy_folders.py'
# compares the two)
TOSHY_CONFIG_FOLDER="$HOME/.config/toshy"
TOSHY_PROGRAM_FOLDER="$TOSHY_CONFIG_FOLDER/app"

# An install replaces Toshy's folder, and a terminal that was in it is then in a deleted folder,
# where every program started below would complain. (Bash itself has done so before this line.)
if ! pwd -P >/dev/null 2>&1; then
    echo "The folder this terminal was in has been deleted or replaced. This does no harm here."
    echo "(To end such messages in this terminal, use 'cd'.)"
    echo
    cd "$HOME" 2>/dev/null || cd /
fi

show_usage() {
    echo "Usage: toshy-reinstall [--standard | --custom]"
    echo
    echo "Downloads Toshy from GitHub and runs the full installer again. The config"
    echo "folder is backed up, and the marked customizations in the config file are"
    echo "kept. Without an option it asks you to type 'standard' or 'custom'."
    echo
    echo "  --standard   The main branch, no install options, as an admin user"
    echo "  --custom     Choose the branch and install options"
    echo "  -h, --help   Show this help"
    echo
    echo "The password prompt and the installer's own questions always stay. On NixOS"
    echo "the branch comes from the system flake, and '--custom' does not apply."
    echo
}

# Prints an error (the first argument) and what to do about it (the others, one per line).
refuse() {
    echo "ERROR: $1"
    shift
    printf '%s\n' "$@"
    echo "Nothing was changed."
    echo
    exit 1
}

# Succeeds when the install has the keymapper in a working venv but not the 'dbus' module: it
# was made with '--no-dbus-python'. Without the keymapper nothing follows from a missing 'dbus'
# (an install that did not finish, or a venv whose Python moved to a new version), and a
# Python that does not start, or not in time, is no reason either: a reinstall repairs those.
# It gets one second, and once more four with a line that says so.
installed_without_dbus() {
    local venv_python="$TOSHY_CONFIG_FOLDER/.venv/bin/python" seconds check_status
    for seconds in 1 4; do
        if (( seconds > 1 )); then
            echo "Waiting up to ${seconds} seconds for '${venv_python}' to name its packages..."
        fi
        timeout -k 1 "$seconds" "$venv_python" -I -c '
import sys
from importlib.util import find_spec
sys.exit(3 if find_spec("xwaykeyz") and not find_spec("dbus") else 0)
' </dev/null &>/dev/null
        check_status=$?
        # 124: out of time; 137: also had to be killed
        (( check_status == 124 || check_status == 137 )) || break
    done
    (( check_status == 3 ))
}

refuse_without_terminal() {
    if [[ ! -t 0 ]]; then
        refuse "The input is not a terminal (it is a pipe or a file)." \
            "The password prompt and the installer's questions need one. Run" \
            "'toshy-reinstall' directly in a terminal."
    fi
}

# For the standard way: stop, before anything else happens, where the usual answers to the
# questions of the bootstrap do not fit.
refuse_unless_repeatable() {
    local config_dir="$TOSHY_CONFIG_FOLDER"
    if [[ -L "$config_dir" ]]; then
        refuse "'${config_dir}' is a symbolic link." \
            "The installer replaces this folder and cannot do that through a link. Put a" \
            "real folder in its place (a copy of the folder it leads to keeps your" \
            "settings), then run 'toshy-reinstall' again."
    elif [[ ! -f "$config_dir/toshy_config.py" && ! -L "$config_dir/toshy_config.py" ]]; then
        # A link counts even when its target is gone: the installer handles that case.
        refuse "'${config_dir}' has no 'toshy_config.py'." \
            "There are no customizations to carry over. Put your config file back (any backups" \
            "are in '$HOME/.config/toshy_config_backups'), or run" \
            "'toshy-reinstall --custom' to install without them."
    elif [[ "$os_release_id $os_release_major" != 'centos 7' ]] && installed_without_dbus; then
        # On CentOS 7 the installer leaves the package out by itself.
        refuse "This Toshy was installed with '--no-dbus-python'." \
            "Without that option the installer would try to build the package again, and" \
            "could fail after the current install is gone. Run 'toshy-reinstall --custom'" \
            "and enter '--no-dbus-python' where it asks for options (or none, to try it)."
    fi
}

echo        # blank line to separate from command

# 'ask' (which way), 'standard' or 'custom'
reinstall_mode='ask'
for script_arg in "$@"; do
    case "$script_arg" in
        --standard|--custom)
            if [[ "$reinstall_mode" != 'ask' && "$reinstall_mode" != "${script_arg#--}" ]]; then
                echo "ERROR: '--standard' and '--custom' cannot be used together." >&2
                echo >&2
                show_usage >&2
                exit 2
            fi
            reinstall_mode="${script_arg#--}" ;;
        -h|--help)
            show_usage
            exit 0 ;;
        *)
            echo "ERROR: Unknown argument: '${script_arg}'" >&2
            echo >&2
            show_usage >&2
            exit 2 ;;
    esac
done

os_release_id=''
os_release_major=''
if [[ -r /etc/os-release ]]; then
    os_release_id="$(. /etc/os-release && echo "${ID:-} ${VERSION_ID:-}")"
    os_release_major="${os_release_id#* }"
    os_release_major="${os_release_major%%.*}"
    os_release_id="${os_release_id%% *}"
fi

# The places of the Home Manager runtime link, in the order of
# runtime_link_places() in setup_toshy.py and toshy-runtime-env.sh:
# '$XDG_STATE_HOME/toshy/runtime' when XDG_STATE_HOME is an absolute path
# other than '~/.local/state', then '~/.local/state/toshy/runtime'. The
# first place where anything exists (even a dangling link) is the link.
runtime_link_places=()
if [[ "${XDG_STATE_HOME:-}" == /* ]]; then
    state_home="${XDG_STATE_HOME}"
    # Drop trailing slashes as Python's rstrip('/') does, in time linear in the length
    # (removing one slash per pass is quadratic). The regex runs under LC_ALL=C, where
    # '.' and '[^/]' match every byte, also bytes that are not valid UTF-8.
    saved_lc_all="${LC_ALL-}"
    lc_all_set="${LC_ALL+set}"
    LC_ALL=C
    if [[ "$state_home" =~ ^(.*[^/])/+$ ]]; then
        state_home="${BASH_REMATCH[1]}"
    elif [[ "$state_home" =~ ^/+$ ]]; then
        state_home=''
    fi
    if [[ -n "${lc_all_set}" ]]; then
        LC_ALL="${saved_lc_all}"
    else
        unset LC_ALL
    fi
    if [[ "${state_home}/toshy/runtime" != "$HOME/.local/state/toshy/runtime" ]]; then
        runtime_link_places+=("${state_home}/toshy/runtime")
    fi
fi
runtime_link_places+=("$HOME/.local/state/toshy/runtime")

runtime_link=''
runtime_kind=''
for link_place in "${runtime_link_places[@]}"; do
    if [[ -L "$link_place" || -e "$link_place" ]]; then
        runtime_link="$link_place"
        # What is there, for messages: only a symbolic link is called a link.
        if [[ -L "$link_place" ]]; then
            runtime_kind='link'
        elif [[ -d "$link_place" ]]; then
            runtime_kind='folder'
        else
            runtime_kind='file'
        fi
        break
    fi
done

# ---------------------------------------------------------------------------
# Nix route on a distro other than NixOS: stop before the bootstrap.
# The selector is the Home Manager runtime link alone, present in any form
# (even dangling), as in toshy-runtime-env.sh and runtime_link_state() in
# setup_toshy.py. TOSHY_RUNTIME_DIR is not read: the launchers and
# 'source toshy-venv' export it, so it says nothing about the route.
# ---------------------------------------------------------------------------
if [[ "$os_release_id" != "nixos" ]] && [[ -n "$runtime_link" ]]; then
    # A link with a usable python is the normal state of this route, and the steps below are
    # its update; anything else at the place (a folder, a file, a link without a usable
    # python) is reported as an error.
    if [[ "$runtime_kind" == link && -x "${runtime_link}/bin/python" ]]; then
        echo "Found a Toshy runtime link at '${runtime_link}'"
        echo "pointing to '$(readlink "$runtime_link")'."
        echo "Toshy runs here on the Nix runtime from Home Manager. On this route an update"
        echo "goes through Home Manager and a Toshy folder, so 'toshy-reinstall' does not"
        echo "run the bootstrap or the 'install' command. Nothing was changed."
    else
        if [[ "$runtime_kind" == link ]]; then
            echo "ERROR: Found a Toshy runtime link at '${runtime_link}'"
            echo "pointing to '$(readlink "$runtime_link")'."
        else
            echo "ERROR: Found a Toshy runtime ${runtime_kind} at '${runtime_link}'."
        fi
        if [[ ! -x "${runtime_link}/bin/python" ]]; then
            echo "There is no executable '${runtime_link}/bin/python'."
        fi
        echo "While it is there, 'toshy-reinstall' does not run the bootstrap or"
        echo "the 'install' command. Nothing was changed."
    fi
    echo

    # The Toshy folder of the steps, as the user types it: the first of '~/toshy' (where the
    # SteamOS route of nix/README.md clones it), '~/toshy-checkout', '~/toshy-checkout-2' and
    # so on that is a git checkout of Toshy (fetched) or has nothing there (cloned into).
    # A folder counts as a checkout of Toshy when it has a '.git' and a 'setup_toshy.py'.
    toshy_folder_name=''
    toshy_folder_word=''
    toshy_folder_action=''
    for folder_name in toshy toshy-checkout toshy-checkout-{2..20}; do
        folder_path="${HOME}/${folder_name}"
        if [[ -d "$folder_path" && -e "${folder_path}/.git" && -f "${folder_path}/setup_toshy.py" ]]; then
            toshy_folder_action='fetch'
        elif [[ ! -e "$folder_path" && ! -L "$folder_path" ]]; then
            toshy_folder_action='clone'
        else
            continue
        fi
        toshy_folder_name="$folder_name"
        # shellcheck disable=SC2088  # the folder as the user would type it, printed, not opened
        toshy_folder_word="~/${folder_name}"
        break
    done

    # The runtime's revision file, which the switch replaces with the new runtime's: the
    # commands bring the Toshy folder to the revision it names.
    rev_file_path="${runtime_link}/share/toshy/source-revision"
    if [[ "$runtime_link" == "$HOME/.local/state/toshy/runtime" ]]; then
        # shellcheck disable=SC2088  # the path as the user would type it, printed, not opened
        rev_file_word='~/.local/state/toshy/runtime/share/toshy/source-revision'
    else
        rev_file_word="$(printf '%q' "$rev_file_path")"
    fi

    nix_version_text="$(nix --version 2>/dev/null)"
    nix_kind="$(nix_version_kind "$nix_version_text")"
    # shellcheck disable=SC2088  # the folder as the user would type it, printed, not opened
    flake_update_cmd='nix flake update toshy --refresh --flake ~/.config/home-manager'
    # shellcheck disable=SC2088
    old_flake_update_cmd='nix flake lock --update-input toshy --refresh ~/.config/home-manager'
    if [[ "$nix_kind" == old ]]; then
        flake_update_cmd="$old_flake_update_cmd"
    fi

    # A runtime whose revision file says "unknown" was built from a source without a commit
    # (a 'path:' input, a tree with uncommitted changes): the runtime the switch builds from
    # it says the same, so a checkout of "its revision" cannot work. Read only through a
    # usable python; anything else gets the block below.
    runtime_rev_word=''
    if [[ -x "${runtime_link}/bin/python" ]]; then
        runtime_rev_state="$(read_runtime_rev_state "$runtime_link")"
        runtime_rev_word="${runtime_rev_state%% *}"
    fi

    if [[ "$runtime_rev_word" == unknown ]]; then
        echo "This runtime was built from a Toshy source that records no revision (a"
        echo "'path:' input of the Home Manager flake, or a source with uncommitted"
        echo "changes), so no Toshy folder can be brought to its revision. To update,"
        echo "update the 'toshy' input of your Home Manager flake and apply it:"
        echo
        echo "    ${flake_update_cmd} &&"
        echo "    home-manager switch"
        echo
        echo "Then run './setup_toshy.py nix-install' from that source's own folder, so the"
        echo "user files come from the same source as the runtime (it asks for the sudo"
        echo "password). Without sudo/doas/run0 rights for your user, run"
        echo "'./setup_toshy.py install-user-files' there instead: it installs only the"
        echo "user files, and the udev rules and the \"input\" group membership then need"
        echo "an admin."
        echo
        echo "The commands assume your Home Manager flake is at '~/.config/home-manager'; if"
        echo "it is elsewhere, use your folder."
        if [[ "$nix_kind" != new && "$nix_kind" != old ]]; then
            echo "With Nix before 2.19, the first command is spelled:"
            echo "    ${old_flake_update_cmd} &&"
        fi
    elif [[ -z "$toshy_folder_word" ]]; then
        echo "To update Toshy on this route, a Toshy folder is needed, but '~/toshy',"
        echo "'~/toshy-checkout' and '~/toshy-checkout-2' to '~/toshy-checkout-20' are all"
        echo "taken by something that is not a git checkout of Toshy. Move one of them"
        echo "away, then run 'toshy-reinstall' again for the update steps."
    else
        if [[ "$toshy_folder_action" == fetch ]]; then
            folder_cmd="git -C ${toshy_folder_word} fetch origin"
            folder_text="fetch the new commits into the Toshy folder '${toshy_folder_word}'"
        else
            folder_cmd="git clone https://github.com/RedBearAK/toshy.git ${toshy_folder_word}"
            folder_text="clone Toshy into the folder '${toshy_folder_word}'"
        fi
        if [[ "$toshy_folder_name" != toshy ]]; then
            echo "There is something at '~/toshy' that is not a git checkout of Toshy, so"
            echo "the commands below use '${toshy_folder_word}' instead."
            echo
        fi
        echo "To update, run the commands below. They can be pasted as one block: each"
        echo "runs only when the one before it succeeded. They update the 'toshy' input of"
        echo "your Home Manager flake, ${folder_text},"
        echo "build and link the new runtime with 'home-manager switch', bring the folder"
        echo "to the revision that runtime was built from, and install the user files from"
        echo "it with 'nix-install' (it asks for the sudo password)."
        echo
        echo "The switch and 'nix-install' belong together: after the switch alone, the new"
        echo "runtime runs with the old user files until 'nix-install' has run."
        echo
        echo "    ${flake_update_cmd} &&"
        echo "    ${folder_cmd} &&"
        echo "    home-manager switch &&"
        echo "    cd ${toshy_folder_word} &&"
        echo "    git checkout --detach \"\$(cat ${rev_file_word})\" &&"
        echo "    ./setup_toshy.py nix-install"
        echo
        echo "If git refuses the checkout because of local changes in the Toshy folder,"
        echo "commit or stash them ('git stash') and run the commands again."
        echo
        echo "The commands assume your Home Manager flake is at '~/.config/home-manager'; if"
        echo "it is elsewhere, use your folder. If you are switching branch, first set the"
        echo "'toshy' input of the flake to github:RedBearAK/toshy/main or"
        echo "github:RedBearAK/toshy/dev_beta."
        if [[ "$nix_kind" != new && "$nix_kind" != old ]]; then
            echo "With Nix before 2.19, the first command is spelled:"
            echo "    ${old_flake_update_cmd} &&"
        fi
        echo "Without sudo/doas/run0 rights for your user, end with"
        echo "'./setup_toshy.py install-user-files' instead of 'nix-install': it installs"
        echo "only the user files, and the udev rules and the \"input\" group membership"
        echo "then need an admin."
    fi
    echo
    echo "To use the normal install instead, disable 'services.toshy' in Home Manager"
    echo "and run 'home-manager switch', which removes a link it made there (remove a"
    echo "folder or file there, or a link it did not make, yourself),"
    echo "then run:"
    echo "    toshy-reinstall"
    echo
    echo "Details: 'Updating or switching branch' in nix/README.md in the Toshy repo."
    echo
    exit 1
fi

# ---------------------------------------------------------------------------
# Normal distro path: hand off to bootstrap.
# The way is chosen here and not in the bootstrap, which also runs from one-liners on systems
# without Toshy, where it asks all its questions.
# ---------------------------------------------------------------------------
if [[ "$os_release_id" != "nixos" ]]; then
    bootstrap_path="$TOSHY_PROGRAM_FOLDER/scripts/bootstrap.sh"
    if [[ ! -f "$bootstrap_path" ]]; then
        refuse "There is no Toshy install here with a '${bootstrap_path}'." \
            "To install Toshy, use the command on this page:" \
            "https://github.com/RedBearAK/toshy/wiki/How-to-install-Toshy-with-a-single-command"
    fi

    if [[ "$reinstall_mode" == 'ask' ]]; then
        refuse_without_terminal
        echo "This downloads and reinstalls all of Toshy."
        echo "Your config folder is backed up first."
        echo
        echo "  standard  the main branch, no install options"
        echo "  custom    choose the branch and install options"
        echo
        # Whole words only: a single 'q' may be meant to quit. 'read' drops blanks around them.
        read -r -p "Type 'standard' or 'custom' to reinstall (anything else quits): " answer
        echo
        case "${answer,,}" in
            standard|custom) reinstall_mode="${answer,,}" ;;
            *)
                echo "Toshy reinstall canceled. Nothing was changed."
                echo
                exit 0 ;;
        esac
    fi

    if [[ "$reinstall_mode" == 'custom' ]]; then
        exec "$bootstrap_path"
    fi

    refuse_without_terminal
    # 'timeout' runs the check of the venv in a process group of its own, so Ctrl+C reaches only
    # this script, which without a trap goes on when the check ends.
    trap 'echo; echo "Toshy reinstall canceled."; echo; exit 130' INT
    refuse_unless_repeatable
    trap - INT
    echo "Reinstalling Toshy: the main branch, no install options. Press Ctrl+C to stop."
    echo "The config folder is backed up in '$HOME/.config/toshy_config_backups'."
    exec "$bootstrap_path" --usual-answers
fi

# ---------------------------------------------------------------------------
# NixOS path: refresh the flake input, rebuild, reinstall user files from
# the matching locked revision.
# ---------------------------------------------------------------------------

if [[ "$reinstall_mode" == 'custom' ]]; then
    refuse "'--custom' does not apply on NixOS." \
        "The branch is the one in the 'toshy' input of your system flake; change it there." \
        "Then run 'toshy-reinstall' to update to it."
fi

system_flake='/etc/nixos/flake.nix'

# Passed to every nix invocation so this works even on a system where no
# flake-based rebuild has succeeded yet (the scaffold bakes the experimental
# features in only after the FIRST successful switch). Harmless when the
# features are already enabled.
nix_xf=(--extra-experimental-features 'nix-command flakes')

if [[ ! -e "$system_flake" ]] || ! grep -q 'toshy' "$system_flake"; then
    echo "ERROR: No system flake with a 'toshy' input was found at:"
    echo "    $system_flake"
    echo "This command can only refresh a flake-managed Toshy install."
    echo "See nix/README.md in the Toshy repo for setup instructions."
    exit 1
fi

if [[ -z "$runtime_link" ]]; then
    echo "ERROR: No Toshy runtime link was found at:"
    for link_place in "${runtime_link_places[@]}"; do
        echo "    $link_place"
    done
    echo "Re-apply your NixOS / Home Manager configuration first."
    exit 1
fi

if [[ ! -x "${runtime_link}/bin/python" ]]; then
    echo "ERROR: The Toshy runtime ${runtime_kind} is broken:"
    echo "    $runtime_link"
    echo "Re-apply your NixOS / Home Manager configuration first."
    exit 1
fi

echo "This will update the pinned Toshy flake input to the current tip of the"
echo "branch it tracks, rebuild the system, and reinstall the user files from"
echo "the matching revision. Admin (sudo) access is required."
echo
if [[ "$reinstall_mode" == 'standard' ]]; then
    refuse_without_terminal
    echo "Going ahead without asking ('--standard'). Press Ctrl+C to stop."
    result='y'
else
    read -r -p "Refresh the flake-managed Toshy install? [y/N]: " result
fi

if [[ "$result" != "y" && "$result" != "Y" ]]; then
    echo
    echo "Toshy reinstall canceled."
    echo
    exit 0
fi

echo
echo "Advancing the 'toshy' flake input to the current branch tip..."
# --refresh bypasses Nix's fetch cache (roughly a one-hour TTL on branch
# name resolution), so this always gets the true current branch tip.
# At Ctrl+C in its password prompt, sudo exits with 1 like any failure, which would lead to
# the retry below and a second prompt. The trap runs as soon as sudo has ended.
trap 'echo; echo "Toshy reinstall canceled."; exit 130' INT
if ! sudo nix "${nix_xf[@]}" flake update toshy --flake /etc/nixos --refresh; then
    # Ask the nix that ran the update (root's PATH may lead to another nix than the
    # user's). '-n': sudo never prompts here; if it would, the version is unknown and the
    # retry happens.
    if old_lock_spelling_may_help "$(sudo -n nix --version 2>/dev/null)"; then
        # Nix before 2.19 used a different spelling for updating a single input.
        echo "Retrying with older 'nix flake lock' syntax..."
        if ! sudo nix "${nix_xf[@]}" flake lock --update-input toshy /etc/nixos --refresh; then
            echo "ERROR: Could not update the flake input. Fix the errors above and retry."
            exit 1
        fi
    else
        echo "ERROR: Could not update the flake input. Fix the errors above and retry."
        exit 1
    fi
fi

trap - INT

host_name="$(hostname 2>/dev/null || cat /proc/sys/kernel/hostname)"

echo
echo "Rebuilding the system (this rebuilds the Toshy runtime)..."
if ! sudo NIX_CONFIG='experimental-features = nix-command flakes' \
        nixos-rebuild switch --flake "/etc/nixos#${host_name}"; then
    echo "ERROR: 'nixos-rebuild switch' failed. Fix the errors above and retry."
    exit 1
fi

if [[ ! -x "${runtime_link}/bin/python" ]]; then
    echo "ERROR: The runtime ${runtime_kind} is broken after the rebuild:"
    echo "    $runtime_link"
    echo "If the runtime ${runtime_kind} is managed by STANDALONE home-manager (not the"
    echo "NixOS module), run 'home-manager switch' as well, then rerun this command."
    exit 1
fi

echo
echo "Determining the locked Toshy revision..."
locked_rev="$("${runtime_link}/bin/python" -I -c '
import json, subprocess
out = subprocess.check_output(
    ["nix", "--extra-experimental-features", "nix-command flakes",
     "flake", "metadata", "/etc/nixos", "--json"])
print(json.loads(out)["locks"]["nodes"]["toshy"]["locked"]["rev"])
')"

if [[ -z "$locked_rev" ]]; then
    echo "ERROR: Could not determine the locked Toshy revision."
    exit 1
fi
echo "Locked revision: $locked_rev"

src_tmp_dir="$(mktemp -d /tmp/toshy-reinstall-src-XXXXXX)"
# The source folder is removed on exit, including Ctrl+C and termination,
# unless a message names it for later use and sets keep_src_dir first.
keep_src_dir='no'
remove_src_dir() {
    if [[ "$keep_src_dir" != 'yes' && -n "$src_tmp_dir" ]]; then
        cd / && rm -rf "$src_tmp_dir"
    fi
}
trap remove_src_dir EXIT
tarball_url="https://codeload.github.com/RedBearAK/toshy/tar.gz/${locked_rev}"

echo
echo "Fetching the matching source tree..."
if ! curl -sL "$tarball_url" | tar xz --strip-components=1 -C "$src_tmp_dir"; then
    echo "ERROR: Could not download/unpack the Toshy source for revision:"
    echo "    $locked_rev"
    exit 1
fi

# ---------------------------------------------------------------------------
# The runtime must come from the locked revision too. The runtime build writes
# the revision of its Toshy source into the file 'runtime_rev_relpath' (named
# by 'sourceRevisionFile' in nix/toshy-runtime.nix), which
# read_runtime_rev_state() above reads. With Home Manager as a NixOS module, the rebuild above moved
# the link to a runtime of the locked revision; standalone Home Manager has its
# own lock, which the rebuild does not touch. Compared only when both sides
# name a commit; otherwise a short message says why not, except where the runtime
# claims a revision that cannot be read, or lacks the file that the locked
# revision writes.
# ---------------------------------------------------------------------------
rev_file_marker="  sourceRevisionFile = \"${runtime_rev_relpath}\";"
runtime_target="$(readlink -f "$runtime_link")"
manual_install_cmd="$(printf 'cd %q && %q ./setup_toshy.py install-user-files' \
                        "$src_tmp_dir" "${runtime_link}/bin/python")"

print_stop_advice() {
    # Set before the message names the folder, so a signal or a closed pipe during the
    # printing cannot remove it.
    keep_src_dir='yes'
    echo "The system rebuild ran. The user files were not updated."
    echo
    echo "If Home Manager is standalone (not the NixOS module), update the 'toshy'"
    echo "input of its flake and apply it, then run 'toshy-reinstall' again (it"
    echo "stops again whenever the two revisions differ, for example when the"
    echo "branch moved in between). With the Home Manager flake at"
    echo "'~/.config/home-manager' (else use your folder):"
    # shellcheck disable=SC2088  # the folder as the user would type it, printed, not opened
    print_flake_update_cmds "$(nix --version 2>/dev/null)" '~/.config/home-manager' "    "
    echo "    home-manager switch"
    echo "    toshy-reinstall"
    echo
    echo "If you are sure the runtime is current, install the user files of revision"
    echo "${locked_rev:0:12} by hand from the source folder '${src_tmp_dir}', which"
    echo "stays until you remove it:"
    echo "    ${manual_install_cmd}"
}

runtime_rev_state="$(read_runtime_rev_state "$runtime_link")"
runtime_rev_word="${runtime_rev_state%% *}"
runtime_rev_detail="${runtime_rev_state#* }"

case "$runtime_rev_word" in
    absent)
        if ! grep -qFx -- "$rev_file_marker" "${src_tmp_dir}/nix/toshy-runtime.nix" 2>/dev/null; then
            echo "Revision ${locked_rev:0:12} predates the runtime revision check, so the"
            echo "runtime's revision was not compared."
        else
            echo
            echo "ERROR: The runtime at '${runtime_target}' records no revision, but"
            echo "revision ${locked_rev:0:12} records one in every runtime it builds, so this"
            echo "runtime was not built from it."
            print_stop_advice
            exit 1
        fi
        ;;
    unreadable)
        echo
        echo "ERROR: The revision file of the runtime at '${runtime_target}' could not"
        echo "be read (${runtime_rev_detail}), so its revision could not be compared."
        print_stop_advice
        exit 1
        ;;
    unknown)
        echo "The runtime at '${runtime_target}' does not record its source revision"
        echo "(a development build); its revision was not compared."
        ;;
    rev)
        if [[ "$runtime_rev_detail" != "$locked_rev" ]]; then
            echo
            echo "ERROR: The runtime at '${runtime_target}' was built from"
            echo "revision ${runtime_rev_detail:0:12}, but the system flake locks revision ${locked_rev:0:12}."
            print_stop_advice
            exit 1
        fi
        ;;
    *)
        echo "The revision file of the runtime at '${runtime_target}' holds no revision;"
        echo "its revision was not compared."
        ;;
esac

echo
echo "Reinstalling the Toshy user files from the matching revision..."
cd "$src_tmp_dir" || exit 1
if ! "${runtime_link}/bin/python" ./setup_toshy.py install-user-files; then
    echo
    echo "ERROR: 'install-user-files' failed. Source tree left for inspection at:"
    echo "    $src_tmp_dir"
    keep_src_dir='yes'
    exit 1
fi

# End of file #
