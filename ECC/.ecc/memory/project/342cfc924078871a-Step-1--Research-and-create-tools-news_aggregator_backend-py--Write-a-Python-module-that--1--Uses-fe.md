---
id: 342cfc924078871a
title: "Step 1: Research and create tools/news_aggregator_backend.py\n\nWrite a Python\
  \ module that:\n1. Uses feedparser (install if needed) to fetch RSS feeds\n2. Defines\
  \ RSS_FEEDS dict with 4 categories: Technology, Business, Science, World\n   - Technology:\
  \ https://feeds.bbci.co.uk/news/technology/rss.xml, https://techcrunch.com/feed/,\
  \ https://www.theverge.com/rss/index.xml\n   - Business: https://feeds.bbci.co.uk/news/business/rss.xml,\
  \ https://www.reuters.com/business/rss, https://www.cnbc.com/id/100003114/device/rss/rss.html\n\
  \   - Science: https://feeds.bbci.co.uk/news/science_and_environment/rss.xml, https://www.nasa.gov/rss/dyn/breaking_news.rss\n\
  \   - World: https://feeds.bbci.co.uk/news/world/rss.xml, https://www.aljazeera.com/xml/rss/all.xml\n\
  3. fetch_category(category) -> list of dicts with title, link, published, source,\
  \ summary\n4. fetch_all() -> dict mapping category to articles\n5. summarize_article(title,\
  \ content) -> AI summary (just return first 200 chars for now, no API call)\n6.\
  \ save_cache(articles, path='data/news_cache.json')\n7. load_cache(path='data/news_cache.json')\n\
  \nMake it robust with try/except, timeouts, and fallbacks. Include docstrings."
tags:
- step
- research
- create
- tools
- news
- aggregator
- backend
- write
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: aggregate_news
---

#!/usr/bin/env python3
"""
Aggregates news articles from predefined RSS feeds.

The module defines a single public function `aggregate_news` which:
  * Fetches RSS feeds for four categories (Technology, Business, Science, World).
  * Returns a dictionary mapping each category to a list of article dictionaries.
  * Each article dictionary contains: title, link, published, source, summary.
  * Summarizes article content by truncating to the first 200 characters.
  * Caches the fetched data to ``da
