# Logbook Lens

[![Latest release](https://img.shields.io/github/v/release/MatyEze/logbook-lens?label=download&style=for-the-badge)](https://github.com/MatyEze/logbook-lens/releases/latest)

## Download

**[Download the installer (LogbookLens-win-Setup.exe)](https://github.com/MatyEze/logbook-lens/releases/latest/download/LogbookLens-win-Setup.exe)**

Double-click it, done. No Python, no .NET, no terminal. Prefer not to install
anything? Grab the
[portable zip](https://github.com/MatyEze/logbook-lens/releases/latest/download/LogbookLens-win-Portable.zip)
instead. All versions are on the
[Releases page](https://github.com/MatyEze/logbook-lens/releases).

Windows SmartScreen warns on the first run because the build is not code
signed: click **More info**, then **Run anyway**.

---

Reads the Path of Exile 2 Expedition reward window with Windows OCR and draws
the current poe.ninja price next to every reward, directly on top of the game.

Press the hotkey while the reward window is open. The tool captures the region
you configured once, reads the reward names, prices them, and shows one price
plate per row. The overlay disappears on its own when you close the window.

Prices are shown in Exalted Orbs for the whole stack, so a `2x` row at 13 ex
each reads `26 ex`. When the stack size could not be read reliably, the row
shows the price of one unit instead, marked `ex/each`, and may be worth more
than shown. The row with the highest value shown is highlighted in green, with
an `ex/each` row counted as a single unit.

## Installing a release

Both downloads above come from the
[Releases page](https://github.com/MatyEze/logbook-lens/releases):

- **`LogbookLens-win-Setup.exe`** - the normal choice. It installs per user,
  needs no administrator rights to do so, and adds a Start menu and desktop
  shortcut.
- **`LogbookLens-win-Portable.zip`** - unzip it anywhere and run
  `Logbook Lens.exe`. Nothing is written outside the folder and your settings.

A release bundles everything it needs: no Python, no .NET and no build step.
You still need the Windows OCR language pack for your client's language, as
described under [Requirements](#requirements).

The installed app keeps itself current. On every start it checks GitHub for a
newer release and, if one is waiting, installs it and restarts before you get
to use it, so you are never a version behind mid-session. While it runs it
re-checks every two hours, and this time only tells you: a **Update to
vX.Y.Z and restart** entry appears in the tray menu and a matching button
appears in **Settings...**, and nothing happens until you click one of them.
**Check for updates**, next to that button, runs the same check right away.
Windows hides tray notifications while a game is fullscreen, which is exactly
why the menu entry exists. The portable build updates the same way, in place.

The rest of this file is for running the tool from source.

## Requirements

- Windows 10 (build 19041) or newer. The OCR engine is `Windows.Media.Ocr`, so
  this tool is Windows only.
- **The Windows OCR language pack for your game client's language.** English is
  the default. Install it under
  *Settings > Time & language > Language & region > (your language) >
  Language options > Optional features > Optical character recognition*.
  Any Latin-script language pack works for an English client; the tool checks
  on startup and tells you if the pack is missing.
- Python 3.11 or newer.
- The .NET 8 SDK, once, to build the small OCR helper process.
- An English (or otherwise Latin-script) game client. The bundled reward
  dictionary holds English item names.

## Setup

```powershell
git clone https://github.com/MatyEze/logbook-lens
cd logbook-lens

python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# Build the Windows OCR helper (once).
powershell -ExecutionPolicy Bypass -File scripts\build_ocr_helper.ps1
```

The helper lands in
`tools\ExpeditionWindowsOcr\bin\Release\net8.0-windows10.0.19041.0\win-x64\ExpeditionWindowsOcr.exe`
and is found automatically. Verify your language pack directly if you want to:

```powershell
& .\tools\ExpeditionWindowsOcr\bin\Release\net8.0-windows10.0.19041.0\win-x64\ExpeditionWindowsOcr.exe --check en-US
# exit code 0 = the pack is installed, 3 = it is missing
```

Then start the tool:

```powershell
.venv\Scripts\python main.py
```

It runs in the system tray. Its menu has **Scan now**, **Set region**,
**Settings...** and **Quit**; double-clicking the tray icon also scans.

## First run

1. Start Path of Exile 2 and open an Expedition reward window.
2. Tray menu > **Set region**, then drag a rectangle around the reward list.
   Include the left and right edges of the cards, the top of the first card,
   and the empty space down to the inside bottom of the panel. Leave the panel
   title and its outer frame out. Press <kbd>Enter</kbd> to confirm.
3. Tray menu > **Settings...** and check the league. A first run picks
   the current challenge league; the list holds every league poe.ninja tracks
   right now, and **Custom…** lets you type any other name. A league that has
   ended is never switched for you: the tray says so once, and the list marks
   it **(ended)**, because poe.ninja keeps serving its last, frozen prices.
4. Open a reward window and press the hotkey.

The region is stored as a fraction of the client rectangle, so it survives a
resolution change.

## Hotkey

Default: <kbd>Alt</kbd>+<kbd>E</kbd>. Change it under **Settings...** by
pressing the combination you want. The hotkey is global, so it also works while
the game has focus.

If the hotkey does nothing in the game but **Scan now** in the tray menu works,
Path of Exile is probably running as administrator: Windows does not pass its
key presses on to a program without those rights. Run Logbook Lens as
administrator too, or start the game without administrator rights. A game
launched from an elevated Steam is elevated as well. The tool looks for this
every few seconds and shows a warning box each time the game is opened that way.

While the tool reads the window, a **Scanning rewards** plate sits over the
reward region, so a press that arrived is never mistaken for one that did not.
Every reward row the reader finds is outlined as soon as it is found, which is
how you can tell a row that has no price from a row that was never seen.
If the scan cannot finish - no region set, no capture, no prices - a red
**Scan failed** plate says why for a few seconds. The tray balloon still
carries the same message, but Windows hides balloons while the game runs
fullscreen, which is exactly why the plate is there.

## Configuration

Settings live in `%APPDATA%\logbook-lens\config.json`:

| Key | Meaning |
| --- | --- |
| `hotkey` | Scan hotkey, e.g. `alt+e` |
| `league` | poe.ninja league name, e.g. `Standard` |
| `league_custom` | `true` when the league was typed under **Custom…** |
| `ocr_language` | Windows OCR language tag, default `en-US` |
| `region` | Reward region as `left`/`top`/`right`/`bottom` fractions |
| `ocr_helper_path` | Optional path to a helper build elsewhere |
| `overlay.opacity` | Price plate opacity, `0.1`-`1.0` (text stays opaque) |
| `overlay.font_size` | Price text size |

`EXPEDITION_OCR_HELPER` overrides the helper path for one run.

## How a reward becomes a price

Every stage is allowed to answer "I do not know", and a row it cannot answer
for is marked with the reason instead of being given a price. A wrong price
is worse than a missing one.

1. Three frames are captured about 220 ms apart, so an animating panel cannot
   produce a single lucky misread.
2. Reward cards are found by brightness, which does not depend on the client
   language.
3. Each row is binarized, trimmed and rescaled to a fixed text height, then
   sent to the Windows OCR helper in memory.
4. The text is folded to lowercase alphanumerics and matched against the
   bundled reward names. A match is trusted only when it is clearly better than
   the runner-up, and never when a level or a parenthesized variant is missing.
5. A row is named only when two frames agree, or when exactly one frame read it
   exactly and no other frame disagreed. Rows nothing could read are retried
   once with three alternative preprocessings. The stack size needs two frames
   that read the same number next to the name and none that read another;
   otherwise it stays unknown and the row keeps its `ex/each` price. Sizes the
   panel never offers are rejected. A `10x`, even garbled as `lox`, is accepted
   only for Divine Orb and Chaos Orb, the rewards that come in tens. Any size
   above one is then read again from the alternative preprocessings: at least
   one must agree and none may read another number.
6. Confirmed names are priced against the poe.ninja PoE2 Currency Exchange
   overview (categories: Currency, Expedition, UncutGems, Runes, Verisium, Ritual),
   cached for 31 minutes, converted to Exalted Orbs per unit and multiplied by
   the stack size when it is known.
7. Whatever is left over is still shown: a row no name could be confirmed for
   is marked **Unrecognized**, and a confirmed reward the exchange does not
   list is marked **No poe.ninja price**. Both are red plates beside the row,
   in the same place as the prices, so nothing the reader saw disappears
   without a reason next to it.

## Updating the reward dictionary

`data/expedition_ocr_items.json` holds the English reward names, restricted to
the current Expedition reward pool. Rebuild it for a new league from an
official Trade API `items` snapshot:

```powershell
.venv\Scripts\python scripts\build_ocr_items.py `
    --en path\to\items_en.json `
    --league "Your League" `
    --output data\expedition_ocr_items.json
```

`--ja path\to\items_ja.json` optionally records the Japanese name of each
reward as a reference field; it is not used for matching. Names the panel
cannot drop are listed per league in
`data/expedition_ocr_excluded_items.json`.

## Development

```powershell
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

The domain layer (`matching.py`, `pricing.py`, `controller.py`, `config.py`,
`hotkeys.py`, `elevation.py`, `updater.py`, `resources.py`) has no Qt imports,
so it is tested without a screen. Qt lives in `capture.py`, `ocr.py`,
`overlay.py`, `region_dialog.py`, `settings_dialog.py` and `app.py`.

Running from source is a development build as far as the updater is concerned:
Velopack has no installation to update, so **Settings...** reports *Updates
unavailable (development build)* and no check is ever made.

## Building a release

Prerequisites, on top of the ones above:

- `.venv\Scripts\pip install -r requirements-dev.txt` (adds PyInstaller).
- The Velopack CLI: `dotnet tool install -g vpk`.

Then:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

That runs the test suite, publishes the OCR helper self-contained (so the
release needs no .NET runtime), freezes the app with PyInstaller in `--onedir`
mode, which is what Velopack requires to patch an install in place, and packs
the result into `Releases\`:

| Artifact | Purpose |
| --- | --- |
| `LogbookLens-win-Setup.exe` | Installer for new users |
| `LogbookLens-win-Portable.zip` | No-install copy |
| `LogbookLens-<version>-full.nupkg` | The package installed copies update to |

Add `-SkipTests` to skip the suite and `-Upload` to publish to GitHub Releases
(needs `VPK_TOKEN` or `GITHUB_TOKEN` with `contents: write`).

### Cutting a version

1. Bump `__version__` in `src\expedition_overlay\version.py`. It is the single
   source of truth: the build script reads the package version from it and the
   app reports it in the tray tooltip and in **Settings...**.
2. Add a `## <version> - <date>` section to `CHANGELOG.md`. The build script
   extracts it and passes it to Velopack, which publishes it as the GitHub
   release body, so a version without a section fails the build before it
   starts. Write it for the person reading the release page, not for the
   commit log.
3. Commit, then tag and push:

   ```powershell
   git tag v0.2.0
   git push origin v0.2.0
   ```

   Pushing a `v*` tag runs `.github\workflows\release.yml`, which builds on
   `windows-latest` and uploads the release. `ci.yml` runs the suite on every
   push and pull request.

`UPDATE_REPO_URL` in `version.py` is the repository installed copies poll for
updates. It **must** match the repository the release is uploaded to, otherwise
every install checks a repository that never receives a release and silently
never updates. Change it when you fork.

Release builds are not code-signed, so Windows SmartScreen warns on first run.

## Attribution

This tool is extracted from the Expedition reward price check in
[PoENavi](https://github.com/buri34/poenavi) by Buri_Isono, which is MIT
licensed (Copyright (c) 2026 Buri_Isono). The OCR helper, the row detection and
preprocessing, the cross-frame confirmation rules and the overlay rendering
come from that project; this repository adapts them for the English client and
packages them as a standalone tool. See `LICENSE`.

The Exalted Orb and Expedition Logbook icons under `assets/icons/` are Grinding
Gear Games artwork, used under their terms for a non-commercial community tool
to identify the in-game items they depict, and are **not** covered by the MIT
license.

Prices come from [poe.ninja](https://poe.ninja/). Item names come from the
official Path of Exile Trade API. Path of Exile is a trademark of Grinding Gear
Games; this project is not affiliated with them.

Library and runtime licenses, including the LGPL-3.0 notices for Qt/PySide6 and
pynput, are listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
