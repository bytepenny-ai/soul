"""Soul Guard servers for the gateway, set in Soul Cloud's System > Safety layer."""

from pydantic import BaseModel, Field


class GuardServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=8, max_length=300, pattern=r"^https?://")
    token: str = Field(min_length=8, max_length=300)


class GuardServersIn(BaseModel):
    servers: list[GuardServerIn] = Field(max_length=10)


class GuardServerOut(BaseModel):
    name: str
    url: str


class GuardServersOut(BaseModel):
    servers: list[GuardServerOut]
    from_env: bool  # SOUL_GUARD_SERVERS wins over the saved list
