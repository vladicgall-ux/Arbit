from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from .config import Settings
from .models import ArbOpportunity
from .positions import PositionStore
from .wallet import WalletError, WalletStore

log = logging.getLogger(__name__)

CONFIRM_WORD = "ПОДТВЕРЖДАЮ"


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
    text = (
        "Подписка оформлена. Буду присылать сигналы, когда разница в цене токена "
        "между DEX на Solana превысит порог.\n\n/status — текущие настройки\n/stop — отписаться"
        if added
        else "Вы уже подписаны. /status — текущие настройки."
    )
    text += f"\n\nВаш chat_id: <code>{update.effective_chat.id}</code>"
    settings: Settings = context.bot_data["settings"]
    if settings.owner_chat_id is None:
        text += (
            "\nЧтобы получить доступ к торговле (/wallet, /autotrade), впишите этот chat_id "
            "в OWNER_CHAT_ID в .env и перезапустите бота — торговые команды доступны только владельцу."
        )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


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
    if _is_owner(update, settings):
        autotrade = context.bot_data.get("autotrade_enabled", settings.autotrade_default)
        text += (
            f"\n\nТорговля: {'настроена' if scan_state.get('trading_enabled') else 'не активна (нет кошелька или настроек)'}\n"
            f"Режим: {'DRY RUN (без реальных денег)' if settings.dry_run else 'РЕАЛЬНЫЕ СДЕЛКИ'}\n"
            f"Автотрейд: {'включён' if autotrade else 'выключен (сигналы с подтверждением)'}\n"
            f"Размер ордера: {settings.order_size_pct:.0f}% от баланса USDC\n"
            f"Мин. чистый профит на исполнение: {settings.min_net_profit_pct}%"
        )
    await update.message.reply_text(text)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    text = (
        "/start — подписаться на сигналы\n"
        "/stop — отписаться\n"
        "/status — текущие настройки и статус сканера\n"
        "/help — эта справка"
    )
    if _is_owner(update, settings):
        text += (
            "\n\nТорговля (только для владельца):\n"
            "/wallet — подключить/посмотреть кошелёк\n"
            "/autotrade on|off — автоматическое исполнение сделок\n"
            "/positions — открытые позиции"
        )
    await update.message.reply_text(text)


def _is_owner(update: Update, settings: Settings) -> bool:
    return settings.owner_chat_id is not None and update.effective_chat.id == settings.owner_chat_id


def _wallet_store(context: ContextTypes.DEFAULT_TYPE) -> WalletStore | None:
    return context.bot_data.get("wallet_store")


async def cmd_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        await update.message.reply_text(
            "Управление кошельком доступно только владельцу бота "
            f"(ваш chat_id: {update.effective_chat.id} — впишите его в OWNER_CHAT_ID, если это вы)."
        )
        return

    store = _wallet_store(context)
    if store is None:
        await update.message.reply_text(
            "Торговля не настроена: задайте WALLET_ENCRYPTION_KEY в .env и перезапустите бота."
        )
        return

    if store.has_wallet(update.effective_chat.id):
        pubkey = store.get_pubkey(update.effective_chat.id)
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("💰 Баланс", callback_data="wallet:balance")],
                [InlineKeyboardButton("📤 Экспорт приватного ключа", callback_data="wallet:export")],
                [InlineKeyboardButton("🗑 Отключить кошелёк", callback_data="wallet:delete")],
            ]
        )
        await update.message.reply_text(f"Подключён кошелёк:\n<code>{pubkey}</code>", parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🆕 Создать новый кошелёк", callback_data="wallet:create")],
                [InlineKeyboardButton("🔑 Импортировать существующий", callback_data="wallet:import")],
            ]
        )
        await update.message.reply_text(
            "Кошелёк не подключён. Создать новый безопаснее — приватный ключ ни разу не покидал "
            "внешние сервисы. Импорт существующего кошелька означает, что вы присылаете его "
            "приватный ключ боту в чат — используйте только кошелёк, специально выделенный под торговлю.",
            reply_markup=keyboard,
        )


