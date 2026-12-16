"""Label names across ticket services. Zendesk tags and Jira labels have no spaces, so names use underscores there
("Status::In progress" -> "Status__In_progress") and are read back. Unknown names pass as they are."""

KNOWN = (
    "Status::New",
    "Status::In progress",
    "Status::Waiting for customer",
    "Status::Closed",
    "Action::Reply",
)


class LabelNames:
    @staticmethod
    def encode(label: str, lower: bool = False) -> str:
        written = label.strip().replace("::", "__").replace(" ", "_")
        return written.lower() if lower else written

    @classmethod
    def decode(cls, tag: str, lower: bool = False) -> str:
        return {cls.encode(k, lower): k for k in KNOWN}.get(tag, tag)

    @staticmethod
    def split(value: object) -> list[str]:
        """A list or comma text (from buttons or workflows) as a clean list."""
        parts = value if isinstance(value, list) else str(value or "").split(",")
        return [str(p).strip() for p in parts if str(p).strip()]
