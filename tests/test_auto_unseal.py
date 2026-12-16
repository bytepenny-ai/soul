"""Auto-unseal with a key file and a fake Vault transit, sealed nodes taking no work, and the node list."""

import base64
import json

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.services.auto_unseal_service import AutoUnsealService
from app.services.node_heartbeat import NodeHeartbeat
from app.vault.key_store import VaultError, VaultSealedError, VaultState
from app.vault.passphrase_key_store import PassphraseKeyStore
from tests.conftest import FAST_KDF, PASSPHRASE


class FakeTransit:
    """Encrypts by remembering: the ciphertext is a handle, like a real transit key that never leaves Vault."""

    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self.tokens: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.tokens.append(request.headers.get("x-vault-token", ""))
        if request.headers.get("x-vault-token") != "vault-token":
            return httpx.Response(403, json={"errors": ["permission denied"]})
        body = json.loads(request.content)
        if request.url.path == "/v1/transit/encrypt/soul":
            handle = f"vault:v1:{len(self.saved)}"
            self.saved[handle] = body["plaintext"]
            return httpx.Response(200, json={"data": {"ciphertext": handle}})
        return httpx.Response(200, json={"data": {"plaintext": self.saved[body["ciphertext"]]}})


def _service(storage, tmp_path, keys, token: str = "", transit: FakeTransit | None = None) -> AutoUnsealService:
    settings = Settings(data_dir=tmp_path, worker_concurrency=0, transit_token=token)
    http = httpx.AsyncClient(transport=httpx.MockTransport((transit or FakeTransit()).handle))
    return AutoUnsealService(keys, storage.vault, storage.audit, settings, http)


async def test_a_key_file_unseals_a_restarted_node(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    service = _service(storage, tmp_path, keys)
    state = await service.enable("key_file", {}, actor="admin")
    assert state["kind"] == "key_file" and state["key_file_here"]
    assert oct((tmp_path / "unseal.key").stat().st_mode & 0o777) == "0o600"
    restarted = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)
    assert await restarted.state() is VaultState.SEALED and restarted.sealed
    assert await _service(storage, tmp_path, restarted).on_start()
    assert restarted.master_key() == keys.master_key() and not restarted.sealed
    (tmp_path / "unseal.key").write_text(base64.b64encode(b"x" * 32).decode())  # another node's wrong file
    other = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)
    assert not await _service(storage, tmp_path, other).on_start()
    assert await other.state() is VaultState.SEALED  # stays sealed for a person
    actions = [e.action for e in await storage.audit.events(T)]
    assert "vault.auto_unseal" in actions and "vault.auto_unseal_failed" in actions


async def test_vault_transit_unseals_and_needs_the_token_on_the_node(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    transit = FakeTransit()
    config = {"address": "http://vault:8200", "key_name": "soul"}
    with pytest.raises(VaultError, match="SOUL_TRANSIT_TOKEN"):
        await _service(storage, tmp_path, keys).enable("transit", config, actor="admin")
    await _service(storage, tmp_path, keys, "vault-token", transit).enable("transit", config, actor="admin")
    master = await storage.vault.master()
    assert master.auto_config == {"address": "http://vault:8200", "key_name": "soul", "mount": "transit"}
    assert b"vault-token" not in json.dumps(master.auto_config).encode()  # the token is never stored
    restarted = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)
    assert await _service(storage, tmp_path, restarted, "vault-token", transit).on_start()
    assert restarted.master_key() == keys.master_key()
    await _service(storage, tmp_path, keys).disable(actor="admin")
    again = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)
    assert not await _service(storage, tmp_path, again, "vault-token", transit).on_start()
    await again.unseal(PASSPHRASE)  # the passphrase always works
    assert again.master_key() == keys.master_key()


async def test_auto_unseal_needs_the_vault_open_to_turn_on(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    keys.seal()
    with pytest.raises(VaultSealedError):
        await _service(storage, tmp_path, keys).enable("key_file", {}, actor="admin")


async def test_nodes_report_themselves(storage, tmp_path, keys):
    settings = Settings(data_dir=tmp_path, worker_concurrency=0, node_name="n1", public_url="http://n1:8430")
    await NodeHeartbeat(storage.nodes, keys, settings).beat()
    await keys.initialize(PASSPHRASE)
    await NodeHeartbeat(storage.nodes, keys, settings).beat()
    [node] = await storage.nodes.list()
    assert (node.id, node.address, node.vault_state) == ("n1", "http://n1:8430", "unsealed")


class FakeKms:
    """AWS KMS's JSON API: only correctly signed requests are answered; the ciphertext is a handle."""

    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        auth = request.headers.get("authorization", "")
        if "Credential=AKIATEST/" not in auth or "/eu-central-1/kms/aws4_request" not in auth:
            return httpx.Response(400, json={"__type": "InvalidSignatureException", "message": "bad signature"})
        body = json.loads(request.content)
        if request.headers["x-amz-target"] == "TrentService.Encrypt":
            handle = base64.b64encode(f"kms:{len(self.saved)}".encode()).decode()
            self.saved[handle] = body["Plaintext"]
            return httpx.Response(200, json={"CiphertextBlob": handle})
        return httpx.Response(200, json={"Plaintext": self.saved[body["CiphertextBlob"]]})


def _kms_service(storage, tmp_path, keys, access: str, kms: FakeKms) -> AutoUnsealService:
    settings = Settings(
        data_dir=tmp_path, worker_concurrency=0, aws_access_key_id=access, aws_secret_access_key="sec" * 5
    )
    return AutoUnsealService(
        keys, storage.vault, storage.audit, settings, httpx.AsyncClient(transport=httpx.MockTransport(kms.handle))
    )


async def test_aws_kms_unseals_a_restarted_node_and_never_stores_the_credentials(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    kms = FakeKms()
    config = {"region": "eu-central-1", "key_id": "alias/soul"}
    with pytest.raises(VaultError, match="SOUL_AWS_ACCESS_KEY_ID"):  # no keys and no EC2 role here
        await _kms_service(storage, tmp_path, keys, "", FakeKms()).enable("aws_kms", config, actor="admin")
    with pytest.raises(VaultError, match="needs: region"):
        await _kms_service(storage, tmp_path, keys, "AKIATEST", kms).enable("aws_kms", {"key_id": "k"}, actor="admin")

    state = await _kms_service(storage, tmp_path, keys, "AKIATEST", kms).enable("aws_kms", config, actor="admin")
    assert state["kind"] == "aws_kms" and state["kms_credentials_here"]
    master = await storage.vault.master()
    assert master.auto_config == config  # only the key's location, never a credential
    assert b"AKIATEST" not in json.dumps(master.auto_config).encode()
    assert all(c.url.host == "kms.eu-central-1.amazonaws.com" for c in kms.calls)

    restarted = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)
    assert await _kms_service(storage, tmp_path, restarted, "AKIATEST", kms).on_start()
    assert restarted.master_key() == keys.master_key()

    wrong = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)  # a wrong AWS user stays sealed
    assert not await _kms_service(storage, tmp_path, wrong, "AKIAOTHER", kms).on_start()
    assert await wrong.state() is VaultState.SEALED
    await wrong.unseal(PASSPHRASE)  # the passphrase always works
    assert wrong.master_key() == keys.master_key()
