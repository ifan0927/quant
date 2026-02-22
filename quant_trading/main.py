import os
from itertools import product

import pandas as pd
from dotenv import load_dotenv

from data.database import Database
from strategy.magic_formula import MagicFormula
from backtest import get_price_wide, build_signals, run_backtest, extract_trades, metrics_from_trades, run_momentum_backtest
from strategy.momentum import get_quality_universe_by_year, build_monthly_selections

load_dotenv()


def _fetch_taiex(start_date: str) -> pd.Series:
    """從 FinMind 拉加權指數收盤價，回傳 Series(index=date, values=close)"""
    from FinMind.data import DataLoader
    api = DataLoader()
    api.login_by_token(os.getenv("API_TOKEN"))
    df = api.taiwan_stock_daily(stock_id="TAIEX", start_date=start_date)
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")["close"]


def run_backtest_flow(start_date: str = "2020-01-01", top_n: int = 20):
    """
    回測主流程。
    假設資料已經存在 DB，直接讀取計算。
    """
    db = Database()

    # Step 1: 計算魔法公式排名
    mf = MagicFormula(db=db)
    rank_df = mf.calculate_rank(start_date=start_date)

    if rank_df.empty:
        print("排名資料為空，請先執行 setup() 拉取資料")
        return

    print(f"排名資料：{len(rank_df)} 筆，日期範圍 {rank_df['date'].min()} ~ {rank_df['date'].max()}")

    # Step 2: 準備回測資料（只拉排名裡出現過的股票，節省記憶體）
    ranked_stock_ids = rank_df["stock_id"].unique().tolist()
    price_df = db.get_stock_price(stock_ids=ranked_stock_ids, start_date=start_date)
    price_wide = get_price_wide(price_df)
    print(f"股價矩陣：{price_wide.shape[0]} 天 x {price_wide.shape[1]} 支股票")

    entries, exits = build_signals(rank_df, price_wide, top_n=top_n, rebalance_month=3)

    # Step 3: 回測 — 無停損
    print("\n=== 無停損 ===")
    result = run_backtest(price_wide, entries, exits, top_n=top_n)
    _print_metrics(result["metrics"])

    # Step 4: 回測 — 有停損停利
    print("\n=== 有停損 -20% / 停利 +50% ===")
    result_sl = run_backtest(price_wide, entries, exits, sl_stop=0.20, tp_stop=0.50, top_n=top_n)
    _print_metrics(result_sl["metrics"])

    # Step 5: 大盤 benchmark
    print("\n=== 大盤 (TAIEX) ===")
    taiex = _fetch_taiex(start_date)
    series = result["portfolio_series"]
    taiex = taiex.reindex(series.index).ffill().dropna()
    if len(taiex) >= 2:
        taiex_return = (taiex.iloc[-1] / taiex.iloc[0] - 1) * 100
        n_years = len(taiex) / 252
        taiex_annual = ((1 + taiex_return / 100) ** (1 / n_years) - 1) * 100
        print(f"總報酬：{taiex_return:.2f}%")
        print(f"年化報酬：{taiex_annual:.2f}%")
    else:
        print("大盤資料不足")


