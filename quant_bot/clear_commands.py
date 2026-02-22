"""
一次性工具：清除所有舊的 slash 指令，再重新同步新的。
執行一次後可刪除此檔案。
"""
import asyncio
import os

import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID") or "0")


async def clear_and_sync():
    intents = discord.Intents.default()
    client = discord.Client(intents=intents)
    tree = app_commands.CommandTree(client)

    @client.event
    async def on_ready():
        print(f"登入：{client.user}")

        # 清除 global 指令
        tree.clear_commands(guild=None)
        await tree.sync()
        print("✓ 清除 global 指令")

        # 清除 guild 指令
        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            tree.clear_commands(guild=guild)
            await tree.sync(guild=guild)
            print(f"✓ 清除 guild ({GUILD_ID}) 指令")

        print("完成，等 Discord 生效（約 10 秒後重啟 Bot）")
        await client.close()

    await client.start(DISCORD_TOKEN)


asyncio.run(clear_and_sync())
