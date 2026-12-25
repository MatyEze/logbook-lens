"""Latin-script OCR text normalization and conservative reward-name matching.

This module is intentionally free of Qt imports so the matching rules stay
unit-testable without a GUI toolkit.

The guiding rule is inherited from PoENavi: an unresolved row must never be
given a price.  Every relaxation below is paid for with an explicit trust
check, and any ambiguity resolves to "no match".
"""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from typing import Sequence

from .resources import resource_path

RANDOM_CURRENCY_REWARD_ID = "expedition-overlay:special:random-currency"

# The Expedition panel can offer an unidentified currency reward.  It has no
# poe.ninja listing, so it is mapped to a sentinel identity and rendered
# without a price.
SPECIAL_REWARD_ALIASES: dict[str, str] = {
    "Random Currency": RANDOM_CURRENCY_REWARD_ID,
}

# Exact post-normalization keys observed to be misread by Windows OCR on the
# English client, mapped to the key they should have produced.  Kept empty
# until a misread is actually observed: inventing corrections would make the
# matcher trust reads it has never seen.
EXACT_OCR_KEY_CORRECTIONS: dict[str, str] = {}

DEFAULT_ITEMS_PATH = resource_path("data", "expedition_ocr_items.json")

_QUANTITY_MARKER = re.compile(
    r"(?:^|\s|[|'\"’·,.])"
    r"(?:(?P<count>\d{1,3})\s*(?:[xX×,=])|(?P<one>[lI|]\s*[xX×]|ⅸ))\s*",
)
#: What a lost leading digit looks like in front of a marker: ``1 2x``, ``|2x``.
_POSSIBLE_LOST_DIGIT = re.compile(
    r"(?:[0-9|]|(?:^|[^A-Za-z])[oOdDqQlIi!/\\\[\]sSbBzZgG]+)$",
)
# Stack sizes the Expedition panel offers as of game 1.0.0, taken from
# third-party reward lists.  A patch can change them: update both sets here.
# Ten is offered only for the rewards in the second set.
EXPEDITION_STACK_SIZES = frozenset({1, 2, 3, 4, 5, 6, 10})
STACK_OF_TEN_REWARDS = frozenset({"Divine Orb", "Chaos Orb"})
#: Windows OCR reads of ``10x`` such as ``lox``, ``IOX`` and ``1 Ox``.
_MISREAD_TEN_MARKER = re.compile(r"(?<![a-z0-9|])[1li] ?[o0]x", re.IGNORECASE)
#: Windows OCR read of ``1x`` in the game font.  The adaptive retry images can
#: also read ``3x`` this way, which only ever turns a confirmation down.
_MISREAD_ONE_MARKER = re.compile(r"(?<![A-Za-z0-9|])ix(?=\s)")
#: How closely the text after a marker must read like the confirmed reward name.
_QUANTITY_NAME_SCORE = 0.72
_LEVEL_NUMBER = re.compile(r"level(\d+)")


def normalize_text(text: str) -> str:
    """Fold OCR text to lowercase alphanumerics separated by single spaces.

    Diacritics are stripped so a Latin-script recognizer that drops or adds an
    accent still lands on the same key as the dictionary entry.
    """
    text = unicodedata.normalize("NFKD", text.casefold()).replace("×", "x")
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def quantity_marker(text: str) -> tuple[int, int] | None:
    """Return the first stack marker as ``(quantity, end offset)``.

    Windows OCR renders the visual multiplication sign as ``x``, ``,`` or
    ``=``, and renders ``1x`` as ``lx`` or ``Ix``.
    """
    match = _QUANTITY_MARKER.search(text)
    if match is None:
        return None
    return (int(match.group("count")) if match.group("count") else 1, match.end())


def strip_quantity(text: str) -> tuple[int | None, str]:
    """Split the leading stack marker from a noisy OCR string."""
    marker = quantity_marker(text)
    if marker is None:
        return None, normalize_text(text)
    quantity, end = marker
    return quantity, normalize_text(text[end:])


