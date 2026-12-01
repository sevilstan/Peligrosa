from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "Peligrosa"
    APP_ENV: str = "development"
    DEBUG: bool = False

    TELEGRAM_BOT_TOKEN: str = ""

    DATABASE_URL: str = ""

    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4.1-mini"

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-20b"

    # Which provider answers the characters: "groq" or "roleplay".
    AI_PROVIDER: str = "groq"

    ROLEPLAY_API_KEY: str = ""
    ROLEPLAY_BASE_URL: str = "https://api.roleplayapi.com/v1"
    ROLEPLAY_MODEL: str = "uncensored"
    # An operator alert is logged when the balance (X-Balance-USD) drops below this.
    ROLEPLAY_LOW_BALANCE_USD: float = 3.0

    # Print every SQL statement. Off by default and independent of DEBUG:
    # statements carry parameters, which include users' message text.
    SQL_ECHO: bool = False

    # Applies to every AI provider call (chat replies, summaries, memory
    # extraction). A slow provider must not hang a conversation forever.
    AI_REQUEST_TIMEOUT_SECONDS: float = 30.0
    AI_MAX_RETRIES: int = 2

    # Characters writing first (initiative). Off until the operator enables it,
    # and even then only for users who opted in with /proactive.
    # Replies arrive as a few short bubbles with typing pauses (one AI call).
    PACING_ENABLED: bool = True
    PACING_MAX_BUBBLES: int = 3
    PACING_MAX_TOTAL_SECONDS: float = 5.0

    INITIATIVE_ENABLED: bool = False
    INITIATIVE_CHECK_SECONDS: int = 900
    INITIATIVE_MIN_IDLE_HOURS: float = 6.0  # silence before a character may write
    INITIATIVE_MAX_IDLE_DAYS: float = 7.0  # after this the user is considered gone
    INITIATIVE_MIN_GAP_HOURS: float = 24.0  # at most one initiative per user per gap
    INITIATIVE_QUIET_START_HOUR: int = 22  # no initiative between start and end
    INITIATIVE_QUIET_END_HOUR: int = 9
    INITIATIVE_UTC_OFFSET_HOURS: int = 3  # Telegram does not tell us the time zone
    INITIATIVE_MAX_PER_CHECK: int = 5  # cost guard per check

    # Stay inside the provider's limits (Groq free tier: 30 requests/minute).
    # Extra requests wait in line; after AI_MAX_QUEUE_WAIT_SECONDS the user is
    # asked to try again. Counted per process: run one bot per API key.
    AI_MAX_REQUESTS_PER_MINUTE: int = 25
    AI_MAX_CONCURRENT_REQUESTS: int = 4
    AI_MAX_QUEUE_WAIT_SECONDS: float = 60.0

    # Credits. Off = no limits (development). When on, every new user gets
    # TRIAL_CREDITS once; a subscriber spends nothing but is capped per day.
    CREDITS_ENABLED: bool = False
    TRIAL_CREDITS: int = 10
    MESSAGE_COST: int = 1
    # A group message costs MESSAGE_COST for every character in the group.
    GROUP_CREATE_COST: int = 50
    IMAGE_COST: int = 100
    ART_COST: int = 100  # "Create art": a free-text picture is never cached, so it costs more
    # Prices and costs per image MODEL ("model:value,model:value"). XAVIRA_MODEL names
    # the model the Xavira characters use (set at Xavira, we cannot see it): it picks
    # the entries below. Not listed -> IMAGE_COST / ART_COST above; cost unknown -> 0.
    XAVIRA_MODEL: str = ""
    IMAGE_COST_BY_MODEL: str = ""  # credits a photo costs the user, e.g. "realistic-v2:100"
    ART_COST_BY_MODEL: str = ""  # credits "Create art" costs, e.g. "realistic-v2:200"
    XAVIRA_USD_BY_MODEL: str = ""  # USD one picture costs us, e.g. "realistic-v2:0.0727"
    STAR_NET_USD: float = 0.013  # what 1 Star pays us after store/Telegram fees (check your payouts)

    # Pictures in chats (Xavira). Off until IMAGES_ENABLED=true and a key is set.
    IMAGES_ENABLED: bool = False
    XAVIRA_API_KEY: str = ""
    XAVIRA_BASE_URL: str = "https://api.xavira.ai"
    XAVIRA_RESOLUTION: str = "hd_portrait"  # sd_portrait is faster, same credit cost
    XAVIRA_MAX_WAIT_SECONDS: float = 60.0
    XAVIRA_LOW_BALANCE: int = 5  # operator alert when Xavira credits fall below this
    XAVIRA_CREDITS_PER_IMAGE: float = 0.0  # Xavira credits (not money) one image uses; 0 = unknown, not recorded
    # Where pictures are kept: "local" (the folder below) or "r2" (Cloudflare R2).
    IMAGE_STORAGE: str = "local"
    IMAGE_STORAGE_DIR: str = "data/images"
    R2_ACCOUNT_ID: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET: str = ""
    R2_ENDPOINT: str = ""  # optional; default https://<account>.r2.cloudflarestorage.com
    R2_PREFIX: str = ""  # optional folder inside the bucket
    IMAGE_CACHE_MIN_VARIANTS: int = 2  # 0 = never reuse; N = make N variants per scene, then reuse
    IMAGE_OFFER_COOLDOWN_SECONDS: int = 60  # at most one offer per chat per minute
    IMAGE_OFFER_TTL_SECONDS: int = 900  # an unanswered offer expires

    # Subscription ("sub"): bought with Telegram Stars. Nothing is unlimited:
    # messages are included only up to the daily cap.
    SUB_PRICE_STARS: int = 400  # 0 = no subscription on sale
    SUB_DAYS: int = 30
    SUB_DAILY_MESSAGE_CAP: int = 100
    SUB_GROUP_CREATE_FREE: bool = True
    SUB_BONUS_CREDITS: int = 0  # credits that come with each purchase
    # Credit packs for sale, "credits:stars" separated by commas.
    # name:credits:Stars. ~$0.02 per Star: 4.99 / 9.99 / 19.99 / 49.99 USD.
    CREDIT_PACKS: str = "starter:600:250,pro:1300:500,premium:2900:1000,diamond:7500:2500"
    SUPPORT_CONTACT: str = ""  # shown by /support and /paysupport (e.g. @name)
    ADMIN_TELEGRAM_IDS: str = ""  # comma separated Telegram ids who may grant credits

    # Admin web panel (read-only daily numbers). Off unless a password is set.
    ADMIN_PANEL_PASSWORD: str = ""  # at least 12 characters
    ADMIN_TIMEZONE: str = "Europe/Istanbul"  # where a "day" starts and ends
    ADMIN_SESSION_HOURS: int = 12
    ADMIN_COOKIE_SECURE: bool = True  # false only for plain-http tests (SSH tunnel)
    ADMIN_TRUST_PROXY: bool = False  # true behind your own reverse proxy (X-Forwarded-For)

    # Secret salt that turns user ids into pseudonyms in training exports.
    # Keep it private and never change it (old exports would stop matching).
    TRAINING_EXPORT_SALT: str = ""

    # Alerts: ERRORs from our code are sent to ADMIN_TELEGRAM_IDS (each operator
    # must have pressed /start in the bot once).
    ALERT_DEDUP_SECONDS: int = 600
    ALERT_MAX_PER_HOUR: int = 20

    # Health endpoint (GET /health, /stats) for uptime checks. 0 = off.
    HEALTH_PORT: int = 0
    HEALTH_HOST: str = "127.0.0.1"

    # Database connections. A chat reply keeps its connection while the AI
    # answers, so this bounds how many conversations can be in flight.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore"
    )


settings = Settings()
