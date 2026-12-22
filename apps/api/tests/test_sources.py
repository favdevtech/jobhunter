"""Adapter, fetcher and URL safety tests. No network: httpx.MockTransport only."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from leo.netsafety import UnsafeURLError, check_public_destination, is_public_ip
from leo.sources.ashby import AshbyAdapter
from leo.sources.base import AdapterResult, FetchError, SourceRef
from leo.sources.greenhouse import GreenhouseAdapter
from leo.sources.http import SafeFetcher, parse_retry_after
from leo.sources.lever import PAGE_SIZE, LeverAdapter
from leo.sources.text import html_to_text
from leo.urls import canonical_url
from tests.conftest import FIXTURES

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
PUBLIC_IP = "93.184.216.34"
ADAPTERS = {"greenhouse": GreenhouseAdapter(), "lever": LeverAdapter(), "ashby": AshbyAdapter()}


def public_resolver(host: str) -> list[str]:
    return [PUBLIC_IP]


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / "providers" / name).read_text(encoding="utf-8"))


def fetcher_for(provider: str, handler: Callable[[httpx.Request], httpx.Response]) -> SafeFetcher:
    return SafeFetcher(
        ADAPTERS[provider].allowed_hosts,
        transport=httpx.MockTransport(handler),
        resolver=public_resolver,
    )


def run(provider: str, handler: Callable[[httpx.Request], httpx.Response]) -> AdapterResult:
    source = SourceRef(company="Synthetic Co", provider=provider, board=f"synthetic-{provider}")
    fetcher = fetcher_for(provider, handler)
    try:
        return ADAPTERS[provider].fetch(source, fetcher, NOW)
    finally:
        fetcher.close()


def serve(payload: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(200, json=payload)


# ---------------------------------------------------------------- valid listings


def test_greenhouse_valid_listing() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=fixture("greenhouse_valid.json"))

    result = run("greenhouse", handler)
    assert str(requests[0].url) == (
        "https://boards-api.greenhouse.io/v1/boards/synthetic-greenhouse/jobs?content=true"
    )
    assert result.complete and result.warnings == []
    [p] = result.postings
    assert p.external_job_id == "4001001"
    assert p.title == "Senior Python Engineer"
    assert p.location_text == "Remote - Poland"
    assert p.requisition_id == "REQ-101"
    assert "Applicants must reside in Poland." in p.description
    assert "<p>" not in p.description
    assert p.apply_url == "https://boards.greenhouse.io/synthetic-gh/jobs/4001001"
    assert p.published_at == datetime.fromisoformat("2026-12-15T09:30:00-05:00")
    assert p.discovered_at == NOW


def test_lever_valid_listing() -> None:
    result = run("lever", serve(fixture("lever_valid.json")))
    assert result.complete and result.cursor is None
    [p] = result.postings
    assert p.title == "Senior Full-Stack Engineer"
    assert p.location_text == "Remote, Romania; Remote, Bulgaria"
    assert p.workplace_type == "remote"
    assert p.employment_type == "Full-time"
    assert "Remote throughout the EU except Poland." in p.description
    assert "TypeScript" in p.description
    assert p.apply_url.endswith("/apply")
    assert p.salary == {"min": 6000, "max": 9000, "currency": "EUR", "interval": "per-month-salary"}
    assert p.published_at is None  # createdAt is not a documented publication date


def test_lever_uses_eu_host_when_configured() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, json=[])

    source = SourceRef(company="X", provider="lever", board="b", config={"region": "eu"})
    fetcher = fetcher_for("lever", handler)
    LeverAdapter().fetch(source, fetcher, NOW)
    assert seen == ["api.eu.lever.co"]


def test_ashby_valid_listing_skips_unlisted() -> None:
    result = run("ashby", serve(fixture("ashby_valid.json")))
    assert result.complete
    [p] = result.postings
    assert p.title == "AI Engineer"
    assert p.location_text == "Remote - Europe; Remote - Worldwide"
    assert p.workplace_type == "remote"
    assert p.salary == {"summary": "€80K – €110K"}
    assert p.published_at == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert result.warnings == ["ignored 1 unlisted job(s)"]


# ---------------------------------------------------------------- missing optional fields


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_missing_optional_fields(provider: str) -> None:
    result = run(provider, serve(fixture(f"{provider}_missing_optional.json")))
    assert len(result.postings) == 1
    p = result.postings[0]
    assert p.title
    assert p.location_text is None
    assert p.salary is None
    assert p.published_at is None
    assert p.apply_url == p.source_url


def test_invalid_job_becomes_warning_not_failure() -> None:
    result = run("greenhouse", serve(fixture("greenhouse_missing_optional.json")))
    assert [p.external_job_id for p in result.postings] == ["4001002"]
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith("skipped job '4001003'")


def test_ashby_derives_id_from_job_url() -> None:
    result = run("ashby", serve(fixture("ashby_missing_optional.json")))
    assert result.postings[0].external_job_id == "0b5f0000-0000-4000-8000-0000000000a3"


# ---------------------------------------------------------------- empty boards


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_empty_board(provider: str) -> None:
    result = run(provider, serve(fixture(f"{provider}_empty.json")))
    assert result.postings == []
    assert result.complete is True


# ---------------------------------------------------------------- failed fetches


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_server_error_is_temporary_failure(provider: str) -> None:
    with pytest.raises(FetchError) as info:
        run(provider, lambda r: httpx.Response(503))
    assert info.value.kind == "http" and info.value.status == 503 and info.value.temporary


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_not_found_is_permanent_failure(provider: str) -> None:
    with pytest.raises(FetchError) as info:
        run(provider, lambda r: httpx.Response(404))
    assert info.value.status == 404 and not info.value.temporary


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_timeout(provider: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(FetchError) as info:
        run(provider, handler)
    assert info.value.kind == "timeout" and info.value.temporary


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_throttling_reports_retry_after(provider: str) -> None:
    with pytest.raises(FetchError) as info:
        run(provider, lambda r: httpx.Response(429, headers={"Retry-After": "120"}))
    assert info.value.kind == "throttled" and info.value.retry_after == 120.0


@pytest.mark.parametrize("provider", ["greenhouse", "lever", "ashby"])
def test_invalid_payload(provider: str) -> None:
    with pytest.raises(FetchError) as info:
        run(provider, lambda r: httpx.Response(200, content=b"<html>not json</html>"))
    assert info.value.kind == "invalid"
    with pytest.raises(FetchError):
        run(provider, serve({"unexpected": True} if provider == "lever" else []))


def test_lever_partial_response_is_incomplete_with_cursor() -> None:
    page = fixture("lever_valid.json")[0]

    def handler(request: httpx.Request) -> httpx.Response:
        skip = int(request.url.params["skip"])
        if skip == 0:
            items = [{**page, "id": f"id-{i}"} for i in range(PAGE_SIZE)]
            return httpx.Response(200, json=items)
        return httpx.Response(502)

    result = run("lever", handler)
    assert len(result.postings) == PAGE_SIZE
    assert result.complete is False
    assert result.cursor == str(PAGE_SIZE)
    assert "stopped at offset 100" in result.warnings[0]


def test_greenhouse_short_board_is_incomplete() -> None:
    payload = fixture("greenhouse_valid.json")
    payload["meta"]["total"] = 5
    result = run("greenhouse", serve(payload))
    assert result.complete is False


# ---------------------------------------------------------------- fetcher safety


def test_fetcher_blocks_unconfigured_host() -> None:
    fetcher = fetcher_for("greenhouse", serve({}))
    with pytest.raises(FetchError) as info:
        fetcher.get_json("https://evil.example/jobs")
    assert info.value.kind == "blocked"


def test_fetcher_blocks_redirect_to_other_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})

    fetcher = fetcher_for("greenhouse", handler)
    with pytest.raises(FetchError) as info:
        fetcher.get_json("https://boards-api.greenhouse.io/v1/boards/x/jobs")
    assert info.value.kind == "blocked"


def test_fetcher_blocks_allowed_host_resolving_to_private_ip() -> None:
    fetcher = SafeFetcher(
        frozenset({"boards-api.greenhouse.io"}),
        transport=httpx.MockTransport(serve({})),
        resolver=lambda host: ["10.0.0.5"],
    )
    with pytest.raises(FetchError) as info:
        fetcher.get_json("https://boards-api.greenhouse.io/v1/boards/x/jobs")
    assert info.value.kind == "blocked"


def test_fetcher_follows_same_host_redirect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "/new"})
        return httpx.Response(200, json={"ok": True})

    fetcher = fetcher_for("greenhouse", handler)
    assert fetcher.get_json("https://boards-api.greenhouse.io/old") == {"ok": True}


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "0.0.0.0",
        "::ffff:127.0.0.1",
        "100.64.0.1",
    ],
)
def test_non_public_addresses(address: str) -> None:
    assert not is_public_ip(address)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "http://localhost/x",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://169.254.169.254/latest",
        "http://metadata.google.internal/",
        "https://user:pw@example.com/",
        "http://10.0.0.1/",
    ],
)
def test_unsafe_destinations_rejected(url: str) -> None:
    with pytest.raises(UnsafeURLError):
        check_public_destination(url, public_resolver)


def test_public_destination_accepted() -> None:
    assert check_public_destination("https://jobs.example.com/1", public_resolver) == (
        "jobs.example.com"
    )


def test_hostname_resolving_privately_rejected() -> None:
    with pytest.raises(UnsafeURLError):
        check_public_destination("https://jobs.example.com/1", lambda h: [PUBLIC_IP, "10.0.0.1"])


# ---------------------------------------------------------------- helpers


def test_html_to_text_keeps_blocks_and_drops_scripts() -> None:
    text = html_to_text("<p>One&nbsp;two</p><script>alert(1)</script><ul><li>A</li><li>B</li></ul>")
    assert text == "One two\n\nA\n\nB"


def test_parse_retry_after_http_date() -> None:
    now = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    assert parse_retry_after("Tue, 22 Dec 2026 09:01:00 GMT", now) == 60.0
    assert parse_retry_after("soon") is None


def test_canonical_url_strips_tracking_but_keeps_role_params() -> None:
    url = "HTTPS://Jobs.Example.com/careers/?gh_jid=123&utm_source=x&ref=abc&lever-source=li#top"
    assert canonical_url(url) == "https://jobs.example.com/careers?gh_jid=123"


def test_dns_failure_is_a_temporary_network_error() -> None:
    from leo.netsafety import ResolutionError

    def no_dns(host: str) -> list[str]:
        raise ResolutionError("cannot resolve")

    fetcher = SafeFetcher(
        frozenset({"boards-api.greenhouse.io"}),
        transport=httpx.MockTransport(serve({})),
        resolver=no_dns,
    )
    with pytest.raises(FetchError) as info:
        fetcher.get_json("https://boards-api.greenhouse.io/v1/boards/x/jobs")
    assert info.value.kind == "network" and info.value.temporary
