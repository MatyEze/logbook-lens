"""Checks on the release bundle's declarations and its licence paperwork.

The bundle itself can only be verified by building it, which is far too slow
for this suite, so the spec is read as text the way tests/test_app.py reads
main.py: a renamed document or a dropped notice must fail here rather than in
a shipped release nobody is allowed to redistribute.
"""

from pathlib import Path

from expedition_overlay.version import APP_ID, APP_NAME, UPDATE_REPO_URL, __version__

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SPEC = (PROJECT_ROOT / "expedition_overlay.spec").read_text(encoding="utf-8")
BUILD_SCRIPT = (PROJECT_ROOT / "scripts" / "build_release.ps1").read_text(
    encoding="utf-8",
)
LICENSE = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
NOTICES = (PROJECT_ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")


def test_one_place_decides_the_product_identity():
    assert APP_NAME == "Logbook Lens"
    assert APP_ID == "LogbookLens"
    assert UPDATE_REPO_URL == "https://github.com/MatyEze/logbook-lens"
    # Neither the freeze nor the pack step may hardcode the name: both read it
    # from version.py, so one edit renames the product everywhere.
    assert "from expedition_overlay.version import APP_ID" in SPEC
    assert f'"{APP_ID}"' not in SPEC
    for constant in ("APP_ID", "APP_NAME", "UPDATE_REPO_URL", "__version__"):
        assert f"Read-VersionConstant '{constant}'" in BUILD_SCRIPT, constant


def test_the_product_name_reaches_every_document_a_user_reads():
    assert README.startswith(f"# {APP_NAME}\n")
    assert f"{APP_ID}-win-Setup.exe" in README
    assert f"{APP_ID}-win-Portable.zip" in README
    assert f"Copyright (c) 2026 {APP_NAME} contributors" in LICENSE
    assert NOTICES.startswith("# Third-party notices")
    assert f"{APP_NAME} itself is MIT licensed" in NOTICES
    assert f"{UPDATE_REPO_URL}/releases" in README


def test_the_bundle_ships_the_licence_documents_at_its_root():
    assert 'ROOT_DOCUMENTS = ("LICENSE", "THIRD-PARTY-NOTICES.md", "README.md")' in SPEC
    # Copied after COLLECT, because anything handed to datas ends up buried in
    # PyInstaller 6's "_internal" folder.
    assert "BUNDLE_ROOT = Path(DISTPATH).resolve() / APP_ID" in SPEC
    assert "shutil.copy2(source, BUNDLE_ROOT / source.name)" in SPEC


def test_a_missing_licence_document_fails_the_build():
    assert "The bundle requires {document} at the repository root." in SPEC


def test_every_document_the_bundle_promises_actually_exists():
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "README.md"):
        assert (PROJECT_ROOT / name).is_file(), name


def test_the_executable_icon_comes_from_the_logbook_art():
    assert '"ExpeditionLogbook5.png"' in SPEC
    assert "ExaltedOrb2" not in SPEC, (
        "the Exalted Orb is the price-plate icon, not the application icon"
    )
    assert "icon=windows_icon()" in SPEC


def test_the_game_artwork_is_excluded_from_the_mit_grant():
    assert "EXCLUDED ASSETS" in LICENSE
    assert "Grinding Gear Games" in LICENSE
    assert "ExpeditionLogbook5.png" in LICENSE
    assert "ExaltedOrb2.png" in LICENSE
    assert "poe.ninja" in LICENSE and "Trade API" in LICENSE
    # The MIT grant itself must survive the appended note.
    assert LICENSE.startswith("MIT License")
    assert "Copyright (c) 2026 Buri_Isono" in LICENSE


def test_the_notices_cover_every_redistributed_component():
    for component in (
        "PoENavi", "PySide6", "pynput", "urllib3", "Velopack",
        ".NET runtime", "PyInstaller",
    ):
        assert component in NOTICES, component


def test_the_lgpl_components_carry_a_licence_and_source_pointer():
    assert NOTICES.count("https://www.gnu.org/licenses/lgpl-3.0.html") >= 2
    assert "https://code.qt.io" in NOTICES
    assert "https://pypi.org/project/PySide6/" in NOTICES
    assert "https://github.com/moses-palmer/pynput" in NOTICES
    # LGPL relinking is only honest if the libraries really are replaceable.
    assert "replace" in NOTICES


def test_the_upstream_project_is_credited_with_a_working_link():
    assert "https://github.com/buri34/poenavi" in README
    assert "https://github.com/buri34/poenavi" in NOTICES
    assert "Buri_Isono" in README
    assert "[PoENavi](https://github.com/)" not in README, "the link must not be a stub"


def test_the_readme_says_the_icons_are_not_mit():
    # The prose is hard-wrapped, so the phrases are matched on a single line.
    attribution = " ".join(README.split("## Attribution", 1)[1].split())

    assert "Grinding Gear Games artwork" in attribution
    assert "are **not** covered by the MIT license" in attribution
    assert "`assets/icons/`" in attribution, "the reader must know which files"
    assert "THIRD-PARTY-NOTICES.md" in attribution


def test_the_current_version_has_release_notes():
    """Cutting a version without a changelog entry must fail before the build.

    The release body users read on GitHub comes from this section, so a bump
    that forgets it would ship a release whose only text is the tag's commit.
    """
    changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = f"## {__version__}"
    assert any(
        line == heading or line.startswith(heading + " ")
        for line in changelog.splitlines()
    ), f"CHANGELOG.md has no '{heading}' section"
    assert "Read-ReleaseNotes $version" in BUILD_SCRIPT
    assert "--releaseNotes $notesFile" in BUILD_SCRIPT
