"""Collapse notices into one row per real award decision (award_events) with its dated milestones.

Rules (each is a documented, testable decision, not a guess):
- Procurement termination notices (UK12) and cancelled / unsuccessful awards are not events.
- All notices carrying the same (source, ocid, award id) are one event: award notice, contract details
  notice, corrections. Values and terms come from the most recent notice; dates from all of them.
- The same award cross-posted on Find a Tender and Contracts Finder (same supplier, value within 1%,
  award dates within 31 days) is kept once: the Contracts Finder copy points at the Find a Tender event
  via duplicate_of and the earliest publication of the two is used.
- first_public_at = earliest notice we hold (observed publication). claimed_public_at = earliest date the
  buyer states inside the notice. The event study uses the former; the latter is for sensitivity tests
  because buyers sometimes back-date it (e.g. awards "published for transparency" years later).
- Framework set-up is kept as event_kind 'framework_place' (a place on a list, not revenue).
- stage_reached: 'proposed' (intention to award only, UK5/UK6 pending), 'awarded', 'contract_signed'
  (contract details notice UK7 or a signature date).
"""
import json
import subprocess
from pathlib import Path

MODIFICATION_TYPES = ("UK10", "UK11", "UK17", "F20")


def code_version() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"],
                                       cwd=Path(__file__).resolve().parent, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def start_run(conn, name: str, params: dict | None = None) -> int:
    return conn.execute("insert into transform_runs (name, code_version, params) values (%s, %s, %s) returning id",
                        (name, code_version(), json.dumps(params or {}))).fetchone()["id"]


def finish_run(conn, run_id: int, input_rows: int | None, output_rows: int | None, summary: dict | None = None):
    conn.execute("""update transform_runs set finished_at = now(), input_rows = %s, output_rows = %s, summary = %s
                    where id = %s""", (input_rows, output_rows, json.dumps(summary or {}, default=str), run_id))


