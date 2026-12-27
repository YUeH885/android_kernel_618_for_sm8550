# 构建与安装

[English](BUILD.en.md) · 上一步：[来源与依赖](PROVENANCE.zh-CN.md) · 下一步：[验证](VALIDATION.zh-CN.md)

## 1 · 生成内核与安装包

先完成 [PROVENANCE 的宿主准备和 bootstrap](PROVENANCE.zh-CN.md#acquire)。以下命令均在项目根目录的 Linux shell 中运行；若自定义过 `BUILD_ROOT`，保持同一变量。

```bash
bash scripts/run-limited.sh build
```

入口依次编译 GKI、SoC、Techpack 和设备专用模块，生成匹配 ramdisk / boot.img / ZIP，并自动执行静态校验。默认使用全部可用逻辑核（`JOBS=$(nproc)`），不强制施加 cgroup 上限；若发生 OOM 可通过 `JOBS=<n>` 降低并发，也可按需传入 `MEM_MAX`、`MEM_HIGH`、`MEM_SWAP_MAX` 或 `CPU_QUOTA` 启用 systemd cgroup v2 限制。

| 输出 | 用途 |
|:--|:--|
| `dist/release/boot.img` | v4 boot 镜像（`ramdisk_size=0`），内置模块层的内核，可用于 fastboot |
| `dist/release/nuwa-kernel-6.18-AnyKernel3.zip` | 兼容刷写工具 / recovery 的内核安装包 |
| `dist/release/validation.json`、`SHA256SUMS` | 校验结果与产物哈希 |
| `logs/release/build.log` | 构建日志；失败时从首个错误排查 |

看到 `BUILD AND PACKAGE VALIDATION PASSED` 后，按 [VALIDATION](VALIDATION.zh-CN.md)复核，再进行安装。构建使用已经准备好的输入，不再联网。`TAG=my-build` 可更换输出目录名；后续验证也使用相同 TAG。

## 2 · 核对手机并备份

主要目标为 **小米 13 Pro / nuwa** 与 **小米 13 / fuxi** 及首页指定的 HyperOS 4 配套 ROM。**13 Ultra / ishtar** 的适配尚未在该机型真机运行，测试前在其上只使用临时引导。手机需解锁 bootloader；宿主安装 Android platform-tools，手机开启 USB 调试。AnyKernel3 已启用 `nuwa` / `fuxi` / `ishtar` 机型校验，安装前仍应自行核对机型、ROM 与当前槽位：

```bash
adb shell getprop ro.product.device
adb shell getprop ro.build.version.incremental
adb shell getprop ro.boot.slot_suffix
```

记录槽位，保存当前可用 ROM 的 boot 镜像。已有 root 时可读取活动槽：

```bash
mkdir -p backup
adb exec-out 'su -c "cat /dev/block/by-name/boot$(getprop ro.boot.slot_suffix)"' \
  > backup/current-boot.img
python3 -c 'assert open("backup/current-boot.img", "rb").read(8) == b"ANDROID!"'
sha256sum backup/current-boot.img > backup/current-boot.img.sha256
```

没有 root 时，从当前安装的同一份 ROM 包取得匹配 boot。确认能进入 fastboot，并先停用面向其他内核 ABI 的调优模块。

<a id="安装到手机"></a>

## 3 · 临时引导与安装

设备支持临时引导时，先运行：

```bash
adb reboot bootloader
fastboot getvar product
fastboot getvar current-slot
fastboot boot dist/release/boot.img
```

临时引导不刷写 boot；系统仍会写入用户数据（`PROBE=1` 诊断构建还会写 rawdump 日志）。按 [真机检查清单](VALIDATION.zh-CN.md#device)验证后，选择一种永久安装方法：

| 方法 | 操作 |
|:--|:--|
| Horizon Kernel Flasher / 兼容 recovery | 安装 `dist/release/nuwa-kernel-6.18-AnyKernel3.zip` |
| Bootloader fastboot | 确认当前槽位后，执行 `fastboot flash boot dist/release/boot.img`，再 `fastboot reboot` |

内核与内嵌模块层必须配套；AnyKernel3 ZIP 仅替换 `Image` 并清理残留的 boot 分区 ramdisk，使 v4 boot 镜像与原厂一致保持 `ramdisk_size=0`。vendor_boot / init_boot 的 ramdisk，或 recovery（例如 TWRP）的 ramdisk 仍会随这个内核运行；只有模块文件和清单来自内嵌模块层。

<a id="使用须知"></a>

### 使用须知

| 项目 | 说明 |
|:--|:--|
| root 管理器 | 内核内置官方 KernelSU v3.3.2（不含 SUSFS）。内置的 KernelSU 只认官方 KernelSU 管理器的签名：KernelSU 分支版本的管理器会显示“未安装”，并提示用 LKM 方式安装。LKM 方式不适用于本内核：KernelSU 已编进内核，LKM 模块是给不带 KernelSU 的内核用的。请使用官方管理器；以前用 LKM 修补过 init_boot 的，最好刷回原厂 init_boot（不刷也能开机，只是每次开机加载旧模块都会失败）。 |
| 开机徽标衔接 | 默认启动参数携带 `msm_drm.k618_cont_splash=1`，内核直接接管 bootloader 点亮的 MI 徽标并平滑过渡到 HyperOS 开机动画，无中间黑屏。若需 `fastboot boot` 临时引导（该路径下 bootloader 不保留连续显示状态），可用 `(. profiles/default.env; CONT_SPLASH=0 bash kernel-6.18/k618_timg.sh fastboot)` 生成临时镜像（完整 `build` 流程与 AnyKernel3 ZIP 固定保持 `k618_cont_splash=1` 用于永久刷写）。 |
| 小米 13 的触摸 | 按触摸固件名（`st_fts_m3`）自动采用 13 原厂在指纹路径上的规则；`dmesg \| grep "fingerprint rules"` 可看到当前手机用的规则。 |

## 4 · 回退与排错

回到 bootloader，确认恢复到备份对应的同一槽位：

```bash
fastboot getvar current-slot
fastboot flash boot backup/current-boot.img
fastboot reboot
```

| 问题 | 处理 |
|:--|:--|
| 下载 / 哈希校验失败 | 保持同一工作区重跑 `bootstrap`；完整 OTA 备用方式见[依赖获取](PROVENANCE.zh-CN.md#firmware) |
| 工作区非空且无项目标记 | 选择新的空 `BUILD_ROOT` |
| cgroup 检查失败 | 仅在主动传入 `MEM_MAX` / `CPU_QUOTA` 等限制变量时需要 systemd / cgroup v2 |
| 编译错误 / 发生 OOM | 看 `logs/<tag>/build.log` 首个错误；发生 OOM 时降低 `JOBS` 并发度，或按需设置 `MEM_MAX` |
| 手机无法启动 | 恢复同槽位的匹配备份 boot |
