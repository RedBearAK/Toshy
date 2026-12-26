#!/usr/bin/env bash
# Regenerates the two pywayland protocol module sets of the Polo provider from
# 'app/polo-provider/mate-appmenu-v1.xml', with the two pinned pywayland scanners, in a throwaway container:
#     app/polo-provider/protocols_scanner_0418/   folder per protocol (loads under pywayland 0.4.14 to 0.4.19)
#     app/polo-provider/protocols_scanner_0419/   single file per protocol (needs pywayland >= 0.4.19)
# Needs podman and network access (a Python image, Debian packages to build pywayland 0.4.18, PyPI).
# Environment (all optional):
#     TOSHY_PODMAN_FLAGS   extra global podman flags, e.g. "--root /some/storage --runroot /run/user/1000/x"
#     TOSHY_REGEN_IMAGE    the Python image to use (default docker.io/library/python:3.13-slim)
set -euo pipefail

OLD_VERSION=0.4.18
NEW_VERSION=0.4.19
IMAGE=${TOSHY_REGEN_IMAGE:-docker.io/library/python:3.13-slim}
read -r -a PODMAN_FLAGS <<< "${TOSHY_PODMAN_FLAGS:-}"

fail() { echo "regen-polo-protocols: FAILED: $*" >&2; exit 1; }
step() { echo "regen-polo-protocols: $*"; }
trap 'fail "command on line $LINENO exited with status $?"' ERR

command -v podman > /dev/null || fail "podman is not installed"
repo_dir=$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)
provider_dir="$repo_dir/app/polo-provider"
xml="$provider_dir/mate-appmenu-v1.xml"
[ -f "$xml" ] || fail "protocol source '$xml' not found"

work_dir=$(mktemp -d "${TMPDIR:-/tmp}/regen-polo-protocols.XXXXXX")
cleanup() { podman "${PODMAN_FLAGS[@]}" unshare rm -rf "$work_dir" 2>/dev/null || rm -rf "$work_dir"; }
trap cleanup EXIT
mkdir "$work_dir/in" "$work_dir/out"
cp "$xml" "$work_dir/in/"
step "source: '$xml' (sha256 $(sha256sum "$xml" | cut -d' ' -f1))"
step "podman flags: '${PODMAN_FLAGS[*]:-(podman defaults)}'; image: '$IMAGE'; work folder: '$work_dir'"

step "running the throwaway container (this installs build packages and both pywayland versions; a few minutes)"
podman "${PODMAN_FLAGS[@]}" run --rm \
    -v "$work_dir/in:/in:ro,Z" -v "$work_dir/out:/out:Z" \
    -e OLD_VERSION="$OLD_VERSION" -e NEW_VERSION="$NEW_VERSION" \
    "$IMAGE" bash -euo pipefail -c '
say() { echo "  container: $*"; }
say "installing what pywayland $OLD_VERSION needs to build (it has no wheel): gcc, libwayland-dev, pkg-config"
apt-get -qq update > /dev/null
DEBIAN_FRONTEND=noninteractive apt-get -qq install -y --no-install-recommends gcc libc6-dev libwayland-dev pkg-config > /dev/null
sha=$(sha256sum /in/mate-appmenu-v1.xml | cut -d" " -f1)
for version in "$OLD_VERSION" "$NEW_VERSION"; do
    label=protocols_scanner_$(echo "$version" | tr -d .)
    say "creating a venv with pywayland==$version"
    python3 -m venv "/tmp/venv-$version"
    "/tmp/venv-$version/bin/pip" install -q --disable-pip-version-check --no-cache-dir "pywayland==$version"
    actual=$("/tmp/venv-$version/bin/python" -I -c "import pywayland; print(pywayland.__version__)")
    [ "$actual" = "$version" ] || { echo "  container: pip installed pywayland $actual, not $version" >&2; exit 1; }
    say "running the pywayland $version scanner into '"'"'$label'"'"'"
    "/tmp/venv-$version/bin/python" -I -B -m pywayland.scanner -o "/out/$label" -i /in/mate-appmenu-v1.xml
    printf "pywayland scanner %s\nsource: mate-appmenu-v1.xml, sha256 %s\nDo not edit the generated files; regenerate with dev/protocols/regen-polo-protocols.sh\n" \
        "$version" "$sha" > "/out/$label/GENERATED_BY"
done
'

for label in protocols_scanner_0418 protocols_scanner_0419; do
    [ -f "$work_dir/out/$label/GENERATED_BY" ] || fail "the container did not write '$label'"
    if find "$work_dir/out/$label" -name __pycache__ | grep -q .; then fail "'$label' contains __pycache__"; fi
done
[ -f "$work_dir/out/protocols_scanner_0418/mate_appmenu_v1/__init__.py" ] || fail "0.4.18 set lacks its package"
[ -f "$work_dir/out/protocols_scanner_0419/mate_appmenu_v1.py" ] || fail "0.4.19 set lacks its module"

for label in protocols_scanner_0418 protocols_scanner_0419; do
    target="$provider_dir/$label"
    if [ -d "$target" ] && diff -r "$target" "$work_dir/out/$label" > /dev/null; then
        step "'$target' unchanged"
    else
        step "'$target' differs or is new; replacing it"
        [ -d "$target" ] && diff -r "$target" "$work_dir/out/$label" | head -20 || true
        rm -rf "$target"
        cp -r "$work_dir/out/$label" "$target"
        chmod -R u+rwX,go+rX,go-w "$target"
    fi
done
step "done"

# End of file #
