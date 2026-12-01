"""Command-line entry point:  python -m jobwatch <command>

Commands
    check          Fetch every board once and show what your filters would match. No alerts, no database.
    once           Run one real cycle (store + alert), then exit.
    run            Run forever, one cycle every poll_interval_seconds.
    probe SLUG...  Find out which ATS (Greenhouse / Lever / Ashby) a company uses.
    find-chat-id   Show your Telegram chat id (after you message your bot once).
    test-telegram  Send yourself a test message.
    stats          Health of each board and how fast new jobs were detected.
"""

from __future__ import annotations

import argparse
import logging
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Company, ConfigError, Settings, load_settings
from .filters import evaluate
from .net import make_session
from .notify import ConsoleNotifier, Notifier, NotifyError, TelegramNotifier
from .sources import fetch_jobs
from .store import Store
from .watcher import Watcher, describe_error

log = logging.getLogger("jobwatch")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # Windows consoles choke on non-ASCII job titles
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="jobwatch", description="Watch job boards and alert on new matches.")
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml (default: ./config.yaml)")
    parser.add_argument("--dry-run", action="store_true", help="print alerts instead of sending to Telegram")
    parser.add_argument("-v", "--verbose", action="store_true", help="more detailed logs")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="show what each board returns and what matches (no alerts)")
    sub.add_parser("once", help="run one cycle")
    sub.add_parser("run", help="run forever")
    probe = sub.add_parser("probe", help="find which ATS a company uses")
    probe.add_argument("slugs", nargs="+", help="guesses like: razorpay cred groww")
    sub.add_parser("find-chat-id", help="show your Telegram chat id (message your bot first)")
    sub.add_parser("test-telegram", help="send a test message")
    sub.add_parser("stats", help="board health and detection speed")
    args = parser.parse_args(argv)

    if args.command == "probe":
        _setup_logging(None, args.verbose)
        return cmd_probe(args.slugs)

    try:
        settings = load_settings(args.config)
    except ConfigError as e:
        print(f"Config problem: {e}", file=sys.stderr)
        return 2
    _setup_logging(settings.log_path, args.verbose)

    if args.command == "check":
        return cmd_check(settings)
    if args.command == "stats":
        return cmd_stats(settings)
    if args.command == "find-chat-id":
        return cmd_find_chat_id(settings)

    notifier = _make_notifier(settings, args.dry_run)
    if args.command == "test-telegram":
        return cmd_test_telegram(settings, notifier)

    store = Store(settings.database_path)
    watcher = Watcher(settings, store, notifier)
    try:
        if args.command == "once":
            log.info("Cycle 1: %s", watcher.run_cycle().summary())
        else:
            watcher.run_forever()
    except KeyboardInterrupt:
        log.info("Stopped by you (Ctrl+C).")
    finally:
        store.close()
    return 0


