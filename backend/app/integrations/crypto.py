import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.rag.errors import ChatError


class Vault:
    def __init__(self, settings: Settings) -> None:
        self.version = settings.integration_key_version
        self.keys = {
            int(version): Fernet(key.get_secret_value().encode())
            for version, key in settings.integration_previous_keys.items()
        }
        if settings.integration_encryption_key:
            self.keys[self.version] = Fernet(
                settings.integration_encryption_key.get_secret_value().encode()
            )

    def seal(self, value: dict[str, Any], purpose: str) -> str:
        key = self.keys.get(self.version)
        if key is None:
            raise ChatError("google_not_configured")
        packet = json.dumps({"purpose": purpose, "value": value}, separators=(",", ":")).encode()
        return f"{self.version}." + key.encrypt(packet).decode()

    def open(self, ciphertext: str, purpose: str) -> dict[str, Any]:
        try:
            version, packet = ciphertext.split(".", 1)
            data = json.loads(self.keys[int(version)].decrypt(packet.encode()))
            if data["purpose"] != purpose or not isinstance(data["value"], dict):
                raise ValueError("Wrong ciphertext binding")
            return dict(data["value"])
        except (InvalidToken, ValueError, KeyError, TypeError) as exc:
            raise ChatError("google_encrypted_data_unavailable") from exc
