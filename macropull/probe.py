"""Endpoint discovery.

The NSO has moved and renamed its open-data endpoints over the years, and this
package was written without the ability to reach them. Rather than assume one
layout is correct, ``macropull probe`` tries the plausible ones, reports what
each returns, and saves the raw responses so the client can be corrected
against fact instead of recollection.

Nothing here raises on failure: every candidate is attempted and recorded, so
one report shows the whole picture.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

from .errors import MacroPullError
from .normalize import find_record_list

# The first entry is the base confirmed from the portal's own client code,
# which requests https://data.1212.mn:443/api/v1/{lang}/NSO/{sector}/...
NSO_BASE_CANDIDATES: Sequence[str] = (
    "https://data.1212.mn/api/v1",
    "https://www.1212.mn/api/v1",
    "https://data.1212.mn/pxweb/api/v1",
)

# PxWeb browses its tree by GET; the database root lists the top-level topics.
NSO_ENDPOINTS: Sequence[Any] = (
    ("database root (en)", "GET", "/en/NSO", None),
    ("database root (mn)", "GET", "/mn/NSO", None),
)

MAX_SAMPLE_KEYS = 14
PREVIEW_RECORDS = 2


def describe_payload(payload: Any) -> Dict[str, Any]:
    """Summarise a JSON payload: its shape, and the records inside it."""

    summary: Dict[str, Any] = {
        "type": type(payload).__name__,
        "top_level_keys": [],
        "record_count": 0,
        "record_keys": [],
        "sample": None,
    }
    if isinstance(payload, dict):
        summary["top_level_keys"] = list(payload.keys())[:MAX_SAMPLE_KEYS]
    records = find_record_list(
        payload, preferred_keys=("datalist", "data", "list", "itms", "items")
    )
    summary["record_count"] = len(records)
    if records:
        summary["record_keys"] = list(records[0].keys())[:MAX_SAMPLE_KEYS]
        summary["sample"] = records[:PREVIEW_RECORDS]
    return summary


def _attempt(
    client: Any,
    method: str,
    url: str,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "method": method,
        "url": url,
        "params": params,
        "body": body,
        "ok": False,
    }
    try:
        if method == "POST":
            payload = client.post_json(url, body or {}, use_cache=False)
        else:
            payload = client.get_json(url, params=params, use_cache=False)
    except Exception as exc:  # a probe reports failures, it does not raise
        entry["error"] = str(exc)
        return entry
    entry["ok"] = True
    entry["shape"] = describe_payload(payload)
    entry["raw"] = payload
    return entry


def probe_nso(
    client: Any, bases: Optional[Sequence[str]] = None, table_id: Optional[str] = None
) -> Dict[str, Any]:
    """Try each candidate base URL and endpoint; follow up on what works."""

    report: Dict[str, Any] = {"source": "nso1212", "attempts": [], "found": {}}
    bases = bases or NSO_BASE_CANDIDATES

    working_root: Optional[str] = None

    for base in bases:
        base = base.rstrip("/")
        for label, method, path, params in NSO_ENDPOINTS:
            entry = _attempt(client, method, base + path, params=params)
            entry["label"] = label
            entry["base"] = base
            report["attempts"].append(entry)
            if entry["ok"] and entry["shape"]["record_count"] and not working_root:
                working_root = base + path
                report["found"]["base_url"] = base
                report["found"]["database_root"] = working_root
                report["found"]["top_level_topics"] = entry["shape"]["record_count"]
        if working_root:
            break

    if working_root:
        table_path = table_id or _find_a_table(client, working_root, report)
        if table_path:
            report["found"]["probe_table"] = table_path
            meta = _attempt(client, "GET", table_path)
            meta["label"] = "table metadata"
            report["attempts"].append(meta)
            if meta["ok"]:
                report["found"]["metadata_ok"] = True
                data = _attempt(
                    client, "POST", table_path, body=_smoke_query(meta.get("raw"))
                )
                data["label"] = "table data (POST query)"
                report["attempts"].append(data)
                if data["ok"]:
                    report["found"]["data_ok"] = True

    return report


def _find_a_table(
    client: Any, root: str, report: Dict[str, Any], max_levels: int = 4
) -> Optional[str]:
    """Descend the tree until a table (``type: "t"``) turns up."""

    url = root
    for _ in range(max_levels):
        entry = _attempt(client, "GET", url)
        entry["label"] = "browse {0}".format(url[len(root) :] or "/")
        report["attempts"].append(entry)
        if not entry["ok"]:
            return None
        records = (entry["shape"] or {}).get("sample") or []
        payload = entry.get("raw")
        records = payload if isinstance(payload, list) else records
        table = next(
            (r for r in records if str(r.get("type", "")).lower() == "t"), None
        )
        if table:
            return "{0}/{1}".format(url, quote(str(table.get("id", "")), safe=""))
        folder = next(
            (r for r in records if str(r.get("type", "")).lower() == "l"), None
        )
        if not folder:
            return None
        url = "{0}/{1}".format(url, quote(str(folder.get("id", "")), safe=""))
    return None


def _smoke_query(metadata: Any) -> Dict[str, Any]:
    """A tiny query: every variable, but only its first value."""

    query: List[Dict[str, Any]] = []
    variables = (metadata or {}).get("variables") if isinstance(metadata, dict) else None
    for variable in variables or []:
        if not isinstance(variable, dict):
            continue
        values = variable.get("values") or []
        query.append(
            {
                "code": variable.get("code"),
                "selection": {"filter": "item", "values": [str(values[0])] if values else []},
            }
        )
    return {"query": query, "response": {"format": "json-stat2"}}


def probe_worldbank(client: Any, country: str = "MNG") -> Dict[str, Any]:
    from .sources.worldbank import API_BASE

    url = "{0}/country/{1}/indicator/NY.GDP.MKTP.CD".format(API_BASE, country)
    entry = _attempt(client, "GET", url, params={"format": "json", "per_page": 5})
    entry["label"] = "GDP (current US$)"
    return {"source": "worldbank", "attempts": [entry], "found": {}}


def format_report(report: Dict[str, Any]) -> str:
    """Render a probe report for a terminal."""

    lines: List[str] = ["", "== {0} ==".format(report["source"])]
    for entry in report["attempts"]:
        if entry["ok"]:
            shape = entry["shape"]
            status = "OK   {0:>5} records  {1}".format(
                shape["record_count"],
                ", ".join(shape["record_keys"][:8]) or "(no record keys)",
            )
        else:
            status = "FAIL {0}".format(entry.get("error", "")[:110])
        lines.append(
            "  {0:<4} {1:<28} {2}".format(
                entry["method"], entry.get("label", ""), status
            )
        )

    found = report.get("found") or {}
    if found:
        lines.append("")
        lines.append("  what works:")
        for key, value in found.items():
            if key in {"working_data_body", "data_record_keys"}:
                value = str(value)
            lines.append("    {0:<22} {1}".format(key, value))
    elif report["source"] == "nso1212":
        lines.append("")
        lines.append("  nothing responded - check connectivity, then send the")
        lines.append("  saved JSON so the client can be corrected.")
    return "\n".join(lines)
