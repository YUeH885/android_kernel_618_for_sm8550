# Validation

[简体中文](VALIDATION.zh-CN.md) · Previous: [Build and install](BUILD.en.md) · [Home](../README.md)

## 1 · Check your build

Keep the complete build workspace. Run from the project root with the same `BUILD_ROOT`/`TAG` used for building:

```bash
bash scripts/run-limited.sh verify
(cd dist/release && sha256sum -c SHA256SUMS)
```

Expect **`BUILD AND PACKAGE VALIDATION PASSED`** and `OK` for every checksum. With a custom TAG, replace `dist/release` with the corresponding output directory.

Optional installer emulation requires root, loop/mount and binfmt_misc support, plus bootstrapping with `WITH_INSTALLER_QEMU=1`, and uses temporary images:

```bash
. scripts/project-env.sh
sudo env BUILD_ROOT="$BUILD_ROOT" TAG="${TAG:-release}" \
  bash scripts/run-limited.sh test-installer
```

Expect **`INSTALLER EMULATION PASSED`**. The entry uses pinned QEMU and private PID/mount namespaces, then removes temporary handlers and loop bindings. Results are in `logs/<tag>/validation.log`, `installer-test.log` and `dist/<tag>/{validation,installer-validation}.json`.

Optional kernel runtime checks use QEMU virt (four CPUs, 2 GiB guest RAM) and the built base GKI; they do not emulate phone hardware:

```bash
sudo apt-get install -y qemu-system-arm
bash scripts/run-limited.sh test-runtime
bash scripts/run-limited.sh verify
```

Expect **`RUNTIME VALIDATION PASSED`**. See `logs/<tag>/runtime-test.log` and `dist/<tag>/runtime-validation.json`; rerunning `verify` includes all available reports in `SHA256SUMS`.

## 2 · Verified project scope

The table records the last complete run (bootstrap, build, `verify` and the QEMU runtime test). The row marked † was not re-run for the current tree: the host's 32-bit ARM user-mode emulator hangs before the installer's first command.

| Check | Result |
|:--|:--|
| Independent upstream reconstruction | **Passed**: 13 repositories, two vendor refs, six partitions and 57 module hashes ([record](../provenance/input-validation.json)) |
| Source compilation | **Passed**: GKI, 249/249 SoC modules, 30/30 Techpack groups, RPC/EVA, touch/THP, CS35L41 and the ToF module |
| Final modules and ABI | **407 modules (`.BTF` stripped), 21,344 versioned kernel imports; all 23,480 versioned imports checked against the module or kernel that provides each symbol**; no CRC mismatches or unresolved depmod errors (`zsmalloc` built in, `zram` disabled; `rtg`, `k618_mi_shim`, `sched-walt`, `mi_game`, `perfmgr` staged) |
| GKI source patches | Runs `git apply --reverse --check` for every patch in [patches/gki-6.18.series](../patches/gki-6.18.series) (`memcomp`, `zsmalloc-free`, `vfs-open`, `sched-irqtime`, `psi-irqtime`, `epoll-mask`, and `epoll-slack`) against the build source tree |
| Embedded-initramfs kernel | vmlinux export CRCs match the base GKI (with `memcomp`, `zstd_page_fast`, `zstd_repeat_tail`, `walt_epss_dt`, `qcom_geni_con_enabled`, `parallel_dag_loader`, and SoC `gdsc_hw_ctrl_disable` enabled); the built-in layer matches `overlay.cpio` (419 entries, module layer only), `boot.img` has `ramdisk_size=0`, and `INITRAMFS_FORCE` is off |
| boot/AnyKernel3 consistency | Kernel (`Image`, `ramdisk_size=0`) and all 9 command-line entries/order match; no redundant `ramdisk-new.cpio.lz4` in ZIP; required-list checks pass |
| Installer emulation † | Previous tree: Horizon/slot A and recovery/slot B pass; inactive slot unchanged. Not re-run (see above); `anykernel-618.sh` now strips leftover boot ramdisk (`ramdisk_size=0`) and enforces the `nuwa`/`fuxi`/`ishtar` device check (`test-installer.sh` covers those devices plus unsupported-device rejection), and the packer checks the command-line list against the image |
| Kernel runtime in QEMU | Script updated for `memcomp` (BBR/CUBIC defaults, `zram` absent, `cgroup2 memory.reclaim` compression and refault SHA-256 check); not run on this host (`qemu-system-aarch64` not installed), covered on live `fuxi` below |
| TCP configuration | BBR/CUBIC and fq/fq_codel built in; CUBIC default; official mibbr in module load list |
| Resource limits | Optional via `MEM_MAX`/`MEM_HIGH`/`MEM_SWAP_MAX`/`CPU_QUOTA`; all logical CPU cores (`JOBS=$(nproc)`) used by default |

