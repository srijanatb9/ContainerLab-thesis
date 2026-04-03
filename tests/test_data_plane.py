"""
Data-plane tests: ping reachability across all node loopbacks.

Every node must be able to reach every other node's loopback IP, confirming
that routing (OSPF + BGP) is not just converged in the control plane but is
also forwarding traffic correctly in the data plane.

Run:
    pytest tests/test_data_plane.py -v
"""
import subprocess

import pytest

# ---------------------------------------------------------------------------
# Loopback IPs per node
# ---------------------------------------------------------------------------

LOOPBACKS = {
    "clab-network-lab-r1": "10.0.0.1",
    "clab-network-lab-r2": "10.0.0.2",
    "clab-network-lab-r3": "10.0.0.3",
    "clab-network-lab-r4": "10.0.0.4",
    "clab-network-lab-r5": "10.0.0.5",
}

# SR Linux uses sr_cli for data-plane pings (separate network namespace)
SRLINUX_NODES = {"clab-network-lab-r1"}

# All (source, destination_ip) pairs excluding self-ping
PING_PAIRS = [
    (src, dst, dst_ip)
    for src in LOOPBACKS
    for dst, dst_ip in LOOPBACKS.items()
    if src != dst
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def ping_linux(container: str, src_ip: str, dst_ip: str, count: int = 3) -> tuple[bool, str]:
    """Ping dst_ip from a Linux/FRR/VyOS container."""
    result = subprocess.run(
        ["docker", "exec", container,
         "ping", "-c", str(count), "-W", "2", "-I", src_ip, dst_ip],
        capture_output=True, text=True, timeout=20,
    )
    return result.returncode == 0, result.stdout + result.stderr


def ping_srlinux(container: str, dst_ip: str, count: int = 3) -> tuple[bool, str]:
    """Ping dst_ip from SR Linux via sr_cli (data-plane namespace)."""
    cmd = f"ping -c {count} -W 2 network-instance default {dst_ip}"
    result = subprocess.run(
        ["docker", "exec", container, "sr_cli", cmd],
        capture_output=True, text=True, timeout=20,
    )
    output = result.stdout + result.stderr
    # SR Linux ping success: look for received packets > 0
    success = "0% packet loss" in output or (
        "received" in output and not output.strip().endswith("received, 100% packet loss")
    )
    return success, output


def ping(src: str, dst_ip: str) -> tuple[bool, str]:
    """Dispatch to the correct ping function based on vendor."""
    src_ip = LOOPBACKS[src]
    if src in SRLINUX_NODES:
        return ping_srlinux(src, dst_ip)
    return ping_linux(src, src_ip, dst_ip)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("src,dst,dst_ip", PING_PAIRS,
                         ids=[f"{s.split('-')[-1]}→{d.split('-')[-1]}" for s, d, _ in PING_PAIRS])
def test_loopback_reachability(src, dst, dst_ip):
    """
    Every node must be able to ping every other node's loopback.
    Tests all 20 directional pairs (5 nodes × 4 destinations).
    """
    success, output = ping(src, dst_ip)
    assert success, (
        f"{src} cannot reach {dst} ({dst_ip})\n"
        f"Output: {output[:300]}"
    )
