"""NASA CertWare integration for Aegis.

CertWare is NASA's tool suite for assurance cases and safety arguments. It provides:

- Goal Structuring Notation (GSN) support
- Claims, arguments, evidence management
- Assurance case construction
- Safety case analysis
- Compliance tracking

For Aegis, CertWare enables:
- Structured safety argumentation
- Evidence-based assurance
- System safety case management
- Regulatory compliance tracking

This tool helps verify that Aegis operations meet safety requirements.

Reference: https://github.com/NASA-SW-Systems/certware
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_certware")


class ClaimStatus(Enum):
    """Status of a safety claim."""

    UNVERIFIED = "unverified"
    SUPPORTED = "supported"
    VALIDATED = "validated"
    REFUTED = "refuted"
    IN_PROGRESS = "in_progress"


class EvidenceType(Enum):
    """Types of evidence."""

    TEST_RESULT = "test_result"
    ANALYSIS = "analysis"
    INSPECTION = "inspection"
    CERTIFICATION = "certification"
    LOG = "log"
    DOCUMENTATION = "documentation"


@dataclass
class Evidence:
    """Evidence supporting a claim."""

    evidence_id: str
    name: str
    evidence_type: EvidenceType
    description: str = ""
    source: str = ""
    timestamp: str = ""
    reliability: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Argument:
    """An argument linking claims to evidence."""

    argument_id: str
    description: str
    strategy: str = ""
    evidence: List[Evidence] = field(default_factory=list)
    sub_claims: List["Claim"] = field(default_factory=list)


@dataclass
class Claim:
    """A safety claim in an assurance case."""

    claim_id: str
    statement: str
    status: ClaimStatus = ClaimStatus.UNVERIFIED
    arguments: List[Argument] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass
class AssuranceCase:
    """A complete assurance case."""

    case_id: str
    name: str
    description: str = ""
    top_level_claim: Optional[Claim] = None
    claims: List[Claim] = field(default_factory=list)
    created_at: str = ""
    status: str = "draft"


def create_assurance_case(name: str, description: str = "") -> AssuranceCase:
    """Create a new assurance case."""
    return AssuranceCase(
        case_id=f"case-{uuid.uuid4().hex[:8]}",
        name=name,
        description=description,
        created_at=datetime.now(timezone.utc).isoformat()
    )


def create_claim(statement: str) -> Claim:
    """Create a safety claim."""
    now = datetime.now(timezone.utc).isoformat()
    return Claim(
        claim_id=f"claim-{uuid.uuid4().hex[:8]}",
        statement=statement,
        created_at=now,
        updated_at=now
    )


def add_evidence_to_argument(
    argument: Argument,
    evidence: Evidence
):
    """Add evidence to an argument."""
    argument.evidence.append(evidence)


def create_argument(
    description: str,
    strategy: str = ""
) -> Argument:
    """Create an argument."""
    return Argument(
        argument_id=f"arg-{uuid.uuid4().hex[:8]}",
        description=description,
        strategy=strategy
    )


def link_claim_to_evidence(
    claim: Claim,
    argument: Argument
):
    """Link evidence to a claim through an argument."""
    claim.arguments.append(argument)


def evaluate_claim(claim: Claim) -> ClaimStatus:
    """Evaluate claim status based on supporting evidence."""
    if not claim.arguments:
        return ClaimStatus.UNVERIFIED

    total_evidence = 0
    reliable_evidence = 0

    for arg in claim.arguments:
        for evidence in arg.evidence:
            total_evidence += 1
            if evidence.reliability > 0.7:
                reliable_evidence += 1

    if total_evidence == 0:
        return ClaimStatus.UNVERIFIED

    support_ratio = reliable_evidence / total_evidence

    if support_ratio >= 0.9:
        return ClaimStatus.VALIDATED
    elif support_ratio >= 0.5:
        return ClaimStatus.SUPPORTED
    else:
        return ClaimStatus.UNVERIFIED


def evaluate_assurance_case(case: AssuranceCase) -> Dict[str, Any]:
    """Evaluate the overall assurance case."""
    total_claims = 0
    validated = 0
    supported = 0
    unverified = 0

    def count_claims(claim: Claim):
        nonlocal total_claims, validated, supported, unverified
        total_claims += 1

        status = evaluate_claim(claim)
        claim.status = status

        if status == ClaimStatus.VALIDATED:
            validated += 1
        elif status == ClaimStatus.SUPPORTED:
            supported += 1
        else:
            unverified += 1

        for arg in claim.arguments:
            for sub_claim in arg.sub_claims:
                count_claims(sub_claim)

    if case.top_level_claim:
        count_claims(case.top_level_claim)

    for claim in case.claims:
        count_claims(claim)

    overall_status = "strong" if validated == total_claims else \
                     "adequate" if supported + validated > total_claims / 2 else \
                     "weak"

    return {
        "case_id": case.case_id,
        "total_claims": total_claims,
        "validated": validated,
        "supported": supported,
        "unverified": unverified,
        "overall_status": overall_status,
        "completeness": (validated + supported) / total_claims * 100 if total_claims > 0 else 0
    }


@check_risk(RiskLevel.LOW, "nasa_certware")
def create_safety_case(
    claims: List[Dict[str, Any]],
    case_name: str = "Aegis Safety Case"
) -> Dict[str, Any]:
    """Main entry point: create and evaluate a safety case.

    Args:
        claims: List of claims with statement and evidence
        case_name: Name of the assurance case

    Returns:
        Dictionary with safety case evaluation
    """
    case = create_assurance_case(case_name, "Auto-generated safety case for Aegis")

    claim_objects = []
    for claim_data in claims:
        claim = create_claim(claim_data.get("statement", ""))

        if "evidence" in claim_data:
            argument = create_argument(
                description=f"Supporting evidence for: {claim.statement}"
            )

            for ev_data in claim_data["evidence"]:
                evidence = Evidence(
                    evidence_id=f"ev-{uuid.uuid4().hex[:8]}",
                    name=ev_data.get("name", ""),
                    evidence_type=EvidenceType(ev_data.get("type", "test_result")),
                    description=ev_data.get("description", ""),
                    source=ev_data.get("source", ""),
                    reliability=ev_data.get("reliability", 0.8)
                )
                add_evidence_to_argument(argument, evidence)

            link_claim_to_evidence(claim, argument)

        claim_objects.append(claim)
        case.claims.append(claim)

    if claim_objects:
        case.top_level_claim = create_claim(f"System is safe for operation: {case_name}")
        for claim in claim_objects:
            argument = create_argument(
                description=f"Sub-claim support: {claim.statement}"
            )
            argument.sub_claims.append(claim)
            case.top_level_claim.arguments.append(argument)

    evaluation = evaluate_assurance_case(case)

    return {
        "success": True,
        "case_id": case.case_id,
        "case_name": case.name,
        "evaluation": evaluation
    }


TOOL_INFO = {
    "name": "nasa_certware",
    "description": "NASA CertWare assurance case and safety argumentation tool",
    "category": "safety",
    "risk_level": "low",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-SW-Systems/certware"
}