"""Печатает список меток DEX, которые знает Jupiter Aggregator API.

Используется, чтобы подобрать точные значения для настройки JUP_DEXES —
Jupiter группирует биржи по меткам вида "Orca", "Raydium", "Meteora DLMM"
и т.п., и они периодически меняются, поэтому лучше сверяться напрямую
с API, а не полагаться на захардкоженный список.

Запуск: python -m tools.list_dexes
"""

import asyncio

import httpx

from arbit.jupiter_client import LABELS_URL


async def main() -> None:
    async with httpx.AsyncClient() as client:
        resp = await client.get(LABELS_URL, timeout=10.0)
        resp.raise_for_status()
        labels = sorted(set(resp.json().values()))

    print("Доступные метки DEX в Jupiter API (используйте их в JUP_DEXES):")
    for label in labels:
        print(f"  - {label}")


if __name__ == "__main__":
    asyncio.run(main())
