# PyInstaller spec for the Velopack release bundle.
#
# Velopack updates a directory, not a single file, so this is a --onedir build
# on purpose: a --onefile executable cannot be patched in place and would break
# delta releases. Build it through scripts\build_release.ps1, which publishes
# the self-contained OCR helper first.
#
# PyInstaller 6 puts everything except the launcher under "_internal/", so the
# bundled assets, reward dictionary and OCR helper are reached through
# sys._MEIPASS; expedition_overlay.resources resolves that layout and the
# source checkout with the same call. The licence files are the exception: they
# are copied to the bundle root, where a user can actually find them.

import shutil
import sys
from pathlib import Path

SPEC_ROOT = Path(SPECPATH).resolve()

# The product identity lives in one place; read it rather than repeat it, so a
# rename cannot leave the bundle and the running application disagreeing.
sys.path.insert(0, str(SPEC_ROOT / "src"))
from expedition_overlay.version import APP_ID  # noqa: E402 - needs the path above

# Folder name the frozen app looks the helper up in. Must match
# expedition_overlay.ocr.BUNDLED_HELPER_DIR.
BUNDLED_HELPER_DIR = "ocr-helper"
HELPER_PUBLISH_DIR = SPEC_ROOT / "tools" / "ExpeditionWindowsOcr" / "publish"

# Copied next to the launcher rather than into "_internal/". The bundle ships
# LGPL components (Qt through PySide6, pynput), so the licence and the
# third-party notices have to travel with the binary and be findable without
# opening an internals folder.
ROOT_DOCUMENTS = ("LICENSE", "THIRD-PARTY-NOTICES.md", "README.md")

if not (HELPER_PUBLISH_DIR / "ExpeditionWindowsOcr.exe").is_file():
    raise SystemExit(
        "The self-contained OCR helper is missing. Run:\n"
        "  dotnet publish tools/ExpeditionWindowsOcr -c Release -r win-x64 "
        "--self-contained true -o tools/ExpeditionWindowsOcr/publish"
    )


def windows_icon() -> str | None:
    """Derive a multi-size .ico from the Expedition Logbook PNG.

    Windows needs the ICO container, and it picks a different size for the
    taskbar, the Explorer list and Alt+Tab; supplying all of them avoids a
    blurry rescale. The source art is 64x64, so nothing is upscaled past it.

    Qt is already a dependency and can encode PNG, so the repository keeps a
    single source image instead of a hand-maintained binary icon. A failure
    here only costs the icon, never the build.
    """
    source = SPEC_ROOT / "assets" / "icons" / "ExpeditionLogbook5.png"
    target = SPEC_ROOT / "build" / f"{APP_ID}.ico"
    try:
        from PySide6.QtCore import QBuffer, Qt
        from PySide6.QtGui import QImage

        image = QImage(str(source))
        if image.isNull():
            return None

        frames = []
        native = min(image.width(), image.height())
        for size in sorted({16, 32, 48, native}):
            if size > native:
                continue
            scaled = image.scaled(
                size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation,
            )
            buffer = QBuffer()
            buffer.open(QBuffer.WriteOnly)
            if not scaled.save(buffer, "PNG"):
                return None
            frames.append((size, bytes(buffer.data())))
        if not frames:
            return None

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_ico_container(frames))
    except Exception:  # noqa: BLE001 - an icon is cosmetic, the build is not
        return None
    return str(target)


def _ico_container(frames) -> bytes:
    """Pack ``(size, png bytes)`` pairs into an ICO file.

    PNG-compressed icon entries are understood by every Windows version this
    tool supports, so the frames go in as-is: no BMP conversion, no palette.
    """
    import struct

    # 6-byte ICONDIR, then one 16-byte ICONDIRENTRY per frame.
    offset = 6 + 16 * len(frames)
    directory = bytearray(struct.pack("<HHH", 0, 1, len(frames)))
    for size, payload in frames:
        directory += struct.pack(
            "<BBBBHHII",
            # 0 encodes 256 in this field, which is why it is one byte wide.
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0,  # palette size: 0 for a true-colour image
            0,  # reserved
            1,  # colour planes
            32,  # bits per pixel
            len(payload),
            offset,
        )
        offset += len(payload)
    return bytes(directory) + b"".join(payload for _size, payload in frames)


a = Analysis(
    ["main.py"],
    pathex=[str(SPEC_ROOT / "src")],
    binaries=[],
    datas=[
        (str(SPEC_ROOT / "assets"), "assets"),
        (str(SPEC_ROOT / "data"), "data"),
        (str(HELPER_PUBLISH_DIR), BUNDLED_HELPER_DIR),
    ],
    # main.py imports velopack inside a try/except and the package pulls its
    # native module in dynamically, so both are named explicitly.
    hiddenimports=["velopack", "velopack.velopack"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_ID,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX is skipped: it corrupts some Qt plugins and Velopack's delta packages
    # are smaller against uncompressed files anyway.
    upx=False,
    # A tray application must not open a console window.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=windows_icon(),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_ID,
)

# COLLECT has already populated the bundle by the time this runs, so the
# licence documents are dropped in afterwards. Going through datas would bury
# them in "_internal/" instead.
BUNDLE_ROOT = Path(DISTPATH).resolve() / APP_ID
for document in ROOT_DOCUMENTS:
    source = SPEC_ROOT / document
    if not source.is_file():
        raise SystemExit(f"The bundle requires {document} at the repository root.")
    shutil.copy2(source, BUNDLE_ROOT / source.name)
