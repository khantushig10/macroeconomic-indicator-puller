from __future__ import annotations

import pytest

from conftest import FakeClient, load_fixture
from macropull.errors import DatasetNotFound
from macropull.sources.worldbank import WorldBankSource


def test_fetch_parses_observations():
    client = FakeClient(routes={"/indicator/": load_fixture("worldbank_gdp.json")})
    result = WorldBankSource(client).fetch("NY.GDP.MKTP.CD")
    assert len(result.observations) == 3
    latest = [o for o in result.observations if o.period == "2023"][0]
    assert latest.value == 19836254000.0
    assert latest.dataset_name == "GDP (current US$)"
    assert latest.series_code == "MNG"
    assert latest.period_type == "annual"


def test_missing_value_is_none():
    client = FakeClient(routes={"/indicator/": load_fixture("worldbank_gdp.json")})
    result = WorldBankSource(client).fetch("NY.GDP.MKTP.CD")
    assert [o for o in result.observations if o.period == "2021"][0].value is None


def test_date_range_is_passed_through():
    client = FakeClient(routes={"/indicator/": load_fixture("worldbank_gdp.json")})
    WorldBankSource(client).fetch("NY.GDP.MKTP.CD", start="2010", end="2023")
    _, params = client.get_calls[0]
    assert params["date"] == "2010:2023"


def test_country_is_configurable():
    client = FakeClient(routes={"/indicator/": load_fixture("worldbank_gdp.json")})
    WorldBankSource(client, country="KAZ").fetch("NY.GDP.MKTP.CD")
    url, _ = client.get_calls[0]
    assert "/country/KAZ/" in url


def test_paging_follows_every_page():
    def handler(params):
        page = params.get("page", 1)
        return [
            {"page": page, "pages": 3, "per_page": 1, "total": 3},
            [
                {
                    "indicator": {"id": "X", "value": "X"},
                    "country": {"id": "MN", "value": "Mongolia"},
                    "countryiso3code": "MNG",
                    "date": str(2020 + page),
                    "value": float(page),
                }
            ],
        ]

    client = FakeClient(routes={"/indicator/": handler})
    result = WorldBankSource(client).fetch("X")
    assert len(result.observations) == 3
    assert len(client.get_calls) == 3


def test_in_band_error_becomes_dataset_not_found():
    payload = [
        {
            "message": [
                {"id": "120", "key": "Invalid value", "value": "The provided parameter value is not valid"}
            ]
        }
    ]
    client = FakeClient(routes={"/indicator/": payload})
    with pytest.raises(DatasetNotFound):
        WorldBankSource(client).fetch("NOT.A.REAL.CODE")


def test_core_catalogue_is_listed():
    client = FakeClient()
    datasets = WorldBankSource(client).list_datasets()
    ids = {d.dataset_id for d in datasets}
    assert "NY.GDP.MKTP.CD" in ids
    assert "FP.CPI.TOTL.ZG" in ids
    assert len(datasets) >= 15


def test_core_catalogue_match_filter():
    client = FakeClient()
    datasets = WorldBankSource(client).list_datasets(match="unemployment")
    assert [d.dataset_id for d in datasets] == ["SL.UEM.TOTL.ZS"]
