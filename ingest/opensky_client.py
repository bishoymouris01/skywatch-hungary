"""OpenSky Network REST API client.

Implements the OAuth2 client-credentials flow (the only auth OpenSky accepts since 2026),
retries with exponential backoff, HTTP 429 handling and credit logging.

Docs: https://openskynetwork.github.io/opensky-api/rest.html
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from ingest.config import API_BASE_URL, TOKEN_URL, BoundingBox, Credentials

log = logging.getLogger(__name__)

RATE_LIMIT_REMAINING = "X-Rate-Limit-Remaining"
RATE_LIMIT_RETRY_AFTER = "X-Rate-Limit-Retry-After-Seconds"
USER_AGENT = "skywatch-hungary/0.1 (+https://github.com/bishoymouris01/skywatch-hungary)"

FlightKind = Literal["arrival", "departure"]


class OpenSkyError(Exception):
    """Base class for OpenSky failures that a scheduled job should survive."""


class OpenSkyAuthError(OpenSkyError):
    """The OAuth2 token could not be obtained or was rejected."""


class OpenSkyRateLimited(OpenSkyError):
    """Credits are exhausted (HTTP 429)."""

    def __init__(self, retry_after: float | None) -> None:
        """Store the server-suggested wait in seconds, if any."""
        super().__init__(f"rate limited by OpenSky (retry after {retry_after} s)")
        self.retry_after = retry_after


class OpenSkyUnavailable(OpenSkyError):
    """The API kept failing (timeouts, connection errors, 5xx) after all retries."""


@dataclass
class StatesResponse:
    """Result of /states/all.

    Attributes:
        time: Server timestamp (Unix seconds) the state vectors are valid for.
        states: Raw state-vector rows (lists in the documented field order). Never None.
        credits_remaining: Value of X-Rate-Limit-Remaining, if the server sent it.
    """

    time: int
    states: list[list[Any]] = field(default_factory=list)
    credits_remaining: int | None = None


def _parse_float_header(response: httpx.Response, name: str) -> float | None:
    raw = response.headers.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _backoff_delay(attempt: int, base: float, cap: float = 30.0) -> float:
    """Exponential backoff with full jitter: base * 2^(attempt-1), plus up to 1 s."""
    return min(cap, base * 2 ** (attempt - 1)) + random.uniform(0, 1)


class TokenManager:
    """Fetch and cache an OAuth2 access token, refreshing it shortly before expiry."""

    def __init__(
        self,
        credentials: Credentials,
        http_client: httpx.Client,
        *,
        token_url: str = TOKEN_URL,
        refresh_margin_s: float = 30.0,
        max_attempts: int = 3,
        backoff_base_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        """Create a token manager; no request is made until a token is needed."""
        self._credentials = credentials
        self._http = http_client
        self._token_url = token_url
        self._refresh_margin_s = refresh_margin_s
        self._max_attempts = max_attempts
        self._backoff_base_s = backoff_base_s
        self._clock = clock
        self._sleep = sleep or time.sleep
        self._token: str | None = None
        self._expires_at = 0.0

    def get_token(self) -> str:
        """Return a valid access token, fetching a new one if needed.

        Raises:
            OpenSkyAuthError: If the token endpoint rejects the credentials or keeps failing.
        """
        if self._token and self._clock() < self._expires_at - self._refresh_margin_s:
            return self._token
        return self._fetch()

    def invalidate(self) -> None:
        """Forget the cached token (e.g. after a 401) so the next call fetches a new one."""
        self._token = None
        self._expires_at = 0.0

    def _fetch(self) -> str:
        data = {
            "grant_type": "client_credentials",
            "client_id": self._credentials.client_id,
            "client_secret": self._credentials.client_secret,
        }
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._http.post(self._token_url, data=data)
            except httpx.TransportError as exc:
                log.warning("token request failed", extra={"attempt": attempt, "error": str(exc)})
                if attempt == self._max_attempts:
                    raise OpenSkyAuthError(f"token endpoint unreachable: {exc}") from exc
                self._sleep(_backoff_delay(attempt, self._backoff_base_s))
                continue

            if response.status_code >= 500 and attempt < self._max_attempts:
                log.warning(
                    "token endpoint server error",
                    extra={"attempt": attempt, "status": response.status_code},
                )
                self._sleep(_backoff_delay(attempt, self._backoff_base_s))
                continue
            if response.status_code != 200:
                raise OpenSkyAuthError(
                    f"token request failed with HTTP {response.status_code}: {response.text[:200]}"
                )

            try:
                body = response.json()
                token = str(body["access_token"])
            except (ValueError, KeyError) as exc:
                raise OpenSkyAuthError("token response has no access_token") from exc
            expires_in = float(body.get("expires_in", 1800))
            self._token = token
            self._expires_at = self._clock() + expires_in
            log.info("obtained OpenSky access token", extra={"expires_in_s": expires_in})
            return token
        raise OpenSkyAuthError("token request failed")  # pragma: no cover


class OpenSkyClient:
    """Small, defensive client for the OpenSky REST endpoints this project uses.

    Pass ``credentials=None`` for anonymous access (400 credits/day, latest data only).
    """

    def __init__(
        self,
        credentials: Credentials | None,
        *,
        base_url: str = API_BASE_URL,
        token_url: str = TOKEN_URL,
        http_client: httpx.Client | None = None,
        timeout_s: float = 30.0,
        max_attempts: int = 3,
        backoff_base_s: float = 2.0,
        max_retry_after_s: float = 60.0,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        """Create a client.

        Args:
            credentials: OAuth2 client credentials, or None for anonymous access.
            base_url: API base URL.
            token_url: OAuth2 token endpoint.
            http_client: Optional preconfigured httpx client (used by tests).
            timeout_s: Per-request timeout.
            max_attempts: Attempts per request for retryable failures.
            backoff_base_s: Base delay for exponential backoff.
            max_retry_after_s: Longest 429 wait we are willing to sleep through in-process.
            sleep: Sleep function (injected by tests).
        """
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(
            timeout=timeout_s, headers={"User-Agent": USER_AGENT}
        )
        self._base_url = base_url.rstrip("/")
        self._max_attempts = max_attempts
        self._backoff_base_s = backoff_base_s
        self._max_retry_after_s = max_retry_after_s
        self._sleep = sleep or time.sleep
        self._tokens = (
            TokenManager(
                credentials,
                self._http,
                token_url=token_url,
                backoff_base_s=backoff_base_s,
                sleep=sleep,
            )
            if credentials
            else None
        )
        self.credits_remaining: int | None = None

    def __enter__(self) -> OpenSkyClient:
        """Enter a context that closes the HTTP client on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the HTTP client."""
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client if this instance created it."""
        if self._owns_http:
            self._http.close()

    @property
    def authenticated(self) -> bool:
        """Whether requests are sent with an OAuth2 bearer token."""
        return self._tokens is not None

    def get_states(
        self, bbox: BoundingBox, *, extended: bool = True, at_time: int | None = None
    ) -> StatesResponse:
        """Fetch current state vectors inside a bounding box from /states/all.

        Args:
            bbox: Area to query; its size determines the credit cost.
            extended: Request the extra `category` field (index 17).
            at_time: Optional Unix time (authenticated users: up to 1 h in the past).

        Returns:
            The parsed response; ``states`` is an empty list when no aircraft were seen.
        """
        params: dict[str, Any] = bbox.as_params()
        if extended:
            params["extended"] = 1
        if at_time is not None:
            params["time"] = at_time
        response = self._request("/states/all", params)
        if response is None:
            return StatesResponse(time=int(time.time()), credits_remaining=self.credits_remaining)
        body = response.json() or {}
        return StatesResponse(
            time=int(body.get("time") or time.time()),
            states=body.get("states") or [],
            credits_remaining=self.credits_remaining,
        )

    def get_flights(
        self, kind: FlightKind, airport: str, begin: int, end: int
    ) -> list[dict[str, Any]]:
        """Fetch arrivals or departures for an airport in a time window.

        Data is batch-processed nightly, so only the previous day or earlier is available.

        Args:
            kind: "arrival" or "departure".
            airport: ICAO airport code, e.g. "LHBP".
            begin: Window start, Unix seconds.
            end: Window end, Unix seconds (window must not exceed two days).

        Returns:
            A list of flight objects; empty when OpenSky has none (HTTP 404).
        """
        if end <= begin:
            raise ValueError("end must be after begin")
        response = self._request(
            f"/flights/{kind}", {"airport": airport, "begin": begin, "end": end}
        )
        if response is None:
            return []
        body = response.json()
        return body if isinstance(body, list) else []

    def _auth_headers(self) -> dict[str, str]:
        if self._tokens is None:
            return {}
        return {"Authorization": f"Bearer {self._tokens.get_token()}"}

    def _record_credits(self, response: httpx.Response) -> None:
        remaining = _parse_float_header(response, RATE_LIMIT_REMAINING)
        if remaining is not None:
            self.credits_remaining = int(remaining)
            log.info("OpenSky credits remaining", extra={"credits_remaining": int(remaining)})

    def _request(self, path: str, params: dict[str, Any]) -> httpx.Response | None:
        """GET an API path with retries. Returns None on HTTP 404 (no data)."""
        url = f"{self._base_url}{path}"
        refreshed_token = False
        attempt = 0
        while True:
            attempt += 1
            try:
                response = self._http.get(url, params=params, headers=self._auth_headers())
            except httpx.TransportError as exc:
                log.warning(
                    "request failed",
                    extra={"path": path, "attempt": attempt, "error": repr(exc)},
                )
                if attempt >= self._max_attempts:
                    raise OpenSkyUnavailable(f"{path}: {exc!r}") from exc
                self._sleep(_backoff_delay(attempt, self._backoff_base_s))
                continue

            self._record_credits(response)
            status = response.status_code

            if status == 200:
                return response
            if status == 404:
                log.info("no data (HTTP 404)", extra={"path": path, "params": params})
                return None
            if status == 401 and self._tokens is not None and not refreshed_token:
                log.warning("access token rejected, refreshing", extra={"path": path})
                self._tokens.invalidate()
                refreshed_token = True
                attempt -= 1  # a token refresh does not count as a retry
                continue
            if status in (401, 403):
                raise OpenSkyAuthError(f"{path}: HTTP {status}")
            if status == 429:
                retry_after = _parse_float_header(response, RATE_LIMIT_RETRY_AFTER)
                log.warning(
                    "rate limited",
                    extra={"path": path, "retry_after_s": retry_after, "attempt": attempt},
                )
                if (
                    retry_after is not None
                    and retry_after <= self._max_retry_after_s
                    and attempt < self._max_attempts
                ):
                    self._sleep(retry_after)
                    continue
                raise OpenSkyRateLimited(retry_after)
            if status >= 500:
                log.warning(
                    "server error", extra={"path": path, "status": status, "attempt": attempt}
                )
                if attempt >= self._max_attempts:
                    raise OpenSkyUnavailable(f"{path}: HTTP {status} after {attempt} attempts")
                self._sleep(_backoff_delay(attempt, self._backoff_base_s))
                continue
            raise OpenSkyError(f"{path}: unexpected HTTP {status}: {response.text[:200]}")
