"""Settings from environment variables (SOUL_*). Defaults suit a local try; production sets SOUL_DATABASE_URL, e.g.
mysql+aiomysql://soul:password@127.0.0.1:3306/soul"""

import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

SOUL_VERSION = "0.0.2"
BASE_DIR = Path(__file__).resolve().parent.parent


class EnvFile:
    """Loads KEY=VALUE lines from data/.env (private). Real environment variables win."""

    @staticmethod
    def load(path: Path) -> None:
        if not path.is_file():
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


EnvFile.load(Path(os.environ.get("SOUL_DATA_DIR", BASE_DIR / "data")) / ".env")


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("SOUL_DATA_DIR", BASE_DIR / "data")))
    database_url: str = ""
    host: str = os.environ.get("SOUL_HOST", "127.0.0.1")
    # Workflow addresses on private networks: "allow" (on-premises) or "block" (hosted)
    private_urls: str = os.environ.get("SOUL_PRIVATE_URLS", "allow")
    port: int = int(os.environ.get("SOUL_PORT", "8430"))
    # Jobs per process at once; 0: no worker here (API only).
    worker_concurrency: int = int(os.environ.get("SOUL_WORKER_CONCURRENCY", "16"))
    api_token: str = os.environ.get("SOUL_API_TOKEN", "")
    # How other nodes reach this one, and its name in the node list.
    public_url: str = os.environ.get("SOUL_PUBLIC_URL", "")
    node_name: str = os.environ.get("SOUL_NODE_NAME", "")
    # Auto-unseal: key file and Vault transit token. Never in the database.
    unseal_key_file: str = os.environ.get("SOUL_UNSEAL_KEY_FILE", "")
    transit_token: str = os.environ.get("SOUL_TRANSIT_TOKEN", "")
    aws_access_key_id: str = os.environ.get("SOUL_AWS_ACCESS_KEY_ID", "")  # AWS KMS auto-unseal
    aws_secret_access_key: str = os.environ.get("SOUL_AWS_SECRET_ACCESS_KEY", "")
    # All outside calls per tenant per minute (0: only each connector's own limit).
    tenant_calls_per_minute: int = int(os.environ.get("SOUL_TENANT_CALLS_PER_MINUTE", "0"))
    # Each tenant's key-value store: max keys, total bytes, bytes per value.
    kv_max_keys: int = int(os.environ.get("SOUL_KV_MAX_KEYS", "5000"))
    kv_max_bytes: int = int(os.environ.get("SOUL_KV_MAX_BYTES", str(5 * 1024 * 1024)))
    kv_max_value_bytes: int = int(os.environ.get("SOUL_KV_MAX_VALUE_BYTES", str(64 * 1024)))

    def __post_init__(self) -> None:
        if not self.unseal_key_file:
            object.__setattr__(self, "unseal_key_file", str(self.data_dir / "unseal.key"))
        if not self.public_url:
            host = socket.gethostname() if self.host in ("0.0.0.0", "::") else self.host
            object.__setattr__(self, "public_url", f"http://{host}:{self.port}")
        if not self.node_name:
            object.__setattr__(self, "node_name", f"{socket.gethostname()}:{self.port}")
        if not self.database_url:
            url = os.environ.get("SOUL_DATABASE_URL") or f"sqlite+aiosqlite:///{self.data_dir / 'soul.db'}"
            object.__setattr__(self, "database_url", url)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")
