"""/hantar_semua: one note from the director to every outlet Telegram group.

The director types ``/hantar_semua`` followed by the note (newlines kept).
The bot replies in the director's private chat with a preview: the note as
it will go out and the list of groups it will reach, with Hantar / Batal
buttons. Nothing is sent until Hantar is pressed, and a button only sends
the exact note its own preview showed (each preview gets its own token).

Pure helpers live here so they can be tested without Telegram or Supabase;
bot.py does the I/O. Targets come from ``outlet_managers`` (the same table
/ping_managers uses). Only group chats (negative chat ids) are targets: a
manager registered by DM is a person, not an outlet group, and is listed as
skipped in the preview.
"""
from __future__ import annotations

import re
import secrets

COMMAND = "hantar_semua"
ALIAS = "broadcast"
CALLBACK_PREFIX = "bcast"
CALLBACK_PATTERN = rf"^{CALLBACK_PREFIX}:[A-Za-z0-9_-]+:(yes|no)$"
PENDING_KEY = "broadcast_pending"

# Telegram caps a message at 4096 characters; the group bot puts the cashier's
# name on top, so leave room for it.
MAX_LEN = 3800

USAGE = (
    "Usage: /hantar_semua <note>\n"
    "Type the note after the command (new lines are kept). I'll show you a "
    "preview and the groups it goes to; nothing is sent until you press Hantar."
)

_COMMAND_RE = re.compile(r"^/\S+[ \t]*\n?(.*)$", re.DOTALL)


def extract_text(message_text: str | None) -> str:
    """The note after the command word, with its line breaks kept.

    ``/hantar_semua@KhulafaBot Salam\\nBaris 2`` -> ``Salam\\nBaris 2``."""
    if not message_text:
        return ""
    m = _COMMAND_RE.match(message_text.strip())
    return (m.group(1) if m else "").strip()


def validate(text: str) -> str | None:
    """An error to show the director, or None when the note can go."""
    if not text:
        return USAGE
    if len(text) > MAX_LEN:
        return (
            f"⚠️ The note is {len(text)} characters; the limit is {MAX_LEN}. "
            "Please shorten it or split it into two."
        )
    return None


def targets(rows) -> tuple[list[tuple[str, int]], list[str]]:
    """(outlet_code, chat_id) for each outlet GROUP, sorted by outlet, one per
    chat; plus the outlet codes skipped because their chat is not a group."""
    seen: set[int] = set()
    groups: list[tuple[str, int]] = []
    skipped: list[str] = []
    for row in sorted(rows or [], key=lambda r: str(r.get("outlet_code") or "")):
        code = str(row.get("outlet_code") or "?")
        try:
            chat_id = int(row.get("chat_id"))
        except (TypeError, ValueError):
            skipped.append(code)
            continue
        if chat_id >= 0:
            skipped.append(code)
            continue
        if chat_id in seen:
            continue
        seen.add(chat_id)
        groups.append((code, chat_id))
    return groups, skipped


def new_token() -> str:
    return secrets.token_urlsafe(6)


def callback_data(token: str, choice: str) -> str:
    return f"{CALLBACK_PREFIX}:{token}:{choice}"


def parse_callback(data: str | None) -> tuple[str, str] | None:
    """(token, choice) from a button's callback data, or None."""
    m = re.match(CALLBACK_PATTERN, data or "")
    if not m:
        return None
    _, token, choice = (data or "").split(":", 2)
    return token, choice


def format_preview(text: str, groups, skipped) -> str:
    lines = [
        f"📣 Preview: this note goes to {len(groups)} outlet group(s).",
        "",
        "────────",
        text,
        "────────",
        "",
        "Groups: " + (", ".join(code for code, _ in groups) or "none"),
    ]
    if skipped:
        lines.append("Not sent (not a group chat): " + ", ".join(skipped))
    lines.append("")
    lines.append("Each group's copy starts with the cashier on shift, as usual.")
    lines.append("Press Hantar to send, or Batal to cancel.")
    return "\n".join(lines)


def format_results(results) -> str:
    """results: list of (outlet_code, ok, detail)."""
    sent = sum(1 for _, ok, _ in results if ok)
    lines = [f"📣 Sent to {sent} of {len(results)} outlet group(s)."]
    for code, ok, detail in results:
        lines.append(f"✅ {code}" if ok else f"❌ {code}: {detail}")
    return "\n".join(lines)
