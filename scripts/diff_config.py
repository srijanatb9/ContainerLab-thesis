#!/usr/bin/env python3
"""
diff_config.py — Configuration Drift Detection

Compares the live network state against the intent defined in
intent/network_intent.yml and reports any drift.

Checks:
  - Loopback IPs configured correctly
  - OSPF running with expected neighbors
  - BGP sessions up with expected peers
  - Expected prefixes present in routing tables

Usage:
    python3 scripts/diff_config.py               # check all nodes
    python3 scripts/diff_config.py --node r2     # check a single node
"""

import argparse
import importlib.util
import json
import os
import re
import sys

import yaml
from nornir import InitNornir

PROJECT_ROOT  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTENT_FILE   = os.path.join(PROJECT_ROOT, "intent", "network_intent.yml")
NORNIR_CONFIG = os.path.join(PROJECT_ROOT, "nornir", "config.yml")

# Load collect_facts without clashing with installed nornir package
_spec = importlib.util.spec_from_file_location(
    "collect_facts",
    os.path.join(PROJECT_ROOT, "nornir", "collect_facts.py"),
)
_cf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cf)
collect_facts = _cf.collect_facts


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_intent() -> dict:
    with open(INTENT_FILE) as f:
        return yaml.safe_load(f)


def to_str(v) -> str:
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return str(v) if v else ""


def clab_name(node_name: str) -> str:
    return f"clab-network-lab-{node_name}"


# ---------------------------------------------------------------------------
# Per-node checks
# ---------------------------------------------------------------------------

def check_node(node_name: str, node_intent: dict, facts: dict) -> list[str]:
    """
    Compare live facts against intent for one node.
    Returns a list of drift strings (empty = no drift).
    """
    drift = []
    vendor = node_intent["vendor"]

    # --- Loopback IP ---
    expected_loopback = node_intent["loopback_ip"].split("/")[0]
    ospf_raw = to_str(facts.get("ospf_neighbors", ""))
    route_raw = to_str(facts.get("route_table", ""))

    if expected_loopback not in route_raw and expected_loopback not in ospf_raw:
        drift.append(f"loopback {expected_loopback} not found in routing data")

    # --- OSPF ---
    if node_intent.get("ospf"):
        if not re.search(r"\bfull\b", ospf_raw, re.IGNORECASE):
            drift.append("OSPF: no neighbor in Full state")

    # --- BGP ---
    if node_intent.get("bgp") and node_intent.get("bgp_peers"):
        bgp_raw = to_str(facts.get("bgp_neighbors", ""))

        # Check session is established
        _down = re.compile(r"\b(Idle|Connect|Active|OpenSent|OpenConfirm)\b", re.IGNORECASE)
        established = bool(re.search(r"\bestablished\b", bgp_raw, re.IGNORECASE))
        if not established:
            for line in bgp_raw.splitlines():
                if re.match(r"\s*\d+\.\d+\.\d+\.\d+", line):
                    m = re.search(r"\d{2}:\d{2}:\d{2}\s+(\S+)", line)
                    if m and not _down.match(m.group(1)):
                        established = True
                        break

        if not established:
            drift.append("BGP: no session in Established state")

        # Check each expected peer IP is present
        for peer in node_intent["bgp_peers"]:
            if peer["peer_ip"] not in bgp_raw:
                drift.append(f"BGP: expected peer {peer['peer_ip']} not found")

    # --- Routes: each other node's loopback should be reachable ---
    intent = load_intent()
    for other_name, other_node in intent["nodes"].items():
        if other_name == node_name:
            continue
        other_loopback = other_node["loopback_ip"].split("/")[0]
        if other_loopback not in route_raw:
            drift.append(f"routes: {other_loopback} (r{other_name[1]}) not in routing table")

    return drift


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Detect drift between live state and intent")
    parser.add_argument("--node", metavar="NODE",
                        help="Check a single node only (e.g. r2)")
    args = parser.parse_args()

    intent = load_intent()
    nodes  = intent["nodes"]

    if args.node:
        if args.node not in nodes:
            print(f"ERROR: node '{args.node}' not found in intent file.")
            sys.exit(1)
        nodes = {args.node: nodes[args.node]}

    print(f"\n=== diff_config.py — Configuration Drift Detection ===\n")
    print(f"Intent file : {INTENT_FILE}")
    print(f"Collecting live state from {len(nodes)} node(s)...\n")

    nr      = InitNornir(config_file=NORNIR_CONFIG)
    results = nr.run(task=collect_facts)

    total_drift = 0
    node_status = {}

    for node_name, node_intent in nodes.items():
        hostname     = clab_name(node_name)
        multi_result = results.get(hostname)

        if multi_result is None or multi_result.failed:
            node_status[node_name] = ["ERROR: could not collect facts"]
            total_drift += 1
            continue

        facts = multi_result[0].result
        drift = check_node(node_name, node_intent, facts)
        node_status[node_name] = drift
        total_drift += len(drift)

    # --- Print report ---
    col_w = 6
    print(f"{'Node':<8} {'Vendor':<10} {'Status':<12}  Details")
    print("-" * 70)

    for node_name, drift in node_status.items():
        vendor = nodes[node_name]["vendor"]
        if not drift:
            status = "IN SYNC"
            print(f"  r{node_name[1]:<6} {vendor:<10} {status:<12}")
        else:
            status = "DRIFT"
            print(f"  r{node_name[1]:<6} {vendor:<10} {status:<12}  {drift[0]}")
            for d in drift[1:]:
                print(f"  {'':<6} {'':<10} {'':<12}  {d}")

    print()
    if total_drift == 0:
        print("Result: CLEAN — live state matches intent exactly.")
    else:
        print(f"Result: {total_drift} drift item(s) detected. "
              f"Run 'python3 scripts/apply_intent.py' to regenerate configs.")
    print()

    sys.exit(0 if total_drift == 0 else 1)


if __name__ == "__main__":
    main()
