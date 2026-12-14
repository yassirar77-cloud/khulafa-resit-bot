"""Source-level checks that bot.py wires outlet-group delivery.

bot.py can't be imported in tests (Telegram/Supabase clients and env vars),
so, like the other *_wiring tests, these read it as text."""

import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _block(src, marker):
    start = src.index(marker)
    end = src.find("\nasync def ", start + 1)
    return src[start:end if end != -1 else len(src)]


class OutletGroupsWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.src = f.read()

    def test_bot_client_prefixes_names_and_cache_is_loaded_first(self):
        run = _block(self.src, "async def run_bot(")
        self.assertIn(".bot(OutletGroupBot(token=TELEGRAM_BOT_TOKEN,", run)
        # A real connection pool (the default one lost bills in a burst).
        self.assertIn("request=telegram_io.build_request()", run)
        self.assertNotIn(".token(TELEGRAM_BOT_TOKEN)", run)
        self.assertLess(run.index("cashier_names.configure(supabase)"),
                        run.index("Application.builder()"))

    def test_money_reports_gated_out_of_groups(self):
        for marker, key in (
            ("async def post_weekly_manager_reports(", "FOOD_COST"),
            ("async def post_bill_analysis(", "BILL_ANALYSIS"),
            ("async def post_weekly_praise(", "PRAISE"),
            ("async def post_overbuy_checks(", "OVERBUY"),
        ):
            body = _block(self.src, marker)
            self.assertIn(f"group_reports.blocked(", body, marker)
            self.assertIn(f"group_reports.{key}", body, marker)

    def test_task_reports_are_not_gated(self):
        for marker in ("async def post_key_stock_checks(",
                       "async def post_slow_item_checks(",
                       "async def post_cook_plans(",
                       "async def post_missing_bill_checks(",
                       "async def post_order_drafts("):
            self.assertNotIn("group_reports.blocked(", _block(self.src, marker))

    def test_spike_question_goes_back_to_the_upload_group(self):
        self.assertIn("cashier_names.outlet_for_chat(message.chat_id)", self.src)

    def test_director_commands_registered_and_gated(self):
        for name, fn in (("cashier", "cashier_command"),
                         ("ping_managers", "ping_managers_command")):
            self.assertIn(f'CommandHandler("{name}", {fn})', self.src)
            body = _block(self.src, f"async def {fn}(")
            self.assertIn("is_reviewer(_command_owner_id(update))", body)

    def test_broadcast_is_director_only_and_waits_for_hantar(self):
        self.assertIn("CommandHandler(broadcast.COMMAND, hantar_semua_command)", self.src)
        self.assertIn("CallbackQueryHandler(hantar_semua_callback, pattern=broadcast.CALLBACK_PATTERN)", self.src)
        cmd = _block(self.src, "async def hantar_semua_command(")
        self.assertIn("is_reviewer(_command_owner_id(update))", cmd)
        # The command only previews; sending happens on the button.
        self.assertNotIn("context.bot.send_message", cmd)
        cb = _block(self.src, "async def hantar_semua_callback(")
        self.assertIn("is_reviewer(user_id)", cb)
        self.assertIn('pending.get("token") != token', cb)
        self.assertLess(cb.index('if choice != "yes"'), cb.index("context.bot.send_message"))


if __name__ == "__main__":
    unittest.main()


class StaffChatWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.src = f.read()

    def test_commands_registered_and_director_only(self):
        for name, fn in (("lang", "lang_command"),
                         ("staff_preview", "staff_preview_command")):
            self.assertIn(f'CommandHandler("{name}", {fn})', self.src)
            self.assertIn("is_reviewer(_command_owner_id(update))",
                          _block(self.src, f"async def {fn}("))

    def test_scheduled_checkins_only_run_in_preview(self):
        self.assertIn("for _slot, (_shift, _time, _purpose) in staff_chat.SLOTS.items():", self.src)
        body = _block(self.src, "async def run_staff_preview(")
        self.assertIn("staff_chat.style() != staff_chat.PREVIEW", body)
        # Preview goes to the director chat, never a group.
        self.assertIn("application, ALERT_CHAT_ID, staff_chat.format_preview(slot, preview_rows)", body)
        self.assertNotIn("decision.target_chat_id", body)


class StaffLiveWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.src = f.read()

    def test_reply_handler_runs_alongside_others(self):
        self.assertIn("handle_staff_reply),\n        group=1,", self.src)

    def test_jobs_registered(self):
        self.assertIn('id="staff_live_tick"', self.src)
        self.assertIn('id="staff_morning_summary"', self.src)

    def test_live_outlets_skip_classic_duplicates(self):
        self.assertIn("_staff_live_now(entry.get(\"outlet_code\"))",
                      _block(self.src, "async def post_cook_plans("))
        self.assertIn("_staff_live_now(cashier_names.outlet_for_chat(",
                      _block(self.src, "async def post_missing_bill_checks("))
        # The 20:00 order draft and 10:30 key-stock check would duplicate
        # the 20:05 order and 10:35 stock check-ins.
        self.assertIn("_staff_live_now(cashier_names.outlet_for_chat(msg[\"target\"]))",
                      _block(self.src, "async def post_order_drafts("))
        self.assertIn("_staff_live_now(cashier_names.outlet_for_chat(decision.target_chat_id))",
                      _block(self.src, "async def post_key_stock_checks("))

    def test_honest_answer_and_order_learning_wired(self):
        entry = _block(self.src, "async def handle_staff_reply(")
        self.assertIn("await _handle_staff_text(message, context, message.text, code)", entry)
        # Voice notes go through the same flow once transcribed.
        voice = _block(self.src, "async def handle_staff_voice(")
        # Transcription uses the shift's /lang as set; none set -> None -> auto-detect.
        self.assertIn("stt_language = cashier_names.language_for(code, shift, default=None)", voice)
        self.assertIn("staff_voice.transcribe, audio, stt_language)", voice)
        self.assertIn("staff_voice.accept(transcript)", voice)
        self.assertIn("await _handle_staff_text(message, context, text, code)", voice)
        self.assertIn("staff_voice.type_instead_text(language)", voice)
        # A bounce is logged with its reason, API errors at WARNING.
        self.assertIn("why = staff_voice.bounce(transcript)", voice)
        self.assertIn('log = logger.warning if why["level"] == "warning" else logger.info', voice)
        self.assertIn('asked to type — %s%s (lang=%s, %ss)', voice)
        self.assertIn('staff_voice.failed("too_long"', voice)
        self.assertIn('staff_voice.failed("download_error"', voice)
        self.assertIn('CommandHandler("voice_stats", voice_stats_command)', self.src)
        stats = _block(self.src, "async def voice_stats_command(")
        self.assertIn('.eq("kind", staff_voice.KIND)', stats)
        self.assertIn("staff_voice.format_stats(rows, _outlet_label, since=week)", stats)
        body = _block(self.src, "async def _handle_staff_text(")
        # Every saved answer is acknowledged; an unmatched message is asked
        # which question it is for (rate-limited per group).
        self.assertIn("await _acknowledge(message, thread, parsed, text)", body)
        self.assertIn("staff_ack.unmatched(thread.get(\"language\"), open_threads)", body)
        self.assertIn('_prompt_due("unmatched", message.chat_id, now)', body)
        # No open question: say so (rate-limited), with the transcript for a voice note.
        self.assertIn('_prompt_due("nothing_open", message.chat_id, now)', body)
        self.assertIn("staff_ack.nothing_open(", body)
        self.assertLess(body.index("if not thread:"), body.index("staff_ack.nothing_open("))
        self.assertLess(body.index("staff_ack.nothing_open("), body.index("staff_live.parse_reply"))
        ackfn = _block(self.src, "async def _acknowledge(")
        self.assertIn('transcript=text if getattr(message, "voice", None) else None', ackfn)
        self.assertIn("vocabulary=staff_chat.item_vocabulary()", ackfn)
        detail = _block(self.src, "async def _save_detail(")
        self.assertIn("await _acknowledge(message, thread, parsed, text)", detail)
        # _save_detail uses context.application (issue flagging), so it must
        # be handed the context — it once raised NameError on every detail.
        self.assertIn("text=None, *, context)", detail)
        self.assertIn("await _save_detail(waiting, message, code, text, context=context)", body)
        self.assertIn("staff_live.asks_if_bot(text)", body)
        self.assertIn('parsed.get("asks_if_bot")', body)
        self.assertIn("await _save_order_answer(thread, parsed, text)", body)
        saver = _block(self.src, "async def _save_order_answer(")
        self.assertIn("staff_orders.rows_for_reply(thread, items, text)", saver)
        self.assertIn("order_proposal.apply_edits(proposal, items)", saver)
        self.assertIn("order_proposal.order_rows(thread, lines, text, confirmed=True)", saver)
        # The honesty check comes before the open-question lookup, so it
        # works when nothing was asked.
        self.assertLess(body.index("asks_if_bot(text)"),
                        body.index("_active_thread"))

    def test_nudge_off_wired(self):
        tick = _block(self.src, "async def staff_live_tick(")
        self.assertIn("silenced = closed | await asyncio.to_thread(_nudge_off_outlets, now.date())", tick)
        self.assertIn("staff_live.plan_tick(threads, now, silenced)", tick)
        cmd = _block(self.src, "async def nudge_off_command(")
        self.assertIn("staff_nudge.parse_off_args(context.args, known)", cmd)
        self.assertIn('on_conflict="outlet_code,day"', cmd)
        self.assertIn("staff_nudge.off_log_row(code, today, by, message.chat_id)", cmd)
        self.assertNotIn("CLOSED_TABLE", cmd)          # silenced, never marked closed
        self.assertIn('CommandHandler("nudge_off", nudge_off_command)', self.src)

    def test_buttons_wired(self):
        self.assertIn('CallbackQueryHandler(handle_staff_button, pattern=r"^sc:\\d+:\\w+$")',
                      self.src)
        send = _block(self.src, "async def _live_send_or_queue(")
        self.assertIn("reply_markup=_markup(thread_id", send)
        # Questions run side by side now (staff_ops): nothing is closed early.
        self.assertNotIn('{"status": staff_live.NO_REPLY}', send)
        tap = _block(self.src, "async def handle_staff_button(")
        self.assertIn("staff_live.tap_outcome(", tap)
        self.assertIn("_record_handin", tap)

    def test_paused_check_ins_do_not_run(self):
        self.assertIn("staff_live.slot_enabled(slot)",
                      _block(self.src, "async def run_staff_preview("))

    def test_handed_in_bills_not_re_asked(self):
        self.assertIn("_recent_handins(today)", _block(self.src, "def _build_staff_preview("))

    def test_sales_poll_has_its_own_client(self):
        self.assertIn("run_ingest_once, _sales_supabase()",
                      _block(self.src, "async def poll_sales_emails("))

    def test_samples_command_director_only(self):
        self.assertIn('CommandHandler("staff_samples", staff_samples_command)', self.src)
        self.assertIn("is_reviewer(_command_owner_id(update))",
                      _block(self.src, "async def staff_samples_command("))


class StaffOpsWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.src = f.read()

    def test_jobs_and_command(self):
        for slot in ("leftover", "sales", "wastage", "afternoon", "praise"):
            self.assertIn(f'("{slot}", {{', self.src)
        self.assertIn('id=f"staff_ops_{_slot}"', self.src)
        self.assertIn('CommandHandler("draft", draft_command)', self.src)

    def test_upload_hooks(self):
        photo = _block(self.src, "async def handle_photo(")
        self.assertIn("supplier=False)", photo)      # mini market, any receipt type
        self.assertIn("supplier=True,", photo)       # one bill question, after item_prices
        self.assertLess(photo.index("supplier=False)"), photo.index("if receipt_type == ReceiptType.STAFF_ADVANCE:"))
        self.assertLess(photo.index("save_item_prices,"), photo.index("supplier=True,"))
        # the old audit questions only go out outside live groups
        self.assertIn("if not ops_group:\n        if findings:\n            await ask_audit_questions", photo)

    def test_daily_limit_and_reaction(self):
        send = _block(self.src, "async def _ops_send(")
        self.assertIn("staff_ops.may_send(", send)
        self.assertIn('"not_asked": True', send)
        upload = _block(self.src, "async def staff_ops_on_upload(")
        self.assertNotIn("set_message_reaction", upload)   # handle_photo reacts
        self.assertIn("_already_asked", upload)


