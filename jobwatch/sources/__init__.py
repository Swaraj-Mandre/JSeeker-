"""Source adapters: one module per ATS, all returning list[Job].

Adapter pattern: each module knows one ATS's URL and JSON shape and nothing
else. When an ATS changes its format, only its own file needs fixing.
Each module splits `fetch` (network) from `parse` (pure logic), so `parse`
can be tested against saved JSON without touching the internet.
"""

from __future__ import annotations

from collections.abc import Callable

import requests

from ..config import Company
from ..models import Job
from . import ashby, greenhouse, lever, workday

Fetcher = Callable[[requests.Session, Company, float], list[Job]]

FETCHERS: dict[str, Fetcher] = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "workday": workday.fetch,
}


def fetch_jobs(session: requests.Session, company: Company, timeout: float) -> list[Job]:
    return FETCHERS[company.ats](session, company, timeout)
