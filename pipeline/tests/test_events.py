"""Award-event collapsing rules (synthetic fixtures only)."""
import copy

from pa.events import build_events
from pa.sources.base import FetchedRelease
from pa.store import ingest_release
from tests.fixtures import award_release, tender_release


def fr(rel, source="fts"):
    return FetchedRelease(source, rel, "https://example.invalid/api", None)


def _with_type(rel, notice_type, rid, date, status="active"):
    r = copy.deepcopy(rel)
    r["id"], r["date"] = rid, date
    r["awards"][0]["status"] = status
    r["awards"][0]["documents"] = [{"documentType": "awardNotice", "noticeType": notice_type}]
    return r


def test_award_and_contract_details_notices_are_one_event(conn):
    ingest_release(conn, fr(tender_release()), None)
    ingest_release(conn, fr(_with_type(award_release(), "UK6", "A-UK6", "2099-03-15T09:00:00Z", "pending")), None)
    ingest_release(conn, fr(_with_type(award_release(), "UK7", "A-UK7", "2099-04-20T09:00:00Z")), None)
    conn.commit()
    s = build_events(conn)
    assert s["events"] == 1 and s["events_with_several_notices"] == 1
    e = conn.execute("select * from award_events").fetchone()
    assert e["stage_reached"] == "contract_signed" and e["event_kind"] == "new_award"
    assert e["first_public_at"].isoformat().startswith("2099-03-15")      # earliest notice, not the later one
    assert e["supplier_count"] == 2
    dates = {r["date_type"]: r["ts"] if "ts" in r else r["at"] for r in
             conn.execute("select date_type, at from award_event_dates where event_id=%s", (e["id"],))}
    assert {"tender_published", "intention_published", "contract_details_published", "first_public",
            "award_decision"} <= set(dates)
    run = conn.execute("select * from transform_runs where name='build_award_events'").fetchone()
    assert run["output_rows"] == 1 and run["finished_at"] is not None


def test_intention_only_is_proposed_and_termination_is_not_an_event(conn):
    ingest_release(conn, fr(_with_type(award_release(), "UK6", "A-UK6", "2099-03-15T09:00:00Z", "pending")), None)
    t = _with_type(award_release(), "UK12", "A-UK12", "2099-03-20T09:00:00Z", "cancelled")
    t["ocid"] = "ocds-h6vhtk-0bbbbb"
    ingest_release(conn, fr(t), None)
    conn.commit()
    build_events(conn)
    rows = conn.execute("select ocid, stage_reached from award_events").fetchall()
    assert [(r["ocid"], r["stage_reached"]) for r in rows] == [("ocds-h6vhtk-0aaaaa", "proposed")]


def test_old_award_and_backdated_publication_flagged(conn):
    r = award_release()
    r["date"] = "2099-12-01T09:00:00Z"                       # notice appears in December...
    r["awards"][0]["date"] = "2099-03-14"                     # ...for a March award
    r["awards"][0]["datePublished"] = "2099-03-15T00:00:00Z"  # and claims it was published in March
    ingest_release(conn, fr(r), None)
    conn.commit()
    build_events(conn)
    e = conn.execute("select * from award_events").fetchone()
    assert e["old_award"] and e["public_date_conflict"]
    assert e["first_public_at"].month == 12 and e["claimed_public_at"].month == 3


def test_cross_posted_copy_marked_duplicate(conn):
    ingest_release(conn, fr(award_release()), None)
    cf = copy.deepcopy(award_release())
    cf["ocid"], cf["id"], cf["date"] = "ocds-b5fd17-ccccc", "cf-1", "2099-03-14T08:00:00Z"
    ingest_release(conn, fr(cf, "cf"), None)
    conn.commit()
    s = build_events(conn)
    assert s["cross_posted_duplicates"] == 1
    f = conn.execute("select * from award_events where source='fts'").fetchone()
    assert f["first_public_at"].isoformat().startswith("2099-03-14")   # earlier copy's date carried over


def test_dynamic_market_admission_is_framework_place(conn):
    r = _with_type(award_release(), "UK15", "A-UK15", "2099-03-15T09:00:00Z")
    ingest_release(conn, fr(r), None)
    conn.commit()
    build_events(conn)
    assert conn.execute("select event_kind from award_events").fetchone()["event_kind"] == "framework_place"
