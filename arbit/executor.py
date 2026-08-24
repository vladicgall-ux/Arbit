"""Исполнение арбитражных сделок: покупка на одной DEX, продажа на другой.

Ключевой принцип: между покупкой и продажей проходит время (это две
отдельные транзакции, не одна атомарная сделка), поэтому котировка из
сигнала считается устаревшей. Перед каждым действием бот берёт свежую
котировку и заново проверяет:

- rug-check токена (ещё раз, прямо перед сделкой);
- проскальзывание (price impact) на реальный размер ордера;
- итоговую прибыльность — если продажа на момент проверки была бы в
  минус, бот НЕ продаёт, а сохраняет позицию и пробует закрыть её на
  следующих циклах сканирования, когда снова появится профit.

Базовая валюта сделки (SOL или USDC) передаётся параметром quote_token —
никаких валют внутри модуля не захардкожено.

В DRY_RUN-режиме никакие транзакции не отправляются — функции возвращают
{"status": "dry_run", ...} с тем, что бот бы сделал.
"""

from __future__ import annotations

import base64
import logging
import time

from solders.transaction import VersionedTransaction

from .jupiter_client import JupiterClient
from .models import ArbOpportunity
from .positions import OpenPosition, PositionStore
from .rugcheck import run_rug_check
from .solana_rpc import SolanaRpcClient
from .tokens import TokenConfig
from .wallet import WalletStore

log = logging.getLogger(__name__)


class ExecutionError(Exception):
    pass


async def _sign_and_send(rpc: SolanaRpcClient, keypair, swap_tx_b64: str) -> str:
    raw = base64.b64decode(swap_tx_b64)
    unsigned_tx = VersionedTransaction.from_bytes(raw)
    signed_tx = VersionedTransaction(unsigned_tx.message, [keypair])
    signed_b64 = base64.b64encode(bytes(signed_tx)).decode()

    signature = await rpc.send_raw_transaction(signed_b64)
    confirmed = await rpc.confirm_transaction(signature)
    if not confirmed:
        raise ExecutionError(f"Транзакция {signature} не подтвердилась вовремя (может пройти и позже)")
    return signature


