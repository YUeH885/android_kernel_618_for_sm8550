# 小米 13 Pro · Linux 6.18

**将 Android 17 / ACK 6.18.32 与小米 13 Pro 的 SM8550 硬件、vendor 接口和配套模块整合成可从上游重建的内核项目。**

[English](README.md)

[下载内核包](https://github.com/JiaqiLi404/android_kernel_618_for_sm8550/releases/tag/v6.18.32-nuwa.5) · 预发布；已在小米 13（`fuxi`）真机验证，`ishtar` 与 `nuwa` `42 02 0b` 面板待实机验证。

目标设备：**小米 13 Pro / nuwa**（主要目标；38 0c 0a 与 42 02 0b 两种面板均已处理）与 **小米 13 / fuxi**（已在 HyperOS 4 `OS4.0.2.0.XMCCNXM` 真机验证：显示、触摸、Wi-Fi、四摄与 OIS、4K60 录像、s2idle 深度睡眠及 `memcomp` `zstd` 内存压缩）。同时包含 **小米 13 Ultra / ishtar** 的驱动适配（第二触摸中断、M1 面板调校与 peak HDR、相机 PHY、OIS 与镜头归位、PM8008 相机电源、ToF 测距）；`ishtar` 与 42 02 0b 面板尚未在对应真机上运行过。配套环境：**NikoHyper / HyperOS 4**（`OS4.0.24.0.XEOCNXM` / `OS4.0.2.0.XMCCNXM`）。其他 ROM / vendor 组合需单独适配。安装前请先看[使用须知](docs/BUILD.zh-CN.md#使用须知)：root 管理器与开机黑屏。

## 我们做了什么

| 工作 | 对使用者的价值 | 来源与实现 |
|:--|:--|:--|
| **6.18 内核移植到 SM8550** | 将较新内核与设备需要的时钟、UFS、USB、互联和电源驱动接起来 | 一加驱动基础 + MiCode 设备定义；[驱动来源](docs/PROVENANCE.zh-CN.md#drivers) |
| **补齐设备与多媒体支持** | 适配显示 / 合成器、相机、视频、DSP、触摸 / 手势及音频接口，含 13 / 13 Ultra 的差异 | 组合 SM8850、SM8550 和小米公开源码，处理 6.18 API / ABI 差异；[来源与适配](docs/PROVENANCE.zh-CN.md#drivers) |
| **匹配内核、模块和引导镜像** | 统一生成模块 payload（407 个模块）、模块层 ramdisk、boot.img 与 AnyKernel3 安装包 | 官方 OTA 中的 57 个小米模块 + 源码重编模块；[固件来源](docs/PROVENANCE.zh-CN.md#firmware) |
| **可重建与可检查** | 固定依赖版本、自动获取输入、检查 ABI 和安装包；默认使用全部逻辑核，支持按需启用 cgroup 资源限制 | [依赖获取](docs/PROVENANCE.zh-CN.md#acquire) → [构建](docs/BUILD.zh-CN.md) → [验证](docs/VALIDATION.zh-CN.md) |

项目的核心是将这些来源组合并适配到同一套设备接口与模块 ABI。性能、功耗及全部硬件功能仍需在目标手机验证，详见[验证范围](docs/VALIDATION.zh-CN.md#scope)。

## 关键改进的原理

**沿用设备自己的启动盘。** 内核只内置本项目的模块层（`/lib/modules`、加载清单和批量加载器），并在 bootloader 交来的 ramdisk 之后解包。设备自己的 vendor_boot / init_boot ramdisk，或 recovery / TWRP 的 ramdisk 照常运行，只有同名模块文件和清单被替换。[来源与实现](docs/PROVENANCE.zh-CN.md#drivers)

**WALT 调度器与内核态 FEAS。** 在内核早期 OF 初始化阶段从 SM8550 原厂 `/soc/qcom,cpufreq-hw` 复制 EPSS 寄存器表合成 `/soc/walt/qcom,walt-epss`（保持 KMI 布局不变），配合 `k618_mi_shim.ko`（提供 `mist` 符号兼容桩、SM8550 `input_boost` 透传别名、`sched_roottg_control` 与 `/dev/migt` 逐帧回调）加载 `madrid` 6.18 的 `rtg.ko`、`sched-walt.ko` 与 `mi_game.ko`，并搭配 `perfmgr.ko` 基于 `mi_game` 帧耗时与 `sconfig` 游戏场景实现无用户态守护进程的内核态 FEAS，同时保留无 WALT 模块时的 `walt`→`schedutil` 回退。[来源与实现](docs/PROVENANCE.zh-CN.md#defaults)

**直接内存压缩（`memcomp`）。** 将 `nakixii/memcomp` 移植至 ACK 6.18.32 并替代 `zram`（`CONFIG_MEMCOMP=y`、`CONFIG_ZSMALLOC=y`、`CONFIG_ZRAM=n`、`CONFIG_ZSWAP=n`，默认 `zstd`），在回收路径直接压缩匿名页与 shmem 页至 `zsmalloc`，同时保持 `struct swap_info_struct` 与全部模块 KMI CRC 不变。[来源与实现](docs/PROVENANCE.zh-CN.md#defaults)

## 按顺序使用

| 步骤 | 文档 | 完成后得到 |
|:--|:--|:--|
| 1 | [PROVENANCE：来源与依赖获取](docs/PROVENANCE.zh-CN.md) | 全部固定源码、工具链、固件分区和所需文件 |
| 2 | [BUILD：构建与安装](docs/BUILD.zh-CN.md) | boot.img 与 AnyKernel3 ZIP |
| 3 | [VALIDATION：验证](docs/VALIDATION.zh-CN.md) | 输入、ABI、打包与可选安装器模拟结果 |

首次使用先完成依赖文档中的宿主准备，然后获取源码并构建：

```bash
git clone https://github.com/JiaqiLi404/android_kernel_618_for_sm8550.git xiaomi13-k618
cd xiaomi13-k618
bash scripts/run-limited.sh bootstrap
bash scripts/run-limited.sh build
bash scripts/run-limited.sh verify
```

## 目录用途

| 类别 | 目录 / 文件 |
|:--|:--|
| **首次上传 GitHub** | 本页、`docs/`、`kernel-6.18/`、`patches/`、`profiles/`、`provenance/`、`scripts/`、`tools/`、`assets/SHA256SUMS` 和根目录 Git 配置文件 |
| **下载的依赖** | Linux `BUILD_ROOT` 内的源码、工具链和固件；`assets/*.tar.zst` / `*.deb` 是可选缓存，不上传 Git |
| **中间产物与日志** | `BUILD_ROOT` 内的编译 / 暂存目录，以及 `logs/`；已排除 Git |
| **最终输出** | `dist/release/`：boot、AnyKernel3 安装包、验证报告及校验和；按需发布到 Release |

## 许可证

除文件另有声明外，本项目编写的代码、构建脚本、补丁和文档采用 **GNU GPL 第 2 版（仅限此版本，`GPL-2.0-only`）**，全文见 [LICENSE](LICENSE)。可依其条款使用、修改和再分发；分发受该许可覆盖的二进制时，须按条款提供对应源码。

第三方代码保留原有版权声明、许可证和例外条款。固件与厂商二进制模块遵循各自原有条款，本许可证不额外授予其再分发权。具体来源见[来源与依赖获取](docs/PROVENANCE.zh-CN.md)。
