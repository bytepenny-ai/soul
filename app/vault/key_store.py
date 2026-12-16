"""The KeyStore interface: where the vault's master key comes from. The passphrase-sealed store is the first;
key file, OpenBao/Vault and cloud key services are planned."""

from abc import ABC, abstractmethod
from enum import StrEnum


class VaultState(StrEnum):
    UNINITIALIZED = "uninitialized"  # no master key yet: set a passphrase
    SEALED = "sealed"  # saved but locked: enter the passphrase
    UNSEALED = "unsealed"  # in memory: credentials usable


class VaultSealedError(Exception):
    """A credential was needed while sealed. Runs wait and retry instead of failing."""


class VaultError(Exception):
    """Wrong passphrase or recovery key, or an action that doesn't fit the vault's state."""


class KeyStore(ABC):
    @abstractmethod
    async def state(self) -> VaultState: ...

    @abstractmethod
    def master_key(self) -> bytes:
        """The master key while unsealed; else VaultSealedError. Never logged or sent."""

    @abstractmethod
    def seal(self) -> None:
        """Forgets the master key and everything derived from it."""
