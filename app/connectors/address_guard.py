"""Keeps workflow-given addresses away from this server and its cloud: loopback, link-local (cloud metadata),
multicast and reserved ranges are refused. Private networks are allowed unless SOUL_PRIVATE_URLS=block. Every
resolved address is checked. Admin-set addresses aren't. As a request hook it also guards tenant-set AI provider
and MCP server addresses; there loopback stays allowed unless private ones are blocked (local models)."""

import asyncio
import ipaddress
import socket

import httpx

from app.engine.actions import ActionError

TENANT_ADDRESS = {"soul_tenant_address": True}  # httpx extensions marking a tenant-set address


class AddressRefused(httpx.RequestError):
    """A request hook refused the address; callers already turn httpx errors into plain messages."""


class AddressGuard:
    def __init__(self, block_private: bool = False, allow_loopback: bool = False) -> None:
        self.block_private = block_private
        self.allow_loopback = allow_loopback

    async def on_request(self, request: httpx.Request) -> None:
        """httpx request hook: checks the requests marked with TENANT_ADDRESS."""
        if not request.extensions.get("soul_tenant_address"):
            return
        try:
            await self.check(request.url.host, request.url.port)
        except ActionError as error:
            raise AddressRefused(str(error), request=request) from error

    async def check(self, host: str, port: int | None) -> None:
        for address in await self._addresses(host, port):
            why = self.refused(address)
            if why:
                raise ActionError(f"The address {host} isn't allowed: it is {why}")

    def refused(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
        if address.is_unspecified or (address.is_loopback and not self.allow_loopback):
            return "this server itself"
        if address.is_link_local:
            return "a link-local address (like the cloud's metadata service)"
        if address.is_multicast or address.is_reserved:
            return "a reserved address"
        if address.is_private and self.block_private:
            return "on a private network (SOUL_PRIVATE_URLS=block)"
        return ""

    @staticmethod
    async def _addresses(host: str, port: int | None) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        try:
            return [ipaddress.ip_address(host.strip("[]"))]
        except ValueError:
            pass
        try:
            found = await asyncio.get_running_loop().getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return []  # no such host: the request fails anyway
        return [ipaddress.ip_address(info[4][0].split("%")[0]) for info in found]
