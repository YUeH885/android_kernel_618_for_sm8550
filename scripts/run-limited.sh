#!/usr/bin/env bash
# Public entry point: run preparation/build/verify with optional cgroup resource limits.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
action=${1:-}
case "$action" in bootstrap|prepare|build|verify|test-installer|test-runtime) ;; *) echo 'Usage: bash scripts/run-limited.sh bootstrap|prepare|build|verify|test-installer|test-runtime'; exit 2;; esac
shift
. "$here/project-env.sh"
jobs=${JOBS:-$(nproc)}
props=()
[ -n "${MEM_MAX:-}" ] && props+=(-p "MemoryMax=$MEM_MAX")
[ -n "${MEM_HIGH:-}" ] && props+=(-p "MemoryHigh=$MEM_HIGH")
[ -n "${MEM_SWAP_MAX:-}" ] && props+=(-p "MemorySwapMax=$MEM_SWAP_MAX")
[ -n "${CPU_QUOTA:-}" ] && props+=(-p "CPUQuota=$CPU_QUOTA")
if [ ${#props[@]} -gt 0 ]; then
  launcher=()
  if [ "$(id -u)" -ne 0 ]; then launcher=(sudo); fi
  exec "${launcher[@]}" systemd-run --scope --quiet \
    --uid="$(id -u)" --gid="$(id -g)" \
    "${props[@]}" \
    env BUILD_ROOT="$BUILD_ROOT" TAG="${TAG:-release}" JOBS="$jobs" \
    bash "$here/cgroup-check.sh" bash "$here/$action.sh" "$@"
fi
exec env BUILD_ROOT="$BUILD_ROOT" TAG="${TAG:-release}" JOBS="$jobs" K618_LIMITS_VERIFIED=1 \
  bash "$here/$action.sh" "$@"
