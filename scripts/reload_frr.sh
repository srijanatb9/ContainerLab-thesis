#!/bin/bash
for node in clab-network-lab-r2 clab-network-lab-r4; do
    echo "Reloading FRR on $node..."
    docker exec $node bash -c "python3 /usr/lib/frr/frr-reload.py --reload /etc/frr/frr.conf 2>/dev/null || supervisorctl restart frr 2>/dev/null || true"
    echo "Done."
done
