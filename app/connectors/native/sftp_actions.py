"""The sftp connector's actions: list, read, write and delete files over SSH. Login: a password plus the server key
fingerprint (SHA256:...) the admin typed; other keys are refused, and the error shows the presented fingerprint."""

import base64
import binascii
import posixpath
import stat
from typing import Any

import asyncssh

from app.connectors.native.base import CONNECT_SECONDS, NativeAction
from app.engine.actions import ActionError

# Not None and not empty: no trusted keys, the callback decides.
NO_KNOWN_HOSTS = ([], [], [], [], [], [], [])
MAX_READ = 1_000_000
MAX_WRITE = 5_000_000


class FingerprintCheck(asyncssh.SSHClient):
    def __init__(self, expected: str) -> None:
        self.expected, self.seen = expected.strip(), ""

    def validate_host_public_key(self, host: str, addr: str, port: int, key: asyncssh.SSHKey) -> bool:
        self.seen = key.get_fingerprint("sha256")
        return self.seen == self.expected


class SftpAction(NativeAction):
    async def execute(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        check = FingerprintCheck(str(secret.get("fingerprint", "")))
        try:
            connection = await asyncssh.connect(
                self.host(secret),
                self.port(secret),
                username=secret["username"],
                password=secret["password"],
                client_factory=lambda: check,
                known_hosts=NO_KNOWN_HOSTS,  # no file trust: the fingerprint check decides
                login_timeout=CONNECT_SECONDS,
                preferred_auth="password,keyboard-interactive",
            )
        except asyncssh.HostKeyNotVerifiable as error:
            raise ActionError(self._wrong_key(check)) from error
        except asyncssh.PermissionDenied as error:
            raise ActionError("The server refused the username or password") from error
        except asyncssh.Error as error:
            if check.seen and check.seen != check.expected:
                raise ActionError(self._wrong_key(check)) from error
            raise ActionError(f"Could not connect over SSH: {error}") from error
        try:
            async with connection.start_sftp_client() as client:
                return await self.act(client, params)
        except asyncssh.SFTPError as error:
            raise ActionError(f"{self.key}: {error.reason or error}") from error
        finally:
            connection.close()

    @staticmethod
    def _wrong_key(check: FingerprintCheck) -> str:
        return (
            f"The server's key is {check.seen}, not the fingerprint saved with this connection. "
            "If you trust this server, save that fingerprint in the connection."
        )

    @staticmethod
    def path(params: dict[str, Any], name: str = "path") -> str:
        value = str(params.get(name) or "").strip()
        if "\x00" in value:
            raise ActionError(f"{name} is not a valid path")
        return posixpath.normpath(value) if value else "."

    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class SftpListAction(SftpAction):
    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        folder = self.path(params)
        names = [n for n in await client.readdir(folder) if n.filename not in (".", "..")]
        items = [
            {
                "name": n.filename,
                "path": posixpath.join(folder, n.filename),
                "type": "folder" if stat.S_ISDIR(n.attrs.permissions or 0) else "file",
                "size": n.attrs.size or 0,
                "modified": n.attrs.mtime or 0,
            }
            for n in sorted(names, key=lambda n: n.filename)
        ]
        return {"value": items, "count": len(items)}


class SftpReadAction(SftpAction):
    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        path = self.path(params)
        size = (await client.stat(path)).size or 0
        if size > MAX_READ:
            raise ActionError(f"{self.key}: the file is {size} bytes; the limit is {MAX_READ}")
        async with client.open(path, "rb") as handle:
            data = await handle.read(MAX_READ + 1)
        if params.get("as") == "base64":
            return {"content": base64.b64encode(data).decode("ascii"), "size": len(data), "encoding": "base64"}
        return {"content": data.decode("utf-8", errors="replace"), "size": len(data), "encoding": "text"}


class SftpWriteAction(SftpAction):
    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        path = self.path(params)
        content = params.get("content")
        if content is None:
            raise ActionError(f"{self.key} needs: content")
        try:
            data = (
                base64.b64decode(str(content), validate=True) if params.get("as") == "base64" else str(content).encode()
            )
        except binascii.Error as error:
            raise ActionError(f"{self.key}: content is not valid base64") from error
        if len(data) > MAX_WRITE:
            raise ActionError(f"{self.key}: {len(data)} bytes is over the limit of {MAX_WRITE}")
        if params.get("make_folders"):
            await client.makedirs(posixpath.dirname(path) or ".", exist_ok=True)
        async with client.open(path, "ab" if params.get("append") else "wb") as handle:
            await handle.write(data)
        return {"saved": True, "size": len(data)}


class SftpDeleteAction(SftpAction):
    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        path = self.path(params)
        if path in (".", "/"):
            raise ActionError(f"{self.key}: choose a file")
        await client.remove(path)
        return {"deleted": True}


class SftpTestAction(SftpListAction):
    """The Test button: signs in and lists the start folder."""

    async def act(self, client: asyncssh.SFTPClient, params: dict[str, Any]) -> dict[str, Any]:
        found = await super().act(client, {})
        return {"value": f"signed in, {found['count']} entries in the start folder"}


SFTP_ACTIONS: dict[str, type[SftpAction]] = {
    "list": SftpListAction,
    "read": SftpReadAction,
    "write": SftpWriteAction,
    "delete": SftpDeleteAction,
    "test": SftpTestAction,
}
