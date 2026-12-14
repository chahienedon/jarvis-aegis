"""DuckDuckGo web-search tool for Aegis.

This is a built-in Aegis tool. It exposes a single top-level function,
:func:`web_search`, that returns a list of ``{"title", "url", "snippet"}``
dictionaries for a query.

Two backends are supported and tried in order:

1. **Preferred** — the optional ``duckduckgo_search`` package (class ``DDGS``),
   which is a maintained, higher-quality client.
2. **Fallback** — a dependency-light scraper that POSTs to
   ``https://html.duckduckgo.com/html/`` with :mod:`requests` and parses the
   returned HTML with the standard library (no BeautifulSoup required).

The tool is *offline-first friendly*: it never raises on a network or parsing
failure. If both backends are unavailable or error out, it logs a warning and
returns an empty list so that callers (and the self-healing engine) can degrade
gracefully.
"""

from __future__ import annotations

import html
import logging
import re
from typing import Dict, List
from urllib.parse import parse_qs, unquote, urlparse

logger = logging.getLogger("aegis.web_search")

# ---------------------------------------------------------------------------
# Optional / third-party imports — every one is guarded so this module always
# imports cleanly, even on a machine with none of them installed.
# ---------------------------------------------------------------------------
try:  # Preferred backend: the maintained DuckDuckGo client.
    from duckduckgo_search import DDGS  # type: ignore

    DDGS_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only when dep is absent.
    DDGS = None  # type: ignore[assignment]
    DDGS_AVAILABLE = False

try:  # Fallback backend transport.
    import requests  # type: ignore

    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only when dep is absent.
    requests = None  # type: ignore[assignment]
    REQUESTS_AVAILABLE = False


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
#: HTML endpoint used by the dependency-light fallback backend.
_HTML_ENDPOINT = "https://html.duckduckgo.com/html/"

#: A normal-looking desktop User-Agent so the endpoint returns real results.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

#: Default per-request network timeout (seconds) for the fallback backend.
_REQUEST_TIMEOUT = 15

