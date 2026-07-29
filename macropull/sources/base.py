"""Interface every data source implements."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..http import HttpClient
from ..normalize import DatasetMeta, Observation


@dataclass
class FetchResult:
    """Normalised observations plus the untouched payloads they came from."""

    dataset: DatasetMeta
    observations: List[Observation] = field(default_factory=list)
    raw: List[Any] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


class Source:
    """Base class for a statistical data source.

    Subclasses set :attr:`name` and implement :meth:`list_datasets` and
    :meth:`fetch`.
    """

    name = "base"
    description = ""

    def __init__(self, client: HttpClient, lang: str = "en") -> None:
        self.client = client
        self.lang = lang

    def list_datasets(
        self, sector: Optional[str] = None, match: Optional[str] = None
    ) -> List[DatasetMeta]:
        raise NotImplementedError

    def fetch(
        self,
        dataset_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> FetchResult:
        raise NotImplementedError

    def sectors(self) -> List[Dict[str, Any]]:
        """Optional: a browsable topic tree. Sources without one return []."""

        return []
