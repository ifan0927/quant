# 台股魔法公式量化選股系統 - 專案摘要

> **重要：** 根目錄有 `README.md` 是這個專案的完整英文文件。
> 每次做完修改（架構、功能、回測結果）都要反映到 README.md 上。

---

## 你是誰

26歲台灣後端工程師，本職 Java Spring Boot / Go，Python 基礎。
目標：2027年3–4月跳槽日本 fintech，這個專案是作品集的一部分。
目前正在準備 AWS/GCP 認證，日文 N3 目標 2026 年中。

---

## Claude 在這個專案的角色

主要是架構設計顧問和 pair programmer。
你主導需求和設計決策，Claude 負責實作細節和 debug。
你的架構思維和設計判斷是真實的，pandas 操作能力相對薄弱但不影響後端工程師的定位。

---

## 專案目標

用 Joel Greenblatt 魔法公式選股，建立台股量化回測 + 實盤輔助系統。

**策略邏輯：**
- 每年選股一次，用 Q4 財報（rebalance_month=3，3月31日公告）
- 每次選前 20 名等權重持有
- 持有 252 個交易日（約一年）
- 停損反而拖累報酬（停損後反彈），**建議不加停損**

**核心指標：**
- `return_on_capital = EBIT / TotalAssets`
- `earnings_yield = EBIT / EV`
- `EV = 市值 + Liabilities - CashAndCashEquivalents`
- `市值 = close × CapitalStock / 10`

---

## 專案結構（2026-02-23 重構後）

```
quant_trading/              ← workspace root
├── quant.db                ← 共用 SQLite DB
├── .env                    ← API_TOKEN, API_TIER
├── .venv/
├── logs/
├── README.md               ← 完整英文文件（作品集用）
│
├── quant_trading/          ← 研究引擎
│   ├── data/
│   │   ├── database.py
│   │   ├── fetcher.py
│   │   └── data.md
│   ├── strategy/
│   │   ├── magic_formula.py
│   │   └── momentum.py
│   ├── runners/            ← 策略執行層（strategy → DB signals）
│   │   ├── mf.py
│   │   └── momentum.py
│   ├── scheduler/
│   │   └── daily.py        ← launchd 每日 15:00 觸發
│   ├── backtest.py
│   ├── main.py
│   └── cli.py
│
└── quant_bot/              ← Discord Bot
    ├── bot.py
    ├── db.py
    └── .env
```

---

## 資料庫 Schema

```sql
-- quant_trading 管理
stock_info       (stock_id PK, stock_name, industry_category, type, date)
stock_price      (stock_id, date PK, close, Trading_Volume, ...)
financial_data   (stock_id, date, type, source PK, value, origin_name)
fetch_log        (id, api_name, start_date, status, records, executed_at, message)
signals          (id, date, type, stock_id, rank, created_at)
                 -- type: 'mf_rank' (每年) | 'momentum' (每月)

-- quant_bot 管理
holdings         (stock_id PK, qty, avg_cost, entry_date, updated_at)
transactions     (id, stock_id, action, price, qty, amount, fee, realized_pnl, date, note)
bot_state        (key PK, value, updated_at)
```

---

## 資料狀態（2026-02-22 建庫完成）

```
taiwan_stock_info              4,066 筆  ✓
taiwan_stock_daily         2,611,086 筆  ✓  (2015–2026)
taiwan_stock_financial_statement  655,588 筆  ✓
taiwan_stock_balance_sheet   3,450,769 筆  ✓
```

**過濾條件（目標股票 1,156 支）：**
- 只留 `type=twse`（上市）
- 排除金融保險、ETF、ETN、存託憑證、Index、受益證券、大盤、創新板股票

---

## 回測結果（2015–2026，修正資金配置後）

```
MF top20 無停損：  總報酬 565%，年化 19.3%，Sharpe 0.83，最大回撤 -60%
MF top20 有停損：  總報酬  86%，年化  5.9%，Sharpe 0.53（停損反而拖累）
TAIEX benchmark： 總報酬 262%，年化 12.7%

IS/OOS（2015-2020 / 2021-2026）：
  MF top20：             IS 16.6%/0.82  →  OOS 23.2%/0.87
  MF-top30 + 動能 top5：  IS 14.8%/0.61  →  OOS 29.2%/0.84
```

---

## 自動化排程

| 時間 | 動作 |
|------|------|
| 每個工作日 15:00 | 更新品質宇宙 (~50支) 股價 |
| 每月最後交易日 | 動能月選股 → signals → Discord 私訊 |
| 每年 4/1 | 拉財報 + MF 排名 → signals → Discord 私訊 |

---

## 已解決的坑

- vectorbt `from_signals` 資金配置失真 → 改自訂等權重複利回測
- FinMind batch API 回傳空值 → 改逐支拉取
- stock_info 4000+ 筆含指數 ETF → 補充過濾條件
- `rebalance_month=6` 選到 Q1 不完整財報 → 改 `rebalance_month=3`
- IS/OOS split 用 price slice 造成 cohort 跨界遺失 → 改用 `cohort_date` 分割
- `from FinMind.data import DataLoader` 衝突本地 `data` package → 改 lazy import
- `int(os.getenv("NOTIFY_CHANNEL_ID", "0"))` 空字串報錯 → 改 `or "0"`

---

## 技術備忘

- 財報日期是季末（3/31, 6/30, 9/30, 12/31），不是公告日
- 台灣財報是累計值，Q4 才是全年數字，其他季度 EBIT 被低估
- `merge_asof direction='forward'` 避免 look-ahead bias
- 手續費：0.1425% × 28折 = 0.04%（買賣雙邊），賣出另加 0.3% 證交稅
- liquidity filter：60日滾動平均量 ≥ 500,000 股（排除低流動性小股）
- DB_PATH 用 `Path(__file__).parent.parent.parent`（三層，因為 code 在 quant_trading/ 子資料夾）
