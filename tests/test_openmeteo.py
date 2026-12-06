import httpx
import pytest

from weather_live import config
from weather_live import openmeteo as om

GRAZ = om.Place("Graz", "Styria", "AT", 47.067, 15.45)


def client() -> om.OpenMeteo:
    return om.OpenMeteo(config.load(), http=httpx.AsyncClient())


async def test_search_returns_places(api_routes):
    api = client()
    places = await api.search("Graz")
    assert places[0].name == "Graz" and places[0].country_code == "AT"
    assert await api.search("Nowhereville") == []
    assert await api.search("   ") == []
    await api.aclose()


async def test_units_reach_the_request(api_routes):
    api = client()
    await api.forecast(GRAZ, "imperial")
    sent = api_routes["forecast"].calls.last.request.url.params
    assert sent["temperature_unit"] == "fahrenheit" and sent["wind_speed_unit"] == "mph"
    await api.ensemble(GRAZ, "imperial")
    sent = api_routes["ensemble"].calls.last.request.url.params
    assert sent["temperature_unit"] == "fahrenheit" and "wind_speed_unit" not in sent
    await api.aclose()


async def test_metric_and_imperial_are_cached_separately(api_routes):
    api = client()
    await api.forecast(GRAZ, "metric")
    await api.forecast(GRAZ, "imperial")
    await api.forecast(GRAZ, "metric")
    assert api_routes["forecast"].call_count == 2
    await api.aclose()


async def test_timeout_becomes_upstream_error(api_routes):
    api_routes["air"].mock(side_effect=httpx.ReadTimeout("slow"))
    api = client()
    with pytest.raises(om.UpstreamError):
        await api.air(GRAZ)
    await api.aclose()


async def test_429_is_rate_limited(api_routes):
    api_routes["ensemble"].mock(return_value=httpx.Response(429))
    api = client()
    with pytest.raises(om.RateLimited):
        await api.ensemble(GRAZ, "metric")
    await api.aclose()


def test_match_place_uses_region_and_country():
    places = [
        om.Place("Springfield", "Illinois", "US", 39.8, -89.6),
        om.Place("Springfield", "Missouri", "US", 37.2, -93.3),
        om.Place("São Paulo", "São Paulo", "BR", -23.5, -46.6),
    ]
    assert om.match_place(places, "Springfield, Missouri, US").admin1 == "Missouri"
    assert om.match_place(places, "Springfield").admin1 == "Illinois"
    assert om.match_place(places, "Springfield, Ohio") is None
    assert om.match_place(places[2:], "São Paulo, BR").country_code == "BR"
    assert om.Place("Graz", "", "AT", 0, 0).label == "Graz, AT"


def test_city_from_timezone():
    assert om.city_from_timezone("America/New_York") == "New York"
    assert om.city_from_timezone("America/Indiana/Indianapolis") == "Indianapolis"
    assert om.city_from_timezone("Europe/Vienna") == "Vienna"
    for none in ("UTC", "Etc/GMT+2", ""):
        assert om.city_from_timezone(none) is None


@pytest.mark.parametrize(
    "body",
    [
        {"results": [{"name": "X"}]},
        {"results": "nope"},
        {"results": [None]},
        {"results": [{"name": None, "latitude": 1, "longitude": 2}]},
        {"results": [{"name": "X", "latitude": "north", "longitude": 2}]},
    ],
)
async def test_a_malformed_geocoding_answer_is_an_upstream_error(api_routes, body):
    # A KeyError here escaped the page's error handling: a blank page, no message.
    api_routes["geocode"].mock(return_value=httpx.Response(200, json=body))
    api = client()
    with pytest.raises(om.UpstreamError):
        await api.search("Graz")
    await api.aclose()


async def test_null_regions_and_string_coordinates_become_plain_values(api_routes):
    # admin1 null crashed match_place; a string latitude crashed the cache key.
    body = {"results": [{"name": "X", "admin1": None, "latitude": "48.2", "longitude": 2}]}
    api_routes["geocode"].mock(return_value=httpx.Response(200, json=body))
    api = client()
    places = await api.search("X")
    assert places[0].admin1 == "" and places[0].latitude == 48.2
    assert om.match_place(places, "X, AT") is None
    await api.aclose()


async def test_a_malformed_answer_is_not_kept_for_15_minutes(api_routes, fx):
    api_routes["geocode"].mock(return_value=httpx.Response(200, json={"results": "nope"}))
    api = client()
    with pytest.raises(om.UpstreamError):
        await api.search("Graz")
    api_routes["geocode"].mock(return_value=httpx.Response(200, json=fx("geocode_graz")))
    assert (await api.search("Graz"))[0].name == "Graz"
    await api.aclose()


async def test_search_cuts_a_huge_name_short(api_routes):
    # Every caller (the URL, the search box, the browser's time zone) goes through search.
    api = client()
    await api.search("x" * 5000)
    assert len(api_routes["geocode"].calls.last.request.url.params["name"]) == om.MAX_CITY
    await api.aclose()


@pytest.mark.parametrize(
    ("endpoint", "call", "body"),
    [
        ("forecast", lambda api: api.forecast(GRAZ, "metric"), {"current": {}}),
        ("ensemble", lambda api: api.ensemble(GRAZ, "metric"), {"hourly": None}),
        ("air", lambda api: api.air(GRAZ), ["not", "an", "object"]),
    ],
)
async def test_a_weather_answer_without_its_sections_is_not_cached(
    api_routes, fx, endpoint, call, body
):
    # Cached, it made the panel's Retry re-read the same broken answer for 15 minutes.
    good = api_routes[endpoint].return_value
    api_routes[endpoint].mock(return_value=httpx.Response(200, json=body))
    api = client()
    with pytest.raises(om.UpstreamError):
        await call(api)
    api_routes[endpoint].mock(return_value=good)
    assert not (await call(api)).stale
    await api.aclose()
