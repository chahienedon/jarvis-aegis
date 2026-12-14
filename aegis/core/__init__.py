"""Aegis core subsystems.

Exposes the primary building blocks so callers can write
``from core import Brain, Config`` instead of reaching into submodules.
"""

from __future__ import annotations

from core.config import Config, load_config

__all__ = ["Config", "load_config"]
