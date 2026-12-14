"""Configuration loading and typed access for Aegis.

This module is the single source of truth for runtime settings. Every other
subsystem receives a fully-resolved :class:`Config` object rather than reading
``config.yaml`` directly, which keeps path resolution and defaulting in one
place.

Usage::

    from core.config import Config

    cfg = Config.load()                 # auto-discovers config.yaml
    print(cfg.ollama.generate_url)      # http://localhost:11434/api/generate
    tools_dir = cfg.tools_path()        # absolute Path, created on demand

Paths declared in ``config.yaml`` are interpreted relative to the directory
that contains the config file (``base_dir``), so Aegis behaves identically no
matter what the current working directory is.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # PyYAML is the only hard dependency of this module.
    import yaml
except ImportError as exc:  # pragma: no cover - surfaced as a clear error.
    raise ImportError(
        "PyYAML is required to load Aegis configuration. "
        "Install it with `pip install pyyaml`."
    ) from exc


# --------------------------------------------------------------------------- #
# Default values — mirror config.yaml so Aegis still runs if a key is missing.
# --------------------------------------------------------------------------- #
_DEFAULT_DESTRUCTIVE_KEYWORDS: List[str] = [
    "rm -rf",
    "rm -fr",
    "rmdir /s",
    "del /s",
    "del /q",
    "format ",
    "mkfs",
    "fdisk",
    "dd ",
    "diskpart",
    "shutdown",
    "reboot",
    "halt",
    "> /dev/sd",
    "of=/dev/sd",
    ":(){:|:&};:",
    "remove-item -recurse",
    "remove-item -force",
    "format-volume",
    "clear-disk",
    "truncate -s 0",
]


@dataclass(frozen=True)
class OllamaConfig:
    """Connection + sampling settings for the local Ollama server."""

    base_url: str = "http://localhost:11434"
    generate_endpoint: str = "/api/generate"
    model: str = "qwen2.5-coder:7b"
    timeout_seconds: int = 120
    temperature: float = 0.2
    max_tokens: int = 8192

    @property
    def generate_url(self) -> str:
        """Fully-qualified generate URL (base + endpoint, de-duplicated slashes)."""
        return f"{self.base_url.rstrip('/')}/{self.generate_endpoint.lstrip('/')}"

    @property
    def tags_url(self) -> str:
        """URL of Ollama's model-listing endpoint (used for health checks)."""
        return f"{self.base_url.rstrip('/')}/api/tags"


@dataclass(frozen=True)
class ExecutorConfig:
    """Sandbox execution limits for :mod:`core.executor`."""

    timeout_seconds: int = 30
    max_correction_attempts: int = 3
    temp_dir: Optional[str] = None
    python_executable: Optional[str] = None
    bash_executable: Optional[str] = None


@dataclass(frozen=True)
class SecurityConfig:
    """Human-in-the-loop guard settings for destructive commands."""

    require_approval: bool = True
    auto_approve: bool = False
    destructive_keywords: List[str] = field(
        default_factory=lambda: list(_DEFAULT_DESTRUCTIVE_KEYWORDS)
    )


@dataclass(frozen=True)
class PathsConfig:
    """Raw (possibly relative) path strings from ``config.yaml``."""

    tools_dir: str = "tools"
    memory_file: str = "memory/tools_index.json"
    log_file: str = "logs/aegis.log"
    session_log_file: str = "memory/session_log.json"
    digest_dir: str = "memory/digests"
    tool_versions_dir: str = "memory/tool_versions"
    experience_file: str = "memory/experiences.json"


@dataclass(frozen=True)
class FreeLLMAPIConfig:
    """Connection settings for the local FreeLLMAPI proxy."""

    base_url: str = "http://localhost:3001/v1"
    model: str = "auto"
    api_key: str = ""


@dataclass(frozen=True)
class ZeroGPUConfig:
    """Connection settings for the ZeroGPU cloud API."""

    base_url: str = "https://api.zerogpu.ai/v1"
    model: str = "gpt-oss-120b"
    api_key: str = ""
    project_id: str = ""


