"""ECC Memory Vault ↔ AEGIS Memory Sync.

Bidirectional synchronization between ECC's Memory Vault (portable
ecc.memory.v1 Markdown format) and AEGIS's memory systems:
- experiences.json (task/solution pairs)
- session_log.json (conversation history)
- knowledge.json (taught knowledge)
- tools_index.json (tool catalog)
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config
from core.memory import Memory, Experience, ExperienceStore, SessionLog, SessionEntry, _now_iso

logger = logging.getLogger("aegis.ecc_memory")

# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class ECCMemoryEntry:
    """Parsed ECC memory entry (ecc.memory.v1 format)."""
    id: str
    title: str
    body: str
    tags: List[str] = field(default_factory=list)
    scope: str = "project"  # project, team, user
    source_harness: str = "unknown"
    target_harness: str = "any"
    created_at: str = ""
    updated_at: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    file_path: Path = None
    
    @property
    def ecc_format_version(self) -> str:
        return "ecc.memory.v1"


# --------------------------------------------------------------------------- #
# Memory Sync
# --------------------------------------------------------------------------- #

class ECCMemorySync:
    """Synchronizes ECC Memory Vault with AEGIS memory stores."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.aegis_root = self.config.base_dir
        
        # Memory paths
        self.ecc_memory_root = self.ecc_config.ecc_root / ".ecc" / "memory"
        self.ecc_project_memory = self.ecc_memory_root / "project"
        self.ecc_team_memory = self.ecc_memory_root / "team"
        self.ecc_user_memory = self.ecc_memory_root / "user"
        
        # AEGIS memory
        self.aegis_memory = Memory(self.config.memory_path())
        self.aegis_experience_store = ExperienceStore(self.config.experience_path())
        self.aegis_session_log = SessionLog(self.config.session_log_path())
    
    def sync(self, direction: str = "bidirectional") -> Dict[str, Any]:
        """Synchronize memories between ECC and AEGIS.
        
        Args:
            direction: "ecc_to_aegis", "aegis_to_ecc", or "bidirectional"
        """
        results = {
            "direction": direction,
            "ecc_to_aegis": {"synced": 0, "errors": []},
            "aegis_to_ecc": {"synced": 0, "errors": []},
        }
        
        if direction in ("ecc_to_aegis", "bidirectional"):
            results["ecc_to_aegis"] = self._sync_ecc_to_aegis()
        
        if direction in ("aegis_to_ecc", "bidirectional"):
            results["aegis_to_ecc"] = self._sync_aegis_to_ecc()
        
        return results
    
    def _sync_ecc_to_aegis(self) -> Dict[str, Any]:
        """Import ECC memories into AEGIS."""
        synced = 0
        errors = []
        
        # Scan all ECC memory scopes
        for scope_dir in [self.ecc_project_memory, self.ecc_team_memory, self.ecc_user_memory]:
            if not scope_dir.exists():
                continue
            
            for md_file in scope_dir.glob("*.md"):
                try:
                    entry = self._parse_ecc_memory(md_file, scope_dir.name)
                    if entry:
                        self._import_to_aegis(entry)
                        synced += 1
                except Exception as e:
                    errors.append({"file": str(md_file), "error": str(e)})
                    logger.warning("Failed to import ECC memory %s: %s", md_file, e)
        
        return {"synced": synced, "errors": errors}
    
    def _sync_aegis_to_ecc(self) -> Dict[str, Any]:
        """Export AEGIS memories to ECC format."""
        synced = 0
        errors = []
        
        # Export experiences
        for exp in self.aegis_experience_store.all():
            try:
                entry = self._experience_to_ecc(exp)
                self._write_ecc_memory(entry, scope="project")
                synced += 1
            except Exception as e:
                errors.append({"experience_id": exp.id, "error": str(e)})
        
        # Export session entries as memories
        for session in self.aegis_session_log.recent(100):
            try:
                entry = self._session_to_ecc(session)
                self._write_ecc_memory(entry, scope="project")
                synced += 1
            except Exception as e:
                errors.append({"session_id": session.id, "error": str(e)})
        
        return {"synced": synced, "errors": errors}
    
    # ------------------------------------------------------------------ #
    # Parsing & Conversion
    # ------------------------------------------------------------------ #
    
    def _parse_ecc_memory(self, md_file: Path, scope: str) -> Optional[ECCMemoryEntry]:
        """Parse ECC memory markdown file."""
        content = md_file.read_text(encoding="utf-8")
        
        # Parse frontmatter
        if content.startswith("---"):
            end = content.find("---", 3)
            if end != -1:
                try:
                    import yaml
                    frontmatter = yaml.safe_load(content[3:end])
                    body = content[end + 3:].strip()
                except Exception:
                    frontmatter = {}
                    body = content
            else:
                frontmatter = {}
                body = content
        else:
            frontmatter = {}
            body = content
        
        entry = ECCMemoryEntry(
            id=frontmatter.get("id", md_file.stem),
            title=frontmatter.get("title", md_file.stem.replace("-", " ").title()),
            body=body,
            tags=frontmatter.get("tags", []),
            scope=frontmatter.get("scope", scope),
            source_harness=frontmatter.get("source_harness", "unknown"),
            target_harness=frontmatter.get("target_harness", "any"),
            created_at=frontmatter.get("created_at", datetime.fromtimestamp(md_file.stat().st_ctime).isoformat()),
            updated_at=frontmatter.get("updated_at", datetime.fromtimestamp(md_file.stat().st_mtime).isoformat()),
            metadata=frontmatter.get("metadata", {}),
            file_path=md_file,
        )
        
        return entry
    
    def _import_to_aegis(self, entry: ECCMemoryEntry):
        """Import ECC memory as AEGIS experience."""
        # Check if already imported (by ID)
        existing = self.aegis_experience_store.get(entry.id)
        if existing:
            return
        
        # Create experience
        exp = Experience(
            id=entry.id,
            task=entry.title,
            solution=entry.body[:500],  # Truncate for storage
            tool_module="ecc_memory",
            success=True,
            tags=entry.tags + [f"source:{entry.source_harness}", f"scope:{entry.scope}"],
        )
        
        self.aegis_experience_store.add(exp)
        
        # Also add to session log if it looks like a conversation
        if entry.source_harness in ("claude", "codex", "hermes", "kimi"):
            session_entry = SessionEntry(
                id=f"ecc_{entry.id}",
                timestamp=entry.created_at or _now_iso(),
                task=entry.title,
                success=True,
                output_preview=entry.body[:200],
                conversation_history=[
                    {"role": "user", "content": entry.title},
                    {"role": "assistant", "content": entry.body[:500]},
                ],
                tags=entry.tags,
            )
            self.aegis_session_log.add(session_entry)
    
    def _experience_to_ecc(self, exp: Experience) -> ECCMemoryEntry:
        """Convert AEGIS experience to ECC memory."""
        return ECCMemoryEntry(
            id=exp.id,
            title=exp.task,
            body=exp.solution,
            tags=exp.tags + ["source:aegis"],
            scope="project",
            source_harness="aegis",
            target_harness="any",
            created_at=_now_iso(),
            updated_at=_now_iso(),
            metadata={"experience": True, "tool_module": exp.tool_module},
        )
    
    def _session_to_ecc(self, session: SessionEntry) -> ECCMemoryEntry:
        """Convert AEGIS session entry to ECC memory."""
        # Build conversation body
        body_parts = []
        if session.conversation_history:
            for msg in session.conversation_history:
                role = msg.get("role", "unknown")
                content = msg.get("content", "")
                body_parts.append(f"**{role.upper()}**: {content}")
        
        body = "\n\n".join(body_parts) if body_parts else session.output_preview
        
        return ECCMemoryEntry(
            id=session.id,
            title=session.task,
            body=body,
            tags=session.tags + ["source:aegis", "type:session"],
            scope="project",
            source_harness="aegis",
            target_harness="any",
            created_at=session.timestamp,
            updated_at=_now_iso(),
            metadata={
                "session": True,
                "attempts": session.attempts,
                "tool_module": session.tool_module,
                "success": session.success,
            },
        )
    
    def _write_ecc_memory(self, entry: ECCMemoryEntry, scope: str = "project"):
        """Write memory entry to ECC vault."""
        # Determine scope directory
        if scope == "team":
            target_dir = self.ecc_team_memory
        elif scope == "user":
            target_dir = self.ecc_user_memory
        else:
            target_dir = self.ecc_project_memory
        
        target_dir.mkdir(parents=True, exist_ok=True)
        
        # Sanitize filename
        safe_title = "".join(c if c.isalnum() or c in "-_" else "-" for c in entry.title)
        safe_title = safe_title[:100]
        filename = f"{entry.id}-{safe_title}.md"
        
        target_file = target_dir / filename
        
        # Build frontmatter
        frontmatter = {
            "id": entry.id,
            "title": entry.title,
            "tags": entry.tags,
            "scope": entry.scope,
            "source_harness": entry.source_harness,
            "target_harness": entry.target_harness,
            "created_at": entry.created_at,
            "updated_at": entry.updated_at,
            "metadata": entry.metadata,
        }
        
        import yaml
        fm_text = yaml.dump(frontmatter, allow_unicode=True, sort_keys=False)
        
        content = f"---\n{fm_text}---\n\n{entry.body}\n"
        
        target_file.write_text(content, encoding="utf-8")
        logger.debug("Wrote ECC memory: %s", target_file)
    
    # ------------------------------------------------------------------ #
    # Handoff Support
    # ------------------------------------------------------------------ #
    
    def create_handoff(
        self,
        from_harness: str,
        target_harness: str,
        title: str,
        body: str,
        tags: Optional[List[str]] = None,
    ) -> ECCMemoryEntry:
        """Create a cross-harness handoff memory."""
        entry = ECCMemoryEntry(
            id=f"handoff_{from_harness}_{target_harness}_{int(time.time())}",
            title=title,
            body=body,
            tags=(tags or []) + ["handoff", f"from:{from_harness}", f"to:{target_harness}"],
            scope="project",
            source_harness=from_harness,
            target_harness=target_harness,
            created_at=_now_iso(),
            updated_at=_now_iso(),
        )
        
        # Write to both project and target harness scope
        self._write_ecc_memory(entry, scope="project")
        
        return entry
    
    def get_handoffs_for_harness(self, harness: str) -> List[ECCMemoryEntry]:
        """Get all handoffs targeting a specific harness."""
        handoffs = []
        for md_file in self.ecc_project_memory.glob("*handoff*.md"):
            entry = self._parse_ecc_memory(md_file, "project")
            if entry and f"to:{harness}" in entry.tags:
                handoffs.append(entry)
        return handoffs


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #

def create_memory_sync(bridge) -> ECCMemorySync:
    """Factory for ECC memory sync."""
    return ECCMemorySync(bridge)