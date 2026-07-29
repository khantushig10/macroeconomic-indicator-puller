from __future__ import annotations

import json

from conftest import CPI_TABLE, FakeClient, load_fixture, px_routes
from macropull import cli
from macropull.probe import describe_payload, format_report, probe_nso


def px_probe_routes():
    """Routes keyed for the probe, which walks from the database root down."""

    routes = dict(px_routes())
    return routes


def test_describe_payload_summarises_records():
    summary = describe_payload(load_fixture("px_root.json"))
    assert summary["type"] == "list"
    assert summary["record_count"] == 2
    assert "id" in summary["record_keys"]


def test_describe_payload_on_empty():
    summary = describe_payload({"a": 1})
    assert summary["record_count"] == 0
    assert summary["sample"] is None


def test_probe_finds_the_pxweb_root_and_walks_to_a_table():
    client = FakeClient(
        routes={"data.1212.mn/api/v1" + k: v for k, v in px_probe_routes().items()},
        post_routes={"data.1212.mn/api/v1" + CPI_TABLE: load_fixture("px_data_cpi.json")},
    )
    report = probe_nso(client)
    found = report["found"]
    assert found["base_url"] == "https://data.1212.mn/api/v1"
    assert found["top_level_topics"] == 2
    assert found["probe_table"].endswith("DT_NSO_0600_010V1.px")
    assert found["metadata_ok"] is True
    assert found["data_ok"] is True


def test_probe_smoke_query_requests_one_value_per_variable():
    client = FakeClient(
        routes={"data.1212.mn/api/v1" + k: v for k, v in px_probe_routes().items()},
        post_routes={"data.1212.mn/api/v1" + CPI_TABLE: load_fixture("px_data_cpi.json")},
    )
    probe_nso(client)
    _, body = client.post_calls[0]
    assert [q["code"] for q in body["query"]] == ["Group", "Year"]
    assert body["query"][0]["selection"]["values"] == ["01"]


def test_probe_records_failures_without_raising():
    report = probe_nso(FakeClient())
    assert report["found"] == {}
    assert report["attempts"]
    assert all(not entry["ok"] for entry in report["attempts"])
    assert all("error" in entry for entry in report["attempts"])


def test_probe_falls_through_to_a_second_base_url():
    client = FakeClient(
        routes={"www.1212.mn/api/v1/en/NSO": load_fixture("px_root.json")}
    )
    report = probe_nso(client)
    assert report["found"]["base_url"] == "https://www.1212.mn/api/v1"


def test_format_report_is_printable():
    client = FakeClient(
        routes={"data.1212.mn/api/v1/en/NSO": load_fixture("px_root.json")}
    )
    text = format_report(probe_nso(client))
    assert "nso1212" in text
    assert "OK" in text


def test_probe_command_saves_raw_responses(monkeypatch, tmp_path, capsys):
    client = FakeClient(
        routes={"data.1212.mn/api/v1" + k: v for k, v in px_probe_routes().items()},
        post_routes={"data.1212.mn/api/v1" + CPI_TABLE: load_fixture("px_data_cpi.json")},
    )
    monkeypatch.setattr(cli, "build_client", lambda args: client)
    target = str(tmp_path / "probe.json")
    assert cli.main(["probe", "--save", target]) == 0
    assert "base_url" in capsys.readouterr().out
    with open(target, "r", encoding="utf-8") as fh:
        saved = json.load(fh)
    assert saved[0]["source"] == "nso1212"


def test_probe_command_reports_total_failure(monkeypatch, capsys):
    monkeypatch.setattr(cli, "build_client", lambda args: FakeClient())
    assert cli.main(["probe"]) == 1
    assert "Nothing responded" in capsys.readouterr().err


def test_base_url_override_reaches_the_source(monkeypatch, capsys):
    client = FakeClient(
        routes={"example.test/api/v1" + k: v for k, v in px_routes().items()}
    )
    monkeypatch.setattr(cli, "build_client", lambda args: client)
    code = cli.main(
        ["list", "--base-url", "https://example.test/api/v1",
         "--sector", "Economy, environment"]
    )
    assert code == 0
    assert "1 tables" in capsys.readouterr().out
