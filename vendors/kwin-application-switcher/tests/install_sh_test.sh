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

# Repo files that are not part of the package; install.sh must not install them
stray_entries=("tests" "tools" "install.sh" "uninstall.sh" "README.md" "package")

# Puts the rest of the repo next to install.sh, as in a git clone
add_repo_extras() {
    cp -R "${repo_path}/tests" "${repo_path}/tools" "${repo_copy}/"
    cp "${repo_path}/uninstall.sh" "${repo_path}/README.md" "${repo_copy}/"
    cp "${repo_path}"/application-switcher_v*.kwinscript "${repo_copy}/"
}

# Adds a problem for each package file missing from the installed folder and
# for each repo file found in it. Argument: the metadata file name expected.
check_installed_set() {
    local metadata_name="$1"
    local entry
    for entry in "${metadata_name}" "contents/code/main.js"; do
        [ -f "${installed}/${entry}" ] || problems+=("'${entry}' not installed")
    done
    for entry in "${stray_entries[@]}"; do
        [ -e "${installed}/${entry}" ] && problems+=("'${entry}' was installed")
    done
    local found
    for found in "${installed}"/*.kwinscript; do
        [ -e "${found}" ] && problems+=("'${found##*/}' was installed")
    done
}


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


# packageFilesOnly: in a full repo copy, kpackagetool6 is given the package
# folder and only the package files are installed
make_sandbox packageFilesOnly
add_repo_extras
unload_output="(true,)"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
check_installed_set "metadata.json"
[ "$(call_line "kpackagetool6 --type=KWin/Script --install ./package")" -gt 0 ] ||
    problems+=("kpackagetool6 --install was not given './package'")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report packageFilesOnly "${problems[@]}"


# packageFilesOnlyUpgrade: the --upgrade fallback is also given the package folder
make_sandbox packageFilesOnlyUpgrade
add_repo_extras
unload_output="(true,)"
install_status=1
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
check_installed_set "metadata.json"
[ "$(call_line "kpackagetool6 --type=KWin/Script --upgrade ./package")" -gt 0 ] ||
    problems+=("kpackagetool6 --upgrade was not given './package'")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report packageFilesOnlyUpgrade "${problems[@]}"


# packageFilesOnlyPlasmaFive: the same on the KDE 5 path
make_sandbox packageFilesOnlyPlasmaFive
add_repo_extras
unload_output="(true,)"
add_stub kpackagetool5; add_stub kwriteconfig5; add_stub gdbus
run_script 5
problems=()
check_installed_set "metadata.json"
[ "$(call_line "kpackagetool5 --type=KWin/Script --install ./package")" -gt 0 ] ||
    problems+=("kpackagetool5 --install was not given './package'")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report packageFilesOnlyPlasmaFive "${problems[@]}"


# legacyMetadata: only a metadata.desktop file in the package folder
make_sandbox legacyMetadata
add_repo_extras
rm "${repo_copy}/package/metadata.json"
printf '%s\n' "[Desktop Entry]" "Name=Application Switcher" \
    "X-KDE-PluginInfo-Name=applicationswitcher" "X-Plasma-API=javascript" > "${repo_copy}/package/metadata.desktop"
unload_output="(true,)"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
check_installed_set "metadata.desktop"
[ -e "${installed}/metadata.json" ] && problems+=("'metadata.json' was installed")
output_has "metadata.desktop' files are deprecated" || problems+=("no deprecation line")
[ "$(call_line "kwriteconfig6 --file kwinrc --group Plugins --key applicationswitcherEnabled true")" -gt 0 ] ||
    problems+=("no kwriteconfig6 call for 'applicationswitcher'")
[ "${status}" -eq 0 ] || problems+=("exit status ${status}")
report legacyMetadata "${problems[@]}"


# rootMetadataIgnored: a metadata.json in the repo root (the old layout) is
# not read when the package folder has no metadata file
make_sandbox rootMetadataIgnored
cp "${repo_path}/package/metadata.json" "${repo_copy}/"
rm "${repo_copy}/package/metadata.json"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
output_has "No suitable metadata file found in './package'" || problems+=("no missing-metadata line")
[ "$(call_line "kpackagetool6 ")" -eq 0 ] || problems+=("kpackagetool6 was called")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report rootMetadataIgnored "${problems[@]}"


# missingPackageFolder: no package folder, so nothing is installed
make_sandbox missingPackageFolder
rm -r "${repo_copy}/package"
add_stub kpackagetool6; add_stub kwriteconfig6; add_stub gdbus
run_script 6
problems=()
output_has "No KWin script folder found: './package' in '${repo_copy}'" || problems+=("no missing-folder line")
[ "$(call_line "kpackagetool6 ")" -eq 0 ] || problems+=("kpackagetool6 was called")
[ "$(call_line "kwriteconfig6 ")" -eq 0 ] || problems+=("kwriteconfig6 was called")
[ "${status}" -ne 0 ] || problems+=("exit status 0")
report missingPackageFolder "${problems[@]}"


finish

# End of File #
