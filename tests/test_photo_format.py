"""Telegram gets a JPEG copy of every picture; the stored original stays as it is."""

import asyncio
import io
import logging

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendPhoto
from PIL import Image
from sqlalchemy import func, select

from app.models import CreditTransaction
from app.providers.image_base import image_extension
from app.telegram import photo_files
from app.telegram.photo_files import UnusablePicture, telegram_photo, telegram_reason
from tests.image_fakes import FakeImageProvider
from tests.telegram_harness import callback_update, message_update
from tests.test_art_and_group_photos import credits_on  # noqa: F401
from tests.test_image_flow import image_messages, started, yes
from tests.test_picture_gallery import seed


def encode(fmt, size=(64, 48), mode="RGB", **kw):
    out = io.BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 0)).save(out, fmt, **kw)
    return out.getvalue()


PNG = encode("PNG")
JPEG = encode("JPEG")
WEBP = encode("WEBP")
FORMATS = [(PNG, "png"), (JPEG, "jpg"), (WEBP, "webp")]


def convert(data):
    return asyncio.run(telegram_photo(data))


def is_jpeg(file):
    return file.filename == "photo.jpg" and file.data.startswith(b"\xff\xd8\xff") and image_extension(file.data) == "jpg"


@pytest.mark.parametrize("data,ext", FORMATS)
def test_every_format_becomes_a_jpeg(data, ext):
    assert is_jpeg(convert(data))


def test_transparency_is_flattened_onto_white():
    out = convert(encode("PNG", mode="RGBA"))
    pixel = Image.open(io.BytesIO(out.data)).getpixel((1, 1))
    assert min(pixel) > 240


def test_big_pictures_are_scaled_down_keeping_proportions():
    out = convert(encode("PNG", size=(6000, 3000)))
    width, height = Image.open(io.BytesIO(out.data)).size
    assert max(width, height) == photo_files.MAX_SIDE and width == 2 * height


def test_small_pictures_are_not_enlarged():
    assert Image.open(io.BytesIO(convert(PNG).data)).size == (64, 48)


