"""Список токенов Solana, которые бот умеет отслеживать, и их mint-адреса.

Цены считаются в паре к USDC. Значения decimals соответствуют реальным
параметрам токенов в сети Solana на момент написания — при добавлении
новых токенов их стоит перепроверить (например, через Solana Explorer).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class TokenConfig:
    symbol: str
    mint: str
    decimals: int


QUOTE_TOKEN = TokenConfig(
    symbol="USDC",
    mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    decimals=6,
)

DEFAULT_TOKENS: list[TokenConfig] = [
    TokenConfig("SOL", "So11111111111111111111111111111111111111112", 9),
    TokenConfig("JUP", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", 6),
    TokenConfig("BONK", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", 5),
    TokenConfig("RAY", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R", 6),
    TokenConfig("ORCA", "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE", 6),
    TokenConfig("WIF", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm", 6),
    TokenConfig("JTO", "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL", 9),
]
