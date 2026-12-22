# Sources, changes and dependency acquisition

[简体中文](PROVENANCE.zh-CN.md) · [Home](../README.md) · Next: [Build](BUILD.en.md)

This page identifies the inputs, our adaptations and the steps to obtain everything needed. Full URLs, revisions and partition hashes are pinned in [input-sources.json](../provenance/input-sources.json); the links below identify fixed upstream versions.

<a id="acquire"></a>

## 1 · Prepare the host and acquire all dependencies

Use **Ubuntu 26.04 x86_64 / WSL2** (or another modern x86_64 Linux host) with at least **80 GiB free Linux disk space**. The build workspace must use a native Linux filesystem; project and workspace paths must contain no spaces. systemd and cgroup v2 are only required if you opt in to `MEM_MAX`/`CPU_QUOTA` resource limits.

In a Linux shell, from the project root:

```bash
sudo apt-get update
sudo apt-get install -y \
  build-essential git python3 rsync make bc bison flex \
  libssl-dev libelf-dev libncurses-dev zlib1g-dev \
  cpio lz4 zstd kmod zip unzip file binutils \
  systemd util-linux pkg-config erofs-utils python3-zstandard
findmnt -t cgroup2
bash scripts/run-limited.sh bootstrap
bash scripts/run-limited.sh bootstrap --check
```

`bootstrap` fetches pinned sources and toolchains, applies the SoC patch, extracts official OTA partitions and verifies inputs. After **`Ready for bash scripts/run-limited.sh build`** and **`INPUT VALIDATION PASSED`**, continue to [BUILD](BUILD.en.md). By default `run-limited.sh` uses all available CPU cores without forced cgroup caps; set `MEM_MAX`/`MEM_HIGH`/`MEM_SWAP_MAX`/`CPU_QUOTA` if you want systemd cgroup limits enforced.

The default build workspace is `build/` inside the repository (git-ignored) and printed by the script. To customize it (required if the repository is cloned under `/mnt/*`), first set `export BUILD_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/xiaomi13-k618"` and retain that variable for preparation, building and validation. Start with an empty directory; interrupted downloads can resume by rerunning `bootstrap` in the same workspace.

### How the inputs are assembled

1. Fetch the **13 source/toolchain repositories** and **two vendor refs** below.
2. Apply [soc-sm8550.patch](../patches/soc-sm8550.patch) to the OnePlus SoC foundation, verify the resulting source tree and assemble the vendor sources. The patch affects **229 files**; origins and tree hashes are in [soc-baseline.json](../provenance/soc-baseline.json).
3. Extract the **six partitions** from the two official OTAs below, unpack ramdisks/EROFS, and verify the [individual hashes](../provenance/binary-modules.tsv) of **57 selected Xiaomi modules**.

This route produces the complete workspace directly. The three `assets/*.tar.zst` files are optional offline caches of these inputs. If already available, use `bash scripts/run-limited.sh prepare` instead of `bootstrap`; it verifies [SHA256SUMS](../assets/SHA256SUMS) before extraction and refuses a cache whose SoC tree or ToF source predates the current inputs.

<a id="drivers"></a>

## 2 · Driver and tool origins, and our adaptations

