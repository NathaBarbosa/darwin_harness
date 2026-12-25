"""Testes das tools de web somente leitura (web_fetch/web_search), urllib mockado."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import urllib.error
from email.message import EmailMessage

import pytest

from darwin import webfetch
from darwin.webfetch import web_fetch, web_search


class FakeResponse:
    """Resposta HTTP falsa com headers reais (EmailMessage)."""

    status = 200  # status HTTP padrão (testes de bloqueio sobrescrevem)

    def __init__(self, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        self._body = body
        self.headers = EmailMessage()
        self.headers["Content-Type"] = content_type

    def read(self, n: int = -1) -> bytes:
        return self._body if n in (-1, None) else self._body[:n]

    def __enter__(self):  # noqa: ANN204
        return self

    def __exit__(self, *args) -> bool:  # noqa: ANN002
        return False


class FakeOpener:
    """Opener falso: grava as URLs abertas e devolve resposta/erro pré-definidos."""

    def __init__(self, response: FakeResponse | None = None, exc: Exception | None = None) -> None:
        self._response = response
        self._exc = exc
        self.opened: list[str] = []

    def open(self, request, timeout=None):  # noqa: ANN001, ANN202
        self.opened.append(request.full_url)
        if self._exc is not None:
            raise self._exc
        return self._response


@pytest.fixture()
def opener(monkeypatch: pytest.MonkeyPatch):
    def _install(response: FakeResponse | None = None, exc: Exception | None = None) -> FakeOpener:
        fake = FakeOpener(response=response, exc=exc)
        monkeypatch.setattr(webfetch, "build_opener", lambda *a, **k: fake)
        return fake

    return _install


SAMPLE_HTML = (
    b"<html><head><style>body{color:red}</style><script>var x=1;</script></head>"
    b"<body><h1>Titulo</h1><p>Primeiro paragrafo com texto.</p><p>Segundo paragrafo.</p></body></html>"
)

DDG_HTML = (
    b"<html><body>"
    b'<div class="result"><a rel="nofollow" class="result__a" '
    b'href="https://langgraph.example/docs">LangGraph docs</a>'
    b'<a class="result__snippet" href="https://langgraph.example/docs">Framework para agentes.</a></div>'
    b'<div class="result"><a class="result__a" '
    b'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Flanggraph.example%2Fabout&amp;rut=1">LangGraph about</a>'
    b'<a class="result__snippet" href="#">Segundo resultado.</a></div>'
    b"</body></html>"
)


# --------------------------------------------------------------------------
# web_fetch
# --------------------------------------------------------------------------


def test_web_fetch_extracts_text(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(SAMPLE_HTML))

    result = web_fetch.invoke({"url": "https://example.com/pagina"})

    assert "[fetch: ok]" in result
    assert "Primeiro paragrafo" in result
    assert "Segundo paragrafo" in result
    assert "var x" not in result  # <script> descartado
    assert "color:red" not in result  # <style> descartado


def test_web_fetch_truncates(opener, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("WEB_FETCH_MAX_CHARS", "50")
    long_body = b"<html><body><p>" + b"a" * 5000 + b"</p></body></html>"
    opener(response=FakeResponse(long_body))

    result = web_fetch.invoke({"url": "https://example.com/grande"})

    assert "truncado" in result
    assert len(result) < 2000


def test_web_fetch_blocks_local_addresses() -> None:
    blocked = [
        "http://127.0.0.1/x",
        "http://localhost/x",
        "http://192.168.0.10/",
        "http://169.254.169.254/latest/meta-data/",
        "ftp://example.com/x",
    ]
    for url in blocked:
        result = web_fetch.invoke({"url": url})
        assert "bloqueada" in result.lower(), url


def test_web_fetch_rejects_non_textual(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(b"\x89PNG fake", content_type="image/png"))

    result = web_fetch.invoke({"url": "https://example.com/imagem.png"})

    assert "não textual" in result


def test_web_fetch_http_error(opener) -> None:  # noqa: ANN001
    opener(exc=urllib.error.HTTPError("https://example.com", 404, "Not Found", None, None))  # type: ignore[arg-type]

    result = web_fetch.invoke({"url": "https://example.com/404"})

    assert "404" in result


def test_web_fetch_network_error(opener) -> None:  # noqa: ANN001
    opener(exc=urllib.error.URLError("sem rede"))

    result = web_fetch.invoke({"url": "https://example.com"})

    assert "falha de rede" in result


def test_safe_redirect_handler_blocks_private_target() -> None:
    handler = webfetch._SafeRedirectHandler()

    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(
            req=None, fp=None, code=302, msg="", headers=None, newurl="http://127.0.0.1/admin"  # type: ignore[arg-type]
        )


# --------------------------------------------------------------------------
# web_search
# --------------------------------------------------------------------------


def test_web_search_returns_results(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(DDG_HTML))

    result = web_search.invoke({"query": "langgraph", "max_results": 5})

    assert "[search: ok]" in result
    assert "LangGraph docs" in result
    assert "https://langgraph.example/docs" in result
    assert "Framework para agentes." in result


def test_web_search_respects_max_results(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(DDG_HTML))

    result = web_search.invoke({"query": "langgraph", "max_results": 1})

    assert "1 resultado(s)" in result
    assert "LangGraph about" not in result


def test_web_search_decodes_ddg_redirect_urls(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(DDG_HTML))

    result = web_search.invoke({"query": "langgraph"})

    assert "https://langgraph.example/about" in result


def test_web_search_network_error(opener) -> None:  # noqa: ANN001
    opener(exc=urllib.error.URLError("sem rede"))

    result = web_search.invoke({"query": "x"})

    assert "falha de rede" in result


def test_web_search_no_results(opener) -> None:  # noqa: ANN001
    opener(response=FakeResponse(b"<html><body><p>nada aqui</p></body></html>"))

    result = web_search.invoke({"query": "xyzabc"})

    assert "nenhum resultado" in result


def test_web_search_blocked_challenge_explicit(opener) -> None:  # noqa: ANN001
    # cenário real observado: HTTP 202 + página de desafio (sem resultados)
    challenge = b"<html><body><form id='challenge-form'>captcha required</form></body></html>"
    response = FakeResponse(challenge)
    response.status = 202
    opener(response=response)

    result = web_search.invoke({"query": "psicologia saude mental"})

    assert "bloqueada" in result
    assert "nenhum resultado" not in result  # bloqueio explícito, nunca silêncio
    assert "web_fetch" in result  # orienta fontes alternativas


def test_web_search_blocked_captcha_markers(opener) -> None:  # noqa: ANN001
    # HTTP 200 mas com marcadores de CAPTCHA/challenge e sem resultados
    opener(response=FakeResponse(b"<html><body>captcha challenge page</body></html>"))

    result = web_search.invoke({"query": "x"})

    assert "bloqueada" in result


def test_web_search_results_not_blocked_by_markers(opener) -> None:  # noqa: ANN001
    # página de resultados REAIS contendo "challenge" não é bloqueio
    # (falso positivo evitado: marcadores só valem sem resultados)
    html = (
        b'<div class="result">'
        b'<a class="result__a" href="https://example.com/c">Crossfit Challenge 2026</a>'
        b'<a class="result__snippet" href="#">Competicao de crossfit</a>'
        b"</div>"
    )
    opener(response=FakeResponse(html))

    result = web_search.invoke({"query": "crossfit challenge"})

    assert "[search: ok]" in result
    assert "Crossfit Challenge 2026" in result
    assert "bloqueada" not in result