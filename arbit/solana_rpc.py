"""Минимальный асинхронный клиент Solana JSON-RPC поверх httpx.

Не тянет тяжёлые SDK для самого RPC — используется только базовый набор
методов, нужных боту: балансы, данные о минте токена, отправка и
подтверждение транзакций.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx


class SolanaRpcError(Exception):
    pass


class SolanaRpcClient:
    def __init__(self, client: httpx.AsyncClient, rpc_url: str, timeout: float = 20.0) -> None:
        self._client = client
        self._rpc_url = rpc_url
        self._timeout = timeout
        self._id = 0

    async def _call(self, method: str, params: list[Any]) -> Any:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        resp = await self._client.post(self._rpc_url, json=payload, timeout=self._timeout)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            raise SolanaRpcError(f"{method} failed: {data['error']}")
        return data["result"]

    async def get_latest_blockhash(self) -> str:
        result = await self._call("getLatestBlockhash", [{"commitment": "confirmed"}])
        return result["value"]["blockhash"]

    async def get_sol_balance_lamports(self, pubkey: str) -> int:
        result = await self._call("getBalance", [pubkey, {"commitment": "confirmed"}])
        return result["value"]

    async def get_account_info_parsed(self, pubkey: str) -> dict | None:
        result = await self._call("getAccountInfo", [pubkey, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        return result["value"]

    async def get_token_supply(self, mint: str) -> dict:
        result = await self._call("getTokenSupply", [mint, {"commitment": "confirmed"}])
        return result["value"]

    async def get_token_largest_accounts(self, mint: str) -> list[dict]:
        result = await self._call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
        return result["value"]

    async def get_token_accounts_by_owner(self, owner: str, mint: str) -> list[dict]:
        result = await self._call(
            "getTokenAccountsByOwner",
            [owner, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
        )
        return result["value"]

    async def get_token_balance_units(self, owner: str, mint: str) -> int:
        """Суммарный баланс SPL-токена владельца в минимальных единицах (across all token accounts)."""
        accounts = await self.get_token_accounts_by_owner(owner, mint)
        total = 0
        for acc in accounts:
            amount = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]
            total += int(amount)
        return total

    async def send_raw_transaction(self, signed_tx_base64: str) -> str:
        result = await self._call(
            "sendTransaction",
            [signed_tx_base64, {"encoding": "base64", "skipPreflight": False, "maxRetries": 3}],
        )
        return result

    async def simulate_transaction(self, signed_tx_base64: str) -> dict:
        result = await self._call(
            "simulateTransaction",
            [signed_tx_base64, {"encoding": "base64", "commitment": "confirmed"}],
        )
        return result

    async def get_signature_status(self, signature: str) -> dict | None:
        result = await self._call("getSignatureStatuses", [[signature], {"searchTransactionHistory": True}])
        values = result["value"]
        return values[0] if values else None

    async def confirm_transaction(self, signature: str, timeout_seconds: float = 60.0, poll_interval: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            status = await self.get_signature_status(signature)
            if status is not None:
                if status.get("err") is not None:
                    raise SolanaRpcError(f"Транзакция {signature} завершилась с ошибкой: {status['err']}")
                if status.get("confirmationStatus") in ("confirmed", "finalized"):
                    return True
            await asyncio.sleep(poll_interval)
        return False
