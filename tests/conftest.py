"""
Shared pytest fixtures for the ContainerLab network-lab test suite.

All fixtures are session-scoped: Nornir is initialised once and facts are
collected from every node once, then reused across all test modules.
"""
import importlib.util
import os

import pytest
from nornir import InitNornir

TESTS_DIR    = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
NORNIR_CONFIG = os.path.join(PROJECT_ROOT, "nornir", "config.yml")

# ---------------------------------------------------------------------------
# Load collect_facts.py without clashing with the installed 'nornir' package
# ---------------------------------------------------------------------------
_spec = importlib.util.spec_from_file_location(
    "collect_facts",
    os.path.join(PROJECT_ROOT, "nornir", "collect_facts.py"),
)
_cf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cf)
collect_facts = _cf.collect_facts


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def nr():
    """Initialised Nornir instance for the full inventory."""
    return InitNornir(config_file=NORNIR_CONFIG)


@pytest.fixture(scope="session")
def all_facts(nr):
    """
    Collect OSPF / BGP / route facts from every node once per test session.

    Returns a dict keyed by hostname:
        {
            "failed":   bool,
            "data":     dict | None,   # ospf_neighbors, bgp_neighbors, route_table
            "vendor":   str,           # srlinux | frr | vyos
            "has_bgp":  bool,
        }
    """
    results = nr.run(task=collect_facts)
    facts = {}
    for hostname, multi_result in results.items():
        host = nr.inventory.hosts[hostname]
        facts[hostname] = {
            "failed":  multi_result.failed,
            "data":    multi_result[0].result if not multi_result.failed else None,
            "vendor":  host.data.get("vendor", ""),
            "has_bgp": host.data.get("has_bgp", False),
        }
    return facts
