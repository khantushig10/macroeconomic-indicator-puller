from __future__ import annotations

import pytest

from conftest import CPI_PATH, CPI_TABLE, FakeClient, load_fixture, px_routes
from macropull.catalog import resolve_nso_core
from macropull.errors import DatasetNotFound, HttpError
from macropull.sources.nso1212 import Nso1212Source


class TestUrlBuilding:
    def test_encodes_path_segments(self, nso_client):
        source = Nso1212Source(nso_client)
        url = source._url(CPI_PATH)
        assert url.startswith("https://data.1212.mn/api/v1/en/NSO/")
        # commas and spaces must be percent-encoded, slashes must not be
        assert "Economy%2C%20environment" in url
        assert "Consumer%20Price%20Index" in url
        assert url.endswith("DT_NSO_0600_010V1.px")

    def test_language_is_part_of_the_path(self, nso_client):
        assert "/mn/NSO" in Nso1212Source(nso_client, lang="mn")._url()

    def test_base_url_override(self, nso_client):
        source = Nso1212Source(nso_client, base_url="https://example.test/api/v1")
        assert source._url().startswith("https://example.test/api/v1/en/NSO")


class TestDiscovery:
    def test_sectors_lists_top_level_topics(self, nso_client):
        sectors = Nso1212Source(nso_client).sectors()
        assert [s["sector_id"] for s in sectors] == [
            "Economy, environment",
            "Population and social statistics",
        ]

    def test_walk_finds_tables_in_nested_folders(self, nso_client):
        datasets = Nso1212Source(nso_client).list_datasets(
            sector="Economy, environment"
        )
        assert len(datasets) == 1
        assert datasets[0].dataset_id == CPI_PATH
        assert datasets[0].name.startswith("Consumer price index")

    def test_walk_records_sector(self, nso_client):
        datasets = Nso1212Source(nso_client).list_datasets(
            sector="Economy, environment"
        )
        assert datasets[0].sector_id == "Economy, environment"

    def test_match_filter(self, nso_client):
        source = Nso1212Source(nso_client)
        assert source.list_datasets(sector="Economy, environment", match="consumer")
        assert not source.list_datasets(
            sector="Economy, environment", match="livestock"
        )

    def test_unreachable_branch_is_skipped_not_fatal(self):
        routes = px_routes()
        del routes["/en/NSO/Economy%2C%20environment"]
        client = FakeClient(routes=routes)
        # The economy branch 404s; the walk should survive and return nothing.
        assert Nso1212Source(client).list_datasets() == []

    def test_depth_limit_stops_recursion(self, nso_client):
        source = Nso1212Source(nso_client, max_depth=1)
        assert source.list_datasets(sector="Economy, environment") == []


class TestMetadata:
    def test_parses_variables(self, nso_client):
        info = Nso1212Source(nso_client).info(CPI_PATH)
        assert info.title.startswith("Consumer price index")
        assert [v.code for v in info.variables] == ["Group", "Year"]
        assert info.variables[0].value_labels[1].startswith("Food")

    def test_identifies_the_time_variable(self, nso_client):
        info = Nso1212Source(nso_client).info(CPI_PATH)
        assert info.time_variable is not None
        assert info.time_variable.code == "Year"

    def test_px_suffix_is_optional(self, nso_client):
        without = CPI_PATH[: -len(".px")]
        assert Nso1212Source(nso_client).info(without).table_id == CPI_PATH

    def test_missing_table_raises_dataset_not_found(self):
        def handler(_):
            raise HttpError("404 Not Found", status=404)

        client = FakeClient(routes={"/en/NSO": handler})
        with pytest.raises(DatasetNotFound):
            Nso1212Source(client).info("Nope/Missing.px")

    def test_time_variable_guessed_when_unflagged(self):
        meta = {
            "title": "T",
            "variables": [
                {"code": "Region", "text": "Region", "values": ["11"], "valueTexts": ["UB"]},
                {"code": "Year", "text": "Year", "values": ["2020", "2021"],
                 "valueTexts": ["2020", "2021"]},
            ],
        }
        client = FakeClient(routes={"/en/NSO": meta})
        info = Nso1212Source(client).info("X.px")
        assert info.time_variable is not None
        assert info.time_variable.code == "Year"


class TestQueryBuilding:
    def test_asks_for_all_values_of_every_variable(self, nso_client):
        Nso1212Source(nso_client).fetch(CPI_PATH)
        _, body = nso_client.post_calls[0]
        codes = [q["code"] for q in body["query"]]
        assert codes == ["Group", "Year"]
        assert body["query"][0]["selection"] == {"filter": "all", "values": ["*"]}
        assert body["response"]["format"] == "json-stat2"

    def test_period_range_narrows_the_time_selection(self, nso_client):
        Nso1212Source(nso_client).fetch(CPI_PATH, start="2023")
        _, body = nso_client.post_calls[0]
        year = [q for q in body["query"] if q["code"] == "Year"][0]
        assert year["selection"] == {"filter": "item", "values": ["2023", "2024"]}

    def test_posts_to_the_table_url(self, nso_client):
        Nso1212Source(nso_client).fetch(CPI_PATH)
        url, _ = nso_client.post_calls[0]
        assert url.endswith("DT_NSO_0600_010V1.px")


