"""ECC Rule Packs → AEGIS GovernanceStore Merger.

Merges ECC's language-specific rule packs into AEGIS's GovernanceStore
for always-loaded project standards.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config

logger = logging.getLogger("aegis.ecc_rules")

# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class RuleFile:
    """Single rule file from ECC."""
    pack: str          # e.g., "common", "typescript", "python"
    path: Path
    content: str
    checksum: str
    priority: int = 0  # Lower = higher priority


@dataclass
class MergeResult:
    """Result of merging rule packs."""
    success: bool
    packs_merged: List[str] = field(default_factory=list)
    rules_added: int = 0
    conflicts: List[str] = field(default_factory=list)
    error: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "packs_merged": self.packs_merged,
            "rules_added": self.rules_added,
            "conflicts": self.conflicts,
            "error": self.error,
        }


# --------------------------------------------------------------------------- #
# Rule Merger
# --------------------------------------------------------------------------- #

class ECCRuleMerger:
    """Merges ECC rule packs into AEGIS GovernanceStore."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.rules_dir = self.ecc_config.rules_dir
        
        # GovernanceStore path
        self.governance_dir = self.config.base_dir / "memory" / "governance"
        self.governance_dir.mkdir(parents=True, exist_ok=True)
    
    def merge_packs(self, pack_ids: List[str]) -> MergeResult:
        """Merge selected ECC rule packs into GovernanceStore."""
        if not pack_ids:
            return MergeResult(success=False, error="No packs specified")
        
        # Scan available packs
        available = self._scan_packs()
        available_ids = {p["id"] for p in available}
        
        invalid = [pid for pid in pack_ids if pid not in available_ids]
        if invalid:
            return MergeResult(
                success=False,
                error=f"Unknown rule packs: {invalid}",
            )
        
        # Merge each pack
        merged = []
        conflicts = []
        rules_added = 0
        
        for pack_id in pack_ids:
            try:
                result = self._merge_pack(pack_id)
                if result.success:
                    merged.append(pack_id)
                    rules_added += result.rules_added
                    conflicts.extend(result.conflicts)
                else:
                    conflicts.append(f"{pack_id}: {result.error}")
            except Exception as e:
                conflicts.append(f"{pack_id}: {e}")
                logger.error("Failed to merge pack %s: %s", pack_id, e)
        
        # Write combined governance manifest
        self._write_manifest(merged)
        
        return MergeResult(
            success=True,
            packs_merged=merged,
            rules_added=rules_added,
            conflicts=conflicts,
        )
    
    def _scan_packs(self) -> List[Dict[str, Any]]:
        """Scan available rule packs."""
        packs = []
        
        if not self.rules_dir.exists():
            return packs
        
        # Common pack (always required)
        if (self.rules_dir / "common").exists():
            packs.append({"id": "common", "name": "Common Standards", "required": True})
        
        # Language packs
        for lang_dir in sorted(self.rules_dir.iterdir()):
            if lang_dir.is_dir() and lang_dir.name != "common" and not lang_dir.name.startswith("."):
                packs.append({"id": lang_dir.name, "name": f"{lang_dir.name.title()} Standards", "required": False})
        
        return packs
    
    def _merge_pack(self, pack_id: str) -> MergeResult:
        """Merge a single rule pack."""
        pack_dir = self.rules_dir / pack_id
        if not pack_dir.exists():
            return MergeResult(success=False, error=f"Pack directory not found: {pack_id}")
        
        rule_files = list(pack_dir.rglob("*.md")) + list(pack_dir.rglob("*.txt"))
        
        if not rule_files:
            return MergeResult(success=False, error=f"No rule files in pack: {pack_id}")
        
        added = 0
        conflicts = []
        
        for rule_file in rule_files:
            try:
                rel_path = rule_file.relative_to(pack_dir)
                target = self.governance_dir / pack_id / rel_path
                target.parent.mkdir(parents=True, exist_ok=True)
                
                content = rule_file.read_text(encoding="utf-8")
                checksum = hashlib.sha256(content.encode()).hexdigest()[:16]
                
                # Check for conflicts
                if target.exists():
                    existing = target.read_text(encoding="utf-8")
                    existing_checksum = hashlib.sha256(existing.encode()).hexdigest()[:16]
                    
                    if existing_checksum != checksum:
                        conflicts.append(f"{pack_id}/{rel_path}: content differs from existing")
                        # Keep existing (don't overwrite)
                        continue
                
                target.write_text(content, encoding="utf-8")
                added += 1
                
            except Exception as e:
                conflicts.append(f"{pack_id}/{rule_file.name}: {e}")
        
        return MergeResult(success=True, rules_added=added, conflicts=conflicts)
    
    def _write_manifest(self, packs: List[str]):
        """Write governance manifest tracking merged packs."""
        import json
        manifest = {
            "version": "1.0",
            "packs": packs,
            "updated_at": time.time(),
        }
        (self.governance_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
    
    def list_packs(self) -> List[Dict[str, Any]]:
        """List available and merged packs."""
        available = self._scan_packs()
        
        # Check which are already merged
        manifest_file = self.governance_dir / "manifest.json"
        merged = []
        if manifest_file.exists():
            try:
                import json
                merged = json.loads(manifest_file.read_text(encoding="utf-8")).get("packs", [])
            except Exception:
                pass
        
        for pack in available:
            pack["merged"] = pack["id"] in merged
        
        return available
    
    def unmerge_pack(self, pack_id: str) -> Dict[str, Any]:
        """Remove a merged rule pack."""
        pack_dir = self.governance_dir / pack_id
        if not pack_dir.exists():
            return {"success": False, "error": f"Pack not merged: {pack_id}"}
        
        try:
            import shutil
            shutil.rmtree(pack_dir)
            
            # Update manifest
            manifest_file = self.governance_dir / "manifest.json"
            if manifest_file.exists():
                import json
                manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                manifest["packs"] = [p for p in manifest.get("packs", []) if p != pack_id]
                manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            
            return {"success": True, "pack_id": pack_id}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_status(self) -> Dict[str, Any]:
        """Get rule merger status."""
        packs = self.list_packs()
        return {
            "available": len(packs),
            "merged": sum(1 for p in packs if p.get("merged")),
            "packs": packs,
        }


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #

def create_rule_merger(bridge) -> ECCRuleMerger:
    """Factory for ECC rule merger."""
    return ECCRuleMerger(bridge)