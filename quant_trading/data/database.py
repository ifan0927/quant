import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

DB_PATH = Path(__file__).parent.parent.parent / "quant.db"


class Database:
    """
    SQLite 操作封裝。
    負責建立資料表、寫入資料、查詢資料。
    所有 SQL 操作集中在這裡，其他模組不直接碰 SQL。
    """

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._init_tables()

    # ==============================
    # 連線管理
    # ==============================
    @contextmanager
    def _connect(self):
        """Context manager，確保連線用完自動關閉"""
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ==============================
    # 建立資料表
    # ==============================
    def _init_tables(self):
        """初始化所有資料表，若已存在則跳過"""
        with self._connect() as conn:
            conn.executescript("""
                               CREATE TABLE IF NOT EXISTS stock_info (
                                                                         stock_id            TEXT NOT NULL,
                                                                         stock_name          TEXT,
                                                                         industry_category   TEXT,
                                                                         type                TEXT,
                                                                         date                TEXT,
                                                                         PRIMARY KEY (stock_id)
                                   );

                               CREATE TABLE IF NOT EXISTS stock_price (
                                                                          date                TEXT NOT NULL,
                                                                          stock_id            TEXT NOT NULL,
                                                                          Trading_Volume      INTEGER,
                                                                          Trading_money       INTEGER,
                                                                          open                REAL,
                                                                          max                 REAL,
                                                                          min                 REAL,
                                                                          close               REAL,
                                                                          spread              REAL,
                                                                          Trading_turnover    INTEGER,
                                                                          PRIMARY KEY (stock_id, date)
                                   );

                               CREATE TABLE IF NOT EXISTS financial_data (
                                                                             date            TEXT NOT NULL,
                                                                             stock_id        TEXT NOT NULL,
                                                                             type            TEXT NOT NULL,
                                                                             value           REAL,
                                                                             origin_name     TEXT,
                                                                             source          TEXT NOT NULL,
                                                                             PRIMARY KEY (stock_id, date, type, source)
                                   );

                               CREATE TABLE IF NOT EXISTS fetch_log (
                                                                        id           INTEGER PRIMARY KEY AUTOINCREMENT,
                                                                        api_name     TEXT NOT NULL,
                                                                        start_date   TEXT,
                                                                        status       TEXT NOT NULL,
                                                                        records      INTEGER,
                                                                        executed_at  TEXT NOT NULL,
                                                                        message      TEXT
                               );
                               """)

        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS signals (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    date        TEXT NOT NULL,
                    type        TEXT NOT NULL,
                    stock_id    TEXT NOT NULL,
                    rank        INTEGER,
                    created_at  TEXT NOT NULL,
                    UNIQUE (date, type, stock_id)
                )
            """)

    # ==============================
    # 寫入資料
    # ==============================
    def upsert_stock_info(self, df: pd.DataFrame):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO stock_info (stock_id, stock_name, industry_category, type, date) VALUES (?,?,?,?,?)",
                df[["stock_id", "stock_name", "industry_category", "type", "date"]].values.tolist()
            )

    def upsert_stock_price(self, df: pd.DataFrame):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO stock_price (date, stock_id, Trading_Volume, Trading_money, open, max, min, close, spread, Trading_turnover) VALUES (?,?,?,?,?,?,?,?,?,?)",
                df[["date", "stock_id", "Trading_Volume", "Trading_money", "open", "max", "min", "close", "spread", "Trading_turnover"]].values.tolist()
            )

    def upsert_financial_data(self, df: pd.DataFrame):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO financial_data (date, stock_id, type, value, origin_name, source) VALUES (?,?,?,?,?,?)",
                df[["date", "stock_id", "type", "value", "origin_name", "source"]].values.tolist()
            )
    # ==============================
    # fetch_log 操作
    # ==============================
    def write_fetch_log(
            self,
            api_name: str,
            status: str,
            start_date: Optional[str] = None,
            records: Optional[int] = None,
            message: Optional[str] = None,
    ):
        """寫入一筆 fetch 紀錄"""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO fetch_log (api_name, start_date, status, records, executed_at, message)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (api_name, start_date, status, records, datetime.now().isoformat(), message),
            )

    def get_last_fetch(self, api_name: str) -> Optional[dict]:
        """
        取得某個 API 最後一次成功的 fetch 紀錄。
        用來推算下次增量更新的起始時間。
        回傳 None 表示從未成功執行過。
        """
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT api_name, start_date, status, records, executed_at
                FROM fetch_log
                WHERE api_name = ? AND status = 'success'
                ORDER BY executed_at DESC
                    LIMIT 1
                """,
                (api_name,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return {
                "api_name": row[0],
                "start_date": row[1],
                "status": row[2],
                "records": row[3],
                "executed_at": row[4],
            }

    def get_all_fetch_status(self) -> dict[str, Optional[dict]]:
        """
        取得所有 API 的最新成功紀錄。
        給 cli list 指令使用。
        """
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT api_name, start_date, records, executed_at
                FROM fetch_log
                WHERE status = 'success'
                GROUP BY api_name
                HAVING executed_at = MAX(executed_at)
                """
            )
            rows = cursor.fetchall()

        result = {}
        for row in rows:
            result[row[0]] = {
                "start_date": row[1],
                "records": row[2],
                "executed_at": row[3],
            }
        return result

    # ==============================
    # 查詢資料
    # ==============================
    def get_stock_price(self, stock_ids: list[str] = None, start_date: str = None) -> pd.DataFrame:
        query = "SELECT * FROM stock_price WHERE 1=1"
        params = []

        if stock_ids:
            placeholders = ",".join("?" * len(stock_ids))
            query += f" AND stock_id IN ({placeholders})"
            params.extend(stock_ids)

        if start_date:
            query += " AND date >= ?"
            params.append(start_date)

        with self._connect() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def get_financial_data(self, source: str, stock_ids: list[str] = None, start_date: str = None) -> pd.DataFrame:
        query = "SELECT * FROM financial_data WHERE source = ?"
        params = [source]

        if stock_ids:
            placeholders = ",".join("?" * len(stock_ids))
            query += f" AND stock_id IN ({placeholders})"
            params.extend(stock_ids)

        if start_date:
            query += " AND date >= ?"
            params.append(start_date)

        with self._connect() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def get_stock_info(self, exclude_types: list[str] = None, exclude_industries: list[str] = None) -> pd.DataFrame:
        query = "SELECT * FROM stock_info WHERE 1=1"
        params = []

        if exclude_types:
            placeholders = ",".join("?" * len(exclude_types))
            query += f" AND type NOT IN ({placeholders})"
            params.extend(exclude_types)

        if exclude_industries:
            placeholders = ",".join("?" * len(exclude_industries))
            query += f" AND industry_category NOT IN ({placeholders})"
            params.extend(exclude_industries)

        with self._connect() as conn:
            return pd.read_sql_query(query, conn, params=params)

    # ==============================
    # signals 操作
    # ==============================
    def write_signals(self, date: str, signal_type: str, stocks: list[dict]):
        """
        寫入一批訊號，同一 (date, type) 的舊資料會先清除再寫入。

        Args:
            date:        訊號日期，格式 'YYYY-MM-DD'
            signal_type: 訊號類型，'mf_rank' 或 'momentum'
            stocks:      [{"stock_id": "2330", "rank": 1}, ...]
        """
        now = datetime.now().isoformat()
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM signals WHERE date = ? AND type = ?",
                (date, signal_type),
            )
            conn.executemany(
                "INSERT INTO signals (date, type, stock_id, rank, created_at) VALUES (?,?,?,?,?)",
                [(date, signal_type, s["stock_id"], s["rank"], now) for s in stocks],
            )

    def get_signals(self, signal_type: str = None, date: str = None) -> pd.DataFrame:
        """
        查詢訊號。

        Args:
            signal_type: 篩選訊號類型（None = 全部）
            date:        篩選日期（None = 全部）

        Returns:
            DataFrame: date, type, stock_id, rank, created_at
        """
        query = "SELECT date, type, stock_id, rank, created_at FROM signals WHERE 1=1"
        params = []

        if signal_type:
            query += " AND type = ?"
            params.append(signal_type)

        if date:
            query += " AND date = ?"
            params.append(date)

        query += " ORDER BY date DESC, type, rank"

        with self._connect() as conn:
            return pd.read_sql_query(query, conn, params=params)
