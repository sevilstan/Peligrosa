"""Photo prices (credits), our cost (USD) and what the credits earn.

Plain functions, no database: the bot, the admin panel and scripts/pricing.py
all use the same numbers.

Money words used here
- cost: what one picture costs us at the image service (USD).
- price: what the user pays for it, in credits.
- a credit is worth (Stars paid for it) x STAR_NET_USD / (credits in the pack).
"""

import logging
import math
from dataclasses import dataclass

logger = logging.getLogger(__name__)


def parse_map(text: str, kind=float, what: str = "setting") -> dict[str, float | int]:
    """"a:1,b:2" -> {"a": 1, "b": 2}. Bad entries are skipped with a warning, so one
    typo cannot take the shop or the panel down."""
    found: dict = {}
    for entry in (text or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            name, value = entry.rsplit(":", 1)
            name, number = name.strip(), kind(value)
        except ValueError:
            logger.warning("Ignoring an invalid %s entry.", what)
            continue
        if not name or number < 0 or (isinstance(number, float) and not math.isfinite(number)):
            logger.warning("Ignoring an invalid %s entry.", what)
            continue
        found.setdefault(name, number)
    return found


def lookup(table: dict, model: str | None, fallback):
    """The entry for this model, else the fallback."""
    return table.get(model, fallback) if model else fallback


@dataclass(frozen=True)
class Pack:
    credits: int
    stars: int


def usd_per_credit(pack: Pack, star_net_usd: float) -> float:
    return pack.stars * star_net_usd / pack.credits


def credits_for_revenue(revenue_usd: float, pack: Pack, star_net_usd: float) -> int:
    """Fewest credits that earn at least revenue_usd when bought in this pack."""
    per_credit = usd_per_credit(pack, star_net_usd)
    return max(1, math.ceil(revenue_usd / per_credit - 1e-9))


@dataclass(frozen=True)
class PackLine:
    pack: Pack
    usd_per_credit: float
    credits_needed: int  # for the target revenue
    revenue_now: float | None = None  # what the current price earns in this pack
    margin_now: float | None = None  # revenue_now - cost


@dataclass(frozen=True)
class Quote:
    cost_per_photo: float
    revenue_per_photo: float
    lines: tuple[PackLine, ...]
    safe_price: int  # credits per photo that meet the target even in the best-value pack


def quote(
    cost_per_photo: float,
    revenue_per_photo: float,
    packs: list[Pack],
    star_net_usd: float,
    current_price: int | None = None,
) -> Quote:
    """How many credits a photo must cost to earn `revenue_per_photo`, per pack.

    The "safe" price is the one for the best-value pack (the cheapest credits):
    whoever buys that pack still pays at least the target."""
    if not packs:
        raise ValueError("No credit packs.")
    if star_net_usd <= 0 or revenue_per_photo <= 0 or cost_per_photo < 0:
        raise ValueError("Prices must be positive.")
    lines = []
    for pack in packs:
        per_credit = usd_per_credit(pack, star_net_usd)
        revenue_now = current_price * per_credit if current_price is not None else None
        lines.append(
            PackLine(
                pack=pack,
                usd_per_credit=per_credit,
                credits_needed=credits_for_revenue(revenue_per_photo, pack, star_net_usd),
                revenue_now=revenue_now,
                margin_now=None if revenue_now is None else revenue_now - cost_per_photo,
            )
        )
    best = min(lines, key=lambda line: line.usd_per_credit)
    return Quote(cost_per_photo, revenue_per_photo, tuple(lines), best.credits_needed)
