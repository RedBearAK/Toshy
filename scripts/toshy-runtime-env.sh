#!/usr/bin/env bash
# Repo location: toshy/scripts/toshy-runtime-env.sh

# Sourced-only helper that resolves the location of the Toshy Python
# runtime and prepares the calling script's environment to use it.
#
# Resolution order:
#   1. TOSHY_RUNTIME_DIR environment variable (per-invocation override)
#   2. Runtime link:  $XDG_STATE_HOME/toshy/runtime, then
#                     ~/.local/state/toshy/runtime
#      (symlink or directory; maintained by external packaging, e.g. a
#      Nix home-manager module pointing at a Python env store path, which
#      writes it at the second place). The first place is looked at only
#      when XDG_STATE_HOME is an absolute path other than ~/.local/state.
#      The first place where anything exists is the link.
#   3. Default venv:  ~/.config/toshy/.venv
#
# If the env var is set or the runtime link exists, it MUST be valid
# (contain bin/python). A broken override is a loud error, never a
# silent fallback to the venv.
#
# Usage in launcher scripts (root/HOME guards remain the caller's job):
#
#   source "$HOME/.config/toshy/scripts/toshy-runtime-env.sh" || exit 1
#
# On success this file will have:
#   - Put the runtime's bin dir on PATH (via venv activate if present,
#     otherwise by direct PATH prepend for external runtimes)
#   - Exported TOSHY_PYTHON as the absolute path to the interpreter
#   - Exported TOSHY_RUNTIME_DIR as the resolved runtime location

# Deliberately not named SCRIPT_VERSION: this file is sourced, and
# assigning SCRIPT_VERSION here would clobber the caller's variable.
# shellcheck disable=SC2034
TOSHY_RUNTIME_ENV_VERSION='20261222'


# Guard: this file must be sourced, not executed.
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    echo "toshy-runtime-env.sh is meant to be sourced by other scripts, not executed." >&2
    exit 1
fi


# Put the given folders first on PYTHONPATH and export it, with no empty element.
# Python reads an empty element (a leading, trailing or doubled ':') as the current
# directory and searches it before the standard library, so "folder:${PYTHONPATH}"
# with PYTHONPATH unset would let a 'json.py' in the folder the command was started
# from replace the real module. Empty elements are dropped and an element already on
# the list is not added again; the rest keep their order. Same rule as
# pythonpath_with_first() in toshy_common/pythonpath.py.
# The body keeps to POSIX sh so a test can run it under dash as well as bash.
toshy_prepend_pythonpath() {
    # One ':'-separated list to walk: the given folders, then the old value.
    _toshy_pp_new=''
    _toshy_pp_list=''
    for _toshy_pp_item in "$@"; do
        _toshy_pp_list="${_toshy_pp_list}${_toshy_pp_item}:"
    done
    _toshy_pp_list="${_toshy_pp_list}${PYTHONPATH-}:"
    while [ -n "${_toshy_pp_list}" ]; do
        _toshy_pp_item="${_toshy_pp_list%%:*}"
        _toshy_pp_list="${_toshy_pp_list#*:}"
        if [ -z "${_toshy_pp_item}" ]; then
            continue
        fi
        case ":${_toshy_pp_new}:" in
            *":${_toshy_pp_item}:"*) ;;
            *) _toshy_pp_new="${_toshy_pp_new:+${_toshy_pp_new}:}${_toshy_pp_item}" ;;
        esac
    done
    PYTHONPATH="${_toshy_pp_new}"
    export PYTHONPATH
    unset _toshy_pp_new _toshy_pp_list _toshy_pp_item
}

# Leave the folder the command was started from, for a launcher that starts Python with
# '-m'. With '-m' Python puts the current directory first on sys.path, ahead of PYTHONPATH
# and the standard library, so a 'json.py' in the folder the command was typed in would
# replace the real module. '/' always exists, only root can write to it and it holds no
# Python files; the Toshy modules are found through PYTHONPATH. Not Python's '-P' (needs
# 3.11) and not PYTHONSAFEPATH (inherited by children, where it would take a script's own
# folder off the path). A launcher that passes a path argument would have to make it
# absolute before this call; none of the '-m' launchers takes one.
toshy_leave_start_folder() {
    cd / || return 1
}

# Run the gamescope session check of 'toshy_common/gamescope_session.py' (commands
# 'check-start' and 'session-desktop ID') with the Toshy Python, from '/' in a subshell, so
# the caller stays in its own folder, and stopped after 30 seconds when 'timeout' exists. The
# exit status is the check's (see the module); 124 means it was stopped at the time limit.
toshy_gamescope_session() {
    (
        toshy_prepend_pythonpath "${HOME}/.config/toshy"
        toshy_leave_start_folder || exit 2
        if command -v timeout >/dev/null 2>&1; then
            exec timeout 30 "${TOSHY_PYTHON}" -m toshy_common.gamescope_session "$@"
        fi
        exec "${TOSHY_PYTHON}" -m toshy_common.gamescope_session "$@"
    )
}

