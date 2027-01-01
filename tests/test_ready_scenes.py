"""Ready-made scenes: one tap start, free replies, and the paid switch."""

import re
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.admin.app import create_app
from app.core.config import settings
from app.models import Character, Conversation, CreditTransaction, Message, User
from app.services.scene_service import (
    SceneService,
    SceneSettings,
    load_scene_settings,
    save_scene_settings,
)
from app.services.scenes import SCENES, get_scene
from app.telegram.texts import t
from tests.telegram_harness import Harness, add_characters, message_update
from tests.test_admin_panel import cfg, client, login
from tests.test_conversation_engine import ScriptedProvider

NOON = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)


async def _seed(maker) -> User:
    async with maker() as session:
        user = User(telegram_id=1, language_code="tr")
        session.add(user)
        for slug in {s for scene in SCENES for s in scene.characters}:
            session.add(Character(name=slug.title(), slug=slug, description="d", personality="p", system_prompt="s"))
        await session.commit()
        return user


def test_scenes_are_well_formed():
    assert len({s.slug for s in SCENES}) == len(SCENES)
    for scene in SCENES:
        assert len(scene.slug) <= 19  # "scene_try:" + slug fits the ledger column
        assert 2 <= len(scene.characters) <= 4
        for values in (scene.title, scene.intro, *(v for _, v in scene.openings)):
            assert values["tr"] and values["en"]


def test_free_period_ends_after_its_last_day_or_when_switched_to_paid():
    rules = SceneSettings(free_until=date(2027, 1, 31))
    assert rules.is_free_period(date(2027, 1, 31))
    assert not rules.is_free_period(date(2027, 2, 1))
    assert not SceneSettings(mode="paid").is_free_period(date(2027, 1, 1))
    assert SceneSettings(free_until=None).is_free_period(date(2030, 1, 1))


def test_one_tap_opens_a_group_once_without_charging(run_db):
    async def scenario(maker):
        user = await _seed(maker)
        scene = get_scene("late-shift")
        async with maker() as session:
            service = SceneService(session, clock=lambda: NOON)
            context, lines = await service.start(user.id, scene, "tr")
            assert context.is_group and [c.slug for c in context.characters] == scene.characters
            assert [text for _, text in lines] == [v["tr"] for _, v in scene.openings]
            again, no_lines = await service.start(user.id, scene, "tr")
            assert again.conversation_id == context.conversation_id and no_lines == []
            stored = (await session.execute(select(Message.content).order_by(Message.created_at))).scalars().all()
            assert stored == [v["tr"] for _, v in scene.openings]
            assert (await session.execute(select(func.count()).select_from(Conversation))).scalar_one() == 1
            assert (await session.execute(select(func.count()).select_from(CreditTransaction))).scalar_one() == 0

    run_db(scenario)


def test_daily_limit_then_per_scene_limit_after_the_switch(run_db):
    async def scenario(maker):
        user = await _seed(maker)
        now = [NOON]
        async with maker() as session:
            await save_scene_settings(session, "free", "2027-01-31", "2", "1")
            service = SceneService(session, clock=lambda: now[0])

            async def take(scene="late-shift"):
                return await service.take_free_reply(user.id, scene, None)

            first = await take()
            assert first and await take("neighbours") and await take() is None  # shared daily limit
            await service.give_back(first)  # a failed answer is not counted
            assert await take()
            now[0] = NOON + timedelta(days=1)
            assert await take()

            await save_scene_settings(session, "paid", "", "2", "1")
            assert await take() and await take() is None
            assert await take("neighbours")
            now[0] = NOON + timedelta(days=9)
            assert await take() is None  # once per scene, not per day

    run_db(scenario)


def test_bad_admin_values_are_refused(run_db):
    async def scenario(maker):
        async with maker() as session:
            for bad in (("x", "", "1", "1"), ("free", "tomorrow", "1", "1"), ("free", "", "-1", "1"), ("free", "", "1", "a")):
                with pytest.raises(ValueError):
                    await save_scene_settings(session, *bad)
            assert await load_scene_settings(session) == SceneSettings()

    run_db(scenario)


# ------------------------------------------------------------ Telegram and panel

SCENE_PEOPLE = [("Defne", "defne", 0, True), ("Zeynep", "zeynep", 1, True)]


def test_scene_link_replies_are_free_then_the_paywall_shows(run_db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CREDITS_ENABLED", True)
    monkeypatch.setattr(settings, "TRIAL_CREDITS", 0)
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "")

    async def scenario(maker):
        await add_characters(maker, SCENE_PEOPLE)
        async with maker() as s:
            await save_scene_settings(s, "paid", "", "0", "1")
        bot = Harness(maker, tmp_path, ScriptedProvider(chat_reply="hi"))
        await bot.send(message_update("/start"))
        async with maker() as s:
            user = (await s.execute(select(User))).scalar_one()
            user.name_status = "set"
            await s.commit()

        await bot.send(message_update("/start scene_late-shift"))
        assert get_scene("late-shift").openings[0][1]["en"] in " ".join(bot.texts())

        await bot.send(message_update("first"))
        assert t("en", "scene_paywall") not in bot.texts()
        async with maker() as s:
            before = (await s.execute(select(func.count()).select_from(Message))).scalar_one()
        await bot.send(message_update("second"))
        assert bot.texts()[-1] == t("en", "scene_paywall")
        async with maker() as s:
            assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == before

    run_db(scenario)


def test_admin_can_switch_to_paid_only_with_the_form_token(run_db):
    async def scenario(maker):
        async with client(create_app(cfg(), maker)) as c:
            form = {"mode": "paid", "free_until": "", "daily_free": "3", "paid_free": "4"}
            assert (await c.post("/scenes", data=form)).status_code == 303  # not logged in
            c.cookies.set("peligrosa_admin", (await login(c)).cookies["peligrosa_admin"])
            assert (await c.post("/scenes", data=form)).status_code == 403
            page = (await c.get("/")).text
            token = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
            assert (await c.post("/scenes", data={**form, "csrf": token})).status_code == 303
        async with maker() as s:
            assert await load_scene_settings(s) == SceneSettings("paid", None, 3, 4)

    run_db(scenario)