BUILD_SQL = """
create temp table _base on commit drop as
select a.id award_pk, n.source, a.ocid, a.award_id, n.id notice_id, n.notice_type, n.stage, n.tags,
       n.published_at, a.date_published, n.buyer_id, n.title, n.procurement_kind, n.human_url,
       a.status, a.value_amount, a.value_currency, a.value_includes_vat, a.award_date, a.date_signed,
       a.contract_start, a.contract_end, a.max_extent_date, a.has_renewal, a.has_options,
       coalesce((select array_agg(s.organisation_id order by s.organisation_id) from award_suppliers s
                 where s.award_id = a.id), '{}') suppliers
from awards a join notices n on n.id = a.notice_id
where coalesce(n.notice_type, '') <> 'UK12'
  and coalesce(a.status, '') not in ('cancelled', 'unsuccessful');

create index on _base (source, ocid, award_id, published_at);

analyze _base;

insert into award_events (event_key, source, ocid, award_id, buyer_id, title, procurement_kind, event_kind,
       stage_reached, status, supplier_org_ids, supplier_count, value_amount, value_currency, value_includes_vat,
       award_date, date_signed, contract_start, contract_end, max_extent_date, has_renewal, has_options,
       first_public_at, claimed_public_at, notice_ids, notice_types, human_url, transform_run_id)
select l.source || ':' || l.ocid || ':' || l.award_id, l.source, l.ocid, l.award_id, l.buyer_id, l.title,
       l.procurement_kind,
       case when g.types <@ %(mods)s::text[] and cardinality(g.types) > 0 then 'modification'
            when l.procurement_kind = 'framework' then 'framework_place'
            else 'new_award' end,
       case when g.any_signed then 'contract_signed'
            when g.all_pending then 'proposed'
            else 'awarded' end,
       l.status, l.suppliers, cardinality(l.suppliers), l.value_amount, l.value_currency, l.value_includes_vat,
       coalesce(l.award_date, g.award_date), coalesce(l.date_signed, g.date_signed),
       coalesce(l.contract_start, g.contract_start), coalesce(l.contract_end, g.contract_end),
       coalesce(l.max_extent_date, g.max_extent_date), l.has_renewal, l.has_options,
       g.first_public_at, g.claimed_public_at, g.notice_ids, g.types, l.human_url, %(run)s
from (select distinct on (source, ocid, award_id) * from _base
      order by source, ocid, award_id, published_at desc nulls last, award_pk desc) l
join (select source, ocid, award_id,
             min(published_at) first_public_at, min(date_published) claimed_public_at,
             array_agg(distinct notice_id) notice_ids,
             coalesce(array_agg(distinct notice_type) filter (where notice_type is not null), '{}') types,
             bool_or(notice_type = 'UK7' or date_signed is not null) any_signed,
             bool_and(coalesce(status, '') = 'pending') all_pending,
             min(award_date) award_date, min(date_signed) date_signed, min(contract_start) contract_start,
             max(contract_end) contract_end, max(max_extent_date) max_extent_date
      from _base group by 1, 2, 3) g using (source, ocid, award_id);

update award_events set
    public_date_conflict = coalesce(claimed_public_at < first_public_at - interval '7 days', false),
    old_award = coalesce(award_date < (first_public_at at time zone 'Europe/London')::date - 180, false),
    future_award_date = coalesce(award_date > (first_public_at at time zone 'Europe/London')::date + 1, false);

-- Cross-posted copies: a Contracts Finder event matching a Find a Tender event.
with sup as (
    select e.id, e.source, e.value_amount, e.award_date, e.first_public_at,
           array_agg(coalesce(o.companies_house_number, 'org' || o.id) order by coalesce(o.companies_house_number, 'org' || o.id)) keys
    from award_events e join organisations o on o.id = any(e.supplier_org_ids)
    where e.value_amount is not null group by e.id),
pairs as (
    select distinct on (c.id) c.id cf_id, f.id fts_id, least(c.first_public_at, f.first_public_at) first_pub
    from sup c join sup f on f.source = 'fts' and c.source = 'cf' and f.keys = c.keys
     and abs(f.value_amount - c.value_amount) <= 0.01 * greatest(f.value_amount, c.value_amount)
     and abs(coalesce(f.award_date, '1900-01-01') - coalesce(c.award_date, '1900-01-01')) <= 31
    order by c.id, abs(f.value_amount - c.value_amount))
update award_events e set duplicate_of = p.fts_id from pairs p where e.id = p.cf_id;

update award_events f set first_public_at = c.first_public_at
from award_events c where c.duplicate_of = f.id and c.first_public_at < f.first_public_at;

insert into award_event_dates (event_id, date_type, at, precision, source_notice_id, note)
select e.id, d.date_type, d.ts, d.prec, d.notice_id, d.note
from award_events e
cross join lateral (
    select 'first_public' date_type, e.first_public_at ts, 'second' prec, null::bigint notice_id,
           'earliest notice held for this award' note where e.first_public_at is not null
    union all select 'claimed_published', e.claimed_public_at, 'day', null, 'date stated by the buyer'
           where e.claimed_public_at is not null
    union all select 'award_decision', e.award_date::timestamptz, 'day', null, null where e.award_date is not null
    union all select 'signed', e.date_signed::timestamptz, 'day', null, null where e.date_signed is not null
    union all select 'contract_start', e.contract_start::timestamptz, 'day', null, null where e.contract_start is not null
    union all (select 'tender_published', n.published_at, 'second', n.id, n.notice_type from notices n
               where n.ocid = e.ocid and n.source = e.source and n.stage = 'tender' and n.published_at is not null
               order by n.published_at limit 1)
    union all (select 'intention_published', b.published_at, 'second', b.notice_id, b.notice_type from _base b
               where b.source = e.source and b.ocid = e.ocid and b.award_id = e.award_id
                 and b.notice_type in ('UK5', 'UK6') order by b.published_at limit 1)
    union all (select 'contract_details_published', b.published_at, 'second', b.notice_id, b.notice_type from _base b
               where b.source = e.source and b.ocid = e.ocid and b.award_id = e.award_id
                 and b.notice_type = 'UK7' order by b.published_at limit 1)
    union all (select 'award_published', b.published_at, 'second', b.notice_id, coalesce(b.notice_type, b.stage) from _base b
               where b.source = e.source and b.ocid = e.ocid and b.award_id = e.award_id
                 and (b.notice_type is null or b.notice_type not in ('UK5', 'UK6', 'UK7'))
               order by b.published_at limit 1)
) d
where d.ts is not null;
"""


def build_events(conn) -> dict:
    """Rebuild award_events and award_event_dates from the normalised tables. Returns a data-quality summary."""
    run = start_run(conn, "build_award_events")
    n_in = conn.execute("select count(*) n from awards").fetchone()["n"]
    conn.execute("delete from award_event_dates")
    conn.execute("delete from award_events")
    params = {"mods": list(MODIFICATION_TYPES), "run": run}
    for stmt in [x.strip() for x in BUILD_SQL.split(";\n") if x.strip()]:
        conn.execute(stmt, params if "%(" in stmt else None)
    summary = quality_summary(conn)
    finish_run(conn, run, n_in, summary["events"], summary)
    conn.commit()
    return summary


def quality_summary(conn) -> dict:
    r = conn.execute("""select count(*) events,
        count(*) filter (where duplicate_of is not null) cross_posted_duplicates,
        count(*) filter (where event_kind = 'framework_place') framework_places,
        count(*) filter (where event_kind = 'modification') modifications,
        count(*) filter (where stage_reached = 'proposed') proposed_only,
        count(*) filter (where stage_reached = 'contract_signed') contract_signed,
        count(*) filter (where supplier_count > 1) multi_supplier,
        count(*) filter (where supplier_count = 0) no_supplier,
        count(*) filter (where old_award) old_awards,
        count(*) filter (where future_award_date) future_award_dates,
        count(*) filter (where public_date_conflict) public_date_conflicts,
        count(*) filter (where value_includes_vat) vat_inclusive,
        count(*) filter (where cardinality(notice_ids) > 1) events_with_several_notices
        from award_events""").fetchone()
    out = dict(r)
    out["awards_rows"] = conn.execute("select count(*) n from awards").fetchone()["n"]
    return out
