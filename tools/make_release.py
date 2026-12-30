#!/usr/bin/env python3
"""Builds the downloads for a Breezarr release.

    python tools/make_release.py            writes into ./dist
    python tools/make_release.py --out DIR  writes somewhere else

It makes, from what is committed in git (never from loose files in your folder):

    Breezarr-VERSION-Windows.zip              the program, README and licence. Nothing for the Raspberry Pi.
    Breezarr-VERSION-RaspberryPi.tar.gz       the program, the installer, the Pi guide, the SSH tunnel helper.
    Open_Breezarr_SSH_tunnel.bat              the helper on its own, for a Windows PC.

Every file in the repository has to be named below as belonging to a download or as development only, so a
new file cannot slip into (or out of) a release by accident. The tests check the result.
"""
import argparse
import gzip
import hashlib
import io
import re
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TUNNEL = "install/Open_Breezarr_SSH_tunnel.bat"

# What every download holds. A name ending in "/" means everything under that folder.
COMMON = ["breezarr.py", "breezarr/", "README.md", "LICENSE"]
# What only the Raspberry Pi download adds.
PI_ONLY = ["install/install.sh", TUNNEL, "docs/Raspberry-Pi.md"]
# Files that exist for the people who work on Breezarr and are in no download.
DEVELOPMENT = ["tests/", "tools/", ".gitignore", ".gitattributes"]

EXECUTABLE = {"install/install.sh"}          # these keep the "may be run" permission in the tar.gz
VERSION_PLACEHOLDER = "Breezarr-VERSION"     # the docs say this where the file name goes; the downloads get the real one
DOCS_WITH_FILE_NAMES = {"README.md", "docs/Raspberry-Pi.md"}


def git(*args, cwd=ROOT):
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, check=True)
    return done.stdout


def tracked_files(cwd=ROOT, ref="HEAD"):
    """Every file committed at ref, as repository-relative names with forward slashes."""
    out = git("ls-tree", "-r", "--name-only", "-z", ref, cwd=cwd)
    return sorted(name for name in out.decode("utf-8").split("\0") if name)


def covered(name, patterns):
    return any(name == p or (p.endswith("/") and name.startswith(p)) for p in patterns)


def check_every_file_is_placed(files):
    """Refuse to build if a committed file belongs to no download and is not marked development only."""
    known = COMMON + PI_ONLY + DEVELOPMENT
    stray = [f for f in files if not covered(f, known)]
    if stray:
        raise SystemExit("These files are not placed in any download. Add them to COMMON, PI_ONLY or DEVELOPMENT "
                         "in tools/make_release.py:\n  " + "\n  ".join(stray))


def version_of(cwd=ROOT, ref="HEAD"):
    text = git("show", f"{ref}:breezarr/__init__.py", cwd=cwd).decode("utf-8")
    found = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    if not found:
        raise SystemExit("Could not read __version__ from breezarr/__init__.py")
    return found.group(1)


def content_of(name, version, cwd=ROOT, ref="HEAD"):
    data = git("show", f"{ref}:{name}", cwd=cwd)
    if name in DOCS_WITH_FILE_NAMES:
        data = data.replace(VERSION_PLACEHOLDER.encode(), f"Breezarr-{version}".encode())
    if name.endswith(".bat"):
        # git keeps text files with plain line ends and only turns them into Windows ones when checking out
        # (see .gitattributes). Read straight from git, a batch file has to be converted here.
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def commit_time(cwd=ROOT, ref="HEAD"):
    """The commit's time, so building twice from one commit gives byte-identical files."""
    return int(git("show", "-s", "--format=%ct", ref, cwd=cwd).decode().strip())


def write_zip(path, version, names, cwd, ref, stamp):
    folder = f"Breezarr-{version}"
    # zip cannot store a time before 1980
    when = max(stamp, 315532800)
    date_time = time.gmtime(when)[:6]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            info = zipfile.ZipInfo(f"{folder}/{name}", date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, content_of(name, version, cwd, ref))


def write_tar_gz(path, version, names, cwd, ref, stamp):
    folder = f"Breezarr-{version}"
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        made = set()
        for name in names:
            parts = name.split("/")[:-1]
            for i in range(1, len(parts) + 1):          # folders first, so permissions are right
                d = f"{folder}/" + "/".join(parts[:i])
                if d not in made:
                    made.add(d)
                    info = tarfile.TarInfo(d)
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, stamp
                    tar.addfile(info)
            data = content_of(name, version, cwd, ref)
            info = tarfile.TarInfo(f"{folder}/{name}")
            info.size, info.mtime = len(data), stamp
            info.mode = 0o755 if name in EXECUTABLE else 0o644
            tar.addfile(info, io.BytesIO(data))
    with open(path, "wb") as out:
        with gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=stamp) as gz:
            gz.write(raw.getvalue())


def build(out_dir, cwd=ROOT, ref="HEAD", allow_dirty=False):
    """Make the three downloads in out_dir and return {name: path}."""
    if not allow_dirty and git("status", "--porcelain", cwd=cwd).strip():
        raise SystemExit("There are uncommitted changes. Commit them first: a release is built from what is committed.")
    files = tracked_files(cwd, ref)
    check_every_file_is_placed(files)
    version = version_of(cwd, ref)
    stamp = commit_time(cwd, ref)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    windows = [f for f in files if covered(f, COMMON)]
    pi = [f for f in files if covered(f, COMMON + PI_ONLY)]
    made = {}

    made["windows"] = out_dir / f"Breezarr-{version}-Windows.zip"
    write_zip(made["windows"], version, windows, cwd, ref, stamp)

    made["pi"] = out_dir / f"Breezarr-{version}-RaspberryPi.tar.gz"
    write_tar_gz(made["pi"], version, pi, cwd, ref, stamp)

    made["tunnel"] = out_dir / Path(TUNNEL).name
    made["tunnel"].write_bytes(content_of(TUNNEL, version, cwd, ref))
    return made


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the Breezarr downloads from what is committed in git.")
    parser.add_argument("--out", default=str(ROOT / "dist"), help="folder for the downloads (default: ./dist)")
    parser.add_argument("--allow-dirty", action="store_true", help="build even with uncommitted changes (they are not included)")
    args = parser.parse_args(argv)
    made = build(args.out, allow_dirty=args.allow_dirty)
    for path in made.values():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"{path.name}  {path.stat().st_size:>9} bytes  sha256 {digest}")


if __name__ == "__main__":
    sys.exit(main())
