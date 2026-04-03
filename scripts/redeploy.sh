#!/bin/bash
set -e
export PATH="$HOME/.local/bin:$PATH"
cd ~/ContainerLab-thesis

# Load credentials from secrets.env
if [ -f secrets.env ]; then
    set -a; source secrets.env; set +a
else
    echo "ERROR: secrets.env not found. Copy secrets.env.example to secrets.env and fill in credentials." >&2
    exit 1
fi

echo "=== Pre-rendering FRR and VyOS configs (needed before deploy for bind mounts) ==="
sudo rm -rf /tmp/network-lab-configs 2>/dev/null || true
python3 scripts/render_configs.py

echo "=== Destroying lab ==="
sudo containerlab destroy -t network-lab.yml --cleanup 2>/dev/null || true
sudo docker rm -f $(sudo docker ps -aq --filter "name=clab-network-lab") 2>/dev/null || true
sudo rm -rf ~/ContainerLab-thesis/clab-network-lab 2>/dev/null || true

echo "=== Fixing iptables ==="
sudo iptables -I FORWARD -i br+ -o br+ -j ACCEPT
sudo iptables -I FORWARD -i br+ -j ACCEPT
sudo iptables -I FORWARD -o br+ -j ACCEPT

echo "=== Deploying lab ==="
sudo containerlab deploy -t network-lab.yml

echo "=== Adjusting FRR r2 eth1 MTU for SR Linux OSPF compatibility ==="
# FRR sends kernel MTU (9500) in OSPF DBD; SR Linux IP MTU = 9500-14 = 9486 → rejects it.
# Fix: set eth1 to 1500, then restart ospfd so it reconnects to zebra and reads the new MTU.
# (ospfd caches MTU at startup and doesn't pick up ip link set changes without a restart)
sudo docker exec clab-network-lab-r2 ip link set eth1 mtu 1500
sleep 2
sudo docker exec clab-network-lab-r2 sh -c 'kill $(cat /var/run/frr/ospfd.pid)' 2>/dev/null || true
sleep 8

echo "=== Updating inventory ==="
cp ~/ContainerLab-thesis/clab-network-lab/ansible-inventory.yml \
   ~/ContainerLab-thesis/inventory/clab-inventory.yml

echo "=== Getting node IPs ==="
R1_IP=$(sudo containerlab inspect -t network-lab.yml | grep "│ clab-network-lab-r1 " | grep -oE '172\.[0-9]+\.[0-9]+\.[0-9]+')
R2_IP=$(sudo containerlab inspect -t network-lab.yml | grep "│ clab-network-lab-r2 " | grep -oE '172\.[0-9]+\.[0-9]+\.[0-9]+')
R3_IP=$(sudo containerlab inspect -t network-lab.yml | grep "│ clab-network-lab-r3 " | grep -oE '172\.[0-9]+\.[0-9]+\.[0-9]+')
echo "R1: $R1_IP, R2: $R2_IP, R3: $R3_IP"

echo "=== Updating host_vars with current IPs ==="
cat > host_vars/clab-network-lab-r2.yml << HVEOF
loopback_ip: "10.0.0.2"
eth1_ip: "10.1.1.2"
eth1_network: "10.1.1.0"
eth2_ip: "10.2.1.1"
eth2_network: "10.2.1.0"
bgp_asn: 65001
bgp_peer_ip: "10.1.1.1"
bgp_peer_asn: 65000
HVEOF

cat > host_vars/clab-network-lab-r3.yml << HVEOF
loopback_ip: "10.0.0.3"
eth1_ip: "10.1.2.2"
eth1_network: "10.1.2.0"
eth2_ip: "10.2.2.1"
eth2_network: "10.2.2.0"
bgp_asn: 65002
bgp_peer_ip: "10.1.2.1"
bgp_peer_asn: 65000
HVEOF

cat > host_vars/clab-network-lab-r1.yml << HVEOF
loopback_ip: "10.0.0.1"
eth1_ip: "10.1.1.1"
eth1_network: "10.1.1.0"
eth2_ip: "10.1.2.1"
eth2_network: "10.1.2.0"
bgp_asn: 65000
bgp_peer1_ip: "10.1.1.2"
bgp_peer2_ip: "10.1.2.2"
bgp_peer1_asn: 65001
bgp_peer2_asn: 65002
HVEOF

echo "=== Waiting 90s for SR Linux to fully boot ==="
sleep 90

echo "=== Configuring SR Linux via API ==="
sed -i "s/host = \"[0-9.]*\"/host = \"$R1_IP\"/" scripts/configure_srlinux.py

python3 - << PYEOF
import requests, json, urllib3, subprocess, re, os
urllib3.disable_warnings()

host = "$R1_IP"
r2_ip = "$R2_IP"
r3_ip = "$R3_IP"
user = "admin"
password = os.environ["SRLINUX_PASSWORD"]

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
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface system0.0",
    "set / network-instance default protocols ospf instance main area 0.0.0.0 interface system0.0 passive true",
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

payload = {"jsonrpc": "2.0", "id": 1, "method": "cli", "params": {"commands": commands}}
r = requests.post(f"https://{host}/jsonrpc", json=payload, auth=(user, password), verify=False, timeout=30)
result = r.json()
if "error" in result:
    print(f"Failed: {result['error']['message']}")
else:
    print("SR Linux configured successfully!")
PYEOF

echo "=== Updating Nornir inventory ==="
python3 nornir/update_inventory.py

echo "=== Deploying VyOS configs ==="
ansible-playbook playbooks/pb_deploy_routing.yml

echo "=== Waiting 60s for OSPF and BGP convergence ==="
sleep 60

echo "=== Final verification ==="
ansible-playbook playbooks/pb_verify_routing.yml

echo "=== Collecting facts from all nodes ==="
python3 nornir/collect_facts.py

echo ""
echo "=== Lab is ready ==="