# Pre-compiled regexes for the fallback HTML parser. DuckDuckGo's HTML endpoint
# wraps each hit in a ``result__a`` anchor (title + link) followed by a
# ``result__snippet`` anchor (description).
_RESULT_ANCHOR_RE = re.compile(
    r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="(?P<href>[^"]+)"[^>]*>'
    r"(?P<title>.*?)</a>",
    re.IGNORECASE | re.DOTALL,
)
_SNIPPET_RE = re.compile(
    r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(?P<snippet>.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: str) -> str:
    """Strip HTML tags and unescape entities from a fragment.

    Args:
        raw: A raw HTML fragment (for example the inner text of an anchor).

    Returns:
        Plain text with tags removed, entities decoded and whitespace collapsed.
    """
    without_tags = _TAG_RE.sub("", raw)
    unescaped = html.unescape(without_tags)
    return re.sub(r"\s+", " ", unescaped).strip()


def _normalize_url(href: str) -> str:
    """Resolve a DuckDuckGo redirect link to the underlying target URL.

    The HTML endpoint returns links of the form
    ``//duckduckgo.com/l/?uddg=<url-encoded-target>&rut=...``. This unwraps the
    ``uddg`` parameter when present; otherwise it returns a best-effort absolute
    URL.

    Args:
        href: The raw ``href`` attribute value from a result anchor.

    Returns:
        The decoded destination URL, or the cleaned input if it cannot be
        unwrapped.
    """
    cleaned = html.unescape(href).strip()

    # Protocol-relative links (common here) need a scheme before parsing.
    parse_target = "https:" + cleaned if cleaned.startswith("//") else cleaned

    try:
        parsed = urlparse(parse_target)
        query = parse_qs(parsed.query)
        if "uddg" in query and query["uddg"]:
            return unquote(query["uddg"][0])
    except (ValueError, KeyError):  # pragma: no cover - defensive only.
        logger.debug("Failed to unwrap redirect URL: %r", href)

    if cleaned.startswith("//"):
        return "https:" + cleaned
    return cleaned


def _search_with_ddgs(query: str, max_results: int) -> List[Dict[str, str]]:
    """Search using the optional ``duckduckgo_search`` (``DDGS``) backend.

    Args:
        query: The search query string.
        max_results: Maximum number of results to return.

    Returns:
        A list of ``{"title", "url", "snippet"}`` dictionaries. Empty on error.
    """
    if not DDGS_AVAILABLE or DDGS is None:  # pragma: no cover - guarded caller.
        return []

    results: List[Dict[str, str]] = []
    try:
        with DDGS() as ddgs:
            raw_results = ddgs.text(query, max_results=max_results)
            for item in raw_results or []:
                if not isinstance(item, dict):
                    continue
                results.append(
                    {
                        "title": _clean_text(str(item.get("title", ""))),
                        "url": str(item.get("href", "") or item.get("url", "")),
                        "snippet": _clean_text(
                            str(item.get("body", "") or item.get("snippet", ""))
                        ),
                    }
                )
                if len(results) >= max_results:
                    break
    except Exception as exc:  # noqa: BLE001 - never let the backend crash a caller.
        logger.warning("duckduckgo_search backend failed: %s", exc)
        return []

    return results[:max_results]


def _search_with_html(query: str, max_results: int) -> List[Dict[str, str]]:
    """Search using the dependency-light ``requests`` HTML-scrape backend.

    POSTs the query to DuckDuckGo's HTML endpoint and parses result anchors and
    snippets with regular expressions (no third-party HTML parser needed).

    Args:
        query: The search query string.
        max_results: Maximum number of results to return.

    Returns:
        A list of ``{"title", "url", "snippet"}`` dictionaries. Empty on error.
    """
    if not REQUESTS_AVAILABLE or requests is None:  # pragma: no cover - guarded.
        logger.warning(
            "web_search fallback unavailable: install 'requests' or "
            "'duckduckgo-search' to enable web search."
        )
        return []

    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        response = requests.post(
            _HTML_ENDPOINT,
            data={"q": query, "kl": "us-en"},
            headers=headers,
            timeout=_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - network errors must never propagate.
        logger.warning("HTML fallback request failed: %s", exc)
        return []

    return _parse_html_results(response.text, max_results)


def _parse_html_results(markup: str, max_results: int) -> List[Dict[str, str]]:
    """Parse the DuckDuckGo HTML results page into result dictionaries.

    Args:
        markup: The raw HTML body returned by the HTML endpoint.
        max_results: Maximum number of results to return.

    Returns:
        A list of ``{"title", "url", "snippet"}`` dictionaries.
    """
    anchors = list(_RESULT_ANCHOR_RE.finditer(markup))
    snippets = _SNIPPET_RE.findall(markup)

    results: List[Dict[str, str]] = []
    for index, match in enumerate(anchors):
        if len(results) >= max_results:
            break

        title = _clean_text(match.group("title"))
        url = _normalize_url(match.group("href"))
        if not title or not url:
            continue

        snippet = _clean_text(snippets[index]) if index < len(snippets) else ""
        results.append({"title": title, "url": url, "snippet": snippet})

    return results


def web_search(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Search DuckDuckGo and return a list of ``{title, url, snippet}`` dicts.

    Tries the maintained ``duckduckgo_search`` client first (when installed) and
    transparently falls back to a lightweight ``requests``-based HTML scraper.
    This function never raises on network or parsing errors; on any failure it
    logs a warning and returns an empty list.

    Args:
        query: The search query string. Blank/whitespace-only queries return an
            empty list without performing any network request.
        max_results: Maximum number of results to return. Values below ``1`` are
            coerced to ``1``.

    Returns:
        A list of dictionaries, each with the string keys ``"title"``, ``"url"``
        and ``"snippet"``. The list may be shorter than ``max_results`` (and may
        be empty) if fewer results are found or a backend fails.
    """
    normalized_query = (query or "").strip()
    if not normalized_query:
        logger.warning("web_search called with an empty query; returning [].")
        return []

    limit = max(1, int(max_results))

    if DDGS_AVAILABLE:
        results = _search_with_ddgs(normalized_query, limit)
        if results:
            logger.debug(
                "web_search: %d result(s) via duckduckgo_search for %r.",
                len(results),
                normalized_query,
            )
            return results
        logger.debug("duckduckgo_search returned no results; trying HTML fallback.")

    results = _search_with_html(normalized_query, limit)
    logger.debug(
        "web_search: %d result(s) via HTML fallback for %r.",
        len(results),
        normalized_query,
    )
    return results


def main() -> None:
    """Run a sample query and print the results (manual smoke test)."""
    sample_query = "python pathlib documentation"
    print(f"Searching DuckDuckGo for: {sample_query!r}")
    print(
        f"Backends -> duckduckgo_search: {DDGS_AVAILABLE}, "
        f"requests fallback: {REQUESTS_AVAILABLE}"
    )

    hits = web_search(sample_query, max_results=5)
    if not hits:
        print("No results (backends unavailable or network error).")
        return

    for position, hit in enumerate(hits, start=1):
        print(f"\n{position}. {hit['title']}")
        print(f"   {hit['url']}")
        if hit["snippet"]:
            print(f"   {hit['snippet']}")


if __name__ == "__main__":
    main()
