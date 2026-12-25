"""poe.ninja PoE2 Currency Exchange client for Expedition reward pricing.

Only the exchange-overview slice that Expedition rewards need is implemented.
This module is intentionally free of Qt imports.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable, Sequence
from urllib.parse import quote
from urllib.request import Request, urlopen

from .version import APP_ID, UPDATE_REPO_URL, __version__

EXCHANGE_OVERVIEW_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
INDEX_STATE_URL = "https://poe.ninja/poe2/api/data/index-state"
CACHE_TTL_SECONDS = 31 * 60
REQUEST_TIMEOUT_SECONDS = 30
# poe.ninja is a free service: identify the client and its version honestly so
# an operator can recognise this tool's traffic and reach the project.
USER_AGENT = f"{APP_ID}/{__version__} (+{UPDATE_REPO_URL})"

#: poe.ninja exchange categories that can contain an Expedition reward.
#: "Ritual" is here because poe.ninja lists the four Sagas under it.
EXPEDITION_REWARD_TYPES: tuple[str, ...] = (
    "Currency", "Expedition", "UncutGems", "Runes", "Verisium", "Ritual",
)

_OVERVIEW_SLUG_BY_TYPE = {
    "Currency": "currency",
    "Expedition": "expedition",
    "UncutGems": "uncut-gems",
    "Runes": "runes",
    "Verisium": "verisium",
}

# Private leagues have no poe.ninja economy data at all.
_PRIVATE_LEAGUE = re.compile(r"\(PL\d+\)$")


@dataclass(frozen=True)
class RewardPrice:
    """One reward's current value, always expressed in Chaos Orbs."""

    name: str
    chaos: float
    url: str
    source_type: str
    divine_chaos: float | None = None
    total_change: float | None = None
    quote_amount: float | None = None
    quote_currency: str | None = None


def default_exchange_fetcher(league: str, type_name: str) -> dict:
    url = (
        f"{EXCHANGE_OVERVIEW_URL}?league={quote(league, safe='')}"
        f"&type={quote(type_name, safe='')}"
    )
    return _fetch_json(url)


def default_index_state_fetcher() -> dict:
    return _fetch_json(INDEX_STATE_URL)


def _fetch_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return json.load(response)


def current_economy_leagues(
    fetcher: Callable[[], dict] = default_index_state_fetcher,
) -> tuple[str, ...]:
    """Return the leagues poe.ninja prices right now, in its own order.

    An unrecognized payload yields no leagues; network errors reach the caller.
    """
    payload = fetcher()
    leagues = payload.get("economyLeagues") if isinstance(payload, dict) else None
    if not isinstance(leagues, list):
        return ()
    names = (
        league.get("name") for league in leagues
        if isinstance(league, dict) and not league.get("isPrivate")
    )
    return tuple(
        name.strip() for name in names if isinstance(name, str) and name.strip()
    )


def is_priceable_league(league: str) -> bool:
    return bool(league) and not _PRIVATE_LEAGUE.search(league)


def league_has_ended(
    league: str, live_leagues: Sequence[str], *, custom: bool = False,
) -> bool:
    """Tell whether poe.ninja stopped tracking a league picked from its list.

    poe.ninja keeps answering for an ended league with its last prices, so the
    list of live leagues is the only sign. An empty list means "unknown", and
    a custom or private league was never expected to be on it.
    """
    if custom or not live_leagues or not is_priceable_league(league):
        return False
    return league.casefold() not in {name.casefold() for name in live_leagues}


def league_slug(league: str) -> str:
    if league == "Standard":
        return "standard"
    if league == "Hardcore":
        return "hardcore"
    hardcore = league.startswith(("Hardcore ", "HC "))
    value = league.removeprefix("Hardcore ").removeprefix("HC ").lower().replace(" ", "")
    return f"{value}hc" if hardcore else value


def details_slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = re.sub(r"[^a-zA-Z0-9:\- ]", "", normalized).lower()
    return normalized.replace(" ", "-")


def core_rate(core: dict, source: str, target: str) -> float | None:
    """Convert between two currencies using the payload's own rate table."""
    primary = str(core.get("primary", "")).casefold()
    rates = core.get("rates") or {}

    def relative_value(currency: str) -> float | None:
        if currency.casefold() == primary:
            return 1.0
        try:
            value = float(rates.get(currency.casefold(), 0))
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    source_value = relative_value(source)
    target_value = relative_value(target)
    if source_value is None or target_value is None:
        return None
    return target_value / source_value


