# Third-party components

The desktop application is distributed under GPL-3.0-or-later. It uses unmodified, dynamically linked Qt 6.11.3 libraries, PySide6 Essentials 6.11.3 and Shiboken6 6.11.3 under LGPL-3.0-only. The bundles include Qt Base (Core, GUI, Widgets, Network and platform plugins, plus D-Bus on macOS), Qt SVG and Qt Image Formats. The LGPL, the incorporated GPL text and upstream component attributions are under `licenses/qt`. You may replace the shared libraries with compatible builds and debug those modifications. On macOS, sign a modified local app again with `codesign --force --deep --sign - "/path/to/Tuner'sBay.app"`. [Qt licensing](https://www.qt.io/development/open-source-lgpl-obligations)

The packaged interpreter is CPython under the PSF license. PyInstaller 6.22.3 supplies the bootloader under GPL-2.0-or-later with its distribution exception. The Rust engine uses the crates pinned in `native/detector/Cargo.lock`. The two ASAP2 crates use MIT OR Apache-2.0. Their upstream texts are included under `licenses/a2lfile`. [a2lfile 3.5.1](https://github.com/DanielT/a2lfile/tree/v3.5.1) · [a2lmacros 3.5.0](https://github.com/DanielT/a2lfile/tree/v3.5.0) · [PyInstaller license](https://pyinstaller.org/en/stable/license.html)

The OLS map reader uses the 0BSD reference parser by Cristian Tabuyo. Its copyright and license are reproduced under `licenses/ols-parser`. [OLS parser source](https://github.com/jinglinsen/ols-parser/tree/c77616e8e4dbe8b4fd6a41828c6c3d63b22cf2c6)

The standalone KP importer includes the xdfkit command-line reader. Its source, license and version are supplied under `third-party/xdfkit` in the repository and `licenses/xdfkit` in the app. [xdfkit](https://github.com/nyetlabs/xdfkit)

The referenced product documentation is published by EVC electronic. The teaching image and screenshots of this application's interface can be reproduced locally. [EVC documentation](https://www.evc.de/en/download/down_winols.asp)

## Corresponding source for version 0.3.2

The release page provides the editor source and build scripts under **Source code**, alongside **TunersBay-0.3.2-dependency-sources.zip**. The latter contains the upstream source archives for the bundled Qt libraries and bindings, PyInstaller and the Rust crates pinned in Cargo.lock. The editor source and every desktop bundle also contain the xdfkit source and its vendored Go modules. Both downloads are available through the same release as the executables. [Download the 0.3.2 sources](https://github.com/acetuning/free-tuning-editor/releases/tag/v0.3.2)

The source archive manifest records upstream locations and SHA-256 digests. Qt Base contains its build system and bundled third-party source. PySide and Shiboken share the Qt for Python source tree. [Qt 6.11.3 sources](https://download.qt.io/archive/qt/6.11/6.11.3/submodules/) · [Qt for Python 6.11.3 sources](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.3-src/)
