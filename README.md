# Xiaomi 13 Pro · Linux 6.18

**An Android 17 / ACK 6.18.32 port combining the Xiaomi 13 Pro's SM8550 hardware support, vendor interfaces and matching modules, with inputs reconstructed from upstream.**

[简体中文](README.zh-CN.md)

[Download kernel packages](https://github.com/JiaqiLi404/android_kernel_618_for_sm8550/releases/tag/v6.18.32-nuwa.5) · Pre-release; verified on Xiaomi 13 (`fuxi`), while `ishtar` and the `nuwa` `42 02 0b` panel await physical-device testing.

Device: **Xiaomi 13 Pro / nuwa** (main target; both of its panel variants, 38 0c 0a and 42 02 0b, are handled) and **Xiaomi 13 / fuxi** (verified on HyperOS 4 `OS4.0.2.0.XMCCNXM`: display, touch, Wi-Fi, all 4 cameras + OIS, 4K60 video recording, s2idle deep sleep, and `memcomp` with `zstd`). Driver adaptations for **Xiaomi 13 Ultra / ishtar** are included (second touch IRQ, M1 panel tuning and peak HDR, camera PHY, OIS and park lens, PM8008 camera PMIC, ToF sensor); `ishtar` and the `42 02 0b` panel have not been run on physical units yet. Software target: **NikoHyper / HyperOS 4** (`OS4.0.24.0.XEOCNXM` / `OS4.0.2.0.XMCCNXM`). Other ROM/vendor combinations require separate adaptation. Before installing, read the [usage notes](docs/BUILD.en.md#usage-notes) on the root manager and the boot screen.

## What we added

| Work | Value to users | Sources and implementation |
|:--|:--|:--|
| **Port 6.18 to SM8550** | Connect the newer kernel to the device's clock, UFS, USB, interconnect and power drivers | OnePlus driver foundation + MiCode device definitions; [driver origins](docs/PROVENANCE.en.md#drivers) |
| **Integrate device and multimedia support** | Adapt display/composer, camera, video, DSP, touch/gestures and audio interfaces, including the 13 / 13 Ultra variants | Combine SM8850, SM8550 and Xiaomi sources and handle 6.18 API/ABI differences; [sources and adaptations](docs/PROVENANCE.en.md#drivers) |
| **Match kernel, modules and boot images** | Produce a consistent module payload (407 modules), module-layer ramdisk, boot.img and AnyKernel3 package | 57 Xiaomi modules from official OTAs + rebuilt source modules; [firmware origins](docs/PROVENANCE.en.md#firmware) |
| **Make builds reproducible and inspectable** | Pin and fetch dependencies, check ABI and packaging, use all available CPU cores by default with optional cgroup resource caps | [Acquire inputs](docs/PROVENANCE.en.md#acquire) → [Build](docs/BUILD.en.md) → [Validate](docs/VALIDATION.en.md) |

The main contribution is integrating these sources against one device interface and module ABI. Performance, power use and complete hardware behavior still require target-phone testing; see [validation scope](docs/VALIDATION.en.md#scope).

## How the key changes work

**Boot with the device's own ramdisk.** The kernel carries only the project's module layer (`/lib/modules`, its load lists and the batch loader) and unpacks it after the ramdisk the bootloader passes. The device's vendor_boot/init_boot ramdisk, or a recovery/TWRP ramdisk, stays in charge; only same-named module files and lists are replaced. [Sources and implementation](docs/PROVENANCE.en.md#drivers)

**WALT scheduler & in-kernel FEAS.** Synthesizes `/soc/walt/qcom,walt-epss` from SM8550's `/soc/qcom,cpufreq-hw` EPSS registers at early OF init without changing KMI layouts, loads `madrid` 6.18 `rtg.ko`, `sched-walt.ko`, and `mi_game.ko` together with `k618_mi_shim.ko` (`mist` symbol shims, SM8550 `input_boost` sysctl aliases, `sched_roottg_control`, and `/dev/migt` frame callback), pairs them with `perfmgr.ko` for zero-daemon in-kernel FEAS driven by `mi_game` frame pacing and `sconfig` game-mode transitions, and retains the `walt`→`schedutil` fallback when no WALT module is present. [Sources and implementation](docs/PROVENANCE.en.md#defaults)

**In-memory page compression (`memcomp`).** Replaces `zram` with `nakixii/memcomp` ported to ACK 6.18.32 (`CONFIG_MEMCOMP=y`, `CONFIG_ZSMALLOC=y`, `CONFIG_ZRAM=n`, `CONFIG_ZSWAP=n`, default `zstd`), compressing reclaimed anonymous and shmem pages directly into `zsmalloc` while keeping `struct swap_info_struct` and all module KMI CRCs unchanged. [Sources and implementation](docs/PROVENANCE.en.md#defaults)

## Follow these steps

| Step | Guide | Result |
|:--|:--|:--|
| 1 | [PROVENANCE: sources and dependencies](docs/PROVENANCE.en.md) | All pinned sources, toolchains, firmware partitions and required files |
| 2 | [BUILD: build and install](docs/BUILD.en.md) | boot.img and AnyKernel3 ZIP |
| 3 | [VALIDATION: checks](docs/VALIDATION.en.md) | Input, ABI, package and optional installer-emulation results |

Complete the host setup in the dependency guide first, then clone and build:

```bash
git clone https://github.com/JiaqiLi404/android_kernel_618_for_sm8550.git xiaomi13-k618
cd xiaomi13-k618
bash scripts/run-limited.sh bootstrap
bash scripts/run-limited.sh build
bash scripts/run-limited.sh verify
```

## Directory roles

| Category | Directories / files |
|:--|:--|
| **Initial GitHub upload** | This page, `docs/`, `kernel-6.18/`, `patches/`, `profiles/`, `provenance/`, `scripts/`, `tools/`, `assets/SHA256SUMS` and root Git configuration files |
| **Downloaded dependencies** | Sources, toolchains and firmware inside the Linux `BUILD_ROOT`; `assets/*.tar.zst` / `*.deb` are optional caches excluded from Git |
| **Intermediate files and logs** | Compilation/staging directories inside `BUILD_ROOT`, plus `logs/`; excluded from Git |
| **Final outputs** | `dist/release/`: boot image, AnyKernel3 installer, reports and checksums; publish as Release assets when needed |

## License

Project-authored code, build scripts, patches and documentation are licensed under **GNU GPL v2 only (`GPL-2.0-only`)**, unless a file states otherwise; see [LICENSE](LICENSE). You may use, modify and redistribute them under its terms. Distributing covered binaries requires providing the corresponding source as specified by the license.

Third-party code retains its original copyright notices, licenses and exceptions. Firmware and vendor binary modules remain subject to their original terms; this license grants no additional redistribution rights for them. See [sources and dependencies](docs/PROVENANCE.en.md) for their origins.
