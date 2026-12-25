"""Scan orchestration: OCR rows to priced overlay rows.

The controller owns the safety rules that decide whether a reward row may be
shown at all.  It is deliberately free of Qt imports: it consumes already
prepared frames and returns plain data, so the whole decision pipeline can be
tested without a screen, a game client or an event loop.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Literal, Sequence

from .matching import (
    RANDOM_CURRENCY_REWARD_ID,
    SafeRewardNameResolver,
    is_offered_stack_size,
    normalize_text,
    read_stack_quantity,
)
from .pricing import ExpeditionPriceService, RewardPrice

if TYPE_CHECKING:  # pragma: no cover - annotations only, keeps Qt out of import
    from .ocr import PreparedOcrFrame, RowBand, WindowsOcrServer

#: What became of one detected row, so the overlay can say why it has no price.
ROW_STATUS_PRICED = "priced"
ROW_STATUS_MESSAGE = "message"
ROW_STATUS_UNRECOGNIZED = "unrecognized"
ROW_STATUS_NO_PRICE = "no_price"
RowStatus = Literal["priced", "message", "unrecognized", "no_price"]
#: The two statuses that mean "this row was seen and still has no price".
MARKER_ROW_STATUSES = (ROW_STATUS_UNRECOGNIZED, ROW_STATUS_NO_PRICE)

UNRECOGNIZED_ROW_TEXT = "Unrecognized"
NO_PRICE_ROW_TEXT = "No poe.ninja price"

#: Shown instead of a price when the panel offers an unidentified currency.
RANDOM_CURRENCY_MESSAGES: tuple[str, ...] = (
    "Random currency: no listing",
    "Value depends on the roll",
    "Unknown until it drops",
    "Not priced by poe.ninja",
    "Anything from the currency pool",
)


class ScanError(RuntimeError):
    """A scan that stopped with an actionable reason for the user."""

    def __init__(self, message: str, steps: Sequence[str] = ()):
        super().__init__(message)
        self.steps = tuple(steps)


@dataclass(frozen=True)
class RewardIdentity:
    """One detected reward row, resolved to a name or left blank if unsafe."""

    top: int
    bottom: int
    display_name: str
    price_name: str
    exact_match: bool = False
    #: Stack size, or ``None`` when it could not be read reliably.
    quantity: int | None = None


@dataclass(frozen=True)
class RewardPriceRow:
    """One overlay line, positioned in client coordinates."""

    top: int
    bottom: int
    text: str
    unit_price: float | None
    highlighted: bool = False
    show_currency_icon: bool = True
    #: A priced row by default, so every existing constructor keeps its meaning.
    status: RowStatus = ROW_STATUS_PRICED
    #: Value of the whole stack, or ``None`` when its size is unknown.
    total_price: float | None = None


@dataclass(frozen=True)
class ScanResult:
    """Everything the overlay and the visibility monitor need after a scan."""

    rows: tuple[RewardPriceRow, ...]
    stable_count: int
    source_width: int
    source_height: int
    panel_right: int
    capture_panel_width: int
    bands: tuple["RowBand", ...]
    steps: tuple[str, ...] = ()


def stable_reward_identities(
    frames: list[list[RewardIdentity]], *, required_votes: int = 2,
) -> list[RewardIdentity]:
    """Keep only row identities that agree across the captured frames."""
    return list(stable_identities_by_index(
        frames, required_votes=required_votes,
    ).values())


def stable_identities_by_index(
    frames: list[list[RewardIdentity]], *, required_votes: int = 2,
) -> dict[int, RewardIdentity]:
    """Resolve every row index to the identity the frames agree on, if any.

    A single fuzzy read is never enough; a single *exact* read is, as long as
    no other frame read that row as something else. The row index is kept
    because a row that never agreed still has to be marked on screen, and its
    position comes from the band at the same index.

    The quantity is held to a stricter rule than the name, because a wrong one
    silently multiplies the price: see :func:`_agreed_quantity`.
    """
    if not frames:
        return {}
    max_rows = max((len(frame) for frame in frames), default=0)
    stable: dict[int, RewardIdentity] = {}
    for index in range(max_rows):
        rows = [frame[index] for frame in frames if index < len(frame)]
        named_rows = [row for row in rows if row.price_name]
        votes = Counter(row.price_name for row in named_rows)
        if not votes:
            continue
        name, count = votes.most_common(1)[0]
        if count >= required_votes:
            agreeing = [row for row in named_rows if row.price_name == name]
        else:
            exact_rows = [row for row in named_rows if row.exact_match]
            exact_names = {row.price_name for row in exact_rows}
            if len(exact_names) != 1:
                continue
            exact_name = exact_names.pop()
            agreeing = [row for row in exact_rows if row.price_name == exact_name]
        agreeing.sort(key=lambda row: (row.top, row.bottom))
        stable[index] = replace(
            agreeing[len(agreeing) // 2],
            quantity=_agreed_quantity(
                agreeing, named_rows, required_votes=required_votes,
            ),
        )
    return stable


def _agreed_quantity(
    agreeing: Sequence[RewardIdentity],
    named_rows: Sequence[RewardIdentity],
    *,
    required_votes: int,
) -> int | None:
    """Return the quantity enough frames read, unless any frame read another.

    Frames that could not read a quantity do not vote either way. A size the
    panel never offers for this reward is a misread: it still counts as a
    disagreement, and is never returned even when every frame repeats it.
    """
    quantities = {row.quantity for row in named_rows if row.quantity is not None}
    votes = sum(row.quantity is not None for row in agreeing)
    if len(quantities) != 1 or votes < required_votes:
        return None
    quantity = quantities.pop()
    offered = is_offered_stack_size(agreeing[0].display_name, quantity)
    return quantity if offered else None


def select_retry_resolution(
    resolved: Sequence[tuple[str, str, bool] | None],
) -> tuple[str, str, bool] | None:
    """Select one safe identity from alternate views of the same source row."""
    valid = [value for value in resolved if value is not None]
    if not valid:
        return None
    exact = [value for value in valid if value[2]]
    if len({value[1] for value in exact}) > 1:
        return None
    if exact:
        return exact[0]
    return valid[0] if len({value[1] for value in valid}) == 1 else None


def retry_unresolved_identities(
    prepared: Sequence["PreparedOcrFrame"],
    frames: list[list[RewardIdentity]],
    ocr: "WindowsOcrServer",
    resolver: SafeRewardNameResolver,
    prepare_retries: Callable[
        ["PreparedOcrFrame", Sequence[int]], dict[int, tuple[bytes, ...]]
    ],
) -> tuple[int, int, list[str]]:
    """Re-run only unresolved rows with alternate preprocessing variants."""
    requests: list[bytes] = []
    groups: list[tuple[int, int, int]] = []
    max_rows = max((len(frame) for frame in frames), default=0)
    already_stable = {
        row_index
        for row_index in range(max_rows)
        if stable_reward_identities([
            [frame[row_index]] if row_index < len(frame) else []
            for frame in frames
        ])
    }
    for frame_index, (prepared_frame, frame) in enumerate(zip(prepared, frames)):
        unresolved = [
            row_index
            for row_index, row in enumerate(frame)
            if not row.price_name and row_index not in already_stable
        ]
        if not unresolved:
            continue
        for row_index, images in prepare_retries(prepared_frame, unresolved).items():
            groups.append((frame_index, row_index, len(images)))
            requests.extend(images)
    if not requests:
        return 0, 0, []

    raw_texts = ocr.recognize(requests)
    recovered = 0
    offset = 0
    for frame_index, row_index, image_count in groups:
        raw_group = raw_texts[offset : offset + image_count]
        offset += image_count
        selected = select_retry_resolution([
            resolver.resolve(raw_text) for raw_text in raw_group
        ])
        if selected is None:
            continue
        display_name, price_name, exact_match = selected
        # The variants are views of one frame, so together they cast one vote.
        quantities = {
            read_stack_quantity(raw_text, display_name) for raw_text in raw_group
        } - {None}
        row = frames[frame_index][row_index]
        frames[frame_index][row_index] = RewardIdentity(
            row.top, row.bottom, display_name, price_name, exact_match,
            quantity=quantities.pop() if len(quantities) == 1 else None,
        )
        recovered += 1
    return recovered, len(groups), raw_texts


def confirm_stack_quantities(
    prepared: Sequence["PreparedOcrFrame"],
    frames: list[list[RewardIdentity]],
    stable: dict[int, RewardIdentity],
    ocr: "WindowsOcrServer",
    prepare_retries: Callable[
        ["PreparedOcrFrame", Sequence[int]], dict[int, tuple[bytes, ...]]
    ],
) -> tuple[dict[int, RewardIdentity], int, int]:
    """Re-read every quantity above one before it may multiply a price.

    The frames of a still panel are nearly identical, so they can all repeat the
    same misread; the alternate preprocessings are the independent opinion. At
    least one of them must read the same quantity and none may read another.
    Otherwise the quantity becomes unknown, never a different number.

    Returns the updated rows with the confirmed and the attempted counts.
    """
    rows_by_frame: dict[int, list[int]] = {}
    for row_index, row in stable.items():
        if (
            row.quantity is None
            or row.quantity <= 1
            or row.price_name == RANDOM_CURRENCY_REWARD_ID
        ):
            continue
        frame_index = next(
            index for index, frame in enumerate(frames)
            if row_index < len(frame)
            and frame[row_index].price_name == row.price_name
            and frame[row_index].quantity == row.quantity
        )
        rows_by_frame.setdefault(frame_index, []).append(row_index)

    requests: list[bytes] = []
    groups: list[tuple[int, int]] = []
    for frame_index, row_indices in rows_by_frame.items():
        images_by_row = prepare_retries(prepared[frame_index], row_indices)
        for row_index in row_indices:
            images = images_by_row.get(row_index, ())
            groups.append((row_index, len(images)))
            requests.extend(images)
    raw_texts = ocr.recognize(requests) if requests else []

    result = dict(stable)
    confirmed = 0
    offset = 0
    for row_index, image_count in groups:
        row = stable[row_index]
        readings = {
            read_stack_quantity(raw_text, row.display_name)
            for raw_text in raw_texts[offset : offset + image_count]
        } - {None}
        offset += image_count
        if readings == {row.quantity}:
            confirmed += 1
        else:
            result[row_index] = replace(row, quantity=None)
    return result, confirmed, len(groups)


def format_exalted_price(value: float, *, per_unit: bool) -> str:
    """Format a price with a precision that suits its magnitude.

    ``/each`` marks a price that covers one unit, not the whole stack.
    """
    if value < 0.01:
        amount = "<0.01"
    elif value < 1:
        amount = f"{value:.2f}".rstrip("0").rstrip(".")
    elif value < 10:
        amount = f"{value:.1f}".rstrip("0").rstrip(".")
    else:
        amount = f"{value:.0f}"
    return f"{amount} ex/each" if per_unit else f"{amount} ex"


def _known_value(row: RewardPriceRow) -> float | None:
    """Return the least a priced row is worth, or ``None`` without a price.

    A row of unknown stack size holds at least one unit, so its unit price is a
    lower bound of its total.
    """
    if row.status != ROW_STATUS_PRICED:
        return None
    return row.unit_price if row.total_price is None else row.total_price


def highlight_highest_price_rows(rows: list[RewardPriceRow]) -> list[RewardPriceRow]:
    """Mark every row that ties for the highest known value."""
    values = [_known_value(row) for row in rows]
    highest = max((value for value in values if value is not None), default=None)
    return [
        replace(row, highlighted=value is not None and value == highest)
        for row, value in zip(rows, values)
    ]


def priceable_reward_identities(
    rows: Sequence[RewardIdentity],
) -> list[RewardIdentity]:
    return [row for row in rows if row.price_name != RANDOM_CURRENCY_REWARD_ID]


def build_reward_display_rows(
    rows: Sequence[RewardIdentity],
    prices: dict[str, RewardPrice],
    exalted_chaos: float | None,
    *,
    vertical_offset: int,
    vertical_scale: float,
) -> list[RewardPriceRow]:
    """Convert priced identities into overlay rows in client coordinates."""
    special_message = (
        random.choice(RANDOM_CURRENCY_MESSAGES)
        if any(row.price_name == RANDOM_CURRENCY_REWARD_ID for row in rows)
        else ""
    )
    display_rows: list[RewardPriceRow] = []
    for row in rows:
        top = round(vertical_offset + row.top * vertical_scale)
        bottom = round(vertical_offset + row.bottom * vertical_scale)
        if row.price_name == RANDOM_CURRENCY_REWARD_ID:
            display_rows.append(RewardPriceRow(
                top, bottom, special_message, None,
                show_currency_icon=False, status=ROW_STATUS_MESSAGE,
            ))
            continue
        price = prices.get(row.price_name)
        if price is None or price.chaos <= 0 or not exalted_chaos:
            # The name was confirmed, so silence would look like a row that
            # was never read. Say that poe.ninja is the one with nothing.
            display_rows.append(RewardPriceRow(
                top, bottom, NO_PRICE_ROW_TEXT, None,
                show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
            ))
            continue
        value = price.chaos / exalted_chaos
        total = None if row.quantity is None else value * row.quantity
        text = (
            format_exalted_price(value, per_unit=True)
            if total is None
            else format_exalted_price(total, per_unit=False)
        )
        display_rows.append(RewardPriceRow(
            top, bottom, text, value, total_price=total,
        ))
    return sorted(highlight_highest_price_rows(display_rows), key=lambda row: row.top)


def unrecognized_display_rows(
    bands: Sequence["RowBand"],
    recognized_indices: set[int],
    *,
    vertical_offset: int,
    vertical_scale: float,
) -> list[RewardPriceRow]:
    """Mark every detected band whose reward name never became safe to show.

    Positions come from the first frame's bands: the identities agree by row
    index, so the band at an index nobody could name is exactly the card the
    player is looking at.
    """
    return [
        RewardPriceRow(
            round(vertical_offset + band.top * vertical_scale),
            round(vertical_offset + band.bottom * vertical_scale),
            UNRECOGNIZED_ROW_TEXT,
            None,
            show_currency_icon=False,
            status=ROW_STATUS_UNRECOGNIZED,
        )
        for index, band in enumerate(bands)
        if index not in recognized_indices
    ]


class ScanController:
    """Turn prepared capture frames into priced overlay rows."""

    def __init__(
        self,
        ocr: "WindowsOcrServer",
        resolver: SafeRewardNameResolver,
        prices: ExpeditionPriceService,
        league_getter: Callable[[], str],
        prepare_retries: Callable[
            ["PreparedOcrFrame", Sequence[int]], dict[int, tuple[bytes, ...]]
        ],
    ):
        self._ocr = ocr
        self._resolver = resolver
        self._prices = prices
        self._league_getter = league_getter
        self._prepare_retries = prepare_retries

    def prefetch_prices(self) -> int:
        """Warm the price cache; failures are silent because the scan retries."""
        try:
            return self._prices.prefetch(self._league_getter())
        except Exception:  # noqa: BLE001 - on-demand lookup remains available
            return 0

    def scan(
        self,
        prepared: Sequence["PreparedOcrFrame"],
        *,
        vertical_offset: int,
        vertical_scale: float,
        panel_right: int,
    ) -> ScanResult:
        """Run the full pipeline and raise :class:`ScanError` if nothing is safe."""
        if not prepared:
            raise ScanError("No frames were captured.")
        steps: list[str] = [
            "Rows detected: "
            + "/".join(str(len(frame.images)) for frame in prepared)
        ]

        crops = [crop for frame in prepared for crop in frame.images]
        if not crops:
            raise ScanError(
                "No reward cards were found in the selected region. "
                "Check the region under Set region.",
                steps,
            )
        self._ocr.start()
        raw_texts = self._ocr.recognize(crops)
        steps.append(
            f"OCR returned text for {sum(bool(t.strip()) for t in raw_texts)}"
            f"/{len(crops)} rows"
        )

        frames = self._resolve_frames(prepared, raw_texts)
        recovered, attempted, retry_texts = retry_unresolved_identities(
            prepared, frames, self._ocr, self._resolver, self._prepare_retries,
        )
        if attempted:
            steps.append(f"Retry pass recovered {recovered}/{attempted} rows")

        by_index, confirmed, checked = confirm_stack_quantities(
            prepared, frames, stable_identities_by_index(frames),
            self._ocr, self._prepare_retries,
        )
        if checked:
            steps.append(f"Stack sizes confirmed: {confirmed}/{checked}")
        recognized = {
            index for index, row in by_index.items() if row.price_name
        }
        stable = [by_index[index] for index in sorted(recognized)]
        steps.append(f"Names confirmed across frames: {len(stable)}")
        if not stable:
            samples = list(dict.fromkeys(
                normalize_text(text)
                for text in (*raw_texts, *retry_texts)
                if text.strip()
            ))[:5]
            if samples:
                steps.append("OCR samples: " + " / ".join(samples))
            raise ScanError("No reward name could be identified safely.", steps)

        rows = self._price_rows(
            stable,
            steps,
            vertical_offset=vertical_offset,
            vertical_scale=vertical_scale,
        )
        first = prepared[0]
        rows = sorted(
            rows + unrecognized_display_rows(
                first.bands,
                recognized,
                vertical_offset=vertical_offset,
                vertical_scale=vertical_scale,
            ),
            key=lambda row: row.top,
        )
        return ScanResult(
            rows=tuple(rows),
            stable_count=len(stable),
            source_width=first.width,
            source_height=first.height,
            panel_right=panel_right,
            capture_panel_width=first.panel_width,
            bands=tuple(first.bands),
            steps=tuple(steps),
        )

    def _resolve_frames(
        self, prepared: Sequence["PreparedOcrFrame"], raw_texts: Sequence[str],
    ) -> list[list[RewardIdentity]]:
        frames: list[list[RewardIdentity]] = []
        offset = 0
        for prepared_frame in prepared:
            frame: list[RewardIdentity] = []
            texts = raw_texts[offset : offset + len(prepared_frame.images)]
            for band, raw in zip(prepared_frame.bands, texts):
                resolved = self._resolver.resolve(raw)
                if resolved is None:
                    frame.append(RewardIdentity(band.top, band.bottom, "", ""))
                    continue
                display_name, price_name, exact_match = resolved
                frame.append(RewardIdentity(
                    band.top, band.bottom, display_name, price_name, exact_match,
                    quantity=read_stack_quantity(raw, display_name),
                ))
            frames.append(frame)
            offset += len(prepared_frame.images)
        return frames

    def _price_rows(
        self,
        stable: list[RewardIdentity],
        steps: list[str],
        *,
        vertical_offset: int,
        vertical_scale: float,
    ) -> list[RewardPriceRow]:
        league = self._league_getter()
        priceable = priceable_reward_identities(stable)
        prices: dict[str, RewardPrice] = {}
        exalted_chaos: float | None = None
        if priceable:
            prices = self._prices.lookup_rewards(
                tuple(row.price_name for row in priceable), league,
            )
            exalted_chaos = self._prices.exalted_chaos_rate(league)
            if not exalted_chaos:
                raise ScanError(
                    "Could not read the Exalted Orb conversion rate from poe.ninja.",
                    steps,
                )
        priced_count = sum(
            row.price_name in prices and prices[row.price_name].chaos > 0
            for row in priceable
        )
        steps.append(f"Priced {priced_count}/{len(priceable)} rewards ({league})")

        # A reward poe.ninja does not price is no longer a failed scan: the
        # row is shown with that reason on it, which is what the player needs.
        return build_reward_display_rows(
            stable, prices, exalted_chaos,
            vertical_offset=vertical_offset, vertical_scale=vertical_scale,
        )
