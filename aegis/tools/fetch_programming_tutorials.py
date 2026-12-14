# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
"""Utility script to fetch and display beginner-friendly programming tutorial links.

The script defines a single function `fetch_programming_tutorials` that performs a
DuckDuckGo web search for popular programming tutorial resources and returns a
list of dictionaries containing the title, URL, and snippet for each result.
When run as a script, it prints the results in a readable numbered list.
"""

from typing import List, Dict
from tools.web_search import web_search
import json


def fetch_programming_tutorials() -> List[Dict[str, str]]:
    """Search the web for beginner-friendly programming tutorial resources.

    Returns:
        A list of dictionaries, each with keys:
            - "title": the page title,
            - "url": the page URL,
            - "snippet": a short description/snippet from the search result.

    Raises:
        RuntimeError: If the web search returns no results.
    """
    query = "best programming tutorials for beginners"
    # Retrieve up to 10 results to give a decent selection.
    results = web_search(query, max_results=10)

    if not results:
        raise RuntimeError("Web search returned no results for query: %s" % query)

    # Ensure each result contains the expected keys.
    cleaned_results = []
    for r in results:
        cleaned_results.append({
            "title": r.get("title", "No title"),
            "url": r.get("url", "No URL"),
            "snippet": r.get("snippet", "No snippet")
        })
    return cleaned_results


if __name__ == "__main__":
    tutorials = fetch_programming_tutorials()
    print("Found %d programming tutorial resources:\n" % len(tutorials))
    for idx, entry in enumerate(tutorials, start=1):
        print(f"{idx}. {entry['title']}")
        print(f"   URL: {entry['url']}")
        print(f"   Snippet: {entry['snippet']}\n")