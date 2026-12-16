"""Shared fixtures: a fresh SQLite database per test, built by the real Alembic migrations."""

import pytest

import app.config  # noqa: F401  loads data/.env, so SOUL_TEST_MYSQL_URL can live there
from app.storage.sql.storage import SqlStorage
from app.vault.credential_vault import CredentialVault
from app.vault.passphrase_key_store import PassphraseKeyStore

FAST_KDF = {"name": "scrypt", "n": 2**10, "r": 8, "p": 1}  # tests only: the real setting is slow on purpose
PASSPHRASE = "correct horse battery staple"


@pytest.fixture
async def storage(tmp_path):
    store = SqlStorage(f"sqlite+aiosqlite:///{tmp_path}/soul.db")
    await store.open()
    yield store
    await store.close()


@pytest.fixture
async def keys(storage):
    return PassphraseKeyStore(storage.vault, kdf=FAST_KDF)


@pytest.fixture
async def vault(storage, keys):
    await keys.initialize(PASSPHRASE)
    return CredentialVault(keys, storage.vault, storage.audit)
