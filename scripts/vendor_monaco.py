#!/usr/bin/env python3
"""Fetch and vendor the pinned Monaco distribution for offline runtime use.

Network access is required only for this one-time build/bootstrap step.
The desktop application itself serves the copied files from localhost.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

VERSION = "0.52.2"
ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src" / "codeagent" / "web" / "vendor" / "monaco"


def check_assets() -> bool:
    required = (
        TARGET / "vs" / "loader.js",
        TARGET / "vs" / "editor" / "editor.main.js",
        TARGET / "vs" / "base" / "worker" / "workerMain.js",
    )
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    if missing:
        print("Monaco assets are missing: " + ", ".join(missing), file=sys.stderr)
        return False
    print(f"Monaco {VERSION} is ready for offline use.")
    return True


def vendor(offline: bool = False) -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codeagent-monaco-", dir=TARGET.parent) as temporary:
        temp = Path(temporary)
        npm = shutil.which("npm.cmd") or shutil.which("npm")
        if not npm:
            raise RuntimeError("Node.js and npm are required only to vendor Monaco once.")
        npm_args = [npm, "pack", f"monaco-editor@{VERSION}", "--pack-destination", str(temp)]
        if offline:
            npm_args.append("--offline")
        command = ([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", subprocess.list2cmdline(npm_args)]
                   if os.name == "nt" else npm_args)
        try:
            result = subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError("Node.js and npm are required only to vendor Monaco once.") from exc
        archives = list(temp.glob("monaco-editor-*.tgz"))
        if not archives:
            raise RuntimeError(f"npm pack did not produce an archive: {result.stderr[-2000:]}")
        staging = temp / "vendor"
        staging.mkdir()
        with tarfile.open(archives[0], "r:gz") as archive:
            for member in archive.getmembers():
                name = PurePosixPath(member.name)
                if not name.is_relative_to(PurePosixPath("package/min/vs")):
                    continue
                relative = name.relative_to(PurePosixPath("package/min/vs"))
                if not relative.parts or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                    continue
                destination = staging / "vs" / Path(*relative.parts)
                destination.resolve().relative_to(staging.resolve())
                if member.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source = archive.extractfile(member)
                    if source is None:
                        raise RuntimeError(f"Could not read {member.name}")
                    with source, destination.open("wb") as output:
                        shutil.copyfileobj(source, output)
            license_member = archive.getmember("package/LICENSE")
            license_source = archive.extractfile(license_member)
            if license_source:
                with license_source, (staging / "LICENSE").open("wb") as output:
                    shutil.copyfileobj(license_source, output)
        required = (
            staging / "vs" / "loader.js",
            staging / "vs" / "editor" / "editor.main.js",
            staging / "vs" / "base" / "worker" / "workerMain.js",
        )
        if any(not path.is_file() for path in required):
            raise RuntimeError("The downloaded Monaco package is incomplete or has an unexpected layout.")
        (staging / "VERSION").write_text(VERSION + "\n", encoding="utf-8")
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        backup = TARGET.with_name("monaco.previous")
        if backup.exists():
            shutil.rmtree(backup)
        if TARGET.exists():
            TARGET.rename(backup)
        try:
            staging.rename(TARGET)
        except Exception:
            if backup.exists() and not TARGET.exists():
                backup.rename(TARGET)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    if not check_assets():
        raise RuntimeError("Monaco asset validation failed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the vendored assets without network access")
    parser.add_argument("--offline", action="store_true", help="use npm's local cache; never access the network")
    args = parser.parse_args()
    try:
        if args.check:
            return 0 if check_assets() else 1
        vendor(offline=args.offline)
    except (RuntimeError, subprocess.CalledProcessError, OSError, tarfile.TarError) as exc:
        print(f"Monaco vendor step failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
