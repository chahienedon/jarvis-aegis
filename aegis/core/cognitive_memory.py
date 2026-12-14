"""AEGIS Cognitive RAG Memory System.

Provides persistent vector-backed storage for agent experiences (task, code, output, self-corrections),
allowing AEGIS to recall past solutions and avoided failures before planning new actions.
Uses ChromaDB when available with a zero-dependency fallback for air-gapped environments.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("aegis.cognitive_memory")

try:
    import chromadb
    from chromadb.config import Settings
    _CHROMADB_AVAILABLE = True
except Exception:
    chromadb = None  # type: ignore
    _CHROMADB_AVAILABLE = False


@dataclass
class ExperienceRecord:
    id: str
    task: str
    solution_code: str
    output: str
    success: bool
    error_text: str = ""
    timestamp: float = 0.0
    tags: List[str] = None  # type: ignore

    def __post_init__(self):
        if self.tags is None:
            self.tags = []
        if not self.timestamp:
            self.timestamp = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CognitiveMemory:
    """RAG-backed memory for storing and recalling AEGIS execution experiences."""

    def __init__(self, db_dir: Optional[Path] = None) -> None:
        self.db_dir = Path(db_dir or (Path(__file__).resolve().parent.parent / ".aegis" / "cognitive_db"))
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.collection_name = "aegis_experiences"

        self._client = None
        self._collection = None
        self._fallback_records: List[ExperienceRecord] = []
        self._fallback_file = self.db_dir / "fallback_experiences.json"

        self._init_backend()

    def _init_backend(self) -> None:
        if _CHROMADB_AVAILABLE:
            try:
                self._client = chromadb.PersistentClient(
                    path=str(self.db_dir),
                    settings=Settings(anonymized_telemetry=False, allow_reset=True)
                )
                self._collection = self._client.get_or_create_collection(
                    name=self.collection_name,
                    metadata={"hnsw:space": "cosine"}
                )
                logger.info("ChromaDB vector memory initialized at %s", self.db_dir)
                return
            except Exception as exc:
                logger.warning("Failed to initialize ChromaDB (%s), using local fallback store", exc)

        self._load_fallback()

    def _load_fallback(self) -> None:
        if self._fallback_file.exists():
            try:
                raw = json.loads(self._fallback_file.read_text("utf-8"))
                self._fallback_records = [ExperienceRecord(**item) for item in raw]
            except Exception as err:
                logger.warning("Could not read fallback memory file: %s", err)
                self._fallback_records = []

    def _save_fallback(self) -> None:
        try:
            data = [rec.to_dict() for rec in self._fallback_records]
            tmp = self._fallback_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), "utf-8")
            tmp.replace(self._fallback_file)
        except Exception as err:
            logger.error("Failed to write fallback memory file: %s", err)

    def save_experience(
        self,
        task: str,
        solution_code: str = "",
        output: str = "",
        success: bool = True,
        error_text: str = "",
        tags: Optional[List[str]] = None
    ) -> str:
        """Persist a task execution experience into memory."""
        rec_id = f"exp_{int(time.time() * 1000)}"
        record = ExperienceRecord(
            id=rec_id,
            task=task,
            solution_code=solution_code,
            output=output,
            success=success,
            error_text=error_text,
            timestamp=time.time(),
            tags=tags or []
        )

        document_text = f"Task: {task}\nCode: {solution_code}\nOutput: {output}\nError: {error_text}"

        if self._collection is not None:
            try:
                self._collection.add(
                    ids=[rec_id],
                    documents=[document_text],
                    metadatas=[{
                        "task": task,
                        "success": str(success),
                        "timestamp": record.timestamp,
                        "code": solution_code[:500],
                        "output": output[:500],
                        "error_text": error_text[:300]
                    }]
                )
                logger.info("Saved experience %s to ChromaDB", rec_id)
                return rec_id
            except Exception as exc:
                logger.warning("ChromaDB add failed (%s), writing fallback", exc)

        self._fallback_records.append(record)
        self._save_fallback()
        return rec_id

    def recall_experience(self, query_task: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """Retrieve the top_k most relevant past experiences for a given task query."""
        if not query_task or not query_task.strip():
            return []

        if self._collection is not None:
            try:
                results = self._collection.query(
                    query_texts=[query_task],
                    n_results=min(top_k, max(1, self._collection.count()))
                )
                recalled = []
                if results and results.get("metadatas") and results["metadatas"][0]:
                    for meta, doc in zip(results["metadatas"][0], results["documents"][0]):
                        recalled.append({
                            "task": meta.get("task"),
                            "success": meta.get("success") == "True",
                            "code": meta.get("code"),
                            "output": meta.get("output"),
                            "error": meta.get("error_text"),
                            "document": doc
                        })
                return recalled
            except Exception as exc:
                logger.warning("ChromaDB query failed (%s), falling back to token similarity", exc)

        # Fallback keyword overlap ranking
        tokens = set(re.findall(r"\w+", query_task.lower()))
        scored: List[Tuple[float, ExperienceRecord]] = []

        for rec in self._fallback_records:
            rec_tokens = set(re.findall(r"\w+", (rec.task + " " + rec.output).lower()))
            overlap = len(tokens & rec_tokens)
            if overlap > 0:
                score = overlap / max(1, len(tokens))
                scored.append((score, rec))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "task": item[1].task,
                "success": item[1].success,
                "code": item[1].solution_code,
                "output": item[1].output,
                "error": item[1].error_text,
                "score": item[0]
            }
            for item in scored[:top_k]
        ]
