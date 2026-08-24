from dataclasses import dataclass


@dataclass(frozen=True)
class ArbOpportunity:
    token_symbol: str
    buy_dex: str
    sell_dex: str
    buy_price: float
    sell_price: float
    profit_pct: float
