"""
量化交易系統 CLI

使用方式：
    # 資料管理
    python cli.py list
    python cli.py fetch all
    python cli.py fetch taiwan_stock_daily
    python cli.py fetch taiwan_stock_daily --start 2015-01-01

    # 訊號產生
    python cli.py signal mf                    # 跑 MF 排名，寫入 signals
    python cli.py signal momentum              # 跑動能月選股，寫入 signals
    python cli.py signal mf --date 2026-04-01  # 指定訊號日期
    python cli.py signal list                  # 查看最新訊號
"""
import argparse
import sys

from data.database import Database
from data.fetcher import API_CONFIG, Fetcher


# ==============================
# list 指令
# ==============================
def cmd_list(_args):
    """列出所有 API 狀態與上次更新時間"""
    db = Database()
    status_map = db.get_all_fetch_status()

    print(f"\n{'API':<45} {'Table':<16} {'上次成功':<22} {'筆數':>12}  {'狀態'}")
    print("-" * 105)

    for api_name, config in API_CONFIG.items():
        table = config["table"]
        log = status_map.get(api_name)

        if log:
            executed_at = log["executed_at"][:19].replace("T", " ")
            records = f"{log['records']:,}" if log["records"] else "-"
            status = "✓ success"
        else:
            executed_at = "-"
            records = "-"
            status = "尚未執行"

        print(f"{api_name:<45} {table:<16} {executed_at:<22} {records:>12}  {status}")

    print()


# ==============================
# fetch 指令
# ==============================
def cmd_fetch(args):
    """執行資料拉取"""
    api_name = args.api_name
    start_date = args.start

    fetcher = Fetcher()

    try:
        if api_name == "all":
            fetcher.fetch_all(start_date=start_date)
        else:
            if api_name not in API_CONFIG:
                print(f"錯誤：未知的 api_name '{api_name}'")
                print(f"可用選項：{', '.join(API_CONFIG.keys())}, all")
                sys.exit(1)
            fetcher.fetch(api_name=api_name, start_date=start_date)

    except ValueError as e:
        print(f"\n錯誤：{e}")
        sys.exit(1)


# ==============================
# signal 指令
# ==============================
def cmd_signal(args):
    """產生或查詢選股訊號"""
    strategy = args.strategy

    if strategy == "list":
        _cmd_signal_list(args)
    elif strategy == "mf":
        _cmd_signal_mf(args)
    elif strategy == "momentum":
        _cmd_signal_momentum(args)


def _cmd_signal_list(args):
    """列出最新訊號"""
    db = Database()
    df = db.get_signals()

    if df.empty:
        print("尚無訊號資料。請先執行 python cli.py signal mf 或 signal momentum")
        return

    for sig_type in df["type"].unique():
        subset = df[df["type"] == sig_type]
        latest_date = subset["date"].max()
        latest = subset[subset["date"] == latest_date].sort_values("rank")

        print(f"\n=== {sig_type}  ({latest_date}) ===")
        for _, row in latest.iterrows():
            print(f"  #{int(row['rank']):>3}  {row['stock_id']}")


def _cmd_signal_mf(args):
    from runners.mf import run_mf_ranking
    run_mf_ranking(
        signal_date=args.date,
        top_n=args.top_n,
    )


def _cmd_signal_momentum(args):
    from runners.momentum import run_momentum_signals
    run_momentum_signals(
        signal_date=args.date,
        quality_top_n=args.quality_top_n,
        momentum_top_n=args.top_n,
    )


# ==============================
# CLI 入口
# ==============================
def main():
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="量化交易系統 CLI",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="command")
    subparsers.required = True

    # list 指令
    list_parser = subparsers.add_parser("list", help="列出所有 API 狀態與上次更新時間")
    list_parser.set_defaults(func=cmd_list)

    # fetch 指令
    fetch_parser = subparsers.add_parser("fetch", help="從 FinMind API 拉取資料存入資料庫")
    fetch_parser.add_argument(
        "api_name",
        choices=list(API_CONFIG.keys()) + ["all"],
        help=f"可用：{', '.join(API_CONFIG.keys())}, all",
    )
    fetch_parser.add_argument("--start", metavar="YYYY-MM-DD", help="強制指定起始日期")
    fetch_parser.set_defaults(func=cmd_fetch)

    # signal 指令
    signal_parser = subparsers.add_parser("signal", help="產生或查詢選股訊號")
    signal_subparsers = signal_parser.add_subparsers(dest="strategy", metavar="strategy")
    signal_subparsers.required = True

    # signal list
    sl = signal_subparsers.add_parser("list", help="列出最新訊號")
    sl.set_defaults(func=cmd_signal)

    # signal mf
    sm = signal_subparsers.add_parser("mf", help="執行 MagicFormula 排名（每年 4/1）")
    sm.add_argument("--date", metavar="YYYY-MM-DD", help="訊號日期（預設今天）")
    sm.add_argument("--top-n", type=int, default=50, dest="top_n", help="品質宇宙大小（預設 50）")
    sm.set_defaults(func=cmd_signal)

    # signal momentum
    smo = signal_subparsers.add_parser("momentum", help="執行動能月選股（每月底）")
    smo.add_argument("--date", metavar="YYYY-MM-DD", help="訊號日期（預設今天）")
    smo.add_argument("--top-n", type=int, default=5, dest="top_n", help="選股數量（預設 5）")
    smo.add_argument("--quality-top-n", type=int, default=50, dest="quality_top_n",
                     help="MF 品質宇宙大小（預設 50）")
    smo.set_defaults(func=cmd_signal)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
