from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from macropull.errors import HttpError  # noqa: E402

FIXTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load_fixture(name: str) -> Any:
    with open(os.path.join(FIXTURE_DIR, name), "r", encoding="utf-8") as fh:
        return json.load(fh)


class FakeClient:
    """Stands in for HttpClient, serving fixtures instead of making requests.

    ``routes`` maps a URL substring to either a payload or a callable taking
    the request params/body. A callable may raise HttpError to simulate a
    rejected request. Longer route keys are matched first, so a specific path
    wins over a prefix of itself.
    """

    def __init__(
        self,
        routes: Optional[Dict[str, Any]] = None,
        post_routes: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.routes = routes or {}
        self.post_routes = post_routes or {}
        self.get_calls: List[Any] = []
        self.post_calls: List[Any] = []
        self.stats = {"requests": 0, "cache_hits": 0}

    def _resolve(self, table: Dict[str, Any], url: str, payload: Any) -> Any:
        for fragment in sorted(table, key=len, reverse=True):
            if fragment in url:
                handler = table[fragment]
                if callable(handler):
                    return handler(payload)
                return handler
        raise HttpError("no fake route for {0}".format(url), status=404, url=url)

    def get_json(self, url: str, params: Any = None, use_cache: bool = True) -> Any:
        self.stats["requests"] += 1
        self.get_calls.append((url, params))
        return self._resolve(self.routes, url, params)

    def post_json(self, url: str, json_body: Any, use_cache: bool = True) -> Any:
        self.stats["requests"] += 1
        self.post_calls.append((url, json_body))
        return self._resolve(self.post_routes, url, json_body)

    def close(self) -> None:
        pass

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        pass


# URL fragments matching the confirmed PxWeb layout at
# https://data.1212.mn/api/v1/{lang}/NSO/{sector}/{subsector}/{table}.px
ROOT = "/en/NSO"
ECONOMY = "/en/NSO/Economy%2C%20environment"
CPI_LEVEL = ECONOMY + "/Consumer%20Price%20Index"
CPI_TABLE = CPI_LEVEL + "/DT_NSO_0600_010V1.px"

CPI_PATH = "Economy, environment/Consumer Price Index/DT_NSO_0600_010V1.px"


def px_routes() -> Dict[str, Any]:
    """GET routes covering a two-level tree with one table."""

    return {
        CPI_TABLE: load_fixture("px_meta_cpi.json"),
        CPI_LEVEL: load_fixture("px_level_cpi.json"),
        ECONOMY: load_fixture("px_level_economy.json"),
        ROOT: load_fixture("px_root.json"),
    }


@pytest.fixture
def nso_client() -> FakeClient:
    return FakeClient(
        routes=px_routes(),
        post_routes={CPI_TABLE: load_fixture("px_data_cpi.json")},
    )
