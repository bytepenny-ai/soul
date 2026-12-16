"""The AI helper's knowledge: guide.md, sent with every question, and recipes.md, one use case per "## " section,
searched for the closest (RAG). Connectors come live from /api/connectors."""

from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent


@dataclass
class Recipe:
    title: str
    text: str


class HelperKnowledge:
    def __init__(self, folder: Path = HERE) -> None:
        self.guide = (folder / "guide.md").read_text(encoding="utf-8")
        self.recipes = self._split((folder / "recipes.md").read_text(encoding="utf-8"))

    @staticmethod
    def _split(text: str) -> list[Recipe]:
        recipes = []
        for part in text.split("\n## ")[1:]:
            title, _, body = part.partition("\n")
            recipes.append(Recipe(title.strip(), body.strip()))
        return recipes
