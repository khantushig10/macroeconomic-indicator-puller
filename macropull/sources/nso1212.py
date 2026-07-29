"""Adapter for the National Statistics Office of Mongolia (1212.mn).

The NSO runs **PxWeb**, the statistical dissemination platform whose API is:

``GET  {base}/{lang}/NSO/``               browse the topic tree
``GET  {base}/{lang}/NSO/{path}/``        one level down; entries are folders
                                          (``type: "l"``) or tables (``"t"``)
``GET  {base}/{lang}/NSO/{path}/{t}.px``  table metadata: variables and their
                                          values
``POST {base}/{lang}/NSO/{path}/{t}.px``  the numbers, for a JSON query naming
                                          which values of each variable to
                                          return

The base URL was confirmed from the portal's own client code, which builds
``https://data.1212.mn:443/api/v1/{lang}/NSO/{sector}/{subsector}/{table}``.

A dataset id here is the table's path within the database, for example
``Economy, environment/Consumer Price Index/DT_NSO_0600_010V1.px``. PxWeb caps
how many cells one query may return, so requests are chunked over the time
variable when a full query is refused.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # pragma: no cover - trivial import shim
    from urllib.parse import quote
except ImportError:  # pragma: no cover - Python 2 is not supported anyway
    from urllib import quote  # type: ignore[attr-defined,no-redef]

from ..errors import DatasetNotFound, HttpError, ResponseShapeError
from ..normalize import (
    DatasetMeta,
    Observation,
    infer_period_type,
    lower_keyed,
    to_float,
    to_text,
)
from .base import FetchResult, Source

log = logging.getLogger(__name__)

API_BASE = "https://data.1212.mn/api/v1"
DATABASE = "NSO"

# Response formats to try, in order. json-stat2 carries category labels, which
# give readable series names; px "json" is the fallback if it is unsupported.
RESPONSE_FORMATS = ("json-stat2", "json")

# Time chunk sizes to fall back through when PxWeb refuses a query as too
# large. ``None`` means "ask for everything at once".
TIME_CHUNKS: Sequence[Optional[int]] = (None, 60, 12, 1)

MAX_WALK_DEPTH = 8


@dataclass
class PxVariable:
    code: str
    label: str = ""
    values: List[str] = field(default_factory=list)
    value_labels: List[str] = field(default_factory=list)
    is_time: bool = False
    eliminable: bool = False


@dataclass
class PxTableInfo:
    table_id: str
    title: str = ""
    variables: List[PxVariable] = field(default_factory=list)
    raw: Any = None

    @property
    def time_variable(self) -> Optional[PxVariable]:
        for variable in self.variables:
            if variable.is_time:
                return variable
        return None


class Nso1212Source(Source):
    name = "nso1212"
    description = "National Statistics Office of Mongolia (1212.mn, PxWeb)"

    def __init__(
        self,
        client,
        lang: str = "en",
        base_url: str = API_BASE,
        database: str = DATABASE,
        max_depth: int = MAX_WALK_DEPTH,
    ) -> None:
        super().__init__(client, lang=lang)
        self.base_url = base_url.rstrip("/")
        self.database = database
        self.max_depth = max_depth
        self._info_cache: Dict[str, PxTableInfo] = {}

    # ------------------------------------------------------------------ urls

    def _url(self, path: str = "") -> str:
        root = "{0}/{1}/{2}".format(self.base_url, self.lang, self.database)
        if not path:
            return root
        encoded = "/".join(quote(part, safe="") for part in path.split("/") if part)
        return "{0}/{1}".format(root, encoded)

    # ------------------------------------------------------------- discovery

    def _entries(self, path: str = "") -> List[Dict[str, Any]]:
        """List one level of the database tree."""

        payload = self.client.get_json(self._url(path))
        if isinstance(payload, dict):
            for key in ("data", "items", "list"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if not isinstance(payload, list):
            raise ResponseShapeError(
                self.name, "expected a list of entries at '{0}'".format(path or "/")
            )
        return [entry for entry in payload if isinstance(entry, dict)]

    def sectors(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for entry in self._entries():
            low = lower_keyed(entry)
            out.append(
                {
                    "sector_id": to_text(low.get("id")),
                    "name": to_text(low.get("text")),
                    "name_en": to_text(low.get("text")),
                    "parent_id": "",
                    "is_parent": to_text(low.get("type")).lower() == "l",
                }
            )
        return out

    def list_datasets(
        self, sector: Optional[str] = None, match: Optional[str] = None
    ) -> List[DatasetMeta]:
        """Walk the tree and collect every table.

        The NSO database is large; a full walk is many requests. Passing
        ``sector`` limits the walk to one branch, which is much faster.
        """

        roots: List[str] = []
        if sector:
            roots = [sector.strip("/")]
        else:
            roots = [to_text(lower_keyed(e).get("id")) for e in self._entries()]
            roots = [r for r in roots if r]

        datasets: List[DatasetMeta] = []
        for root in roots:
            self._walk(root, datasets, depth=1)

        if match:
            datasets = [d for d in datasets if d.matches(match)]
        datasets.sort(key=lambda d: d.dataset_id)
        return datasets

    def _walk(self, path: str, out: List[DatasetMeta], depth: int) -> None:
        if depth > self.max_depth:
            log.debug("max depth reached at %s", path)
            return
        try:
            entries = self._entries(path)
        except (HttpError, ResponseShapeError) as exc:
            log.warning("could not list '%s': %s", path, exc)
            return

        for entry in entries:
            low = lower_keyed(entry)
            entry_id = to_text(low.get("id"))
            if not entry_id:
                continue
            child = "{0}/{1}".format(path, entry_id)
            kind = to_text(low.get("type")).lower()
            if kind == "t" or entry_id.lower().endswith(".px"):
                out.append(
                    DatasetMeta(
                        source=self.name,
                        dataset_id=child,
                        name=to_text(low.get("text")),
                        sector_id=path.split("/")[0],
                        extra={"updated": to_text(low.get("updated"))},
                    )
                )
            else:
                self._walk(child, out, depth + 1)

    # -------------------------------------------------------------- metadata

    def info(self, table_id: str) -> PxTableInfo:
        table_id = _with_px(table_id)
        if table_id in self._info_cache:
            return self._info_cache[table_id]
        try:
            payload = self.client.get_json(self._url(table_id))
        except HttpError as exc:
            if exc.status == 404:
                raise DatasetNotFound(
                    self.name, "table '{0}' not found".format(table_id)
                ) from exc
            raise
        info = self._parse_info(table_id, payload)
        self._info_cache[table_id] = info
        return info

    def _parse_info(self, table_id: str, payload: Any) -> PxTableInfo:
        if not isinstance(payload, dict):
            raise ResponseShapeError(
                self.name, "unexpected metadata for '{0}'".format(table_id)
            )
        low = lower_keyed(payload)
        raw_variables = low.get("variables")
        variables: List[PxVariable] = []
        if isinstance(raw_variables, list):
            for item in raw_variables:
                if not isinstance(item, dict):
                    continue
                var_low = lower_keyed(item)
                values = [to_text(v) for v in (var_low.get("values") or [])]
                labels = [to_text(v) for v in (var_low.get("valuetexts") or [])]
                variables.append(
                    PxVariable(
                        code=to_text(var_low.get("code")),
                        label=to_text(var_low.get("text")),
                        values=values,
                        value_labels=labels or values,
                        is_time=bool(var_low.get("time")),
                        eliminable=bool(var_low.get("elimination")),
                    )
                )

        # Not every PxWeb build flags the time variable; fall back to shape.
        if variables and not any(v.is_time for v in variables):
            guess = _guess_time_variable(variables)
            if guess is not None:
                guess.is_time = True

        return PxTableInfo(
            table_id=table_id,
            title=to_text(low.get("title")),
            variables=variables,
            raw=payload,
        )

    # ------------------------------------------------------------------ data

    def fetch(
        self,
        dataset_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> FetchResult:
        table_id = _with_px(dataset_id)
        info = self.info(table_id)

        meta = DatasetMeta(
            source=self.name,
            dataset_id=table_id,
            name=info.title,
            sector_id=table_id.split("/")[0],
        )
        result = FetchResult(dataset=meta)
        retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        time_var = info.time_variable
        periods = list(time_var.values) if time_var else []
        if periods:
            periods = _filter_periods(periods, start, end)
            if not periods:
                result.warnings.append(
                    "no periods in range for {0}".format(table_id)
                )
                return result
            meta.start_period, meta.end_period = periods[0], periods[-1]
            meta.period_type = infer_period_type(periods[0])

        url = self._url(table_id)
        narrowed = bool(start or end)
        last_error: Optional[str] = None
        for chunk_size in TIME_CHUNKS:
            if chunk_size is None:
                # Widest possible first: let PxWeb return everything it will,
                # naming periods explicitly only when the caller restricted them.
                batches: List[List[str]] = [list(periods) if narrowed else []]
            elif periods:
                batches = _chunked(periods, chunk_size)
            else:
                break  # without a time variable there is nothing left to chunk
            observations, raws, error = self._try_batches(
                url, info, time_var, batches, meta, retrieved_at
            )
            if error is None:
                result.observations.extend(observations)
                result.raw.extend(raws)
                return result
            log.debug(
                "chunk size %s failed for %s: %s", chunk_size, table_id, error
            )
            last_error = error

        result.warnings.append(
            "every query size was refused for {0}: {1}".format(table_id, last_error)
        )
        return result

    def _try_batches(
        self,
        url: str,
        info: PxTableInfo,
        time_var: Optional[PxVariable],
        batches: Sequence[Sequence[str]],
        meta: DatasetMeta,
        retrieved_at: str,
    ) -> Tuple[List[Observation], List[Any], Optional[str]]:
        """Run every batch at one chunk size. Any failure fails the whole size."""

        observations: List[Observation] = []
        raws: List[Any] = []
        for batch in batches:
            body = _build_query(info, time_var, batch)
            payload = None
            error: Optional[str] = None
            for fmt in RESPONSE_FORMATS:
                body["response"] = {"format": fmt}
                try:
                    payload = self.client.post_json(url, body)
                    break
                except HttpError as exc:
                    error = str(exc)
                    payload = None
            if payload is None:
                return [], [], error or "no response"
            raws.append(payload)
            observations.extend(
                _decode(payload, meta, retrieved_at, self.name)
            )
        return observations, raws, None


# ------------------------------------------------------------------ helpers


def _with_px(table_id: str) -> str:
    table_id = table_id.strip().strip("/")
    if not table_id.lower().endswith(".px"):
        return table_id + ".px"
    return table_id


def _guess_time_variable(variables: Sequence[PxVariable]) -> Optional[PxVariable]:
    for variable in variables:
        if variable.code.lower() in {"tid", "time", "year", "period", "on"}:
            return variable
    for variable in variables:
        values = variable.values
        if values and all(infer_period_type(v) != "unknown" for v in values[:5]):
            return variable
    return None


def _build_query(
    info: PxTableInfo, time_var: Optional[PxVariable], periods: Sequence[str]
) -> Dict[str, Any]:
    """Ask for every value of every variable, narrowing time to ``periods``."""

    query: List[Dict[str, Any]] = []
    for variable in info.variables:
        if time_var is not None and variable.code == time_var.code and periods:
            selection = {"filter": "item", "values": list(periods)}
        else:
            selection = {"filter": "all", "values": ["*"]}
        query.append({"code": variable.code, "selection": selection})
    return {"query": query, "response": {"format": RESPONSE_FORMATS[0]}}


def _chunked(values: Sequence[str], size: int) -> List[List[str]]:
    return [list(values[i : i + size]) for i in range(0, len(values), size)]


def _filter_periods(
    periods: Iterable[str], start: Optional[str], end: Optional[str]
) -> List[str]:
    out = [to_text(p) for p in periods if to_text(p)]
    if start:
        out = [p for p in out if p >= start]
    if end:
        out = [p for p in out if p <= end or p.startswith(end)]
    return out


def _decode(
    payload: Any, meta: DatasetMeta, retrieved_at: str, source: str
) -> List[Observation]:
    """Dispatch on response shape: json-stat2 or px 'json'."""

    if isinstance(payload, dict) and "value" in payload and "dimension" in payload:
        return _decode_jsonstat2(payload, meta, retrieved_at, source)
    if isinstance(payload, dict) and "data" in payload and "columns" in payload:
        return _decode_px_json(payload, meta, retrieved_at, source)
    raise ResponseShapeError(
        source, "unrecognised data response for {0}".format(meta.dataset_id)
    )


def _decode_jsonstat2(
    payload: Dict[str, Any], meta: DatasetMeta, retrieved_at: str, source: str
) -> List[Observation]:
    dim_ids: List[str] = list(payload.get("id") or [])
    sizes: List[int] = [int(s) for s in (payload.get("size") or [])]
    dimensions = payload.get("dimension") or {}
    values = payload.get("value")
    if not dim_ids or not sizes or values is None:
        return []

    if not meta.name:
        meta.name = to_text(payload.get("label"))

    categories: List[List[Tuple[str, str]]] = []
    for dim_id in dim_ids:
        categories.append(_categories(dimensions.get(dim_id) or {}))

    time_pos = _time_position(payload, dim_ids, categories)

    total = 1
    for size in sizes:
        total *= size
    if total == 0:
        return []

    # Strides for row-major (last dimension varies fastest) order.
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]

    unit = _first_unit(payload)
    observations: List[Observation] = []

    for flat in range(total):
        codes: List[str] = []
        labels: List[str] = []
        period = ""
        for pos in range(len(dim_ids)):
            index = (flat // strides[pos]) % sizes[pos]
            entries = categories[pos]
            if index >= len(entries):
                code, label = "", ""
            else:
                code, label = entries[index]
            if pos == time_pos:
                period = code
            else:
                codes.append(code)
                labels.append(label or code)

        observations.append(
            Observation(
                source=source,
                dataset_id=meta.dataset_id,
                dataset_name=meta.name,
                series_code=" | ".join(c for c in codes if c),
                series_name=" | ".join(l for l in labels if l),
                period=period,
                period_type=meta.period_type or infer_period_type(period),
                unit=unit or meta.unit,
                value=to_float(_value_at(values, flat)),
                retrieved_at=retrieved_at,
            )
        )
    return observations


def _categories(dimension: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Ordered (code, label) pairs for one json-stat dimension."""

    category = dimension.get("category") or {}
    index = category.get("index")
    labels = category.get("label") or {}
    if isinstance(index, dict):
        codes = sorted(index, key=lambda key: index[key])
    elif isinstance(index, list):
        codes = list(index)
    elif isinstance(labels, dict):
        codes = list(labels.keys())
    else:
        codes = []
    return [(to_text(code), to_text(labels.get(code, code))) for code in codes]


