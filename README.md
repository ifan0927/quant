# Taiwan Stock Quantitative Trading System

A quantitative stock selection and portfolio tracking system for Taiwan equities, based on Joel Greenblatt's Magic Formula combined with a momentum overlay strategy.

> **Portfolio note:** This system is a satellite strategy on top of a core 0050 + US ETF position. Monthly investment of ~5,000–10,000 NTD.

---

## Architecture

```
quant_trading/              ← workspace root
├── quant.db                ← shared SQLite database
├── .env                    ← API tokens and config
├── .venv/                  ← Python virtual environment
├── logs/                   ← runtime logs
│   ├── daily.log
│   └── bot.log
│
├── quant_trading/          ← research engine
│   ├── data/
│   │   ├── database.py     ← all SQL operations
│   │   └── fetcher.py      ← FinMind API → DB
│   ├── strategy/
│   │   ├── magic_formula.py  ← MF ranking logic (pure computation)
│   │   └── momentum.py       ← momentum selection logic (pure computation)
│   ├── runners/
│   │   ├── mf.py           ← run MF ranking → write signals table
│   │   └── momentum.py     ← run momentum selection → write signals table
│   ├── scheduler/
│   │   └── daily.py        ← daily job (triggered by launchd)
│   ├── backtest.py         ← backtesting engine (no vectorbt dependency)
│   ├── main.py             ← backtest entry point
│   └── cli.py              ← unified CLI
│
└── quant_bot/              ← Discord trading assistant
    ├── bot.py              ← Discord bot + slash commands
    ├── db.py               ← DB layer for bot (reads quant.db)
    └── .env                ← Discord tokens
```

---

## Database Schema

### Managed by `quant_trading`

| Table | Description |
|-------|-------------|
| `stock_info` | Stock metadata (name, industry, type) |
| `stock_price` | Daily OHLCV data |
| `financial_data` | Income statement + balance sheet (quarterly) |
| `fetch_log` | API fetch history |
| `signals` | Strategy signals: `mf_rank` (annual) and `momentum` (monthly) |

### Managed by `quant_bot`

| Table | Description |
|-------|-------------|
| `holdings` | Current positions with average cost |
| `transactions` | Full buy/sell history with realized P&L |
| `bot_state` | Internal state (e.g., last notification date) |

---

## Setup

### 1. Environment

```bash
python -m venv .venv
.venv/bin/pip install -r quant_trading/requirements.txt
.venv/bin/pip install -r quant_bot/requirements.txt
```

### 2. `.env` (workspace root)

```
API_TOKEN=<FinMind JWT token>
API_TIER=free          # free=600req/hr (6s delay) | paid=1800req/hr (2s delay)
```

### 3. `quant_bot/.env`

```
DISCORD_TOKEN=<bot token>
GUILD_ID=<your private server ID>
OWNER_USER_ID=<your Discord user ID>   # bot will DM you directly
NOTIFY_CHANNEL_ID=                     # leave blank if using DM
```

### 4. First-time data fetch (run once, takes ~6–8 hours on free tier)

```bash
cd quant_trading
python cli.py fetch taiwan_stock_info
python cli.py fetch taiwan_stock_daily --start 2015-01-01
python cli.py fetch taiwan_stock_financial_statement --start 2015-01-01
python cli.py fetch taiwan_stock_balance_sheet --start 2015-01-01
```

### 5. Start automation

```bash
launchctl load ~/Library/LaunchAgents/com.quant.daily.plist   # daily data + signals
launchctl load ~/Library/LaunchAgents/com.quant.bot.plist     # Discord bot
```

---

## CLI Reference (`quant_trading/cli.py`)

```bash
# Data management
python cli.py list                            # show last fetch status
python cli.py fetch taiwan_stock_daily        # incremental price update
python cli.py fetch all --start 2015-01-01    # full historical fetch

# Signal generation
python cli.py signal mf                       # run MF ranking → signals table
python cli.py signal mf --top-n 50           # quality universe size (default 50)
python cli.py signal momentum                 # run momentum top5 → signals table
python cli.py signal momentum --top-n 5      # number of picks (default 5)
python cli.py signal list                     # view latest signals
```

---

## Discord Bot Commands (`quant_bot/`)

| Command | Description |
|---------|-------------|
| `/signals` | Show latest momentum picks |
| `/buy [stock] [price] [qty]` | Record a purchase, updates average cost |
| `/sell [stock] [price] [qty]` | Record a sale, calculates realized P&L |
| `/holdings` | Current positions with unrealized P&L |
| `/pnl` | P&L summary (unrealized + realized) |

**Fee structure built-in:** 0.1425% × 28折 (0.04%) buy / 0.04% + 0.3% tax sell

---

## Automation Schedule

The launchd job (`com.quant.daily`) runs every weekday at 15:00 (Taiwan time) and automatically decides what to do:

| Trigger | Action |
|---------|--------|
| Every weekday | Fetch latest prices for quality universe stocks (~50 stocks, ~5 min) |
| Last trading day of month | Run momentum signal → write to DB → Discord DM notification |
| April 1 | Fetch new financial data + run MF ranking → Discord DM notification |

---

## Backtest Results (2015–2026, reference)

| Strategy | Total Return | Annual Return | Sharpe | Max Drawdown |
|----------|-------------|---------------|--------|--------------|
| MF top20, no stop-loss | ~565% | ~19% | 0.83 | -60% |
| MF top20, SL-20%/TP+50% | ~86% | ~6% | 0.53 | -33% |
| TAIEX benchmark | ~262% | ~13% | — | — |

> Stop-loss hurts performance — many positions recover after hitting -20%. The no-stop-loss version is preferred.

**IS/OOS validation (in-sample 2015–2020, out-of-sample 2021–2026):**

| Strategy | IS Annual | IS Sharpe | OOS Annual | OOS Sharpe |
|----------|-----------|-----------|------------|------------|
| MF top20 | 16.6% | 0.82 | 23.2% | 0.87 |
| MF-top30 + momentum-top5 | 14.8% | 0.61 | 29.2% | 0.84 |

---

## Maintenance

### FinMind API Token Renewal

The JWT token in `.env` expires periodically. When `python cli.py fetch` starts failing with auth errors:

1. Log in at [finmindtrade.com](https://finmindtrade.com)
2. Go to API → Generate Token
3. Update `API_TOKEN` in `.env` (workspace root)
4. Restart daily scheduler: `launchctl stop com.quant.daily && launchctl start com.quant.daily`

### April 1 — Annual Update (Automated)

`daily.py` handles this automatically on April 1:
- Fetches new financial data (balance sheet + income statement)
- Runs MF ranking
- Writes new `mf_rank` signals
- Sends Discord DM notification

**First-time only (before April 1, 2026):** Run manually once to establish the quality universe:
```bash
cd quant_trading
python cli.py signal mf
```

### Monthly End — Signal Update (Automated)

`daily.py` detects the last trading day of each month and:
- Runs momentum selection from the quality universe
- Writes new `momentum` signals
- Sends Discord DM notification

No manual action required.

### Adding a New Strategy

1. Add `strategy/<new_strategy>.py` — pure computation, no DB/IO
2. Add `runners/<new_strategy>.py` — orchestration: read DB → compute → write signals
3. Add `python cli.py signal <new_strategy>` in `cli.py`
4. Optionally add auto-trigger logic in `scheduler/daily.py`
