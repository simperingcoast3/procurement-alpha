-- Procurement Alpha: core schema (phase 1)
-- PostgreSQL 15+ / Supabase compatible. Idempotent: safe to run more than once.
--
-- Design principles
--  * Every raw document we retrieve is stored unchanged in source_documents, with its
--    source URL, publication date and retrieval date. A changed document creates a new
--    version row (different content hash); nothing is overwritten.
--  * Normalised tables (notices, awards, organisations) always point back to the raw
--    document they were derived from.
--  * Company matches record HOW they were made and whether they are a documented fact
--    (e.g. Companies House number on the notice) or an inference (e.g. name similarity).

create extension if not exists pg_trgm;

-- ---------------------------------------------------------------- ingestion audit
create table if not exists ingestion_runs (
    id              bigserial primary key,
    source          text not null,                 -- 'fts' | 'cf' | ...
    window_from     timestamptz,
    window_to       timestamptz,
    started_at      timestamptz not null default now(),
    finished_at     timestamptz,
    status          text not null default 'running' check (status in ('running','succeeded','failed','partial')),
    pages_fetched   int not null default 0,
    releases_seen   int not null default 0,
    releases_new    int not null default 0,        -- new documents or new versions
    error           text,
    next_cursor     text                            -- for resuming a partial run
);

-- ---------------------------------------------------------------- raw documents (immutable)
create table if not exists source_documents (
    id               bigserial primary key,
    source           text not null,
    external_id      text not null,                -- OCDS release id
    ocid             text,
    content_sha256   text not null,
    version          int  not null,                -- 1,2,3... per (source, external_id)
    source_url       text not null,                -- URL the document was retrieved from
    human_url        text,                          -- public web page for the notice, if known
    published_at     timestamptz,                   -- publication date stated by the source
    retrieved_at     timestamptz not null default now(),
    ingestion_run_id bigint references ingestion_runs(id),
    raw              jsonb not null,
    unique (source, external_id, content_sha256),
    unique (source, external_id, version)
);
create index if not exists source_documents_ocid_idx on source_documents (ocid);
create index if not exists source_documents_published_idx on source_documents (published_at);

-- ---------------------------------------------------------------- organisations
create table if not exists organisations (
    id               bigserial primary key,
    name             text not null,               -- name as first seen
    normalised_name  text not null,
    country          text,
    postcode         text,
    companies_house_number text,                  -- from a GB-COH identifier on a notice (fact)
    is_buyer         boolean not null default false,
    is_supplier      boolean not null default false,
    first_seen_at    timestamptz not null default now()
);
create unique index if not exists organisations_ch_uidx
    on organisations (companies_house_number) where companies_house_number is not null;
create index if not exists organisations_norm_idx on organisations (normalised_name);
create index if not exists organisations_norm_trgm on organisations using gin (normalised_name gin_trgm_ops);

create table if not exists organisation_identifiers (
    organisation_id  bigint not null references organisations(id) on delete cascade,
    scheme           text not null,              -- e.g. GB-COH, GB-CHC, GB-SRS
    identifier       text not null,
    source_document_id bigint references source_documents(id),
    primary key (scheme, identifier, organisation_id)
);

create table if not exists organisation_names (      -- every name variant seen
    organisation_id  bigint not null references organisations(id) on delete cascade,
    name             text not null,
    primary key (organisation_id, name)
);

-- ---------------------------------------------------------------- procurement lifecycle
create table if not exists procurement_processes (   -- one row per OCDS ocid
    ocid             text primary key,
    source           text not null,
    title            text,
    buyer_id         bigint references organisations(id),
    latest_stage     text,
    first_published_at timestamptz,
    last_published_at  timestamptz
);

create table if not exists notices (                  -- latest normalised view of each release
    id               bigserial primary key,
    source           text not null,
    release_id       text not null,
    ocid             text not null,
    source_document_id bigint not null references source_documents(id),
    stage            text not null check (stage in ('planning','tender','award','contract','implementation','other')),
    tags             text[] not null,
    notice_type      text,                          -- e.g. UK1..UK7 / F02 / Contracts Finder type
    title            text,
    description      text,
    buyer_id         bigint references organisations(id),
    value_amount     numeric,                       -- headline / estimated value as published, NOT revenue
    value_currency   text,
    value_kind       text,                          -- 'tender_estimate' | 'award' | 'contract'
    cpv_codes        text[],
    procurement_method text,
    tender_deadline  timestamptz,
    contract_start   date,
    contract_end     date,
    published_at     timestamptz,
    human_url        text,
    unique (source, release_id)
);
create index if not exists notices_ocid_idx on notices (ocid);
create index if not exists notices_stage_idx on notices (stage, published_at desc);
create index if not exists notices_contract_end_idx on notices (contract_end);
create index if not exists notices_cpv_idx on notices using gin (cpv_codes);

