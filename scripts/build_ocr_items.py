"""Build the packaged English reward-name dictionary used for OCR matching.

The names come from an official Trade API ``items`` snapshot, because those are
exactly the strings the game client renders and therefore what the OCR reads.
poe.ninja's Expedition reward categories then restrict that list to names the
panel can actually offer and the tool can actually price, minus a reviewed
exclusion list.

Run it manually when a new league changes the reward pool::

    python scripts/build_ocr_items.py \
        --en vendor-sources/items_en.json \
        --league "Forbidden Rites" \
        --output data/expedition_ocr_items.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

#: Trade API item groups that can contain an Expedition reward.
DEFAULT_GROUPS = ("currency", "gem", "map")
EXPEDITION_REWARD_TYPES = ("Currency", "Expedition", "UncutGems", "Runes", "Verisium")
EXCHANGE_OVERVIEW_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
# Mirrors expedition_overlay.version.APP_ID. This script runs standalone,
# without src/ on the path, so the constant is repeated rather than imported.
USER_AGENT = "LogbookLens"
SCHEMA_VERSION = 1

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXCLUSIONS_PATH = _PROJECT_ROOT / "data" / "expedition_ocr_excluded_items.json"
DEFAULT_OUTPUT_PATH = _PROJECT_ROOT / "data" / "expedition_ocr_items.json"


def load_excluded_names(path: Path, league: str) -> set[str]:
    """Load reviewed exclusions for exactly one league."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    leagues = payload.get("leagues")
    if not isinstance(leagues, dict):
        raise TypeError("Reward exclusions must contain a leagues object")
    matching = [
        name for name in leagues
        if str(name).strip().casefold() == league.strip().casefold()
    ]
    if len(matching) > 1:
        raise ValueError("Reward exclusions contain duplicate league names")
    if not matching:
        return set()
    review = leagues[matching[0]]
    if not isinstance(review, dict):
        raise TypeError("A league review must be an object")
    items = review.get("items")
    if not isinstance(items, list):
        raise TypeError("Reward exclusions must contain an items list")
    names = [str(item).strip() for item in items]
    if any(not name for name in names):
        raise ValueError("Reward exclusions contain a blank name")
    if len(names) != len(set(names)):
        raise ValueError("Reward exclusions contain duplicate names")
    return set(names)


def _group_entries(snapshot: dict) -> dict[str, list[dict]]:
    return {
        str(group.get("id")): list(group.get("entries", ()))
        for group in snapshot.get("result", ())
        if str(group.get("id")) in DEFAULT_GROUPS
    }


def build_items(
    english: dict, reward_names: set[str], japanese: dict | None = None,
) -> list[dict[str, str]]:
    """Keep the client's English reward names, with an optional Japanese note.

    ``[DNT]`` entries are internal placeholders the client never renders, and a
    Japanese name that maps to more than one English name is ambiguous, so its
    reference value is dropped rather than guessed.
    """
    en_groups = _group_entries(english)
    ja_groups = _group_entries(japanese) if japanese else {}
    reference: dict[str, set[str]] = {}
    names: list[str] = []
    for group_id, en_entries in en_groups.items():
        ja_entries = ja_groups.get(group_id)
        if ja_entries is not None and len(ja_entries) != len(en_entries):
            raise ValueError(f"Trade item group is not aligned: {group_id}")
        for index, en_entry in enumerate(en_entries):
            ja_entry = ja_entries[index] if ja_entries is not None else {}
            for field in ("name", "type"):
                en_name = str(en_entry.get(field, "")).strip()
                if not en_name or en_name.startswith("[DNT]"):
                    continue
                if en_name not in reward_names:
                    continue
                names.append(en_name)
                ja_name = str(ja_entry.get(field, "")).strip()
                if ja_name and not ja_name.startswith("[DNT]"):
                    reference.setdefault(en_name, set()).add(ja_name)
    items: list[dict[str, str]] = []
    for en_name in sorted(dict.fromkeys(names)):
        item = {"en": en_name}
        ja_names = reference.get(en_name, set())
        if len(ja_names) == 1:
            item["ja"] = next(iter(ja_names))
        items.append(item)
    return items


def fetch_reward_names(league: str) -> set[str]:
    """Read the current Expedition reward pool from poe.ninja."""
    names: set[str] = set()
    for type_name in EXPEDITION_REWARD_TYPES:
        url = (
            f"{EXCHANGE_OVERVIEW_URL}?league={quote(league, safe='')}"
            f"&type={quote(type_name, safe='')}"
        )
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
        category_names = {
            str(item.get("name", "")).strip()
            for item in payload.get("items", ())
            if str(item.get("name", "")).strip()
        }
        if not category_names:
            raise ValueError(f"Empty poe.ninja reward category: {type_name}")
        names.update(category_names)
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--en", type=Path, required=True, help="items_en.json snapshot")
    parser.add_argument("--ja", type=Path, help="items_ja.json snapshot (reference only)")
    parser.add_argument("--league", required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--exclusions", type=Path, default=DEFAULT_EXCLUSIONS_PATH)
    args = parser.parse_args()

    english = json.loads(args.en.read_text(encoding="utf-8"))
    japanese = (
        json.loads(args.ja.read_text(encoding="utf-8")) if args.ja else None
    )
    excluded_names = load_excluded_names(args.exclusions, args.league)
    reward_names = fetch_reward_names(args.league) - excluded_names
    items = build_items(english, reward_names, japanese)

    missing = sorted(reward_names - {item["en"] for item in items})
    if missing:
        raise ValueError(
            "The Trade item snapshot does not contain reward names: "
            + ", ".join(missing)
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "source": (
                    "Official Trade API item names, restricted to the poe.ninja "
                    "PoE2 Currency Exchange reward categories and a reviewed "
                    "exclusion list"
                ),
                "league": args.league,
                "categories": list(EXPEDITION_REWARD_TYPES),
                "excluded_items": len(excluded_names),
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
