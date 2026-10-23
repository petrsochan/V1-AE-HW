from datetime import datetime

import httpx
import pytest

from tool_agent.tools import build_default_registry, currency, datetime_tools


@pytest.fixture
def reg():
    return build_default_registry()


def run(reg, tool_name, **kwargs):
    return reg.execute(tool_name, kwargs)


# --- registry / validace -----------------------------------------------------------

def test_all_tools_have_valid_schema(reg):
    schemas = reg.schemas()
    assert len(schemas) >= 3
    for s in schemas:
        assert s["type"] == "function"
        assert s["function"]["parameters"]["type"] == "object"
        assert "title" not in s["function"]["parameters"]


def test_unknown_tool(reg):
    r = reg.execute("does_not_exist", "{}")
    assert not r.ok and r.error_type == "unknown_tool"


def test_invalid_json_arguments(reg):
    r = reg.execute("calculate", '{"expression": ')
    assert not r.ok and r.error_type == "invalid_json"


def test_json_not_object(reg):
    r = reg.execute("calculate", "[1, 2]")
    assert not r.ok and r.error_type == "invalid_json"


def test_missing_required_argument(reg):
    r = reg.execute("convert_units", '{"value": 1, "from_unit": "km"}')
    assert not r.ok and r.error_type == "validation_error"
    assert "to_unit" in r.error


def test_wrong_type_argument(reg):
    r = reg.execute("compute_statistics", '{"numbers": ["a", "b"]}')
    assert not r.ok and r.error_type == "validation_error"


def test_internal_error_is_caught(reg, monkeypatch):
    tool = reg.get("calculate")
    monkeypatch.setattr(tool, "func", lambda a: 1 / 0)
    r = reg.execute("calculate", '{"expression": "1"}')
    assert not r.ok and r.error_type == "internal_error"


def test_result_message_is_json(reg):
    import json
    content = reg.execute("calculate", '{"expression": "2+2"}').to_message_content()
    assert json.loads(content) == {"ok": True, "result": {"expression": "2+2", "result": 4}}


# --- calculator -------------------------------------------------------------------

@pytest.mark.parametrize("expr,expected", [
    ("2 + 3 * 4", 14),
    ("(1234 * 5678) / 3", 2335550.6666666665),
    ("2^10", 1024),
    ("sqrt(16) + abs(-2)", 6.0),
    ("round(pi, 2)", 3.14),
    ("10 % 3", 1),
])
def test_calculate_ok(reg, expr, expected):
    r = run(reg, "calculate", expression=expr)
    assert r.ok
    assert r.data["result"] == pytest.approx(expected)


@pytest.mark.parametrize("expr,fragment", [
    ("1 / 0", "nulou"),
    ("2 +", "Syntaktická"),
    ("__import__('os')", "Nepodporovaná funkce"),
    ("x + 1", "Neznámá proměnná"),
    ("sqrt(-1)", "Matematická chyba"),
    ("9 ** 99999", "Exponent"),
    ("'a' * 3", "Nepodporovaná"),
])
def test_calculate_errors(reg, expr, fragment):
    r = run(reg, "calculate", expression=expr)
    assert not r.ok and r.error_type == "tool_error"
    assert fragment in r.error


def test_calculate_empty_is_validation_error(reg):
    assert run(reg, "calculate", expression="   ").error_type == "validation_error"


# --- units ------------------------------------------------------------------------

@pytest.mark.parametrize("value,src,dst,expected", [
    (26.2, "mi", "km", 42.164813),
    (10, "pounds", "kg", 4.535924),
    (100, "F", "C", 37.777778),
    (0, "°C", "K", 273.15),
    (100, "km/h", "m/s", 27.777778),
    (1, "ha", "m2", 10000),
])
def test_convert_units(reg, value, src, dst, expected):
    r = run(reg, "convert_units", value=value, from_unit=src, to_unit=dst)
    assert r.ok
    assert r.data["result"] == pytest.approx(expected, rel=1e-6)


def test_convert_units_incompatible(reg):
    r = run(reg, "convert_units", value=5, from_unit="kg", to_unit="m")
    assert not r.ok and "různými veličinami" in r.error


def test_convert_units_unknown(reg):
    r = run(reg, "convert_units", value=5, from_unit="parsec", to_unit="m")
    assert not r.ok and "Neznámá jednotka" in r.error


def test_below_absolute_zero(reg):
    r = run(reg, "convert_units", value=-300, from_unit="C", to_unit="K")
    assert not r.ok and "absolutní nula" in r.error


# --- datum a čas ------------------------------------------------------------------

