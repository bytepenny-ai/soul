"""Tokens an answer used, as OpenAI-style services report them (gateway.py meters with them)."""

import json


def usage_of(answer: dict) -> tuple[int, int]:
    usage = answer.get("usage") or {}
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


def usage_in_stream(chunk_text: str) -> tuple[int, int] | None:
    """The usage line of an OpenAI-style stream (last, with stream_options.include_usage)."""
    for line in chunk_text.splitlines():
        if line.startswith("data:") and '"usage"' in line:
            try:
                usage = json.loads(line[5:].strip()).get("usage")
            except ValueError:
                continue
            if usage:
                return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    return None
