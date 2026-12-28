import httpx
import pytest
import respx

from funding_radar.http.client import FetchError, PoliteClient, RobotsDisallowed


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    import time

    monkeypatch.setattr(time, "sleep", lambda s: None)  # sin esperas reales (backoff) en tests


@respx.mock
def test_retries_on_5xx_then_succeeds(settings):
    route = respx.get("https://a.example/x").mock(side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": 1})])
    c = PoliteClient(settings)
    assert c.fetch("https://a.example/x").json() == {"ok": 1}
    assert route.call_count == 2


@respx.mock
def test_gives_up_after_max_retries(settings):
    respx.get("https://a.example/y").mock(return_value=httpx.Response(429))
    with pytest.raises(FetchError):
        PoliteClient(settings).fetch("https://a.example/y")


@respx.mock
def test_4xx_not_retried(settings):
    route = respx.get("https://a.example/z").mock(return_value=httpx.Response(404))
    with pytest.raises(FetchError) as e:
        PoliteClient(settings).fetch("https://a.example/z")
    assert e.value.status == 404 and route.call_count == 1


@respx.mock
def test_cache_and_conditional_requests(settings):
    route = respx.get("https://a.example/c").mock(side_effect=[
        httpx.Response(200, text="v1", headers={"etag": '"abc"'}), httpx.Response(304)])
    c = PoliteClient(settings)
    assert c.fetch("https://a.example/c").text == "v1"
    assert c.fetch("https://a.example/c").from_cache  # TTL vigente: sin petición
    assert route.call_count == 1
    r = c.fetch("https://a.example/c", ttl_s=0)  # TTL vencido: petición condicional
    assert r.text == "v1" and route.calls[1].request.headers["If-None-Match"] == '"abc"'


@respx.mock
def test_robots_txt_respected(settings):
    s = settings.model_copy(update={"respect_robots_txt": True})
    respx.get("https://b.example/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private"))
    respx.get("https://b.example/public").mock(return_value=httpx.Response(200, text="ok"))
    c = PoliteClient(s)
    assert c.fetch("https://b.example/public").text == "ok"
    with pytest.raises(RobotsDisallowed):
        c.fetch("https://b.example/private/x")


@respx.mock
def test_oversized_download_is_cut(settings):
    """Memoria acotada: una descarga mayor que FR_HTTP_MAX_BYTES se corta (por cabecera o al leer)."""
    s = settings.model_copy(update={"http_max_bytes": 1000})
    respx.get("https://a.example/big").mock(return_value=httpx.Response(200, content=b"x" * 5000))
    respx.get("https://a.example/ok").mock(return_value=httpx.Response(200, content=b"y" * 500))
    c = PoliteClient(s)
    with pytest.raises(FetchError, match="demasiado grande"):
        c.fetch("https://a.example/big")
    assert c.fetch("https://a.example/ok").content == b"y" * 500
    assert len(respx.calls) == 2  # el exceso de tamaño no se reintenta
