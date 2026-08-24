from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

from .tokens import QUOTE_TOKENS, TokenConfig

load_dotenv()


def _get_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    telegram_token: str
    admin_chat_id: str | None
    min_profit_pct: float
    poll_interval_seconds: int
    quote_token: TokenConfig
    trade_amount_quote: float
    slippage_bps: int
    dexes: list[str]
    token_symbols: list[str] | None
    cooldown_seconds: int
    subscribers_file: str

    # Торговля реальными деньгами
    wallet_encryption_key: str | None
    solana_rpc_url: str
    owner_chat_id: int | None
    order_size_pct: float
    max_slippage_bps: int
    min_net_profit_pct: float
    max_price_impact_pct: float
    max_top_holder_pct: float
    autotrade_default: bool
    dry_run: bool
    wallets_file: str
    positions_file: str

    @property
    def trading_configured(self) -> bool:
        return bool(self.wallet_encryption_key) and self.owner_chat_id is not None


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

    owner_chat_id_raw = os.getenv("OWNER_CHAT_ID")
    owner_chat_id = int(owner_chat_id_raw) if owner_chat_id_raw else None

    quote_symbol = os.getenv("QUOTE_TOKEN_SYMBOL", "SOL").strip().upper()
    if quote_symbol not in QUOTE_TOKENS:
        raise RuntimeError(
            f"QUOTE_TOKEN_SYMBOL={quote_symbol} не поддерживается. Доступно: {', '.join(QUOTE_TOKENS)}"
        )
    quote_token = QUOTE_TOKENS[quote_symbol]
    # Разумный размер ордера "по умолчанию" сильно различается для SOL и USDC —
    # берём подходящий дефолт под выбранную валюту, если пользователь не задал свой.
    default_trade_amount = "2" if quote_symbol == "SOL" else "500"

    return Settings(
        telegram_token=token,
        admin_chat_id=os.getenv("TELEGRAM_ADMIN_CHAT_ID"),
        min_profit_pct=float(os.getenv("MIN_PROFIT_PERCENT", "10")),
        poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "30")),
        quote_token=quote_token,
        trade_amount_quote=float(os.getenv("TRADE_AMOUNT_QUOTE", default_trade_amount)),
        slippage_bps=int(os.getenv("SLIPPAGE_BPS", "50")),
        dexes=dexes,
        token_symbols=token_symbols,
        cooldown_seconds=int(os.getenv("SIGNAL_COOLDOWN_SECONDS", "900")),
        subscribers_file=os.getenv("SUBSCRIBERS_FILE", "data/subscribers.json"),
        wallet_encryption_key=os.getenv("WALLET_ENCRYPTION_KEY"),
        solana_rpc_url=os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"),
        owner_chat_id=owner_chat_id,
        order_size_pct=float(os.getenv("ORDER_SIZE_PCT", "10")),
        max_slippage_bps=int(os.getenv("MAX_SLIPPAGE_BPS", "100")),
        min_net_profit_pct=float(os.getenv("MIN_NET_PROFIT_PERCENT", os.getenv("MIN_PROFIT_PERCENT", "10"))),
        max_price_impact_pct=float(os.getenv("MAX_PRICE_IMPACT_PERCENT", "3")),
        max_top_holder_pct=float(os.getenv("MAX_TOP_HOLDER_PERCENT", "30")),
        autotrade_default=_get_bool("AUTOTRADE_DEFAULT", False),
        dry_run=_get_bool("DRY_RUN", True),
        wallets_file=os.getenv("WALLETS_FILE", "data/wallets.json"),
        positions_file=os.getenv("POSITIONS_FILE", "data/positions.json"),
    )
