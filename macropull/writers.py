"""Write pulled observations to disk in whichever formats were requested."""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .normalize import OBSERVATION_FIELDS, Observation

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str, fallback: str = "dataset") -> str:
    cleaned = SAFE_NAME.sub("_", str(name)).strip("._-")
    return cleaned or fallback


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def write_json(path: str, payload: Any) -> str:
    ensure_dir(os.path.dirname(path) or ".")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=False)
    return path


def write_rows_csv(
    path: str, rows: Iterable[Dict[str, Any]], fieldnames: Sequence[str]
) -> str:
    ensure_dir(os.path.dirname(path) or ".")
    # utf-8-sig so Excel on Windows renders Cyrillic column values correctly.
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_observations_csv(path: str, observations: Iterable[Observation]) -> str:
    return write_rows_csv(
        path, (obs.as_row() for obs in observations), OBSERVATION_FIELDS
    )


def write_observations_sqlite(
    db_path: str, observations: Iterable[Observation], table: str = "observations"
) -> str:
    ensure_dir(os.path.dirname(db_path) or ".")
    columns = ", ".join('"{0}" TEXT'.format(name) for name in OBSERVATION_FIELDS)
    placeholders = ", ".join("?" for _ in OBSERVATION_FIELDS)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('CREATE TABLE IF NOT EXISTS "{0}" ({1})'.format(table, columns))
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_{0}_dataset ON "{0}" (dataset_id, period)'.format(
                table
            )
        )
        conn.executemany(
            'INSERT INTO "{0}" VALUES ({1})'.format(table, placeholders),
            (
                tuple(
                    "" if obs.as_row()[name] is None else str(obs.as_row()[name])
                    for name in OBSERVATION_FIELDS
                )
                for obs in observations
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _sheet_title(name: str, used: set) -> str:
    # Excel sheet names: max 31 chars, no []:*?/\ and must be unique.
    title = re.sub(r"[\[\]:*?/\\]", "_", str(name))[:31] or "Sheet"
    base = title
    counter = 2
    while title.lower() in used:
        suffix = "_{0}".format(counter)
        title = base[: 31 - len(suffix)] + suffix
        counter += 1
    used.add(title.lower())
    return title


def write_xlsx(path: str, sheets: "Dict[str, List[Sequence[Any]]]") -> str:
    """Write one workbook with a sheet per entry. Requires the ``excel`` extra."""

    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise RuntimeError(
            "Excel output needs openpyxl. Install it with: pip install 'macropull[excel]'"
        ) from exc

    ensure_dir(os.path.dirname(path) or ".")
    workbook = Workbook()
    workbook.remove(workbook.active)
    used: set = set()
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(_sheet_title(name, used))
        for row in rows:
            sheet.append(list(row))
        sheet.freeze_panes = "A2"
    if not workbook.sheetnames:
        workbook.create_sheet("empty")
    workbook.save(path)
    return path


def observations_to_sheet(observations: Sequence[Observation]) -> List[Sequence[Any]]:
    rows: List[Sequence[Any]] = [list(OBSERVATION_FIELDS)]
    for obs in observations:
        row = obs.as_row()
        rows.append([row[name] for name in OBSERVATION_FIELDS])
    return rows


def pivot_wide(observations: Sequence[Observation]) -> List[Sequence[Any]]:
    """Reshape to period-by-series, the layout people actually chart from."""

    periods: List[str] = []
    seen_periods = set()
    series_order: List[str] = []
    series_labels: Dict[str, str] = {}
    cells: Dict[str, Dict[str, Any]] = {}

    for obs in observations:
        key = obs.series_code or obs.series_name or obs.dataset_id
        if key not in series_labels:
            series_order.append(key)
            series_labels[key] = obs.series_name or obs.series_name_alt or key
            cells[key] = {}
        if obs.period not in seen_periods:
            seen_periods.add(obs.period)
            periods.append(obs.period)
        cells[key][obs.period] = obs.value

    periods.sort()
    header: List[Any] = ["period"] + [series_labels[key] for key in series_order]
    rows: List[Sequence[Any]] = [header]
    for period in periods:
        rows.append([period] + [cells[key].get(period) for key in series_order])
    return rows


class Manifest:
    """Record of what a run actually fetched, written next to the data."""

    def __init__(self, started_at: str) -> None:
        self.started_at = started_at
        self.finished_at: Optional[str] = None
        self.datasets: List[Dict[str, Any]] = []
        self.errors: List[Dict[str, Any]] = []
        self.stats: Dict[str, Any] = {}

    def record_success(
        self, source: str, dataset_id: str, name: str, rows: int, files: Sequence[str]
    ) -> None:
        self.datasets.append(
            {
                "source": source,
                "dataset_id": dataset_id,
                "name": name,
                "rows": rows,
                "files": list(files),
                "status": "ok" if rows else "empty",
            }
        )

    def record_error(self, source: str, dataset_id: str, error: str) -> None:
        self.errors.append(
            {"source": source, "dataset_id": dataset_id, "error": error}
        )

    def as_dict(self) -> Dict[str, Any]:
        total_rows = sum(entry["rows"] for entry in self.datasets)
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "datasets_ok": sum(1 for e in self.datasets if e["status"] == "ok"),
            "datasets_empty": sum(1 for e in self.datasets if e["status"] == "empty"),
            "datasets_failed": len(self.errors),
            "total_rows": total_rows,
            "http": self.stats,
            "datasets": self.datasets,
            "errors": self.errors,
        }

    def write(self, path: str) -> str:
        return write_json(path, self.as_dict())
