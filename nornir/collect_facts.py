#!/usr/bin/env python3
"""
Multi-vendor fact collection using Nornir.

Collects OSPF neighbors, BGP summary, and routing table from all nodes:
  - Nokia SR Linux (r1)  : JSON-RPC HTTP API
  - FRR Linux (r2, r4)   : docker exec + vtysh
  - VyOS (r3, r5)        : docker exec + vtysh

Usage:
  python3 nornir/collect_facts.py              # all nodes
  python3 nornir/collect_facts.py --host r2    # single node
  python3 nornir/collect_facts.py --group frr  # one vendor group
"""
import argparse
import os
import subprocess
import sys
import urllib3

import requests
from nornir import InitNornir
from nornir.core.task import Result, Task
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

urllib3.disable_warnings()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
console = Console()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def docker_exec(container: str, cmd: str) -> str:
    """Run a command inside a ContainerLab container via docker exec."""
    proc = subprocess.run(
        ["docker", "exec", container, "bash", "-c", cmd],
        capture_output=True, text=True, timeout=15,
    )
    output = proc.stdout.strip()
    if proc.returncode != 0 and not output:
        output = proc.stderr.strip() or f"(exit code {proc.returncode})"
    return output


def srlinux_cli(host: str, username: str, password: str, commands: list) -> list:
    """Send CLI commands to SR Linux via JSON-RPC and return the result list."""
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "cli",
        "params": {"commands": commands},
    }
    resp = requests.post(
        f"https://{host}/jsonrpc",
        json=payload, auth=(username, password),
        verify=False, timeout=15,
    )
    data = resp.json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", str(data["error"])))
    return data.get("result", [])


# ---------------------------------------------------------------------------
# Vendor-specific tasks
# ---------------------------------------------------------------------------

def task_srlinux(task: Task) -> Result:
    """Collect facts from Nokia SR Linux via JSON-RPC."""
    host = task.host.hostname
    username = task.host.username
    password = task.host.password
    has_bgp = task.host.data.get("has_bgp", False)

    # SR Linux JSON-RPC CLI method concatenates all command outputs into results[0]
    # when commands are batched. Send one command per call to get separate results.
    ospf_res  = srlinux_cli(host, username, password,
                            ["show network-instance default protocols ospf instance main neighbor"])
    route_res = srlinux_cli(host, username, password,
                            ["show network-instance default route-table ipv4-unicast summary"])

    facts = {
        "ospf_neighbors": ospf_res[0]  if ospf_res  else "(no output)",
        "route_table":    route_res[0] if route_res else "(no output)",
    }
    if has_bgp:
        bgp_res = srlinux_cli(host, username, password,
                              ["show network-instance default protocols bgp neighbor"])
        facts["bgp_neighbors"] = bgp_res[0] if bgp_res else "(no output)"

    return Result(host=task.host, result=facts)


def task_frr(task: Task) -> Result:
    """Collect facts from FRR via docker exec + vtysh."""
    container = task.host.name
    has_bgp = task.host.data.get("has_bgp", False)

    facts = {
        "ospf_neighbors": docker_exec(container, "vtysh -c 'show ip ospf neighbor'"),
        "route_table":    docker_exec(container, "vtysh -c 'show ip route'"),
    }
    if has_bgp:
        facts["bgp_neighbors"] = docker_exec(container, "vtysh -c 'show ip bgp summary'")

    return Result(host=task.host, result=facts)


def task_vyos(task: Task) -> Result:
    """Collect facts from VyOS via docker exec + vtysh (VyOS uses FRR internally)."""
    container = task.host.name
    has_bgp = task.host.data.get("has_bgp", False)

    facts = {
        "ospf_neighbors": docker_exec(container, "vtysh -c 'show ip ospf neighbor'"),
        "route_table":    docker_exec(container, "vtysh -c 'show ip route'"),
    }
    if has_bgp:
        facts["bgp_neighbors"] = docker_exec(container, "vtysh -c 'show ip bgp summary'")

    return Result(host=task.host, result=facts)


def collect_facts(task: Task) -> Result:
    """Dispatcher: routes to the correct vendor task."""
    vendor = task.host.data.get("vendor", "")
    if vendor == "srlinux":
        return task_srlinux(task)
    elif vendor == "frr":
        return task_frr(task)
    elif vendor == "vyos":
        return task_vyos(task)
    else:
        return Result(host=task.host, result=f"Unknown vendor: {vendor!r}", failed=True)


# ---------------------------------------------------------------------------
# Output rendering
# ---------------------------------------------------------------------------

VENDOR_COLORS = {
    "srlinux": "cyan",
    "frr":     "green",
    "vyos":    "magenta",
}

SECTION_LABELS = {
    "ospf_neighbors": "OSPF Neighbors",
    "bgp_neighbors":  "BGP Summary",
    "route_table":    "Route Table",
}


