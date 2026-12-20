"""Historical procurement backfill to compressed monthly files, then into a database.

Why files first: ten years of raw notices exceed the Supabase free tier, and loading from US-hosted
GitHub runners to a London database is slow. Each month becomes one gzip JSON-lines file holding every
release exactly as the API returned it, plus retrieval metadata; a manifest records counts and SHA-256 so
the files can be verified later. The files are published as assets of a GitHub release ("history-data").

Notes on the sources (checked 20 Dec 2026):
- Contracts Finder: OCDS search by publication date works back to 2015, but returns only the CURRENT
  version of each notice, and release.date can be years after first publication (e.g. a 2016 award notice
  with release date 2018). award.datePublished is kept for sensitivity tests (see pa.events).
- Find a Tender: starts January 2021; queried by update time, so every published version is captured.
"""
import gzip
import hashlib
import json
import logging
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .sources.base import FetchedRelease
from .store import _sanitise

log = logging.getLogger(__name__)
FIRST_YEAR = {"cf": 2016, "fts": 2021}


def month_path(out_dir: Path, source: str, year: int, month: int) -> Path:
    return out_dir / source / f"{source}-{year}-{month:02d}.jsonl.gz"


def fetch_month(src, year: int, month: int, out_dir: Path) -> dict:
    path = month_path(out_dir, src.name, year, month)
    manifest = path.with_suffix(".manifest.json")
    if manifest.exists():
        return json.loads(manifest.read_text())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    n, days = 0, monthrange(year, month)[1]
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for d in range(1, days + 1):
            start = datetime(year, month, d)
            for page in src.pages(start, start + timedelta(days=1)):
                now = datetime.now(timezone.utc).isoformat()
                for r in page.releases:
                    rel, _ = _sanitise(r.release)
                    f.write(json.dumps({"source": r.source, "source_url": r.source_url, "human_url": r.human_url,
                                        "retrieved_at": now, "release": rel}, separators=(",", ":")) + "\n")
                    n += 1
    tmp.rename(path)
    m = {"file": path.name, "source": src.name, "year": year, "month": month, "releases": n,
         "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size,
         "finished_at": datetime.now(timezone.utc).isoformat()}
    manifest.write_text(json.dumps(m, indent=1))
    log.info("%s %d-%02d: %d releases", src.name, year, month, n)
    return m


def fetch_year(src, year: int, out_dir: Path, months=range(1, 13)) -> list[dict]:
    today = datetime.now(timezone.utc)
    out = []
    for m in months:
        if (year, m) > (today.year, today.month):
            break
        out.append(fetch_month(src, year, m, out_dir))
    return out


def read_file(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            yield FetchedRelease(o["source"], o["release"], o["source_url"], o.get("human_url"))


def load_files(conn, paths: list[Path], awards_only: bool = False, batch: int = 200) -> dict:
    """Ingest file contents through the normal pipeline (pa_ingest_page). awards_only keeps releases with an
    award or contract tag, plus tenders for processes that have them (smaller database, same events)."""
    from .store import ingest_page
    stats = {"files": 0, "releases": 0, "new": 0}
    for p in sorted(paths):
        buf = []
        for fr in read_file(p):
            tags = set(fr.release.get("tag") or [])
            if awards_only and not tags & {"award", "awardUpdate", "contract", "contractUpdate", "tender"}:
                continue
            buf.append(fr)
            if len(buf) >= batch:
                stats["new"] += ingest_page(conn, buf, None)
                stats["releases"] += len(buf)
                buf = []
                conn.commit()
        if buf:
            stats["new"] += ingest_page(conn, buf, None)
            stats["releases"] += len(buf)
            conn.commit()
        stats["files"] += 1
        log.info("loaded %s", p.name)
    return stats
