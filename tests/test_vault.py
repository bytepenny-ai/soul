"""vault/: passphrase-sealed master key, tenant keys and write-only secrets."""

import pytest

from app.vault.credential_vault import CredentialVault
from app.vault.envelope import DecryptError, Envelope
from app.vault.key_store import VaultError, VaultSealedError, VaultState
from app.vault.passphrase_key_store import PassphraseKeyStore
from tests.conftest import FAST_KDF, PASSPHRASE


def test_envelope_binds_the_context():
    key = Envelope.new_key()
    sealed = Envelope.seal(key, b"secret", "soul/secret/t1/c1")
    assert Envelope.open(key, sealed, "soul/secret/t1/c1") == b"secret"
    with pytest.raises(DecryptError):
        Envelope.open(key, sealed, "soul/secret/t1/c2")  # moved to another row
    with pytest.raises(DecryptError):
        Envelope.open(Envelope.new_key(), sealed, "soul/secret/t1/c1")


async def test_setup_seal_and_unseal(storage, keys):
    assert await keys.state() is VaultState.UNINITIALIZED
    with pytest.raises(VaultError):
        await keys.initialize("short")
    recovery = await keys.initialize(PASSPHRASE)
    assert await keys.state() is VaultState.UNSEALED and len(recovery.replace("-", "")) == 52
    master = keys.master_key()
    keys.seal()
    assert await keys.state() is VaultState.SEALED
    with pytest.raises(VaultSealedError):
        keys.master_key()
    with pytest.raises(VaultError):
        await keys.unseal("wrong passphrase here")
    restarted = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)  # a new process: sealed until unsealed
    assert await restarted.state() is VaultState.SEALED
    await restarted.unseal(PASSPHRASE)
    assert restarted.master_key() == master


async def test_recovery_key_unseals_and_sets_a_new_passphrase(storage, keys):
    recovery = await keys.initialize(PASSPHRASE)
    master = keys.master_key()
    keys.seal()
    await keys.unseal_with_recovery(recovery.lower())
    await keys.change_passphrase("a brand new passphrase")
    keys.seal()
    with pytest.raises(VaultError):
        await keys.unseal(PASSPHRASE)
    await keys.unseal("a brand new passphrase")
    assert keys.master_key() == master  # only the wrapping changed: secrets still open


async def test_secrets_are_per_tenant_audited_and_need_the_vault_unsealed(storage, keys, vault):
    sealed = await vault.seal_secret("t1", "conn1", {"token": "xoxb-1"})
    assert b"xoxb-1" not in sealed
    assert await vault.open_secret("t1", "conn1", sealed, actor="broker", reason="slack.post_message") == {
        "token": "xoxb-1"
    }
    with pytest.raises(DecryptError):
        await vault.open_secret("t2", "conn1", sealed, actor="broker", reason="test")  # another tenant's key
    events = await storage.audit.events("t1")
    assert [(e.action, e.target, e.detail["reason"]) for e in events] == [
        ("secret.decrypt", "conn1", "slack.post_message")
    ]
    keys.seal()
    vault.forget()
    with pytest.raises(VaultSealedError):
        await vault.open_secret("t1", "conn1", sealed, actor="broker", reason="test")


async def test_destroying_a_tenant_key_makes_its_secrets_unreadable(storage, keys, vault):
    sealed = await vault.seal_secret("t1", "conn1", {"token": "abc"})
    await vault.destroy_tenant_key("t1", actor="admin")
    with pytest.raises(VaultError):
        await vault.open_secret("t1", "conn1", sealed, actor="broker", reason="test")
    fresh = CredentialVault(keys, storage.vault, storage.audit)  # no cached key either
    with pytest.raises(VaultError):
        await fresh.open_secret("t1", "conn1", sealed, actor="broker", reason="test")
