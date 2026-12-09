import sys
from pathlib import Path

root = Path(SPECPATH)
assets = root / "tunersbay" / "assets"
mac = sys.platform == "darwin"
suffix = ".exe" if sys.platform == "win32" else ""
helpers = [(str(root/"tunersbay"/"bin"/(name+suffix)), "tunersbay/bin")
           for name in ("tunersbay-engine","xdfkit")]
assets_to_ship = [
    (str(assets/"icon.png"), "tunersbay/assets"),
    (str(root/"docs"), "docs"),
    (str(root/"examples"), "examples"),
    (str(root/".build"/"notices"), "licenses"),
    (str(root/"third-party"/"xdfkit"), "licenses/xdfkit"),
    (str(root/"LICENSE"), "."),
    (str(root/"THIRD_PARTY.md"), "."),
]
analysis = Analysis([str(root/"launch.py")], pathex=[str(root)],
    binaries=helpers,
    datas=assets_to_ship, hiddenimports=[], excludes=["tkinter","unittest","pytest"])
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="TunersBay",
          console=False, upx=False, icon=str(assets/("icon.icns" if mac else "icon.ico")))
folder = COLLECT(exe, analysis.binaries, analysis.datas, name="TunersBay", upx=False)
if mac:
    app = BUNDLE(folder, name="Tuner'sBay.app", icon=str(assets/"icon.icns"),
        bundle_identifier="community.tunersbay.editor",
        info_plist={"CFBundleDisplayName":"Tuner'sBay", "CFBundleShortVersionString":"0.3.2",
                    "CFBundleVersion":"6", "NSHighResolutionCapable":True,
                    "CFBundleDocumentTypes":[{
                        "CFBundleTypeName":"Tuner'sBay project","CFBundleTypeRole":"Editor",
                        "LSItemContentTypes":["community.tunersbay.project"]
                    }],
                    "UTExportedTypeDeclarations":[{
                        "UTTypeIdentifier":"community.tunersbay.project","UTTypeDescription":"Tuner'sBay project",
                        "UTTypeConformsTo":["public.data"],
                        "UTTypeTagSpecification":{"public.filename-extension":["tbproj"]}
                    }]})
