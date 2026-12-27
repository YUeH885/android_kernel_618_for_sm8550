#!/bin/bash
# k618_gki.sh [jobs, 8]: the GKI kernel of android17-6.18-2026-09 (6.18.32; gki_defconfig, as Google builds it,
# no LTO, like the 18 Pro Max's) with the workspace's own toolchain -- clang, Rust, bindgen,
# pahole, whatever version the manifest brought (env.sh finds them) -- by plain make into $K618/out-gki. Meant to run inside a
# memory-capped cgroup (systemd-run -p MemoryMax=...).
set -e
. "$(dirname "$(readlink -f "$0")")/env.sh"
J=${1:-8}
[ -n "$CLANG" ] || { echo "no clang in $W/prebuilts: run k618_setup.sh first"; exit 1; }
export PATH=$CLANG:${R:+$R/bin:}$W/prebuilts/clang-tools/linux-x86/bin:$TOOLS:$W/prebuilts/build-tools/linux-x86/bin:/usr/bin:/bin
# what Google's build environment sets (build/kernel/_setup_env.sh): CRCs in gendwarfksyms' stable
# mode -- so this kernel's KMI is the 18 Pro Max's and its prebuilt android17 vendor modules can be
# loaded here (k618_kmi_check.py checks it) -- and a fixed build user and host.
export KBUILD_GENDWARFKSYMS_STABLE=1 KBUILD_BUILD_HOST=build-host KBUILD_BUILD_USER=build-user KBUILD_BUILD_VERSION=1
M="make -C $W/common O=$O ARCH=arm64 LLVM=1 LLVM_IAS=1 PAHOLE=$TOOLS/pahole"
[ -n "$R" ] && M="$M RUSTC=$R/bin/rustc HOSTRUSTC=$R/bin/rustc BINDGEN=$W/prebuilts/clang-tools/linux-x86/bin/bindgen RUST_LIB_SRC=$R/lib/rustlib/src/rust/library"
mkdir -p $O
start=$(date +%s)
# What the vendor modules need of the kernel and gki_defconfig does not give them. The display
# driver links against the DisplayPort, HDCP and HDMI helpers and against the bridge connector;
# 6.18's hidden-DRM list (init/Kconfig.gki) has none of the five, where 6.12's had them all (that
# is why the same display source built there), and all five are hidden symbols, so they can only be
# turned on by a select. The 18 Pro Max's own 6.18 build ships drm_display_helper as a module, so
# these are the same files Qualcomm builds, only inside the kernel here.
# Idempotent, and re-applied after a k618_setup.sh sync.
KG=$W/common/init/Kconfig.gki
if ! grep -q 'select DRM_DISPLAY_HELPER' $KG; then
	sed -i 's/^\tselect DRM_CLIENT if (DRM)$/\tselect DRM_CLIENT if (DRM)\n\tselect DRM_DISPLAY_HELPER if (DRM)\n\tselect DRM_DISPLAY_DP_HELPER if (DRM)\n\tselect DRM_DISPLAY_HDCP_HELPER if (DRM)\n\tselect DRM_DISPLAY_HDMI_HELPER if (DRM)/' $KG
	grep -q 'select DRM_DISPLAY_HELPER' $KG \
		&& echo "k618_gki: the four display helpers added to GKI_HIDDEN_DRM_CONFIGS" \
		|| { echo "k618_gki: could not add the display helpers to $KG"; exit 1; }
fi


TO=$W/common/drivers/thermal/thermal_of.c
if ! grep -q 'k618: a zone without a sensor' $TO; then
	perl -0pi -e 's|\t\tif \(count <= 0\) \{\n\t\t\tpr_err\("%pOFn: missing thermal sensor\\n", child\);\n\t\t\treturn ERR_PTR\(-EINVAL\);\n\t\t\}|\t\tif (count <= 0) {\n\t\t\t/* k618: a zone without a sensor (the phone\x27s socd) is skipped, as 5.15 did */\n\t\t\tpr_debug("%pOFn: missing thermal sensor\\n", child);\n\t\t\tcontinue;\n\t\t}|' $TO
	grep -q 'k618: a zone without a sensor' $TO \
		&& echo "k618_gki: thermal zones without a sensor are skipped" \
		|| { echo "k618_gki: could not edit $TO"; exit 1; }
fi


