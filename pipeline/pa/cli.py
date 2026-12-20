"""Command line entry point:  python -m pa.cli <command>"""
import argparse
import json
from pathlib import Path
import logging
from datetime import datetime, timezone

from . import db
from .ingest import SOURCES, backfill, incremental, run_window


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def main(argv=None):
    p = argparse.ArgumentParser(prog="pa")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    w = sub.add_parser("ingest", help="one window")
    w.add_argument("source", choices=SOURCES)
    w.add_argument("--from", dest="date_from", required=True)
    w.add_argument("--to", dest="date_to", required=True)
    w.add_argument("--max-pages", type=int)
    b = sub.add_parser("backfill")
    b.add_argument("source", choices=SOURCES)
    b.add_argument("--from", dest="date_from", required=True)
    b.add_argument("--to", dest="date_to", required=True)
    i = sub.add_parser("update", help="incremental since last successful run (scheduler)")
    i.add_argument("sources", nargs="*", default=list(SOURCES))
    li = sub.add_parser("load-issuers")
    li.add_argument("path")
    li.add_argument("--exchange", default="LSE")
    li.add_argument("--source-url")
    sub.add_parser("refresh-issuers", help="download the latest LSE instrument list and load it")
    ow = sub.add_parser("ownership", help="walk Companies House PSC chains for suppliers")
    ow.add_argument("--max-minutes", type=float)
    sub.add_parser("match")
    sub.add_parser("renormalise", help="rebuild normalised tables from stored raw documents")
    sub.add_parser("stats")
    hf = sub.add_parser("history-fetch", help="download one year of a source to monthly gzip files")
    hf.add_argument("source", choices=SOURCES)
    hf.add_argument("year", type=int)
    hf.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "data" / "history"))
    hl = sub.add_parser("history-load", help="ingest downloaded history files")
    hl.add_argument("paths", nargs="+")
    hl.add_argument("--awards-only", action="store_true")
    sub.add_parser("events", help="rebuild one-row-per-award events and their dated milestones")
    un = sub.add_parser("universe", help="load the LSE monthly issuer archives (point-in-time, delisted included)")
    un.add_argument("--from-year", type=int, default=2016)
    rp = sub.add_parser("report", help="JSON summary of the database")
    rp.add_argument("--out")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = None if a.cmd == "history-fetch" else db.connect()

    if a.cmd == "migrate":
        out = db.migrate(conn)
    elif a.cmd == "ingest":
        out = run_window(conn, SOURCES[a.source](), _dt(a.date_from), _dt(a.date_to), a.max_pages)
    elif a.cmd == "backfill":
        out = backfill(conn, a.source, _dt(a.date_from), _dt(a.date_to))
    elif a.cmd == "update":
        out = [incremental(conn, s) for s in a.sources]
    elif a.cmd == "load-issuers":
        from .issuers import load_issuers
        from .issuers import LSE_EQUITY_SHEETS
        out = load_issuers(conn, a.path, a.exchange, "lse_instrument_list", a.source_url,
                           sheets=LSE_EQUITY_SHEETS if a.exchange == "LSE" else None)
    elif a.cmd == "refresh-issuers":
        from pathlib import Path
        from .issuers import LSE_EQUITY_SHEETS, fetch_lse_instrument_list, load_issuers
        path, url = fetch_lse_instrument_list(Path(__file__).resolve().parents[2] / "data" / "reference")
        out = load_issuers(conn, path, "LSE", "lse_instrument_list", url, sheets=LSE_EQUITY_SHEETS)
        out["file"] = path.name
    elif a.cmd == "ownership":
        from .companies_house import CompaniesHouse, refresh_share_bands, resolve_ownership
        api = CompaniesHouse()
        out = {"share_bands": refresh_share_bands(conn, api, max_minutes=20),
               "chains": resolve_ownership(conn, api, max_minutes=a.max_minutes)}
    elif a.cmd == "renormalise":
        from .store import refresh_org_names_and_merge, renormalise_all
        out = {"organisations": refresh_org_names_and_merge(conn), "releases": renormalise_all(conn)}
    elif a.cmd == "match":
        from .matching.engine import run_matching
        out = run_matching(conn)
    elif a.cmd == "stats":
        q = {t: f"select count(*) as n from {t}" for t in
             ["source_documents", "notices", "awards", "organisations", "listed_issuers", "corporate_links", "entity_matches"]}
        out = {t: conn.execute(s).fetchone()["n"] for t, s in q.items()}
        out["notices_by_stage"] = {r["stage"]: r["n"] for r in conn.execute("select stage, count(*) n from notices group by 1")}
        out["matches_by_status"] = {r["status"]: r["n"] for r in conn.execute("select status, count(*) n from entity_matches group by 1")}
    elif a.cmd == "history-fetch":
        from .history import fetch_year
        out = fetch_year(SOURCES[a.source](), a.year, Path(a.out))
    elif a.cmd == "history-load":
        from .history import load_files
        out = load_files(conn, [Path(x) for x in a.paths], awards_only=a.awards_only)
    elif a.cmd == "events":
        from .events import build_events
        out = build_events(conn)
    elif a.cmd == "universe":
        from .universe import load_archives
        months = load_archives(conn, a.from_year)
        out = {"months": len(months), "first": min(months, default=None), "last": max(months, default=None),
               "companies_per_month": months}
    elif a.cmd == "report":
        from .report import build
        out = build(conn)
        if a.out:
            from pathlib import Path
            Path(a.out).write_text(json.dumps(out, indent=2, default=str))
            out = {"written": a.out}
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
