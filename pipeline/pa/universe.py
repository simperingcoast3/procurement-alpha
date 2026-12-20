"""Point-in-time universe of London-listed companies from the LSE's monthly issuer archives.

Source: https://docs.londonstockexchange.com/reports/issuers/historic.json (one zip per year, one sheet per
month-end, every company listed at that date with market, sector, country, admission date and, in most years,
month-end market capitalisation). Companies that later delisted stay in the months they were listed, which is
what removes survivorship bias. Raw files are kept unchanged under data/reference/lse_issuer_archives/.
"""
import calendar
import io
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .http import HttpClient
from .matching.normalize import normalise

INDEX_URL = "https://docs.londonstockexchange.com/reports/issuers/historic.json"
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_AS_AT = re.compile(r"\b(?:at|as at)\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", re.I)

COLUMN_RULES = [  # (field, test on the lower-cased header)
    ("list_date", lambda h: "admission date" in h or h == "list date"),
    ("company", lambda h: h in ("company", "company name") or h.startswith("company name")),
    ("mkt_cap_gbp_m", lambda h: "market cap" in h or "mkt cap" in h),
    ("sector", lambda h: h in ("icb industry", "sector")),
    ("sub_sector", lambda h: h in ("icb super-sector", "sub sector", "icb supersector")),
    ("icb_code", lambda h: h == "group"),
    ("country", lambda h: "country of incorporation" in h),
    ("market", lambda h: h == "market"),
    ("listing_category", lambda h: "listing category" in h),
]


def _month_end(text: str) -> date | None:
    """Calendar month-end of the month named in the sheet title. The LSE files contain typos such as
    '31 November 2016' and use the last business day ('30 December 2016'), so only month and year are used."""
    m = _AS_AT.search(text or "")
    if not m or m.group(2)[:3].lower() not in MONTHS:
        return None
    y, mo = int(m.group(3)), MONTHS[m.group(2)[:3].lower()]
    return date(y, mo, calendar.monthrange(y, mo)[1])


def parse_sheet(df: pd.DataFrame) -> tuple[date | None, list[dict]]:
    """One month's sheet (read with header=None) -> (month-end date, rows)."""
    as_of, header_row = None, None
    for i in range(min(15, len(df))):
        cells = [str(c) for c in df.iloc[i].tolist() if pd.notna(c)]
        as_of = as_of or next((d for d in (_month_end(c) for c in cells) if d), None)
        if any(c.strip().lower() in ("company", "company name") for c in cells):
            header_row = i
            break
    if header_row is None:
        return as_of, []
    cols = {}
    for j, h in enumerate(df.iloc[header_row].tolist()):
        h = str(h).strip().lower() if pd.notna(h) else ""
        for field, test in COLUMN_RULES:
            if field not in cols and test(h):
                cols[field] = j
                break
    rows = []
    for i in range(header_row + 1, len(df)):
        r = df.iloc[i]
        company = r.iloc[cols["company"]] if "company" in cols else None
        if pd.isna(company) or not str(company).strip():
            continue
        out = {"company": str(company).strip()}
        for f, j in cols.items():
            if f == "company":
                continue
            v = r.iloc[j]
            if pd.isna(v):
                out[f] = None
            elif f == "list_date":
                out[f] = _to_date(v)
            elif f == "mkt_cap_gbp_m":
                try:
                    out[f] = float(v)
                except (TypeError, ValueError):
                    out[f] = None
            else:
                out[f] = str(v).strip()
        out["market"] = (out.get("market") or "UNKNOWN").strip().upper().replace("MAIN MARKET", "Main Market")
        out["norm"] = normalise(out["company"])
        rows.append(out)
    return as_of, rows


def _to_date(v):
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date()
    if isinstance(v, date):
        return v
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(v).strip()[:10], fmt).date()
        except ValueError:
            pass
    return None


def parse_workbook(content: bytes, name: str) -> dict[date, list[dict]]:
    xl = pd.ExcelFile(io.BytesIO(content))
    out = {}
    for sheet in xl.sheet_names:
        if sheet.strip().lower()[:3] not in MONTHS:
            continue
        as_of, rows = parse_sheet(pd.read_excel(xl, sheet, header=None))
        if as_of and rows:
            out[as_of] = rows
    return out


def store_month(conn, as_of: date, rows: list[dict], source_file: str) -> int:
    conn.execute("delete from universe_monthly where as_of = %s", (as_of,))
    seen = set()
    n = 0
    with conn.cursor() as cur:
        for r in rows:
            key = (r["company"], r["market"])
            if key in seen:
                continue
            seen.add(key)
            cur.execute("""insert into universe_monthly (as_of, company, norm, market, mkt_cap_gbp_m, sector, sub_sector,
                           icb_code, country, list_date, listing_category, source_file)
                           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (as_of, r["company"], r["norm"], r["market"], r.get("mkt_cap_gbp_m"), r.get("sector"),
                         r.get("sub_sector"), r.get("icb_code"), r.get("country"), r.get("list_date"),
                         r.get("listing_category"), source_file))
            n += 1
    return n


def load_archives(conn, first_year: int = 2016, cache_dir: Path | None = None, http: HttpClient | None = None) -> dict:
    http = http or HttpClient(min_interval=1.0)
    cache_dir = cache_dir or Path(__file__).resolve().parents[2] / "data" / "reference" / "lse_issuer_archives"
    cache_dir.mkdir(parents=True, exist_ok=True)
    index, _ = http.get_json(INDEX_URL)
    summary = {}
    for item in index.get("Data", []):
        m = re.search(r"(\d{4})", item.get("fileName", ""))
        if not m or int(m.group(1)) < first_year:
            continue
        path = cache_dir / item["fileName"]
        if not path.exists():
            path.write_bytes(http.get_bytes(item["downloadLink"]))
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():
                if not member.lower().endswith((".xls", ".xlsx")):
                    continue
                for as_of, rows in parse_workbook(z.read(member), member).items():
                    summary[as_of.isoformat()] = store_month(conn, as_of, rows, f"{item['fileName']}/{member}")
        conn.commit()
    return dict(sorted(summary.items()))
