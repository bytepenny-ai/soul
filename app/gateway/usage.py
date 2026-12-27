"""Tokens an answer used, as OpenAI-style services report them (gateway.py meters with them)."""

import json


def usage_of(answer: dict) -> tuple[int, int]:
    usage = answer.get("usage") or {}
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


def usage_in_stream(chunk_text: str) -> tuple[int, int] | None:
    """The last usage line of an OpenAI-style stream: the total. Some services (Cloudflare) also count each piece."""
    found = None
    for line in chunk_text.splitlines():
        if line.startswith("data:") and '"usage"' in line:
            try:
                usage = json.loads(line[5:].strip()).get("usage")
            except ValueError:
                continue
            if usage:
                found = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    return found
