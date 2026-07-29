# macroeconomic-indicator-puller

Download Mongolian macroeconomic indicators straight to disk — from the National
Statistics Office open data API at [1212.mn](https://www.1212.mn/), with the
World Bank as a second source.

Point it at the whole catalogue and it walks every table the NSO publishes and
writes one CSV per table plus a combined tidy file. No API key, no scraping —
these are public open-data endpoints.

## Install

```bash
git clone https://github.com/khantushig10/macroeconomic-indicator-puller.git
cd macroeconomic-indicator-puller
pip install -e .            # core: Python 3.9+, requests
pip install -e '.[excel]'   # optional: adds .xlsx output
```

## First run: check the endpoints

The NSO runs **PxWeb**, and its API base is:

```
https://data.1212.mn/api/v1/{lang}/NSO/{sector}/{subsector}/{table}.px
```

That base was read out of the 1212.mn portal's own client code. Confirm it is
still live before a big pull:

```bash
macropull probe --save probe.json
```

It tries each plausible base URL and endpoint, reports what came back, and
saves the raw responses. A healthy result looks like:

```
== nso1212 ==
  GET  database root (en)  OK      14 records  id, type, text
  GET  browse /            OK       9 records  id, type, text
  GET  table metadata      OK       2 records  code, text, values, valueTexts
  POST table data          OK       1 records  label, category

  what works:
    base_url               https://data.1212.mn/api/v1
    database_root          https://data.1212.mn/api/v1/en/NSO
    top_level_topics       14
    metadata_ok            True
    data_ok                True
```

If the base URL differs from the default, pass `--base-url` to any command —
no code change needed:

```bash
macropull list --base-url https://data.1212.mn/pxweb/api/v1
```

If the responses differ in shape, `probe.json` holds exactly what the server
sent, which is what the decoders in `macropull/sources/nso1212.py` are written
against.

## Quick start

```bash
# Headline indicators, both sources, into ./data
macropull pull --core --source nso1212 --source worldbank --excel

# Everything 1212.mn publishes (hundreds of tables — takes a while)
macropull pull --all --save-raw

# Just prices, from 2015 on
macropull pull --match "consumer price" --start 2015

# One sector (much faster than --all, which walks the whole tree)
macropull pull --sector "Economy, environment"

# One specific table, by its path in the database
macropull pull --table "Economy, environment/Consumer Price Index/DT_NSO_0600_010V1.px"
```

Table ids are paths, exactly as they appear in the portal URL. The trailing
`.px` is optional.

Browse before you download:

```bash
macropull sources                      # what sources exist
macropull sectors                      # the NSO topic tree
macropull list --match gdp             # find tables by name
macropull list --out catalogue.csv     # dump the whole catalogue
macropull info "Economy, environment/Consumer Price Index/DT_NSO_0600_010V1.px"
macropull pull --all --dry-run         # see what a run would fetch
```

## Which indicators does it pull?

**`--all`** pulls the entire 1212.mn catalogue. The table list is read from the
NSO API at run time, so this is not limited to a hardcoded set — whatever they
publish, you get.

**`--core`** pulls a curated headline set, defined in `macropull/catalog.py`.

For 1212.mn the core set is resolved by *keyword against the live catalogue*
rather than by fixed table IDs, because NSO table IDs change between releases
(`DT_NSO_0300_001V1` → `...V2`). It selects tables covering:

| | |
|---|---|
| Consumer price index | Government budget |
| Gross domestic product | Money supply |
| Population | Industrial production |
| Employment / labour force | Livestock |
| Unemployment | Average wages |
| External trade | Household income and expenditure |

For the World Bank the codes are stable, so these 20 are requested directly:

| Code | Indicator |
|---|---|
| `NY.GDP.MKTP.CD` | GDP (current US$) |
| `NY.GDP.MKTP.KD.ZG` | GDP growth (annual %) |
| `NY.GDP.PCAP.CD` | GDP per capita (current US$) |
| `NY.GDP.DEFL.KD.ZG` | Inflation, GDP deflator (annual %) |
| `FP.CPI.TOTL.ZG` | Inflation, consumer prices (annual %) |
| `SL.UEM.TOTL.ZS` | Unemployment (% of labour force) |
| `SP.POP.TOTL` | Population, total |
| `SP.POP.GROW` | Population growth (annual %) |
| `NE.EXP.GNFS.CD` | Exports of goods and services |
| `NE.IMP.GNFS.CD` | Imports of goods and services |
| `BN.CAB.XOKA.CD` | Current account balance |
| `BX.KLT.DINV.CD.WD` | FDI, net inflows |
| `FI.RES.TOTL.CD` | Total reserves including gold |
| `DT.DOD.DECT.CD` | External debt stocks |
| `GC.DOD.TOTL.GD.ZS` | Central government debt (% of GDP) |
| `FR.INR.RINR` | Real interest rate (%) |
| `PA.NUS.FCRF` | Exchange rate (MNT per US$) |
| `NV.AGR.TOTL.ZS` | Agriculture, value added (% of GDP) |
| `NV.IND.TOTL.ZS` | Industry, value added (% of GDP) |
| `NV.SRV.TOTL.ZS` | Services, value added (% of GDP) |

Add or edit entries in `macropull/catalog.py` to change the preset.

## Output

```
data/
├── nso1212/
│   ├── csv/Economy_environment_..._DT_NSO_0600_010V1.px.csv
│   └── raw/Economy_environment_..._DT_NSO_0600_010V1.px.json
├── worldbank/
│   └── csv/NY.GDP.MKTP.CD.csv
├── all_observations.csv              everything, one long table
├── macro.xlsx                        one sheet per table (--excel)
├── macro.sqlite                      queryable database (--sqlite)
└── manifest.json                     what ran, row counts, failures
```

Every CSV uses the same columns, so files stack without reshaping:

`source, dataset_id, dataset_name, series_code, series_name, series_name_alt,
period, period_type, unit, value, retrieved_at`

CSVs are written UTF-8 with BOM so Cyrillic series names open correctly in
Excel on Windows. Suppressed cells (`-`, `..`) become empty, never `0`.

`--excel` defaults to a wide layout (periods down, series across) which is what
you want for charting; `--excel-layout long` keeps the tidy shape.

## Useful flags

| Flag | Effect |
|---|---|
| `--start` / `--end` | limit periods, e.g. `--start 2010`, `--start 201001` |
| `--lang mn` | prefer Mongolian names (English kept in `series_name_alt`) |
| `--limit N` | cap how many tables are pulled |
| `--sqlite`, `--excel` | extra output formats |
| `--save-raw` | keep the original JSON next to the CSVs |
| `--skip-empty` | don't write CSVs for tables that returned nothing |
| `--fail-fast` | stop on the first error instead of continuing |
| `--sleep` | seconds between requests (default 0.3) |
| `--no-cache` | ignore the on-disk response cache |
| `-v` / `-vv` | info / debug logging |

Responses are cached in `.macropull-cache/`, so re-running a big pull that died
halfway doesn't re-download what already succeeded. Delete that directory to
force fresh data.

A failed table never kills the run — it's recorded in `manifest.json` under
`errors` and the pull continues. The exit code is non-zero if anything failed.

## Design notes

The NSO runs PxWeb. Browsing is a `GET` per tree level; data is a `POST`
carrying a query naming which values of each variable to return.

- **Cell limits.** PxWeb refuses queries above a cell cap. The client asks for
  everything first, and on refusal retries in progressively smaller chunks of
  the time variable (60 periods, then 12, then 1) until it fits.
- **Response formats.** `json-stat2` is requested first because it carries
  category labels, which become readable series names; the older px `json`
  format is the fallback.
- **Flat value arrays.** json-stat2 returns one flat `value` list indexed
  row-major across every dimension. The decoder walks it with computed strides,
  so multi-dimensional tables keep the right number against the right category
  combination.
- **Time detection.** The time variable comes from the `time` flag, falling
  back to the `role.time` hint, then to the shape of the values themselves.
- **Multi-dimension series** keep their identity: non-time dimension codes are
  joined into one `series_code` rather than collapsed.
- `--save-raw` keeps the untouched JSON, so nothing is lost if decoding gets
  something wrong.

## Development

```bash
pip install -e '.[dev]'
pytest
```

Tests run fully offline against recorded fixtures in `tests/fixtures/` —
including an alternate response shape, a server that rejects filtered request
bodies, and a mid-run table failure.

> **Note on verification:** this package was written in a sandbox with no
> outbound network access, so no code here has been run against the live
> 1212.mn API. The base URL and PxWeb request format were recovered from the
> portal's own client code rather than guessed, and the decoders follow the
> documented PxWeb/json-stat2 shapes — but the exact responses have not been
> observed.
>
> Run `macropull probe --save probe.json` first. It reports what the live API
> returns and keeps the raw payloads. `--base-url` fixes a moved endpoint
> without editing code.

## Licence

MIT
