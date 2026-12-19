"""Load the universe of listed companies.

Primary UK source: the London Stock Exchange "Issuer list" spreadsheet (Main Market + AIM),
published monthly and free to download from
https://www.londonstockexchange.com/reports?tab=issuers
Delisted issuers are marked inactive, never deleted (avoids survivorship bias).
"""
import csv
from pathlib import Path

from .matching.normalize import normalise, normalise_ch_number

_WANTED = {
    "name": ["company name", "issuer name", "name"],
    "isin": ["isin"],
    "ticker": ["tidm", "ticker", "mnemonic", "epic"],
    "market": ["lse market", "market"],
    "country": ["country of incorporation", "country"],
    "listed_from": ["admission date", "list date", "date of admission", "start date"],
    "icb": ["icb industry"],
    "category": ["fca listing category"],
    "ch": ["companies house number", "company number", "registration number"],
}


def _map_header(cells: list) -> dict[str, int] | None:
    low = [str(c or "").strip().lower() for c in cells]
    mapping = {}
    for key, options in _WANTED.items():
        for opt in options:
            if opt in low:
                mapping[key] = low.index(opt)
                break
    return mapping if "name" in mapping and ("isin" in mapping or "ticker" in mapping) else None


def read_rows(path: Path, sheets: list[str] | None = None) -> list[dict]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            if sheets and ws.title not in sheets:
                continue
            kind = ws.title
            mapping = None
            for row in ws.iter_rows(values_only=True):
                if mapping is None:
                    mapping = _map_header(list(row))
                    continue
                rec = {k: (row[i] if i < len(row) else None) for k, i in mapping.items()}
                rec["instrument_type"] = kind
                if rec.get("name"):
                    out.append(rec)
        return out
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    mapping = None
    out = []
    for row in rows:
        if mapping is None:
            mapping = _map_header(row)
            continue
        rec = {k: (row[i] if i < len(row) else None) for k, i in mapping.items()}
        if rec.get("name"):
            out.append(rec)
    return out


# LSE "Instrument list" sheets holding equity: one row per share line, with TIDM and ISIN.
LSE_EQUITY_SHEETS = ["1.1 Shares", "1.2 Depository Receipts"]


def load_issuers(conn, path: Path, exchange: str, source: str, source_url: str | None, mark_missing_inactive=True,
                 sheets: list[str] | None = None) -> dict:
    rows = read_rows(Path(path), sheets)
    if not rows:
        raise ValueError(f"No issuer rows recognised in {path}; check the header row.")
    seen = set()
    with conn.transaction():
        for r in rows:
            name = str(r["name"]).strip()
            isin = (str(r.get("isin") or "").strip() or None)
            key = isin or name
            seen.add(key)
            conn.execute(
                """insert into listed_issuers (name, normalised_name, ticker, exchange, market_segment, isin,
                       country_of_incorporation, companies_house_number, listed_from, is_active, delisted_on,
                       source, source_url, icb_industry, listing_category, instrument_type)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,%s,true,null,%s,%s,%s,%s,%s)
                   on conflict (exchange, isin) do update set name=excluded.name, normalised_name=excluded.normalised_name,
                     ticker=coalesce(excluded.ticker, listed_issuers.ticker), market_segment=excluded.market_segment,
                     companies_house_number=coalesce(listed_issuers.companies_house_number, excluded.companies_house_number),
                     is_active=true, delisted_on=null, retrieved_at=now(), source_url=excluded.source_url,
                     icb_industry=excluded.icb_industry, listing_category=excluded.listing_category""",
                (name, normalise(name), (str(r.get("ticker")).strip() if r.get("ticker") else None), exchange,
                 (str(r.get("market")).strip() if r.get("market") else None), isin,
                 (str(r.get("country")).strip() if r.get("country") else None),
                 normalise_ch_number(r.get("ch")), _as_date(r.get("listed_from")), source, source_url,
                 _s(r.get("icb")), _s(r.get("category")), _s(r.get("instrument_type"))))
        deactivated = 0
        if mark_missing_inactive:
            for row in conn.execute("select id, isin, name from listed_issuers where exchange=%s and is_active", (exchange,)).fetchall():
                if (row["isin"] or row["name"]) not in seen:
                    conn.execute("update listed_issuers set is_active=false, delisted_on=current_date where id=%s", (row["id"],))
                    deactivated += 1
    conn.commit()
    return {"rows": len(rows), "deactivated": deactivated}


def _as_date(v):
    from datetime import date, datetime
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v.strip():
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y"):
            try:
                return datetime.strptime(v.strip(), fmt).date()
            except ValueError:
                pass
    return None


def _s(v):
    return str(v).strip() or None if v is not None else None


LSE_INDEX = "https://docs.londonstockexchange.com/reports/instruments/latest.json"


def fetch_lse_instrument_list(dest_dir: Path) -> tuple[Path, str]:
    """Download the current LSE instrument list (published monthly). Returns (path, url)."""
    import requests
    from . import config
    h = {"User-Agent": config.USER_AGENT}
    idx = requests.get(LSE_INDEX, headers=h, timeout=60).json()
    entry = next(d for d in idx["Data"] if d.get("fileType") == "xlsx")
    url = entry["downloadLink"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = "-".join(reversed(entry.get("publishedDate", "").split("-"))) or "latest"
    path = dest_dir / f"lse_instrument_list_{stamp}.xlsx"
    if not path.exists():
        r = requests.get(url, headers=h, timeout=300)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path, url
