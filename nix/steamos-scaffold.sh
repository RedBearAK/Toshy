#!/usr/bin/env bash
# Repo location: toshy/nix/steamos-scaffold.sh

# EXPERIMENTAL. Writes a standalone Home Manager configuration that sets up the Toshy Nix
# runtime on SteamOS, and prints the remaining steps of the SteamOS install in order. See
# the "SteamOS" section of nix/README.md.
#
# What it does and does not do:
#   - Runs only on SteamOS ('ID=steamos' in the os-release file).
#   - Writes '~/.config/home-manager/flake.nix' and '~/.config/home-manager/home.nix' only
#     when neither of them exists. If either exists, it writes nothing and prints the lines
#     to add to that configuration by hand.
#   - Never overwrites or edits a file, never runs sudo, never installs Nix and never runs
#     'home-manager switch'. Those steps are printed for you to run.
#   - Leaves the read-only system as it is. The Toshy runtime, the user files and the
#     services live in the home partition ('/nix' on SteamOS is a folder of the home
#     partition), which an OS update keeps. The 'nix-install' step also writes a few
#     files in '/etc'.
#
# Usage:  bash ./nix/steamos-scaffold.sh [--dev-beta | --toshy-url URL]
#   --dev-beta        the Toshy input follows the dev_beta branch instead of main
#   --toshy-url URL   the Toshy input is URL (any flake reference, for testing a fork,
#                     a tag or a local checkout given as 'path:/full/path')
#
# For tests, TOSHY_SCAFFOLD_OS_RELEASE names another os-release file to read, and the
# configuration folder follows XDG_CONFIG_HOME as Home Manager does.

# shellcheck disable=SC2034
SCRIPT_VERSION='20261224'

os_release_file="${TOSHY_SCAFFOLD_OS_RELEASE:-/etc/os-release}"

# The branches the generated flake follows. Toshy's own flake follows nixos-unstable, and
# Home Manager's master branch follows the unstable nixpkgs, so both stay in step.
nixpkgs_url='github:NixOS/nixpkgs/nixos-unstable'
home_manager_url='github:nix-community/home-manager'
toshy_url='github:RedBearAK/toshy/main'

usage() {
    echo "Usage: bash ./nix/steamos-scaffold.sh [--dev-beta | --toshy-url URL]"
}