@pytest.mark.parametrize("bad", [b"", b"not a picture", PNG[: len(PNG) // 2], b"\x89PNG\r\n\x1a\n" + b"junk" * 10, WEBP[:20]])
def test_broken_files_are_refused_cleanly(bad):
    with pytest.raises(UnusablePicture):
        convert(bad)


def test_a_decompression_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(photo_files, "MAX_PIXELS", 100)
    with pytest.raises(UnusablePicture):
        convert(PNG)  # 64x48 = 3072 pixels


def test_a_picture_that_stays_too_heavy_is_refused(monkeypatch):
    monkeypatch.setattr(photo_files, "MAX_BYTES", 10)
    with pytest.raises(UnusablePicture):
        convert(PNG)


@pytest.mark.parametrize("data,ext", FORMATS)
def test_photo_command_sends_a_jpeg_and_keeps_the_original(run_db, tmp_path, credits_on, monkeypatch, data, ext):
    async def fake(self, prompt, character_ref=None, **kwargs):
        return data

    monkeypatch.setattr(FakeImageProvider, "generate_image", fake)

    async def scenario(maker):
        bot, _ = await started(maker, tmp_path)
        await bot.send(message_update("/photo"))
        await yes(bot)
        (sent,) = bot.session.named("SendPhoto")
        assert is_jpeg(sent["photo"])
        stored = [p for p in tmp_path.rglob(f"*.{ext}") if p.is_file()]
        assert [p.read_bytes() for p in stored] == [data]  # the original, byte for byte

    run_db(scenario)


def test_a_broken_generated_picture_is_refunded_and_not_sent(run_db, tmp_path, credits_on, monkeypatch):
    async def fake(self, prompt, character_ref=None, **kwargs):
        return b"\x89PNG\r\n\x1a\n" + b"junk" * 10

    monkeypatch.setattr(FakeImageProvider, "generate_image", fake)

    async def scenario(maker):
        bot, _ = await started(maker, tmp_path)
        await bot.send(message_update("/photo"))
        await yes(bot)
        assert not bot.session.named("SendPhoto")
        assert await image_messages(maker) == 0
        async with maker() as s:
            refunds = (await s.execute(select(func.count()).select_from(CreditTransaction).where(CreditTransaction.reason == "refund"))).scalar_one()
        assert refunds == 1

    run_db(scenario)


@pytest.mark.parametrize("data,ext", FORMATS)
def test_the_gallery_and_slider_send_jpegs_too(run_db, tmp_path, data, ext):
    async def scenario(maker):
        bot, feat = await started(maker, tmp_path)
        original = feat.storage.save

        async def save_format_under_test(_data, _ext):
            return await original(data, ext)

        feat.storage.save = save_format_under_test
        keys = await seed(maker, feat, 1001, "amy", ["a"])
        await bot.send(message_update("/gallery"))
        await bot.send(callback_update("pic:0", has_photo=True))
        assert is_jpeg(bot.session.named("SendPhoto")[-1]["photo"])
        assert is_jpeg(bot.session.named("EditMessageMedia")[-1]["media"]["media"])
        assert await feat.storage.load(keys[0]) == data  # still the original

    run_db(scenario)


def test_a_broken_stored_file_is_skipped_in_the_gallery(run_db, tmp_path):
    async def scenario(maker):
        bot, feat = await started(maker, tmp_path)
        original = feat.storage.save
        blobs = iter([PNG, b"\x89PNG\r\n\x1a\njunk"])  # oldest ok, newest broken

        async def save_next(_data, _ext):
            return await original(next(blobs), "png")

        feat.storage.save = save_next
        await seed(maker, feat, 1001, "amy", ["a", "b"])
        await bot.send(message_update("/gallery"))
        (sent,) = bot.session.named("SendPhoto")
        assert is_jpeg(sent["photo"])
        assert "2/2" in sent["caption"]  # the broken newest one was skipped

    run_db(scenario)


def test_telegram_reason_keeps_the_description_without_urls():
    exc = TelegramBadRequest(
        method=SendPhoto(chat_id=1, photo="x"),
        message="Bad Request: IMAGE_PROCESS_FAILED see https://pub-abc.r2.dev/a.webp?token=secret now",
    )
    reason = telegram_reason(exc)
    assert "IMAGE_PROCESS_FAILED" in reason
    assert "r2.dev" not in reason and "secret" not in reason
    assert reason.startswith("TelegramBadRequest: ")


def test_telegram_reason_is_short_and_safe_for_other_errors():
    long = TelegramBadRequest(method=SendPhoto(chat_id=1, photo="x"), message="Bad Request: " + "a" * 1000)
    assert len(telegram_reason(long)) < 260
    assert telegram_reason(ValueError("secret")) == "ValueError"
    assert telegram_reason(TelegramNetworkError(method=SendPhoto(chat_id=1, photo="x"), message="boom")).startswith("TelegramNetworkError")


def test_the_real_telegram_description_reaches_the_log(run_db, tmp_path, credits_on, caplog):
    async def scenario(maker):
        bot, _ = await started(maker, tmp_path)
        bot.session.photo_error = "Bad Request: IMAGE_PROCESS_FAILED"
        await bot.send(message_update("/photo"))
        with caplog.at_level(logging.WARNING):
            await yes(bot)

    run_db(scenario)
    assert "A photo could not be delivered: TelegramBadRequest: " in caplog.text
    assert "IMAGE_PROCESS_FAILED" in caplog.text


def test_a_provider_failure_reaches_the_log_with_stage_and_reason(run_db, tmp_path, credits_on, caplog):
    from app.providers.image_base import ImageGenerationError
    from tests.test_photo_delivery import refunds
    from tests.test_image_flow import user_credits

    async def scenario(maker):
        bot, feat = await started(maker, tmp_path)
        feat.provider.error = ImageGenerationError("The download is not a picture.", stage="download", reason="not_image")
        await bot.send(message_update("/photo"))
        with caplog.at_level(logging.WARNING):
            await yes(bot)
        assert not bot.session.named("SendPhoto")
        assert await refunds(maker) == 1  # credit behaviour is unchanged
        assert await user_credits(maker) == 20

    run_db(scenario)
    assert "A photo could not be delivered: ImageGenerationError stage=download reason=not_image" in caplog.text


def test_telegram_reason_names_the_stage_and_reason_of_image_errors():
    from app.providers.image_base import ImageGenerationError

    assert telegram_reason(ImageGenerationError("x", stage="poll", reason="failed")) == "ImageGenerationError stage=poll reason=failed"
    assert telegram_reason(ImageGenerationError("plain")) == "ImageGenerationError stage=- reason=-"
    assert "secret" not in telegram_reason(ImageGenerationError("secret prompt", stage="create", reason="http_status"))
