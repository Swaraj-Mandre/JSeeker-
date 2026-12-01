import json
from pathlib import Path

import pytest

from jobwatch.config import Company

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str):
    """Real API responses saved from each ATS (trimmed). Parsers are tested against these offline."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def greenhouse_company():
    return Company(name="Groww", ats="greenhouse", slug="groww")


@pytest.fixture
def lever_company():
    return Company(name="Meesho", ats="lever", slug="meesho")


@pytest.fixture
def ashby_company():
    return Company(name="OpenAI", ats="ashby", slug="openai")


@pytest.fixture
def workday_company():
    return Company(
        name="NVIDIA", ats="workday", host="nvidia.wd5.myworkdayjobs.com",
        tenant="nvidia", site="NVIDIAExternalCareerSite",
    )
