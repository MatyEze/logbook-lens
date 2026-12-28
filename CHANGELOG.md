# Changelog

Every release gets a section here, headed by the exact version that
`src/expedition_overlay/version.py` declares. `scripts/build_release.ps1`
extracts that section and hands it to Velopack as the release notes, so this
text is what users read on the GitHub release page and what the build refuses
to ship without.

## 0.4.2 - 2026-12-28

### Fixed

- **A silent hotkey now has an explanation.** When Path of Exile runs as
  administrator and Logbook Lens does not, Windows keeps the scan hotkey from
  working in the game, while **Scan now** in the tray menu still does. A
  warning box now says so every time the game is opened that way.
  Restart Logbook Lens as administrator to get the hotkey back.

## 0.4.1 - 2026-12-25

### Fixed

- **The green row is the most valuable one again.** A row marked `ex/each`
  was never highlighted, so a cheaper total could win. Such a row holds at
  least one unit, so it now competes with its unit price. It may still be
  worth more than shown.
- **Fewer `ex/each` rows.** Stack sizes that Windows misread in the game's
  font, mostly `1x`, are recognised more often.
- **No inflated totals.** A stack size above 1 is confirmed with a second
  read before it multiplies a price. This adds a fraction of a second to
  scans that contain stacks.

### Upgrading

Installed copies update themselves on the next start, or within two hours
through the **Update to v0.4.1 and restart** entry in the tray menu. You can
also press **Check for updates** in Settings.

## 0.4.0 - 2026-12-25

### What's new

- **Stack totals instead of unit prices.** A row now shows what the whole
  stack is worth: `2x Chaos Orb` at 13 ex each reads `26 ex`. The green
  highlight goes to the highest total.
- **An honest fallback.** When the stack size could not be read reliably, the
  row keeps the unit price and says so: `13 ex/each`. Those rows are never
  highlighted, so compare them yourself.
- **Stacks of ten.** Divine Orb and Chaos Orb are the only rewards that come
  in tens, so a `10x` that Windows misreads in front of them still counts as
  ten.

### Fixed

- The four Sagas (Vorana's, Medved's, Olroth's and Uhtred's) were marked
  *No poe.ninja price*. They are priced now.

### Upgrading

Installed copies update themselves on the next start, or within two hours
through the **Update to v0.4.0 and restart** entry in the tray menu. You can
also press **Check for updates** in Settings.

## 0.3.0 - 2026-12-25

### What's new

- **Pick your league from a list.** Settings now lists the leagues poe.ninja
  currently tracks. Choose **Custom…** to type any other name, such as a
  private league.
- **A warning when your league ends.** poe.ninja keeps serving the last prices
  of a finished league, so they silently go stale. Logbook Lens now tells you
  once per session and marks the league *(ended)* in Settings. It never
  switches league for you.
- **New installs start on the current league.** The first start picks the
  league poe.ninja lists first; without a connection it falls back to
  Standard.
- **Check for updates on demand.** A **Check for updates** button in Settings
  runs the same check as the two-hour poll and reports whether you are up to
  date or the check failed.

### Upgrading

Installed copies update themselves on the next start, or within two hours
through the **Update to v0.3.0 and restart** entry in the tray menu.

## 0.2.0 - 2026-09-11

### What's new

- **Scan feedback on screen.** A *Scanning rewards* plate appears above the
  reward region the moment you press the hotkey, and every reward row is
  outlined as soon as the reader finds it.
- **Failures you can actually see.** When a scan cannot finish, a red *Scan
  failed* plate says why for a few seconds, right over the game. Windows hides
  tray balloons while a game is fullscreen, so the plate is the channel that
  reaches you.
- **Every row gets an answer.** Rows the reader could not name are marked
  *Unrecognized*; rows poe.ninja does not price are marked *No poe.ninja
  price*. Nothing is dropped silently anymore.

### Upgrading

Installed copies update themselves on the next start, or within two hours
through the **Update to v0.2.0 and restart** entry in the tray menu.

## 0.1.0 - 2026-09-11

Initial release: Windows OCR reading of the Path of Exile 2 Expedition reward
window, poe.ninja prices drawn next to every reward, a self-updating installer
and a portable build.