def run_param_sweep(
        in_sample_end: str = "2020-12-31",
        start_date: str = "2015-01-01",
):
    """
    In-sample 參數掃描 + Out-of-sample 驗證。

    In-sample:  start_date ~ in_sample_end（調參數）
    Out-of-sample: in_sample_end 之後（驗證）
    """
    db = Database()
    mf = MagicFormula(db=db)
    rank_df = mf.calculate_rank(start_date=start_date)

    if rank_df.empty:
        print("排名資料為空")
        return

    ranked_stock_ids = rank_df["stock_id"].unique().tolist()
    price_df = db.get_stock_price(stock_ids=ranked_stock_ids, start_date=start_date)
    price_wide = get_price_wide(price_df)

    in_sample_end_ts = pd.Timestamp(in_sample_end)

    # 參數組合
    top_n_list = [10, 15, 20, 30]
    holding_days_list = [126, 252]
    sl_configs = [
        (None, None, "無停損"),
        (0.20, None, "停損-20%"),
        (0.30, None, "停損-30%"),
        (0.20, 0.50, "停損-20%/停利+50%"),
    ]

    print(f"=== In-Sample: {start_date} ~ {in_sample_end} （cohort 進場日為準）===")
    print(f"=== Out-of-Sample: {in_sample_end} 之後 ===\n")

    results = []

    for top_n, holding_days in product(top_n_list, holding_days_list):
        entries, exits = build_signals(
            rank_df, price_wide, top_n=top_n,
            holding_days=holding_days, rebalance_month=3,
        )

        # 取出有訊號的股票，準備 active_price（之後 extract_trades 用）
        active_stocks = entries.columns[entries.any()]
        active_price = price_wide[active_stocks].ffill()
        active_entries = entries[active_stocks]
        active_exits = exits[active_stocks]

        for sl_stop, tp_stop, sl_label in sl_configs:
            # 一次跑完所有交易，再按 cohort_date 切 IS / OOS
            all_trades = extract_trades(
                active_price, active_entries, active_exits,
                sl_stop=sl_stop, tp_stop=tp_stop,
            )

            is_trades = all_trades[all_trades["cohort_date"] <= in_sample_end_ts].copy()
            oos_trades = all_trades[all_trades["cohort_date"] > in_sample_end_ts].copy()

            # IS：用 IS 交易覆蓋的完整日期範圍
            if not is_trades.empty:
                is_price_slice = active_price.loc[:is_trades["exit_date"].max()]
                is_result = metrics_from_trades(is_trades, is_price_slice, top_n=top_n)
            else:
                is_result = {"metrics": {"annualized_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0}}

            # OOS：從第一個 OOS cohort 進場日起算
            if not oos_trades.empty:
                oos_price_slice = active_price.loc[oos_trades["entry_date"].min():]
                oos_result = metrics_from_trades(oos_trades, oos_price_slice, top_n=top_n)
            else:
                oos_result = {"metrics": {"annualized_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0, "total_return_pct": 0}}

            is_m = is_result["metrics"]
            oos_m = oos_result["metrics"]

            results.append({
                "top_n": top_n,
                "holding_days": holding_days,
                "sl_config": sl_label,
                "is_cohorts": int(is_trades["cohort_date"].nunique()) if not is_trades.empty else 0,
                "oos_cohorts": int(oos_trades["cohort_date"].nunique()) if not oos_trades.empty else 0,
                "is_annual_ret": is_m["annualized_return_pct"],
                "is_sharpe": is_m["sharpe_ratio"],
                "is_max_dd": is_m["max_drawdown_pct"],
                "oos_annual_ret": oos_m["annualized_return_pct"],
                "oos_sharpe": oos_m["sharpe_ratio"],
                "oos_max_dd": oos_m["max_drawdown_pct"],
                "oos_total_ret": oos_m.get("total_return_pct", 0),
            })

    # 整理結果表格
    results_df = pd.DataFrame(results)
    results_df = results_df.sort_values("is_sharpe", ascending=False)

    print("\n" + "=" * 100)
    print("參數掃描結果（按 in-sample Sharpe 排序）")
    print("=" * 100)

    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 120)
    pd.set_option("display.float_format", lambda x: f"{x:.2f}")

    display_df = results_df.rename(columns={
        "top_n": "TopN",
        "holding_days": "持有天",
        "sl_config": "停損設定",
        "is_cohorts": "IS組數",
        "oos_cohorts": "OOS組數",
        "is_annual_ret": "IS年化%",
        "is_sharpe": "IS Sharpe",
        "is_max_dd": "IS回撤%",
        "oos_annual_ret": "OOS年化%",
        "oos_sharpe": "OOS Sharpe",
        "oos_max_dd": "OOS回撤%",
        "oos_total_ret": "OOS總報酬%",
    })
    print(display_df.to_string(index=False))

    # 標出最佳 in-sample 參數在 OOS 的表現
    best = results_df.iloc[0]
    print(f"\n最佳 In-Sample 參數：top_n={int(best['top_n'])}, "
          f"holding_days={int(best['holding_days'])}, {best['sl_config']}")
    print(f"  IS:  年化 {best['is_annual_ret']:.2f}%, Sharpe {best['is_sharpe']:.2f}, 回撤 {best['is_max_dd']:.2f}%")
    print(f"  OOS: 年化 {best['oos_annual_ret']:.2f}%, Sharpe {best['oos_sharpe']:.2f}, 回撤 {best['oos_max_dd']:.2f}%")


def _print_metrics(m: dict):
    """印出績效指標。"""
    print(f"總報酬：{m['total_return_pct']:.2f}%")
    print(f"年化報酬：{m['annualized_return_pct']:.2f}%")
    print(f"Sharpe Ratio：{m['sharpe_ratio']:.2f}")
    print(f"最大回撤：{m['max_drawdown_pct']:.2f}%")
    print(f"勝率：{m['win_rate_pct']:.2f}%")
    print(f"平均持股報酬：{m['avg_holding_return_pct']:.2f}%")
    print(f"總交易筆數：{m['total_trades']}")

    if m["cohort_returns"]:
        print("\n各年度 cohort 平均報酬：")
        for cohort_date, ret in m["cohort_returns"].items():
            print(f"  {cohort_date}: {ret:+.2f}%")


def run_momentum_flow(start_date: str = "2015-01-01", quality_top_n: int = 50, momentum_top_n: int = 5):
    """
    魔法公式品質宇宙 + 動能月選股 回測流程。

    Args:
        quality_top_n: 魔法公式選出的品質宇宙大小（每年 top N 支）
        momentum_top_n: 每月從品質宇宙裡選幾支動能最強的
    """
    db = Database()
    mf = MagicFormula(db=db)
    rank_df = mf.calculate_rank(start_date=start_date)

    if rank_df.empty:
        print("排名資料為空")
        return

    ranked_ids = rank_df["stock_id"].unique().tolist()
    price_df = db.get_stock_price(stock_ids=ranked_ids, start_date=start_date)
    price_wide = get_price_wide(price_df)

    # 品質宇宙：每年魔法公式 top quality_top_n
    universe_by_year = get_quality_universe_by_year(rank_df, top_n=quality_top_n)
    print(f"品質宇宙：每年前 {quality_top_n} 支，共 {len(universe_by_year)} 個年份")

    # 月度動能選股
    selections = build_monthly_selections(price_wide, universe_by_year, top_n=momentum_top_n)
    print(f"再平衡次數：{len(selections)} 次（約 {len(selections)/12:.1f} 年）")

    # 回測
    result = run_momentum_backtest(price_wide, selections, top_n=momentum_top_n)
    m = result["metrics"]

    print(f"\n=== 魔法公式品質宇宙 top{quality_top_n} + 動能月選 top{momentum_top_n} ===")
    print(f"總報酬：{m['total_return_pct']:.2f}%")
    print(f"年化報酬：{m['annualized_return_pct']:.2f}%")
    print(f"Sharpe Ratio：{m['sharpe_ratio']:.2f}")
    print(f"最大回撤：{m['max_drawdown_pct']:.2f}%")

    # 換手率統計
    mr = result["monthly_results"]
    if not mr.empty:
        print(f"平均月換手率：{mr['turnover_pct'].mean():.1f}%")

    # 對照組：魔法公式單純 top5（不做月動能篩選）
    print(f"\n=== 對照：魔法公式 top5（年持有，不做動能篩選）===")
    entries, exits = build_signals(rank_df, price_wide, top_n=5, rebalance_month=3)
    active = entries.columns[entries.any()]
    all_trades = extract_trades(price_wide[active].ffill(), entries[active], exits[active])
    ref = metrics_from_trades(all_trades, price_wide[active].ffill(), top_n=5)
    rm = ref["metrics"]
    print(f"總報酬：{rm['total_return_pct']:.2f}%")
    print(f"年化報酬：{rm['annualized_return_pct']:.2f}%")
    print(f"Sharpe Ratio：{rm['sharpe_ratio']:.2f}")
    print(f"最大回撤：{rm['max_drawdown_pct']:.2f}%")

    # 大盤
    print(f"\n=== 大盤 (TAIEX) ===")
    taiex = _fetch_taiex(start_date)
    series = result["portfolio_series"]
    taiex = taiex.reindex(series.index).ffill().dropna()
    if len(taiex) >= 2:
        tr = (taiex.iloc[-1] / taiex.iloc[0] - 1) * 100
        annual = ((1 + tr / 100) ** (1 / (len(taiex) / 252)) - 1) * 100
        print(f"總報酬：{tr:.2f}%")
        print(f"年化報酬：{annual:.2f}%")


if __name__ == "__main__":

    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "sweep":
        run_param_sweep()
    elif len(sys.argv) > 1 and sys.argv[1] == "momentum":
        run_momentum_flow(start_date="2015-01-01")
    else:
        run_backtest_flow(start_date="2015-01-01", top_n=20)
