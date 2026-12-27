"""Shared fixtures: a fresh SQLite database per test, built by the real Alembic migrations."""

import asyncio
import shutil

import pytest
import yaml

import app.config  # noqa: F401  loads data/.env, so SOUL_TEST_MYSQL_URL can live there
from app.storage.sql.storage import SqlStorage
from app.vault.credential_vault import CredentialVault
from app.vault.passphrase_key_store import PassphraseKeyStore

yaml.SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # each test loads the whole catalog: ~10x faster in C

FAST_KDF = {"name": "scrypt", "n": 2**10, "r": 8, "p": 1}  # tests only: the real setting is slow on purpose
PASSPHRASE = "correct horse battery staple"


@pytest.fixture(scope="session")
def migrated_db(tmp_path_factory):
    """An empty database with every migration run, made once and copied for each test."""
    path = tmp_path_factory.mktemp("db") / "soul.db"

    async def make() -> None:
        store = SqlStorage(f"sqlite+aiosqlite:///{path}")
        await store.open()
        await store.close()

    asyncio.run(make())
    return path


@pytest.fixture
async def storage(tmp_path, migrated_db):
    shutil.copy(migrated_db, tmp_path / "soul.db")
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
