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
    star count (as a proxy for trending). Returns a list of formatted strings,
    each containing the repository name, star count, primary language, and
    description.

    Returns:
        List[str]: Formatted repository information for the top 10 results.

    Raises:
        RuntimeError: If the HTTP request fails or the response cannot be parsed.
    """
    url = (
        "https://api.github.com/search/repositories"
        "?q=stars:>1&sort=stars&order=desc&per_page=10"
    )
    headers = {"User-Agent": "python-urllib/3.x"}

    # Perform the request
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"GitHub API returned status {response.status}")
        raw_data = response.read()

    # Parse JSON
    data = json.loads(raw_data)
    items = data.get("items", [])

    # Build formatted output
    formatted: List[str] = []
    for repo in items:
        name = repo.get("full_name", "N/A")
        stars = repo.get("stargazers_count", 0)
        language = repo.get("language") or "Unknown"
        description = repo.get("description") or "No description"
        formatted.append(
            f"Name: {name}\nStars: {stars}\nLanguage: {language}\nDescription: {description}\n"
        )
    return formatted


if __name__ == "__main__":
    repos = fetch_top_github_trending_repos()
    for i, repo_info in enumerate(repos, start=1):
        print(f"Repository #{i}:\n{repo_info}")