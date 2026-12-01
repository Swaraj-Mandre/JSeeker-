"""Parsers turn each ATS's JSON into Job objects. If an ATS changes its format,
save a fresh response into tests/fixtures/ and these tests show exactly what broke."""

from datetime import timezone

from jobwatch.sources import ashby, greenhouse, lever, workday

from .conftest import load_fixture


def _common_checks(jobs, source):
    assert jobs, "parser returned no jobs"
    for job in jobs:
        assert job.source == source
        assert job.title
        assert job.url.startswith("https://")
        assert job.uid.startswith(job.company_key + ":")
    assert len({j.uid for j in jobs}) == len(jobs), "uids must be unique"


def test_greenhouse(greenhouse_company):
    jobs = greenhouse.parse(load_fixture("greenhouse.json"), greenhouse_company)
    _common_checks(jobs, "greenhouse")
    assert len(jobs) == 4
    assert jobs[0].company_key == "greenhouse:groww"
    assert all(j.locations for j in jobs)
    assert all(j.posted_at is not None and j.posted_at.tzinfo for j in jobs)


def test_lever(lever_company):
    jobs = lever.parse(load_fixture("lever.json"), lever_company)
    _common_checks(jobs, "lever")
    assert len(jobs) == 4
    assert all(j.country == "IN" for j in jobs)
    assert jobs[-1].locations == ("tamil nadu",)
    assert jobs[0].posted_at.tzinfo == timezone.utc


def test_ashby_skips_unlisted_and_adds_countries(ashby_company):
    jobs = ashby.parse(load_fixture("ashby.json"), ashby_company)
    _common_checks(jobs, "ashby")
    assert len(jobs) == 3  # the isListed=false job is skipped
    first = jobs[0]
    assert len(first.locations) > 1  # primary + secondary locations
    assert "United States" in first.locations  # country name added from the address
    assert len(set(first.locations)) == len(first.locations)  # no duplicates


def test_workday(workday_company):
    jobs = workday.parse(load_fixture("workday.json"), workday_company)
    _common_checks(jobs, "workday")
    assert jobs[0].url.startswith("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/")
    assert jobs[0].posted_label  # e.g. "Posted 30+ Days Ago"
    assert jobs[0].posted_at is None
    assert jobs[2].locations == ("2 Locations",)


def test_parsers_survive_missing_fields(greenhouse_company, lever_company, ashby_company, workday_company):
    """Real APIs sometimes omit fields. A missing field should never crash the watcher."""
    assert greenhouse.parse({"jobs": [{"id": 1, "title": "X"}]}, greenhouse_company)[0].locations == ()
    assert lever.parse([{"id": "a"}], lever_company)[0].posted_at is None
    assert ashby.parse({"jobs": [{"id": "a", "title": "X"}]}, ashby_company)[0].locations == ()
    assert workday.parse({"jobPostings": [{"title": "no path"}]}, workday_company) == []
    assert greenhouse.parse({}, greenhouse_company) == []
