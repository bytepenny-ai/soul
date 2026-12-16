"""KMS auto-unseal with the EC2 IAM role: keys from IMDSv2, signed with their session token, renewed before expiry;
no role and no keys is a clear error."""

import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config import Settings
from app.services.auto_unseal_service import AutoUnsealService
from app.vault.aws_credentials import InstanceRoleCredentials
from app.vault.key_store import VaultError
from app.vault.passphrase_key_store import PassphraseKeyStore
from tests.conftest import FAST_KDF, PASSPHRASE

CONFIG = {"region": "eu-north-1", "key_id": "alias/soul-vault-unseal"}


@pytest.fixture(autouse=True)
def _ask_imds_again():
    InstanceRoleCredentials._found = None
    yield
    InstanceRoleCredentials._found = None


class FakeEc2:
    """The metadata service (role soul-vault-unseal) and KMS, which wants the role's keys."""

    def __init__(self, role: bool = True, lasts: timedelta = timedelta(hours=6)) -> None:
        self.role, self.lasts = role, lasts
        self.renewals = 0
        self.saved: dict[str, str] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "169.254.169.254":
            return self.metadata(request)
        auth = request.headers.get("authorization", "")
        if "Credential=ASIAROLE/" not in auth or request.headers.get("x-amz-security-token") != "session-1":
            return httpx.Response(400, json={"__type": "UnrecognizedClientException"})
        if "x-amz-security-token" not in auth:  # the token is signed too
            return httpx.Response(400, json={"__type": "InvalidSignatureException"})
        body = json.loads(request.content)
        if request.headers["x-amz-target"] == "TrentService.Encrypt":
            handle = base64.b64encode(f"kms:{len(self.saved)}".encode()).decode()
            self.saved[handle] = body["Plaintext"]
            return httpx.Response(200, json={"CiphertextBlob": handle})
        return httpx.Response(200, json={"Plaintext": self.saved[body["CiphertextBlob"]]})

    def metadata(self, request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(200, text="imds-token")
        if request.headers.get("x-aws-ec2-metadata-token") != "imds-token":
            return httpx.Response(401)
        if request.url.path.endswith("/security-credentials/"):
            return httpx.Response(200, text="soul-vault-unseal") if self.role else httpx.Response(404)
        self.renewals += 1
        expires = (datetime.now(UTC) + self.lasts).strftime("%Y-%m-%dT%H:%M:%SZ")
        return httpx.Response(200, json={"Code": "Success", "AccessKeyId": "ASIAROLE", "SecretAccessKey": "s" * 40,
                                         "Token": "session-1", "Expiration": expires})  # fmt: skip


def _service(storage, tmp_path, keys, ec2: FakeEc2) -> AutoUnsealService:
    settings = Settings(data_dir=tmp_path, worker_concurrency=0)  # no SOUL_AWS_* keys: the role is used
    http = httpx.AsyncClient(transport=httpx.MockTransport(ec2.handle))
    return AutoUnsealService(keys, storage.vault, storage.audit, settings, http)


@pytest.mark.asyncio
async def test_the_servers_role_unseals_a_restarted_node(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    ec2 = FakeEc2()
    state = await _service(storage, tmp_path, keys, ec2).enable("aws_kms", CONFIG, actor="admin")
    assert state["kms_credentials_here"] and state["kms_credentials_source"] == "role"
    assert (await storage.vault.master()).auto_config == CONFIG  # never a credential
    restarted = PassphraseKeyStore(storage.vault, kdf=FAST_KDF)  # another server, same role
    assert await _service(storage, tmp_path, restarted, ec2).on_start()
    assert restarted.master_key() == keys.master_key()


@pytest.mark.asyncio
async def test_role_keys_are_renewed_before_they_expire():
    ec2 = FakeEc2(lasts=timedelta(minutes=2))  # inside the renewal margin: ask every time
    role = InstanceRoleCredentials(httpx.AsyncClient(transport=httpx.MockTransport(ec2.handle)))
    await role.signer()
    await role.signer()
    assert ec2.renewals == 2
    lasting = FakeEc2()
    role = InstanceRoleCredentials(httpx.AsyncClient(transport=httpx.MockTransport(lasting.handle)))
    await role.signer()
    await role.signer()
    assert lasting.renewals == 1


@pytest.mark.asyncio
async def test_no_role_and_no_keys_is_clear_and_the_node_stays_sealed(storage, tmp_path, keys):
    await keys.initialize(PASSPHRASE)
    service = _service(storage, tmp_path, keys, FakeEc2(role=False))
    with pytest.raises(VaultError, match="no IAM role"):
        await service.enable("aws_kms", CONFIG, actor="admin")
    assert not (await service.state())["kms_credentials_here"]
