"""Shared router dependencies."""

from fastapi import Request

from app.runtime import SoulRuntime


def runtime(request: Request) -> SoulRuntime:
    return request.app.state.soul
