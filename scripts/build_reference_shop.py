"""Rebuild ``data/reference_shop.json`` from the HJ Sharfuddin spreadsheets.

The reference shop keeps two workbooks by hand:

  * the yearly operations workbook (``..._OPERATIONS_FOCUSED_...xlsx``) —
    monthly totals: cooking day/night, balances, fish, chicken, oil;
  * the monthly daily sheet (``..._DAILY_SHEET_...xlsx``) — per day, per
    dish: morning cook, night cook, balance, sold; plus chicken bought.

This script reads both and writes the small JSON the bot loads
(``reference_shop.py``). Run it again whenever a newer workbook arrives::

    pip install openpyxl
    python scripts/build_reference_shop.py OPERATIONS.xlsx DAILY.xlsx

Only ratios the sheets actually support are derived (leftover ÷ cooked, night
cook ÷ total cook, bought ÷ cooked). Nothing is estimated: a dish the sheets do
not record a balance for gets no leftover rate.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import date, datetime
from pathlib import Path

OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "reference_shop.json"

# Sheet dish -> the bot's kitchen item_code (kitchen_usage._ITEMS). Rendang,
# Kari and Kurma share the bot's one "Ayam Kari/Rendang" button. ``None`` =
# the bot has no button for it; it is still kept in the file for reference.
DISH_TO_ITEM = {
    "KAMBING": "kambing",
    "DAGING": "daging",
    "A.BAWANG": "ayam_bawang",
    "A.GORENG": "ayam_goreng",
    "A.RENDANG": "ayam_kari_rendang",
    "A.KARI": "ayam_kari_rendang",
    "A.KURMA": "ayam_kari_rendang",
    "A.MADU": "ayam_madu",
    "TANDOORI": "ayam_tandoori",
    "IKAN": "ikan_goreng",
    "T.IKAN": "telur_ikan",
    "SOTONG": None,
    "T.SOTONG": None,
    "K.PURUT": None,
    "KEPLAIKAN": None,
    "LAMBSHANK": None,
    "BRIYANI": None,
}

# The sheet never records a balance for these (the column is blank all month),
# so "0 left" there means "not counted", not "sold out".
NO_BALANCE_RECORDED = {"A.GORENG", "BRIYANI"}


def _num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").rstrip("%").lstrip("+")
    if text.endswith("."):
        text = text[:-1]
    try:
        return float(text)
    except ValueError:
        return None


def _rows(ws) -> list[list]:
    return [[c.value for c in row] for row in ws.iter_rows()]


def _header_index(rows: list[list], first_cell: str) -> int:
    for i, row in enumerate(rows):
        if row and str(row[0] or "").strip().lower() == first_cell.lower():
            return i
    raise ValueError(f"header row starting {first_cell!r} not found")


def _monthly_table(ws) -> list[dict]:
    """A 'Month | ...' sheet -> one dict per real month (totals rows dropped)."""
    rows = _rows(ws)
    h = _header_index(rows, "Month")
    headers = [str(c or "").strip() for c in rows[h]]
    out = []
    for row in rows[h + 1:]:
        label = str(row[0] or "").strip()
        if not label or label.upper().startswith(("TOTAL", "MONTHLY", "NOTE")):
            continue
        out.append({headers[i]: row[i] for i in range(min(len(headers), len(row)))})
    return out


def _rate(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _pooled(months: list[dict], cooked_key: str, left_keys: list[str],
            night_key: str | None = None) -> dict:
    """Pooled leftover/night rates over months that actually cooked."""
    cooked = left = night = 0.0
    monthly_rates = []
    days = 0.0
    for m in months:
        c = _num(m.get(cooked_key)) or 0.0
        if c <= 0:
            continue
        lf = sum(_num(m.get(k)) or 0.0 for k in left_keys)
        cooked += c
        left += lf
        night += (_num(m.get(night_key)) or 0.0) if night_key else 0.0
        days += _num(m.get("Active Days")) or 0.0
        monthly_rates.append(lf / c)
    return {
        "cooked": cooked, "left": left, "night": night, "days": days,
        "months": len(monthly_rates),
        "rate_min": round(min(monthly_rates), 4) if monthly_rates else None,
        "rate_max": round(max(monthly_rates), 4) if monthly_rates else None,
    }


def read_operations(path: str) -> dict:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    cook = _monthly_table(wb["COOKING_Day_Night"])
    fish = _monthly_table(wb["IKAN_Balance"])
    oil = _monthly_table(wb["MINYAK_Oil"])

    yearly = {
        "kambing": {**_pooled(cook, "Kambing Total (g)", ["Kambing Bal (g)"],
                              "Kambing Night (N.Cook g)"), "unit": "g"},
        "daging": {**_pooled(cook, "Daging Total (g)", ["Daging Bal (g)"],
                             "Daging Night (N.Cook g)"), "unit": "g"},
        "ayam_bawang": {**_pooled(cook, "A.Bawang Total", ["A.Bawang Bal"],
                                  "A.Bawang Night (N.Cook)"), "unit": "pcs"},
        # Not sold = still on the tray + broken + returned.
        "ikan_goreng": {**_pooled(fish, "Cooked (Masak)",
                                  ["Ikan Goreng (Bal)", "Broken Ikan", "Returns"]),
                        "unit": "pcs"},
    }

    oil_months = [m for m in oil if (_num(m.get("Total Used")) or 0) > 0]
    oil_used = sum(_num(m.get("Total Used")) or 0 for m in oil_months)
    oil_days = sum(_num(m.get("Active Days")) or 0 for m in oil_months)
    stations = ["Kitchen", "Nasi Kandar", "Roti", "Tomyam", "Tosai", "Mamak",
                "Western", "Naan"]
    per_day = [
        (_num(m.get("Total Used")) or 0) / (_num(m.get("Active Days")) or 1)
        for m in oil_months if (_num(m.get("Active Days")) or 0) >= 20
    ]
    oil_out = {
        "unit": "units (as written on the sheet)",
        "months": len(oil_months),
        "used_per_day": round(oil_used / oil_days, 2) if oil_days else None,
        "used_per_day_min": round(min(per_day), 2) if per_day else None,
        "used_per_day_max": round(max(per_day), 2) if per_day else None,
        "station_share": {
            s.lower().replace(" ", "_"): _rate(
                sum(_num(m.get(s)) or 0 for m in oil_months), oil_used)
            for s in stations
        },
    }
    first, last = str(cook[0]["Month"]), str(cook[-1]["Month"])
    return {"yearly": yearly, "oil": oil_out, "period": f"{first} – {last}"}


def read_daily(path: str) -> dict:
    """Per-dish daily rows from the 'COOK & SOLD' sheet, plus chicken bought
    vs cooked from the 'DAILY' sheet. Only complete days count: a day whose
    balance has not been written yet is still open."""
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = next(w for w in wb if "COOK" in w.title.upper())
    rows = _rows(ws)
    h = _header_index(rows, "DATE")
    top, sub = rows[h], rows[h + 1]
    starts = [(i, str(v).strip()) for i, v in enumerate(top) if i >= 2 and v]
    dishes: dict[str, dict] = {}
    for n, (start, name) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(sub)
        cols = {}
        for i in range(start, end):
            label = str(sub[i] or "").upper()
            if label.startswith("M.COOK"):
                cols["m"] = i
            elif label.startswith("N.COOK"):
                cols["n"] = i
            elif label.startswith("BAL"):
                cols["bal"] = i
        dishes[name] = {"cols": cols, "days": []}

    def _cell(row, idx):
        return _num(row[idx]) if idx is not None else None

    # A day is CLOSED once any dish has its balance written. On a closed day a
    # blank balance means nothing was left; on an open day it means "not yet".
    day_rows = []
    for row in rows[h + 2:]:
        day = row[0]
        if not isinstance(day, (datetime, date)):
            continue
        iso = (day.date() if isinstance(day, datetime) else day).isoformat()
        day_rows.append((iso, row))
    closed_days = {
        iso for iso, row in day_rows
        if any(_cell(row, d["cols"].get("bal")) is not None
               for name, d in dishes.items() if name not in NO_BALANCE_RECORDED)
    }
    for iso, row in day_rows:
        if iso not in closed_days:
            continue
        for name, d in dishes.items():
            c = d["cols"]
            m, n = _cell(row, c.get("m")), _cell(row, c.get("n"))
            if m is None and n is None:
                continue
            has_balance = name not in NO_BALANCE_RECORDED
            bal = (_cell(row, c.get("bal")) or 0.0) if has_balance else None
            d["days"].append({"date": iso, "cooked": (m or 0.0) + (n or 0.0),
                              "night": n or 0.0, "left": bal})

    daily: dict[str, dict] = {}
    for name, d in dishes.items():
        days = d["days"]
        cooked = sum(x["cooked"] for x in days)
        if not days or cooked <= 0:
            continue
        has_balance = name not in NO_BALANCE_RECORDED
        daily[name] = {
            "days": len(days),
            "cooked": cooked,
            "night": sum(x["night"] for x in days),
            "left": sum(x["left"] for x in days) if has_balance else None,
            "median_cooked_per_day": statistics.median(x["cooked"] for x in days),
        }

    # Chicken bought vs cooked (Ayam Bawang: 1 bag = 40 pcs), closed days only.
    ws2 = next(w for w in wb if w.title.upper().endswith("DAILY"))
    rows2 = _rows(ws2)
    h2 = _header_index(rows2, "DATE")
    head = [str(c or "").strip().upper() for c in rows2[h2]]
    col = {k: head.index(k) for k in (
        "AYAM BAWANG (BAGS)", "A.BAWANG PCS (X40)", "A.BAWANG M.COOK",
        "A.BAWANG N.COOK", "A.BAWANG BAL")}
    closed = closed_days
    bought = cooked = 0.0
    bags, buy_days, days = [], 0, 0
    for row in rows2[h2 + 1:]:
        day = row[0]
        if not isinstance(day, (datetime, date)):
            continue
        iso = (day.date() if isinstance(day, datetime) else day).isoformat()
        if iso not in closed:
            continue
        days += 1
        b = _num(row[col["AYAM BAWANG (BAGS)"]]) or 0.0
        bought += _num(row[col["A.BAWANG PCS (X40)"]]) or 0.0
        cooked += (_num(row[col["A.BAWANG M.COOK"]]) or 0.0) + (
            _num(row[col["A.BAWANG N.COOK"]]) or 0.0)
        if b > 0:
            buy_days += 1
            bags.append(b)
    buying = {
        "item": "ayam_bawang",
        "days": days,
        "bought_pcs": bought,
        "cooked_pcs": cooked,
        "bought_vs_cooked": _rate(bought, cooked),
        "buy_days": buy_days,
        "median_bags_per_buy": statistics.median(bags) if bags else None,
        "pcs_per_bag": 40,
    }
    dates = sorted(closed)
    return {"daily": daily, "buying": buying,
            "period": f"{dates[0]} – {dates[-1]}" if dates else ""}


def build(ops_path: str, daily_path: str) -> dict:
    ops = read_operations(ops_path)
    day = read_daily(daily_path)

    # Fold the sheet dishes into the bot's items. Where the yearly workbook
    # covers an item its months are pooled with the daily sheet's closed days.
    items: dict[str, dict] = {}
    unmapped: dict[str, dict] = {}
    for name, d in day["daily"].items():
        code = DISH_TO_ITEM.get(name)
        bucket = items if code else unmapped
        key = code or name
        cur = bucket.setdefault(key, {
            "sheet_names": [], "cooked": 0.0, "left": 0.0, "night": 0.0,
            "left_recorded": True, "days": 0, "per_day": 0.0,
        })
        cur["sheet_names"].append(name)
        cur["cooked"] += d["cooked"]
        cur["night"] += d["night"]
        cur["days"] = max(cur["days"], d["days"])
        cur["per_day"] += d["median_cooked_per_day"]
        if d["left"] is None:
            cur["left_recorded"] = False
        else:
            cur["left"] += d["left"]

    out_items: dict[str, dict] = {}
    for code, cur in items.items():
        cooked, left, night = cur["cooked"], cur["left"], cur["night"]
        days, months = cur["days"], 0
        lo = hi = None
        y = ops["yearly"].get(code)
        if y:
            cooked += y["cooked"]
            left += y["left"]
            # The fish workbook has no night column: keep the daily sheet's.
            if code == "ikan_goreng":
                night_base = cur["cooked"]
            else:
                night += y["night"]
                night_base = cooked
            days += int(y["days"])
            months, lo, hi = y["months"], y["rate_min"], y["rate_max"]
        else:
            night_base = cooked
        entry = {
            "sheet_names": cur["sheet_names"],
            "sample_days": days,
            "sample_months": months,
            "night_cook_share": _rate(night, night_base),
            "median_cooked_per_day_dec": round(cur["per_day"], 2),
        }
        if cur["left_recorded"]:
            entry["leftover_rate"] = _rate(left, cooked)
            entry["leftover_rate_month_min"] = lo
            entry["leftover_rate_month_max"] = hi
        else:
            entry["leftover_rate"] = None
            entry["note"] = "balance is not recorded on the sheet for this dish"
        out_items[code] = entry

    return {
        "shop": "HJ SHARFUDDIN",
        "source": [Path(ops_path).name.split("-", 1)[-1],
                   Path(daily_path).name.split("-", 1)[-1]],
        "period": {"monthly": ops["period"], "daily": day["period"]},
        "definitions": {
            "leftover_rate": "balance at close ÷ cooked (morning + night); "
                             "fish also counts broken and returned pieces",
            "night_cook_share": "night cook ÷ (morning + night cook)",
            "bought_vs_cooked": "pieces bought ÷ pieces cooked over the same days",
        },
        "items": dict(sorted(out_items.items())),
        "other_dishes": {
            name: {
                "leftover_rate": (_rate(cur["left"], cur["cooked"])
                                  if cur["left_recorded"] else None),
                "night_cook_share": _rate(cur["night"], cur["cooked"]),
                "sample_days": cur["days"],
            } for name, cur in sorted(unmapped.items())
        },
        "buying": day["buying"],
        "oil": ops["oil"],
    }


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    data = build(argv[1], argv[2])
    OUT_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(f"wrote {OUT_PATH}")
    for code, it in data["items"].items():
        print(f"  {code:20s} leftover={it['leftover_rate']} "
              f"night={it['night_cook_share']} days={it['sample_days']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