def test_current_datetime(reg, monkeypatch):
    monkeypatch.setattr(datetime_tools, "now_provider", lambda tz: datetime(2026, 10, 23, 9, 30, tzinfo=tz))
    r = run(reg, "get_current_datetime", timezone="Europe/Prague")
    assert r.ok
    assert r.data["date"] == "2026-10-23"
    assert r.data["weekday"] == "pátek"


def test_current_datetime_bad_zone(reg):
    r = run(reg, "get_current_datetime", timezone="Mars/Olympus")
    assert not r.ok and "časové pásmo" in r.error


def test_date_difference(reg):
    r = run(reg, "date_difference", start_date="2026-10-23", end_date="2026-12-24")
    assert r.ok and r.data["days"] == 62


def test_date_difference_invalid_date(reg):
    r = run(reg, "date_difference", start_date="2026-02-30", end_date="2026-12-24")
    assert not r.ok and r.error_type == "validation_error"


def test_add_days(reg):
    r = run(reg, "add_days", start_date="2026-12-20", days=4)
    assert r.ok and r.data["result_date"] == "2026-12-24" and r.data["weekday"] == "čtvrtek"


# --- lokální data -----------------------------------------------------------------

def test_search_top3(reg):
    r = run(reg, "search_cities", limit=3)
    assert r.ok
    assert [c["name"] for c in r.data["cities"]] == ["Praha", "Brno", "Ostrava"]


def test_search_without_diacritics(reg):
    r = run(reg, "search_cities", name="plzen")
    assert r.ok and r.data["cities"][0]["name"] == "Plzeň"


def test_search_region_filter(reg):
    r = run(reg, "search_cities", region="moravskoslezsky", limit=50)
    assert r.ok and all(c["region"] == "Moravskoslezský" for c in r.data["cities"])
    assert r.data["total_matches"] == 5


def test_search_no_match(reg):
    r = run(reg, "search_cities", name="Atlantida")
    assert r.ok and r.data["total_matches"] == 0 and r.data["note"]


def test_search_invalid_range(reg):
    r = run(reg, "search_cities", min_population=100, max_population=10)
    assert not r.ok


def test_search_limit_validation(reg):
    assert run(reg, "search_cities", limit=0).error_type == "validation_error"


# --- statistika -------------------------------------------------------------------

def test_statistics(reg):
    r = run(reg, "compute_statistics", numbers=[1384732, 400566, 283187], metrics=["mean", "median"])
    assert r.ok
    assert r.data["statistics"] == {"mean": 689495.0, "median": 400566.0}


def test_statistics_stdev_needs_two(reg):
    r = run(reg, "compute_statistics", numbers=[5], metrics=["stdev"])
    assert not r.ok and "alespoň 2" in r.error


def test_statistics_empty(reg):
    assert run(reg, "compute_statistics", numbers=[]).error_type == "validation_error"


def test_statistics_unknown_metric(reg):
    assert run(reg, "compute_statistics", numbers=[1, 2], metrics=["foo"]).error_type == "validation_error"


# --- měny (externí API – mockované) -----------------------------------------------

