"""Greenhouse public job board API.

Docs: https://developers.greenhouse.io/job-board.html
Find a company's slug: its careers page links to boards.greenhouse.io/<slug>
or job-boards.greenhouse.io/<slug>.
"""

from __future__ import annotations

from typing import Any

import requests

from ..config import Company
from ..models import Job
from ._util import clean, parse_iso

API = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"


def fetch(session: requests.Session, company: Company, timeout: float) -> list[Job]:
    response = session.get(API.format(slug=company.slug), timeout=timeout)
    response.raise_for_status()
    return parse(response.json(), company)


def parse(payload: dict[str, Any], company: Company) -> list[Job]:
    jobs = []
    for item in payload.get("jobs") or []:
        if not item.get("id"):
            continue
        location = clean((item.get("location") or {}).get("name"))
        jobs.append(
            Job(
                company_key=company.key,
                company=company.name,
                source="greenhouse",
                job_id=str(item["id"]),
                title=clean(item.get("title")),
                url=clean(item.get("absolute_url")),
                locations=(location,) if location else (),
                # first_published = when the job went live. (updated_at changes on any edit,
                # so it would make old jobs look new.)
                posted_at=parse_iso(item.get("first_published")),
            )
        )
    return jobs
