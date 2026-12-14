"""NASA CMR (Common Metadata Repository) integration for Aegis.

CMR is NASA's metadata management system for Earth science data. It provides:

- Hierarchical metadata schema
- Search and discovery
- Metadata validation
- Distribution management
- Standard compliance (ISO, DIF, ECHO)

For Aegis, CMR enables:
- Structured metadata management
- Data discovery and search
- Schema validation
- Compliance tracking

This tool is safety-gated because metadata changes may affect data access.

Reference: https://cmr.earthdata.nasa.gov
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_cmr")


class MetadataFormat(Enum):
    """Metadata formats."""

    DIF = "dif"
    ECHO10 = "echo10"
    ISO19115 = "iso19115"
    GCMD = "gcmd"
    CUSTOM = "custom"


@dataclass
class MetadataRecord:
    """A metadata record."""

    record_id: str
    title: str
    format: MetadataFormat
    content: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    keywords: List[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    status: str = "draft"


@dataclass
class MetadataSchema:
    """A metadata schema definition."""

    schema_id: str
    name: str
    version: str
    fields: List[Dict[str, Any]] = field(default_factory=list)
    required_fields: List[str] = field(default_factory=list)


@dataclass
class ValidationIssue:
    """A metadata validation issue."""

    issue_id: str
    field: str
    issue_type: str  # "missing", "invalid_type", "invalid_value"
    message: str
    severity: str  # "error", "warning"


@dataclass
class MetadataRegistry:
    """A metadata registry."""

    registry_id: str
    name: str
    records: List[MetadataRecord] = field(default_factory=list)
    schemas: List[MetadataSchema] = field(default_factory=list)
    index: Dict[str, List[str]] = field(default_factory=dict)


def create_registry(name: str) -> MetadataRegistry:
    """Create a metadata registry."""
    return MetadataRegistry(
        registry_id=f"registry-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_metadata_record(
    title: str,
    format: MetadataFormat = MetadataFormat.CUSTOM,
    content: Optional[Dict[str, Any]] = None,
    keywords: Optional[List[str]] = None
) -> MetadataRecord:
    """Create a metadata record."""
    now = datetime.now(timezone.utc).isoformat()
    return MetadataRecord(
        record_id=f"record-{uuid.uuid4().hex[:8]}",
        title=title,
        format=format,
        content=content or {},
        keywords=keywords or [],
        created_at=now,
        updated_at=now
    )


def create_schema(
    name: str,
    version: str,
    fields: List[Dict[str, Any]],
    required_fields: Optional[List[str]] = None
) -> MetadataSchema:
    """Create a metadata schema."""
    return MetadataSchema(
        schema_id=f"schema-{uuid.uuid4().hex[:8]}",
        name=name,
        version=version,
        fields=fields,
        required_fields=required_fields or []
    )


def add_record(registry: MetadataRegistry, record: MetadataRecord):
    """Add a record to the registry."""
    registry.records.append(record)

    for keyword in record.keywords:
        if keyword not in registry.index:
            registry.index[keyword] = []
        registry.index[keyword].append(record.record_id)


def add_schema(registry: MetadataRegistry, schema: MetadataSchema):
    """Add a schema to the registry."""
    registry.schemas.append(schema)


def validate_record(
    record: MetadataRecord,
    schema: MetadataSchema
) -> List[ValidationIssue]:
    """Validate a record against a schema."""
    issues = []

    for required_field in schema.required_fields:
        if required_field not in record.content:
            issues.append(ValidationIssue(
                issue_id=f"issue-{uuid.uuid4().hex[:8]}",
                field=required_field,
                issue_type="missing",
                message=f"Required field '{required_field}' is missing",
                severity="error"
            ))

    for field_def in schema.fields:
        field_name = field_def.get("name")
        field_type = field_def.get("type")

        if field_name in record.content:
            value = record.content[field_name]
            expected_type = {
                "string": str,
                "number": (int, float),
                "boolean": bool,
                "array": list,
                "object": dict
            }.get(field_type)

            if expected_type and not isinstance(value, expected_type):
                issues.append(ValidationIssue(
                    issue_id=f"issue-{uuid.uuid4().hex[:8]}",
                    field=field_name,
                    issue_type="invalid_type",
                    message=f"Field '{field_name}' should be {field_type}",
                    severity="warning"
                ))

    return issues


def search_records(
    registry: MetadataRegistry,
    query: str,
    keywords: Optional[List[str]] = None
) -> List[MetadataRecord]:
    """Search records by query and keywords."""
    results = registry.records

    if keywords:
        results = [
            r for r in results
            if any(kw in r.keywords for kw in keywords)
        ]

    if query:
        query_lower = query.lower()
        results = [
            r for r in results
            if query_lower in r.title.lower() or
               query_lower in r.summary.lower() or
               query_lower in json.dumps(r.content).lower()
        ]

    return results


@check_risk(RiskLevel.LOW, "nasa_cmr")
def manage_metadata(
    operation: str,
    data: Dict[str, Any]
) -> Dict[str, Any]:
    """Main entry point: manage metadata records.

    Args:
        operation: "create", "validate", "search", or "list"
        data: Operation-specific data

    Returns:
        Dictionary with operation results
    """
    registry = create_registry("Aegis Metadata Registry")

    if operation == "create":
        record = create_metadata_record(
            title=data.get("title", ""),
            content=data.get("content", {}),
            keywords=data.get("keywords", [])
        )
        add_record(registry, record)

        return {
            "success": True,
            "record_id": record.record_id,
            "title": record.title
        }

    elif operation == "validate":
        record = create_metadata_record(
            title=data.get("title", ""),
            content=data.get("content", {})
        )
        schema = create_schema(
            name=data.get("schema_name", "default"),
            version=data.get("schema_version", "1.0"),
            fields=data.get("schema_fields", []),
            required_fields=data.get("required_fields", [])
        )

        issues = validate_record(record, schema)

        return {
            "success": True,
            "valid": len([i for i in issues if i.severity == "error"]) == 0,
            "issues": [
                {
                    "field": i.field,
                    "type": i.issue_type,
                    "message": i.message,
                    "severity": i.severity
                }
                for i in issues
            ]
        }

    elif operation == "search":
        results = search_records(
            registry,
            query=data.get("query", ""),
            keywords=data.get("keywords")
        )
        return {
            "success": True,
            "count": len(results),
            "records": [{"id": r.record_id, "title": r.title} for r in results]
        }

    elif operation == "list":
        return {
            "success": True,
            "count": len(registry.records),
            "records": [{"id": r.record_id, "title": r.title} for r in registry.records]
        }

    else:
        return {"success": False, "error": f"Unknown operation: {operation}"}


TOOL_INFO = {
    "name": "nasa_cmr",
    "description": "NASA CMR metadata management and discovery system",
    "category": "data_management",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://cmr.earthdata.nasa.gov"
}