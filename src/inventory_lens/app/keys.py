"""The Analyst's API keys, one per provider, in one file encrypted with their password.

The file lives in the Analyst's app settings folder, next to the app's settings, never in a
Workspace. It holds no key, and no provider's name, in clear: only the parameters needed to
derive the encryption key from the password, and the encrypted keys.

- **Key derivation: Argon2id** (RFC 9106), from the `cryptography` library, with 64 MiB of
  memory, 3 passes and 4 lanes (RFC 9106's second recommended setting) and a random 16-byte
  salt. Argon2id is memory-hard, so guessing passwords on GPUs or dedicated hardware costs
  far more than with PBKDF2; it is what OWASP recommends first for passwords.
- **Encryption: AES-256-GCM**, an authenticated cipher, with a new random 12-byte nonce each
  time the file is written. The file's header (format, Argon2id parameters and salt) is the
  associated data, so it cannot be altered without decryption failing. A wrong password
  derives another key, and decryption fails on the authentication tag: nothing is read.

The password is asked once per app session and never written anywhere: only the key derived
from it is kept, in memory, until the app closes. Keys are decrypted only when needed, and
the page is only ever told whether each provider's key is set.
"""

from __future__ import annotations

import base64
import functools
import json
import os
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable
from typing import Any, Concatenate, ParamSpec, TypeVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

FILE_NAME = "keys.json"
FORMAT = "inventory-lens-keys"
VERSION = 1
CIPHER = "AES-256-GCM"
MINIMUM_PASSWORD_LENGTH = 8
# The most memory a key file may ask Argon2id for, so a damaged file cannot exhaust memory.
MAXIMUM_MEMORY_KIB = 4 * 1024 * 1024


@dataclass(frozen=True)
class KdfParameters:
    memory_kib: int = 64 * 1024
    iterations: int = 3
    lanes: int = 4


DEFAULT_KDF = KdfParameters()


class KeyStoreError(Exception):
    """The key file cannot be read or written as asked."""


class WrongPassword(KeyStoreError):
    """The password does not open the key file."""


class Locked(KeyStoreError):
    """The password has not been given in this app session."""


def _encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode(text: object) -> bytes:
    if not isinstance(text, str):
        raise KeyStoreError("The key file is damaged.")
    try:
        return base64.b64decode(text, validate=True)
    except ValueError as error:
        raise KeyStoreError("The key file is damaged.") from error


def _derive(password: str, salt: bytes, kdf: KdfParameters) -> bytes:
    return Argon2id(salt=salt, length=32, iterations=kdf.iterations, lanes=kdf.lanes,
                    memory_cost=kdf.memory_kib).derive(password.encode("utf-8"))


def _header(salt: bytes, kdf: KdfParameters) -> dict[str, Any]:
    return {"format": FORMAT, "version": VERSION, "cipher": CIPHER,
            "kdf": {"name": "argon2id", "memory_kib": kdf.memory_kib,
                    "iterations": kdf.iterations, "lanes": kdf.lanes, "salt": _encode(salt)}}


def _associated(header: dict[str, Any]) -> bytes:
    return json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")


_Parameters = ParamSpec("_Parameters")
_Result = TypeVar("_Result")


def _serialized(
    method: Callable[Concatenate[KeyStore, _Parameters], _Result],
) -> Callable[Concatenate[KeyStore, _Parameters], _Result]:
    """Run a KeyStore method under its lock: the page's calls run on several threads."""

    @functools.wraps(method)
    def locked(self: KeyStore, /, *arguments: _Parameters.args,
               **keywords: _Parameters.kwargs) -> _Result:
        with self._lock:
            return method(self, *arguments, **keywords)
    return locked


