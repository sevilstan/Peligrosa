"""Deep links: https://t.me/<bot>?start=char_<slug> opens a character's chat
and she greets first with fixed text (no AI call)."""

import asyncio
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models import Character, Conversation, Message, User
from app.services import character_gallery_service
from app.services.character_definition_loader import CharacterDefinitionLoader
from app.services.chat_session_service import ChatSessionService
from app.telegram.handlers import character_link_slug
from app.telegram.texts import t
from tests.telegram_harness import Harness, add_characters, callback_update, message_update
from tests.test_conversation_engine import ScriptedProvider

PEOPLE = [("Amy", "amy", 0, True), ("Bob", "bob", 1, True), ("Old", "old", 2, False)]
AMY_TR = "Selam, ben Amy. Hoş geldin!"
AMY_EN = "Hi, I'm Amy. Welcome!"


class CountingProvider(ScriptedProvider):
    def __init__(self):
        super().__init__(chat_reply="should never be used")
        self.requests = 0

    async def generate_response(self, system_prompt, messages):
        self.requests += 1
        return await super().generate_response(system_prompt, messages)


@pytest.fixture
def yaml_dir(tmp_path, monkeypatch):
    """Character files for the tests: Amy greets in Turkish and English, Bob has no greeting."""
    folder = tmp_path / "characters"
    folder.mkdir()
    (folder / "amy.yaml").write_text(
        textwrap.dedent(
            f"""\
            name: Amy
            slug: amy
            description: About Amy
            personality: {{}}
            opening_messages:
              tr: "{AMY_TR}"
              en: "{AMY_EN}"
            """
        ),
        encoding="utf-8",
    )
    (folder / "bob.yaml").write_text("name: Bob\nslug: bob\ndescription: About Bob\npersonality: {}\n", encoding="utf-8")
    monkeypatch.setattr(
        character_gallery_service, "CharacterDefinitionLoader", lambda: CharacterDefinitionLoader(folder)
    )
    return folder


async def count(maker, model):
    async with maker() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def messages(maker):
    async with maker() as s:
        rows = (await s.execute(select(Message).order_by(Message.created_at))).scalars().all()
        amy = (await s.execute(select(Character.id).where(Character.slug == "amy"))).scalar_one()
        return [(m.sender_type, m.sender_character_id == amy, m.content, m.message_type) for m in rows]


async def start(maker, tmp_path, payload, *, lang="en", provider=None, user_id=1001, named=True):
    """/start <payload>. By default the user already gave a name (/name Ada), so the
    link opens the chat straight away; named=False is a brand-new user."""
    await add_characters(maker, PEOPLE) if not await count(maker, Character) else None
    bot = Harness(maker, tmp_path, provider or CountingProvider())
    if named:
        await bot.send(message_update("/name Ada", lang=lang, user_id=user_id))
    await bot.send(message_update(f"/start {payload}".strip(), lang=lang, user_id=user_id))
    return bot


def answer_name(bot, name="Ada", lang="en", user_id=1001):
    return bot.send(message_update(name, lang=lang, user_id=user_id, reply_to=t(lang, "ask_name")))


# ------------------------------------------------------------ the payload


@pytest.mark.parametrize(
    "payload,expected",
    [
        (None, None),
        ("", None),
        ("ref_abc", None),
        ("char_amy", "amy"),
        ("CHAR_Amy", "amy"),
        ("char_", ""),
        ("char_a b", ""),
        ("char_../etc", ""),
        ("char_a'; drop", ""),
        ("char_" + "a" * 65, ""),
        ("char_-amy", ""),
        ("char_amy_", ""),
    ],
)
def test_the_start_payload_is_read_safely(payload, expected):
    assert character_link_slug(payload) == expected


# ------------------------------------------------------------ the flow


def test_a_plain_start_is_unchanged(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "", named=False)
        assert bot.texts()[0].startswith("Hi")
        assert t("en", "ask_name") in bot.texts()
        assert await count(maker, Conversation) == 0 and await count(maker, Message) == 0

    run_db(scenario)


def test_another_payload_is_a_plain_start(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "ref_campaign", named=False)
        assert t("en", "ask_name") in bot.texts()
        assert await count(maker, Conversation) == 0

    run_db(scenario)


