"""Keeps workflow-given addresses away from this server and its cloud: loopback, link-local (cloud metadata),
multicast and reserved ranges are refused. Private networks are allowed unless SOUL_PRIVATE_URLS=block. Every
resolved address is checked. Admin-set addresses aren't."""

import asyncio
import ipaddress
import socket

from app.engine.actions import ActionError


class AddressGuard:
    def __init__(self, block_private: bool = False) -> None:
        self.block_private = block_private

    async def check(self, host: str, port: int | None) -> None:
        for address in await self._addresses(host, port):
            why = self.refused(address)
            if why:
                raise ActionError(f"The address {host} isn't allowed: it is {why}")

    def refused(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
        if address.is_loopback or address.is_unspecified:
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
