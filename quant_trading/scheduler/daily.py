"""
每日定時任務（由 launchd 觸發，每日 15:00 台灣時間執行）

執行邏輯：
  每個交易日   → 更新品質宇宙股價
  每月最後交易日 → 額外跑動能月選股，寫入 signals
  每年 4/1     → 額外拉財報資料 + 跑 MF 排名，更新品質宇宙
"""
import sys
from datetime import date, timedelta
from pathlib import Path

# 讓 Python 找到 quant_trading/ 下的模組（scheduler/ 往上一層）
sys.path.insert(0, str(Path(__file__).parent.parent))

from data.database import Database
from data.fetcher import Fetcher
from runners.mf import run_mf_ranking
from runners.momentum import run_momentum_signals


def _is_weekday(d: date) -> bool:
    return d.weekday() < 5  # 0=週一, 4=週五


def _is_month_end(d: date) -> bool:
    """判斷今天是否為當月最後一個交易日（下一個工作日跨月）"""
    next_day = d + timedelta(days=1)
    while not _is_weekday(next_day):
        next_day += timedelta(days=1)
    return next_day.month != d.month


def _fetch_quality_universe_prices():
    """只更新品質宇宙（最新 mf_rank signals）的股價"""
    db = Database()
    df = db.get_signals(signal_type="mf_rank")

    if df.empty:
        print("[Daily] 尚無 mf_rank 訊號，跳過股價更新")
        print("[Daily] 請先執行：python cli.py signal mf")
        return

    latest_date = df["date"].max()
    stock_ids = df[df["date"] == latest_date]["stock_id"].tolist()

    print(f"[Daily] 更新 {len(stock_ids)} 支品質宇宙股價（來自 {latest_date} 的 mf_rank）")
    fetcher = Fetcher(db=db)
    fetcher.fetch("taiwan_stock_daily", stock_ids=stock_ids)


def _fetch_annual_financial_data():
    """拉全部股票的財報資料與股價（年度更新，4/1 執行）"""
    print("[Daily] 4/1 年度更新：拉全部股票股價 + 財報資料...")
    fetcher = Fetcher()
    fetcher.fetch("taiwan_stock_daily")               # 全部 1,156 支股價（~2小時）
    fetcher.fetch("taiwan_stock_financial_statement")
    fetcher.fetch("taiwan_stock_balance_sheet")


def main():
    today = date.today()
    print(f"\n{'='*50}")
    print(f"[Daily] 開始執行 {today}")
    print(f"{'='*50}")

    if not _is_weekday(today):
        print("[Daily] 今天是週末，跳過")
        return

    # 1. 每日：更新品質宇宙股價
    _fetch_quality_universe_prices()

    # 2. 每月最後交易日：跑動能月選股
    if _is_month_end(today):
        print(f"\n[Daily] 月底偵測到，執行動能月選股...")
        run_momentum_signals(signal_date=today.isoformat())

    # 3. 每年 4/1：拉財報 + 跑 MF 排名
    if today.month == 4 and today.day == 1:
        print(f"\n[Daily] 4/1 年度更新，拉財報 + 執行 MF 排名...")
        _fetch_annual_financial_data()
        run_mf_ranking(signal_date=today.isoformat())

    print(f"\n[Daily] 完成 {today}")


if __name__ == "__main__":
    main()
