"""Behavioural checks for the Velopack wrapper, driven by a fake manager.

The real manager can only exist inside an installed application, so every test
here injects a stand-in. The one case that uses the production factory is the
development case, which is exactly what a test run is.
"""

import pytest

from expedition_overlay.updater import AppUpdater, UpdateCheckError, UpdateCheckResult
from expedition_overlay.version import APP_ID, __version__


class FakeAsset:
    def __init__(self, version, notes=""):
        self.Version = version
        self.NotesMarkdown = notes


class FakeInfo:
    def __init__(self, version, notes=""):
        self.TargetFullRelease = FakeAsset(version, notes)


class FakeManager:
    """Records the calls an update cycle makes, in order."""

    def __init__(self, info=None, version="0.1.0", raises=None):
        self.info = info
        self.version = version
        self.raises = raises
        self.calls = []

    def check_for_updates(self):
        self.calls.append("check")
        if self.raises is not None:
            raise self.raises
        return self.info

    def download_updates(self, info):
        self.calls.append(("download", info))

    def apply_updates_and_restart(self, info):
        self.calls.append(("apply", info))

    def get_current_version(self):
        return self.version

    def get_is_portable(self):
        return True

    def get_update_pending_restart(self):
        return False


def updater_for(manager) -> AppUpdater:
    return AppUpdater(manager_factory=lambda: manager)


def test_a_development_run_reports_updates_as_unavailable():
    updater = AppUpdater()

    assert updater.available is False
    assert updater.unavailable_reason
    assert updater.current_version() == __version__
    assert updater.app_id == APP_ID


def test_every_call_is_a_no_op_when_updates_are_unavailable():
    updater = AppUpdater()
    result = UpdateCheckResult(version="9.9.9", handle=object())

    assert updater.check() is None
    assert updater.download(result) is False
    assert updater.apply_and_restart(result) is False
    assert updater.is_portable() is False
    assert updater.update_pending_restart() is False


@pytest.mark.parametrize("error", [RuntimeError("not installed"), ImportError("no pkg")])
def test_a_factory_that_cannot_build_a_manager_degrades_instead_of_raising(error):
    def factory():
        raise error

    updater = AppUpdater(manager_factory=factory)

    assert updater.available is False
    assert updater.unavailable_reason == str(error)


def test_a_check_reports_the_target_version_and_its_notes():
    manager = FakeManager(info=FakeInfo("1.2.3", notes="- faster scans"))
    updater = updater_for(manager)

    result = updater.check()

    assert updater.available is True
    assert result.version == "1.2.3"
    assert result.notes == "- faster scans"
    assert result.handle is manager.info
    assert manager.calls == ["check"]


def test_no_pending_release_is_reported_as_no_result():
    manager = FakeManager(info=None)

    assert updater_for(manager).check() is None


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        # The shapes velopack 1.2.0 really raises.
        (
            RuntimeError("Network error: Http error: http status: 403"),
            "Network error: Http error: http status: 403",
        ),
        (
            RuntimeError("Json error: expected value\n\nCaused by:\n    expected value"),
            "Json error: expected value",
        ),
        (RuntimeError(), "RuntimeError"),
    ],
)
def test_a_failing_check_is_told_apart_from_no_release(error, reason):
    updater = updater_for(FakeManager(raises=error))

    with pytest.raises(UpdateCheckError) as failure:
        updater.check()

    assert str(failure.value) == reason
    assert updater.available is True, "a failed check must not disable the updater"


def test_download_and_apply_pass_the_velopack_handle_straight_through():
    manager = FakeManager(info=FakeInfo("2.0.0"))
    updater = updater_for(manager)
    result = updater.check()

    assert updater.download(result) is True
    assert updater.apply_and_restart(result) is True
    assert manager.calls == [
        "check", ("download", manager.info), ("apply", manager.info),
    ]


def test_a_result_without_a_handle_is_never_downloaded_or_applied():
    manager = FakeManager(info=FakeInfo("2.0.0"))
    updater = updater_for(manager)
    result = UpdateCheckResult(version="2.0.0")

    assert updater.download(result) is False
    assert updater.apply_and_restart(result) is False
    assert manager.calls == []


def test_a_failing_download_or_restart_is_reported_as_a_false_result():
    manager = FakeManager(info=FakeInfo("2.0.0"))

    def fail(_info):
        raise RuntimeError("the package is corrupt")

    manager.download_updates = fail
    manager.apply_updates_and_restart = fail
    updater = updater_for(manager)
    result = updater.check()

    assert updater.download(result) is False
    assert updater.apply_and_restart(result) is False


def test_the_installed_version_wins_over_the_packaged_constant():
    updater = updater_for(FakeManager(info=None, version="3.4.5"))

    assert updater.current_version() == "3.4.5"
    assert updater.is_portable() is True
    assert updater.update_pending_restart() is False


def test_a_manager_that_cannot_report_its_version_falls_back_to_the_constant():
    manager = FakeManager(info=None)
    manager.get_current_version = lambda: (_ for _ in ()).throw(RuntimeError("broken"))

    assert updater_for(manager).current_version() == __version__
