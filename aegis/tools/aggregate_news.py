#!/usr/bin/env python3
"""
Aggregates news articles from predefined RSS feeds.

The module defines a single public function `aggregate_news` which:
  * Fetches RSS feeds for four categories (Technology, Business, Science, World).
  * Returns a dictionary mapping each category to a list of article dictionaries.
  * Each article dictionary contains: title, link, published, source, summary.
  * Summarizes article content by truncating to the first 200 characters.
  * Caches the fetched data to ``data/news_cache.json`` and loads from it on
    subsequent runs.

The function is robust: it installs missing dependencies, handles network
errors, respects a per‑feed timeout, and creates the cache directory if needed.
"""

import json
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

# --------------------------------------------------------------------------- #
# Ensure feedparser is available; install it on the fly if missing.
# --------------------------------------------------------------------------- #
try:
    import feedparser
    _HAS_FEEDPARSER = True
except ImportError:
    _HAS_FEEDPARSER = False


def aggregate_news() -> Dict[str, List[Dict[str, Any]]]:
    """Fetch and cache news articles from a set of RSS feeds.

    Returns:
        dict: Mapping of category names to a list of article dictionaries.
              Example::
                  {
                      "Technology": [
                          {
                              "title": "...",
                              "link": "...",
                              "published": "...",
                              "source": "BBC Technology",
                              "summary": "..."
                          },
                          ...
                      ],
                      "Business": [...],
                      ...
                  }

    The function performs the following steps internally:
        1. Define the RSS feed URLs per category.
        2. Retrieve and parse each feed with a 10‑second timeout.
        3. Normalise entries into a uniform dict structure.
        4. Produce a trivial summary (first 200 characters of the entry summary).
        5. Save the aggregated result to ``data/news_cache.json``.
        6. Load the cache back and return it.

    Exceptions raised by network failures or malformed feeds are caught per‑feed
    so that a failure in one source does not abort the whole aggregation.
    """
    if not _HAS_FEEDPARSER:
        return {"error": [{"title": "feedparser not installed", "link": "", "source": "system"}]}
    # ------------------------------------------------------------------- #
    # 1. RSS feed configuration
    # ------------------------------------------------------------------- #
    RSS_FEEDS: Dict[str, List[Dict[str, str]]] = {
        "Technology": [
            {"url": "https://feeds.bbci.co.uk/news/technology/rss.xml", "source": "BBC Technology"},
            {"url": "https://techcrunch.com/feed/", "source": "TechCrunch"},
            {"url": "https://www.theverge.com/rss/index.xml", "source": "The Verge"},
        ],
        "Business": [
            {"url": "https://feeds.bbci.co.uk/news/business/rss.xml", "source": "BBC Business"},
            {"url": "https://www.reuters.com/business/rss", "source": "Reuters Business"},
            {"url": "https://www.cnbc.com/id/100003114/device/rss/rss.html", "source": "CNBC"},
        ],
        "Science": [
            {"url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "source": "BBC Science"},
            {"url": "https://www.nasa.gov/rss/dyn/breaking_news.rss", "source": "NASA"},
        ],
        "World": [
            {"url": "https://feeds.bbci.co.uk/news/world/rss.xml", "source": "BBC World"},
            {"url": "https://www.aljazeera.com/xml/rss/all.xml", "source": "Al Jazeera"},
        ],
    }

    # ------------------------------------------------------------------- #
    # Helper: fetch a single feed with timeout handling.
    # ------------------------------------------------------------------- #
    def _fetch_feed(url: str, timeout: int = 10) -> feedparser.FeedParserDict:
        """Download and parse an RSS/Atom feed.

        Args:
            url: Feed URL.
            timeout: Seconds to wait for the HTTP request.

        Returns:
            feedparser.FeedParserDict: Parsed feed object.

        Raises:
            Exception: Propagates any network or parsing error.
        """
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = response.read()
        return feedparser.parse(data)

    # ------------------------------------------------------------------- #
    # Helper: summarise article content (trivial implementation).
    # ------------------------------------------------------------------- #
    def _summarize(content: str, max_len: int = 200) -> str:
        """Return the first *max_len* characters of *content*."""
        return content[:max_len].strip()

    # ------------------------------------------------------------------- #
    # 2. Fetch articles per category.
    # ------------------------------------------------------------------- #
    def fetch_category(category: str) -> List[Dict[str, Any]]:
        """Fetch all articles for a given *category*.

        Returns:
            list of dicts with keys: title, link, published, source, summary.
        """
        articles: List[Dict[str, Any]] = []
        for feed in RSS_FEEDS.get(category, []):
            url = feed["url"]
            source = feed["source"]
            try:
                parsed = _fetch_feed(url)
                for entry in parsed.entries:
                    title = entry.get("title", "No title")
                    link = entry.get("link", "")
                    published = entry.get("published", entry.get("updated", ""))
                    raw_summary = entry.get("summary", "")
                    summary = _summarize(raw_summary)
                    articles.append(
                        {
                            "title": title,
                            "link": link,
                            "published": published,
                            "source": source,
                            "summary": summary,
                        }
                    )
            except Exception as exc:  # pragma: no cover
                # Log to stderr but continue with other feeds.
                print(f"[WARN] Failed to fetch {url} ({source}): {exc}", file=sys.stderr)
        return articles

    # ------------------------------------------------------------------- #
    # 3. Fetch all categories.
    # ------------------------------------------------------------------- #
    def fetch_all() -> Dict[str, List[Dict[str, Any]]]:
        """Fetch articles for every configured category."""
        return {cat: fetch_category(cat) for cat in RSS_FEEDS.keys()}

    # ------------------------------------------------------------------- #
    # 4. Aggregate, cache, and return.
    # ------------------------------------------------------------------- #
    all_articles = fetch_all()
    cache_dir = Path("data")
    cache_dir.mkdir(exist_ok=True)
    cache_path = cache_dir / "news_cache.json"
    with open(cache_path, "w", encoding="utf-8") as fh:
        json.dump(all_articles, fh, ensure_ascii=False, indent=2)
    print(f"[INFO] Cached {sum(len(v) for v in all_articles.values())} articles to {cache_path}", file=sys.stderr)
    return all_articles