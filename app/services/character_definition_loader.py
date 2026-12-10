from dataclasses import dataclass, field, replace
from pathlib import Path
import re
from typing import Callable, Mapping, TypeVar

import yaml


_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_IMAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_LANGUAGE_PATTERN = re.compile(r"^[a-z]{2}$")
OPENING_LIMIT = 500


MIN_AGE = 18  # every character is an adult
MAX_AGE = 120
_SHORT_LIMIT = 60
_BIO_LIMIT = 600
_HIGHLIGHT_LIMIT = 40
_APPEARANCE_LIMIT = 500
MAX_HIGHLIGHTS = 5

# Files written before per-language text existed have no `default_language`;
# every one of them is Turkish. New files always declare it (Peligrosa is
# English-first: new characters use `default_language: en`).
LEGACY_DEFAULT_LANGUAGE = "tr"
# The shared fallback when a user's language is missing: English.
FALLBACK_LANGUAGE = "en"

# The card texts that can be written per language: either a plain value (in
# the default language) or a `{language: value}` mapping. Everything else
# (name, age, personality, system_prompt, appearance...) is language-neutral.
LOCALIZABLE_FIELDS = ("description", "city", "occupation", "bio", "highlights")

_T = TypeVar("_T")


def normalize_language(value: object) -> str | None:
    """'en-US', 'pt_BR' or ' EN ' -> 'en' / 'pt' / 'en'; anything else -> None."""
    if not isinstance(value, str):
        return None
    code = re.split(r"[-_]", value.strip().lower(), maxsplit=1)[0]
    return code if _LANGUAGE_PATTERN.fullmatch(code) else None


def language_chain(
    requested: object, default_language: str, available: tuple[str, ...] | list[str] = ()
) -> tuple[str, ...]:
    """Languages to try, in order: the requested one, English, the character's
    default language, then whatever else exists (sorted, so it is stable)."""
    chain: list[str] = []
    for code in (normalize_language(requested), FALLBACK_LANGUAGE, default_language, *sorted(available)):
        if code and code not in chain:
            chain.append(code)
    return tuple(chain)


def _pick(
    values: Mapping[str, _T] | None,
    chain: tuple[str, ...],
    current: _T,
    *,
    empty_is_a_value: bool = False,
) -> _T:
    """The first value along the chain, else `current`.

    Empty values count as missing (fall back), except when `empty_is_a_value`:
    an explicitly empty highlights list means "none in this language" and must
    not be replaced by another language's list.
    """
    if values:
        for code in chain:
            if code in values and (empty_is_a_value or values[code]):
                return values[code]
    return current


def _profile_in(
    age: int | None,
    localized: Mapping[str, Mapping[str, object]],
    base: "CharacterProfile | None",
    chain: tuple[str, ...],
) -> "CharacterProfile | None":
    """The profile with each text taken from the first language in `chain` that has it."""
    base = base or CharacterProfile()
    profile = CharacterProfile(
        age=age,
        city=_pick(localized.get("city"), chain, base.city),
        occupation=_pick(localized.get("occupation"), chain, base.occupation),
        bio=_pick(localized.get("bio"), chain, base.bio),
        highlights=_pick(
            localized.get("highlights"), chain, base.highlights, empty_is_a_value=True
        ),
    )
    return None if profile.is_empty else profile


@dataclass(frozen=True)
class CharacterProfile:
    """The facts shown on a character's card (and known to the character)."""

    age: int | None = None
    city: str = ""
    occupation: str = ""
    bio: str = ""  # a short life story
    highlights: tuple[str, ...] = ()  # a few key traits, one or two words each

    @property
    def is_empty(self) -> bool:
        return not (self.age or self.city or self.occupation or self.bio or self.highlights)


