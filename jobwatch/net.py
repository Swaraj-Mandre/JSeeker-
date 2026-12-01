"""One shared HTTP session: connection reuse, timeouts and polite retries."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# A generic, honest client name. Never put personal details (name, email) here.
USER_AGENT = "jobwatch/0.1 (personal job alerts)"


def make_session(pool_size: int = 10, retries: bool = True) -> requests.Session:
    """Session that reuses connections and retries temporary server errors.

    429 (too many requests) and 5xx errors are usually temporary, so we retry
    them with a growing wait (1s, 2s) and obey the server's Retry-After header.
    404 is NOT retried: it means the slug is wrong or the board moved.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    retry = Retry(
        total=2 if retries else 0,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=pool_size, pool_maxsize=pool_size)
    session.mount("https://", adapter)
    return session