async def on_wallet_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        await query.answer("Недоступно.", show_alert=True)
        return

    store = _wallet_store(context)
    if store is None:
        await query.answer("Торговля не настроена.", show_alert=True)
        return

    action = query.data.split(":", 1)[1]
    chat_id = update.effective_chat.id

    if action == "create":
        if store.has_wallet(chat_id):
            await query.answer("Кошелёк уже подключён.", show_alert=True)
            return
        pubkey, secret = store.create_wallet(chat_id)
        await query.answer()
        await context.bot.send_message(
            chat_id,
            f"Кошелёк создан: <code>{pubkey}</code>\n\n"
            f"Приватный ключ (сохраните в надёжном месте, это единственный раз, когда бот его покажет):\n"
            f"<code>{secret}</code>\n\n"
            "Переведите на этот адрес SOL (на комиссии сети) и USDC (на торговый капитал), "
            "затем удалите это сообщение.",
            parse_mode=ParseMode.HTML,
        )
        return

    if action == "import":
        context.user_data["awaiting"] = "import_key"
        await query.answer()
        await context.bot.send_message(
            chat_id,
            "Пришлите приватный ключ существующего кошелька следующим сообщением "
            "(base58-строка или JSON-массив байт). Сообщение будет автоматически удалено "
            "сразу после обработки. Используйте только кошелёк, выделенный специально под торговлю ботом.",
        )
        return

    if action == "balance":
        rpc = context.bot_data.get("rpc_for_commands")
        await query.answer()
        if rpc is None:
            await context.bot.send_message(chat_id, "RPC недоступен, попробуйте позже.")
            return
        pubkey = store.get_pubkey(chat_id)
        from .solana_rpc import SolanaRpcError
        from .tokens import QUOTE_TOKEN

        try:
            sol_lamports = await rpc.get_sol_balance_lamports(pubkey)
            usdc_units = await rpc.get_token_balance_units(pubkey, QUOTE_TOKEN.mint)
        except SolanaRpcError as exc:
            await context.bot.send_message(chat_id, f"Не удалось получить баланс: {exc}")
            return
        await context.bot.send_message(
            chat_id,
            f"SOL: {sol_lamports / 1_000_000_000:.4f}\nUSDC: {usdc_units / 10**QUOTE_TOKEN.decimals:.2f}",
        )
        return

    if action == "export":
        context.user_data["awaiting"] = "export_confirm"
        await query.answer()
        await context.bot.send_message(
            chat_id,
            f"Это покажет приватный ключ в чате. Наберите {CONFIRM_WORD}, чтобы подтвердить, "
            "или проигнорируйте сообщение, чтобы отменить.",
        )
        return

    if action == "delete":
        context.user_data["awaiting"] = "delete_confirm"
        await query.answer()
        await context.bot.send_message(
            chat_id,
            f"Бот перестанет видеть приватный ключ этого кошелька (сам кошелёк и средства на нём "
            f"не пострадают). Наберите {CONFIRM_WORD}, чтобы подтвердить.",
        )
        return

    await query.answer()


