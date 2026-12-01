"""End-to-end tests of one watcher cycle, with fake job boards and a fake notifier.
No network: the fetch function is swapped for one that returns whatever the test wants."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from jobwatch.config import parse_settings
from jobwatch.models import Job
from jobwatch.notify import NotifyError
from jobwatch.store import Store
from jobwatch.watcher import Watcher

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def make_settings(**overrides):
    raw = {
        "companies": [
            {"name": "Acme", "ats": "greenhouse", "slug": "acme"},
            {"name": "Beta", "ats": "lever", "slug": "beta"},
        ],
        "filters": {"title_include": [r"\bintern\b"], "location_include": [r"\bindia\b"]},
        "failure_alert_threshold": 3,
    }
    raw.update(overrides)
    return parse_settings(raw, base_dir=Path("."))


def job(key, job_id, title="SDE Intern", location="Bengaluru, India"):
    source = key.split(":")[0]
    return Job(company_key=key, company=key, source=source, job_id=job_id, title=title,
               url=f"https://example.com/{job_id}", locations=(location,))


class FakeBoards:
    """Stands in for the internet. boards[key] is a list of jobs or an exception to raise."""

    def __init__(self):
        self.boards = {"greenhouse:acme": [], "lever:beta": []}

    def __call__(self, session, company, timeout):
        result = self.boards[company.key]
        if isinstance(result, Exception):
            raise result
        return list(result)


class FakeNotifier:
    def __init__(self):
        self.sent = []
        self.fail = False

    def send(self, text, button=None):
        if self.fail:
            raise NotifyError("telegram down")
        self.sent.append(text)


@pytest.fixture
def env():
    settings = make_settings()
    store = Store(":memory:")
    boards, notifier = FakeBoards(), FakeNotifier()
    watcher = Watcher(settings, store, notifier, fetch=boards, clock=lambda: NOW)
    yield watcher, boards, notifier
    store.close()


def test_first_cycle_seeds_silently(env):
    watcher, boards, notifier = env
    boards.boards["greenhouse:acme"] = [job("greenhouse:acme", "1"), job("greenhouse:acme", "2")]
    report = watcher.run_cycle()
    assert report.seeded == {"Acme": 2, "Beta": 0}
    assert notifier.sent == []  # old jobs are remembered, not alerted


def test_new_matching_job_alerts_once(env):
    watcher, boards, notifier = env
    boards.boards["greenhouse:acme"] = [job("greenhouse:acme", "1")]
    watcher.run_cycle()  # seed

    boards.boards["greenhouse:acme"] += [
        job("greenhouse:acme", "2"),  # new, matches
        job("greenhouse:acme", "3", title="Senior Manager"),  # new, no match
    ]
    report = watcher.run_cycle()
    assert (report.new_jobs, report.matched, report.alerts_sent) == (2, 1, 1)
    assert "SDE Intern" in notifier.sent[0]

    watcher.run_cycle()  # same jobs again
    assert len(notifier.sent) == 1  # no duplicate alert


def test_broken_board_alerts_once_then_recovers(env):
    watcher, boards, notifier = env
    boards.boards["lever:beta"] = [job("lever:beta", "1")]
    watcher.run_cycle()

    boards.boards["lever:beta"] = ConnectionError("down")
    for _ in range(5):
        watcher.run_cycle()
    broken = [m for m in notifier.sent if "failed" in m]
    assert len(broken) == 1 and "Beta" in broken[0]

    boards.boards["lever:beta"] = [job("lever:beta", "1")]
    watcher.run_cycle()
    assert any("working again" in m for m in notifier.sent)


def test_board_suddenly_empty_counts_as_failure(env):
    watcher, boards, _ = env
    boards.boards["greenhouse:acme"] = [job("greenhouse:acme", "1")]
    watcher.run_cycle()
    boards.boards["greenhouse:acme"] = []
    report = watcher.run_cycle()
    assert report.failed == 1


def test_alert_retried_when_telegram_is_down(env):
    watcher, boards, notifier = env
    watcher.run_cycle()  # seed (empty boards)
    boards.boards["greenhouse:acme"] = [job("greenhouse:acme", "9")]
    notifier.fail = True
    assert watcher.run_cycle().alerts_sent == 0
    notifier.fail = False
    assert watcher.run_cycle().alerts_sent == 1  # still pending, sent now


def test_too_many_matches_are_summarised():
    store = Store(":memory:")
    boards, notifier = FakeBoards(), FakeNotifier()
    watcher = Watcher(make_settings(max_alerts_per_cycle=2), store, notifier, fetch=boards, clock=lambda: NOW)
    watcher.run_cycle()  # seed
    boards.boards["greenhouse:acme"] = [job("greenhouse:acme", str(i)) for i in range(5)]
    report = watcher.run_cycle()
    assert report.alerts_sent == 2
    assert "3 more matching jobs" in notifier.sent[-1]
    assert store.pending_alerts() == []  # nothing left to flood later
    store.close()


def test_every_n_cycles():
    settings = make_settings(companies=[{"name": "Big", "ats": "greenhouse", "slug": "big", "every": 3}])
    store = Store(":memory:")
    calls = []

    def fetch(session, company, timeout):
        calls.append(company.key)
        return [job("greenhouse:big", "1")]

    watcher = Watcher(settings, store, FakeNotifier(), fetch=fetch, clock=lambda: NOW)
    for _ in range(6):
        watcher.run_cycle()
    assert len(calls) == 2  # cycles 1 and 4
    store.close()