class TestJsonStat2Decoding:
    def test_decodes_every_cell(self, nso_client):
        result = Nso1212Source(nso_client).fetch(CPI_PATH)
        assert len(result.observations) == 6  # 2 groups x 3 years

    def test_row_major_order_maps_cells_correctly(self, nso_client):
        """value[] is flat; the group/year pairing must come out right."""

        result = Nso1212Source(nso_client).fetch(CPI_PATH)
        by_key = {(o.series_code, o.period): o.value for o in result.observations}
        assert by_key[("01", "2022")] == 115.2
        assert by_key[("01", "2023")] == 108.6
        assert by_key[("01", "2024")] == 1102.4
        assert by_key[("02", "2022")] == 121.9
        assert by_key[("02", "2023")] is None
        assert by_key[("02", "2024")] == 103.1

    def test_uses_category_labels_for_series_names(self, nso_client):
        result = Nso1212Source(nso_client).fetch(CPI_PATH)
        food = [o for o in result.observations if o.series_code == "02"][0]
        assert food.series_name == "Food and non-alcoholic beverages"

    def test_period_and_type(self, nso_client):
        result = Nso1212Source(nso_client).fetch(CPI_PATH)
        assert {o.period for o in result.observations} == {"2022", "2023", "2024"}
        assert all(o.period_type == "annual" for o in result.observations)

    def test_dataset_name_from_label(self, nso_client):
        result = Nso1212Source(nso_client).fetch(CPI_PATH)
        assert result.observations[0].dataset_name.startswith("Consumer price index")

    def test_index_as_list_is_supported(self):
        payload = {
            "id": ["Year"],
            "size": [2],
            "role": {"time": ["Year"]},
            "dimension": {
                "Year": {
                    "category": {
                        "index": ["2020", "2021"],
                        "label": {"2020": "2020", "2021": "2021"},
                    }
                }
            },
            "value": [1.0, 2.0],
        }
        client = FakeClient(
            routes={"/en/NSO": {"title": "T", "variables": []}},
            post_routes={"/en/NSO": payload},
        )
        result = Nso1212Source(client).fetch("X.px")
        assert [o.period for o in result.observations] == ["2020", "2021"]

    def test_sparse_dict_values(self):
        payload = {
            "id": ["Year"],
            "size": [2],
            "role": {"time": ["Year"]},
            "dimension": {
                "Year": {"category": {"index": {"2020": 0, "2021": 1}, "label": {}}}
            },
            "value": {"0": 5.0},
        }
        client = FakeClient(
            routes={"/en/NSO": {"title": "T", "variables": []}},
            post_routes={"/en/NSO": payload},
        )
        result = Nso1212Source(client).fetch("X.px")
        values = [o.value for o in result.observations]
        assert values == [5.0, None]


class TestChunkingAndFallback:
    def test_falls_back_to_smaller_queries_when_refused(self):
        """PxWeb caps cells per query; the client must retry in chunks."""

        attempts = []

        def handler(body):
            attempts.append(body)
            year = [q for q in body["query"] if q["code"] == "Year"][0]
            if year["selection"]["filter"] == "all":
                raise HttpError("403 too many cells", status=403)
            return load_fixture("px_data_cpi.json")

        client = FakeClient(routes=px_routes(), post_routes={CPI_TABLE: handler})
        result = Nso1212Source(client).fetch(CPI_PATH)
        assert result.observations

        filters = [a["query"][1]["selection"]["filter"] for a in attempts]
        # Widest query first; once refused, fall back to explicit period chunks.
        assert filters[0] == "all"
        assert "item" in filters

    def test_chunked_queries_cover_every_period(self):
        seen = []

        def handler(body):
            year = [q for q in body["query"] if q["code"] == "Year"][0]
            if year["selection"]["filter"] == "all":
                raise HttpError("403 too many cells", status=403)
            seen.extend(year["selection"]["values"])
            return load_fixture("px_data_cpi.json")

        client = FakeClient(routes=px_routes(), post_routes={CPI_TABLE: handler})
        Nso1212Source(client).fetch(CPI_PATH)
        assert sorted(set(seen)) == ["2022", "2023", "2024"]

    def test_response_format_fallback(self):
        """If json-stat2 is unsupported, px 'json' is tried."""

        def handler(body):
            if body["response"]["format"] == "json-stat2":
                raise HttpError("400 unsupported format", status=400)
            return {
                "columns": [
                    {"code": "Group", "text": "Group", "type": "d"},
                    {"code": "2022", "text": "2022", "type": "c"},
                ],
                "data": [{"key": ["01"], "values": ["115.2"]}],
            }

        client = FakeClient(routes=px_routes(), post_routes={CPI_TABLE: handler})
        result = Nso1212Source(client).fetch(CPI_PATH)
        assert len(result.observations) == 1
        assert result.observations[0].value == 115.2
        assert result.observations[0].period == "2022"

    def test_total_failure_warns_without_raising(self):
        def handler(_):
            raise HttpError("500 server error", status=500)

        client = FakeClient(routes=px_routes(), post_routes={CPI_TABLE: handler})
        result = Nso1212Source(client).fetch(CPI_PATH)
        assert result.observations == []
        assert result.warnings

    def test_out_of_range_periods_short_circuit(self, nso_client):
        result = Nso1212Source(nso_client).fetch(CPI_PATH, start="2099")
        assert result.observations == []
        assert result.warnings
        assert not nso_client.post_calls


class TestCoreResolution:
    def test_keyword_preset_matches_px_titles(self, nso_client):
        datasets = Nso1212Source(nso_client).list_datasets(
            sector="Economy, environment"
        )
        core = resolve_nso_core(datasets)
        assert [d.dataset_id for d in core] == [CPI_PATH]
