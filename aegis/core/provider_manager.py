"""Provider failover manager for Aegis.

Monitors provider health, auto-starts Ollama as fallback, and switches back
when the primary provider becomes available again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config
from core.providers import (
    BaseProvider,
    GroqProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    VeniceProvider,
    ModelSelection,
    ProviderError,
)

logger = logging.getLogger("aegis.provider_manager")

_FALLBACK_MODELS = ["qwen2.5-coder:3b", "qwen2.5-coder:1.5b", "phi4-mini:latest", "gemma3:1b"]
HEALTH_CHECK_INTERVAL = 30
OLLAMA_STARTUP_TIMEOUT = 15


@dataclass
class ProviderConfig:
    name: str
    provider_type: str
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    priority: int = 0
    enabled: bool = True
    is_fallback: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ProviderConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class ProviderState:
    name: str
    healthy: bool = False
    last_check: float = 0.0
    last_error: Optional[str] = None
    consecutive_failures: int = 0
    ollama_pid: Optional[int] = None


class ProviderManager:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._providers: Dict[str, ProviderConfig] = {}
        self._states: Dict[str, ProviderState] = {}
        self._active_name: Optional[str] = None
        self._active_provider: Optional[BaseProvider] = None
        self._monitor_task: Optional[asyncio.Task] = None
        self._config_path = Path(config.base_dir) / "memory" / "providers.json"
        self._load_config()

    @property
    def _lock(self) -> asyncio.Lock:
        if self.__dict__.get("_lock_instance") is None:
            self.__dict__["_lock_instance"] = asyncio.Lock()
        return self.__dict__["_lock_instance"]

    def _load_config(self) -> None:
        if self._config_path.exists():
            try:
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                for p in data.get("providers", []):
                    pc = ProviderConfig.from_dict(p)
                    self._providers[pc.name] = pc
                    self._states[pc.name] = ProviderState(name=pc.name)
                self._active_name = data.get("active")
            except Exception as exc:
                logger.warning("Failed to load provider config: %s", exc)
        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        if not self._providers:
            selection = ModelSelection.load(self.config.base_dir)
            if selection:
                if selection.provider == "groq":
                    api_key = selection.api_key
                    if not api_key:
                        api_keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
                        if api_keys_path.exists():
                            try:
                                keys = json.loads(api_keys_path.read_text(encoding="utf-8"))
                                api_key = keys.get("groq", {}).get("api_key")
                            except Exception:
                                pass
                    self._providers["groq"] = ProviderConfig(
                        name="groq", provider_type="groq", api_key=api_key,
                        model=selection.model or "openai/gpt-oss-120b", priority=0,
                    )
                else:
                    self._providers["ollama"] = ProviderConfig(
                        name="ollama", provider_type="ollama",
                        base_url=selection.base_url or self.config.ollama.base_url,
                        model=selection.model or self.config.ollama.model, priority=0,
                    )
            else:
                self._providers["ollama"] = ProviderConfig(
                    name="ollama", provider_type="ollama",
                    base_url=self.config.ollama.base_url,
                    model=self.config.ollama.model, priority=0,
                )
            if "ollama" not in self._providers:
                self._providers["ollama"] = ProviderConfig(
                    name="ollama", provider_type="ollama",
                    base_url=self.config.ollama.base_url,
                    model=self.config.ollama.model, priority=10, is_fallback=True,
                )
            self._states = {name: ProviderState(name=name) for name in self._providers}
        if not self._active_name:
            sorted_p = sorted(self._providers.values(), key=lambda p: p.priority)
            self._active_name = sorted_p[0].name if sorted_p else "ollama"

    def _save_config(self) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "providers": [p.to_dict() for p in self._providers.values()],
            "active": self._active_name,
        }
        self._config_path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")

    def add_provider(self, pc: ProviderConfig) -> None:
        self._providers[pc.name] = pc
        if pc.name not in self._states:
            self._states[pc.name] = ProviderState(name=pc.name)
        self._save_config()

    def remove_provider(self, name: str) -> bool:
        if name in self._providers:
            del self._providers[name]
            self._states.pop(name, None)
            if self._active_name == name:
                self._active_name = next(iter(self._providers), None)
            self._save_config()
            return True
        return False

    def list_providers(self) -> List[Dict[str, Any]]:
        result = []
        for name, pc in sorted(self._providers.items(), key=lambda x: x[1].priority):
            state = self._states.get(name, ProviderState(name=name))
            result.append({
                **pc.to_dict(),
                "healthy": state.healthy,
                "last_check": state.last_check,
                "last_error": state.last_error,
                "consecutive_failures": state.consecutive_failures,
                "is_active": name == self._active_name,
            })
        return result

    def set_active(self, name: str) -> bool:
        if name not in self._providers:
            # Try to register the provider from saved API keys
            self._register_from_saved_keys(name)
        if name in self._providers:
            self._active_name = name
            self._active_provider = None
            self._save_config()
            return True
        return False

    def _register_from_saved_keys(self, name: str) -> None:
        """Register a provider from saved API keys if not already registered."""
        if name in self._providers:
            return
        api_keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
        if not api_keys_path.exists():
            return
        try:
            keys = json.loads(api_keys_path.read_text(encoding="utf-8"))
            if name not in keys:
                return
            entry = keys[name]
            key = entry.get("api_key", "")
            model = entry.get("model", "")
            base_url = entry.get("base_url", "")
            type_map = {
                "groq": "groq",
                "openai": "openai",
                "anthropic": "openai",
                "deepseek": "openai",
                "openrouter": "openai",
                "together": "openai",
                "bigpickle": "openai",
                "venice": "venice",
                "custom": "openai",
            }
            ptype = type_map.get(name, "openai")
            priority = {"groq": 0, "deepseek": 0, "openrouter": 0, "together": 0, "bigpickle": 0, "openai": 0, "anthropic": 0, "custom": 0, "venice": 2}.get(name, 5)
            pc = ProviderConfig(
                name=name,
                provider_type=ptype,
                base_url=base_url or None,
                api_key=key or None,
                model=model or None,
                priority=priority,
                enabled=True,
                is_fallback=(name == "ollama"),
            )
            self._providers[name] = pc
            if name not in self._states:
                self._states[name] = ProviderState(name=name)
            self._save_config()
        except Exception as exc:
            logger.warning("Failed to auto-register provider %s: %s", name, exc)

    def get_active_name(self) -> str:
        return self._active_name or "ollama"

    def get_active_config(self) -> Optional[ProviderConfig]:
        return self._providers.get(self._active_name or "ollama")

    async def auto_start_ollama(self) -> bool:
        """Public method to try starting Ollama. Returns True if running after attempt."""
        started = await self._try_start_ollama()
        if started:
            self._ensure_ollama_fallback()
        return started

    def _ensure_ollama_fallback(self) -> None:
        """Ensure Ollama is registered as a fallback provider."""
        if "ollama" not in self._providers:
            self._providers["ollama"] = ProviderConfig(
                name="ollama", provider_type="ollama",
                base_url=self.config.ollama.base_url,
                model=self.config.ollama.model, priority=10, is_fallback=True,
            )
            self._states["ollama"] = ProviderState(name="ollama")
            self._save_config()

    async def _try_start_ollama(self) -> bool:
        provider = self._providers.get("ollama")
        if not provider:
            return False
        state = self._states.get("ollama", ProviderState(name="ollama"))
        try:
            import aiohttp
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get(f"{provider.base_url}/api/tags") as resp:
                    if resp.status == 200:
                        return True
        except Exception:
            pass
        logger.info("Starting Ollama server...")
        try:
            flags = 0x08000008 if os.name == "nt" else 0
            proc = subprocess.Popen(
                ["ollama", "serve"],
                creationflags=flags if os.name == "nt" else 0,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            state.ollama_pid = proc.pid
            import aiohttp
            for _ in range(OLLAMA_STARTUP_TIMEOUT):
                await asyncio.sleep(1)
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
                        async with session.get(f"{provider.base_url}/api/tags") as resp:
                            if resp.status == 200:
                                logger.info("Ollama started (PID=%s)", proc.pid)
                                return True
                except Exception:
                    pass
            return False
        except FileNotFoundError:
            logger.warning("ollama command not found on PATH")
            return False
        except Exception as exc:
            logger.warning("Failed to start Ollama: %s", exc)
            return False

    async def _ensure_fallback_model(self) -> Optional[str]:
        provider = self._providers.get("ollama")
        if not provider:
            return None
        base_url = provider.base_url or self.config.ollama.base_url
        try:
            import aiohttp
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(f"{base_url}/api/tags") as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    models = [m.get("name", "") for m in data.get("models", [])]
        except Exception:
            return None
        if not models:
            model_to_pull = _FALLBACK_MODELS[-1]
        else:
            for fm in _FALLBACK_MODELS:
                for existing in models:
                    if fm in existing:
                        return existing
            return models[0] if models else None
        logger.info("Pulling fallback model: %s", model_to_pull)
        try:
            proc = subprocess.run(
                ["ollama", "pull", model_to_pull],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode == 0:
                return model_to_pull
        except Exception as exc:
            logger.warning("Failed to pull model: %s", exc)
        return None

    def _build_provider(self, pc: ProviderConfig) -> Optional[BaseProvider]:
        timeout = self.config.ollama.timeout_seconds
        temperature = self.config.ollama.temperature
        max_tokens = self.config.ollama.max_tokens
        try:
            if pc.provider_type == "ollama":
                return OllamaProvider(
                    pc.base_url or self.config.ollama.base_url,
                    pc.model or self.config.ollama.model,
                    self.config.ollama.generate_endpoint,
                    timeout, temperature, max_tokens,
                )
            elif pc.provider_type == "groq":
                api_key = pc.api_key
                if not api_key:
                    api_keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
                    if api_keys_path.exists():
                        try:
                            keys = json.loads(api_keys_path.read_text(encoding="utf-8"))
                            api_key = keys.get("groq", {}).get("api_key")
                        except Exception:
                            pass
                if not api_key:
                    return None
                return GroqProvider(api_key, pc.model or "openai/gpt-oss-120b", timeout, temperature, max_tokens)
            elif pc.provider_type == "openai":
                if not pc.base_url:
                    return None
                return OpenAICompatibleProvider(
                    pc.base_url, pc.model or "local-model", pc.api_key,
                    timeout, temperature, max_tokens,
                )
            elif pc.provider_type == "venice":
                api_key = pc.api_key
                if not api_key:
                    api_key = VeniceProvider.load_api_key()
                if not api_key:
                    api_keys_path = Path(self.config.base_dir) / "memory" / "api_keys.json"
                    if api_keys_path.exists():
                        try:
                            keys = json.loads(api_keys_path.read_text(encoding="utf-8"))
                            api_key = keys.get("venice", {}).get("api_key")
                        except Exception:
                            pass
                if not api_key:
                    return None
                return VeniceProvider(
                    pc.base_url or VeniceProvider.DEFAULT_BASE_URL,
                    pc.model or VeniceProvider.DEFAULT_MODEL,
                    api_key, timeout, temperature, max_tokens,
                )
        except Exception as exc:
            logger.warning("Failed to build provider %s: %s", pc.name, exc)
        return None

    async def _check_health(self, name: str) -> bool:
        pc = self._providers.get(name)
        if not pc or not pc.enabled:
            return False
        if name == "ollama" and pc.is_fallback:
            if not await self._try_start_ollama():
                return False
        provider = self._build_provider(pc)
        if not provider:
            return False
        try:
            return await provider.health()
        except Exception:
            return False

    async def _do_failover(self) -> None:
        async with self._lock:
            if self._active_name and self._active_name in self._providers:
                state = self._states.get(self._active_name, ProviderState(name=self._active_name))
                healthy = await self._check_health(self._active_name)
                state.healthy = healthy
                state.last_check = time.time()
                if healthy:
                    state.consecutive_failures = 0
                    state.last_error = None
                    pc = self._providers.get(self._active_name)
                    if pc and pc.is_fallback:
                        await self._try_recover_primary()
                    return
                state.consecutive_failures += 1
                state.last_error = "Health check failed"
                if state.consecutive_failures >= 2:
                    await self._switch_to_fallback()

    async def _switch_to_fallback(self) -> None:
        for name, pc in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if name == self._active_name or not pc.enabled:
                continue
            state = self._states.get(name, ProviderState(name=name))
            if not state.healthy:
                healthy = await self._check_health(name)
                state.healthy = healthy
                state.last_check = time.time()
                if not healthy:
                    continue
            logger.warning("Failing over from %s to %s", self._active_name, name)
            self._active_name = name
            self._active_provider = None
            self._save_config()
            return
        logger.warning("No healthy fallback provider available")

    async def _try_recover_primary(self) -> None:
        sorted_p = sorted(self._providers.values(), key=lambda p: p.priority)
        for pc in sorted_p:
            if pc.name == self._active_name or not pc.enabled or pc.is_fallback:
                continue
            state = self._states.get(pc.name, ProviderState(name=pc.name))
            if not state.healthy:
                healthy = await self._check_health(pc.name)
                state.healthy = healthy
                state.last_check = time.time()
                if not healthy:
                    continue
            logger.info("Recovering primary provider: %s", pc.name)
            self._active_name = pc.name
            self._active_provider = None
            self._save_config()
            return

    async def get_active_provider(self) -> BaseProvider:
        if self._active_provider and self._active_name:
            return self._active_provider
        pc = self._providers.get(self._active_name or "ollama")
        if not pc:
            pc = ProviderConfig(name="ollama", provider_type="ollama",
                                base_url=self.config.ollama.base_url,
                                model=self.config.ollama.model)
        provider = self._build_provider(pc)
        if not provider:
            raise ProviderError(f"Cannot build provider for {pc.name}")
        self._active_provider = provider
        return provider

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        pc = self._providers.get(self._active_name or "ollama")
        if not pc or not pc.enabled:
            raise ProviderError(f"Provider '{self._active_name}' not available")
        provider = self._build_provider(pc)
        if not provider:
            raise ProviderError(f"Cannot build provider for {pc.name}")
        try:
            return await provider.generate(prompt, system)
        except Exception as exc:
            raise ProviderError(f"Provider {pc.name} failed: {exc}")

    async def generate_stream(self, prompt: str, system: Optional[str] = None):
        """Yield (event_type, content) from active provider. Does NOT auto-switch."""
        pc = self._providers.get(self._active_name or "ollama")
        if not pc or not pc.enabled:
            yield ("error", f"Provider '{self._active_name}' not available")
            return
        provider = self._build_provider(pc)
        if not provider:
            yield ("error", f"Cannot build provider for {pc.name}")
            return
        try:
            if hasattr(provider, 'generate_stream'):
                async for item in provider.generate_stream(prompt, system):
                    yield item
            else:
                result = await provider.generate(prompt, system)
                yield ("token", result)
        except Exception as exc:
            yield ("error", f"Provider {pc.name} failed: {exc}")

    async def health(self) -> bool:
        return await self._check_health(self._active_name or "ollama")

    def start_monitor(self) -> None:
        if self._monitor_task and not self._monitor_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._monitor_task = loop.create_task(self._monitor_loop())
        except RuntimeError:
            pass

    async def _monitor_loop(self) -> None:
        while True:
            await asyncio.sleep(HEALTH_CHECK_INTERVAL)
            try:
                await self._do_failover()
            except Exception as exc:
                logger.debug("Monitor error: %s", exc)

    def stop_monitor(self) -> None:
        if self._monitor_task:
            self._monitor_task.cancel()
            self._monitor_task = None