# Same places, in the same order, as runtime_link_places() in setup_toshy.py.
_toshy_default_link="$HOME/.local/state/toshy/runtime"
_toshy_xdg_link=''
if [[ "${XDG_STATE_HOME:-}" == /* ]]; then
    _toshy_state_home="${XDG_STATE_HOME}"
    # Drop trailing slashes as Python's rstrip('/') does, in time linear in the length
    # (removing one slash per pass is quadratic). The regex runs under LC_ALL=C, where
    # '.' and '[^/]' match every byte, also bytes that are not valid UTF-8.
    _toshy_saved_lc_all="${LC_ALL-}"
    _toshy_lc_all_set="${LC_ALL+set}"
    LC_ALL=C
    if [[ "${_toshy_state_home}" =~ ^(.*[^/])/+$ ]]; then
        _toshy_state_home="${BASH_REMATCH[1]}"
    elif [[ "${_toshy_state_home}" =~ ^/+$ ]]; then
        _toshy_state_home=''
    fi
    if [[ -n "${_toshy_lc_all_set}" ]]; then
        LC_ALL="${_toshy_saved_lc_all}"
    else
        unset LC_ALL
    fi
    if [[ "${_toshy_state_home}/toshy/runtime" != "${_toshy_default_link}" ]]; then
        _toshy_xdg_link="${_toshy_state_home}/toshy/runtime"
    fi
fi
_toshy_venv_dir="$HOME/.config/toshy/.venv"

# Existence of the link in any form (even dangling) means an external
# runtime was deliberately configured. It must validate below.
_toshy_runtime_link=''
if [[ -n "${_toshy_xdg_link}" ]] && [[ -L "${_toshy_xdg_link}" || -e "${_toshy_xdg_link}" ]]; then
    _toshy_runtime_link="${_toshy_xdg_link}"
elif [[ -L "${_toshy_default_link}" || -e "${_toshy_default_link}" ]]; then
    _toshy_runtime_link="${_toshy_default_link}"
fi

if [[ -n "${TOSHY_RUNTIME_DIR:-}" ]]; then
    _toshy_runtime_dir="${TOSHY_RUNTIME_DIR}"
    _toshy_runtime_src="TOSHY_RUNTIME_DIR environment variable"
elif [[ -n "${_toshy_runtime_link}" ]]; then
    _toshy_runtime_dir="${_toshy_runtime_link}"
    _toshy_runtime_src="runtime link: ${_toshy_runtime_link}"
else
    _toshy_runtime_dir="${_toshy_venv_dir}"
    _toshy_runtime_src="default venv location"
fi

if [[ ! -x "${_toshy_runtime_dir}/bin/python" ]]; then
    echo "Toshy runtime error: no usable Python runtime found."                     >&2
    echo "  Selected via: ${_toshy_runtime_src}"                                    >&2
    echo "  Expected interpreter at: ${_toshy_runtime_dir}/bin/python"              >&2
    if [[ "${_toshy_runtime_dir}" == "${_toshy_venv_dir}" ]]; then
        echo "  The Toshy venv appears to be missing or damaged."                   >&2
        echo "  Re-run the Toshy installer to recreate it."                         >&2
    else
        echo "  The runtime override exists but is broken (dangling symlink,"       >&2
        echo "  stale path, or not a Python environment)."                          >&2
        echo "  Fix or remove the override to fall back to the default venv at:"    >&2
        echo "  ${_toshy_venv_dir}"                                                 >&2
    fi
    return 1
fi

if [[ -f "${_toshy_runtime_dir}/bin/activate" ]]; then
    # Venv-style runtime: activate handles PATH and VIRTUAL_ENV.
    # shellcheck disable=SC1091
    source "${_toshy_runtime_dir}/bin/activate"
else
    # External runtime (e.g. Nix store env): no activate script exists.
    # Putting its bin dir first on PATH is the whole job.
    export PATH="${_toshy_runtime_dir}/bin:${PATH}"
fi

export TOSHY_PYTHON="${_toshy_runtime_dir}/bin/python"

# [?] Exporting the resolved dir means child processes inherit it and
# will short-circuit to the env var branch on re-resolution. Consistent,
# but drop this export if that inheritance seems too magical.
export TOSHY_RUNTIME_DIR="${_toshy_runtime_dir}"

unset _toshy_default_link _toshy_xdg_link _toshy_state_home
unset _toshy_saved_lc_all _toshy_lc_all_set
unset _toshy_runtime_link _toshy_venv_dir
unset _toshy_runtime_dir _toshy_runtime_src

# End of file #
