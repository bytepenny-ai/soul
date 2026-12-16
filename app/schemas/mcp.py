"""Outside MCP servers' admin API. Tokens are write-only, like every secret."""

import re
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.domain.mcp import McpServer

NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
ADDRESS = re.compile(r"https?://\S+")


def plain_address(url: str) -> str:
    url = url.strip()
    if not ADDRESS.fullmatch(url) or len(url) > 500:
        raise ValueError(
            "The address must start with https:// (or http://) and have no spaces, like https://mcp.example.com/mcp"
        )
    return url


class McpServerIn(BaseModel):
    """Plain-word errors, shown to the person filling the form."""

    name: str
    url: str
    token: str = Field("", max_length=4000)  # optional: sent as a Bearer token

    @field_validator("name")
    @classmethod
    def _name(cls, name: str) -> str:
        name = name.strip()
        if not NAME.fullmatch(name):
            raise ValueError(
                "The name may use small letters, digits and _ only, start with a letter, and be up to 40 characters"
                " (like docs or my_tools): it becomes part of tool names"
            )
        return name

    @field_validator("url")
    @classmethod
    def _url(cls, url: str) -> str:
        return plain_address(url)


class McpEditIn(BaseModel):
    url: str
    token: str | None = Field(None, max_length=4000)  # None or "": keep the saved token

    @field_validator("url")
    @classmethod
    def _url(cls, url: str) -> str:
        return plain_address(url)


class McpTestIn(BaseModel):
    url: str
    token: str = Field("", max_length=4000)
    server_id: str | None = None  # testing a saved server: its token unless typed

    @field_validator("url")
    @classmethod
    def _url(cls, url: str) -> str:
        return plain_address(url)


class McpTestOut(BaseModel):
    ok: bool
    message: str
    tools: list[str] = []


class McpToolOut(BaseModel):
    name: str
    description: str
    read_only: bool
    hash: str  # first 12 characters of the pinned sha256


class McpServerOut(BaseModel):
    id: str
    name: str
    url: str
    status: str
    tools: list[McpToolOut]
    has_token: bool
    approved_by: str | None
    approved_at: datetime | None
    checked_at: datetime | None
    last_error: str | None

    @classmethod
    def of(cls, server: McpServer) -> "McpServerOut":
        tools = [
            McpToolOut(
                name=t["name"],
                description=t.get("description") or "",
                read_only=bool((t.get("annotations") or {}).get("readOnlyHint")),
                hash=t["hash"][:12],
            )
            for t in server.tools
        ]
        fields = {k: v for k, v in vars(server).items() if k in cls.model_fields and k != "tools"}
        return cls(**fields, tools=tools, has_token=bool(server.secret))


class McpCheckOut(BaseModel):
    """Live tools vs pinned: changed and removed block those tools; added ones aren't usable yet."""

    changed: list[str]
    removed: list[str]
    added: list[str]
    server: McpServerOut
