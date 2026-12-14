#!/usr/bin/env bash


# Reinstall Toshy from the tracked GitHub branch.
#
# Normal distros: launches the bootstrap reinstaller (downloads a fresh
# tree and runs the full installer).
#
# Nix on a distro other than NixOS ('setup_toshy.py nix-install'): when the
# Home Manager runtime link exists, stops before the bootstrap and prints
# the update steps for that route ('setup_toshy.py install' refuses there
# too, so this is the same refusal, before any download or question).
#
# NixOS: performs the equivalent "refresh" for a flake-managed install:
# advances the pinned toshy flake input to the current branch tip, rebuilds
# the system (which rebuilds the runtime and moves the runtime link), then
# reinstalls the user files from a source tree matching the exact locked
# revision, preserving the runtime/user-files coupling.

# shellcheck disable=SC2034
SCRIPT_VERSION='20261213'

echo        # blank line to separate from command

os_release_id=''
if [[ -r /etc/os-release ]]; then
    os_release_id="$(. /etc/os-release && echo "${ID:-}")"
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
    echo
    echo "To stay on the Nix runtime, run these steps in order. The commands assume"
    echo "your Home Manager flake is at '~/.config/home-manager'; if it is"
    echo "elsewhere, use your folder."
    echo
    echo "1. If you are switching branch, set the 'toshy' input of the flake to"
    echo "   github:RedBearAK/toshy/main or github:RedBearAK/toshy/dev_beta."
    echo "2. Update the lock of the 'toshy' input:"
    echo "       nix flake update toshy --refresh --flake ~/.config/home-manager"
    echo "   (Older Nix: nix flake lock --update-input toshy --refresh ~/.config/home-manager)"
    echo "3. Apply it:"
    echo "       home-manager switch"
    echo "4. Read the revision the lock records for the 'toshy' input:"
    echo "       nix flake metadata ~/.config/home-manager"
    echo "5. From a checkout at that revision, run 'nix-install' (it needs sudo/doas/run0"
    echo "   rights for your user):"
    echo "       git clone https://github.com/RedBearAK/toshy.git"
    echo "       cd toshy"
    echo "       git checkout <revision>"
    echo "       ./setup_toshy.py nix-install"
    echo "   Without those rights, run this instead; it installs only the user files,"
    echo "   and the udev rules and the \"input\" group membership then need an admin:"
    echo "       ./setup_toshy.py install-user-files"
    echo
    echo "To use the normal install instead, disable 'services.toshy' in Home Manager"
    echo "and run 'home-manager switch' so the link is removed (or remove it yourself),"
    echo "then run:"
    echo "    toshy-reinstall"
    echo
    echo "Details: 'Nix on a non-NixOS distro' in nix/README.md in the Toshy repo."
    echo
    exit 1
fi

# ---------------------------------------------------------------------------
# Normal distro path: unchanged behavior, hand off to bootstrap.
# ---------------------------------------------------------------------------
if [[ "$os_release_id" != "nixos" ]]; then
    echo "This usually works but could potentially break a working Toshy install."
    echo "Not advised if you don't have some time to revert to a working release."
    echo
    read -r -p "Are you sure you want to reinstall Toshy from a GitHub branch? [y/N]: " result

    if [[ "$result" == "y" || "$result" == "Y" ]]; then
        :   # no-op lets script continue
    else
        echo
        echo "Toshy reinstall canceled."
        echo
        exit 0
    fi

    if [[ -f "$HOME/.config/toshy/scripts/bootstrap.sh" ]]; then
        exec "$HOME/.config/toshy/scripts/bootstrap.sh"
    else
        echo "Bootstrap script missing. Exiting."
        echo
        exit 1
    fi
fi

# ---------------------------------------------------------------------------
# NixOS path: refresh the flake input, rebuild, reinstall user files from
# the matching locked revision.
# ---------------------------------------------------------------------------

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
read -r -p "Refresh the flake-managed Toshy install? [y/N]: " result

if [[ "$result" != "y" && "$result" != "Y" ]]; then
    echo
    echo "Toshy reinstall canceled."
    echo
    exit 0
fi

# Succeeds unless 'nix --version' (given as the argument) is the reference Nix,
# in the plain form 'nix (Nix) X.Y.Z', at 2.19 or later, where the
# 'nix flake update <input>' spelling exists and the older spelling only
# repeats a real failure. Anything else (Nix before 2.19, a pre-release
# suffix, another implementation, output that does not parse) keeps the retry.
old_lock_spelling_may_help() {
    local version_text="$1"
    local version_re='^nix \(Nix\) ([0-9]{1,6})\.([0-9]{1,6})\.[0-9]{1,6}$'
    if [[ "$version_text" == *$'\n'* ]] || ! [[ "$version_text" =~ $version_re ]]; then
        return 0
    fi
    local version_major="${BASH_REMATCH[1]}"
    local version_minor="${BASH_REMATCH[2]}"
    if (( 10#$version_major > 2 || (10#$version_major == 2 && 10#$version_minor >= 19) )); then
        return 1
    fi
    return 0
}

echo
echo "Advancing the 'toshy' flake input to the current branch tip..."
# --refresh bypasses Nix's fetch cache (roughly a one-hour TTL on branch
# name resolution), so this always gets the true current branch tip.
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
locked_rev="$("${runtime_link}/bin/python" -c '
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
tarball_url="https://codeload.github.com/RedBearAK/toshy/tar.gz/${locked_rev}"

echo
echo "Fetching the matching source tree..."
if ! curl -sL "$tarball_url" | tar xz --strip-components=1 -C "$src_tmp_dir"; then
    echo "ERROR: Could not download/unpack the Toshy source for revision:"
    echo "    $locked_rev"
    rm -rf "$src_tmp_dir"
    exit 1
fi

echo
echo "Reinstalling the Toshy user files from the matching revision..."
cd "$src_tmp_dir" || exit 1
if "${runtime_link}/bin/python" ./setup_toshy.py install-user-files; then
    cd / && rm -rf "$src_tmp_dir"
else
    echo
    echo "ERROR: 'install-user-files' failed. Source tree left for inspection at:"
    echo "    $src_tmp_dir"
    exit 1
fi

# End of file #