class LeftoverSkipWiring(unittest.TestCase):
    def test_leftover_skips_groups_that_filled_the_0200_form(self):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            src = f.read()
        run = _block(src, "async def run_staff_ops(")
        self.assertIn("_left_form_filled, db, today - timedelta(days=1)", run)
        self.assertIn("if chat_id in filled:", run)
        helper = src[src.index("def _left_form_filled("):]
        helper = helper[:helper.index("\ndef ")]
        self.assertIn("kitchen_usage.PHASE_LEFT", helper)
        self.assertIn('"submitted"', helper)


class QuietReceiptWiring(unittest.TestCase):
    """Outlet groups: reactions on the bill photo instead of confirmation texts."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.photo = _block(f.read(), "async def handle_photo(")

    def test_reading_reaction_replaces_processing_text(self):
        self.assertIn("quiet = cashier_names.outlet_for_chat(message.chat_id) is not None",
                      self.photo)
        self.assertIn('if not (quiet and await _react(context.bot, message, RECEIPT_READING)):\n'
                      '            await telegram_io.best_effort(\n'
                      '                lambda: message.reply_text(_receipt_text(message.chat_id, "reading")),',
                      self.photo)

    def test_saved_reaction_replaces_confirmation(self):
        self.assertIn("await _react(context.bot, message, RECEIPT_SAVED)", self.photo)
        self.assertIn("if not saved_quietly:\n            await _reply_chunked(message, user_alert)",
                      self.photo)

    def test_problems_still_get_text(self):
        self.assertIn('_receipt_text(message.chat_id, "read_failed")', self.photo)
        self.assertIn('_receipt_text(message.chat_id, "save_failed")', self.photo)


class OldGroupMessagesWiring(unittest.TestCase):
    """Old group messages: one staff question per bill, language-aware texts,
    no separate nudges in live groups."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO_ROOT, "bot.py")) as f:
            cls.src = f.read()

    def test_receipt_texts_follow_cashier_language(self):
        texts = self.src[self.src.index("_RECEIPT_TEXTS = {"):self.src.index("def _receipt_text(")]
        for key in ("reading", "read_failed", "save_failed", "review_dup", "review_failed",
                    "review_flagged", "advance_noname"):
            self.assertIn(f'"{key}": {{', texts)
        helper = self.src[self.src.index("def _receipt_text("):]
        helper = helper[:helper.index("\n\n\n")]
        self.assertIn("cashier_names.language_for_chat(chat_id)", helper)

    def test_no_17h_nudge_in_live_groups(self):
        body = _block(self.src, "async def post_question_reminders(")
        self.assertIn("if not _staff_live_now(cashier_names.outlet_for_chat(q.get(\"chat_id\")))",
                      body)

    def test_slow_items_skip_live_groups(self):
        body = _block(self.src, "async def post_slow_item_checks(")
        self.assertIn("_staff_live_now(cashier_names.outlet_for_chat(decision.target_chat_id))",
                      body)

    def test_tamil_spike_note_only_outside_live_groups(self):
        photo = _block(self.src, "async def handle_photo(")
        self.assertIn("if spikes and ops_group:", photo)
        self.assertIn('ops_candidates["pricerise"]', photo)
        self.assertLess(photo.index("if spikes and ops_group:"),
                        photo.index("format_spike_message_tamil(spike)"))

    def test_one_combined_reminder_message(self):
        tick = _block(self.src, "async def staff_live_tick(")
        self.assertIn("staff_live.group_reminders(actions)", tick)
        self.assertIn("staff_live.reminder_text(latest.get(\"language\"), len(due))", tick)
