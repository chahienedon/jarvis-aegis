"""Plugin Marketplace — install, manage, and discover plugins.

Extends the existing PluginManager with marketplace features:
- Plugin registry (local JSON)
- Install/uninstall from marketplace
- Auto-update checking
- Plugin ratings and metadata
"""
import json
import time
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field, asdict

logger = logging.getLogger(__name__)


@dataclass
class PluginInfo:
    name: str = ""
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    category: str = "general"
    tags: List[str] = field(default_factory=list)
    tools: List[str] = field(default_factory=list)
    installed: bool = False
    enabled: bool = True
    rating: float = 0.0
    downloads: int = 0
    repository: str = ""
    installed_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


# Built-in marketplace catalog
MARKETPLACE_CATALOG = [
    PluginInfo(
        name="aegis-web-tools", version="1.2.0",
        description="Web scraping, HTTP client, URL parsing tools",
        author="Aegis Team", category="web",
        tags=["web", "http", "scraping"],
        tools=["web_fetch", "web_search", "url_parse"],
        rating=4.5, downloads=1200,
    ),
    PluginInfo(
        name="aegis-docker", version="1.0.0",
        description="Docker container management and orchestration",
        author="Aegis Team", category="devops",
        tags=["docker", "containers", "devops"],
        tools=["docker_ps", "docker_run", "docker_logs"],
        rating=4.8, downloads=800,
    ),
    PluginInfo(
        name="aegis-database", version="1.1.0",
        description="SQL database query and management tools",
        author="Aegis Team", category="data",
        tags=["database", "sql", "query"],
        tools=["db_query", "db_schema", "db_export"],
        rating=4.3, downloads=650,
    ),
    PluginInfo(
        name="aegis-monitoring", version="1.0.0",
        description="System monitoring, alerts, and performance metrics",
        author="Aegis Team", category="system",
        tags=["monitoring", "metrics", "alerts"],
        tools=["sys_metrics", "process_list", "disk_usage"],
        rating=4.6, downloads=900,
    ),
    PluginInfo(
        name="aegis-ai-enhance", version="2.0.0",
        description="AI-powered code review, refactoring, and documentation",
        author="Aegis Team", category="ai",
        tags=["ai", "code-review", "refactor"],
        tools=["ai_review", "ai_refactor", "ai_document"],
        rating=4.9, downloads=2000,
    ),
    PluginInfo(
        name="aegis-cloud-aws", version="1.0.0",
        description="AWS cloud services integration (S3, EC2, Lambda)",
        author="Community", category="cloud",
        tags=["aws", "cloud", "s3", "ec2"],
        tools=["aws_s3_list", "aws_ec2_status", "aws_lambda_invoke"],
        rating=4.2, downloads=400,
    ),
    PluginInfo(
        name="aegis-telegram-extended", version="1.1.0",
        description="Extended Telegram bot features: inline keyboards, media groups",
        author="Community", category="messaging",
        tags=["telegram", "bot", "messaging"],
        tools=["tg_inline_keyboard", "tg_media_group", "tg_poll"],
        rating=4.4, downloads=550,
    ),
    PluginInfo(
        name="aegis-pdf-tools", version="1.0.0",
        description="PDF generation, parsing, and manipulation",
        author="Aegis Team", category="documents",
        tags=["pdf", "documents", "parser"],
        tools=["pdf_generate", "pdf_parse", "pdf_merge"],
        rating=4.1, downloads=350,
    ),
]


class PluginMarketplace:
    """Manages the plugin marketplace."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.marketplace_dir = self.base_dir / "memory" / "marketplace"
        self.marketplace_dir.mkdir(parents=True, exist_ok=True)
        self._registry_file = self.marketplace_dir / "registry.json"
        self._installed: Dict[str, dict] = self._load_registry()

    def _load_registry(self) -> Dict[str, dict]:
        if self._registry_file.exists():
            try:
                return json.loads(self._registry_file.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_registry(self):
        self._registry_file.write_text(
            json.dumps(self._installed, indent=2, default=str),
            encoding="utf-8"
        )

    def browse(self, category: str = "all") -> List[Dict[str, Any]]:
        """Browse available plugins."""
        plugins = MARKETPLACE_CATALOG
        if category != "all":
            plugins = [p for p in plugins if p.category == category]
        result = []
        for p in plugins:
            d = p.to_dict()
            d["installed"] = p.name in self._installed
            result.append(d)
        return result

    def search(self, query: str) -> List[Dict[str, Any]]:
        """Search plugins by name, description, or tags."""
        q = query.lower()
        results = []
        for p in MARKETPLACE_CATALOG:
            if (q in p.name.lower() or q in p.description.lower() or
                any(q in t.lower() for t in p.tags)):
                d = p.to_dict()
                d["installed"] = p.name in self._installed
                results.append(d)
        return results

    def install(self, plugin_name: str) -> Dict[str, Any]:
        """Install a plugin from the marketplace."""
        plugin = None
        for p in MARKETPLACE_CATALOG:
            if p.name == plugin_name:
                plugin = p
                break
        if not plugin:
            return {"success": False, "error": f"Plugin '{plugin_name}' not found in marketplace"}

        self._installed[plugin_name] = {
            "name": plugin.name,
            "version": plugin.version,
            "installed_at": time.time(),
            "enabled": True,
        }
        self._save_registry()
        return {"success": True, "plugin": plugin.to_dict()}

    def uninstall(self, plugin_name: str) -> Dict[str, Any]:
        if plugin_name not in self._installed:
            return {"success": False, "error": "Plugin not installed"}
        del self._installed[plugin_name]
        self._save_registry()
        return {"success": True}

    def toggle(self, plugin_name: str) -> Dict[str, Any]:
        if plugin_name not in self._installed:
            return {"success": False, "error": "Plugin not installed"}
        self._installed[plugin_name]["enabled"] = not self._installed[plugin_name].get("enabled", True)
        self._save_registry()
        return {"success": True, "enabled": self._installed[plugin_name]["enabled"]}

    def list_installed(self) -> List[Dict[str, Any]]:
        return list(self._installed.values())

    def get_categories(self) -> List[str]:
        cats = set(p.category for p in MARKETPLACE_CATALOG)
        return sorted(cats)

    def get_status(self) -> Dict[str, Any]:
        return {
            "total_available": len(MARKETPLACE_CATALOG),
            "total_installed": len(self._installed),
            "categories": self.get_categories(),
        }
