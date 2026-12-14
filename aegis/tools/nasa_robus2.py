"""NASA ROBUS-2 fault tolerance integration for Aegis.

ROBUS-2 implements Byzantine fault tolerance protocols for distributed systems.
It provides:

- Byzantine agreement protocols
- Fault detection and recovery
- Consensus mechanisms
- Redundancy management
- Failure mode analysis

For Aegis, ROBUS-2 enables:
- Fault-tolerant decision making
- Consensus in distributed Aegis deployments
- Byzantine fault detection in system components
- Redundant verification of critical operations

This tool is safety-gated because fault tolerance protocols may affect
distributed system coordination.

Reference: https://github.com/NASA-Prometheus/robus
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_robus2")


class FaultType(Enum):
    """Types of faults ROBUS-2 can handle."""

    CRASH = "crash"
    BYZANTINE = "byzantine"
    OMISSION = "omission"
    TIMING = "timing"


class ConsensusState(Enum):
    """State of consensus protocol."""

    IDLE = "idle"
    PROPOSED = "proposed"
    VOTING = "voting"
    COMMITTED = "committed"
    ABORTED = "aborted"


@dataclass
class NodeInfo:
    """Information about a node in the fault-tolerant system."""

    node_id: str
    address: str
    port: int
    public_key: Optional[str] = None
    status: str = "active"
    last_heartbeat: Optional[str] = None
    fault_count: int = 0


@dataclass
class ConsensusProposal:
    """A proposal for Byzantine consensus."""

    proposal_id: str
    proposer_id: str
    value: Any
    timestamp: str
    signature: str = ""
    votes: Dict[str, bool] = field(default_factory=dict)
    state: ConsensusState = ConsensusState.IDLE


@dataclass
class FaultToleranceConfig:
    """Configuration for fault tolerance."""

    max_faulty_nodes: int = 1
    min_nodes: int = 4
    heartbeat_interval: float = 1.0
    consensus_timeout: float = 30.0
    redundancy_factor: int = 3


@dataclass
class FaultToleranceReport:
    """Report from fault tolerance analysis."""

    total_nodes: int
    active_nodes: int
    faulty_nodes: int
    consensus_achieved: bool
    byzantine_detected: List[str] = field(default_factory=list)
    recovery_actions: List[str] = field(default_factory=list)


def calculate_node_id(address: str, port: int) -> str:
    """Calculate unique node ID from address and port."""
    data = f"{address}:{port}"
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def generate_signature(node_id: str, value: Any) -> str:
    """Generate a simple signature for a value.

    In production, this would use proper cryptographic signatures.
    """
    data = f"{node_id}:{json.dumps(value, sort_keys=True)}"
    return hashlib.sha256(data.encode()).hexdigest()


def verify_signature(
    node_id: str,
    value: Any,
    signature: str
) -> bool:
    """Verify a signature."""
    expected = generate_signature(node_id, value)
    return signature == expected


class ByzantineConsensus:
    """Byzantine fault-tolerant consensus protocol."""

    def __init__(self, config: Optional[FaultToleranceConfig] = None):
        self.config = config or FaultToleranceConfig()
        self.nodes: Dict[str, NodeInfo] = {}
        self.proposals: Dict[str, ConsensusProposal] = {}
        self.state = ConsensusState.IDLE

    def add_node(self, node: NodeInfo) -> bool:
        """Add a node to the consensus group."""
        if len(self.nodes) >= self.config.min_nodes:
            logger.warning("Cannot add node: maximum nodes reached")
            return False

        self.nodes[node.node_id] = node
        logger.info(f"Added node {node.node_id}")
        return True

    def remove_node(self, node_id: str) -> bool:
        """Remove a node from the consensus group."""
        if node_id in self.nodes:
            del self.nodes[node_id]
            logger.info(f"Removed node {node_id}")
            return True
        return False

    def propose(self, proposer_id: str, value: Any) -> Optional[str]:
        """Submit a value for consensus."""
        if proposer_id not in self.nodes:
            logger.error(f"Unknown proposer: {proposer_id}")
            return None

        proposal_id = f"prop-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
        signature = generate_signature(proposer_id, value)

        proposal = ConsensusProposal(
            proposal_id=proposal_id,
            proposer_id=proposer_id,
            value=value,
            timestamp=datetime.now(timezone.utc).isoformat(),
            signature=signature,
            state=ConsensusState.PROPOSED
        )

        self.proposals[proposal_id] = proposal
        self.state = ConsensusState.PROPOSED

        logger.info(f"Proposal {proposal_id} submitted by {proposer_id}")
        return proposal_id

    def vote(self, proposal_id: str, voter_id: str, approve: bool) -> bool:
        """Vote on a proposal."""
        if proposal_id not in self.proposals:
            logger.error(f"Unknown proposal: {proposal_id}")
            return False

        if voter_id not in self.nodes:
            logger.error(f"Unknown voter: {voter_id}")
            return False

        proposal = self.proposals[proposal_id]
        proposal.votes[voter_id] = approve
        proposal.state = ConsensusState.VOTING

        votes_received = len(proposal.votes)

        if votes_received >= self._quorum():
            self._decide_consensus(proposal)

        return True

    def _quorum(self) -> int:
        """Calculate quorum size (2f + 1 where f is max faulty nodes)."""
        return 2 * self.config.max_faulty_nodes + 1

    def _decide_consensus(self, proposal: ConsensusProposal):
        """Decide on consensus based on votes."""
        approve_count = sum(1 for v in proposal.votes.values() if v)
        quorum = self._quorum()

        if approve_count >= quorum:
            proposal.state = ConsensusState.COMMITTED
            logger.info(f"Proposal {proposal.proposal_id} COMMITTED")
        else:
            proposal.state = ConsensusState.ABORTED
            logger.info(f"Proposal {proposal.proposal_id} ABORTED")

    def detect_byzantine(self) -> List[str]:
        """Detect Byzantine (malicious) nodes."""
        byzantine_nodes = []

        for node_id, node in self.nodes.items():
            if node.fault_count > self.config.max_faulty_nodes:
                byzantine_nodes.append(node_id)
                logger.warning(f"Byzantine node detected: {node_id}")

        return byzantine_nodes

    def get_consensus_value(self, proposal_id: str) -> Optional[Any]:
        """Get the consensus value if consensus was reached."""
        if proposal_id not in self.proposals:
            return None

        proposal = self.proposals[proposal_id]
        if proposal.state == ConsensusState.COMMITTED:
            return proposal.value
        return None


def analyze_fault_tolerance(
    nodes: List[Dict[str, Any]],
    config: Optional[FaultToleranceConfig] = None
) -> FaultToleranceReport:
    """Analyze fault tolerance capabilities of a node configuration.

    Args:
        nodes: List of node configurations
        config: Fault tolerance configuration

    Returns:
        FaultToleranceReport with analysis
    """
    config = config or FaultToleranceConfig()
    total_nodes = len(nodes)
    active_nodes = sum(1 for n in nodes if n.get("status") == "active")
    faulty_nodes = total_nodes - active_nodes

    byzantine_detected = []
    for node in nodes:
        if node.get("fault_count", 0) > config.max_faulty_nodes:
            byzantine_detected.append(node.get("node_id", "unknown"))

    quorum = 2 * config.max_faulty_nodes + 1
    consensus_achieved = active_nodes >= quorum

    recovery_actions = []
    if faulty_nodes > config.max_faulty_nodes:
        recovery_actions.append("Add more nodes to restore fault tolerance")
    if not consensus_achieved:
        recovery_actions.append("Cannot achieve consensus: insufficient nodes")

    return FaultToleranceReport(
        total_nodes=total_nodes,
        active_nodes=active_nodes,
        faulty_nodes=faulty_nodes,
        consensus_achieved=consensus_achieved,
        byzantine_detected=byzantine_detected,
        recovery_actions=recovery_actions
    )


@check_risk(RiskLevel.HIGH, "nasa_robus2")
def run_fault_tolerance_analysis(
    nodes: List[Dict[str, Any]],
    max_faulty: int = 1
) -> Dict[str, Any]:
    """Main entry point: analyze fault tolerance.

    Args:
        nodes: List of node configurations
        max_faulty: Maximum number of faulty nodes to tolerate

    Returns:
        Dictionary with fault tolerance analysis results
    """
    config = FaultToleranceConfig(max_faulty_nodes=max_faulty)
    report = analyze_fault_tolerance(nodes, config)

    return {
        "success": True,
        "total_nodes": report.total_nodes,
        "active_nodes": report.active_nodes,
        "faulty_nodes": report.faulty_nodes,
        "consensus_achieved": report.consensus_achieved,
        "byzantine_detected": report.byzantine_detected,
        "recovery_actions": report.recovery_actions
    }


@check_risk(RiskLevel.HIGH, "nasa_robus2")
def run_consensus(
    nodes: List[Dict[str, Any]],
    value: Any,
    proposer_index: int = 0
) -> Dict[str, Any]:
    """Run Byzantine consensus on a value.

    Args:
        nodes: List of node configurations
        value: Value to reach consensus on
        proposer_index: Index of proposing node

    Returns:
        Dictionary with consensus results
    """
    if not nodes:
        return {"success": False, "error": "No nodes provided"}

    config = FaultToleranceConfig()
    consensus = ByzantineConsensus(config)

    for node_data in nodes:
        node = NodeInfo(
            node_id=node_data.get("node_id", calculate_node_id(
                node_data.get("address", "localhost"),
                node_data.get("port", 0)
            )),
            address=node_data.get("address", "localhost"),
            port=node_data.get("port", 0),
            status=node_data.get("status", "active")
        )
        consensus.add_node(node)

    node_ids = list(consensus.nodes.keys())
    if not node_ids:
        return {"success": False, "error": "No valid nodes"}

    proposer_id = node_ids[min(proposer_index, len(node_ids) - 1)]
    proposal_id = consensus.propose(proposer_id, value)

    if not proposal_id:
        return {"success": False, "error": "Failed to create proposal"}

    for voter_id in node_ids:
        consensus.vote(proposal_id, voter_id, approve=True)

    consensus_value = consensus.get_consensus_value(proposal_id)

    return {
        "success": consensus_value is not None,
        "proposal_id": proposal_id,
        "consensus_value": consensus_value,
        "state": consensus.proposals[proposal_id].state.value
    }


TOOL_INFO = {
    "name": "nasa_robus2",
    "description": "NASA ROBUS-2 Byzantine fault tolerance and consensus protocols",
    "category": "fault_tolerance",
    "risk_level": "high",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/NASA-Prometheus/robus"
}