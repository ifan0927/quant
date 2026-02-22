"""
MagicFormula Runner

負責執行 MF 排名並將結果寫入 signals 表。
每年 4/1 財報公告後執行一次。
"""
from datetime import date

from data.database import Database
from strategy.magic_formula import MagicFormula


def run_mf_ranking(
        signal_date: str = None,
        start_date: str = "2015-01-01",
        top_n: int = 50,
        db: Database = None,
) -> list[str]:
    """
    執行 MF 排名，將 top_n 結果寫入 signals 表（type='mf_rank'）。

    Args:
        signal_date: 訊號日期，格式 'YYYY-MM-DD'。None = 今天。
        start_date:  計算排名所需的歷史資料起始日期。
        top_n:       寫入的排名數量（品質宇宙大小）。
        db:          Database 實例，None 時自動建立。

    Returns:
        寫入的 stock_id 清單（依 magic_rank 排序）
    """
    if signal_date is None:
        signal_date = date.today().isoformat()

    db = db or Database()
    mf = MagicFormula(db=db)

    print(f"[MF Runner] 計算 MF 排名（start_date={start_date}）...")
    rank_df = mf.calculate_rank(start_date=start_date)

    if rank_df.empty:
        print("[MF Runner] 排名資料為空，請先確認資料庫有財報資料")
        return []

    # 取最新一期的排名（最大日期）
    latest_date = rank_df["date"].max()
    latest_rank = rank_df[rank_df["date"] == latest_date].nsmallest(top_n, "magic_rank")

    stocks = [
        {"stock_id": row["stock_id"], "rank": int(row["magic_rank"])}
        for _, row in latest_rank.iterrows()
    ]

    db.write_signals(date=signal_date, signal_type="mf_rank", stocks=stocks)

    print(f"[MF Runner] 完成：{len(stocks)} 支寫入 signals（date={signal_date}, 財報日期={latest_date.date()}）")
    for s in stocks[:5]:
        print(f"  rank {s['rank']:>4}  {s['stock_id']}")
    if len(stocks) > 5:
        print(f"  ... 共 {len(stocks)} 支")

    return [s["stock_id"] for s in stocks]