@dataclass(frozen=True)
class Config:
    """Fully-resolved Aegis configuration.

    Instances are immutable. Construct via :meth:`load`, never directly, so that
    defaulting and path resolution are applied consistently.
    """

    ollama: OllamaConfig
    executor: ExecutorConfig
    security: SecurityConfig
    paths: PathsConfig
    log_level: str
    base_dir: Path
    freellmapi: FreeLLMAPIConfig = field(default_factory=FreeLLMAPIConfig)
    zerogpu: ZeroGPUConfig = field(default_factory=ZeroGPUConfig)

    # ---- path helpers ---------------------------------------------------- #
    def _resolve(self, raw: str) -> Path:
        """Resolve *raw* against ``base_dir`` unless it is already absolute."""
        p = Path(raw)
        return p if p.is_absolute() else (self.base_dir / p)

    def tools_path(self, create: bool = True) -> Path:
        """Absolute path to the tools directory (created when *create*)."""
        p = self._resolve(self.paths.tools_dir)
        if create:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def memory_path(self, create_parent: bool = True) -> Path:
        """Absolute path to the memory index file (its parent is created)."""
        p = self._resolve(self.paths.memory_file)
        if create_parent:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def log_path(self, create_parent: bool = True) -> Path:
        """Absolute path to the log file (its parent directory is created)."""
        p = self._resolve(self.paths.log_file)
        if create_parent:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def session_log_path(self, create_parent: bool = True) -> Path:
        """Absolute path to the session log file."""
        p = self._resolve(self.paths.session_log_file)
        if create_parent:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def digest_dir_path(self, create: bool = True) -> Path:
        """Absolute path to the daily digest directory."""
        p = self._resolve(self.paths.digest_dir)
        if create:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def tool_versions_path(self, create: bool = True) -> Path:
        """Absolute path to the tool versions directory."""
        p = self._resolve(self.paths.tool_versions_dir)
        if create:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def experience_path(self, create_parent: bool = True) -> Path:
        """Absolute path to the experience store file."""
        p = self._resolve(self.paths.experience_file)
        if create_parent:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # ---- loading --------------------------------------------------------- #
    @classmethod
    def load(cls, path: Optional[os.PathLike | str] = None) -> "Config":
        """Load configuration from a YAML file.

        Args:
            path: Explicit path to a ``config.yaml``. When ``None``, Aegis looks
                for ``config.yaml`` next to the package root (one directory above
                this file), then in the current working directory.

        Returns:
            A fully-resolved, immutable :class:`Config`.

        Raises:
            FileNotFoundError: If no config file can be located.
        """
        cfg_path = cls._discover_path(path)
        with open(cfg_path, "r", encoding="utf-8") as fh:
            raw: Dict[str, Any] = yaml.safe_load(fh) or {}

        base_dir = cfg_path.resolve().parent
        return cls.from_dict(raw, base_dir=base_dir)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], base_dir: Path) -> "Config":
        """Build a :class:`Config` from an already-parsed mapping."""
        raw = raw or {}
        ollama_raw = raw.get("ollama", {}) or {}
        exec_raw = raw.get("executor", {}) or {}
        sec_raw = raw.get("security", {}) or {}
        paths_raw = raw.get("paths", {}) or {}
        log_raw = raw.get("logging", {}) or {}
        freellmapi_raw = raw.get("freellmapi", {}) or {}
        zerogpu_raw = raw.get("zerogpu", {}) or {}

        ollama = OllamaConfig(
            base_url=ollama_raw.get("base_url", OllamaConfig.base_url),
            generate_endpoint=ollama_raw.get(
                "generate_endpoint", OllamaConfig.generate_endpoint
            ),
            model=ollama_raw.get("model", OllamaConfig.model),
            timeout_seconds=int(
                ollama_raw.get("timeout_seconds", OllamaConfig.timeout_seconds)
            ),
            temperature=float(
                ollama_raw.get("temperature", OllamaConfig.temperature)
            ),
            max_tokens=int(ollama_raw.get("max_tokens", OllamaConfig.max_tokens)),
        )

        executor = ExecutorConfig(
            timeout_seconds=int(
                exec_raw.get("timeout_seconds", ExecutorConfig.timeout_seconds)
            ),
            max_correction_attempts=int(
                exec_raw.get(
                    "max_correction_attempts",
                    ExecutorConfig.max_correction_attempts,
                )
            ),
            temp_dir=exec_raw.get("temp_dir"),
            python_executable=exec_raw.get("python_executable"),
            bash_executable=exec_raw.get("bash_executable"),
        )

        keywords = sec_raw.get("destructive_keywords")
        security = SecurityConfig(
            require_approval=bool(
                sec_raw.get("require_approval", SecurityConfig.require_approval)
            ),
            auto_approve=bool(
                sec_raw.get("auto_approve", SecurityConfig.auto_approve)
            ),
            destructive_keywords=list(keywords)
            if keywords
            else list(_DEFAULT_DESTRUCTIVE_KEYWORDS),
        )

        paths = PathsConfig(
            tools_dir=paths_raw.get("tools_dir", PathsConfig.tools_dir),
            memory_file=paths_raw.get("memory_file", PathsConfig.memory_file),
            log_file=paths_raw.get("log_file", PathsConfig.log_file),
            session_log_file=paths_raw.get("session_log_file", PathsConfig.session_log_file),
            digest_dir=paths_raw.get("digest_dir", PathsConfig.digest_dir),
            tool_versions_dir=paths_raw.get("tool_versions_dir", PathsConfig.tool_versions_dir),
            experience_file=paths_raw.get("experience_file", PathsConfig.experience_file),
        )

        log_level = str(log_raw.get("level", "INFO")).upper()

        freellmapi = FreeLLMAPIConfig(
            base_url=freellmapi_raw.get("base_url", FreeLLMAPIConfig.base_url),
            model=freellmapi_raw.get("model", FreeLLMAPIConfig.model),
            api_key=freellmapi_raw.get("api_key", FreeLLMAPIConfig.api_key),
        )

        zerogpu = ZeroGPUConfig(
            base_url=zerogpu_raw.get("base_url", ZeroGPUConfig.base_url),
            model=zerogpu_raw.get("model", ZeroGPUConfig.model),
            api_key=zerogpu_raw.get("api_key", ZeroGPUConfig.api_key),
            project_id=zerogpu_raw.get("project_id", ZeroGPUConfig.project_id),
        )

        return cls(
            ollama=ollama,
            executor=executor,
            security=security,
            paths=paths,
            log_level=log_level,
            base_dir=base_dir,
            freellmapi=freellmapi,
            zerogpu=zerogpu,
        )

    @staticmethod
    def _discover_path(path: Optional[os.PathLike | str]) -> Path:
        """Locate a config file, raising a clear error when none is found."""
        candidates: List[Path] = []
        if path is not None:
            candidates.append(Path(path))
        else:
            package_root = Path(__file__).resolve().parent.parent  # aegis/
            candidates.append(package_root / "config.yaml")
            candidates.append(Path.cwd() / "config.yaml")

        for candidate in candidates:
            if candidate.is_file():
                return candidate

        searched = ", ".join(str(c) for c in candidates)
        raise FileNotFoundError(
            f"Could not locate Aegis config.yaml. Searched: {searched}"
        )


def load_config(path: Optional[os.PathLike | str] = None) -> Config:
    """Module-level convenience wrapper around :meth:`Config.load`."""
    return Config.load(path)
