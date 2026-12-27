#!/usr/bin/env bash
# QEMU-only smoke checks: boot base GKI, TCP defaults, and memcomp compress/refault integrity.
set -euo pipefail
[ "${K618_LIMITS_VERIFIED:-}" = 1 ] || { echo 'Use the limited entry point.' >&2; exit 2; }
. "$(dirname -- "${BASH_SOURCE[0]}")/project-env.sh"
. "$PROJECT_ROOT/kernel-6.18/env.sh"
TAG=${TAG:-release}
[[ "$TAG" =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
for command in qemu-system-aarch64 cpio gzip; do
    command -v "$command" >/dev/null || { echo "Missing $command; see docs/VALIDATION.en.md"; exit 2; }
done
dist="$PROJECT_ROOT/dist/$TAG"
[ -f "$dist/validation.json" ] || { echo 'Build and verify first.'; exit 2; }
rm -f "$dist/runtime-validation.json"
fixture=$(mktemp -d "$BUILD_ROOT/runtime-check-$TAG.XXXXXX")
trap 'rm -rf "$fixture"' EXIT
mkdir -p "$fixture/rd/bin" "$PROJECT_ROOT/logs/$TAG"
cp "$AK3_SOURCE/tools/busybox" "$fixture/rd/bin/busybox"
cat > "$fixture/rd/init" <<'GUEST'
#!/bin/busybox sh
bb() { /bin/busybox "$@"; }
shutdown() { echo o > /proc/sysrq-trigger; while :; do bb sleep 3600; done; }
fail() { echo "RUNTIME_CHECK: FAIL $*"; shutdown; }
bb mkdir -p /proc /sys /dev /tmp
bb mount -t proc proc /proc || fail proc
bb mount -t sysfs sysfs /sys || fail sysfs
bb mount -t tmpfs tmpfs /dev || fail dev-tmpfs
bb mount -t tmpfs tmpfs /tmp || fail tmp-tmpfs
bb mknod /dev/null c 1 3 || fail dev-null
bb mknod /dev/console c 5 1 || fail dev-console
bb mknod /dev/zero c 1 5 || fail dev-zero
cc=$(bb cat /proc/sys/net/ipv4/tcp_available_congestion_control)
for algorithm in cubic bbr; do
    echo " $cc " | bb grep -q " $algorithm " || fail "tcp-missing-$algorithm"
done
[ "$(bb cat /proc/sys/net/ipv4/tcp_congestion_control)" = cubic ] || fail tcp-default
echo "RUNTIME_CHECK: TCP PASS; available=$cc; default=cubic"
[ ! -e /sys/block/zram0 ] || fail zram-still-present
[ -r /sys/kernel/mm/memcomp/compressor ] || fail memcomp-sysfs-missing
comp=$(bb cat /sys/kernel/mm/memcomp/compressor)
[ -n "$comp" ] || fail memcomp-compressor-empty
bb mkdir -p /sys/fs/cgroup
bb mount -t cgroup2 none /sys/fs/cgroup || fail cgroup2-mount
echo +memory > /sys/fs/cgroup/cgroup.subtree_control || fail cgroup2-memory
bb mkdir -p /sys/fs/cgroup/mc || fail cgroup2-mkdir
(
    echo $$ > /sys/fs/cgroup/mc/cgroup.procs
    bb awk 'BEGIN { for (i = 0; i < 65536; i++) printf "memcomp-qemu-verify-%08d-payload-block-0123456789abcdef\n", i }' > /tmp/mc.bin
) || fail memcomp-write
sum_before=$(bb sha256sum /tmp/mc.bin | bb awk '{print $1}')
echo 16777216 > /sys/fs/cgroup/mc/memory.reclaim 2>/dev/null || true
read stored compressed pool < /sys/kernel/mm/memcomp/stat || fail memcomp-stat-read
[ "$stored" -gt 0 ] || fail "memcomp-stored-zero:$stored:$compressed:$pool"
[ "$compressed" -gt 0 ] || fail "memcomp-compressed-zero:$stored:$compressed:$pool"
[ "$pool" -gt 0 ] || fail "memcomp-pool-zero:$stored:$compressed:$pool"
[ "$compressed" -lt "$stored" ] || fail "memcomp-no-savings:$stored:$compressed:$pool"
sum_after=$(bb sha256sum /tmp/mc.bin | bb awk '{print $1}')
[ "$sum_before" = "$sum_after" ] || fail "memcomp-data-mismatch:$sum_before:$sum_after"
bb rm -f /tmp/mc.bin
echo "RUNTIME_CHECK: MEMCOMP PASS; compressor=$comp; stored=$stored; compressed=$compressed; pool=$pool"
echo 'RUNTIME_CHECK: PASS'
shutdown
GUEST
chmod 755 "$fixture/rd/init" "$fixture/rd/bin/busybox"
(cd "$fixture/rd" && find . -print0 | cpio --null -o -H newc --quiet | gzip -1 > "$fixture/initrd.gz")
log="$PROJECT_ROOT/logs/$TAG/runtime-test.log"
set +e
timeout 120 qemu-system-aarch64 -M virt -cpu max,pauth-impdef=on -smp 4 -m 2048 \
    -nic none -nographic -no-reboot -kernel "$O/arch/arm64/boot/Image" \
    -initrd "$fixture/initrd.gz" \
    -append 'console=ttyAMA0 earlycon=pl011,0x9000000 rdinit=/init panic=-1' \
    > "$log" 2>&1
result=$?
set -e
python3 - "$log" "$dist" "$result" <<'PY'
import json, re, sys
from pathlib import Path
log = Path(sys.argv[1]).read_text(errors='replace')
passed = (int(sys.argv[3]) == 0 and 'RUNTIME_CHECK: PASS' in log and
          'RUNTIME_CHECK: TCP PASS' in log and
          'RUNTIME_CHECK: MEMCOMP PASS' in log and
          'RUNTIME_CHECK: FAIL' not in log and
          not re.search(r'BUG:|Oops:|WARNING:|Kernel panic', log))
for line in log.splitlines():
    if 'RUNTIME_CHECK:' in line:
        print(line)
if not passed:
    print('\n'.join(log.splitlines()[-30:]))
    raise SystemExit('RUNTIME CHECK FAILED')
report = {
    'status': 'passed',
    'environment': 'QEMU virt, four CPUs, 2 GiB guest RAM; no physical device',
    'kernel_image': 'base GKI with the same configured features and exports as the packaged kernel',
    'checks': [
        'BBR and CUBIC available; default CUBIC',
        'memcomp initialized (zram absent), compressed pages under cgroup2 memory.reclaim, and verified sha256 on refault',
    ],
}
(Path(sys.argv[2]) / 'runtime-validation.json').write_text(json.dumps(report, indent=2) + '\n')
print('RUNTIME VALIDATION PASSED')
PY
extra=()
[ ! -f "$dist/installer-validation.json" ] || extra+=(installer-validation.json)
(cd "$dist" && sha256sum boot.img *.zip kernel.config kernel.symvers validation.json "${extra[@]}" runtime-validation.json first-stage-missing.txt depmod.txt > SHA256SUMS)
