import threading

import pytest

from expedition_overlay.pricing import (
    CACHE_TTL_SECONDS,
    EXPEDITION_REWARD_TYPES,
    ExpeditionPriceService,
    core_rate,
    current_economy_leagues,
    is_priceable_league,
    league_has_ended,
    league_slug,
    match_exchange_price,
)

LEAGUE = "Test League"


def _payload(*items: tuple[str, float, float]) -> dict:
    return {
        "core": {"primary": "chaos", "rates": {"exalted": 0.2, "divine": 0.01}},
        "items": [
            {
                "id": name.lower(),
                "name": name,
                "detailsId": name.lower().replace(" ", "-"),
            }
            for name, _value, _rate in items
        ],
        "lines": [
            {
                "id": name.lower(),
                "primaryValue": value,
                "maxVolumeRate": rate,
                "maxVolumeCurrency": "chaos",
            }
            for name, value, rate in items
        ],
    }


def _empty_payload() -> dict:
    return {"core": {}, "items": [], "lines": []}


def test_core_rate_converts_through_the_payload_rate_table():
    core = {"primary": "chaos", "rates": {"exalted": 0.2, "divine": 0.01}}

    assert core_rate(core, "exalted", "chaos") == 5
    assert core_rate(core, "chaos", "exalted") == 0.2
    assert core_rate(core, "exalted", "missing") is None


def test_private_leagues_are_never_priced():
    assert is_priceable_league("Forbidden Rites")
    assert not is_priceable_league("Forbidden Rites (PL12345)")
    assert not is_priceable_league("")


def test_current_leagues_keep_the_api_order_and_skip_unusable_entries():
    payload = {
        "economyLeagues": [
            {"name": "Conquerors of Wraeclast", "isPrivate": False},
            {"name": "My Friends (PL12345)", "isPrivate": True},
            {"url": "nameless"},
            {"name": None},
            {"name": "  "},
            "not an object",
            {"name": "Standard"},
        ],
        "oldEconomyLeagues": [{"name": "Forbidden Rites"}],
    }

    assert current_economy_leagues(lambda: payload) == (
        "Conquerors of Wraeclast", "Standard",
    )


@pytest.mark.parametrize(
    "payload", [None, ["unexpected"], {}, {"economyLeagues": None}],
)
def test_an_unrecognized_index_state_lists_no_leagues(payload):
    assert current_economy_leagues(lambda: payload) == ()


def test_a_network_error_while_listing_leagues_reaches_the_caller():
    def fetcher():
        raise TimeoutError("poe.ninja is slow")

    with pytest.raises(TimeoutError):
        current_economy_leagues(fetcher)


def test_a_league_missing_from_the_live_ones_has_ended():
    live = ("Conquerors of Wraeclast", "Standard")

    assert league_has_ended("Forbidden Rites", live)
    assert not league_has_ended("Standard", live)
    assert not league_has_ended("standard", live)


def test_a_league_is_never_called_ended_without_grounds():
    live = ("Standard",)

    assert not league_has_ended("Forbidden Rites", ()), "no list means unknown"
    assert not league_has_ended("Forbidden Rites", live, custom=True)
    assert not league_has_ended("My Friends (PL12345)", live)


def test_league_slug_matches_the_poe_ninja_url_shape():
    assert league_slug("Standard") == "standard"
    assert league_slug("Forbidden Rites") == "forbiddenrites"
    assert league_slug("HC Forbidden Rites") == "forbiddenriteshc"


def test_match_exchange_price_uses_the_most_traded_quote_currency():
    price = match_exchange_price(
        _payload(("Desert Rune", 25, 0.04)), "Desert Rune", LEAGUE, "Runes",
    )

    assert price is not None
    assert price.chaos == 25
    assert price.quote_amount == pytest.approx(25)
    assert price.quote_currency == "chaos"
    assert price.url == (
        "https://poe.ninja/poe2/economy/testleague/runes/desert-rune"
    )


