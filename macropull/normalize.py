"""Turn source-specific JSON into one tidy observation schema.

Statistical APIs rename fields between versions and are inconsistent about
casing, so nothing here indexes a payload by a single hard-coded key. Records
are located by shape (the longest list-of-dicts, preferring well-known key
names) and fields are read through alias lists. When a lookup fails the row is
dropped rather than guessed at, and the caller keeps the untouched payload.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

OBSERVATION_FIELDS: Sequence[str] = (
    "source",
    "dataset_id",
    "dataset_name",
    "series_code",
    "series_name",
    "series_name_alt",
    "period",
    "period_type",
    "unit",
    "value",
    "retrieved_at",
)


@dataclass
class Observation:
    """One number, at one point in time, for one series."""

    source: str
    dataset_id: str
    period: str
    value: Optional[float]
    dataset_name: str = ""
    series_code: str = ""
    series_name: str = ""
    series_name_alt: str = ""
    period_type: str = ""
    unit: str = ""
    retrieved_at: str = ""

    def as_row(self) -> Dict[str, Any]:
        data = asdict(self)
        return {key: data.get(key, "") for key in OBSERVATION_FIELDS}


@dataclass
class DatasetMeta:
    """Enough about a table/indicator to list it and decide whether to pull it."""

    source: str
    dataset_id: str
    name: str = ""
    name_alt: str = ""
    sector_id: str = ""
    unit: str = ""
    period_type: str = ""
    start_period: str = ""
    end_period: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_row(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "dataset_id": self.dataset_id,
            "name": self.name,
            "name_alt": self.name_alt,
            "sector_id": self.sector_id,
            "unit": self.unit,
            "period_type": self.period_type,
            "start_period": self.start_period,
            "end_period": self.end_period,
        }

    def matches(self, needle: str) -> bool:
        needle = needle.strip().lower()
        if not needle:
            return True
        haystack = " ".join(
            [self.dataset_id, self.name, self.name_alt, self.sector_id]
        ).lower()
        return needle in haystack


def find_record_list(
    payload: Any, preferred_keys: Iterable[str] = ()
) -> List[Dict[str, Any]]:
    """Locate the list of record dicts inside an arbitrary JSON payload.

    A list found under one of ``preferred_keys`` wins; otherwise the longest
    list of dicts anywhere in the tree is used. Returns ``[]`` when the payload
    holds no record-shaped list at all.
    """

    wanted = {key.lower() for key in preferred_keys}
    best_preferred: Optional[List[Dict[str, Any]]] = None
    best_any: Optional[List[Dict[str, Any]]] = None

    def walk(node: Any, key: Optional[str]) -> None:
        nonlocal best_preferred, best_any
        if isinstance(node, list):
            if node and all(isinstance(item, dict) for item in node):
                if key is not None and key.lower() in wanted:
                    if best_preferred is None or len(node) > len(best_preferred):
                        best_preferred = node
                if best_any is None or len(node) > len(best_any):
                    best_any = node
            for item in node:
                if isinstance(item, (dict, list)):
                    walk(item, key)
        elif isinstance(node, dict):
            for child_key, value in node.items():
                walk(value, child_key)

    walk(payload, None)
    if best_preferred is not None:
        return best_preferred
    return best_any or []


def lower_keyed(row: Dict[str, Any]) -> Dict[str, Any]:
    """Copy a record with keys lower-cased, so alias lookup is case-blind."""

    return {str(key).lower(): value for key, value in row.items()}


def pick(row: Dict[str, Any], aliases: Iterable[str], default: Any = "") -> Any:
    """First non-empty value among ``aliases``, matched case-insensitively."""

    low = row if all(str(k).islower() for k in row) else lower_keyed(row)
    for alias in aliases:
        value = low.get(alias.lower())
        if value is not None and value != "":
            return value
    return default


def to_float(value: Any) -> Optional[float]:
    """Parse a statistical-API number. Returns ``None`` for suppressed cells."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    # Common "no data" markers across statistical publications.
    if text in {"-", "..", "...", ".", "n/a", "N/A", "NA", "null", "None", "*"}:
        return None
    text = text.replace(",", "").replace(" ", "").replace(" ", "")
    if text.endswith("%"):
        text = text[:-1]
    # Parenthesised negatives, e.g. "(1234.5)".
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return float(text)
    except ValueError:
        return None


def to_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def infer_period_type(period: str) -> str:
    """Classify a period label as annual, quarterly, monthly, or unknown."""

    text = to_text(period)
    if not text:
        return ""
    digits = text.replace("-", "").replace("/", "").replace(".", "")
    upper = text.upper()
    if "Q" in upper and len(digits.replace("Q", "")) >= 4:
        return "quarterly"
    if digits.isdigit():
        if len(digits) == 4:
            return "annual"
        if len(digits) == 6:
            return "monthly"
        if len(digits) == 8:
            return "daily"
    return "unknown"


def sort_key(observation: Observation) -> Any:
    """Stable ordering for output files: dataset, then series, then period."""

    return (
        observation.dataset_id,
        observation.series_code,
        observation.period,
    )
