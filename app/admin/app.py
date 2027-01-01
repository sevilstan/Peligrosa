"""The admin web panel: read-only daily numbers for the operator.

    uvicorn app.admin.app:create_app --factory --host 0.0.0.0 --port 8000

Shows counts only (users, messages, credits, Stars, pictures, provider calls);
never message text or user names. The one thing it can change is the ready-made
scene settings (free period and free reply limits). One password; sessions are signed cookies.
"""

import html
from datetime import datetime

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, select_autoescape

from app.admin.characters import collect_characters
from app.admin.daily import MAX_DAYS, DailyReport
from app.admin.security import (
    COOKIE_NAME,
    LoginLimiter,
    SessionSigner,
    check_password_strength,
    password_matches,
)
from app.services.pricing import parse_map
from app.services.scene_service import load_scene_settings, save_scene_settings
from app.services.stats_service import StatsService

_env = Environment(autoescape=select_autoescape(default=True))

_STYLE = """
:root{--bg:#f6f7f9;--fg:#1c2330;--muted:#6b7585;--card:#fff;--line:#e3e6ec;--accent:#3b5bdb;--bad:#c92a2a}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--fg:#e8ebf0;--muted:#98a2b3;--card:#1c2027;--line:#2c323c;--accent:#7c93f5;--bad:#ff8787}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:16px}h1{font-size:20px;margin:8px 0 2px}
.muted{color:var(--muted);font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}.card b{display:block;font-size:22px}
.wrap{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%;min-width:760px}th,td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{font-size:12px;color:var(--muted);font-weight:600}
tr:last-child td{border-bottom:0}.bad{color:var(--bad)}.bar{display:inline-block;height:8px;background:var(--accent);border-radius:4px;vertical-align:middle;margin-right:6px}
nav{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}nav a,button{color:var(--accent);background:none;border:0;font:inherit;cursor:pointer;text-decoration:none}
form.login{max-width:320px;margin:15vh auto;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px}
label{display:block;margin-top:8px}select,input{width:100%;padding:10px;margin:10px 0;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg);font:inherit}
form.login button{width:100%;background:var(--accent);color:#fff;padding:10px;border-radius:8px}
"""

_LOGIN = _env.from_string(
    """<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Peligrosa Yönetim</title><style>{{ style }}</style></head><body>
<form class="login" method="post" action="/login"><h1>Peligrosa</h1>
<div class="muted">Yönetim paneli</div>
<input type="password" name="password" placeholder="Parola" autocomplete="current-password" autofocus required>
{% if error %}<div class="bad">{{ error }}</div>{% endif %}
<button type="submit">Giriş</button></form></body></html>"""
)

