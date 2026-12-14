"""Export and import tool libraries for sharing and backup.

Supports:
- Export all tools as a ZIP archive
- Import tools from a ZIP archive
- Export/import individual tools
- Version tracking
"""
from __future__ import annotations

import json
import logging
import os
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("aegis.tool_exchange")


class ToolExchange:
    """Export/import tools as portable archives."""

    def __init__(self, tools_dir: Path, versions_dir: Path) -> None:
        self.tools_dir = tools_dir
        self.versions_dir = versions_dir

    def export_all(self, output_path: Path) -> Dict[str, Any]:
        """Export all tools as a ZIP archive."""
        exported = []
        with zipfile.ZipFile(str(output_path), "w", zipfile.ZIP_DEFLATED) as zf:
            for tool_file in self.tools_dir.glob("*.py"):
                if tool_file.name.startswith("_"):
                    continue
                arcname = f"tools/{tool_file.name}"
                zf.write(str(tool_file), arcname)
                exported.append(tool_file.stem)

            # Include tool index
            index_path = self.tools_dir.parent / "memory" / "tools_index.json"
            if index_path.exists():
                zf.write(str(index_path), "tools_index.json")

            # Include versions if they exist
            if self.versions_dir.exists():
                for version_dir in self.versions_dir.iterdir():
                    if version_dir.is_dir():
                        for vf in version_dir.glob("*"):
                            zf.write(str(vf), f"versions/{version_dir.name}/{vf.name}")

            # Create manifest
            manifest = {
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "tool_count": len(exported),
                "tools": exported,
                "version": "1.0",
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        return {"success": True, "path": str(output_path), "tools": exported, "count": len(exported)}

    def export_tool(self, tool_name: str, output_path: Path) -> Dict[str, Any]:
        """Export a single tool."""
        tool_file = self.tools_dir / f"{tool_name}.py"
        if not tool_file.exists():
            return {"success": False, "error": f"Tool {tool_name} not found"}

        with zipfile.ZipFile(str(output_path), "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(str(tool_file), f"tools/{tool_file.name}")
            # Include version history
            vdir = self.versions_dir / tool_name
            if vdir.exists():
                for vf in vdir.glob("*"):
                    zf.write(str(vf), f"versions/{tool_name}/{vf.name}")

        return {"success": True, "path": str(output_path), "tool": tool_name}

    def import_archive(self, archive_path: Path, overwrite: bool = False) -> Dict[str, Any]:
        """Import tools from a ZIP archive."""
        imported = []
        skipped = []

        if not archive_path.exists():
            return {"success": False, "error": "Archive not found"}

        with zipfile.ZipFile(str(archive_path), "r") as zf:
            # Read manifest
            try:
                manifest = json.loads(zf.read("manifest.json"))
            except (KeyError, json.JSONDecodeError):
                manifest = {"tools": []}

            for name in zf.namelist():
                if name.startswith("tools/") and name.endswith(".py"):
                    tool_name = Path(name).stem
                    target = self.tools_dir / f"{tool_name}.py"

                    if target.exists() and not overwrite:
                        skipped.append(tool_name)
                        continue

                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(name) as src:
                        target.write_bytes(src.read())
                    imported.append(tool_name)

                elif name.startswith("versions/"):
                    parts = name.split("/")
                    if len(parts) >= 3:
                        vdir = self.versions_dir / parts[1]
                        vdir.mkdir(parents=True, exist_ok=True)
                        target = vdir / parts[2]
                        if not target.exists() or overwrite:
                            with zf.open(name) as src:
                                target.write_bytes(src.read())

        return {
            "success": True,
            "imported": imported,
            "skipped": skipped,
            "count": len(imported),
        }

    def list_available(self) -> List[Dict[str, Any]]:
        """List all available tools with their metadata."""
        tools = []
        for tool_file in self.tools_dir.glob("*.py"):
            if tool_file.name.startswith("_"):
                continue
            stat = tool_file.stat()
            tools.append({
                "name": tool_file.stem,
                "file": tool_file.name,
                "size": stat.st_size,
                "modified": stat.st_mtime,
            })
        return tools