def parse_quantity_ocr(text: str) -> int | None:
    """Read only a *leading* stack marker, so item text never becomes a count."""
    compact = re.sub(r"\s+", "", text).replace("×", "x").replace("X", "x")
    compact = re.sub(r"^[|'\"’·,.]+", "", compact)
    match = re.match(r"(\d{1,3})(?:x|,|=)", compact)
    if match:
        return int(match.group(1))
    if re.match(r"(?:[lI|]x|ⅸ)", compact, re.IGNORECASE):
        return 1
    return None


def is_offered_stack_size(name: str, quantity: int) -> bool:
    """Return whether the panel can offer ``name`` in a stack of ``quantity``."""
    if quantity == 10:
        return name in STACK_OF_TEN_REWARDS
    return quantity in EXPEDITION_STACK_SIZES


def read_stack_quantity(text: str, name: str) -> int | None:
    """Return the stack size printed in front of ``name``, or ``None`` if unsure.

    The result multiplies a price, so this is stricter than the markers used to
    find a name: the marker must sit directly before the name, nothing around it
    may look like another digit, and every marker in the text must agree.
    A misread ``10x`` is only repaired for rewards that come in tens.

    Only the marker's own line is searched for a lost digit: the rune icons on
    the left of a card come back as a separate line of noise such as ``119]``.
    """
    text = _MISREAD_ONE_MARKER.sub("1x", text)
    if name in STACK_OF_TEN_REWARDS:
        text = _MISREAD_TEN_MARKER.sub("10x", text)
    name_key = candidate_key(name)
    quantities: set[int] = set()
    for match in _QUANTITY_MARKER.finditer(text):
        following = text[match.end():]
        if not any(
            SequenceMatcher(None, candidate_key(part), name_key).ratio()
            >= _QUANTITY_NAME_SCORE
            for part in (following, *following.splitlines()[:1])
        ):
            continue
        count = match.group("count")
        preceding = text[: match.start("count" if count else "one")]
        preceding = preceding.rpartition("\n")[2]
        if (
            _POSSIBLE_LOST_DIGIT.search(preceding.rstrip(" \t\r\n'\"’·,."))
            or following[:1].isdigit()
            or _QUANTITY_MARKER.match(following)
            or (count and count.startswith("0"))
        ):
            return None
        quantities.add(int(count) if count else 1)
    return quantities.pop() if len(quantities) == 1 else None


def reward_text_candidates(text: str) -> tuple[str, ...]:
    """Return quantity-anchored and per-line name candidates, best first."""
    lines = [line for line in re.split(r"[\r\n]+", text) if line.strip()]
    candidates: list[str] = []
    for source in (*lines, text):
        marker = quantity_marker(source)
        if marker is not None:
            candidate = normalize_text(source[marker[1]:])
            if candidate and candidate not in candidates:
                candidates.append(candidate)
    for source in lines:
        candidate = normalize_text(source)
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    normalized = normalize_text(text)
    if normalized and normalized not in candidates:
        candidates.append(normalized)
    return tuple(candidates)


def candidate_key(text: str) -> str:
    """Return the whitespace-insensitive comparison key for a name."""
    return normalize_text(text).replace(" ", "")


def level_number(text: str) -> int | None:
    """Return the gem level a name carries, e.g. ``Uncut Skill Gem (Level 12)``."""
    match = _LEVEL_NUMBER.search(candidate_key(text))
    return int(match.group(1)) if match else None


