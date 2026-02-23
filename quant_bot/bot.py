"""
quant_bot — Discord 量化選股助理

指令：
  /signals              查看最新動能選股訊號
  /buy   stock price qty  記錄買入
  /sell  stock price qty  記錄賣出
  /holdings             查看持倉 + 未實現損益
  /pnl                  損益總覽

背景任務：
  每小時檢查是否有新訊號，若有則推播到指定頻道
"""
import os
from datetime import date

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

import db

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID") or "0")
NOTIFY_CHANNEL_ID = int(os.getenv("NOTIFY_CHANNEL_ID") or "0")
OWNER_USER_ID = int(os.getenv("OWNER_USER_ID") or "0")  # 設定後通知走私訊，優先於頻道

# 手續費（28折）與稅率
FEE_RATE = 0.001425 * 0.28
TAX_RATE = 0.003


# ==============================
# Bot 初始化
# ==============================
class QuantBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        db.init_tables()
        # 同步到指定 server（即時生效）
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        check_new_signals.start()

    async def on_ready(self):
        print(f"[Bot] 已上線：{self.user}")


bot = QuantBot()


# ==============================
# /signals
# ==============================
@bot.tree.command(name="signals", description="查看最新動能選股訊號")
async def cmd_signals(interaction: discord.Interaction):
    rows = db.get_latest_signals("momentum")
    if not rows:
        await interaction.response.send_message(
            "⚠️ 尚無動能訊號，每月底自動更新，或手動執行：`python cli.py signal momentum`"
        )
        return

    signal_date = rows[0]["date"]
    embed = discord.Embed(
        title="📊 本月動能選股",
        description=f"訊號日期：{signal_date}",
        color=0x00b4d8,
    )
    for r in rows:
        name = r["stock_name"] or ""
        embed.add_field(
            name=f"#{r['rank']}  {r['stock_id']} {name}",
            value="\u200b",
            inline=False,
        )
    await interaction.response.send_message(embed=embed)


# ==============================
# /buy
# ==============================
@bot.tree.command(name="buy", description="記錄買入")
@app_commands.describe(
    stock_id="股票代號（如 2330）",
    price="每股價格（元）",
    qty="股數（支援小數，零股用）",
    note="備註（選填）",
)
async def cmd_buy(
        interaction: discord.Interaction,
        stock_id: str,
        price: float,
        qty: float,
        note: str = None,
):
    fee = round(max(price * qty * FEE_RATE, 1.0), 2)
    amount = round(price * qty + fee, 2)
    today = date.today().isoformat()

    holding = db.get_holding(stock_id)
    if holding:
        old_qty, old_cost = holding["qty"], holding["avg_cost"]
        new_qty = old_qty + qty
        new_avg_cost = (old_qty * old_cost + qty * price) / new_qty
        db.upsert_holding(stock_id, new_qty, new_avg_cost, holding["entry_date"])
    else:
        new_qty, new_avg_cost = qty, price
        db.upsert_holding(stock_id, qty, price, today)

    db.insert_transaction(
        stock_id=stock_id, action="buy", price=price, qty=qty,
        amount=amount, fee=fee, realized_pnl=None, date=today, note=note,
    )

    name = db.get_stock_name(stock_id)
    embed = discord.Embed(title="✅ 買入記錄", color=0x4caf50)
    embed.add_field(name="股票", value=f"{stock_id} {name}", inline=True)
    embed.add_field(name="買入價", value=f"{price:.2f}", inline=True)
    embed.add_field(name="股數", value=f"{qty}", inline=True)
    embed.add_field(name="手續費", value=f"{fee:.2f}", inline=True)
    embed.add_field(name="總花費", value=f"{amount:.2f}", inline=True)
    embed.add_field(
        name="目前持倉",
        value=f"{new_qty} 股 @ 均價 {new_avg_cost:.2f}",
        inline=False,
    )
    await interaction.response.send_message(embed=embed)


# ==============================
# /sell
# ==============================
@bot.tree.command(name="sell", description="記錄賣出")
@app_commands.describe(
    stock_id="股票代號",
    price="每股賣出價格（元）",
    qty="賣出股數",
    note="備註（選填）",
)
async def cmd_sell(
        interaction: discord.Interaction,
        stock_id: str,
        price: float,
        qty: float,
        note: str = None,
):
    holding = db.get_holding(stock_id)
    if not holding:
        await interaction.response.send_message(f"❌ 找不到 {stock_id} 的持倉")
        return

    if qty > holding["qty"] + 0.001:
        await interaction.response.send_message(
            f"❌ 賣出數量 ({qty}) 超過持倉 ({holding['qty']})"
        )
        return

    fee = round(max(price * qty * FEE_RATE, 1.0), 2)
    tax = round(price * qty * TAX_RATE, 2)
    proceeds = round(price * qty - fee - tax, 2)
    realized_pnl = round((price - holding["avg_cost"]) * qty - fee - tax, 2)
    today = date.today().isoformat()

    remaining_qty = round(holding["qty"] - qty, 6)
    if remaining_qty < 0.001:
        db.delete_holding(stock_id)
    else:
        db.upsert_holding(stock_id, remaining_qty, holding["avg_cost"], holding["entry_date"])

    db.insert_transaction(
        stock_id=stock_id, action="sell", price=price, qty=qty,
        amount=proceeds, fee=fee, realized_pnl=realized_pnl, date=today, note=note,
    )

    name = db.get_stock_name(stock_id)
    pnl_emoji = "📈" if realized_pnl >= 0 else "📉"
    cost_basis = holding["avg_cost"] * qty
    pnl_pct = realized_pnl / cost_basis * 100 if cost_basis > 0 else 0

    embed = discord.Embed(title="🔴 賣出記錄", color=0xf44336)
    embed.add_field(name="股票", value=f"{stock_id} {name}", inline=True)
    embed.add_field(name="賣出價", value=f"{price:.2f}", inline=True)
    embed.add_field(name="股數", value=f"{qty}", inline=True)
    embed.add_field(name="手續費+稅", value=f"{fee + tax:.2f}", inline=True)
    embed.add_field(name="實拿金額", value=f"{proceeds:.2f}", inline=True)
    embed.add_field(
        name=f"{pnl_emoji} 已實現損益",
        value=f"{realized_pnl:+.2f} ({pnl_pct:+.1f}%)",
        inline=False,
    )
    await interaction.response.send_message(embed=embed)


