"""Per-language character text: `default_language`, `{language: text}` fields,
`for_language()` and the fallback order.

The first block is the safety net for the old single-language files: the
fixtures are copies of every character file as it was before this feature, and
`_golden.json` is what the previous loader produced for them. They must keep
loading to exactly the same values.
"""

import dataclasses
import json
from pathlib import Path

import pytest

from app.services.character_definition_loader import (
    LEGACY_DEFAULT_LANGUAGE,
    CharacterDefinition,
    CharacterDefinitionLoader,
    CharacterProfile,
    language_chain,
    normalize_language,
)

FIXTURES = Path(__file__).parent / "fixtures" / "legacy_characters"
GOLDEN = json.loads((FIXTURES / "_golden.json").read_text(encoding="utf-8"))
REAL_CHARACTERS = Path(__file__).resolve().parents[1] / "characters"

NEUTRAL_KEYS = (
    "name",
    "slug",
    "personality",
    "system_prompt",
    "appearance",
    "image_character_id",
    "opening_messages",
)


def as_plain(definition: CharacterDefinition) -> dict:
    """The old fields of a definition, as the previous loader reported them."""
    data = dataclasses.asdict(definition)
    data.pop("default_language")
    data.pop("localized")
    return json.loads(json.dumps(data))


# ------------------------------------------------- old files keep working


@pytest.mark.parametrize("slug", sorted(GOLDEN))
def test_legacy_yaml_loads_exactly_as_before(slug):
    definition = CharacterDefinitionLoader(FIXTURES).load(slug)

    assert as_plain(definition) == GOLDEN[slug]
    assert definition.default_language == LEGACY_DEFAULT_LANGUAGE == "tr"


@pytest.mark.parametrize("slug", sorted(GOLDEN))
@pytest.mark.parametrize("language", ["tr", "en", "de", "pt-BR", None, "", "??"])
def test_legacy_yaml_is_the_same_in_every_language(slug, language):
    definition = CharacterDefinitionLoader(FIXTURES).load(slug)

    assert as_plain(definition.for_language(language)) == GOLDEN[slug]


def test_every_character_in_the_repo_loads_and_keeps_its_default_text():
    paths = sorted(REAL_CHARACTERS.glob("*.yaml"))
    assert paths

    for path in paths:
        definition = CharacterDefinitionLoader(REAL_CHARACTERS).load(path.stem)

        assert definition is not None
        # `description` and `profile` are always the default-language text,
        # which is what the database sync writes.
        for language in definition.languages:
            localized = definition.for_language(language)
            assert localized.name == definition.name
            assert localized.personality == definition.personality
            assert localized.system_prompt == definition.system_prompt
        assert definition.for_language(definition.default_language).description == definition.description


# ------------------------------------------------------------ test helper

BASE = """
name: Mira
slug: mira
default_language: en
personality:
  core_traits:
    - Curious
system_prompt: You are Mira.
"""

MULTI = (
    BASE
    + """
description:
  en: A calm editor.
  tr: Sakin bir editör.
profile:
  age: 27
  city:
    en: Izmir
    tr: İzmir
  occupation:
    en: Editor
    tr: Editör
  bio:
    en: Lives by the sea.
    tr: Deniz kenarında yaşar.
  highlights:
    en: [Curious, Calm]
    tr: [Meraklı, Sakin, Esprili]
opening_messages:
  en: Hi, I'm Mira.
  tr: Selam, ben Mira.
"""
)


def load(tmp_path, text):
    (tmp_path / "mira.yaml").write_text(text, encoding="utf-8")
    return CharacterDefinitionLoader(tmp_path).load("mira")


def load_error(tmp_path, text, match):
    with pytest.raises(ValueError, match=match):
        load(tmp_path, text)


# --------------------------------------------------------- per-language text


def test_default_language_text_is_what_the_old_fields_hold(tmp_path):
    definition = load(tmp_path, MULTI)

    assert definition.default_language == "en"
    # Unchanged public fields: sync and other readers get the default language.
    assert definition.description == "A calm editor."
    assert definition.profile == CharacterProfile(
        age=27, city="Izmir", occupation="Editor", bio="Lives by the sea.", highlights=("Curious", "Calm")
    )
    assert definition.languages == ("en", "tr")


def test_for_language_switches_card_text(tmp_path):
    turkish = load(tmp_path, MULTI).for_language("tr")

    assert turkish.description == "Sakin bir editör."
    assert turkish.profile.city == "İzmir"
    assert turkish.profile.bio == "Deniz kenarında yaşar."
    # Highlight lists are independent per language (three here, two in English).
    assert turkish.profile.highlights == ("Meraklı", "Sakin", "Esprili")
    assert turkish.profile.age == 27


