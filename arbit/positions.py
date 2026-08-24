"""Хранилище открытых позиций: токен куплен, но ещё не продан в плюс.

Возникает, когда покупка на одной бирже уже исполнена, а на момент попытки
продажи на второй бирже сделка оказалась бы в минус — вместо того чтобы
фиксировать убыток, бот сохраняет позицию и пытается закрыть её на
следующих циклах сканирования, когда снова появится профит.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class OpenPosition:
    token_symbol: str
    token_mint: str
    token_amount_units: int  # сколько токена (в минимальных единицах) куплено и ещё не продано
    cost_quote: float  # сколько реально потрачено базовой валюты (SOL/USDC) на покупку
    quote_symbol: str  # символ базовой валюты на момент открытия позиции (SOL/USDC)
    buy_dex: str
    opened_at: float


class PositionStore:
    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._positions: dict[str, OpenPosition] = {}
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text())
                self._positions = {k: OpenPosition(**v) for k, v in raw.items()}
            except (json.JSONDecodeError, ValueError, TypeError):
                log.warning("Не удалось прочитать %s, начинаю с пустого списка позиций", self._path)

    def _save(self) -> None:
        self._path.write_text(json.dumps({k: asdict(v) for k, v in self._positions.items()}))

    def add(self, key: str, position: OpenPosition) -> None:
        self._positions[key] = position
        self._save()

    def get(self, key: str) -> OpenPosition | None:
        return self._positions.get(key)

    def remove(self, key: str) -> None:
        if key in self._positions:
            del self._positions[key]
            self._save()

    def all(self) -> dict[str, OpenPosition]:
        return dict(self._positions)
