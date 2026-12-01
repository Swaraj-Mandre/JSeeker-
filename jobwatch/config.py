"""Load config.yaml and .env into typed objects, failing early with clear messages.

Why "fail early": a typo in config should stop the program at startup with a
message that names the bad field, not crash at 3 a.m. on the server.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

SUPPORTED_ATS = ("greenhouse", "lever", "ashby", "workday")


class ConfigError(Exception):
    """The config file is missing something or has an invalid value."""


@dataclass(frozen=True)
class Company:
    name: str
    ats: str
    slug: str | None = None
    every: int = 1  # check this board every N cycles (use >1 for huge boards)
    # Workday only:
    host: str | None = None
    tenant: str | None = None
    site: str | None = None
    search_text: str = ""
    applied_facets: dict[str, list[str]] = field(default_factory=dict, hash=False)
    max_pages: int = 3

    @property
    def key(self) -> str:
        if self.ats == "workday":
            return f"workday:{self.tenant}/{self.site}"
        return f"{self.ats}:{self.slug}"


@dataclass(frozen=True)
class FilterConfig:
    title_include: tuple[re.Pattern[str], ...] = ()
    title_exclude: tuple[re.Pattern[str], ...] = ()
    location_include: tuple[re.Pattern[str], ...] = ()
    countries_include: frozenset[str] = frozenset()
    allow_unknown_location: bool = True


@dataclass(frozen=True)
class Settings:
    companies: tuple[Company, ...]
    filters: FilterConfig
    database_path: Path
    log_path: Path
    poll_interval_seconds: int = 180
    jitter_seconds: int = 30
    max_workers: int = 8
    request_timeout_seconds: int = 20
    failure_alert_threshold: int = 3
    max_alerts_per_cycle: int = 25
    telegram_token: str | None = None
    telegram_chat_id: str | None = None


def load_settings(path: str | Path) -> Settings:
    """Read config.yaml (and .env next to it) and return validated Settings."""
    path = Path(path).resolve()
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    load_dotenv(path.parent / ".env")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path.name} is not valid YAML: {e}") from e
    return parse_settings(raw, base_dir=path.parent, env=os.environ)


def parse_settings(raw: dict[str, Any], base_dir: Path, env: Any = None) -> Settings:
    """Build Settings from an already-loaded dict. Separate from file I/O so tests can use it."""
    env = env or {}
    if not isinstance(raw, dict):
        raise ConfigError("Config must be a YAML mapping (key: value pairs).")

    companies = tuple(_parse_company(c, i) for i, c in enumerate(raw.get("companies") or []))
    if not companies:
        raise ConfigError("companies: list at least one company to watch.")
    seen: set[str] = set()
    for c in companies:
        if c.key in seen:
            raise ConfigError(f"companies: {c.key} is listed twice.")
        seen.add(c.key)

    db = base_dir / str(raw.get("database_path", "data/jobs.db"))
    log = base_dir / str(raw.get("log_path", "data/jobwatch.log"))

    return Settings(
        companies=companies,
        filters=_parse_filters(raw.get("filters") or {}),
        database_path=db,
        log_path=log,
        poll_interval_seconds=_positive_int(raw, "poll_interval_seconds", 180, minimum=30),
        jitter_seconds=_positive_int(raw, "jitter_seconds", 30, minimum=0),
        max_workers=_positive_int(raw, "max_workers", 8, minimum=1),
        request_timeout_seconds=_positive_int(raw, "request_timeout_seconds", 20, minimum=1),
        failure_alert_threshold=_positive_int(raw, "failure_alert_threshold", 3, minimum=1),
        max_alerts_per_cycle=_positive_int(raw, "max_alerts_per_cycle", 25, minimum=1),
        telegram_token=(env.get("TELEGRAM_BOT_TOKEN") or "").strip() or None,
        telegram_chat_id=(env.get("TELEGRAM_CHAT_ID") or "").strip() or None,
    )


def _positive_int(raw: dict[str, Any], name: str, default: int, minimum: int) -> int:
    value = raw.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ConfigError(f"{name}: must be a whole number >= {minimum} (got {value!r}).")
    return value


def _parse_company(raw: Any, index: int) -> Company:
    where = f"companies[{index}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: each company must be a mapping like {{name: X, ats: Y, slug: Z}}.")
    name = str(raw.get("name") or "").strip()
    ats = str(raw.get("ats") or "").strip().lower()
    if not name:
        raise ConfigError(f"{where}: 'name' is required.")
    where = f"{where} ({name})"
    if ats not in SUPPORTED_ATS:
        raise ConfigError(f"{where}: 'ats' must be one of {', '.join(SUPPORTED_ATS)} (got {ats!r}).")

    every = raw.get("every", 1)
    if not isinstance(every, int) or every < 1:
        raise ConfigError(f"{where}: 'every' must be a whole number >= 1.")

    if ats == "workday":
        missing = [k for k in ("host", "tenant", "site") if not raw.get(k)]
        if missing:
            raise ConfigError(f"{where}: Workday needs {', '.join(missing)}.")
        facets = raw.get("applied_facets") or {}
        if not isinstance(facets, dict):
            raise ConfigError(f"{where}: 'applied_facets' must be a mapping.")
        max_pages = raw.get("max_pages", 3)
        if not isinstance(max_pages, int) or not 1 <= max_pages <= 50:
            raise ConfigError(f"{where}: 'max_pages' must be between 1 and 50.")
        return Company(
            name=name,
            ats=ats,
            every=every,
            host=str(raw["host"]).strip().removeprefix("https://").strip("/"),
            tenant=str(raw["tenant"]).strip(),
            site=str(raw["site"]).strip(),
            search_text=str(raw.get("search_text") or ""),
            applied_facets={str(k): [str(v) for v in vals] for k, vals in facets.items()},
            max_pages=max_pages,
        )

    slug = str(raw.get("slug") or "").strip()
    if not slug:
        raise ConfigError(f"{where}: 'slug' is required for {ats}.")
    return Company(name=name, ats=ats, slug=slug, every=every)


def _parse_filters(raw: dict[str, Any]) -> FilterConfig:
    if not isinstance(raw, dict):
        raise ConfigError("filters: must be a mapping.")
    countries = raw.get("countries_include") or []
    return FilterConfig(
        title_include=_compile_all(raw, "title_include"),
        title_exclude=_compile_all(raw, "title_exclude"),
        location_include=_compile_all(raw, "location_include"),
        countries_include=frozenset(str(c).strip().upper() for c in countries),
        allow_unknown_location=bool(raw.get("allow_unknown_location", True)),
    )


def _compile_all(raw: dict[str, Any], name: str) -> tuple[re.Pattern[str], ...]:
    patterns = raw.get(name) or []
    if not isinstance(patterns, list):
        raise ConfigError(f"filters.{name}: must be a list of patterns.")
    compiled = []
    for p in patterns:
        try:
            compiled.append(re.compile(str(p), re.IGNORECASE))
        except re.error as e:
            raise ConfigError(f"filters.{name}: bad pattern {p!r}: {e}") from e
    return tuple(compiled)
