-- Phase 2a: separate framework set-up from call-offs, keep extension terms, flag suspect dates.

alter table notices add column if not exists procurement_kind text not null default 'contract';  -- framework | call_off | contract
alter table notices add column if not exists parent_framework_ocid text;
alter table awards  add column if not exists max_extent_date date;
alter table awards  add column if not exists has_renewal boolean;
alter table awards  add column if not exists has_options boolean;
alter table awards  add column if not exists value_includes_vat boolean not null default false;

-- One row per award with the figures an analyst needs, every one derived only from published fields.
create or replace view v_award_metrics as
select a.id as award_pk, a.award_id, n.id as notice_id, n.ocid, n.source, n.title, n.notice_type,
       n.procurement_kind, n.is_framework, n.parent_framework_ocid, n.buyer_id, n.human_url,
       n.published_at::date as notice_published,
       p.first_published_at::date as first_public_date,          -- earliest notice of any kind for this procurement
       a.award_date, a.date_signed, a.status,
       a.value_amount, a.value_currency, a.value_includes_vat,
       a.contract_start, a.contract_end, a.max_extent_date, a.has_renewal, a.has_options,
       -- term lengths in years (null when dates are missing or inconsistent)
       case when a.contract_start is not null and a.contract_end > a.contract_start
            then round(((a.contract_end - a.contract_start) / 365.25)::numeric, 2) end as initial_term_years,
       case when a.contract_start is not null and coalesce(a.max_extent_date, a.contract_end) > a.contract_start
            then round(((coalesce(a.max_extent_date, a.contract_end) - a.contract_start) / 365.25)::numeric, 2) end as max_term_years,
       -- Published value spread over the longest possible term (conservative) and over the initial term (upper bound).
       -- Buyers usually publish the value for the whole potential term, so the first is the safer central figure.
       case when a.value_amount is not null and a.contract_start is not null
                 and coalesce(a.max_extent_date, a.contract_end) > a.contract_start
            then round(a.value_amount / greatest((coalesce(a.max_extent_date, a.contract_end) - a.contract_start) / 365.25, 0.25)) end
            as annual_value_over_max_term,
       case when a.value_amount is not null and a.contract_start is not null and a.contract_end > a.contract_start
            then round(a.value_amount / greatest((a.contract_end - a.contract_start) / 365.25, 0.25)) end
            as annual_value_over_initial_term,
       (a.award_date > n.published_at::date + 1) as flag_future_award_date,
       (a.award_date < n.published_at::date - 180) as flag_old_award_republished,
       (a.value_includes_vat) as flag_value_includes_vat
from awards a
join notices n on n.id = a.notice_id
left join procurement_processes p on p.ocid = n.ocid;

-- Ownership share from the PSC "natures of control" (e.g. ownership-of-shares-75-to-100-percent).
alter table corporate_links add column if not exists natures_of_control text[];
alter table corporate_links add column if not exists max_share_band text;   -- '75-100' | '50-75' | '25-50' | 'control_other' | null (not fetched)
alter table entity_matches drop constraint if exists entity_matches_relationship_check;
alter table entity_matches add constraint entity_matches_relationship_check
    check (relationship in ('same_entity', 'subsidiary', 'majority_owned', 'minority_stake', 'parent_share_unknown', 'fund_managed'));
alter table entity_matches add column if not exists ownership_band text;
