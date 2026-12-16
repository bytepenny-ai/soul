"""AWS credentials for KMS auto-unseal: SOUL_AWS_* keys from the environment, else the EC2 IAM role via IMDSv2
(short-lived keys, renewed before expiry; no secret on the server)."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from app.connectors.aws_signer import AwsSigner
from app.vault.key_store import VaultError

IMDS = "http://169.254.169.254/latest"
IMDS_TIMEOUT = 2.0  # seconds: off EC2 nothing answers
TOKEN_TTL_SECONDS = 21600
RENEW_BEFORE = timedelta(minutes=5)
ASK_AGAIN = timedelta(minutes=1)  # after "no role here"


class AwsCredentials:
    """Where the signing keys come from."""

    source = ""

    async def signer(self) -> AwsSigner:
        raise NotImplementedError

    async def available(self) -> bool:
        raise NotImplementedError


class StaticCredentials(AwsCredentials):
    source = "keys"

    def __init__(self, access_key_id: str, secret_access_key: str) -> None:
        self._signer = AwsSigner(access_key_id, secret_access_key)

    async def signer(self) -> AwsSigner:
        return self._signer

    async def available(self) -> bool:
        return True


class InstanceRoleCredentials(AwsCredentials):
    source = "role"
    _found: bool | None = None  # role present? yes is kept, no is asked again later
    _asked_at = datetime.min.replace(tzinfo=UTC)

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http
        self._signer: AwsSigner | None = None
        self._expires = datetime.min.replace(tzinfo=UTC)
        self._lock = asyncio.Lock()

    async def available(self) -> bool:
        cls = InstanceRoleCredentials
        if cls._found is None or (not cls._found and datetime.now(UTC) - cls._asked_at > ASK_AGAIN):
            cls._asked_at = datetime.now(UTC)  # a role attached later shows within ASK_AGAIN
            try:
                await self._role_name(await self._token())
                InstanceRoleCredentials._found = True
            except VaultError:
                InstanceRoleCredentials._found = False
        return InstanceRoleCredentials._found

    async def signer(self) -> AwsSigner:
        async with self._lock:
            if self._signer is None or datetime.now(UTC) >= self._expires - RENEW_BEFORE:
                await self._renew()
            return self._signer

    async def _renew(self) -> None:
        token = await self._token()
        role = await self._role_name(token)
        data = (await self._get(f"/meta-data/iam/security-credentials/{role}", token)).json()
        if data.get("Code") != "Success":
            raise VaultError(f"The server's IAM role gave no credentials: {data.get('Code') or 'no answer'}")
        self._signer = AwsSigner(data["AccessKeyId"], data["SecretAccessKey"], data.get("Token", ""))
        self._expires = datetime.fromisoformat(data["Expiration"].replace("Z", "+00:00"))

    async def _token(self) -> str:
        try:
            answer = await self.http.put(
                f"{IMDS}/api/token", headers={"X-aws-ec2-metadata-token-ttl-seconds": str(TOKEN_TTL_SECONDS)},
                timeout=IMDS_TIMEOUT,
            )  # fmt: skip
        except httpx.HTTPError as error:
            raise VaultError(self._none_here()) from error
        if answer.status_code != 200:
            raise VaultError(self._none_here())
        return answer.text

    async def _role_name(self, token: str) -> str:
        answer = await self._get("/meta-data/iam/security-credentials/", token)
        names = answer.text.split()
        if answer.status_code != 200 or not names:
            raise VaultError("This EC2 server has no IAM role: attach one that may use the KMS key")
        return names[0]

    async def _get(self, path: str, token: str) -> httpx.Response:
        try:
            headers = {"X-aws-ec2-metadata-token": token}
            return await self.http.get(f"{IMDS}{path}", headers=headers, timeout=IMDS_TIMEOUT)
        except httpx.HTTPError as error:
            raise VaultError(self._none_here()) from error

    @staticmethod
    def _none_here() -> str:
        return (
            "No AWS credentials on this node: give the EC2 server an IAM role that may use the KMS key, or set "
            "SOUL_AWS_ACCESS_KEY_ID and SOUL_AWS_SECRET_ACCESS_KEY"
        )


def aws_credentials(access_key_id: str, secret_access_key: str, http: httpx.AsyncClient) -> AwsCredentials:
    """Fixed keys when present, else the EC2 IAM role."""
    if access_key_id and secret_access_key:
        return StaticCredentials(access_key_id, secret_access_key)
    return InstanceRoleCredentials(http)
