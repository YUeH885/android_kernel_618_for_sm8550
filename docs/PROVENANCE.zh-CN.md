# 来源、改动与依赖获取

[English](PROVENANCE.en.md) · [首页](../README.zh-CN.md) · 下一步：[构建](BUILD.zh-CN.md)

本页说明依赖从哪里来、我们如何适配，以及怎样一次取得完整输入。完整 URL、提交号、分区哈希见 [input-sources.json](../provenance/input-sources.json)；下表链接均指向固定上游版本。

<a id="acquire"></a>

## 1 · 准备宿主并取得全部依赖

使用 **Ubuntu 26.04 x86_64 / WSL2**（或其他现代 x86_64 Linux 宿主），准备至少 **80 GiB Linux 可用磁盘空间**。构建工作区须在原生 Linux 文件系统中，项目和工作区路径均不能含空格。仅在主动启用 `MEM_MAX` / `CPU_QUOTA` 资源限制时需要 systemd 与 cgroup v2。

在项目根目录的 Linux shell 中安装依赖：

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

`bootstrap` 自动下载固定源码和工具链、应用 SoC 补丁、从官方 OTA 提取分区并校验。看到 **`Ready for bash scripts/run-limited.sh build`** 和 **`INPUT VALIDATION PASSED`** 后，依赖即已就绪，继续 [BUILD](BUILD.zh-CN.md)。`run-limited.sh` 默认使用全部逻辑核且不强制 cgroup 上限；如需限流可按需设置 `MEM_MAX` / `MEM_HIGH` / `MEM_SWAP_MAX` / `CPU_QUOTA`。

构建工作区默认创建在仓库内的 `build/` 目录（已加入 `.gitignore`），脚本运行时会打印位置。自定义时（或仓库位于 `/mnt/*` 时），先设置 `export BUILD_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/xiaomi13-k618"`，后续准备、构建和验证保持同一变量。使用空目录；中断后可在同一工作区重跑 `bootstrap`。

### 输入如何组装

1. 获取下表的 **13 个源码 / 工具链仓库**和 **2 个 vendor 引用**。
2. 在一加 SoC 基础上应用 [soc-sm8550.patch](../patches/soc-sm8550.patch)，核对目标源码树，再组装 vendor 源码。补丁涉及 **229 个文件**，来源与树哈希见 [soc-baseline.json](../provenance/soc-baseline.json)。
3. 从两个官方 OTA 提取下表的 **6 个分区**，解包 ramdisk / EROFS，并核对 **57 个选用小米模块**的[单项哈希](../provenance/binary-modules.tsv)。

这条路线直接生成完整工作区。三个 `assets/*.tar.zst` 是这些输入的可选离线缓存；已持有缓存时，可用 `bash scripts/run-limited.sh prepare` 代替 `bootstrap`，按 [SHA256SUMS](../assets/SHA256SUMS) 校验解包；SoC 源码树或 ToF 源码早于当前输入的缓存会被拒绝。

<a id="drivers"></a>

## 2 · 驱动和工具从哪里来，我们改了什么

