"""Data source adapters."""

from __future__ import annotations

from typing import Dict, Type

from .base import Source
from .nso1212 import Nso1212Source
from .worldbank import WorldBankSource

SOURCES: "Dict[str, Type[Source]]" = {
    Nso1212Source.name: Nso1212Source,
    WorldBankSource.name: WorldBankSource,
}

__all__ = ["Source", "Nso1212Source", "WorldBankSource", "SOURCES"]
