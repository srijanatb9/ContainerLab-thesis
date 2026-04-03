"""
Failure scenario tests: simulate link failures and verify reconvergence.

Each test class follows the same pattern:
  1. Baseline  — assert the network is healthy before the test
  2. Failure   — bring a link down and wait for reconvergence
  3. Verify    — assert the network has adapted (sessions/routes lost)
  4. Restore   — bring the link back up and wait for recovery
  5. Recover   — assert the network is fully healthy again

Vendor-aware link manipulation:
  - FRR (r2, r4) : ip link set <iface> down/up  (accessible in container namespace)
  - VyOS (r3, r5): vtysh interface shutdown/no shutdown
                   (VyOS moves data-plane ifaces to an internal namespace;
                    ip link is not accessible via docker exec)

Run:
    pytest tests/test_failure_scenarios.py -v

WARNING: These tests are disruptive — they temporarily bring links down.
         Run them separately from test_control_plane.py and test_data_plane.py.
"""
import re
import subprocess
import time

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CONVERGENCE_WAIT = 20   # seconds to wait after triggering a failure
RECOVERY_WAIT    = 60   # seconds to wait after restoring a link

LOOPBACKS = {
    "clab-network-lab-r1": "10.0.0.1",
    "clab-network-lab-r2": "10.0.0.2",
    "clab-network-lab-r3": "10.0.0.3",
    "clab-network-lab-r4": "10.0.0.4",
    "clab-network-lab-r5": "10.0.0.5",
}


# ---------------------------------------------------------------------------
# Helpers — command execution
# ---------------------------------------------------------------------------

def docker_exec(container: str, cmd: str, use_bash: bool = True) -> tuple[int, str]:
    """Run a command inside a container. Returns (returncode, output)."""
    if use_bash:
        args = ["docker", "exec", container, "bash", "-c", cmd]
    else:
        args = ["docker", "exec", container] + cmd.split()
    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    return result.returncode, (result.stdout + result.stderr).strip()


def vyos_exec(container: str, cmd: str) -> tuple[int, str]:
    """Run a vtysh command inside a VyOS container via vbash."""
    result = subprocess.run(
        ["docker", "exec", container, "vbash", "-c", cmd],
        capture_output=True, text=True, timeout=15,
    )
    return result.returncode, (result.stdout + result.stderr).strip()


# ---------------------------------------------------------------------------
# Helpers — link manipulation (vendor-aware)
# ---------------------------------------------------------------------------

def link_down_frr(container: str, interface: str) -> None:
    """Bring a FRR container interface down at kernel level."""
    subprocess.run(
        ["docker", "exec", container, "ip", "link", "set", interface, "down"],
        check=True,
    )


def link_up_frr(container: str, interface: str) -> None:
    """Bring a FRR container interface back up at kernel level."""
    subprocess.run(
        ["docker", "exec", container, "ip", "link", "set", interface, "up"],
        check=True,
    )


def link_down_vyos(container: str, interface: str) -> None:
    """Admin-down a VyOS interface via vtysh (VyOS hides ifaces from ip link)."""
    cmd = f"vtysh -c 'configure terminal' -c 'interface {interface}' -c 'shutdown'"
    vyos_exec(container, cmd)


def link_up_vyos(container: str, interface: str) -> None:
    """Admin-up a VyOS interface via vtysh."""
    cmd = f"vtysh -c 'configure terminal' -c 'interface {interface}' -c 'no shutdown'"
    vyos_exec(container, cmd)


# ---------------------------------------------------------------------------
# Helpers — network state checks
# ---------------------------------------------------------------------------

def ospf_neighbor_count(container: str, vendor: str = "frr") -> int:
    """Return the number of OSPF neighbors in Full state."""
    if vendor == "vyos":
        _, out = vyos_exec(container, "vtysh -c 'show ip ospf neighbor'")
    else:
        _, out = docker_exec(container, "vtysh -c 'show ip ospf neighbor'")
    return len(re.findall(r"\bfull\b", out, re.IGNORECASE))


