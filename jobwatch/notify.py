"""Notifiers: Telegram for real use, console for testing.

Security note: the Telegram bot token is part of the request URL. Errors from
`requests` include the URL, so we never log them raw; we re-raise a message
without it. Otherwise your token would end up in the log file.
"""

from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime
from typing import Protocol

import requests

from .models import IST
from .net import USER_AGENT
from .store import AlertItem

log = logging.getLogger(__name__)

Button = tuple[str, str]  # (label, url)


class NotifyError(Exception):
    pass


class Notifier(Protocol):
    def send(self, text: str, button: Button | None = None) -> None: ...


class ConsoleNotifier:
    """Prints alerts instead of sending them. Used with --dry-run or when Telegram isn't set up."""

    def send(self, text: str, button: Button | None = None) -> None:
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        print("\n" + "-" * 60 + "\n" + plain + (f"\n-> {button[1]}" if button else "") + "\n" + "-" * 60)


class TelegramNotifier:
    API = "https://api.telegram.org/bot{token}/sendMessage"
    MIN_GAP_SECONDS = 1.1  # Telegram asks bots to stay around 1 message/second per chat

    def __init__(self, token: str, chat_id: str, timeout: float = 15):
        self._url = self.API.format(token=token)
        self.chat_id = chat_id
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last_sent = 0.0

    def send(self, text: str, button: Button | None = None) -> None:
        payload: dict = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if button:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": button[0], "url": button[1]}]]}

        for _ in range(3):
            wait = self.MIN_GAP_SECONDS - (time.monotonic() - self._last_sent)
            if wait > 0:
                time.sleep(wait)
            try:
                response = self.session.post(self._url, json=payload, timeout=self.timeout)
            except requests.RequestException as e:
                raise NotifyError(f"Telegram request failed ({type(e).__name__})") from None
            self._last_sent = time.monotonic()
            try:
                data = response.json()
            except ValueError:
                data = {}
            if response.status_code == 429:
                retry_after = (data.get("parameters") or {}).get("retry_after", 5)
                log.warning("Telegram rate limit, waiting %ss", retry_after)
                time.sleep(min(float(retry_after), 60))
                continue
            if not response.ok or not data.get("ok"):
                raise NotifyError(f"Telegram error {response.status_code}: {data.get('description', 'unknown')}")
            return
        raise NotifyError("Telegram kept rate-limiting; gave up after 3 tries")


# ---- message formatting ----


def describe_age(posted_at: datetime | None, posted_label: str | None, now: datetime) -> str:
    if posted_at is None:
        return posted_label or "posting time unknown"
    minutes = max(0, int((now - posted_at).total_seconds() // 60))
    if minutes < 60:
        return f"posted {minutes} min ago"
    if minutes < 48 * 60:
        return f"posted {minutes // 60} h ago"
    return f"posted {minutes // 1440} days ago (re-listed or old)"


def format_job_alert(item: AlertItem, now: datetime) -> tuple[str, Button]:
    esc = html.escape
    lines = [
        f"<b>{esc(item.title)}</b>",
        f"{esc(item.company)} · {esc(item.source)}",
    ]
    if item.locations:
        lines.append(f"📍 {esc(item.locations)}")
    seen = item.first_seen_at.astimezone(IST).strftime("%H:%M IST")
    lines.append(f"🕒 {esc(describe_age(item.posted_at, item.posted_label, now))} · seen {seen}")
    return "\n".join(lines), ("Open job", item.url)
