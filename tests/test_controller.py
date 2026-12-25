from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from expedition_overlay import controller as controller_module
from expedition_overlay.controller import (
    NO_PRICE_ROW_TEXT,
    RANDOM_CURRENCY_MESSAGES,
    ROW_STATUS_MESSAGE,
    ROW_STATUS_NO_PRICE,
    ROW_STATUS_PRICED,
    ROW_STATUS_UNRECOGNIZED,
    UNRECOGNIZED_ROW_TEXT,
    RewardIdentity,
    RewardPriceRow,
    ScanController,
    ScanError,
    build_reward_display_rows,
    confirm_stack_quantities,
    format_exalted_price,
    highlight_highest_price_rows,
    priceable_reward_identities,
    retry_unresolved_identities,
    select_retry_resolution,
    stable_reward_identities,
    unrecognized_display_rows,
)
from expedition_overlay.matching import (
    RANDOM_CURRENCY_REWARD_ID,
    SafeRewardNameResolver,
    load_reward_name_bundle,
)
from expedition_overlay.ocr import PreparedOcrFrame, RowBand


def _price(chaos: float):
    return SimpleNamespace(chaos=chaos)


def _frame(bands, images, *, width=100, height=100, panel_width=60):
    return PreparedOcrFrame(
        width, height, panel_width, tuple(bands), tuple(images), b"source-gray",
    )


# -- cross-frame agreement --------------------------------------------------


def test_stable_identities_require_two_matching_frames():
    first = RewardIdentity(10, 30, "Exalted Orb", "Exalted Orb")
    shifted = RewardIdentity(11, 31, "Exalted Orb", "Exalted Orb")
    other = RewardIdentity(10, 30, "Chaos Orb", "Chaos Orb")

    assert stable_reward_identities([[first], [shifted], [other]]) == [shifted]


def test_a_single_exact_read_is_enough_when_the_others_are_unresolved():
    exact = RewardIdentity(10, 30, "Cyclonic Alloy", "Cyclonic Alloy", exact_match=True)
    unresolved = RewardIdentity(11, 31, "", "")

    assert stable_reward_identities([[exact], [unresolved], [unresolved]]) == [exact]


def test_a_single_fuzzy_read_is_never_enough():
    fuzzy = RewardIdentity(10, 30, "Cyclonic Alloy", "Cyclonic Alloy")
    unresolved = RewardIdentity(11, 31, "", "")

    assert stable_reward_identities([[fuzzy], [unresolved], [unresolved]]) == []


def test_conflicting_exact_reads_are_rejected():
    first = RewardIdentity(10, 30, "Cyclonic Alloy", "Cyclonic Alloy", exact_match=True)
    second = RewardIdentity(11, 31, "Mystic Alloy", "Mystic Alloy", exact_match=True)
    unresolved = RewardIdentity(12, 32, "", "")

    assert stable_reward_identities([[first], [second], [unresolved]]) == []


def test_one_exact_read_beats_a_conflicting_fuzzy_read():
    exact = RewardIdentity(10, 30, "Katla's Gloom", "Katla's Gloom", exact_match=True)
    fuzzy = RewardIdentity(11, 31, "Other Candidate", "Other Candidate")
    unresolved = RewardIdentity(12, 32, "", "")

    assert stable_reward_identities([[exact], [fuzzy], [unresolved]]) == [exact]


def test_three_different_fuzzy_candidates_are_rejected():
    frames = [
        [RewardIdentity(10, 30, "Swift Alloy", "Swift Alloy")],
        [RewardIdentity(11, 31, "Cyclonic Alloy", "Cyclonic Alloy")],
        [RewardIdentity(12, 32, "Expansive Alloy", "Expansive Alloy")],
    ]

    assert stable_reward_identities(frames) == []


def _stack(quantity, name="Chaos Orb"):
    return RewardIdentity(10, 30, name, name, True, quantity=quantity)


