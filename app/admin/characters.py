"""Read-only overview of the character files, for the admin panel.

Step 1 of the character studio: it only *looks* at `characters/*.yaml` through
the same loader the bot uses, so what the page calls valid is exactly what the
bot accepts. It writes nothing and shows no prompt text, no appearance text and
no provider ids (only whether one is set).
"""

from dataclasses import dataclass
from pathlib import Path

from app.services.character_definition_loader import CharacterDefinitionLoader

_AVATAR_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")  # keep in step with app/telegram/avatars.py


@dataclass(frozen=True)
class CharacterRow:
    slug: str
    name: str = ""
    age: int | None = None
    default_language: str = ""
    languages: tuple[str, ...] = ()
    has_avatar: bool = False
    has_image_id: bool = False
    has_appearance: bool = False
    error: str = ""  # empty = the bot can load this file

    @property
    def ok(self) -> bool:
        return not self.error


def collect_characters(characters_dir: Path | str | None = None) -> list[CharacterRow]:
    loader = CharacterDefinitionLoader(characters_dir)
    root = loader.characters_dir
    rows: list[CharacterRow] = []
    for path in sorted(root.glob("*.yaml")):
        slug = path.stem
        has_avatar = any((root / "avatars" / f"{slug}{ext}").is_file() for ext in _AVATAR_EXTENSIONS)
        try:
            definition = loader.load(slug)
        except ValueError as exc:
            rows.append(CharacterRow(slug=slug, has_avatar=has_avatar, error=str(exc)[:300]))
            continue
        if definition is None:  # cannot happen for an existing file, but never crash the page
            continue
        rows.append(
            CharacterRow(
                slug=slug,
                name=definition.name,
                age=definition.profile.age if definition.profile else None,
                default_language=definition.default_language,
                languages=definition.languages,
                has_avatar=has_avatar,
                has_image_id=bool(definition.image_character_id),
                has_appearance=bool(definition.appearance),
            )
        )
    return rows