def test_language_neutral_parts_never_change(tmp_path):
    definition = load(tmp_path, MULTI)
    turkish = definition.for_language("tr")

    for key in NEUTRAL_KEYS:
        assert getattr(turkish, key) == getattr(definition, key)


def test_unknown_language_falls_back_to_english(tmp_path):
    definition = load(tmp_path, MULTI)

    for language in ("de", "ru", "pt-BR", None, "", "??", 42):
        assert definition.for_language(language).description == "A calm editor."


def test_region_and_case_are_ignored(tmp_path):
    definition = load(tmp_path, MULTI)

    assert definition.for_language("TR").description == "Sakin bir editör."
    assert definition.for_language("tr-TR").description == "Sakin bir editör."
    assert definition.for_language("en_US").description == "A calm editor."


def test_each_field_falls_back_on_its_own(tmp_path):
    definition = load(
        tmp_path,
        BASE
        + """
description:
  en: A calm editor.
  tr: Sakin bir editör.
profile:
  age: 27
  bio:
    en: Lives by the sea.
  city:
    en: Izmir
    tr: İzmir
""",
    )

    turkish = definition.for_language("tr")
    assert turkish.description == "Sakin bir editör."
    assert turkish.profile.city == "İzmir"
    assert turkish.profile.bio == "Lives by the sea."  # no Turkish bio: English


def test_missing_english_falls_back_to_the_default_language(tmp_path):
    definition = load(
        tmp_path,
        """
name: Mira
slug: mira
default_language: tr
description:
  tr: Sakin bir editör.
  es: Una editora tranquila.
""",
    )

    assert definition.for_language("de").description == "Sakin bir editör."  # no en: default
    assert definition.for_language("es").description == "Una editora tranquila."


def test_a_new_language_needs_only_new_text_not_new_code(tmp_path):
    definition = load(
        tmp_path,
        MULTI.replace("  tr: Sakin bir editör.", "  tr: Sakin bir editör.\n  es: Una editora tranquila.")
        .replace("  tr: Selam, ben Mira.", "  tr: Selam, ben Mira.\n  es: Hola, soy Mira."),
    )

    assert definition.languages == ("en", "es", "tr")
    assert definition.for_language("es").description == "Una editora tranquila."
    assert definition.for_language("es-MX").description == "Una editora tranquila."
    assert definition.opening_message("es") == "Hola, soy Mira."
    # The fields without a Spanish text still work, in English.
    assert definition.for_language("es").profile.bio == "Lives by the sea."


def test_for_language_is_repeatable_and_does_not_change_the_original(tmp_path):
    definition = load(tmp_path, MULTI)
    turkish = definition.for_language("tr")

    assert turkish.for_language("tr") == turkish
    assert turkish.for_language("en") == definition.for_language("en") == definition
    assert definition.description == "A calm editor."  # frozen original untouched


def test_plain_values_with_english_default_are_english(tmp_path):
    definition = load(
        tmp_path,
        BASE + "description: A calm editor.\nprofile:\n  age: 30\n  city: Izmir\n",
    )

    assert definition.default_language == "en"
    assert definition.description == "A calm editor."
    assert definition.localized["description"] == {"en": "A calm editor."}
    assert definition.for_language("tr").description == "A calm editor."


def test_plain_and_mapping_values_can_be_mixed(tmp_path):
    definition = load(
        tmp_path,
        BASE + "description:\n  en: A calm editor.\n  tr: Sakin.\nprofile:\n  age: 30\n  city: Izmir\n",
    )

    assert definition.for_language("tr").description == "Sakin."
    assert definition.for_language("tr").profile.city == "Izmir"


def test_a_profile_with_only_an_age_stays_a_profile(tmp_path):
    definition = load(tmp_path, BASE + "profile:\n  age: 30\n")

    assert definition.profile == CharacterProfile(age=30)
    assert definition.for_language("tr").profile == CharacterProfile(age=30)


def test_no_profile_stays_none(tmp_path):
    assert load(tmp_path, BASE + "description: x\n").for_language("tr").profile is None


# ------------------------------------------------------------ opening lines


def test_opening_message_uses_the_same_fallbacks(tmp_path):
    definition = load(tmp_path, MULTI)

    assert definition.opening_message("tr") == "Selam, ben Mira."
    assert definition.opening_message("tr-TR") == "Selam, ben Mira."
    assert definition.opening_message("de") == "Hi, I'm Mira."
    assert definition.opening_message(None) == "Hi, I'm Mira."


def test_opening_message_without_english_uses_default_then_any(tmp_path):
    text = """
name: Mira
slug: mira
default_language: tr
opening_messages:
  tr: Selam.
  es: Hola.
"""
    definition = load(tmp_path, text)

    assert definition.opening_message("de") == "Selam."
    assert definition.opening_message("es") == "Hola."