@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        ((2, 2, 2), 2),
        ((2, None, 2), 2),
        ((2, 2, 3), None),
        ((2, None, None), None),
        ((10, 10, 10), 10),
        ((7, 7, 7), None),
        ((40, 40, 40), None),
        ((None, None, None), None),
    ],
)
def test_a_quantity_needs_two_frames_and_no_disagreement(readings, expected):
    [row] = stable_reward_identities([[_stack(quantity)] for quantity in readings])

    assert row.price_name == "Chaos Orb", "the name does not depend on the quantity"
    assert row.quantity == expected


def test_a_frame_that_named_the_row_differently_can_still_veto_its_quantity():
    [row] = stable_reward_identities([
        [_stack(2)], [_stack(2)], [_stack(3, "Exalted Orb")],
    ])

    assert (row.price_name, row.quantity) == ("Chaos Orb", None)


# -- retry pass -------------------------------------------------------------


def test_retry_resolution_prefers_one_exact_result_over_fuzzy_noise():
    exact = ("Cyclonic Alloy", "Cyclonic Alloy", True)
    fuzzy = ("Swift Alloy", "Swift Alloy", False)

    assert select_retry_resolution([fuzzy, exact]) == exact
    assert select_retry_resolution([fuzzy, fuzzy]) == fuzzy
    assert select_retry_resolution([
        fuzzy, ("Cyclonic Alloy", "Cyclonic Alloy", False),
    ]) is None
    assert select_retry_resolution([None, None]) is None


def test_retry_only_sends_unresolved_rows_and_recovers_them():
    prepared = [_frame((RowBand(10, 30), RowBand(40, 60)), (b"row-1", b"row-2"))]
    frames = [[
        RewardIdentity(10, 30, "Exalted Orb", "Exalted Orb", True),
        RewardIdentity(40, 60, "", ""),
    ]]
    ocr = Mock()
    ocr.recognize.return_value = ["1x Cyclonic Alloy", "1x Cyclonic Alloy"]
    resolver = Mock()
    resolver.resolve.side_effect = [
        ("Cyclonic Alloy", "Cyclonic Alloy", False),
        ("Cyclonic Alloy", "Cyclonic Alloy", False),
    ]
    prepare_retries = Mock(return_value={1: (b"adaptive", b"larger")})

    recovered, attempted, raw = retry_unresolved_identities(
        prepared, frames, ocr, resolver, prepare_retries,
    )

    prepare_retries.assert_called_once_with(prepared[0], [1])
    ocr.recognize.assert_called_once_with([b"adaptive", b"larger"])
    assert (recovered, attempted) == (1, 1)
    assert raw == ["1x Cyclonic Alloy", "1x Cyclonic Alloy"]
    assert frames[0][0].price_name == "Exalted Orb"
    assert frames[0][1].price_name == "Cyclonic Alloy"
    assert frames[0][1].quantity == 1


def test_retry_variants_that_disagree_on_the_quantity_leave_it_unknown():
    prepared = [_frame((RowBand(10, 30),), (b"row",))]
    frames = [[RewardIdentity(10, 30, "", "")]]
    ocr = Mock()
    ocr.recognize.return_value = ["1x Cyclonic Alloy", "7x Cyclonic Alloy"]
    resolver = Mock()
    resolver.resolve.return_value = ("Cyclonic Alloy", "Cyclonic Alloy", True)

    retry_unresolved_identities(
        prepared, frames, ocr, resolver, Mock(return_value={0: (b"a", b"b")}),
    )

    assert frames[0][0].price_name == "Cyclonic Alloy"
    assert frames[0][0].quantity is None


def test_retry_skips_a_row_that_is_already_stable():
    prepared = [_frame((RowBand(10, 30),), (b"row",)) for _ in range(3)]
    frames = [
        [RewardIdentity(10, 30, "Cyclonic Alloy", "Cyclonic Alloy", True)],
        [RewardIdentity(10, 30, "", "")],
        [RewardIdentity(10, 30, "", "")],
    ]
    ocr = Mock()
    prepare_retries = Mock()

    assert retry_unresolved_identities(
        prepared, frames, ocr, Mock(), prepare_retries,
    ) == (0, 0, [])
    prepare_retries.assert_not_called()
    ocr.recognize.assert_not_called()


# -- stack size confirmation ------------------------------------------------


