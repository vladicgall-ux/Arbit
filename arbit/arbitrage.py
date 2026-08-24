"""Логика сравнения цен между биржами и поиска арбитражных сигналов."""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable

from .jupiter_client import JupiterClient
from .models import ArbOpportunity
from .tokens import TokenConfig

log = logging.getLogger(__name__)


async def _get_dex_prices(
    client: JupiterClient,
    token: TokenConfig,
    quote_mint: str,
    quote_decimals: int,
    quote_amount_units: int,
    dexes: Iterable[str],
) -> dict[str, tuple[float, float]]:
    """Для каждой биржи считает (цена_покупки, цена_продажи) токена в USDC.

    Цена покупки — сколько USDC нужно отдать за единицу токена, покупая на
    этой бирже (котировка USDC -> токен). Цена продажи — сколько USDC можно
    получить за единицу токена, продавая на этой бирже (котировка
    токен -> USDC). Обе котировки берутся с одинаковым условным объёмом
    сделки (TRADE_AMOUNT_USD), чтобы учитывать реальное проскальзывание.
    """
    results: dict[str, tuple[float, float]] = {}

    async def fetch(dex: str) -> None:
        buy_quote = await client.get_quote(quote_mint, token.mint, quote_amount_units, dexes=dex)
        if not buy_quote:
            return
        token_received = int(buy_quote["outAmount"])
        if token_received == 0:
            return
        buy_price = (quote_amount_units / (10**quote_decimals)) / (token_received / (10**token.decimals))

        sell_quote = await client.get_quote(token.mint, quote_mint, token_received, dexes=dex)
        if not sell_quote:
            return
        quote_received = int(sell_quote["outAmount"])
        sell_price = (quote_received / (10**quote_decimals)) / (token_received / (10**token.decimals))

        results[dex] = (buy_price, sell_price)

    await asyncio.gather(*(fetch(dex) for dex in dexes))
    return results


async def scan_token(
    client: JupiterClient,
    token: TokenConfig,
    quote_mint: str,
    quote_decimals: int,
    quote_amount_units: int,
    dexes: Iterable[str],
    min_profit_pct: float,
) -> list[ArbOpportunity]:
    prices = await _get_dex_prices(client, token, quote_mint, quote_decimals, quote_amount_units, dexes)
    dex_names = list(prices.keys())

    opportunities: list[ArbOpportunity] = []
    for buy_dex in dex_names:
        buy_price = prices[buy_dex][0]
        if buy_price <= 0:
            continue
        for sell_dex in dex_names:
            if buy_dex == sell_dex:
                continue
            sell_price = prices[sell_dex][1]
            profit_pct = (sell_price - buy_price) / buy_price * 100
            if profit_pct >= min_profit_pct:
                opportunities.append(
                    ArbOpportunity(
                        token_symbol=token.symbol,
                        buy_dex=buy_dex,
                        sell_dex=sell_dex,
                        buy_price=buy_price,
                        sell_price=sell_price,
                        profit_pct=profit_pct,
                    )
                )

    opportunities.sort(key=lambda o: o.profit_pct, reverse=True)
    return opportunities
