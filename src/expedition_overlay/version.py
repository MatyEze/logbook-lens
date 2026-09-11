"""Single source of truth for the application identity and release channel.

``scripts/build_release.ps1`` reads ``__version__``, ``APP_ID`` and
``UPDATE_REPO_URL`` from this file, so each must stay a plain double-quoted
literal on one line.
"""

from __future__ import annotations

__version__ = "0.2.0"

# Product name, shown wherever a human reads it: window titles, the tray
# tooltip, notifications and the installer.
APP_NAME = "Logbook Lens"

# Velopack package id, and the name of the frozen executable. It is baked into
# the installer and into every release asset name, so changing it orphans the
# installs that are already out there.
APP_ID = "LogbookLens"

# GitHub repository the installed application polls for new releases. It MUST
# match the repository the release workflow uploads to, otherwise installed
# copies check a repository that never receives a release and silently never
# update.
UPDATE_REPO_URL = "https://github.com/MatyEze/logbook-lens"
