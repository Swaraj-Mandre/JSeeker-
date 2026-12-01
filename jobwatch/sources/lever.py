"""Lever public postings API.

Docs: https://github.com/lever/postings-api
Find a company's slug: its jobs live at jobs.lever.co/<slug>.
Note: Lever returns full descriptions, so big boards are large downloads.
Use `every: N` in config.yaml to check those less often.
"""

from __future__ import annotations

from typing import Any

import requests

from ..config import Company
from ..models import Job
from ._util import clean, from_epoch_ms

API = "https://api.lever.co/v0/postings/{slug}"


def fetch(session: requests.Session, company: Company, timeout: float) -> list[Job]:
    response = session.get(API.format(slug=company.slug), params={"mode": "json"}, timeout=timeout)
    response.raise_for_status()
    return parse(response.json(), company)


def parse(payload: list[dict[str, Any]], company: Company) -> list[Job]:
    jobs = []
    for item in payload or []:
        if not item.get("id"):
            continue
        categories = item.get("categories") or {}
        locations = [clean(x) for x in categories.get("allLocations") or []]
        if not locations and categories.get("location"):
            locations = [clean(categories["location"])]
        jobs.append(
            Job(
                company_key=company.key,
                company=company.name,
                source="lever",
                job_id=str(item["id"]),
                title=clean(item.get("text")),
                url=clean(item.get("hostedUrl")),
                locations=tuple(x for x in locations if x),
                country=clean(item.get("country")).upper() or None,
                posted_at=from_epoch_ms(item.get("createdAt")),
            )
        )
    return jobs