_DASH = _env.from_string(
    """<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Peligrosa Yönetim</title><style>{{ style }}</style></head><body><main>
<nav><div><h1>Günlük takip</h1>
<div class="muted">Günler {{ tz }} saatine göre · son {{ days }} gün ·
{% if last %}son kullanıcı mesajı: {{ last }}{% else %}henüz mesaj yok{% endif %}</div></div>
<div><a href="/characters">Karakterler</a> {% for n in (7, 14, 30) %}<a href="/?days={{ n }}">{{ n }}g</a> {% endfor %}
<form method="post" action="/logout" style="display:inline"><button type="submit">Çıkış</button></form></div></nav>

<div class="cards">
<div class="card"><span class="muted">Toplam kullanıcı</span><b>{{ s.users_total }}</b></div>
<div class="card"><span class="muted">Son 24s yeni</span><b>{{ s.users_new_24h }}</b></div>
<div class="card"><span class="muted">Son 24s aktif</span><b>{{ s.users_active_24h }}</b></div>
<div class="card"><span class="muted">Toplam ödeme (Stars)</span><b>{{ s.paid_stars }}</b></div>
<div class="card"><span class="muted">Xavira kredisi (toplam)</span><b>{{ "%.1f"|format(s.provider_credits) }}</b></div>
<div class="card"><span class="muted">Teslim edilmeyen foto</span><b class="{{ 'bad' if s.provider_undelivered else '' }}">{{ s.provider_undelivered }}</b></div>
</div>

<h1 style="font-size:16px">Hazır sahneler</h1>
<div class="card">
<p>Şu an: <b style="display:inline;font-size:15px">{{ "ücretsiz dönem" if free_now else "ücretli" }}</b></p>
{% if saved %}<p>Kaydedildi.</p>{% endif %}
<form method="post" action="/scenes">
<input type="hidden" name="csrf" value="{{ csrf }}">
<label>Mod<select name="mode">
<option value="free" {{ "selected" if rules.mode == "free" }}>Ücretsiz</option>
<option value="paid" {{ "selected" if rules.mode == "paid" }}>Ücretli</option></select></label>
<label>Şu tarihe kadar ücretsiz (dahil; boş = süresiz)<input type="date" name="free_until" value="{{ rules.free_until or '' }}"></label>
<label>Ücretsiz dönemde günlük cevap<input type="number" name="daily_free" min="0" max="1000" value="{{ rules.daily_free }}" required></label>
<label>Ücretli dönemde sahne başına ücretsiz cevap<input type="number" name="paid_free" min="0" max="1000" value="{{ rules.paid_free }}" required></label>
<button type="submit">Kaydet</button></form></div>

<div class="wrap" style="margin-top:14px"><table><thead><tr><th>Gün</th><th>Yeni kullanıcı</th><th>Aktif kullanıcı</th><th>Mesaj</th>
<th>Harcanan kredi</th><th>Stars</th><th>Gelir ($)</th><th>Foto</th><th>Xavira çağrı</th><th>Başarısız</th><th>Xavira kredi</th><th>Foto maliyeti ($)</th><th>Net ($)</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{ r.day.strftime("%d.%m.%Y") }}</td><td>{{ r.new_users }}</td><td>{{ r.active_users }}</td>
<td><span class="bar" style="width:{{ (60 * r.messages / peak)|round|int }}px"></span>{{ r.messages }}</td>
<td>{{ r.credits_spent }}</td><td>{{ r.stars_paid }}</td><td>{{ "%.2f"|format(r.revenue_usd) }}</td><td>{{ r.pictures }}</td><td>{{ r.provider_calls }}</td>
<td class="{{ 'bad' if r.provider_failed else '' }}">{{ r.provider_failed }}</td><td>{{ "%.1f"|format(r.xavira_credits) }}</td>
<td>{{ "%.2f"|format(r.photo_cost_usd) }}</td><td class="{{ 'bad' if r.revenue_usd < r.photo_cost_usd else '' }}">{{ "%.2f"|format(r.revenue_usd - r.photo_cost_usd) }}</td></tr>{% endfor %}
</tbody></table></div>
{% if s.top_characters %}<h1 style="margin-top:18px;font-size:16px">En çok foto çizen karakterler</h1>
<div class="wrap"><table style="min-width:0"><thead><tr><th>Karakter</th><th>Çağrı</th><th>Xavira kredi</th></tr></thead><tbody>
{% for name, calls, cost in s.top_characters %}<tr><td>{{ name }}</td><td>{{ calls }}</td><td>{{ "%.1f"|format(cost) }}</td></tr>{% endfor %}
</tbody></table></div>{% endif %}
<p class="muted">Gelir = Stars × STAR_NET_USD. Foto maliyeti = başarılı Xavira çağrısı × XAVIRA_USD_BY_MODEL (ayarlı değilse 0). Net yalnızca foto maliyetini düşer; sohbet (Roleplay) maliyeti dahil değildir.</p>
<p class="muted">Yalnızca sayılar gösterilir: mesaj metni ve kullanıcı adı yoktur.</p>
</main></body></html>"""
)

_CHARACTERS = _env.from_string(
    """<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Peligrosa Yönetim</title><style>{{ style }}</style></head><body><main>
<nav><div><h1>Karakterler</h1>
<div class="muted">characters/*.yaml dosyaları, botun kullandığı yükleyiciyle okunur · salt okunur ·
{{ ok }} geçerli{% if bad %}, <span class="bad">{{ bad }} hatalı</span>{% endif %}</div></div>
<div><a href="/">Günlük takip</a>
<form method="post" action="/logout" style="display:inline"><button type="submit">Çıkış</button></form></div></nav>
<div class="wrap" style="margin-top:14px"><table style="min-width:640px"><thead><tr><th>Slug</th><th>Ad</th><th>Yaş</th>
<th>Varsayılan dil</th><th>Diller</th><th>Avatar</th><th>Foto kimliği</th><th>Durum</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{ r.slug }}</td><td>{{ r.name }}</td><td>{{ r.age if r.age is not none else "-" }}</td>
<td>{{ r.default_language or "-" }}</td><td>{{ r.languages|join(", ") or "-" }}</td>
<td class="{{ '' if r.has_avatar else 'bad' }}">{{ "var" if r.has_avatar else "yok" }}</td>
<td>{{ "var" if r.has_image_id else "yok" }}</td>
<td class="{{ '' if r.ok else 'bad' }}">{{ "tamam" if r.ok else r.error }}</td></tr>
{% else %}<tr><td colspan="8">Karakter dosyası bulunamadı.</td></tr>{% endfor %}
</tbody></table></div>
<p class="muted">Yalnızca özet gösterilir: sistem prompt'u, görünüm metni ve sağlayıcı kimlikleri yoktur.</p>
</main></body></html>"""
)

_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(body, status_code=status, headers=_HEADERS)


def _daily(session, settings) -> DailyReport:
    return DailyReport(
        session,
        settings.ADMIN_TIMEZONE,
        star_net_usd=getattr(settings, "STAR_NET_USD", 0.0),
        usd_by_model=parse_map(getattr(settings, "XAVIRA_USD_BY_MODEL", ""), float, "XAVIRA_USD_BY_MODEL"),
        default_model=getattr(settings, "XAVIRA_MODEL", "") or None,
    )


