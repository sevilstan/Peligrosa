"""The gallery card and the chat greeting follow the user's language.

Texts that are not shown to a user (group context, prompts, the database sync)
keep using the character's default language: `present()` without a language is
exactly what it was before.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import Character, Message
from app.services import character_gallery_service
from app.services.character_definition_loader import CharacterDefinitionLoader, CharacterProfile
from app.services.character_gallery_service import CharacterGalleryService
from app.services.chat_session_service import ChatSessionService
from app.telegram.slides import build_caption
from app.telegram.keyboards import NEW_PREFIX, OPEN_PREFIX
from tests.telegram_harness import Harness, add_characters, callback_update, message_update
from tests.test_conversation_engine import ScriptedProvider

EN_DEFAULT = """
name: Mira
slug: mira
default_language: en
description:
  en: A calm editor.
  tr: Sakin bir editör.
profile:
  age: 27
  city: { en: Izmir, tr: İzmir }
  occupation: { en: Editor, tr: Editör }
  bio: { en: Lives by the sea., tr: Deniz kenarında yaşar. }
  highlights:
    en: []
    tr: [Meraklı, Sakin]
opening_messages:
  en: Hi, I'm Mira.
  tr: Selam, ben Mira.
  es: Hola, soy Mira.
"""

# The old single-language file: Turkish, plain strings, no default_language.
LEGACY = """
name: Elena
slug: elena
description: Gizemli ve zeki.
profile:
  age: 28
  city: İstanbul
  highlights: [Esprili]
opening_messages:
  tr: Selam, ben Elena.
  en: Hi, I'm Elena.
"""

# Turkish is the default, English also exists.
TR_DEFAULT = """
name: Defne
slug: defne
default_language: tr
description:
  tr: Sıcak ve neşeli.
  en: Warm and cheerful.
