"""Helpers for sending generated pictures to Telegram."""

import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile

from app.providers.image_base import image_extension

_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_MAX_DESCRIPTION = 200


def photo_file(data: bytes) -> BufferedInputFile:
    """The upload, named after what the bytes really are (png/jpg/webp).

    Telegram looks at the file name; a WEBP uploaded as "photo.jpg" can be
    rejected. Unknown bytes keep the old .jpg name (Telegram will say why).
    """
    return BufferedInputFile(data, filename=f"photo.{image_extension(data) or 'jpg'}")


def telegram_reason(exc: BaseException) -> str:
    """Telegram's own error text, safe to log: no URLs, one short line.

    Falls back to the exception type for anything that is not a Telegram error.
    """
    if not isinstance(exc, TelegramAPIError):
        return type(exc).__name__
    text = _URL.sub("<url>", " ".join((exc.message or "").split()))
    if len(text) > _MAX_DESCRIPTION:
        text = text[:_MAX_DESCRIPTION] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
