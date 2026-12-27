"""Unit tests for ``reference_shop`` — outlets held against the reference shop.

Hermetic: plain ``kitchen_daily_usage`` dicts in, and the DB layer runs against
``tests.fake_supabase``. The cases are the ones the feature exists for:

  * a shop that steadily leaves far more of a dish than the reference shop is
    named, with the pieces per day it would stop leaving behind;
  * a shop inside the reference's own worst month is left alone;
  * key-in errors (Left above Cooked, a 2000-pc slip) never set a rate;
  * a dish the reference sheet keeps no balance for is never scored.

Run with::

    python -m unittest tests.test_reference_shop
"""

import os
import sys
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reference_shop as rs  # noqa: E402
from tests.fake_supabase import FakeSupabase  # noqa: E402

TODAY = date(2026, 12, 21)


def rows_for(outlet, item, cooked, left, n=20, unit="pcs", end=TODAY):
    return [{
        "id": i + 1,
        "outlet_code": outlet,
        "business_date": (end - timedelta(days=i + 1)).isoformat(),
        "item_code": item,
        "unit": unit,
        "cooked_qty": cooked,
        "left_qty": left,
        "used_qty": cooked - left,
        "pos_qty": None,
    } for i in range(n)]


class ReferenceFileTests(unittest.TestCase):
    def test_file_loads_with_the_sheet_numbers(self):
        data = rs.load(force=True)
        self.assertEqual(data["shop"], "HJ SHARFUDDIN")
        # Kambing, Jan–Nov + 1–16 Dec: 330,750 g left of 2,366,200 g cooked.
        self.assertAlmostEqual(data["items"]["kambing"]["leftover_rate"], 0.1398, places=3)
        # Ayam Bawang: 1,673 pcs left of 31,330 cooked.
        self.assertAlmostEqual(data["items"]["ayam_bawang"]["leftover_rate"], 0.0534, places=3)
        self.assertAlmostEqual(data["buying"]["bought_vs_cooked"], 0.9756, places=3)

    def test_item_without_recorded_balance_has_no_reference(self):
        self.assertIsNone(rs.item_reference("ayam_goreng"))
        self.assertIsNone(rs.item_reference("no_such_item"))

    def test_ceiling_is_never_below_the_worst_month(self):
        ref = rs.item_reference("ayam_bawang")
        worst = rs.load()["items"]["ayam_bawang"]["leftover_rate_month_max"]
        self.assertGreaterEqual(ref["ceiling"], worst)
        self.assertGreater(ref["ceiling"], ref["rate"])


class CompareTests(unittest.TestCase):
    def test_loose_shop_is_over_with_daily_excess(self):
        rows = rows_for("SEK20", "ayam_bawang", cooked=100, left=20)
        (c,) = rs.compare_outlet(rows, "SEK20")
        self.assertEqual(c["status"], rs.OVER)
        self.assertAlmostEqual(c["rate"], 0.20)
        # 20 % left vs ~5.3 % at the reference, on 100 pcs a day.
        self.assertAlmostEqual(c["excess_per_day"], (0.20 - c["ref_rate"]) * 100, places=6)

    def test_shop_inside_reference_band_is_ok(self):
        rows = rows_for("SEK20", "ayam_bawang", cooked=100, left=7)
        (c,) = rs.compare_outlet(rows, "SEK20")
        self.assertEqual(c["status"], rs.OK)
        self.assertEqual(c["excess_per_day"], 0.0)

    def test_small_item_over_rate_but_under_quantity_gate_is_ok(self):
        # 3 of 6 left is a terrible rate and ~1 piece a day: not worth a chase.
        rows = rows_for("SEK20", "ayam_madu", cooked=6, left=3)
        (c,) = rs.compare_outlet(rows, "SEK20")
        self.assertEqual(c["status"], rs.OK)

    def test_too_few_days_is_not_compared(self):
        rows = rows_for("SEK20", "ayam_bawang", cooked=100, left=30, n=rs.MIN_DAYS - 1)
        self.assertEqual(rs.compare_outlet(rows, "SEK20"), [])

    def test_key_in_errors_do_not_set_the_rate(self):
        rows = rows_for("SEK20", "ayam_bawang", cooked=100, left=5)
        rows.append({**rows[0], "id": 900, "business_date": "2026-11-01",
                     "cooked_qty": 2000, "left_qty": 1900})     # numpad slip
        rows.append({**rows[0], "id": 901, "business_date": "2026-11-02",
                     "cooked_qty": 50, "left_qty": 500})        # left > cooked
        rows.append({**rows[0], "id": 902, "business_date": "2026-11-03",
                     "left_qty": None})                         # day not closed
        stats = rs.outlet_stats(rows, "SEK20")["ayam_bawang"]
        self.assertEqual(stats["days"], 20)
        self.assertAlmostEqual(stats["rate"], 0.05)

    def test_unscored_dish_and_other_outlets_are_ignored(self):
        rows = (rows_for("SEK20", "ayam_goreng", cooked=200, left=80)
                + rows_for("SEK14", "ayam_bawang", cooked=100, left=30))
        self.assertEqual(rs.compare_outlet(rows, "SEK20"), [])

    def test_kg_item_uses_kg_gate(self):
        rows = rows_for("SEK20", "kambing", cooked=6.0, left=2.4, unit="kg")
        (c,) = rs.compare_outlet(rows, "SEK20")
        self.assertEqual(c["status"], rs.OVER)
        self.assertIn("kg/day", rs.format_report(
            [{"outlet_code": "SEK20", "display": "SEK-20", "items": [c]}]))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeSupabase()
        self.db.table("outlet_canonical").insert([
            {"code": "SEK20", "canonical_name": "SEK-20", "active": True},
            {"code": "SEK14", "canonical_name": "SEK-14", "active": True},
        ]).execute()
        self.db.table("kitchen_daily_usage").insert(
            rows_for("SEK20", "ayam_bawang", cooked=100, left=20)
            + [{**r, "id": r["id"] + 100} for r in
               rows_for("SEK14", "ayam_bawang", cooked=100, left=4)]
        ).execute()

    def test_report_names_the_loose_shop_first(self):
        text = rs.report(self.db, today=TODAY)
        self.assertIn("HJ SHARFUDDIN", text)
        self.assertLess(text.index("SEK-20"), text.index("SEK-14"))
        self.assertIn("🔴 Ayam Bawang: left 20% of cooked (reference 5%)", text)
        self.assertIn("✅ Ayam Bawang: left 4% of cooked", text)

    def test_only_over_drops_shops_that_are_fine(self):
        text = rs.format_report(rs.gather(self.db, today=TODAY), only_over=True)
        self.assertIn("SEK-20", text)
        self.assertNotIn("SEK-14", text)

    def test_single_outlet_and_empty_cases(self):
        text = rs.report(self.db, today=TODAY, outlet_code="SEK14")
        self.assertNotIn("SEK-20", text)
        self.assertIn("No outlet has", rs.report(FakeSupabase(), today=TODAY))
        self.assertEqual(rs.format_report([]), "")

    def test_reference_card_shows_buying_and_oil(self):
        card = rs.format_reference()
        self.assertIn("Kambing: left 14%", card)
        self.assertIn("Buying (Ayam Bawang)", card)
        self.assertIn("Cooking oil: 6.56 units/day", card)


if __name__ == "__main__":
    unittest.main()
