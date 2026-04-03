#!/usr/bin/env python3
"""
apply_intent.py — Intent-Based Configuration Automation

Reads intent/network_intent.yml and generates vendor-specific configuration
for every node, then writes them to the appropriate locations so that
redeploy.sh can deploy them.

Usage:
    python3 scripts/apply_intent.py                  # generate + show diff
    python3 scripts/apply_intent.py --dry-run        # show what would change, no write
    python3 scripts/apply_intent.py --node r2        # process a single node only
"""

import argparse
import os
import sys
import yaml

PROJECT_ROOT  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTENT_FILE   = os.path.join(PROJECT_ROOT, "intent", "network_intent.yml")
HOST_VARS_DIR = os.path.join(PROJECT_ROOT, "host_vars")
TEMPLATES_DIR = os.path.join(PROJECT_ROOT, "templates")


# ---------------------------------------------------------------------------
# Load intent
# ---------------------------------------------------------------------------

def load_intent(path: str = INTENT_FILE) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Generators — one per vendor
# ---------------------------------------------------------------------------

def generate_frr(node_name: str, node: dict, intent: dict) -> dict:
    """Generate host_vars content for an FRR node from intent."""
    ifaces = node["interfaces"]
    eth1   = next((i for i in ifaces if i["name"] == "eth1"), None)
    eth2   = next((i for i in ifaces if i["name"] == "eth2"), None)

    host_vars = {
        "loopback_ip":  node["loopback_ip"].split("/")[0],
        "router_id":    node["router_id"],
        "ospf_area":    intent["global"]["ospf_area"],
        "eth1_ip":      eth1["ip"].split("/")[0] if eth1 else "",
        "eth1_prefix":  eth1["ip"].split("/")[1] if eth1 else "",
    }

    # Only include eth2 keys when eth2 actually exists — templates use
    # "{% if eth2_ip is defined %}" so absent is different from empty string
    if eth2:
        host_vars["eth2_ip"]     = eth2["ip"].split("/")[0]
        host_vars["eth2_prefix"] = eth2["ip"].split("/")[1]

    if node.get("bgp") and node.get("bgp_peers"):
        peer = node["bgp_peers"][0]
        host_vars.update({
            "bgp_asn":      node["asn"],
            "bgp_peer_ip":  peer["peer_ip"],
            "bgp_peer_asn": peer["peer_asn"],
        })

    return host_vars


def generate_vyos(node_name: str, node: dict, intent: dict) -> dict:
    """Generate host_vars content for a VyOS node from intent."""
    ifaces = node["interfaces"]
    eth1   = next((i for i in ifaces if i["name"] == "eth1"), None)
    eth2   = next((i for i in ifaces if i["name"] == "eth2"), None)

    host_vars = {
        "loopback_ip":  node["loopback_ip"].split("/")[0],
        "router_id":    node["router_id"],
        "ospf_area":    intent["global"]["ospf_area"],
        "eth1_ip":      eth1["ip"].split("/")[0] if eth1 else "",
        "eth1_prefix":  eth1["ip"].split("/")[1] if eth1 else "",
    }

    # Only include eth2 keys when eth2 actually exists
    if eth2:
        host_vars["eth2_ip"]     = eth2["ip"].split("/")[0]
        host_vars["eth2_prefix"] = eth2["ip"].split("/")[1]

    if node.get("bgp") and node.get("bgp_peers"):
        peer = node["bgp_peers"][0]
        host_vars.update({
            "bgp_asn":      node["asn"],
            "bgp_peer_ip":  peer["peer_ip"],
            "bgp_peer_asn": peer["peer_asn"],
        })

    return host_vars


