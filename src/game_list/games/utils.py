"""Utility functions for the games application."""

import re
import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


def normalize_title(value: str) -> str:
    """Return a search-friendly version of a game title."""
    value = unicodedata.normalize("NFD", value)
    value = "".join(c for c in value if unicodedata.category(c) != "Mn")
    value = value.lower()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def is_same_title(title: str, candidates: Iterable[str | None]) -> bool:
    """Whether a title equals one of the candidates, ignoring case, accents and punctuation."""
    key = title_key(title)
    return bool(key) and any(key == title_key(candidate) for candidate in candidates if candidate)


def title_key(value: str) -> str:
    """Return the letters and digits of a title in any script, for telling whether two titles are the same.

    `normalize_title` drops everything that is not Latin, so on its own it takes two different titles that share only
    a number for the same one.
    """
    value = unicodedata.normalize("NFD", value.casefold())
    return " ".join("".join(c if c.isalnum() else " " for c in value if unicodedata.category(c) != "Mn").split())
