"""Personality (text style) and character (companion look) settings.

Every value is one of a fixed set of options. They change how the assistant writes and
how the character looks, never what it may do: the policy engine cannot import this
module (import-linter), and the style block is assembled from fixed text only.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

Style = Literal["professional", "research", "peer", "everyday", "minimal"]
Formality = Literal["sen", "siz"]
Length = Literal["short", "normal", "detailed"]
Humour = Literal["none", "light"]
HairStyle = Literal["buns", "braids", "tails", "bob"]
HairColor = Literal["#5a3825", "#2b1d14", "#8a4b2a", "#c9a063", "#1f1f24"]
Skin = Literal["#e8b98f", "#f3d2b3", "#c68a5e", "#8d5a3b"]
Playfulness = Literal["calm", "playful"]
Animation = Literal["full", "reduced", "off"]


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Personality(_Settings):
    style: Style = "everyday"
    formality: Formality = "sen"
    length: Length = "normal"
    humour: Humour = "light"
    greeting: bool = True


class Character(_Settings):
    hair_style: HairStyle = "buns"
    hair_color: HairColor = "#5a3825"
    skin: Skin = "#e8b98f"
    playfulness: Playfulness = "playful"
    animation: Animation = "full"
    bubbles: bool = True


def load_personality(raw: dict[str, Any] | None) -> Personality:
    """Stored settings, or the defaults if they are missing or no longer valid."""
    try:
        return Personality.model_validate(raw or {})
    except ValidationError:
        return Personality()


def load_character(raw: dict[str, Any] | None) -> Character:
    try:
        return Character.model_validate(raw or {})
    except ValidationError:
        return Character()
