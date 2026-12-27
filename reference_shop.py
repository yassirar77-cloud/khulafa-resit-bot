"""Reference-shop benchmark — how a tightly-run kitchen cooks, buys and wastes.

Every wastage message this bot sends compares an outlet with *itself*: its own
usual cook, its own POS. That tells a shop when today is unusual; it can never
tell a shop that its *usual* is too loose. A shop that has thrown away a fifth
of its Ayam Bawang every night for two months looks perfectly steady.

HJ Sharfuddin keeps a daily sheet by hand — morning cook, night cook, balance,
sold, per dish — and buys and cooks tightly. ``scripts/build_reference_shop.py``
distils eleven months of it plus the current daily sheet into
``data/reference_shop.json``; this module holds each outlet up against it.

What is compared, and why only that
-----------------------------------
The outlets differ in size, so absolute quantities mean nothing across shops.
What does carry across is a **ratio**:

  * **leftover rate** — balance at close ÷ cooked. The outlets record exactly
    this pair every day (``kitchen_daily_usage``: Cooked 18:00/00:00, Left
    02:00), so it is compared item by item.

The reference file also carries the shop's night-cook share (it cooks most in
the morning and tops up at night instead of cooking the day in one go), how
closely its chicken buying tracks its cooking, and its oil use per station.
The outlets do not record those splits, so they are shown as the reference
card (``format_reference``) and never scored.

An outlet item is **OVER** only past both gates — the same dual-gate rule as
the cook plan, so nobody is chased over two pieces:

  * its leftover rate is above the reference's own worst month (or a margin
    over its average where there is one month only), AND
  * the excess is worth acting on in pieces / kg per day.

A dish the reference sheet records no balance for (Ayam Goreng) is never
scored.

Hard rule (same as the rest of the reporting layer): nothing here ever raises.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DATA_PATH = Path(__file__).resolve().parent / "data" / "reference_shop.json"

DEFAULT_DAYS = 28
MIN_DAYS = 10              # fewer complete days than this -> not compared
_REL_MARGIN = 1.25         # ceiling is at least 25 % over the reference rate …
_ABS_MARGIN = 0.03         # … and at least 3 points over it
_EXCESS_PER_DAY = {"pcs": 3.0, "kg": 0.5}
_MAX_LINES_PER_OUTLET = 5
_OUTLIER_FACTOR = 6.0
_OUTLIER_MIN_ABS = 20.0

OVER, OK = "OVER", "OK"

_cache: dict | None = None


def load(force: bool = False) -> dict:
    """The reference file, cached. ``{}`` when missing or unreadable."""
    global _cache
    if _cache is not None and not force:
        return _cache
    try:
        with _DATA_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        _cache = data if isinstance(data, dict) else {}
    except Exception:
        logger.exception("reference shop: could not read %s", _DATA_PATH)
        _cache = {}
    return _cache


def shop_name() -> str:
    return str(load().get("shop") or "reference shop")


def item_reference(item_code: str) -> dict | None:
    """``{'rate', 'ceiling', ...}`` for an item, or ``None`` when the reference
    has no leftover rate for it."""
    try:
        ref = (load().get("items") or {}).get(item_code)
        if not isinstance(ref, dict) or ref.get("leftover_rate") is None:
            return None
        rate = float(ref["leftover_rate"])
        worst = ref.get("leftover_rate_month_max")
        ceiling = max(rate * _REL_MARGIN, rate + _ABS_MARGIN,
                      float(worst) if worst is not None else 0.0)
        return {
            "rate": rate,
            "ceiling": ceiling,
            "night_share": ref.get("night_cook_share"),
            "sample_days": ref.get("sample_days") or 0,
        }
    except Exception:
        logger.exception("reference shop: bad reference for %s", item_code)
        return None


def _to_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def outlet_stats(rows: list[dict], outlet_code: str) -> dict[str, dict]:
    """``{item_code: {'days','cooked','left','rate','sellouts','unit'}}`` for
    one outlet. Only complete, sane days count: Cooked > 0, Left keyed, and
    Left not above Cooked (a key-in error, not a leftover). Never raises."""
    out: dict[str, dict] = {}
    try:
        from kitchen_usage import ITEM_BY_CODE, outlets_match

        for row in rows or []:
            if not isinstance(row, dict):
                continue
            if not outlets_match(row.get("outlet_code"), outlet_code):
                continue
            item = str(row.get("item_code") or "").strip()
            meta = ITEM_BY_CODE.get(item)
            if not meta:
                continue
            if row.get("unit") and row.get("unit") != meta["unit"]:
                continue
            cooked = _to_float(row.get("cooked_qty"))
            left = _to_float(row.get("left_qty"))
            if cooked is None or left is None or cooked <= 0:
                continue
            if left < 0 or left > cooked:
                continue
            cur = out.setdefault(item, {
                "unit": meta["unit"], "label": meta["label"], "_days": [],
            })
            cur["_days"].append((cooked, left))
        for cur in out.values():
            # One numpad slip (2000 pcs) must not set the shop's rate: drop
            # days far above the median cook, like the cook plan does.
            points = cur.pop("_days")
            median = sorted(c for c, _ in points)[len(points) // 2]
            cap = max(median * _OUTLIER_FACTOR, _OUTLIER_MIN_ABS)
            points = [(c, lf) for c, lf in points if c <= cap]
            cur["days"] = len(points)
            cur["cooked"] = sum(c for c, _ in points)
            cur["left"] = sum(lf for _, lf in points)
            cur["sellouts"] = sum(1 for _, lf in points if lf == 0)
            cur["rate"] = cur["left"] / cur["cooked"] if cur["cooked"] else None
        return out
    except Exception:
        logger.exception("reference shop: stats failed (outlet=%s)", outlet_code)
        return {}


def compare_item(item_code: str, stats: dict) -> dict | None:
    """One outlet item vs the reference. ``None`` when either side has too
    little to say. ``excess_per_day`` is what the outlet would stop leaving
    behind each day at the reference rate."""
    try:
        ref = item_reference(item_code)
        if ref is None or not stats or stats.get("rate") is None:
            return None
        days = int(stats.get("days") or 0)
        if days < MIN_DAYS:
            return None
        unit = stats.get("unit") or "pcs"
        rate = float(stats["rate"])
        cooked_per_day = stats["cooked"] / days
        excess = max(0.0, (rate - ref["rate"]) * cooked_per_day)
        over = (rate > ref["ceiling"]
                and excess >= _EXCESS_PER_DAY.get(unit, 3.0))
        return {
            "item_code": item_code,
            "label": stats.get("label") or item_code,
            "unit": unit,
            "days": days,
            "rate": rate,
            "ref_rate": ref["rate"],
            "ref_ceiling": ref["ceiling"],
            "cooked_per_day": cooked_per_day,
            "left_per_day": stats["left"] / days,
            "excess_per_day": excess if over else 0.0,
            "sellout_share": (stats.get("sellouts") or 0) / days,
            "status": OVER if over else OK,
        }
    except Exception:
        logger.exception("reference shop: compare failed (%s)", item_code)
        return None


def compare_outlet(rows: list[dict], outlet_code: str) -> list[dict]:
    """Every comparable item for one outlet, worst first. Never raises."""
    try:
        stats = outlet_stats(rows, outlet_code)
        out = [c for c in (compare_item(code, st) for code, st in stats.items())
               if c is not None]
        out.sort(key=lambda c: (c["status"] != OVER,
                                -(c["rate"] - c["ref_rate"])))
        return out
    except Exception:
        logger.exception("reference shop: outlet compare failed (%s)", outlet_code)
        return []


# --- messages ----------------------------------------------------------------

def _pct(value) -> str:
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def _qty(value, unit: str) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    if unit == "pcs":
        return f"{int(round(num))} pcs"
    return f"{num:.1f} kg"


def _item_line(c: dict) -> str:
    unit = c["unit"]
    head = (f"{c['label']}: left {_pct(c['rate'])} of cooked "
            f"(reference {_pct(c['ref_rate'])})")
    if c["status"] == OVER:
        return (f"  🔴 {head} — ~{_qty(c['excess_per_day'], unit)}/day more "
                f"left than at the reference rate "
                f"(cooks ~{_qty(c['cooked_per_day'], unit)}/day)")
    return f"  ✅ {head}"


def format_report(entries: list[dict], days: int = DEFAULT_DAYS,
                  *, only_over: bool = False) -> str:
    """Owner report: each outlet's leftover rate per item vs the reference
    shop. ``only_over`` keeps just the 🔴 lines (used under the cook plan).
    ``""`` when there is nothing to show. Never raises."""
    try:
        blocks = []
        for e in entries or []:
            items = [c for c in (e.get("items") or [])
                     if not only_over or c["status"] == OVER]
            if not items:
                continue
            lines = [f"• {e.get('display') or e.get('outlet_code')}"]
            lines += [_item_line(c) for c in items[:_MAX_LINES_PER_OUTLET]]
            blocks.append("\n".join(lines))
        if not blocks:
            return ""
        head = (f"📏 Leftover vs {shop_name()} (reference shop) — "
                f"last {days} days")
        foot = ("🔴 = leaves clearly more of what it cooks than the reference "
                "shop does. Reference numbers: /benchmark ref")
        return "\n".join([head, "", *blocks, "", foot])
    except Exception:
        logger.exception("reference shop: report failed")
        return ""


def format_reference() -> str:
    """The reference card: what the reference shop's own sheets show."""
    try:
        data = load()
        if not data:
            return ""
        from kitchen_usage import ITEM_BY_CODE

        period = data.get("period") or {}
        lines = [
            f"📏 Reference shop — {shop_name()}",
            f"From its own sheets: {period.get('monthly', '?')} (monthly) and "
            f"{period.get('daily', '?')} (daily).",
            "",
            "Left at close ÷ cooked, and how much of the cooking is done at "
            "night (top-up) rather than in the morning:",
        ]
        for code, ref in (data.get("items") or {}).items():
            label = (ITEM_BY_CODE.get(code) or {}).get("label") or code
            if ref.get("leftover_rate") is None:
                left = "balance not recorded"
            else:
                left = f"left {_pct(ref['leftover_rate'])}"
                lo, hi = (ref.get("leftover_rate_month_min"),
                          ref.get("leftover_rate_month_max"))
                if lo is not None and hi is not None:
                    left += f" (months {_pct(lo)}–{_pct(hi)})"
            lines.append(
                f"• {label}: {left}; night cook "
                f"{_pct(ref.get('night_cook_share'))}; "
                f"{ref.get('sample_days', 0)} days"
            )

        buying = data.get("buying") or {}
        if buying.get("bought_vs_cooked") is not None:
            lines += [
                "",
                "Buying (Ayam Bawang): bought "
                f"{int(buying.get('bought_pcs') or 0)} pcs, cooked "
                f"{int(buying.get('cooked_pcs') or 0)} pcs over "
                f"{buying.get('days')} days — buying is "
                f"{_pct(buying['bought_vs_cooked'])} of cooking. It buys on "
                f"{buying.get('buy_days')} of {buying.get('days')} days, about "
                f"{buying.get('median_bags_per_buy')} bags a time: a day's "
                "worth, not a week's.",
            ]
        oil = data.get("oil") or {}
        if oil.get("used_per_day") is not None:
            share = oil.get("station_share") or {}
            top = sorted(share.items(), key=lambda kv: -(kv[1] or 0))[:4]
            lines += [
                "",
                f"Cooking oil: {oil['used_per_day']} units/day "
                f"(months {oil.get('used_per_day_min')}–"
                f"{oil.get('used_per_day_max')}) — "
                + ", ".join(f"{k.replace('_', ' ')} {_pct(v)}" for k, v in top)
                + ".",
            ]
        lines += [
            "",
            "Only the leftover rate is scored against the outlets "
            "(/benchmark): it is the one figure every outlet also records.",
        ]
        return "\n".join(lines)
    except Exception:
        logger.exception("reference shop: reference card failed")
        return ""


