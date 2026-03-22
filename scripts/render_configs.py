#!/usr/bin/env python3
import os
import yaml
from jinja2 import Environment, FileSystemLoader

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
host_vars_dir = os.path.join(project_root, "host_vars")
templates_dir = os.path.join(project_root, "templates")
output_dir = "/tmp/network-lab-configs"

os.makedirs(output_dir, exist_ok=True)

vendor_map = {
    "clab-network-lab-r1": ("srlinux", "srlinux.cfg.j2"),
    "clab-network-lab-r2": ("frr",     "frr.conf.j2"),
    "clab-network-lab-r3": ("vyos",    "vyos.conf.j2"),
    "clab-network-lab-r4": ("frr",     "frr.conf.j2"),
    "clab-network-lab-r5": ("vyos",    "vyos.conf.j2"),
}

for hostname, (vendor, template_file) in vendor_map.items():
    vars_file = os.path.join(host_vars_dir, f"{hostname}.yml")
    with open(vars_file) as f:
        variables = yaml.safe_load(f)
    variables["inventory_hostname"] = hostname

    env = Environment(loader=FileSystemLoader(os.path.join(templates_dir, vendor)))
    template = env.get_template(template_file)
    rendered = template.render(**variables)

    out_file = os.path.join(output_dir, f"{hostname}.conf")
    with open(out_file, "w") as f:
        f.write(rendered)
    print(f"Rendered {hostname} -> {out_file}")

print("\nAll configs rendered successfully!")
