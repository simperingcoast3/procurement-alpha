# Pre-registration: do UK government contract awards predict abnormal share returns?

Frozen 20 December 2026, before any share-price data was obtained. Changes after prices are loaded must be
recorded below with a date and reason, and anything changed is reported as exploratory.

## Hypotheses (confirmatory)

- **H1.** The mean 20-trading-day abnormal return after the first public notice of an award is greater than zero.
- **H3.** The mean 20-day abnormal return is larger for issuers with month-end market cap below £250m than above.
- **H2.** The 20-day abnormal return increases with annualised award value divided by the issuer's revenue in its
  last accounts filed before the event (tested once revenue data is loaded; not before).

All other hypotheses (H4–H14), horizons (1, 3, 5, 10, 60, 120, 250 days) and segments are exploratory.

## Events

- Source: `award_events` (pa/events.py). `event_kind = 'new_award'`, `duplicate_of is null`,
  `stage_reached in ('awarded', 'contract_signed')`. Framework places and modifications excluded.
- Supplier linked to an LSE issuer listed in the month-end universe before the event, by Companies House number
  or a majority-owned (over 50% at every step) parent chain valid on the award date. Name-only links excluded.
- Event date: `first_public_at` (earliest notice held). Sensitivity: `claimed_public_at`.
- One event per issuer per 20 trading days; later awards in the window are merged into the first.

## Returns

- Entry at the opening price of the first trading day after the London calendar date of publication.
- h-day return: open of entry day to close of day h, total return.
- Benchmark: equal-weighted buy-and-hold portfolio of all other issuers in the same market-cap decile of the
  prior month-end LSE universe (delisted companies included), same window.
- Filters: price at least 1p at entry; median daily value traded at least £5,000 over the prior 60 days.
- Delisted during the window: last close, then the known delisting return; −100% for insolvency with no
  distribution.

## Inference

- OLS on a constant, standard errors clustered two ways (issuer and calendar month).
- Cluster bootstrap 95% interval (2,000 draws, resampling calendar months).
- Holm correction across H1, H2, H3. Significance: adjusted p < 0.05.
- Economic significance threshold: after estimated round-trip costs (spread estimate plus 0.5% stamp duty on
  Main Market purchases, none on AIM), mean abnormal return must exceed zero.

## Data split

- Study period: events first published 1 January 2016 to 31 December 2022.
- Holdout: 1 January 2023 onward. Not opened until the strategy is frozen; opened once.

## Controls

- Placebo: same issuers, random dates at least 20 trading days from any real event; must show no effect.
- Matched controls: non-winning issuers in the same size decile and ICB industry.

## Amendments

None yet.
