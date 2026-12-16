"""The CRM's tables and field rules, the same in every store: contacts, deals, notes and prospects. A deal copies its
contact's name, email and company. Values are cleaned here."""

import re
from datetime import date
from typing import Any

from app.engine.actions import ActionError

STAGES = ("New", "Contacted", "Proposal", "Won", "Lost")
OPEN_STAGES = STAGES[:3]
KINDS = ("note", "email", "email_in", "ai", "stage", "lead", "prospect")  # what a timeline line is
PROSPECT_STATES = ("New", "Approved", "Not a fit", "In pipeline")
CONTACT_STATUSES = ("active", "do_not_contact")  # do_not_contact: no emails at all
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_TEXT, MAX_NOTE = 500, 4000

FIELDS: dict[str, dict[str, str]] = {  # table -> field -> type
    "contacts": {
        "name": "text",
        "email": "email",
        "phone": "text",
        "company": "text",
        "source": "text",
        "tags": "tags",
        "language": "text",
        "status": "status",
        "last_contact_at": "text",
        "origin": "text",  # where the address was found
    },  # fmt: skip
    "deals": {
        "contact_id": "text",
        "contact_name": "text",
        "contact_email": "email",
        "company": "text",
        "title": "text",
        "amount": "number",
        "stage": "stage",
        "follow_up": "day",
        "source": "text",
        "closed_at": "text",
        "sequence_step": "number",  # sequence follow-ups sent
        "sequence_next": "day",  # next send; empty: no sequence
    },  # fmt: skip
    "notes": {"contact_id": "text", "deal_id": "text", "kind": "kind", "text": "note", "by": "text"},
    "prospects": {
        "company": "text",
        "website": "site",
        "contact": "text",
        "role": "text",
        "email": "email",
        "phone": "text",
        "source": "text",  # the page it was found on
        "fit": "number",  # 0-100 match to the ideal customer
        "why": "note",
        "state": "pstate",
        "email_check": "text",  # an email checking service's answer
        "deal_id": "text",  # once moved to the pipeline
    },  # fmt: skip
}
DEFAULTS: dict[str, dict[str, Any]] = {  # new records have every field
    "contacts": {"status": "active", "tags": []},
    "deals": {"stage": "New", "amount": 0, "follow_up": "", "sequence_step": 0},
    "notes": {"kind": "note", "by": ""},
    "prospects": {"state": "New", "fit": 0},
}
for _table, _fields in FIELDS.items():
    for _name in _fields:
        DEFAULTS[_table].setdefault(_name, "")


class CrmFields:
    @staticmethod
    def table(name: Any) -> str:
        if name not in FIELDS:
            raise ActionError(f"The table is {', '.join(FIELDS)}")
        return str(name)

    @classmethod
    def clean(cls, table: str, fields: Any, whole: bool) -> dict[str, Any]:
        """whole: a new record (defaults added); else only the given fields, for a change."""
        if not isinstance(fields, dict):
            raise ActionError("fields is an object, like {name: ..., email: ...}")
        known = FIELDS[table]
        unknown = [k for k in fields if k not in known]
        if unknown:
            raise ActionError(f"{table} have no field {', '.join(unknown)} (they have {', '.join(known)})")
        found = {k: cls._value(k, known[k], v) for k, v in fields.items()}
        made = {**(DEFAULTS[table] if whole else {}), **found}
        if whole and table == "deals" and not made.get("title"):  # a deal is named after its contact
            made["title"] = made.get("company") or made.get("contact_name") or "New deal"
        return made

    @staticmethod
    def _value(name: str, kind: str, value: Any) -> Any:
        if kind == "tags":
            parts = value if isinstance(value, list) else str(value or "").split(",")
            return [str(p).strip()[:60] for p in parts if str(p).strip()][:20]
        if kind == "number":
            try:
                number = float(str(value).replace(",", "").replace("%", "").strip() or 0)
            except ValueError as error:
                raise ActionError(f"{name} is a number") from error
            if number < 0 or number > 1e12 or (name == "fit" and number > 100):
                raise ActionError(f"{name} must be between 0 and {100 if name == 'fit' else 'a trillion'}")
            return int(number) if number == int(number) else round(number, 2)
        text = "" if value is None else str(value).strip()
        if kind == "stage" and text not in STAGES:
            raise ActionError(f"{name} is one of {', '.join(STAGES)}")
        if kind == "status" and not text:
            text = "active"
        allowed = {"kind": KINDS, "pstate": PROSPECT_STATES, "status": CONTACT_STATUSES}.get(kind)
        if allowed and text not in allowed:
            raise ActionError(f"{name} is one of {', '.join(allowed)}")
        if kind == "day" and text:
            if not DAY.fullmatch(text):
                raise ActionError(f"{name} is a date like 2026-12-31")
            try:
                date.fromisoformat(text)
            except ValueError as error:
                raise ActionError(f"{name} is not a real date") from error
        if kind == "email":
            text = text.lower()
        if kind == "site":  # one form of a website, to find the company again: acme.com
            text = re.sub(r"^(https?://)?(www\.)?", "", text.lower()).split("/")[0].split("?")[0]
        return text[: (MAX_NOTE if kind == "note" else MAX_TEXT)]
