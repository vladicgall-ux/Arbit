from __future__ import annotations

import json
import logging
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from .models import ArbOpportunity

log = logging.getLogger(__name__)


class SubscriberStore:
    """Простое файловое хранилище chat_id подписчиков (JSON)."""

    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._ids: set[int] = set()
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                self._ids = set(json.loads(self._path.read_text()))
            except (json.JSONDecodeError, ValueError):
                log.warning("Не удалось прочитать %s, начинаю с пустого списка подписчиков", self._path)

    def _save(self) -> None:
        self._path.write_text(json.dumps(sorted(self._ids)))

    def add(self, chat_id: int) -> bool:
        if chat_id in self._ids:
            return False
        self._ids.add(chat_id)
        self._save()
        return True

    def remove(self, chat_id: int) -> bool:
        if chat_id not in self._ids:
            return False
        self._ids.discard(chat_id)
        self._save()
        return True

    def all(self) -> set[int]:
        return set(self._ids)


def format_signal(op: ArbOpportunity) -> str:
    return (
        f"🚨 <b>Арбитраж {op.token_symbol}/USDC</b>\n\n"
        f"Купить на <b>{op.buy_dex}</b>: {op.buy_price:.6f} USDC\n"
        f"Продать на <b>{op.sell_dex}</b>: {op.sell_price:.6f} USDC\n"
        f"Разница: <b>{op.profit_pct:.2f}%</b>\n\n"
        "⚠️ Расчёт без учёта комиссий сети и реального проскальзывания при исполнении. "
        "Не является финансовым советом."
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store: SubscriberStore = context.bot_data["subscribers"]
    added = store.add(update.effective_chat.id)
    if added:
        await update.message.reply_text(
            "Подписка оформлена. Буду присылать сигналы, когда разница в цене токена "
            "между DEX на Solana превысит порог.\n\n/status — текущие настройки\n/stop — отписаться"
        )
    else:
        await update.message.reply_text("Вы уже подписаны. /status — текущие настройки.")


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    store: SubscriberStore = context.bot_data["subscribers"]
    removed = store.remove(update.effective_chat.id)
    await update.message.reply_text("Подписка отменена." if removed else "Вы не были подписаны.")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings = context.bot_data["settings"]
    scan_state = context.bot_data["scan_state"]
    subscribers: SubscriberStore = context.bot_data["subscribers"]
    text = (
        f"Порог сигнала: {settings.min_profit_pct}%\n"
        f"Интервал проверки: {settings.poll_interval_seconds} сек\n"
        f"DEX: {', '.join(settings.dexes)}\n"
        f"Условный объём сделки: ${settings.trade_amount_usd}\n"
        f"Токенов отслеживается: {scan_state.get('token_count', '—')}\n"
        f"Последняя проверка: {scan_state.get('last_scan', 'ещё не было')}\n"
        f"Сигналов за последний проход: {scan_state.get('last_found', 0)}\n"
        f"Подписчиков: {len(subscribers.all())}"
    )
    await update.message.reply_text(text)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "/start — подписаться на сигналы\n"
        "/stop — отписаться\n"
        "/status — текущие настройки и статус сканера\n"
        "/help — эта справка"
    )


def build_application(settings) -> Application:
    application = Application.builder().token(settings.telegram_token).build()
    application.bot_data["subscribers"] = SubscriberStore(settings.subscribers_file)
    application.bot_data["settings"] = settings
    application.bot_data["scan_state"] = {}

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("stop", cmd_stop))
    application.add_handler(CommandHandler("status", cmd_status))
    application.add_handler(CommandHandler("help", cmd_help))

    return application
