from __future__ import annotations

import csv
import json
import os

import pytest

from conftest import CPI_PATH, CPI_TABLE, FakeClient, load_fixture, px_routes
from macropull import cli


@pytest.fixture
def patched_client(monkeypatch):
    client = FakeClient(
        routes=px_routes(),
        post_routes={CPI_TABLE: load_fixture("px_data_cpi.json")},
    )
    monkeypatch.setattr(cli, "build_client", lambda args: client)
    return client


def test_sectors_command(patched_client, capsys):
    assert cli.main(["sectors"]) == 0
    out = capsys.readouterr().out
    assert "Economy, environment" in out


def test_list_command(patched_client, capsys):
    assert cli.main(["list", "--sector", "Economy, environment"]) == 0
    out = capsys.readouterr().out
    assert "DT_NSO_0600_010V1.px" in out
    assert "1 tables" in out


def test_list_match_filter(patched_client, capsys):
    assert cli.main(
        ["list", "--sector", "Economy, environment", "--match", "livestock"]
    ) == 0
    assert "DT_NSO_0600_010V1" not in capsys.readouterr().out


def test_info_command(patched_client, capsys):
    assert cli.main(["info", CPI_PATH]) == 0
    out = capsys.readouterr().out
    assert "Consumer price index" in out
    assert "Year" in out


def test_pull_requires_a_selection(patched_client, capsys):
    assert cli.main(["pull", "--out", "unused"]) == 2
    assert "nothing selected" in capsys.readouterr().err


def test_pull_writes_csv_and_manifest(patched_client, tmp_path):
    out = str(tmp_path / "data")
    assert cli.main(["pull", "--table", CPI_PATH, "--out", out]) == 0

    csv_dir = os.path.join(out, "nso1212", "csv")
    files = os.listdir(csv_dir)
    assert len(files) == 1
    with open(os.path.join(csv_dir, files[0]), "r", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 6

    with open(os.path.join(out, "manifest.json"), "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["total_rows"] == 6
    assert manifest["datasets_ok"] == 1
    assert manifest["datasets_failed"] == 0


def test_csv_filename_is_filesystem_safe(patched_client, tmp_path):
    """Dataset ids are paths with commas and spaces; filenames must be clean."""

    out = str(tmp_path / "data")
    cli.main(["pull", "--table", CPI_PATH, "--out", out])
    name = os.listdir(os.path.join(out, "nso1212", "csv"))[0]
    assert "/" not in name
    assert " " not in name
    assert name.endswith(".csv")


def test_pull_all_walks_every_sector(patched_client, tmp_path):
    out = str(tmp_path / "data")
    assert cli.main(["pull", "--all", "--out", out]) == 0
    with open(os.path.join(out, "manifest.json"), "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["datasets_ok"] == 1


def test_pull_core_selects_headline_tables(patched_client, tmp_path):
    out = str(tmp_path / "data")
    assert cli.main(["pull", "--core", "--out", out]) == 0
    with open(os.path.join(out, "manifest.json"), "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["datasets_ok"] == 1


def test_pull_dry_run_writes_nothing(patched_client, tmp_path, capsys):
    out = str(tmp_path / "data")
    assert cli.main(["pull", "--all", "--dry-run", "--out", out]) == 0
    assert "would pull" in capsys.readouterr().out
    assert not os.path.exists(os.path.join(out, "manifest.json"))


def test_pull_save_raw(patched_client, tmp_path):
    out = str(tmp_path / "data")
    cli.main(["pull", "--table", CPI_PATH, "--save-raw", "--out", out])
    raw_dir = os.path.join(out, "nso1212", "raw")
    files = os.listdir(raw_dir)
    assert len(files) == 1
    with open(os.path.join(raw_dir, files[0]), "r", encoding="utf-8") as fh:
        assert json.load(fh)


def test_pull_sqlite(patched_client, tmp_path):
    import sqlite3

    out = str(tmp_path / "data")
    cli.main(["pull", "--table", CPI_PATH, "--sqlite", "--out", out])
    conn = sqlite3.connect(os.path.join(out, "macro.sqlite"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 6
    finally:
        conn.close()


def test_pull_continues_after_a_failed_table(monkeypatch, tmp_path, capsys):
    """One bad table must not abort a long run."""

    from macropull.errors import HttpError

    def post_handler(_):
        raise HttpError("500 boom", status=500)

    client = FakeClient(routes=px_routes(), post_routes={CPI_TABLE: post_handler})
    monkeypatch.setattr(cli, "build_client", lambda args: client)

    out = str(tmp_path / "data")
    # The table yields no rows but the run completes and writes a manifest.
    assert cli.main(["pull", "--all", "--out", out]) == 0
    with open(os.path.join(out, "manifest.json"), "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    assert manifest["datasets_empty"] == 1
    assert manifest["total_rows"] == 0


def test_sources_command(capsys):
    assert cli.main(["sources"]) == 0
    out = capsys.readouterr().out
    assert "nso1212" in out
    assert "worldbank" in out
