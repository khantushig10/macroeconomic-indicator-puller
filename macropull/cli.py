"""Command line interface."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .catalog import resolve_nso_core
from .errors import MacroPullError
from .http import HttpClient, HttpConfig
from .normalize import DatasetMeta, Observation, sort_key
from .sources import SOURCES
from .sources.base import Source
from .writers import (
    Manifest,
    ensure_dir,
    observations_to_sheet,
    pivot_wide,
    safe_filename,
    write_json,
    write_observations_csv,
    write_observations_sqlite,
    write_rows_csv,
    write_xlsx,
)

log = logging.getLogger("macropull")

DATASET_LIST_FIELDS = (
    "source",
    "dataset_id",
    "name",
    "name_alt",
    "sector_id",
    "unit",
    "period_type",
    "start_period",
    "end_period",
)


def build_client(args: argparse.Namespace) -> HttpClient:
    cache_dir = None if args.no_cache else args.cache_dir
    return HttpClient(
        HttpConfig(
            timeout=args.timeout,
            retries=args.retries,
            min_interval=args.sleep,
            cache_dir=cache_dir,
        )
    )


def build_source(name: str, client: HttpClient, args: argparse.Namespace) -> Source:
    if name not in SOURCES:
        raise MacroPullError(
            "unknown source '{0}'. Available: {1}".format(
                name, ", ".join(sorted(SOURCES))
            )
        )
    kwargs: Dict[str, Any] = {"lang": args.lang}
    base_url = getattr(args, "base_url", None)
    if base_url:
        kwargs["base_url"] = base_url
    if name == "worldbank" and getattr(args, "country", None):
        kwargs["country"] = args.country
    return SOURCES[name](client, **kwargs)


# ------------------------------------------------------------------ commands


def cmd_sources(args: argparse.Namespace) -> int:
    for name in sorted(SOURCES):
        print("{0:<12} {1}".format(name, SOURCES[name].description))
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Find out what the live endpoints actually return."""

    from .probe import format_report, probe_nso, probe_worldbank

    reports = []
    with build_client(args) as client:
        if args.source in ("nso1212", "all"):
            bases = [args.base_url] if args.base_url else None
            reports.append(probe_nso(client, bases=bases, table_id=args.table))
        if args.source in ("worldbank", "all"):
            reports.append(probe_worldbank(client, country=args.country))

    for report in reports:
        print(format_report(report))

    if args.save:
        write_json(args.save, reports)
        print("\nraw responses saved to {0}".format(args.save))

    reachable = any(
        entry["ok"] for report in reports for entry in report["attempts"]
    )
    if not reachable:
        print(
            "\nNothing responded. Check that this machine can reach the internet:"
            "\n  curl -sS -o /dev/null -w '%{http_code}\\n' https://opendata.1212.mn/api/Itms?type=json",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_sectors(args: argparse.Namespace) -> int:
    with build_client(args) as client:
        source = build_source(args.source, client, args)
        sectors = source.sectors()
    if not sectors:
        print("source '{0}' does not publish a sector tree".format(args.source))
        return 0
    for sector in sectors:
        label = sector.get("name_en") or sector.get("name") or ""
        print("{0:<14} {1}".format(sector.get("sector_id", ""), label))
    print("\n{0} sectors".format(len(sectors)))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with build_client(args) as client:
        source = build_source(args.source, client, args)
        datasets = source.list_datasets(sector=args.sector, match=args.match)

    if args.out:
        write_rows_csv(
            args.out, [d.as_row() for d in datasets], DATASET_LIST_FIELDS
        )
        print("wrote {0} tables to {1}".format(len(datasets), args.out))
        return 0

    for dataset in datasets[: args.limit] if args.limit else datasets:
        period = ""
        if dataset.start_period or dataset.end_period:
            period = " [{0}-{1}]".format(dataset.start_period, dataset.end_period)
        print("{0:<28} {1}{2}".format(dataset.dataset_id, dataset.name, period))
    shown = min(len(datasets), args.limit) if args.limit else len(datasets)
    if shown < len(datasets):
        print("\n... {0} of {1} tables shown".format(shown, len(datasets)))
    else:
        print("\n{0} tables".format(len(datasets)))
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    with build_client(args) as client:
        source = build_source(args.source, client, args)
        if not hasattr(source, "info"):
            print("source '{0}' has no table metadata endpoint".format(args.source))
            return 1
        info = source.info(args.table)

    print("id:    {0}".format(info.table_id))
    print("title: {0}".format(info.title))

    time_variable = info.time_variable
    if time_variable is not None and time_variable.values:
        print(
            "time:  {0} - {1} periods, {2} .. {3}".format(
                time_variable.code,
                len(time_variable.values),
                time_variable.values[0],
                time_variable.values[-1],
            )
        )

    cells = 1
    for variable in info.variables:
        cells *= max(1, len(variable.values))
        marker = " (time)" if variable.is_time else ""
        preview = ", ".join(variable.value_labels[:4])
        if len(variable.value_labels) > 4:
            preview += ", ..."
        print(
            "  {0:<16} {1:>5} values{2}  {3}".format(
                variable.code, len(variable.values), marker, preview
            )
        )
    print("cells: {0}".format(cells))
    return 0


def _select_datasets(
    source: Source, args: argparse.Namespace
) -> List[DatasetMeta]:
    if args.table:
        return [
            DatasetMeta(source=source.name, dataset_id=table_id)
            for table_id in args.table
        ]

    datasets = source.list_datasets(sector=args.sector, match=args.match)
    if args.core:
        if source.name == "nso1212":
            datasets = resolve_nso_core(datasets)
        # For curated sources list_datasets is already the core set.
    elif not (args.all or args.sector or args.match):
        raise MacroPullError(
            "nothing selected: pass --all, --core, --table ID, --sector ID, or --match TEXT"
        )
    if args.limit:
        datasets = datasets[: args.limit]
    return datasets


def cmd_pull(args: argparse.Namespace) -> int:
    started = datetime.now(timezone.utc)
    manifest = Manifest(started.isoformat(timespec="seconds"))
    out_root = ensure_dir(args.out)

    all_observations: List[Observation] = []
    sheets: "Dict[str, List[Sequence[Any]]]" = {}
    exit_code = 0

    with build_client(args) as client:
        for source_name in args.source:
            source = build_source(source_name, client, args)
            try:
                datasets = _select_datasets(source, args)
            except MacroPullError as exc:
                print("error: {0}".format(exc), file=sys.stderr)
                return 2

            source_dir = ensure_dir(os.path.join(out_root, source_name))
            csv_dir = ensure_dir(os.path.join(source_dir, "csv"))
            raw_dir = (
                ensure_dir(os.path.join(source_dir, "raw")) if args.save_raw else None
            )

            print(
                "{0}: {1} dataset(s) to pull".format(source_name, len(datasets)),
                file=sys.stderr,
            )
            if args.dry_run:
                for dataset in datasets:
                    print("  would pull {0}  {1}".format(dataset.dataset_id, dataset.name))
                continue

            for index, dataset in enumerate(datasets, start=1):
                label = "[{0}/{1}] {2}".format(index, len(datasets), dataset.dataset_id)
                try:
                    result = source.fetch(
                        dataset.dataset_id, start=args.start, end=args.end
                    )
                except MacroPullError as exc:
                    exit_code = 1
                    manifest.record_error(source_name, dataset.dataset_id, str(exc))
                    print("{0} FAILED: {1}".format(label, exc), file=sys.stderr)
                    if args.fail_fast:
                        raise
                    continue
                except Exception as exc:  # keep a long pull alive
                    exit_code = 1
                    manifest.record_error(
                        source_name, dataset.dataset_id, repr(exc)
                    )
                    log.exception("unexpected error on %s", dataset.dataset_id)
                    print("{0} FAILED: {1!r}".format(label, exc), file=sys.stderr)
                    if args.fail_fast:
                        raise
                    continue

                for warning in result.warnings:
                    log.warning("%s: %s", dataset.dataset_id, warning)

                observations = sorted(result.observations, key=sort_key)
                stem = safe_filename(dataset.dataset_id)
                written: List[str] = []

                if observations or not args.skip_empty:
                    csv_path = os.path.join(csv_dir, "{0}.csv".format(stem))
                    write_observations_csv(csv_path, observations)
                    written.append(csv_path)

                if raw_dir and result.raw:
                    raw_path = os.path.join(raw_dir, "{0}.json".format(stem))
                    write_json(raw_path, result.raw)
                    written.append(raw_path)

                if observations:
                    all_observations.extend(observations)
                    if args.excel:
                        sheet_rows = (
                            pivot_wide(observations)
                            if args.excel_layout == "wide"
                            else observations_to_sheet(observations)
                        )
                        sheets[stem] = sheet_rows

                manifest.record_success(
                    source_name,
                    dataset.dataset_id,
                    result.dataset.name or dataset.name,
                    len(observations),
                    written,
                )
                print(
                    "{0} {1} rows  {2}".format(
                        label, len(observations), result.dataset.name or dataset.name
                    ),
                    file=sys.stderr,
                )

        manifest.stats = dict(client.stats)

    if args.dry_run:
        return 0

    if all_observations:
        combined = os.path.join(out_root, "all_observations.csv")
        write_observations_csv(combined, all_observations)
        print("combined CSV: {0}".format(combined))

        if args.sqlite:
            db_path = os.path.join(out_root, "macro.sqlite")
            write_observations_sqlite(db_path, all_observations)
            print("sqlite:       {0}".format(db_path))

        if args.excel and sheets:
            xlsx_path = os.path.join(out_root, "macro.xlsx")
            try:
                write_xlsx(xlsx_path, sheets)
                print("excel:        {0}".format(xlsx_path))
            except RuntimeError as exc:
                exit_code = 1
                print("excel export skipped: {0}".format(exc), file=sys.stderr)
    else:
        print("no observations were downloaded", file=sys.stderr)

    manifest.finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest_path = manifest.write(os.path.join(out_root, "manifest.json"))
    summary = manifest.as_dict()
    print(
        "done: {0} rows from {1} dataset(s), {2} failed. manifest: {3}".format(
            summary["total_rows"],
            summary["datasets_ok"],
            summary["datasets_failed"],
            manifest_path,
        )
    )
    return exit_code


# ------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="macropull",
        description="Download macroeconomic indicators from 1212.mn and other open data APIs.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "-v", "--verbose", action="count", default=0, help="-v for info, -vv for debug"
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--lang", default="en", choices=["en", "mn"],
                        help="preferred language for names (default: en)")
    common.add_argument("--timeout", type=float, default=60.0)
    common.add_argument("--retries", type=int, default=4)
    common.add_argument("--sleep", type=float, default=0.3,
                        help="minimum seconds between requests (default: 0.3)")
    common.add_argument("--cache-dir", default=".macropull-cache",
                        help="on-disk response cache (default: .macropull-cache)")
    common.add_argument("--no-cache", action="store_true",
                        help="ignore and do not write the response cache")
    common.add_argument("--base-url",
                        help="override the source API base URL")

    sub = parser.add_subparsers(dest="command", required=True)

    p_sources = sub.add_parser("sources", help="list available data sources")
    p_sources.set_defaults(func=cmd_sources)

    p_probe = sub.add_parser(
        "probe", parents=[common],
        help="check which live endpoints work and what they return")
    p_probe.add_argument("--source", default="nso1212",
                         choices=["nso1212", "worldbank", "all"])
    p_probe.add_argument("--table", help="table id to test /Info and /Data with")
    p_probe.add_argument("--country", default="MNG")
    p_probe.add_argument("--save", help="write the raw responses to this JSON file")
    p_probe.set_defaults(func=cmd_probe)

    p_sectors = sub.add_parser("sectors", parents=[common],
                               help="list the topic tree of a source")
    p_sectors.add_argument("--source", default="nso1212")
    p_sectors.set_defaults(func=cmd_sectors)

    p_list = sub.add_parser("list", parents=[common],
                            help="list the tables/indicators a source publishes")
    p_list.add_argument("--source", default="nso1212")
    p_list.add_argument("--sector", help="restrict to a sector id")
    p_list.add_argument("--match", help="case-insensitive substring of id or name")
    p_list.add_argument("--limit", type=int, default=0, help="0 means no limit")
    p_list.add_argument("--out", help="write the catalogue to this CSV instead of stdout")
    p_list.set_defaults(func=cmd_list)

    p_info = sub.add_parser("info", parents=[common],
                            help="show one table's dimensions and period coverage")
    p_info.add_argument("table")
    p_info.add_argument("--source", default="nso1212")
    p_info.set_defaults(func=cmd_info)

    p_pull = sub.add_parser("pull", parents=[common], help="download data")
    p_pull.add_argument("--source", action="append", default=None,
                        help="repeatable; default: nso1212")
    p_pull.add_argument("--table", action="append", default=None,
                        help="repeatable; specific table/indicator id")
    p_pull.add_argument("--sector", help="pull every table in a sector")
    p_pull.add_argument("--match", help="pull every table matching this text")
    p_pull.add_argument("--all", action="store_true", help="pull every table")
    p_pull.add_argument("--core", action="store_true",
                        help="pull the curated headline indicators")
    p_pull.add_argument("--start", help="earliest period, e.g. 2010 or 201001")
    p_pull.add_argument("--end", help="latest period")
    p_pull.add_argument("--out", default="data", help="output directory (default: data)")
    p_pull.add_argument("--limit", type=int, default=0, help="cap datasets pulled")
    p_pull.add_argument("--country", default="MNG",
                        help="ISO3 country for the worldbank source (default: MNG)")
    p_pull.add_argument("--excel", action="store_true",
                        help="also write macro.xlsx (needs the 'excel' extra)")
    p_pull.add_argument("--excel-layout", choices=["wide", "long"], default="wide",
                        help="sheet layout for --excel (default: wide)")
    p_pull.add_argument("--sqlite", action="store_true", help="also write macro.sqlite")
    p_pull.add_argument("--save-raw", action="store_true",
                        help="keep the untouched JSON responses alongside the CSVs")
    p_pull.add_argument("--skip-empty", action="store_true",
                        help="do not write a CSV for datasets that returned no rows")
    p_pull.add_argument("--fail-fast", action="store_true",
                        help="stop at the first failure instead of continuing")
    p_pull.add_argument("--dry-run", action="store_true",
                        help="show what would be pulled without downloading")
    p_pull.set_defaults(func=cmd_pull)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    level = logging.WARNING
    if args.verbose == 1:
        level = logging.INFO
    elif args.verbose >= 2:
        level = logging.DEBUG
    logging.basicConfig(
        level=level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr
    )

    if getattr(args, "command", None) == "pull":
        if not args.source:
            args.source = ["nso1212"]

    try:
        return args.func(args)
    except MacroPullError as exc:
        print("error: {0}".format(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