async def execute_opportunity(
    *,
    rpc: SolanaRpcClient,
    jupiter: JupiterClient,
    wallet_store: WalletStore,
    position_store: PositionStore,
    chat_id: int,
    token: TokenConfig,
    quote_token: TokenConfig,
    opportunity: ArbOpportunity,
    order_size_quote: float,
    min_net_profit_pct: float,
    max_price_impact_pct: float,
    dry_run: bool,
) -> dict:
    keypair = wallet_store.get_keypair(chat_id)
    owner_pubkey = str(keypair.pubkey())

    rug_amount = int(order_size_quote * 10**quote_token.decimals)
    rug_result = await run_rug_check(
        rpc, jupiter, token.mint, quote_token.mint, rug_amount,
        max_price_impact_pct=max_price_impact_pct,
    )
    if not rug_result.passed:
        return {"status": "skipped", "reason": "rug_check", "details": rug_result.reasons}

    quote_amount_units = int(order_size_quote * 10**quote_token.decimals)
    buy_quote = await jupiter.get_quote(quote_token.mint, token.mint, quote_amount_units, dexes=opportunity.buy_dex)
    if not buy_quote:
        return {"status": "skipped", "reason": "no_buy_route"}

    buy_impact = abs(float(buy_quote.get("priceImpactPct", 0))) * 100
    if buy_impact > max_price_impact_pct:
        return {"status": "skipped", "reason": "buy_price_impact_too_high", "impact_pct": buy_impact}

    if dry_run:
        return {
            "status": "dry_run",
            "would_buy_on": opportunity.buy_dex,
            "would_sell_on": opportunity.sell_dex,
            "order_size_quote": order_size_quote,
            "estimated_profit_pct": opportunity.profit_pct,
        }

    swap_tx = await jupiter.get_swap_transaction(buy_quote, owner_pubkey)
    if not swap_tx:
        return {"status": "skipped", "reason": "buy_tx_build_failed"}

    balance_before = await rpc.get_token_balance_units(owner_pubkey, token.mint)
    buy_signature = await _sign_and_send(rpc, keypair, swap_tx)
    balance_after = await rpc.get_token_balance_units(owner_pubkey, token.mint)
    token_received = balance_after - balance_before

    if token_received <= 0:
        raise ExecutionError(f"Покупка {buy_signature} подтвердилась, но токены на балансе не появились")

    actual_cost_quote = order_size_quote

    def _hold_position(reason: str, extra: dict) -> dict:
        position_store.add(
            token.symbol,
            OpenPosition(
                token_symbol=token.symbol,
                token_mint=token.mint,
                token_amount_units=token_received,
                cost_quote=actual_cost_quote,
                quote_symbol=quote_token.symbol,
                buy_dex=opportunity.buy_dex,
                opened_at=time.time(),
            ),
        )
        return {"status": "bought_only", "reason": reason, "buy_signature": buy_signature, **extra}

    sell_quote = await jupiter.get_quote(token.mint, quote_token.mint, token_received, dexes=opportunity.sell_dex)
    if not sell_quote:
        return _hold_position("no_sell_route", {})

    sell_impact = abs(float(sell_quote.get("priceImpactPct", 0))) * 100
    expected_quote_out = int(sell_quote["outAmount"]) / 10**quote_token.decimals
    net_profit_pct = (expected_quote_out - actual_cost_quote) / actual_cost_quote * 100

    if sell_impact > max_price_impact_pct or net_profit_pct < min_net_profit_pct:
        return _hold_position("sell_not_profitable_yet", {"would_be_profit_pct": net_profit_pct})

    sell_swap_tx = await jupiter.get_swap_transaction(sell_quote, owner_pubkey)
    if not sell_swap_tx:
        return _hold_position("sell_tx_build_failed", {})

    sell_signature = await _sign_and_send(rpc, keypair, sell_swap_tx)
    position_store.remove(token.symbol)

    return {
        "status": "bought_and_sold",
        "buy_signature": buy_signature,
        "sell_signature": sell_signature,
        "net_profit_pct": net_profit_pct,
        "net_profit_quote": expected_quote_out - actual_cost_quote,
    }


async def try_close_position(
    *,
    rpc: SolanaRpcClient,
    jupiter: JupiterClient,
    wallet_store: WalletStore,
    position_store: PositionStore,
    chat_id: int,
    token: TokenConfig,
    quote_token: TokenConfig,
    dexes: list[str],
    min_net_profit_pct: float,
    max_price_impact_pct: float,
    dry_run: bool,
) -> dict | None:
    position = position_store.get(token.symbol)
    if not position:
        return None

    keypair = wallet_store.get_keypair(chat_id)
    owner_pubkey = str(keypair.pubkey())

    best: tuple[str, float, dict] | None = None
    for dex in dexes:
        quote = await jupiter.get_quote(token.mint, quote_token.mint, position.token_amount_units, dexes=dex)
        if not quote:
            continue
        out_quote = int(quote["outAmount"]) / 10**quote_token.decimals
        if best is None or out_quote > best[1]:
            best = (dex, out_quote, quote)

    if best is None:
        return None

    sell_dex, expected_quote_out, sell_quote = best
    net_profit_pct = (expected_quote_out - position.cost_quote) / position.cost_quote * 100
    sell_impact = abs(float(sell_quote.get("priceImpactPct", 0))) * 100

    if sell_impact > max_price_impact_pct or net_profit_pct < min_net_profit_pct:
        return None

    if dry_run:
        return {"status": "dry_run_close", "sell_dex": sell_dex, "net_profit_pct": net_profit_pct}

    swap_tx = await jupiter.get_swap_transaction(sell_quote, owner_pubkey)
    if not swap_tx:
        return None

    sell_signature = await _sign_and_send(rpc, keypair, swap_tx)
    position_store.remove(token.symbol)

    return {
        "status": "position_closed",
        "sell_dex": sell_dex,
        "sell_signature": sell_signature,
        "net_profit_pct": net_profit_pct,
        "net_profit_quote": expected_quote_out - position.cost_quote,
    }
