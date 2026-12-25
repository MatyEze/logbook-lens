# Changelog

Every release gets a section here, headed by the exact version that
`src/expedition_overlay/version.py` declares. `scripts/build_release.ps1`
extracts that section and hands it to Velopack as the release notes, so this
text is what users read on the GitHub release page and what the build refuses
to ship without.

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