def bgp_is_established(container: str, vendor: str = "frr") -> bool:
    """Return True if at least one BGP session is Established.

    FRR/VyOS: peer line where the State/PfxRcd column is not a down-state keyword.
    Down-state keywords: Idle, Connect, Active, OpenSent, OpenConfirm.
    """
    _down_states = re.compile(
        r"\b(Idle|Connect|Active|OpenSent|OpenConfirm)\b", re.IGNORECASE
    )
    if vendor == "vyos":
        _, out = vyos_exec(container, "vtysh -c 'show ip bgp summary'")
    else:
        _, out = docker_exec(container, "vtysh -c 'show ip bgp summary'")

    if re.search(r"\bestablished\b", out, re.IGNORECASE):
        return True
    for line in out.splitlines():
        if re.match(r"\s*\d+\.\d+\.\d+\.\d+", line):
            m = re.search(r"\d{2}:\d{2}:\d{2}\s+(\S+)", line)
            if m and not _down_states.match(m.group(1)):
                return True
    return False


def route_exists(container: str, prefix: str, vendor: str = "frr") -> bool:
    """Return True if a prefix appears in the container's routing table."""
    if vendor == "vyos":
        _, out = vyos_exec(container, "vtysh -c 'show ip route'")
    else:
        _, out = docker_exec(container, "vtysh -c 'show ip route'")
    return prefix in out


def ping_ok(src: str, dst_ip: str, count: int = 3) -> bool:
    """Ping dst_ip from src container's loopback. Returns True if successful."""
    src_ip = LOOPBACKS[src]
    result = subprocess.run(
        ["docker", "exec", src,
         "ping", "-c", str(count), "-W", "2", "-I", src_ip, dst_ip],
        capture_output=True, text=True, timeout=20,
    )
    return result.returncode == 0


# ---------------------------------------------------------------------------
# Safety fixture — restore all links before running any test class
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True, scope="class")
def ensure_links_up():
    """
    Restore all links to UP state before each test class.
    Prevents cascading failures if a previous test run crashed mid-test.
    """
    # Restore FRR links via ip link
    for container, iface in [
        ("clab-network-lab-r2", "eth1"),
        ("clab-network-lab-r2", "eth2"),
        ("clab-network-lab-r4", "eth1"),
    ]:
        try:
            link_up_frr(container, iface)
        except Exception:
            pass

    # Restore VyOS links via vtysh
    for container, iface in [
        ("clab-network-lab-r3", "eth1"),
        ("clab-network-lab-r3", "eth2"),
        ("clab-network-lab-r5", "eth1"),
    ]:
        try:
            link_up_vyos(container, iface)
        except Exception:
            pass

    time.sleep(5)   # brief settle time after restoration
    yield           # run the test class
    # (no teardown needed — each class restores its own links)


# ---------------------------------------------------------------------------
# Scenario 1: r2 ↔ r1 link failure  (FRR ↔ SR Linux)
# ---------------------------------------------------------------------------

