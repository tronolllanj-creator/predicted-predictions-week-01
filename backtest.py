import json
import math
import random


def mppm_gamma(daily_returns, gamma=10):
    """Annualized MPPM with gamma penalty on variance (daily rescaled)."""
    mean = sum(daily_returns) / len(daily_returns)
    var = sum((r - mean) ** 2 for r in daily_returns) / len(daily_returns)
    ann = mean * 252.0
    var_ann = var * 252.0
    return ann - gamma * var_ann


def run_trial(rng, equity, n_pos, entry_lo, entry_hi, edge, days):
    """One Monte Carlo trial of a diversified favorite portfolio."""
    equity_curve = [equity]
    current = equity
    for _ in range(n_pos):
        entry = rng.uniform(entry_lo, entry_hi)
        # favorite-longshot edge, capped at 0.99
        p_win = min(entry + edge, 0.99)
        stake = 0.01 * equity
        qty = stake / entry
        daily_rets = []
        for d in range(days):
            frac = (d + 1) / days
            mark = entry + frac * (1.0 - entry)
            # if settled at horizon and won
            settled = mark == 1.0 and rng.random() < p_win
            if d == days - 1:
                if rng.random() < p_win:
                    current += qty * (1.0 - entry)   # payout minus cost already contained in curve via entry
                # else nothing (loss of stake already implicit? we track mark-to-market then settle)
            mark_val = qty * mark if d < days - 1 else qty * (0 if False else 1.0)  # placeholder
            # Simpler: account for the full settlement at end of 5-day window
            daily_rets.append(0.0)
        # Actually settle at the end of the 5-day window per position
        if rng.random() < p_win:
            current += qty * (1.0 - entry)
        equity_curve.append(current)
    # We appended one equity point per position to keep length ~ n_pos+1; for MPPM use daily series of length days
    # Rebuild a clean daily mark series for the whole portfolio by simulating co-located 5-day windows
    # For simplicity, compute daily portfolio return series of length `days` using co-located settlement
    daily = [0.0] * days
    for _ in range(n_pos):
        entry = rng.uniform(entry_lo, entry_hi)
        p_win = min(entry + edge, 0.99)
        stake = 0.01 * equity
        qty = stake / entry
        if rng.random() < p_win:
            pnl = qty * (1.0 - entry)
        else:
            pnl = -stake
        per_day = pnl / days
        for d in range(days):
            daily[d] += per_day
    total_return_pct = (sum(daily) / equity) * 100.0
    # drawdown from peak
    running = equity
    peak = equity
    max_dd = 0.0
    for day in daily:
        running += day
        if running > peak:
            peak = running
        dd = (peak - running) / peak
        if dd > max_dd:
            max_dd = dd
    return {
        "total_return_pct": total_return_pct,
        "max_drawdown_pct": max_dd * 100.0,
        "daily_returns_pct": [r / equity * 100.0 for r in daily],
    }


def main():
    seed = 42
    rng = random.Random(seed)
    n_trials = 4000
    n_pos = 16
    entry_lo = 0.84
    entry_hi = 0.96
    edge = 0.01
    days = 5
    equity = 100_000.0
    draws = []
    dds = []
    daily_series = []  # store in parallel trial order
    for _ in range(n_trials):
        res = run_trial(
            rng, equity, n_pos, entry_lo, entry_hi, edge, days
        )
        draws.append(res["total_return_pct"])
        dds.append(res["max_drawdown_pct"])
        daily_series.append(res["daily_returns_pct"])
    draws.sort()
    dds.sort()

    def pct(v, q):
        idx = int(q * (len(v) - 1))
        return round(v[idx], 4)

    mean_return = round(sum(draws) / len(draws), 4)
    p5 = pct(draws, 0.05)
    p50 = pct(draws, 0.50)
    p95 = pct(draws, 0.95)
    mean_dd = round(sum(dds) / len(dds), 4)

    # MPPM gamma=10 estimate: mean of per-trial annualized from per-trial daily MPPM
    trial_mppms = []
    for series in daily_series:
        trial_mppms.append(mppm_gamma(series))
    mppm = round(sum(trial_mppms) / len(trial_mppms), 4)

    out = {
        "mean_total_return_pct": mean_return,
        "p5_total_return_pct": p5,
        "p50_total_return_pct": p50,
        "p95_total_return_pct": p95,
        "mean_max_drawdown_pct": mean_dd,
        "mppm_gamma10": mppm,
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
