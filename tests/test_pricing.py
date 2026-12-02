"""Photo prices per model, what a picture costs us, and what credits earn."""

import logging
import math

import pytest

from app.admin.daily import DailyReport
from app.core.config import settings
from app.models import ImageGeneration
from app.services.credit_service import CreditConfig
from app.services.pricing import Pack, credits_for_revenue, lookup, parse_map, quote, usd_per_credit
from scripts import pricing as cli
from tests.image_fakes import FakeImageProvider
from tests.test_admin_panel import NOW, seed
from tests.test_image_flow import OFFER_MESSAGE_ID, set_credits, started, user_credits, yes
from tests.telegram_harness import message_update

PACKS = [Pack(100, 50), Pack(300, 125), Pack(1000, 350)]


# --------------------------------------------------------------- the settings


def test_a_price_list_is_parsed_and_typos_are_skipped(caplog):
    caplog.set_level(logging.WARNING)
    assert parse_map("realistic-v2:100, semireal-v1:60", int) == {"realistic-v2": 100, "semireal-v1": 60}
    assert parse_map("a:1,,b:x,c,:5,d:-1,e:nan,a:9", float, "T") == {"a": 1.0}  # first wins, bad ones skipped
    assert parse_map("", int) == {} and parse_map(None, int) == {}
    assert "Ignoring an invalid T entry" in caplog.text


def test_the_model_price_falls_back_to_the_plain_price():
    config = CreditConfig(image_cost=5, art_cost=10, image_cost_by_model=(("realistic-v2", 100),), art_cost_by_model=(("realistic-v2", 200),))
    assert config.photo_cost("realistic-v2") == 100
    assert config.photo_cost("realistic-v2", art=True) == 200
    assert config.photo_cost("other") == 5 and config.photo_cost("other", art=True) == 10
    assert config.photo_cost(None) == 5


def test_the_credit_config_reads_the_price_lists_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "IMAGE_COST_BY_MODEL", "realistic-v2:100,bad")
    monkeypatch.setattr(settings, "ART_COST_BY_MODEL", "realistic-v2:200")
    config = CreditConfig.from_settings(settings)
    assert config.photo_cost("realistic-v2") == 100 and config.photo_cost("realistic-v2", art=True) == 200


def test_lookup():
    assert lookup({"a": 1}, "a", 9) == 1 and lookup({"a": 1}, "b", 9) == 9 and lookup({"a": 1}, None, 9) == 9


# --------------------------------------------------------------- the maths


def test_the_owners_numbers_give_one_hundred_credits_in_the_best_pack():
    # $40 bought 550 pictures; selling them should earn $250.
    q = quote(40 / 550, 250 / 550, PACKS, 0.013, current_price=5)
    assert math.isclose(q.cost_per_photo, 0.0727, abs_tol=1e-4)
    assert math.isclose(q.revenue_per_photo, 0.4545, abs_tol=1e-4)
    assert [line.credits_needed for line in q.lines] == [70, 84, 100]
    assert q.safe_price == 100


def test_the_safe_price_meets_the_target_in_every_pack():
    q = quote(40 / 550, 250 / 550, PACKS, 0.013)
    for line in q.lines:
        assert q.safe_price * line.usd_per_credit >= q.revenue_per_photo - 1e-9


def test_the_old_price_of_five_credits_loses_money_in_every_pack():
    q = quote(40 / 550, 250 / 550, PACKS, 0.013, current_price=5)
    assert all(line.margin_now < 0 for line in q.lines)
    q = quote(40 / 550, 250 / 550, PACKS, 0.013, current_price=100)
    assert all(line.margin_now > 0 for line in q.lines)


def test_credits_for_revenue_rounds_up_and_is_at_least_one():
    pack = Pack(1000, 350)
    assert usd_per_credit(pack, 0.013) == pytest.approx(0.00455)
    assert credits_for_revenue(0.00455, pack, 0.013) == 1
    assert credits_for_revenue(0.0046, pack, 0.013) == 2
    assert credits_for_revenue(0.0000001, pack, 0.013) == 1


@pytest.mark.parametrize("args", [(0.07, -1, PACKS, 0.013), (0.07, 0.4, PACKS, 0), (0.07, 0.4, [], 0.013), (-1, 0.4, PACKS, 0.013)])
def test_nonsense_inputs_are_refused(args):
    with pytest.raises(ValueError):
        quote(*args)


# ------------------------------------------------------------------ the script


def test_the_script_prints_the_table_and_warns_about_a_losing_price(capsys, monkeypatch):
    monkeypatch.setattr(settings, "CREDIT_PACKS", "100:50,300:125,1000:350")
    monkeypatch.setattr(settings, "IMAGE_COST_BY_MODEL", "")
    monkeypatch.setattr(settings, "XAVIRA_MODEL", "")
    assert cli.main(["--spend", "40", "--photos", "550", "--revenue", "250", "--star-usd", "0.013", "--price", "5"]) == 0
    out = capsys.readouterr().out
    assert "Safe price" in out and "100 credits per photo" in out and "WARNING" in out and "$0.0727" in out


def test_the_script_is_quiet_about_warnings_at_a_good_price(capsys, monkeypatch):
    monkeypatch.setattr(settings, "CREDIT_PACKS", "100:50,300:125,1000:350")
    assert cli.main(["--spend", "40", "--photos", "550", "--revenue", "250", "--star-usd", "0.013", "--price", "100"]) == 0
    assert "WARNING" not in capsys.readouterr().out


