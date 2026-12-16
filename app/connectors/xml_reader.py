"""An XML answer (AWS) read like JSON (read_as: xml): text elements become text, others dicts by tag; "item"/"member"
children and repeated tags become lists. The root tag is dropped."""

from typing import Any
from xml.etree import ElementTree

LIST_ITEMS = {"item", "member"}


class XmlReader:
    @classmethod
    def read(cls, text: str) -> Any:
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError as error:
            raise ValueError(f"The answer isn't readable XML: {error}") from error
        return cls._value(root)

    @staticmethod
    def _tag(element: ElementTree.Element) -> str:
        return element.tag.rsplit("}", 1)[-1]  # {namespace}instanceId -> instanceId

    @classmethod
    def _value(cls, element: ElementTree.Element) -> Any:
        children = list(element)
        if not children:  # empty AWS lists are empty lists, not text
            text = (element.text or "").strip()
            return [] if not text and cls._tag(element).endswith("Set") else text
        tags = [cls._tag(child) for child in children]
        if set(tags) <= LIST_ITEMS:
            return [cls._value(child) for child in children]
        grouped: dict[str, list[Any]] = {}
        for tag, child in zip(tags, children, strict=True):
            grouped.setdefault(tag, []).append(cls._value(child))
        return {tag: values[0] if len(values) == 1 else values for tag, values in grouped.items()}
