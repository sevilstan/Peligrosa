"""Is this deployment ready? Run it inside the bot container after a deploy:

    docker compose exec bot python -m scripts.smoke_test

Prints PASS / WARN / FAIL / INFO lines and exits 1 when anything FAILED.
It reads settings and the database only: no AI or picture call is made, so it
costs nothing. Secret values are never printed, only whether they are set.
"""

import asyncio
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select, text

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"
_AI_KEYS = {"groq": "GROQ_API_KEY", "roleplay": "ROLEPLAY_API_KEY", "openai": "OPENAI_API_KEY"}


@dataclass(frozen=True)
class Result:
    level: str
    name: str
    detail: str = ""


def check_settings(settings) -> list[Result]:
    out: list[Result] = []

    def add(level, name, detail=""):
        out.append(Result(level, name, detail))

    add(PASS if settings.TELEGRAM_BOT_TOKEN else FAIL, "Telegram bot token", "" if settings.TELEGRAM_BOT_TOKEN else "TELEGRAM_BOT_TOKEN is empty")

    provider = (settings.AI_PROVIDER or "").strip().lower()
    key = _AI_KEYS.get(provider)
    if key is None:
        add(FAIL, "Chat AI provider", f"AI_PROVIDER '{settings.AI_PROVIDER}' is not one of {', '.join(sorted(_AI_KEYS))}")
    elif not getattr(settings, key):
        add(FAIL, "Chat AI provider", f"AI_PROVIDER={provider} but {key} is empty")
    elif provider == "groq" and settings.APP_ENV == "production":
        add(FAIL, "Chat AI provider", "AI_PROVIDER=groq is for free local testing only: production must use roleplay (set AI_PROVIDER=roleplay and ROLEPLAY_API_KEY)")
    else:
        add(PASS, "Chat AI provider", f"{provider} key is set")

    add(PASS if settings.APP_ENV == "production" else WARN, "Environment", f"APP_ENV={settings.APP_ENV}")
    add(PASS if settings.HEALTH_PORT else WARN, "Health endpoint", "" if settings.HEALTH_PORT else "HEALTH_PORT is 0: the container health check cannot work")

    if settings.ADMIN_TELEGRAM_IDS.strip():
        add(PASS, "Operators", "ADMIN_TELEGRAM_IDS is set (error alerts and /stats)")
    else:
        add(WARN, "Operators", "ADMIN_TELEGRAM_IDS is empty: no error alerts, no /stats")

    if settings.CREDITS_ENABLED:
        add(PASS if settings.SUPPORT_CONTACT.strip() else WARN, "Payments", "credits on" + ("" if settings.SUPPORT_CONTACT.strip() else "; SUPPORT_CONTACT is empty (Telegram requires a support contact for Stars)"))
    else:
        add(INFO, "Payments", "CREDITS_ENABLED is off: chatting is free and nothing can be bought")

    if settings.IMAGES_ENABLED:
        if settings.XAVIRA_API_KEY:
            add(PASS, "Pictures", "on, Xavira key is set")
        else:
            add(FAIL, "Pictures", "IMAGES_ENABLED is on but XAVIRA_API_KEY is empty")
    else:
        add(INFO, "Pictures", "IMAGES_ENABLED is off")

    storage = (settings.IMAGE_STORAGE or "local").strip().lower()
    if storage == "r2":
        try:
            from app.services.image_storage import build_image_storage

            build_image_storage(settings)
            add(PASS, "Picture storage", "Cloudflare R2 settings are complete")
        except RuntimeError as exc:
            add(FAIL, "Picture storage", str(exc))
    elif storage == "local":
        add(INFO, "Picture storage", "local folder (the 'images' volume): back that volume up too")
    else:
        add(FAIL, "Picture storage", "IMAGE_STORAGE must be 'local' or 'r2'")

    add(INFO, "Admin panel", "password is set" if settings.ADMIN_PANEL_PASSWORD else "off (no ADMIN_PANEL_PASSWORD)")
    return out