def test_match_exchange_price_rejects_unknown_and_ambiguous_names():
    payload = _payload(("Desert Rune", 25, 0.04))
    payload["items"].append(
        {"id": "other", "name": "Desert Rune", "detailsId": "other"},
    )

    assert match_exchange_price(payload, "Missing", LEAGUE, "Runes") is None
    assert match_exchange_price(payload, "Desert Rune", LEAGUE, "Runes") is None


def test_lookup_searches_every_category_and_reports_the_exalted_rate():
    payloads = {
        "Currency": _payload(("Exalted Orb", 5, 0.2)),
        "Runes": _payload(("Desert Rune", 25, 0.04)),
    }
    service = ExpeditionPriceService(
        fetcher=lambda _league, type_name: payloads.get(type_name, _empty_payload()),
    )

    prices = service.lookup_rewards(
        ("Exalted Orb", "Desert Rune", "Missing"), LEAGUE,
    )

    assert set(prices) == {"Exalted Orb", "Desert Rune"}
    assert prices["Desert Rune"].chaos == 25
    assert service.exalted_chaos_rate(LEAGUE) == 5


def test_lookup_prices_a_saga_that_poe_ninja_lists_under_ritual():
    payloads = {"Ritual": _payload(("Vorana's Saga", 12, 0.08))}
    service = ExpeditionPriceService(
        fetcher=lambda _league, type_name: payloads.get(type_name, _empty_payload()),
    )

    prices = service.lookup_rewards(("Vorana's Saga",), LEAGUE)

    assert prices["Vorana's Saga"].chaos == 12
    assert prices["Vorana's Saga"].source_type == "Ritual"


def test_lookup_skips_a_failing_category_instead_of_failing_the_scan():
    def fetcher(_league, type_name):
        if type_name == "Currency":
            raise TimeoutError("poe.ninja is slow")
        return _payload(("Desert Rune", 25, 0.04))

    service = ExpeditionPriceService(fetcher=fetcher)

    assert set(service.lookup_rewards(("Desert Rune",), LEAGUE)) == {"Desert Rune"}


def test_prefetch_warms_every_category_and_the_lookup_reuses_the_cache():
    calls = []
    service = ExpeditionPriceService(
        fetcher=lambda _league, type_name: calls.append(type_name) or _empty_payload(),
    )

    assert service.prefetch(LEAGUE) == len(EXPEDITION_REWARD_TYPES)
    assert len(calls) == len(EXPEDITION_REWARD_TYPES)

    service.lookup_rewards(("Missing",), LEAGUE)
    assert len(calls) == len(EXPEDITION_REWARD_TYPES)


def test_cache_expires_after_its_ttl():
    now = [0.0]
    calls = []
    service = ExpeditionPriceService(
        fetcher=lambda _league, type_name: calls.append(type_name) or _empty_payload(),
        clock=lambda: now[0],
    )

    service.payload(LEAGUE, "Runes")
    now[0] = CACHE_TTL_SECONDS - 1
    service.payload(LEAGUE, "Runes")
    assert len(calls) == 1

    now[0] = CACHE_TTL_SECONDS + 1
    service.payload(LEAGUE, "Runes")
    assert len(calls) == 2


def test_cache_coalesces_a_background_prefetch_and_a_foreground_scan():
    fetch_started = threading.Event()
    allow_fetch = threading.Event()
    calls = []

    def fetcher(_league, _type_name):
        calls.append(True)
        fetch_started.set()
        assert allow_fetch.wait(timeout=5)
        return _empty_payload()

    service = ExpeditionPriceService(fetcher=fetcher)
    threads = [
        threading.Thread(target=lambda: service.payload(LEAGUE, "Runes"))
        for _ in range(2)
    ]
    threads[0].start()
    assert fetch_started.wait(timeout=5)
    threads[1].start()
    allow_fetch.set()
    for thread in threads:
        thread.join(timeout=5)

    assert len(calls) == 1


def test_a_non_dict_response_is_rejected():
    service = ExpeditionPriceService(fetcher=lambda _league, _type: ["unexpected"])

    with pytest.raises(ValueError, match="Currency Exchange"):
        service.payload(LEAGUE, "Runes")
