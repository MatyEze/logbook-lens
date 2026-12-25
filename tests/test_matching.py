import json
from unittest.mock import patch

import pytest

from expedition_overlay import matching
from expedition_overlay.matching import (
    RANDOM_CURRENCY_REWARD_ID,
    SafeRewardNameResolver,
    candidate_key,
    level_number,
    load_reward_name_bundle,
    load_reward_names,
    match_item_name,
    normalize_text,
    parse_quantity_ocr,
    read_stack_quantity,
    reward_text_candidates,
    strip_quantity,
)


def test_normalize_text_folds_case_and_normalizes_the_quantity_marker():
    assert normalize_text("  3× Exalted Orb! ") == "3x exalted orb"


def test_normalize_text_keeps_digits_and_drops_punctuation_and_accents():
    assert normalize_text("Saqawal's Rune of Erosion") == "saqawal s rune of erosion"
    assert normalize_text("Uncut Skill Gem (Level 18)") == "uncut skill gem level 18"
    assert normalize_text("Kamasá") == "kamasa"


def test_candidate_key_and_level_number_read_the_english_level_suffix():
    assert candidate_key("Uncut Skill Gem (Level 18)") == "uncutskillgemlevel18"
    assert level_number("Uncut Skill Gem (Level 18)") == 18
    assert level_number("Exalted Orb") is None


def test_strip_quantity_and_dedicated_quantity_parser():
    assert strip_quantity("| 3× Exalted Orb") == (3, "exalted orb")
    assert parse_quantity_ocr(" 3x 19 ") == 3
    assert parse_quantity_ocr("19") is None


@pytest.mark.parametrize(
    ("raw", "quantity", "item_text"),
    [
        ("lx N o u r i s h i n g W a r d R u n e", 1, "n o u r i s h i n g w a r d r u n e"),
        ("1 , R u n e o f C o u r a g e", 1, "r u n e o f c o u r a g e"),
        ("1 = D e s e r t R u n e", 1, "d e s e r t r u n e"),
        (", lx W a r d R u n e", 1, "w a r d r u n e"),
        ("ⅸ O r b o f A l c h e m y", 1, "o r b o f a l c h e m y"),
        ("6 = A r t i f i c e r s E t c h e r", 6, "a r t i f i c e r s e t c h e r"),
    ],
)
def test_windows_quantity_misreads_are_parsed_and_removed(raw, quantity, item_text):
    assert parse_quantity_ocr(raw) == quantity
    assert strip_quantity(raw) == (quantity, item_text)


@pytest.mark.parametrize(
    "raw",
    ["S k i l l L e v e l 20 : G r i m P i l l a r", "R a n d o m C u r r e n c y 5", "19"],
)
def test_quantity_parser_does_not_use_non_leading_numbers(raw):
    assert parse_quantity_ocr(raw) is None


@pytest.mark.parametrize(
    ("raw", "name", "quantity"),
    [
        ("2x Chaos Orb", "Chaos Orb", 2),
        ("12x Chaos Orb", "Chaos Orb", 12),
        ("lx Ward Rune", "Ward Rune", 1),
        ("6 = A r t i f i c e r s E t c h e r", "Artificer's Etcher", 6),
        ("noise 3x Chaos Orb", "Chaos Orb", 3),
        ("noise\n3x Chaos Orb\nnoise", "Chaos Orb", 3),
        ("ix Lesser Ward Rune", "Lesser Ward Rune", 1),
        ("I\nlx Lesser Ward Rune", "Lesser Ward Rune", 1),
        ("11+119]\n3x Orb of Alchemy I", "Orb of Alchemy", 3),
        ("2x Uncut Skill\nGem (Level 18)", "Uncut Skill Gem (Level 18)", 2),
    ],
)
def test_stack_quantity_is_read_next_to_the_reward_name(raw, name, quantity):
    assert read_stack_quantity(raw, name) == quantity


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("Chaos Orb", "Chaos Orb"),
        ("2 Chaos Orb", "Chaos Orb"),
        ("Uncut Skill Gem (Level 18, ", "Uncut Skill Gem (Level 18)"),
        ("1 2x Chaos Orb", "Chaos Orb"),
        ("|2x Chaos Orb", "Chaos Orb"),
        ("l 2x Chaos Orb", "Chaos Orb"),
        ("1.5x Chaos Orb", "Chaos Orb"),
        ("1, 2x Chaos Orb", "Chaos Orb"),
        ("0x Chaos Orb", "Chaos Orb"),
        ("1\n0x Chaos Orb", "Chaos Orb"),
        ("1 ix Chaos Orb", "Chaos Orb"),
        ("tx Lesser Ward Rune", "Lesser Ward Rune"),
        ("nx Lesser Ward Rune", "Lesser Ward Rune"),
        ("Ilk\nLesser Ward Rune", "Lesser Ward Rune"),
        ("2x Chaos Orb\n3x Chaos Orb", "Chaos Orb"),
    ],
)
def test_an_absent_or_ambiguous_stack_quantity_is_unknown(raw, name):
    assert read_stack_quantity(raw, name) is None


@pytest.mark.parametrize("marker", ["lox", "IOX", "1 Ox", "1Ox", "l0x", "Iox"])
def test_a_misread_ten_is_repaired_only_for_rewards_that_come_in_tens(marker):
    assert read_stack_quantity(f"{marker} Divine Orb", "Divine Orb") == 10
    assert read_stack_quantity(f"{marker} Chaos Orb", "Chaos Orb") == 10
    assert read_stack_quantity(f"{marker} Exalted Orb", "Exalted Orb") is None