create table if not exists awards (
    id               bigserial primary key,
    notice_id        bigint not null references notices(id) on delete cascade,
    ocid             text not null,
    award_id         text not null,
    status           text,
    award_date       date,
    value_amount     numeric,
    value_currency   text,
    contract_start   date,
    contract_end     date,
    unique (notice_id, award_id)
);

create table if not exists award_suppliers (
    award_id         bigint not null references awards(id) on delete cascade,
    organisation_id  bigint not null references organisations(id),
    primary key (award_id, organisation_id)
);

-- ---------------------------------------------------------------- listed companies & corporate structure
create table if not exists listed_issuers (
    id               bigserial primary key,
    name             text not null,
    normalised_name  text not null,
    ticker           text,
    exchange         text not null,                -- 'LSE' | 'NASDAQ' ...
    market_segment   text,                          -- 'MAIN MARKET' | 'AIM' ...
    isin             text,
    country_of_incorporation text,
    companies_house_number text,
    is_active        boolean not null default true, -- delisted issuers are kept (survivorship bias)
    listed_from      date,
    delisted_on      date,
    source           text not null,
    source_url       text,
    retrieved_at     timestamptz not null default now(),
    unique (exchange, isin)
);
create index if not exists listed_issuers_norm_idx on listed_issuers (normalised_name);
create index if not exists listed_issuers_ch_idx on listed_issuers (companies_house_number);

create table if not exists corporate_links (          -- subsidiary -> parent
    id               bigserial primary key,
    child_companies_house_number  text not null,
    parent_companies_house_number text,
    parent_name      text not null,
    parent_country   text,
    relationship     text not null,                -- 'psc_corporate_control' | 'annual_report_subsidiary' ...
    evidence_kind    text not null check (evidence_kind in ('fact','inference')),
    source           text not null,
    source_url       text,
    retrieved_at     timestamptz not null default now(),
    ceased_on        date,
    unique (child_companies_house_number, parent_name, relationship)
);

create table if not exists entity_matches (           -- procurement organisation -> listed issuer
    id               bigserial primary key,
    organisation_id  bigint not null references organisations(id) on delete cascade,
    issuer_id        bigint not null references listed_issuers(id) on delete cascade,
    method           text not null,                -- see pa/matching/engine.py
    relationship     text not null check (relationship in ('same_entity','subsidiary')),
    score            numeric not null,             -- 0..1
    status           text not null check (status in ('confirmed','probable','candidate','rejected')),
    evidence_kind    text not null check (evidence_kind in ('fact','inference')),
    explanation      text not null,
    path             jsonb,                         -- corporate chain used, if any
    created_at       timestamptz not null default now(),
    reviewed_at      timestamptz,
    reviewer_note    text,
    unique (organisation_id, issuer_id, method)
);
create index if not exists entity_matches_issuer_idx on entity_matches (issuer_id);

-- ---------------------------------------------------------------- convenience views
create or replace view v_awards_to_listed as
select  n.source, n.ocid, n.title, b.name as buyer, a.award_date,
        a.value_amount, a.value_currency, a.contract_start, a.contract_end,
        o.name as supplier, li.name as issuer, li.ticker, li.market_segment,
        em.relationship, em.status as match_status, em.evidence_kind, em.method, em.explanation,
        n.human_url
from awards a
join notices n          on n.id = a.notice_id
join award_suppliers s  on s.award_id = a.id
join organisations o    on o.id = s.organisation_id
join entity_matches em  on em.organisation_id = o.id and em.status <> 'rejected'
join listed_issuers li  on li.id = em.issuer_id
left join organisations b on b.id = n.buyer_id;

-- Sources occasionally emit non-standard JSON numbers (e.g. Infinity) that jsonb cannot hold.
-- Those values are stored as the strings "Infinity"/"-Infinity"/"NaN" and the row is flagged.
alter table source_documents add column if not exists raw_sanitised boolean not null default false;

-- Framework agreements: award values are ceilings shared across suppliers, not committed spend.
alter table notices add column if not exists is_framework boolean not null default false;
alter table awards  add column if not exists date_signed date;
alter table awards  add column if not exists value_source text;   -- 'award' | 'contract'

alter table listed_issuers add column if not exists icb_industry text;
alter table listed_issuers add column if not exists listing_category text;   -- e.g. 'Closed-ended investment funds'
alter table listed_issuers add column if not exists instrument_type text;    -- 'Shares' | 'Depositary receipts'

-- set when the supplier's whole Companies House ownership chain has been looked up
alter table organisations add column if not exists ownership_resolved_at timestamptz;
