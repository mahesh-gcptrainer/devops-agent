"""GCP Compute Engine operations exposed as agent tools.

Each function returns a JSON-serializable dict so it can be handed back to
Gemini as a function-call result.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from google.cloud import compute_v1

log = logging.getLogger(__name__)

PROJECT_ID = os.environ["GCP_PROJECT_ID"]


def _instances() -> compute_v1.InstancesClient:
    return compute_v1.InstancesClient()


def _firewalls() -> compute_v1.FirewallsClient:
    return compute_v1.FirewallsClient()


def _zones() -> compute_v1.ZonesClient:
    return compute_v1.ZonesClient()


def find_instance(instance_name: str) -> dict[str, Any]:
    """Locate a VM by name across every zone in the project.

    Returns {found, zone, status, self_link, network_tags} or {found: False}.
    """
    agg = _instances().aggregated_list(
        request=compute_v1.AggregatedListInstancesRequest(
            project=PROJECT_ID,
            filter=f"name eq {instance_name}",
        )
    )
    for _, scoped in agg:
        for inst in scoped.instances:
            if inst.name == instance_name:
                zone = inst.zone.rsplit("/", 1)[-1]
                return {
                    "found": True,
                    "name": inst.name,
                    "zone": zone,
                    "status": inst.status,
                    "self_link": inst.self_link,
                    "network_tags": list(inst.tags.items) if inst.tags else [],
                }
    return {"found": False, "name": instance_name}


def get_instance_status(instance_name: str, zone: str) -> dict[str, Any]:
    """Return current status of a VM (RUNNING, TERMINATED, STOPPING, ...)."""
    inst = _instances().get(project=PROJECT_ID, zone=zone, instance=instance_name)
    return {
        "name": inst.name,
        "zone": zone,
        "status": inst.status,
        "network_tags": list(inst.tags.items) if inst.tags else [],
    }


def start_instance(instance_name: str, zone: str) -> dict[str, Any]:
    """Start a VM. Waits up to ~60s for the operation to complete."""
    op = _instances().start(project=PROJECT_ID, zone=zone, instance=instance_name)
    op.result(timeout=60)
    final = _instances().get(project=PROJECT_ID, zone=zone, instance=instance_name)
    log.info("Started VM %s/%s status=%s", zone, instance_name, final.status)
    return {"name": instance_name, "zone": zone, "status": final.status, "started": True}


def list_firewall_rules(network_tag: str | None = None) -> dict[str, Any]:
    """List firewall rules in the project. Optionally filter by target tag.

    Returns rules with their disabled state so the agent can decide which to
    re-enable.
    """
    rules: list[dict[str, Any]] = []
    for fw in _firewalls().list(project=PROJECT_ID):
        if network_tag and network_tag not in (fw.target_tags or []):
            continue
        rules.append(
            {
                "name": fw.name,
                "disabled": fw.disabled,
                "direction": fw.direction,
                "priority": fw.priority,
                "network": fw.network.rsplit("/", 1)[-1],
                "target_tags": list(fw.target_tags or []),
                "source_ranges": list(fw.source_ranges or []),
            }
        )
    return {"rules": rules, "count": len(rules)}


def enable_firewall_rule(rule_name: str) -> dict[str, Any]:
    """Re-enable a firewall rule by clearing its `disabled` flag."""
    fw = _firewalls().get(project=PROJECT_ID, firewall=rule_name)
    if not fw.disabled:
        return {"name": rule_name, "already_enabled": True, "changed": False}

    patch = compute_v1.Firewall(name=rule_name, disabled=False)
    op = _firewalls().patch(project=PROJECT_ID, firewall=rule_name, firewall_resource=patch)
    op.result(timeout=60)
    log.info("Enabled firewall rule %s", rule_name)
    return {"name": rule_name, "changed": True, "disabled": False}


TOOL_REGISTRY = {
    "find_instance": find_instance,
    "get_instance_status": get_instance_status,
    "start_instance": start_instance,
    "list_firewall_rules": list_firewall_rules,
    "enable_firewall_rule": enable_firewall_rule,
}
