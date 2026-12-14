"""Web Search — real internet search via multiple backends.

Supports DuckDuckGo (default, no API key), Google Custom Search, and SerpAPI.
"""
import json
import logging
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)


class WebSearch:
    """Performs web searches using multiple backends."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self._config_file = self.base_dir / "memory" / "search.json"
        self._config = self._load_config()

    def _load_config(self) -> dict:
        if self._config_file.exists():
            try:
                return json.loads(self._config_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"backend": "duckduckgo", "max_results": 8}

    def search(self, query: str, max_results: int = 8) -> Dict[str, Any]:
        """Search the web and return results."""
        backend = self._config.get("backend", "duckduckgo")
        try:
            if backend == "duckduckgo":
                return self._search_ddg(query, max_results)
            elif backend == "google":
                return self._search_google(query, max_results)
            else:
                return self._search_ddg(query, max_results)
        except Exception as e:
            return {"success": False, "error": str(e), "results": []}

    def _search_ddg(self, query: str, max_results: int = 8) -> Dict[str, Any]:
        """Search using DuckDuckGo instant answer API."""
        try:
            params = urllib.parse.urlencode({"q": query, "format": "json", "no_html": 1, "skip_disambig": 1})
            url = f"https://api.duckduckgo.com/?{params}"
            req = urllib.request.Request(url, headers={"User-Agent": "Aegis/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            results = []
            # Abstract (main answer)
            if data.get("Abstract"):
                results.append({
                    "title": data.get("Heading", query),
                    "snippet": data.get("Abstract", ""),
                    "url": data.get("AbstractURL", ""),
                    "source": data.get("AbstractSource", ""),
                })
            # Related topics
            for topic in data.get("RelatedTopics", [])[:max_results]:
                if isinstance(topic, dict) and topic.get("Text"):
                    results.append({
                        "title": topic.get("Text", "")[:80],
                        "snippet": topic.get("Text", ""),
                        "url": topic.get("FirstURL", ""),
                        "source": "DuckDuckGo",
                    })
            # Infobox
            if data.get("Infobox", {}).get("content"):
                for item in data["Infobox"]["content"][:3]:
                    results.append({
                        "title": item.get("label", ""),
                        "snippet": item.get("value", ""),
                        "url": data["Infobox"].get("url", ""),
                        "source": "Infobox",
                    })

            return {
                "success": True,
                "query": query,
                "results": results[:max_results],
                "backend": "duckduckgo",
                "answer": data.get("Abstract", ""),
            }
        except Exception as e:
            return {"success": False, "error": str(e), "results": [], "backend": "duckduckgo"}

    def _search_google(self, query: str, max_results: int = 8) -> Dict[str, Any]:
        """Search using Google Custom Search JSON API."""
        api_key = self._config.get("google_api_key", "")
        cx = self._config.get("google_cx", "")
        if not api_key or not cx:
            return {"success": False, "error": "Google API key and CX not configured", "results": []}
        try:
            params = urllib.parse.urlencode({"key": api_key, "cx": cx, "q": query, "num": max_results})
            url = f"https://www.googleapis.com/customsearch/v1?{params}"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data.get("items", [])[:max_results]:
                results.append({
                    "title": item.get("title", ""),
                    "snippet": item.get("snippet", ""),
                    "url": item.get("link", ""),
                    "source": "Google",
                })
            return {"success": True, "query": query, "results": results, "backend": "google"}
        except Exception as e:
            return {"success": False, "error": str(e), "results": [], "backend": "google"}

    def fetch_page(self, url: str, max_chars: int = 5000) -> Dict[str, Any]:
        """Fetch and extract text from a web page."""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Aegis/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            # Simple HTML to text
            import re
            text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
            text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'\s+', ' ', text).strip()
            return {"success": True, "url": url, "text": text[:max_chars], "length": len(text)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def configure(self, **kwargs):
        for k, v in kwargs.items():
            self._config[k] = v
        self._config_file.parent.mkdir(parents=True, exist_ok=True)
        self._config_file.write_text(json.dumps(self._config, indent=2), encoding="utf-8")

    def get_status(self) -> Dict[str, Any]:
        return {
            "backend": self._config.get("backend", "duckduckgo"),
            "configured": True,
        }
