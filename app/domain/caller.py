"""Who a call is for: the user pAIring acts for (security.py reads it)."""

from dataclasses import dataclass

ROLES = ("admin", "builder", "user")


@dataclass(frozen=True)
class Caller:
    user_id: str | None
    name: str
    role: str
    groups: tuple[str, ...] = ()  # pAIring group ids

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def builds(self) -> bool:
        """Admins and builders make workflows, connections and triggers."""
        return self.role in ("admin", "builder")

    def in_any(self, groups: list[str] | None) -> bool:
        """True when groups is empty (everyone) or shares one with the caller. Admins see all."""
        return not groups or self.is_admin or bool(set(groups) & set(self.groups))
