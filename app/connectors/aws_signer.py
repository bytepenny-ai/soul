"""AWS Signature Version 4 for connector requests (auth type aws), standard library only. Service and region come
from the host. Signs host, x-amz-date, content-type, x-amz-* headers and the body hash."""

import hashlib
import hmac
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote

import httpx

ALGORITHM = "AWS4-HMAC-SHA256"


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def _encode(text: str) -> str:
    return quote(text, safe="-_.~")


class AwsSigner:
    def __init__(self, access_key_id: str, secret_access_key: str, session_token: str = "") -> None:
        self.access_key_id = access_key_id.strip()
        self.secret = secret_access_key.strip()
        self.session_token = session_token.strip()  # short-lived keys (IAM role) carry one

    @staticmethod
    def scope_of(host: str) -> tuple[str, str]:
        """(service, region) from a host: ec2.eu-central-1.amazonaws.com -> ("ec2", "eu-central-1")."""
        parts = host.split(".")
        if len(parts) >= 4 and parts[-2] == "amazonaws":
            return parts[0], parts[1]
        raise ValueError(f"Not an AWS service address: {host}")

    def sign(self, request: httpx.Request, now: datetime | None = None, scope: tuple[str, str] | None = None) -> None:
        """Adds X-Amz-Date and Authorization to the unsent request."""
        service, region = scope or self.scope_of(request.url.host)
        now = now or datetime.now(UTC)
        amz_date, date = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        request.headers["X-Amz-Date"] = amz_date
        if self.session_token:  # signed too (an x-amz-* header)
            request.headers["X-Amz-Security-Token"] = self.session_token
        signed = {"host": request.url.host if request.url.port is None else f"{request.url.host}:{request.url.port}"}
        for name, value in request.headers.items():
            if name.lower() == "content-type" or name.lower().startswith("x-amz-"):
                signed[name.lower()] = " ".join(value.split())
        names = sorted(signed)
        # Non-S3: path segments URI-encoded twice (no-op for plain paths)
        path = "/".join(_encode(_encode(seg)) for seg in request.url.path.split("/")) or "/"
        query = "&".join(
            f"{_encode(k)}={_encode(v)}"
            for k, v in sorted(parse_qsl(request.url.query.decode(), keep_blank_values=True))
        )
        canonical = "\n".join([
            request.method, path, query, "".join(f"{n}:{signed[n]}\n" for n in names), ";".join(names),
            hashlib.sha256(request.content).hexdigest(),
        ])  # fmt: skip
        credential_scope = f"{date}/{region}/{service}/aws4_request"
        to_sign = "\n".join([ALGORITHM, amz_date, credential_scope, hashlib.sha256(canonical.encode()).hexdigest()])
        key = _hmac(f"AWS4{self.secret}".encode(), date)
        for part in (region, service, "aws4_request"):
            key = _hmac(key, part)
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        request.headers["Authorization"] = (
            f"{ALGORITHM} Credential={self.access_key_id}/{credential_scope}, "
            f"SignedHeaders={';'.join(names)}, Signature={signature}"
        )