SE=$W/common/security/selinux/include/security.h
if ! grep -q 'k618: the old netlink checks' $SE; then
	perl -0pi -e 's|static inline bool selinux_policycap_netlink_xperm\(void\)\n\{\n\treturn READ_ONCE\(\n\t\tselinux_state.policycap\[POLICYDB_CAP_NETLINK_XPERM\]\);\n\}|static inline bool selinux_policycap_netlink_xperm(void)\n{\n\t/* k618: the old netlink checks, as 5.15 (see kernel-6.18/k618_gki.sh) */\n\treturn false;\n}|' $SE
	grep -q 'k618: the old netlink checks' $SE \
		&& echo "k618_gki: netlink extended permissions off" \
		|| { echo "k618_gki: could not edit $SE"; exit 1; }
fi


# Vendor post-boot scripts write "walt" into every policy's scaling_governor after booting with
# cpufreq.default_governor=performance. Map "walt" to stock schedutil when no "walt" governor is
# registered so CPUs scale normally under native EAS without custom governor code.
CF=$W/common/drivers/cpufreq/cpufreq.c
if ! grep -q 'k618: "walt" maps to schedutil' $CF; then
	perl -0pi -e 's|(static struct cpufreq_governor \*get_governor\(const char \*str_governor\)\n\{\n\tstruct cpufreq_governor \*t;\n\n\tmutex_lock\(&cpufreq_governor_mutex\);\n\tt = find_governor\(str_governor\);\n)(\tif \(!t\)\n\t\tgoto unlock;\n)|$1\t/* k618: "walt" maps to schedutil while no walt governor is registered */\n\tif (!t && !strncasecmp(str_governor, "walt", CPUFREQ_NAME_LEN))\n\t\tt = find_governor("schedutil");\n$2|' $CF
	grep -q 'k618: "walt" maps to schedutil' $CF \
		&& echo 'k618_gki: "walt" cpufreq governor mapped to schedutil' \
		|| { echo "k618_gki: could not edit $CF"; exit 1; }
fi


IO=$W/common/drivers/iommu/iommu.c
if ! grep -q 'k618: the handler of a domain (v3)' $IO; then
	perl -0pi -e 's#\tif \(WARN_ON\(!domain \|\| domain->cookie_type != IOMMU_COOKIE_NONE\)\)\n\t\treturn;\n\n\tdomain->cookie_type = IOMMU_COOKIE_FAULT_HANDLER;#\tif (WARN_ON(!domain))\n\t\treturn;\n\n\t/*\n\t * k618: the handler of a domain (v3): a domain that already carries a non-fault-handler\n\t * cookie (the DMA API\x27s) stores its handler/token in android_vendor_data1 with barrier\n\t * ordering (publish token before handler; clear handler before token).\n\t */\n\tif (domain->cookie_type != IOMMU_COOKIE_NONE &&\n\t    domain->cookie_type != IOMMU_COOKIE_FAULT_HANDLER) {\n\t\tif (handler) {\n\t\t\tWRITE_ONCE(domain->android_vendor_data1[1], (u64)(uintptr_t)token);\n\t\t\tsmp_wmb();\n\t\t\tWRITE_ONCE(domain->android_vendor_data1[0], (u64)(uintptr_t)handler);\n\t\t} else {\n\t\t\tWRITE_ONCE(domain->android_vendor_data1[0], 0);\n\t\t\tsmp_wmb();\n\t\t\tWRITE_ONCE(domain->android_vendor_data1[1], 0);\n\t\t}\n\t\treturn;\n\t}\n\n\tdomain->cookie_type = IOMMU_COOKIE_FAULT_HANDLER;#' $IO
	perl -0pi -e 's#(static void iommu_domain_init\(struct iommu_domain \*domain, unsigned int type,\n\t\t\t      const struct iommu_ops \*ops\)\n\{\n)#$1\tandroid_init_vendor_data(domain, 1);\t/* k618: no stale fault handler in a new domain */\n#' $IO
	perl -0pi -e 's#\tif \(domain->cookie_type == IOMMU_COOKIE_FAULT_HANDLER &&\n\t    domain->handler\)\n\t\tret = domain->handler\(domain, dev, iova, flags,\n\t\t\t\t\t\tdomain->handler_token\);\n#\tif (domain->cookie_type == IOMMU_COOKIE_FAULT_HANDLER &&\n\t    domain->handler) {\n\t\tret = domain->handler(domain, dev, iova, flags,\n\t\t\t\t\t\tdomain->handler_token);\n\t} else {\n\t\tu64 k618_h = READ_ONCE(domain->android_vendor_data1[0]);\t/* k618, see iommu_set_fault_handler() */\n\t\tif (k618_h) {\n\t\t\tsmp_rmb();\n\t\t\tret = ((iommu_fault_handler_t)(uintptr_t)k618_h)(\n\t\t\t\tdomain, dev, iova, flags,\n\t\t\t\t(void *)(uintptr_t)READ_ONCE(domain->android_vendor_data1[1]));\n\t\t}\n\t}\n#' $IO
	grep -q 'k618: the handler of a domain (v3)' $IO && grep -q 'k618, see iommu_set_fault_handler' $IO \
		&& grep -q 'k618: no stale fault handler' $IO \
		&& echo "k618_gki: a vendor SMMU fault handler is kept in the domain's vendor data" \
		|| { echo "k618_gki: could not edit $IO"; exit 1; }
