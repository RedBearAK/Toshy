#!/usr/bin/env bash

# Checks that the packaged KWin script (.kwinscript) in the repo root matches
# the tree: one package, named for the version in package/metadata.json, byte-identical
# to a fresh build, with only the expected files inside, and named in README.md.
# It also builds throwaway copies in its temp folder, one a git repo with an
# untracked file under package/contents/ and one without git, and checks both give the
# committed package. Needs Python 3 (python3) and git besides bash.
#
# Usage: package_test.sh <repo path>

set -u

repo_path="${1:-}"
if [ -z "${repo_path}" ] || [ ! -f "${repo_path}/tools/build_kwinscript.py" ]; then
    echo "usage: package_test.sh <repo path>  (no tools/build_kwinscript.py found in '${repo_path}')" >&2
    exit 2
fi
repo_path=$(cd "${repo_path}" && pwd)

if ! command -v python3 &> /dev/null; then
    echo "package_test: FAIL (this test needs Python 3, and 'python3' was not found)"
    exit 1
fi
if ! command -v git &> /dev/null; then
    echo "package_test: FAIL (this test needs git, and 'git' was not found)"
    exit 1
fi

build_tool="${repo_path}/tools/build_kwinscript.py"
rebuild_hint="rebuild it with: ./tools/build_kwinscript.py"

temp_root=$(mktemp -d "${TMPDIR:-/tmp}/package_test.XXXXXX") || exit 2
cleanup() {
    case "${temp_root}" in
        */package_test.*) rm -rf "${temp_root}" ;;
    esac
}
trap cleanup EXIT
# The build tool prints resolved paths, so the copies live under the resolved temp folder
temp_real=$(cd "${temp_root}" && pwd -P) || exit 2

failures=0
report() {
    local check="$1"
    shift
    if [ "$#" -eq 0 ]; then
        echo "${check}: PASS"
    else
        failures=$((failures + 1))
        echo "${check}: FAIL ($*)"
    fi
}

version=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["KPlugin"]["Version"])' \
    "${repo_path}/package/metadata.json") || version=""
expected_name="application-switcher_v${version}.kwinscript"
committed_package="${repo_path}/${expected_name}"


# onePackage: exactly one package in the repo root, named for the current version
shopt -s nullglob
packages=("${repo_path}"/application-switcher_v*.kwinscript)
shopt -u nullglob
if [ -z "${version}" ]; then
    report onePackage "no version found in package/metadata.json"
elif [ "${#packages[@]}" -ne 1 ]; then
    report onePackage "found ${#packages[@]} package files, expected only '${expected_name}'"
elif [ "${packages[0]}" != "${committed_package}" ]; then
    report onePackage "found '$(basename "${packages[0]}")', expected '${expected_name}'; ${rebuild_hint}"
else
    report onePackage
fi


# packageUpToDate: a fresh build is byte-identical to the committed package
fresh_package="${temp_root}/fresh.kwinscript"
if ! python3 "${build_tool}" --output "${fresh_package}" > /dev/null; then
    report packageUpToDate "the build tool failed"
elif [ ! -f "${committed_package}" ]; then
    report packageUpToDate "'${expected_name}' is missing; ${rebuild_hint}"
elif ! cmp -s "${fresh_package}" "${committed_package}"; then
    report packageUpToDate "'${expected_name}' is stale, it no longer matches the tree; ${rebuild_hint}"
else
    report packageUpToDate
fi


# reproducibleBuild: building twice gives identical bytes
second_package="${temp_root}/second.kwinscript"
if python3 "${build_tool}" --output "${second_package}" > /dev/null &&
        cmp -s "${fresh_package}" "${second_package}"; then
    report reproducibleBuild
else
    report reproducibleBuild "two builds from the same tree differ"
fi


