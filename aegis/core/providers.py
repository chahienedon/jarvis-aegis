"""Local LLM providers for Aegis (offline-first, pluggable backends).

Aegis defaults to a local **Ollama** server, but you can point it at any model
you have installed locally:

* :class:`OllamaProvider` — any model in your local Ollama (``ollama list``).
* :class:`OpenAICompatibleProvider` — any local OpenAI-compatible server
  (LM Studio, llama.cpp ``server``, vLLM, LocalAI, …) exposing ``/v1``.

The active backend and model are chosen at runtime via a small selection file
(``memory/model.json``) written by ``aegis model ...`` — so switching models
never touches ``config.yaml``. To honour Aegis's offline-first principle, a
non-local endpoint is rejected: the server host must be loopback or a private
address.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import socket
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from core.config import Config

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

try:
    import aiohttp

    AIOHTTP_AVAILABLE = True
except ImportError:  # pragma: no cover - environment dependent
    aiohttp = None  # type: ignore
    AIOHTTP_AVAILABLE = False

logger = logging.getLogger("aegis.providers")

PROVIDERS = ("ollama", "openai", "groq", "duri", "freellmapi", "zerogpu", "venice")


class ProviderError(Exception):
    """Raised when a provider cannot fulfil a request."""


def is_local_host(url: str) -> bool:
    """True if *url*'s host is loopback or a private/LAN address.

    Enforces Aegis's offline-first stance: public/internet endpoints are not
    allowed. ``localhost`` and ``*.local`` are accepted; IP literals are checked
    for loopback/private; other hostnames are resolved locally and checked.
    """
    host = (urlparse(url).hostname or "").strip().lower()
    if not host:
        return False
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        try:  # a hostname — resolve locally and re-check
            ip = ipaddress.ip_address(socket.gethostbyname(host))
            return ip.is_loopback or ip.is_private
        except Exception:
            return False


# --------------------------------------------------------------------------- #
# Runtime model selection (memory/model.json)
# --------------------------------------------------------------------------- #
@dataclass
class ModelSelection:
    """Operator's runtime backend/model choice, layered over config defaults."""

    provider: str = "ollama"
    model: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    project_id: Optional[str] = None

    @staticmethod
    def path_for(base_dir) -> Path:
        return Path(base_dir) / "memory" / "model.json"

    @classmethod
    def load(cls, base_dir) -> "Optional[ModelSelection]":
        """Load the selection override, or None if none is set."""
        path = cls.path_for(base_dir)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                provider=str(data.get("provider", "ollama")),
                model=data.get("model"),
                base_url=data.get("base_url"),
                api_key=data.get("api_key"),
                project_id=data.get("project_id"),
            )
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read model selection (%s); using defaults.", exc)
            return None

    def save(self, base_dir) -> None:
        """Persist the selection atomically."""
        path = self.path_for(base_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, indent=2)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:  # pragma: no cover
                    pass

    @staticmethod
    def clear(base_dir) -> bool:
        """Delete the selection override (revert to config defaults)."""
        path = ModelSelection.path_for(base_dir)
        if path.exists():
            path.unlink()
            return True
        return False


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
class BaseProvider(ABC):
    """Common interface every LLM backend implements."""

    provider_name: str = "base"

    def __init__(
        self, base_url: str, model: str, timeout: int, temperature: float, max_tokens: int
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = max(1, int(timeout))
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)

    def describe(self) -> str:
        return f"{self.provider_name} · model={self.model} · {self.base_url}"

    def _require_aiohttp(self) -> None:
        if not AIOHTTP_AVAILABLE:
            raise ProviderError(
                "aiohttp is required to reach a local model but is not installed. "
                "Install it with `pip install aiohttp`."
            )

    @abstractmethod
    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        """Return the model's text completion for *prompt*."""

    @abstractmethod
    async def health(self) -> bool:
        """True if the backend is reachable."""

    @abstractmethod
    async def list_models(self) -> List[str]:
        """Return the names of models installed/served locally."""


