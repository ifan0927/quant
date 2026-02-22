"""
quant_bot DB 層，直接讀寫 ../quant.db（與 quant_trading 共用）

負責：
  - holdings / transactions / bot_state 表的 CRUD
  - 從 signals / stock_price / stock_info 讀取資料（只讀）
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent.parent / "quant.db"


@contextmanager
def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_tables():
    """建立 quant_bot 所需的資料表（若不存在）"""
    with _connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS holdings (
                stock_id    TEXT PRIMARY KEY,
                qty         REAL NOT NULL,
                avg_cost    REAL NOT NULL,
                entry_date  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                stock_id        TEXT NOT NULL,
                action          TEXT NOT NULL,
                price           REAL NOT NULL,
                qty             REAL NOT NULL,
                amount          REAL NOT NULL,
                fee             REAL,
                realized_pnl    REAL,
                date            TEXT NOT NULL,
                note            TEXT
            );

            CREATE TABLE IF NOT EXISTS bot_state (
                key         TEXT PRIMARY KEY,
                value       TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            );
        """)


# ==============================
# holdings
# ==============================
def get_holding(stock_id: str) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM holdings WHERE stock_id = ?", (stock_id,)
        ).fetchone()
        return dict(row) if row else None


def get_all_holdings() -> list:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM holdings ORDER BY stock_id").fetchall()
        return [dict(r) for r in rows]


def upsert_holding(stock_id: str, qty: float, avg_cost: float, entry_date: str):
    now = datetime.now().isoformat()
    with _connect() as conn:
        conn.execute("""
            INSERT INTO holdings (stock_id, qty, avg_cost, entry_date, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(stock_id) DO UPDATE SET
                qty        = excluded.qty,
                avg_cost   = excluded.avg_cost,
                updated_at = excluded.updated_at
        """, (stock_id, qty, avg_cost, entry_date, now))


def delete_holding(stock_id: str):
    with _connect() as conn:
        conn.execute("DELETE FROM holdings WHERE stock_id = ?", (stock_id,))


# ==============================
# transactions
# ==============================
def insert_transaction(
        stock_id: str, action: str, price: float, qty: float,
        amount: float, fee: float, realized_pnl: Optional[float],
        date: str, note: Optional[str] = None,
):
    with _connect() as conn:
        conn.execute("""
            INSERT INTO transactions
            (stock_id, action, price, qty, amount, fee, realized_pnl, date, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (stock_id, action, price, qty, amount, fee, realized_pnl, date, note))


def get_transactions(stock_id: str = None) -> list:
    query = "SELECT * FROM transactions"
    params = []
    if stock_id:
        query += " WHERE stock_id = ?"
        params.append(stock_id)
    query += " ORDER BY date DESC, id DESC"
    with _connect() as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


# ==============================
# 從 quant_trading 的表讀取（只讀）
# ==============================
def get_latest_signals(signal_type: str) -> list:
    with _connect() as conn:
        rows = conn.execute("""
            SELECT s.stock_id, s.rank, s.date, si.stock_name
            FROM signals s
            LEFT JOIN stock_info si ON s.stock_id = si.stock_id
            WHERE s.type = ?
              AND s.date = (SELECT MAX(date) FROM signals WHERE type = ?)
            ORDER BY s.rank
        """, (signal_type, signal_type)).fetchall()
        return [dict(r) for r in rows]


def get_latest_price(stock_id: str) -> Optional[float]:
    with _connect() as conn:
        row = conn.execute("""
            SELECT close FROM stock_price
            WHERE stock_id = ? ORDER BY date DESC LIMIT 1
        """, (stock_id,)).fetchone()
        return row[0] if row else None


def get_stock_name(stock_id: str) -> str:
    with _connect() as conn:
        row = conn.execute(
            "SELECT stock_name FROM stock_info WHERE stock_id = ?", (stock_id,)
        ).fetchone()
        return row[0] if row else stock_id


# ==============================
# bot_state（推播去重用）
# ==============================
def get_bot_state(key: str) -> Optional[str]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT value FROM bot_state WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None


def set_bot_state(key: str, value: str):
    now = datetime.now().isoformat()
    with _connect() as conn:
        conn.execute("""
            INSERT INTO bot_state (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """, (key, value, now))
