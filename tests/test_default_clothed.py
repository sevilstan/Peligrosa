"""Pictures are dressed by default; only an explicit request changes that."""

import random

import pytest
from sqlalchemy import select

from app.models import ImageCacheEntry
from app.services import image_scene
from app.services.image_scene import (
    OUTFITS,
    RANDOM_POSES,
    SCENE_PROMPT,
    SETTING_OUTFITS,
    SceneTags,
    default_scene,
    parse_scene,
    wants_unclothed,
)
from app.services.image_service import ImageService
from tests.image_fakes import FakeImageProvider, SceneProvider
from tests.test_conversation_engine import seed_conversation
from tests.test_image_service import count, feature, photo

NOTHING = "setting=home; pose=none; outfit=none"


# ------------------------------------------------------------------ the scene


def test_what_the_chat_did_not_say_is_chosen_for_the_user():
    tags = parse_scene(NOTHING, random.Random(1))
    assert tags.pose in RANDOM_POSES and tags.outfit in OUTFITS and tags.setting == "home"
    assert "wearing" in tags.prompt()


def test_the_choice_varies_and_is_repeatable_with_a_seed():
    picks = {(t.pose, t.outfit) for t in (parse_scene(NOTHING, random.Random(i)) for i in range(40))}
    assert len(picks) > 10
    assert parse_scene(NOTHING, random.Random(5)) == parse_scene(NOTHING, random.Random(5))


def test_lying_down_is_never_a_random_pick_but_can_still_be_asked_for():
    assert "lying down" not in RANDOM_POSES
    assert parse_scene("setting=bedroom; pose=lying down; outfit=red dress", random.Random(1)).pose == "lying down"


def test_what_the_chat_did_say_is_kept():
    tags = parse_scene("setting=cafe; pose=sitting; outfit=red dress", random.Random(1))
    assert (tags.setting, tags.pose, tags.outfit) == ("cafe", "sitting", "red dress")


def test_the_old_default_answer_counts_as_saying_nothing():
    tags = parse_scene("setting=home; pose=selfie; outfit=casual outfit", random.Random(1))
    assert tags.outfit in OUTFITS


def test_without_a_random_source_the_fixed_defaults_stay():
    assert parse_scene(NOTHING) == SceneTags()
    assert parse_scene("rubbish") == SceneTags()


@pytest.mark.parametrize("setting", sorted(SETTING_OUTFITS))
def test_some_settings_get_fitting_outfits(setting):
    for seed in range(10):
        assert parse_scene(f"setting={setting}; pose=none; outfit=none", random.Random(seed)).outfit in SETTING_OUTFITS[setting]


def test_every_outfit_is_a_named_garment_not_a_nothing():
    for outfit in [*OUTFITS, *(o for group in SETTING_OUTFITS.values() for o in group)]:
        assert len(outfit.split()) >= 2


def test_the_scene_writer_is_told_to_answer_none_for_unknowns():
    assert "write none" in SCENE_PROMPT and "outfit=none" in SCENE_PROMPT


def test_the_default_scene_when_the_writer_is_down_is_dressed_too():
    tags = default_scene(random.Random(2))
    assert tags.outfit in OUTFITS and tags.pose in RANDOM_POSES


# ------------------------------------------------------ an explicit unclothed ask


def test_an_unclothed_request_adds_no_outfit_and_no_pose():
    tags = parse_scene(NOTHING, random.Random(1), unclothed=True)
    assert tags.outfit is None and tags.pose is None
    assert tags.prompt() == "at home, natural light, candid photo"


def test_an_unclothed_request_keeps_the_pose_the_user_asked_for_but_no_clothes():
    tags = parse_scene("setting=bedroom; pose=standing; outfit=red dress", random.Random(1), unclothed=True)
    assert tags.pose == "standing" and tags.outfit is None
    assert "wearing" not in tags.prompt()


def test_the_cache_key_tells_dressed_and_undressed_scenes_apart():
    assert parse_scene(NOTHING, unclothed=True).key != parse_scene(NOTHING).key
    assert default_scene(unclothed=True).key == "home|-|-"


@pytest.mark.parametrize(
    "text",
    [
        "send me a nude photo", "NAKED please", "nudes?", "I want nudity", "topless on the beach", "undressed", "she is undressing",
        "no clothes", "without any clothes", "clothes off", "çıplak foto at", "ÇIPLAK", "ciplak", "Çıplak olsun", "soyun biraz",
        "soyunmuş hali", "unclothed", "un-clothed", "kıyafetsiz", "üstsüz", "ustsuz",
    ],
)
def test_explicit_requests_are_recognised(text):
    assert wants_unclothed(text)