`verify` checks every staged module's versioned imports against the module or the kernel that provides each symbol ([k618_stage_crc.py](../kernel-6.18/k618_stage_crc.py), which the image build runs as well and which refuses an image on any mismatch), and confirms `mi_power`, `k618_mi_shim`, `perfmgr`, `rtg`, `sched-walt`, and `mi_game` are in the batch.

Environment: Ubuntu 26.04.1 x86_64/WSL2 with pinned Clang r584948c and Rust 1.91.1.p3. Kernel: `6.18.32-4k-gff4a6c3bb0f4-dirty`; `-dirty` identifies applied port changes. Vendor sources still emit compatibility warnings. Unmatched first-stage entries are listed in `dist/<tag>/first-stage-missing.txt`.

<a id="device"></a>

## 3 · Phone checks

After booting as described in [BUILD](BUILD.en.md#install-on-the-phone):

```bash
adb shell uname -a
adb shell cat /proc/sys/net/ipv4/tcp_available_congestion_control
adb shell cat /proc/sys/net/ipv4/tcp_congestion_control
adb shell cat /sys/devices/system/cpu/cpufreq/policy0/scaling_governor
adb shell cat /proc/sys/kernel/sched_energy_aware
adb shell cat /sys/class/power_debug/temp_aware
adb shell cat /sys/hwconf/hw_mon_info_no_clear
adb shell su -c 'dmesg | grep -E "fingerprint rules|ufscld"'
```

Defaults should be **6.18.32**, every policy running `walt` with `/proc/sys/walt` populated (falling back to `schedutil` if `sched-walt` is omitted), `sched_energy_aware` reading `1`, and `temp_aware` reading `10` (when built with `PROBE=1`, `/sys/module/k618_probe/parameters/in_recovery` also reads `N` in Android and `Y` in recovery such as TWRP); the kernel log names the touch rules (`m3` on a 13, `m2` elsewhere) and, on a KIOXIA UFS part, ufscld. Check touch/gestures, display, AOD exit by fingerprint, calls/mobile data, Wi-Fi, audio, every camera, fingerprint/face unlock, and unplugged screen-off suspend. On a 42 02 0b panel, also check fingerprint unlock at low brightness and from AOD. On every phone check a fingerprint unlock from screen off at the first attempt, and on the 13 fingerprint unlock with the screen on and off; where a wireless charger is at hand, check wireless and reverse charging.

<a id="scope"></a>

Source compilation, static checks, and ABI validation pass. On **Xiaomi 13 / fuxi** (HyperOS 4 `OS4.0.2.0.XMCCNXM`), live device testing verified boot (`boot.img` reduced from 88.66 MiB to 60.60 MiB with `ramdisk_size=0`; smooth MI-to-HyperOS splash handoff with `msm_drm.k618_cont_splash=1`; parallel DAG `k618_load` loading 304/305 batch modules in 476 ms vs 3,454 ms serial; `restorecon /data` in 1.13 s, `BootAnimationShownTiming` at 15.73 s, and `wm_boot_animation_done` at 25.30 s vs stock 5.15's 26.02 s; zero `msm_kgsl`, `kiwi_v2`, `bcl_pmic5`, `memcomp`, and `sched_walt` warnings; 143 `/sys/class/qcom-battery` nodes matching stock `fuxi` (22 `ishtar`-only nodes gated at runtime)), WALT scheduling across all 3 clusters (`17d91000.qcom,walt-epss` hardware cycle counters verified via `sched_get_task_cpu_cycles`, `plat_game_choose_cpu_fastpath` `fastpath=5` hits reduced to 0 via `ftrace` with normal multi-cluster wakeup placement, `vip_sched`/`os_cpu_qi`/`rtg`/`MiuiBpfTimeInState` active, `input_boost` forwarding and `sched_roottg_control` verified with 0 Perf HAL WALT errors), display, touch, Wi-Fi, all 4 cameras + dual ROHM BU24721 OIS, 1080p60/4K60 video recording and HEVC playback (0 SMMU faults), `s2idle` hardware deep sleep (`state_synced=1` across all providers, `disp_cc_mdss_core_gdsc`/`mmcx.lvl`/`cx.lvl` released, `AOSD`/`CXSD`/`DDR` LPM counters and `200–4224 MHz` DDR frequency scaling active), and `memcomp` (`zstd` with `zstd_page_fast`: `crypto/zstd` selftest passed, `memcomp_selftest` 3/3 pass, `shmem` 512/512 pages with 0 mismatches; 4096 real 4 KiB anon pages on A715 @ 2.592 GHz improved from 21.5 us / 7.5 us to 12.0 us compress [324.6 MiB/s, 1.79x] and 4.7 us decompress [830.8 MiB/s, 1.60x] at 3.30x ratio). **Xiaomi 13 Ultra / ishtar** and the **42 02 0b** panel have not been run on physical units yet. The 128 MiB emulation fixtures do not establish the phone's physical partition size.
