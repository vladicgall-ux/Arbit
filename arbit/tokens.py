"""Список токенов Solana, которые бот умеет отслеживать, и их mint-адреса.

Цены считаются в паре к базовой валюте сделки (по умолчанию SOL, можно
переключить на USDC через QUOTE_TOKEN_SYMBOL в .env). Значения decimals
соответствуют реальным параметрам токенов в сети Solana на момент
написания — при добавлении новых токенов их стоит перепроверить
(например, через Solana Explorer).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class TokenConfig:
    symbol: str
    mint: str
    decimals: int


SOL_TOKEN = TokenConfig(
    symbol="SOL",
    mint="So11111111111111111111111111111111111111112",
    decimals=9,
)

USDC_TOKEN = TokenConfig(
    symbol="USDC",
    mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    decimals=6,
)

# Валюты, которые можно выбрать в качестве базовой для сделок (QUOTE_TOKEN_SYMBOL в .env)
QUOTE_TOKENS: dict[str, TokenConfig] = {
    "SOL": SOL_TOKEN,
    "USDC": USDC_TOKEN,
}

DEFAULT_TOKENS: list[TokenConfig] = [
    SOL_TOKEN,
    USDC_TOKEN,
    TokenConfig("JUP", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", 6),
    TokenConfig("BONK", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", 5),
    TokenConfig("RAY", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R", 6),
    TokenConfig("ORCA", "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE", 6),
    TokenConfig("WIF", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm", 6),
    TokenConfig("JTO", "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL", 9),
]
