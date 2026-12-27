"""The AI services a provider key can be for: each asks its own fields and knows its address, so a route needs only
the key and a model. Fields are secret (sealed) or plain (also in meta). base_url may hold {field}.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProviderField:
    name: str
    label: str
    secret: bool = False
    default: str = ""
    placeholder: str = ""


BASIC = ("temperature", "top_p", "max_tokens")
PENALTIES = ("presence_penalty", "frequency_penalty")
COMMON = (*BASIC, *PENALTIES, "seed")
ALL_SETTINGS = ("temperature", "top_p", "top_k", "repeat_penalty", *PENALTIES, "max_tokens", "seed")


@dataclass(frozen=True)
class ProviderType:
    id: str
    title: str
    kind: str  # openai_compatible, anthropic or azure_openai
    base_url: str
    fields: tuple[ProviderField, ...] = field(default_factory=tuple)
    note: str = ""
    models_url: str = ""  # model list address when not {base_url}/models
    settings: tuple[str, ...] = COMMON  # the AI settings it takes (route_settings.py); a model may take fewer
    max_temperature: float = 2.0
    length_field: str = "max_tokens"
    repeat_fields: tuple[str, ...] = ("repetition_penalty",)

    def address(self, values: dict) -> str:
        return self._format(self.base_url, values)

    def models_address(self, values: dict) -> str:
        return self._format(self.models_url, values) if self.models_url else ""

    def _format(self, template: str, values: dict) -> str:
        return template.format(**{f.name: values.get(f.name, f.default) for f in self.fields}).rstrip("/")


API_KEY = ProviderField("api_key", "API key", secret=True)

PROVIDER_TYPES: dict[str, ProviderType] = {
    t.id: t
    for t in (
        ProviderType(
            "openai",
            "OpenAI",
            "openai_compatible",
            "https://api.openai.com/v1",
            (API_KEY,),
            length_field="max_completion_tokens",
        ),
        ProviderType(
            "anthropic",
            "Anthropic (Claude)",
            "anthropic",
            "https://api.anthropic.com/v1",
            (API_KEY,),
            settings=(*BASIC, "top_k"),
            max_temperature=1.0,
        ),
        ProviderType(
            "gemini",
            "Google Gemini",
            "openai_compatible",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            (API_KEY,),
            "A key from Google AI Studio.",
            settings=(*BASIC, *PENALTIES),
        ),
        ProviderType(
            "azure_openai",
            "Azure OpenAI",
            "azure_openai",
            "{endpoint}",
            (
                ProviderField("endpoint", "Endpoint", placeholder="https://my-resource.openai.azure.com"),
                ProviderField("api_version", "API version", default="2024-10-21"),
                API_KEY,
            ),
            "The endpoint from the Azure portal (Keys and Endpoint). A route's model is the deployment name.",
            length_field="max_completion_tokens",
        ),
        ProviderType(
            "openrouter",
            "OpenRouter",
            "openai_compatible",
            "https://openrouter.ai/api/v1",
            (API_KEY,),
            settings=ALL_SETTINGS,
        ),
        ProviderType(
            "groq", "Groq", "openai_compatible", "https://api.groq.com/openai/v1", (API_KEY,), settings=(*BASIC, "seed")
        ),
        ProviderType(
            "mistral",
            "Mistral",
            "openai_compatible",
            "https://api.mistral.ai/v1",
            (API_KEY,),
            settings=(*BASIC, *PENALTIES),
            max_temperature=1.5,
        ),
        ProviderType(
            "deepseek",
            "DeepSeek",
            "openai_compatible",
            "https://api.deepseek.com/v1",
            (API_KEY,),
            settings=(*BASIC, *PENALTIES),
        ),
        ProviderType(
            "together",
            "Together AI",
            "openai_compatible",
            "https://api.together.xyz/v1",
            (API_KEY,),
            settings=ALL_SETTINGS,
        ),
        ProviderType("xai", "xAI (Grok)", "openai_compatible", "https://api.x.ai/v1", (API_KEY,)),
        ProviderType("nvidia", "NVIDIA NIM", "openai_compatible", "https://integrate.api.nvidia.com/v1", (API_KEY,)),
        ProviderType(
            "digitalocean",
            "DigitalOcean Serverless Inference",
            "openai_compatible",
            "https://inference.do-ai.run/v1",
            (API_KEY,),
        ),
        ProviderType(
            "cohere",
            "Cohere",
            "openai_compatible",
            "https://api.cohere.ai/compatibility/v1",
            (API_KEY,),
            max_temperature=1.0,
        ),
        ProviderType(
            "cloudflare",
            "Cloudflare Workers AI",
            "openai_compatible",
            "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
            (ProviderField("account_id", "Account ID"), ProviderField("api_key", "API token", secret=True)),
            # no OpenAI-style model list: Workers AI's search lists them
            models_url="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/models/search?per_page=200",
            settings=ALL_SETTINGS,
        ),
        ProviderType(
            "matricxon",
            "Matricxon",
            "openai_compatible",
            "{address}/v1",
            (ProviderField("address", "Address", placeholder="http://node:8420"), API_KEY),
            "The Matricxon models sync adds its own key; add one here only for a Matricxon pAIring doesn't manage.",
            settings=ALL_SETTINGS,
            repeat_fields=("repeat_penalty",),
        ),
        ProviderType(
            "custom",
            "Other (OpenAI-compatible)",
            "openai_compatible",
            "{address}",
            (
                ProviderField("address", "Base address", placeholder="https://host/v1"),
                ProviderField("api_key", "API key (if it needs one)", secret=True),
            ),
            "vLLM, llama.cpp, LM Studio, Ollama's /v1 or any OpenAI-compatible server.",
            settings=ALL_SETTINGS,
            repeat_fields=("repeat_penalty", "repetition_penalty"),  # llama.cpp's name and vLLM's
        ),
    )
}