class OllamaProvider(BaseProvider):
    """Talks to a local Ollama server (``/api/generate`` + ``/api/tags``)."""

    provider_name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        generate_endpoint: str,
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(base_url, model, timeout, temperature, max_tokens)
        self.generate_endpoint = generate_endpoint

    @property
    def generate_url(self) -> str:
        return f"{self.base_url}/{self.generate_endpoint.lstrip('/')}"

    @property
    def tags_url(self) -> str:
        return f"{self.base_url}/api/tags"

    async def health(self) -> bool:
        if not AIOHTTP_AVAILABLE:
            return False
        timeout = aiohttp.ClientTimeout(total=min(10, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(self.tags_url) as resp:
                    return resp.status == 200
        except Exception as exc:  # noqa: BLE001 - health never raises
            logger.warning("Ollama unreachable at %s: %s", self.tags_url, exc)
            return False

    async def list_models(self) -> List[str]:
        self._require_aiohttp()
        timeout = aiohttp.ClientTimeout(total=min(15, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(self.tags_url) as resp:
                    if resp.status != 200:
                        raise ProviderError(
                            f"Ollama returned HTTP {resp.status} from {self.tags_url}."
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                f"Could not list Ollama models at {self.tags_url} ({exc}). "
                "Is `ollama serve` running?"
            ) from exc
        return [m.get("name", "") for m in (data or {}).get("models", []) if m.get("name")]

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        self._require_aiohttp()
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "num_predict": self.max_tokens,
            },
        }
        if system:
            payload["system"] = system
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(self.generate_url, json=payload) as resp:
                    if resp.status != 200:
                        body = await resp.text()
                        raise ProviderError(
                            f"Ollama returned HTTP {resp.status} from "
                            f"{self.generate_url}: {body[:500]}"
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                f"Could not reach the local Ollama server at {self.generate_url}. "
                "Start it with `ollama serve` and pull the model with "
                f"`ollama pull {self.model}`. ({exc})"
            ) from exc
        text = (data or {}).get("response")
        if not isinstance(text, str):
            raise ProviderError("Ollama response had no 'response' text field.")
        return text

    async def generate_stream(self, prompt: str, system: Optional[str] = None):
        """Yield (event_type, content) tuples from Ollama streaming API.
        
        event_type is 'token' for text tokens or 'error' on failure.
        """
        self._require_aiohttp()
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": True,
            "options": {
                "temperature": self.temperature,
                "num_predict": self.max_tokens,
            },
        }
        if system:
            payload["system"] = system
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(self.generate_url, json=payload) as resp:
                    if resp.status != 200:
                        body = await resp.text()
                        yield ("error", f"Ollama returned HTTP {resp.status}: {body[:200]}")
                        return
                    while True:
                        line = await resp.content.readline()
                        if not line:
                            break
                        text = line.decode("utf-8").strip()
                        if not text:
                            continue
                        try:
                            data = json.loads(text)
                        except json.JSONDecodeError:
                            continue
                        chunk = data.get("response", "")
                        if chunk:
                            yield ("token", chunk)
                        if data.get("done", False):
                            break
        except Exception as exc:
            yield ("error", str(exc))


class OpenAICompatibleProvider(BaseProvider):
    """Talks to a local OpenAI-compatible server (``/v1/chat/completions``).

    Works with LM Studio, llama.cpp ``server``, vLLM, LocalAI and similar. The
    ``base_url`` should include the API root (e.g. ``http://localhost:1234/v1``).
    """

    provider_name = "openai"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: Optional[str],
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(base_url, model, timeout, temperature, max_tokens)
        self.api_key = api_key

    def _headers(self) -> dict:
        # Local servers usually ignore the key, but many accept any bearer token.
        return {"Authorization": f"Bearer {self.api_key or 'local'}"}

    async def health(self) -> bool:
        if not AIOHTTP_AVAILABLE:
            return False
        timeout = aiohttp.ClientTimeout(total=min(10, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"{self.base_url}/models", headers=self._headers()
                ) as resp:
                    return resp.status == 200
        except Exception as exc:  # noqa: BLE001
            logger.warning("OpenAI-compatible server unreachable: %s", exc)
            return False

    async def list_models(self) -> List[str]:
        self._require_aiohttp()
        timeout = aiohttp.ClientTimeout(total=min(15, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"{self.base_url}/models", headers=self._headers()
                ) as resp:
                    if resp.status != 200:
                        raise ProviderError(
                            f"Server returned HTTP {resp.status} from {self.base_url}/models."
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                f"Could not list models at {self.base_url}/models ({exc})."
            ) from exc
        return [m.get("id", "") for m in (data or {}).get("data", []) if m.get("id")]

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        self._require_aiohttp()
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    if resp.status != 200:
                        body = await resp.text()
                        raise ProviderError(
                            f"Server returned HTTP {resp.status} from "
                            f"{self.base_url}/chat/completions: {body[:500]}"
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(
                f"Could not reach the local model server at {self.base_url}. "
                f"Make sure it is running and serving '{self.model}'. ({exc})"
            ) from exc
        try:
            msg = data["choices"][0]["message"]
            content = msg.get("content")
            if not content:
                reasoning = msg.get("reasoning", "")
                if reasoning:
                    content = reasoning
                else:
                    content = msg.get("refusal", "") or str(msg)
            return content
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                "Server response did not contain choices[0].message.content."
            ) from exc


class GroqProvider(BaseProvider):
    """Talks to Groq cloud API using the official Groq Python SDK.

    Groq provides fast inference for open-source models like Llama, Mixtral, etc.
    Requires an API key from https://console.groq.com
    """

    provider_name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__("https://api.groq.com/openai/v1", model, timeout, temperature, max_tokens)
        self.api_key = api_key

    async def health(self) -> bool:
        try:
            from groq import Groq
            client = Groq(api_key=self.api_key)
            # Simple test - try to list models
            import asyncio
            def _check():
                try:
                    client.models.list()
                    return True
                except Exception:
                    return False
            return await asyncio.to_thread(_check)
        except Exception as exc:
            logger.warning("Groq API unreachable: %s", exc)
            return False

    async def list_models(self) -> List[str]:
        try:
            from groq import Groq
            client = Groq(api_key=self.api_key)
            import asyncio
            def _list():
                models = client.models.list()
                return [m.id for m in models.data]
            return await asyncio.to_thread(_list)
        except Exception as exc:
            raise ProviderError(f"Could not list Groq models ({exc}).") from exc

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        try:
            from groq import Groq
            client = Groq(api_key=self.api_key)
            
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            
            import asyncio
            def _generate():
                completion = client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    stream=False,
                )
                msg = completion.choices[0].message
                content = msg.content
                if not content and hasattr(msg, 'reasoning'):
                    content = msg.reasoning
                return content or ""
            
            return await asyncio.to_thread(_generate)
        except Exception as exc:
            raise ProviderError(
                f"Could not reach Groq API ({exc}). "
                "Check your API key and network connection."
            ) from exc

    async def generate_stream(self, prompt: str, system: Optional[str] = None):
        """Yield (event_type, content) tuples. event_type is 'thinking' or 'token'."""
        try:
            from groq import Groq
            client = Groq(api_key=self.api_key)
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            import asyncio
            def _stream():
                completion = client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    stream=True,
                )
                for chunk in completion:
                    delta = chunk.choices[0].delta if chunk.choices else None
                    if delta and delta.content:
                        yield ("token", delta.content)
            loop = asyncio.get_running_loop()
            gen = _stream()
            while True:
                try:
                    item = await loop.run_in_executor(None, lambda: next(gen))
                    yield item
                except StopIteration:
                    break
        except Exception as exc:
            yield ("error", str(exc))


class FreeLLMAPIProvider(OpenAICompatibleProvider):
    """Talks to a local FreeLLMAPI proxy (``/v1/chat/completions``).

    FreeLLMAPI aggregates free tiers from 28+ LLM providers behind a single
    OpenAI-compatible endpoint. By default it runs on ``http://localhost:3001/v1``.
    The unified API key (``freellmapi-*``) is used for authentication.
    """

    provider_name = "freellmapi"

    DEFAULT_BASE_URL = "http://localhost:3001/v1"
    DEFAULT_MODEL = "auto"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: Optional[str],
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(base_url, model, api_key, timeout, temperature, max_tokens)

    def describe(self) -> str:
        return f"freellmapi · model={self.model} · {self.base_url}"

    async def health(self) -> bool:
        if not AIOHTTP_AVAILABLE:
            return False
        timeout = aiohttp.ClientTimeout(total=min(10, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"{self.base_url}/models", headers=self._headers()
                ) as resp:
                    return resp.status == 200
        except Exception as exc:
            logger.warning("FreeLLMAPI server unreachable at %s: %s", self.base_url, exc)
            return False

    async def list_models(self) -> List[str]:
        self._require_aiohttp()
        timeout = aiohttp.ClientTimeout(total=min(15, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    f"{self.base_url}/models", headers=self._headers()
                ) as resp:
                    if resp.status != 200:
                        raise ProviderError(
                            f"FreeLLMAPI returned HTTP {resp.status} from {self.base_url}/models."
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                f"Could not list models at {self.base_url}/models ({exc})."
            ) from exc
        return [m.get("id", "") for m in (data or {}).get("data", []) if m.get("id")]


class VeniceProvider(OpenAICompatibleProvider):
    """Talks to Venice AI cloud API (``https://api.venice.ai/api/v1``).

    Venice is an OpenAI-compatible provider focused on privacy and uncensored
    inference.  The API key is read from the ``VENICE_API_KEY`` environment
    variable (populated from the project ``.env`` file via ``python-dotenv``).
    """

    provider_name = "venice"

    DEFAULT_BASE_URL = "https://api.venice.ai/api/v1"
    DEFAULT_MODEL = "zai-org-glm-5-2"
    ENV_KEY = "VENICE_API_KEY"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(base_url, model, api_key, timeout, temperature, max_tokens)

    def describe(self) -> str:
        return f"venice · model={self.model} · {self.base_url}"

    @classmethod
    def load_api_key(cls) -> Optional[str]:
        """Read the API key from environment (populated by .env)."""
        return os.environ.get(cls.ENV_KEY) or None


class ZeroGPUProvider(BaseProvider):
    """Talks to the ZeroGPU cloud API (``https://api.zerogpu.ai/v1``).

    ZeroGPU provides low-cost inference for small/nano models via an
    OpenAI-compatible ``/v1/chat/completions`` endpoint. Authentication uses
    custom ``x-api-key`` and ``x-project-id`` headers instead of Bearer tokens.
    """

    provider_name = "zerogpu"

    DEFAULT_BASE_URL = "https://api.zerogpu.ai/v1"
    DEFAULT_MODEL = "gpt-oss-120b"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        project_id: str,
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(base_url, model, timeout, temperature, max_tokens)
        self.api_key = api_key
        self.project_id = project_id

    def describe(self) -> str:
        return f"zerogpu · model={self.model} · {self.base_url}"

    def _headers(self) -> dict:
        headers = {"x-api-key": self.api_key}
        if self.project_id:
            headers["x-project-id"] = self.project_id
        return headers

    async def health(self) -> bool:
        if not AIOHTTP_AVAILABLE:
            return False
        timeout = aiohttp.ClientTimeout(total=min(15, self.timeout))
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                # ZeroGPU has no /models endpoint; send a minimal chat request
                # to verify auth and reachability.
                payload = {
                    "model": self.model,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                    "stream": False,
                }
                async with session.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    # 200 = OK, 402 = valid but out of quota, 420 = rate limited
                    # All three mean the API is reachable and the key is valid.
                    return resp.status in (200, 402, 420)
        except Exception as exc:
            logger.warning("ZeroGPU API unreachable at %s: %s", self.base_url, exc)
            return False

    async def list_models(self) -> List[str]:
        # ZeroGPU doesn't expose a /models endpoint; return known models.
        return [
            "gpt-oss-120b",
            "qwen3-30b-a3b-fp8",
            "llama-3.1-8b-instruct-fast",
            "LFM2.5-1.2B-Thinking",
            "LFM2.5-1.2B-Instruct",
            "deberta-v3-small",
            "gliner2-base-v1",
            "gliner-multi-pii-v1",
            "zlm-v1-followup-questions-edge",
            "zlm-v1-iab-classify-edge",
            "zlm-v2-iab-classify-edge-enriched",
            "zlm-v1-iab-domain-classifier",
        ]

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        self._require_aiohttp()
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=self._headers(),
                ) as resp:
                    if resp.status != 200:
                        body = await resp.text()
                        raise ProviderError(
                            f"ZeroGPU returned HTTP {resp.status} from "
                            f"{self.base_url}/chat/completions: {body[:500]}"
                        )
                    data = await resp.json()
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                f"Could not reach ZeroGPU API at {self.base_url}. ({exc})"
            ) from exc
        try:
            msg = data["choices"][0]["message"]
            content = msg.get("content")
            if not content:
                reasoning = msg.get("reasoning", "")
                if reasoning:
                    content = reasoning
                else:
                    content = msg.get("refusal", "") or str(msg)
            return content
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                "ZeroGPU response did not contain choices[0].message.content."
            ) from exc


