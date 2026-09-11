import json

import pytest

from expedition_overlay.matching import DEFAULT_ITEMS_PATH
from scripts.build_ocr_items import (
    DEFAULT_EXCLUSIONS_PATH,
    EXPEDITION_REWARD_TYPES,
    build_items,
    load_excluded_names,
)


def _snapshot(**groups) -> dict:
    return {
        "result": [
            {"id": group_id, "entries": entries}
            for group_id, entries in groups.items()
        ]
    }


def test_build_items_keeps_only_reward_pool_names_from_supported_groups():
    english = _snapshot(
        currency=[{"type": "Exalted Orb"}, {"type": "First"}, {"type": "[DNT] Hidden"}],
        gem=[{"type": "Second"}],
        weapon=[{"type": "Ignored"}],
    )

    assert build_items(english, {"Exalted Orb", "Second", "Ignored"}) == [
        {"en": "Exalted Orb"},
        {"en": "Second"},
    ]


def test_build_items_adds_an_aligned_japanese_reference_when_it_is_unambiguous():
    english = _snapshot(currency=[{"type": "Exalted Orb"}, {"type": "Chaos Orb"}])
    japanese = _snapshot(currency=[{"type": "高貴なオーブ"}, {"type": "[DNT] 非表示"}])

    assert build_items(english, {"Exalted Orb", "Chaos Orb"}, japanese) == [
        {"en": "Chaos Orb"},
        {"en": "Exalted Orb", "ja": "高貴なオーブ"},
    ]


def test_build_items_rejects_misaligned_snapshots():
    english = _snapshot(currency=[{"type": "Exalted Orb"}])
    japanese = _snapshot(currency=[{"type": "高貴なオーブ"}, {"type": "混沌のオーブ"}])

    with pytest.raises(ValueError, match="not aligned"):
        build_items(english, {"Exalted Orb"}, japanese)


def test_load_excluded_names_reads_one_reviewed_league(tmp_path):
    path = tmp_path / "excluded.json"
    path.write_text(
        json.dumps({
            "leagues": {
                "Forbidden Rites": {"items": ["Kamasa's Orb of Sacrifice", "Vaal Orb"]},
            },
        }),
        encoding="utf-8",
    )

    assert load_excluded_names(path, "Forbidden Rites") == {
        "Kamasa's Orb of Sacrifice", "Vaal Orb",
    }
    assert load_excluded_names(path, "Future League") == set()


@pytest.mark.parametrize("items", [["Vaal Orb", "Vaal Orb"], ["Vaal Orb", ""]])
def test_load_excluded_names_rejects_invalid_lists(tmp_path, items):
    path = tmp_path / "excluded.json"
    path.write_text(
        json.dumps({"leagues": {"Forbidden Rites": {"items": items}}}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_excluded_names(path, "Forbidden Rites")


def test_the_packaged_exclusion_list_matches_the_reviewed_count():
    names = load_excluded_names(DEFAULT_EXCLUSIONS_PATH, "Forbidden Rites")

    assert len(names) == 61
    assert "Kamasa's Orb of Sacrifice" in names
    assert "Expedition Logbook" in names
    assert "Uncut Skill Gem (Level 1)" in names
    assert "Exalted Orb" not in names


def test_the_packaged_dictionary_records_how_it_was_built():
    payload = json.loads(DEFAULT_ITEMS_PATH.read_text(encoding="utf-8"))

    assert payload["league"] == "Forbidden Rites"
    assert payload["categories"] == list(EXPEDITION_REWARD_TYPES)
    assert payload["excluded_items"] == 61
    assert len(payload["items"]) == 221
    assert all(row["en"] for row in payload["items"])
    assert len({row["en"] for row in payload["items"]}) == len(payload["items"])
