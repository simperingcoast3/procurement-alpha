"""Summary of the database as JSON, for reports and for checking a remote database."""
from datetime import datetime, timezone


def _rows(conn, q, params=()):
    return [dict(r) for r in conn.execute(q, params).fetchall()]


def build(conn, top_n: int = 120) -> dict:
    out: dict = {"generated_at": datetime.now(timezone.utc).isoformat()}
    out["counts"] = {t: conn.execute(f"select count(*) n from {t}").fetchone()["n"] for t in
                     ["source_documents", "notices", "awards", "organisations", "listed_issuers",
                      "corporate_links", "entity_matches"]}
    out["coverage"] = _rows(conn, """select source, stage, count(*) n, min(published_at)::date first, max(published_at)::date last
                                     from notices group by 1,2 order by 1,2""")
    out["ingestion_runs"] = _rows(conn, """select source, status, count(*) n, sum(releases_new) new_docs, max(finished_at) last
                                          from ingestion_runs group by 1,2 order by 1,2""")
    out["ingestion_failures"] = _rows(conn, """select source, window_from, error from ingestion_runs
                                              where status='failed' order by started_at desc limit 10""")
    out["ownership"] = {
        "suppliers_with_ch_number": conn.execute(
            "select count(*) n from organisations where is_supplier and companies_house_number is not null").fetchone()["n"],
        "suppliers_resolved": conn.execute(
            "select count(*) n from organisations where ownership_resolved_at is not null").fetchone()["n"],
    }
    out["matches"] = _rows(conn, """select method, status, evidence_kind, count(*) n from entity_matches
                                    group by 1,2,3 order by 4 desc""")
    out["top_issuers"] = _rows(conn, f"""
        with m as (
          select em.issuer_id, em.organisation_id, em.status, em.method,
                 rank() over (partition by em.organisation_id order by em.score desc) rk
          from entity_matches em where em.status in ('confirmed', 'probable'))
        select li.name issuer, li.ticker, li.market_segment, li.icb_industry,
               max(case m.status when 'confirmed' then 3 when 'probable' then 2 else 1 end) best_status,
               string_agg(distinct m.method, ', ') methods,
               string_agg(distinct o.name, '; ') suppliers,
               count(distinct a.id) awards,
               count(distinct a.id) filter (where n.is_framework) framework_awards,
               sum(a.value_amount) filter (where not n.is_framework and a.value_currency='GBP') non_framework_gbp,
               count(distinct n.buyer_id) buyers,
               max(a.award_date) latest_award
        from m
        join listed_issuers li on li.id = m.issuer_id
        join organisations o on o.id = m.organisation_id
        join award_suppliers s on s.organisation_id = m.organisation_id
        join awards a on a.id = s.award_id
        join notices n on n.id = a.notice_id
        where m.rk = 1
        group by 1,2,3,4
        order by best_status desc, non_framework_gbp desc nulls last
        limit {int(top_n)}""")
    for r in out["top_issuers"]:
        r["best_status"] = {3: "confirmed", 2: "probable", 1: "candidate"}[r["best_status"]]
    out["candidate_leads"] = _rows(conn, """
        select li.name issuer, li.ticker, li.market_segment, string_agg(distinct o.name, '; ') suppliers,
               count(distinct s.award_id) awards, max(em.score) score
        from entity_matches em join listed_issuers li on li.id=em.issuer_id
        join organisations o on o.id=em.organisation_id
        left join award_suppliers s on s.organisation_id=o.id
        where em.status='candidate'
          and not exists (select 1 from entity_matches e2 where e2.organisation_id=em.organisation_id
                          and e2.status in ('confirmed','probable'))
        group by 1,2,3 order by max(em.score) desc, count(distinct s.award_id) desc limit 30""")
    out["largest_non_framework_awards"] = _rows(conn, """
        select * from (
        select distinct on (n.ocid, o.id, a.value_amount)
               li.name issuer, li.ticker, em.status, o.name supplier, b.name buyer, n.title, a.value_amount gbp,
               a.award_date, a.contract_end, n.human_url
        from entity_matches em
        join listed_issuers li on li.id=em.issuer_id
        join organisations o on o.id=em.organisation_id
        join award_suppliers s on s.organisation_id=o.id
        join awards a on a.id=s.award_id
        join notices n on n.id=a.notice_id
        left join organisations b on b.id=n.buyer_id
        where em.status in ('confirmed','probable') and not n.is_framework and a.value_currency='GBP'
        order by n.ocid, o.id, a.value_amount, n.published_at desc) x
        order by gbp desc nulls last limit 25""")
    out["rejected_examples"] = _rows(conn, """select o.name supplier, li.name issuer, em.explanation
        from entity_matches em join organisations o on o.id=em.organisation_id join listed_issuers li on li.id=em.issuer_id
        where em.status='rejected' limit 15""")
    out["framework_share"] = conn.execute("""select count(*) filter (where n.is_framework) fw, count(*) total,
        sum(a.value_amount) filter (where n.is_framework) fw_value, sum(a.value_amount) total_value
        from awards a join notices n on n.id=a.notice_id where a.value_currency='GBP'""").fetchone()
    out["framework_share"] = dict(out["framework_share"])
    return out
