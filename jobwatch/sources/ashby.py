"""Ashby public job posting API.

Docs: https://developers.ashbyhq.com/docs/public-job-posting-api
Find a company's slug: its jobs live at jobs.ashbyhq.com/<slug>.
"""

from __future__ import annotations

from typing import Any

import requests

from ..config import Company
from ..models import Job
from ._util import clean, parse_iso

API = "https://api.ashbyhq.com/posting-api/job-board/{slug}"


def fetch(session: requests.Session, company: Company, timeout: float) -> list[Job]:
    response = session.get(API.format(slug=company.slug), timeout=timeout)
    response.raise_for_status()
    return parse(response.json(), company)


def _country(entry: dict[str, Any]) -> str:
    return clean(((entry.get("address") or {}).get("postalAddress") or {}).get("addressCountry"))


def parse(payload: dict[str, Any], company: Company) -> list[Job]:
    jobs = []
    for item in payload.get("jobs") or []:
        if not item.get("id") or item.get("isListed") is False:
            continue
        locations: list[str] = []
        # Primary location plus any secondary ones; add the country name when the
        # city alone doesn't say it (e.g. "Bengaluru" -> also "India").
        for entry in [item, *(item.get("secondaryLocations") or [])]:
            for text in (clean(entry.get("location")), _country(entry)):
                if text and text not in locations:
                    locations.append(text)
        jobs.append(
            Job(
                company_key=company.key,
                company=company.name,
                source="ashby",
                job_id=str(item["id"]),
                title=clean(item.get("title")),
                url=clean(item.get("jobUrl")),
                locations=tuple(locations),
                posted_at=parse_iso(item.get("publishedAt")),
            )
        )
    return jobs
