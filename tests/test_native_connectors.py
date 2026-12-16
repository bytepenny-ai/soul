"""Database and SFTP connectors (connectors/native/): placeholders, shaping, host rules, and a real loopback SFTP
server. MySQL and PostgreSQL run only with SOUL_TEST_MYSQL_URL / SOUL_TEST_POSTGRES_URL."""

import os
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import asyncssh
import httpx
import pytest

from app.connectors.address_guard import AddressGuard
from app.connectors.catalog import ConnectorCatalog
from app.connectors.native import sql_actions
from app.connectors.native.named_sql import NamedSql
from app.connectors.native.sql_drivers import Plain, SqlDriver, SqlResult
from app.engine.actions import ActionContext, ActionError


class Secrets:
    def __init__(self, secret: dict) -> None:
        self.secret = secret

    async def secret_for(self, *_a: Any, **_k: Any) -> dict:
        return self.secret


class OpenGuard(AddressGuard):
    async def check(self, host: str, port: int | None) -> None:  # tests use loopback
        return None


def context(secret: dict) -> ActionContext:
    return ActionContext("t", "r", "s", "c1", Secrets(secret))


def catalog(guard: AddressGuard | None = None) -> ConnectorCatalog:
    return ConnectorCatalog(httpx.AsyncClient(), guard=guard).load()


def action(connector: str, name: str, guard: AddressGuard | None = None):
    found = catalog(guard)
    manifest = found.get(connector)
    spec = manifest.test if name == "test" else manifest.actions[name]
    return found.action_for(manifest, name, spec)


def test_connectors_load_and_register() -> None:
    found = catalog()
    assert not found.problems
    for name in ("mysql", "postgresql", "sftp"):
        assert found.get(name).driver == name
    assert found.get("mysql").auth.secret_fields == ["username", "password", "host", "port", "database", "tls"]


def test_named_placeholders() -> None:
    sql, args = NamedSql("format").convert(
        "SELECT * FROM t WHERE a = :a AND n LIKE '50%' AND x = :b", {"a": 1, "b": [1]}
    )
    assert sql == "SELECT * FROM t WHERE a = %s AND n LIKE '50%%' AND x = %s" and args == [1, "[1]"]
    sql, args = NamedSql("dollar").convert("SELECT :a, :b, :a, ':a', d::int -- :c", {"a": 1, "b": "x"})
    assert sql == "SELECT $1, $2, $1, ':a', d::int -- :c" and args == [1, "x"]
    assert NamedSql("format").convert("SELECT 5 % 2", {}) == ("SELECT 5 % 2", [])
    with pytest.raises(ActionError, match=":who"):
        NamedSql("dollar").convert("SELECT :who", {})


def test_values_are_json_safe() -> None:
    assert Plain.of({"a": Decimal("1.50"), "b": b"hi", "c": {1, 2}}) == {"a": "1.50", "b": "aGk=", "c": [1, 2]}


class FakeDriver(SqlDriver):
    seen: list[tuple] = []

    async def run(self, sql: str, values: dict[str, Any], write: bool, max_rows: int) -> SqlResult:
        FakeDriver.seen.append((sql, values, write, max_rows))
        return SqlResult([{"id": 1}], False, affected=3)


async def test_sql_actions_use_the_driver(monkeypatch) -> None:
    monkeypatch.setitem(sql_actions.DRIVERS, "mysql", FakeDriver)
    login = {"host": "db.example.test", "port": "3306", "database": "d", "username": "u", "password": "p", "tls": "on"}
    query = action("mysql", "query", OpenGuard())
    assert await query.run(context(login), {"sql": "SELECT 1", "params": {"a": 1}, "limit": 50_000}) == {
        "value": [{"id": 1}],
        "count": 1,
        "truncated": False,
    }
    assert FakeDriver.seen[-1] == ("SELECT 1", {"a": 1}, False, 10000)  # read-only, capped
    done = await action("mysql", "execute", OpenGuard()).run(context(login), {"sql": "UPDATE t SET a = 1"})
    assert FakeDriver.seen[-1][2] is True and done["count"] == 1
    with pytest.raises(ActionError, match="needs: sql"):
        await query.run(context(login), {})
    with pytest.raises(ActionError, match="params must be an object"):
        await query.run(context(login), {"sql": "SELECT 1", "params": [1]})
    await action("mysql", "tables", OpenGuard()).run(context(login), {})
    assert "information_schema" in FakeDriver.seen[-1][0]


async def test_host_rules_apply() -> None:
    login = {"host": "127.0.0.1", "port": "3306", "database": "d", "username": "u", "password": "p", "tls": "off"}
    with pytest.raises(ActionError, match="isn't allowed"):
        await action("mysql", "query").run(context(login), {"sql": "SELECT 1"})


