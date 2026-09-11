# Third-party notices

Logbook Lens itself is MIT licensed; see `LICENSE`, including its
**Excluded assets** section for the Path of Exile artwork and the data
services.

This file lists the third-party components the project derives from, depends
on, or redistributes inside a release. A packaged release ships this file next
to the executable.

## Derived code

### PoENavi

- Author: Buri_Isono
- License: MIT (Copyright (c) 2026 Buri_Isono)
- Source: https://github.com/buri34/poenavi

The OCR helper, the reward-row detection and preprocessing, the cross-frame
confirmation rules and the overlay rendering are adapted from PoENavi's
Expedition price check. The MIT notice is reproduced at the top of `LICENSE`.

## Redistributed in a release

### PySide6 / Qt

- License: LGPL-3.0
- Full license text: https://www.gnu.org/licenses/lgpl-3.0.html
- Source for the Python bindings: https://pypi.org/project/PySide6/
- Source for Qt itself: https://code.qt.io

PySide6 and the Qt libraries it wraps are used under the LGPL-3.0. A release
ships Qt as separate, unmodified dynamic libraries (`Qt6*.dll` and the Qt
plugin folders under `_internal/PySide6/`), and the application is not
statically linked against them, so you may replace them with your own build of
the same Qt version. Neither PySide6 nor Qt has been modified.

### pynput

- License: LGPL-3.0
- Full license text: https://www.gnu.org/licenses/lgpl-3.0.html
- Source: https://github.com/moses-palmer/pynput

Used unmodified for the global hotkey. A release ships it as Python modules
inside the bundle, which you may replace with the upstream package of the same
version.

### urllib3

- License: MIT
- Source: https://github.com/urllib3/urllib3

Used unmodified for the poe.ninja HTTP requests.

### Velopack

- License: MIT
- Source: https://github.com/velopack/velopack

Provides the installer, the portable package and the in-place update
mechanism. A release ships the Velopack Python package and the Velopack
`Update.exe` stub.

### .NET runtime

- License: MIT
- Source: https://github.com/dotnet/runtime

The `ExpeditionWindowsOcr` helper, which wraps `Windows.Media.Ocr`, is
published self-contained, so a release redistributes the .NET 8 runtime
libraries inside `_internal/ocr-helper/`.

## Build tooling (not redistributed)

### PyInstaller

- License: GPL-2.0-or-later with the PyInstaller bootloader exception
- Source: https://github.com/pyinstaller/pyinstaller

Used to freeze the application. The exception explicitly permits distributing
the resulting bundle under the terms of your choice, and no PyInstaller source
code is included in a release beyond its bootloader, which the exception
covers.
