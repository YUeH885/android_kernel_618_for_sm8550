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
pass_env=(
  "BUILD_ROOT=$BUILD_ROOT"
  "TAG=${TAG:-release}"
  "JOBS=$jobs"
)
for var in MEM_MAX MEM_HIGH MEM_SWAP_MAX CPU_QUOTA CONT_SPLASH DEBUG_LOG PROBE WITH_INSTALLER_QEMU; do
  [ -n "${!var:-}" ] && pass_env+=("$var=${!var}")
done
[ -n "${MEM_MAX:-}" ] && props+=(-p "MemoryMax=$MEM_MAX")
[ -n "${MEM_HIGH:-}" ] && props+=(-p "MemoryHigh=$MEM_HIGH")
[ -n "${MEM_SWAP_MAX:-}" ] && props+=(-p "MemorySwapMax=$MEM_SWAP_MAX")
[ -n "${CPU_QUOTA:-}" ] && props+=(-p "CPUQuota=$CPU_QUOTA")
if [ ${#props[@]} -gt 0 ]; then
  launcher=()
  uid_args=()
  if [ "$(id -u)" -ne 0 ]; then
    launcher=(sudo)
    if [ "$action" != "test-installer" ]; then
      uid_args=(--uid="$(id -u)" --gid="$(id -g)")
    fi
  fi
  exec "${launcher[@]}" systemd-run --scope --quiet \
    "${uid_args[@]}" \
    "${props[@]}" \
    env "${pass_env[@]}" \
    bash "$here/cgroup-check.sh" bash "$here/$action.sh" "$@"
fi
exec env "${pass_env[@]}" K618_LIMITS_VERIFIED=1 \
  bash "$here/$action.sh" "$@"