def test_fingerprint_is_not_checked_like_an_address() -> None:
    sftp = catalog().get("sftp")
    sftp.auth.check_settings({"host": "files.example.test", "port": "22", "fingerprint": "SHA256:ab+/c=="})
    with pytest.raises(ValueError):
        sftp.auth.check_settings({"host": "a/b", "port": "22", "fingerprint": "SHA256:x"})


@pytest.fixture
async def sftp_server(tmp_path: Path):
    key = asyncssh.generate_private_key("ssh-ed25519")

    class Server(asyncssh.SSHServer):
        def password_auth_supported(self) -> bool:
            return True

        def validate_password(self, username: str, password: str) -> bool:
            return (username, password) == ("soul", "pw")

    root = tmp_path / "root"
    root.mkdir()
    (root / "hello.txt").write_text("hi there")
    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=Server,
        server_host_keys=[key],
        sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(root)),
    )
    port = server.sockets[0].getsockname()[1]
    yield (
        {
            "host": "127.0.0.1",
            "port": str(port),
            "username": "soul",
            "password": "pw",
            "fingerprint": key.get_fingerprint("sha256"),
        },
        root,
    )
    server.close()
    await server.wait_closed()


async def test_sftp_round_trip(sftp_server) -> None:
    login, root = sftp_server
    run = lambda name, params: action("sftp", name, OpenGuard()).run(context(login), params)  # noqa: E731
    listed = await run("list", {"path": "/"})
    assert [i["name"] for i in listed["value"]] == ["hello.txt"] and listed["value"][0]["type"] == "file"
    assert (await run("read", {"path": "/hello.txt"}))["content"] == "hi there"
    assert (await run("write", {"path": "/out/a.txt", "content": "x", "make_folders": True}))["saved"]
    assert (root / "out" / "a.txt").read_text() == "x"
    await run("write", {"path": "/out/a.txt", "content": "y", "append": True})
    assert (root / "out" / "a.txt").read_text() == "xy"
    assert (await run("delete", {"path": "/out/a.txt"}))["deleted"]
    assert "signed in" in (await action("sftp", "test", OpenGuard()).run(context(login), {}))["value"]
    with pytest.raises(ActionError):
        await run("read", {"path": "/missing.txt"})


async def test_sftp_refuses_a_wrong_fingerprint_and_wrong_password(sftp_server) -> None:
    login, _ = sftp_server
    wrong = action("sftp", "list", OpenGuard())
    with pytest.raises(ActionError, match="SHA256:"):
        await wrong.run(context({**login, "fingerprint": "SHA256:unknown"}), {})
    with pytest.raises(ActionError, match="username or password"):
        await wrong.run(context({**login, "password": "bad"}), {})


def _url_login(name: str) -> dict | None:
    url = os.environ.get(name, "")
    if not url:
        return None
    u = urlsplit(url)
    return {
        "host": u.hostname,
        "port": str(u.port or ""),
        "database": u.path.lstrip("/"),
        "username": u.username,
        "password": u.password,
        "tls": "off",
    }


@pytest.mark.parametrize(
    "connector,variable", [("mysql", "SOUL_TEST_MYSQL_URL"), ("postgresql", "SOUL_TEST_POSTGRES_URL")]
)
async def test_real_database(connector: str, variable: str) -> None:
    login = _url_login(variable)
    if login is None:
        pytest.skip(f"{variable} is not set")
    run = lambda name, params: action(connector, name, OpenGuard()).run(context(login), params)  # noqa: E731
    assert (await run("query", {"sql": "SELECT :a AS a, 'x%' AS pct", "params": {"a": 7}}))["value"] == [
        {"a": 7, "pct": "x%"}
    ]
    with pytest.raises(ActionError):  # reads can't change anything
        await run("query", {"sql": "CREATE TABLE soul_native_probe (a int)"})
    assert (await run("test", {}))["value"]


# --- IMAP and SMTP ---


def test_mail_connectors_load() -> None:
    found = catalog()
    assert not found.problems
    assert found.get("imap").driver == "imap" and found.get("smtp").driver == "smtp"
    assert found.get("smtp").auth.secret_fields == ["username", "password", "host", "port", "tls", "from_address"]


def test_mail_connectors_are_a_mailbox_source() -> None:
    from app.engine.mailbox_actions import BOXES

    assert "imap" in BOXES


MAIL_LOGIN = {
    "host": "mail.example.test", "port": "587", "tls": "starttls", "username": "u", "password": "p",
    "from_address": "support@example.test",
}  # fmt: skip


