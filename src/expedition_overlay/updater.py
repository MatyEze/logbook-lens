"""Velopack update checks, kept free of Qt so they can run on a worker thread.

Velopack only works inside an installed application: constructing an
``UpdateManager`` from a source checkout raises ``RuntimeError``. That is the
normal development case, not an error, so :class:`AppUpdater` swallows it and
reports :attr:`AppUpdater.available` as ``False``. Every public method is safe
to call in that state and simply does nothing. In an installed copy the only
exception that leaves this module is :class:`UpdateCheckError`.

The manager is built lazily through an injectable factory so the tests can
drive the whole flow with a fake and never touch the real update channel.
"""

from __future__ import annotations

from dataclasses import dataclass

from .version import APP_ID, UPDATE_REPO_URL

__all__ = [
    "AppUpdater", "UpdateCheckError", "UpdateCheckResult", "default_manager_factory",
]


class UpdateCheckError(Exception):
    """The check itself failed; the message is Velopack's own short reason."""


@dataclass(frozen=True)
class UpdateCheckResult:
    """A pending release, decoupled from the Velopack object that found it.

    ``handle`` is the opaque Velopack ``UpdateInfo`` that must be handed back to
    :meth:`AppUpdater.download` and :meth:`AppUpdater.apply_and_restart`; the
    UI only ever reads ``version`` and ``notes``.
    """

    version: str
    notes: str = ""
    handle: object = None


def default_manager_factory():
    """Build a Velopack update manager for this application's GitHub releases.

    Raises ``RuntimeError`` when the process is not a Velopack installation and
    ``ImportError`` when the package is missing; :class:`AppUpdater` treats both
    as "updates unavailable".
    """
    import velopack

    source = velopack.GithubSource(
        UPDATE_REPO_URL, access_token=None, prerelease=False,
    )
    return velopack.UpdateManager(source)


class AppUpdater:
    """Check, download and apply releases, degrading to a no-op in development."""

    def __init__(self, manager_factory=None):
        self._factory = manager_factory or default_manager_factory
        self._manager = None
        self._unavailable_reason = ""
        try:
            self._manager = self._factory()
        except (RuntimeError, ImportError, OSError) as error:
            # Not installed through Velopack (the development case), or the
            # package is absent. Either way there is nothing to update.
            self._unavailable_reason = str(error) or type(error).__name__

    # -- state -------------------------------------------------------------

    @property
    def available(self) -> bool:
        """Whether this process can actually be updated in place."""
        return self._manager is not None

    @property
    def unavailable_reason(self) -> str:
        """Why updates are unavailable, or an empty string when they are."""
        return self._unavailable_reason

    @property
    def app_id(self) -> str:
        return APP_ID

    def current_version(self) -> str:
        """Return the installed version, or the packaged ``__version__``."""
        if self._manager is not None:
            try:
                version = self._manager.get_current_version()
            except Exception:  # noqa: BLE001 - a broken locator must not crash startup
                version = None
            if version:
                return str(version)
        from .version import __version__

        return __version__

    def is_portable(self) -> bool:
        if self._manager is None:
            return False
        try:
            return bool(self._manager.get_is_portable())
        except Exception:  # noqa: BLE001 - informational only
            return False

    def update_pending_restart(self) -> bool:
        """Whether a downloaded update is already staged for the next start."""
        if self._manager is None:
            return False
        try:
            return bool(self._manager.get_update_pending_restart())
        except Exception:  # noqa: BLE001 - informational only
            return False

    # -- update flow -------------------------------------------------------

    def check(self) -> UpdateCheckResult | None:
        """Return the pending release, or ``None`` when there is nothing newer.

        Raises :class:`UpdateCheckError` when the check fails: Velopack raises
        for no network and for a rate-limited or missing repository. It still
        returns ``None`` when a GitHub release lacks a readable release feed.
        """
        if self._manager is None:
            return None
        try:
            info = self._manager.check_for_updates()
        except Exception as error:  # noqa: BLE001 - the binding raises bare errors
            # Velopack appends its cause chain below the first line.
            reason = (str(error).splitlines() or [""])[0].strip()
            raise UpdateCheckError(reason or type(error).__name__) from error
        if info is None:
            return None
        return UpdateCheckResult(
            version=_asset_version(info), notes=_asset_notes(info), handle=info,
        )

    def download(self, result: UpdateCheckResult) -> bool:
        """Fetch the release's packages; return whether it succeeded."""
        if self._manager is None or result is None or result.handle is None:
            return False
        try:
            self._manager.download_updates(result.handle)
        except Exception:  # noqa: BLE001 - a failed download is retried next cycle
            return False
        return True

    def apply_and_restart(self, result: UpdateCheckResult) -> bool:
        """Install the downloaded release and restart; returns only on failure."""
        if self._manager is None or result is None or result.handle is None:
            return False
        try:
            self._manager.apply_updates_and_restart(result.handle)
        except Exception:  # noqa: BLE001 - the caller stays running and reports it
            return False
        return True


def _asset_version(info) -> str:
    asset = getattr(info, "TargetFullRelease", None)
    return str(getattr(asset, "Version", "") or "")


def _asset_notes(info) -> str:
    asset = getattr(info, "TargetFullRelease", None)
    return str(getattr(asset, "NotesMarkdown", "") or "")
