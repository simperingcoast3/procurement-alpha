"""Event-study arithmetic and timing on SYNTHETIC prices with known injected effects."""
import numpy as np
import pandas as pd
import pytest

from pa.research.event_study import Panel, dedupe_events, holm, placebo_events, run, summarise


def synth(n_days=400, n_sec=40, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2018-01-01", periods=n_days)
    rows = []
    for s in range(n_sec):
        px = 100.0
        for d in dates:
            o = px * (1 + rng.normal(0, 0.002))
            c = o * (1 + rng.normal(0, 0.01))
            rows.append((f"S{s}", d, o, c, 1e6))
            px = c
    return pd.DataFrame(rows, columns=["security", "date", "open", "close", "volume"]), dates


def inject(prices, sec, start, end, daily):
    """Multiply open and close of `sec` from day index `start` by a compounding daily drift."""
    p = prices.copy()
    m = p.security == sec
    dates = sorted(p.loc[m, "date"].unique())
    for k, d in enumerate(dates):
        if k >= start:
            f = (1 + daily) ** (min(k, end) - start + 1)
            fo = (1 + daily) ** (min(k, end) - start) if k <= end else f
            p.loc[m & (p.date == d), "close"] *= f
            p.loc[m & (p.date == d), "open"] *= fo
    return p


def everyone(e, i):
    return [f"S{s}" for s in range(40)]


def test_entry_is_next_trading_day_open_and_no_lookahead():
    prices, dates = synth()
    # a 10% jump on the publication day itself (day 199) must NOT be captured: we only enter on day 200's open
    p = prices.copy()
    m = (p.security == "S0") & (p.date >= dates[199])
    p.loc[m & (p.date == dates[199]), "close"] *= 1.10
    p.loc[m & (p.date > dates[199]), ["open", "close"]] *= 1.10
    panel = Panel.from_prices(p)
    ev = pd.DataFrame([{"event_id": 1, "security": "S0", "public_date": dates[199]}])
    out = run(ev, panel, everyone, horizons=(1, 20), min_median_value=0, min_price=0)
    assert out.loc[0, "entry_date"] == dates[200]
    assert abs(out.loc[0, "ar_20"]) < 0.08      # the jump is in the pre-entry window, not the result
    assert out.loc[0, "ar_pre60"] > 0.05


def test_injected_drift_is_recovered():
    prices, dates = synth()
    p = inject(prices, "S1", 200, 219, 0.005)  # +0.5%/day for 20 days from the entry day
    panel = Panel.from_prices(p)
    ev = pd.DataFrame([{"event_id": 1, "security": "S1", "public_date": dates[199]}])
    out = run(ev, panel, everyone, horizons=(20,), min_median_value=0, min_price=0)
    assert out.loc[0, "ar_20"] == pytest.approx(1.005 ** 20 - 1, abs=0.06)


def test_delisting_uses_last_price_and_delist_return():
    prices, dates = synth()
    p = prices[~((prices.security == "S2") & (prices.date > dates[205]))]
    panel = Panel.from_prices(p, delist_return={"S2": -1.0})
    ev = pd.DataFrame([{"event_id": 1, "security": "S2", "public_date": dates[199]}])
    out = run(ev, panel, everyone, horizons=(20,), min_median_value=0, min_price=0)
    assert out.loc[0, "ret_20"] == pytest.approx(-1.0)


def test_one_event_per_security_per_window():
    prices, dates = synth()
    panel = Panel.from_prices(prices)
    ev = pd.DataFrame([{"event_id": 1, "security": "S3", "public_date": dates[100]},
                       {"event_id": 2, "security": "S3", "public_date": dates[105]},
                       {"event_id": 3, "security": "S3", "public_date": dates[130]}])
    out = dedupe_events(ev, panel, gap=20)
    assert list(out.event_id) == [1, 3] and out.iloc[0].merged_events == [2]


def test_liquidity_filter_excludes_thin_stocks():
    prices, dates = synth()
    prices.loc[prices.security == "S4", "volume"] = 1
    panel = Panel.from_prices(prices)
    assert not panel.liquid("S4", 200, 5000 * 100, 1.0) and panel.liquid("S5", 200, 5000 * 100, 1.0)


def test_statistics_no_effect_vs_effect():
    rng = np.random.default_rng(3)
    null = pd.Series(rng.normal(0, 0.05, 500))
    eff = pd.Series(rng.normal(0.02, 0.05, 500))
    months = pd.Series(np.repeat(np.arange(50), 10))
    firms = pd.Series(np.tile(np.arange(100), 5))
    s0, s1 = summarise(null, months, firms, n_boot=300), summarise(eff, months, firms, n_boot=300)
    assert s0["p_two_sided"] > 0.01 and s1["p_two_sided"] < 0.001
    assert s1["ci95"][0] > 0 and s1["se_method"] == "two-way clustered"


def test_holm():
    adj = holm({"H1": 0.01, "H2": 0.04, "H3": 0.03})
    assert adj["H1"] == pytest.approx(0.03) and adj["H3"] == pytest.approx(0.06) and adj["H2"] == pytest.approx(0.06)


def test_placebo_dates_avoid_real_events():
    prices, dates = synth()
    panel = Panel.from_prices(prices)
    ev = pd.DataFrame([{"event_id": 1, "security": "S6", "public_date": dates[200]}])
    pl = placebo_events(ev, panel, n_per_event=5)
    idx = [panel.entry_index(d) for d in pl.public_date]
    assert len(pl) == 5 and all(abs(i - 201) >= 20 for i in idx)
