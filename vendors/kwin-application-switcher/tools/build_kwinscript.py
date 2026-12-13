#!/usr/bin/env python3

"""Build the packaged KWin script (.kwinscript) from the files in this repo.

The package is a zip archive holding only metadata.json, the files under
contents/ and LICENSE. In a git checkout the files under contents/ are the
tracked ones (as they are in the working tree), and any untracked file there is
named and left out; in a copy without git every file under contents/ is taken.
It is byte-for-byte reproducible: entries are stored uncompressed, in a fixed
order, with a fixed timestamp and fixed permissions.

Usage:
    ./tools/build_kwinscript.py                  write application-switcher_v<Version>.kwinscript
                                                 in the repo root and remove older versions there
    ./tools/build_kwinscript.py --output <file>  write the package to <file> and touch nothing else
"""

import argparse
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PACKAGE_PREFIX = "application-switcher_v"
PACKAGE_SUFFIX = ".kwinscript"
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644    # regular file, rw-r--r--
UNIX_SYSTEM = 3         # "created on Unix", so the mode bits are read the same everywhere


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def read_version(repo_root):
    metadata_path = repo_root / "metadata.json"
    if not metadata_path.is_file():
        fail(f"No metadata file found: '{metadata_path}'")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        fail(f"Cannot read metadata file '{metadata_path}': {err}")
    plugin = metadata.get("KPlugin") if isinstance(metadata, dict) else None
    version = plugin.get("Version") if isinstance(plugin, dict) else None
    if not isinstance(version, str) or not version.strip():
        fail(f"No 'KPlugin' > 'Version' value in '{metadata_path}'")
    return version.strip()


def git_tracked_contents(repo_root):
    """Return the tracked files under contents/ as archive names, or None outside a git checkout."""
    if shutil.which("git") is None:
        return None
    toplevel = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True)
    if toplevel.returncode != 0 or Path(toplevel.stdout.strip()).resolve() != repo_root.resolve():
        return None
    listing = subprocess.run(["git", "-C", str(repo_root), "ls-files", "-z", "--", "contents"],
                             capture_output=True)
    if listing.returncode != 0:
        fail(f"Cannot list the tracked files under '{repo_root / 'contents'}': "
             f"{listing.stderr.decode(errors='replace').strip()}")
    tracked = [name for name in listing.stdout.decode("utf-8").split("\0") if name]
    for name in tracked:
        if not (repo_root / name).is_file():
            fail(f"A tracked file is missing from the working tree: '{repo_root / name}'")
    return tracked


def package_entries(repo_root):
    """Return the archive names in their fixed order: metadata.json, contents/, LICENSE."""
    main_script = repo_root / "contents" / "code" / "main.js"
    if not main_script.is_file():
        fail(f"The KWin script is missing: '{main_script}'")
    license_path = repo_root / "LICENSE"
    if not license_path.is_file():
        fail(f"The license file is missing: '{license_path}'")
    contents_path = repo_root / "contents"
    files_on_disk = sorted(
        path.relative_to(repo_root).as_posix()
        for path in contents_path.rglob("*")
        if path.is_file()
    )
    tracked = git_tracked_contents(repo_root)
    if tracked is None:
        print(f"Not a git checkout, packaging every file under '{contents_path}'")
        contents_files = files_on_disk
    else:
        contents_files = sorted(tracked)
        tracked_set = set(tracked)
        for name in files_on_disk:
            if name not in tracked_set:
                print(f"Left out untracked file: '{repo_root / name}'")
    return ["metadata.json"] + contents_files + ["LICENSE"]


def build_package_bytes(repo_root, entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in entries:
            info = zipfile.ZipInfo(name, date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = UNIX_SYSTEM
            info.external_attr = FILE_MODE << 16
            archive.writestr(info, (repo_root / name).read_bytes())
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description="Build the packaged KWin script from this repo.")
    parser.add_argument("--output", metavar="FILE",
                        help="write the package to FILE and touch nothing else")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    version = read_version(repo_root)
    entries = package_entries(repo_root)
    package_bytes = build_package_bytes(repo_root, entries)

    if args.output:
        output_path = Path(args.output).resolve()
    else:
        output_path = repo_root / f"{PACKAGE_PREFIX}{version}{PACKAGE_SUFFIX}"

    output_path.write_bytes(package_bytes)
    print(f"Wrote package: '{output_path}'")

    if not args.output:
        for old_package in sorted(repo_root.glob(f"{PACKAGE_PREFIX}*{PACKAGE_SUFFIX}")):
            if old_package.resolve() != output_path:
                old_package.unlink()
                print(f"Removed old package: '{old_package}'")


if __name__ == "__main__":
    main()

# End of File #
