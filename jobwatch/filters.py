"""Rule-based filter: the free, instant first stage of the funnel.

Order of checks: title exclude -> title include -> location.
Every decision returns a reason, so "why didn't I get alerted for X?" has an answer
(it is stored in the database next to each job).

Design choice: when the location is unknown (e.g. Workday's "2 Locations"),
we let the job through by default. In alerting, a missed job costs more than
one extra notification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import FilterConfig
from .models import Job

# Location text that tells us nothing: empty, or Workday's "3 Locations".
_UNKNOWN_LOCATION = re.compile(r"^\s*(\d+\s+locations?)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Verdict:
    matched: bool
    reason: str


def evaluate(job: Job, rules: FilterConfig) -> Verdict:
    for pattern in rules.title_exclude:
        if pattern.search(job.title):
            return Verdict(False, f"title excluded by /{pattern.pattern}/")

    if rules.title_include and not any(p.search(job.title) for p in rules.title_include):
        return Verdict(False, "title matched no include pattern")

    return _check_location(job, rules)


def _check_location(job: Job, rules: FilterConfig) -> Verdict:
    if not rules.location_include and not rules.countries_include:
        return Verdict(True, "no location rules")

    if job.country and job.country.upper() in rules.countries_include:
        return Verdict(True, f"country {job.country}")

    known = [loc for loc in job.locations if not _UNKNOWN_LOCATION.match(loc)]
    if not known:
        if rules.allow_unknown_location:
            return Verdict(True, "location unknown (allowed)")
        return Verdict(False, "location unknown")

    for loc in known:
        for pattern in rules.location_include:
            if pattern.search(loc):
                return Verdict(True, f"location {loc!r} matched /{pattern.pattern}/")

    return Verdict(False, f"location {' | '.join(known)!r} matched no pattern")
