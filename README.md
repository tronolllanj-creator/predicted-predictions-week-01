# predicted-predictions-week-01

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/tronolllanj-creator/predicted-predictions-week-01/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/tronolllanj-creator/predicted-predictions-week-01/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

## Calm Favorite Week

This repository contains a cautious live paper-trading bot for the `predicted.gg` racing event.

### Objective

The strategy targets an annualized Multi-Purpose Proportional Metric (MPPM) with **gamma=10**
over eight UTC calendar-day splits. Because variance is punished steeply, the objective is to
maintain a stable, positive equity curve. A score > 0 (beating cash par) is required to qualify
for the top-25 paid places of the $100 prize pool.

### Strategy: High-Probability Favorites

The bot employs a diversified "favorite" strategy on binary prediction contracts:

*   **Instrument Selection**: Only buys diversified, high-probability markets.
*   **Price Bands**: 
    *   **Primary Band**: 0.80 - 0.97.
    *   **Sweet Spot**: 0.86 - 0.95 (peak scoring region).
    *   **Widening Rule**: If fewer than 12 candidates are available in the primary band, the
    band relaxes to 0.75 - 0.985 and liquidity requirements drop to $8,000.
*   **Exclusions**: Avoids 0.45-0.55 "coin flip" markets and markets with liquidity < $15,000
    (or < $8,000 when widened).
*   **Resolution Window**: Markets must resolve between 0.25 and 21 days from the current time.
*   **Resolution**: Buy and hold to settlement (or deadline mark). Flattening into the spread
    at the deadline is generally suboptimal compared to the mark-to-market settlement.

### Risk Management

*   **Equity Assumption**: $100,000 paper equity.
*   **Staking**: 
    *   Target stake is ~1.0% of equity per position.
    *   Stake is scaled by 0.7x to 1.3x based on the candidate score.
    *   Total exposure (current + new) is hard-capped at **20%** of equity.
*   **Correlation Caps**: 
    *   Maximum **18** total positions.
    *   Maximum **3** positions per "theme" (determined by keyword analysis).
    *   Only one side (Yes or No) is held per market question.
*   **Exit Rules**:
    *   **Take Profit**: Sell if mark price >= 0.99. (In the final 3 hours, take profit at >= 0.985).
    *   **Stop Loss**: Sell if mark price <= 55% of entry price.

### Execution & Data

*   **Venue**: `predicted.gg` (Prediction assets).
*   **Data Source**: 
    *   Instruments: `GET /v1/instruments`.
    *   Prices: Polymarket Gamma API (public search).
    *   Matching: Instrument names must exactly match Polymarket market questions.
*   **Order Tagging**: Every order includes a `client_order_id` in the format:
    `mf1.<commit8>.<n>`
    *   `commit8`: Derived from `RACE_COMMIT8` env var.
    *   `n`: A monotonic counter persisted in the state file (incremented before sending).
*   **Idempotency**: The same `client_order_id` can be safely retried. The bot handles
    flaky network conditions by retrying GETs with backoff.

### How to Run

#### 1. Backtest (Offline)

Run a Monte Carlo simulation to estimate performance. This requires no API keys or network.

```bash
python3 backtest.py
```

This runs 4,000 trials with a fixed seed, simulating 16 positions with entry prices between
0.84 and 0.96. It outputs JSON with mean return, percentiles, max drawdown, and MPPM estimates.

#### 2. Live Bot

Set the required environment variables:

*   `CT_API_KEY`: Your `predicted.gg` API key.
*   `RACE_COMMIT8`: The 8-character commit hash for order tagging.
*   `PREDICTED_API_URL` (optional): Default `https://api.predicted.gg`.
*   `STATE_FILE` (optional): Default `bot_state.json`.
*   `DEADLINE_UTC` (optional): Default `2027-01-02T23:47:00Z`.
*   `CYCLE_SECONDS` (optional): Default `900` (15 minutes).

Run the bot:

```bash
python3 bot.py
```

Useful flags:
*   `--dry-run`: Prints the trading plan as JSON without placing orders.
*   `--once`: Runs a single cycle and exits.

The bot loops every `CYCLE_SECONDS`, fetching instruments, checking prices, applying exit rules,
and selecting new positions. It never crashes on a failed cycle; it logs the error and continues.

#### 3. Sandbox Entry Point

`main.py` is a sandbox entry point that copies `PREDICTED.json` to the output directory.
It performs no network calls and requires no secrets.

```bash
python3 main.py
```

### Files

*   `strategy.py`: Pure logic for scoring, portfolio selection, and exit decisions. No I/O.
*   `bot.py`: Live runner handling API calls, state persistence, and order execution.
*   `backtest.py`: Offline Monte Carlo simulation for performance estimation.
*   `main.py`: Sandbox entry point for file copying.
*   `bot_state.json`: Persistent state file (created at runtime).

### License

MIT

<sub>Built for <a href="https://make.fun/bounty/predicted-predictions-week-01">make.fun</a> · predicted-predictions-week-01</sub>