def _mock_httpx(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(currency.httpx, "get",
                        lambda url, **kw: httpx.Client(transport=transport).get(url, params=kw.get("params")))


def test_currency_ok(reg, monkeypatch):
    def handler(request):
        assert request.url.params["base"] == "EUR" and request.url.params["symbols"] == "CZK"
        return httpx.Response(200, json={"base": "EUR", "date": "2026-10-22", "rates": {"CZK": 24.5}})

    _mock_httpx(monkeypatch, handler)
    r = run(reg, "convert_currency", amount=250, from_currency="eur", to_currency="CZK")
    assert r.ok and r.data["result"] == 6125.0 and r.data["rate_date"] == "2026-10-22"


def test_currency_unknown(reg, monkeypatch):
    _mock_httpx(monkeypatch, lambda req: httpx.Response(404, json={"message": "not found"}))
    r = run(reg, "convert_currency", amount=1, from_currency="EUR", to_currency="XYZ")
    assert not r.ok and "Neznámá" in r.error


def test_currency_network_error(reg, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("boom")

    _mock_httpx(monkeypatch, handler)
    r = run(reg, "convert_currency", amount=1, from_currency="EUR", to_currency="USD")
    assert not r.ok and "nedostupná" in r.error


def test_currency_validation(reg):
    assert run(reg, "convert_currency", amount=-5, from_currency="EUR", to_currency="CZK").error_type == "validation_error"
    assert run(reg, "convert_currency", amount=5, from_currency="euro", to_currency="CZK").error_type == "validation_error"


def test_currency_same(reg):
    r = run(reg, "convert_currency", amount=10, from_currency="CZK", to_currency="czk")
    assert r.ok and r.data["result"] == 10


# --- regrese z code review ------------------------------------------------------------

@pytest.mark.parametrize("expr", ["((10**10000)**10000)**10000", "10**5000", "factorial(1000)*factorial(1000)"])
def test_calculator_rejects_huge_integers(reg, expr):
    r = run(reg, "calculate", expression=expr)
    assert not r.ok and r.error_type == "tool_error"
    r.to_message_content()  # nesmí vyhodit výjimku


def test_calculator_allows_large_but_reasonable_power(reg):
    r = run(reg, "calculate", expression="2**10000")
    assert r.ok and r.data["result"] == 2**10000


@pytest.mark.parametrize("expr", ["(-8)**0.5", "(-8)**(1/3)"])
def test_calculator_rejects_complex_result(reg, expr):
    r = run(reg, "calculate", expression=expr)
    assert not r.ok and "komplexní" in r.error


def test_unserializable_result_becomes_error(reg, monkeypatch):
    tool = reg.get("calculate")
    monkeypatch.setattr(tool, "func", lambda a: {"result": 10**5000})
    r = run(reg, "calculate", expression="1")
    assert not r.ok and r.error_type == "internal_error"


def test_nan_result_becomes_error(reg, monkeypatch):
    tool = reg.get("calculate")
    monkeypatch.setattr(tool, "func", lambda a: {"result": float("nan")})
    r = run(reg, "calculate", expression="1")
    assert not r.ok and r.error_type == "internal_error"


@pytest.mark.parametrize("tool_name,args", [
    ("convert_units", {"value": "nan", "from_unit": "C", "to_unit": "K"}),
    ("convert_units", {"value": "inf", "from_unit": "km", "to_unit": "m"}),
    ("convert_currency", {"amount": "inf", "from_currency": "EUR", "to_currency": "CZK"}),
    ("compute_statistics", {"numbers": [1, "nan"]}),
])
def test_inf_nan_arguments_are_rejected(reg, tool_name, args):
    r = reg.execute(tool_name, args)
    assert not r.ok and r.error_type == "validation_error"


def test_statistics_single_value_default_metrics(reg):
    r = run(reg, "compute_statistics", numbers=[42])
    assert r.ok
    assert r.data["statistics"]["mean"] == 42 and "stdev" not in r.data["statistics"]


def test_statistics_single_value_explicit_stdev_still_fails(reg):
    r = run(reg, "compute_statistics", numbers=[42], metrics=["stdev"])
    assert not r.ok


@pytest.mark.parametrize("value,src,dst,expected", [(5, "mg", "t", 5e-9), (1, "mm2", "km2", 1e-12)])
def test_units_keep_small_results(reg, value, src, dst, expected):
    r = run(reg, "convert_units", value=value, from_unit=src, to_unit=dst)
    assert r.ok and r.data["result"] == pytest.approx(expected)


def test_units_ms_is_not_speed(reg):
    r = run(reg, "convert_units", value=1, from_unit="ms", to_unit="km/h")
    assert not r.ok


def test_cities_sorted_by_name_default_ascending(reg):
    names = [c["name"] for c in run(reg, "search_cities", sort_by="name", limit=50).data["cities"]]
    assert names[0] < names[-1]
    pops = [c["population"] for c in run(reg, "search_cities", limit=50).data["cities"]]
    assert pops == sorted(pops, reverse=True)



@pytest.mark.parametrize("src", ["Mm", "Mg", "ton"])
def test_units_ambiguous_or_mega_are_unknown(reg, src):
    r = run(reg, "convert_units", value=1, from_unit=src, to_unit="km" if src == "Mm" else "kg")
    assert not r.ok and "Neznámá jednotka" in r.error


@pytest.mark.parametrize("src,dst", [("MM", "m"), ("mL", "l"), ("MPH", "km/h"), ("Miles", "km"), ("KG", "g")])
def test_units_case_insensitive_otherwise(reg, src, dst):
    assert run(reg, "convert_units", value=1, from_unit=src, to_unit=dst).ok == (src != "MM")


def test_statistics_overflow_is_tool_error(reg):
    r = run(reg, "compute_statistics", numbers=[1e308, 1e308])
    assert not r.ok and r.error_type == "tool_error"


@pytest.mark.parametrize("make", [
    lambda req: httpx.Response(200, text="<html>portal</html>"),
    lambda req: httpx.Response(200, json=[1, 2]),
    lambda req: httpx.Response(200, json={"rates": {"CZK": "abc"}}),
])
def test_currency_invalid_payload_is_tool_error(reg, monkeypatch, make):
    transport = httpx.MockTransport(make)
    monkeypatch.setattr(currency.httpx, "get", lambda *a, **kw: httpx.Client(transport=transport).get(*a, **kw))
    r = run(reg, "convert_currency", amount=1, from_currency="EUR", to_currency="CZK")
    assert not r.ok and r.error_type == "tool_error"
