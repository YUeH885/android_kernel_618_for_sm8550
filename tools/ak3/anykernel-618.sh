### AnyKernel3 Ramdisk Mod Script
## osm0sis @ xda-developers

### AnyKernel setup
# global properties
properties() { '
kernel.string=Xiaomi 13 / 13 Pro / 13 Ultra - Linux 6.18
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
device.name1=nuwa
device.name2=fuxi
device.name3=ishtar
'; } # end properties


### AnyKernel install
## boot shell variables
# A/B GKI boot partition and the variable names required by the pinned AnyKernel3 core.
BLOCK=boot;
IS_SLOT_DEVICE=1;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto;
# The boot partition keeps ramdisk_size=0 (module layer is embedded in Image via
# CONFIG_INITRAMFS_SOURCE), so skip Magisk ramdisk detection on the empty boot ramdisk.
NO_MAGISK_CHECK=1;

# import functions/variables and setup patching - see for reference (DO NOT REMOVE)
. tools/ak3-core.sh;

# boot install
# The zip carries only the kernel (Image), which embeds the module layer (/lib/modules, module
# lists, and /k618_umh) via CONFIG_INITRAMFS_SOURCE and unpacks it after the bootloader's own
# ramdisks (vendor_boot and init_boot, or TWRP in recovery). Remove any leftover boot-partition
# ramdisk from an older 6.18 flash so the flashed v4 boot.img stays ramdisk_size=0 like stock.
split_boot;
rm -f $SPLITIMG/ramdisk.cpio*;


k618_cmdline="
log_buf_len=2M
sysctl.kernel.printk=1
panic=5
msm_drm.k618_cont_splash=1
sysctl.kernel.sched_util_clamp_min_rt_default=0
android_arch_task_struct_size=1024
sched_proxy_exec=0
erofs.reserved_pages=64
restrict_cma_redirect=false
";
k618_cmdline=$(echo $k618_cmdline);
if [ -f $SPLITIMG/cmdline.txt ]; then
  echo "$k618_cmdline" > $SPLITIMG/cmdline.txt;
  [ "$(cat $SPLITIMG/cmdline.txt)" = "$k618_cmdline" ] || abort "Setting the command line failed. Aborting...";
else
  sed -i "s|^cmdline=.*|cmdline=$k618_cmdline|" $SPLITIMG/header;
  grep -q -F -x "cmdline=$k618_cmdline" $SPLITIMG/header || abort "Setting the command line failed. Aborting...";
fi;

flash_boot;
## end boot install