def _time_position(
    payload: Dict[str, Any],
    dim_ids: Sequence[str],
    categories: Sequence[Sequence[Tuple[str, str]]],
) -> int:
    role = payload.get("role") or {}
    time_roles = role.get("time") if isinstance(role, dict) else None
    if isinstance(time_roles, list) and time_roles:
        try:
            return list(dim_ids).index(time_roles[0])
        except ValueError:
            pass
    for pos, entries in enumerate(categories):
        codes = [code for code, _ in entries[:5]]
        if codes and all(infer_period_type(c) != "unknown" for c in codes):
            return pos
    return len(dim_ids) - 1 if dim_ids else -1


def _value_at(values: Any, flat: int) -> Any:
    if isinstance(values, list):
        return values[flat] if flat < len(values) else None
    if isinstance(values, dict):
        return values.get(str(flat), values.get(flat))
    return None


def _first_unit(payload: Dict[str, Any]) -> str:
    dimensions = payload.get("dimension") or {}
    for dimension in dimensions.values():
        if not isinstance(dimension, dict):
            continue
        category = dimension.get("category") or {}
        unit = category.get("unit")
        if isinstance(unit, dict):
            for entry in unit.values():
                if isinstance(entry, dict) and entry.get("base"):
                    return to_text(entry.get("base"))
    return ""


