"""SQLite storage: the watcher's memory.

Two jobs for the database:
1. Dedup. A job is alerted only if its uid was never stored before, so restarts
   and overlapping fetches never repeat an alert (this property is "idempotency").
2. Health. Per-board success/failure counts drive the "source broken" alerts.

Alerts are sent from the database (rows with matched=1 and notified_at NULL),
not straight from the fetch. If Telegram is down, the rows stay pending and are
sent next cycle: "at-least-once delivery".
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .filters import Verdict
from .models import Job
from .sources._util import parse_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    uid           TEXT PRIMARY KEY,
    company_key   TEXT NOT NULL,
    company       TEXT NOT NULL,
    source        TEXT NOT NULL,
    title         TEXT NOT NULL,
    url           TEXT NOT NULL,
    locations     TEXT NOT NULL,
    posted_at     TEXT,
    posted_label  TEXT,
    first_seen_at TEXT NOT NULL,
    from_seed     INTEGER NOT NULL DEFAULT 0,
    matched       INTEGER NOT NULL DEFAULT 0,
    filter_reason TEXT,
    notified_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company_key);
CREATE INDEX IF NOT EXISTS idx_jobs_pending ON jobs(matched, notified_at);

CREATE TABLE IF NOT EXISTS sources (
    company_key          TEXT PRIMARY KEY,
    company              TEXT NOT NULL,
    seeded               INTEGER NOT NULL DEFAULT 0,
    last_ok_at           TEXT,
    last_count           INTEGER,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT,
    alerted_broken       INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(frozen=True)
class SourceState:
    seeded: bool
    last_count: int | None
    consecutive_failures: int
    alerted_broken: bool


@dataclass(frozen=True)
class AlertItem:
    uid: str
    company: str
    source: str
    title: str
    url: str
    locations: str
    posted_at: datetime | None
    posted_label: str | None
    first_seen_at: datetime


def _ts(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- sources (health) ----

    def source_state(self, company_key: str) -> SourceState | None:
        row = self.conn.execute("SELECT * FROM sources WHERE company_key = ?", (company_key,)).fetchone()
        if row is None:
            return None
        return SourceState(
            seeded=bool(row["seeded"]),
            last_count=row["last_count"],
            consecutive_failures=row["consecutive_failures"],
            alerted_broken=bool(row["alerted_broken"]),
        )

    def record_success(self, company_key: str, company: str, count: int, at: datetime) -> bool:
        """Mark a good fetch. Returns True if the board had been reported broken (now recovered)."""
        before = self.source_state(company_key)
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO sources (company_key, company, seeded, last_ok_at, last_count)
                VALUES (?, ?, 1, ?, ?)
                ON CONFLICT(company_key) DO UPDATE SET
                    company = excluded.company, seeded = 1, last_ok_at = excluded.last_ok_at,
                    last_count = excluded.last_count, consecutive_failures = 0,
                    last_error = NULL, alerted_broken = 0
                """,
                (company_key, company, _ts(at), count),
            )
        return bool(before and before.alerted_broken)

    def record_failure(self, company_key: str, company: str, error: str) -> SourceState:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO sources (company_key, company, consecutive_failures, last_error)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(company_key) DO UPDATE SET
                    consecutive_failures = consecutive_failures + 1, last_error = excluded.last_error
                """,
                (company_key, company, error[:500]),
            )
        state = self.source_state(company_key)
        assert state is not None
        return state

    def mark_broken_alerted(self, company_key: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE sources SET alerted_broken = 1 WHERE company_key = ?", (company_key,))

    # ---- jobs ----

    def known_uids(self, company_key: str) -> set[str]:
        rows = self.conn.execute("SELECT uid FROM jobs WHERE company_key = ?", (company_key,))
        return {r["uid"] for r in rows}

    def add_jobs(self, rows: Iterable[tuple[Job, Verdict]], seen_at: datetime, from_seed: bool) -> int:
        """Insert jobs not seen before. Returns how many were actually new."""
        with self.conn:
            cur = self.conn.executemany(
                """
                INSERT OR IGNORE INTO jobs (uid, company_key, company, source, title, url, locations,
                    posted_at, posted_label, first_seen_at, from_seed, matched, filter_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        job.uid, job.company_key, job.company, job.source, job.title, job.url,
                        " | ".join(job.locations),
                        _ts(job.posted_at) if job.posted_at else None,
                        job.posted_label, _ts(seen_at), int(from_seed), int(verdict.matched),
                        verdict.reason,
                    )
                    for job, verdict in rows
                ],
            )
        return cur.rowcount

    def pending_alerts(self) -> list[AlertItem]:
        rows = self.conn.execute(
            """
            SELECT * FROM jobs
            WHERE matched = 1 AND notified_at IS NULL AND from_seed = 0
            ORDER BY first_seen_at, posted_at DESC
            """
        )
        return [
            AlertItem(
                uid=r["uid"], company=r["company"], source=r["source"], title=r["title"],
                url=r["url"], locations=r["locations"], posted_at=parse_iso(r["posted_at"]),
                posted_label=r["posted_label"], first_seen_at=parse_iso(r["first_seen_at"]),  # type: ignore[arg-type]
            )
            for r in rows
        ]

    def mark_notified(self, uids: Iterable[str], at: datetime) -> None:
        with self.conn:
            self.conn.executemany(
                "UPDATE jobs SET notified_at = ? WHERE uid = ?", [(_ts(at), uid) for uid in uids]
            )

    # ---- reporting ----

    def source_rows(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM sources ORDER BY company"))

    def counts(self) -> sqlite3.Row:
        return self.conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(from_seed = 0) AS new_after_seed,
                   SUM(matched = 1 AND from_seed = 0) AS matched,
                   SUM(notified_at IS NOT NULL) AS alerted
            FROM jobs
            """
        ).fetchone()

    def detection_delays_minutes(self) -> list[float]:
        """Minutes between 'company published' and 'we first saw it', for new matched jobs."""
        rows = self.conn.execute(
            "SELECT posted_at, first_seen_at FROM jobs "
            "WHERE from_seed = 0 AND matched = 1 AND posted_at IS NOT NULL"
        )
        delays = []
        for r in rows:
            posted, seen = parse_iso(r["posted_at"]), parse_iso(r["first_seen_at"])
            if posted and seen:
                delays.append((seen - posted).total_seconds() / 60)
        return delays
