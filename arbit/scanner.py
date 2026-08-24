from __future__ import annotations

import datetime as dt
import logging
import time
import uuid

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from .arbitrage import scan_token
from .executor import execute_opportunity, try_close_position
from .jupiter_client import JupiterClient
from .models import ArbOpportunity
from .rugcheck import run_rug_check
from .solana_rpc import SolanaRpcClient
from .telegram_bot import format_signal
from .tokens import DEFAULT_TOKENS, TokenConfig

log = logging.getLogger(__name__)

# Ключ: (символ токена, биржа покупки, биржа продажи) -> unix-время последней отправки.
# Живёт в памяти процесса; при перезапуске бота сбрасывается, и это ожидаемо.
_last_sent: dict[tuple[str, str, str], float] = {}


def _select_tokens(settings) -> list[TokenConfig]:
    candidates = [t for t in DEFAULT_TOKENS if t.mint != settings.quote_token.mint]
    if not settings.token_symbols:
        return candidates
    wanted = set(settings.token_symbols)
    tokens = [t for t in candidates if t.symbol in wanted]
    missing = wanted - {t.symbol for t in tokens}
    if missing:
        log.warning("Неизвестные символы токенов в TOKENS, проигнорированы: %s", ", ".join(sorted(missing)))
    return tokens or candidates


def _format_execution_result(token: TokenConfig, result: dict, quote_symbol: str) -> str:
    status = result.get("status")
    if status == "dry_run":
        return (
            f"🧪 [DRY RUN] {token.symbol}: купили бы на {result['would_buy_on']}, "
            f"продали бы на {result['would_sell_on']}, объём ~{result['order_size_quote']:.4f} {quote_symbol}, "
            f"ожидаемый профит {result['estimated_profit_pct']:.2f}%. Реальная сделка не совершалась."
        )
    if status == "bought_and_sold":
        return (
            f"✅ {token.symbol}: сделка закрыта в плюс.\n"
            f"Профит: {result['net_profit_pct']:.2f}% (~{result['net_profit_quote']:.4f} {quote_symbol})\n"
            f"buy tx: <code>{result['buy_signature']}</code>\n"
            f"sell tx: <code>{result['sell_signature']}</code>"
        )
    if status == "bought_only":
        reason = result.get("reason")
        if reason == "sell_not_profitable_yet":
            return (
                f"🟡 {token.symbol}: куплено, но продажа отложена — на момент проверки сделка "
                f"была бы в минус ({result.get('would_be_profit_pct', 0):.2f}%). Позиция сохранена, "
                f"бот попробует продать позже, когда появится профит.\n"
                f"buy tx: <code>{result['buy_signature']}</code>"
            )
        return (
            f"🟡 {token.symbol}: куплено, но не удалось сразу продать ({reason}). "
            f"Позиция сохранена, см. /positions.\nbuy tx: <code>{result['buy_signature']}</code>"
        )
    if status == "skipped":
        reason = result.get("reason")
        if reason == "rug_check":
            details = "; ".join(result.get("details", []))
            return f"⏭ {token.symbol}: сделка пропущена, не прошёл rug-check: {details}"
        return f"⏭ {token.symbol}: сделка пропущена ({reason})."
    return f"{token.symbol}: {result}"


def _format_close_result(token: TokenConfig, result: dict, quote_symbol: str) -> str:
    if result["status"] == "dry_run_close":
        return (
            f"🧪 [DRY RUN] Закрыли бы позицию по {token.symbol} на {result['sell_dex']}, "
            f"профит {result['net_profit_pct']:.2f}%"
        )
    return (
        f"✅ Позиция по {token.symbol} закрыта на {result['sell_dex']}: "
        f"профит {result['net_profit_pct']:.2f}% (~{result['net_profit_quote']:.4f} {quote_symbol})\n"
        f"tx: <code>{result['sell_signature']}</code>"
    )