def _confirm(quantity, retry_texts, name="Chaos Orb"):
    """Confirm one stable row and return its quantity and the OCR mock."""
    frames = [[_stack(quantity, name)] for _ in range(3)]
    ocr = Mock()
    ocr.recognize.return_value = retry_texts
    images = tuple(b"variant" for _ in retry_texts)
    rows, _confirmed, _checked = confirm_stack_quantities(
        [_frame((RowBand(10, 30),), (b"row",)) for _ in range(3)],
        frames,
        {0: _stack(quantity, name)},
        ocr,
        Mock(return_value={0: images}),
    )
    assert rows[0].price_name == name, "only the quantity can be withdrawn"
    return rows[0].quantity, ocr


@pytest.mark.parametrize(
    ("retry_texts", "expected"),
    [
        (["3x Chaos Orb"] * 3, 3),
        (["jx Chaos Orb", "3x Chaos Orb", "jx Chaos Orb"], 3),
        (["jx Chaos Orb", "jx Chaos Orb", "Chaos Orb"], None),
        (["3x Chaos Orb", "3x Chaos Orb", "lx Chaos Orb"], None),
        (["lx Chaos Orb", "ix Chaos Orb", "lx Chaos Orb"], None),
        ([], None),
    ],
)
def test_a_stack_needs_one_agreeing_retry_and_none_that_disagrees(retry_texts, expected):
    assert _confirm(3, retry_texts)[0] == expected


def test_a_misread_ten_counts_as_a_confirmation_of_ten():
    assert _confirm(10, ["lox Divine Orb", "Divine Orb"], "Divine Orb")[0] == 10
    assert _confirm(10, ["lox Divine Orb", "1x Divine Orb"], "Divine Orb")[0] is None


@pytest.mark.parametrize("quantity", [1, None])
def test_a_single_or_unknown_quantity_costs_no_extra_ocr(quantity):
    confirmed, ocr = _confirm(quantity, ["3x Chaos Orb"])

    assert confirmed == quantity
    ocr.recognize.assert_not_called()


def test_all_stacks_are_confirmed_in_one_ocr_call_against_their_own_images():
    bands = (RowBand(10, 30), RowBand(40, 60), RowBand(70, 90))
    prepared = [_frame(bands, (b"a", b"b", b"c")) for _ in range(3)]
    row = [_stack(3), _stack(1, "Regal Orb"), _stack(2, "Exalted Orb")]
    ocr = Mock()
    ocr.recognize.return_value = ["3x Chaos Orb", "1x Exalted Orb"]
    prepare_retries = Mock(return_value={0: (b"first",), 2: (b"third",)})

    rows, confirmed, checked = confirm_stack_quantities(
        prepared, [row, row, row], dict(enumerate(row)), ocr, prepare_retries,
    )

    prepare_retries.assert_called_once_with(prepared[0], [0, 2])
    ocr.recognize.assert_called_once_with([b"first", b"third"])
    assert [rows[index].quantity for index in range(3)] == [3, 1, None]
    assert (confirmed, checked) == (1, 2)


# -- display rows -----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "amount"),
    [(0.004, "<0.01"), (0.85, "0.85"), (5.25, "5.2"), (12.4, "12")],
)
def test_price_formatting_scales_precision_with_magnitude(value, amount):
    assert format_exalted_price(value, per_unit=True) == f"{amount} ex/each"
    assert format_exalted_price(value, per_unit=False) == f"{amount} ex"


def test_only_the_highest_stack_totals_are_highlighted():
    rows = highlight_highest_price_rows([
        RewardPriceRow(10, 20, "2.5", 2.5, total_price=2.5),
        RewardPriceRow(30, 40, "8.2", 8.2, total_price=8.2),
        RewardPriceRow(50, 60, "8.2", 4.1, total_price=8.2),
    ])

    assert [row.highlighted for row in rows] == [False, True, True]


def _display_rows(*stacks):
    """Build display rows from ``(name, unit price in ex, quantity)`` stacks."""
    return build_reward_display_rows(
        [
            RewardIdentity(index * 30, index * 30 + 20, name, name, True, quantity)
            for index, (name, _price_ex, quantity) in enumerate(stacks)
        ],
        {name: _price(price_ex * 20) for name, price_ex, _quantity in stacks},
        20,
        vertical_offset=0,
        vertical_scale=1,
    )


