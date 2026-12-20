"""Command line entry point:  python -m pa.cli <command>"""
import argparse
import json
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
    rp = sub.add_parser("report", help="JSON summary of the database")
    rp.add_argument("--out")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = db.connect()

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