def render_node(hostname: str, vendor: str, facts: dict) -> None:
    color = VENDOR_COLORS.get(vendor, "white")
    nos_label = {"srlinux": "Nokia SR Linux", "frr": "FRR Linux", "vyos": "VyOS"}.get(vendor, vendor)
    console.rule(f"[bold {color}]{hostname}[/bold {color}]  [dim]{nos_label}[/dim]")
    for key in ("ospf_neighbors", "bgp_neighbors", "route_table"):
        if key not in facts:
            continue
        label = SECTION_LABELS[key]
        raw = facts[key]
        if isinstance(raw, dict) or isinstance(raw, list):
            import json
            value = json.dumps(raw, indent=2)
        else:
            value = str(raw).strip() or "(empty)"
        console.print(Panel(value, title=f"[yellow]{label}[/yellow]", expand=False, padding=(0, 1)))
    console.print()


def render_summary(results, inventory=None) -> bool:
    """Print pass/fail summary table. Returns True if all passed."""
    import re as _re
    table = Table(title="Collection Summary", show_lines=True)
    table.add_column("Node", style="bold")
    table.add_column("Vendor")
    table.add_column("OSPF")
    table.add_column("BGP")
    table.add_column("Routes")
    table.add_column("Status")

    all_ok = True
    for hostname, multi_result in results.items():
        failed = multi_result.failed
        all_ok = all_ok and not failed
        if failed:
            table.add_row(hostname, "—", "—", "—", "—", "[red]FAILED[/red]")
            continue

        facts = multi_result[0].result

        # Vendor from inventory data (most reliable)
        vendor_key = ""
        if inventory and hostname in inventory.hosts:
            vendor_key = inventory.hosts[hostname].data.get("vendor", "")
        vendor_label = {"srlinux": "SR Linux", "frr": "FRR", "vyos": "VyOS"}.get(vendor_key, vendor_key)

        # Normalise every fact value to a string for uniform checks
        def to_str(v):
            if isinstance(v, (dict, list)):
                import json
                return json.dumps(v)
            return str(v) if v else ""

        ospf_raw  = to_str(facts.get("ospf_neighbors", ""))
        route_raw = to_str(facts.get("route_table", ""))

        # OSPF: accept "Full" or "full"
        ospf_ok = bool(_re.search(r'\bfull\b', ospf_raw, _re.IGNORECASE))

        # BGP: present only when has_bgp is True
        if "bgp_neighbors" in facts:
            bgp_raw = to_str(facts["bgp_neighbors"])
            # FRR established shows "00:xx:xx" uptime; SR Linux shows "established"
            bgp_ok = bool(
                _re.search(r'\bestablished\b', bgp_raw, _re.IGNORECASE)
                or (_re.search(r'\d{2}:\d{2}:\d{2}', bgp_raw) and "never" not in bgp_raw)
            )
        else:
            bgp_ok = None  # N/A

        # Route count: lines starting with route codes for FRR/VyOS; IP prefixes for SR Linux
        if vendor_key == "srlinux":
            routes = len(_re.findall(r'\d+\.\d+\.\d+\.\d+/\d+', route_raw))
        else:
            routes = len([l for l in route_raw.splitlines()
                          if l.startswith(("O", "B", "K", "C", "S"))])

        ospf_str  = "[green]Full[/green]"  if ospf_ok  else "[red]Not Full[/red]"
        bgp_str   = "[green]Estab[/green]" if bgp_ok   else ("[red]Not Estab[/red]" if bgp_ok is False else "[dim]N/A[/dim]")
        route_str = f"[green]{routes}[/green]" if routes > 0 else "[yellow]0[/yellow]"
        status    = "[green]OK[/green]" if (ospf_ok and bgp_ok is not False) else "[yellow]WARN[/yellow]"

        table.add_row(hostname, vendor_label, ospf_str, bgp_str, route_str, status)

    console.print(table)
    return all_ok


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(description="Collect network facts from all lab nodes.")
    parser.add_argument("--host",  help="Collect from a single host (e.g. clab-network-lab-r2)")
    parser.add_argument("--group", help="Collect from a vendor group: frr | vyos | srlinux")
    parser.add_argument("--summary-only", action="store_true", help="Print summary table only")
    return parser.parse_args()


def main():
    args = parse_args()

    nr = InitNornir(config_file=os.path.join(SCRIPT_DIR, "config.yml"))

    if args.host:
        nr = nr.filter(name=args.host if args.host.startswith("clab") else f"clab-network-lab-{args.host}")
    elif args.group:
        nr = nr.filter(filter_func=lambda h: args.group in [g.name for g in h.groups])

    console.print(f"\n[bold]Collecting facts from {len(nr.inventory.hosts)} node(s)...[/bold]\n")

    results = nr.run(task=collect_facts)

    # Per-node detailed output
    if not args.summary_only:
        for hostname, multi_result in results.items():
            host = nr.inventory.hosts[hostname]
            vendor = host.data.get("vendor", "")
            if multi_result.failed:
                exc = multi_result[0].exception
                console.print(f"[bold red]FAILED[/bold red] {hostname}: {exc or multi_result[0].result}\n")
            else:
                render_node(hostname, vendor, multi_result[0].result)

    all_ok = render_summary(results, inventory=nr.inventory)
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
