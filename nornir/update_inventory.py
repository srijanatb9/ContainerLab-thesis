#!/usr/bin/env python3
"""
Reads ContainerLab's generated ansible-inventory.yml and updates
nornir/inventory/hosts.yml with current management IP addresses.

Run this after every `containerlab deploy` or `redeploy.sh`.
"""
import os
import sys
import yaml

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
CLAB_INVENTORY = os.path.join(PROJECT_ROOT, "clab-network-lab", "ansible-inventory.yml")
NORNIR_HOSTS = os.path.join(SCRIPT_DIR, "inventory", "hosts.yml")

# Static per-host config that does not change between deployments.
# Only the `hostname` (management IP) is updated dynamically.
_srlinux_pw = os.environ.get("SRLINUX_PASSWORD", "")
_vyos_pw    = os.environ.get("VYOS_PASSWORD", "")

STATIC_CONFIG = {
    "clab-network-lab-r1": {
        "username": "admin",
        "password": _srlinux_pw,
        "groups": ["srlinux"],
        "data": {"vendor": "srlinux", "loopback_ip": "10.0.0.1", "has_bgp": True},
    },
    "clab-network-lab-r2": {
        "username": "root",
        "groups": ["frr"],
        "data": {"vendor": "frr", "loopback_ip": "10.0.0.2", "has_bgp": True},
    },
    "clab-network-lab-r3": {
        "username": "vyos",
        "password": _vyos_pw,
        "groups": ["vyos"],
        "data": {"vendor": "vyos", "loopback_ip": "10.0.0.3", "has_bgp": True},
    },
    "clab-network-lab-r4": {
        "username": "root",
        "groups": ["frr"],
        "data": {"vendor": "frr", "loopback_ip": "10.0.0.4", "has_bgp": False},
    },
    "clab-network-lab-r5": {
        "username": "vyos",
        "password": _vyos_pw,
        "groups": ["vyos"],
        "data": {"vendor": "vyos", "loopback_ip": "10.0.0.5", "has_bgp": False},
    },
}


def load_clab_ips(clab_inventory_path: str) -> dict:
    """Return a dict of {hostname: management_ip} from ContainerLab's ansible inventory."""
    with open(clab_inventory_path) as f:
        inv = yaml.safe_load(f)

    ip_map = {}
    for group_data in inv.get("all", {}).get("children", {}).values():
        for hostname, host_vars in (group_data.get("hosts") or {}).items():
            ip_map[hostname] = host_vars.get("ansible_host")
    return ip_map


def main():
    if not os.path.exists(CLAB_INVENTORY):
        print(f"Error: ContainerLab inventory not found at {CLAB_INVENTORY}")
        print("Deploy the lab first with: sudo containerlab deploy -t network-lab.yml")
        sys.exit(1)

    ip_map = load_clab_ips(CLAB_INVENTORY)

    hosts = {}
    for hostname, static in STATIC_CONFIG.items():
        if hostname not in ip_map:
            print(f"Warning: {hostname} not found in ContainerLab inventory — skipping.")
            continue
        entry = {"hostname": ip_map[hostname]}
        entry.update(static)
        hosts[hostname] = entry

    with open(NORNIR_HOSTS, "w") as f:
        yaml.dump(hosts, f, default_flow_style=False, sort_keys=True)

    print("Nornir inventory updated:")
    for name, entry in hosts.items():
        print(f"  {name}: {entry['hostname']}")


if __name__ == "__main__":
    main()