| Input source | Use in this project | Adaptation / implementation |
|:--|:--|:--|
| [ACK 6.18.32 / Android 17](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d) | GKI core and modules | [6.18 API/config and root integration](../kernel-6.18/k618_gki.sh), [`/soc/walt` EPSS DT synthesis and `qcom_geni_serial.con_enabled`](../kernel-6.18/k618_ports.py) |
| [OnePlus SM8850 kernel](https://github.com/OnePlusOSS/android_kernel_oneplus_sm8850/tree/fc30e54174d254ff7f33622a9278e4435f6718d2) + [MiCode fuxi-t-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/7fad87dc178d09489b74a714e4a525d56f546855) | SM8550 clocks, TLMM, interconnect, UFS/ICE, USB, device definitions, DSP RPC, the 13 Ultra's PM8008 camera PMIC, and the UFS and charger nodes the ROM reads | [SoC baseline patch](../patches/soc-sm8550.patch), [device adaptation](../kernel-6.18/k618_kalama.py), [RPC](../kernel-6.18/k618_rpc515.sh), [PM8008 import](../kernel-6.18/k618_fuxi_mods.py), [UFS nodes](../kernel-6.18/k618_ufs.py), [charger](../kernel-6.18/k618_mi_charger.py) |
| [OnePlus SM8850 modules](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8850/tree/5ab2a689ff87d7d28c511f1762cf41c1b90d965a) | Display, camera, GPU, audio, WLAN, NFC and data paths; corresponding vendor/qcom, oplus, nxp and st directories | [Component selection](../kernel-6.18/k618_tp_get.sh), [6.18/vendor ABI adaptation and SM8550 GPU/WLAN/camera fixes](../kernel-6.18/k618_tp_fix.py) |
| [OnePlus SM8550 modules](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8550/tree/f3cc5d4de0e01dae3a935755367cc43f43c09761) | video-driver and eva-kernel for this device’s video/EVA interfaces | [Source integration and compatibility](../kernel-6.18/k618_tp_fix.py) |
| [MiCode zeus-s-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/7d10d738b2c4299f3b8549c61a01ece39f19c788) | drivers/input/touchscreen/fts_spi and xiaomi | [Touch, gesture and THP integration](../kernel-6.18/k618_touch.sh), [13 / 13 Ultra pins and THP](../kernel-6.18/k618_touch_devices.py), [13 fingerprint rules](../kernel-6.18/k618_touch_m3.py) |
| [MiCode ishtar-t-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/16c625d2e63c5c38370f00fdff5e44be217ff6d5) | drivers/input/stmvl53l5: the 13 Ultra's VL53L5 ToF sensor | [Build](../kernel-6.18/k618_tof.sh), [6.18 interface adaptation](../kernel-6.18/k618_tof_fix.py) |
| [ACK initramfs.c](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/init/initramfs.c) | Built-in initramfs | The kernel carries only the module layer and unpacks it after the bootloader's ramdisk (normal boot or recovery/TWRP); [unpack order](../kernel-6.18/k618_ports.py), [layer](../kernel-6.18/k618_irbuild.sh), [image](../kernel-6.18/k618_bootimg.sh) |
| [ACK CS35L41 / Cirrus DSP](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d) | CS35L41 / Cirrus DSP | [Device amplifier interface adaptation](../kernel-6.18/k618_cs35l41_fix.py) |
| [KernelSU](https://github.com/tiann/KernelSU/tree/fdd2012b811825045f757d6dc502707558f140f7) | Built-in official KernelSU v3.3.2 (without SUSFS) | [6.18 integration](../kernel-6.18/k618_gki.sh) |
| [mkbootimg](https://android.googlesource.com/platform/system/tools/mkbootimg/+/f5c284e8998dd8a085cf027bb518b6c2b84cf744) / [AnyKernel3](https://github.com/osm0sis/AnyKernel3/tree/020dfeccf9d7e962a48400fc94d3e451df92eead) | Boot-image tools and installer | [boot packaging](../kernel-6.18/k618_timg.sh), [installer script](../tools/ak3/anykernel-618.sh) |

**Xiaomi 13 / 13 Ultra:** compared with those phones' official firmware (fuxi OS3.0.309.0.WMCCNXM, ishtar OS3.0.308.0.WMACNXM; modules, device trees and the stock display and camera modules), the tree adds THP selection from the device tree and the 13 Ultra's second touch interrupt pin. The [display interface](../kernel-6.18/k618_mi_disp.c) sends the FOD/AOD commands on every panel and adds the 13 Ultra M1 panel's DSC rate-control values, DBI-BWG / skip-source sets by brightness band and temperature, 26h/2Fh/BAh rewrites and local-HBM calibration from SMEM, and the 13 M3 panel's DC dimming and HBM (options `msm_drm.m1_dbi`, `m1_gamma`, `m1_lhbm_cal`, `m1_dsc`, `build_id`, `dc_skip`). [k618_tp_fix.py](../kernel-6.18/k618_tp_fix.py) adds the 13 Ultra's `qcom,csiphy-v2.1.2-m1` camera PHY table, OIS (BU24721, BU24532, RUMBA-S4H, SEM1217S), Xiaomi 13 camera sensor power sequences (`SENSOR_BOB` / `SENSOR_BOB2` and `SENSOR_SEQ_TYPE_MAX`), and 16-byte stride alignment in `cam_vfe_bus_ver3_update_wm()` so video recording does not fault the VFE FD write-master SMMU; OIS chip firmware is rewritten only with `camera.k618_ois_flash_update=1`. PM8008, ToF and the fuel-gauge charger nodes complete it ([k618_mi_charger.py](../kernel-6.18/k618_mi_charger.py)). These firmware packages are references, not build inputs; Xiaomi 13 (`fuxi`) has been verified on hardware, while `ishtar` has not been run yet.

**AOD exit on all three panels:** AOD_TO_NORMAL follows the stock driver; after a fingerprint-driven exit below 120 Hz the 13 Pro (M2) and 13 Ultra (M1) panels get their timing switch again, and M1 after every nolp.

**The 13 Pro's second panel and per-unit panel data:** the 13 Pro's device tree has two panels, 38 0c 0a and 42 02 0b. For the 42 02 0b (`mi,local-hbm-alpha-ctrl-aa-area`) the display interface sets the 87h alpha of every local-HBM command from the stock table by brightness, writes 51h around the fingerprint area and turns dimming back on afterwards (`msm_drm.lhbm_alpha`). On every panel the name comes from `msm_drm.dsi_display0`, the white point from `msm_drm.oled_wp` / `sec_oled_wp` or the panel, and the build id is read from the panel (DAh; on the 38 0c a failed read keeps 0xA0); max-brightness-clone, the panel-on dimming delay and local HBM come from the device tree. The 13 Ultra adds peak HDR (feature 27, `msm_drm.m1_peak`) and the OIS park-lens thread (packet 6), which is stopped before power-down so closing the camera cannot hang.

**Panel events:** the 42 02 0b is in none of the device tree's touch, `charge-screen` or `thermal-screen` panel lists, so [touch](../kernel-6.18/k618_touch_devices.py), the [charger](../kernel-6.18/k618_mi_charger.py) and [k618_mi_thermal](../kernel-6.18/k618_mi_thermal.c) take the registered panel when none of their list is; the charger also retries every 5 s until msm_drm is up.

**Device-tree audit:** [k618_dtvariants.py](../kernel-6.18/k618_dtvariants.py) merges each phone's base tree and overlay as the bootloader does and lists every node with the driver that binds it. Every hardware part of the three phones has a driver here; the only function with two parts is the 13 Pro's panel. Xiaomi 13 (`fuxi`) has been verified on hardware; `ishtar` and the `42 02 0b` panel have not been run yet.

**The 13's touch on the fingerprint path:** the three phones' stock touch modules are three builds of one Xiaomi source tree: the 13 Pro runs variant m2, the 13 Ultra m1 and the 13 m3. [k618_touch_m3.py](../kernel-6.18/k618_touch_m3.py) adds the 13's rules, chosen from the touch node's firmware name (`st_fts_m3`; `fts_touch_spi.k618_m3`): the fingerprint authentication state (mode 41), the press reported by the IC's long-press event, the suspend, resume and gesture work waiting for the system to resume, and the pocket-mode long press as stock. On all three phones the THP-off command now goes only to THP firmware (`fts,support-thp-fw`; the 13's firmware has none), and the last touch going up reports the fingerprint release (`fod_press_status` 0) as every stock build does (`fts_touch_spi.k618_fod_up`). Nothing here writes the touch IC's flash.

**Power, storage and display nodes the ROM reads:** `mi_power` ([k618_mi_power.c](../kernel-6.18/k618_mi_power.c), built under the stock module name) provides `/sys/class/power_debug/temp_aware`, which PowerKeeper's low-temperature handler writes and mi_thermald and the camera services read (as stock: it starts at 10 and keeps written values 1-9). The UFS host gains `ufs_monitor` (read and write latency statistics, host side only) and, on the KIOXIA parts the stock driver supports, `ufscld` (the vendor's defragmentation with the stock device commands); [k618_ufs.py](../kernel-6.18/k618_ufs.py) adds [k618_ufs_mi.c](../kernel-6.18/k618_ufs_mi.c) to ufs-qcom, and `ufs_qcom.k618_cld=0` / `ufs_qcom.k618_ufs_monitor=0` leave the nodes out. The display interface adds `/sys/hwconf/hw_mon` and `hw_mon_info_no_clear` (display usage statistics as JSON: lit time, time per refresh rate, boot time and panel id are counted, the other keys keep stock's initial 0). The charger builds its wireless block again (`CONFIG_MI_WIRELESS=y`: reverse charging, the wireless chip's firmware and state, and `wlscharge_control_limit`, which mi_thermald writes), without fuxi's log line per firmware byte, and [k618_fix618.py](../kernel-6.18/k618_fix618.py) extends `enum xm_property_id` (`XM_PROP_MAX = 233`) with 31 HyperOS 4 `/sys/class/qcom-battery` integer attributes (`smart_chg`, `screen_cctog`, `cc_toggle`, `fg_raw_soc`, etc.) matched to stock `fuxi` `qti_battery_charger.ko`.

**Pinned tools:** [Clang r584948c](https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+/4a7d0a5e443c27d8f68fbd46abfab464e1355a69), [Rust 1.91.1.p3](https://android.googlesource.com/platform/prebuilts/rust-toolchain/linux-x86/+/a04f70c5179f23eff11c58cb480acee4afb1334b), [clang-tools / bindgen](https://android.googlesource.com/platform/prebuilts/clang-tools/+/4155cb466dcd9b53c6f873829c53aa6f905449dd), [kernel-build-tools / pahole](https://android.googlesource.com/kernel/prebuilts/build-tools/+/78af2daf5d9d36fc6e1ddb28ee0d7b6516709eb4), [build-tools](https://android.googlesource.com/platform/prebuilts/build-tools/+/e25d4821f50af3f6e0b87d7751dfd27037445fe5). `bootstrap` selects the required Linux directories and downloads [QEMU 8.2.2 static](https://archive.ubuntu.com/ubuntu/pool/universe/q/qemu/qemu-user-static_8.2.2+ds-0ubuntu1.18_amd64.deb) only when `WITH_INSTALLER_QEMU=1` is set for optional installer emulation. Do not substitute an arbitrary system Clang. build-tools also includes the `common/bison` data required by Bison.


<a id="firmware"></a>

## 3 · Binary inputs from official firmware

| Fixed official full-OTA download | Extracted partitions | Use |
|:--|:--|:--|
| [nuwa OS3.0.311.0.WMBCNXM](https://bigota.d.miui.com/OS3.0.311.0.WMBCNXM/nuwa-ota_full-OS3.0.311.0.WMBCNXM-user-16.0-0113895944.zip) | `init_boot`, `vendor_boot`, `vendor_dlkm` | Generic/vendor ramdisks, device modules and load lists |
| [madrid OS4.0.24.0.XEOCNXM](https://bigota.d.miui.com/OS4.0.24.0.XEOCNXM/madrid-ota_full-OS4.0.24.0.XEOCNXM-user-17.0-81ece9ec12.zip) | `vendor_boot`, `vendor_dlkm`, `system_dlkm` | Selected Xiaomi 6.18 modules and partition contents |


The entry reads the required payload data with HTTP Range, verifies operation and final partition hashes, then extracts files with mkbootimg/lz4/cpio/fsck.erofs. If Range is unavailable, download the full ZIP above into `downloads/` beneath `BUILD_ROOT`, retain its original filename and rerun `bootstrap`.

The nuwa boot inputs are byte-identical to these official OS3.0.311.0 images; **the runtime target remains the HyperOS port named on the home page**. Closed modules remain identified firmware binaries. The project implements compatible [thermal](../kernel-6.18/k618_mi_thermal.c), [reclaim](../kernel-6.18/k618_perf_helper.c), [memory-info](../kernel-6.18/k618_mi_memory.c), [display](../kernel-6.18/k618_mi_disp.c), [power-debug](../kernel-6.18/k618_mi_power.c), [UFS](../kernel-6.18/k618_ufs_mi.c) and other interfaces without claiming complete private functionality. Public sources retain upstream headers and licenses.

<a id="defaults"></a>

## 4 · Vendor capabilities and kernel defaults

This port keeps upstream ACK 6.18.32 memory reclaim and power defaults alongside Xiaomi's official 6.18 WALT and game scheduling modules.

- **WALT scheduler & `mi_game`:** [k618_ports.py](../kernel-6.18/k618_ports.py) synthesizes `/soc/walt/qcom,walt-epss` (`compatible = "qcom,epss"`) from `/soc/qcom,cpufreq-hw` during `of_core_init()` without enabling `CONFIG_OF_DYNAMIC` or altering `struct device_node` KMI CRCs. The batch loads `madrid` 6.18 `rtg.ko`, `sched-walt.ko`, and `mi_game.ko` alongside [k618_mi_shim.c](../kernel-6.18/k618_mi_shim.c) (`mist.ko` symbol stubs with exact MODVERSIONS CRCs, transparent `input_boost`→`touch_boost`/`powerkey_boost` sysctl forwarding for SM8550's `init.kernel.post_boot-kalama.sh`, and `sched_roottg_control` compatibility for `libqti-perfd.so`), automatically disabling `k618_probe`'s `walt_compat=1` placeholder while keeping the `walt`→`schedutil` fallback in [k618_gki.sh](../kernel-6.18/k618_gki.sh). At staging time, [k618_patch_plat_common.py](../kernel-6.18/k618_patch_plat_common.py) fixes `plat_common.ko`'s `plat_game_choose_cpu_fastpath()` NULL-hook fallback from `mov w0, wzr` (`0`) to `mov w0, #-1` (`-1`), preventing `sched-walt.ko` from taking `fastpath=5` (`candidates=0x1`, CPU 0) on every CFS wakeup if `mi_game.ko` is omitted.
- **In-kernel FEAS (`perfmgr.ko`):** [k618_perfmgr.c](../kernel-6.18/k618_perfmgr.c) receives per-frame producer notifications directly from `mi_game.ko`'s `/dev/migt` `ioctl(cmd=1)` path via `k618_shim_set_frame_cb()` ([k618_mi_shim.h](../kernel-6.18/k618_mi_shim.h)) and game-mode transitions (`MGAME`/`TGAME`) from [k618_mi_thermal.c](../kernel-6.18/k618_mi_thermal.c)'s `sconfig` notifier, driving OPP-stepped `FREQ_QOS_MAX` ceilings across SM8550's three CPU clusters with runtime sysfs parameters under `/sys/module/perfmgr/parameters/` and no userspace daemon.
- **Hardware deep sleep (`AOSD` / `CXSD` / `DDR`):** [k618_ports.py](../kernel-6.18/k618_ports.py) adds `qcom_geni_serial.con_enabled` (default `0`, honoring the SM8550 bootloader parameter) so `qcom_geni_serial` binds `a9c000.qcom,qup_uart` in sleep pinctrl without registering a console; removing `initcall_blacklist=qcom_geni_serial_init` allows GCC and all five NOC interconnect providers to complete `sync_state()`, releasing boot-time `INT_MAX` bandwidth votes and unused `bi_tcxo` clocks. [k618_fix618.py](../kernel-6.18/k618_fix618.py) removes the `HW_CONTROL_MASK` `-EBUSY` guard in `gdsc-regulator.c` (`gdsc_disable()`) to match stock SM8550 behavior so `sde_rsc_mode2_entry_v3()` can drop its SW vote on `disp_cc_mdss_core_gdsc` and release `pm_v6e_s1_level` (`mmcx.lvl`) / `pm_v6e_s6_mmcx_sup_level` (`cx.lvl`).
- **In-memory page compression (`memcomp`):** [patches/memcomp-6.18.patch](../patches/memcomp-6.18.patch) ports `nakixii/memcomp` (RFC v1) to ACK 6.18.32 (`zs_obj_read_begin`/`zs_obj_write`, synchronous `crypto_acomp`, per-CPU swap cluster allocation, and 6.18 MM/shmem hooks) with [k618_gki.sh](../kernel-6.18/k618_gki.sh) setting `CONFIG_MEMCOMP=y`, `CONFIG_ZSMALLOC=y`, `CONFIG_ZRAM=n`, and `CONFIG_ZSWAP=n` (default compressor `zstd`). The transport bitmap is stored in an external `swap_memcomp_transport[MAX_SWAPFILES]` array indexed by `si->type`, keeping `struct swap_info_struct` and all module KMI CRCs unchanged. [k618_ports.py](../kernel-6.18/k618_ports.py) (`zstd_page_fast`) also splits `crypto/zstd.c`'s per-CPU `cctx`/`dctx` workspaces to eliminate redundant per-request stream/ctx reinitialization and uses `zstd` level `-1` (`ZSTD_fast`, uncompressed literals) on `<= PAGE_SIZE` single-buffer requests while preserving default level `3` for larger/multi-segment requests.
- **Existing vendor capabilities:** selected `mi_reclaim` provides watermark boosting, `mi_mtmr` provides VIP page-cache protection, `perf_actuator` / `os_cpu_qi` provide `/dev/xr_fbt`, and `mibbr` provides per-application TCP support. All come from the official madrid OTA above; see the [module identities](../provenance/binary-modules.tsv).
- **TCP:** [BBR](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/ipv4/tcp_bbr.c) and [CUBIC](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/ipv4/tcp_cubic.c) are built in, alongside [fq](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/sched/sch_fq.c) and [fq_codel](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/sched/sch_fq_codel.c) queue disciplines. The global default is **CUBIC**; the selected official `mibbr.ko` supplies vendor application policy.

With dependencies ready, continue to [BUILD: build and install](BUILD.en.md).
