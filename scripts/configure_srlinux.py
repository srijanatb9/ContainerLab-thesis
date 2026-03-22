#!/usr/bin/env python3
import os
import requests
import json
import urllib3
urllib3.disable_warnings()

import subprocess
result = subprocess.run(
    ["sudo", "containerlab", "inspect", "-t", "network-lab.yml"],
    capture_output=True, text=True
)
r1_ip = "172.20.20.4"
r2_ip = "172.20.20.3"
r3_ip = "172.20.20.5"

for line in result.stdout.split("\n"):
    if "r1 " in line or "r1│" in line:
        import re
        m = re.search(r'172\.20\.20\.\d+', line)
        if m:
            r1_ip = m.group()
    if "r2 " in line or "r2│" in line:
        import re
        m = re.search(r'172\.20\.20\.\d+', line)
        if m:
            r2_ip = m.group()
    if "r3 " in line or "r3│" in line:
        import re
        m = re.search(r'172\.20\.20\.\d+', line)
        if m:
            r3_ip = m.group()

host = r1_ip
user = "admin"
password = os.environ.get("SRLINUX_PASSWORD", "NokiaSrl1!")

print(f"R1: {r1_ip}, R2: {r2_ip}, R3: {r3_ip}")

commands = [
    "enter candidate",
    "set / interface system0 subinterface 0 ipv4 admin-state enable",
    "set / interface system0 subinterface 0 ipv4 address 10.0.0.1/32",
    "set / interface ethernet-1/1 admin-state enable",
    "set / interface ethernet-1/1 subinterface 0 ipv4 admin-state enable",
    "set / interface ethernet-1/1 subinterface 0 ipv4 address 10.1.1.1/30",
    "set / interface ethernet-1/2 admin-state enable",
    "set / interface ethernet-1/2 subinterface 0 ipv4 admin-state enable",
    "set / interface ethernet-1/2 subinterface 0 ipv4 address 10.1.2.1/30",
    "set / network-instance default interface ethernet-1/1.0",
    "set / network-instance default interface ethernet-1/2.0",
    "set / network-instance default interface system0.0",
    "set / network-instance default protocols ospf instance main admin-state enable",
    "set / network-instance default protocols ospf instance main version ospf-v2",
    "set / network-instance default protocols ospf instance main router-id 10.0.0.1",
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface ethernet-1/1.0",
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface ethernet-1/1.0 interface-type point-to-point",
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface ethernet-1/2.0",
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface ethernet-1/2.0 interface-type point-to-point",
    "set / network-instance default protocols bgp router-id 10.0.0.1",
    "set / network-instance default protocols bgp autonomous-system 65000",
    "set / network-instance default protocols bgp afi-safi ipv4-unicast admin-state enable",
    "set / network-instance default protocols bgp group ebgp-peers admin-state enable",
    "set / network-instance default protocols bgp group ebgp-peers afi-safi ipv4-unicast admin-state enable",
    "set / network-instance default protocols bgp neighbor 10.1.1.2 admin-state enable",
    "set / network-instance default protocols bgp neighbor 10.1.1.2 peer-as 65001",
    "set / network-instance default protocols bgp neighbor 10.1.1.2 peer-group ebgp-peers",
    "set / network-instance default protocols bgp neighbor 10.1.2.2 admin-state enable",
    "set / network-instance default protocols bgp neighbor 10.1.2.2 peer-as 65002",
    "set / network-instance default protocols bgp neighbor 10.1.2.2 peer-group ebgp-peers",
    "set / network-instance default protocols bgp admin-state enable",
    "commit now"
]

payload = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "cli",
    "params": {"commands": commands}
}

print(f"Configuring SR Linux at {host}...")
response = requests.post(
    f"https://{host}/jsonrpc",
    json=payload,
    auth=(user, password),
    verify=False,
    timeout=30
)

result = response.json()
if "error" in result:
    print(f"Failed: {result['error']['message']}")
else:
    print("SR Linux configured successfully!")
    print(json.dumps(result.get("result", []), indent=2))
