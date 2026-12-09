# Tuner'sBay — Free ECU Map Editor

Tuner'sBay is a free, open-source ECU calibration editor for **Windows and macOS**.

I started building it about two years ago as a personal coding project. I'd always wanted to make my own ECU map editor. My priorities have since shifted, so I'm sharing the source in the hope that someone else can learn from it, put it to good use, or take it further.

The included workshop lets you follow one value from a 3D surface to the two bytes that store it. You can try it with the example files before opening firmware of your own.

The editor runs offline. Python and Qt Widgets draw the graphs locally in a light, Windows Forms-inspired interface. On Windows the app uses Qt's Windows Vista widget style when available. A Rust engine scans ECU binary files for potential maps and reads calibration formats.

![The synthetic Load response map open in the native Windows editor](docs/images/workshop-windows.png)

## Download and run

Open **Releases** and choose the **0.3.2 preview**. Under **Assets**, the three platform ZIPs contain ready-to-run applications. GitHub's **Source code** archives contain the files used to build the editor. To verify a download, compare the SHA-256 digest of your ZIP with the matching filename in the release checksums. [Download Tuner'sBay](https://github.com/acetuning/free-tuning-editor/releases)

| Your computer | ZIP name ends in | After extraction |
| --- | --- | --- |
| Windows x64 | `Windows-x64.zip` | Choose **Extract All**, open the **TunersBay** folder and run **TunersBay.exe**. Keep the adjacent **_internal** folder with it. |
| Mac with Apple silicon | `macOS-Apple-Silicon.zip` | Expand the ZIP in Finder, move **Tuner'sBay.app** to **Applications** and open it. |
| Mac with an Intel processor | `macOS-Intel.zip` | Expand the Intel ZIP in Finder and open the same **Tuner'sBay.app** bundle. |

The standalone previews have been tested on Windows x64 and on a Mac with Apple silicon. The Intel build has also run on that Mac under Rosetta. **Apple menu → About This Mac** identifies your chip or processor. The macOS previews use ad-hoc signatures and ship without Apple notarization. If your Mac displays an alert, Apple's guide explains what each message means. [Opening downloaded apps on macOS](https://support.apple.com/en-us/102445)

## Try one edit

1. Open **File → Open teaching project** and select **Load response**. The first cell is **90.0** at **1,000 rpm** and a load breakpoint of **40**.
2. Double-click that cell, enter **91** and press **Enter**. In **Maps → Show map in hexdump**, choose **8 bit** and **Hex**. At file offset `0x82`, the bytes changed from `84 03` to `8E 03`. This map stores little-endian integers with a scale factor of 0.1.
3. Choose **Edit → Undo** to restore the value. Save a `.tbproj` project to keep the original binary, your edits and your map definitions together.

To try map recognition, open **Help → Open teaching files folder**, then open **Gallery.bin**. Its six synthetic tables appear as curves and surfaces in **Potential maps**. The workshop explains how to inspect a candidate, mark a range yourself and compare the result with a known definition. [English workshop](docs/workshop.md) · [Warsztat po polsku](docs/warsztat-pl.md)

Explore the three editing views from the workshop. [Hexdump and signal](docs/images/hexdump-windows.png) · [Binary 2D range](docs/images/binary-range.png) · [Potential map gallery](docs/images/potential-maps.png)

## What you can work on

| Task | Where to start |
| --- | --- |
| Find and define maps | Browse candidate shapes, inspect the hexdump or Binary 2D signal, and define rows, columns, axes, byte order and scaling. Explore similar tables and store verified definitions in a local SQLite map database. [Map editing and recognition](docs/maps.md) |
| Import calibration definitions | Read supported A2L/ASAP2 and DAMOS/DAMPAR descriptions, WinOLS KP map packs and OLS records, TunerPro XDF tables, and JSON map packs. The format guide lists supported layouts and address conventions. [Definition formats](docs/formats.md) |
| Use CSV map lists | Import supported WinOLS and ECM CSV exports. A compact list can supply map geometry while a full export can also describe its axes and conversion. [CSV examples and coverage](docs/map-csv.md) |
| Compare and transfer edits | Preview differences between originals and modified files, transfer corresponding map edits or apply supported patch formats. Export an edited binary or save the working project for later. [Importing changes](docs/import-changes.md) |
| Explore dyno estimates | Load the example airflow log and calculate estimated horsepower and torque from measured airflow and rpm. Both the equation and its assumptions are documented. [Dyno calculations](docs/dyno.md) |

## Run from source

The development setup uses **Python 3.11**, **Rust with Cargo**, and a native linker. On Windows, use the MSVC Rust toolchain with the C++ Build Tools and Windows SDK. On macOS, install the Xcode Command Line Tools. From a checkout or extracted source archive, create an environment for your platform.

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS**

```sh
python3.11 -m venv .venv
source .venv/bin/activate
```

**Both platforms**

```sh
python -m pip install -e ".[build]"
python scripts/build_engine.py
python scripts/build_kp.py --upstream-release
python -m tunersbay
```

The KP step downloads a pinned, SHA-256-verified reader for the host. To build it from the included source, install Go 1.26.4 or newer and use `python scripts/build_kp.py --from-source`. Initial dependency installation uses the network. The built editor reads and edits files locally.

Run the application and Rust tests from the repository root.

```sh
python -m pytest
cargo test --locked --manifest-path native/detector/Cargo.toml
```

To build a standalone app on the target operating system, run `python scripts/build_app.py`. The output is `dist/TunersBay/` on Windows and `dist/Tuner'sBay.app` on macOS. The standalone build compiles the bundled KP reader when Go is on your PATH, so an installed Go toolchain must be 1.26.4 or newer. With Go absent, the script downloads the verified reader. Use Python and Rust toolchains that match the intended Mac architecture.

## Take part

A small synthetic file that shows a missed map, a clearer explanation of an axis or a fix tested on another Mac can all help someone learn. The contribution guide explains how to share each one. [Contributing](CONTRIBUTING.md) · [Report an issue](https://github.com/acetuning/free-tuning-editor/issues/new/choose) · [Security reports](SECURITY.md) · [Release history](CHANGELOG.md)

You can use, modify, and share Tuner'sBay and its original teaching files under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`). If you distribute a modified version, make its corresponding source available to recipients under the GPL. Bundled libraries and readers carry their own notices. [Project license](LICENSE) · [Third-party notices](THIRD_PARTY.md)
