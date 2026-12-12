#!/usr/bin/env bash

# Runs install.sh in an empty environment with stub KDE and D-Bus commands.
# Nothing is installed and the desktop session is not touched: PATH holds only
# a stub folder, HOME is a temp folder and there is no D-Bus session address.
#
# Usage: install_sh_test.sh <repo path>

set -u

tests_path=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=sandbox_helpers.sh
source "${tests_path}/sandbox_helpers.sh"

sandbox_setup "install_sh_test" "${1:-}" "install.sh"

# Counts output lines that mention unloading; the installer prints exactly one
unload_line_count() {
    grep -c -i "unload" "${output_file}"
}

unloaded_text="copy of KWin script 'applicationswitcher' was unloaded"
not_loaded_text="KWin script 'applicationswitcher' was not loaded, nothing to unload"
not_unloaded_text="ould not unload KWin script 'applicationswitcher'"
gdbus_unload="gdbus call --session --dest org.kde.KWin --object-path /Scripting --method org.kde.kwin.Scripting.unloadScript applicationswitcher"
qdbus6_unload="qdbus6 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript applicationswitcher"
unexpected_text="unexpected reply from 'gdbus'"
gdbus_reconfigure="org.kde.KWin.reconfigure"
qdbus6_reconfigure="qdbus6 org.kde.KWin /KWin reconfigure"
any_unload="unloadScript"


sandbox_self_check


# unloadAfterInstall: KDE 6, gdbus reports the script was unloaded
make_sandbox unloadAfterInstall
unload_output="(true,)"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
check_order "kpackagetool6" "$(call_line "kpackagetool6 ")" \
    "kwriteconfig6" "$(call_line "kwriteconfig6 ")" \
    "gdbus unloadScript" "$(call_line "${gdbus_unload}")" \
    "gdbus reconfigure" "$(call_line "${gdbus_reconfigure}")"
output_has "${unloaded_text}" || problems+=("no unloaded line")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report unloadAfterInstall "${problems[@]}"


# notLoaded: gdbus reports the script was not loaded
make_sandbox notLoaded
unload_output="(false,)"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
output_has "${not_loaded_text}" || problems+=("no not-loaded line")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "$(call_line "kpackagetool6 ")" -gt 0 ] || problems+=("no kpackagetool6 call")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report notLoaded "${problems[@]}"


# unloadCallFails: the gdbus unload call exits non-zero
make_sandbox unloadCallFails
unload_output="Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown"
unload_status=1
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
output_has "${not_unloaded_text}" || problems+=("no could-not-unload line")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "$(call_line "kpackagetool6 ")" -gt 0 ] || problems+=("no kpackagetool6 call")
[ "${status}" -ne 124 ] || problems+=("timed out, the installer waited")
output_has "[y/N]" && problems+=("installer prompted")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report unloadCallFails "${problems[@]}"


# unexpectedReply: the gdbus unload call succeeds but prints something else
make_sandbox unexpectedReply
unload_output="(something else,)"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
output_has "${not_unloaded_text}" || problems+=("no could-not-unload line")
output_has "${unexpected_text}" || problems+=("no unexpected-reply reason")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "$(call_line "${gdbus_reconfigure}")" -gt 0 ] || problems+=("no reconfigure call")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report unexpectedReply "${problems[@]}"


# noDbusUtility: no D-Bus utility at all
make_sandbox noDbusUtility
add_stub kpackagetool6; add_stub kwriteconfig6
run_script 6
problems=()
output_has "${not_unloaded_text}" || problems+=("no could-not-unload line")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "$(call_line "kpackagetool6 ")" -gt 0 ] || problems+=("no kpackagetool6 call")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report noDbusUtility "${problems[@]}"


# fallbackUtility: only qdbus6 is present
make_sandbox fallbackUtility
unload_output="true"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub qdbus6
run_script 6
problems=()
check_order "kpackagetool6" "$(call_line "kpackagetool6 ")" \
    "kwriteconfig6" "$(call_line "kwriteconfig6 ")" \
    "qdbus6 unloadScript" "$(call_line "${qdbus6_unload}")" \
    "qdbus6 reconfigure" "$(call_line "${qdbus6_reconfigure}")"
output_has "${unloaded_text}" || problems+=("no unloaded line")
[ "$(unload_line_count)" -eq 1 ] || problems+=("not exactly one unload line")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report fallbackUtility "${problems[@]}"


# plasmaFive: KDE 5 path, gdbus reports the script was unloaded
make_sandbox plasmaFive
unload_output="(true,)"
add_stub kpackagetool5; add_stub kwriteconfig5; add_stub gdbus
run_script 5
problems=()
check_order "kpackagetool5" "$(call_line "kpackagetool5 ")" \
    "kwriteconfig5" "$(call_line "kwriteconfig5 ")" \
    "gdbus unloadScript" "$(call_line "${gdbus_unload}")" \
    "gdbus reconfigure" "$(call_line "${gdbus_reconfigure}")"
output_has "${unloaded_text}" || problems+=("no unloaded line")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report plasmaFive "${problems[@]}"


# upgradePath: kpackagetool6 --install fails, --upgrade succeeds
make_sandbox upgradePath
unload_output="(true,)"
install_status=1
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
check_order "kpackagetool6 --install" "$(call_line "kpackagetool6 --type=KWin/Script --install")" \
    "kpackagetool6 --upgrade" "$(call_line "kpackagetool6 --type=KWin/Script --upgrade")" \
    "kwriteconfig6" "$(call_line "kwriteconfig6 ")" \
    "gdbus unloadScript" "$(call_line "${gdbus_unload}")" \
    "gdbus reconfigure" "$(call_line "${gdbus_reconfigure}")"
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report upgradePath "${problems[@]}"


# installFailsNoUnload: both --install and --upgrade fail, so nothing is unloaded
make_sandbox installFailsNoUnload
unload_output="(true,)"
install_status=1
upgrade_status=1
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
[ "$(call_line "kpackagetool6 --type=KWin/Script --upgrade")" -gt 0 ] || problems+=("no --upgrade call")
[ "$(call_line "${any_unload}")" -eq 0 ] || problems+=("unloadScript was called")
[ "$(call_line "${gdbus_reconfigure}")" -eq 0 ] || problems+=("reconfigure was called")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report installFailsNoUnload "${problems[@]}"


# packageToolMissing: no kpackagetool6 at all, so nothing is unloaded
make_sandbox packageToolMissing
unload_output="(true,)"
add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
[ "$(call_line "${any_unload}")" -eq 0 ] || problems+=("unloadScript was called")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report packageToolMissing "${problems[@]}"


finish

# End of File #
