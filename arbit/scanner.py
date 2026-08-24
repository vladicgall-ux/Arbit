from __future__ import annotations

import datetime as dt
import logging

import httpx
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from .arbitrage import scan_token
from .jupiter_client import JupiterClient
from .telegram_bot import format_signal
from .tokens import DEFAULT_TOKENS, QUOTE_TOKEN

log = logging.getLogger(__name__)

# Ключ: (символ токена, биржа покупки, биржа продажи) -> unix-время последней отправки.
# Живёт в памяти процесса; при перезапуске бота сбрасывается, и это ожидаемо.
_last_sent: dict[tuple[str, str, str], float] = {}


def _select_tokens(settings) -> list:
    if not settings.token_symbols:
        return DEFAULT_TOKENS
    wanted = set(settings.token_symbols)
    tokens = [t for t in DEFAULT_TOKENS if t.symbol in wanted]
    missing = wanted - {t.symbol for t in tokens}
    if missing:
        log.warning("Неизвестные символы токенов в TOKENS, проигнорированы: %s", ", ".join(sorted(missing)))
    return tokens or DEFAULT_TOKENS


async def scan_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings = context.bot_data["settings"]
    subscribers = context.bot_data["subscribers"]
    tokens = _select_tokens(settings)
    quote_amount_units = int(settings.trade_amount_usd * (10**QUOTE_TOKEN.decimals))

    found = 0
    async with httpx.AsyncClient() as http_client:
        jupiter = JupiterClient(http_client, slippage_bps=settings.slippage_bps)
        for token in tokens:
            try:
                opportunities = await scan_token(
                    jupiter,
                    token,
                    QUOTE_TOKEN.mint,
                    QUOTE_TOKEN.decimals,
                    quote_amount_units,
                    settings.dexes,
                    settings.min_profit_pct,
                )
            except Exception:
                log.exception("Не удалось проверить токен %s", token.symbol)
                continue

            now = dt.datetime.now(dt.timezone.utc).timestamp()
            for op in opportunities:
                key = (op.token_symbol, op.buy_dex, op.sell_dex)
                last = _last_sent.get(key, 0)
                if now - last < settings.cooldown_seconds:
                    continue
                _last_sent[key] = now
                found += 1

                message = format_signal(op)
                for chat_id in subscribers.all():
                    try:
                        await context.bot.send_message(chat_id, message, parse_mode=ParseMode.HTML)
                    except Exception:
                        log.exception("Не удалось отправить сигнал в чат %s", chat_id)

    context.bot_data["scan_state"] = {
        "token_count": len(tokens),
        "last_scan": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "last_found": found,
    }
