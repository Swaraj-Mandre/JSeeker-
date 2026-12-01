"""The watcher: one cycle = check every due board, store new jobs, send alerts.

Flow of one cycle
    1. Fetch all due boards in parallel (network is the slow part, so threads help).
    2. For each board, in the main thread (SQLite likes one writer):
         - first time we see a board -> "seed": store all its current jobs silently.
           Otherwise your first run would send hundreds of alerts for old jobs.
         - later -> store only unseen jobs, run the filter, mark matches as pending.
    3. Send pending alerts from the database.

Health ("canary"): if a board fails N times in a row, or suddenly returns zero
jobs after having some, you get one "source broken" alert, then one
"working again" alert when it recovers. Silent failure is the worst failure.
"""

from __future__ import annotations

import html
import logging
import random
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime

import requests

from .config import Company, Settings
from .filters import evaluate
from .models import Job, now_utc
from .net import make_session
from .notify import Notifier, NotifyError, format_job_alert
from .sources import fetch_jobs
from .store import Store

log = logging.getLogger(__name__)

FetchFn = Callable[[requests.Session, Company, float], list[Job]]


class EmptyBoardError(Exception):
    """A board that used to have jobs returned none: likely a moved board or wrong slug."""


@dataclass
class CycleReport:
    checked: int = 0
    failed: int = 0
    new_jobs: int = 0
    matched: int = 0
    alerts_sent: int = 0
    seeded: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0

    def summary(self) -> str:
        parts = [
            f"checked {self.checked}",
            f"failed {self.failed}",
            f"new {self.new_jobs}",
            f"matched {self.matched}",
            f"alerts {self.alerts_sent}",
        ]
        if self.seeded:
            parts.append(f"seeded {sum(self.seeded.values())} jobs from {len(self.seeded)} new boards")
        return ", ".join(parts) + f" in {self.seconds:.1f}s"


def describe_error(err: BaseException) -> str:
    if isinstance(err, requests.HTTPError) and err.response is not None:
        code = err.response.status_code
        hint = " (wrong slug, or the company moved ATS?)" if code == 404 else ""
        return f"HTTP {code}{hint}"
    if isinstance(err, requests.Timeout):
        return "timed out"
    if isinstance(err, requests.ConnectionError):
        return "connection error"
    if isinstance(err, ValueError):
        return f"unexpected response format: {err}"
    return f"{type(err).__name__}: {err}"


class Watcher:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        notifier: Notifier,
        fetch: FetchFn = fetch_jobs,
        session: requests.Session | None = None,
        clock: Callable[[], datetime] = now_utc,
    ):
        self.settings = settings
        self.store = store
        self.notifier = notifier
        self.fetch = fetch
        self.session = session or make_session(pool_size=settings.max_workers)
        self.clock = clock
        self.cycle = 0

    # ---- one cycle ----

    def run_cycle(self) -> CycleReport:
        started = time.monotonic()
        self.cycle += 1
        report = CycleReport()
        due = [c for c in self.settings.companies if (self.cycle - 1) % c.every == 0]

        with ThreadPoolExecutor(max_workers=self.settings.max_workers) as pool:
            futures = {
                pool.submit(self.fetch, self.session, c, self.settings.request_timeout_seconds): c
                for c in due
            }
            for future in as_completed(futures):
                company = futures[future]
                report.checked += 1
                try:
                    self._handle_jobs(company, future.result(), report)
                except Exception as err:  # one bad board must never stop the others
                    report.failed += 1
                    self._handle_failure(company, err)

        self._send_pending(report)
        report.seconds = time.monotonic() - started
        return report

    def _handle_jobs(self, company: Company, jobs: list[Job], report: CycleReport) -> None:
        state = self.store.source_state(company.key)
        if not jobs and state and state.last_count:
            raise EmptyBoardError(f"returned 0 jobs (had {state.last_count} last time)")

        seen_at = self.clock()
        known = self.store.known_uids(company.key)
        unique = {job.uid: job for job in jobs}  # Workday paging can repeat a job
        new = [job for uid, job in unique.items() if uid not in known]
        seeding = not (state and state.seeded)

        rows = [(job, evaluate(job, self.settings.filters)) for job in new]
        self.store.add_jobs(rows, seen_at, from_seed=seeding)

        if seeding:
            report.seeded[company.name] = len(new)
            log.info("%s: first check, remembered %d existing jobs (no alerts for these)", company.name, len(new))
        else:
            matched = sum(v.matched for _, v in rows)
            report.new_jobs += len(new)
            report.matched += matched
            if new:
                log.info("%s: %d new job(s), %d match your filters", company.name, len(new), matched)

        if self.store.record_success(company.key, company.name, len(unique), seen_at):
            self._notify_quietly(f"✅ <b>{html.escape(company.name)}</b> ({company.ats}) is working again.")

    def _handle_failure(self, company: Company, err: BaseException) -> None:
        reason = describe_error(err)
        state = self.store.record_failure(company.key, company.name, reason)
        log.warning("%s (%s): check failed [%d in a row]: %s",
                    company.name, company.ats, state.consecutive_failures, reason)
        if state.consecutive_failures >= self.settings.failure_alert_threshold and not state.alerted_broken:
            sent = self._notify_quietly(
                f"⚠️ <b>{html.escape(company.name)}</b> ({company.ats}) failed "
                f"{state.consecutive_failures} checks in a row: {html.escape(reason)}\n"
                f"Check its entry in config.yaml."
            )
            if sent:
                self.store.mark_broken_alerted(company.key)

    # ---- alerts ----

    def _send_pending(self, report: CycleReport) -> None:
        pending = self.store.pending_alerts()
        if not pending:
            return
        limit = self.settings.max_alerts_per_cycle
        to_send, overflow = pending[:limit], pending[limit:]
        now = self.clock()

        for item in to_send:
            text, button = format_job_alert(item, now)
            try:
                self.notifier.send(text, button)
            except NotifyError as e:
                log.error("Could not send alert, will retry next cycle: %s", e)
                return  # keep the rest pending
            self.store.mark_notified([item.uid], now)
            report.alerts_sent += 1

        if overflow:
            by_company = Counter(item.company for item in overflow)
            listing = ", ".join(f"{html.escape(name)} ({n})" for name, n in by_company.most_common())
            if self._notify_quietly(
                f"📦 {len(overflow)} more matching jobs not sent individually: {listing}.\n"
                f"Your filters may be too broad. Run: python -m jobwatch check"
            ):
                self.store.mark_notified([item.uid for item in overflow], now)

    def _notify_quietly(self, text: str) -> bool:
        try:
            self.notifier.send(text)
            return True
        except NotifyError as e:
            log.error("Could not send notice: %s", e)
            return False

    # ---- forever loop ----

    def run_forever(self) -> None:
        interval, jitter = self.settings.poll_interval_seconds, self.settings.jitter_seconds
        log.info("Watching %d boards every ~%ds. Press Ctrl+C to stop.", len(self.settings.companies), interval)
        while True:
            started = time.monotonic()
            try:
                log.info("Cycle %d: %s", self.cycle + 1, self.run_cycle().summary())
            except Exception:
                # Keep the 24/7 loop alive; the traceback goes to the log for debugging.
                log.exception("Cycle crashed; will try again next cycle")
            # Jitter: a small random extra wait, so requests don't hit at exact clock times.
            delay = interval + random.uniform(0, jitter) - (time.monotonic() - started)
            time.sleep(max(5.0, delay))
