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
        results: Optional[List[Dict[str, str]]] = ddgs.text(query, max_results=5)

    if not results:
        raise RuntimeError("DuckDuckGo search returned no results.")

    # Look for the first result that contains a non‑empty description field.
    for result in results:
        # Different versions may use 'body', 'snippet', or 'description'.
        body = result.get("body") or result.get("snippet") or result.get("description")
        if body:
            return body.strip()

    raise RuntimeError("No suitable description found in search results.")


if __name__ == "__main__":
    description = get_france_location()
    print("Where is France?\n")
    print(description)