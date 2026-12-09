"""Install the host's offline KP decoder, from vendored source or a pinned upstream release."""

import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import zipfile


VERSION = "0.1.7"
SOURCE_SHA256 = "a18bbdb88a6040bd5689062fd3930aac1a62bfed5b46c52231c0a0d5f052ba77"
RELEASE_SHA256 = {
    "windows-amd64": "1f69feb98efbe35d6cfa296763230c47c272f140e2cff2ac72d90326b2decafe",
    "macos-amd64": "3b686aa964e2a92d35f179e0705906733050af7518767f92476d917927b7e003",
    "macos-arm64": "d6c5c5412b2789aed28dabecc918df8c0cbd290fe11301bfbe0f3fe4d67aad39",
    "linux-amd64": "a63648d6ee8927ddd46504f18e1b8815e09707dbb6c1879351e6fe805d2c832b",
    "linux-arm64": "137dd2fe0f5c00ed048060781b2f67e04e89ca8e89725742f9f508ed3830476d",
}
ROOT = Path(__file__).resolve().parents[1]


def verify(data, expected):
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected:
        raise ValueError(f"xdfkit archive SHA-256 mismatch: {digest}")


def host_platform():
    system = {"win32": "windows", "darwin": "darwin", "linux": "linux"}.get(
        sys.platform, sys.platform
    )
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "x86_64": "amd64", "i386": "386", "i686": "386"}.get(
        machine, machine
    )
    return system, arch


def from_source(work, output):
    source = ROOT / "third-party/xdfkit" / f"xdfkit-{VERSION}-source.zip"
    data = source.read_bytes()
    verify(data, SOURCE_SHA256)
    with zipfile.ZipFile(BytesIO(data)) as archive:
        archive.extractall(work)
    goos, goarch = host_platform()
    env = dict(
        os.environ,
        CGO_ENABLED="0",
        GOPROXY="off",
        GOSUMDB="off",
        GOTOOLCHAIN="local",
        GOOS=goos,
        GOARCH=goarch,
    )
    subprocess.run(
        [
            "go",
            "build",
            "-mod=vendor",
            "-trimpath",
            "-buildvcs=false",
            "-ldflags",
            f"-s -w -X go.nyet.org/xdfkit/api.Version={VERSION}",
            "-o",
            str(output),
            "./cmd/xdfkit",
        ],
        cwd=work,
        env=env,
        check=True,
    )


def from_release(output):
    system, arch = host_platform()
    if system == "darwin":
        system = "macos"
    target = f"{system}-{arch}"
    if target not in RELEASE_SHA256:
        raise RuntimeError(
            f"No upstream binary for {target}. Install Go 1.26.4+ and use --from-source."
        )
    extension = "zip" if system == "windows" else "tar.gz"
    stem = f"xdfkit-{VERSION}-{target}"
    url = f"https://github.com/nyetlabs/xdfkit/releases/download/v{VERSION}/{stem}.{extension}"
    with urlopen(url, timeout=120) as response:
        data = response.read()
    verify(data, RELEASE_SHA256[target])
    entry = f"{stem}/{output.name}"
    if extension == "zip":
        with zipfile.ZipFile(BytesIO(data)) as archive:
            binary = archive.read(entry)
    else:
        with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
            binary = archive.extractfile(entry).read()
    output.write_bytes(binary)
    output.chmod(output.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--from-source",
        action="store_true",
        help="Build offline with Go 1.26.4 or newer",
    )
    source.add_argument(
        "--upstream-release",
        action="store_true",
        help="Download and verify the host release",
    )
    args = parser.parse_args()
    go = shutil.which("go")
    if args.from_source and not go:
        parser.error("--from-source needs Go 1.26.4+ on PATH")
    package = ROOT / "tunersbay/bin"
    package.mkdir(parents=True, exist_ok=True)
    name = "xdfkit.exe" if os.name == "nt" else "xdfkit"
    with TemporaryDirectory() as temp:
        work = Path(temp)
        binary = work / name
        if args.from_source or (go and not args.upstream_release):
            from_source(work, binary)
        else:
            from_release(binary)
        version = subprocess.check_output([str(binary), "version"], text=True).strip()
        if version != VERSION:
            raise RuntimeError(f"Expected xdfkit {VERSION}, got {version}")
        shutil.copy2(binary, package / name)
    print(f"Installed xdfkit {VERSION}: {package / name}")


if __name__ == "__main__":
    main()
