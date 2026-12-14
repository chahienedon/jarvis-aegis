"""NASA Apache OODT integration for Aegis.

Apache OODT (Object-Oriented Data Technology) is NASA's data management
framework. It provides:

- File management and cataloging
- Metadata extraction and indexing
- Workflow orchestration
- Data product lifecycle management
- Provenance tracking

For Aegis, OODT enables:
- Structured data management
- File cataloging and search
- Data product workflows
- Audit trails

This tool is safety-gated because file operations may affect system data.

Reference: https://oodt.apache.org
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_oodt")


@dataclass
class Metadata:
    """Metadata for a data product."""

    metadata_id: str
    fields: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass
class DataProduct:
    """A data product in the catalog."""

    product_id: str
    name: str
    file_path: Optional[str] = None
    product_type: str = "generic"
    metadata: Metadata = field(default_factory=lambda: Metadata(metadata_id=""))
    checksum: str = ""
    size_bytes: int = 0
    status: str = "registered"
    created_at: str = ""
    created_by: str = ""


@dataclass
class WorkflowStep:
    """A step in a data workflow."""

    step_id: str
    name: str
    step_type: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    output: Optional[Dict[str, Any]] = None


@dataclass
class Workflow:
    """A data management workflow."""

    workflow_id: str
    name: str
    steps: List[WorkflowStep] = field(default_factory=list)
    input_products: List[str] = field(default_factory=list)
    output_products: List[str] = field(default_factory=list)
    status: str = "created"


@dataclass
class Catalog:
    """A data product catalog."""

    catalog_id: str
    name: str
    products: List[DataProduct] = field(default_factory=list)
    index: Dict[str, List[str]] = field(default_factory=dict)


def create_catalog(name: str) -> Catalog:
    """Create a data catalog."""
    return Catalog(
        catalog_id=f"catalog-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_metadata(fields: Optional[Dict[str, Any]] = None) -> Metadata:
    """Create metadata."""
    now = datetime.now(timezone.utc).isoformat()
    return Metadata(
        metadata_id=f"meta-{uuid.uuid4().hex[:8]}",
        fields=fields or {},
        created_at=now,
        updated_at=now
    )


def calculate_checksum(file_path: str) -> str:
    """Calculate MD5 checksum of a file."""
    hash_md5 = hashlib.md5()
    try:
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()
    except OSError:
        return ""


def register_product(
    catalog: Catalog,
    name: str,
    file_path: Optional[str] = None,
    product_type: str = "generic",
    metadata: Optional[Metadata] = None
) -> DataProduct:
    """Register a data product in the catalog."""
    now = datetime.now(timezone.utc).isoformat()

    checksum = ""
    size_bytes = 0
    if file_path and os.path.exists(file_path):
        checksum = calculate_checksum(file_path)
        size_bytes = os.path.getsize(file_path)

    product = DataProduct(
        product_id=f"product-{uuid.uuid4().hex[:8]}",
        name=name,
        file_path=file_path,
        product_type=product_type,
        metadata=metadata or create_metadata(),
        checksum=checksum,
        size_bytes=size_bytes,
        created_at=now
    )

    catalog.products.append(product)

    for field_name, field_value in product.metadata.fields.items():
        if field_name not in catalog.index:
            catalog.index[field_name] = []
        catalog.index[field_name].append(product.product_id)

    return product


def search_catalog(
    catalog: Catalog,
    query: Optional[Dict[str, Any]] = None,
    product_type: Optional[str] = None
) -> List[DataProduct]:
    """Search the catalog for products."""
    results = catalog.products

    if product_type:
        results = [p for p in results if p.product_type == product_type]

    if query:
        filtered = []
        for product in results:
            match = True
            for key, value in query.items():
                if key in product.metadata.fields:
                    if product.metadata.fields[key] != value:
                        match = False
                        break
                else:
                    match = False
                    break
            if match:
                filtered.append(product)
        results = filtered

    return results


def create_workflow(name: str) -> Workflow:
    """Create a data workflow."""
    return Workflow(
        workflow_id=f"workflow-{uuid.uuid4().hex[:8]}",
        name=name
    )


def add_workflow_step(
    workflow: Workflow,
    name: str,
    step_type: str,
    parameters: Optional[Dict[str, Any]] = None
) -> WorkflowStep:
    """Add a step to a workflow."""
    step = WorkflowStep(
        step_id=f"step-{uuid.uuid4().hex[:8]}",
        name=name,
        step_type=step_type,
        parameters=parameters or {}
    )
    workflow.steps.append(step)
    return step


def execute_workflow(
    workflow: Workflow,
    handlers: Optional[Dict[str, Callable]] = None
) -> Dict[str, Any]:
    """Execute a workflow.

    Args:
        workflow: Workflow to execute
        handlers: Step type handlers

    Returns:
        Dictionary with execution results
    """
    results = []
    for step in workflow.steps:
        step.status = "executing"

        if handlers and step.step_type in handlers:
            try:
                output = handlers[step.step_type](step.parameters)
                step.output = output
                step.status = "completed"
                results.append({"step": step.name, "success": True})
            except Exception as e:
                step.status = "failed"
                results.append({"step": step.name, "success": False, "error": str(e)})
        else:
            step.status = "skipped"
            results.append({"step": step.name, "success": True, "skipped": True})

    all_success = all(r.get("success", False) for r in results)
    workflow.status = "completed" if all_success else "failed"

    return {
        "success": all_success,
        "workflow_id": workflow.workflow_id,
        "status": workflow.status,
        "steps": results
    }


@check_risk(RiskLevel.LOW, "nasa_oodt")
def catalog_files(
    directory: str,
    pattern: str = "*"
) -> Dict[str, Any]:
    """Main entry point: catalog files in a directory.

    Args:
        directory: Directory to catalog
        pattern: File pattern to match

    Returns:
        Dictionary with cataloging results
    """
    catalog = create_catalog(f"Catalog: {directory}")
    dir_path = Path(directory)

    if not dir_path.exists():
        return {"success": False, "error": f"Directory not found: {directory}"}

    products = []
    for file_path in dir_path.glob(pattern):
        if file_path.is_file():
            metadata = create_metadata({
                "filename": file_path.name,
                "extension": file_path.suffix,
                "directory": str(file_path.parent)
            })

            product = register_product(
                catalog,
                name=file_path.name,
                file_path=str(file_path),
                product_type="file",
                metadata=metadata
            )
            products.append({
                "id": product.product_id,
                "name": product.name,
                "size": product.size_bytes,
                "checksum": product.checksum
            })

    return {
        "success": True,
        "catalog_id": catalog.catalog_id,
        "files_cataloged": len(products),
        "products": products
    }


TOOL_INFO = {
    "name": "nasa_oodt",
    "description": "NASA Apache OODT data management and cataloging framework",
    "category": "data_management",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://oodt.apache.org"
}