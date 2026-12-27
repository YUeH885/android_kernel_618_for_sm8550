# 验证

[English](VALIDATION.en.md) · 上一步：[构建与安装](BUILD.zh-CN.md) · [首页](../README.zh-CN.md)

## 1 · 复核自己的构建

保留完整构建工作区；从项目根目录运行，使用构建时相同的 `BUILD_ROOT` / `TAG`：

```bash
bash scripts/run-limited.sh verify
(cd dist/release && sha256sum -c SHA256SUMS)
```

预期看到 **`BUILD AND PACKAGE VALIDATION PASSED`**，哈希检查全部为 `OK`。自定义 TAG 时，把 `dist/release` 换成相应输出目录。

可选安装器模拟需要 root、loop / mount 和 binfmt_misc 支持（并在 `bootstrap` 时设置 `WITH_INSTALLER_QEMU=1`），使用临时镜像：

```bash
. scripts/project-env.sh
sudo env BUILD_ROOT="$BUILD_ROOT" TAG="${TAG:-release}" \
  bash scripts/run-limited.sh test-installer
```

预期看到 **`INSTALLER EMULATION PASSED`**。该入口使用固定 QEMU、独立 PID / mount 命名空间，结束后清理临时处理器和 loop 绑定。结果位于 `logs/<tag>/validation.log`、`installer-test.log` 及 `dist/<tag>/{validation,installer-validation}.json`。

可选内核运行检查使用 QEMU virt（四核、2 GiB 客体内存）与构建出的基础 GKI；不模拟手机硬件：

```bash
sudo apt-get install -y qemu-system-arm
bash scripts/run-limited.sh test-runtime
bash scripts/run-limited.sh verify
```

预期看到 **`RUNTIME VALIDATION PASSED`**。结果见 `logs/<tag>/runtime-test.log` 与 `dist/<tag>/runtime-validation.json`；再运行 `verify` 会把已有报告一并纳入 `SHA256SUMS`。

## 2 · 本项目已验证的范围

下表记录最近一次完整运行（bootstrap、构建、`verify`、QEMU 运行测试）的结果。标 † 的一行当前源码没有重跑：这台宿主机的 32 位 ARM 用户态模拟器在安装脚本第一条命令前就卡住。

| 检查 | 结果 |
|:--|:--|
| 独立上游输入重建 | **通过**：13 个仓库、2 个 vendor 引用、6 个分区、57 个模块哈希（[记录](../provenance/input-validation.json)） |
| 源码编译 | **通过**：GKI、249 / 249 SoC 模块、30 / 30 Techpack 组，以及 RPC / EVA、触摸 / THP、CS35L41、ToF 模块 |
| 最终模块与 ABI | **407 个模块（已剥离失效 `.BTF`）、21,333 项内核版本化导入；全部 23,470 项版本化导入与提供该符号的模块或内核逐项核对**；无 CRC 不匹配或 depmod 未解析错误（`zsmalloc` 内建、`zram` 关闭；纳入 `rtg`、`k618_mi_shim`、`sched-walt`、`mi_game`、`perfmgr`） |
| GKI 源码补丁 | 按 [patches/gki-6.18.series](../patches/gki-6.18.series) 对 `memcomp`、`zsmalloc-free`、`vfs-open`、`sched-irqtime`、`psi-irqtime`、`epoll-mask` 和 `epoll-slack` 逐项执行 `git apply --reverse --check`，核对构建目录中的源码已包含全部补丁 |
| 内嵌 initramfs 内核 | vmlinux 导出 CRC 与基础 GKI 一致（含 `memcomp`、`zstd_page_fast`、`zstd_repeat_tail`、`walt_epss_dt`、`qcom_geni_con_enabled`、`parallel_dag_loader` 及 SoC `gdsc_hw_ctrl_disable`）；内置层与 `overlay.cpio` 一致（419 项，只有模块层），`boot.img` `ramdisk_size=0`，`INITRAMFS_FORCE` 关闭 |
| boot / AnyKernel3 一致性 | 内核（`Image`，`ramdisk_size=0`）、9 项启动参数及顺序一致；ZIP 不含冗余 `ramdisk-new.cpio.lz4`，必需清单检查通过 |
| 安装器模拟 † | 上一版源码：Horizon / A 槽、recovery / B 槽均通过，另一槽不变。本次未重跑（见上）；`anykernel-618.sh` 现已同步清理残留 boot ramdisk（保持 `ramdisk_size=0`）并启用 `nuwa` / `fuxi` / `ishtar` 机型白名单校验（`test-installer.sh` 已覆盖三机型与非法机型拦截用例），打包时会逐项核对启动参数列表与镜像一致 |
| QEMU 内核运行 | 脚本已更新为 `memcomp` 冒烟测试（BBR / CUBIC 默认值、无 `zram`、`cgroup2 memory.reclaim` 压缩与 refault SHA-256 校验）；当前宿主机未安装 `qemu-system-aarch64` 未执行，已在 `fuxi` 真机完成验证 |
| TCP 配置 | BBR / CUBIC、fq / fq_codel 内建；默认 CUBIC；官方 mibbr 已在模块加载清单 |
| 资源限制 | 默认使用全部逻辑核（`JOBS=$(nproc)`）；可按需通过 `MEM_MAX` / `MEM_HIGH` / `MEM_SWAP_MAX` / `CPU_QUOTA` 启用 cgroup 限制 |

