"""scripts/smoke_test.py: the post-deploy readiness check."""

from types import SimpleNamespace

from sqlalchemy import text

from app.services.character_definition_loader import CharacterDefinitionLoader
from scripts import smoke_test as smoke
from scripts.smoke_test import FAIL, INFO, PASS, WARN, Result
from tests.telegram_harness import add_characters


def settings(**kw):
    base = dict(
        TELEGRAM_BOT_TOKEN="tok", AI_PROVIDER="roleplay", GROQ_API_KEY="", ROLEPLAY_API_KEY="r", OPENAI_API_KEY="",
        APP_ENV="production", HEALTH_PORT=8080, ADMIN_TELEGRAM_IDS="1", CREDITS_ENABLED=True, SUPPORT_CONTACT="@me",
        IMAGES_ENABLED=True, XAVIRA_API_KEY="x", IMAGE_STORAGE="local", IMAGE_STORAGE_DIR="d",
        R2_ACCOUNT_ID="", R2_ACCESS_KEY_ID="", R2_SECRET_ACCESS_KEY="", R2_BUCKET="", R2_ENDPOINT="", R2_PREFIX="",
        ADMIN_PANEL_PASSWORD="",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def levels(results):
    return {r.name: r.level for r in results}


# ------------------------------------------------------------ settings


def test_a_complete_production_setup_has_no_failures_or_warnings():
    results = smoke.check_settings(settings())
    assert FAIL not in {r.level for r in results} and WARN not in {r.level for r in results}


def test_missing_essentials_fail():
    assert levels(smoke.check_settings(settings(TELEGRAM_BOT_TOKEN="")))["Telegram bot token"] == FAIL
    assert levels(smoke.check_settings(settings(ROLEPLAY_API_KEY="")))["Chat AI provider"] == FAIL
    assert levels(smoke.check_settings(settings(AI_PROVIDER="openai")))["Chat AI provider"] == FAIL  # no key
    assert levels(smoke.check_settings(settings(AI_PROVIDER="openai", OPENAI_API_KEY="k")))["Chat AI provider"] == PASS
    assert levels(smoke.check_settings(settings(AI_PROVIDER="nope")))["Chat AI provider"] == FAIL
    assert levels(smoke.check_settings(settings(XAVIRA_API_KEY="")))["Pictures"] == FAIL


def test_groq_is_for_local_testing_and_fails_in_production():
    groq_prod = settings(AI_PROVIDER="groq", GROQ_API_KEY="g", APP_ENV="production")
    result = next(r for r in smoke.check_settings(groq_prod) if r.name == "Chat AI provider")
    assert result.level == FAIL and "roleplay" in result.detail
    assert smoke.render(smoke.check_settings(groq_prod))[1] == 1  # NOT READY

    for env in ("development", "staging"):
        local = smoke.check_settings(settings(AI_PROVIDER="groq", GROQ_API_KEY="g", APP_ENV=env))
        assert levels(local)["Chat AI provider"] == PASS  # fine for free local tests

    # Groq selected but no key: the missing key is still reported.
    assert levels(smoke.check_settings(settings(AI_PROVIDER="groq", GROQ_API_KEY="", APP_ENV="development")))["Chat AI provider"] == FAIL
    assert levels(smoke.check_settings(settings(AI_PROVIDER="GROQ", GROQ_API_KEY="g")))["Chat AI provider"] == FAIL  # case does not slip through


def test_things_that_are_off_or_risky_warn_but_do_not_fail():
    got = levels(smoke.check_settings(settings(APP_ENV="development", HEALTH_PORT=0, ADMIN_TELEGRAM_IDS=" ", SUPPORT_CONTACT="")))
    assert got["Environment"] == WARN and got["Health endpoint"] == WARN
    assert got["Operators"] == WARN and got["Payments"] == WARN
    off = levels(smoke.check_settings(settings(CREDITS_ENABLED=False, IMAGES_ENABLED=False)))
    assert off["Payments"] == INFO and off["Pictures"] == INFO


def test_r2_settings_are_checked_and_never_printed():
    bad = smoke.check_settings(settings(IMAGE_STORAGE="r2", R2_SECRET_ACCESS_KEY="topsecret"))
    storage = next(r for r in bad if r.name == "Picture storage")
    assert storage.level == FAIL and "R2_BUCKET" in storage.detail and "topsecret" not in storage.detail

    good = smoke.check_settings(
        settings(IMAGE_STORAGE="r2", R2_ACCOUNT_ID="a", R2_ACCESS_KEY_ID="k", R2_SECRET_ACCESS_KEY="s", R2_BUCKET="b")
    )
    assert levels(good)["Picture storage"] == PASS
    assert levels(smoke.check_settings(settings(IMAGE_STORAGE="s3")))["Picture storage"] == FAIL


def test_secrets_never_appear_in_the_report():
    secret = settings(TELEGRAM_BOT_TOKEN="tok-SECRET", ROLEPLAY_API_KEY="rp-SECRET", GROQ_API_KEY="groq-SECRET", XAVIRA_API_KEY="xav-SECRET",
                      ADMIN_PANEL_PASSWORD="pw-SECRET")
    report, _ = smoke.render(smoke.check_settings(secret))
    assert "SECRET" not in report


# ------------------------------------------------------------ database


def test_database_checks_connection_and_migration_state(run_db):
    async def scenario(maker):
        assert (await smoke.check_database(None, {"h"}))[0].level == FAIL

        async with maker() as s:  # no alembic_version table at all: migrations never ran
            await s.execute(text("DROP TABLE IF EXISTS alembic_version"))
            await s.commit()
        missing = await smoke.check_database(maker, {"h"})
        assert missing[-1].level == FAIL and "alembic upgrade head" in missing[-1].detail

        async with maker() as s:
            await s.execute(text("CREATE TABLE alembic_version (version_num varchar(32) primary key)"))
            await s.execute(text("INSERT INTO alembic_version VALUES ('old')"))
            await s.commit()
        assert levels(await smoke.check_database(maker, {"h"}))["Migrations"] == FAIL

        async with maker() as s:
            await s.execute(text("UPDATE alembic_version SET version_num='h'"))
            await s.commit()
        assert [r.level for r in await smoke.check_database(maker, {"h"})] == [PASS, PASS]

    run_db(scenario)


def test_a_broken_database_is_reported_without_leaking_the_url():
    class Broken:
        def __call__(self):
            raise OSError("could not connect to postgresql://user:hunter2@db/x")

    import asyncio

    (result,) = asyncio.run(smoke.check_database(Broken(), {"h"}))
    assert result.level == FAIL and "hunter2" not in result.detail and "OSError" in result.detail


def test_the_real_migration_history_has_one_head():
    heads = smoke.alembic_heads()
    assert len(heads) == 1 and all(len(h) >= 8 for h in heads)


# ------------------------------------------------------------ characters


def write_yaml(folder, slug, image_id=None, age=30):
    lines = [f'name: "{slug.title()}"', f'slug: "{slug}"', "description: d", f"profile:\n  age: {age}",
             "personality:\n  core_traits:\n    - kind", "system_prompt: |\n  You are a character."]
    if image_id:
        lines.append(f'image_character_id: "{image_id}"')
    (folder / f"{slug}.yaml").write_text("\n".join(lines) + "\n")


def test_characters_are_counted_and_missing_picture_ids_are_named(run_db, tmp_path):
    async def scenario(maker):
        loader = CharacterDefinitionLoader(tmp_path)
        assert (await smoke.check_characters(maker, settings(), loader))[0].level == FAIL  # nobody synced

        await add_characters(maker, [("Amy", "amy", 0, True), ("Bob", "bob", 1, True), ("Old", "old", 2, False)])
        write_yaml(tmp_path, "amy", image_id="abcdefgh12345678")
        write_yaml(tmp_path, "bob")

        got = await smoke.check_characters(maker, settings(), loader)
        assert got[0] == Result(PASS, "Characters", "2 active")  # the inactive one is not counted
        warn = next(r for r in got if r.name == "Picture characters")
        assert warn.level == WARN and "bob" in warn.detail and "amy" not in warn.detail and "old" not in warn.detail

        write_yaml(tmp_path, "bob", image_id="abcdefgh87654321")
        done = await smoke.check_characters(maker, settings(), loader)
        assert levels(done)["Picture characters"] == PASS

        quiet = await smoke.check_characters(maker, settings(IMAGES_ENABLED=False), loader)
        assert [r.name for r in quiet] == ["Characters"]  # pictures off: picture ids do not matter

    run_db(scenario)


def test_a_broken_character_file_is_a_failure_not_a_crash(run_db, tmp_path):
    async def scenario(maker):
        await add_characters(maker, [("Amy", "amy", 0, True)])
        (tmp_path / "amy.yaml").write_text("name: [unclosed")
        got = await smoke.check_characters(maker, settings(), CharacterDefinitionLoader(tmp_path))
        assert any(r.level == FAIL and r.name == "Character file" for r in got)

    run_db(scenario)


# ------------------------------------------------------------ R2 bucket


def r2_settings(**kw):
    return settings(IMAGE_STORAGE="r2", R2_ACCOUNT_ID="a", R2_ACCESS_KEY_ID="k", R2_SECRET_ACCESS_KEY="topsecret",
                    R2_BUCKET="b", **kw)


def with_s3(monkeypatch, s3):
    from app.services import image_storage

    monkeypatch.setattr(image_storage, "build_image_storage", lambda _settings: image_storage.R2ImageStorage(s3, "b"))


def r2_result(monkeypatch, s3):
    import asyncio

    with_s3(monkeypatch, s3)
    (result,) = asyncio.run(smoke.check_storage_reachable(r2_settings()))
    return result


def test_r2_check_is_skipped_for_local_storage():
    import asyncio

    assert asyncio.run(smoke.check_storage_reachable(settings())) == []


def test_r2_bucket_check_tells_the_cases_apart(monkeypatch):
    from tests.test_r2_storage import BucketS3

    good = r2_result(monkeypatch, BucketS3(bucket="ok"))
    assert good.level == PASS and "bucket exists" in good.detail

    missing = r2_result(monkeypatch, BucketS3(bucket="NoSuchBucket", obj="404"))
    assert missing.level == FAIL and "bucket does not exist" in missing.detail

    wrong_keys = r2_result(monkeypatch, BucketS3(bucket="403", obj="InvalidAccessKeyId"))
    assert wrong_keys.level == FAIL and "rejected these keys" in wrong_keys.detail

    object_only = r2_result(monkeypatch, BucketS3(bucket="403", obj="404"))
    assert object_only.level == PASS and "cannot inspect the bucket" in object_only.detail

    down = r2_result(monkeypatch, BucketS3(bucket="InternalError"))
    assert down.level == FAIL and "Could not reach R2" in down.detail

    for result in (good, missing, wrong_keys, object_only, down):
        assert "topsecret" not in result.detail


def test_an_unexpected_error_in_the_r2_check_is_a_failure_not_a_crash(monkeypatch):
    import asyncio

    from app.services import image_storage

    def boom(_settings):
        raise ValueError("boom with topsecret inside")

    monkeypatch.setattr(image_storage, "build_image_storage", boom)
    (result,) = asyncio.run(smoke.check_storage_reachable(r2_settings()))
    assert result.level == FAIL and "ValueError" in result.detail and "topsecret" not in result.detail


# ------------------------------------------------------------ health, report


def test_health_check_outcomes():
    ok = smoke.check_health(8080, opener=lambda url, timeout: SimpleNamespace(status=200))
    assert ok.level == PASS

    def refuse(url, timeout):
        raise ConnectionRefusedError("nope")

    assert smoke.check_health(8080, opener=refuse).level == FAIL
    assert smoke.check_health(8080, opener=lambda url, timeout: SimpleNamespace(status=503)).level == FAIL
    assert smoke.check_health(0).level == WARN


def test_the_report_and_exit_code():
    text_ok, code_ok = smoke.render([Result(PASS, "a"), Result(WARN, "b", "careful"), Result(INFO, "c")])
    assert code_ok == 0 and "READY" in text_ok and "NOT READY" not in text_ok and "WARN  b: careful" in text_ok
    text_bad, code_bad = smoke.render([Result(PASS, "a"), Result(FAIL, "b", "broken")])
    assert code_bad == 1 and "NOT READY" in text_bad and "1 failed" in text_bad
