"""The admin web panel: who can see it, and that its daily numbers are right."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import update

from app.admin.app import create_app
from app.admin.daily import DailyReport
from app.admin.security import LoginLimiter, SessionSigner, check_password_strength, password_matches
from app.models import CreditTransaction, ImageGeneration, Message, StarPayment, User
from tests.test_conversation_engine import seed_conversation

PASSWORD = "correct horse battery"
# 12:00 UTC on 27 Nov = 15:00 in Istanbul
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


def cfg(**kw):
    base = dict(
        ADMIN_PANEL_PASSWORD=PASSWORD, ADMIN_TIMEZONE="Europe/Istanbul", ADMIN_SESSION_HOURS=12,
        ADMIN_COOKIE_SECURE=False, ADMIN_TRUST_PROXY=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://panel.test")


async def login(c, password=PASSWORD):
    return await c.post("/login", data={"password": password})


# ------------------------------------------------------------ security (no database)


def test_password_rules_and_comparison():
    check_password_strength("a" * 12)
    for weak in ("", "short", "a" * 11):
        with pytest.raises(RuntimeError):
            check_password_strength(weak)
    assert password_matches(PASSWORD, PASSWORD)
    assert not password_matches(PASSWORD + "x", PASSWORD)
    assert not password_matches("", PASSWORD)


def test_session_cookie_is_signed_expires_and_dies_with_a_new_password():
    signer = SessionSigner(PASSWORD, 3600)
    token = signer.issue()
    assert signer.valid(token)
    assert not signer.valid(None) and not signer.valid("") and not signer.valid(token + "x")
    assert not SessionSigner("another long password", 3600).valid(token)
    assert not SessionSigner(PASSWORD, -1).valid(token)  # expired

    # Correctly signed, but not an admin session.
    other = SessionSigner(PASSWORD, 3600)
    assert not other.valid(other._serializer.dumps({"admin": False}))
    assert not other.valid(other._serializer.dumps("admin"))


def test_login_limiter_blocks_one_address_then_everyone_and_recovers():
    now = [0.0]
    limiter = LoginLimiter(per_address=3, overall=5, window_seconds=100, clock=lambda: now[0])
    for _ in range(3):
        assert not limiter.blocked("a")
        limiter.failed("a")
    assert limiter.blocked("a") and not limiter.blocked("b")

    limiter.failed("b")
    limiter.failed("c")
    assert limiter.blocked("d")  # the overall ceiling: rotating addresses does not help

    now[0] = 101
    assert not limiter.blocked("a") and not limiter.blocked("d")

    limiter.failed("e")
    limiter.succeeded("e")
    assert not limiter.blocked("e")


def test_the_panel_will_not_start_unsafely():
    with pytest.raises(RuntimeError):
        create_app(cfg(ADMIN_PANEL_PASSWORD=""), session_factory=object())
    with pytest.raises(RuntimeError):
        create_app(cfg(ADMIN_PANEL_PASSWORD="short"), session_factory=object())
    with pytest.raises(Exception):
        create_app(cfg(ADMIN_TIMEZONE="Mars/Base"), session_factory=object())


# ------------------------------------------------------------ access


def test_login_flow_cookie_flags_and_logout(run_db):
    async def scenario(maker):
        app = create_app(cfg(ADMIN_COOKIE_SECURE=True), maker)
        async with client(app) as c:
            assert (await c.get("/", follow_redirects=False)).headers["location"] == "/login"

            assert (await login(c, "wrong password")).status_code == 401
            ok = await login(c)
            assert ok.status_code == 303
            cookie = ok.headers["set-cookie"].lower()
            assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie

            c.cookies.set("peligrosa_admin", ok.cookies["peligrosa_admin"])
            page = await c.get("/")
            assert page.status_code == 200 and "Günlük takip" in page.text
            assert page.headers["cache-control"] == "no-store"
            assert "frame-ancestors 'none'" in page.headers["content-security-policy"]

            await c.post("/logout")
            c.cookies.clear()
            assert (await c.get("/", follow_redirects=False)).status_code == 303

    run_db(scenario)


def test_a_forged_cookie_gets_nothing(run_db):
    async def scenario(maker):
        async with client(create_app(cfg(), maker)) as c:
            c.cookies.set("peligrosa_admin", "forged")
            assert (await c.get("/", follow_redirects=False)).status_code == 303

    run_db(scenario)


def test_repeated_wrong_passwords_lock_the_login_even_for_the_right_one(run_db):
    async def scenario(maker):
        async with client(create_app(cfg(), maker, LoginLimiter(per_address=3))) as c:
            for _ in range(3):
                assert (await login(c, "nope nope nope")).status_code == 401
            assert (await login(c)).status_code == 429

    run_db(scenario)


def test_forwarded_address_is_only_trusted_when_told_to(run_db):
    async def scenario(maker):
        for trust, expected in ((False, 429), (True, 401)):
            limiter = LoginLimiter(per_address=2)
            async with client(create_app(cfg(ADMIN_TRUST_PROXY=trust), maker, limiter)) as c:
                for i in range(3):
                    r = await c.post(
                        "/login", data={"password": "wrong wrong wrong"}, headers={"X-Forwarded-For": f"9.9.9.{i}"}
                    )
                assert r.status_code == expected

    run_db(scenario)


def test_health_and_unknown_paths_reveal_nothing(run_db):
    async def scenario(maker):
        async with client(create_app(cfg(), maker)) as c:
            assert (await c.get("/health")).json() == {"status": "ok"}
            assert (await c.get("/docs")).status_code == 404
            assert (await c.get("/openapi.json")).status_code == 404

    run_db(scenario)


# ------------------------------------------------------------ the numbers


async def seed(maker):
    user_id, character_id, conv_id = await seed_conversation(maker)
    # A message at 22:30 UTC on the 26th is 01:30 on the 27th in Istanbul.
    late_26 = datetime(2026, 11, 26, 22, 30, tzinfo=timezone.utc)
    on_27 = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)
    on_25 = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
    async with maker() as s:
        await s.execute(update(User).where(User.id == user_id).values(created_at=on_25))
        other = User(email="other@example.test", language_code="en", created_at=on_27)
        s.add(other)
        await s.flush()

        def msg(who, created, **kw):
            return Message(
                conversation_id=conv_id,
                sender_type="user" if who == "user" else "character",
                sender_user_id=user_id if who == "user" else None,
                sender_character_id=None if who == "user" else character_id,
                content="a private sentence", message_type=kw.get("kind", "text"),
                image_key=kw.get("key"), created_at=created,
            )

        s.add_all(
            [
                msg("user", late_26), msg("user", on_27), msg("user", on_25),
                Message(conversation_id=conv_id, sender_type="user", sender_user_id=other.id,
                        content="x", message_type="text", created_at=on_27),
                msg("char", on_27), msg("char", on_27, kind="image", key="a.png"),
            ]
        )
        for amount, created in [(-3, on_27), (-2, late_26), (-4, on_25), (50, on_27)]:
            s.add(CreditTransaction(user_id=user_id, amount=amount, balance_after=0, reason="x", created_at=created))
        for charge, stars, status, created in [("c1", 50, "paid", on_27), ("c2", 25, "refunded", on_27)]:
            s.add(StarPayment(user_id=user_id, telegram_charge_id=charge, product="p", stars=stars,
                              status=status, created_at=created))
        for source, status, credits, created in [
            ("provider", "ok", 2.0, on_27), ("provider", "ok", 2.0, on_27), ("provider", "refused", None, on_27),
            ("cache", "ok", None, on_27),
        ]:
            s.add(ImageGeneration(user_id=user_id, character_id=character_id, kind="photo", source=source, provider="xavira",
                                  status=status, provider_credits=credits, created_at=created))
        await s.commit()


def test_daily_rows_count_each_day_in_the_operators_time_zone(run_db):
    async def scenario(maker):
        await seed(maker)
        async with maker() as s:
            report = await DailyReport(s, "Europe/Istanbul", clock=lambda: NOW).collect(4)

        days = {r.day.isoformat(): r for r in report.days}
        assert list(days) == ["2026-11-27", "2026-11-26", "2026-11-25", "2026-11-24"]  # newest first, no gaps

        d27, d26, d25, d24 = (days[k] for k in ("2026-11-27", "2026-11-26", "2026-11-25", "2026-11-24"))
        # 22:30 UTC on the 26th belongs to the 27th in Istanbul.
        assert (d27.messages, d27.active_users) == (3, 2)
        assert (d26.messages, d25.messages, d24.messages) == (0, 1, 0)
        assert (d27.credits_spent, d25.credits_spent, d26.credits_spent) == (5, 4, 0)  # top-ups are not spending
        assert d27.stars_paid == 50  # refunded payments are not income
        assert d27.pictures == 1
        assert (d27.provider_calls, d27.provider_failed, d27.xavira_credits) == (3, 1, 4.0)  # cache is not a call
        assert (d27.new_users, d25.new_users) == (1, 1)
        assert report.last_activity.date().isoformat() == "2026-11-27"

    run_db(scenario)


def test_the_same_data_lands_on_other_days_in_utc(run_db):
    async def scenario(maker):
        await seed(maker)
        async with maker() as s:
            report = await DailyReport(s, "UTC", clock=lambda: NOW).collect(3)
        days = {r.day.isoformat(): r for r in report.days}
        assert (days["2026-11-27"].messages, days["2026-11-26"].messages) == (2, 1)

    run_db(scenario)


def test_the_page_shows_numbers_and_never_text_or_unescaped_input(run_db):
    async def scenario(maker):
        await seed(maker)
        async with client(create_app(cfg(ADMIN_TIMEZONE="Europe/Istanbul"), maker)) as c:
            r = await login(c)
            c.cookies.set("peligrosa_admin", r.cookies["peligrosa_admin"])
            for q, shown in (("14", 14), ("7", 7), ("9999", 90), ("-3", 1)):
                response = await c.get(f"/?days={q}")  # clamped, never an error
                assert response.status_code == 200 and f"son {shown} gün" in response.text
            assert (await c.get("/?days=abc")).status_code == 422
            page = (await c.get("/?days=30")).text
        assert "a private sentence" not in page
        assert "other@example.test" not in page
        assert "Toplam kullanıcı" in page

    run_db(scenario)


# ------------------------------------------------------------ characters page (read-only)
def _write_character(folder, slug, body=None):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.yaml").write_text(
        body
        or f"name: {slug.title()}\nslug: {slug}\ndescription: A test character.\n"
        "profile:\n  age: 27\nimage_character_id: SECRET-PROVIDER-ID\n"
        "appearance: SECRET appearance text\nsystem_prompt: SECRET prompt text\n",
        encoding="utf-8",
    )


def test_characters_page_needs_login_and_lists_files_without_secrets(run_db, tmp_path):
    from app.admin.characters import collect_characters

    _write_character(tmp_path, "amy")
    _write_character(tmp_path, "broken", "name: Broken\nslug: wrong-slug\ndescription: x\n")
    (tmp_path / "avatars").mkdir()
    (tmp_path / "avatars" / "amy.png").write_bytes(b"x")

    rows = {r.slug: r for r in collect_characters(tmp_path)}
    assert rows["amy"].ok and rows["amy"].has_avatar and rows["amy"].has_image_id and rows["amy"].age == 27
    assert not rows["broken"].ok and not rows["broken"].has_avatar

    async def scenario(maker):
        async with client(create_app(cfg(), maker, characters_dir=tmp_path)) as c:
            assert (await c.get("/characters", follow_redirects=False)).headers["location"] == "/login"
            ok = await login(c)
            c.cookies.set("peligrosa_admin", ok.cookies["peligrosa_admin"])
            page = await c.get("/characters")
            assert page.status_code == 200 and "Amy" in page.text and "wrong-slug" in page.text
            assert "SECRET" not in page.text
            assert page.headers["cache-control"] == "no-store"
            assert "Karakterler" in (await c.get("/")).text  # the existing dashboard links to it

    run_db(scenario)


def test_the_real_character_files_all_load_in_the_panel():
    from app.admin.characters import collect_characters

    rows = collect_characters()
    assert rows and all(r.ok for r in rows), [(r.slug, r.error) for r in rows if not r.ok]
