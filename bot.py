#!/usr/bin/env python3
import asyncio
import json
import logging
import os
import signal
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp
import discord
import gspread
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from discord.ext import commands
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN", "")
CHANNEL_ID = int(os.getenv("DISCORD_CHANNEL_ID", "0"))
SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "")
SERVICE_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
STATE_FILE = Path(os.getenv("STATE_FILE", "state.json"))
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("url_guardian")


def load_state() -> dict[str, str]:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        log.warning("state file unreadable, starting fresh")
        return {}


def save_state(state: dict[str, str]) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def load_targets() -> list[tuple[str, str]]:
    creds = Credentials.from_service_account_info(json.loads(SERVICE_JSON), scopes=SCOPES)
    ws = gspread.authorize(creds).open_by_key(SHEET_ID).worksheet("Monitoring")
    out: list[tuple[str, str]] = []
    for row in ws.get("A:B"):
        if len(row) < 2:
            continue
        label, url = row[0].strip(), row[1].strip()
        if url.lower().startswith(("http://", "https://")):
            out.append((label or url, url))
    return out


_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
}


def _classify(status: int) -> str:
    return "Active" if status < 500 else "Inactive"


async def check_url(session: aiohttp.ClientSession, url: str) -> str:
    try:
        async with session.head(
            url, allow_redirects=True, max_redirects=10, ssl=True, headers=_HEADERS
        ) as r:
            if r.status == 405:
                async with session.get(
                    url, allow_redirects=True, max_redirects=10, ssl=True, headers=_HEADERS
                ) as r2:
                    return _classify(r2.status)
            return _classify(r.status)
    except Exception:
        try:
            async with session.get(
                url, allow_redirects=True, max_redirects=10, ssl=True, headers=_HEADERS
            ) as r:
                return _classify(r.status)
        except Exception:
            return "Inactive"


class URLGuardian(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.scheduler = AsyncIOScheduler()
        self.session: aiohttp.ClientSession | None = None
        self.owner: discord.abc.User | None = None
        self.channel: discord.abc.Messageable | None = None
        self.previous = load_state()
        self.current: dict[str, tuple[str, str]] = {}
        self._ready = False

    async def critical(self, msg: str) -> None:
        log.error(msg)
        if self.owner:
            try:
                await self.owner.send(f"URL Guardian critical failure:\n{msg}")
            except Exception:
                pass

    async def monitor_cycle(self) -> None:
        try:
            if not self.session or self.session.closed:
                self.session = aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=10)
                )

            targets = await asyncio.to_thread(load_targets)

            if self.channel is None:
                self.channel = self.get_channel(CHANNEL_ID) or await self.fetch_channel(CHANNEL_ID)

            states = await asyncio.gather(
                *(check_url(self.session, u) for _, u in targets)
            )

            live: dict[str, tuple[str, str]] = {}
            for (label, url), state in zip(targets, states):
                live[url] = (label, state)
                old = self.previous.get(url)
                if old is not None and old != state:
                    icon = "🟢" if state == "Active" else "🔴"
                    word = "ACTIVE" if state == "Active" else "INACTIVE"
                    t = datetime.now().strftime("%H:%M")
                    await self.channel.send(f"{icon} [{t}] {word} \u2192 {url} ({label})")
                self.previous[url] = state

            for stale in list(self.previous):
                if stale not in live:
                    self.previous.pop(stale)

            self.current = live
            save_state(self.previous)
            log.info("checked %d URL(s)", len(live))

        except Exception as e:
            log.exception("monitor cycle failed")
            self.channel = None
            await self.critical(str(e))

    async def on_ready(self) -> None:
        if self._ready:
            log.info("reconnected as %s", self.user)
            return
        self._ready = True
        log.info("logged in as %s", self.user)

        app_info = await self.application_info()
        self.owner = app_info.owner

        self.scheduler.add_job(
            self.monitor_cycle,
            "interval",
            seconds=150,
            id="monitor",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=30,
        )
        self.scheduler.start()
        await self.monitor_cycle()

    async def close(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        if self.session and not self.session.closed:
            await self.session.close()
        await super().close()


bot = URLGuardian()


@bot.command(name="status")
async def status_cmd(ctx: commands.Context[Any]) -> None:
    if not bot.current:
        await ctx.reply(
            "No data yet — first monitoring cycle is still running.",
            mention_author=False,
        )
        return

    header = f"{'STATUS':8} | {'LABEL':24} | URL"
    divider = "-" * 80
    rows = [header, divider]
    for url, (label, state) in sorted(bot.current.items(), key=lambda x: x[1][0].lower()):
        rows.append(f"{state.upper():8} | {label[:24]:24} | {url}")

    chunks: list[str] = []
    current_chunk: list[str] = []
    size = 0
    for row in rows:
        if size + len(row) + 9 > 1900:
            chunks.append("\n".join(current_chunk))
            current_chunk = [row]
            size = len(row) + 1
        else:
            current_chunk.append(row)
            size += len(row) + 1
    if current_chunk:
        chunks.append("\n".join(current_chunk))

    for i, chunk in enumerate(chunks):
        if i == 0:
            await ctx.reply(f"```text\n{chunk}\n```", mention_author=False)
        else:
            await ctx.send(f"```text\n{chunk}\n```")


async def main() -> None:
    if not all([TOKEN, CHANNEL_ID, SHEET_ID, SERVICE_JSON]):
        raise RuntimeError("Missing required values in .env")
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.create_task(bot.close()))
        except NotImplementedError:
            pass
    await bot.start(TOKEN)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        log.exception("fatal startup error")
        raise SystemExit(1)
