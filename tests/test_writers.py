from __future__ import annotations

import csv
import os
import sqlite3

import pytest

from macropull.normalize import Observation
from macropull.writers import (
    pivot_wide,
    safe_filename,
    write_observations_csv,
    write_observations_sqlite,
    write_xlsx,
)


def make_observations():
    return [
        Observation(
            source="nso1212",
            dataset_id="DT_NSO_0500_001V1",
            dataset_name="Consumer price index",
            series_code="01",
            series_name="Total",
            period="2022",
            value=115.2,
            unit="percent",
        ),
        Observation(
            source="nso1212",
            dataset_id="DT_NSO_0500_001V1",
            dataset_name="Consumer price index",
            series_code="01",
            series_name="Total",
            period="2023",
            value=108.6,
            unit="percent",
        ),
        Observation(
            source="nso1212",
            dataset_id="DT_NSO_0500_001V1",
            dataset_name="Consumer price index",
            series_code="02",
            series_name="Food",
            period="2022",
            value=121.9,
            unit="percent",
        ),
    ]


def test_csv_roundtrip(tmp_path):
    path = str(tmp_path / "out.csv")
    write_observations_csv(path, make_observations())
    with open(path, "r", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3
    assert rows[0]["dataset_id"] == "DT_NSO_0500_001V1"
    assert rows[0]["value"] == "115.2"


def test_csv_handles_cyrillic(tmp_path):
    path = str(tmp_path / "cyrillic.csv")
    write_observations_csv(
        path,
        [
            Observation(
                source="nso1212",
                dataset_id="X",
                period="2023",
                value=1.0,
                series_name="Улаанбаатар",
            )
        ],
    )
    with open(path, "r", encoding="utf-8-sig") as fh:
        assert "Улаанбаатар" in fh.read()


def test_sqlite_output(tmp_path):
    path = str(tmp_path / "macro.sqlite")
    write_observations_sqlite(path, make_observations())
    conn = sqlite3.connect(path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert count == 3
        value = conn.execute(
            "SELECT value FROM observations WHERE period='2023'"
        ).fetchone()[0]
        assert value == "108.6"
    finally:
        conn.close()


def test_pivot_wide_layout():
    rows = pivot_wide(make_observations())
    assert rows[0] == ["period", "Total", "Food"]
    assert rows[1] == ["2022", 115.2, 121.9]
    assert rows[2] == ["2023", 108.6, None]


def test_safe_filename():
    assert safe_filename("DT_NSO_0500_001V1") == "DT_NSO_0500_001V1"
    assert safe_filename("a/b:c*d") == "a_b_c_d"
    assert safe_filename("///") == "dataset"


def test_xlsx_output(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = str(tmp_path / "macro.xlsx")
    write_xlsx(path, {"cpi": pivot_wide(make_observations())})
    assert os.path.exists(path)
    workbook = openpyxl.load_workbook(path)
    assert workbook.sheetnames == ["cpi"]
    assert workbook["cpi"]["A1"].value == "period"


def test_xlsx_sheet_names_truncated_and_deduped(tmp_path):
    pytest.importorskip("openpyxl")
    import openpyxl

    path = str(tmp_path / "long.xlsx")
    long_name = "DT_NSO_" + "X" * 40
    write_xlsx(path, {long_name: [["a"]], long_name + "_other": [["b"]]})
    workbook = openpyxl.load_workbook(path)
    assert all(len(name) <= 31 for name in workbook.sheetnames)
    assert len(set(workbook.sheetnames)) == 2