def _decode_px_json(
    payload: Dict[str, Any], meta: DatasetMeta, retrieved_at: str, source: str
) -> List[Observation]:
    """Parse the older px 'json' format: columns + keyed data rows."""

    columns = payload.get("columns") or []
    rows = payload.get("data") or []
    key_columns = [c for c in columns if str(c.get("type", "")).lower() == "d"]
    value_columns = [c for c in columns if str(c.get("type", "")).lower() != "d"]

    observations: List[Observation] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        keys = [to_text(k) for k in (row.get("key") or [])]
        cells = row.get("values") or []
        series_code = " | ".join(k for k in keys if k)
        series_name = " | ".join(
            to_text(col.get("text")) for col in key_columns[: len(keys)]
        )
        for position, cell in enumerate(cells):
            if position < len(value_columns):
                period = to_text(value_columns[position].get("code"))
            else:
                period = ""
            observations.append(
                Observation(
                    source=source,
                    dataset_id=meta.dataset_id,
                    dataset_name=meta.name,
                    series_code=series_code,
                    series_name=series_name or series_code,
                    period=period,
                    period_type=meta.period_type or infer_period_type(period),
                    unit=meta.unit,
                    value=to_float(cell),
                    retrieved_at=retrieved_at,
                )
            )
    return observations
