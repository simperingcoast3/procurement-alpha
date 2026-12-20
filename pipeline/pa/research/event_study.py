"""Event-study engine: abnormal returns after procurement award events, with point-in-time rules.

Nothing here produces a finding by itself; it needs real price data. Tests use synthetic prices with a
known injected effect to prove the arithmetic and the timing rules.

Timing rules (pre-registered, see docs/PREREGISTRATION.md):
- An event becomes tradable on the first trading day strictly AFTER the London calendar date of its first
  public notice (day E). Entry is at the OPEN of day E. No price formed before publication is used.
- An h-day holding return runs from the open of E to the close of day E+h-1, on a total-return basis
  (dividends reinvested), so h=1 means "bought at the open, valued at that day's close".
- The benchmark for each event is an equal-weighted, buy-and-hold portfolio of comparison stocks measured
  over exactly the same open-to-close window, so overnight moves are treated identically.
- Pre-event window: close of E-61 to close of E-1 (60 trading days), to see whether prices moved first.
- If a stock stops trading before the exit day, the position is closed at its last close, adjusted by a
  supplied delisting return when known (e.g. -100% for insolvency with no recovery).

Inputs (pandas):
  prices: columns [security, date, open, close, volume] plus optional tr_factor (cumulative dividend
          reinvestment factor; 1.0 if absent). Prices in one currency unit (pence for LSE).
  events: columns [event_id, security, public_date] plus any attributes for segmentation.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

HORIZONS = (1, 3, 5, 10, 20, 60, 120, 250)


@dataclass
class Panel:
    """Prices pivoted to (date x security) arrays on one trading calendar."""
    dates: pd.DatetimeIndex
    open: pd.DataFrame
    close: pd.DataFrame          # total-return close (close x tr_factor)
    open_tr: pd.DataFrame        # total-return open
    value_traded: pd.DataFrame
    delist_return: dict

    @classmethod
    def from_prices(cls, prices: pd.DataFrame, delist_return: dict | None = None) -> "Panel":
        p = prices.copy()
        p["date"] = pd.to_datetime(p["date"])
        if "tr_factor" not in p:
            p["tr_factor"] = 1.0
        p["close_tr"] = p["close"] * p["tr_factor"]
        p["open_tr"] = p["open"] * p["tr_factor"]
        p["vt"] = p["close"] * p["volume"]
        piv = lambda c: p.pivot_table(index="date", columns="security", values=c, aggfunc="last").sort_index()
        close = piv("close_tr")
        return cls(close.index, piv("open").reindex(close.index), close, piv("open_tr").reindex(close.index),
                   piv("vt").reindex(close.index), delist_return or {})

    def entry_index(self, public_date) -> int | None:
        """Index of the first trading day strictly after the publication date."""
        i = self.dates.searchsorted(pd.Timestamp(public_date).normalize(), side="right")
        return int(i) if i < len(self.dates) else None

    def window_return(self, sec, i_entry: int, h: int) -> float | None:
        """Open of day i_entry to close of day i_entry+h-1 (total return). Handles delisting."""
        if sec not in self.close.columns:
            return None
        o = self.open_tr.iat[i_entry, self.close.columns.get_loc(sec)]
        if not np.isfinite(o) or o <= 0:
            return None
        col = self.close[sec].iloc[i_entry:i_entry + h]
        if len(col) < h and i_entry + h > len(self.dates):
            return None                                    # window runs past the end of the data
        last_valid = col.last_valid_index()
        if last_valid is None:
            return None
        r = col.loc[last_valid] / o - 1
        if last_valid != col.index[-1]:                    # stopped trading inside the window
            later = self.close[sec].iloc[i_entry + h:]
            if later.notna().any():                        # suspension inside the window: value at last traded price
                return float(r)
            r = (1 + r) * (1 + self.delist_return.get(sec, 0.0)) - 1
        return float(r)

    def close_return(self, sec, i_from: int, i_to: int) -> float | None:
        if sec not in self.close.columns or i_from < 0:
            return None
        a, b = self.close[sec].iat[i_from], self.close[sec].iat[i_to]
        return float(b / a - 1) if np.isfinite(a) and np.isfinite(b) and a > 0 else None

    def liquid(self, sec, i_entry: int, min_median_value: float, min_price: float, lookback: int = 60) -> bool:
        if sec not in self.close.columns or i_entry < lookback:
            return False
        vt = self.value_traded[sec].iloc[i_entry - lookback:i_entry]
        px = self.open[sec].iat[i_entry]
        return bool(np.nanmedian(vt.fillna(0).values) >= min_median_value and np.isfinite(px) and px >= min_price)


def dedupe_events(events: pd.DataFrame, panel: Panel, gap: int = 20) -> pd.DataFrame:
    """Keep one event per security per `gap` trading days (the first). Later ones are recorded as merged."""
    ev = events.copy()
    ev["i_entry"] = [panel.entry_index(d) for d in ev["public_date"]]
    ev = ev.dropna(subset=["i_entry"]).astype({"i_entry": int}).sort_values(["security", "i_entry", "event_id"])
    keep, merged = [], {}
    for sec, g in ev.groupby("security", sort=False):
        last = None
        for idx, row in g.iterrows():
            if last is None or row.i_entry - last[1] >= gap:
                keep.append(idx)
                last = (row.event_id, row.i_entry)
            else:
                merged.setdefault(last[0], []).append(row.event_id)
    out = ev.loc[keep].copy()
    out["merged_events"] = out["event_id"].map(lambda e: merged.get(e, []))
    return out


def run(events: pd.DataFrame, panel: Panel, comparison: callable, horizons=HORIZONS,
        min_median_value: float = 5000 * 100, min_price: float = 1.0, gap: int = 20) -> pd.DataFrame:
    """One row per (kept) event with raw, benchmark and abnormal returns at every horizon.

    comparison(event_row, i_entry) -> list of securities forming that event's benchmark (point-in-time,
    excluding the event security). Defaults for LSE in pence: 5,000 GBP median daily value, 1p price.
    """
    ev = dedupe_events(events, panel, gap)
    rows = []
    for _, e in ev.iterrows():
        i = int(e.i_entry)
        rec = e.to_dict()
        rec["entry_date"] = panel.dates[i]
        rec["liquid"] = panel.liquid(e.security, i, min_median_value, min_price)
        peers = [s for s in comparison(e, i) if s != e.security and panel.liquid(s, i, min_median_value, min_price)]
        rec["n_peers"] = len(peers)
        for h in horizons:
            r = panel.window_return(e.security, i, h)
            pr = [x for x in (panel.window_return(s, i, h) for s in peers) if x is not None]
            b = float(np.mean(pr)) if pr else None
            rec[f"ret_{h}"], rec[f"bench_{h}"] = r, b
            rec[f"ar_{h}"] = (r - b) if r is not None and b is not None else None
        r_pre = panel.close_return(e.security, i - 61, i - 1)
        pre = [x for x in (panel.close_return(s, i - 61, i - 1) for s in peers) if x is not None]
        rec["ret_pre60"] = r_pre
        rec["ar_pre60"] = (r_pre - float(np.mean(pre))) if r_pre is not None and pre else None
        rows.append(rec)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- statistics

def summarise(ar: pd.Series, cluster_a: pd.Series | None = None, cluster_b: pd.Series | None = None,
              n_boot: int = 2000, seed: int = 7) -> dict:
    """Mean/median abnormal return, share positive, cluster-robust t-test and a cluster bootstrap CI."""
    import statsmodels.api as sm
    d = pd.DataFrame({"y": ar, "a": cluster_a, "b": cluster_b}).dropna(subset=["y"])
    n = len(d)
    out = {"n": n}
    if n < 2:
        return out
    y = d["y"].astype(float).values
    out.update(mean=float(y.mean()), median=float(np.median(y)), pct_positive=float((y > 0).mean()),
               std=float(y.std(ddof=1)))
    X = np.ones((n, 1))
    if cluster_a is not None and cluster_b is not None and d["a"].notna().all() and d["b"].notna().all():
        groups = np.column_stack([pd.factorize(d["a"])[0], pd.factorize(d["b"])[0]])
        fit = sm.OLS(y, X).fit(cov_type="cluster", cov_kwds={"groups": groups})
        out["se_method"] = "two-way clustered"
    elif cluster_a is not None and d["a"].notna().all():
        fit = sm.OLS(y, X).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(d["a"])[0]})
        out["se_method"] = "clustered"
    else:
        fit = sm.OLS(y, X).fit()
        out["se_method"] = "iid"
    out.update(se=float(fit.bse[0]), t=float(fit.tvalues[0]), p_two_sided=float(fit.pvalues[0]))
    # cluster bootstrap on the first clustering dimension (or events if none)
    rng = np.random.default_rng(seed)
    keys = d["a"].values if cluster_a is not None and d["a"].notna().all() else np.arange(n)
    uniq = pd.unique(keys)
    idx = {k: np.where(keys == k)[0] for k in uniq}
    means = []
    for _ in range(n_boot):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        means.append(y[np.concatenate([idx[k] for k in pick])].mean())
    out["ci95"] = [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]
    return out


def holm(pvalues: dict) -> dict:
    """Holm-Bonferroni adjusted p-values for a family of tests."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m, running, out = len(items), 0.0, {}
    for k, (name, p) in enumerate(items):
        running = max(running, min(1.0, (m - k) * p))
        out[name] = running
    return out


def placebo_events(events: pd.DataFrame, panel: Panel, n_per_event: int = 1, exclude_days: int = 20,
                   seed: int = 11) -> pd.DataFrame:
    """Random non-event dates for the same securities, at least `exclude_days` trading days from any real event."""
    rng = np.random.default_rng(seed)
    real = {}
    for _, e in events.iterrows():
        i = panel.entry_index(e.public_date)
        if i is not None:
            real.setdefault(e.security, []).append(i)
    rows = []
    lo, hi = 61, len(panel.dates) - 1
    for sec, idxs in real.items():
        for k in range(len(idxs) * n_per_event):
            for _ in range(50):
                j = int(rng.integers(lo, hi))
                if all(abs(j - x) >= exclude_days for x in idxs):
                    rows.append({"event_id": f"placebo-{sec}-{k}", "security": sec,
                                 "public_date": panel.dates[j - 1]})
                    break
    return pd.DataFrame(rows)
