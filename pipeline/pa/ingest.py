"""Run an ingestion window for a source, page by page, committing after each page."""
import logging
from datetime import datetime, timedelta, timezone

from .sources.contracts_finder import ContractsFinder
from .sources.fts import FindATender
from .store import ingest_release

log = logging.getLogger(__name__)

SOURCES = {"fts": FindATender, "cf": ContractsFinder}


def run_window(conn, source, date_from: datetime, date_to: datetime, max_pages: int | None = None) -> dict:
    run_id = conn.execute(
        "insert into ingestion_runs (source, window_from, window_to) values (%s,%s,%s) returning id",
        (source.name, date_from, date_to)).fetchone()["id"]
    conn.commit()
    stats = {"run_id": run_id, "pages": 0, "seen": 0, "new": 0}
    status, err, cursor = "succeeded", None, None
    try:
        for page in source.pages(date_from, date_to):
            with conn.transaction():
                for fr in page.releases:
                    stats["seen"] += 1
                    if ingest_release(conn, fr, run_id):
                        stats["new"] += 1
                stats["pages"] += 1
                cursor = page.next_url
                conn.execute(
                    "update ingestion_runs set pages_fetched=%s, releases_seen=%s, releases_new=%s, next_cursor=%s where id=%s",
                    (stats["pages"], stats["seen"], stats["new"], cursor, run_id))
            conn.commit()
            log.info("%s page %d: %d releases (%d new)", source.name, stats["pages"], len(page.releases), stats["new"])
            if max_pages and stats["pages"] >= max_pages:
                status = "partial" if cursor else "succeeded"
                break
    except Exception as e:  # record failure, keep what was committed
        conn.rollback()
        status, err = "failed", f"{type(e).__name__}: {e}"
        log.exception("ingestion failed")
    conn.execute("update ingestion_runs set finished_at=now(), status=%s, error=%s where id=%s", (status, err, run_id))
    conn.commit()
    stats["status"] = status
    stats["error"] = err
    return stats


def incremental(conn, source_name: str, overlap_hours: int = 6, default_days: int = 1) -> dict:
    """From the end of the last successful window (minus an overlap) to now. Used by the scheduler."""
    row = conn.execute("select max(window_to) as t from ingestion_runs where source=%s and status='succeeded'",
                       (source_name,)).fetchone()
    now = datetime.now(timezone.utc)
    start = (row["t"] - timedelta(hours=overlap_hours)) if row and row["t"] else now - timedelta(days=default_days)
    return run_window(conn, SOURCES[source_name](), start, now)


def backfill(conn, source_name: str, date_from: datetime, date_to: datetime, step_days: int = 1) -> list[dict]:
    """Historical load in day-sized windows so a failure only costs one window."""
    out, cur = [], date_from
    while cur < date_to:
        nxt = min(cur + timedelta(days=step_days), date_to)
        done = conn.execute(
            "select 1 from ingestion_runs where source=%s and status='succeeded' and window_from<=%s and window_to>=%s",
            (source_name, cur, nxt)).fetchone()
        if not done:
            out.append(run_window(conn, SOURCES[source_name](), cur, nxt))
        cur = nxt
    return out
