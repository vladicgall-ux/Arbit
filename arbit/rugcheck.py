"""Эвристические проверки токена на rug pull напрямую через Solana RPC.

Это не гарантия безопасности токена, а набор базовых, проверяемых
ончейн-сигналов:

- mint authority не отозван -> эмитент может допечатать токены и обвалить цену;
- freeze authority не отозван -> эмитент может заморозить кошельки держателей;
- один держатель контролирует непропорционально много предложения
  (с поправкой на то, что это может быть адрес пула ликвидности, а не человек);
- на объём сделки нет ликвидного маршрута или проскальзывание слишком велико —
  верный признак, что рынок тонкий и реальный профит съест проскальзывание.

Ни одна из этих проверок не заменяет ручную проверку токена перед крупной
сделкой.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .jupiter_client import JupiterClient
from .solana_rpc import SolanaRpcClient, SolanaRpcError


@dataclass
class RugCheckResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)


async def run_rug_check(
    rpc: SolanaRpcClient,
    jupiter: JupiterClient,
    token_mint: str,
    quote_mint: str,
    check_amount_units: int,
    max_top_holder_pct: float = 30.0,
    max_price_impact_pct: float = 3.0,
    require_mint_authority_revoked: bool = True,
    require_freeze_authority_revoked: bool = True,
) -> RugCheckResult:
    reasons: list[str] = []

    try:
        account_info = await rpc.get_account_info_parsed(token_mint)
    except SolanaRpcError as exc:
        return RugCheckResult(False, [f"Не удалось получить данные mint-аккаунта: {exc}"])

    if account_info is None:
        return RugCheckResult(False, ["Mint-аккаунт токена не найден в сети"])

    parsed = account_info.get("data", {}).get("parsed", {}).get("info", {})
    mint_authority = parsed.get("mintAuthority")
    freeze_authority = parsed.get("freezeAuthority")

    if require_mint_authority_revoked and mint_authority is not None:
        reasons.append("Mint authority не отозван — эмитент может допечатать токены")

    if require_freeze_authority_revoked and freeze_authority is not None:
        reasons.append("Freeze authority не отозван — эмитент может заморозить кошельки держателей")

    try:
        supply_info = await rpc.get_token_supply(token_mint)
        largest = await rpc.get_token_largest_accounts(token_mint)
        total_supply = int(supply_info["amount"])
        if total_supply > 0 and largest:
            top_holder_pct = int(largest[0]["amount"]) / total_supply * 100
            if top_holder_pct > max_top_holder_pct:
                reasons.append(
                    f"Крупнейший держатель контролирует {top_holder_pct:.1f}% предложения "
                    f"(порог {max_top_holder_pct}%; это может быть и адрес пула ликвидности — "
                    "проверьте вручную перед крупной сделкой)"
                )
    except SolanaRpcError as exc:
        reasons.append(f"Не удалось проверить концентрацию держателей: {exc}")

    directions = {
        "покупку": (quote_mint, token_mint),
        "продажу": (token_mint, quote_mint),
    }
    for direction, (in_mint, out_mint) in directions.items():
        quote = await jupiter.get_quote(in_mint, out_mint, check_amount_units)
        if not quote:
            reasons.append(f"Нет маршрута ликвидности на {direction} — рынок слишком тонкий")
            continue
        impact_pct = abs(float(quote.get("priceImpactPct", 0))) * 100
        if impact_pct > max_price_impact_pct:
            reasons.append(
                f"Слишком высокое проскальзывание на {direction}: {impact_pct:.2f}% "
                f"(порог {max_price_impact_pct}%) — ликвидность мала, риск съесть весь профит"
            )

    return RugCheckResult(passed=len(reasons) == 0, reasons=reasons)
