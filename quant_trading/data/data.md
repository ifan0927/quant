# Data Layer

Handles all database operations and FinMind API fetching. No strategy logic lives here.

## Design Principle

Raw data and computed results are strictly separated:
- `fetcher.py` — API → DB only, no computation
- `database.py` — all SQL operations, no business logic
- Strategy layer reads raw data and computes its own metrics

This means adding a new strategy never requires re-fetching data.

---

## Database Schema

### `stock_info`
| Column | Description |
|--------|-------------|
| `stock_id` | PK |
| `stock_name` | |
| `industry_category` | Used to exclude financials, ETFs |
| `type` | `twse` / `tpex` / `emerging` |
| `date` | |

### `stock_price`
| Column | Description |
|--------|-------------|
| `stock_id`, `date` | PK |
| `open`, `max`, `min`, `close` | |
| `Trading_Volume` | Shares traded |
| `Trading_money` | NTD amount |
| `Trading_turnover` | Number of trades |
| `spread` | Price change |

### `financial_data`
| Column | Description |
|--------|-------------|
| `stock_id`, `date`, `type`, `source` | PK |
| `value` | Numeric value |
| `origin_name` | Original Chinese field name |
| `source` | `financial_statement` or `balance_sheet` |

Income statement and balance sheet share one table, distinguished by `source`.

### `signals`
| Column | Description |
|--------|-------------|
| `date` | Signal generation date |
| `type` | `mf_rank` (annual) or `momentum` (monthly) |
| `stock_id` | |
| `rank` | Rank within signal type |
| `created_at` | |

Written by `runners/`, read by `quant_bot`.

### `fetch_log`
Tracks every API fetch attempt. Used to infer the next incremental start date automatically.

---

## CLI Usage

```bash
# From quant_trading/
python cli.py list                                          # fetch status
python cli.py fetch taiwan_stock_daily                     # incremental (auto start date)
python cli.py fetch taiwan_stock_daily --start 2015-01-01  # force start date
python cli.py fetch all --start 2015-01-01                 # fetch everything
```

## Programmatic Usage

```python
from data.database import Database

db = Database()

# Eligible stocks (excludes financials, ETFs, tpex, emerging)
stock_ids = db.get_stock_info(
    exclude_types=["tpex", "emerging"],
    exclude_industries=["金融保險", "ETF", ...]
)["stock_id"].tolist()

# Price data
price_df = db.get_stock_price(stock_ids=["2330"], start_date="2020-01-01")

# Financial data
income_df = db.get_financial_data(source="financial_statement", start_date="2020-01-01")
balance_df = db.get_financial_data(source="balance_sheet", start_date="2020-01-01")

# Signals
db.write_signals("2026-04-01", "mf_rank", [{"stock_id": "2330", "rank": 1}, ...])
df = db.get_signals(signal_type="mf_rank", date="2026-04-01")
```

---

## Notes

- All writes use `INSERT OR REPLACE` — safe to re-run, no duplicates
- `API_TIER=free` in `.env` → 6s request delay (600 req/hr limit)
- `API_TIER=paid` → 2s delay (1800 req/hr)
- `fetcher.fetch("taiwan_stock_daily", stock_ids=[...])` — fetches only specified stocks (used by daily scheduler for quality universe updates)
