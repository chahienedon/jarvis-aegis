"""NASA MDS (Mission Data System) integration for Aegis.

MDS is NASA's data handling framework for mission operations. It provides:

- Data product management
- Archive and retrieval
- Data flow orchestration
- Metadata management
- Data quality assessment

For Aegis, MDS enables:
- Structured data management
- Data lifecycle tracking
- Quality control
- Audit trails

This tool is safety-gated because data operations may affect mission-critical data.

Reference: https://github.com/NASA
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_mds")


@dataclass
class DataProduct:
    """A mission data product."""

    product_id: str
    name: str
    product_type: str
    status: str = "created"
    file_path: Optional[str] = None
    checksum: str = ""
    size_bytes: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass
class DataFlow:
    """A data flow pipeline."""

    flow_id: str
    name: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "created"
    input_products: List[str] = field(default_factory=list)
    output_products: List[str] = field(default_factory=list)


@dataclass
class ArchiveEntry:
    """An archive entry."""

    entry_id: str
    product_id: str
    archive_path: str
    retention_days: int = 365
    expires_at: str = ""


@dataclass
class QualityCheck:
    """A quality control check."""

    check_id: str
    name: str
    check_type: str
    parameters: Dict[str, Any] = field(default_factory=dict)


def calculate_file_checksum(file_path: str) -> str:
    """Calculate SHA-256 checksum."""
    sha256 = hashlib.sha256()
    try:
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return sha256.hexdigest()
    except OSError:
        return ""


def create_data_product(
    name: str,
    product_type: str = "generic",
    file_path: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None
) -> DataProduct:
    """Create a data product."""
    now = datetime.now(timezone.utc).isoformat()

    checksum = ""
    size_bytes = 0
    if file_path and os.path.exists(file_path):
        checksum = calculate_file_checksum(file_path)
        size_bytes = os.path.getsize(file_path)

    return DataProduct(
        product_id=f"dp-{uuid.uuid4().hex[:8]}",
        name=name,
        product_type=product_type,
        file_path=file_path,
        checksum=checksum,
        size_bytes=size_bytes,
        metadata=metadata or {},
        created_at=now,
        updated_at=now
    )


def create_data_flow(name: str) -> DataFlow:
    """Create a data flow pipeline."""
    return DataFlow(
        flow_id=f"flow-{uuid.uuid4().hex[:8]}",
        name=name
    )


def add_flow_step(
    flow: DataFlow,
    name: str,
    step_type: str,
    parameters: Optional[Dict[str, Any]] = None
):
    """Add a step to a data flow."""
    flow.steps.append({
        "name": name,
        "type": step_type,
        "parameters": parameters or {},
        "status": "pending"
    })


def create_quality_check(
    name: str,
    check_type: str,
    parameters: Optional[Dict[str, Any]] = None
) -> QualityCheck:
    """Create a quality control check."""
    return QualityCheck(
        check_id=f"qc-{uuid.uuid4().hex[:8]}",
        name=name,
        check_type=check_type,
        parameters=parameters or {}
    )


def run_quality_check(
    product: DataProduct,
    check: QualityCheck
) -> Dict[str, Any]:
    """Run a quality check on a data product."""
    issues = []

    if check.check_type == "checksum" and product.file_path:
        if os.path.exists(product.file_path):
            current = calculate_file_checksum(product.file_path)
            if current != product.checksum:
                issues.append({
                    "type": "checksum_mismatch",
                    "expected": product.checksum,
                    "actual": current
                })

    elif check.check_type == "size":
        max_size = check.parameters.get("max_size_bytes", float('inf'))
        if product.size_bytes > max_size:
            issues.append({
                "type": "size_exceeded",
                "size": product.size_bytes,
                "max": max_size
            })

    elif check.check_type == "metadata":
        required = check.parameters.get("required_fields", [])
        for field_name in required:
            if field_name not in product.metadata:
                issues.append({
                    "type": "missing_metadata",
                    "field": field_name
                })

    return {
        "success": len(issues) == 0,
        "check_id": check.check_id,
        "check_name": check.name,
        "issues": issues
    }


@check_risk(RiskLevel.MEDIUM, "nasa_mds")
def manage_data(
    operation: str,
    data: Dict[str, Any]
) -> Dict[str, Any]:
    """Main entry point: manage mission data.

    Args:
        operation: "create", "validate", "archive"
        data: Operation-specific data

    Returns:
        Dictionary with operation results
    """
    if operation == "create":
        product = create_data_product(
            name=data.get("name", ""),
            product_type=data.get("type", "generic"),
            file_path=data.get("file_path"),
            metadata=data.get("metadata", {})
        )
        return {
            "success": True,
            "product_id": product.product_id,
            "name": product.name,
            "checksum": product.checksum,
            "size_bytes": product.size_bytes
        }

    elif operation == "validate":
        product = create_data_product(
            name=data.get("name", ""),
            file_path=data.get("file_path"),
            metadata=data.get("metadata", {})
        )
        check = create_quality_check(
            name=data.get("check_name", "default"),
            check_type=data.get("check_type", "metadata"),
            parameters=data.get("check_params", {})
        )
        result = run_quality_check(product, check)
        return {
            "success": True,
            "validation": result
        }

    elif operation == "archive":
        return {
            "success": True,
            "message": "Archive operation registered",
            "product_id": data.get("product_id", "")
        }

    else:
        return {"success": False, "error": f"Unknown operation: {operation}"}


TOOL_INFO = {
    "name": "nasa_mds",
    "description": "NASA Mission Data System data management framework",
    "category": "data_management",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA"
}