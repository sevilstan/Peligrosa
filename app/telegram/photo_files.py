"""Helpers for sending generated pictures to Telegram."""

import asyncio
import io
import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile
from PIL import Image, ImageOps

from app.providers.image_base import ImageGenerationError


_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_MAX_DESCRIPTION = 200


class UnusablePicture(ValueError):
    """The bytes are not a picture Telegram can be given (corrupt, empty, huge)."""


MAX_SIDE = 2560  # Telegram shrinks anything larger anyway
MAX_PIXELS = 50_000_000  # refuse decompression bombs
MAX_BYTES = 9 * 1024 * 1024  # Telegram's photo limit is 10 MB
_QUALITIES = (90, 80, 70, 60)


def _to_jpeg(data: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise UnusablePicture("picture is too large")
            image.load()
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                image = flat
            else:
                image = image.convert("RGB")
            image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            for quality in _QUALITIES:
                out = io.BytesIO()
                image.save(out, "JPEG", quality=quality, optimize=True)
                if out.tell() <= MAX_BYTES:
                    return out.getvalue()
            raise UnusablePicture("picture is too heavy")
    except UnusablePicture:
        raise
    except Exception as exc:  # Pillow raises many kinds for broken files
        raise UnusablePicture(type(exc).__name__) from exc


async def telegram_photo(data: bytes) -> BufferedInputFile:
    """A JPEG copy of the picture for Telegram (the stored original is untouched).

    Re-encoding sidesteps format quirks (Xavira sends WEBP) and size limits.
    Raises UnusablePicture for files that are not usable pictures.
    """
    jpeg = await asyncio.to_thread(_to_jpeg, data)
    return BufferedInputFile(jpeg, filename="photo.jpg")


def telegram_reason(exc: BaseException) -> str:
    """Why a picture failed, safe to log: no URLs, one short line.

    Telegram errors give Telegram's own text; image-provider errors give their
    fixed stage/reason words; anything else gives only the exception type.
    """
    if isinstance(exc, ImageGenerationError):
        return f"{type(exc).__name__} stage={exc.stage or '-'} reason={exc.reason or '-'}"
    if isinstance(exc, UnusablePicture):
        return f"UnusablePicture: {exc}"
    if not isinstance(exc, TelegramAPIError):
        return type(exc).__name__
    text = _URL.sub("<url>", " ".join((exc.message or "").split()))
    if len(text) > _MAX_DESCRIPTION:
        text = text[:_MAX_DESCRIPTION] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__
