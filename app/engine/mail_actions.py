"""mail.language (the language for this person) and mail.compose (subject and text, {words} filled from the form
and `extra`). Language: the form's `language`, else the system default."""

from typing import Any

from app.engine.actions import Action, ActionContext, ActionError
from app.usecases.mail_templates import MailError, MailTemplates


class _MailAction(Action):
    def __init__(self, mail: MailTemplates) -> None:
        self.mail = mail

    @staticmethod
    def _vars(params: dict[str, Any]) -> dict[str, Any]:
        """The form's fields with `extra` over them; plain values only."""
        given, extra = params.get("vars"), params.get("extra")
        merged = {**(given if isinstance(given, dict) else {}), **(extra if isinstance(extra, dict) else {})}
        if not all(isinstance(k, str) for k in merged):
            raise ActionError("vars and extra must be objects of plain values")
        return {k: v for k, v in merged.items() if isinstance(v, (str, int, float))}

    def _langs(self, params: dict[str, Any], values: dict[str, Any]) -> list[str]:
        default = self.mail.language(params.get("default_lang"))
        wanted = self.mail.language(params.get("prefer_lang") or params.get("lang") or values.get("language"), "")
        return [wanted, default]

    def _active(self, params: dict[str, Any]) -> set[str]:
        """Languages whose shipped wording may be used: main, second and English."""
        second = self.mail.language(params.get("second_lang"), "")
        return {self.mail.language(params.get("default_lang")), "en", *([second] if second else [])}


class MailLanguageAction(_MailAction):
    key, title = "mail.language", "Choose the language of an email"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        wanted, default = self._langs(params, self._vars(params))
        return {"lang": wanted or default}


class MailComposeAction(_MailAction):
    key, title = (
        "mail.compose",
        "Write an email from its wording: subject, text and html (see rich, direction, prefer_lang)",
    )

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        system, email = params.get("system"), params.get("email")
        if not isinstance(system, str) or not isinstance(email, str):
            raise ActionError("mail.compose needs system and email")
        values = self._vars(params)
        try:
            langs, active = self._langs(params, values), self._active(params)
            return await self.mail.compose(
                context.tenant_id, system, email, langs, values, active,
                rich=str(params.get("rich") or ""), direction=str(params.get("direction") or ""),
            )  # fmt: skip
        except MailError as error:
            raise ActionError(f"mail.compose: {error}") from error