def test_opening_message_is_none_when_there_are_none(tmp_path):
    assert load(tmp_path, BASE).opening_message("en") is None


# ------------------------------------------------ explicit empty highlights


def test_a_language_can_deliberately_have_no_highlights(tmp_path):
    definition = load(
        tmp_path,
        BASE + "profile:\n  age: 27\n  highlights:\n    en: []\n    tr: [Meraklı, Sakin, Esprili]\n",
    )

    assert definition.localized["highlights"] == {"en": (), "tr": ("Meraklı", "Sakin", "Esprili")}
    # The default-language profile is what the database sync and old code see.
    assert definition.profile == CharacterProfile(age=27)
    assert definition.profile.highlights == ()
    assert definition.for_language("tr").profile.highlights == ("Meraklı", "Sakin", "Esprili")
    assert definition.for_language("en").profile.highlights == ()
    # An explicit "none" must not be filled in from another language, and an
    # unknown language falls back to English, which has none.
    assert definition.for_language("de").profile.highlights == ()
    assert definition.for_language(None).profile.highlights == ()


def test_the_other_way_round_the_default_has_some_and_a_language_has_none(tmp_path):
    definition = load(
        tmp_path,
        BASE + "profile:\n  age: 27\n  highlights:\n    en: [Curious, Calm]\n    tr: []\n",
    )

    assert definition.for_language("en").profile.highlights == ("Curious", "Calm")
    assert definition.for_language("tr").profile.highlights == ()


def test_a_missing_language_still_falls_back_but_an_empty_one_does_not(tmp_path):
    definition = load(
        tmp_path,
        BASE
        + "profile:\n  age: 27\n  highlights:\n    en: [Curious]\n    tr: []\n    es: [Curiosa]\n",
    )

    assert definition.for_language("tr").profile.highlights == ()  # deliberate
    assert definition.for_language("es").profile.highlights == ("Curiosa",)
    assert definition.for_language("de").profile.highlights == ("Curious",)  # missing: English


def test_empty_highlights_in_every_language_is_allowed(tmp_path):
    definition = load(
        tmp_path,
        BASE + "profile:\n  age: 27\n  highlights:\n    en: []\n    tr: []\n",
    )

    assert definition.profile == CharacterProfile(age=27)
    assert definition.for_language("tr").profile == CharacterProfile(age=27)


def test_a_null_highlights_entry_is_still_an_error(tmp_path):
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 27\n  highlights:\n    en: [Curious]\n    tr:\n",
        "highlights 'tr' must not be empty",
    )


def test_the_default_language_must_still_be_present_for_highlights(tmp_path):
    # `[]` is how to say "none"; leaving the default out stays ambiguous.
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 27\n  highlights:\n    tr: [Meraklı]\n",
        "profile highlights must include the default language 'en'",
    )


def test_a_plain_empty_list_still_means_no_highlights(tmp_path):
    definition = load(tmp_path, BASE + "profile:\n  age: 27\n  highlights: []\n")

    assert "highlights" not in definition.localized
    assert definition.profile == CharacterProfile(age=27)


def test_text_fields_are_never_allowed_to_be_empty(tmp_path):
    for field in ("city", "occupation", "bio"):
        load_error(
            tmp_path,
            BASE + f"profile:\n  age: 27\n  {field}:\n    en: Hi\n    tr: ''\n",
            f"profile {field} 'tr' must not be empty",
        )


# --------------------------------------------------------------- the rules


def test_per_language_text_requires_a_declared_default_language(tmp_path):
    load_error(
        tmp_path,
        "name: Mira\nslug: mira\ndescription:\n  en: Hi.\n  tr: Selam.\n",
        "must declare 'default_language'",
    )
    load_error(
        tmp_path,
        "name: Mira\nslug: mira\nprofile:\n  age: 30\n  bio:\n    en: Hi.\n",
        "must declare 'default_language'",
    )


def test_old_files_need_no_default_language(tmp_path):
    definition = load(tmp_path, "name: Mira\nslug: mira\ndescription: Sakin.\n")

    assert definition.default_language == "tr"


@pytest.mark.parametrize("value", ["english", "e", "123", "", "[en]"])
def test_default_language_must_be_a_two_letter_code(tmp_path, value):
    load_error(
        tmp_path,
        f"name: Mira\nslug: mira\ndefault_language: {value!r}\ndescription: x\n",
        "default_language must be a two-letter",
    )


def test_mapping_must_include_the_default_language(tmp_path):
    load_error(
        tmp_path,
        BASE + "description:\n  tr: Sakin.\n",
        "description must include the default language 'en'",
    )
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 30\n  bio:\n    tr: Deniz.\n",
        "profile bio must include the default language 'en'",
    )