async def _handle_owner_signal(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    token: TokenConfig,
    op: ArbOpportunity,
    message: str,
    http_client: httpx.AsyncClient,
    rpc: SolanaRpcClient,
    jupiter: JupiterClient,
) -> None:
    settings = context.bot_data["settings"]
    wallet_store = context.bot_data["wallet_store"]
    position_store = context.bot_data["position_store"]
    quote_token = settings.quote_token

    owner_pubkey = wallet_store.get_pubkey(chat_id)
    quote_balance_units = await rpc.get_token_balance_units(owner_pubkey, quote_token.mint)
    if quote_token.symbol == "SOL":
        # SOL держится и как обычный баланс кошелька (лампорты), а не только как SPL-токен —
        # используем именно его, комиссии за газ учитывать отдельно не нужно, они малы.
        quote_balance_units = await rpc.get_sol_balance_lamports(owner_pubkey)
    quote_balance = quote_balance_units / 10**quote_token.decimals
    order_size = quote_balance * settings.order_size_pct / 100

    if order_size <= 0:
        await context.bot.send_message(
            chat_id,
            message + f"\n\n⚠️ Недостаточно {quote_token.symbol} на кошельке для сделки.",
            parse_mode=ParseMode.HTML,
        )
        return

    autotrade = context.bot_data.get("autotrade_enabled", settings.autotrade_default)

    if not autotrade:
        signal_id = uuid.uuid4().hex[:10]
        context.bot_data.setdefault("pending_signals", {})[signal_id] = {
            "token": token,
            "opportunity": op,
            "order_size_quote": order_size,
            "expires_at": time.time() + 300,
        }
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("✅ Купить", callback_data=f"trade:buy:{signal_id}"),
                    InlineKeyboardButton("✖️ Пропустить", callback_data=f"trade:skip:{signal_id}"),
                ]
            ]
        )
        await context.bot.send_message(
            chat_id,
            message
            + f"\n\nОбъём сделки: ~{order_size:.4f} {quote_token.symbol} ({settings.order_size_pct:.0f}% от баланса)."
            "\nСигнал действителен 5 минут.",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return

    try:
        result = await execute_opportunity(
            rpc=rpc,
            jupiter=jupiter,
            wallet_store=wallet_store,
            position_store=position_store,
            chat_id=chat_id,
            token=token,
            quote_token=quote_token,
            opportunity=op,
            order_size_quote=order_size,
            min_net_profit_pct=settings.min_net_profit_pct,
            max_price_impact_pct=settings.max_price_impact_pct,
            dry_run=settings.dry_run,
        )
    except Exception:
        log.exception("Ошибка исполнения сделки по %s", token.symbol)
        await context.bot.send_message(chat_id, f"❌ Ошибка исполнения сделки по {token.symbol}, см. логи бота.")
        return

    await context.bot.send_message(
        chat_id, _format_execution_result(token, result, quote_token.symbol), parse_mode=ParseMode.HTML
    )


async def scan_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings = context.bot_data["settings"]
    subscribers = context.bot_data["subscribers"]
    wallet_store = context.bot_data.get("wallet_store")
    position_store = context.bot_data.get("position_store")
    quote_token = settings.quote_token
    tokens = _select_tokens(settings)
    quote_amount_units = int(settings.trade_amount_quote * (10**quote_token.decimals))

    trading_enabled = (
        settings.trading_configured
        and wallet_store is not None
        and wallet_store.has_wallet(settings.owner_chat_id)
    )

    found = 0
    async with httpx.AsyncClient() as http_client:
        jupiter = JupiterClient(http_client, slippage_bps=settings.max_slippage_bps)
        rpc = SolanaRpcClient(http_client, settings.solana_rpc_url) if trading_enabled else None

        if trading_enabled:
            for token in tokens:
                try:
                    close_result = await try_close_position(
                        rpc=rpc,
                        jupiter=jupiter,
                        wallet_store=wallet_store,
                        position_store=position_store,
                        chat_id=settings.owner_chat_id,
                        token=token,
                        quote_token=quote_token,
                        dexes=settings.dexes,
                        min_net_profit_pct=settings.min_net_profit_pct,
                        max_price_impact_pct=settings.max_price_impact_pct,
                        dry_run=settings.dry_run,
                    )
                except Exception:
                    log.exception("Не удалось проверить закрытие позиции по %s", token.symbol)
                    continue
                if close_result:
                    await context.bot.send_message(
                        settings.owner_chat_id,
                        _format_close_result(token, close_result, quote_token.symbol),
                        parse_mode=ParseMode.HTML,
                    )

        for token in tokens:
            try:
                opportunities = await scan_token(
                    jupiter,
                    token,
                    quote_token.mint,
                    quote_token.decimals,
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

                if trading_enabled:
                    rug_amount = int(settings.trade_amount_quote * 10**quote_token.decimals)
                    rug_result = await run_rug_check(
                        rpc,
                        jupiter,
                        token.mint,
                        quote_token.mint,
                        rug_amount,
                        max_top_holder_pct=settings.max_top_holder_pct,
                        max_price_impact_pct=settings.max_price_impact_pct,
                    )
                    if not rug_result.passed:
                        log.info("Сигнал по %s пропущен: rug-check не пройден: %s", token.symbol, rug_result.reasons)
                        continue

                message = format_signal(op, quote_token.symbol)
                for chat_id in subscribers.all():
                    is_owner = trading_enabled and chat_id == settings.owner_chat_id
                    if not is_owner:
                        try:
                            await context.bot.send_message(chat_id, message, parse_mode=ParseMode.HTML)
                        except Exception:
                            log.exception("Не удалось отправить сигнал в чат %s", chat_id)
                        continue

                    await _handle_owner_signal(context, chat_id, token, op, message, http_client, rpc, jupiter)

    context.bot_data["scan_state"] = {
        "token_count": len(tokens),
        "last_scan": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "last_found": found,
        "trading_enabled": trading_enabled,
    }