# ==============================
# /holdings
# ==============================
@bot.tree.command(name="holdings", description="查看目前持倉與未實現損益")
async def cmd_holdings(interaction: discord.Interaction):
    holdings = db.get_all_holdings()
    if not holdings:
        await interaction.response.send_message("目前無持倉")
        return

    embed = discord.Embed(title="📊 目前持倉", color=0xff9800)
    total_cost = total_value = 0.0

    for h in holdings:
        cost = h["qty"] * h["avg_cost"]
        total_cost += cost
        current_price = db.get_latest_price(h["stock_id"])
        name = db.get_stock_name(h["stock_id"])

        if current_price:
            value = h["qty"] * current_price
            pnl = value - cost
            pnl_pct = pnl / cost * 100
            total_value += value
            detail = (
                f"股數：{h['qty']} | 均價：{h['avg_cost']:.2f} | 現價：{current_price:.2f}\n"
                f"損益：{pnl:+.0f} ({pnl_pct:+.1f}%)"
            )
        else:
            total_value += cost
            detail = f"股數：{h['qty']} | 均價：{h['avg_cost']:.2f} | 現價：無資料"

        embed.add_field(name=f"{h['stock_id']} {name}", value=detail, inline=False)

    total_pnl = total_value - total_cost
    total_pnl_pct = total_pnl / total_cost * 100 if total_cost > 0 else 0
    embed.set_footer(
        text=f"總成本：{total_cost:.0f}  現值：{total_value:.0f}  未實現：{total_pnl:+.0f} ({total_pnl_pct:+.1f}%)"
    )
    await interaction.response.send_message(embed=embed)


# ==============================
# /pnl
# ==============================
@bot.tree.command(name="pnl", description="損益總覽")
async def cmd_pnl(interaction: discord.Interaction):
    holdings = db.get_all_holdings()
    transactions = db.get_transactions()

    realized = sum(t["realized_pnl"] for t in transactions if t["realized_pnl"] is not None)
    unrealized = total_cost = 0.0

    for h in holdings:
        cost = h["qty"] * h["avg_cost"]
        total_cost += cost
        current_price = db.get_latest_price(h["stock_id"])
        if current_price:
            unrealized += h["qty"] * current_price - cost

    total_pnl = realized + unrealized

    embed = discord.Embed(title="💰 損益總覽", color=0x9c27b0)
    embed.add_field(name="未實現損益", value=f"{unrealized:+.0f} 元", inline=True)
    embed.add_field(name="已實現損益", value=f"{realized:+.0f} 元", inline=True)
    embed.add_field(name="總損益", value=f"{total_pnl:+.0f} 元", inline=True)
    embed.add_field(name="在途成本", value=f"{total_cost:.0f} 元", inline=True)
    await interaction.response.send_message(embed=embed)


# ==============================
# 背景任務：推播新訊號
# ==============================
@tasks.loop(hours=1)
async def check_new_signals():
    # 決定通知目標：優先私訊 OWNER，否則發頻道
    if OWNER_USER_ID:
        target = await bot.fetch_user(OWNER_USER_ID)
    elif NOTIFY_CHANNEL_ID:
        target = bot.get_channel(NOTIFY_CHANNEL_ID)
    else:
        return
    if not target:
        return

    for sig_type, title, color in [
        ("momentum", "📊 本月動能選股更新", 0x00b4d8),
        ("mf_rank",  "🏆 年度 MF 排名更新",  0xff9800),
    ]:
        rows = db.get_latest_signals(sig_type)
        if not rows:
            continue

        latest_date = rows[0]["date"]
        state_key = f"last_notified_{sig_type}"

        if db.get_bot_state(state_key) == latest_date:
            continue

        # Discord embed 上限 25 個 fields，超過改用純文字列表
        lines = [f"#{r['rank']:>3}  {r['stock_id']}  {r['stock_name'] or ''}" for r in rows]
        embed = discord.Embed(title=title, description=f"訊號日期：{latest_date}", color=color)
        if len(rows) <= 25:
            for r in rows:
                embed.add_field(name=f"#{r['rank']}  {r['stock_id']}  {r['stock_name'] or ''}", value="\u200b", inline=False)
        else:
            # 超過 25 支（如 mf_rank top50）改用 code block
            embed.description += "\n```\n" + "\n".join(lines) + "\n```"

        await target.send(embed=embed)
        db.set_bot_state(state_key, latest_date)


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