def test_a_character_link_opens_her_chat_and_she_greets_first(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        provider = CountingProvider()
        bot = await start(maker, tmp_path, "char_amy", provider=provider)

        assert AMY_EN in "\n".join(bot.texts())  # delivered through the normal flow
        assert await count(maker, Conversation) == 1
        assert await messages(maker) == [("character", True, AMY_EN, "text")]  # saved as her message
        assert provider.requests == 0  # fixed text: no AI call at all
        welcome = [x for x in bot.texts() if x.startswith("Hi")]
        assert len(welcome) == 1 and "18+" in welcome[0]

        async with maker() as s:
            active = await ChatSessionService(s, provider).get_active((await s.execute(select(User.id))).scalar_one())
        assert active is not None and active.character.slug == "amy"

    run_db(scenario)


@pytest.mark.parametrize("lang,expected", [("tr", AMY_TR), ("en", AMY_EN), ("de", AMY_EN), ("pt", AMY_EN)])
def test_the_greeting_follows_the_users_language(run_db, tmp_path, yaml_dir, lang, expected):
    async def scenario(maker):
        await start(maker, tmp_path, "char_amy", lang=lang)
        assert [m[2] for m in await messages(maker)] == [expected]

    run_db(scenario)


def test_the_link_is_case_insensitive(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await start(maker, tmp_path, "char_AMY")
        assert len(await messages(maker)) == 1

    run_db(scenario)


def test_clicking_the_link_again_changes_nothing(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy")
        await bot.send(message_update("/start char_amy"))
        await bot.send(message_update("/start char_amy"))

        assert await count(maker, Conversation) == 1
        assert len(await messages(maker)) == 1
        assert "\n".join(bot.texts()).count(AMY_EN) == 1  # delivered once

    run_db(scenario)


def test_a_chat_with_history_is_resumed_without_a_second_greeting(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy")
        await bot.send(message_update("hello there"))  # the user answers: normal chat
        before = await messages(maker)
        assert len(before) == 3  # greeting, user, her reply

        await bot.send(message_update("/start char_amy"))

        assert await messages(maker) == before
        assert await count(maker, Conversation) == 1

    run_db(scenario)


def test_an_existing_chat_made_before_the_link_keeps_its_history(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "", named=False)
        await bot.send(callback_update("open:amy"))
        await bot.send(message_update("hi amy"))
        history = await messages(maker)
        assert [m[0] for m in history] == ["user", "character"]

        await bot.send(message_update("/start char_amy"))

        assert await messages(maker) == history  # no greeting into a chat that has history
        assert await count(maker, Conversation) == 1

    run_db(scenario)


def test_a_character_without_a_greeting_still_opens_the_chat(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await start(maker, tmp_path, "char_bob")
        assert await count(maker, Conversation) == 1
        assert await count(maker, Message) == 0

    run_db(scenario)


@pytest.mark.parametrize("payload", ["char_nobody", "char_", "char_../x", "char_" + "a" * 80, "char_old"])
def test_a_bad_or_inactive_character_is_refused_kindly(run_db, tmp_path, yaml_dir, payload):
    async def scenario(maker):
        bot = await start(maker, tmp_path, payload)
        assert t("en", "link_character_missing") in bot.texts()
        assert bot.session.named("SendPhoto") or bot.session.named("SendMessage")  # the gallery follows
        assert await count(maker, Conversation) == 0 and await count(maker, Message) == 0

    run_db(scenario)


def test_the_refusal_is_in_the_users_language(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_nobody", lang="tr")
        assert t("tr", "link_character_missing") in bot.texts()

    run_db(scenario)


def test_two_racing_updates_greet_once(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, PEOPLE)
        bot = Harness(maker, tmp_path, CountingProvider())
        await bot.send(message_update("/start"))
        async with maker() as s:
            user_id = (await s.execute(select(User.id))).scalar_one()
            context = await ChatSessionService(s, ScriptedProvider()).open_character_chat(user_id, "amy")

        async def greet():
            async with maker() as s:
                return await ChatSessionService(s, ScriptedProvider()).add_opening_message(user_id, context, "en")

        results = await asyncio.gather(*(greet() for _ in range(5)))

        assert results.count(AMY_EN) == 1 and results.count(None) == 4
        assert len(await messages(maker)) == 1

    run_db(scenario)


def test_nothing_is_said_in_a_group_or_for_someone_elses_chat(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        await add_characters(maker, PEOPLE)
        bot = Harness(maker, tmp_path, CountingProvider())
        await bot.send(message_update("/start"))
        await bot.send(message_update("/start", user_id=2002))
        async with maker() as s:
            mine, other = (await s.execute(select(User.id).order_by(User.created_at))).scalars().all()
            service = ChatSessionService(s, ScriptedProvider())
            context = await service.open_character_chat(mine, "amy")
            assert await service.add_opening_message(other, context, "en") is None  # not their chat
            group = await service.create_group(mine, ["amy", "bob"])
            assert await service.add_opening_message(mine, group, "en") is None
        assert await count(maker, Message) == 0

    run_db(scenario)


# ------------------------------------------------------------ the YAML


def _load(tmp_path: Path, extra: str):
    (tmp_path / "x.yaml").write_text(f"name: X\nslug: x\ndescription: d\npersonality: {{}}\n{extra}", encoding="utf-8")
    return CharacterDefinitionLoader(tmp_path).load("x")


def test_opening_messages_are_validated(tmp_path):
    assert _load(tmp_path, "").opening_messages == {}
    assert _load(tmp_path, 'opening_messages:\n  TR: "  Selam  "\n').opening_messages == {"tr": "Selam"}
    for bad in (
        "opening_messages: hello\n",
        'opening_messages:\n  turkish: "x"\n',
        'opening_messages:\n  tr: ""\n',
        "opening_messages:\n  tr: 5\n",
        'opening_messages:\n  tr: "' + "a" * 501 + '"\n',
    ):
        with pytest.raises(ValueError):
            _load(tmp_path, bad)


def test_every_real_character_greets_differently_in_both_languages():
    loader = CharacterDefinitionLoader(Path(__file__).resolve().parents[1] / "characters")
    slugs = [p.stem for p in (Path(__file__).resolve().parents[1] / "characters").glob("*.yaml")]
    assert {"defne", "elena", "gulbahar", "lara", "melehat", "zeynep"} <= set(slugs)
    seen = []
    for slug in slugs:
        messages_ = loader.load(slug).opening_messages
        assert messages_.get("tr") and messages_.get("en"), slug
        seen += [messages_["tr"], messages_["en"]]
    assert len(seen) == len(set(seen))  # nobody shares a greeting


# ------------------------------------------------------------ the name comes first


def test_a_new_user_is_asked_for_a_name_before_the_chat_opens(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        provider = CountingProvider()
        bot = await start(maker, tmp_path, "char_amy", provider=provider, named=False)

        assert t("en", "ask_name") in bot.texts()
        assert AMY_EN not in "\n".join(bot.texts())
        assert await count(maker, Conversation) == 0 and await count(maker, Message) == 0

        await answer_name(bot, "Ada")

        assert t("en", "name_saved", name="Ada") in bot.texts()
        assert await count(maker, Conversation) == 1
        assert await messages(maker) == [("character", True, AMY_EN, "text")]
        assert "\n".join(bot.texts()).count(AMY_EN) == 1
        async with maker() as s:
            user = (await s.execute(select(User))).scalar_one()
        assert user.display_name == "Ada" and user.name_status == "custom"
        assert provider.requests == 0

    run_db(scenario)


def test_the_greeting_after_the_name_follows_the_users_language(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy", lang="tr", named=False)
        await answer_name(bot, "Ada", lang="tr")
        assert [m[2] for m in await messages(maker)] == [AMY_TR]

    run_db(scenario)


def test_a_bad_name_asks_again_and_keeps_the_waiting_link(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy", named=False)
        await answer_name(bot, "x" * 200)  # too long
        assert t("en", "name_invalid") in bot.texts()
        assert await count(maker, Conversation) == 0

        await answer_name(bot, "Ada")
        assert await count(maker, Conversation) == 1 and len(await messages(maker)) == 1

    run_db(scenario)


def test_the_waiting_link_is_used_once(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy", named=False)
        await answer_name(bot, "Ada")
        await answer_name(bot, "Eve")  # a later rename must not open the chat again
        assert await count(maker, Conversation) == 1 and len(await messages(maker)) == 1

    run_db(scenario)


def test_a_user_who_ignored_the_question_gets_the_chat_on_the_next_click(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy", named=False)
        await bot.send(message_update("/start char_amy"))  # the question was asked once already
        assert await count(maker, Conversation) == 1 and len(await messages(maker)) == 1

        await answer_name(bot, "Ada")  # the old question answered late: nothing opens twice
        assert await count(maker, Conversation) == 1 and len(await messages(maker)) == 1

    run_db(scenario)


def test_a_newer_link_replaces_a_waiting_one(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_bob", named=False)
        await bot.send(message_update("/start char_amy"))
        await answer_name(bot, "Ada")
        async with maker() as s:
            active = await ChatSessionService(s, ScriptedProvider()).get_active((await s.execute(select(User.id))).scalar_one())
        assert active.character.slug == "amy"

    run_db(scenario)


def test_a_malformed_link_does_not_wait_for_a_name(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_../x", named=False)
        assert t("en", "link_character_missing") in bot.texts()
        assert t("en", "ask_name") not in bot.texts()

    run_db(scenario)


def test_a_missing_character_after_the_name_is_refused_kindly(run_db, tmp_path, yaml_dir):
    async def scenario(maker):
        bot = await start(maker, tmp_path, "char_amy", named=False)
        async with maker() as s:  # she was switched off while the question was open
            amy = (await s.execute(select(Character).where(Character.slug == "amy"))).scalar_one()
            amy.is_active = False
            await s.commit()
        await answer_name(bot, "Ada")
        assert t("en", "link_character_missing") in bot.texts()
        assert await count(maker, Conversation) == 0

    run_db(scenario)


def test_a_waiting_link_expires():
    from app.telegram.pending_links import PendingLinks

    now = [0.0]
    links = PendingLinks(ttl=60, clock=lambda: now[0])
    links.set("u", "amy")
    now[0] = 59
    assert links.pop("u") == "amy" and links.pop("u") is None  # once
    links.set("u", "amy")
    now[0] = 200
    assert links.pop("u") is None
    links.set("a", "x")
    now[0] = 400
    links.set("b", "y")  # old ones are dropped
    assert links.pop("a") is None and links.pop("b") == "y"
