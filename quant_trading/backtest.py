import numpy as np
import pandas as pd


def run_momentum_backtest(
        price_wide: pd.DataFrame,
        selections: dict,
        top_n: int = 5,
        init_cash: float = 1_000_000,
        fees: float = 0.0004,
        tax: float = 0.003,
        slippage: float = 0.001,
) -> dict:
    """
    動能策略回測。每個再平衡日換一次倉，等權重持有 top_n 支股票。

    Args:
        price_wide: 日期 x 股票的價格矩陣
        selections: {date: [stock_id, ...]}，build_monthly_selections() 的輸出
        top_n: 每期持有股票數量
        init_cash: 初始資金
        fees: 手續費率（28折後 0.04%）
        tax: 證交稅（0.3%，賣出時收）
        slippage: 滑價（0.1%）

    Returns:
        dict: {"portfolio_series", "metrics", "monthly_results"}
    """
    buy_cost = fees + slippage
    sell_cost = fees + tax + slippage

    trading_dates = price_wide.index
    nav = pd.Series(np.nan, index=trading_dates, name="portfolio_value")

    rebal_dates = sorted(selections.keys())
    if not rebal_dates:
        empty = pd.Series(init_cash, index=trading_dates)
        return {"portfolio_series": empty, "metrics": calculate_metrics(empty, pd.DataFrame()), "monthly_results": pd.DataFrame()}

    # 第一個再平衡日之前填入初始資金
    nav.loc[trading_dates[trading_dates < rebal_dates[0]]] = init_cash

    portfolio_value = init_cash
    prev_holdings = []
    monthly_results = []

    for i, rebal_date in enumerate(rebal_dates):
        if rebal_date not in trading_dates:
            continue

        new_holdings = selections[rebal_date]
        next_rebal = rebal_dates[i + 1] if i + 1 < len(rebal_dates) else trading_dates[-1]

        # 換手成本：賣出舊股 + 買進新股
        n_exits = len([s for s in prev_holdings if s not in new_holdings])
        n_entries = len([s for s in new_holdings if s not in prev_holdings]) if prev_holdings else len(new_holdings)
        cost = (n_exits * sell_cost + n_entries * buy_cost) * portfolio_value / top_n
        value_after_cost = portfolio_value - cost

        # 每支股票分配的資金
        per_stock = value_after_cost / top_n

        # 計算持有期間每日 NAV
        period_dates = trading_dates[(trading_dates >= rebal_date) & (trading_dates <= next_rebal)]
        for date in period_dates:
            daily_nav = 0.0
            for sid in new_holdings:
                if sid not in price_wide.columns:
                    daily_nav += per_stock
                    continue
                entry_p = price_wide.loc[rebal_date, sid]
                current_p = price_wide.loc[date, sid]
                if pd.isna(entry_p) or entry_p <= 0 or pd.isna(current_p) or current_p <= 0:
                    daily_nav += per_stock
                else:
                    daily_nav += per_stock * (current_p / entry_p)
            nav.loc[date] = daily_nav

        # 期末淨值供下一期使用
        if next_rebal in trading_dates and not pd.isna(nav.loc[next_rebal]):
            portfolio_value = nav.loc[next_rebal]
        else:
            portfolio_value = value_after_cost

        monthly_results.append({
            "rebal_date": rebal_date,
            "holdings": new_holdings,
            "n_exits": n_exits,
            "n_entries": n_entries,
            "turnover_pct": (n_exits / top_n) * 100,
        })

        prev_holdings = new_holdings

    nav = nav.ffill()
    metrics = calculate_metrics(nav, pd.DataFrame())

    return {
        "portfolio_series": nav,
        "metrics": metrics,
        "monthly_results": pd.DataFrame(monthly_results),
    }


def get_price_wide(price_df: pd.DataFrame) -> pd.DataFrame:
    """
    把長格式股價轉成寬格式矩陣。
    行 = 日期，列 = 股票代號。
    """
    price_df = price_df.copy()
    price_df["date"] = pd.to_datetime(price_df["date"])

    price_wide = price_df.pivot_table(
        index="date",
        columns="stock_id",
        values="close",
    )
    price_wide.columns.name = None
    price_wide = price_wide.sort_index()

    # 確保沒有 0 的價格
    price_wide = price_wide.replace(0, float("nan"))
    price_wide = price_wide.ffill()

    return price_wide