@pytest.mark.parametrize(
    "text",
    [
        None, "", "send a pic", "bir foto at", "kırmızı elbiseli foto", "nude lipstick", "a nude-colored dress", "nude color heels",
        "nude makeup look", "denude", "the nudge", "soyadı", "nuclear", "clothes shopping", "naturally",
    ],
)
def test_ordinary_requests_are_not_mistaken_for_it(text):
    assert not wants_unclothed(text)


# ---------------------------------------------------------------- the service


def prompts_and_flags(feat):
    return list(zip((c[0] for c in feat.provider.calls), feat.provider.clothed))


def test_a_normal_photo_is_dressed_and_flagged(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path)
        await photo(maker, feat, user_id, conv_id, chat=SceneProvider(scene_reply=NOTHING))
        (prompt, clothed), = prompts_and_flags(feat)
        assert clothed is True and ", wearing " in prompt
        assert await count(maker, ImageCacheEntry) == 1

    run_db(scenario)


@pytest.mark.parametrize("request_text", ["send me a nude photo", "çıplak foto at"])
def test_an_explicit_request_sends_nothing_dressed_and_never_enters_the_cache(run_db, tmp_path, request_text):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path)
        await photo(maker, feat, user_id, conv_id, chat=SceneProvider(scene_reply="setting=bedroom; pose=standing; outfit=red dress"), request=request_text)
        (prompt, clothed), = prompts_and_flags(feat)
        assert clothed is False
        assert "wearing" not in prompt and "red dress" not in prompt
        assert prompt.startswith("standing, in a bedroom")  # the pose the chat gave is kept
        assert await count(maker, ImageCacheEntry) == 0  # never shared with other users

    run_db(scenario)


def test_an_explicit_request_never_gets_a_cached_dressed_picture_and_vice_versa(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path, variants=1)  # one cached picture is enough to reuse
        chat = SceneProvider(scene_reply="setting=bedroom; pose=standing; outfit=red dress")
        await photo(maker, feat, user_id, conv_id, chat=chat)  # dressed picture, now cached
        assert await count(maker, ImageCacheEntry) == 1

        other_user_calls = len(feat.provider.calls)
        await photo(maker, feat, user_id, conv_id, chat=chat, request="show me nude")
        assert len(feat.provider.calls) == other_user_calls + 1  # made fresh, not served from the cache
        assert feat.provider.clothed[-1] is False
        assert await count(maker, ImageCacheEntry) == 1  # and not added to it

    run_db(scenario)


def test_art_is_dressed_by_default_and_its_text_is_untouched(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path)
        async with maker() as session:
            service = ImageService(session, feat, SceneProvider(), rng=random.Random(1))
            await service.generate(conv_id, user_id, None, art_text="a portrait in a garden, oil painting")
        assert feat.provider.calls[0][0] == "a portrait in a garden, oil painting"  # nothing appended
        assert feat.provider.clothed == [True]

    run_db(scenario)


def test_art_that_explicitly_asks_for_it_is_not_flagged_dressed(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path)
        async with maker() as session:
            service = ImageService(session, feat, SceneProvider(), rng=random.Random(1))
            await service.generate(conv_id, user_id, None, art_text="a nude figure study, charcoal")
        assert feat.provider.calls[0][0] == "a nude figure study, charcoal"
        assert feat.provider.clothed == [False]

    run_db(scenario)


def test_a_failing_scene_writer_does_not_undress_an_unclothed_request_nor_dress_it(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path)
        chat = SceneProvider()
        chat.scene_fails = True
        await photo(maker, feat, user_id, conv_id, chat=chat, request="naked")
        assert feat.provider.clothed == [False] and "wearing" not in feat.provider.calls[0][0]
        await photo(maker, feat, user_id, conv_id, chat=chat, request="send a pic")
        assert feat.provider.clothed[-1] is True and "wearing" in feat.provider.calls[-1][0]

    run_db(scenario)


def test_even_a_cache_entry_with_the_same_key_is_not_served_to_an_explicit_request(run_db, tmp_path):
    async def scenario(maker):
        user_id, character_id, conv_id = await seed_conversation(maker)
        feat = feature(tmp_path, variants=1)
        key = await feat.storage.save(b"\x89PNG\r\n\x1a\n" + b"old", "png")
        async with maker() as s:
            s.add(ImageCacheEntry(character_id=character_id, scene_key="bedroom|standing|-", image_key=key))
            await s.commit()
        chat = SceneProvider(scene_reply="setting=bedroom; pose=standing; outfit=none")
        result = await photo(maker, feat, user_id, conv_id, chat=chat, request="show me nude")
        assert result.from_cache is False and result.key != key and len(feat.provider.calls) == 1

    run_db(scenario)
