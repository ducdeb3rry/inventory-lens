"""The Analyst's API keys (app/keys.py): one file, encrypted with a key derived from their
password, that a wrong password cannot read and that never holds a key in clear."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest

from inventory_lens.app import keys
from inventory_lens.app.keys import KeyStore

PASSWORD = "correct horse battery"
CLAUDE_KEY = "sk-ant-api03-THIS-IS-A-TEST-KEY-0123456789"
GEMINI_KEY = "AIzaSyTEST-GEMINI-KEY-abcdefghijklmnop"


@pytest.fixture
def store(tmp_path: Path) -> KeyStore:
    created = KeyStore(tmp_path / "settings" / keys.FILE_NAME)
    created.create(PASSWORD)
    created.set("anthropic", CLAUDE_KEY)
    created.set("gemini", GEMINI_KEY)
    return created


def test_keys_are_set_replaced_and_removed_per_provider(store: KeyStore) -> None:
    assert store.status() == {"anthropic": True, "gemini": True}
    assert store.get("anthropic") == CLAUDE_KEY
    assert store.get("openai") is None

    store.set("anthropic", "  sk-ant-api03-REPLACED  ")
    assert store.get("anthropic") == "sk-ant-api03-REPLACED"
    store.remove("gemini")
    assert store.status() == {"anthropic": True}
    store.remove("gemini")  # removing a key that is not there changes nothing

    reopened = KeyStore(store.path)
    reopened.unlock(PASSWORD)
    assert reopened.status() == {"anthropic": True}
    assert reopened.get("anthropic") == "sk-ant-api03-REPLACED"


def test_a_wrong_password_cannot_read_the_file(store: KeyStore) -> None:
    other = KeyStore(store.path)
    with pytest.raises(keys.WrongPassword):
        other.unlock("not the password")
    assert not other.unlocked
    with pytest.raises(keys.Locked):
        other.get("anthropic")
    with pytest.raises(keys.Locked):
        other.status()
    with pytest.raises(keys.Locked):
        other.set("openai", "sk-whatever")
    # The failed attempt changed nothing: the right password still opens every key.
    other.unlock(PASSWORD)
    assert other.get("gemini") == GEMINI_KEY


def test_the_file_never_holds_a_key_or_the_password_in_clear(store: KeyStore) -> None:
    raw = store.path.read_bytes()
    text = raw.decode("utf-8")
    for secret in (CLAUDE_KEY, GEMINI_KEY, PASSWORD, "sk-ant", "AIza"):
        assert secret.encode() not in raw
        assert base64.b64encode(secret.encode()).decode()[:16] not in text
    # Nor which providers have a key.
    for provider in ("anthropic", "gemini"):
        assert provider not in text
    saved = json.loads(text)
    assert set(saved) == {"format", "version", "cipher", "kdf", "nonce", "ciphertext"}
    assert saved["cipher"] == "AES-256-GCM"
    assert saved["kdf"]["name"] == "argon2id"
    # The ciphertext is not the keys merely encoded.
    plain = base64.b64decode(saved["ciphertext"])
    assert CLAUDE_KEY.encode() not in plain and b"anthropic" not in plain


def test_the_key_is_derived_with_argon2id_at_rfc_9106s_second_setting(store: KeyStore) -> None:
    kdf = json.loads(store.path.read_text(encoding="utf-8"))["kdf"]
    assert (kdf["memory_kib"], kdf["iterations"], kdf["lanes"]) == (64 * 1024, 3, 4)
    assert len(base64.b64decode(kdf["salt"])) == 16


def test_each_write_uses_a_new_nonce(store: KeyStore) -> None:
    first = json.loads(store.path.read_text(encoding="utf-8"))
    store.set("openai", "sk-proj-TEST")
    second = json.loads(store.path.read_text(encoding="utf-8"))
    assert first["nonce"] != second["nonce"]
    assert first["kdf"] == second["kdf"]


def test_an_altered_file_is_refused(store: KeyStore) -> None:
    saved = json.loads(store.path.read_text(encoding="utf-8"))
    saved["kdf"]["iterations"] = 4  # the header is authenticated with the keys
    store.path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(keys.WrongPassword):
        KeyStore(store.path).unlock(PASSWORD)

    saved["kdf"]["iterations"] = 3
    ciphertext = bytearray(base64.b64decode(saved["ciphertext"]))
    ciphertext[0] ^= 1
    saved["ciphertext"] = base64.b64encode(bytes(ciphertext)).decode()
    store.path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(keys.WrongPassword):
        KeyStore(store.path).unlock(PASSWORD)

    store.path.write_text("not json", encoding="utf-8")
    with pytest.raises(keys.KeyStoreError):
        KeyStore(store.path).unlock(PASSWORD)


def test_a_file_asking_for_absurd_memory_is_refused_before_deriving(store: KeyStore) -> None:
    saved = json.loads(store.path.read_text(encoding="utf-8"))
    saved["kdf"]["memory_kib"] = 1 << 40
    store.path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(keys.KeyStoreError, match="damaged"):
        KeyStore(store.path).unlock(PASSWORD)


def test_a_short_password_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    store = KeyStore(tmp_path / keys.FILE_NAME)
    with pytest.raises(keys.KeyStoreError, match="at least 8"):
        store.create("short")
    assert not store.exists and not store.unlocked


def test_an_existing_file_is_never_overwritten_by_a_new_password(store: KeyStore) -> None:
    with pytest.raises(keys.KeyStoreError):
        KeyStore(store.path).create("another password")
    reopened = KeyStore(store.path)
    reopened.unlock(PASSWORD)
    assert reopened.get("anthropic") == CLAUDE_KEY


def test_locking_forgets_the_password(store: KeyStore) -> None:
    store.lock()
    with pytest.raises(keys.Locked):
        store.get("anthropic")
    store.unlock(PASSWORD)
    assert store.get("anthropic") == CLAUDE_KEY


def test_a_forgotten_password_means_removing_the_file(store: KeyStore) -> None:
    store.remove_file()
    assert not store.exists and not store.unlocked
    store.create("a brand new password")
    assert store.status() == {}


def test_a_file_replaced_since_unlocking_asks_for_the_password_again(store: KeyStore) -> None:
    other = KeyStore(store.path)
    other.remove_file()
    other.create("someone else's password")
    with pytest.raises(keys.Locked):
        store.get("anthropic")
    assert not store.unlocked


def test_the_store_does_not_show_its_keys_when_printed(store: KeyStore) -> None:
    assert CLAUDE_KEY not in repr(store) and PASSWORD not in repr(store)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_file_is_readable_only_by_the_analyst(store: KeyStore) -> None:
    assert os.stat(store.path).st_mode & 0o777 == 0o600
