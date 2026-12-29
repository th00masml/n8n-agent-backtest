import httpx
import pytest
import respx

from n8n_agent_backtest.n8n_api import ApiError, N8nClient

URL = "https://n8n.test/api/v1/executions"


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def client(sleeps):
    with N8nClient("https://n8n.test/", "secret-key", sleep=sleeps.append) as c:
        yield c


def page(ids, cursor=None):
    return httpx.Response(200, json={"data": [{"id": i} for i in ids], "nextCursor": cursor})


@respx.mock
def test_pagination_follows_the_cursor_and_keeps_the_filters(client):
    route = respx.get(URL).mock(side_effect=[page(["3", "2"], "abc"), page(["1"])])
    found = list(client.executions({"workflowId": "w1"}, page_size=2))
    assert [e["id"] for e in found] == ["3", "2", "1"]
    first, second = (call.request for call in route.calls)
    assert dict(first.url.params) == {"workflowId": "w1", "limit": "2"}
    assert dict(second.url.params) == {"workflowId": "w1", "limit": "2", "cursor": "abc"}
    assert first.headers["X-N8N-API-KEY"] == "secret-key"


@respx.mock
def test_429_waits_for_retry_after(client, sleeps):
    limited = httpx.Response(429, headers={"Retry-After": "7"})
    respx.get(URL).mock(side_effect=[limited, page(["1"])])
    assert [e["id"] for e in client.executions({}, page_size=20)] == ["1"]
    assert sleeps == [7]


@respx.mock
def test_429_without_header_doubles_the_wait_and_stops_after_five_tries(client, sleeps):
    route = respx.get(URL).mock(return_value=httpx.Response(429))
    with pytest.raises(ApiError, match="429"):
        list(client.executions({}, page_size=20))
    assert route.call_count == 5
    assert len(sleeps) == 4
    for wait, base in zip(sleeps, [1, 2, 4, 8], strict=True):
        assert base <= wait < base + 1


@respx.mock
def test_errors_name_the_status_but_not_the_key(client):
    respx.get(URL).mock(return_value=httpx.Response(403, json={"message": "Forbidden"}))
    with pytest.raises(ApiError) as error:
        list(client.executions({}, page_size=20))
    assert "403" in str(error.value) and "Forbidden" in str(error.value)
    assert "secret-key" not in str(error.value)


@respx.mock
def test_unreachable_host_is_an_api_error(client):
    respx.get(URL).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ApiError, match="refused"):
        list(client.executions({}, page_size=20))


@respx.mock
def test_answer_that_is_not_json_is_an_api_error(client):
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>login</html>"))
    with pytest.raises(ApiError, match="JSON"):
        list(client.executions({}, page_size=20))
