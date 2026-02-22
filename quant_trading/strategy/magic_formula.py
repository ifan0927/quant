import pandas as pd

from data.database import Database


class MagicFormula:
    """
    魔法公式選股策略。
    從資料庫讀取原始資料，計算兩個核心指標並排名。

    核心指標：
        return_on_capital = EBIT / 資產總額
        earnings_yield    = EBIT / EV
        EV = 市值 + 負債總額 - 現金及約當現金
        市值 = 收盤價 × 股本合計 / 10

    使用方式：
        mf = MagicFormula()
        rank_df = mf.calculate_rank(start_date="2020-01-01")
    """

    # 需要從資產負債表取出的科目
    BALANCE_TARGETS = ["TotalAssets", "Liabilities", "CashAndCashEquivalents", "CapitalStock"]

    # 排除的產業類別與股票類型（與 Fetcher 一致）
    EXCLUDE_INDUSTRIES = [
        "金融保險", "金融保險業",
        "ETF", "上櫃ETF", "ETN",
        "存託憑證", "Index", "受益證券",
        "大盤", "創新板股票",
    ]
    EXCLUDE_TYPES = ["tpex", "emerging"]

    def __init__(self, db: Database = None):
        self.db = db or Database()

    # ==============================
    # 公開方法
    # ==============================
    def calculate_rank(
            self,
            start_date: str,
            stock_ids: list[str] = None,
            min_avg_volume: float = 500_000,
    ) -> pd.DataFrame:
        """
        計算魔法公式排名。

        Args:
            start_date: 資料起始日期
            stock_ids: 指定股票清單，None 表示從 stock_info 過濾合格股票
            min_avg_volume: 最低日均成交量（股），低於此值排除。0 表示不過濾

        Returns:
            columns: date, stock_id, return_on_capital, earnings_yield,
                     rank_roc, rank_ey, magic_rank
        """
        if stock_ids is None:
            stock_ids = self._get_eligible_stock_ids()
            print(f"[MagicFormula] 合格股票池：{len(stock_ids)} 支")

        ebit_df = self._get_ebit(start_date, stock_ids)
        balance_df = self._get_balance(start_date, stock_ids)
        price_df = self._get_price(start_date, stock_ids)

        if ebit_df.empty or balance_df.empty or price_df.empty:
            print("[MagicFormula] 資料不足，無法計算排名")
            return pd.DataFrame()

        merged_df = self._merge(ebit_df, balance_df, price_df)
        rank_df = self._calculate(merged_df, price_df, min_avg_volume)

        return rank_df

    # ==============================
    # 資料讀取
    # ==============================
    def _get_eligible_stock_ids(self) -> list[str]:
        """從 stock_info 過濾合格股票（排除金融、ETF 等）"""
        info_df = self.db.get_stock_info(
            exclude_types=self.EXCLUDE_TYPES,
            exclude_industries=self.EXCLUDE_INDUSTRIES,
        )
        return info_df["stock_id"].tolist()

    def _get_ebit(self, start_date: str, stock_ids: list[str] = None) -> pd.DataFrame:
        """從 DB 取損益表，篩出 EBIT（OperatingIncome）"""
        df = self.db.get_financial_data(
            source="financial_statement",
            stock_ids=stock_ids,
            start_date=start_date,
        )

        ebit_df = df[df["type"] == "OperatingIncome"][["date", "stock_id", "value"]].copy()
        ebit_df = ebit_df.rename(columns={"value": "ebit"})
        ebit_df["date"] = pd.to_datetime(ebit_df["date"])

        return ebit_df

    def _get_balance(self, start_date: str, stock_ids: list[str] = None) -> pd.DataFrame:
        """從 DB 取資產負債表，轉成寬格式"""
        df = self.db.get_financial_data(
            source="balance_sheet",
            stock_ids=stock_ids,
            start_date=start_date,
        )

        balance_filtered = df[df["type"].isin(self.BALANCE_TARGETS)][
            ["date", "stock_id", "type", "value"]
        ].copy()

        balance_wide = balance_filtered.pivot_table(
            index=["date", "stock_id"],
            columns="type",
            values="value",
        ).reset_index()
        balance_wide.columns.name = None
        balance_wide["date"] = pd.to_datetime(balance_wide["date"])

        return balance_wide

    def _get_price(self, start_date: str, stock_ids: list[str] = None) -> pd.DataFrame:
        """從 DB 取每日股價"""
        df = self.db.get_stock_price(
            stock_ids=stock_ids,
            start_date=start_date,
        )
        price_df = df[["date", "stock_id", "close", "Trading_Volume"]].copy()
        price_df["date"] = pd.to_datetime(price_df["date"])

        return price_df

    # ==============================
    # 資料合併
    # ==============================
    def _merge(self, ebit_df: pd.DataFrame, balance_df: pd.DataFrame, price_df: pd.DataFrame) -> pd.DataFrame:
        """
        合併三張表。
        1. 損益表 inner join 資產負債表（同一季度）
        2. merge_asof 對齊最近的股價（財報日期後的第一個交易日，避免 look-ahead bias）
        """
        fundamental_df = ebit_df.merge(balance_df, on=["date", "stock_id"], how="inner")

        if fundamental_df.empty:
            return pd.DataFrame()

        fundamental_df = fundamental_df.sort_values("date")
        price_df = price_df.sort_values("date")

        # direction='forward'：找財報日期當天或之後的最近股價，避免 look-ahead bias
        merged_df = pd.merge_asof(
            fundamental_df,
            price_df[["date", "stock_id", "close", "Trading_Volume"]],
            on="date",
            by="stock_id",
            direction="forward",
        )

        return merged_df

    # ==============================
    # 指標計算與排名
    # ==============================
    def _calculate(
            self,
            df: pd.DataFrame,
            price_df: pd.DataFrame,
            min_avg_volume: float,
    ) -> pd.DataFrame:
        """計算兩個核心指標並排名，排除低流動性股票"""
        df = df.copy()

        # 流動性過濾：用財報日期前 60 個交易日的平均成交量
        if min_avg_volume > 0:
            vol_df = price_df[["date", "stock_id", "Trading_Volume"]].copy()
            vol_df = vol_df.sort_values("date")
            vol_df["avg_vol_60d"] = (
                vol_df.groupby("stock_id")["Trading_Volume"]
                .transform(lambda x: x.rolling(60, min_periods=20).mean())
            )
            vol_for_merge = vol_df[["date", "stock_id", "avg_vol_60d"]].dropna().sort_values("date")
            df = df.sort_values("date")
            df = pd.merge_asof(
                df, vol_for_merge,
                on="date", by="stock_id", direction="backward",
            )
            before = len(df)
            df = df[df["avg_vol_60d"] >= min_avg_volume].copy()
            filtered = before - len(df)
            if filtered > 0:
                print(f"[MagicFormula] 流動性過濾：排除 {filtered} 筆（日均量 < {min_avg_volume:,.0f} 股）")

        # 市值和 EV
        df["market_cap"] = df["close"] * df["CapitalStock"] / 10
        df["ev"] = df["market_cap"] + df["Liabilities"] - df["CashAndCashEquivalents"]

        # 核心指標
        df["return_on_capital"] = df["ebit"] / df["TotalAssets"]
        df["earnings_yield"] = df["ebit"] / df["ev"]

        # 排除無效值（EV 為 0 或負數會導致 earnings_yield 異常）
        df = df[df["ev"] > 0].copy()

        # 每個日期內排名
        df["rank_roc"] = df.groupby("date")["return_on_capital"].rank(ascending=False)
        df["rank_ey"] = df.groupby("date")["earnings_yield"].rank(ascending=False)
        df["magic_rank"] = df["rank_roc"] + df["rank_ey"]

        df = df.sort_values(["date", "magic_rank"])

        return df[["date", "stock_id", "return_on_capital", "earnings_yield",
                   "rank_roc", "rank_ey", "magic_rank"]]