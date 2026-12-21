from pa.matching.engine import run_matching
from pa.sources.base import FetchedRelease
from pa.store import ingest_release
from tests.fixtures import award_release, tender_release


def fr(rel):
    return FetchedRelease("fts", rel, "https://example.invalid/api", None)


def test_idempotent_and_versioned(conn):
    assert ingest_release(conn, fr(tender_release()), None) is True
    assert ingest_release(conn, fr(tender_release()), None) is False          # identical: not stored again
    assert ingest_release(conn, fr(tender_release(" (amended)")), None) is True  # changed: new version
    conn.commit()
    vers = conn.execute("select version from source_documents order by version").fetchall()
    assert [v["version"] for v in vers] == [1, 2]
    n = conn.execute("select title from notices").fetchall()
    assert len(n) == 1 and n[0]["title"].endswith("(amended)")


def test_lifecycle_and_orgs(conn):
    ingest_release(conn, fr(tender_release()), None)
    ingest_release(conn, fr(award_release()), None)
    conn.commit()
    p = conn.execute("select * from procurement_processes").fetchone()
    assert p["latest_stage"] == "contract"
    buyers = conn.execute("select count(*) n from organisations where is_buyer").fetchone()["n"]
    assert buyers == 1  # same buyer in both releases deduplicated
    sup = conn.execute("select count(*) n from award_suppliers").fetchone()["n"]
    assert sup == 2


def _issuer(conn, name, norm, ch=None, isin="XX"):
    return conn.execute("""insert into listed_issuers (name, normalised_name, exchange, isin, companies_house_number, source)
                           values (%s,%s,'TEST',%s,%s,'test') returning id""", (name, norm, isin, ch)).fetchone()["id"]


def test_matching_methods(conn):
    ingest_release(conn, fr(award_release()), None)
    zid = _issuer(conn, "Zorblax Defence Systems PLC", "zorblax defence systems", "01234567", "X1")
    qid = _issuer(conn, "Quillfeather Group PLC", "quillfeather group", None, "X2")
    _issuer(conn, "Global Solutions PLC", "global solutions", None, "X3")   # generic: must never match by prefix
    conn.commit()
    run_matching(conn)
    rows = {r["issuer_id"]: r for r in conn.execute("select * from entity_matches")}
    assert rows[zid]["method"] == "ch_number_exact" and rows[zid]["status"] == "confirmed" and rows[zid]["evidence_kind"] == "fact"
    assert rows[qid]["method"] == "name_prefix_family" and rows[qid]["status"] == "candidate" and rows[qid]["evidence_kind"] == "inference"
    assert len(rows) == 2


def test_parent_chain(conn):
    ingest_release(conn, fr(award_release()), None)
    pid = _issuer(conn, "Holdco Plc", "holdco", "09999999", "X9")
    conn.execute("""insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                    relationship, evidence_kind, source) values
                    ('01234567','05555555','Midco Ltd','psc_corporate_control','fact','test'),
                    ('05555555','09999999','Holdco Plc','psc_corporate_control','fact','test')""")
    conn.commit()
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (pid,)).fetchone()
    assert r["method"] == "ch_parent_chain" and r["relationship"] == "parent_share_unknown" and len(r["path"]) == 2


def test_reviewed_match_not_overwritten(conn):
    ingest_release(conn, fr(award_release()), None)
    qid = _issuer(conn, "Quillfeather Group PLC", "quillfeather group", None, "X2")
    conn.commit()
    run_matching(conn)
    conn.execute("update entity_matches set status='rejected', reviewed_at=now() where issuer_id=%s", (qid,))
    conn.commit()
    run_matching(conn)
    assert conn.execute("select status from entity_matches where issuer_id=%s", (qid,)).fetchone()["status"] == "rejected"


def test_non_finite_numbers_are_stored(conn):
    rel = tender_release()
    rel["tender"]["lotDetails"] = {"maximumLotsBidPerSupplier": float("inf")}  # seen in real FTS data
    assert ingest_release(conn, fr(rel), None)
    conn.commit()
    row = conn.execute("select raw, raw_sanitised from source_documents").fetchone()
    assert row["raw_sanitised"] and row["raw"]["tender"]["lotDetails"]["maximumLotsBidPerSupplier"] == "Infinity"


def test_registry_rejects_name_candidate(conn):
    # supplier 01234567 'Zorblax Defence Systems Limited'; an unrelated issuer shares the first word
    ingest_release(conn, fr(award_release()), None)
    iid = _issuer(conn, "Zorblax PLC", "zorblax", None, "X7")
    conn.execute("""insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                    relationship, evidence_kind, source) values ('01234567', null, 'Someone Else Inc', 'psc_corporate_control', 'fact', 'test')""")
    conn.execute("update organisations set ownership_resolved_at=now() where companies_house_number='01234567'")
    conn.commit()
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (iid,)).fetchone()
    assert r["status"] == "rejected" and "Someone Else Inc" in r["explanation"]


def test_foreign_parent_named_in_psc_confirms(conn):
    ingest_release(conn, fr(award_release()), None)
    iid = _issuer(conn, "Zorblax Inc", "zorblax", None, "X8")
    conn.execute("""insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                    parent_country, relationship, evidence_kind, source) values
                    ('01234567', null, 'ZORBLAX INC.', 'Delaware', 'psc_corporate_control', 'fact', 'test')""")
    conn.execute("update organisations set ownership_resolved_at=now() where companies_house_number='01234567'")
    conn.commit()
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (iid,)).fetchone()
    assert r["status"] == "confirmed" and r["method"] == "ch_parent_name" and r["evidence_kind"] == "fact"