class KeyStore:
    """The key file at `path`, and, once unlocked in this app session, the key derived from
    the Analyst's password."""

    def __init__(self, path: Path, kdf: KdfParameters = DEFAULT_KDF) -> None:
        self.path = path
        self._new_kdf = kdf
        self._key: bytes | None = None
        self._salt = b""
        self._kdf = kdf
        self._lock = threading.RLock()

    def __repr__(self) -> str:
        return f"KeyStore({str(self.path)!r}, unlocked={self.unlocked})"

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    @property
    def unlocked(self) -> bool:
        return self._key is not None

    @_serialized
    def create(self, password: str) -> None:
        """Start a new, empty key file protected by `password`, and unlock it."""
        if self.exists:
            raise KeyStoreError("A key file already exists.")
        require_password(password)
        self._salt = secrets.token_bytes(16)
        self._kdf = self._new_kdf
        self._key = _derive(password, self._salt, self._kdf)
        self._write({})

    @_serialized
    def unlock(self, password: str) -> None:
        """Open the key file with `password` for the rest of this app session."""
        header, nonce, ciphertext = self._read()
        kdf_fields = header["kdf"]
        salt = _decode(kdf_fields.get("salt"))
        try:
            kdf = KdfParameters(int(kdf_fields["memory_kib"]), int(kdf_fields["iterations"]),
                                int(kdf_fields["lanes"]))
        except (KeyError, TypeError, ValueError) as error:
            raise KeyStoreError("The key file is damaged.") from error
        if not (8 <= kdf.memory_kib <= MAXIMUM_MEMORY_KIB and 1 <= kdf.iterations <= 64
                and 1 <= kdf.lanes <= 64 and len(salt) >= 16):
            raise KeyStoreError("The key file is damaged.")
        key = _derive(password, salt, kdf)
        self._decrypt(key, header, nonce, ciphertext)
        self._key, self._salt, self._kdf = key, salt, kdf

    def lock(self) -> None:
        """Forget the derived key: the password is asked again before any key is used."""
        self._key = None

    @_serialized
    def remove_file(self) -> None:
        """Delete the key file and every key in it, for an Analyst who forgot the password."""
        self.lock()
        self.path.unlink(missing_ok=True)

    @_serialized
    def status(self) -> dict[str, bool]:
        """Which providers have a key: the only thing about the keys the page is told."""
        return {provider: True for provider in self._keys()}

    @_serialized
    def get(self, provider: str) -> str | None:
        """The key for `provider`, for the app's calls to that vendor, or None if unset."""
        return self._keys().get(provider)

    @_serialized
    def set(self, provider: str, key: str) -> None:
        """Set or replace the key for `provider`."""
        key = key.strip()
        if not key:
            raise KeyStoreError("The key is empty.")
        keys = self._keys()
        keys[provider] = key
        self._write(keys)

    @_serialized
    def remove(self, provider: str) -> None:
        keys = self._keys()
        if keys.pop(provider, None) is not None:
            self._write(keys)

    # --- the file ---------------------------------------------------------------------------

    def _keys(self) -> dict[str, str]:
        if self._key is None:
            raise Locked("The keys are locked: give the password first.")
        header, nonce, ciphertext = self._read()
        if header["kdf"].get("salt") != _encode(self._salt):
            # The file was replaced since it was unlocked (another password).
            self.lock()
            raise Locked("The key file changed: give the password again.")
        plain = self._decrypt(self._key, header, nonce, ciphertext)
        keys = plain.get("keys")
        if not isinstance(keys, dict):
            raise KeyStoreError("The key file is damaged.")
        return {str(name): str(value) for name, value in keys.items()}

    def _read(self) -> tuple[dict[str, Any], bytes, bytes]:
        try:
            saved: Any = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise KeyStoreError("There is no key file yet.") from error
        except (OSError, ValueError) as error:
            raise KeyStoreError("The key file cannot be read.") from error
        if not isinstance(saved, dict) or saved.get("format") != FORMAT \
                or saved.get("version") != VERSION or saved.get("cipher") != CIPHER \
                or not isinstance(saved.get("kdf"), dict) \
                or saved["kdf"].get("name") != "argon2id":
            raise KeyStoreError("The key file is damaged or from another version.")
        header = {name: saved[name] for name in ("format", "version", "cipher", "kdf")}
        return header, _decode(saved.get("nonce")), _decode(saved.get("ciphertext"))

    @staticmethod
    def _decrypt(key: bytes, header: dict[str, Any], nonce: bytes,
                 ciphertext: bytes) -> dict[str, Any]:
        try:
            plain = AESGCM(key).decrypt(nonce, ciphertext, _associated(header))
        except InvalidTag as error:
            raise WrongPassword("The password is not the one the keys were saved with.") \
                from error
        except ValueError as error:
            raise KeyStoreError("The key file is damaged.") from error
        try:
            data: Any = json.loads(plain.decode("utf-8"))
        except ValueError as error:
            raise KeyStoreError("The key file is damaged.") from error
        if not isinstance(data, dict):
            raise KeyStoreError("The key file is damaged.")
        return data

    def _write(self, keys: dict[str, str]) -> None:
        assert self._key is not None
        header = _header(self._salt, self._kdf)
        nonce = secrets.token_bytes(12)
        plain = json.dumps({"keys": keys}, sort_keys=True).encode("utf-8")
        ciphertext = AESGCM(self._key).encrypt(nonce, plain, _associated(header))
        saved = {**header, "nonce": _encode(nonce), "ciphertext": _encode(ciphertext)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_name(self.path.name + ".partial")
        handle = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(saved, indent=2))
        os.replace(partial, self.path)


def require_password(password: str) -> None:
    if len(password) < MINIMUM_PASSWORD_LENGTH:
        raise KeyStoreError(
            f"The password must be at least {MINIMUM_PASSWORD_LENGTH} characters long.")
