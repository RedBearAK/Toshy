#!/usr/bin/env bash

# Runs uninstall.sh in an empty environment with stub KDE and D-Bus commands.
# Nothing is removed and the desktop session is not touched: PATH holds only
# a stub folder, HOME is a temp folder and there is no D-Bus session address.
#
# Usage: uninstall_sh_test.sh <repo path>

set -u

tests_path=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=sandbox_helpers.sh
source "${tests_path}/sandbox_helpers.sh"

sandbox_setup "uninstall_sh_test" "${1:-}" "uninstall.sh"

unloaded_text="Successfully unloaded the KWin script."
not_loaded_text="The KWin script was already unloaded or does not exist."
# Bash prints a 'read -p' prompt only when stdin is a terminal, so with stdin
# from /dev/null the test looks for the line printed just before the prompt
# and for the message of the "no" answer that follows it
before_prompt_text="Uninstalling the script now may leave it active in memory until you log out."
declined_text="Try to unload the script manually"
failed_unload_text="ERROR: Failed to unload the KWin script."
gdbus_unload="gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.unloadScript applicationswitcher"
any_unload="unloadScript"
remove_six="kpackagetool6 --type=KWin/Script --remove applicationswitcher"
remove_five="kpackagetool5 --type=KWin/Script --remove applicationswitcher"

# Unload through one of the qdbus variants, then kpackagetool6 --remove
qdbus_fallback() {
    local scenario="$1"
    local utility="$2"
    make_sandbox "${scenario}"
    unload_output="true"
    add_stub kpackagetool6; add_stub "${utility}"
    run_script 6
    problems=()
    check_order "${utility} unloadScript" \
        "$(call_line "${utility} org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript applicationswitcher")" \
        "kpackagetool6 --remove" "$(call_line "${remove_six}")"
    output_has "${unloaded_text}" || problems+=("no unloaded line")
    output_has "${failed_unload_text}" && problems+=("failed-unload line printed")
    output_has "${before_prompt_text}" && problems+=("prompt reached")
    [ "${status}" -eq 0 ] || problems+=("exit status ${status}")
    report "${scenario}" "${problems[@]}"
}


sandbox_self_check


# fallbackUtility: only qdbus6 is present
qdbus_fallback fallbackUtility qdbus6

# fallbackUtilityQtSix: only qdbus-qt6 is present
qdbus_fallback fallbackUtilityQtSix qdbus-qt6


# firstChoice: gdbus is present and reports the script was unloaded
make_sandbox firstChoice
unload_output="(true,)"
add_stub kpackagetool6; add_stub gdbus; add_stub qdbus6
run_script 6
problems=()
check_order "gdbus unloadScript" "$(call_line "${gdbus_unload}")" \
    "kpackagetool6 --remove" "$(call_line "${remove_six}")"
[ "$(call_line "qdbus6 org.kde.KWin /Scripting")" -eq 0 ] || problems+=("qdbus6 used for the unload")
output_has "${unloaded_text}" || problems+=("no unloaded line")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report firstChoice "${problems[@]}"


# notLoaded: gdbus reports the script was not loaded
make_sandbox notLoaded
unload_output="(false,)"
add_stub kpackagetool6; add_stub gdbus
run_script 6
problems=()
output_has "${not_loaded_text}" || problems+=("no already-unloaded line")
[ "$(call_line "${remove_six}")" -gt 0 ] || problems+=("no kpackagetool6 --remove call")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report notLoaded "${problems[@]}"


# noUtilityPrompts: no D-Bus utility, so the uninstaller asks; with no answer
# on stdin it stops without removing anything and without hanging
make_sandbox noUtilityPrompts
add_stub kpackagetool6
run_script 6
problems=()
output_has "${before_prompt_text}" || problems+=("prompt not reached")
output_has "${declined_text}" || problems+=("no declined message")
[ "$(call_line "--remove")" -eq 0 ] || problems+=("kpackagetool6 --remove was called")
[ "${status}" -ne 124 ] || problems+=("timed out, the uninstaller waited")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report noUtilityPrompts "${problems[@]}"


# plasmaFive: KDE 5 path, only qdbus-qt5 is present
make_sandbox plasmaFive
unload_output="true"
add_stub kpackagetool5; add_stub qdbus-qt5
run_script 5
problems=()
check_order "qdbus-qt5 unloadScript" \
    "$(call_line "qdbus-qt5 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript applicationswitcher")" \
    "kpackagetool5 --remove" "$(call_line "${remove_five}")"
[ "$(call_line "${any_unload}")" -gt 0 ] || problems+=("no unloadScript call")
output_has "${unloaded_text}" || problems+=("no unloaded line")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report plasmaFive "${problems[@]}"


# rootMetadataIgnored: the script name comes from package/metadata.json; a
# metadata.json in the repo root (the old layout) is not read
make_sandbox rootMetadataIgnored
cp "${repo_path}/package/metadata.json" "${repo_copy}/"
rm "${repo_copy}/package/metadata.json"
unload_output="(true,)"
add_stub kpackagetool6; add_stub gdbus
run_script 6
problems=()
output_has "No suitable metadata file found in './package'" || problems+=("no missing-metadata line")
[ "$(call_line "${any_unload}")" -eq 0 ] || problems+=("unloadScript was called")
[ "$(call_line "--remove")" -eq 0 ] || problems+=("kpackagetool6 --remove was called")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report rootMetadataIgnored "${problems[@]}"


finish

# End of File #
