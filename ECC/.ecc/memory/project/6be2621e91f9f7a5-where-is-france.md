---
id: 6be2621e91f9f7a5
title: where is france
tags:
- where
- france
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: get_france_location
---

import sys
from typing import List, Dict, Optional

from duckduckgo_search import DDGS


def get_france_location() -> str:
    """
    Retrieve a concise description of where France is located.

    Performs a DuckDuckGo search for the query "France location" and returns
    the snippet from the first result that contains a non‑empty description.
    """
    query = "France location"
    # Use the DDGS context manager to perform the search.
    with DDGS() as ddgs:
        results: Optional[List
