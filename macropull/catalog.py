"""Curated presets for the ``--core`` flag.

For the World Bank the indicator codes are stable, so they are listed
directly. For 1212.mn the table IDs change between releases (``DT_NSO_0300_001V1``
becomes ``...V2`` and so on), so the core set is defined as *search terms* that
are resolved against the live table listing at run time. That keeps the preset
working across NSO releases instead of silently pulling nothing when an ID is
retired.
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

# (indicator code, human label)
WORLD_BANK_CORE: Sequence[Tuple[str, str]] = (
    ("NY.GDP.MKTP.CD", "GDP (current US$)"),
    ("NY.GDP.MKTP.KD.ZG", "GDP growth (annual %)"),
    ("NY.GDP.PCAP.CD", "GDP per capita (current US$)"),
    ("NY.GDP.DEFL.KD.ZG", "Inflation, GDP deflator (annual %)"),
    ("FP.CPI.TOTL.ZG", "Inflation, consumer prices (annual %)"),
    ("SL.UEM.TOTL.ZS", "Unemployment, total (% of labour force)"),
    ("SP.POP.TOTL", "Population, total"),
    ("SP.POP.GROW", "Population growth (annual %)"),
    ("NE.EXP.GNFS.CD", "Exports of goods and services (current US$)"),
    ("NE.IMP.GNFS.CD", "Imports of goods and services (current US$)"),
    ("BN.CAB.XOKA.CD", "Current account balance (current US$)"),
    ("BX.KLT.DINV.CD.WD", "Foreign direct investment, net inflows (current US$)"),
    ("FI.RES.TOTL.CD", "Total reserves including gold (current US$)"),
    ("DT.DOD.DECT.CD", "External debt stocks, total (current US$)"),
    ("GC.DOD.TOTL.GD.ZS", "Central government debt, total (% of GDP)"),
    ("FR.INR.RINR", "Real interest rate (%)"),
    ("PA.NUS.FCRF", "Official exchange rate (MNT per US$, period average)"),
    ("NV.AGR.TOTL.ZS", "Agriculture, forestry and fishing, value added (% of GDP)"),
    ("NV.IND.TOTL.ZS", "Industry (including construction), value added (% of GDP)"),
    ("NV.SRV.TOTL.ZS", "Services, value added (% of GDP)"),
)

# label -> keywords matched (case-insensitively, all must appear) against the
# English table name published by the NSO.
NSO_CORE_KEYWORDS: Dict[str, List[str]] = {
    "Consumer price index": ["consumer price"],
    "Gross domestic product": ["gross domestic product"],
    "Population": ["population"],
    "Labour force and employment": ["employ"],
    "Unemployment": ["unemploy"],
    "External trade": ["trade"],
    "Monetary aggregates": ["money"],
    "Government budget": ["budget"],
    "Industrial production": ["industrial"],
    "Livestock": ["livestock"],
    "Average wages": ["wage"],
    "Household income and expenditure": ["household", "income"],
}


def resolve_nso_core(datasets: Sequence) -> List:
    """Pick the tables whose names match any core keyword group.

    ``datasets`` is a sequence of :class:`~macropull.normalize.DatasetMeta`.
    A dataset matches a group when every keyword in that group appears in its
    name (English or Mongolian) or its id.
    """

    selected = []
    seen = set()
    for dataset in datasets:
        haystack = " ".join(
            [dataset.dataset_id, dataset.name, dataset.name_alt]
        ).lower()
        for keywords in NSO_CORE_KEYWORDS.values():
            if all(keyword.lower() in haystack for keyword in keywords):
                if dataset.dataset_id not in seen:
                    seen.add(dataset.dataset_id)
                    selected.append(dataset)
                break
    return selected
