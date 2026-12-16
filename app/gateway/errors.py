"""The gateway's refusals: an HTTP status and a plain reason."""


class GatewayRefused(Exception):
    """kind "blocked": Soul Guard flagged it. reply: set when the route answers those instead."""

    def __init__(self, status: int, message: str, kind: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.reply: str | None = None
