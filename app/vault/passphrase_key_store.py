"""The passphrase-sealed key store.

A random 256-bit master key, wrapped by a scrypt key from the passphrase and by a recovery key shown once. After
each start Soul is sealed until an admin enters either.
"""

import asyncio
import base64
import hashlib
import os
from typing import TYPE_CHECKING

from app.domain.ids import utcnow
from app.domain.records import SealedMaster
from app.storage.ports import VaultStore
from app.vault.envelope import DecryptError, Envelope
from app.vault.key_store import KeyStore, VaultError, VaultSealedError, VaultState

if TYPE_CHECKING:
    from app.vault.auto_unseal import AutoUnsealer

MASTER_CONTEXT = "soul/master"
MIN_PASSPHRASE = 12
# scrypt per OWASP (N=2^17, r=8, p=1: ~128 MB, under a second)
DEFAULT_KDF = {"name": "scrypt", "n": 2**17, "r": 8, "p": 1}


class PassphraseKeyStore(KeyStore):
    def __init__(self, store: VaultStore, kdf: dict | None = None) -> None:
        self.store = store
        self.kdf = kdf or DEFAULT_KDF
        self._master: bytearray | None = None
        self._failures = 0
        self._set_up = False  # a vault exists (since last state() or setup)

    async def state(self) -> VaultState:
        if self._master is not None:
            return VaultState.UNSEALED
        self._set_up = await self.store.master() is not None
        return VaultState.SEALED if self._set_up else VaultState.UNINITIALIZED

    @property
    def sealed(self) -> bool:
        """A vault exists but this process can't open it: take no work."""
        return self._set_up and self._master is None

    @property
    def is_unsealed(self) -> bool:
        return self._master is not None

    async def enable_auto(self, unsealer: "AutoUnsealer") -> None:
        """Wraps the master key for auto-unseal too. Needs the vault unsealed; checks the wrap opens before saving."""
        master = self.master_key()
        wrapped = await unsealer.wrap(master)
        if await unsealer.unwrap(wrapped) != master:
            raise VaultError("Auto-unseal didn't give the master key back; nothing was changed")
        sealed = await self._sealed_master()
        sealed.auto_kind, sealed.auto_config, sealed.wrapped_by_auto = unsealer.kind, unsealer.config(), wrapped
        sealed.updated_at = utcnow()
        await self.store.save_master(sealed)

    async def disable_auto(self) -> None:
        sealed = await self._sealed_master()
        sealed.auto_kind = sealed.auto_config = sealed.wrapped_by_auto = None
        sealed.updated_at = utcnow()
        await self.store.save_master(sealed)

    async def unseal_automatically(self, unsealer: "AutoUnsealer") -> None:
        sealed = await self._sealed_master()
        if not sealed.wrapped_by_auto:
            raise VaultError("Auto-unseal isn't on")
        if self._master is None:
            self._master = bytearray(await unsealer.unwrap(sealed.wrapped_by_auto))

    def master_key(self) -> bytes:
        if self._master is None:
            raise VaultSealedError("The vault is sealed")
        return bytes(self._master)

    async def initialize(self, passphrase: str) -> str:
        """Sets up and unseals the vault. Returns the recovery key, which isn't stored."""
        self._check_strength(passphrase)
        if await self.store.master():
            raise VaultError("The vault is already set up")
        master, recovery = Envelope.new_key(), Envelope.new_key()
        salt = os.urandom(16)
        kdf = {**self.kdf, "salt": salt.hex()}
        await self.store.save_master(
            SealedMaster(
                kdf=kdf,
                wrapped_by_passphrase=Envelope.seal(await self._derive(passphrase, kdf), master, MASTER_CONTEXT),
                wrapped_by_recovery=Envelope.seal(recovery, master, MASTER_CONTEXT),
            )
        )
        self._master = bytearray(master)
        self._set_up = True
        return self._format_recovery(recovery)

    async def unseal(self, passphrase: str) -> None:
        sealed = await self._sealed_master()
        await self._open(lambda: self._derive(passphrase, sealed.kdf), sealed.wrapped_by_passphrase, "passphrase")

    async def unseal_with_recovery(self, recovery_key: str) -> None:
        sealed = await self._sealed_master()

        async def key() -> bytes:
            return self._parse_recovery(recovery_key)

        await self._open(key, sealed.wrapped_by_recovery, "recovery key")

    async def change_passphrase(self, new_passphrase: str) -> None:
        """Needs the vault unsealed (old passphrase or recovery key just used)."""
        self._check_strength(new_passphrase)
        master = self.master_key()
        sealed = await self._sealed_master()
        kdf = {**self.kdf, "salt": os.urandom(16).hex()}
        sealed.kdf = kdf
        sealed.wrapped_by_passphrase = Envelope.seal(await self._derive(new_passphrase, kdf), master, MASTER_CONTEXT)
        sealed.updated_at = utcnow()
        await self.store.save_master(sealed)

    def seal(self) -> None:
        if self._master is not None:
            self._master[:] = bytes(len(self._master))  # best effort: overwrite before release
        self._master = None

    async def _open(self, derive_key, wrapped: bytes, what: str) -> None:
        if self._master is not None:
            return
        await asyncio.sleep(min(0.25 * self._failures, 5))  # slows guessing after failures
        try:
            self._master = bytearray(Envelope.open(await derive_key(), wrapped, MASTER_CONTEXT))
            self._failures = 0
        except (DecryptError, ValueError) as error:
            self._failures += 1
            raise VaultError(f"Wrong {what}") from error

    async def _sealed_master(self) -> SealedMaster:
        sealed = await self.store.master()
        if sealed is None:
            raise VaultError("The vault isn't set up yet")
        return sealed

    @staticmethod
    async def _derive(passphrase: str, kdf: dict) -> bytes:
        if kdf.get("name") != "scrypt":
            raise VaultError(f"Unknown key derivation {kdf.get('name')!r}")
        return await asyncio.to_thread(
            hashlib.scrypt,
            passphrase.encode(),
            salt=bytes.fromhex(kdf["salt"]),
            n=kdf["n"],
            r=kdf["r"],
            p=kdf["p"],
            maxmem=256 * 1024 * 1024,
            dklen=32,
        )

    @staticmethod
    def _check_strength(passphrase: str) -> None:
        if len(passphrase) < MIN_PASSPHRASE:
            raise VaultError(f"The passphrase needs at least {MIN_PASSPHRASE} characters")

    @staticmethod
    def _format_recovery(key: bytes) -> str:
        text = base64.b32encode(key).decode().rstrip("=")
        return "-".join(text[i : i + 4] for i in range(0, len(text), 4))

    @staticmethod
    def _parse_recovery(text: str) -> bytes:
        clean = text.replace("-", "").replace(" ", "").upper()
        try:
            return base64.b32decode(clean + "=" * (-len(clean) % 8))
        except ValueError as error:
            raise VaultError("That isn't a recovery key") from error