fi


KSU_REF=${KSU_REF:-fdd2012b811825045f757d6dc502707558f140f7}
KSU=$K618/KernelSU
if [ ! -d $KSU/.git ]; then
	src=$NB/ksu-look/KernelSU
	[ -d $src/.git ] || src=https://github.com/tiann/KernelSU
	git clone -q --no-checkout $src $KSU
fi
if [ "$(git -C $KSU rev-parse HEAD 2>/dev/null)" != "$KSU_REF" ] || [ ! -f $KSU/kernel/Kbuild ]; then
	git -C $KSU cat-file -e "$KSU_REF^{commit}" 2>/dev/null \
		|| git -C $KSU fetch -q https://github.com/tiann/KernelSU $KSU_REF
	git -C $KSU checkout -q -f $KSU_REF
	echo "k618_gki: official KernelSU $(git -C $KSU rev-parse --short HEAD)"
fi
# /dev/iorap_dev: this phone's odm ueventd.rc lacks the rule that madrid's odm has, so ueventd leaves
# it root 0600 and iorapd (user system) crashes in a loop on EACCES (triggering flags_health_check).
# The node's SELinux type (lb_device) is already set by the ROM; restrict mode to 0660 system:system
# in KernelSU's post-fs-data init.rc snippet before iorapd starts.
KI=$KSU/kernel/runtime/ksud_integration.c
if ! grep -q '"    chmod 0660 /dev/iorap_dev\\n"' $KI; then
	if grep -q 'k618: iorap_dev' $KI; then
		perl -0pi -e 's#"    chmod 0666 /dev/iorap_dev\\n"#"    chmod 0660 /dev/iorap_dev\\n"#' $KI
	else
		perl -0pi -e 's#(    "on post-fs-data\\n"\n    "    start logd\\n"\n)#$1    // k618: iorap_dev owner/mode for iorapd (system) without world-rw (kernel-6.18/k618_gki.sh)\n    "    chown system system /dev/iorap_dev\\n"\n    "    chmod 0660 /dev/iorap_dev\\n"\n#' $KI
	fi
	grep -q 'k618: iorap_dev' $KI && grep -q '"    chmod 0660 /dev/iorap_dev\\n"' $KI \
		&& echo "k618_gki: /dev/iorap_dev's owner and mode (0660) in KernelSU's init.rc lines" \
		|| { echo "k618_gki: could not edit $KI (iorap_dev)"; exit 1; }
fi
ln -sfn $KSU/kernel $W/common/drivers/kernelsu
grep -q 'kernelsu/' $W/common/drivers/Makefile || printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >> $W/common/drivers/Makefile
grep -q 'drivers/kernelsu/Kconfig' $W/common/drivers/Kconfig \
	|| perl -0pi -e 's|endmenu\s*\z|source "drivers/kernelsu/Kconfig"\n\nendmenu\n|' $W/common/drivers/Kconfig
grep -q 'drivers/kernelsu/Kconfig' $W/common/drivers/Kconfig || { echo "k618_gki: KernelSU not in drivers/Kconfig"; exit 1; }


python3 -I $K618_DIR/k618_ports.py $W/common || exit 1
patches="$K618_DIR/../patches"
series="$patches/gki-6.18.series"
[ -s "$series" ] || { echo "k618_gki: missing or empty $series"; exit 1; }
while IFS= read -r name || [ -n "$name" ]; do
	case "$name" in ''|'#'*) continue ;; esac
	patch="$patches/$name-6.18.patch"
	[ -f "$patch" ] || { echo "k618_gki: missing $patch"; exit 1; }
	if git -C "$W/common" apply --reverse --check "$patch" 2>/dev/null; then
		continue
	fi
	git -C "$W/common" apply --check "$patch" \
		&& git -C "$W/common" apply "$patch" \
		&& echo "k618_gki: applied ${patch##*/}" \
		|| { echo "k618_gki: could not apply $patch"; exit 1; }