def test_smtp_builds_a_safe_message() -> None:
    from app.connectors.native.smtp_actions import SmtpSend

    send = action("smtp", "send", OpenGuard())
    assert isinstance(send, SmtpSend)
    message = send._message(
        MAIL_LOGIN, {"to": "a@x.test, B <b@x.test>", "subject": "Hi", "text": "Hello", "html": "<b>Hello</b>"}
    )
    assert message["From"] == "support@example.test" and message["To"] == "a@x.test, b@x.test"
    assert message.is_multipart()
    with pytest.raises(ActionError, match="header"):  # line breaks can't add headers
        send._message(MAIL_LOGIN, {"to": "a@x.test", "subject": "Hi\nBcc: evil@x.test", "text": "x"})
    with pytest.raises(ActionError, match="isn't valid"):
        send._addresses("not-an-address", "to")


async def test_smtp_send_with_a_fake_server(monkeypatch) -> None:
    import smtplib

    sent: list = []

    class Fake:
        def __init__(self, *a: Any, **k: Any) -> None: ...
        def starttls(self, **k: Any) -> None: ...
        def login(self, user: str, password: str) -> None:
            if password != "p":
                raise smtplib.SMTPAuthenticationError(535, b"no")

        def send_message(self, message: Any, to_addrs: list[str]) -> dict:
            sent.append((message["From"], to_addrs))
            return {}

        def quit(self) -> None: ...

    monkeypatch.setattr(smtplib, "SMTP", Fake)
    run = action("smtp", "send", OpenGuard()).run
    done = await run(context(MAIL_LOGIN), {"to": "a@x.test", "cc": "c@x.test", "subject": "Hi", "text": "Hello"})
    assert done["sent"] == 2 and sent == [("support@example.test", ["a@x.test", "c@x.test"])]
    with pytest.raises(ActionError, match="user name or password"):
        await run(context({**MAIL_LOGIN, "password": "bad"}), {"to": "a@x.test", "subject": "Hi", "text": "x"})
    with pytest.raises(ActionError, match="at most 50"):
        await run(context(MAIL_LOGIN), {"to": ",".join(f"a{i}@x.test" for i in range(60)), "subject": "s", "text": "x"})


RAW = (
    b"From: Dana <dana@x.test>\r\nTo: support@example.test\r\nSubject: Help me\r\n"
    b"Date: Thu, 03 Dec 2026 10:00:00 +0000\r\n"
    b"Message-ID: <1@x.test>\r\nContent-Type: text/html\r\n\r\n<p>Hello</p><p>Please help</p>\r\n"
)


async def test_imap_list_and_read_with_a_fake_server(monkeypatch) -> None:
    import imaplib

    calls: list = []

    class Fake:
        def __init__(self, *a: Any, **k: Any) -> None: ...
        def login(self, user: str, password: str) -> tuple:
            return "OK", []

        def logout(self) -> None: ...
        def select(self, folder: str, readonly: bool = True) -> tuple:
            calls.append(("select", folder, readonly))
            return "OK", [b"3"]

        def uid(self, command: str, *args: Any) -> tuple:
            calls.append((command, *args))
            if command == "SEARCH":
                return "OK", [b"4 7"]
            if args[1].startswith("(BODY.PEEK[HEADER"):
                return "OK", [
                    (
                        b"1 (UID 4 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM)] {5}",
                        b"From: a@x.test\r\nSubject: Old\r\n\r\n",
                    ),
                    b")",
                    (
                        b"2 (UID 7 FLAGS () BODY[HEADER.FIELDS (FROM)] {5}",
                        b"From: Dana <dana@x.test>\r\nSubject: Help me\r\n\r\n",
                    ),
                    b")",
                ]
            if args[1].startswith("(BODY.PEEK[]"):
                return "OK", [(b"1 (UID 7 BODY[] {5}", RAW), b")"]
            return "OK", [b""]

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Fake)
    login = {"host": "imap.example.test", "port": "993", "tls": "ssl", "username": "u", "password": "p"}
    listed = await action("imap", "list", OpenGuard()).run(context(login), {"limit": 5, "subject_contains": "help"})
    assert [m["id"] for m in listed["value"]] == ["7"] and listed["value"][0]["unread"] is True
    read = await action("imap", "read", OpenGuard()).run(context(login), {"id": "7"})
    assert read["sender"].startswith("Dana") and "Please help" in read["text"] and "<p>" not in read["text"]
    assert ("select", '"INBOX"', True) in calls  # reading never opens for writing
    for bad in ("7; DELETE", "../x", ""):
        with pytest.raises(ActionError):
            await action("imap", "read", OpenGuard()).run(context(login), {"id": bad})
    with pytest.raises(ActionError, match="ASCII"):
        await action("imap", "list", OpenGuard()).run(context(login), {"folder": 'x" y'})