| 输入来源 | 用于本项目 | 适配 / 实现 |
|:--|:--|:--|
| [ACK 6.18.32 / Android 17](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d) | GKI 核心、内核模块 | [6.18 API / 配置与 root 集成](../kernel-6.18/k618_gki.sh)、[`/soc/walt` EPSS DT 合成与 `qcom_geni_serial.con_enabled`](../kernel-6.18/k618_ports.py) |
| [OnePlus SM8850 kernel](https://github.com/OnePlusOSS/android_kernel_oneplus_sm8850/tree/fc30e54174d254ff7f33622a9278e4435f6718d2) + [MiCode fuxi-t-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/7fad87dc178d09489b74a714e4a525d56f546855) | SM8550 时钟、TLMM、互联、UFS / ICE、USB、设备定义、DSP RPC、13 Ultra 的 PM8008 相机电源，以及 ROM 读取的 UFS 与充电节点 | [SoC 基线补丁](../patches/soc-sm8550.patch)、[设备适配](../kernel-6.18/k618_kalama.py)、[RPC](../kernel-6.18/k618_rpc515.sh)、[PM8008 导入](../kernel-6.18/k618_fuxi_mods.py)、[UFS 节点](../kernel-6.18/k618_ufs.py)、[充电](../kernel-6.18/k618_mi_charger.py) |
| [OnePlus SM8850 modules](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8850/tree/5ab2a689ff87d7d28c511f1762cf41c1b90d965a) | 显示、相机、GPU、音频、WLAN、NFC 和数据通路；保留对应 vendor/qcom、oplus、nxp、st 源码目录 | [组件选取](../kernel-6.18/k618_tp_get.sh)、[6.18 / vendor ABI 适配与 SM8550 GPU / WLAN / 相机修复](../kernel-6.18/k618_tp_fix.py) |
| [OnePlus SM8550 modules](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8550/tree/f3cc5d4de0e01dae3a935755367cc43f43c09761) | video-driver 与 eva-kernel，匹配本设备的视频 / EVA 接口 | [源码组合与兼容处理](../kernel-6.18/k618_tp_fix.py) |
| [MiCode zeus-s-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/7d10d738b2c4299f3b8549c61a01ece39f19c788) | drivers/input/touchscreen/fts_spi 与 xiaomi | [触摸、手势与 THP 集成](../kernel-6.18/k618_touch.sh)、[13 / 13 Ultra 引脚与 THP](../kernel-6.18/k618_touch_devices.py)、[13 指纹规则](../kernel-6.18/k618_touch_m3.py) |
| [MiCode ishtar-t-oss](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/16c625d2e63c5c38370f00fdff5e44be217ff6d5) | drivers/input/stmvl53l5：13 Ultra 的 VL53L5 ToF 测距 | [编译](../kernel-6.18/k618_tof.sh)、[6.18 接口适配](../kernel-6.18/k618_tof_fix.py) |
| [ACK initramfs.c](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/init/initramfs.c) | 内置 initramfs | 内核只内置模块层，并在 bootloader 交来的 ramdisk 之后解包（正常启动或 recovery / TWRP）；[解包顺序](../kernel-6.18/k618_ports.py)、[模块层](../kernel-6.18/k618_irbuild.sh)、[镜像](../kernel-6.18/k618_bootimg.sh) |
| [ACK CS35L41 / Cirrus DSP](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d) | CS35L41 / Cirrus DSP | [设备功放接口适配](../kernel-6.18/k618_cs35l41_fix.py) |
| [KernelSU](https://github.com/tiann/KernelSU/tree/fdd2012b811825045f757d6dc502707558f140f7) | 内建官方 KernelSU v3.3.2（不含 SUSFS） | [6.18 集成](../kernel-6.18/k618_gki.sh) |
| [mkbootimg](https://android.googlesource.com/platform/system/tools/mkbootimg/+/f5c284e8998dd8a085cf027bb518b6c2b84cf744) / [AnyKernel3](https://github.com/osm0sis/AnyKernel3/tree/020dfeccf9d7e962a48400fc94d3e451df92eead) | boot 镜像工具、安装器 | [boot 打包](../kernel-6.18/k618_timg.sh)、[安装脚本](../tools/ak3/anykernel-618.sh) |

**小米 13 / 13 Ultra：** 对照两台手机的官方固件（fuxi OS3.0.309.0.WMCCNXM、ishtar OS3.0.308.0.WMACNXM，比较模块、设备树及原厂显示和相机模块），本树按设备树决定 THP，并支持 13 Ultra 的第二个触摸中断脚。[显示接口](../kernel-6.18/k618_mi_disp.c)对所有面板发送指纹高亮 / AOD 命令，并加入 13 Ultra M1 面板的 DSC 码率控制参数、按亮度段与温度切换的 DBI-BWG / skip-source 命令、26h / 2Fh / BAh 改写、来自 SMEM 的局部高亮校准，以及 13 M3 面板的 DC 调光与 HBM（参数 `msm_drm.m1_dbi`、`m1_gamma`、`m1_lhbm_cal`、`m1_dsc`、`build_id`、`dc_skip`）。[k618_tp_fix.py](../kernel-6.18/k618_tp_fix.py) 加入 13 Ultra 的 `qcom,csiphy-v2.1.2-m1` 相机 PHY 表、OIS（BU24721、BU24532、RUMBA-S4H、SEM1217S）、小米 13 相机传感器上电序列（`SENSOR_BOB` / `SENSOR_BOB2` 与 `SENSOR_SEQ_TYPE_MAX`），以及 `cam_vfe_bus_ver3_update_wm()` 的 16 字节 stride 对齐以修复录像时 VFE FD write-master SMMU 缺页；只有 `camera.k618_ois_flash_update=1` 时才改写 OIS 芯片固件。另有 PM8008、ToF 及电量计充电节点（[k618_mi_charger.py](../kernel-6.18/k618_mi_charger.py)）。这些固件包只作对照，不是构建输入；小米 13（`fuxi`）已真机验证，`ishtar` 尚未真机运行。

**三种面板的 AOD 退出：** AOD_TO_NORMAL 与原厂驱动一致；低于 120 Hz 时由指纹退出 AOD 后，13 Pro（M2）和 13 Ultra（M1）面板会重发时序切换命令，M1 在每次 nolp 后也会重发。

**13 Pro 的第二种面板与逐台面板数据：** 13 Pro 的设备树里有两种面板：38 0c 0a 和 42 02 0b。对 42 02 0b（`mi,local-hbm-alpha-ctrl-aa-area`），显示接口按亮度从原厂表取每条局部高亮命令的 87h，在指纹区域前后写 51h，结束后重新打开调光（`msm_drm.lhbm_alpha`）。所有面板的面板名取自 `msm_drm.dsi_display0`，白点取自 `msm_drm.oled_wp` / `sec_oled_wp` 或从面板读取，版本号从面板读取（DAh；38 0c 读取失败时仍用 0xA0）；max-brightness-clone、开屏调光延时和局部高亮开关取自设备树。13 Ultra 另有 peak HDR（feature 27，`msm_drm.m1_peak`）和 OIS 镜头归位线程（包 6），断电前先停线程，关相机不会卡住。

**面板事件：** 42 02 0b 不在设备树中触摸、`charge-screen`、`thermal-screen` 的面板列表里，因此[触摸](../kernel-6.18/k618_touch_devices.py)、[充电](../kernel-6.18/k618_mi_charger.py)和[k618_mi_thermal](../kernel-6.18/k618_mi_thermal.c)在列表中的面板都未注册时改用已注册的面板；充电驱动还会每 5 秒重试，直到 msm_drm 起来。

**设备树核查：** [k618_dtvariants.py](../kernel-6.18/k618_dtvariants.py) 按 bootloader 的方式合并每台手机的基础树和覆盖层，列出每个节点及绑定它的驱动。三台手机的每个硬件部件在这里都有驱动；唯一有两种器件的是 13 Pro 的面板。小米 13（`fuxi`）已完成真机验证，`ishtar` 与 42 02 0b 面板尚未真机运行。

**13 指纹路径上的触摸：** 三台手机的原厂触摸模块是小米同一份源码的三个编译版本：13 Pro 用 m2，13 Ultra 用 m1，13 用 m3。[k618_touch_m3.py](../kernel-6.18/k618_touch_m3.py) 加入 13 的规则，按触摸节点的固件名（`st_fts_m3`；`fts_touch_spi.k618_m3`）选用：指纹认证状态（模式 41）、由 IC 的长按事件报告按压、挂起 / 恢复与手势切换先等系统恢复，以及口袋模式下的长按，均照原厂。三台手机的“关 THP”命令现在只发给带 THP 的固件（`fts,support-thp-fw`；13 的固件没有），最后一指抬起时报告指纹抬起（`fod_press_status` 0），与所有原厂版本一致（`fts_touch_spi.k618_fod_up`）。这里不写触摸 IC 的闪存。

**ROM 读取的功耗、存储与显示节点：** `mi_power`（[k618_mi_power.c](../kernel-6.18/k618_mi_power.c)，以原厂模块名编译）提供 `/sys/class/power_debug/temp_aware`：PowerKeeper 的低温处理写它，mi_thermald 和相机服务读它（照原厂：初值 10，只保存写入的 1-9）。UFS 主机新增 `ufs_monitor`（读写延迟统计，只在主机侧），并在原厂驱动支持的 KIOXIA 型号上提供 `ufscld`（厂商碎片整理，设备命令与原厂相同）；[k618_ufs.py](../kernel-6.18/k618_ufs.py) 把 [k618_ufs_mi.c](../kernel-6.18/k618_ufs_mi.c) 加入 ufs-qcom，`ufs_qcom.k618_cld=0` / `ufs_qcom.k618_ufs_monitor=0` 可去掉这些节点。显示接口新增 `/sys/hwconf/hw_mon` 与 `hw_mon_info_no_clear`（以 JSON 给出显示使用统计：亮屏时长、各刷新率时长、开机时长和面板编号有计数，其余键保持原厂初值 0）。充电驱动重新编入无线充电部分（`CONFIG_MI_WIRELESS=y`：反向充电、无线芯片固件与状态，以及 mi_thermald 写入的 `wlscharge_control_limit`），去掉 fuxi 源码中每个固件字节一行的日志，并由 [k618_fix618.py](../kernel-6.18/k618_fix618.py) 扩展 `enum xm_property_id`（`XM_PROP_MAX = 233`）补齐 31 个整型与 6 个字符串 HyperOS 4 `/sys/class/qcom-battery` 属性（`smart_chg`、`screen_cctog`、`cc_toggle`、`fg_raw_soc` 等），对齐 `fuxi` 原厂 `qti_battery_charger.ko`（共 143 个节点，22 个 `ishtar` 专属节点按机型运行时隔离）。

**固定工具链：** [Clang r584948c](https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+/4a7d0a5e443c27d8f68fbd46abfab464e1355a69), [Rust 1.91.1.p3](https://android.googlesource.com/platform/prebuilts/rust-toolchain/linux-x86/+/a04f70c5179f23eff11c58cb480acee4afb1334b), [clang-tools / bindgen](https://android.googlesource.com/platform/prebuilts/clang-tools/+/4155cb466dcd9b53c6f873829c53aa6f905449dd), [kernel-build-tools / pahole](https://android.googlesource.com/kernel/prebuilts/build-tools/+/78af2daf5d9d36fc6e1ddb28ee0d7b6516709eb4), [build-tools](https://android.googlesource.com/platform/prebuilts/build-tools/+/e25d4821f50af3f6e0b87d7751dfd27037445fe5)。`bootstrap` 选取所需 Linux 目录；仅在设置 `WITH_INSTALLER_QEMU=1` 时下载用于可选安装器模拟的 [QEMU 8.2.2 static](https://archive.ubuntu.com/ubuntu/pool/universe/q/qemu/qemu-user-static_8.2.2+ds-0ubuntu1.18_amd64.deb)。编译不使用任意系统 Clang 替代这些输入；build-tools 同时获取 Bison 所需的 `common/bison` 共享数据。


<a id="firmware"></a>

## 3 · 官方固件中的二进制输入

| 固定官方完整 OTA 下载 | 提取的分区 | 用途 |
|:--|:--|:--|
| [nuwa OS3.0.311.0.WMBCNXM](https://bigota.d.miui.com/OS3.0.311.0.WMBCNXM/nuwa-ota_full-OS3.0.311.0.WMBCNXM-user-16.0-0113895944.zip) | `init_boot`, `vendor_boot`, `vendor_dlkm` | 通用 / vendor ramdisk、设备模块与加载清单 |
| [madrid OS4.0.100.4.XEOCNXM](https://bkt-sgp-miui-ota-update-alisgp.oss-ap-southeast-1.aliyuncs.com/OS4.0.100.4.XEOCNXM/madrid-ota_full-OS4.0.100.4.XEOCNXM-user-17.0-24f0d3274e.zip) | `vendor_boot`, `vendor_dlkm`, `system_dlkm` | 选用的小米 6.18 模块及对应分区内容 |


入口按 HTTP Range 下载所需 payload 数据，核对操作与最终分区哈希，再用 mkbootimg / lz4 / cpio / fsck.erofs 提取所需文件。若服务器不支持 Range，可从上表下载完整 ZIP，保持原文件名放进 `BUILD_ROOT` 下的 `downloads/`，再重跑 `bootstrap`。

nuwa 的引导输入与这里的官方 OS3.0.311.0 镜像逐字节相同；**运行目标仍是首页指定的 HyperOS 移植环境**。闭源模块按固件二进制保留；项目另据这些接口实现[温控](../kernel-6.18/k618_mi_thermal.c)、[回收控制](../kernel-6.18/k618_perf_helper.c)、[内存信息](../kernel-6.18/k618_mi_memory.c)、[显示](../kernel-6.18/k618_mi_disp.c)、[功耗调试](../kernel-6.18/k618_mi_power.c)、[UFS](../kernel-6.18/k618_ufs_mi.c)等兼容接口，未覆盖全部私有功能。公开源码保留上游文件头与许可证。

<a id="defaults"></a>

## 4 · 厂商能力与内核默认策略

本移植保留上游 ACK 6.18.32 原生的内存回收与功耗默认行为，并配套集成小米官方 6.18 WALT 与游戏调度模块。

- **WALT 调度器与 `mi_game`：** [k618_ports.py](../kernel-6.18/k618_ports.py) 在 `of_core_init()` 阶段从 `/soc/qcom,cpufreq-hw` 复制 EPSS 寄存器表合成 `/soc/walt/qcom,walt-epss`（`compatible = "qcom,epss"`），无需开启 `CONFIG_OF_DYNAMIC`，保持 `struct device_node` 及全量 KMI CRC 不变；批量加载清单纳入 `madrid` 6.18 的 `rtg.ko`、`sched-walt.ko` 与 `mi_game.ko`，配合 [k618_mi_shim.c](../kernel-6.18/k618_mi_shim.c) 提供匹配 MODVERSIONS CRC 的 `mist.ko` 符号兼容桩、SM8550 `init.kernel.post_boot-kalama.sh` 的 `input_boost`→`touch_boost`/`powerkey_boost` 透明转发及 `libqti-perfd.so` 所需的 `sched_roottg_control` 兼容节点，同时自动关闭 `k618_probe` 的 `walt_compat=1` 空壳并保留 [k618_gki.sh](../kernel-6.18/k618_gki.sh) 中无 WALT 时的 `walt`→`schedutil` 回退；打包阶段由 [k618_patch_plat_common.py](../kernel-6.18/k618_patch_plat_common.py) 将 `plat_common.ko` 中 `plat_game_choose_cpu_fastpath()` 的空指针分支由 `mov w0, wzr`（返回 `0`）修正为 `mov w0, #-1`（返回 `-1`），避免省略 `mi_game.ko` 时 `sched-walt.ko` 在每次 CFS 唤醒中误走 `fastpath=5`（`candidates=0x1`、强行钉死 CPU 0）。
- **内核态 FEAS（`perfmgr.ko`）：** [k618_perfmgr.c](../kernel-6.18/k618_perfmgr.c) 通过 [k618_mi_shim.h](../kernel-6.18/k618_mi_shim.h) 的 `k618_shim_set_frame_cb()` 直接从 `mi_game.ko` 的 `/dev/migt` `ioctl(cmd=1)` 路径接收游戏逐帧通知，并订阅 [k618_mi_thermal.c](../kernel-6.18/k618_mi_thermal.c) 的 `sconfig` 场景变化（`MGAME` / `TGAME`），在无需用户态守护进程的情况下按 SM8550 三簇 OPP 阶梯驱动 `FREQ_QOS_MAX` 频率上限，支持通过 `/sys/module/perfmgr/parameters/` 热调整参数。自动模式每 16 个帧间隔估算一次目标帧率，下调目标需连续 3 组匹配同一档位且平均帧间隔偏差不超过 8%；已确认目标下调至 45、60 或 90 FPS 还需连续满足条件至少 4 秒。`fixed_target_fps` 支持 20–144 FPS（写 `0` 恢复自动模式），变更于下一帧生效。
- **硬件级深睡（`AOSD` / `CXSD` / `DDR`）：** [k618_ports.py](../kernel-6.18/k618_ports.py) 为 `qcom_geni_serial` 增加默认关闭的 `con_enabled` 参数（对齐 SM8550 bootloader 参数），在禁用串口 console 时仍以 sleep pinctrl 绑定 `a9c000.qcom,qup_uart`；移除 `initcall_blacklist=qcom_geni_serial_init` 后，GCC 与 5 个 NOC 互联提供者可正常完成 `sync_state()`，释放开机期 `INT_MAX` 带宽投票与多余 `bi_tcxo` 时钟。[k618_fix618.py](../kernel-6.18/k618_fix618.py) 在 `gdsc-regulator.c` 的 `gdsc_disable()` 中仅对 `disp_cc_mdss_core_gdsc` 放行 `HW_CONTROL_MASK` 下的 `-EBUSY` 拦截以对齐原厂 SM8550 行为，使 `sde_rsc_mode2_entry_v3()` 得以释放 `disp_cc_mdss_core_gdsc` 及其上游 `pm_v6e_s1_level`（`mmcx.lvl`）/ `pm_v6e_s6_mmcx_sup_level`（`cx.lvl`）投票。
- **直接内存压缩（`memcomp`）：** [patches/memcomp-6.18.patch](../patches/memcomp-6.18.patch) 将 `nakixii/memcomp`（RFC v1）移植至 ACK 6.18.32（适配 `zs_obj_read_begin` / `zs_obj_write`、同步 `crypto_acomp`、每 CPU swap cluster 分配及 6.18 MM / shmem 接口），由 [k618_gki.sh](../kernel-6.18/k618_gki.sh) 启用 `CONFIG_MEMCOMP=y`、`CONFIG_ZSMALLOC=y` 并关闭 `CONFIG_ZRAM` / `CONFIG_ZSWAP`（默认压缩器 `zstd`）。传输位图存放于按 `si->type` 索引的外部数组 `swap_memcomp_transport[MAX_SWAPFILES]`，保持 `struct swap_info_struct` 及全部模块 KMI CRC 不变；同时 [k618_ports.py](../kernel-6.18/k618_ports.py) 在 `crypto/zstd.c` 中拆分每 CPU 的 `cctx` / `dctx` 独立工作区（`zstd_page_fast`）以消除单段请求重复初始化，对 `<= PAGE_SIZE` 单页快路径启用 `zstd` Level `-1`（`ZSTD_fast`、关闭字面量 Huffman，大块与多段路径保持默认 Level `3`），并通过 `zstd_repeat_tail` 在解码器 `ZSTD_safecopy` 中以 `ZSTD_memset` 直接填充偏移为 1、长度不少于 8 字节的重复序列。
- **上游热点路径回移：** [patches/gki-6.18.series](../patches/gki-6.18.series) 管理应用至 ACK 6.18.32 的 GKI 补丁序列。除 `memcomp` 外，[patches/zsmalloc-free-6.18.patch](../patches/zsmalloc-free-6.18.patch) 回移 Linux [9909b088b1f0](https://github.com/torvalds/linux/commit/9909b088b1f0)、[59e88952a827](https://github.com/torvalds/linux/commit/59e88952a827)、[7ef28e8b8142](https://github.com/torvalds/linux/commit/7ef28e8b8142) 与 [8934f89c72b6](https://github.com/torvalds/linux/commit/8934f89c72b6)（`zs_free()` 免池读锁、锁外归还并按 `folio_batch` 批量释放多页 `zspage`）；[patches/vfs-open-6.18.patch](../patches/vfs-open-6.18.patch) 回移 [161ce1e692d0](https://github.com/torvalds/linux/commit/161ce1e692d0)（普通打开复用路径查找引用，减少一次 `path_get()` / `path_put()`）；[patches/sched-irqtime-6.18.patch](../patches/sched-irqtime-6.18.patch) 与 [patches/psi-irqtime-6.18.patch](../patches/psi-irqtime-6.18.patch) 分别回移 [505da6689305](https://github.com/torvalds/linux/commit/505da6689305)（将 `sched_clock_irqtime` 改为 `static_key` 以消除与 `nohz` 的伪共享，并保留 vendor ABI 所需的 `cpu_irqtime` 导出）与 [b0bc1c75f304](https://github.com/torvalds/linux/commit/b0bc1c75f304)（无新增中断时间时跳过 `psi_account_irqtime()`）；[patches/epoll-mask-6.18.patch](../patches/epoll-mask-6.18.patch) 与 [patches/epoll-slack-6.18.patch](../patches/epoll-slack-6.18.patch) 分别回移 [8fab552f0185](https://github.com/torvalds/linux/commit/8fab552f0185)（`ep_poll_callback()` 获取 `ep->lock` 前提前过滤无关事件）与 [f797d7b64eb4](https://github.com/torvalds/linux/commit/f797d7b64eb4)（`ep_poll()` 延迟到实际阻塞前再计算定时器 slack）。
- **已有厂商能力：** 选用自 madrid 官方 OTA 的 `mi_reclaim`、`mi_mtmr`、`perf_actuator` / `os_cpu_qi`（`/dev/xr_fbt`）以及 `mibbr` 按应用 TCP 策略，单项身份见[模块清单](../provenance/binary-modules.tsv)。
- **TCP：** 内建 [BBR](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/ipv4/tcp_bbr.c)、[CUBIC](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/ipv4/tcp_cubic.c) 及 [fq](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/sched/sch_fq.c) / [fq_codel](https://android.googlesource.com/kernel/common/+/ff4a6c3bb0f471a9dd186293a47b62c83829b97d/net/sched/sch_fq_codel.c) 队列；全局默认 **CUBIC**，由 `mibbr.ko` 提供厂商应用策略。

依赖就绪后进入 [BUILD：构建与安装](BUILD.zh-CN.md)。