def match_item_name(
    text: str,
    candidates: Sequence[str],
    *,
    minimum_score: float = 0.72,
    minimum_margin: float = 0.06,
) -> tuple[str, float | None, float | None, bool]:
    """Return the best dictionary candidate and a conservative trust decision.

    The fourth element is the only one callers may act on: a match that is not
    trusted must be treated as "unknown row", never as a weak guess.
    """
    key = candidate_key(text)
    key = EXACT_OCR_KEY_CORRECTIONS.get(key, key)
    if not key or not candidates:
        return "", None, None, False

    observed_level = level_number(text)
    if observed_level is not None:
        candidates = [
            candidate for candidate in candidates
            if level_number(candidate) == observed_level
        ]
        if not candidates:
            return "", None, None, False

    scored = sorted(
        (
            (SequenceMatcher(None, key, candidate_key(candidate)).ratio(), candidate)
            for candidate in candidates
            if candidate_key(candidate)
        ),
        reverse=True,
    )
    if not scored:
        return "", None, None, False
    best_score, best = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0.0
    margin = best_score - second_score
    trusted = best_score >= minimum_score and (
        best_score == 1.0 or margin >= minimum_margin
    )

    best_level = level_number(best)
    if (
        observed_level is not None
        and observed_level == best_level
        and best_score >= max(minimum_score, 0.85)
    ):
        trusted = True

    # A noisy read of e.g. "Chaos Orb (Greater)" must not silently become the
    # unqualified base currency.  Require a near-exact read whenever the chosen
    # base has parenthesized variants in the dictionary.
    best_key = candidate_key(best)
    has_qualified_variant = any(
        candidate != best
        and candidate_key(candidate).startswith(best_key)
        and "(" in candidate
        for candidate in candidates
    )
    if has_qualified_variant and "(" not in text and best_score < 0.95:
        trusted = False

    has_level_variant = any(
        candidate != best
        and candidate_key(candidate) == best_key
        and level_number(candidate) is not None
        for candidate in candidates
    )
    if observed_level is None and (best_level is not None or has_level_variant):
        trusted = False
    return best, best_score, margin, trusted


def load_reward_names(path: Path | None = None) -> tuple[str, ...]:
    """Load the packaged English reward names plus the special rewards."""
    names, _version = load_reward_name_bundle(path)
    return names


def load_reward_name_bundle(path: Path | None = None) -> tuple[tuple[str, ...], str]:
    """Load reward names together with a version that pins the exact bytes.

    The version is part of every resolver cache key, so replacing the
    dictionary can never serve a stale resolution.
    """
    source = path or DEFAULT_ITEMS_PATH
    content = source.read_bytes()
    loaded = json.loads(content.decode("utf-8"))
    names = [
        str(row["en"]) for row in loaded.get("items", ()) if row.get("en")
    ]
    names.extend(SPECIAL_REWARD_ALIASES)
    special_bytes = json.dumps(
        SPECIAL_REWARD_ALIASES, ensure_ascii=False, sort_keys=True,
    ).encode("utf-8")
    return tuple(dict.fromkeys(names)), sha256(content + special_bytes).hexdigest()


class SafeRewardNameResolver:
    """Resolve an OCR row to a reward name, caching only trusted results."""

    def __init__(self, names: Sequence[str], dictionary_version: str):
        self.dictionary_version = dictionary_version
        self._candidates = tuple(dict.fromkeys(names))
        self._cache: dict[tuple[str, str], tuple[str, str, bool]] = {}

    @property
    def candidates(self) -> tuple[str, ...]:
        return self._candidates

    def resolve(self, raw_text: str) -> tuple[str, str, bool] | None:
        """Return ``(display name, price name, exact)`` or ``None`` if unsafe.

        ``price name`` is the poe.ninja lookup key, which differs from the
        display name only for special rewards that have no listing.
        """
        key = (self.dictionary_version, normalize_text(raw_text))
        if not key[1]:
            return None
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        matches: list[tuple[str, bool]] = []
        for item_text in reward_text_candidates(raw_text):
            best, score, _margin, trusted = match_item_name(
                item_text, self._candidates,
            )
            if trusted and score is not None:
                matches.append((best, score == 1.0))

        exact_names = {best for best, exact in matches if exact}
        if len(exact_names) > 1:
            return None
        if exact_names:
            best = exact_names.pop()
            exact_match = True
        else:
            names = {best for best, _exact in matches}
            if len(names) != 1:
                return None
            best = names.pop()
            exact_match = False

        resolved = (best, SPECIAL_REWARD_ALIASES.get(best, best), exact_match)
        if len(self._cache) >= 2048:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = resolved
        return resolved
