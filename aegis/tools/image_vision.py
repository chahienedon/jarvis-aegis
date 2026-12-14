"""Image understanding tool for Aegis (multimodal LLM-backed).

Provides functions to analyze, describe, and extract text from images using
multimodal models via:

- **Ollama** (local): ``llava``, ``bakllava``, ``moondream``, ``minicpm-v``,
  ``llama3.2-vision``
- **Groq** (cloud): ``llama-3.2-11b-vision-preview``

The provider is chosen automatically based on what's available and configured.

.. note:: For Ollama, pull a vision model first: ``ollama pull llava``
.. note:: For Groq, set an API key: ``aegis model set-groq-key``
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.image_vision")

# Known multimodal model identifiers per provider.
OLLAMA_VISION_MODELS = [
    "llava",
    "llava:7b",
    "llava:13b",
    "bakllava",
    "moondream",
    "minicpm-v",
    "llama3.2-vision",
]

GROQ_VISION_MODELS = [
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
]

# Keywords that identify vision-capable models in any listing.
_VISION_KEYWORDS = [
    "llava",
    "bakllava",
    "moondream",
    "minicpm-v",
    "vision",
]


# --------------------------------------------------------------------------- #
# Provider detection
# --------------------------------------------------------------------------- #
def _detect_provider() -> str:
    """Detect the best available vision provider: ``ollama``, ``groq``, or ``none``."""
    # Check Ollama first (local).
    if _ollama_has_vision_model():
        return "ollama"
    # Check Groq (cloud).
    if _groq_key_available():
        return "groq"
    return "none"


def _ollama_has_vision_model() -> bool:
    """Return True if Ollama is reachable and has a vision model."""
    try:
        import requests

        r = requests.get("http://localhost:11434/api/tags", timeout=3)
        if r.status_code != 200:
            return False
        models = [m.get("name", "") for m in r.json().get("models", [])]
        return any(
            any(kw in m.lower() for kw in _VISION_KEYWORDS) for m in models
        )
    except Exception:
        return False


def _groq_key_available() -> bool:
    """Return True if a Groq API key is configured."""
    try:
        key_path = Path(__import__("os").getcwd()) / "memory" / "model.json"
        if key_path.exists():
            data = json.loads(key_path.read_text(encoding="utf-8"))
            if data.get("provider") == "groq" and data.get("api_key"):
                return True
        keys_path = Path(__import__("os").getcwd()) / "memory" / "api_keys.json"
        if keys_path.exists():
            data = json.loads(keys_path.read_text(encoding="utf-8"))
            if data.get("groq"):
                return True
    except Exception:
        pass
    return False


def _get_groq_api_key() -> Optional[str]:
    """Retrieve the Groq API key from model.json or api_keys.json."""
    cwd = Path(__import__("os").getcwd())
    # Try model.json first.
    try:
        p = cwd / "memory" / "model.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("api_key"):
                return data["api_key"]
    except Exception:
        pass
    # Try api_keys.json.
    try:
        p = cwd / "memory" / "api_keys.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("groq"):
                return data["groq"]
    except Exception:
        pass
    return None


def is_available() -> bool:
    """Return True if any vision provider is available."""
    return _detect_provider() != "none"


def list_vision_models() -> List[str]:
    """List all available vision models across providers."""
    models: List[str] = []
    # Ollama models.
    try:
        import requests

        r = requests.get("http://localhost:11434/api/tags", timeout=3)
        if r.status_code == 200:
            for m in r.json().get("models", []):
                name = m.get("name", "")
                if any(kw in name.lower() for kw in _VISION_KEYWORDS):
                    models.append(f"ollama:{name}")
    except Exception:
        pass
    # Groq models.
    if _groq_key_available():
        for m in GROQ_VISION_MODELS:
            models.append(f"groq:{m}")
    return models


def _image_to_base64(image_path: str) -> str:
    """Read an image file and return its base64 encoding."""
    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")
    return base64.b64encode(path.read_bytes()).decode("utf-8")


def _image_to_data_uri(image_path: str) -> str:
    """Return a data URI for the image (used by Groq/OpenAI vision API)."""
    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")
    ext = path.suffix.lower().lstrip(".")
    mime_map = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                "gif": "image/gif", "webp": "image/webp"}
    mime = mime_map.get(ext, "image/png")
    b64 = base64.b64encode(path.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


# --------------------------------------------------------------------------- #
# Core analysis
# --------------------------------------------------------------------------- #
def analyze_image(
    image_path: str,
    prompt: str = "Describe this image in detail. What do you see?",
    model: Optional[str] = None,
    provider: Optional[str] = None,
    temperature: float = 0.3,
) -> Dict[str, Any]:
    """Analyze an image using a multimodal LLM.

    Args:
        image_path: Path to the image file.
        prompt: The question/instruction about the image.
        model: Model to use (e.g. ``llava``, ``groq:llama-3.2-11b-vision-preview``).
        provider: Force a provider (``ollama`` or ``groq``). Auto-detected if None.
        temperature: Generation temperature.

    Returns:
        Dict with ``description``, ``model``, ``provider``, ``success`` keys.
    """
    try:
        if not Path(image_path).exists():
            return {"success": False, "error": f"Image not found: {image_path}"}

        prov = provider or _detect_provider()
        if prov == "none":
            return {
                "success": False,
                "error": "No vision provider available. Pull an Ollama vision model or set a Groq API key.",
            }

        if prov == "groq":
            return _analyze_with_groq(image_path, prompt, model, temperature)
        else:
            return _analyze_with_ollama(image_path, prompt, model, temperature)

    except Exception as exc:  # noqa: BLE001
        logger.error("Image analysis failed: %s", exc)
        return {"success": False, "error": str(exc)}


def _analyze_with_ollama(
    image_path: str,
    prompt: str,
    model: Optional[str],
    temperature: float,
) -> Dict[str, Any]:
    """Analyze using Ollama's local vision API."""
    import requests

    # Pick a default model if none specified.
    if not model:
        try:
            r = requests.get("http://localhost:11434/api/tags", timeout=3)
            if r.status_code == 200:
                for m in r.json().get("models", []):
                    name = m.get("name", "")
                    if any(kw in name.lower() for kw in _VISION_KEYWORDS):
                        model = name
                        break
        except Exception:
            pass
    model = model or "llava"

    img_b64 = _image_to_base64(image_path)
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [img_b64],
        "stream": False,
        "options": {"temperature": temperature},
    }

    r = requests.post("http://localhost:11434/api/generate", json=payload, timeout=120)
    if r.status_code != 200:
        return {"success": False, "error": f"Ollama returned HTTP {r.status_code}"}

    data = r.json()
    logger.info("Image analysis completed (Ollama, model=%s)", model)
    return {
        "success": True,
        "description": data.get("response", ""),
        "model": model,
        "provider": "ollama",
        "image_path": image_path,
    }