def test_a_row_shows_the_value_of_its_whole_stack():
    rows = _display_rows(("Chaos Orb", 13, 2), ("Exalted Orb", 1, 1))

    assert [row.text for row in rows] == ["26 ex", "1 ex"]
    assert [row.unit_price for row in rows] == [13, 1]


def test_a_cheap_stack_beats_a_dearer_single_item():
    rows = _display_rows(("Dear Rune", 10, 1), ("Cheap Rune", 4, 3))

    assert [row.text for row in rows] == ["10 ex", "12 ex"]
    assert [row.highlighted for row in rows] == [False, True]


def test_an_unknown_quantity_is_ranked_by_the_one_unit_it_surely_holds():
    rows = _display_rows(
        ("Orb of Alchemy", 1.1, 3), ("Exalted Orb", 1, 3), ("Lesser Ward Rune", 7.1, None),
    )

    assert [row.text for row in rows] == ["3.3 ex", "3 ex", "7.1 ex/each"]
    assert [row.highlighted for row in rows] == [False, False, True]


def test_a_known_total_beats_a_lower_unit_price_of_unknown_quantity():
    rows = _display_rows(("Dear Rune", 10, None), ("Cheap Rune", 4, 3))

    assert [row.highlighted for row in rows] == [False, True]


def test_a_known_total_and_an_unknown_quantity_can_tie():
    rows = _display_rows(("Dear Rune", 12, None), ("Cheap Rune", 4, 3))

    assert [row.highlighted for row in rows] == [True, True]


def test_unit_prices_are_ranked_when_no_total_is_known():
    rows = _display_rows(("Dear Rune", 50, None), ("Cheap Rune", 4, None))

    assert [row.highlighted for row in rows] == [True, False]


def test_display_rows_scale_into_client_coordinates_and_name_the_unpriced():
    rows = build_reward_display_rows(
        [
            RewardIdentity(10, 30, "Exalted Orb", "Exalted Orb", True, 1),
            RewardIdentity(40, 60, "Chaos Orb", "Chaos Orb", True, 1),
        ],
        {"Exalted Orb": _price(100)},
        20,
        vertical_offset=5,
        vertical_scale=2,
    )

    assert rows == [
        RewardPriceRow(25, 65, "5 ex", 5, highlighted=True, total_price=5),
        RewardPriceRow(
            85, 125, NO_PRICE_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
        ),
    ], "a confirmed reward poe.ninja does not list says so instead of vanishing"


def test_rows_without_a_price_never_win_the_highlight():
    rows = highlight_highest_price_rows([
        RewardPriceRow(10, 20, "2.5", 2.5, total_price=2.5),
        RewardPriceRow(
            30, 40, NO_PRICE_ROW_TEXT, None, status=ROW_STATUS_NO_PRICE,
        ),
        RewardPriceRow(
            50, 60, UNRECOGNIZED_ROW_TEXT, None, status=ROW_STATUS_UNRECOGNIZED,
        ),
    ])

    assert [row.highlighted for row in rows] == [True, False, False]


def test_only_bands_the_first_frame_saw_can_be_marked_unrecognized():
    rows = unrecognized_display_rows(
        (RowBand(0, 10), RowBand(20, 30)), {0},
        vertical_offset=5, vertical_scale=2,
    )

    assert rows == [RewardPriceRow(
        45, 65, UNRECOGNIZED_ROW_TEXT, None,
        show_currency_icon=False, status=ROW_STATUS_UNRECOGNIZED,
    )]