async def cmd_autotrade(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        await update.message.reply_text("Доступно только владельцу бота.")
        return

    args = context.args
    current = context.bot_data.get("autotrade_enabled", settings.autotrade_default)
    if not args:
        mode = "включён" if current else "выключен"
        await update.message.reply_text(
            f"Автотрейд сейчас {mode}. Использование: /autotrade on или /autotrade off"
        )
        return

    value = args[0].lower()
    if value == "off":
        context.bot_data["autotrade_enabled"] = False
        await update.message.reply_text("Автотрейд выключен. Сигналы будут приходить с кнопками подтверждения.")
        return

    if value == "on":
        context.user_data["awaiting"] = "autotrade_confirm"
        dry_run_note = " Сейчас включён DRY_RUN — реальные сделки всё равно не будут отправляться." if settings.dry_run else " DRY_RUN выключен — сделки будут реальными, с реальными деньгами."
        await update.message.reply_text(
            "Бот начнёт покупать и продавать без вашего подтверждения на каждый сигнал "
            f"(ордер {settings.order_size_pct:.0f}% от баланса USDC)." + dry_run_note +
            f"\nНаберите {CONFIRM_WORD}, чтобы включить.",
        )
        return

    await update.message.reply_text("Использование: /autotrade on или /autotrade off")


async def cmd_positions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        await update.message.reply_text("Доступно только владельцу бота.")
        return

    position_store: PositionStore | None = context.bot_data.get("position_store")
    if position_store is None:
        await update.message.reply_text("Торговля не настроена.")
        return

    positions = position_store.all()
    if not positions:
        await update.message.reply_text("Открытых позиций нет.")
        return

    lines = ["Открытые позиции (куплено, ждём профита на продаже):"]
    for symbol, pos in positions.items():
        age_min = (time.time() - pos.opened_at) / 60
        lines.append(f"• {symbol}: куплено на {pos.cost_usdc:.2f} USDC на {pos.buy_dex}, {age_min:.0f} мин назад")
    await update.message.reply_text("\n".join(lines))


async def on_pending_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        return

    awaiting = context.user_data.get("awaiting")
    if not awaiting:
        return

    chat_id = update.effective_chat.id
    text = update.message.text or ""
    store = _wallet_store(context)

    if awaiting == "import_key":
        context.user_data.pop("awaiting", None)
        try:
            await context.bot.delete_message(chat_id, update.message.message_id)
        except Exception:
            log.warning("Не удалось удалить сообщение с приватным ключом — удалите его вручную")
        if store is None:
            await update.message.reply_text("Торговля не настроена.")
            return
        try:
            pubkey = store.import_wallet(chat_id, text)
        except WalletError as exc:
            await context.bot.send_message(chat_id, f"Ошибка: {exc}")
            return
        await context.bot.send_message(chat_id, f"Кошелёк подключён: <code>{pubkey}</code>", parse_mode=ParseMode.HTML)
        return

    if text.strip() != CONFIRM_WORD:
        return

    context.user_data.pop("awaiting", None)

    if awaiting == "export_confirm":
        if store is None or not store.has_wallet(chat_id):
            await update.message.reply_text("Кошелёк не подключён.")
            return
        secret = store.export_secret(chat_id)
        await context.bot.send_message(
            chat_id, f"Приватный ключ:\n<code>{secret}</code>\n\nУдалите это сообщение после сохранения.",
            parse_mode=ParseMode.HTML,
        )
        return

    if awaiting == "delete_confirm":
        if store is not None:
            store.remove_wallet(chat_id)
        await update.message.reply_text("Кошелёк отключён от бота.")
        return

    if awaiting == "autotrade_confirm":
        context.bot_data["autotrade_enabled"] = True
        await update.message.reply_text("Автотрейд включён.")
        return


async def on_trade_signal_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from .executor import execute_opportunity

    query = update.callback_query
    settings: Settings = context.bot_data["settings"]
    if not _is_owner(update, settings):
        await query.answer("Недоступно.", show_alert=True)
        return

    _, action, signal_id = query.data.split(":", 2)
    pending = context.bot_data.get("pending_signals", {})
    entry = pending.pop(signal_id, None)

    if entry is None or time.time() > entry["expires_at"]:
        await query.answer("Сигнал устарел.", show_alert=True)
        await query.edit_message_reply_markup(reply_markup=None)
        return

    await query.answer()
    await query.edit_message_reply_markup(reply_markup=None)

    if action == "skip":
        await context.bot.send_message(update.effective_chat.id, f"Пропущено: {entry['token'].symbol}")
        return

    rpc = context.bot_data.get("rpc_for_commands")
    jupiter = context.bot_data.get("jupiter_for_commands")
    wallet_store = context.bot_data.get("wallet_store")
    position_store = context.bot_data.get("position_store")
    if rpc is None or jupiter is None or wallet_store is None or position_store is None:
        await context.bot.send_message(update.effective_chat.id, "Торговля не настроена.")
        return

    try:
        result = await execute_opportunity(
            rpc=rpc,
            jupiter=jupiter,
            wallet_store=wallet_store,
            position_store=position_store,
            chat_id=update.effective_chat.id,
            token=entry["token"],
            opportunity=entry["opportunity"],
            order_size_usdc=entry["order_size_usdc"],
            min_net_profit_pct=settings.min_net_profit_pct,
            max_price_impact_pct=settings.max_price_impact_pct,
            dry_run=settings.dry_run,
        )
    except Exception:
        log.exception("Ошибка исполнения сделки по кнопке")
        await context.bot.send_message(update.effective_chat.id, "❌ Ошибка исполнения сделки, см. логи бота.")
        return

    from .scanner import _format_execution_result

    await context.bot.send_message(
        update.effective_chat.id, _format_execution_result(entry["token"], result), parse_mode=ParseMode.HTML
    )


async def _post_init(application: Application) -> None:
    settings: Settings = application.bot_data["settings"]
    if not settings.trading_configured:
        log.info("Торговля не настроена (нет WALLET_ENCRYPTION_KEY и/или OWNER_CHAT_ID) — бот работает в режиме сигналов")
        return

    import httpx

    from .jupiter_client import JupiterClient
    from .solana_rpc import SolanaRpcClient

    http_client = httpx.AsyncClient()
    application.bot_data["_command_http_client"] = http_client
    application.bot_data["rpc_for_commands"] = SolanaRpcClient(http_client, settings.solana_rpc_url)
    application.bot_data["jupiter_for_commands"] = JupiterClient(http_client, slippage_bps=settings.max_slippage_bps)
    application.bot_data["wallet_store"] = WalletStore(settings.wallets_file, settings.wallet_encryption_key)
    application.bot_data["position_store"] = PositionStore(settings.positions_file)
    application.bot_data["autotrade_enabled"] = settings.autotrade_default


async def _post_shutdown(application: Application) -> None:
    http_client = application.bot_data.get("_command_http_client")
    if http_client is not None:
        await http_client.aclose()


def build_application(settings) -> Application:
    application = (
        Application.builder()
        .token(settings.telegram_token)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    application.bot_data["subscribers"] = SubscriberStore(settings.subscribers_file)
    application.bot_data["settings"] = settings
    application.bot_data["scan_state"] = {}

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("stop", cmd_stop))
    application.add_handler(CommandHandler("status", cmd_status))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("wallet", cmd_wallet))
    application.add_handler(CommandHandler("autotrade", cmd_autotrade))
    application.add_handler(CommandHandler("positions", cmd_positions))

    application.add_handler(CallbackQueryHandler(on_wallet_callback, pattern=r"^wallet:"))
    application.add_handler(CallbackQueryHandler(on_trade_signal_callback, pattern=r"^trade:"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_pending_text))

    return application