def generate_srlinux(node_name: str, node: dict, intent: dict) -> dict:
    """Generate host_vars content for an SR Linux node from intent."""
    ifaces = node["interfaces"]
    eth1   = next((i for i in ifaces if i["name"] == "ethernet-1/1"), None)
    eth2   = next((i for i in ifaces if i["name"] == "ethernet-1/2"), None)

    host_vars = {
        "loopback_ip":    node["loopback_ip"].split("/")[0],
        "router_id":      node["router_id"],
        "ospf_area":      intent["global"]["ospf_area"],
        "eth1_1_ip":      eth1["ip"].split("/")[0] if eth1 else "",
        "eth1_2_ip":      eth2["ip"].split("/")[0] if eth2 else "",
    }

    if node.get("bgp") and node.get("bgp_peers"):
        peers = node["bgp_peers"]
        host_vars.update({
            "bgp_asn":        node["asn"],
            "bgp_peer1_ip":   peers[0]["peer_ip"] if len(peers) > 0 else "",
            "bgp_peer1_asn":  peers[0]["peer_asn"] if len(peers) > 0 else "",
            "bgp_peer2_ip":   peers[1]["peer_ip"] if len(peers) > 1 else "",
            "bgp_peer2_asn":  peers[1]["peer_asn"] if len(peers) > 1 else "",
        })

    return host_vars


GENERATORS = {
    "frr":      generate_frr,
    "vyos":     generate_vyos,
    "srlinux":  generate_srlinux,
}


# ---------------------------------------------------------------------------
# Read / write host_vars
# ---------------------------------------------------------------------------

def read_host_vars(node_name: str) -> dict:
    path = os.path.join(HOST_VARS_DIR, f"clab-network-lab-{node_name}.yml")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


def write_host_vars(node_name: str, data: dict, dry_run: bool = False) -> bool:
    """Write host_vars for a node. Returns True if the file changed."""
    path    = os.path.join(HOST_VARS_DIR, f"clab-network-lab-{node_name}.yml")
    current = read_host_vars(node_name)

    # Preserve keys that are not managed by intent (e.g. ansible_host set by redeploy.sh)
    merged = {**current, **data}
    new_content = yaml.dump(merged, default_flow_style=False, sort_keys=True)

    if os.path.exists(path):
        with open(path) as f:
            old_content = f.read()
        changed = old_content.strip() != new_content.strip()
    else:
        changed = True

    if changed and not dry_run:
        with open(path, "w") as f:
            f.write(new_content)

    return changed


# ---------------------------------------------------------------------------
# Diff display
# ---------------------------------------------------------------------------

def show_diff(node_name: str, old: dict, new: dict) -> None:
    """Print a human-readable diff of what changed for a node."""
    all_keys = sorted(set(old) | set(new))
    changes  = []

    for key in all_keys:
        old_val = old.get(key, "<absent>")
        new_val = new.get(key, "<absent>")
        if old_val != new_val:
            changes.append((key, old_val, new_val))

    if not changes:
        print(f"  {node_name}: no changes")
        return

    print(f"  {node_name}: {len(changes)} change(s)")
    for key, old_val, new_val in changes:
        print(f"    {key}:")
        print(f"      - {old_val}")
        print(f"      + {new_val}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Apply network intent to host_vars")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would change without writing files")
    parser.add_argument("--node", metavar="NODE",
                        help="Process a single node only (e.g. r2)")
    args = parser.parse_args()

    intent  = load_intent()
    nodes   = intent["nodes"]

    if args.node:
        if args.node not in nodes:
            print(f"ERROR: node '{args.node}' not found in intent file.")
            sys.exit(1)
        nodes = {args.node: nodes[args.node]}

    mode = "DRY RUN — no files will be written" if args.dry_run else "APPLY"
    print(f"\n=== apply_intent.py [{mode}] ===\n")
    print(f"Intent file : {INTENT_FILE}")
    print(f"Nodes       : {', '.join(nodes)}\n")

    any_changed = False

    for node_name, node in nodes.items():
        vendor = node["vendor"]
        if vendor not in GENERATORS:
            print(f"  {node_name}: WARNING — unknown vendor '{vendor}', skipping")
            continue

        generator   = GENERATORS[vendor]
        new_vars    = generator(node_name, node, intent)
        old_vars    = read_host_vars(node_name)
        changed     = write_host_vars(node_name, new_vars, dry_run=args.dry_run)

        show_diff(node_name, old_vars, new_vars)

        if changed:
            any_changed = True

    print()
    if args.dry_run:
        if any_changed:
            print("Changes detected. Run without --dry-run to apply.")
        else:
            print("No changes detected. Network intent matches current host_vars.")
    else:
        if any_changed:
            print("host_vars updated. Run 'bash scripts/redeploy.sh' to deploy.")
        else:
            print("No changes. host_vars already match the intent.")
    print()


if __name__ == "__main__":
    main()