`verify` 会把启动盘里每个模块的每项版本化导入，与提供该符号的模块或内核逐项核对（[k618_stage_crc.py](../kernel-6.18/k618_stage_crc.py)；生成镜像时也会运行，有一项不匹配就不出镜像），并确认 `mi_power`、`k618_mi_shim`、`perfmgr`、`rtg`、`sched-walt` 与 `mi_game` 均在批量加载清单中。

验证环境：Ubuntu 26.04.1 x86_64 / WSL2，固定 Clang r584948c 与 Rust 1.91.1.p3。内核为 `6.18.32-4k-gff4a6c3bb0f4-dirty`；`-dirty` 表示已应用移植改动。vendor 源码仍有兼容性警告；第一阶段未匹配条目见 `dist/<tag>/first-stage-missing.txt`。

<a id="device"></a>

## 3 · 真机检查

按 [BUILD](BUILD.zh-CN.md#安装到手机)引导后检查：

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

默认预期为 **6.18.32**；开机完成后各策略运行 `walt` 且 `/proc/sys/walt` 节点就绪（未加载 `sched-walt` 时经兼容映射回退 `schedutil`），`sched_energy_aware` 为 `1`，`temp_aware` 为 `10`（仅在 `PROBE=1` 诊断构建中存在 `/sys/module/k618_probe/parameters/in_recovery`，Android 下为 `N`，进入 TWRP 等 recovery 时为 `Y`）；内核日志写明触摸规则（13 上为 `m3`，其他机型为 `m2`），KIOXIA UFS 上还有 ufscld 的记录。还需检查触摸 / 手势、显示、指纹退出 AOD、通话 / 移动数据、Wi-Fi、音频、各摄像头、指纹 / 人脸，以及拔线熄屏后的系统挂起。42 02 0b 面板还需检查低亮度和息屏时的指纹解锁。每台手机都要检查熄屏指纹解锁第一次就能识别，13 还要检查亮屏和熄屏的指纹解锁；手边有无线充电座时，检查无线充电和反向充电。

<a id="scope"></a>

源码编译、静态检查与 ABI 验证均已通过。在 **小米 13 / fuxi**（HyperOS 4 `OS4.0.2.0.XMCCNXM`）真机上已完成开机（`boot.img` 由 88.66 MiB 缩至 60.60 MiB 且 `ramdisk_size=0`；`msm_drm.k618_cont_splash=1` 实现 MI 徽标至 HyperOS 动画无黑屏衔接；并行 DAG `k618_load` 加载 304/305 个批量模块由 3,454 ms 降至 476 ms，`restorecon /data` 为 1.13 s，`BootAnimationShownTiming` 为 15.73 s，`wm_boot_animation_done` 降至 25.30 s，快于原厂 5.15 的 26.02 s；`msm_kgsl`、`kiwi_v2`、`bcl_pmic5`、`memcomp` 及 `sched_walt` 无警告，`/sys/class/qcom-battery` 143 个节点与原厂 `fuxi` 一致（22 个 `ishtar` 专属节点按机型运行时隔离））、三簇 WALT 调度（`17d91000.qcom,walt-epss` 硬件周期计数器经 `sched_get_task_cpu_cycles` 验证精准，`ftrace` 验证 `plat_game_choose_cpu_fastpath` 导致的 `fastpath=5` 命中已降为 0 且多簇唤醒选核正常，`vip_sched`/`os_cpu_qi`/`rtg`/`MiuiBpfTimeInState` 活跃，`input_boost` 转发与 `sched_roottg_control` 生效且 Perf HAL WALT 报错为 0）、显示、触摸、Wi-Fi、四摄及双 ROHM BU24721 OIS、1080p60 / 4K60 录像与 HEVC 播放（0 次 SMMU 缺页）、`s2idle` 硬件深度睡眠（全树 `state_synced=1`，`disp_cc_mdss_core_gdsc`/`mmcx.lvl`/`cx.lvl` 正常释放，`AOSD`/`CXSD`/`DDR` LPM 计数与 `200–4224 MHz` DDR 变频正常）以及 `memcomp` 实测（`zstd` + `zstd_page_fast`：`crypto/zstd` 自检通过，`memcomp_selftest` 3/3 通过，`shmem` 512/512 页 0 字节不匹配；4096 个真实 4 KiB 匿名页在 A715 @ 2.592 GHz 下由 21.5 us / 7.5 us 降至 12.0 us 压缩 [324.6 MiB/s，1.79x] 与 4.7 us 解压 [830.8 MiB/s，1.60x]，压缩比 3.30x）。**小米 13 Ultra / ishtar** 与 **42 02 0b** 面板尚未在对应真机上运行。模拟使用的 128 MiB 测试镜像不代表手机实际分区容量。