def build_signals(
        rank_df: pd.DataFrame,
        price_wide: pd.DataFrame,
        top_n: int = 20,
        holding_days: int = 252,
        rebalance_month: int = 3,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    把魔法公式排名轉成買入/賣出訊號矩陣。

    Args:
        rank_df: MagicFormula.calculate_rank() 的輸出
        price_wide: 日期 x 股票的價格矩陣
        top_n: 每次選股數量
        holding_days: 持有天數（交易日）
        rebalance_month: 幾月的財報做為選股依據（預設 6 月，年報公告最完整）

    Returns:
        entries, exits: 買入/賣出訊號矩陣（True/False）
    """
    entries = pd.DataFrame(False, index=price_wide.index, columns=price_wide.columns)
    exits = pd.DataFrame(False, index=price_wide.index, columns=price_wide.columns)

    # 只保留指定月份的財報（每年一次選股）
    rank_df = rank_df.copy()
    rank_df["date"] = pd.to_datetime(rank_df["date"])
    annual_rank_df = rank_df[rank_df["date"].dt.month == rebalance_month]

    if annual_rank_df.empty:
        print(f"[build_signals] 找不到 {rebalance_month} 月的財報資料")
        return entries, exits

    report_dates = sorted(annual_rank_df["date"].unique())

    for report_date in report_dates:
        # 這一季前 top_n 名
        top_stocks = (
            annual_rank_df[annual_rank_df["date"] == report_date]
            .nsmallest(top_n, "magic_rank")["stock_id"]
            .tolist()
        )

        entry_target_date = pd.Timestamp(report_date)
        future_dates = price_wide.index[price_wide.index >= entry_target_date]
        if len(future_dates) == 0:
            continue
        entry_date = future_dates[0]

        # 持有 holding_days 個交易日後出場
        entry_pos = price_wide.index.get_loc(entry_date)
        exit_pos = min(entry_pos + holding_days, len(price_wide.index) - 1)
        exit_date = price_wide.index[exit_pos]

        # 只處理價格矩陣裡有的股票
        valid_stocks = [
            s for s in top_stocks
            if s in entries.columns
               and pd.notna(price_wide.loc[entry_date, s])
               and price_wide.loc[entry_date, s] > 0
        ]

        entries.loc[entry_date, valid_stocks] = True
        exits.loc[exit_date, valid_stocks] = True
    print(f"進場訊號總數：{entries.sum().sum()}")
    print(f"出場訊號總數：{exits.sum().sum()}")
    print(f"有訊號的股票數：{entries.any().sum()}")

    return entries, exits


# ==============================
# 交易提取
# ==============================

def extract_trades(
        price_wide: pd.DataFrame,
        entries: pd.DataFrame,
        exits: pd.DataFrame,
        sl_stop: float = None,
        tp_stop: float = None,
        fees: float = 0.0004,  # 0.1425% × 28折 = 0.0399%，取 0.04%
        tax: float = 0.003,
        slippage: float = 0.001,
) -> pd.DataFrame:
    """
    把 entries/exits 布林矩陣轉成明確的交易清單。

    Args:
        price_wide: 日期 x 股票的價格矩陣
        entries: 買入訊號矩陣
        exits: 賣出訊號矩陣
        sl_stop: 停損比例（如 0.20 代表跌 20% 出場），None 不停損
        tp_stop: 停利比例（如 0.50 代表漲 50% 出場），None 不停利
        fees: 手續費率（買賣各一次）
        tax: 證交稅率（賣出時收取）
        slippage: 滑價率（買賣各一次）

    Returns:
        DataFrame: stock_id, cohort_date, entry_date, exit_date,
                   entry_price, exit_price, exit_reason, gross_return, net_return, holding_days
    """
    trades = []
    buy_cost_rate = fees + slippage        # 買入成本
    sell_cost_rate = fees + tax + slippage  # 賣出成本

    # 取得所有進場點: (date, stock_id)
    entry_points = entries.stack()
    entry_points = entry_points[entry_points].index.tolist()  # 只保留 True

    # 取得所有出場點: (date, stock_id)
    exit_points = exits.stack()
    exit_points = exit_points[exit_points].index.tolist()

    # 按 stock_id 分組，時序配對
    from collections import defaultdict
    entry_by_stock = defaultdict(list)
    exit_by_stock = defaultdict(list)

    for date, stock_id in entry_points:
        entry_by_stock[stock_id].append(date)
    for date, stock_id in exit_points:
        exit_by_stock[stock_id].append(date)

    # 排序
    for stock_id in entry_by_stock:
        entry_by_stock[stock_id].sort()
    for stock_id in exit_by_stock:
        exit_by_stock[stock_id].sort()

    trading_dates = price_wide.index

    for stock_id in entry_by_stock:
        entry_dates = entry_by_stock[stock_id]
        scheduled_exit_dates = exit_by_stock.get(stock_id, [])

        for i, entry_date in enumerate(entry_dates):
            entry_price = price_wide.loc[entry_date, stock_id]
            if pd.isna(entry_price) or entry_price <= 0:
                continue

            # 對應的預定出場日
            scheduled_exit = scheduled_exit_dates[i] if i < len(scheduled_exit_dates) else trading_dates[-1]

            # 掃描持有期間，檢查停損停利
            entry_pos = trading_dates.get_loc(entry_date)
            scheduled_exit_pos = trading_dates.get_loc(scheduled_exit)

            actual_exit_date = scheduled_exit
            exit_reason = "scheduled"

            if sl_stop is not None or tp_stop is not None:
                # 從進場隔天開始掃描（進場當天不觸發停損停利）
                for pos in range(entry_pos + 1, scheduled_exit_pos + 1):
                    date = trading_dates[pos]
                    price = price_wide.loc[date, stock_id]
                    if pd.isna(price):
                        continue
                    change = (price - entry_price) / entry_price
                    if sl_stop is not None and change <= -sl_stop:
                        actual_exit_date = date
                        exit_reason = "stop_loss"
                        break
                    if tp_stop is not None and change >= tp_stop:
                        actual_exit_date = date
                        exit_reason = "take_profit"
                        break

            exit_price = price_wide.loc[actual_exit_date, stock_id]
            if pd.isna(exit_price) or exit_price <= 0:
                exit_price = entry_price  # fallback: 拿不到出場價就平手

            gross_return = (exit_price / entry_price) - 1
            # net = (1 + gross) * (1 - sell_cost) / (1 + buy_cost) - 1
            net_return = (1 + gross_return) * (1 - sell_cost_rate) / (1 + buy_cost_rate) - 1

            holding_days_count = np.busday_count(
                entry_date.date() if hasattr(entry_date, 'date') else entry_date,
                actual_exit_date.date() if hasattr(actual_exit_date, 'date') else actual_exit_date,
            )

            trades.append({
                "stock_id": stock_id,
                "cohort_date": entry_date,
                "entry_date": entry_date,
                "exit_date": actual_exit_date,
                "entry_price": entry_price,
                "exit_price": exit_price,
                "exit_reason": exit_reason,
                "gross_return": gross_return,
                "net_return": net_return,
                "holding_days": holding_days_count,
            })

    if not trades:
        return pd.DataFrame(columns=[
            "stock_id", "cohort_date", "entry_date", "exit_date",
            "entry_price", "exit_price", "exit_reason",
            "gross_return", "net_return", "holding_days",
        ])

    trades_df = pd.DataFrame(trades)
    trades_df = trades_df.sort_values(["cohort_date", "stock_id"]).reset_index(drop=True)
    return trades_df


# ==============================
# 組合淨值序列
# ==============================

def build_portfolio_series(
        trades_df: pd.DataFrame,
        price_wide: pd.DataFrame,
        init_cash: float = 1_000_000,
        top_n: int = 20,
) -> pd.Series:
    """
    從交易清單建構每日組合淨值序列。

    - 按 cohort 分組，每個 cohort 用前一個 cohort 結束時的資金（複利滾動）
    - 每支股票分配 cumulative_value / top_n
    - 不足 top_n 支的部位留現金
    - cohort 之間的空窗期：淨值持平

    Args:
        trades_df: extract_trades() 的輸出
        price_wide: 日期 x 股票的價格矩陣
        init_cash: 初始資金
        top_n: 每次持股數量

    Returns:
        pd.Series: index=日期, values=組合市值
    """
    if trades_df.empty:
        return pd.Series(init_cash, index=price_wide.index, name="portfolio_value")

    trading_dates = price_wide.index
    portfolio_series = pd.Series(np.nan, index=trading_dates, name="portfolio_value")

    # 按 cohort_date 分組
    cohorts = sorted(trades_df["cohort_date"].unique())
    current_value = init_cash

    for cohort_idx, cohort_date in enumerate(cohorts):
        cohort_trades = trades_df[trades_df["cohort_date"] == cohort_date]
        n_stocks = len(cohort_trades)
        per_stock_alloc = current_value / top_n  # 固定每支佔 1/top_n

        # 現金部位（不足 top_n 支的閒置資金）
        cash_portion = current_value - per_stock_alloc * n_stocks

        # 確定這個 cohort 的日期範圍
        cohort_entry = cohort_date
        cohort_exit = cohort_trades["exit_date"].max()

        # 填充 cohort 之前的空窗期（前一 cohort 結束到這個 cohort 開始）
        if cohort_idx == 0:
            # 第一個 cohort 之前全部填 init_cash
            gap_mask = trading_dates < cohort_entry
            portfolio_series.loc[gap_mask] = init_cash
        else:
            prev_cohort_exit = trades_df[trades_df["cohort_date"] == cohorts[cohort_idx - 1]]["exit_date"].max()
            gap_mask = (trading_dates > prev_cohort_exit) & (trading_dates < cohort_entry)
            portfolio_series.loc[gap_mask] = current_value

        # 計算 cohort 期間每日淨值
        cohort_date_range = trading_dates[(trading_dates >= cohort_entry) & (trading_dates <= cohort_exit)]

        for date in cohort_date_range:
            daily_value = cash_portion
            for _, trade in cohort_trades.iterrows():
                if date < trade["entry_date"]:
                    # 尚未進場，算現金
                    daily_value += per_stock_alloc
                elif date > trade["exit_date"]:
                    # 已出場，凍結在出場價值
                    exit_value = per_stock_alloc * (1 + trade["net_return"])
                    daily_value += exit_value
                else:
                    # 持有中，用當日收盤價計算
                    current_price = price_wide.loc[date, trade["stock_id"]]
                    if pd.isna(current_price):
                        daily_value += per_stock_alloc
                    else:
                        daily_value += per_stock_alloc * (current_price / trade["entry_price"])
            portfolio_series.loc[date] = daily_value

        # cohort 結束後更新 current_value
        final_value = 0.0
        for _, trade in cohort_trades.iterrows():
            final_value += per_stock_alloc * (1 + trade["net_return"])
        current_value = cash_portion + final_value

    # 最後一個 cohort 之後填充
    last_exit = trades_df["exit_date"].max()
    remaining_mask = trading_dates > last_exit
    portfolio_series.loc[remaining_mask] = current_value

    # 確保最後一天也有值
    portfolio_series = portfolio_series.ffill()

    return portfolio_series


# ==============================
# 績效指標
# ==============================

def calculate_metrics(
        portfolio_series: pd.Series,
        trades_df: pd.DataFrame,
) -> dict:
    """
    從淨值序列和交易清單計算績效指標。

    Returns:
        dict with keys:
            total_return_pct, annualized_return_pct, sharpe_ratio,
            max_drawdown_pct, win_rate_pct, avg_holding_return_pct,
            total_trades, cohort_returns
    """
    init_value = portfolio_series.iloc[0]
    final_value = portfolio_series.iloc[-1]
    total_return = final_value / init_value - 1

    # 年化報酬（用交易日數）
    n_days = len(portfolio_series)
    n_years = n_days / 252
    if n_years > 0 and total_return > -1:
        annualized_return = (1 + total_return) ** (1 / n_years) - 1
    else:
        annualized_return = 0.0

    # Sharpe Ratio（日報酬 → 年化）
    daily_returns = portfolio_series.pct_change().dropna()
    if daily_returns.std() > 0:
        sharpe = daily_returns.mean() / daily_returns.std() * np.sqrt(252)
    else:
        sharpe = 0.0

    # 最大回撤
    cummax = portfolio_series.cummax()
    drawdown = (portfolio_series - cummax) / cummax
    max_drawdown = drawdown.min()

    # 交易統計
    if not trades_df.empty:
        win_rate = (trades_df["net_return"] > 0).mean()
        avg_return = trades_df["net_return"].mean()
        total_trades = len(trades_df)
    else:
        win_rate = 0.0
        avg_return = 0.0
        total_trades = 0

    # 各 cohort 報酬
    cohort_returns = {}
    if not trades_df.empty:
        for cohort_date, group in trades_df.groupby("cohort_date"):
            cohort_avg_return = group["net_return"].mean()
            cohort_returns[str(cohort_date.date())] = round(cohort_avg_return * 100, 2)

    return {
        "total_return_pct": total_return * 100,
        "annualized_return_pct": annualized_return * 100,
        "sharpe_ratio": sharpe,
        "max_drawdown_pct": max_drawdown * 100,
        "win_rate_pct": win_rate * 100,
        "avg_holding_return_pct": avg_return * 100,
        "total_trades": total_trades,
        "cohort_returns": cohort_returns,
    }


# ==============================
# 回測主函式
# ==============================

def metrics_from_trades(
        trades_df: pd.DataFrame,
        price_wide: pd.DataFrame,
        init_cash: float = 1_000_000,
        top_n: int = 20,
) -> dict:
    """
    從已有的 trades_df 直接計算績效指標。
    用於 IS/OOS 分割時，避免重新跑 extract_trades。

    price_wide 需要覆蓋 trades_df 的完整日期範圍。
    """
    if trades_df.empty:
        empty_series = pd.Series(init_cash, index=price_wide.index, name="portfolio_value")
        return {
            "portfolio_series": empty_series,
            "metrics": calculate_metrics(empty_series, trades_df),
        }
    portfolio_series = build_portfolio_series(trades_df, price_wide, init_cash, top_n)
    return {
        "portfolio_series": portfolio_series,
        "metrics": calculate_metrics(portfolio_series, trades_df),
    }


def run_backtest(
        price_wide: pd.DataFrame,
        entries: pd.DataFrame,
        exits: pd.DataFrame,
        init_cash: float = 1_000_000,
        top_n: int = 20,
        sl_stop: float = None,
        tp_stop: float = None,
) -> dict:
    """
    執行回測，回傳交易清單、淨值序列、績效指標。

    Args:
        price_wide: 日期 x 股票的價格矩陣
        entries: 買入訊號矩陣
        exits: 賣出訊號矩陣
        init_cash: 初始資金
        top_n: 每次持股數量
        sl_stop: 停損比例（如 0.20 代表 -20%）
        tp_stop: 停利比例（如 0.50 代表 +50%）

    Returns:
        dict: {"trades_df", "portfolio_series", "metrics"}
    """
    # 只保留有交易訊號的股票
    active_stocks = entries.columns[entries.any()]
    if active_stocks.empty:
        print("[run_backtest] 無任何交易訊號")
        empty_trades = pd.DataFrame(columns=[
            "stock_id", "cohort_date", "entry_date", "exit_date",
            "entry_price", "exit_price", "exit_reason",
            "gross_return", "net_return", "holding_days",
        ])
        empty_series = pd.Series(init_cash, index=price_wide.index, name="portfolio_value")
        return {
            "trades_df": empty_trades,
            "portfolio_series": empty_series,
            "metrics": calculate_metrics(empty_series, empty_trades),
        }

    active_price = price_wide[active_stocks].ffill()
    active_entries = entries[active_stocks]
    active_exits = exits[active_stocks]

    trades_df = extract_trades(
        active_price, active_entries, active_exits,
        sl_stop=sl_stop, tp_stop=tp_stop,
    )
    print(f"交易筆數：{len(trades_df)}")
    if sl_stop is not None or tp_stop is not None:
        reason_counts = trades_df["exit_reason"].value_counts()
        for reason, count in reason_counts.items():
            print(f"  {reason}: {count} 筆")

    portfolio_series = build_portfolio_series(trades_df, active_price, init_cash, top_n)
    metrics = calculate_metrics(portfolio_series, trades_df)

    return {
        "trades_df": trades_df,
        "portfolio_series": portfolio_series,
        "metrics": metrics,
    }
