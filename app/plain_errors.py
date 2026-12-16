"""Errors in plain words for pAIring's readers. Pydantic's wording ("Field required [type=missing, ...]") becomes
"cron: this is needed"."""

from pydantic import ValidationError

PLAIN = {
    "missing": "this is needed",
    "string_type": "should be text",
    "int_parsing": "should be a whole number",
    "float_parsing": "should be a number",
    "bool_parsing": "should be yes or no (true or false)",
    "dict_type": 'should be an object, like {"name": "value"}',
    "list_type": 'should be a list, like ["a", "b"]',
    "greater_than_equal": "is too small",
    "less_than_equal": "is too big",
    "string_too_short": "is too short",
    "string_too_long": "is too long",
    "extra_forbidden": "isn't a setting here",
}


def plain(error: Exception) -> str:
    """Any error as one sentence; a ValidationError as "field: problem" each."""
    if not isinstance(error, ValidationError):
        return str(error)
    parts = []
    for problem in error.errors(include_url=False):
        where = ".".join(str(p) for p in problem.get("loc", ()) if p != "__root__")
        message = PLAIN.get(problem.get("type", ""), str(problem.get("msg", "")).removeprefix("Value error, "))
        parts.append(f"{where}: {message}" if where else message)
    return "; ".join(parts) or "Not valid"
