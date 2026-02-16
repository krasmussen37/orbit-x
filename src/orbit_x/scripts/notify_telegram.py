#!/usr/bin/env python3
"""C3: Telegram notification — push engagement opportunities to Kyle.

After scoring, pushes high-value opportunities via Telegram Bot API.
Uses the format_output module for Telegram-ready markdown.

Usage:
    python scripts/notify_telegram.py                    # send top opportunities
    python scripts/notify_telegram.py --top 5            # top 5 only
    python scripts/notify_telegram.py --dry-run           # preview without sending
    python scripts/notify_telegram.py --full-report       # all lenses + opportunities
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from db.models import get_db_path, init_db
from scripts.format_output import (
    format_full_report,
    format_opportunities_telegram,
)

# Telegram config
TELEGRAM_BOT_TOKEN_SECRET = "telegram-bot-token"  # BWS secret name
TELEGRAM_CHAT_ID_SECRET = "telegram-chat-id"      # BWS secret name


def get_telegram_config() -> tuple[str, str]:
    """Get Telegram bot token and chat ID from env or BWS."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")

    if token and chat_id:
        return token, chat_id

    # Try BWS for missing values
    if not token:
        try:
            result = subprocess.run(
                ["bws", "secret", "get", TELEGRAM_BOT_TOKEN_SECRET],
                capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                token = json.loads(result.stdout)["value"]
        except Exception:
            pass

    if not chat_id:
        try:
            result = subprocess.run(
                ["bws", "secret", "get", TELEGRAM_CHAT_ID_SECRET],
                capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                chat_id = json.loads(result.stdout)["value"]
        except Exception:
            pass

    if not token or not chat_id:
        raise SystemExit(
            "ERROR: Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars, "
            "or configure BWS secrets."
        )

    return token, chat_id


def send_telegram(token: str, chat_id: str, text: str,
                  parse_mode: str = "MarkdownV2") -> bool:
    """Send a message via Telegram Bot API.

    Handles message length limits by splitting into chunks.
    """
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    max_len = 4096  # Telegram message length limit

    # Split long messages
    chunks = []
    if len(text) <= max_len:
        chunks = [text]
    else:
        lines = text.split("\n")
        current = ""
        for line in lines:
            if len(current) + len(line) + 1 > max_len:
                if current:
                    chunks.append(current)
                current = line
            else:
                current = f"{current}\n{line}" if current else line
        if current:
            chunks.append(current)

    success = True
    for chunk in chunks:
        resp = requests.post(url, json={
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }, timeout=15)

        if resp.status_code != 200:
            print(f"  Telegram API error: {resp.status_code}: {resp.text[:200]}")
            success = False

    return success


def main():
    parser = argparse.ArgumentParser(
        description="Push engagement opportunities to Telegram")
    parser.add_argument("--top", type=int, default=10,
                        help="Number of opportunities to send")
    parser.add_argument("--full-report", action="store_true",
                        help="Send full report (all lenses)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview message without sending")
    args = parser.parse_args()

    db_path = get_db_path()
    conn = init_db(db_path)

    try:
        if args.full_report:
            message = format_full_report(conn, limit=args.top, telegram=True)
        else:
            message = format_opportunities_telegram(conn, limit=args.top)

        if args.dry_run:
            print("=== DRY RUN — Telegram message preview ===\n")
            print(message)
            print(f"\n=== Message length: {len(message)} chars ===")
            return

        token, chat_id = get_telegram_config()
        print(f"Sending to Telegram (chat_id={chat_id})...")

        ok = send_telegram(token, chat_id, message)
        if ok:
            print("Sent successfully.")
        else:
            print("Some messages failed to send.")
            sys.exit(1)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