# packageContents: only the expected entries, at the archive root, and main.js equals the tree's copy
contents_problem=$(python3 - "${repo_path}" "${committed_package}" <<'PYEOF'
import sys
import zipfile
from pathlib import Path

repo, package = Path(sys.argv[1]), Path(sys.argv[2])
source = repo / "package"
if not package.is_file():
    print(f"'{package.name}' is missing")
    sys.exit(0)
contents = sorted(p.relative_to(source).as_posix() for p in (source / "contents").rglob("*") if p.is_file())
expected = ["metadata.json"] + contents + ["LICENSE"]
with zipfile.ZipFile(package) as archive:
    names = archive.namelist()
    if names != expected:
        print(f"entries {names}, expected {expected}")
    elif archive.read("metadata.json") != (source / "metadata.json").read_bytes():
        print("metadata.json in the package differs from package/metadata.json")
    elif archive.read("contents/code/main.js") != (source / "contents/code/main.js").read_bytes():
        print("contents/code/main.js in the package differs from package/contents/code/main.js")
PYEOF
)
if [ -n "${contents_problem}" ]; then
    report packageContents "${contents_problem}"
else
    report packageContents
fi


# make_copy <folder>: copy the files the build tool reads into <folder>
make_copy() {
    local copy_path="$1"
    mkdir -p "${copy_path}" &&
        cp "${repo_path}/LICENSE" "${copy_path}/" &&
        cp -R "${repo_path}/package" "${repo_path}/tools" "${copy_path}/"
}


# untrackedLeftOut: in a git checkout, an untracked file under package/contents/ is named and left out
git_copy="${temp_real}/git_copy"
git_package="${temp_root}/git_copy.kwinscript"
git_output="${temp_root}/git_copy.log"
untracked_file="${git_copy}/package/contents/code/main.js.orig"
if ! make_copy "${git_copy}"; then
    report untrackedLeftOut "could not copy the repo files into '${git_copy}'"
elif ! { git -C "${git_copy}" init -q &&
        git -C "${git_copy}" add -- LICENSE package tools &&
        git -C "${git_copy}" -c user.name=tester -c user.email=tester@example.invalid \
            -c commit.gpgsign=false commit -q -m "Test copy"; } > /dev/null 2>&1; then
    report untrackedLeftOut "could not make a git repo in '${git_copy}'"
elif ! echo "editor backup" > "${untracked_file}"; then
    report untrackedLeftOut "could not write '${untracked_file}'"
elif ! python3 "${git_copy}/tools/build_kwinscript.py" --output "${git_package}" > "${git_output}" 2>&1; then
    report untrackedLeftOut "the build tool failed: $(cat "${git_output}")"
elif ! cmp -s "${git_package}" "${committed_package}"; then
    report untrackedLeftOut "the package built from the git copy differs from '${expected_name}'"
elif ! grep -q -F -- "Left out untracked file: '${untracked_file}'" "${git_output}"; then
    report untrackedLeftOut "the build tool did not name '${untracked_file}' as left out"
elif python3 -c 'import sys, zipfile; sys.exit(any(n.endswith("main.js.orig") for n in zipfile.ZipFile(sys.argv[1]).namelist()))' \
        "${git_package}"; then
    report untrackedLeftOut
else
    report untrackedLeftOut "the package holds 'main.js.orig'"
fi


# exportStillBuilds: a copy without git is packaged from every file under package/contents/
export_copy="${temp_real}/export_copy"
export_package="${temp_root}/export_copy.kwinscript"
export_output="${temp_root}/export_copy.log"
if ! make_copy "${export_copy}"; then
    report exportStillBuilds "could not copy the repo files into '${export_copy}'"
elif ! python3 "${export_copy}/tools/build_kwinscript.py" --output "${export_package}" > "${export_output}" 2>&1; then
    report exportStillBuilds "the build tool failed: $(cat "${export_output}")"
elif ! cmp -s "${export_package}" "${committed_package}"; then
    report exportStillBuilds "the package built from the exported copy differs from '${expected_name}'"
elif ! grep -q -F -- "Not a git checkout, packaging every file under '${export_copy}/package/contents'" "${export_output}"; then
    report exportStillBuilds "the build tool did not say it packaged a copy without git"
else
    report exportStillBuilds
fi


# readmeNamesPackage: README.md mentions the current package file name
if grep -q -F -- "${expected_name}" "${repo_path}/README.md"; then
    report readmeNamesPackage
else
    report readmeNamesPackage "README.md does not mention '${expected_name}'"
fi


if [ "${failures}" -gt 0 ]; then
    echo "package_test: ${failures} check(s) failed"
    exit 1
fi
echo "package_test: all checks passed"
exit 0

# End of File #