def _setup_logging(log_path: Path | None, verbose: bool) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # Rotating: the log never grows past ~3 MB, important on a small server disk.
        handlers.append(RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _make_notifier(settings: Settings, dry_run: bool) -> Notifier:
    if dry_run:
        return ConsoleNotifier()
    if settings.telegram_token and settings.telegram_chat_id:
        return TelegramNotifier(settings.telegram_token, settings.telegram_chat_id)
    log.warning("Telegram is not set up (.env is missing values), so alerts will be printed here.")
    return ConsoleNotifier()


# ---- commands ----


def cmd_check(settings: Settings) -> int:
    session = make_session(pool_size=settings.max_workers)
    timeout = settings.request_timeout_seconds

    def run(company: Company):
        try:
            return company, fetch_jobs(session, company, timeout), None
        except Exception as e:
            return company, [], e

    with ThreadPoolExecutor(max_workers=settings.max_workers) as pool:
        results = list(pool.map(run, settings.companies))

    failures = 0
    for company, jobs, err in results:
        if err:
            failures += 1
            print(f"\n✗ {company.name} [{company.ats}]  ERROR: {describe_error(err)}")
            continue
        matches = [j for j in jobs if evaluate(j, settings.filters).matched]
        print(f"\n✓ {company.name} [{company.ats}]  {len(jobs)} jobs, {len(matches)} match your filters")
        for job in matches[:5]:
            print(f"    • {job.title}  —  {' | '.join(job.locations) or 'location unknown'}")
        if len(matches) > 5:
            print(f"    … and {len(matches) - 5} more")
    print(f"\n{len(results) - failures}/{len(results)} boards OK.")
    return 1 if failures else 0


def cmd_probe(slugs: list[str]) -> int:
    session = make_session(retries=False)
    found_any = False
    for raw in slugs:
        slug = raw.strip().lower()
        hits = []
        for ats in ("greenhouse", "lever", "ashby"):
            company = Company(name=slug, ats=ats, slug=slug)
            try:
                jobs = fetch_jobs(session, company, 15)
            except Exception:
                continue
            if jobs:
                hits.append(f"{ats} ({len(jobs)} jobs)")
        if hits:
            found_any = True
            print(f"{slug}: found on {', '.join(hits)}")
        else:
            print(f"{slug}: not found on Greenhouse/Lever/Ashby (try another spelling, or it may use Workday/another ATS)")
    return 0 if found_any else 1


def cmd_find_chat_id(settings: Settings) -> int:
    if not settings.telegram_token:
        print("Put TELEGRAM_BOT_TOKEN in .env first (see README, Telegram setup).")
        return 1
    url = f"https://api.telegram.org/bot{settings.telegram_token}/getUpdates"
    try:
        data = make_session(retries=False).get(url, timeout=15).json()
    except Exception as e:  # never print the exception: its message contains the token
        print(f"Could not reach Telegram ({type(e).__name__}).")
        return 1
    if not data.get("ok"):
        print(f"Telegram said: {data.get('description', 'unknown error')} (is the token right?)")
        return 1
    chats = {}
    for update in data.get("result", []):
        chat = (update.get("message") or {}).get("chat") or {}
        if chat.get("id"):
            chats[chat["id"]] = chat.get("first_name") or chat.get("title") or ""
    if not chats:
        print("No messages yet. Open your bot in Telegram, press Start, send 'hi', then run this again.")
        return 1
    for chat_id, name in chats.items():
        print(f"chat id {chat_id}  ({name})  ->  put TELEGRAM_CHAT_ID={chat_id} in .env")
    return 0


def cmd_test_telegram(settings: Settings, notifier: Notifier) -> int:
    if not isinstance(notifier, TelegramNotifier):
        print("Telegram is not set up. Fill TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env (see README).")
        return 1
    try:
        notifier.send("✅ <b>jobwatch</b> can reach you. Alerts will arrive here.")
    except NotifyError as e:
        print(f"Failed: {e}")
        return 1
    print("Sent! Check Telegram.")
    return 0


def cmd_stats(settings: Settings) -> int:
    if not settings.database_path.exists():
        print("No database yet. Run: python -m jobwatch once")
        return 1
    store = Store(settings.database_path)
    try:
        counts = store.counts()
        print(f"Jobs stored: {counts['total']}  |  new since first check: {counts['new_after_seed'] or 0}"
              f"  |  matched: {counts['matched'] or 0}  |  alerted: {counts['alerted'] or 0}")
        delays = store.detection_delays_minutes()
        if delays:
            print(f"Detection delay (published -> seen), {len(delays)} jobs: "
                  f"median {statistics.median(delays):.0f} min, best {min(delays):.0f} min")
        print(f"\n{'Board':<22}{'Last OK (UTC)':<22}{'Jobs':>6}{'Fails':>7}  Last error")
        for r in store.source_rows():
            print(f"{r['company'][:21]:<22}{(r['last_ok_at'] or '-')[:19]:<22}{r['last_count'] or 0:>6}"
                  f"{r['consecutive_failures']:>7}  {r['last_error'] or ''}")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