# --- I/O ---------------------------------------------------------------------

def gather(supabase, days: int = DEFAULT_DAYS, today: date | None = None,
           outlet_code: str | None = None) -> list[dict]:
    """``[{outlet_code, display, items}]`` for every active outlet with at
    least one comparable item (or just ``outlet_code``). Never raises."""
    try:
        import demand_forecast
        from kitchen_usage import outlets_match
        from manager_registration import load_active_outlets

        end = demand_forecast.target_cook_day(today) - timedelta(days=1)
        start = end - timedelta(days=max(1, days) - 1)
        rows = demand_forecast.load_usage_rows(
            supabase, start.isoformat(), end.isoformat())
        if not rows:
            return []
        entries = []
        for outlet in load_active_outlets(supabase):
            if outlet_code and not outlets_match(outlet.code, outlet_code):
                continue
            items = compare_outlet(rows, outlet.code)
            if items:
                entries.append({"outlet_code": outlet.code,
                                "display": outlet.display, "items": items})
        entries.sort(key=lambda e: -sum(
            1 for c in e["items"] if c["status"] == OVER))
        return entries
    except Exception:
        logger.exception("reference shop: gather failed")
        return []


def report(supabase, days: int = DEFAULT_DAYS, today: date | None = None,
           outlet_code: str | None = None) -> str:
    """Text for /benchmark. Never raises."""
    entries = gather(supabase, days, today, outlet_code)
    if not entries:
        return (f"No outlet has {MIN_DAYS}+ complete kitchen-log days in the "
                f"last {days} days to compare with {shop_name()}.")
    return format_report(entries, days)