@dataclass(frozen=True)
class CharacterDefinition:
    """Static, platform-managed character data loaded from YAML."""

    name: str
    slug: str
    description: str
    personality: Mapping[str, tuple[str, ...]]
    system_prompt: str
    profile: CharacterProfile | None = None
    # How the character looks (hair, eyes, style...). Used only to draw her;
    # without it no picture can be made, so a face is never invented.
    appearance: str = ""
    # The id of this person at the image service (made once in its dashboard).
    # Without it, and without a stated adult age, no picture is made.
    image_character_id: str = ""
    # The first thing she says in a brand-new direct chat, per language ("tr",
    # "en"). Fixed text: nothing is generated, so it costs no AI call.
    opening_messages: Mapping[str, str] = field(default_factory=dict)
    # The language `description` and `profile` are written in (what the
    # database receives). Files without the key are legacy Turkish.
    default_language: str = LEGACY_DEFAULT_LANGUAGE
    # Every per-language card text: {"description": {"en": ..., "tr": ...},
    # "bio": {...}, ...}. Plain values are stored under `default_language`.
    # `description` and `profile` above always hold the default language, so
    # existing code keeps working unchanged.
    localized: Mapping[str, Mapping[str, object]] = field(default_factory=dict)

    @property
    def languages(self) -> tuple[str, ...]:
        """Every language the character has any text in (sorted)."""
        codes = {self.default_language, *self.opening_messages}
        for values in self.localized.values():
            codes.update(values)
        return tuple(sorted(codes))

    def for_language(self, language: object) -> "CharacterDefinition":
        """A copy whose card texts (description and profile) are in `language`.

        Each field falls back separately: requested language, English, the
        default language, then any other. Language-neutral parts (name,
        personality, system_prompt, appearance...) are untouched. Calling it
        on its own result is safe.
        """
        if not self.localized:
            return self
        chain = language_chain(language, self.default_language, self.languages)
        age = self.profile.age if self.profile else None
        return replace(
            self,
            description=_pick(self.localized.get("description"), chain, self.description),
            profile=_profile_in(age, self.localized, self.profile, chain),
        )

    def opening_message(self, language: object) -> str | None:
        """The opening line for `language` (same fallbacks), or None if there is none."""
        chain = language_chain(language, self.default_language, tuple(self.opening_messages))
        for code in chain:
            if self.opening_messages.get(code):
                return self.opening_messages[code]
        return None