class TestR2R1LinkFailure:
    """
    Simulate failure of the r2–r1 link (r2 eth1).

    Expected:
    - r2 loses OSPF/BGP session with r1
    - r4 (behind r2) loses routes to r1 and beyond
    - Full recovery after link is restored
    """

    def test_01_baseline_r2_ospf_full(self):
        """Baseline: r2 must have 2 Full OSPF neighbors."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 2, f"Baseline failed: r2 has {count} OSPF neighbors (expected 2)"

    def test_02_baseline_r2_bgp_established(self):
        """Baseline: r2 BGP session to r1 must be Established."""
        assert bgp_is_established("clab-network-lab-r2"), \
            "Baseline failed: r2 BGP not Established"

    def test_03_baseline_r4_has_r1_route(self):
        """Baseline: r4 must have a route to r1 loopback (10.0.0.1)."""
        assert route_exists("clab-network-lab-r4", "10.0.0.1"), \
            "Baseline failed: r4 missing route to 10.0.0.1"

    def test_04_trigger_link_failure(self):
        """Bring down r2 eth1 (r2–r1 link) and wait for reconvergence."""
        link_down_frr("clab-network-lab-r2", "eth1")
        time.sleep(CONVERGENCE_WAIT)

    def test_05_r2_ospf_loses_r1_neighbor(self):
        """After failure: r2 should have only 1 OSPF neighbor (r4, not r1)."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 1, \
            f"Expected r2 to have 1 OSPF neighbor after failure, got {count}"

    def test_06_r2_bgp_session_down(self):
        """After failure: r2 BGP session to r1 must be down."""
        assert not bgp_is_established("clab-network-lab-r2"), \
            "r2 BGP session still Established after link failure"

    def test_07_r4_loses_r1_route(self):
        """After failure: r4 must not have a route to r1 (10.0.0.1)."""
        assert not route_exists("clab-network-lab-r4", "10.0.0.1"), \
            "r4 still has route to 10.0.0.1 after r2-r1 link failure"

    def test_08_r2_cannot_ping_r1(self):
        """After failure: r2 must not be able to ping r1 loopback."""
        assert not ping_ok("clab-network-lab-r2", "10.0.0.1", count=2), \
            "r2 can still ping r1 after link failure"

    def test_09_restore_link(self):
        """Restore r2 eth1 and wait for full recovery."""
        link_up_frr("clab-network-lab-r2", "eth1")
        time.sleep(RECOVERY_WAIT)

    def test_10_r2_ospf_recovers(self):
        """After recovery: r2 must have 2 Full OSPF neighbors again."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 2, \
            f"r2 OSPF did not recover: expected 2, got {count}"

    def test_11_r2_bgp_recovers(self):
        """After recovery: r2 BGP session to r1 must be Established again."""
        assert bgp_is_established("clab-network-lab-r2"), \
            "r2 BGP did not recover after link restoration"

    def test_12_r4_route_recovers(self):
        """After recovery: r4 must have the route to r1 loopback again."""
        assert route_exists("clab-network-lab-r4", "10.0.0.1"), \
            "r4 route to 10.0.0.1 did not recover"

    def test_13_r2_can_ping_r1(self):
        """After recovery: r2 must be able to ping r1 loopback again."""
        assert ping_ok("clab-network-lab-r2", "10.0.0.1"), \
            "r2 cannot ping r1 after link restoration"


# ---------------------------------------------------------------------------
# Scenario 2: r3 ↔ r1 link failure  (VyOS ↔ SR Linux)
# ---------------------------------------------------------------------------

class TestR3R1LinkFailure:
    """
    Simulate failure of the r3–r1 link (r3 eth1 admin-down via vtysh).

    Expected:
    - r3 loses OSPF/BGP session with r1
    - r5 (behind r3) loses routes to r1 and beyond
    - Full recovery after link is restored
    """

    def test_01_baseline_r3_ospf_full(self):
        """Baseline: r3 must have 2 Full OSPF neighbors."""
        count = ospf_neighbor_count("clab-network-lab-r3", vendor="vyos")
        assert count == 2, f"Baseline failed: r3 has {count} OSPF neighbors (expected 2)"

    def test_02_baseline_r3_bgp_established(self):
        """Baseline: r3 BGP session to r1 must be Established."""
        assert bgp_is_established("clab-network-lab-r3", vendor="vyos"), \
            "Baseline failed: r3 BGP not Established"

    def test_03_baseline_r5_has_r1_route(self):
        """Baseline: r5 must have a route to r1 loopback (10.0.0.1)."""
        assert route_exists("clab-network-lab-r5", "10.0.0.1", vendor="vyos"), \
            "Baseline failed: r5 missing route to 10.0.0.1"

    def test_04_trigger_link_failure(self):
        """Admin-down r3 eth1 (r3–r1 link) via vtysh and wait for reconvergence."""
        link_down_vyos("clab-network-lab-r3", "eth1")
        time.sleep(CONVERGENCE_WAIT)

    def test_05_r3_ospf_loses_r1_neighbor(self):
        """After failure: r3 should have only 1 OSPF neighbor (r5)."""
        count = ospf_neighbor_count("clab-network-lab-r3", vendor="vyos")
        assert count == 1, \
            f"Expected r3 to have 1 OSPF neighbor after failure, got {count}"

    def test_06_r3_bgp_session_down(self):
        """After failure: r3 BGP session to r1 must be down."""
        assert not bgp_is_established("clab-network-lab-r3", vendor="vyos"), \
            "r3 BGP session still Established after link failure"

    def test_07_r5_loses_r1_route(self):
        """After failure: r5 must not have a route to r1 (10.0.0.1)."""
        assert not route_exists("clab-network-lab-r5", "10.0.0.1", vendor="vyos"), \
            "r5 still has route to 10.0.0.1 after r3-r1 link failure"

    def test_08_restore_link(self):
        """Restore r3 eth1 via vtysh and wait for full recovery."""
        link_up_vyos("clab-network-lab-r3", "eth1")
        time.sleep(RECOVERY_WAIT)

    def test_09_r3_ospf_recovers(self):
        """After recovery: r3 must have 2 Full OSPF neighbors again."""
        count = ospf_neighbor_count("clab-network-lab-r3", vendor="vyos")
        assert count == 2, \
            f"r3 OSPF did not recover: expected 2, got {count}"

    def test_10_r3_bgp_recovers(self):
        """After recovery: r3 BGP session to r1 must be Established again."""
        assert bgp_is_established("clab-network-lab-r3", vendor="vyos"), \
            "r3 BGP did not recover after link restoration"

    def test_11_r5_route_recovers(self):
        """After recovery: r5 must have the route to r1 loopback again."""
        assert route_exists("clab-network-lab-r5", "10.0.0.1", vendor="vyos"), \
            "r5 route to 10.0.0.1 did not recover"


# ---------------------------------------------------------------------------
# Scenario 3: r2 ↔ r4 link failure  (FRR ↔ FRR, downstream/stub link)
# ---------------------------------------------------------------------------

class TestR2R4LinkFailure:
    """
    Simulate failure of the r2–r4 downstream link (r4 eth1).

    Expected:
    - r4 loses all OSPF neighbors and all routes (isolated)
    - r2 loses r4 as an OSPF neighbor
    - r1, r3 are unaffected (r4 is a stub node)
    - Full recovery after link is restored
    """

    def test_01_baseline_r4_ospf_full(self):
        """Baseline: r4 must have 1 Full OSPF neighbor (r2)."""
        count = ospf_neighbor_count("clab-network-lab-r4")
        assert count == 1, f"Baseline failed: r4 has {count} OSPF neighbors (expected 1)"

    def test_02_baseline_r2_has_two_neighbors(self):
        """Baseline: r2 must have 2 Full OSPF neighbors (r1 and r4)."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 2, f"Baseline failed: r2 has {count} OSPF neighbors (expected 2)"

    def test_03_trigger_link_failure(self):
        """Bring down r4 eth1 (r4–r2 link) and wait for reconvergence."""
        link_down_frr("clab-network-lab-r4", "eth1")
        time.sleep(CONVERGENCE_WAIT)

    def test_04_r4_loses_all_ospf_neighbors(self):
        """After failure: r4 must have 0 OSPF neighbors (isolated)."""
        count = ospf_neighbor_count("clab-network-lab-r4")
        assert count == 0, \
            f"Expected r4 to have 0 OSPF neighbors after failure, got {count}"

    def test_05_r4_loses_all_routes(self):
        """After failure: r4 must not have a route to r1 loopback."""
        assert not route_exists("clab-network-lab-r4", "10.0.0.1"), \
            "r4 still has route to 10.0.0.1 after link failure"

    def test_06_r2_loses_r4_neighbor(self):
        """After failure: r2 should have only 1 OSPF neighbor (r1)."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 1, \
            f"Expected r2 to have 1 OSPF neighbor after r4 failure, got {count}"

    def test_07_restore_link(self):
        """Restore r4 eth1 and wait for full recovery."""
        link_up_frr("clab-network-lab-r4", "eth1")
        time.sleep(RECOVERY_WAIT)

    def test_08_r4_ospf_recovers(self):
        """After recovery: r4 must have 1 Full OSPF neighbor again."""
        count = ospf_neighbor_count("clab-network-lab-r4")
        assert count == 1, \
            f"r4 OSPF did not recover: expected 1, got {count}"

    def test_09_r4_route_recovers(self):
        """After recovery: r4 must have the route to r1 loopback again."""
        assert route_exists("clab-network-lab-r4", "10.0.0.1"), \
            "r4 route to 10.0.0.1 did not recover"

    def test_10_r2_recovers_r4_neighbor(self):
        """After recovery: r2 must have 2 Full OSPF neighbors again."""
        count = ospf_neighbor_count("clab-network-lab-r2")
        assert count == 2, \
            f"r2 OSPF did not recover: expected 2, got {count}"