def match_exchange_price(
    payload: dict, name: str, league: str, source_type: str,
) -> RewardPrice | None:
    """Resolve one exact English reward name inside an exchange payload.

    An ambiguous name (more than one listed item) resolves to ``None`` so an
    unrelated item's price can never be shown for a reward.
    """
    wanted = name.strip().casefold()
    if not wanted:
        return None
    matches = [
        row for row in payload.get("items", ())
        if str(row.get("id", "")) and str(row.get("name", "")).casefold() == wanted
    ]
    if len(matches) != 1:
        return None
    identity = matches[0]
    item_id = str(identity.get("id", ""))
    line = next(
        (row for row in payload.get("lines", ()) if str(row.get("id", "")) == item_id),
        None,
    )
    if line is None:
        return None

    primary = float(line.get("primaryValue", 0))
    core = payload.get("core") or {}
    primary_currency = str(core.get("primary", "")).casefold()
    if primary <= 0 or not primary_currency:
        return None
    primary_chaos_rate = core_rate(core, primary_currency, "chaos")
    if primary_chaos_rate is None:
        return None

    max_volume_rate = float(line.get("maxVolumeRate", 0))
    quote_currency = str(line.get("maxVolumeCurrency", "")).casefold()
    if max_volume_rate > 0 and quote_currency in {"divine", "exalted", "chaos"}:
        quote_amount = 1 / max_volume_rate
    else:
        quote_amount = primary
        quote_currency = primary_currency

    sparkline = line.get("sparkline") or {}
    total_change = sparkline.get("totalChange")
    return RewardPrice(
        name=str(identity.get("name", "")),
        chaos=primary * primary_chaos_rate,
        url=(
            f"https://poe.ninja/poe2/economy/{league_slug(league)}/"
            f"{_OVERVIEW_SLUG_BY_TYPE.get(source_type, details_slug(source_type))}/"
            f"{identity.get('detailsId', '')}"
        ),
        source_type=source_type,
        divine_chaos=core_rate(core, "divine", "chaos"),
        total_change=float(total_change) if total_change is not None else None,
        quote_amount=quote_amount,
        quote_currency=quote_currency,
    )


class ExpeditionPriceService:
    """Fetch, cache and match poe.ninja exchange payloads per league."""

    def __init__(
        self,
        fetcher: Callable[[str, str], dict] = default_exchange_fetcher,
        clock: Callable[[], float] = time.monotonic,
        *,
        max_workers: int = 4,
    ):
        self._fetcher = fetcher
        self._clock = clock
        self._max_workers = max_workers
        self._cache: dict[tuple[str, str], tuple[float, dict]] = {}
        self._fetch_locks: dict[tuple[str, str], threading.Lock] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def exalted_chaos_rate(self, league: str) -> float | None:
        """Return the current Exalted Orb value in Chaos Orbs."""
        if not is_priceable_league(league):
            return None
        payload = self.payload(league, "Currency")
        return core_rate(payload.get("core") or {}, "exalted", "chaos")

    def lookup_rewards(
        self, names: tuple[str, ...], league: str,
    ) -> dict[str, RewardPrice]:
        """Resolve exact English reward names across every reward category."""
        wanted = tuple(dict.fromkeys(name.strip() for name in names if name.strip()))
        if not wanted or not is_priceable_league(league):
            return {}

        payloads = self._fetch_categories(league, EXPEDITION_REWARD_TYPES)
        resolved: dict[str, RewardPrice] = {}
        for type_name in EXPEDITION_REWARD_TYPES:
            payload = payloads.get(type_name)
            if payload is None:
                continue
            for name in wanted:
                if name in resolved:
                    continue
                price = match_exchange_price(payload, name, league, type_name)
                if price is not None:
                    resolved[name] = price
        return resolved

    def prefetch(self, league: str) -> int:
        """Warm every reward category outside the scan critical path."""
        if not is_priceable_league(league):
            return 0
        return len(self._fetch_categories(league, EXPEDITION_REWARD_TYPES))

    def _fetch_categories(
        self, league: str, type_names: tuple[str, ...],
    ) -> dict[str, dict]:
        def fetch(type_name: str) -> tuple[str, dict]:
            return type_name, self.payload(league, type_name)

        payloads: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=self._max_workers) as executor:
            futures = [executor.submit(fetch, name) for name in type_names]
            for future in as_completed(futures):
                try:
                    type_name, payload = future.result()
                except Exception:  # noqa: BLE001 - one failing category is optional
                    continue
                payloads[type_name] = payload
        return payloads

    def payload(self, league: str, type_name: str) -> dict:
        """Return a cached exchange payload, fetching at most once per key."""
        key = (league, type_name)
        with self._lock:
            cached = self._cached(key)
            if cached is not None:
                return cached
            fetch_lock = self._fetch_locks.setdefault(key, threading.Lock())

        # Coalesce a background prefetch and an early user scan for the same
        # category without serializing unrelated categories.
        with fetch_lock:
            with self._lock:
                cached = self._cached(key)
                if cached is not None:
                    return cached
            payload = self._fetcher(league, type_name)
            if not isinstance(payload, dict):
                raise ValueError(
                    "Unrecognized poe.ninja Currency Exchange response format."
                )
            with self._lock:
                cached = self._cached(key)
                if cached is not None:
                    return cached
                self._cache[key] = (self._clock(), payload)
                return payload

    def _cached(self, key: tuple[str, str]) -> dict | None:
        """Return a live cache entry.  Callers must hold ``self._lock``."""
        cached = self._cache.get(key)
        if cached and self._clock() - cached[0] < CACHE_TTL_SECONDS:
            return cached[1]
        return None
