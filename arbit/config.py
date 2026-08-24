from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Settings:
    telegram_token: str
    admin_chat_id: str | None
    min_profit_pct: float
    poll_interval_seconds: int
    trade_amount_usd: float
    slippage_bps: int
    dexes: list[str]
    token_symbols: list[str] | None
    cooldown_seconds: int
    subscribers_file: str


def load_settings() -> Settings:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN не задан. Скопируйте .env.example в .env и укажите токен бота от @BotFather."
        )

    dexes_raw = os.getenv("JUP_DEXES", "Orca,Raydium")
    dexes = [d.strip() for d in dexes_raw.split(",") if d.strip()]
    if len(dexes) < 2:
        raise RuntimeError("JUP_DEXES должен содержать минимум 2 биржи через запятую, например: Orca,Raydium")

    tokens_raw = os.getenv("TOKENS")
    token_symbols = [t.strip().upper() for t in tokens_raw.split(",") if t.strip()] if tokens_raw else None

    return Settings(
        telegram_token=token,
        admin_chat_id=os.getenv("TELEGRAM_ADMIN_CHAT_ID"),
        min_profit_pct=float(os.getenv("MIN_PROFIT_PERCENT", "10")),
        poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "30")),
        trade_amount_usd=float(os.getenv("TRADE_AMOUNT_USD", "500")),
        slippage_bps=int(os.getenv("SLIPPAGE_BPS", "50")),
        dexes=dexes,
        token_symbols=token_symbols,
        cooldown_seconds=int(os.getenv("SIGNAL_COOLDOWN_SECONDS", "900")),
        subscribers_file=os.getenv("SUBSCRIBERS_FILE", "data/subscribers.json"),
    )
