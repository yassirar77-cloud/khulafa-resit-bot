"""/hantar_semua: note parsing, group targets, the preview and the results."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import broadcast as bc


class ExtractText(unittest.TestCase):
    def test_keeps_line_breaks(self):
        msg = "/hantar_semua Salam semua.\n\nBistro 2 kg\nSg Besi 2 kg"
        self.assertEqual(bc.extract_text(msg), "Salam semua.\n\nBistro 2 kg\nSg Besi 2 kg")

    def test_bot_username_and_note_on_next_line(self):
        self.assertEqual(bc.extract_text("/hantar_semua@KhulafaBot\nSalam"), "Salam")

    def test_empty(self):
        for msg in (None, "", "/hantar_semua", "/hantar_semua   "):
            self.assertEqual(bc.extract_text(msg), "")


class Validate(unittest.TestCase):
    def test_empty_shows_usage(self):
        self.assertEqual(bc.validate(""), bc.USAGE)

    def test_too_long(self):
        self.assertIn("limit", bc.validate("x" * (bc.MAX_LEN + 1)))

    def test_ok(self):
        self.assertIsNone(bc.validate("Salam semua"))


class Targets(unittest.TestCase):
    def test_groups_only_sorted_and_deduped(self):
        rows = [
            {"outlet_code": "SEK6", "chat_id": -2},
            {"outlet_code": "BISTRO7", "chat_id": -1},
            {"outlet_code": "VISTA", "chat_id": 777},      # a person, not a group
            {"outlet_code": "SEK6B", "chat_id": -2},       # same group twice
            {"outlet_code": "KLANG", "chat_id": None},
        ]
        groups, skipped = bc.targets(rows)
        self.assertEqual(groups, [("BISTRO7", -1), ("SEK6", -2)])
        self.assertEqual(skipped, ["KLANG", "VISTA"])

    def test_no_rows(self):
        self.assertEqual(bc.targets(None), ([], []))


class Callback(unittest.TestCase):
    def test_round_trip(self):
        token = bc.new_token()
        for choice in ("yes", "no"):
            self.assertEqual(bc.parse_callback(bc.callback_data(token, choice)), (token, choice))

    def test_rejects_other_data(self):
        for data in (None, "", "bcast:abc:maybe", "review:1:save", "bcast::yes"):
            self.assertIsNone(bc.parse_callback(data))


class Formatting(unittest.TestCase):
    def test_preview_shows_note_and_groups(self):
        text = bc.format_preview("Salam semua", [("BISTRO7", -1), ("SEK6", -2)], ["VISTA"])
        self.assertIn("2 outlet group(s)", text)
        self.assertIn("Salam semua", text)
        self.assertIn("BISTRO7, SEK6", text)
        self.assertIn("VISTA", text)

    def test_results(self):
        text = bc.format_results([("BISTRO7", True, ""), ("SEK6", False, "Forbidden")])
        self.assertIn("Sent to 1 of 2", text)
        self.assertIn("❌ SEK6: Forbidden", text)


if __name__ == "__main__":
    unittest.main()
