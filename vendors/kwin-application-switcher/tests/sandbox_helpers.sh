#!/usr/bin/env bash

# Shared sandbox for the installer and uninstaller tests. Sourced, not run.
#
# A script under test runs in an empty environment (env -i) whose PATH holds
# only a stub folder: symlinks to the few real tools the scripts need, plus
# stub KDE and D-Bus commands that log their arguments to a call log and print
# canned output. HOME is a temp folder and there is no D-Bus session address,
# so nothing is installed and the desktop session is not touched.

# Real tools that install.sh and uninstall.sh call (everything else is a bash builtin)
real_tools=("bash" "grep" "sed" "sleep" "cut")

failures=0

# Checks the repo argument and creates the temp folder for all scenarios.
# Arguments: test name, repo path, name of the script under test
sandbox_setup() {
    test_name="$1"
    repo_path="$2"
    script_file="$3"
    if [ -z "${repo_path}" ] || [ ! -f "${repo_path}/${script_file}" ]; then
        echo "usage: ${test_name}.sh <repo path>  (no ${script_file} found in '${repo_path}')" >&2
        exit 2
    fi
    repo_path=$(cd "${repo_path}" && pwd)
    sandbox_root=$(mktemp -d "${TMPDIR:-/tmp}/${test_name}.XXXXXX") || exit 2
    trap sandbox_cleanup EXIT
}

sandbox_cleanup() {
    case "${sandbox_root:-}" in
        */"${test_name}".*) rm -rf "${sandbox_root}" ;;
    esac
}

# Builds a fresh sandbox for one scenario: stub bin, home, and a copy of the package
make_sandbox() {
    local scenario="$1"
    sandbox="${sandbox_root}/${scenario}"
    bin="${sandbox}/bin"
    home="${sandbox}/home"
    package="${sandbox}/package"
    call_log="${sandbox}/calls.log"
    output_file="${sandbox}/output.txt"
    mkdir -p "${bin}" "${home}" "${package}"
    : > "${call_log}"
    : > "${output_file}"
    cp "${repo_path}/${script_file}" "${repo_path}/metadata.json" "${package}/"
    local tool real_path
    for tool in "${real_tools[@]}"; do
        real_path=$(type -P "${tool}") || { echo "ABORT: real tool '${tool}' not found" >&2; exit 2; }
        ln -s "${real_path}" "${bin}/${tool}"
    done
    # Canned behaviour, changed by each scenario before add_stub
    unload_output=""
    unload_status=0
    install_status=0
    upgrade_status=0
    remove_status=0
    status=0
}

# Writes a stub that logs its name and arguments and returns the canned result
add_stub() {
    local name="$1"
    cat > "${bin}/${name}" <<EOF
#!${bin}/bash
printf '%s\n' "${name} \$*" >> '${call_log}'
case "\$*" in
    *unloadScript*) printf '%s\n' '${unload_output}'; exit ${unload_status} ;;
    *--install*) exit ${install_status} ;;
    *--upgrade*) exit ${upgrade_status} ;;
    *--remove*) exit ${remove_status} ;;
esac
exit 0
EOF
    chmod +x "${bin}/${name}"
}

# Runs the script under test in the sandbox; stdin is /dev/null and a timeout
# stops any wait (exit status 124 then means the script waited)
run_script() {
    local kde_version="$1"
    ( cd "${package}" && timeout 10 env -i PATH="${bin}" HOME="${home}" KDE_SESSION_VERSION="${kde_version}" \
        "${bin}/bash" "./${script_file}" < /dev/null > "${output_file}" 2>&1 )
    status=$?
}

# Sandbox self-check: inside the same env -i environment the KDE and D-Bus
# tools must resolve to the stub folder or to nothing
sandbox_self_check() {
    local stub_set tool resolved
    for stub_set in "all" "none"; do
        make_sandbox "selfCheck_${stub_set}"
        if [ "${stub_set}" = "all" ]; then
            add_stub kpackagetool6
            add_stub gdbus
            add_stub qdbus6
        fi
        for tool in kpackagetool6 gdbus qdbus6; do
            resolved=$(env -i PATH="${bin}" HOME="${home}" "${bin}/bash" -c "command -v ${tool}")
            echo "selfCheck ${stub_set}: ${tool} -> '${resolved}'"
            case "${resolved}" in
                "" | "${bin}/"*) ;;
                *)
                    echo "ABORT: '${tool}' resolves outside the stub folder: '${resolved}'" >&2
                    exit 2
                    ;;
            esac
        done
    done
}

# Line number of the first call log line containing the text, or 0
call_line() {
    local found
    found=$(grep -n -m 1 -F -- "$1" "${call_log}" | cut -d: -f1)
    echo "${found:-0}"
}

output_has() {
    grep -q -F -- "$1" "${output_file}"
}

# Checks that the named call log lines exist and come in the given order.
# Arguments: pairs of a label and a line number from call_line.
check_order() {
    local previous_label="" previous_line=0
    while [ "$#" -ge 2 ]; do
        if [ "$2" -eq 0 ]; then
            problems+=("no $1 call")
        elif [ "$2" -le "${previous_line}" ]; then
            problems+=("$1 not after ${previous_label}")
        fi
        if [ "$2" -gt 0 ]; then
            previous_label="$1"
            previous_line="$2"
        fi
        shift 2
    done
}

# Prints the PASS or FAIL line for a scenario; the problems are the arguments
report() {
    local scenario="$1"
    shift
    if [ "$#" -eq 0 ]; then
        echo "${scenario}: PASS"
    else
        failures=$((failures + 1))
        local joined
        joined=$(printf '%s; ' "$@")
        echo "${scenario}: FAIL (${joined%; })"
        echo "    exit status: ${status}"
        sed 's/^/    output: /' "${output_file}"
        sed 's/^/    call: /' "${call_log}"
    fi
}

# Prints the summary line and exits non-zero if any scenario failed
finish() {
    if [ "${failures}" -gt 0 ]; then
        echo "${test_name}: ${failures} scenario(s) failed"
        exit 1
    fi
    echo "${test_name}: all scenarios passed"
    exit 0
}

# End of File #