done < "$series"
$M gki_defconfig > $O/../gki-config.log 2>&1
# The modules the phone's second stage loads that are the kernel's own, not a vendor's: MTD (whose
# block2mtd + mtdoops pair is the ROM's own kernel-oops area on the `oops` partition, with
# block2mtd.block2mtd=/dev/block/sda16,2097152 on its command line), the PMIC glink transport and
# its USB-C controller, the USB EHSET test fixture, the IR transmitter, an IIO buffer callback and
# STM's basic protocol. gki_defconfig has none of them; they are plain modules, so this only adds.
GKI_MODS="MTD MTD_BLKDEVS MTD_BLOCK MTD_OOPS MTD_BLOCK2MTD MTD_OF_PARTS QCOM_PMIC_GLINK
	  UCSI_PMIC_GLINK USB_EHSET_TEST_FIXTURE IR_SPI IIO_BUFFER_CB STM_PROTO_BASIC"
$W/common/scripts/config --file $O/.config $(for c in $GKI_MODS; do echo -n " -m $c"; done)
$W/common/scripts/config --file $O/.config -e KSU
# Direct in-memory page compression (memcomp) replaces zram; zsmalloc is built-in (selected by MEMCOMP).
$W/common/scripts/config --file $O/.config -d ZRAM -d ZSWAP -e MEMCOMP


$W/common/scripts/config --file $O/.config --set-val LOG_BUF_SHIFT 17
# gki_defconfig sets CONFIG_STATIC_USERMODEHELPER=y with an empty path, making call_usermodehelper()
# a silent no-op. Keep STATIC_USERMODEHELPER enabled and pin its path to /k618_umh so k618_load can
# load second-stage modules in first-stage initramfs without permitting arbitrary usermode helpers.
$W/common/scripts/config --file $O/.config -e STATIC_USERMODEHELPER --set-str STATIC_USERMODEHELPER_PATH "/k618_umh"
$M olddefconfig >> $O/../gki-config.log 2>&1
grep -q '^CONFIG_STATIC_USERMODEHELPER=y' $O/.config \
	&& grep -q '^CONFIG_STATIC_USERMODEHELPER_PATH="/k618_umh"$' $O/.config \
	|| { echo "k618_gki: STATIC_USERMODEHELPER_PATH did not take"; exit 1; }
for c in $GKI_MODS; do
	if ! grep -q "^CONFIG_$c=m" $O/.config; then
		if [ "$c" = "STM_PROTO_BASIC" ]; then
			echo "k618_gki: optional CONFIG_$c did not take"
		else
			echo "k618_gki: required CONFIG_$c did not take"
			exit 1
		fi
	fi
done
grep -q '^CONFIG_KSU=y' $O/.config || { echo "k618_gki: CONFIG_KSU did not take"; exit 1; }
grep -q '^CONFIG_MEMCOMP=y' $O/.config || { echo "k618_gki: CONFIG_MEMCOMP did not take"; exit 1; }
grep -q '^CONFIG_ZSMALLOC=y' $O/.config || { echo "k618_gki: CONFIG_ZSMALLOC did not take"; exit 1; }
grep -q '^# CONFIG_ZRAM is not set' $O/.config || { echo "k618_gki: CONFIG_ZRAM still enabled"; exit 1; }
grep -q '^# CONFIG_ZSWAP is not set' $O/.config || { echo "k618_gki: CONFIG_ZSWAP still enabled"; exit 1; }
grep -E '^CONFIG_DRM_DISPLAY_(HELPER|DP_HELPER)=' $O/.config | tr '\n' ' '; echo
$M rustavailable > $O/../gki-rust.log 2>&1 || { echo "rust not available:"; tail -5 $O/../gki-rust.log; exit 1; }
grep -E '^CONFIG_(RUST|GENDWARFKSYMS|MODVERSIONS|LTO_NONE|LTO_CLANG_THIN)=' $O/.config | tr '\n' ' '; echo
# Install UAPI headers into $O/usr/include before building Image so official KernelSU v3.3.2
# enables its preinit runner instead of falling back to KSU_NO_PREINIT.
$M -j$J headers_install > $O/../gki-headers.log 2>&1 || { tail -20 $O/../gki-headers.log; exit 1; }
$M -j$J Image modules > $O/../gki-build.log 2>&1 || { tail -30 $O/../gki-build.log; echo "BUILD FAILED after $(( $(date +%s) - start )) s"; exit 1; }
echo "built in $(( $(date +%s) - start )) s"
ls -la $O/arch/arm64/boot/Image | awk '{print $5, $9}'
cat $O/include/config/kernel.release
grep -c . $O/Module.symvers
grep -c ' warning: ' $O/../gki-build.log || true
