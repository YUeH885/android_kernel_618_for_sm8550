# Build and install

[简体中文](BUILD.zh-CN.md) · Previous: [Sources and dependencies](PROVENANCE.en.md) · Next: [Validate](VALIDATION.en.md)

## 1 · Generate the kernel and packages

Complete the [host setup and bootstrap in PROVENANCE](PROVENANCE.en.md#acquire) first. Run the commands below in a Linux shell from the project root. Retain the same `BUILD_ROOT` if customized.

```bash
bash scripts/run-limited.sh build
```

The entry compiles GKI, SoC, Techpack and device modules, generates matching ramdisk/boot.img/ZIP packages, and runs static validation. By default it runs with all available logical CPU cores (`JOBS=$(nproc)`) and no forced cgroup caps. Set `JOBS=<n>` to lower concurrency if an OOM occurs, and optionally pass `MEM_MAX`, `MEM_HIGH`, `MEM_SWAP_MAX`, or `CPU_QUOTA` to enforce systemd cgroup v2 limits.

| Output | Purpose |
|:--|:--|
| `dist/release/boot.img` | v4 boot image (`ramdisk_size=0`) carrying the kernel with the module layer built in, for fastboot |
| `dist/release/nuwa-kernel-6.18-AnyKernel3.zip` | Kernel installer for a compatible flashing tool/recovery |
| `dist/release/validation.json`, `SHA256SUMS` | Validation result and artifact hashes |
| `logs/release/build.log` | Build log; investigate the first error if a stage fails |

After `BUILD AND PACKAGE VALIDATION PASSED`, follow [VALIDATION](VALIDATION.en.md) before installation. Building uses the prepared inputs without network access. `TAG=my-build` changes the output directory name; retain the same TAG for subsequent checks.

## 2 · Identify the phone and back up boot

The main targets are **Xiaomi 13 Pro / nuwa** and **Xiaomi 13 / fuxi** with the HyperOS 4 ROMs specified on the home page. The **13 Ultra / ishtar** adaptation has not been run on that phone yet; use only temporary boot on `ishtar` until it is tested. The bootloader must be unlocked. Install Android platform-tools on the host and enable USB debugging. AnyKernel3 enforces a device check for `nuwa`, `fuxi`, and `ishtar`, and you should still check the device, ROM, and active slot before installation:

```bash
adb shell getprop ro.product.device
adb shell getprop ro.build.version.incremental
adb shell getprop ro.boot.slot_suffix
```

Record the slot and save the working ROM's boot image. With root, read the active slot:

```bash
mkdir -p backup
adb exec-out 'su -c "cat /dev/block/by-name/boot$(getprop ro.boot.slot_suffix)"' \
  > backup/current-boot.img
python3 -c 'assert open("backup/current-boot.img", "rb").read(8) == b"ANDROID!"'
sha256sum backup/current-boot.img > backup/current-boot.img.sha256
```

Without root, obtain a matching boot image from the exact ROM currently installed. Confirm fastboot access and disable tuning modules written for other kernel ABIs.

<a id="install-on-the-phone"></a>

## 3 · Trial boot and installation

If the device supports temporary boot, start with:

```bash
adb reboot bootloader
fastboot getvar product
fastboot getvar current-slot
fastboot boot dist/release/boot.img
```

Temporary boot does not flash boot; Android still writes user data (and diagnostic builds with `PROBE=1` write logs to rawdump). Complete the [phone checks](VALIDATION.en.md#device), then choose one installation method:

| Method | Action |
|:--|:--|
| Horizon Kernel Flasher / compatible recovery | Install `dist/release/nuwa-kernel-6.18-AnyKernel3.zip` |
| Bootloader fastboot | Confirm the active slot, run `fastboot flash boot dist/release/boot.img`, then `fastboot reboot` |

Keep the kernel and its embedded module layer matched; the AnyKernel3 ZIP replaces `Image` and strips any leftover boot-partition ramdisk so the v4 boot image stays `ramdisk_size=0` like stock. The vendor_boot/init_boot ramdisk, or the recovery ramdisk (for example TWRP), still runs with this kernel; only the module files and lists come from the embedded module layer.

<a id="usage-notes"></a>

### Usage notes

| Topic | What to know |
|:--|:--|
| Root manager | Official KernelSU v3.3.2 is built into the kernel (without SUSFS). The built-in KernelSU accepts only the official KernelSU manager's signature: managers of KernelSU forks report it as not installed and offer an LKM installation. LKM mode does not apply to this kernel: KernelSU is already built in, and LKM modules are for kernels without it. Use the official manager; if init_boot was patched for LKM before, flash the stock init_boot back (the phone still boots without that, but the old module fails to load at every boot). |
| Boot logo handoff | The default command line sets `msm_drm.k618_cont_splash=1`, handing off the bootloader's lit MI logo directly into the HyperOS boot animation without a black screen gap. For `fastboot boot` (where the bootloader leaves no active splash display), generate a temporary image with `(. profiles/default.env; CONT_SPLASH=0 bash kernel-6.18/k618_timg.sh fastboot)` (the full `build` pipeline and AnyKernel3 ZIP keep `k618_cont_splash=1` for permanent flashing). |
| Xiaomi 13 touch | The 13's stock rules on the fingerprint path are chosen from the touch firmware name (`st_fts_m3`); `dmesg \| grep "fingerprint rules"` shows which rules a phone got. |

## 4 · Rollback and troubleshooting

Return to the bootloader and confirm the slot matches the backup:

```bash
fastboot getvar current-slot
fastboot flash boot backup/current-boot.img
fastboot reboot
```

| Problem | Action |
|:--|:--|
| Download/hash failure | Rerun `bootstrap` in the same workspace; see the [full-OTA fallback](PROVENANCE.en.md#firmware) |
| Nonempty workspace without a project marker | Select a new empty `BUILD_ROOT` |
| cgroup check failure | Enable systemd/cgroup v2 when passing optional `MEM_MAX` / `CPU_QUOTA` limits |
| Compile error / OOM | Check the first error in `logs/<tag>/build.log`; if OOM occurs, lower `JOBS` and optionally set `MEM_MAX` |
| Phone does not boot | Restore the matching backup boot to the same slot |
