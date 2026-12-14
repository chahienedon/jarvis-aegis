"""Plugin system for extending Aegis capabilities.

Plugins are directories containing:
- plugin.json: manifest with name, version, description, tools list
- tools/: directory with Python tool modules
- hooks/: optional hook scripts (on_task_before, on_task_after, etc.)

Example plugin structure:
    my_plugin/
        plugin.json
        tools/
            my_tool.py
        hooks/
            on_task_before.py
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("aegis.plugins")


@dataclass
class PluginManifest:
    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    tools: List[str] = field(default_factory=list)
    hooks: List[str] = field(default_factory=list)
    enabled: bool = True
    dependencies: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "tools": self.tools,
            "hooks": self.hooks,
            "enabled": self.enabled,
            "dependencies": self.dependencies,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PluginManifest":
        return cls(
            name=d.get("name", ""),
            version=d.get("version", "1.0.0"),
            description=d.get("description", ""),
            author=d.get("author", ""),
            tools=d.get("tools", []),
            hooks=d.get("hooks", []),
            enabled=d.get("enabled", True),
            dependencies=d.get("dependencies", []),
        )


class Plugin:
    """A loaded plugin with its manifest and module references."""

    def __init__(self, manifest: PluginManifest, plugin_dir: Path) -> None:
        self.manifest = manifest
        self.plugin_dir = plugin_dir
        self.tools: Dict[str, Any] = {}
        self.hooks: Dict[str, Callable] = {}
        self._loaded = False

    def load_tools(self) -> Dict[str, Any]:
        if self._loaded:
            return self.tools
        tools_dir = self.plugin_dir / "tools"
        if not tools_dir.exists():
            return self.tools
        for tool_file in tools_dir.glob("*.py"):
            if tool_file.name.startswith("_"):
                continue
            try:
                module_name = f"plugin_{self.manifest.name}_{tool_file.stem}"
                spec = importlib.util.spec_from_file_location(module_name, tool_file)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = mod
                    spec.loader.exec_module(mod)
                    self.tools[tool_file.stem] = mod
                    logger.info("Loaded tool %s from plugin %s", tool_file.stem, self.manifest.name)
            except Exception as e:
                logger.error("Failed to load tool %s from plugin %s: %s", tool_file.name, self.manifest.name, e)
        self._loaded = True
        return self.tools

    def load_hooks(self) -> Dict[str, Callable]:
        hooks_dir = self.plugin_dir / "hooks"
        if not hooks_dir.exists():
            return self.hooks
        for hook_file in hooks_dir.glob("*.py"):
            hook_name = hook_file.stem
            try:
                module_name = f"hook_{self.manifest.name}_{hook_name}"
                spec = importlib.util.spec_from_file_location(module_name, hook_file)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = mod
                    spec.loader.exec_module(mod)
                    if hasattr(mod, "run"):
                        self.hooks[hook_name] = mod.run
                        logger.info("Loaded hook %s from plugin %s", hook_name, self.manifest.name)
            except Exception as e:
                logger.error("Failed to load hook %s from plugin %s: %s", hook_name, self.manifest.name, e)
        return self.hooks


class PluginManager:
    """Discovers, loads, and manages plugins."""

    def __init__(self, plugins_dir: Path) -> None:
        self.plugins_dir = plugins_dir
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        self._plugins: Dict[str, Plugin] = {}
        self._lock = __import__("threading").RLock()

    def discover(self) -> List[PluginManifest]:
        manifests = []
        for plugin_dir in self.plugins_dir.iterdir():
            if not plugin_dir.is_dir():
                continue
            manifest_path = plugin_dir / "plugin.json"
            if not manifest_path.exists():
                continue
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest = PluginManifest.from_dict(data)
                manifests.append(manifest)
            except Exception as e:
                logger.error("Failed to load manifest from %s: %s", plugin_dir, e)
        return manifests

    def load_all(self) -> int:
        count = 0
        with self._lock:
            for manifest in self.discover():
                if manifest.name in self._plugins:
                    continue
                if not manifest.enabled:
                    continue
                plugin_dir = self.plugins_dir / manifest.name
                plugin = Plugin(manifest, plugin_dir)
                plugin.load_tools()
                plugin.load_hooks()
                self._plugins[manifest.name] = plugin
                count += 1
                logger.info("Loaded plugin: %s v%s", manifest.name, manifest.version)
        return count

    def get_plugin(self, name: str) -> Optional[Plugin]:
        return self._plugins.get(name)

    def list_plugins(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {
                    **p.manifest.to_dict(),
                    "tools_loaded": list(p.tools.keys()),
                    "hooks_loaded": list(p.hooks.keys()),
                    "plugin_dir": str(p.plugin_dir),
                }
                for p in self._plugins.values()
            ]

    def enable_plugin(self, name: str) -> bool:
        with self._lock:
            plugin = self._plugins.get(name)
            if plugin:
                plugin.manifest.enabled = True
                return True
            return False

    def disable_plugin(self, name: str) -> bool:
        with self._lock:
            plugin = self._plugins.get(name)
            if plugin:
                plugin.manifest.enabled = False
                return True
            return False

    def reload_plugin(self, name: str) -> bool:
        with self._lock:
            plugin = self._plugins.pop(name, None)
            if plugin:
                manifest_dir = self.plugins_dir / name
                manifest_path = manifest_dir / "plugin.json"
                if manifest_path.exists():
                    data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest = PluginManifest.from_dict(data)
                    new_plugin = Plugin(manifest, manifest_dir)
                    new_plugin.load_tools()
                    new_plugin.load_hooks()
                    self._plugins[name] = new_plugin
                    return True
            return False

    def run_hook(self, hook_name: str, **kwargs: Any) -> List[Any]:
        results = []
        with self._lock:
            for plugin in self._plugins.values():
                if not plugin.manifest.enabled:
                    continue
                hook_fn = plugin.hooks.get(hook_name)
                if hook_fn:
                    try:
                        result = hook_fn(**kwargs)
                        results.append(result)
                    except Exception as e:
                        logger.error("Hook %s in plugin %s failed: %s", hook_name, plugin.manifest.name, e)
        return results

    def get_all_tools(self) -> Dict[str, Any]:
        all_tools = {}
        with self._lock:
            for plugin in self._plugins.values():
                if not plugin.manifest.enabled:
                    continue
                for tool_name, tool_mod in plugin.tools.items():
                    all_tools[f"{plugin.manifest.name}.{tool_name}"] = tool_mod
        return all_tools
