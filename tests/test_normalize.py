from __future__ import annotations

from macropull.normalize import (
    find_record_list,
    infer_period_type,
    pick,
    to_float,
)


class TestToFloat:
    def test_plain_numbers(self):
        assert to_float(12) == 12.0
        assert to_float(3.5) == 3.5
        assert to_float("42.75") == 42.75

    def test_thousands_separators(self):
        assert to_float("1,102.4") == 1102.4
        assert to_float("1 234 567") == 1234567.0

    def test_suppressed_cells_become_none(self):
        for marker in ["-", "..", "...", "", "n/a", "N/A", None, "null"]:
            assert to_float(marker) is None, marker

    def test_parenthesised_negative(self):
        assert to_float("(1234.5)") == -1234.5

    def test_percent_suffix(self):
        assert to_float("8.4%") == 8.4

    def test_booleans_are_not_numbers(self):
        assert to_float(True) is None

    def test_unparseable_text(self):
        assert to_float("no data available") is None


class TestFindRecordList:
    def test_prefers_named_key_over_longer_list(self):
        payload = {
            "meta": [{"a": 1}, {"a": 2}, {"a": 3}],
            "wrapper": {"DataList": [{"b": 1}]},
        }
        found = find_record_list(payload, preferred_keys=("datalist",))
        assert found == [{"b": 1}]

    def test_falls_back_to_longest_list_of_dicts(self):
        payload = {"whatever": {"nested": [{"x": 1}, {"x": 2}]}, "other": [{"y": 1}]}
        assert find_record_list(payload) == [{"x": 1}, {"x": 2}]

    def test_deeply_nested(self):
        payload = {"Response": {"Return": {"DataList": [{"v": 1}, {"v": 2}]}}}
        found = find_record_list(payload, preferred_keys=("datalist",))
        assert len(found) == 2

    def test_bare_list_payload(self):
        payload = [{"tbl_id": "A"}, {"tbl_id": "B"}]
        assert find_record_list(payload) == payload

    def test_no_records(self):
        assert find_record_list({"a": 1, "b": "text"}) == []
        assert find_record_list([]) == []
        assert find_record_list(None) == []

    def test_ignores_list_of_scalars(self):
        assert find_record_list({"periods": ["2020", "2021"]}) == []


class TestPick:
    def test_case_insensitive_aliases(self):
        row = {"DTVAL_CO": "5", "Period": "2020"}
        assert pick(row, ("dtval_co",)) == "5"
        assert pick(row, ("value", "dtval_co")) == "5"

    def test_skips_empty_values_in_alias_order(self):
        row = {"name": "", "name_eng": "Total"}
        assert pick(row, ("name", "name_eng")) == "Total"

    def test_default_when_absent(self):
        assert pick({"a": 1}, ("b",), default="fallback") == "fallback"


class TestInferPeriodType:
    def test_annual(self):
        assert infer_period_type("2024") == "annual"

    def test_monthly(self):
        assert infer_period_type("202403") == "monthly"

    def test_quarterly(self):
        assert infer_period_type("2024Q1") == "quarterly"

    def test_empty(self):
        assert infer_period_type("") == ""
