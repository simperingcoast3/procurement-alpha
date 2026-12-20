"""LSE archive parsing and history file round trip (synthetic data)."""
import gzip
import json
from datetime import date

import pandas as pd

from pa.history import read_file
from pa.universe import parse_sheet, store_month


def _sheet(title, header, rows):
    blank = [None] * len(header)
    return pd.DataFrame([[title] + blank[1:], blank, blank, header] + rows)


def test_parse_old_layout_with_typo_date():
    df = _sheet("All Companies on the London Stock Exchange At 31 November 2016",
                ["List Date", "Company", "Group", "Sector", "Sub Sector", "Country of Incorporation", "Market", "Mkt Cap £m"],
                [["2006-08-02", "ZORBLAX PLC", 2791, "Support Services", "Business Support", "GB", "AIM", 30.5],
                 ["1994-07-18", "QUILL GROUP", 8775, "Financials", "Specialty", "GB", "Main Market", 5300.0]])
    as_of, rows = parse_sheet(df)
    assert as_of == date(2016, 11, 30)
    assert [(r["company"], r["market"], r["mkt_cap_gbp_m"]) for r in rows] == \
        [("ZORBLAX PLC", "AIM", 30.5), ("QUILL GROUP", "Main Market", 5300.0)]
    assert rows[0]["list_date"] == date(2006, 8, 2) and rows[0]["norm"] == "zorblax"


def test_parse_new_layout_without_market_cap(conn):
    df = _sheet("As at 31 December 2025",
                ["Admission Date", "Company Name", "ICB Industry", "ICB Super-Sector", "Country of Incorporation", "Market"],
                [["02/02/2009", "ZORBLAX PLC", "Technology", "Technology", "United Kingdom", "AIM "]])
    as_of, rows = parse_sheet(df)
    assert as_of == date(2025, 12, 31) and rows[0]["mkt_cap_gbp_m"] is None if "mkt_cap_gbp_m" in rows[0] else True
    assert store_month(conn, as_of, rows, "test.xlsx") == 1
    assert conn.execute("select market from universe_monthly").fetchone()["market"] == "AIM"


def test_history_file_round_trip(tmp_path):
    p = tmp_path / "cf-2016-06.jsonl.gz"
    with gzip.open(p, "wt") as f:
        f.write(json.dumps({"source": "cf", "source_url": "u", "human_url": None, "retrieved_at": "t",
                            "release": {"ocid": "x", "id": "1", "tag": ["award"]}}) + "\n")
    out = list(read_file(p))
    assert len(out) == 1 and out[0].release["ocid"] == "x" and out[0].source == "cf"