def create_app(
    settings=None, session_factory=None, limiter: LoginLimiter | None = None, characters_dir=None
) -> FastAPI:
    if settings is None:
        from app.core.config import settings as default_settings

        settings = default_settings
    if session_factory is None:
        from app.database.session import SessionLocal

        session_factory = SessionLocal

    check_password_strength(settings.ADMIN_PANEL_PASSWORD)
    if session_factory is None:
        raise RuntimeError("DATABASE_URL is required for the admin panel.")
    DailyReport(None, settings.ADMIN_TIMEZONE)  # fail at start-up on a bad time zone name

    signer = SessionSigner(settings.ADMIN_PANEL_PASSWORD, settings.ADMIN_SESSION_HOURS * 3600)
    limiter = limiter or LoginLimiter()
    app = FastAPI(title="Peligrosa admin", docs_url=None, redoc_url=None, openapi_url=None)

    def client_address(request: Request) -> str:
        if settings.ADMIN_TRUST_PROXY:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[0].strip()[:64]
        return request.client.host if request.client else "unknown"

    def logged_in(request: Request) -> bool:
        return signer.valid(request.cookies.get(COOKIE_NAME))

    def login_page(error: str = "", status: int = 200) -> HTMLResponse:
        return _page(_LOGIN.render(style=_STYLE, error=error), status)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}  # no data: safe for uptime monitors

    @app.get("/login")
    async def login_form(request: Request):
        return RedirectResponse("/", 303) if logged_in(request) else login_page()

    @app.post("/login")
    async def login(request: Request, password: str = Form("")):
        address = client_address(request)
        if limiter.blocked(address):
            return login_page("Çok fazla deneme. Biraz sonra tekrar dene.", 429)
        if not password_matches(password, settings.ADMIN_PANEL_PASSWORD):
            limiter.failed(address)
            return login_page("Parola yanlış.", 401)
        limiter.succeeded(address)
        response = RedirectResponse("/", 303)
        response.set_cookie(
            COOKIE_NAME,
            signer.issue(),
            max_age=signer.max_age,
            httponly=True,
            secure=settings.ADMIN_COOKIE_SECURE,
            samesite="strict",
        )
        return response

    @app.post("/logout")
    async def logout():
        response = RedirectResponse("/login", 303)
        response.delete_cookie(COOKIE_NAME)
        return response

    @app.get("/")
    async def dashboard(request: Request, days: int = 14, saved: int = 0):
        if not logged_in(request):
            return RedirectResponse("/login", 303)
        days = max(1, min(days, MAX_DAYS))
        async with session_factory() as session:
            report = await _daily(session, settings).collect(days)
            stats = await StatsService(session).collect()
            rules = await load_scene_settings(session)
        today = datetime.now(DailyReport(None, settings.ADMIN_TIMEZONE).tz).date()
        rows = report.days
        last = (
            report.last_activity.astimezone(DailyReport(None, settings.ADMIN_TIMEZONE).tz).strftime("%d.%m.%Y %H:%M")
            if isinstance(report.last_activity, datetime)
            else ""
        )
        peak = max([r.messages for r in rows] + [1])
        return _page(
            _DASH.render(
                style=_STYLE, tz=html.escape(settings.ADMIN_TIMEZONE), days=days, rows=rows, s=stats, last=last, peak=peak,
                rules=rules, free_now=rules.is_free_period(today), saved=bool(saved),
                csrf=signer.csrf_token(request.cookies[COOKIE_NAME]),
            )
        )

    @app.post("/scenes")
    async def update_scenes(
        request: Request,
        csrf: str = Form(""),
        mode: str = Form(""),
        free_until: str = Form(""),
        daily_free: str = Form(""),
        paid_free: str = Form(""),
    ):
        if not logged_in(request):
            return RedirectResponse("/login", 303)
        if not password_matches(csrf, signer.csrf_token(request.cookies[COOKIE_NAME])):
            return Response("Forbidden", status_code=403, headers=_HEADERS)
        async with session_factory() as session:
            try:
                await save_scene_settings(session, mode, free_until, daily_free, paid_free)
            except ValueError:
                return Response("Invalid value", status_code=400, headers=_HEADERS)
        return RedirectResponse("/?saved=1", 303)

    @app.get("/characters")
    async def characters(request: Request):
        if not logged_in(request):
            return RedirectResponse("/login", 303)
        rows = collect_characters(characters_dir)
        ok = sum(1 for r in rows if r.ok)
        return _page(_CHARACTERS.render(style=_STYLE, rows=rows, ok=ok, bad=len(rows) - ok))

    @app.exception_handler(404)
    async def not_found(request: Request, exc) -> Response:
        return Response("Not found", status_code=404, headers=_HEADERS)

    return app
