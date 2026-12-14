"""RAG (Retrieval-Augmented Generation) memory with ChromaDB.

Provides semantic search over:
- Tool code and descriptions
- Conversation history
- Project files
- Knowledge base entries
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.rag")

try:
    import chromadb
    from chromadb.config import Settings as ChromaSettings
    HAS_CHROMA = True
except ImportError:
    HAS_CHROMA = False
    logger.warning("chromadb not installed — RAG features disabled")


class RAGMemory:
    """ChromaDB-backed semantic memory for Aegis."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.db_dir = base_dir / "memory" / "chroma_db"
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self._client = None
        self._collections: Dict[str, Any] = {}
        if HAS_CHROMA:
            try:
                self._client = chromadb.PersistentClient(
                    path=str(self.db_dir),
                    settings=ChromaSettings(anonymized_telemetry=False),
                )
                self._init_collections()
            except Exception as e:
                logger.error("ChromaDB init failed: %s", e)
                self._client = None

    def _init_collections(self) -> None:
        if not self._client:
            return
        self._collections["tools"] = self._client.get_or_create_collection(
            name="tools",
            metadata={"description": "Synthesized tools and their code"},
        )
        self._collections["conversations"] = self._client.get_or_create_collection(
            name="conversations",
            metadata={"description": "Conversation history and context"},
        )
        self._collections["knowledge"] = self._client.get_or_create_collection(
            name="knowledge",
            metadata={"description": "Learned knowledge and facts"},
        )
        self._collections["projects"] = self._client.get_or_create_collection(
            name="projects",
            metadata={"description": "Project files and code"},
        )

    @property
    def available(self) -> bool:
        return self._client is not None

    def _get_col(self, name: str):
        return self._collections.get(name)

    # ---- Tools ----
    def index_tool(self, tool_name: str, code: str, description: str = "", task: str = "") -> bool:
        col = self._get_col("tools")
        if not col:
            return False
        try:
            doc = f"{tool_name}\n{description}\n{task}\n{code[:3000]}"
            metadata = {
                "tool_name": tool_name,
                "description": description[:500],
                "task": task[:500],
                "indexed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            col.upsert(ids=[f"tool_{tool_name}"], documents=[doc], metadatas=[metadata])
            return True
        except Exception as e:
            logger.error("Tool indexing failed: %s", e)
            return False

    def search_tools(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        col = self._get_col("tools")
        if not col:
            return []
        try:
            results = col.query(query_texts=[query], n_results=top_k)
            items = []
            for i in range(len(results["ids"][0])):
                items.append({
                    "id": results["ids"][0][i],
                    "document": results["documents"][0][i][:500] if results["documents"] else "",
                    "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                    "distance": results["distances"][0][i] if results["distances"] else 0,
                })
            return items
        except Exception as e:
            logger.error("Tool search failed: %s", e)
            return []

    # ---- Conversations ----
    def index_conversation(self, session_id: str, task: str, output: str, context: str = "") -> bool:
        col = self._get_col("conversations")
        if not col:
            return False
        try:
            doc = f"Task: {task}\nOutput: {output[:2000]}\nContext: {context[:1000]}"
            metadata = {
                "session_id": session_id,
                "task": task[:500],
                "indexed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            col.upsert(ids=[f"conv_{session_id}"], documents=[doc], metadatas=[metadata])
            return True
        except Exception as e:
            logger.error("Conversation indexing failed: %s", e)
            return False

    def search_conversations(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        col = self._get_col("conversations")
        if not col:
            return []
        try:
            results = col.query(query_texts=[query], n_results=top_k)
            items = []
            for i in range(len(results["ids"][0])):
                items.append({
                    "id": results["ids"][0][i],
                    "document": results["documents"][0][i][:500] if results["documents"] else "",
                    "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                })
            return items
        except Exception as e:
            logger.error("Conversation search failed: %s", e)
            return []

    # ---- Knowledge ----
    def index_knowledge(self, key: str, content: str, category: str = "general") -> bool:
        col = self._get_col("knowledge")
        if not col:
            return False
        try:
            doc = f"{key}\n{content[:3000]}"
            metadata = {
                "key": key,
                "category": category,
                "indexed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            col.upsert(ids=[f"know_{hashlib.md5(key.encode()).hexdigest()[:12]}"], documents=[doc], metadatas=[metadata])
            return True
        except Exception as e:
            logger.error("Knowledge indexing failed: %s", e)
            return False

    def search_knowledge(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        col = self._get_col("knowledge")
        if not col:
            return []
        try:
            results = col.query(query_texts=[query], n_results=top_k)
            items = []
            for i in range(len(results["ids"][0])):
                items.append({
                    "id": results["ids"][0][i],
                    "document": results["documents"][0][i][:500] if results["documents"] else "",
                    "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                })
            return items
        except Exception as e:
            logger.error("Knowledge search failed: %s", e)
            return []

    # ---- Projects ----
    def index_project_file(self, file_path: str, content: str, language: str = "") -> bool:
        col = self._get_col("projects")
        if not col:
            return False
        try:
            doc = f"{file_path}\n{content[:5000]}"
            metadata = {
                "file_path": file_path,
                "language": language,
                "indexed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            file_id = hashlib.md5(file_path.encode()).hexdigest()[:12]
            col.upsert(ids=[f"proj_{file_id}"], documents=[doc], metadatas=[metadata])
            return True
        except Exception as e:
            logger.error("Project file indexing failed: %s", e)
            return False

    def search_project(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        col = self._get_col("projects")
        if not col:
            return []
        try:
            results = col.query(query_texts=[query], n_results=top_k)
            items = []
            for i in range(len(results["ids"][0])):
                items.append({
                    "id": results["ids"][0][i],
                    "document": results["documents"][0][i][:500] if results["documents"] else "",
                    "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                })
            return items
        except Exception as e:
            logger.error("Project search failed: %s", e)
            return []

    def search_all(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        all_results = []
        for name in ["tools", "conversations", "knowledge", "projects"]:
            col = self._get_col(name)
            if not col:
                continue
            try:
                count = col.count()
                if count == 0:
                    continue
                results = col.query(query_texts=[query], n_results=min(top_k, count))
                for i in range(len(results["ids"][0])):
                    all_results.append({
                        "collection": name,
                        "id": results["ids"][0][i],
                        "document": results["documents"][0][i][:300] if results["documents"] else "",
                        "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                    })
            except Exception:
                pass
        all_results.sort(key=lambda x: x.get("distance", 0))
        return all_results[:top_k]

    def get_stats(self) -> Dict[str, Any]:
        stats = {"available": self.available}
        if not self.available:
            return stats
        for name, col in self._collections.items():
            try:
                stats[name] = col.count()
            except Exception:
                stats[name] = 0
        return stats

    def clear_collection(self, name: str) -> bool:
        col = self._get_col(name)
        if not col:
            return False
        try:
            self._client.delete_collection(name)
            self._collections[name] = self._client.get_or_create_collection(name=name)
            return True
        except Exception as e:
            logger.error("Clear collection failed: %s", e)
            return False
