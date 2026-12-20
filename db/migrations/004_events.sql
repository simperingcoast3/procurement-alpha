-- Research layer, stage 1: one row per real award decision, its dated milestones, an audit log of
-- transformations, and the point-in-time listed universe. Idempotent (every migration re-runs).

alter table awards add column if not exists date_published timestamptz;   -- award.datePublished as stated by the buyer

create table if not exists transform_runs (
    id            bigserial primary key,
    name          text not null,                  -- e.g. 'build_award_events'
    code_version  text,                           -- git commit of the code that ran
    params        jsonb not null default '{}',
    started_at    timestamptz not null default now(),
    finished_at   timestamptz,
    input_rows    bigint,
    output_rows   bigint,
    summary       jsonb
);

-- One row per award decision. Many notices (award notice, contract details notice, corrections,
-- the same award cross-posted to both services) collapse into one event. Rebuilt from the
-- normalised tables by pa.events; every row records the transform run that made it.
create table if not exists award_events (
    id                    bigserial primary key,
    event_key             text not null unique,   -- source:ocid:award_id
    source                text not null,
    ocid                  text not null,
    award_id              text not null,
    buyer_id              bigint,                 -- organisations.id (no FK: derived table, rebuilt after org merges)
    title                 text,
    procurement_kind      text not null,          -- framework | call_off | contract
    event_kind            text not null,          -- new_award | framework_place | modification
    stage_reached         text not null,          -- proposed | awarded | contract_signed
    status                text,
    supplier_org_ids      bigint[] not null default '{}',
    supplier_count        int not null default 0,
    value_amount          numeric,
    value_currency        text,
    value_includes_vat    boolean not null default false,
    award_date            date,
    date_signed           date,
    contract_start        date,
    contract_end          date,
    max_extent_date       date,
    has_renewal           boolean,
    has_options           boolean,
    first_public_at       timestamptz,            -- earliest notice we hold (conservative: what was observably published)
    claimed_public_at     timestamptz,            -- earliest publication date the buyer states inside the notice
    public_date_conflict  boolean not null default false,  -- stated date more than 7 days before the earliest notice
    old_award             boolean not null default false,  -- award decided over 180 days before it became public
    future_award_date     boolean not null default false,
    duplicate_of          bigint references award_events(id),  -- same award cross-posted on the other service
    notice_ids            bigint[] not null default '{}',
    notice_types          text[] not null default '{}',
    human_url             text,
    transform_run_id      bigint references transform_runs(id)
);
create index if not exists award_events_ocid_idx on award_events(ocid);
create index if not exists award_events_public_idx on award_events(first_public_at);
create index if not exists award_events_suppliers_idx on award_events using gin(supplier_org_ids);

create table if not exists award_event_dates (
    event_id          bigint not null references award_events(id) on delete cascade,
    date_type         text not null check (date_type in (
                          'tender_published', 'intention_published', 'award_decision', 'award_published',
                          'contract_details_published', 'signed', 'contract_start', 'first_public',
                          'claimed_published', 'first_rns')),
    at                timestamptz not null,
    precision         text not null default 'day' check (precision in ('day', 'second')),
    source_notice_id  bigint,                     -- notices.id
    note              text,
    primary key (event_id, date_type)
);

-- Every listed company at each month-end, from the LSE's own monthly archives (delisted companies included).
create table if not exists universe_monthly (
    as_of             date not null,             -- month-end the list describes
    company           text not null,
    norm              text not null,
    market            text not null,             -- Main Market | AIM | ...
    mkt_cap_gbp_m     numeric,
    sector            text,
    sub_sector        text,
    icb_code          text,
    country           text,
    list_date         date,
    listing_category  text,
    source_file       text not null,
    primary key (as_of, company, market)
);
create index if not exists universe_monthly_norm_idx on universe_monthly(norm, as_of);

-- Derived tables must not block organisation merges or renormalisation.
alter table award_events drop constraint if exists award_events_buyer_id_fkey;
alter table award_event_dates drop constraint if exists award_event_dates_source_notice_id_fkey;
