#!/bin/bash
echo "Fixing r1:e1-1 <-> r2:eth1 link..."

R1_PID=$(docker inspect clab-network-lab-r1 --format '{{.State.Pid}}')
R2_PID=$(docker inspect clab-network-lab-r2 --format '{{.State.Pid}}')

echo "R1 PID: $R1_PID, R2 PID: $R2_PID"

sudo ip link add e1-1 mtu 9500 netns $R1_PID type veth peer name eth1 mtu 9500 netns $R2_PID

sudo nsenter -t $R1_PID -n ip link set e1-1 up
sudo nsenter -t $R2_PID -n ip link set eth1 up

echo "Verifying..."
sudo nsenter -t $R1_PID -n ip link show e1-1
sudo nsenter -t $R2_PID -n ip link show eth1
echo "Done!"

echo "Setting MTU to 1500 on both sides..."
R1_PID=$(docker inspect clab-network-lab-r1 --format '{{.State.Pid}}')
R2_PID=$(docker inspect clab-network-lab-r2 --format '{{.State.Pid}}')
sudo nsenter -t $R1_PID -n ip link set e1-1 mtu 1500
sudo nsenter -t $R2_PID -n ip link set eth1 mtu 1500

echo "Setting OSPF MTU ignore on r2..."
docker exec clab-network-lab-r2 vtysh -c "configure terminal
interface eth1
ip ospf mtu-ignore
end
write memory"
