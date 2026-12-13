#!/usr/bin/env bash
# Repo location: toshy/nix/install-user-files.sh

# Convenience front door for installing the Toshy user-level files on
# systems with an externally managed (Nix-provided) runtime: finds the
# runtime, finds setup_toshy.py next to this script's folder, and runs
# the 'install-user-files' subcommand with it. All arguments are passed
# through (e.g. --barebones-config, --fancy-pants).
#
# Equivalent to:
#   <runtime>/bin/python ./setup_toshy.py install-user-files [options]

# shellcheck disable=SC2034
SCRIPT_VERSION='20261213'

if [[ $EUID -eq 0 ]]; then
    echo "ERROR: Do not run this as root or with sudo. Run as your normal user."
    exit 1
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

runtime_dir="${TOSHY_RUNTIME_DIR:-}"
if [[ -z "$runtime_dir" ]]; then
    for link_place in "${runtime_link_places[@]}"; do
        if [[ -L "$link_place" || -e "$link_place" ]]; then
            runtime_dir="$link_place"
            break
        fi
    done
fi

if [[ -z "$runtime_dir" ]]; then
    echo "ERROR: No Toshy runtime link found at:"
    for link_place in "${runtime_link_places[@]}"; do
        echo "    ${link_place}"
    done
    echo "Apply the NixOS / Home Manager configuration first (see nix/README.md)."
    exit 1
fi

if [[ ! -x "${runtime_dir}/bin/python" ]]; then
    echo "ERROR: No usable Toshy runtime found at:"
    echo "    ${runtime_dir}"
    echo "Apply the NixOS / Home Manager configuration first (see nix/README.md)."
    exit 1
fi

setup_script="$(dirname "$0")/../setup_toshy.py"

if [[ ! -f "$setup_script" ]]; then
    echo "ERROR: setup_toshy.py not found relative to this script."
    echo "Run this from an extracted/cloned copy of the Toshy source tree."
    exit 1
fi

exec "${runtime_dir}/bin/python" "$setup_script" install-user-files "$@"

# End of file #
