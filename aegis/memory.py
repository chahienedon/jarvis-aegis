from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

# chromadb is an optional dependency — Aegis falls back to a pure-JSON
# experience store when it is not installed. The fallback path covers the
# vast majority of use cases (small memory files, local-only execution), so
# we make the import lazy and tolerate its absence instead of crashing at
# import time.
try:  # pragma: no cover - exercised only when chromadb is installed.
    import chromadb  # type: ignore
    from chromadb.config import Settings  # type: ignore
    _CHROMADB_AVAILABLE = True
except Exception:  # ImportError or any version mismatch
    chromadb = None  # type: ignore
    Settings = None  # type: ignore
    _CHROMADB_AVAILABLE = False


_DEFAULT_DB_PATH = Path(__file__).resolve().parent / ".aegis" / "chromadb"
_DEFAULT_COLLECTION = "aegis_experiences"
_STOPWORDS = frozenset({"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "be", "it", "this", "that", "with", "as", "at", "by", "my", "me", "how", "do", "does", "can", "please", "show", "get"})
_TOKEN_RE = re.compile(r"[^0-9a-z]+")


def _resolve_db_path(db_path: Optional[str | os.PathLike[str]] = None) -> Path:
    if db_path is None:
        return _DEFAULT_DB_PATH
    return Path(db_path).expanduser().resolve()


def _fallback_store_path(db_path: Optional[str | os.PathLike[str]] = None) -> Path:
    return _resolve_db_path(db_path) / "experience_index.json"


def _tokenize(text: str) -> List[str]:
    if not text:
        return []
    seen: set[str] = set()
    tokens: List[str] = []
    for raw in _TOKEN_RE.split(text.lower()):
        if len(raw) < 2 or raw in _STOPWORDS or raw in seen:
            continue
        seen.add(raw)
        tokens.append(raw)
    return tokens


def _jaccard_score(left: str, right: str) -> float:
    left_tokens = set(_tokenize(left))
    right_tokens = set(_tokenize(right))
    if not left_tokens or not right_tokens:
        return 0.0
    if not (left_tokens | right_tokens):
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _load_fallback_store(db_path: Optional[str | os.PathLike[str]] = None) -> List[Dict[str, Any]]:
    store_path = _fallback_store_path(db_path)
    if not store_path.exists():
        return []
    try:
        with store_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError):
        return []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _save_fallback_store(items: List[Dict[str, Any]], db_path: Optional[str | os.PathLike[str]] = None) -> None:
    store_path = _fallback_store_path(db_path)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    with store_path.open("w", encoding="utf-8") as handle:
        json.dump(items, handle, indent=2, ensure_ascii=False)


def _get_client(db_path: Optional[str | os.PathLike[str]] = None):
    """Return a ChromaDB client, or None if chromadb is unavailable."""
    if not _CHROMADB_AVAILABLE:
        return None
    path = _resolve_db_path(db_path)
    path.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(path), settings=Settings(allow_reset=True))


def _get_collection(db_path: Optional[str | os.PathLike[str]] = None) -> Any:
    if not _CHROMADB_AVAILABLE:
        return None
    client = _get_client(db_path)
    if client is None:
        return None
    return client.get_or_create_collection(name=_DEFAULT_COLLECTION)


def save_experience(task: str, solution: str, metadata: Optional[Dict[str, Any]] = None, db_path: Optional[str | os.PathLike[str]] = None) -> str:
    """Persist a completed task/solution pair into ChromaDB and a fallback JSON store."""
    normalized_task = (task or "").strip()
    normalized_solution = (solution or "").strip()
    if not normalized_task or not normalized_solution:
        raise ValueError("Both task and solution are required to save an experience.")

    record_id = hashlib.sha256(f"{normalized_task}:{normalized_solution}".encode("utf-8")).hexdigest()
    payload = {
        "task": normalized_task,
        "solution": normalized_solution,
        "metadata": metadata or {},
    }

    try:
        collection = _get_collection(db_path)
        collection.upsert(
            ids=[record_id],
            documents=[json.dumps(payload, ensure_ascii=False, sort_keys=True)],
            metadatas=[{"task": normalized_task, **(metadata or {})}],
        )
    except Exception:
        pass

    store = _load_fallback_store(db_path)
    existing = [item for item in store if item.get("id") == record_id]
    if existing:
        store = [item for item in store if item.get("id") != record_id]
    store.append({"id": record_id, **payload})
    _save_fallback_store(store, db_path)
    return record_id


def query_experience(task: str, top_k: int = 3, db_path: Optional[str | os.PathLike[str]] = None) -> List[Dict[str, Any]]:
    """Query the memory collection for similar past experiences, falling back to JSON search when needed."""
    if not task or not task.strip():
        return []

    try:
        collection = _get_collection(db_path)
        results = collection.query(
            query_texts=[task.strip()],
            n_results=max(1, top_k),
        )
        documents = results.get("documents") or []
        metadatas = results.get("metadatas") or []
        distances = results.get("distances") or []

        if documents:
            items: List[Dict[str, Any]] = []
            for index, document in enumerate(documents[0]):
                payload = json.loads(document) if isinstance(document, str) else document
                meta = metadatas[0][index] if metadatas and metadatas[0] else {}
                distance = distances[0][index] if distances and distances[0] else None
                items.append(
                    {
                        "task": payload.get("task", ""),
                        "solution": payload.get("solution", ""),
                        "metadata": payload.get("metadata", {}),
                        "distance": distance,
                        "source": meta,
                    }
                )
            if items:
                return items
    except Exception:
        pass

    store = _load_fallback_store(db_path)
    scored = []
    for item in store:
        score = _jaccard_score(task, str(item.get("task", "")))
        if score > 0.0:
            scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [
        {
            "task": item.get("task", ""),
            "solution": item.get("solution", ""),
            "metadata": item.get("metadata", {}),
            "distance": 1.0 - score,
            "source": {},
        }
        for score, item in scored[:top_k]
    ]
