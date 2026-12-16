"""Auto-unseal: a node unseals itself at start. The master key is wrapped once more by one of:

- KeyFileUnsealer: a key file on each node (SOUL_UNSEAL_KEY_FILE, default data/unseal.key). Small installs; copy
  it to every node.
- TransitUnsealer: an OpenBao/Vault transit key (SOUL_TRANSIT_TOKEN on each node). Usual for clusters.
- KmsUnsealer: an AWS KMS key, via the EC2 IAM role or SOUL_AWS_* keys (aws_credentials.py).

The passphrase and recovery key keep working.
"""

import base64
import json
import os
import secrets
from abc import ABC, abstractmethod
from pathlib import Path

import httpx

from app.vault.aws_credentials import AwsCredentials
from app.vault.envelope import DecryptError, Envelope
from app.vault.key_store import VaultError

AUTO_CONTEXT = "soul/master/auto"


class AutoUnsealer(ABC):
    kind: str

    @abstractmethod
    async def wrap(self, master: bytes) -> bytes: ...

    @abstractmethod
    async def unwrap(self, wrapped: bytes) -> bytes: ...

    @abstractmethod
    def config(self) -> dict:
        """What the database keeps to find the key again: never a secret."""


class KeyFileUnsealer(AutoUnsealer):
    kind = "key_file"

    def __init__(self, path: Path) -> None:
        self.path = path

    def create(self) -> None:
        """Makes this node's key file (Soul only), unless one exists."""
        if self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(base64.b64encode(secrets.token_bytes(32)).decode() + "\n")

    def _key(self) -> bytes:
        try:
            return base64.b64decode(self.path.read_text().strip())
        except (OSError, ValueError) as error:
            raise VaultError(f"The unseal key file {self.path} is missing or damaged on this node") from error

    async def wrap(self, master: bytes) -> bytes:
        return Envelope.seal(self._key(), master, AUTO_CONTEXT)

    async def unwrap(self, wrapped: bytes) -> bytes:
        try:
            return Envelope.open(self._key(), wrapped, AUTO_CONTEXT)
        except DecryptError as error:
            raise VaultError(f"The unseal key file {self.path} isn't the one the vault was set up with") from error

    def config(self) -> dict:
        return {}


class TransitUnsealer(AutoUnsealer):
    kind = "transit"

    def __init__(self, address: str, key_name: str, mount: str, token: str, http: httpx.AsyncClient) -> None:
        self.address = address.rstrip("/")
        self.key_name = key_name
        self.mount = mount.strip("/")
        self.token = token
        self.http = http

    async def wrap(self, master: bytes) -> bytes:
        answer = await self._call("encrypt", {"plaintext": base64.b64encode(master).decode()})
        return answer["ciphertext"].encode()

    async def unwrap(self, wrapped: bytes) -> bytes:
        answer = await self._call("decrypt", {"ciphertext": wrapped.decode()})
        return base64.b64decode(answer["plaintext"])

    def config(self) -> dict:
        return {"address": self.address, "key_name": self.key_name, "mount": self.mount}

    async def _call(self, action: str, body: dict) -> dict:
        if not self.token:
            raise VaultError("Set SOUL_TRANSIT_TOKEN on this node to use Vault transit auto-unseal")
        url = f"{self.address}/v1/{self.mount}/{action}/{self.key_name}"
        try:
            response = await self.http.post(url, json=body, headers={"X-Vault-Token": self.token}, timeout=15)
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise VaultError(f"Vault at {self.address} didn't answer: {error}") from error
        if response.status_code >= 400 or "data" not in data:
            raise VaultError(f"Vault refused to {action}: {'; '.join(data.get('errors', [])) or response.status_code}")
        return data["data"]


class KmsUnsealer(AutoUnsealer):
    """AWS KMS via its JSON API (TrentService), signed by aws_signer.py: no SDK."""

    kind = "aws_kms"

    def __init__(self, region: str, key_id: str, credentials: AwsCredentials, http: httpx.AsyncClient):
        self.region = region.strip()
        self.key_id = key_id.strip()
        self.credentials = credentials
        self.http = http

    async def wrap(self, master: bytes) -> bytes:
        answer = await self._call("Encrypt", {"KeyId": self.key_id, "Plaintext": base64.b64encode(master).decode()})
        return base64.b64decode(answer["CiphertextBlob"])

    async def unwrap(self, wrapped: bytes) -> bytes:
        answer = await self._call(
            "Decrypt", {"KeyId": self.key_id, "CiphertextBlob": base64.b64encode(wrapped).decode()}
        )
        return base64.b64decode(answer["Plaintext"])

    def config(self) -> dict:
        return {"region": self.region, "key_id": self.key_id}

    async def _call(self, action: str, body: dict) -> dict:
        signer = await self.credentials.signer()  # VaultError when this node has none
        request = self.http.build_request(
            "POST", f"https://kms.{self.region}.amazonaws.com/", content=json.dumps(body).encode(),
            headers={"Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": f"TrentService.{action}"},
            timeout=15,
        )  # fmt: skip
        signer.sign(request)
        try:
            response = await self.http.send(request)
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise VaultError(f"AWS KMS didn't answer: {error}") from error
        if response.status_code >= 400:
            raise VaultError(
                f"AWS KMS refused to {action.lower()}: "
                f"{data.get('message') or data.get('__type') or response.status_code}"
            )
        return data