@pytest.mark.parametrize("key", ["english", "e", "123", "en-US"])
def test_mapping_keys_must_be_two_letter_codes(tmp_path, key):
    load_error(
        tmp_path,
        BASE + f"description:\n  en: Hi.\n  {key}: Hola.\n",
        "keys must be two-letter language codes",
    )


def test_a_language_cannot_be_listed_twice(tmp_path):
    load_error(
        tmp_path,
        BASE + "description:\n  en: Hi.\n  EN: Hello.\n",
        "lists language 'en' twice",
    )


@pytest.mark.parametrize("empty", ['""', "'   '", "null"])
def test_entries_cannot_be_empty(tmp_path, empty):
    load_error(
        tmp_path,
        BASE + f"description:\n  en: Hi.\n  tr: {empty}\n",
        "description 'tr' must not be empty",
    )


def test_wrong_value_types_are_errors(tmp_path):
    load_error(tmp_path, BASE + "description:\n  en: Hi.\n  tr: [a, b]\n", "must be a string")
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 30\n  bio:\n    en: Hi.\n    tr: 5\n",
        "profile field 'bio' must be a string",
    )
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 30\n  highlights:\n    en: [A]\n    tr: nope\n",
        "highlights must be a list",
    )


def test_limits_apply_to_every_language(tmp_path):
    long_bio = "x" * 601
    load_error(
        tmp_path,
        BASE + f"profile:\n  age: 30\n  bio:\n    en: Short.\n    tr: {long_bio}\n",
        "longer than 600",
    )
    load_error(
        tmp_path,
        BASE + "profile:\n  age: 30\n  highlights:\n    en: [a]\n    tr: [1, 2, 3, 4, 5, 6]\n".replace(
            "[1, 2, 3, 4, 5, 6]", "[a, b, c, d, e, f]"
        ),
        "at most 5",
    )
    load_error(
        tmp_path,
        BASE + f"profile:\n  age: 30\n  city:\n    en: Izmir\n    tr: {'x' * 61}\n",
        "longer than 60",
    )


def test_age_is_never_per_language(tmp_path):
    load_error(
        tmp_path,
        BASE + "profile:\n  age:\n    en: 30\n    tr: 31\n",
        "age must be a whole number",
    )


def test_appearance_stays_one_english_text(tmp_path):
    load_error(
        tmp_path,
        BASE
        + "profile:\n  age: 30\nappearance:\n  en: Long dark hair.\n  tr: Uzun koyu saç.\n",
        "'appearance' is language-independent",
    )
    # The plain form keeps working and is not stored per language.
    definition = load(tmp_path, BASE + "profile:\n  age: 30\nappearance: Long dark hair.\n")
    assert definition.appearance == "Long dark hair."
    assert "appearance" not in definition.localized
    assert definition.for_language("tr").appearance == "Long dark hair."


def test_system_prompt_stays_one_text(tmp_path):
    load_error(
        tmp_path,
        "name: Mira\nslug: mira\nsystem_prompt:\n  en: You are Mira.\n  tr: Sen Mira'sın.\n",
        "'system_prompt' is language-independent",
    )


def test_personality_cannot_be_keyed_by_language(tmp_path):
    load_error(
        tmp_path,
        "name: Mira\nslug: mira\npersonality:\n  en:\n    - Curious\n  tr:\n    - Meraklı\n",
        "looks like a language code",
    )


def test_pictures_still_need_an_adult_age(tmp_path):
    load_error(
        tmp_path,
        BASE + "description:\n  en: Hi.\nappearance: Long dark hair.\n",
        "appearance but no profile age",
    )


# -------------------------------------------------------- helper functions


def test_normalize_language():
    assert normalize_language("en") == "en"
    assert normalize_language(" TR ") == "tr"
    assert normalize_language("pt-BR") == "pt"
    assert normalize_language("zh_Hans") == "zh"
    for bad in (None, "", "e", "eng", "12", 5, "-"):
        assert normalize_language(bad) is None


def test_language_chain_order():
    assert language_chain("tr", "en", ["es", "tr", "en"]) == ("tr", "en", "es")
    assert language_chain("de", "tr", ["tr", "es"]) == ("de", "en", "tr", "es")
    assert language_chain(None, "tr", ["tr"]) == ("en", "tr")
    assert language_chain("EN-us", "en", ()) == ("en",)


def test_a_hand_built_definition_is_returned_as_is():
    definition = CharacterDefinition(
        name="Elena", slug="elena", description="Hi.", personality={}, system_prompt=""
    )

    assert definition.for_language("tr") is definition
    assert definition.languages == ("tr",)
    assert definition.opening_message("tr") is None
