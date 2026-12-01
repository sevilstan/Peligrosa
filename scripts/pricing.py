"""What should a photo cost in credits? Prints the numbers; changes nothing.

    python -m scripts.pricing --spend 40 --photos 550 --revenue 250

--spend/--photos: what the image service charged you and how many pictures that
bought (cost per picture = spend / photos). --revenue: what those same pictures
should earn when sold. Packs, the current photo price and the value of a Star
come from the settings (CREDIT_PACKS, IMAGE_COST / IMAGE_COST_BY_MODEL,
STAR_NET_USD); --star-usd and --price override them.
"""

import argparse
import sys

from app.core.config import settings
from app.services.credit_service import CreditConfig
from app.services.payment_service import parse_packs
from app.services.pricing import Pack, quote


def build_quote(spend: float, photos: int, revenue: float, star_usd: float, price: int | None, packs: list[Pack]):
    if photos < 1 or spend <= 0 or revenue <= 0:
        raise ValueError("--spend, --photos and --revenue must be positive.")
    return quote(spend / photos, revenue / photos, packs, star_usd, price)


def render(q) -> str:
    lines = [
        f"Cost per photo:           ${q.cost_per_photo:.4f}",
        f"Target revenue per photo: ${q.revenue_per_photo:.4f}  (x{q.revenue_per_photo / q.cost_per_photo:.2f} the cost)",
        "",
        f"{'Pack':>16}  {'$/credit':>9}  {'credits per photo for the target':>33}  {'now: revenue':>13}  {'now: margin':>12}",
    ]
    for line in q.lines:
        now_revenue = "-" if line.revenue_now is None else f"${line.revenue_now:.4f}"
        now_margin = "-" if line.margin_now is None else f"{'+' if line.margin_now >= 0 else '-'}${abs(line.margin_now):.4f}"
        lines.append(
            f"{line.pack.credits:>6} cr/{line.pack.stars:>4}*  {line.usd_per_credit:>9.5f}  {line.credits_needed:>33}  {now_revenue:>13}  {now_margin:>12}"
        )
    lines += ["", f"Safe price (meets the target even in the best-value pack): {q.safe_price} credits per photo"]
    if any(line.margin_now is not None and line.margin_now < 0 for line in q.lines):
        lines.append("WARNING: at the current price some packs sell a photo below its cost.")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spend", type=float, required=True, help="USD the image service charged")
    parser.add_argument("--photos", type=int, required=True, help="pictures that bought")
    parser.add_argument("--revenue", type=float, required=True, help="USD those pictures should earn when sold")
    parser.add_argument("--star-usd", type=float, default=settings.STAR_NET_USD, help="USD one Star nets you")
    parser.add_argument("--price", type=int, default=None, help="current photo price in credits (default: from settings)")
    args = parser.parse_args(argv)

    packs = [Pack(p.credits, p.stars) for p in parse_packs(settings.CREDIT_PACKS)]
    price = args.price
    if price is None:
        price = CreditConfig.from_settings(settings).photo_cost(settings.XAVIRA_MODEL or None)
    try:
        print(render(build_quote(args.spend, args.photos, args.revenue, args.star_usd, price, packs)))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