class FakeCH:
    def __init__(self, tree):
        self.tree, self.calls = tree, 0

    def corporate_parents(self, number):
        self.calls += 1
        return [{"child_companies_house_number": number, "parent_companies_house_number": p, "parent_name": name,
                 "parent_country": "England", "relationship": "psc_corporate_control", "evidence_kind": "fact",
                 "source": "test", "source_url": None, "ceased_on": None,
                 "max_share_band": (rest[0] if rest else None)} for p, name, *rest in self.tree.get(number, [])]


def test_resolve_ownership_walks_chain_then_matching_confirms(conn):
    from pa.companies_house import resolve_ownership
    ingest_release(conn, fr(award_release()), None)
    pid = _issuer(conn, "Holdco Plc", "holdco", "09999999", "X9")
    conn.commit()
    ch = FakeCH({"01234567": [("05555555", "Midco Ltd")], "05555555": [("09999999", "Holdco Plc")]})
    out = resolve_ownership(conn, ch)
    assert out["suppliers_resolved_now"] == 1 and ch.calls == 3   # child, midco, holdco (top of chain)
    assert resolve_ownership(conn, ch)["suppliers_resolved_now"] == 0  # nothing left to do
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (pid,)).fetchone()
    assert r["method"] == "ch_parent_chain" and r["status"] == "confirmed"


def test_minority_stake_is_labelled(conn):
    from pa.companies_house import resolve_ownership
    ingest_release(conn, fr(award_release()), None)
    pid = _issuer(conn, "Holdco Plc", "holdco", "09999999", "X9")
    conn.commit()
    ch = FakeCH({"01234567": [("05555555", "Midco Ltd", "75-100")], "05555555": [("09999999", "Holdco Plc", "25-50")]})
    resolve_ownership(conn, ch)
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (pid,)).fetchone()
    assert r["relationship"] == "minority_stake" and r["ownership_band"] == "25-50"


def test_majority_band_is_labelled(conn):
    from pa.companies_house import resolve_ownership
    ingest_release(conn, fr(award_release()), None)
    pid = _issuer(conn, "Holdco Plc", "holdco", "09999999", "X9")
    conn.commit()
    ch = FakeCH({"01234567": [("09999999", "Holdco Plc", "75-100")]})
    resolve_ownership(conn, ch)
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (pid,)).fetchone()
    assert r["relationship"] == "majority_owned" and r["ownership_band"] == "75-100"


def test_no_corporate_parent_does_not_reject_same_name(conn):
    # real case: 'Smith & Nephew Plc' supplier is the listed company itself, so it has no corporate parent
    ingest_release(conn, fr(award_release()), None)
    iid = _issuer(conn, "Zorblax Defence Systems PLC", "zorblax defence systems", None, "X5")
    conn.execute("""insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                    relationship, evidence_kind, source) values ('01234567', null, '(no corporate PSC)', 'psc_none', 'fact', 'test')""")
    conn.execute("update organisations set ownership_resolved_at=now() where companies_house_number='01234567'")
    conn.commit()
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (iid,)).fetchone()
    assert r["status"] == "probable" and "no corporate parent" in r["explanation"]


def test_listed_parent_found_from_chain_even_with_unrelated_name(conn):
    ingest_release(conn, fr(award_release()), None)   # supplier 01234567 'Zorblax Defence Systems Limited'
    iid = _issuer(conn, "Quasar Holdings PLC", "quasar holdings", None, "X6")
    conn.execute("""insert into corporate_links (child_companies_house_number, parent_companies_house_number, parent_name,
                    parent_country, relationship, evidence_kind, source) values
                    ('01234567', '07777777', 'QUASAR HOLDINGS PLC', 'England', 'psc_corporate_control', 'fact', 'test')""")
    conn.execute("update organisations set ownership_resolved_at=now() where companies_house_number='01234567'")
    conn.commit()
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (iid,)).fetchone()
    assert r["status"] == "confirmed" and r["method"] == "ch_parent_name"


def test_award_metrics_view(conn):
    ingest_release(conn, fr(award_release()), None)
    conn.commit()
    m = conn.execute("select * from v_award_metrics").fetchone()
    # 3.2m over 2099-04-01..2101-03-31 (2 years) -> 1.6m a year; award dated the day before publication
    assert m["initial_term_years"] == 2 and 1_590_000 < m["annual_value_over_max_term"] < 1_610_000
    assert m["flag_future_award_date"] is False and m["procurement_kind"] == "contract"


def test_fund_vehicle_in_chain_is_fund_managed(conn):
    from pa.companies_house import resolve_ownership
    ingest_release(conn, fr(award_release()), None)
    pid = _issuer(conn, "Holdco Plc", "holdco", "09999999", "X9")
    conn.commit()
    ch = FakeCH({"01234567": [("05555555", "Example Infrastructure Fund LP", "75-100")],
                 "05555555": [("09999999", "Holdco Plc", "75-100")]})
    resolve_ownership(conn, ch)
    run_matching(conn)
    r = conn.execute("select * from entity_matches where issuer_id=%s", (pid,)).fetchone()
    assert r["relationship"] == "fund_managed"
