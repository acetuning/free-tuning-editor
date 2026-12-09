"""Produce a local standalone distribution on Windows or macOS."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from importlib.metadata import distribution

from build_engine import main as build_engine


def build_notices(root):
    out = root / ".build" / "notices"
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "LICENSE", out / "GPL-3.0.txt")
    for package in ("qt", "a2lfile", "ols-parser"):
        shutil.copytree(root / "third-party" / package, out / package, dirs_exist_ok=True)
    licenses = []
    for package in ["PySide6-Essentials", "shiboken6", "PyInstaller"]:
        dist = distribution(package)
        licenses.append(
            f"{dist.metadata['Name']} {dist.version}: {dist.metadata.get('License-Expression') or dist.metadata.get('License')}"
        )
        for item in dist.files or []:
            if "licenses" in item.parts or item.name.lower() in {
                "copying.txt",
                "license.txt",
                "copying",
                "license",
            }:
                path = Path(dist.locate_file(item))
                if path.is_file():
                    dest = out / package / Path(*item.parts[1:])
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)
    pylicense = Path(os.__file__).resolve().parents[1] / "LICENSE.txt"
    if not pylicense.exists():
        pylicense = Path(os.__file__).parent / "LICENSE.txt"
    if pylicense.exists():
        shutil.copyfile(pylicense, out / "Python-LICENSE.txt")
    metadata = subprocess.check_output(
        [
            "cargo",
            "metadata",
            "--locked",
            "--format-version",
            "1",
            "--manifest-path",
            str(root / "native/detector/Cargo.toml"),
        ],
        text=True,
        encoding="utf-8",
    )
    for package in json.loads(metadata)["packages"]:
        if not package["source"]:
            continue
        name, version = package["name"], package["version"]
        licenses.append(
            f"{name} {version}: {package['license'] or 'see bundled notice'}"
        )
        source = Path(package["manifest_path"]).parent
        for file in source.iterdir():
            if file.is_file() and file.name.upper().startswith(
                ("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE", "UNLICENSE")
            ):
                dest = out / f"{name}-{version}" / file.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, dest)
    (out / "COMPONENTS.txt").write_text("\n".join(licenses) + "\n", encoding="utf-8")


def main():
    root = Path(__file__).resolve().parents[1]
    build_engine()
    subprocess.run(
        [sys.executable, str(root / "scripts" / "build_kp.py")], cwd=root, check=True
    )
    build_notices(root)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(root / "dist"),
            "--workpath",
            str(root / ".build" / "bundle"),
            str(root / "TunersBay.spec"),
        ],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
