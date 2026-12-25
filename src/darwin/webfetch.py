"""Tools de web somente leitura: busca (DuckDuckGo HTML) e leitura de página.

:func:`web_search` consulta o endpoint HTML do DuckDuckGo (sem API key) e
devolve títulos, URLs e trechos; :func:`web_fetch` faz HTTP GET de uma página
e extrai texto legível do HTML (descartando ``script``/``style``).

Proteções (mudança ``approved-terminal-web-fetch``, design D3/D4):

- apenas esquemas ``http``/``https``;
- SSRF: hosts que resolvam para endereços loopback, privados, link-local,
  multicast ou reservados são bloqueados — e cada salto de redirect é
  revalidado antes de seguir;
- download limitado a ``MAX_DOWNLOAD_BYTES`` e texto truncado em
  ``WEB_FETCH_MAX_CHARS`` (setting);
- User-Agent identificável e timeout de rede por requisição.

Sem novas dependências: apenas a stdlib (``urllib``, ``html.parser``,
``ipaddress``, ``socket``).

Os helpers :func:`search_results`, :func:`format_search_results` e
:func:`fetch_page` expõem a mesma funcionalidade em forma estruturada
(sem os prefixos de status das tools), para consumo interno — o subgrafo
de deep research os usa para registrar achados.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import urllib.error
import urllib.parse
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener

from langchain_core.tools import tool

from .config import get_settings

USER_AGENT = "darwin-copilote/0.1"
REQUEST_TIMEOUT = 10  # segundos por salto de rede
MAX_DOWNLOAD_BYTES = 2_000_000  # teto de download por página
SEARCH_URL = "https://html.duckduckgo.com/html/?q={query}"
_TEXTUAL_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/xml",
    "text/xml",
}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "template"}
_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "table",
    "section", "article", "header", "footer", "main", "aside",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote",
}


class BlockedURL(ValueError):
    """URL não permitida (esquema ou endereço não público — proteção SSRF)."""


def _assert_public_url(url: str) -> None:
    """Valida o esquema e garante que o host resolve para endereço público."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise BlockedURL(f"scheme '{parsed.scheme}' não suportado (apenas http/https)")
    host = parsed.hostname
    if not host:
        raise BlockedURL("URL sem host válido")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise BlockedURL(f"não foi possível resolver '{host}': {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise BlockedURL(f"'{host}' resolve para endereço interno bloqueado: {ip}")


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Revalida o destino de cada redirect antes de seguir (proteção SSRF)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN202
        try:
            _assert_public_url(newurl)
        except BlockedURL as exc:
            raise urllib.error.URLError(f"redirect bloqueado: {exc}") from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_open(url: str):
    """Abre a URL com opener que valida redirects; uso interno das tools."""
    opener = build_opener(_SafeRedirectHandler())
    request = Request(url, headers={"User-Agent": USER_AGENT})
    return opener.open(request, timeout=REQUEST_TIMEOUT)


class _TextExtractor(HTMLParser):
    """HTML -> texto simples: descarta script/style e preserva quebras."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001, ANN202
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag):  # noqa: ANN001, ANN202
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data):  # noqa: ANN001, ANN202
        if not self._skip:
            self._chunks.append(data)

    def text(self) -> str:
        raw = "".join(self._chunks)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r" ?\n ?", "\n", raw)
        raw = re.sub(r"\n{2,}", "\n\n", raw)
        return raw.strip()


def _clean_ddg_url(href: str) -> str:
    """Normaliza links do DuckDuckGo (protocol-relative e redirects /l/?uddg=)."""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if parsed.path.startswith("/l/"):
        uddg = urllib.parse.parse_qs(parsed.query).get("uddg")
        if uddg:
            return uddg[0]
    return href


class _DDGParser(HTMLParser):
    """Parsing defensivo dos resultados do DuckDuckGo HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._in_title = False
        self._in_snippet = False
        self._buf = ""

    def handle_starttag(self, tag, attrs):  # noqa: ANN001, ANN202
        if tag != "a":
            return
        attrs = dict(attrs)
        classes = attrs.get("class") or ""
        if "result__a" in classes and self._current is None:
            self._current = {
                "title": "",
                "url": _clean_ddg_url(attrs.get("href", "")),
                "snippet": "",
            }
            self._in_title = True
            self._buf = ""
        elif "result__snippet" in classes and self._current is not None:
            self._in_snippet = True
            self._buf = ""

    def handle_endtag(self, tag):  # noqa: ANN001, ANN202
        if tag != "a":
            return
        if self._in_title:
            self._in_title = False
            if self._current is not None:
                self._current["title"] = self._buf.strip()
        elif self._in_snippet:
            self._in_snippet = False
            if self._current is not None:
                self._current["snippet"] = self._buf.strip()
                self.results.append(self._current)
                self._current = None

    def handle_data(self, data):  # noqa: ANN001, ANN202
        if self._in_title or self._in_snippet:
            self._buf += data


def search_results(query: str, max_results: int = 5) -> tuple[list[dict[str, str]], str | None]:
    """Busca no DuckDuckGo HTML; devolve ``(resultados, mensagem_erro)``.

    ``resultados`` é uma lista de ``{title, url, snippet}`` (máximo de
    ``max_results``, clampado em 1..10). Em falha de rede/parsing devolve
    ``([], mensagem)``. Desafio anti-bot (HTTP 202 ou marcadores
    CAPTCHA/challenge sem resultados parseados) vira **erro explícito de
    bloqueio** — nunca "nenhum resultado" (mudança ``search-block-detection``).
    """
    if not isinstance(max_results, int) or isinstance(max_results, bool):
        max_results = 5
    max_results = max(1, min(10, max_results))

    url = SEARCH_URL.format(query=urllib.parse.quote_plus(query))
    status: int | None = None
    try:
        with _http_open(url) as response:
            status = getattr(response, "status", None)
            charset = response.headers.get_content_charset() or "utf-8"
            body = response.read(MAX_DOWNLOAD_BYTES).decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        return [], f"Erro: HTTP {exc.code} na busca por '{query}'"
    except urllib.error.URLError as exc:
        return [], f"Erro: falha de rede na busca por '{query}': {exc.reason}"
    except (OSError, TimeoutError) as exc:
        return [], f"Erro: falha de rede na busca por '{query}': {exc}"

    parser = _DDGParser()
    try:
        parser.feed(body)
    except Exception:  # parsing defensivo: nunca derruba o chamador
        parser.results = []
    if parser.results:
        return parser.results[:max_results], None

    # Sem resultados parseados: distingue busca legitimamente vazia de
    # desafio anti-bot (HTTP 202 ou marcadores CAPTCHA/challenge no corpo).
    # Marcadores só são avaliados sem resultados — página de resultados com
    # "challenge" no snippet (busca legível) não é bloqueio. Falso positivo
    # raro aceito: busca vazia que ecoe as palavras no corpo; o erro orienta
    # o contorne via web_fetch.
    body_lower = body.lower()
    if status == 202 or "captcha" in body_lower or "challenge" in body_lower:
        return [], (
            f"Erro: busca bloqueada pelo DuckDuckGo (anti-bot/CAPTCHA, HTTP {status}). "
            "O buscador geral está fora do ar para esta máquina: colete fontes "
            "diretamente com web_fetch (ex.: PubMed, Europe PMC, Wikipedia) ou "
            "reformule a consulta."
        )
    return [], None


def format_search_results(query: str, results: list[dict[str, str]]) -> str:
    """Formata resultados de busca no formato de saída da tool ``web_search``."""
    if not results:
        return f"[search: ok]\n(nenhum resultado para '{query}')"
    lines = [
        f"{index}. {item['title'] or '(sem título)'}\n   URL: {item['url']}"
        + (f"\n   {item['snippet']}" if item["snippet"] else "")
        for index, item in enumerate(results, start=1)
    ]
    header = f"[search: ok] {len(results)} resultado(s) para '{query}':"
    return header + "\n\n" + "\n\n".join(lines)


def fetch_page(url: str) -> tuple[str, str | None]:
    """HTTP GET com extração de texto; devolve ``(texto, mensagem_erro)``.

    Bloqueia URLs não públicas (SSRF) e conteúdos não textuais; o texto vem
    sem truncamento (quem chama decide o corte).
    """
    try:
        _assert_public_url(url)
    except BlockedURL as exc:
        return "", f"Erro: URL bloqueada: {exc}"

    try:
        with _http_open(url) as response:
            content_type = (response.headers.get_content_type() or "").lower()
            raw = response.read(MAX_DOWNLOAD_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as exc:
        return "", f"Erro: HTTP {exc.code} ao buscar {url}"
    except urllib.error.URLError as exc:
        return "", f"Erro: falha de rede ao buscar {url}: {exc.reason}"
    except (OSError, TimeoutError) as exc:
        return "", f"Erro: falha de rede ao buscar {url}: {exc}"

    if content_type not in _TEXTUAL_CONTENT_TYPES:
        return "", f"Erro: conteúdo não textual ({content_type or 'desconhecido'}) em {url}"

    body = raw.decode(charset, errors="replace")
    if content_type in {"text/html", "application/xhtml+xml"}:
        extractor = _TextExtractor()
        extractor.feed(body)
        return extractor.text(), None
    return body.strip(), None


@tool
def web_fetch(url: str) -> str:
    """Busca o conteúdo textual de uma página web (somente leitura, HTTP GET).

    Use para ler páginas encontradas na web_search ou fornecidas pelo
    usuário. Operação read-only: não requer aprovação. Bloqueia endereços
    locais/privados (proteção SSRF) e devolve o texto extraído do HTML
    (sem scripts/estilos), truncado em WEB_FETCH_MAX_CHARS.

    Args:
        url: URL http(s) completa da página.
    """
    text, error = fetch_page(url)
    if error:
        return error
    if not text:
        return f"[fetch: ok]\n(nenhum texto extraído de {url})"
    max_chars = get_settings().web_fetch_max_chars
    total = len(text)
    if total > max_chars:
        text = text[:max_chars] + f"\n... [texto truncado: {total} caracteres no total]"
    return f"[fetch: ok]\n{text}"


@tool
def web_search(query: str, max_results: int = 5) -> str:
    """Pesquisa na web (DuckDuckGo HTML) e devolve títulos, URLs e trechos.

    Operação read-only: não requer aprovação e não usa API key. Use para
    encontrar fontes antes de ler páginas com web_fetch.

    Args:
        query: Termos de busca.
        max_results: Número de resultados a devolver (1 a 10; padrão 5).
    """
    results, error = search_results(query, max_results)
    if error:
        return error
    return format_search_results(query, results)


__all__ = ["web_fetch", "web_search", "search_results", "format_search_results", "fetch_page"]