def test_the_script_reads_the_current_price_from_the_settings(capsys, monkeypatch):
    monkeypatch.setattr(settings, "CREDIT_PACKS", "1000:350")
    monkeypatch.setattr(settings, "XAVIRA_MODEL", "realistic-v2")
    monkeypatch.setattr(settings, "IMAGE_COST_BY_MODEL", "realistic-v2:100")
    cli.main(["--spend", "40", "--photos", "550", "--revenue", "250", "--star-usd", "0.013"])
    assert "WARNING" not in capsys.readouterr().out


def test_the_script_refuses_bad_numbers(capsys):
    assert cli.main(["--spend", "0", "--photos", "550", "--revenue", "250"]) == 2
    assert "Error" in capsys.readouterr().err


# --------------------------------------------------- the daily money numbers


def test_the_daily_report_shows_revenue_and_photo_cost(run_db):
    async def scenario(maker):
        await seed(maker)
        async with maker() as s:
            report = await DailyReport(
                s, "Europe/Istanbul", clock=lambda: NOW,
                star_net_usd=0.013, usd_by_model={"realistic-v2": 0.0727}, default_model="realistic-v2",
            ).collect(4)
        d27 = {r.day.isoformat(): r for r in report.days}["2026-11-27"]
        assert d27.revenue_usd == pytest.approx(50 * 0.013)  # refunded payments are not income
        # two delivered provider calls; the refused one and the cache hit cost nothing
        assert d27.photo_cost_usd == pytest.approx(2 * 0.0727)

    run_db(scenario)


def test_each_model_uses_its_own_cost_and_unknown_ones_the_default(run_db):
    async def scenario(maker):
        await seed(maker)
        async with maker() as s:
            template = (await s.execute(__import__("sqlalchemy").select(ImageGeneration).where(ImageGeneration.status == "ok", ImageGeneration.source == "provider"))).scalars().first()
            for model in ("cheap", "hd_portrait"):
                s.add(ImageGeneration(user_id=template.user_id, character_id=template.character_id, kind="photo", source="provider",
                                      provider="xavira", status="ok", model=model, created_at=template.created_at))
            await s.commit()
            report = await DailyReport(
                s, "Europe/Istanbul", clock=lambda: NOW,
                usd_by_model={"cheap": 0.01, "realistic-v2": 0.0727}, default_model="realistic-v2",
            ).collect(4)
        d27 = {r.day.isoformat(): r for r in report.days}["2026-11-27"]
        # 2 seeded rows (model None) + the old resolution label -> default model; "cheap" -> its own
        assert d27.photo_cost_usd == pytest.approx(3 * 0.0727 + 0.01)

    run_db(scenario)


def test_without_prices_the_money_columns_are_zero_not_an_error(run_db):
    async def scenario(maker):
        await seed(maker)
        async with maker() as s:
            report = await DailyReport(s, "Europe/Istanbul", clock=lambda: NOW).collect(4)
        assert all(r.revenue_usd == 0 and r.photo_cost_usd == 0 for r in report.days)

    run_db(scenario)


# ------------------------------------------------------- the bot charges it


class ModelProvider(FakeImageProvider):
    model = "realistic-v2"


@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setattr(settings, "CREDITS_ENABLED", True)
    monkeypatch.setattr(settings, "TRIAL_CREDITS", 10)
    monkeypatch.setattr(settings, "IMAGE_COST", 5)
    monkeypatch.setattr(settings, "IMAGE_COST_BY_MODEL", "realistic-v2:100")


def test_the_offer_and_the_charge_use_the_model_price(run_db, tmp_path, priced):
    from tests.telegram_harness import callback_update  # noqa: F401
    from app.telegram.texts import t

    async def scenario(maker):
        bot, _ = await started(maker, tmp_path, image_provider=ModelProvider())
        await bot.send(message_update("hello"))  # the free trial is given on the first paid action
        await bot.send(message_update("/photo"))
        await set_credits(maker, 250)  # after the lazy trial grant
        assert bot.texts()[-1] == t("en", "img_offer", name="Amy", cost=100)
        await yes(bot)
        assert await user_credits(maker) == 150  # 100 credits for this model, not 5

    run_db(scenario)


def test_a_model_without_its_own_price_keeps_the_plain_price(run_db, tmp_path, priced):
    async def scenario(maker):
        bot, _ = await started(maker, tmp_path)  # FakeImageProvider has no model
        await bot.send(message_update("hello"))  # the free trial is given on the first paid action
        await bot.send(message_update("/photo"))
        await set_credits(maker, 250)  # after the lazy trial grant
        await yes(bot)
        assert await user_credits(maker) == 245

    run_db(scenario)


def test_too_few_credits_for_the_model_price_is_explained_and_nothing_is_charged(run_db, tmp_path, priced):
    async def scenario(maker):
        bot, _ = await started(maker, tmp_path, image_provider=ModelProvider())
        await bot.send(message_update("hello"))  # the free trial is given on the first paid action
        await bot.send(message_update("/photo"))
        await set_credits(maker, 99)
        await yes(bot)
        assert await user_credits(maker) == 99
        assert not bot.session.named("SendPhoto")

    run_db(scenario)


def test_the_provider_model_label_is_the_resolution_unless_set():
    from app.providers.xavira_provider import XaviraImageProvider

    assert XaviraImageProvider("k").model == "hd_portrait"
    assert XaviraImageProvider("k", model="realistic-v2").model == "realistic-v2"
    assert XaviraImageProvider("k", model="  ").model == "hd_portrait"