def _to_wsl_path(win_path: str) -> str:
    """Translate a Windows path (``D:\\x``) to a WSL path (``/mnt/d/x``)."""
    p = win_path.replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        return f"/mnt/{p[0].lower()}{p[2:]}"
    return p


class DuriProvider(BaseProvider):
    """Runs the local pure-C **duri** engine (Llama-3-8B, disk-streaming).

    ``duri`` is a Linux binary; on Windows it runs through **WSL2**. Using it as
    Aegis's brain requires: WSL2 installed, the engine built (``make``/``setup.sh``),
    and a prepared ``.duri`` model (~4.7 GB int4, downloaded/converted by the duri
    project's ``setup.sh``). Aegis only switches to this backend when
    :meth:`health` confirms it is actually runnable and a model is wired.

    Prompts are wrapped in the Llama-3 chat template and passed to
    ``duri8b run``; the engine writes the completion to stdout and diagnostics to
    stderr, so stdout is captured as the response.
    """

    provider_name = "duri"

    def __init__(
        self,
        project_dir: str,
        model: Optional[str],
        timeout: int,
        temperature: float,
        max_tokens: int,
    ) -> None:
        super().__init__(
            project_dir, model or "duri-llama3-8b", timeout, temperature, max_tokens
        )
        self.project_dir = project_dir  # path to the duri repo (Windows or POSIX)
        self.model_path = model  # optional WSL path to the .duri model file

    def describe(self) -> str:
        return f"duri · Llama-3-8B (streaming C engine) · dir={self.project_dir}"

    def _launcher_cmd(self, inner: str, *args: str) -> List[str]:
        """Build argv running a bash snippet in the duri project directory.

        ``inner`` references positional args ``$1`` (the project dir), then ``$2``,
        ``$3`` … from *args — so prompts never pass through shell quoting. Runs via
        WSL on Windows, directly on POSIX.
        """
        posix_dir = _to_wsl_path(self.project_dir) if os.name == "nt" else self.project_dir
        script = f'cd "$1" && {inner}'
        base = ["bash", "-lc", script, "aegis", posix_dir, *args]
        return (["wsl.exe", "-e"] + base) if os.name == "nt" else base

    def _run(self, cmd: List[str], timeout: int) -> "subprocess.CompletedProcess":
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    async def health(self) -> bool:
        import asyncio as _asyncio

        def _check() -> bool:
            try:
                cmd = self._launcher_cmd('DURI_MODEL="$2" ./duri8b where', self.model_path or "")
                proc = self._run(cmd, min(25, self.timeout))
                out = (proc.stdout or "") + (proc.stderr or "")
                return proc.returncode == 0 and "model:" in out and "<none>" not in out
            except Exception as exc:  # noqa: BLE001 - health never raises
                logger.warning("duri health check failed: %s", exc)
                return False

        return await _asyncio.to_thread(_check)

    async def list_models(self) -> List[str]:
        return [self.model or "duri-llama3-8b"]

    def _chat_prompt(self, prompt: str, system: Optional[str]) -> str:
        sys_block = (
            f"<|start_header_id|>system<|end_header_id|>\n\n{system}<|eot_id|>"
            if system
            else ""
        )
        return (
            "<|begin_of_text|>"
            + sys_block
            + f"<|start_header_id|>user<|end_header_id|>\n\n{prompt}<|eot_id|>"
            + "<|start_header_id|>assistant<|end_header_id|>\n\n"
        )

    async def generate(self, prompt: str, system: Optional[str] = None) -> str:
        import asyncio as _asyncio

        full = self._chat_prompt(prompt, system)
        ntok, temp = str(self.max_tokens), str(self.temperature)

        def _gen() -> str:
            cmd = self._launcher_cmd(
                'DURI_MODEL="$5" exec ./duri8b run "$2" "$3" --temp "$4"',
                full,
                ntok,
                temp,
                self.model_path or "",
            )
            try:
                proc = self._run(cmd, self.timeout)
            except subprocess.TimeoutExpired as exc:
                raise ProviderError(f"duri timed out after {self.timeout}s.") from exc
            except FileNotFoundError as exc:
                raise ProviderError(
                    f"Could not launch duri (is WSL installed and the engine built?): {exc}"
                ) from exc
            if proc.returncode != 0:
                raise ProviderError("duri failed: " + (proc.stderr or "").strip()[:500])
            return (proc.stdout or "").strip()

        text = await _asyncio.to_thread(_gen)
        if not text:
            raise ProviderError("duri produced no output (model not prepared?).")
        return text


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #
def build_provider(
    config: Config, selection: "Optional[ModelSelection]" = None
) -> BaseProvider:
    """Build the active provider from config defaults + an optional selection.

    Args:
        config: Resolved Aegis configuration (supplies Ollama defaults + shared
            generation parameters).
        selection: Explicit override; when ``None`` it is loaded from
            ``memory/model.json`` (falling back to the Ollama default).

    Raises:
        ProviderError: If the selection is invalid (unknown provider, missing or
            non-local base_url for the OpenAI backend).
    """
    if selection is None:
        selection = ModelSelection.load(config.base_dir)
    provider = (selection.provider if selection else "ollama").lower()
    timeout = config.ollama.timeout_seconds
    temperature = config.ollama.temperature
    max_tokens = config.ollama.max_tokens

    if provider == "ollama":
        base_url = (selection.base_url if selection and selection.base_url else config.ollama.base_url)
        model = (selection.model if selection and selection.model else config.ollama.model)
        if not is_local_host(base_url):
            raise ProviderError(
                f"Refusing non-local Ollama endpoint {base_url!r}; Aegis is "
                "offline-first (use a loopback/LAN address)."
            )
        return OllamaProvider(
            base_url, model, config.ollama.generate_endpoint, timeout, temperature, max_tokens
        )

    if provider == "openai":
        if not selection or not selection.base_url:
            raise ProviderError(
                "The 'openai' provider needs a base_url. Set it with "
                "`aegis model provider openai --base-url http://localhost:1234/v1 --model <name>`."
            )
        if not is_local_host(selection.base_url):
            raise ProviderError(
                f"Refusing non-local endpoint {selection.base_url!r}; the model "
                "must be served locally (loopback/LAN)."
            )
        return OpenAICompatibleProvider(
            selection.base_url,
            selection.model or "local-model",
            selection.api_key,
            timeout,
            temperature,
            max_tokens,
        )

    if provider == "groq":
        api_key = selection.api_key if selection else None
        if not api_key:
            # Try to load from API keys file
            api_keys_path = Path(config.base_dir) / "memory" / "api_keys.json"
            if api_keys_path.exists():
                try:
                    import json as _json
                    keys_data = _json.loads(api_keys_path.read_text(encoding="utf-8"))
                    api_key = keys_data.get("groq", {}).get("api_key")
                except Exception:
                    pass
        if not api_key:
            raise ProviderError(
                "The 'groq' provider requires an API key. "
                "Get one from https://console.groq.com and set it in the console UI "
                "or via `aegis model provider groq --api-key <key> --model <model>`."
            )
        model = (selection.model if selection and selection.model else "llama-3.1-8b-instant")
        return GroqProvider(
            api_key=api_key,
            model=model,
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    if provider == "duri":
        if not selection or not selection.base_url:
            raise ProviderError(
                "The 'duri' backend needs the project directory. Set it with "
                "`aegis model provider duri --dir D:\\duri` (after installing WSL2, "
                "building the engine, and preparing the 8B model via duri's setup.sh)."
            )
        return DuriProvider(
            selection.base_url, selection.model, timeout, temperature, max_tokens
        )

    if provider == "freellmapi":
        base_url = (
            selection.base_url
            if selection and selection.base_url
            else getattr(config, "freellmapi", None) and config.freellmapi.base_url
            or FreeLLMAPIProvider.DEFAULT_BASE_URL
        )
        model = (
            selection.model
            if selection and selection.model
            else getattr(config, "freellmapi", None) and config.freellmapi.model
            or FreeLLMAPIProvider.DEFAULT_MODEL
        )
        api_key = selection.api_key if selection else None
        if not api_key:
            api_keys_path = Path(config.base_dir) / "memory" / "api_keys.json"
            if api_keys_path.exists():
                try:
                    import json as _json
                    keys_data = _json.loads(api_keys_path.read_text(encoding="utf-8"))
                    api_key = keys_data.get("freellmapi", {}).get("api_key")
                except Exception:
                    pass
        if not api_key:
            cfg_key = (
                getattr(config, "freellmapi", None) and config.freellmapi.api_key
            )
            if cfg_key:
                api_key = cfg_key
        if not api_key:
            raise ProviderError(
                "The 'freellmapi' provider requires a unified API key. "
                "Get it from the FreeLLMAPI dashboard (Keys page) and set it with "
                "`aegis model provider freellmapi --api-key <key>`."
            )
        return FreeLLMAPIProvider(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    if provider == "zerogpu":
        base_url = (
            selection.base_url
            if selection and selection.base_url
            else getattr(config, "zerogpu", None) and config.zerogpu.base_url
            or ZeroGPUProvider.DEFAULT_BASE_URL
        )
        model = (
            selection.model
            if selection and selection.model
            else getattr(config, "zerogpu", None) and config.zerogpu.model
            or ZeroGPUProvider.DEFAULT_MODEL
        )
        api_key = selection.api_key if selection else None
        project_id = (selection.project_id if selection else None) or None
        if not api_key:
            api_keys_path = Path(config.base_dir) / "memory" / "api_keys.json"
            if api_keys_path.exists():
                try:
                    import json as _json
                    keys_data = _json.loads(api_keys_path.read_text(encoding="utf-8"))
                    zk = keys_data.get("zerogpu", {})
                    api_key = zk.get("api_key")
                    if not project_id:
                        project_id = zk.get("project_id")
                except Exception:
                    pass
        if not api_key:
            cfg_key = getattr(config, "zerogpu", None) and config.zerogpu.api_key
            if cfg_key:
                api_key = cfg_key
        if not project_id:
            cfg_pid = getattr(config, "zerogpu", None) and config.zerogpu.project_id
            if cfg_pid:
                project_id = cfg_pid
        if not api_key:
            raise ProviderError(
                "The 'zerogpu' provider requires an API key. "
                "Get it from https://platform.zerogpu.ai/dashboard and set it with "
                "`aegis model provider zerogpu --api-key <key> [--project-id <uuid>]`."
            )
        return ZeroGPUProvider(
            base_url=base_url,
            model=model,
            api_key=api_key,
            project_id=project_id or "",
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    if provider == "venice":
        base_url = (
            selection.base_url
            if selection and selection.base_url
            else getattr(config, "venice", None) and config.venice.base_url
            or VeniceProvider.DEFAULT_BASE_URL
        )
        model = (
            selection.model
            if selection and selection.model
            else getattr(config, "venice", None) and config.venice.model
            or VeniceProvider.DEFAULT_MODEL
        )
        api_key = selection.api_key if selection else None
        if not api_key:
            api_key = VeniceProvider.load_api_key()
        if not api_key:
            api_keys_path = Path(config.base_dir) / "memory" / "api_keys.json"
            if api_keys_path.exists():
                try:
                    import json as _json
                    keys_data = _json.loads(api_keys_path.read_text(encoding="utf-8"))
                    api_key = keys_data.get("venice", {}).get("api_key")
                except Exception:
                    pass
        if not api_key:
            raise ProviderError(
                "The 'venice' provider requires an API key. "
                "Set VENICE_API_KEY in the project .env file or via "
                "`aegis model provider venice --api-key <key>`."
            )
        return VeniceProvider(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout=timeout,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    raise ProviderError(f"Unknown provider {provider!r}; expected one of {PROVIDERS}.")
