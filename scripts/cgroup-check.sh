#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PY'
from pathlib import Path
import json, os, re

def parse_bytes(spec):
    m = re.fullmatch(r'(\d+(?:\.\d+)?)([KMGT]?)B?', spec.strip(), re.I)
    if not m:
        raise SystemExit(f'Unsupported memory limit syntax: {spec!r}')
    mult = {'': 1, 'K': 1024, 'M': 1024**2, 'G': 1024**3, 'T': 1024**4}[m.group(2).upper()]
    return int(float(m.group(1)) * mult)

group = next(line.split(':', 2)[2].strip() for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
mount = None
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    if ' - cgroup2 ' in line:
        fields = line.split()
        mount = Path(fields[4])
        mount_root = fields[3]
        break
if mount is None:
    raise SystemExit('cgroup v2 is required; enable systemd on this host')
relative = group.removeprefix(mount_root).lstrip('/') if mount_root != '/' else group.lstrip('/')
directory = mount / relative
values = {name: (directory / name).read_text().strip() for name in ('memory.max', 'memory.high', 'memory.swap.max', 'cpu.max')}
for env_name, cg_name in (('MEM_MAX', 'memory.max'), ('MEM_HIGH', 'memory.high'), ('MEM_SWAP_MAX', 'memory.swap.max')):
    req = os.environ.get(env_name, '').strip()
    if not req:
        continue
    want = parse_bytes(req)
    # Page-aligned rounding tolerance (up to 4 KiB).
    if values[cg_name] == 'max' or int(values[cg_name]) > want + 4096:
        raise SystemExit(f'Resource limit not enforced: {cg_name}={values[cg_name]} (requested {req})')
cpu_req = os.environ.get('CPU_QUOTA', '').strip()
if cpu_req:
    m = re.fullmatch(r'(\d+(?:\.\d+)?)%', cpu_req)
    if not m:
        raise SystemExit(f'Unsupported CPU_QUOTA syntax: {cpu_req!r}')
    quota, period = values['cpu.max'].split()
    max_quota = int(round(float(m.group(1)) / 100.0 * int(period)))
    if quota == 'max' or int(quota) > max_quota + 1:
        raise SystemExit(f'CPU quota is not enforced: cpu.max={values["cpu.max"]} (requested {cpu_req})')
print('Verified cgroup limits: ' + json.dumps(values), flush=True)
PY
export K618_LIMITS_VERIFIED=1
exec "$@"
