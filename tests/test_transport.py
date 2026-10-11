import httpx
import pytest

import dvdcompare.scraper as scraper
from dvdcompare.models import FilmComparison


@pytest.fixture(autouse=True)
def reset_transport_state(monkeypatch):
    monkeypatch.setattr(scraper, "_effective_base_url", scraper.BASE_URL)
    monkeypatch.delenv("DVDCOMPARE_ALLOW_HTTP_FALLBACK", raising=False)


@pytest.mark.asyncio
async def test_request_keeps_https_when_it_succeeds():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, request=request, text="ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        response = await scraper._request_with_fallback(
            client,
            "GET",
            f"{scraper.BASE_URL}/comparisons/",
        )

    assert response.status_code == 200
    assert [request.url.scheme for request in requests] == ["https"]
    assert scraper.get_base_url() == "https://www.dvdcompare.net"


@pytest.mark.asyncio
async def test_request_falls_back_to_http_after_https_transport_error():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.scheme == "https":
            raise httpx.ConnectError("TLS endpoint unavailable", request=request)
        return httpx.Response(200, request=request, text="ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        response = await scraper._request_with_fallback(
            client,
            "POST",
            f"{scraper.BASE_URL}/comparisons/search.php",
            data={"param": "Oppenheimer", "searchtype": "text"},
            headers={"Referer": f"{scraper.BASE_URL}/"},
        )

    assert response.status_code == 200
    assert [request.url.scheme for request in requests] == ["https", "http"]
    assert [request.method for request in requests] == ["POST", "POST"]
    assert requests[0].content == requests[1].content
    assert requests[1].headers["Referer"] == f"{scraper.BASE_URL}/"
    assert scraper.get_base_url() == "http://www.dvdcompare.net"


@pytest.mark.asyncio
async def test_request_falls_back_to_http_after_https_5xx():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        status = 503 if request.url.scheme == "https" else 200
        return httpx.Response(status, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        response = await scraper._request_with_fallback(
            client,
            "GET",
            f"{scraper.BASE_URL}/comparisons/",
        )

    assert response.status_code == 200
    assert [request.url.scheme for request in requests] == ["https", "http"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429])
async def test_request_does_not_downgrade_https_4xx(status):
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        response = await scraper._request_with_fallback(
            client,
            "GET",
            f"{scraper.BASE_URL}/comparisons/",
        )

    assert response.status_code == status
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_request_does_not_downgrade_unrelated_host():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ConnectError("unavailable", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(httpx.ConnectError):
            await scraper._request_with_fallback(
                client,
                "GET",
                "https://example.com/comparisons/",
            )

    assert len(requests) == 1


@pytest.mark.asyncio
async def test_request_does_not_retry_explicit_http_url():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(503, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        response = await scraper._request_with_fallback(
            client,
            "GET",
            "http://www.dvdcompare.net/comparisons/",
        )

    assert response.status_code == 503
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_request_respects_http_fallback_opt_out(monkeypatch):
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ConnectError("unavailable", request=request)

    monkeypatch.setenv("DVDCOMPARE_ALLOW_HTTP_FALLBACK", "0")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(httpx.ConnectError):
            await scraper._request_with_fallback(
                client,
                "GET",
                f"{scraper.BASE_URL}/comparisons/",
            )

    assert len(requests) == 1


@pytest.mark.asyncio
async def test_request_raises_when_https_and_http_both_fail():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        message = f"{request.url.scheme.upper()} endpoint unavailable"
        raise httpx.ConnectError(message, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(httpx.ConnectError, match="HTTP endpoint unavailable"):
            await scraper._request_with_fallback(
                client,
                "GET",
                f"{scraper.BASE_URL}/comparisons/",
            )

    assert [request.url.scheme for request in requests] == ["https", "http"]
    assert scraper.get_base_url() == "https://www.dvdcompare.net"


@pytest.mark.asyncio
async def test_successful_fallback_is_reused_for_later_requests():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            raise httpx.ConnectError("TLS endpoint unavailable", request=request)
        return httpx.Response(200, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await scraper._request_with_fallback(
            client,
            "GET",
            f"{scraper.BASE_URL}/comparisons/",
        )
        await scraper._request_with_fallback(
            client,
            "GET",
            f"{scraper.BASE_URL}/comparisons/film.php?fid=66397",
        )

    assert [request.url.scheme for request in requests] == ["https", "http", "http"]


@pytest.mark.asyncio
async def test_search_fallback_returns_http_result_urls():
    requests: list[httpx.Request] = []
    html = '<a href="film.php?fid=100">Film A (2020)</a>'

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.scheme == "https":
            raise httpx.ConnectError("TLS endpoint unavailable", request=request)
        return httpx.Response(200, request=request, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await scraper.search("Film A", client=client)

    assert [request.url.scheme for request in requests] == ["https", "http"]
    assert results[0].url == "http://www.dvdcompare.net/comparisons/film.php?fid=100"


@pytest.mark.asyncio
async def test_get_film_by_url_uses_transport_fallback(monkeypatch):
    requests: list[httpx.Request] = []
    expected = FilmComparison(title="Film A", film_id=100)

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.scheme == "https":
            raise httpx.ConnectError("TLS endpoint unavailable", request=request)
        return httpx.Response(200, request=request, content=b"film")

    monkeypatch.setattr(scraper, "parse_film_page", lambda _content: expected)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        film = await scraper.get_film_by_url(
            f"{scraper.BASE_URL}/comparisons/film.php?fid=100",
            client=client,
        )

    assert film is expected
    assert [request.url.scheme for request in requests] == ["https", "http"]


@pytest.mark.asyncio
async def test_probe_returns_effective_http_origin_after_fallback():
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.scheme == "https":
            raise httpx.ConnectError("TLS endpoint unavailable", request=request)
        return httpx.Response(200, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        origin = await scraper.probe(client=client)

    assert origin == "http://www.dvdcompare.net"
    assert scraper.film_url(66397) == (
        "http://www.dvdcompare.net/comparisons/film.php?fid=66397"
    )


def test_configured_base_url_uses_environment_override(monkeypatch):
    monkeypatch.setenv("DVDCOMPARE_BASE_URL", "http://dvdcompare.net/")

    assert scraper._configured_base_url() == "http://dvdcompare.net"


def test_browser_headers_leave_content_encoding_to_httpx():
    assert "Accept-Encoding" not in scraper._build_headers()