def _analyze_with_groq(
    image_path: str,
    prompt: str,
    model: Optional[str],
    temperature: float,
) -> Dict[str, Any]:
    """Analyze using Groq's cloud vision API (OpenAI-compatible)."""
    api_key = _get_groq_api_key()
    if not api_key:
        return {"success": False, "error": "No Groq API key configured."}

    model = model or GROQ_VISION_MODELS[0]
    # Strip provider prefix if present.
    if ":" in model:
        model = model.split(":", 1)[1]

    data_uri = _image_to_data_uri(image_path)

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": data_uri},
                    },
                ],
            }
        ],
        "temperature": temperature,
        "max_tokens": 2048,
    }

    import requests as req

    r = req.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=60,
    )

    if r.status_code != 200:
        error_detail = r.text[:300]
        return {
            "success": False,
            "error": f"Groq API error {r.status_code}: {error_detail}",
        }

    data = r.json()
    description = data["choices"][0]["message"]["content"]
    logger.info("Image analysis completed (Groq, model=%s)", model)
    return {
        "success": True,
        "description": description,
        "model": model,
        "provider": "groq",
        "image_path": image_path,
    }


# --------------------------------------------------------------------------- #
# Convenience wrappers
# --------------------------------------------------------------------------- #
def describe_image(
    image_path: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Get a detailed description of an image."""
    return analyze_image(
        image_path,
        prompt="Describe this image in detail. Include all visible objects, text, colors, layout, and any notable features.",
        model=model,
        provider=provider,
    )


def extract_text(
    image_path: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract all visible text from an image (OCR-like)."""
    return analyze_image(
        image_path,
        prompt="Extract ALL text visible in this image. Return the text exactly as it appears, preserving formatting and layout. If no text is visible, say 'No text found'.",
        model=model,
        provider=provider,
    )


def answer_question(
    image_path: str,
    question: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Ask a specific question about an image."""
    return analyze_image(
        image_path,
        prompt=question,
        model=model,
        provider=provider,
    )


# --------------------------------------------------------------------------- #
# CLI demo
# --------------------------------------------------------------------------- #
def main() -> None:
    """Show available vision providers and models."""
    print("Aegis Image Vision Tool\n")
    prov = _detect_provider()
    print(f"Active provider: {prov}")
    models = list_vision_models()
    if models:
        print(f"Vision models available ({len(models)}):")
        for m in models:
            print(f"  - {m}")
    else:
        print("No vision models found.")
        print("  Ollama: ollama pull llava")
        print("  Groq:   aegis model set-groq-key <your-key>")


if __name__ == "__main__":
    main()
