#!/usr/bin/env bash

# Runs every test for this repo: a syntax check of main.js, the Node harness
# for main.js, the sandboxed installer and uninstaller tests, and the check that
# the packaged .kwinscript file matches the tree. Works from any folder.
#
# Usage: ./tests/run_all.sh

tests_path=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo_path=$(dirname "${tests_path}")
main_js="${repo_path}/package/contents/code/main.js"

failed=()

echo "== Running: node --check '${main_js}'"
node --check "${main_js}" || failed+=("node --check")

echo "== Running: Node harness for main.js"
node "${tests_path}/main_js_harness.js" "${main_js}" || failed+=("main_js_harness.js")

echo "== Running: installer test"
bash "${tests_path}/install_sh_test.sh" "${repo_path}" || failed+=("install_sh_test.sh")

echo "== Running: uninstaller test"
bash "${tests_path}/uninstall_sh_test.sh" "${repo_path}" || failed+=("uninstall_sh_test.sh")

echo "== Running: package test"
bash "${tests_path}/package_test.sh" "${repo_path}" || failed+=("package_test.sh")

if [ "${#failed[@]}" -gt 0 ]; then
    echo "== FAILED: ${failed[*]}"
    exit 1
fi
echo "== All tests passed"
exit 0

# End of File #