class CharacterDefinitionLoader:
    """Loads one character definition from characters/<slug>.yaml.

    Missing files return None so existing database-backed characters keep
    working during the gradual migration to YAML. Invalid YAML is an error:
    silently falling back would hide a broken character definition.

    Languages: `description` and the profile texts (city, occupation, bio,
    highlights) are either a plain value or a `{language: value}` mapping.
    `default_language` (new characters: `en`) says which language the plain
    values and the database copy are in; a file with a mapping must declare it.
    Files without it are legacy Turkish. Name, age, personality, system_prompt,
    appearance and image_character_id are language-neutral and must stay plain.
    `CharacterDefinition.for_language(code)` picks the card texts for one user.
    """

    def __init__(self, characters_dir: Path | str | None = None):
        self.characters_dir = (
            Path(characters_dir)
            if characters_dir is not None
            else Path(__file__).resolve().parents[2] / "characters"
        )

    def load(self, slug: str) -> CharacterDefinition | None:
        if not isinstance(slug, str) or not _SLUG_PATTERN.fullmatch(slug):
            raise ValueError("Invalid character slug.")

        path = self.characters_dir / f"{slug}.yaml"
        if not path.is_file():
            return None

        try:
            with path.open("r", encoding="utf-8") as file:
                data = yaml.safe_load(file)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML for character '{slug}'.") from exc

        if not isinstance(data, dict):
            raise ValueError(f"Character definition '{slug}' must be a YAML mapping.")

        name = self._required_text(data, "name", slug)
        file_slug = self._required_text(data, "slug", slug)
        self._reject_mapping(data, "system_prompt", slug)
        self._reject_mapping(data, "appearance", slug)
        default_language = self._parse_default_language(data, slug)
        description_by_language = self._localized_field(
            data.get("description"),
            "description",
            slug,
            default_language,
            lambda value: self._string_value(value, "description", slug),
        )
        system_prompt = self._optional_text(data, "system_prompt", slug)
        personality = self._parse_personality(data.get("personality", {}), slug)

        if file_slug != slug:
            raise ValueError(
                f"Character slug mismatch: requested '{slug}', "
                f"but YAML declares '{file_slug}'."
            )

        parsed_profile = self._parse_profile(data.get("profile"), slug, default_language)
        age, profile_by_language = parsed_profile if parsed_profile else (None, {})
        localized: dict[str, Mapping[str, object]] = dict(profile_by_language)
        if description_by_language:
            localized["description"] = description_by_language
        profile = _profile_in(age, localized, None, (default_language,)) if parsed_profile else None
        appearance = self._profile_text(
            data.get("appearance"), "appearance", slug, _APPEARANCE_LIMIT
        )
        if appearance and (profile is None or profile.age is None):
            # Pictures are only drawn of adults: the age must be stated (18+
            # is enforced by the profile parser).
            raise ValueError(
                f"Character '{slug}' has an appearance but no profile age; "
                "pictures need a stated adult age."
            )

        image_character_id = self._image_character_id(data.get("image_character_id"), slug)
        if image_character_id and (profile is None or profile.age is None):
            raise ValueError(
                f"Character '{slug}' has an image_character_id but no profile age; "
                "pictures need a stated adult age."
            )

        return CharacterDefinition(
            name=name,
            slug=file_slug,
            description=description_by_language.get(default_language, ""),
            personality=personality,
            system_prompt=system_prompt,
            profile=profile,
            appearance=appearance,
            image_character_id=image_character_id,
            opening_messages=self._parse_opening_messages(data.get("opening_messages"), slug),
            default_language=default_language,
            localized=localized,
        )

    @staticmethod
    def _reject_mapping(data: dict, key: str, slug: str) -> None:
        if isinstance(data.get(key), dict):
            raise ValueError(
                f"Character '{slug}' field '{key}' is language-independent and "
                "cannot be written per language."
            )

    @classmethod
    def _parse_default_language(cls, data: dict, slug: str) -> str:
        value = data.get("default_language")
        if value is None:
            if cls._uses_per_language_text(data):
                raise ValueError(
                    f"Character '{slug}' has per-language text, so it must declare "
                    "'default_language' (new characters use 'en')."
                )
            return LEGACY_DEFAULT_LANGUAGE
        code = value.strip().lower() if isinstance(value, str) else ""
        if not _LANGUAGE_PATTERN.fullmatch(code):
            raise ValueError(
                f"Character '{slug}' default_language must be a two-letter language code."
            )
        return code

    @staticmethod
    def _uses_per_language_text(data: dict) -> bool:
        if isinstance(data.get("description"), dict):
            return True
        profile = data.get("profile")
        return isinstance(profile, dict) and any(
            isinstance(profile.get(key), dict) for key in LOCALIZABLE_FIELDS
        )

    @staticmethod
    def _localized_field(
        value: object,
        label: str,
        slug: str,
        default_language: str,
        parse_one: Callable[[object], _T],
        *,
        allow_empty: bool = False,
    ) -> dict[str, _T]:
        """A plain value (in the default language) or a {language: value} mapping.

        Mappings must include the default language, use two-letter keys and
        have no empty entries (leave a language out to fall back instead).
        With `allow_empty` (highlights) an explicit empty list is a real
        value: "this language has none". A null entry is still an error.
        """
        if not isinstance(value, dict):
            parsed = parse_one(value)
            return {default_language: parsed} if parsed else {}

        result: dict[str, _T] = {}
        for language, text in value.items():
            code = language.strip().lower() if isinstance(language, str) else ""
            if not _LANGUAGE_PATTERN.fullmatch(code):
                raise ValueError(
                    f"Character '{slug}' {label} keys must be two-letter language codes."
                )
            if code in result:
                raise ValueError(f"Character '{slug}' {label} lists language '{code}' twice.")
            if text is None:
                raise ValueError(
                    f"Character '{slug}' {label} '{code}' must not be empty; "
                    "leave the language out to fall back instead."
                )
            parsed = parse_one(text)
            if not parsed and not allow_empty:
                raise ValueError(
                    f"Character '{slug}' {label} '{code}' must not be empty; "
                    "leave the language out to fall back instead."
                )
            result[code] = parsed
        if default_language not in result:
            raise ValueError(
                f"Character '{slug}' {label} must include the default language "
                f"'{default_language}'."
            )
        return result

    @staticmethod
    def _parse_opening_messages(value: object, slug: str) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError(f"Character '{slug}' field 'opening_messages' must be a mapping.")

        parsed: dict[str, str] = {}
        for language, text in value.items():
            if not isinstance(language, str) or not _LANGUAGE_PATTERN.fullmatch(language.strip().lower()):
                raise ValueError(
                    f"Character '{slug}' opening_messages keys must be two-letter language codes."
                )
            if not isinstance(text, str) or not text.strip():
                raise ValueError(
                    f"Character '{slug}' opening message '{language}' must be a non-empty string."
                )
            text = text.strip()
            if len(text) > OPENING_LIMIT:
                raise ValueError(
                    f"Character '{slug}' opening message '{language}' is longer than {OPENING_LIMIT} characters."
                )
            parsed[language.strip().lower()] = text
        return parsed

    @staticmethod
    def _image_character_id(value: object, slug: str) -> str:
        if value is None or value == "":
            return ""
        if not isinstance(value, str) or not _IMAGE_ID_PATTERN.fullmatch(value.strip()):
            raise ValueError(
                f"Character '{slug}' image_character_id must be 8-64 letters, digits, - or _."
            )
        return value.strip()

    @staticmethod
    def _profile_text(value: object, key: str, slug: str, limit: int) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError(f"Character '{slug}' profile field '{key}' must be a string.")
        value = " ".join(value.split())
        if len(value) > limit:
            raise ValueError(
                f"Character '{slug}' profile field '{key}' is longer than {limit} characters."
            )
        return value

    @classmethod
    def _parse_profile(
        cls, value: object, slug: str, default_language: str = LEGACY_DEFAULT_LANGUAGE
    ) -> tuple[int | None, dict[str, dict[str, object]]] | None:
        """Optional `profile:` block: age, city, occupation, bio, highlights.

        Returns (age, per-language texts), or None when there is no block. City,
        occupation, bio and highlights may each be a plain value (in the default
        language) or a {language: value} mapping.

        Unknown keys are ignored (room to grow); wrong types, an age under 18
        and over-long texts are errors, like everything else in the file.
        """
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError(f"Character '{slug}' field 'profile' must be a mapping.")

        age = value.get("age")
        if age is not None:
            if isinstance(age, bool) or not isinstance(age, int) or not MIN_AGE <= age <= MAX_AGE:
                raise ValueError(
                    f"Character '{slug}' profile age must be a whole number from {MIN_AGE} to {MAX_AGE}."
                )

        def text(key: str, limit: int) -> Callable[[object], str]:
            return lambda item: cls._profile_text(item, key, slug, limit)

        def highlights(item: object) -> tuple[str, ...]:
            if item is None:
                item = []
            if (
                not isinstance(item, list)
                or len(item) > MAX_HIGHLIGHTS
                or not all(isinstance(entry, str) and entry.strip() for entry in item)
            ):
                raise ValueError(
                    f"Character '{slug}' profile highlights must be a list of at most "
                    f"{MAX_HIGHLIGHTS} non-empty strings."
                )
            return tuple(cls._profile_text(entry, "highlights", slug, _HIGHLIGHT_LIMIT) for entry in item)

        fields: dict[str, dict[str, object]] = {}
        for key, parse_one in (
            ("city", text("city", _SHORT_LIMIT)),
            ("occupation", text("occupation", _SHORT_LIMIT)),
            ("bio", text("bio", _BIO_LIMIT)),
            ("highlights", highlights),
        ):
            parsed = cls._localized_field(
                value.get(key, [] if key == "highlights" else None),
                f"profile {key}",
                slug,
                default_language,
                parse_one,
                allow_empty=key == "highlights",
            )
            if parsed:
                fields[key] = parsed
        return age, fields

    @staticmethod
    def _required_text(data: dict, key: str, slug: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Character '{slug}' requires a non-empty '{key}' field."
            )
        return value.strip()

    @staticmethod
    def _string_value(value: object, key: str, slug: str) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError(
                f"Character '{slug}' field '{key}' must be a string."
            )
        return value.strip()

    @classmethod
    def _optional_text(cls, data: dict, key: str, slug: str) -> str:
        return cls._string_value(data.get(key, ""), key, slug)

    @staticmethod
    def _parse_personality(value: object, slug: str) -> dict[str, tuple[str, ...]]:
        if not isinstance(value, dict):
            raise ValueError(
                f"Character '{slug}' field 'personality' must be a mapping."
            )

        parsed: dict[str, tuple[str, ...]] = {}
        for section, items in value.items():
            if not isinstance(section, str) or not section.strip():
                raise ValueError(
                    f"Character '{slug}' has an invalid personality section."
                )
            if _LANGUAGE_PATTERN.fullmatch(section.strip().lower()):
                raise ValueError(
                    f"Character '{slug}' personality section '{section}' looks like a "
                    "language code; personality is language-independent."
                )
            if not isinstance(items, list) or not all(
                isinstance(item, str) and item.strip() for item in items
            ):
                raise ValueError(
                    f"Character '{slug}' personality section '{section}' "
                    "must contain a list of non-empty strings."
                )
            parsed[section.strip()] = tuple(item.strip() for item in items)

        return parsed
