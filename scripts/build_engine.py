"""Build the native scanner and definition readers for the current host platform."""

from pathlib import Path
import os
import shutil
import subprocess


def main():
    root = Path(__file__).resolve().parents[1]
    crate = root / "native" / "detector"
    target = root / ".build" / "rust"
    executable = "tunersbay-engine" + (".exe" if os.name == "nt" else "")
    env = os.environ.copy()
    # Panic locations in dependency crates otherwise retain the builder's home directory.
    cargo_home = Path(env.get("CARGO_HOME", Path.home() / ".cargo")).resolve()
    encoded = env.get("CARGO_ENCODED_RUSTFLAGS")
    flags = encoded.split("\x1f") if encoded else env.get("RUSTFLAGS", "").split()
    flags.extend(
        [f"--remap-path-prefix={cargo_home}=cargo", f"--remap-path-prefix={root}=."]
    )
    if os.name == "nt":
        # MSVC normally embeds the helper's absolute PDB path in the PE debug directory.
        compiler = subprocess.check_output(["rustc", "-vV"], text=True)
        if any(
            line.startswith("host: ") and line.endswith("-msvc")
            for line in compiler.splitlines()
        ):
            flags.extend(["-C", "link-arg=/PDBALTPATH:%_PDB%"])
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--manifest-path",
            str(crate / "Cargo.toml"),
            "--target-dir",
            str(target),
        ],
        check=True,
        env=env,
    )
    package = root / "tunersbay" / "bin"
    package.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target / "release" / executable, package / executable)


if __name__ == "__main__":
    main()
