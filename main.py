"""Entry point for the Logbook Lens tray application."""

# Velopack must be the first thing that runs: on the start right after an
# update it finalizes the install and may restart the process, so nothing
# heavier than this may happen before it. A plain source checkout has no
# velopack package and needs none, hence the guarded import.
try:
    import velopack
except ImportError:  # pragma: no cover - development checkout without velopack
    pass
else:
    velopack.App().run()

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from expedition_overlay.app import run  # noqa: E402 - needs the path above

if __name__ == "__main__":
    raise SystemExit(run())