@pytest.mark.parametrize("marker", ["1 lx", "lix", "ILx", "1 lox", "|lox", "ox"])
def test_other_misreads_stay_unknown_even_for_rewards_that_come_in_tens(marker):
    assert read_stack_quantity(f"{marker} Divine Orb", "Divine Orb") is None


def test_reward_text_candidates_prioritizes_the_quantity_anchored_name():
    assert reward_text_candidates("noise 1x Greater Rune of Rebirth")[0] == (
        "greater rune of rebirth"
    )
    assert reward_text_candidates("noise\n1x Katla's Gloom")[0] == "katla s gloom"


def test_dictionary_matching_rejects_an_ambiguous_partial_read():
    candidates = ["Rune of Courage", "Rune of Fortification"]

    exact = match_item_name("Rune of Courage", candidates)
    partial = match_item_name("Rune of", candidates)

    assert exact[0] == "Rune of Courage"
    assert exact[3] is True
    assert partial[3] is False


def test_dictionary_matching_does_not_downgrade_a_missing_variant_suffix():
    candidates = ["Chaos Orb", "Chaos Orb (Greater)"]

    assert match_item_name("Chaos Orb om i", candidates)[3] is False
    assert match_item_name("Chaos Orb", candidates)[3] is True


def test_dictionary_matching_requires_an_exact_level_to_pick_a_variant():
    candidates = ["Uncut Skill Gem (Level 18)", "Uncut Skill Gem (Level 19)"]

    assert match_item_name("Uncut Skill Gem (Level 18)", candidates)[0] == (
        "Uncut Skill Gem (Level 18)"
    )
    assert match_item_name("Uncut Skill Gem (Level 17)", candidates)[3] is False
    assert match_item_name("Uncut Skill Gem", candidates)[3] is False


def test_dictionary_matching_uses_a_noisy_but_exact_level_to_disambiguate():
    loaded = json.loads(matching.DEFAULT_ITEMS_PATH.read_text(encoding="utf-8"))
    candidates = [row["en"] for row in loaded["items"]]

    result = match_item_name("T h a u m a t u r g i c F l u x ( L e v e l 1 8 )", candidates)

    assert result[0] == "Thaumaturgic Flux (Level 18)"
    assert result[3] is True


def test_exact_ocr_key_corrections_repair_a_known_misread():
    candidates = ["Exalted Orb"]

    assert match_item_name("Exalted 0rb", candidates)[1] < 1.0
    with patch.dict(
        matching.EXACT_OCR_KEY_CORRECTIONS, {"exalted0rb": "exaltedorb"}, clear=False,
    ):
        result = match_item_name("Exalted 0rb", candidates)

    assert result[0] == "Exalted Orb"
    assert result[1] == 1.0
    assert result[3] is True


def test_resolver_caches_only_trusted_matches():
    resolver = SafeRewardNameResolver(["Exalted Orb"], "dictionary-v1")
    with patch.object(
        matching,
        "match_item_name",
        side_effect=[
            ("Exalted Orb", 1.0, 1.0, True),
            ("", 0.5, 0.0, False),
            ("", 0.5, 0.0, False),
            ("", 0.5, 0.0, False),
        ],
    ) as matcher:
        assert resolver.resolve("1x Exalted Orb") == ("Exalted Orb", "Exalted Orb", True)
        assert resolver.resolve("1x Exalted Orb") == ("Exalted Orb", "Exalted Orb", True)
        assert resolver.resolve("unknown") is None
        assert resolver.resolve("unknown") is None

    assert matcher.call_count == 4


def test_resolver_rejects_two_conflicting_exact_lines():
    resolver = SafeRewardNameResolver(["Swift Alloy", "Cyclonic Alloy"], "dictionary-v1")

    assert resolver.resolve("1x Swift Alloy\n1x Cyclonic Alloy") is None


def test_resolver_requires_a_matching_reward_level():
    resolver = SafeRewardNameResolver(
        ["Thaumaturgic Flux (Level 18)", "Thaumaturgic Flux (Level 19)"],
        "dictionary-v1",
    )

    assert resolver.resolve("1x Thaumaturgic Flux (Level 18)") == (
        "Thaumaturgic Flux (Level 18)",
        "Thaumaturgic Flux (Level 18)",
        True,
    )
    assert resolver.resolve("1x Thaumaturgic Flux (Level 17)") is None
    assert resolver.resolve("1x Thaumaturgic Flux") is None


def test_random_currency_resolves_to_the_unpriceable_special_reward():
    names, version = load_reward_name_bundle()
    resolver = SafeRewardNameResolver(names, version)

    assert resolver.resolve("5x Random Currency") == (
        "Random Currency", RANDOM_CURRENCY_REWARD_ID, True,
    )


def test_reward_bundle_version_pins_the_exact_dictionary_bytes(tmp_path):
    path = tmp_path / "items.json"
    path.write_text('{"items":[{"en":"Exalted Orb"}]}', encoding="utf-8")

    names, first_version = load_reward_name_bundle(path)
    path.write_text('{"items":[{"en":"Chaos Orb"}]}', encoding="utf-8")
    _names, second_version = load_reward_name_bundle(path)

    assert names == ("Exalted Orb", "Random Currency")
    assert first_version != second_version


def test_packaged_reward_names_are_limited_to_the_expedition_reward_pool():
    names = load_reward_names()

    assert len(names) == 222
    assert "Random Currency" in names
    assert "Cyclonic Alloy" in names
    assert "Saqawal's Rune of Erosion" in names
    assert "Thrud's Might" in names
    assert "Katla's Gloom" in names
    assert "Grim Pillar" not in names
    assert "Vaal Orb" not in names
    assert "Expedition Logbook" not in names
    assert "Uncut Skill Gem (Level 1)" not in names
