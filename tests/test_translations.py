"""Check that every translation matches the English source."""

import json
from pathlib import Path
import re

import pytest
import yaml

TRANSLATIONS = Path(__file__).parent.parent / "custom_components/elero/translations"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    """Return the strings of a translation file keyed by their dotted path."""
    flat = {}
    for key, value in data.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def _load(name: str) -> dict[str, str]:
    return _flatten(json.loads((TRANSLATIONS / name).read_text(encoding="utf-8")))


LANGUAGES = sorted(p.name for p in TRANSLATIONS.glob("*.json") if p.name != "en.json")
# Translations that must cover every English string. The others (hu.json only
# translates the state sensor) fall back to English for the missing ones.
COMPLETE = ["de.json", "fr.json"]


def test_french_translation_exists() -> None:
    """The French translation is shipped."""
    assert "fr.json" in LANGUAGES


@pytest.mark.parametrize("name", LANGUAGES)
def test_translation_matches_english(name: str) -> None:
    """A translation has only keys of en.json, with the same placeholders."""
    english = _load("en.json")
    other = _load(name)

    assert sorted(set(other) - set(english)) == [], "unknown keys"
    for key, text in other.items():
        assert set(PLACEHOLDER.findall(text)) == set(
            PLACEHOLDER.findall(english[key])
        ), key
        assert text.strip(), key


@pytest.mark.parametrize("name", COMPLETE)
def test_translation_is_complete(name: str) -> None:
    """The complete translations have every key of en.json."""
    english = _load("en.json")
    other = _load(name)

    assert sorted(set(english) - set(other)) == [], "missing keys"


def test_services_are_translated() -> None:
    """Every action and field in services.yaml has an English name."""
    services = yaml.safe_load(
        (TRANSLATIONS.parent / "services.yaml").read_text(encoding="utf-8")
    )
    english = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    for service, spec in services.items():
        texts = english["services"][service]
        assert texts["name"]
        assert set(texts["fields"]) == set(spec["fields"])