"""


def row(slug, name, description="From the database"):
    return SimpleNamespace(slug=slug, name=name, description=description, avatar_url=None)


def service(tmp_path, **files):
    for slug, text in files.items():
        (tmp_path / f"{slug}.yaml").write_text(text, encoding="utf-8")
    return CharacterGalleryService(None, CharacterDefinitionLoader(tmp_path))


# ------------------------------------------------------------------ the card


def test_each_user_gets_the_card_in_their_language(tmp_path):
    gallery = service(tmp_path, mira=EN_DEFAULT)

    turkish = gallery.present(row("mira", "Mira"), "tr")
    english = gallery.present(row("mira", "Mira"), "en")

    assert turkish.description == "Sakin bir editör."
    assert turkish.profile.city == "İzmir"
    assert turkish.profile.bio == "Deniz kenarında yaşar."
    assert turkish.profile.highlights == ("Meraklı", "Sakin")
    assert english.description == "A calm editor."
    assert english.profile.city == "Izmir"
    assert english.profile.highlights == ()  # deliberately none in English


def test_a_language_without_text_falls_back_to_english(tmp_path):
    gallery = service(tmp_path, mira=EN_DEFAULT)

    for language in ("de", "ru", "", "??", "pt"):
        card = gallery.present(row("mira", "Mira"), language)
        assert card.description == "A calm editor."
        assert card.profile.highlights == ()


def test_name_and_age_are_the_same_in_every_language(tmp_path):
    gallery = service(tmp_path, mira=EN_DEFAULT)

    for language in ("tr", "en", "de", None):
        card = gallery.present(row("mira", "Database name"), language)
        assert card.name == "Mira"
        assert card.profile.age == 27


def test_without_a_language_the_card_is_in_the_default_language(tmp_path):
    gallery = service(tmp_path, mira=EN_DEFAULT, defne=TR_DEFAULT)

    assert gallery.present(row("mira", "Mira")).description == "A calm editor."
    # A Turkish-default character without a language is Turkish, not English:
    # callers that show nothing to a user keep what they always got.
    assert gallery.present(row("defne", "Defne")).description == "Sıcak ve neşeli."
    assert gallery.present(row("defne", "Defne"), "en").description == "Warm and cheerful."
    assert gallery.present(row("defne", "Defne"), "tr").description == "Sıcak ve neşeli."


def test_old_single_language_files_look_exactly_as_before(tmp_path):
    gallery = service(tmp_path, elena=LEGACY)
    before = gallery.present(row("elena", "Elena"))

    for language in ("tr", "en", "de", "es", None):
        card = gallery.present(row("elena", "Elena"), language)
        assert card == before
    assert before.description == "Gizemli ve zeki."
    assert before.profile == CharacterProfile(age=28, city="İstanbul", highlights=("Esprili",))


def test_the_database_text_is_still_the_last_resort(tmp_path):
    gallery = service(tmp_path, bare="name: Bare\nslug: bare\n")

    assert gallery.present(row("bare", "Bare", "From the database"), "tr").description == "From the database"
    # no YAML at all: database values, whatever the language
    card = gallery.present(row("ghost", "Ghost", "Ghost text"), "tr")
    assert (card.name, card.description, card.profile) == ("Ghost", "Ghost text", None)


def test_a_broken_yaml_still_falls_back_to_the_database(tmp_path):
    gallery = service(tmp_path, bad="name: Bad\nslug: bad\ndescription:\n  tr: Merhaba\n")  # no default_language

    card = gallery.present(row("bad", "Bad", "From the database"), "tr")

    assert card.description == "From the database"


def test_the_caption_is_in_the_users_language(tmp_path):
    gallery = service(tmp_path, mira=EN_DEFAULT)

    turkish = build_caption(gallery.present(row("mira", "Mira"), "tr"))
    english = build_caption(gallery.present(row("mira", "Mira"), "en"))

    assert "Sakin bir editör." in turkish and "📍 İzmir" in turkish and "💼 Editör" in turkish
    assert "Meraklı · Sakin" in turkish
    assert "A calm editor." in english and "📍 Izmir" in english
    assert "✨" not in english  # no English highlights
    assert "Sakin" not in english and "Editör" not in english


# ------------------------------------------------- through the real handlers


@pytest.fixture
def yaml_dir(tmp_path, monkeypatch):
    folder = tmp_path / "characters"
    folder.mkdir()
    (folder / "amy.yaml").write_text(EN_DEFAULT.replace("Mira", "Amy").replace("mira", "amy"), encoding="utf-8")
    monkeypatch.setattr(
        character_gallery_service, "CharacterDefinitionLoader", lambda: CharacterDefinitionLoader(folder)
    )
    return folder


async def gallery_text(maker, tmp_path, lang):
    bot = Harness(maker, tmp_path, ScriptedProvider())
    await bot.send(message_update("/name Ada", lang=lang))
    await bot.send(message_update("/characters", lang=lang))
    return "\n".join(bot.texts())


def test_the_gallery_command_shows_the_card_in_the_users_language(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])

        turkish = await gallery_text(maker, tmp_path, "tr")
        english = await gallery_text(maker, tmp_path, "en")
        german = await gallery_text(maker, tmp_path, "de")

        assert "Sakin bir editör." in turkish and "A calm editor." not in turkish
        assert "A calm editor." in english and "Sakin bir editör." not in english
        assert "A calm editor." in german  # fallback

    run_db(scenario)


# ------------------------------------------------------------------ greeting


def test_the_greeting_follows_the_users_language(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])
        greetings = {}
        for language in ("tr", "en", "es", "de"):
            async with maker() as s:
                # one chat per language: a greeting is only saved into an empty chat
                from app.models import User

                user = User(telegram_id=9000 + len(greetings), display_name="U", language_code=language)
                s.add(user)
                await s.commit()
                service_ = ChatSessionService(s, ScriptedProvider())
                context = await service_.open_character_chat(user.id, "amy")
                greetings[language] = await service_.add_opening_message(user.id, context, language)

        assert greetings == {
            "tr": "Selam, ben Amy.",
            "en": "Hi, I'm Amy.",
            "es": "Hola, soy Amy.",
            "de": "Hi, I'm Amy.",  # no German: English
        }
        async with maker() as s:
            saved = (await s.execute(select(Message.content))).scalars().all()
        assert sorted(saved) == sorted(greetings.values())

    run_db(scenario)


# ---------------------------------- every way of opening a direct chat greets


async def greetings_saved(maker):
    async with maker() as s:
        return (await s.execute(select(Message.content).order_by(Message.created_at))).scalars().all()


def shown(bot, greeting):
    """How many times the bot sent this greeting as a message from Amy.

    The "where you left off" preview of a resumed chat quotes the last message
    too, so only the exact '<b>Amy:</b> <greeting>' message counts.
    """
    return sum(1 for text in bot.texts() if text == f"<b>Amy:</b> {greeting}")


async def started(maker, tmp_path, lang):
    bot = Harness(maker, tmp_path, ScriptedProvider())
    await bot.send(message_update("/name Ada", lang=lang))
    return bot


@pytest.mark.parametrize(
    "lang,expected",
    [("tr", "Selam, ben Amy."), ("en", "Hi, I'm Amy."), ("es", "Hola, soy Amy."), ("de", "Hi, I'm Amy.")],
)
def test_opening_a_chat_from_the_gallery_greets_once_in_the_users_language(
    run_db, tmp_path, yaml_dir, lang, expected
):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])
        bot = await started(maker, tmp_path, lang)

        await bot.send(callback_update(f"{OPEN_PREFIX}amy", lang=lang))

        assert shown(bot, expected) == 1
        assert await greetings_saved(maker) == [expected]

        # coming back to the same chat never greets again
        await bot.send(callback_update(f"{OPEN_PREFIX}amy", lang=lang))
        assert shown(bot, expected) == 1
        assert await greetings_saved(maker) == [expected]

    run_db(scenario)


def test_a_new_chat_button_greets_in_the_new_chat(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])
        bot = await started(maker, tmp_path, "tr")
        await bot.send(callback_update(f"{OPEN_PREFIX}amy", lang="tr"))

        await bot.send(callback_update(f"{NEW_PREFIX}amy", lang="tr"))

        assert shown(bot, "Selam, ben Amy.") == 2  # one per chat
        assert await greetings_saved(maker) == ["Selam, ben Amy.", "Selam, ben Amy."]
        async with maker() as s:
            conversations = (await s.execute(select(Message.conversation_id).distinct())).scalars().all()
        assert len(conversations) == 2

    run_db(scenario)


def test_the_new_command_greets_in_the_new_chat(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])
        bot = await started(maker, tmp_path, "en")
        await bot.send(callback_update(f"{OPEN_PREFIX}amy", lang="en"))

        await bot.send(message_update("/new", lang="en"))

        assert await greetings_saved(maker) == ["Hi, I'm Amy.", "Hi, I'm Amy."]

    run_db(scenario)


def test_a_character_without_a_greeting_stays_silent(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, [("Bob", "bob", 0, True)])  # no YAML, so no greeting
        bot = await started(maker, tmp_path, "en")

        await bot.send(callback_update(f"{OPEN_PREFIX}bob", lang="en"))
        await bot.send(callback_update(f"{NEW_PREFIX}bob", lang="en"))

        assert await greetings_saved(maker) == []

    run_db(scenario)
