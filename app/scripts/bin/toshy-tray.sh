#!/usr/bin/env bash


# Start Toshy tray icon app after activating venv

show_usage() {
    echo "Usage: toshy-tray [--background | --foreground]"
    echo
    echo "  Shows the Toshy tray icon. One that is already running is replaced."
    echo
    echo "  --background  Start it apart from this terminal, which can then be closed. This is"
    echo "                what happens in a terminal window."
    echo "  --foreground  Stay in the terminal, with its messages here. Ctrl+C or closing the"
    echo "                terminal ends it."
}

# Check if the script is being run as root
if [[ $EUID -eq 0 ]]; then
    echo "This script must not be run as root"
    exit 1
fi

# Check if $USER and $HOME environment variables are not empty
if [[ -z $USER ]] || [[ -z $HOME ]]; then
    echo "\$USER and/or \$HOME environment variables are not set. We need them."
    exit 1
fi

case "$#:${1:-}" in
    0:|1:--background|1:--foreground)   ;;
    1:-h|1:--help)                      show_usage; exit 0 ;;
    *)                                  show_usage >&2; exit 2 ;;
esac

# Set the process name for the Toshy Tray app launcher process
# echo "toshy-tray-stub" > /proc/$$/comm
# REMOVING: This seems to confuse systemd and cause error messages in the journal

# Resolve and activate the Toshy Python runtime (venv or external)
# shellcheck disable=SC1091
source "$HOME/.config/toshy/app/scripts/toshy-runtime-env.sh" || exit 1

script_path="$(readlink -f -- "${BASH_SOURCE[0]}")"
# shellcheck disable=SC1091
source "${script_path%/*}/../toshy-app-start.sh" || exit 1

# Seems to be unreliable to get program name to become "toshy-tray-app" but
# it works sometimes.
# Outside a terminal the app replaces this shell ('exec'), which reduces some RAM usage.
toshy_run_app tray 'Starting the Toshy tray icon. One that is already running is replaced.' \
    "${TOSHY_PYTHON}" "${TOSHY_PROGRAM_FOLDER}/toshy_tray.py" "$@"