if [[ $# -gt 0 ]]; then
    case "$1" in
        --dev-beta)
            [[ $# -eq 1 ]] || { usage; exit 2; }
            toshy_url='github:RedBearAK/toshy/dev_beta'
            ;;
        --toshy-url)
            [[ $# -eq 2 && -n "$2" ]] || { usage; exit 2; }
            toshy_url="$2"
            ;;
        *)
            echo "ERROR: Unknown argument: '$1'"
            usage
            exit 2
            ;;
    esac
fi

# The URL goes into a Nix string: allow only the characters flake references use.
if [[ ! "$toshy_url" =~ ^[A-Za-z0-9:/._?=\&+~-]+$ ]]; then
    echo "ERROR: The Toshy flake URL '${toshy_url}' has characters a flake reference does not use."
    exit 2
fi

if [[ $EUID -eq 0 ]]; then
    echo "ERROR: Do not run this script as root or with sudo."
    echo "Run it as your normal user. It writes only into your own home folder."
    exit 1
fi

# Read ID from the os-release file without running it: one 'ID=' line, value plain or in
# double or single quotes.
os_release_id=''
if [[ ! -f "$os_release_file" || ! -r "$os_release_file" ]]; then
    echo "ERROR: Cannot read the os-release file '${os_release_file}'."
    echo "This script is for SteamOS only. Nothing was written."
    exit 1
fi
id_lines="$(grep -E '^ID=' "$os_release_file" 2>/dev/null)"
if [[ "$(printf '%s\n' "$id_lines" | grep -c '^ID=')" -eq 1 ]]; then
    os_release_id="${id_lines#ID=}"
    if [[ "$os_release_id" =~ ^\"([a-z0-9._-]*)\"$ || "$os_release_id" =~ ^\'([a-z0-9._-]*)\'$ ]]; then
        os_release_id="${BASH_REMATCH[1]}"
    elif [[ ! "$os_release_id" =~ ^[a-z0-9._-]+$ ]]; then
        os_release_id=''
    fi
fi

if [[ "$os_release_id" != "steamos" ]]; then
    echo "ERROR: This script is for SteamOS only."
    echo "Detected distro ID: '${os_release_id:-unknown}' (from '${os_release_file}')."
    echo "On NixOS, use 'nix/nixos-scaffold.sh'. On other distros, use the normal installer"
    echo "or the 'Nix on a non-NixOS distro' section of 'nix/README.md'. Nothing was written."
    exit 1
fi

user_name="${USER:-}"
if [[ ! "$user_name" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
    echo "ERROR: The user name '${user_name}' (from USER) is empty or not a plain name."
    echo "Nothing was written."
    exit 1
fi

home_dir="${HOME:-}"
if [[ ! "$home_dir" =~ ^/[A-Za-z0-9/._-]*$ || ! -d "$home_dir" ]]; then
    echo "ERROR: The home folder '${home_dir}' (from HOME) is not an absolute path to a"
    echo "folder with plain characters. Nothing was written."
    exit 1
fi

if [[ "${XDG_CONFIG_HOME:-}" == /* ]]; then
    config_home="${XDG_CONFIG_HOME%/}"
else
    config_home="${home_dir}/.config"
fi
hm_dir="${config_home}/home-manager"
flake_file="${hm_dir}/flake.nix"
home_file="${hm_dir}/home.nix"

case "$(uname -m)" in
    x86_64)     nix_system='x86_64-linux' ;;
    aarch64)    nix_system='aarch64-linux' ;;
    *)
        echo "ERROR: Unsupported machine architecture: '$(uname -m)'."
        echo "The Toshy flake targets x86_64-linux and aarch64-linux. Nothing was written."
        exit 1
        ;;
esac

flake_text="# Home Manager configuration for '${user_name}', written by Toshy's
# nix/steamos-scaffold.sh (version ${SCRIPT_VERSION}). Yours to edit from now on.
#
# Apply it with 'home-manager switch' (the first time, before that command is installed:
# 'nix run github:nix-community/home-manager -- switch').
# The inputs are locked in 'flake.lock' at the revisions first fetched. To update Toshy
# later, see the 'Updating or switching branch' part of Toshy's nix/README.md.

{
  description = \"Home Manager configuration of ${user_name}\";

  inputs = {
    nixpkgs.url = \"${nixpkgs_url}\";
    home-manager = {
      url = \"${home_manager_url}\";
      inputs.nixpkgs.follows = \"nixpkgs\";
    };
    toshy.url = \"${toshy_url}\";
  };

  outputs = { nixpkgs, home-manager, toshy, ... }: {
    homeConfigurations.\"${user_name}\" = home-manager.lib.homeManagerConfiguration {
      pkgs = nixpkgs.legacyPackages.${nix_system};
      modules = [
        ./home.nix
        toshy.homeModules.toshy
        { services.toshy.enable = true; }
      ];
    };
  };
}
"

home_text="# Home Manager settings for '${user_name}', written by Toshy's nix/steamos-scaffold.sh
# (version ${SCRIPT_VERSION}). Yours to edit from now on.

{ ... }:

{
  home.username = \"${user_name}\";
  home.homeDirectory = \"${home_dir}\";

  # The Home Manager release whose defaults this configuration was written for. Leave it
  # as it is when you update; see the Home Manager manual before changing it.
  home.stateVersion = \"25.11\";

  # Puts the 'home-manager' command in your profile.
  programs.home-manager.enable = true;
}
"

print_manual_lines() {
    echo "Add these to your existing Home Manager flake by hand:"
    echo ""
    echo "  In 'inputs':"
    echo "      toshy.url = \"${toshy_url}\";"
    echo ""
    echo "  In the arguments of 'outputs':  toshy"
    echo ""
    echo "  In the 'modules' list of your home configuration:"
    echo "      toshy.homeModules.toshy"
    echo "      { services.toshy.enable = true; }"
    echo ""
    echo "Then apply it with 'home-manager switch' and continue with the last step below."
}

print_remaining_steps() {
    local step=1
    echo "Remaining steps, in order. The read-only system stays as it is: none of these"
    echo "steps runs 'steamos-readonly disable'. The Toshy runtime, the user files and the"
    echo "services go to your home partition, which a SteamOS update keeps. The last step"
    echo "also writes a few files in '/etc' (see the \"SteamOS\" section of nix/README.md)."
    echo ""
    echo "${step}. sudo needs a password for '${user_name}'. SteamOS has none at first; set one"
    echo "   if you have not already (skip if you have):"
    echo ""
    echo "       passwd"
    echo ""
    step=$((step + 1))
    echo "${step}. Install Nix for your user (skip both commands if Nix is installed). The"
    echo "   first command needs sudo: '/nix' belongs to root on SteamOS, and a single-user"
    echo "   Nix install needs it to be yours. (Step ${step} and the last step are the ones that"
    echo "   ask for the sudo password.)"
    echo ""
    echo "       sudo chown -R ${user_name} /nix"
    echo "       sh <(curl --proto '=https' --tlsv1.2 -L https://nixos.org/nix/install) --no-daemon"
    echo ""
    step=$((step + 1))
    echo "${step}. Load Nix in this terminal, and turn on the flakes feature that Home Manager"
    echo "   and Toshy's flake use:"
    echo ""
    echo "       . ~/.nix-profile/etc/profile.d/nix.sh"
    echo "       mkdir -p ~/.config/nix"
    echo "       echo 'experimental-features = nix-command flakes' >> ~/.config/nix/nix.conf"
    echo ""
    step=$((step + 1))
    echo "${step}. Build the Toshy runtime and link it, with Home Manager from its master"
    echo "   branch (this takes a few minutes and about 4 GB in '/nix'):"
    echo ""
    echo "       nix run github:nix-community/home-manager -- switch"
    echo ""
    step=$((step + 1))
    echo "${step}. Install the Toshy user files, services and the 'input' group membership, from"
    echo "   the Toshy folder this script is in (asks for the sudo password):"
    echo ""
    echo "       cd '${toshy_dir}'"
    echo "       ./setup_toshy.py nix-install"
    echo ""
}

toshy_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)"

# The branch and short revision of the Toshy checkout this script runs from, when it is the top
# of a git checkout and git is there; empty otherwise (a folder unpacked from a download). Only
# plain names are used: anything else counts as unknown.
checkout_branch=''
checkout_rev=''
if [[ -n "$toshy_dir" ]] && command -v git >/dev/null 2>&1; then
    git_top="$(git -C "$toshy_dir" rev-parse --show-toplevel 2>/dev/null </dev/null)"
    if [[ "$git_top" == "$toshy_dir" ]]; then
        checkout_branch="$(git -C "$toshy_dir" rev-parse --abbrev-ref HEAD 2>/dev/null </dev/null)"
        checkout_rev="$(git -C "$toshy_dir" rev-parse --short HEAD 2>/dev/null </dev/null)"
    fi
    [[ "$checkout_branch" =~ ^[A-Za-z0-9._/-]{1,100}$ ]] || checkout_branch=''
    [[ "$checkout_rev" =~ ^[0-9a-f]{4,40}$ ]] || checkout_rev=''
fi

print_revision_note() {
    echo "The Toshy runtime (the flake's Toshy input) and the user files ('nix-install' from"
    echo "this folder) must come from the same Toshy revision."
    if [[ -z "$checkout_branch" || -z "$checkout_rev" ]]; then
        echo "This folder is not a git checkout (or git is missing), so its revision is not"
        echo "known here: make sure it is the same Toshy version as the Toshy input above."
        return
    fi
    echo "This folder is a checkout of branch '${checkout_branch}' at revision '${checkout_rev}'."
    if [[ "$checkout_branch" == "main" && "$toshy_url" == 'github:RedBearAK/toshy/main' ]]; then
        echo "The Toshy input follows main as well; if this checkout is behind or ahead of"
        echo "main on GitHub, update one of them before 'nix-install'."
    elif [[ "$checkout_branch" == "dev_beta" && "$toshy_url" == 'github:RedBearAK/toshy/dev_beta' ]]; then
        echo "The Toshy input follows dev_beta as well; if this checkout is behind or ahead of"
        echo "dev_beta on GitHub, update one of them before 'nix-install'."
    elif [[ "$toshy_url" != 'github:RedBearAK/toshy/main' ]]; then
        # An input chosen with '--toshy-url' (or '--dev-beta' on another branch): the user
        # picked it, so no warning; the lines above say what must match.
        :
    elif [[ "$checkout_branch" == "dev_beta" ]]; then
        echo "WARNING: this checkout is not on main, but the Toshy input is. Use the"
        echo "'--dev-beta' option, so that the input follows dev_beta."
    elif [[ "$checkout_branch" != "main" ]]; then
        echo "WARNING: this checkout is not on main. Use the '--dev-beta' option for the"
        echo "dev_beta branch, or '--toshy-url path:${toshy_dir}' for this checkout itself."
    fi
}

echo "Toshy SteamOS scaffold (version ${SCRIPT_VERSION})"
echo "    User:              '${user_name}'"
echo "    Home Manager:      '${hm_dir}'"
echo "    Toshy input:       '${toshy_url}'"
echo "    nixpkgs input:     '${nixpkgs_url}'"
echo "    Home Manager input: '${home_manager_url}' (master branch)"
echo "    Toshy folder:      '${toshy_dir}'"
echo ""
print_revision_note
echo ""

if [[ -e "$flake_file" || -L "$flake_file" || -e "$home_file" || -L "$home_file" ]]; then
    for existing in "$flake_file" "$home_file"; do
        if [[ -e "$existing" || -L "$existing" ]]; then
            echo "Found '${existing}': a Home Manager configuration is already here."
        fi
    done
    echo "Nothing was written."
    echo ""
    print_manual_lines
    echo ""
    print_remaining_steps
    exit 0
fi

if [[ -e "$hm_dir" || -L "$hm_dir" ]] && [[ ! -d "$hm_dir" ]]; then
    echo "ERROR: '${hm_dir}' exists and is not a folder. Nothing was written."
    exit 1
fi

if ! mkdir -p "$hm_dir" 2>/dev/null; then
    echo "ERROR: Could not create the folder '${hm_dir}'. Nothing was written."
    exit 1
fi

# Write each file only if it still does not exist ('noclobber'), then read it back.
write_new_file() {
    local path="$1" text="$2"
    if ! ( set -o noclobber; printf '%s' "$text" > "$path" ) 2>/dev/null; then
        echo "ERROR: Could not write '${path}' (it appeared meanwhile, or the folder is not"
        echo "writable)."
        return 1
    fi
    if [[ "$(cat "$path" 2>/dev/null; printf x)" != "${text}x" ]]; then
        echo "ERROR: '${path}' does not hold what was written. Check it before going on."
        return 1
    fi
    echo "Wrote '${path}'."
    return 0
}

write_new_file "$flake_file" "$flake_text" || exit 1
if ! write_new_file "$home_file" "$home_text"; then
    echo "'${flake_file}' was written; remove it before running this script again."
    exit 1
fi

echo ""
print_remaining_steps

# End of file #
