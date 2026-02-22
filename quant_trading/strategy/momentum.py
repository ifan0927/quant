import pandas as pd
import numpy as np


def calculate_momentum(price_wide: pd.DataFrame, lookback: int = 252, skip: int = 21) -> pd.DataFrame:
    """
    計算每支股票的動能分數。

    動能 = price[t-skip] / price[t-skip-lookback] - 1
    排除最近 skip 天（避免短期反轉效應）。

    Args:
        price_wide: 日期 x 股票的價格矩陣
        lookback: 動能回看天數（預設 252 = 約 1 年）
        skip: 排除最近幾天（預設 21 = 約 1 個月）

    Returns:
        DataFrame: index=date, columns=stock_id, values=動能分數
    """
    prices_skip = price_wide.shift(skip)              # t-21 的股價
    prices_origin = price_wide.shift(skip + lookback)  # t-273 的股價
    return prices_skip / prices_origin - 1


def get_quality_universe_by_year(rank_df: pd.DataFrame, top_n: int = 50) -> dict:
    """
    從魔法公式排名取得每年的「品質宇宙」。

    Returns:
        dict: {year: [stock_id, ...]}，year 指的是 3/31 財報那一年
    """
    universe = {}
    annual = rank_df[rank_df["date"].dt.month == 3]

    for report_date in sorted(annual["date"].unique()):
        year = report_date.year
        top_stocks = (
            annual[annual["date"] == report_date]
            .nsmallest(top_n, "magic_rank")["stock_id"]
            .tolist()
        )
        universe[year] = top_stocks

    return universe


def _get_universe_for_date(rebal_date: pd.Timestamp, universe_by_year: dict) -> list:
    """
    根據再平衡日期找對應的品質宇宙（避免 look-ahead bias）。

    邏輯：
      - 4月以後：用當年 3/31 的魔法公式排名
      - 1-3月：用前一年 3/31 的排名（當年財報還沒出來）
    """
    year = rebal_date.year if rebal_date.month >= 4 else rebal_date.year - 1
    return universe_by_year.get(year, [])


def build_monthly_selections(
        price_wide: pd.DataFrame,
        universe_by_year: dict,
        top_n: int = 5,
        rebalance_freq: int = 21,
        lookback: int = 252,
        skip: int = 21,
) -> dict:
    """
    建立每個再平衡日的持倉清單（從品質宇宙裡選動能最強的 top_n 支）。

    Args:
        price_wide: 日期 x 股票的價格矩陣
        universe_by_year: get_quality_universe_by_year() 的輸出
        top_n: 每次持有的股票數量
        rebalance_freq: 再平衡間隔（交易日，21 ≈ 1 個月）
        lookback: 動能回看天數
        skip: 排除最近幾天

    Returns:
        dict: {date: [stock_id, ...]}
    """
    momentum_df = calculate_momentum(price_wide, lookback, skip)
    trading_dates = price_wide.index

    # 需要足夠歷史才能算動能，從第一個有效日期開始
    min_history_pos = lookback + skip + 10
    rebalance_dates = trading_dates[min_history_pos::rebalance_freq]

    selections = {}

    for rebal_date in rebalance_dates:
        universe = _get_universe_for_date(rebal_date, universe_by_year)
        if not universe:
            continue

        valid = [s for s in universe if s in momentum_df.columns]
        if not valid:
            continue

        scores = momentum_df.loc[rebal_date, valid].dropna()
        if len(scores) < top_n:
            continue

        selections[rebal_date] = scores.nlargest(top_n).index.tolist()

    return selections
