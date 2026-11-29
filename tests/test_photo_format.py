"""Pictures go to Telegram under their real format, and failures say why."""

import logging

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendPhoto

from app.telegram.photo_files import photo_file, telegram_reason
from tests.image_fakes import FakeImageProvider
from tests.telegram_harness import message_update
from tests.test_art_and_group_photos import credits_on  # noqa: F401
from tests.test_image_flow import started, yes

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 20
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"x" * 20


@pytest.mark.parametrize("data,name", [(PNG, "photo.png"), (JPEG, "photo.jpg"), (WEBP, "photo.webp"), (b"???", "photo.jpg")])
def test_photo_file_is_named_after_the_real_format(data, name):
    assert photo_file(data).filename == name


@pytest.mark.parametrize("data,name", [(PNG, "photo.png"), (JPEG, "photo.jpg"), (WEBP, "photo.webp")])
def test_a_generated_picture_is_uploaded_under_its_real_extension(run_db, tmp_path, credits_on, monkeypatch, data, name):
    async def fake(self, prompt, character_ref=None):
        return data

    monkeypatch.setattr(FakeImageProvider, "generate_image", fake)

    async def scenario(maker):
        bot, _ = await started(maker, tmp_path)
        await bot.send(message_update("/photo"))
        await yes(bot)
        sent = bot.session.named("SendPhoto")
        assert [call["photo"].filename for call in sent] == [name]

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


@pytest.mark.parametrize("data,ext", [(PNG, "png"), (JPEG, "jpg"), (WEBP, "webp")])
def test_the_gallery_uploads_pictures_under_their_real_extension(run_db, tmp_path, data, ext):
    from tests.telegram_harness import callback_update
    from tests.test_picture_gallery import seed

    async def scenario(maker):
        bot, feat = await started(maker, tmp_path)
        original = feat.storage.save

        async def save_format_under_test(_data, _ext):
            return await original(data, ext)

        feat.storage.save = save_format_under_test
        await seed(maker, feat, 1001, "amy", ["a"])
        await bot.send(message_update("/gallery"))
        await bot.send(callback_update("pic:0", has_photo=True))
        assert bot.session.named("SendPhoto")[-1]["photo"].filename == f"photo.{ext}"
        assert bot.session.named("EditMessageMedia")[-1]["media"]["media"].filename == f"photo.{ext}"

    run_db(scenario)
