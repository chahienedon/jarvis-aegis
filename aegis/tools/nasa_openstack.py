"""NASA OpenStack integration for Aegis.

NASA's OpenStack contributions include cloud infrastructure tools. This module
provides cloud resource management patterns:

- Virtual machine management
- Network configuration
- Storage management
- Identity management
- Compute scheduling

For Aegis, this enables:
- Cloud resource orchestration
- Infrastructure as code patterns
- Multi-cloud management
- Resource optimization

This tool is safety-gated because cloud operations affect infrastructure.

Reference: https://openstack.org
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_openstack")


class VMState(Enum):
    """Virtual machine states."""

    BUILD = "build"
    RUNNING = "running"
    STOPPED = "stopped"
    PAUSED = "paused"
    SUSPENDED = "suspended"
    ERROR = "error"
    DELETED = "deleted"


class VolumeState(Enum):
    """Volume states."""

    AVAILABLE = "available"
    IN_USE = "in-use"
    ERROR = "error"
    CREATING = "creating"
    DELETING = "deleting"


@dataclass
class Flavor:
    """VM flavor (size)."""

    flavor_id: str
    name: str
    vcpus: int
    ram_mb: int
    disk_gb: int


@dataclass
class VirtualMachine:
    """A virtual machine."""

    vm_id: str
    name: str
    flavor: Flavor
    state: VMState = VMState.BUILD
    ip_address: Optional[str] = None
    image_id: str = ""
    created_at: str = ""
    metadata: Dict[str, str] = field(default_factory=dict)


@dataclass
class Volume:
    """A block storage volume."""

    volume_id: str
    name: str
    size_gb: int
    state: VolumeState = VolumeState.CREATING
    attached_to: Optional[str] = None
    created_at: str = ""


@dataclass
class Network:
    """A virtual network."""

    network_id: str
    name: str
    cidr: str
    subnet_id: str = ""
    gateway: str = ""
    dhcp_enabled: bool = True


@dataclass
class SecurityGroup:
    """A security group."""

    group_id: str
    name: str
    rules: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class CloudProject:
    """A cloud project/tenant."""

    project_id: str
    name: str
    vms: List[VirtualMachine] = field(default_factory=list)
    volumes: List[Volume] = field(default_factory=list)
    networks: List[Network] = field(default_factory=list)
    security_groups: List[SecurityGroup] = field(default_factory=list)


def create_project(name: str) -> CloudProject:
    """Create a cloud project."""
    return CloudProject(
        project_id=f"proj-{uuid.uuid4().hex[:8]}",
        name=name
    )


def create_flavor(
    name: str,
    vcpus: int,
    ram_mb: int,
    disk_gb: int
) -> Flavor:
    """Create a VM flavor."""
    return Flavor(
        flavor_id=f"flavor-{uuid.uuid4().hex[:8]}",
        name=name,
        vcpus=vcpus,
        ram_mb=ram_mb,
        disk_gb=disk_gb
    )


def create_vm(
    project: CloudProject,
    name: str,
    flavor: Flavor,
    image_id: str = ""
) -> VirtualMachine:
    """Create a virtual machine."""
    vm = VirtualMachine(
        vm_id=f"vm-{uuid.uuid4().hex[:8]}",
        name=name,
        flavor=flavor,
        image_id=image_id,
        created_at=datetime.now(timezone.utc).isoformat()
    )
    project.vms.append(vm)
    return vm


def create_volume(
    project: CloudProject,
    name: str,
    size_gb: int
) -> Volume:
    """Create a volume."""
    volume = Volume(
        volume_id=f"vol-{uuid.uuid4().hex[:8]}",
        name=name,
        size_gb=size_gb,
        created_at=datetime.now(timezone.utc).isoformat()
    )
    project.volumes.append(volume)
    return volume


def create_network(
    project: CloudProject,
    name: str,
    cidr: str,
    gateway: str = ""
) -> Network:
    """Create a network."""
    network = Network(
        network_id=f"net-{uuid.uuid4().hex[:8]}",
        name=name,
        cidr=cidr,
        gateway=gateway
    )
    project.networks.append(network)
    return network


def create_security_group(
    project: CloudProject,
    name: str,
    rules: Optional[List[Dict[str, Any]]] = None
) -> SecurityGroup:
    """Create a security group."""
    sg = SecurityGroup(
        group_id=f"sg-{uuid.uuid4().hex[:8]}",
        name=name,
        rules=rules or []
    )
    project.security_groups.append(sg)
    return sg


def get_project_summary(project: CloudProject) -> Dict[str, Any]:
    """Get project resource summary."""
    total_vcpus = sum(vm.flavor.vcpus for vm in project.vms if vm.state == VMState.RUNNING)
    total_ram = sum(vm.flavor.ram_mb for vm in project.vms if vm.state == VMState.RUNNING)
    total_disk = sum(vol.size_gb for vol in project.volumes)

    return {
        "project_id": project.project_id,
        "name": project.name,
        "vms": {
            "total": len(project.vms),
            "running": sum(1 for v in project.vms if v.state == VMState.RUNNING),
            "stopped": sum(1 for v in project.vms if v.state == VMState.STOPPED),
            "total_vcpus": total_vcpus,
            "total_ram_mb": total_ram
        },
        "volumes": {
            "total": len(project.volumes),
            "total_gb": total_disk
        },
        "networks": len(project.networks),
        "security_groups": len(project.security_groups)
    }


@check_risk(RiskLevel.HIGH, "nasa_openstack")
def provision_infrastructure(
    project_name: str,
    vms: List[Dict[str, Any]],
    networks: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """Main entry point: provision cloud infrastructure.

    Args:
        project_name: Project name
        vms: VM specifications
        networks: Network specifications

    Returns:
        Dictionary with provisioning results
    """
    project = create_project(project_name)

    created_vms = []
    for vm_config in vms:
        flavor = create_flavor(
            name=vm_config.get("flavor", "small"),
            vcpus=vm_config.get("vcpus", 1),
            ram_mb=vm_config.get("ram_mb", 1024),
            disk_gb=vm_config.get("disk_gb", 10)
        )
        vm = create_vm(project, vm_config.get("name", "vm"), flavor)
        vm.state = VMState.RUNNING
        created_vms.append({
            "id": vm.vm_id,
            "name": vm.name,
            "state": vm.state.value
        })

    created_networks = []
    if networks:
        for net_config in networks:
            network = create_network(
                project,
                net_config.get("name", "network"),
                net_config.get("cidr", "10.0.0.0/24")
            )
            created_networks.append({
                "id": network.network_id,
                "name": network.name,
                "cidr": network.cidr
            })

    summary = get_project_summary(project)

    return {
        "success": True,
        "project_id": project.project_id,
        "vms": created_vms,
        "networks": created_networks,
        "summary": summary
    }


TOOL_INFO = {
    "name": "nasa_openstack",
    "description": "NASA OpenStack cloud infrastructure management patterns",
    "category": "cloud",
    "risk_level": "high",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://openstack.org"
}