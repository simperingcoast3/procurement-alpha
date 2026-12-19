# Procurement Alpha

Investment research platform that tests whether public procurement data predicts small-cap share
performance. Phase 1 (this code): UK procurement ingestion, a versioned historical database, and a
supplier-to-listed-company matching engine.

## What works today
| Component | Status |
|---|---|
| Find a Tender (OCDS API) ingestion: planning, tender, award, contract notices | tested on live data |
| Contracts Finder (OCDS API) ingestion | tested on live data |
| Raw document archive with source URL, publication date, retrieval date, version history | tested |
| Normalised lifecycle tables: processes, notices, awards, suppliers, contract end dates, frameworks | tested |
| London Stock Exchange universe (Main Market + AIM, from the official monthly instrument list) | loaded |
| Matching engine (Companies House number, ownership chain, exact name, name family, fuzzy) | tested |
| Companies House ownership-chain resolver | built, needs API key |
| Scheduled ingestion (GitHub Actions, every 6 hours) | built, needs GitHub + Supabase |

## Research-integrity rules built into the data model
- Raw documents are never overwritten. A changed notice is stored as a new version.
- Every company match records its method and whether it is a **fact** (registry number, ownership
  register) or an **inference** (name similarity). Name-only matches are never "confirmed".
- When Companies House ownership data contradicts a name match, the match is rejected and the
  evidence is recorded.
- Award values are stored as published. Framework agreements are flagged: their values are ceilings
  shared across suppliers, not revenue.
- Delisted issuers are kept and marked inactive (survivorship bias).

## Running it
```
cd pipeline
pip install -r requirements.txt
export DATABASE_URL=postgresql://...      # local Postgres or Supabase
python -m pa.cli migrate
python -m pa.cli backfill fts --from 2026-12-01T00:00:00 --to 2026-12-15T00:00:00
python -m pa.cli backfill cf  --from 2026-12-01T00:00:00 --to 2026-12-15T00:00:00
python -m pa.cli refresh-issuers          # downloads and loads the latest LSE list
python -m pa.cli ownership                # needs COMPANIES_HOUSE_API_KEY
python -m pa.cli match
python -m pa.cli stats
python -m pytest -q tests
```

## Data sources and licences
- Find a Tender, Contracts Finder: Open Government Licence v3.0 (stated in each API response).
- London Stock Exchange instrument list: free public download, docs.londonstockexchange.com/reports/instruments.
  Historic monthly issuer archives are also published (used later for point-in-time universes).
- Companies House: free public API, key required.

See docs/SETUP.md for accounts and keys.
