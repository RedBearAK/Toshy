#!/usr/bin/env bash

# Script to run all the Plasma "fixer" scripts with one command
#
# Exit status: 0 when all of them succeeded, 1 when one failed or this is not Plasma 5 or 6.

KDE_ver="$KDE_SESSION_VERSION"

# Check if we're actually in KDE
if [ -z "$KDE_ver" ]; then
    echo "KDE_SESSION_VERSION is not set or is empty. Not in KDE? Exiting."
    exit 1
else
    # Single quotes inside double quotes do not block variable expansion
    echo "Detected KDE_SESSION_VERSION: '${KDE_ver}'"
    kwriteconfig_cmd="kwriteconfig${KDE_ver}"
fi

# See if the relevant 'kwriteconfig' command variation is available
if ! command -v "$kwriteconfig_cmd" > /dev/null 2>&1; then
    echo "The necessary '$kwriteconfig_cmd' is missing."
    exit 1
fi

# Only try to do this in KDE 5 or 6
if [ "$KDE_ver" != "5" ] && [ "$KDE_ver" != "6" ]; then
    echo "These scripts are only for Plasma 5 and 6. Exiting."
    exit 1
fi

# The other scripts are beside this one, wherever it was started from or linked to
if ! script_path="$(readlink -f -- "${BASH_SOURCE[0]}")" || [[ "$script_path" != /* ]]; then
    echo "ERROR: Cannot find the folder of '${BASH_SOURCE[0]}'."
    exit 1
fi
script_dir="${script_path%/*}"

echo 'Running the available Plasma "fixer" scripts...'

failed_scripts=()
for script_name in \
    plasma-dolphin-fixer.sh \
    plasma-konsole-fixer.sh \
    plasma-krunner-fixer.sh \
    plasma-task-switcher-fixer.sh
do
    # One that fails does not keep the others from running
    "${script_dir}/${script_name}" || failed_scripts+=("$script_name")
done

if (( ${#failed_scripts[@]} > 0 )); then
    echo "Finished, but these scripts failed (see above): ${failed_scripts[*]}"
    exit 1
fi

echo "Finished."
