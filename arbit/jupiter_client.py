"""Тонкая обёртка над Jupiter Aggregator Quote API v6.

Jupiter сам агрегирует маршруты через десятки DEX на Solana, но параметр
``dexes`` позволяет ограничить поиск маршрута конкретной биржей (например
только Orca или только Raydium). Это и используется ботом, чтобы получить
котировку "как если бы сделка прошла именно через эту биржу" и сравнить
цены между биржами.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

QUOTE_URL = "https://quote-api.jup.ag/v6/quote"
SWAP_URL = "https://quote-api.jup.ag/v6/swap"
LABELS_URL = "https://quote-api.jup.ag/v6/program-id-to-label"


class JupiterClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        slippage_bps: int = 50,
        timeout: float = 10.0,
        max_retries: int = 3,
    ) -> None:
        self._client = client
        self._slippage_bps = slippage_bps
        self._timeout = timeout
        self._max_retries = max_retries

    async def get_quote(
        self,
        input_mint: str,
        output_mint: str,
        amount: int,
        dexes: str | None = None,
    ) -> dict | None:
        """Возвращает сырой ответ Jupiter или None, если маршрут не найден."""
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": self._slippage_bps,
            "swapMode": "ExactIn",
        }
        if dexes:
            params["dexes"] = dexes

        delay = 1.0
        for attempt in range(1, self._max_retries + 1):
            try:
                resp = await self._client.get(QUOTE_URL, params=params, timeout=self._timeout)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    log.warning("Jupiter quote request failed after %s attempts: %s", attempt, exc)
                    return None
                await asyncio.sleep(delay)
                delay *= 2
                continue

            if resp.status_code == 429 and attempt < self._max_retries:
                await asyncio.sleep(delay)
                delay *= 2
                continue

            if resp.status_code >= 400:
                # Обычно означает "нет маршрута для этой пары через выбранный DEX" —
                # это ожидаемая ситуация, а не ошибка бота.
                log.debug(
                    "Jupiter quote %s->%s via %s: HTTP %s",
                    input_mint,
                    output_mint,
                    dexes,
                    resp.status_code,
                )
                return None

            data = resp.json()
            if "outAmount" not in data:
                return None
            return data

        return None

    async def get_swap_transaction(self, quote_response: dict, user_public_key: str) -> str | None:
        """Строит транзакцию под конкретный quote. Возвращает base64 versioned-транзакции (неподписанную)."""
        body = {
            "quoteResponse": quote_response,
            "userPublicKey": user_public_key,
            "wrapAndUnwrapSol": True,
            "dynamicComputeUnitLimit": True,
            "prioritizationFeeLamports": "auto",
        }
        try:
            resp = await self._client.post(SWAP_URL, json=body, timeout=self._timeout)
        except httpx.TransportError as exc:
            log.warning("Jupiter swap build request failed: %s", exc)
            return None

        if resp.status_code >= 400:
            log.warning("Jupiter swap build failed: HTTP %s %s", resp.status_code, resp.text[:300])
            return None

        data = resp.json()
        return data.get("swapTransaction")

    async def list_dex_labels(self) -> dict:
        """Возвращает словарь {program_id: label} для всех известных Jupiter DEX."""
        resp = await self._client.get(LABELS_URL, timeout=self._timeout)
        resp.raise_for_status()
        return resp.json()
