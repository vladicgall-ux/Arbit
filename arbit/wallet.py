"""Хранилище кошельков: по одному Solana-кошельку на chat_id.

Приватный ключ никогда не хранится в открытом виде — только зашифрованным
симметричным ключом Fernet (WALLET_ENCRYPTION_KEY из .env). Компрометация
файла с хранилищем сама по себе средств не раскрывает, но компрометация
файла + ключа шифрования — раскрывает, поэтому WALLET_ENCRYPTION_KEY нужно
защищать так же, как сами приватные ключи (не коммитить, хранить отдельно
от бэкапов data/wallets.json).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import base58
from cryptography.fernet import Fernet, InvalidToken
from solders.keypair import Keypair

log = logging.getLogger(__name__)


class WalletError(Exception):
    pass


class WalletStore:
    def __init__(self, path: str, encryption_key: str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._fernet = Fernet(encryption_key.encode())
        except (ValueError, TypeError) as exc:
            raise WalletError(
                "WALLET_ENCRYPTION_KEY некорректен. Сгенерируйте новый ключ командой:\n"
                'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
            ) from exc
        self._data: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                self._data = json.loads(self._path.read_text())
            except (json.JSONDecodeError, ValueError):
                log.warning("Не удалось прочитать %s, начинаю с пустого хранилища кошельков", self._path)

    def _save(self) -> None:
        self._path.write_text(json.dumps(self._data))

    def has_wallet(self, chat_id: int) -> bool:
        return str(chat_id) in self._data

    def _store_keypair(self, chat_id: int, keypair: Keypair) -> None:
        token = self._fernet.encrypt(bytes(keypair)).decode()
        self._data[str(chat_id)] = token
        self._save()

    def create_wallet(self, chat_id: int) -> tuple[str, str]:
        """Создаёт новый кошелёк. Возвращает (публичный адрес, приватный ключ base58 — показать один раз)."""
        keypair = Keypair()
        self._store_keypair(chat_id, keypair)
        return str(keypair.pubkey()), base58.b58encode(bytes(keypair)).decode()

    def import_wallet(self, chat_id: int, secret_input: str) -> str:
        """Импортирует кошелёк из приватного ключа: base58-строка или JSON-массив байт."""
        secret_input = secret_input.strip()
        try:
            if secret_input.startswith("["):
                raw = bytes(json.loads(secret_input))
            else:
                raw = base58.b58decode(secret_input)
            keypair = Keypair.from_bytes(raw)
        except Exception as exc:
            raise WalletError(
                "Не удалось разобрать приватный ключ. Поддерживается base58-строка или JSON-массив байт."
            ) from exc
        self._store_keypair(chat_id, keypair)
        return str(keypair.pubkey())

    def _decrypt(self, token: str) -> Keypair:
        try:
            raw = self._fernet.decrypt(token.encode())
        except InvalidToken as exc:
            raise WalletError("Не удалось расшифровать кошелёк — проверьте WALLET_ENCRYPTION_KEY.") from exc
        return Keypair.from_bytes(raw)

    def get_pubkey(self, chat_id: int) -> str | None:
        token = self._data.get(str(chat_id))
        if not token:
            return None
        return str(self._decrypt(token).pubkey())

    def get_keypair(self, chat_id: int) -> Keypair:
        token = self._data.get(str(chat_id))
        if not token:
            raise WalletError("Кошелёк не подключён. Используйте /wallet.")
        return self._decrypt(token)

    def export_secret(self, chat_id: int) -> str:
        return base58.b58encode(bytes(self.get_keypair(chat_id))).decode()

    def remove_wallet(self, chat_id: int) -> bool:
        key = str(chat_id)
        if key not in self._data:
            return False
        del self._data[key]
        self._save()
        return True
