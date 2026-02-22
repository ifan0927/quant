import os
import time
from typing import Optional

import pandas as pd
from dotenv import load_dotenv
from FinMind.data import DataLoader
from tqdm import tqdm

from data.database import Database

load_dotenv()

API_CONFIG = {
    "taiwan_stock_info": {
        "table": "stock_info",
        "has_date": False,
    },
    "taiwan_stock_daily": {
        "table": "stock_price",
        "has_date": True,
    },
    "taiwan_stock_financial_statement": {
        "table": "financial_data",
        "has_date": True,
        "source": "financial_statement",
    },
    "taiwan_stock_balance_sheet": {
        "table": "financial_data",
        "has_date": True,
        "source": "balance_sheet",
    },
}

# API_TIER=free  → 600次/小時，6秒間隔
# API_TIER=paid  → 1800次/小時，2秒間隔
_TIER_DELAYS = {"free": 6.0, "paid": 2.0}
REQUEST_DELAY = _TIER_DELAYS.get(os.getenv("API_TIER", "free"), 6.0)
# rate limit 時最多重試幾次
MAX_RETRIES = 3
# 重試等待時間（秒）
RETRY_WAIT = 60


class Fetcher:
    """
    負責從 FinMind API 拉取資料並存入資料庫。
    只做一件事：API → DB，不做任何計算。

    每次 fetch 完自動寫入 fetch_log，
    下次執行時自動從上次成功時間繼續。
    """

    DEFAULT_EXCLUDE_INDUSTRIES = [
        "金融保險", "金融保險業",
        "ETF", "上櫃ETF", "ETN",
        "存託憑證", "Index", "受益證券",
        "大盤", "創新板股票"
    ]
    DEFAULT_EXCLUDE_TYPES = ["tpex", "emerging"]

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()
        self._api = self._init_api()

    def _init_api(self) -> DataLoader:
        api = DataLoader()
        api.login_by_token(os.getenv("API_TOKEN"))
        return api

    # ==============================
    # 公開方法
    # ==============================
    def fetch(self, api_name: str, start_date: Optional[str] = None, stock_ids: Optional[list] = None):
        """
        Args:
            stock_ids: 指定拉取的股票清單。None = 拉全部合格股票（年度更新用）。
                       傳入清單時只拉指定股票（每日增量更新用）。
        """
        if api_name not in API_CONFIG:
            raise ValueError(f"未知的 api_name：{api_name}，請用 list 指令查看可用選項")

        config = API_CONFIG[api_name]
        if config["has_date"]:
            start_date = self._resolve_start_date(api_name, start_date)

        method = getattr(self, f"_fetch_{api_name}")
        method(start_date=start_date, stock_ids=stock_ids)

    def fetch_all(self, start_date: Optional[str] = None):
        for api_name in API_CONFIG:
            self.fetch(api_name, start_date=start_date)

    # ==============================
    # 各 API 的拉取方法
    # ==============================
    def _fetch_taiwan_stock_info(self, start_date: Optional[str] = None, stock_ids: Optional[list] = None):
        api_name = "taiwan_stock_info"
        print(f"[{api_name}] 開始...")
        try:
            df = self._api.taiwan_stock_info()
            self.db.upsert_stock_info(df)
            self.db.write_fetch_log(api_name=api_name, status="success", records=len(df))
            print(f"[{api_name}] 完成，共 {len(df)} 筆")
        except Exception as e:
            self.db.write_fetch_log(api_name=api_name, status="failed", message=str(e))
            print(f"[{api_name}] 失敗：{e}")
            raise

    def _fetch_taiwan_stock_daily(self, start_date: str, stock_ids: Optional[list] = None):
        self._fetch_by_stock(
            api_name="taiwan_stock_daily",
            start_date=start_date,
            api_method=lambda sid: self._api.taiwan_stock_daily(stock_id=sid, start_date=start_date),
            upsert_method=self.db.upsert_stock_price,
            stock_ids=stock_ids,
        )

    def _fetch_taiwan_stock_financial_statement(self, start_date: str, stock_ids: Optional[list] = None):
        def api_call(sid):
            df = self._api.taiwan_stock_financial_statement(stock_id=sid, start_date=start_date)
            if not df.empty:
                df = df.copy()
                df["source"] = "financial_statement"
            return df

        self._fetch_by_stock(
            api_name="taiwan_stock_financial_statement",
            start_date=start_date,
            api_method=api_call,
            upsert_method=self.db.upsert_financial_data,
            stock_ids=stock_ids,
        )

    def _fetch_taiwan_stock_balance_sheet(self, start_date: str, stock_ids: Optional[list] = None):
        def api_call(sid):
            df = self._api.taiwan_stock_balance_sheet(stock_id=sid, start_date=start_date)
            if not df.empty:
                df = df.copy()
                df["source"] = "balance_sheet"
            return df

        self._fetch_by_stock(
            api_name="taiwan_stock_balance_sheet",
            start_date=start_date,
            api_method=api_call,
            upsert_method=self.db.upsert_financial_data,
            stock_ids=stock_ids,
        )

    # ==============================
    # 內部工具
    # ==============================
    def _fetch_by_stock(self, api_name: str, start_date: str, api_method, upsert_method,
                        stock_ids: Optional[list] = None):
        """
        逐支股票拉取的通用方法。
        - tqdm 進度條
        - 自動 retry（遇到 rate limit 等待 60 秒後重試）
        - 失敗的股票記錄下來，不中斷整體流程

        Args:
            stock_ids: None = 拉全部合格股票；傳入清單 = 只拉指定股票
        """
        if stock_ids is None:
            stock_ids = self._get_target_stock_ids()
        total_records, failed = 0, []

        print(f"[{api_name}] 開始，共 {len(stock_ids)} 支，起始日期：{start_date}")

        for stock_id in tqdm(stock_ids, desc=api_name, unit="支"):
            df = self._fetch_with_retry(api_name, stock_id, api_method)

            if df is None:
                # 重試後還是失敗
                failed.append(stock_id)
                continue

            if not df.empty:
                upsert_method(df)
                total_records += len(df)

            time.sleep(REQUEST_DELAY)

        status = "success" if not failed else "failed"
        message = f"失敗股票：{failed}" if failed else None
        self.db.write_fetch_log(
            api_name=api_name, start_date=start_date,
            status=status, records=total_records, message=message
        )

        print(f"[{api_name}] 完成，寫入：{total_records} 筆，失敗：{len(failed)} 支")
        if failed:
            print(f"失敗清單：{failed}")

    def _fetch_with_retry(self, api_name: str, stock_id: str, api_method) -> Optional[pd.DataFrame]:
        """
        帶 retry 的單支股票拉取。
        遇到例外時最多重試 MAX_RETRIES 次，每次等待 RETRY_WAIT 秒。
        全部失敗回傳 None。
        """
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return api_method(stock_id)
            except Exception as e:
                error_msg = str(e)
                if attempt < MAX_RETRIES:
                    tqdm.write(f"  [{stock_id}] 第 {attempt} 次失敗：{error_msg}，等待 {RETRY_WAIT} 秒後重試...")
                    time.sleep(RETRY_WAIT)
                else:
                    tqdm.write(f"  [{stock_id}] 重試 {MAX_RETRIES} 次後仍失敗：{error_msg}")
                    return None

    def _resolve_start_date(self, api_name: str, start_date: Optional[str]) -> str:
        if start_date:
            return start_date

        last = self.db.get_last_fetch(api_name)
        if last:
            inferred = last["executed_at"][:10]
            print(f"[{api_name}] 自動推算起始日期：{inferred}（上次成功時間）")
            return inferred

        raise ValueError(
            f"{api_name} 沒有歷史紀錄，請用 --start 指定起始日期\n"
            f"範例：python cli.py fetch {api_name} --start 2015-01-01"
        )

    def _get_target_stock_ids(self) -> list[str]:
        df = self.db.get_stock_info(
            exclude_industries=self.DEFAULT_EXCLUDE_INDUSTRIES,
            exclude_types=self.DEFAULT_EXCLUDE_TYPES,
        )
        return df["stock_id"].tolist()