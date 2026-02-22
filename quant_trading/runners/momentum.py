"""
Momentum Runner

負責執行動能月選股並將結果寫入 signals 表。
每月底執行一次。
"""
from datetime import date

import pandas as pd

from data.database import Database
from strategy.magic_formula import MagicFormula
from strategy.momentum import get_quality_universe_by_year, calculate_momentum


def run_momentum_signals(
        signal_date: str = None,
        start_date: str = "2015-01-01",
        quality_top_n: int = 50,
        momentum_top_n: int = 5,
        db: Database = None,
) -> list[str]:
    """
    從 MF 品質宇宙中選出當月動能最強的 top_n 支，寫入 signals 表（type='momentum'）。

    Args:
        signal_date:    訊號日期，格式 'YYYY-MM-DD'。None = 今天。
        start_date:     計算所需的歷史資料起始日期。
        quality_top_n:  MF 品質宇宙大小（每年 top N）。
        momentum_top_n: 最終選出的股票數量。
        db:             Database 實例，None 時自動建立。

    Returns:
        寫入的 stock_id 清單（依動能強弱排序）
    """
    if signal_date is None:
        signal_date = date.today().isoformat()

    db = db or Database()
    mf = MagicFormula(db=db)

    print(f"[Momentum Runner] 計算動能選股（signal_date={signal_date}）...")

    # Step 1: 取得 MF 排名（建立品質宇宙）
    rank_df = mf.calculate_rank(start_date=start_date)
    if rank_df.empty:
        print("[Momentum Runner] MF 排名資料為空")
        return []

    # Step 2: 取得所有曾在排名中出現的股票的股價
    ranked_ids = rank_df["stock_id"].unique().tolist()
    price_df = db.get_stock_price(stock_ids=ranked_ids, start_date=start_date)
    price_wide = price_df.pivot_table(index="date", columns="stock_id", values="close")
    price_wide.index = pd.to_datetime(price_wide.index)
    price_wide = price_wide.sort_index().ffill()

    # Step 3: 建立品質宇宙 + 計算當日動能
    universe_by_year = get_quality_universe_by_year(rank_df, top_n=quality_top_n)
    momentum_df = calculate_momentum(price_wide)

    signal_ts = pd.Timestamp(signal_date)
    if signal_ts not in momentum_df.index:
        # 找最近的交易日
        valid_dates = momentum_df.index[momentum_df.index <= signal_ts]
        if valid_dates.empty:
            print(f"[Momentum Runner] {signal_date} 之前沒有足夠的動能資料")
            return []
        signal_ts = valid_dates[-1]

    # Step 4: 找對應的品質宇宙
    year = signal_ts.year if signal_ts.month >= 4 else signal_ts.year - 1
    universe = universe_by_year.get(year, [])
    if not universe:
        print(f"[Momentum Runner] {year} 年沒有品質宇宙資料")
        return []

    # Step 5: 從品質宇宙中取動能 top_n
    valid = [s for s in universe if s in momentum_df.columns]
    scores = momentum_df.loc[signal_ts, valid].dropna()
    if len(scores) < momentum_top_n:
        print(f"[Momentum Runner] 有效股票數 ({len(scores)}) 不足 top_n ({momentum_top_n})")
        return []

    top_stocks = scores.nlargest(momentum_top_n)

    stocks = [
        {"stock_id": sid, "rank": i + 1}
        for i, sid in enumerate(top_stocks.index)
    ]

    db.write_signals(date=signal_date, signal_type="momentum", stocks=stocks)

    print(f"[Momentum Runner] 完成：{len(stocks)} 支寫入 signals（date={signal_date}）")
    for s in stocks:
        momentum_pct = top_stocks[s["stock_id"]] * 100
        print(f"  #{s['rank']}  {s['stock_id']}  動能 {momentum_pct:+.1f}%")

    return [s["stock_id"] for s in stocks]