def test_random_currency_is_never_priced_highlighted_or_given_an_icon():
    special = RewardIdentity(10, 30, "Random Currency", RANDOM_CURRENCY_REWARD_ID, True)
    priced = RewardIdentity(40, 60, "Exalted Orb", "Exalted Orb", True, 1)

    assert priceable_reward_identities([special, priced]) == [priced]
    with patch.object(
        controller_module.random, "choice", return_value=RANDOM_CURRENCY_MESSAGES[0],
    ) as choose:
        rows = build_reward_display_rows(
            [special, priced], {"Exalted Orb": _price(100)}, 20,
            vertical_offset=5, vertical_scale=2,
        )

    choose.assert_called_once_with(RANDOM_CURRENCY_MESSAGES)
    assert rows == [
        RewardPriceRow(
            25, 65, RANDOM_CURRENCY_MESSAGES[0], None,
            highlighted=False, show_currency_icon=False, status=ROW_STATUS_MESSAGE,
        ),
        RewardPriceRow(85, 125, "5 ex", 5, highlighted=True, total_price=5),
    ]


def test_random_currency_is_shown_without_any_price_data():
    special_rows = [
        RewardIdentity(10, 30, "Random Currency", RANDOM_CURRENCY_REWARD_ID, True),
        RewardIdentity(40, 60, "Random Currency", RANDOM_CURRENCY_REWARD_ID, True),
    ]

    rows = build_reward_display_rows(
        special_rows, {}, None, vertical_offset=0, vertical_scale=1,
    )

    assert len(rows) == 2
    assert all(row.unit_price is None for row in rows)
    assert all(not row.highlighted for row in rows)
    assert all(not row.show_currency_icon for row in rows)
    assert len({row.text for row in rows}) == 1


# -- scan orchestration -----------------------------------------------------


class _StubPrices:
    def __init__(self, prices=None, exalted_chaos=20.0):
        self.prices = prices or {}
        self.exalted_chaos = exalted_chaos
        self.prefetched = 0

    def lookup_rewards(self, names, _league):
        return {name: self.prices[name] for name in names if name in self.prices}

    def exalted_chaos_rate(self, _league):
        return self.exalted_chaos

    def prefetch(self, _league):
        self.prefetched += 1
        return 5


def _controller(resolutions, prices=None, *, exalted_chaos=20.0):
    ocr = Mock()
    ocr.recognize.return_value = ["1x Exalted Orb"] * 3
    resolver = Mock()
    resolver.resolve.side_effect = resolutions
    return ScanController(
        ocr,
        resolver,
        _StubPrices(prices, exalted_chaos),
        lambda: "Test League",
        Mock(return_value={}),
    ), ocr


def _three_frames():
    return [_frame((RowBand(10, 30),), (b"row",)) for _ in range(3)]


def test_scan_prices_a_reward_confirmed_across_frames():
    controller, _ocr = _controller(
        [("Exalted Orb", "Exalted Orb", True)] * 3,
        {"Exalted Orb": _price(100)},
    )

    result = controller.scan(
        _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
    )

    assert result.rows == (
        RewardPriceRow(10, 30, "5 ex", 5, highlighted=True, total_price=5),
    )
    assert result.stable_count == 1
    assert result.panel_right == 200
    assert result.capture_panel_width == 60
    assert result.bands == (RowBand(10, 30),)


@pytest.mark.parametrize(
    ("texts", "retry_text", "label"),
    [
        (["3x Exalted Orb"] * 3, "3x Exalted Orb", "15 ex"),
        (["3x Exalted Orb"] * 3, "lx Exalted Orb", "5 ex/each"),
        (["3x Exalted Orb"] * 2 + ["8x Exalted Orb"], "3x Exalted Orb", "5 ex/each"),
        (["Exalted Orb"] * 3, "3x Exalted Orb", "5 ex/each"),
        (["1x Exalted Orb"] * 3, "3x Exalted Orb", "5 ex"),
    ],
)
def test_scan_only_multiplies_by_an_agreed_and_confirmed_quantity(
    texts, retry_text, label,
):
    controller, ocr = _controller(
        [("Exalted Orb", "Exalted Orb", True)] * 3,
        {"Exalted Orb": _price(100)},
    )
    ocr.recognize.side_effect = [texts, [retry_text]]
    controller._prepare_retries.return_value = {0: (b"variant",)}

    result = controller.scan(
        _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
    )

    assert [row.text for row in result.rows] == [label]