async def check_database(session_factory, expected_heads: set[str]) -> list[Result]:
    if session_factory is None:
        return [Result(FAIL, "Database", "DATABASE_URL is not set")]
    out: list[Result] = []
    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
            out.append(Result(PASS, "Database connection"))
            rows = (await session.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
    except Exception as exc:  # any failure here is a deploy problem; show its type, never the URL
        out.append(Result(FAIL, "Database", f"{type(exc).__name__}: run 'alembic upgrade head' and check DATABASE_URL"))
        return out
    current = set(rows)
    if current == expected_heads:
        out.append(Result(PASS, "Migrations", "database is at the latest revision"))
    else:
        out.append(Result(FAIL, "Migrations", "database is not at the latest revision: run 'alembic upgrade head'"))
    return out


async def check_characters(session_factory, settings, loader) -> list[Result]:
    from app.models.character import Character

    out: list[Result] = []
    async with session_factory() as session:
        slugs = list((await session.execute(select(Character.slug).where(Character.is_active.is_(True)).order_by(Character.sort_order, Character.slug))).scalars())
    if not slugs:
        return [Result(FAIL, "Characters", "no active characters in the database (the bot syncs YAML files at start-up; check the logs)")]
    out.append(Result(PASS, "Characters", f"{len(slugs)} active"))

    if not settings.IMAGES_ENABLED:
        return out
    without = []
    for slug in slugs:
        try:
            definition = loader.load(slug)
        except Exception as exc:
            out.append(Result(FAIL, "Character file", f"{slug}: {exc}"))
            continue
        if definition is None or not definition.image_character_id:
            without.append(slug)
    if without:
        out.append(Result(WARN, "Picture characters", "no image_character_id (they cannot send photos): " + ", ".join(without)))
    else:
        out.append(Result(PASS, "Picture characters", "every active character can send photos"))
    return out


def check_health(port: int, opener=urllib.request.urlopen) -> Result:
    if not port:
        return Result(WARN, "Bot /health", "HEALTH_PORT is 0")
    try:
        response = opener(f"http://127.0.0.1:{port}/health", timeout=4)
        status = getattr(response, "status", 200)
    except Exception as exc:
        return Result(FAIL, "Bot /health", f"no answer ({type(exc).__name__}): is the bot running?")
    return Result(PASS if status == 200 else FAIL, "Bot /health", f"HTTP {status}")


async def check_storage_reachable(settings) -> list[Result]:
    if (settings.IMAGE_STORAGE or "local").strip().lower() != "r2":
        return []
    try:
        from app.services.image_storage import ImageStorageError, build_image_storage

        storage = build_image_storage(settings)
        proven = await storage.check_bucket()
    except ImageStorageError as exc:
        return [Result(FAIL, "R2 bucket", str(exc))]
    except Exception as exc:
        return [Result(FAIL, "R2 bucket", f"not reachable ({type(exc).__name__}): check the R2_* settings")]
    if proven == "bucket":
        return [Result(PASS, "R2 bucket", "the bucket exists and these keys can use it")]
    return [Result(PASS, "R2 bucket", "keys work for pictures (the token cannot inspect the bucket itself, which is fine)")]


def render(results: list[Result]) -> tuple[str, int]:
    lines = [f"{r.level:<5} {r.name}" + (f": {r.detail}" if r.detail else "") for r in results]
    counts = {level: sum(r.level == level for r in results) for level in (PASS, WARN, FAIL, INFO)}
    lines.append("")
    lines.append(f"{counts[PASS]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed")
    lines.append("READY" if not counts[FAIL] else "NOT READY: fix the FAIL lines above")
    return "\n".join(lines), 1 if counts[FAIL] else 0


def alembic_heads() -> set[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    return set(ScriptDirectory.from_config(config).get_heads())


async def main() -> int:
    from app.core.config import settings
    from app.database.session import SessionLocal
    from app.services.character_definition_loader import CharacterDefinitionLoader

    results = check_settings(settings)
    results += await check_database(SessionLocal, alembic_heads())
    if not any(r.level == FAIL and r.name in ("Database", "Migrations") for r in results):
        results += await check_characters(SessionLocal, settings, CharacterDefinitionLoader())
    results.append(check_health(settings.HEALTH_PORT))
    results += await check_storage_reachable(settings)

    report, code = render(results)
    print(report)
    return code


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
