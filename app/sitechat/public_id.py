"""A chat system's public ids, made at first deploy and kept: public_id (<tenant>.<secret>), sent by website widgets or
naming a WhatsApp webhook address, and the WhatsApp verify_token for Meta's check."""

from secrets import token_urlsafe

from app.domain.deployments import Deployment

NEEDS_VERIFY_TOKEN = ("whatsapp_agent",)


def public_ids(tenant: str, template: str, current: Deployment | None) -> dict[str, str]:
    kept = current.resources if current else {}
    ids = {"public_id": kept.get("public_id") or f"{tenant}.{token_urlsafe(18)}"}
    if template in NEEDS_VERIFY_TOKEN:
        ids["verify_token"] = kept.get("verify_token") or token_urlsafe(24)
    return ids
