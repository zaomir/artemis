#!/usr/bin/env python3
"""Notify the founder about committed Artemis forms without exporting client data."""
import argparse
import datetime as dt
import hashlib
import json
import re
import sqlite3
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

BRIDGE_GROUP = "-1004389492905"


def private_destination():
    try:
        value = Path("/etc/founder-telegram-chat-id").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""
    return value if re.fullmatch(r"[1-9][0-9]{5,15}", value) else ""


CHAT = private_destination()
BASE = "https://api.telegram.org/bot"
LABEL = {
    "C": "Крит: новая заявка",
    "T": "Тенерифе: список интереса",
    "J": "Тенерифе: отдельная форма регистрации",
    "K": "Тенерифе: запрос расчёта",
    "N": "Тенерифе: новая заявка на подписку",
}


class Rejected(RuntimeError):
    """Telegram confirmed non-delivery; retry on a subsequent tick."""


def telegram(token, method, **payload):
    request = urllib.request.Request(
        BASE + token + "/" + method, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=9) as response:
            envelope = json.load(response)
    except urllib.error.HTTPError as error:
        if 400 <= error.code < 500 and error.code != 408:
            raise Rejected from None
        raise RuntimeError("telegram_uncertain") from None
    except (OSError, ValueError):
        raise RuntimeError("telegram_uncertain") from None
    if not isinstance(envelope, dict) or envelope.get("ok") is not True:
        raise RuntimeError("telegram_uncertain")
    result = envelope.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("telegram_uncertain")
    return result


def provisioned_bot():
    try:
        raw = subprocess.check_output(
            ["/usr/bin/docker", "inspect", "--format", "{{json .Config.Env}}", "waha-telegram-bridge"],
            stderr=subprocess.DEVNULL, timeout=5,
        )
        config = dict(line.split("=", 1) for line in json.loads(raw) if "=" in line)
        token = config.get("TELEGRAM_BOT_TOKEN", "")
        if config.get("TELEGRAM_CHAT_ID") != BRIDGE_GROUP or not CHAT or not re.fullmatch(r"[0-9]+:[\w-]+", token, re.ASCII):
            raise ValueError()
        bot = telegram(token, "getMe")
        chat = telegram(token, "getChat", chat_id=CHAT)
        if str(bot.get("username", "")).casefold() != "wahatgbot" or str(chat.get("id")) != CHAT or chat.get("type") != "private":
            raise ValueError()
        return token
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise RuntimeError("telegram_route_unverified") from None


def candidates(db, cutoff):
    # Return only static types and internal identifiers, never names/contact/message.
    for kind, row_id, created in db.execute("""
        SELECT 'C', id, created_at FROM leads
          WHERE julianday(created_at) > julianday(?) AND consent
          AND instr(coalesce(name, ''), 'TEST') = 0
          AND instr(coalesce(message, ''), 'TEST') = 0
        UNION ALL
        SELECT CASE WHEN page='/tenerife/join/' THEN 'J'
                    WHEN page LIKE '%/calculadora/%' THEN 'K' ELSE 'T' END, id, created_at
          FROM tenerife_waitlist
          WHERE julianday(created_at) > julianday(?) AND consent
          AND instr(coalesce(name,''), 'TEST') = 0
        UNION ALL
        SELECT 'N', source_event_id, created_at FROM artemis_events
          WHERE julianday(created_at) > julianday(?) AND legacy_table IS NULL
          AND source_event_id LIKE 'artemis:submission:%'
          AND json_extract(CASE WHEN json_valid(payload) THEN payload END,'$.capture_origin')='website'
          AND json_extract(CASE WHEN json_valid(payload) THEN payload END,'$.intent')='newsletter_only'
        ORDER BY 3
    """, (cutoff, cutoff, cutoff)):
        yield kind, hashlib.sha256(f"{kind}:{row_id}:{created}".encode()).hexdigest()[:20]


def process(source, state, cutoff, get_token=provisioned_bot, send=telegram):
    state.execute("""CREATE TABLE IF NOT EXISTS receipts (
        ref TEXT PRIMARY KEY, result TEXT NOT NULL, message_id INTEGER
    )""")
    counts = dict(new=0, sent=0, rejected=0, uncertain=0)
    token = None
    for kind, ref in candidates(source, cutoff):
        if state.execute("SELECT 1 FROM receipts WHERE ref=?", (ref,)).fetchone():
            continue
        if counts["new"] >= 20:
            break
        counts["new"] += 1
        if token is None:
            token = get_token()
        with state:
            claim = state.execute("INSERT OR IGNORE INTO receipts VALUES (?, 'pending', NULL)", (ref,))
        if claim.rowcount != 1:
            continue
        text = f"Artemis Resort · {LABEL[kind]}\nНомер уведомления: ART-{ref}\nДанные заявки: в системе проекта."
        try:
            result = send(token, "sendMessage", chat_id=CHAT, text=text,
                          link_preview_options={"is_disabled": True})
            if str((result.get("chat") or {}).get("id")) != CHAT or not isinstance(result.get("message_id"), int):
                raise RuntimeError("telegram_readback_unverified")
        except Rejected:
            with state:
                state.execute("DELETE FROM receipts WHERE ref=?", (ref,))
            counts["rejected"] += 1
            break
        except (RuntimeError, ValueError, TypeError, OSError):
            with state:
                state.execute("UPDATE receipts SET result='uncertain' WHERE ref=?", (ref,))
            counts["uncertain"] += 1
            break
        with state:
            state.execute("UPDATE receipts SET result='sent', message_id=? WHERE ref=?", (result["message_id"], ref))
        counts["sent"] += 1
    counts["needs_review"] = state.execute("SELECT count(*) FROM receipts WHERE result != 'sent'").fetchone()[0]
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="/var/www/artemis/leads.db", type=Path)
    parser.add_argument("--state", default="/var/lib/artemis-founder-form-notifier/receipts.db", type=Path)
    parser.add_argument("--cutoff-file", default="/etc/artemis/founder-form-notifier.since", type=Path)
    parser.add_argument("--check-route", action="store_true")
    args = parser.parse_args()
    try:
        if args.check_route:
            provisioned_bot()
            print('{"telegram_route_verified":true}')
            return 0
        cutoff = args.cutoff_file.read_text().strip()
        parsed = dt.datetime.fromisoformat(cutoff)
        if not parsed.tzinfo or parsed > dt.datetime.now(dt.timezone.utc):
            raise ValueError("invalid cutoff")
        with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect(args.state) as dst:
            counts = process(src, dst, cutoff)
        print(json.dumps(counts))
        return 1 if counts["rejected"] or counts["needs_review"] else 0
    except (sqlite3.Error, ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
