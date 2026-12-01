"""Workday career sites (the JSON API their own careers page calls).

This endpoint is not officially documented, so treat it as the most likely
adapter to break one day. The canary alert in watcher.py will tell you.

How to find host / tenant / site from a careers URL:
    https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite
            \\____ host ______________/       \\_______ site ______/
    tenant = the first part of the host ("nvidia").

With empty `search_text`, Workday lists the newest jobs first, so checking the
first few pages every cycle is enough to catch new postings. To narrow results
(e.g. to India only), open the careers page, pick filters, and copy the facet
ids from the browser's Network tab into `applied_facets`.
"""

from __future__ import annotations

from typing import Any

import requests

from ..config import Company
from ..models import Job
from ._util import clean

PAGE_SIZE = 20  # Workday's maximum page size


def fetch(session: requests.Session, company: Company, timeout: float) -> list[Job]:
    url = f"https://{company.host}/wday/cxs/{company.tenant}/{company.site}/jobs"
    jobs: list[Job] = []
    for page in range(company.max_pages):
        body = {
            "appliedFacets": company.applied_facets,
            "limit": PAGE_SIZE,
            "offset": page * PAGE_SIZE,
            "searchText": company.search_text,
        }
        response = session.post(url, json=body, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        jobs.extend(parse(data, company))
        if len(data.get("jobPostings") or []) < PAGE_SIZE:
            break
    return jobs


def parse(payload: dict[str, Any], company: Company) -> list[Job]:
    base = f"https://{company.host}/{company.site}"
    jobs = []
    for item in payload.get("jobPostings") or []:
        path = clean(item.get("externalPath"))
        if not path:
            continue
        location = clean(item.get("locationsText"))
        jobs.append(
            Job(
                company_key=company.key,
                company=company.name,
                source="workday",
                job_id=path,
                title=clean(item.get("title")),
                url=base + path,
                locations=(location,) if location else (),
                posted_label=clean(item.get("postedOn")) or None,
            )
        )
    return jobs
