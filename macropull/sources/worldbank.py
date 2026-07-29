"""Adapter for the World Bank Indicators API.

Used as a second source so headline series (GDP, inflation, unemployment,
reserves, ...) can be cross-checked against an independent publisher, and so
the tool still returns something useful if 1212.mn is unreachable.

API shape: ``/v2/country/{iso3}/indicator/{code}?format=json`` returns a
two-element array — ``[paging_metadata, [observations]]``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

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

API_BASE = "https://api.worldbank.org/v2"
DEFAULT_COUNTRY = "MNG"  # Mongolia
PER_PAGE = 1000
MAX_PAGES = 50


class WorldBankSource(Source):
    name = "worldbank"
    description = "World Bank Indicators API (default country: Mongolia)"

    def __init__(
        self,
        client,
        lang: str = "en",
        base_url: str = API_BASE,
        country: str = DEFAULT_COUNTRY,
    ) -> None:
        super().__init__(client, lang=lang)
        self.base_url = base_url.rstrip("/")
        self.country = country

    def list_datasets(
        self, sector: Optional[str] = None, match: Optional[str] = None
    ) -> List[DatasetMeta]:
        """List the curated macro indicators.

        The World Bank publishes ~20k indicators; enumerating them all is not
        useful here, so this returns the curated set from
        :mod:`macropull.catalog`, filtered by ``match``.
        """

        from ..catalog import WORLD_BANK_CORE

        datasets = [
            DatasetMeta(
                source=self.name,
                dataset_id=code,
                name=label,
                period_type="annual",
            )
            for code, label in WORLD_BANK_CORE
        ]
        if match:
            datasets = [d for d in datasets if d.matches(match)]
        return datasets

    def fetch(
        self,
        dataset_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> FetchResult:
        url = "{0}/country/{1}/indicator/{2}".format(
            self.base_url, self.country, dataset_id
        )
        params: Dict[str, Any] = {"format": "json", "per_page": PER_PAGE}
        if start or end:
            params["date"] = "{0}:{1}".format(start or "1960", end or "2100")

        meta = DatasetMeta(
            source=self.name, dataset_id=dataset_id, period_type="annual"
        )
        result = FetchResult(dataset=meta)
        retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        page = 1
        while page <= MAX_PAGES:
            params["page"] = page
            try:
                payload = self.client.get_json(url, params=params)
            except HttpError as exc:
                if exc.status == 404:
                    raise DatasetNotFound(
                        self.name, "indicator {0} not found".format(dataset_id)
                    ) from exc
                raise

            header, records = _split_payload(payload, dataset_id, self.name)
            result.raw.append(payload)

            for record in records:
                observation = self._to_observation(record, meta, retrieved_at)
                if observation is not None:
                    result.observations.append(observation)

            total_pages = int(header.get("pages") or 1)
            if page >= total_pages:
                break
            page += 1

        if result.observations:
            meta.name = meta.name or result.observations[0].dataset_name
            meta.unit = meta.unit or result.observations[0].unit
            periods = sorted(obs.period for obs in result.observations)
            meta.start_period, meta.end_period = periods[0], periods[-1]
        return result

    def _to_observation(
        self, record: Dict[str, Any], meta: DatasetMeta, retrieved_at: str
    ) -> Optional[Observation]:
        if not isinstance(record, dict):
            return None
        low = lower_keyed(record)
        period = to_text(low.get("date"))
        if not period:
            return None

        indicator = low.get("indicator") or {}
        country = low.get("country") or {}
        indicator_name = (
            to_text(indicator.get("value")) if isinstance(indicator, dict) else ""
        )
        country_name = (
            to_text(country.get("value")) if isinstance(country, dict) else ""
        )
        country_code = to_text(low.get("countryiso3code")) or self.country

        if indicator_name and not meta.name:
            meta.name = indicator_name

        return Observation(
            source=self.name,
            dataset_id=meta.dataset_id,
            dataset_name=indicator_name or meta.dataset_id,
            series_code=country_code,
            series_name=country_name or country_code,
            period=period,
            period_type=infer_period_type(period) or "annual",
            unit=to_text(low.get("unit")),
            value=to_float(low.get("value")),
            retrieved_at=retrieved_at,
        )


def _split_payload(payload: Any, dataset_id: str, source: str) -> "tuple":
    """Unpack the ``[metadata, records]`` envelope, with useful errors."""

    if not isinstance(payload, list) or not payload:
        raise ResponseShapeError(
            source, "unexpected payload for {0}".format(dataset_id)
        )

    header = payload[0] if isinstance(payload[0], dict) else {}
    # The API reports problems in-band, e.g. an unknown indicator code.
    if "message" in header:
        messages = header.get("message") or []
        detail = ""
        if isinstance(messages, list) and messages and isinstance(messages[0], dict):
            detail = to_text(messages[0].get("value"))
        raise DatasetNotFound(
            source, "{0}: {1}".format(dataset_id, detail or "rejected by API")
        )

    records = payload[1] if len(payload) > 1 else []
    if records is None:
        records = []
    if not isinstance(records, list):
        raise ResponseShapeError(
            source, "record block for {0} was not a list".format(dataset_id)
        )
    return header, records
