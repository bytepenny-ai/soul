"""A route's newest-message limit (max_prompt_tokens), estimated without a tokenizer: ~4 Latin characters a token,
2.5 for other alphabets, one per CJK character."""

from typing import Any


class PromptSize:
    @staticmethod
    def tokens(text: str) -> int:
        weights = (1.0 if ord(c) >= 0x2E80 else 0.4 if ord(c) >= 0x0370 else 0.25 for c in text if not c.isspace())
        return round(sum(weights) + text.count(" ") * 0.1)

    @classmethod
    def newest(cls, messages: list[dict[str, Any]]) -> int:
        """The newest user message, in about tokens."""
        for message in reversed(messages):
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, list):
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            return cls.tokens(content) if isinstance(content, str) else 0
        return 0
