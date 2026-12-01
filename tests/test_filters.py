"""Table-driven tests: each row is (title, locations, country, expected).
When you change your criteria, add rows for jobs you must / must not be alerted about."""

from pathlib import Path

import pytest

from jobwatch.config import load_settings, parse_settings
from jobwatch.filters import evaluate
from jobwatch.models import Job

RULES = parse_settings(
    {
        "companies": [{"name": "X", "ats": "greenhouse", "slug": "x"}],
        "filters": {
            "title_include": [r"\bintern(ship)?\b", r"\bsoftware (development )?engineer", r"\bsde\b"],
            "title_exclude": [r"\b(senior|staff|lead|manager)\b", r"\b(talent|marketing)\b"],
            "location_include": [r"\bindia\b", r"\b(bengaluru|bangalore|pune)\b", r"^\s*remote\s*$"],
            "countries_include": ["IN"],
            "allow_unknown_location": True,
        },
    },
    base_dir=Path("."),
).filters


def job(title, locations=(), country=None):
    return Job(company_key="greenhouse:x", company="X", source="greenhouse", job_id="1",
               title=title, url="https://example.com", locations=tuple(locations), country=country)


@pytest.mark.parametrize(
    "title, locations, country, expected",
    [
        ("Software Engineer Intern", ["Bengaluru, India"], None, True),
        ("Software Development Engineer", ["Pune"], None, True),
        ("SDE 1", ["Remote"], None, True),
        ("Senior Software Engineer", ["Bengaluru"], None, False),  # exclude wins
        ("Talent Acquisition Intern", ["Bengaluru"], None, False),  # non-tech intern
        ("Software Engineer", ["San Francisco"], None, False),  # wrong place
        ("Software Engineer", ["Remote - US"], None, False),  # foreign remote
        ("Software Engineer", ["tamil nadu"], "IN", True),  # Lever country code
        ("Software Engineering Intern", ["2 Locations"], None, True),  # unknown -> allowed
        ("Software Engineering Intern", [], None, True),
        ("International Relations Associate", ["India"], None, False),  # \b stops "intern" in "International"
        ("Product Designer", ["India"], None, False),  # no include pattern
    ],
)
def test_filter(title, locations, country, expected):
    verdict = evaluate(job(title, locations, country), RULES)
    assert verdict.matched is expected, verdict.reason


def test_unknown_location_can_be_rejected():
    strict = RULES.__class__(**{**RULES.__dict__, "allow_unknown_location": False})
    assert evaluate(job("SDE Intern", ["3 Locations"]), strict).matched is False


def test_project_config_loads():
    """config.yaml in the project root must always be valid."""
    settings = load_settings(Path(__file__).parent.parent / "config.yaml")
    assert settings.companies
