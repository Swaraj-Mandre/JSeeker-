"""Core data types shared by every part of the watcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Job:
    """One job posting, in the same shape no matter which ATS it came from.

    Every source adapter converts its own JSON into this. Everything after the
    adapters (filter, database, alerts) only ever sees Job objects, so adding a
    new ATS never touches the rest of the system.
    """

    company_key: str  # which board it came from, e.g. "greenhouse:groww"
    company: str  # display name, e.g. "Groww"
    source: str  # ATS name, e.g. "greenhouse"
    job_id: str  # the ATS's own id for the posting
    title: str
    url: str
    locations: tuple[str, ...] = ()
    country: str | None = None  # ISO code when the ATS gives one, e.g. "IN"
    posted_at: datetime | None = None  # when the company published it, if known
    posted_label: str | None = None  # text when there is no exact time ("Posted Today")

    @property
    def uid(self) -> str:
        """Globally unique id, so the same job is never stored or alerted twice."""
        return f"{self.company_key}:{self.job_id}"
