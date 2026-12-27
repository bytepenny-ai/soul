"""A route's Thinking setting as request fields. Every service names it differently and some models refuse a form, so
each has a list of forms, tried in order; the one a model accepts is remembered. The last form is always {}: the
model's own way. A caller's own thinking fields win over the route's setting."""

from app.domain.gateway import ModelRoute

CALLER_FIELDS = ("chat_template_kwargs", "reasoning_effort", "reasoning", "thinking", "think", "enable_thinking")
REFUSAL_WORDS = ("think", "reasoning", "effort", "chat_template_kwargs", "output_config")

EFFORT_OFF = [{"reasoning_effort": level} for level in ("none", "minimal", "low")]
EFFORT_HOSTS = ("api.openai.com", ".openai.azure.com", "generativelanguage.googleapis.com", "api.x.ai", "api.groq.com")
EFFORT_MODELS = ("gpt-oss",)  # wherever they run


class ThinkingForms:
    """The forms for one request, off or on."""

    @classmethod
    def openai(cls, route: ModelRoute, body: dict) -> list[dict]:
        if any(name in body for name in CALLER_FIELDS):
            return [{}]
        if "openrouter.ai" in route.base_url:
            return [{"reasoning": {"enabled": route.thinking}}, {}]
        if any(h in route.base_url for h in EFFORT_HOSTS) or any(m in route.model.lower() for m in EFFORT_MODELS):
            return [{}] if route.thinking else [*EFFORT_OFF, {}]  # these think unless told not to
        switch = {"chat_template_kwargs": {"enable_thinking": route.thinking}}
        if route.keeps_data_local:
            switch["think"] = route.thinking  # Matricxon's name for it
        return [switch, {}]

    @classmethod
    def anthropic(cls, route: ModelRoute, body: dict) -> list[dict]:
        if cls.wanted(route, body):
            return [{"thinking": {"type": "adaptive"}}, {}]
        low = {"output_config": {"effort": "low"}}  # the newest models always think: as little as possible
        if body.get("tools"):
            return [low, {}]  # with thinking disabled, some models write tool calls as text
        return [{"thinking": {"type": "disabled"}}, {"thinking": {"type": "between_tools"}}, low, {}]

    @staticmethod
    def wanted(route: ModelRoute, body: dict) -> bool:
        """On or off for services with their own request format: the caller's OpenAI-style field, else the route."""
        switch = body.get("chat_template_kwargs")
        if isinstance(switch, dict) and isinstance(switch.get("enable_thinking"), bool):
            return switch["enable_thinking"]
        if effort := body.get("reasoning_effort"):
            return effort not in ("none", "minimal", "low")
        return route.thinking


class ThinkingChoice:
    """Goes through the forms for one call: use `fields`, on a refusal `step_down`, on success `worked`."""

    remembered: dict[tuple, int] = {}  # (address, model, forms) -> the form that worked

    def __init__(self, route: ModelRoute, forms: list[dict]) -> None:
        self.forms = forms
        self.key = (route.base_url, route.model, repr(forms))
        self.at = self.remembered.get(self.key, 0)

    @property
    def fields(self) -> dict:
        return self.forms[self.at]

    def step_down(self, refusal: str) -> bool:
        """True when the refusal is about this form and another is left to try."""
        if not self.fields or not any(word in refusal.lower() for word in REFUSAL_WORDS):
            return False
        self.at += 1
        return True

    def worked(self) -> None:
        self.remembered[self.key] = self.at
