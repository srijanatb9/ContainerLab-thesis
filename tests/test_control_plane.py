"""
Control-plane tests: OSPF adjacencies, BGP sessions, and routing table entries.

Run:
    pytest tests/test_control_plane.py -v
"""
import json
import re

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ALL_NODES = [
    "clab-network-lab-r1",
    "clab-network-lab-r2",
    "clab-network-lab-r3",
    "clab-network-lab-r4",
    "clab-network-lab-r5",
]

BGP_NODES = [
    "clab-network-lab-r1",
    "clab-network-lab-r2",
    "clab-network-lab-r3",
]

# (node, prefix) pairs that MUST appear in each node's routing table
EXPECTED_ROUTES = [
    ("clab-network-lab-r1", "10.0.0.2"),   # r1 must know r2 loopback
    ("clab-network-lab-r1", "10.0.0.3"),   # r1 must know r3 loopback
    ("clab-network-lab-r1", "10.0.0.4"),   # r1 must know r4 loopback
    ("clab-network-lab-r1", "10.0.0.5"),   # r1 must know r5 loopback
    ("clab-network-lab-r2", "10.0.0.1"),   # r2 must know r1 loopback
    ("clab-network-lab-r2", "10.0.0.3"),   # r2 must know r3 loopback
    ("clab-network-lab-r3", "10.0.0.1"),   # r3 must know r1 loopback
    ("clab-network-lab-r3", "10.0.0.2"),   # r3 must know r2 loopback
    ("clab-network-lab-r4", "10.0.0.1"),   # r4 must know r1 loopback
    ("clab-network-lab-r5", "10.0.0.1"),   # r5 must know r1 loopback
]


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def to_str(value) -> str:
    """Normalise a fact value (dict, list, or str) to a plain string."""
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value) if value else ""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("hostname", ALL_NODES)
def test_facts_collected(all_facts, hostname):
    """Fact collection must succeed for every node."""
    assert not all_facts[hostname]["failed"], (
        f"{hostname}: fact collection failed"
    )


@pytest.mark.parametrize("hostname", ALL_NODES)
def test_ospf_full(all_facts, hostname):
    """Every node must have at least one OSPF neighbor in Full state."""
    node = all_facts[hostname]
    assert not node["failed"], f"{hostname}: fact collection failed"

    ospf_raw = to_str(node["data"].get("ospf_neighbors", ""))
    assert re.search(r"\bfull\b", ospf_raw, re.IGNORECASE), (
        f"{hostname}: no OSPF neighbor in Full state.\n"
        f"Output snippet: {ospf_raw[:400]}"
    )


@pytest.mark.parametrize("hostname", BGP_NODES)
def test_bgp_established(all_facts, hostname):
    """BGP-enabled nodes must have at least one session in Established state."""
    node = all_facts[hostname]
    assert not node["failed"], f"{hostname}: fact collection failed"

    bgp_raw = to_str(node["data"].get("bgp_neighbors", ""))
    established = re.search(r"\bestablished\b", bgp_raw, re.IGNORECASE) or (
        re.search(r"\d{2}:\d{2}:\d{2}", bgp_raw) and "never" not in bgp_raw
    )
    assert established, (
        f"{hostname}: no BGP session in Established state.\n"
        f"Output snippet: {bgp_raw[:400]}"
    )


@pytest.mark.parametrize("hostname", ALL_NODES)
def test_ospf_neighbor_count(all_facts, hostname):
    """
    Verify the expected number of OSPF neighbors per node:
      r1 → 2 (r2, r3)
      r2 → 2 (r1, r4)
      r3 → 2 (r1, r5)
      r4 → 1 (r2)
      r5 → 1 (r3)
    """
    expected = {
        "clab-network-lab-r1": 2,
        "clab-network-lab-r2": 2,
        "clab-network-lab-r3": 2,
        "clab-network-lab-r4": 1,
        "clab-network-lab-r5": 1,
    }
    node = all_facts[hostname]
    assert not node["failed"], f"{hostname}: fact collection failed"

    ospf_raw = to_str(node["data"].get("ospf_neighbors", ""))
    count = len(re.findall(r"\bfull\b", ospf_raw, re.IGNORECASE))
    assert count == expected[hostname], (
        f"{hostname}: expected {expected[hostname]} Full OSPF neighbor(s), "
        f"found {count}.\nOutput snippet: {ospf_raw[:400]}"
    )


@pytest.mark.parametrize("hostname,prefix", EXPECTED_ROUTES)
def test_route_present(all_facts, hostname, prefix):
    """Expected loopback prefixes must appear in each node's routing table."""
    node = all_facts[hostname]
    assert not node["failed"], f"{hostname}: fact collection failed"

    route_raw = to_str(node["data"].get("route_table", ""))
    assert prefix in route_raw, (
        f"{hostname}: route to {prefix} not found in routing table.\n"
        f"Output snippet: {route_raw[:400]}"
    )


@pytest.mark.parametrize("hostname", ALL_NODES)
def test_no_ospf_exstart(all_facts, hostname):
    """No OSPF neighbor should be stuck in ExStart or Exchange state."""
    node = all_facts[hostname]
    assert not node["failed"], f"{hostname}: fact collection failed"

    ospf_raw = to_str(node["data"].get("ospf_neighbors", ""))
    assert not re.search(r"\b(exstart|exchange)\b", ospf_raw, re.IGNORECASE), (
        f"{hostname}: OSPF neighbor stuck in ExStart/Exchange state.\n"
        f"Output snippet: {ospf_raw[:400]}"
    )