@pytest.mark.parametrize(
    ("name", "markers", "label"),
    [
        ("Divine Orb", ("lox", "IOX", "lox"), "50 ex"),
        ("Chaos Orb", ("lox", "IOX", "lox"), "50 ex"),
        ("Exalted Orb", ("lox", "IOX", "lox"), "5 ex/each"),
        ("Divine Orb", ("lox", "lox", "1x"), "5 ex/each"),
        ("Divine Orb", ("8x", "8x", "8x"), "5 ex/each"),
        ("Divine Orb", ("10x", "10x", "10x"), "50 ex"),
        ("Chaos Orb", ("10x", "10x", "10x"), "50 ex"),
        ("Exalted Orb", ("10x", "10x", "10x"), "5 ex/each"),
    ],
)
def test_scan_only_totals_stack_sizes_the_reward_is_offered_in(name, markers, label):
    ocr = Mock()
    # The retry images read the row exactly as the frames did.
    ocr.recognize.side_effect = [[f"{marker} {name}" for marker in markers]] * 2
    controller = ScanController(
        ocr,
        SafeRewardNameResolver(*load_reward_name_bundle()),
        _StubPrices({name: _price(100)}),
        lambda: "Test League",
        Mock(return_value={0: (b"adaptive", b"larger", b"masked")}),
    )

    result = controller.scan(
        _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
    )

    assert [row.text for row in result.rows] == [label]


def test_scan_refuses_to_show_anything_when_no_name_is_safe():
    controller, _ocr = _controller([None] * 3)

    with pytest.raises(ScanError, match="identified safely"):
        controller.scan(
            _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
        )


def test_scan_reports_a_missing_conversion_rate():
    controller, _ocr = _controller(
        [("Exalted Orb", "Exalted Orb", True)] * 3,
        {"Exalted Orb": _price(100)},
        exalted_chaos=None,
    )

    with pytest.raises(ScanError, match="Exalted Orb conversion rate"):
        controller.scan(
            _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
        )


def test_scan_shows_an_identified_reward_that_has_no_listing():
    controller, _ocr = _controller([("Exalted Orb", "Exalted Orb", True)] * 3)

    result = controller.scan(
        _three_frames(), vertical_offset=0, vertical_scale=1, panel_right=200,
    )

    assert result.rows == (
        RewardPriceRow(
            10, 30, NO_PRICE_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
        ),
    ), "a missing listing is a row with a reason on it, not a failed scan"
    assert result.stable_count == 1


def test_scan_marks_the_row_it_could_not_name_and_the_one_with_no_listing():
    resolutions = []
    for _ in range(3):
        resolutions.extend([
            ("Exalted Orb", "Exalted Orb", True),
            None,
            ("Chaos Orb", "Chaos Orb", True),
        ])
    controller, ocr = _controller(resolutions, {"Exalted Orb": _price(100)})
    ocr.recognize.return_value = ["1x Exalted Orb", "card", "1x Chaos Orb"] * 3
    bands = (RowBand(10, 30), RowBand(40, 60), RowBand(70, 90))
    frames = [_frame(bands, (b"a", b"b", b"c")) for _ in range(3)]

    result = controller.scan(
        frames, vertical_offset=0, vertical_scale=1, panel_right=200,
    )

    assert result.rows == (
        RewardPriceRow(10, 30, "5 ex", 5, highlighted=True, total_price=5),
        RewardPriceRow(
            40, 60, UNRECOGNIZED_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_UNRECOGNIZED,
        ),
        RewardPriceRow(
            70, 90, NO_PRICE_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
        ),
    ), "every detected card is accounted for, in the order it appears"
    assert result.stable_count == 2
    assert [row.status for row in result.rows].count(ROW_STATUS_PRICED) == 1


def test_scan_reports_an_empty_region_before_touching_the_ocr_helper():
    controller, ocr = _controller([])

    with pytest.raises(ScanError, match="No reward cards"):
        controller.scan(
            [_frame((), ())], vertical_offset=0, vertical_scale=1, panel_right=200,
        )
    ocr.start.assert_not_called()


def test_prefetch_swallows_a_price_service_failure():
    prices = Mock()
    prices.prefetch.side_effect = TimeoutError("poe.ninja is down")
    controller = ScanController(
        Mock(), Mock(), prices, lambda: "Test League", Mock(),
    )

    assert controller.prefetch_prices() == 0
