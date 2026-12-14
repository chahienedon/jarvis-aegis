---
id: e4981f10a9863868
title: Create a Python function that fetches top 10 trending GitHub repos using the
  GitHub API and returns them as a formatted list with name, stars, language, and
  description. Include error handling and type hints.
tags:
- create
- python
- function
- fetches
- trending
- github
- repos
- returns
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: fetch_top_github_trending_repos
---

import json
import sys
import urllib.error
import urllib.request
from typing import List


# Ensure the console can handle Unicode characters (e.g., emojis) in output
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def fetch_top_github_trending_repos() -> List[str]:
    """Fetch the top 10 trending GitHub repositories.

    Uses the public GitHub Search API to retrieve repositories sorted by
    star count (as a proxy for trending). Returns a list of formatt
