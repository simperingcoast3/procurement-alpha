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
    # One row per (issuer, procurement, award, supplier): repeated notices for the same award count once.
    deals = """
        with m as (
          select em.issuer_id, em.organisation_id, em.status, em.method, em.relationship, em.ownership_band,
                 rank() over (partition by em.organisation_id order by em.score desc) rk
          from entity_matches em where em.status in ('confirmed', 'probable')),
        d as (
          select distinct on (li.name, v.ocid, coalesce(v.award_id, v.award_pk::text), o.id)
                 li.name issuer, li.ticker, li.market_segment, li.icb_industry, m.status match_status, m.method,
                 m.relationship, m.ownership_band, o.name supplier, b.name buyer, v.*
          from m
          join listed_issuers li on li.id = m.issuer_id and li.is_active
          join organisations o on o.id = m.organisation_id
          join award_suppliers s on s.organisation_id = o.id
          join v_award_metrics v on v.award_pk = s.award_id
          left join organisations b on b.id = v.buyer_id
          where m.rk = 1
          order by li.name, v.ocid, coalesce(v.award_id, v.award_pk::text), o.id, v.notice_published desc)
        """
    out["top_issuers"] = _rows(conn, deals + f"""
        select issuer, string_agg(distinct ticker, ', ') tickers, max(market_segment) market_segment,
               max(icb_industry) icb_industry,
               max(case match_status when 'confirmed' then 3 else 2 end) best_status,
               string_agg(distinct relationship, ', ') relationships,
               string_agg(distinct ownership_band, ', ') ownership_bands,
               string_agg(distinct supplier, '; ') suppliers,
               count(distinct ocid) procurements,
               count(distinct ocid) filter (where procurement_kind = 'framework') framework_places,
               sum(value_amount) filter (where procurement_kind = 'contract' and value_currency = 'GBP' and relationship not in ('minority_stake', 'fund_managed')) contract_gbp,
               sum(value_amount) filter (where procurement_kind = 'call_off' and value_currency = 'GBP' and relationship not in ('minority_stake', 'fund_managed')) call_off_gbp,
               sum(value_amount) filter (where procurement_kind <> 'framework' and value_currency = 'GBP' and not (relationship not in ('minority_stake', 'fund_managed'))) partly_owned_gbp,
               sum(annual_value_over_max_term) filter (where procurement_kind <> 'framework' and value_currency = 'GBP' and relationship not in ('minority_stake', 'fund_managed'))
                   annual_gbp_max_term,
               count(*) filter (where procurement_kind <> 'framework' and value_amount is not null
                                and annual_value_over_max_term is null) awards_without_dates,
               count(*) filter (where flag_old_award_republished) old_awards_republished,
               count(*) filter (where flag_future_award_date) future_dated,
               count(*) filter (where flag_value_includes_vat) vat_inclusive,
               count(distinct buyer_id) buyers,
               max(award_date) filter (where not coalesce(flag_future_award_date, false)) latest_award
        from d
        group by issuer
        order by best_status desc, coalesce(sum(value_amount) filter (where procurement_kind <> 'framework'
                 and value_currency = 'GBP' and relationship not in ('minority_stake', 'fund_managed')), 0) desc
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
    out["largest_non_framework_awards"] = _rows(conn, deals + """
        select issuer, ticker, match_status status, relationship, ownership_band, supplier, buyer, title, procurement_kind,
               value_amount gbp, value_includes_vat, annual_value_over_max_term annual_gbp,
               initial_term_years, max_term_years, has_renewal, has_options,
               award_date, first_public_date, notice_published, contract_end, max_extent_date,
               flag_old_award_republished, flag_future_award_date, human_url
        from d where procurement_kind <> 'framework' and value_currency = 'GBP'
        order by value_amount desc nulls last limit 30""")
    out["procurement_kinds"] = _rows(conn, """select procurement_kind, count(*) awards, sum(value_amount) gbp
        from v_award_metrics where value_currency='GBP' group by 1 order by 1""")
    out["flags"] = dict(conn.execute("""select count(*) total,
        count(*) filter (where flag_old_award_republished) old_awards_republished,
        count(*) filter (where flag_future_award_date) future_dated,
        count(*) filter (where flag_value_includes_vat) vat_inclusive,
        count(*) filter (where max_extent_date is not null) with_extension_date
        from v_award_metrics""").fetchone())
    out["ownership_bands"] = _rows(conn, """select relationship, ownership_band, count(*) n from entity_matches
        where status='confirmed' group by 1,2 order by 3 desc""")
    out["rejected_examples"] = _rows(conn, """select o.name supplier, li.name issuer, em.explanation
        from entity_matches em join organisations o on o.id=em.organisation_id join listed_issuers li on li.id=em.issuer_id
        where em.status='rejected' limit 15""")
    out["framework_share"] = conn.execute("""select count(*) filter (where n.is_framework) fw, count(*) total,
        sum(a.value_amount) filter (where n.is_framework) fw_value, sum(a.value_amount) total_value
        from awards a join notices n on n.id=a.notice_id where a.value_currency='GBP'""").fetchone()
    out["framework_share"] = dict(out["framework_share"])
    return out
