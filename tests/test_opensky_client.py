import httpx
import pytest
import respx

from ingest.config import API_BASE_URL, HUNGARY_BBOX, TOKEN_URL, Credentials
from ingest.opensky_client import (
    OpenSkyAuthError,
    OpenSkyClient,
    OpenSkyError,
    OpenSkyRateLimited,
    OpenSkyUnavailable,
    TokenManager,
)

STATES_URL = f"{API_BASE_URL}/states/all"
ARRIVALS_URL = f"{API_BASE_URL}/flights/arrival"
CREDS = Credentials(client_id="id", client_secret="secret")
TOKEN_OK = httpx.Response(200, json={"access_token": "tok-1", "expires_in": 1800})


class SleepRecorder:
    def __init__(self):
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeps():
    return SleepRecorder()


@pytest.fixture
def client(sleeps):
    with OpenSkyClient(CREDS, sleep=sleeps, backoff_base_s=0.01) as c:
        yield c


@respx.mock
def test_get_states_sends_bearer_token_and_bbox(client, load_fixture):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    route = respx.get(STATES_URL).mock(
        return_value=httpx.Response(
            200, json=load_fixture("states_normal.json"), headers={"X-Rate-Limit-Remaining": "3999"}
        )
    )

    result = client.get_states(HUNGARY_BBOX)

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer tok-1"
    assert request.url.params["lamin"] == "45.7"
    assert request.url.params["lomax"] == "22.9"
    assert request.url.params["extended"] == "1"
    assert result.time == 1796765857
    assert len(result.states) == 4
    assert result.credits_remaining == 3999


@respx.mock
def test_null_states_become_empty_list(client, load_fixture):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        return_value=httpx.Response(200, json=load_fixture("states_null.json"))
    )

    result = client.get_states(HUNGARY_BBOX)

    assert result.states == []
    assert result.time == 1796765857


@respx.mock
def test_token_is_cached_between_requests(client, load_fixture):
    token_route = respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        return_value=httpx.Response(200, json=load_fixture("states_null.json"))
    )

    client.get_states(HUNGARY_BBOX)
    client.get_states(HUNGARY_BBOX)

    assert token_route.call_count == 1


@respx.mock
def test_429_with_short_retry_after_waits_then_succeeds(client, sleeps, load_fixture):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"X-Rate-Limit-Retry-After-Seconds": "5"}),
            httpx.Response(200, json=load_fixture("states_normal.json")),
        ]
    )

    result = client.get_states(HUNGARY_BBOX)

    assert len(result.states) == 4
    assert sleeps.calls == [5.0]


@respx.mock
def test_429_with_long_retry_after_raises_without_sleeping(client, sleeps):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        return_value=httpx.Response(429, headers={"X-Rate-Limit-Retry-After-Seconds": "36000"})
    )

    with pytest.raises(OpenSkyRateLimited) as excinfo:
        client.get_states(HUNGARY_BBOX)

    assert excinfo.value.retry_after == 36000
    assert sleeps.calls == []


@respx.mock
def test_5xx_retries_with_backoff_then_succeeds(client, sleeps, load_fixture):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(502),
            httpx.Response(200, json=load_fixture("states_normal.json")),
        ]
    )

    result = client.get_states(HUNGARY_BBOX)

    assert len(result.states) == 4
    assert len(sleeps.calls) == 2


@respx.mock
def test_persistent_timeouts_raise_unavailable(client, sleeps):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    route = respx.get(STATES_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))

    with pytest.raises(OpenSkyUnavailable):
        client.get_states(HUNGARY_BBOX)

    assert route.call_count == 3
    assert len(sleeps.calls) == 2


@respx.mock
def test_401_refreshes_token_once(client, load_fixture):
    token_route = respx.post(TOKEN_URL).mock(
        side_effect=[TOKEN_OK, httpx.Response(200, json={"access_token": "tok-2"})]
    )
    states_route = respx.get(STATES_URL).mock(
        side_effect=[
            httpx.Response(401),
            httpx.Response(200, json=load_fixture("states_null.json")),
        ]
    )

    client.get_states(HUNGARY_BBOX)

    assert token_route.call_count == 2
    assert states_route.calls.last.request.headers["Authorization"] == "Bearer tok-2"


@respx.mock
def test_repeated_401_raises_auth_error(client):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(return_value=httpx.Response(401))

    with pytest.raises(OpenSkyAuthError):
        client.get_states(HUNGARY_BBOX)


@respx.mock
def test_bad_credentials_raise_auth_error(client):
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(401, json={"error": "invalid_client"}))

    with pytest.raises(OpenSkyAuthError):
        client.get_states(HUNGARY_BBOX)


@respx.mock
def test_auth_error_is_an_opensky_error(client):
    """Scheduled jobs catch OpenSkyError, so every failure type must derive from it."""
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("dns failure"))

    with pytest.raises(OpenSkyError):
        client.get_states(HUNGARY_BBOX)


@respx.mock
def test_flights_404_means_no_flights(client):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(ARRIVALS_URL).mock(return_value=httpx.Response(404, content=b""))

    assert client.get_flights("arrival", "LHDC", 0, 86399) == []


@respx.mock
def test_flights_returns_objects(client, load_fixture):
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    route = respx.get(ARRIVALS_URL).mock(
        return_value=httpx.Response(200, json=load_fixture("flights_arrival.json"))
    )

    flights = client.get_flights("arrival", "LHBP", 100, 200)

    assert flights[0]["estArrivalAirport"] == "LHBP"
    assert route.calls.last.request.url.params["airport"] == "LHBP"


def test_flights_rejects_empty_window(client):
    with pytest.raises(ValueError):
        client.get_flights("arrival", "LHBP", 200, 100)


@respx.mock
def test_anonymous_client_sends_no_auth_header(load_fixture):
    route = respx.get(STATES_URL).mock(
        return_value=httpx.Response(200, json=load_fixture("states_null.json"))
    )
    with OpenSkyClient(None) as anon:
        anon.get_states(HUNGARY_BBOX)

    assert "Authorization" not in route.calls.last.request.headers


def test_token_manager_refreshes_before_expiry():
    now = [1000.0]
    responses = iter(
        [
            httpx.Response(200, json={"access_token": "a", "expires_in": 100}),
            httpx.Response(200, json={"access_token": "b", "expires_in": 100}),
        ]
    )
    transport = httpx.MockTransport(lambda request: next(responses))
    with httpx.Client(transport=transport) as http:
        tm = TokenManager(CREDS, http, clock=lambda: now[0], refresh_margin_s=30)
        assert tm.get_token() == "a"
        now[0] += 60  # still > 30 s left
        assert tm.get_token() == "a"
        now[0] += 15  # inside the 30 s refresh margin
        assert tm.get_token() == "b"
