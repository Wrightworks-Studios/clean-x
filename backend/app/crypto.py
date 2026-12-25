"""Symmetric encryption helpers using Fernet with persistent key derivation."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CryptoManager:
    """Encrypts sensitive per-user secrets (X cookies, API keys) at rest."""

    def __init__(self, secret_key: str, key_file: Path) -> None:
        raw_secret = secret_key.strip()
        if not raw_secret:
            raw_secret = self._load_or_create_key_file(key_file)
        primary_key = self._derive_fernet_key(raw_secret, namespace="clean-x")
        legacy_key = self._derive_fernet_key(raw_secret, namespace="x-curator")
        self._fernet = MultiFernet([Fernet(primary_key), Fernet(legacy_key)])

    @staticmethod
    def _load_or_create_key_file(key_file: Path) -> str:
        key_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            fd = os.open(str(key_file), flags, 0o600)
        except FileExistsError:
            existing = key_file.read_text(encoding="utf-8").strip()
            if existing:
                return existing
            fd = os.open(str(key_file), os.O_WRONLY | os.O_TRUNC, 0o600)

        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(generated + "\n")
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return generated

    @staticmethod
    def _derive_fernet_key(secret: str, *, namespace: str = "clean-x") -> bytes:
        # Derive a deterministic 32-byte key from any user-supplied passphrase or generated secret.
        digest = hashlib.sha256(f"{namespace}:fernet:v1:{secret}".encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)

    def encrypt_str(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt_str(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Failed to decrypt stored secret (key mismatch or corrupted data)") from exc

    def encrypt_json(self, payload: dict[str, Any]) -> str:
        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        return self.encrypt_str(serialized)

    def decrypt_json(self, ciphertext: str) -> dict[str, Any]:
        raw = self.decrypt_str(ciphertext)
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Decrypted payload is not a JSON object")
        return data
