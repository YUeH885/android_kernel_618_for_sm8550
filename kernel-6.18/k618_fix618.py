#!/usr/bin/env python3
"""k618_fix618.py <soc dir>: the 6.12 -> 6.18 API changes in the vendor sources.

Everywhere:
  - MODULE_IMPORT_NS(X) / EXPORT_SYMBOL_NS[_GPL](sym, X) take the namespace as a string since 6.13
  - struct platform_driver's .remove_new is .remove again since 6.11 (both return void)
  - nth_page() is gone in 6.18: the memmap is contiguous (SPARSEMEM_VMEMMAP), page + n
  - struct dma_buf_ops has no cache_sgt_mapping, struct dma_heap_ops no get_pool_size (an
    Android addition) in 6.18
  - pinctrl's PIN_CONFIG_OUTPUT is PIN_CONFIG_LEVEL, from_timer() is timer_container_of()

In one file each (FILE_EDITS, INSERTS): blk_crypto_key's raw[] is bytes[] since 6.15; cfs_rq
counts nr_queued since 6.14; 6.18's iommu-pages hands out zeroed memory by address and size; the
IOMMU core frees a failed probe's fwspec itself (and no longer exports iommu_fwspec_free()), and
probes all of an SMMU's devices from inside its iommu_device_register() (arm-smmu: upstream's
order, ready before registering); the
UFS core exports ufshcd_dme_rmw() and keeps enum ufs_trace_str_t in its own header; UCSI's
sync_control reads CCI and MESSAGE_IN itself; no NR_BOUNCE; OnePlus' memalloc_boost_*() (its own
kernel's) dropped.

Prints what it changed; idempotent.
"""

import os
import re
import sys

EDITS = [
    (re.compile(r"\bMODULE_IMPORT_NS\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)"), r'MODULE_IMPORT_NS("\1")'),
    (re.compile(r"\b(EXPORT_SYMBOL_NS(?:_GPL)?)\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)"), r'\1(\2, "\3")'),
    (re.compile(r"\.remove_new(\s*=)"), r".remove\1"),
    (re.compile(r"\bnth_page\(\s*([^,()]+(?:\([^()]*\))?)\s*,\s*"), r"__k618_nth_page(\1, "),
    (re.compile(r"^\s*\.cache_sgt_mapping\s*=\s*true,\n", re.M), ""),
    (re.compile(r"^\s*\.get_pool_size\s*=\s*\w+,\n", re.M), ""),
    (re.compile(r"\bPIN_CONFIG_OUTPUT\b"), "PIN_CONFIG_LEVEL"),
    (re.compile(r"\bfrom_timer\("), "timer_container_of("),
    (re.compile(r"\bdel_timer_sync\("), "timer_delete_sync("),
    (re.compile(r"\bdel_singleshot_timer_sync\("), "timer_delete_sync("),
    (re.compile(r"\bdel_timer\("), "timer_delete("),
    # the cpufreq core adds the frequency table's attributes itself (and exports them no more)
    (re.compile(r"^\t&cpufreq_freq_attr_scaling_(?:available|boost)_freqs,\n", re.M), ""),
    # console_stop() / console_start() are console_suspend() / console_resume() since 6.14
    (re.compile(r"\bconsole_stop\("), "console_suspend("),
    (re.compile(r"\bconsole_start\("), "console_resume("),
    (re.compile(r"\bSPI_CS_CNT_MAX\b"), "SPI_DEVICE_CS_CNT_MAX"),
    (re.compile(r"\bmsi_lock_descs\("), "__msi_lock_descs("),
    (re.compile(r"\bmsi_unlock_descs\("), "__msi_unlock_descs("),
    # ufshcd_config_pwr_mode() takes a policy; 6.12's changed the mode only if it differed
    (re.compile(r"\bufshcd_config_pwr_mode\(\s*([^,()]+),\s*([^,()]+)\)"),
     r"ufshcd_config_pwr_mode(\1, \2, UFSHCD_PMC_POLICY_DONT_FORCE)"),
]
NTH = "#define __k618_nth_page(page, n) ((page) + (n))\n"

# 6.18's platform irqchip drivers are probed with their platform device (and the parent's node)
IRQCHIP_MATCH = re.compile(r"IRQCHIP_MATCH\(\s*\"[^\"]+\"\s*,\s*(\w+)\s*\)")


HRT_INIT = re.compile(r"\bhrtimer_init\(\s*([^,]+?)\s*,\s*([^,]+?)\s*,\s*([^)]+?)\s*\);")


def hrtimer_setup_conv(text, rel):
    """hrtimer_init() is gone in 6.18: hrtimer_setup() takes the callback too. The callback is the one
    assigned to the same timer (deleted when it comes right after the init); a timer whose callback
    is set elsewhere, under another name, gets the file's only hrtimer callback"""
    cbs = re.findall(r"\benum hrtimer_restart (\w+)\(struct hrtimer \*", text)
    while True:
        m = HRT_INIT.search(text)
        if not m:
            return text
        t, clk, mode = m.group(1), m.group(2), m.group(3)
        lhs = re.escape(t[1:].strip()) + r"\s*\." if t.startswith("&") else re.escape(t) + r"\s*->"
        assign = re.compile(r"^[ \t]*" + lhs + r"function\s*=\s*(\w+)\s*;[ \t]*\n", re.M)
        a = assign.search(text, m.end()) or assign.search(text)
        if a:
            fn = a.group(1)
        elif len(set(cbs)) == 1:
            fn = cbs[0]
        else:
            print(f"k618_fix618: {rel}: no callback for hrtimer_init({t}, ...)", file=sys.stderr)
            fn = "NULL"
        new = f"hrtimer_setup({t}, {fn}, {clk}, {mode});"
        if a and a.start() > m.end() and text[m.end():a.start()].count("\n") <= 3:
            text = text[:m.start()] + new + text[m.end():a.start()] + text[a.end():]
        else:
            text = text[:m.start()] + new + text[m.end():]


def gpio_set_int(text):
    """gpio_chip's set() and set_multiple() return int in 6.18"""
    for fn in sorted(set(re.findall(r"\.set(?:_multiple)?\s*=\s*(\w+)\s*[,;]", text))):
        m = re.search(rf"^static void {fn}\((struct gpio_chip \*[^)]*)\)\n\{{\n", text, re.M)
        if not m:
            continue
        end = text.index("\n}\n", m.end())
        body = re.sub(r"\breturn;", "return 0;", text[m.end():end])
        if not re.search(r"\n\treturn [^;]+;\s*$", body):
            body += "\n\n\treturn 0;"
        text = text[:m.start()] + f"static int {fn}({m.group(1)})\n{{\n" + body + text[end:]
    return text


def psy_cfg_fwnode(text):
    """struct power_supply_config has a fwnode instead of an of_node"""
    for v in set(re.findall(r"struct power_supply_config\s+(\w+)\s*(?:=|;)", text)):
        text = re.sub(rf"\b{v}\.of_node\s*=\s*([^;]+);", rf"{v}.fwnode = of_fwnode_handle(\1);", text)
    return text


IDA_SIMPLE = """/* 6.18 has no ida_simple_*(): the same with ida_alloc_*() */
static inline int __k618_ida_simple_get(struct ida *ida, unsigned int start, unsigned int end, gfp_t gfp)
{
	return end ? ida_alloc_range(ida, start, end - 1, gfp) : ida_alloc_min(ida, start, gfp);
}
"""


def irqchip_probe(text):
    for fn in sorted(set(IRQCHIP_MATCH.findall(text))):
        text = re.sub(rf"(static int (?:__init )?){fn}\(struct device_node \*(\w+),\s*struct device_node \*(\w+)\)\n\{{\n",
                      lambda m: f"{m.group(1)}{fn}(struct platform_device *pdev, struct device_node *{m.group(3)})\n"
                                f"{{\n\tstruct device_node *{m.group(2)} = pdev->dev.of_node;\n", text)
    return text

FILE_EDITS = [
    ("drivers/soc/qcom/ice.c", re.compile(r"key->raw,"), "key->bytes,"),
    ("drivers/ufs/host/ufshcd-crypto-qti.c", re.compile(r"key->raw\b"), "key->bytes"),
    ("drivers/mmc/host/cqhci-crypto.c", re.compile(r"key->raw\b"), "key->bytes"),
    # 6.18 exports a sections_per_block of its own (the same value): this one is the driver's
    ("drivers/soc/qcom/mem-offline.c", re.compile(r"\bsections_per_block\b"), "mem_offline_sections_per_block"),
    # boost is the core's business in 6.18 (it finds the CPUFREQ_BOOST_FREQ entries itself): the
    # driver gives set_boost, as upstream's does, instead of enabling it
    ("drivers/cpufreq/qcom-cpufreq-hw.c",
     re.compile(r"\tif \(policy_has_boost_freq\(policy\)\) \{\n\t\tret = cpufreq_enable_boost_support\(\);\n"
                r"\t\tif \(ret\)\n\t\t\tdev_warn\(cpu_dev, \"failed to enable boost: %d\\n\", ret\);\n\t\}\n\n"), ""),
    ("drivers/cpufreq/qcom-cpufreq-hw.c", re.compile(r"(\t\.boost_enabled\t= true,\n)(?!\t\.set_boost)"),
     r"\1\t.set_boost\t= cpufreq_boost_set_sw,\n"),
    # the CMA best-fit hook passes the area's vendor data as it is (unsigned long, not bool)
    ("drivers/soc/qcom/mem-hooks.c", re.compile(r"(unsigned long \*bitmap_no,\s*)bool best_fit\)"),
     r"\1unsigned long best_fit)"),
    ("drivers/soc/qcom/minidump_log.c", re.compile(r"\b(my_q|cfs)->nr_running\b"), r"\1->nr_queued"),
    ("drivers/soc/qcom/minidump_memory.c", re.compile(r"global_zone_page_state\(NR_BOUNCE\)"), "0UL"),
    ("drivers/soc/qcom/minidump_memory.c", re.compile(r"global_node_page_state\(NR_WRITEBACK_TEMP\)"), "0UL"),
    # page->flags is a memdesc_flags_t in 6.18
    ("drivers/soc/qcom/minidump_memory.c", re.compile(r"\bpage->flags &"), "page->flags.f &"),
    ("drivers/soc/qcom/minidump_memory.c", re.compile(r"\bget_dmabuf_debugfs_data\("), "__k618_get_dmabuf_debugfs_data("),
    # gpio_chip's .set returns int in 6.18
    ("drivers/pinctrl/qcom/pinctrl-msm.c",
     re.compile(r"static void msm_gpio_set\((struct gpio_chip \*chip, unsigned offset, int value\)\n\{.*?"
                r"\n\traw_spin_unlock_irqrestore\(&pctrl->lock, flags\);\n)\}", re.S),
     r"static int msm_gpio_set(\1\n\treturn 0;\n}"),
    # 6.18's iommu_domain_ops has no enable_nesting (VFIO's type1 nesting went), its iommu_ops no
    # pgsize_bitmap: a new domain gets all SMMUs' page sizes from here, as 6.12's core gave it
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"^\t+\.enable_nesting\s*=\s*arm_smmu_enable_nesting,\n", re.M), ""),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c", re.compile(r"^\t+\.pgsize_bitmap\s*=\s*-1UL,.*\n", re.M), ""),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"arm_smmu_ops\.iommu_ops\.pgsize_bitmap"), "k618_arm_smmu_pgsize_bitmap"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"(\tsmmu_domain->secure_vmid = VMID_INVAL;\n)(\n\treturn &smmu_domain->domain;\n)"),
     r"\1\tsmmu_domain->domain.pgsize_bitmap = k618_arm_smmu_pgsize_bitmap;\n\2"),
    # OnePlus turns its modem crash-reason code on for all remoteproc drivers here (it calls
    # OnePlus' mdmreason_set()): off, Qualcomm's code
    ("drivers/remoteproc/qcom_common.h",
     re.compile(r"#ifndef  ?OPLUS_FEATURE_MODEM_MINIDUMP\n#define OPLUS_FEATURE_MODEM_MINIDUMP\n#endif\n\n"), ""),
    # OnePlus' debug hook without even a commented guard
    ("drivers/ufs/host/ufs-qcom.c",
     re.compile(r"(?<!CONFIG_OPLUS_UFS_DRIVER\)\n)\tufs_oplus_init_sdev\(sdev\);\n"),
     "#if IS_ENABLED(CONFIG_OPLUS_UFS_DRIVER)\n\tufs_oplus_init_sdev(sdev);\n#endif\n"),
    # struct ufs_hba lost res[] (kept in struct ufs_qcom_host, see UFS_RES) and ufs_stats its last
    # interrupt's time and status; the core has no 5 ms delay after VCC off any more, the only
    # thing Toshiba's entry asked for
    ("drivers/ufs/host/ufs-qcom.c", re.compile(r"\bhba->res\b"), "ufs_qcom_res(hba)"),
    ("drivers/ufs/host/ufs-qcom.c",
     re.compile(r"\tdev_err\(hba->dev, \"last intr at %lld us, last intr status=0x%x\\n\",\n"
                r"\t\tktime_to_us\(hba->ufs_stats\.last_intr_ts\),\n\t\thba->ufs_stats\.last_intr_status\);\n"), ""),
    ("drivers/ufs/host/ufs-qcom.c",
     re.compile(r"\t\{ \.wmanufacturerid = UFS_VENDOR_TOSHIBA,\n\t  \.model = UFS_ANY_MODEL,\n"
                r"\t  \.quirk = UFS_DEVICE_QUIRK_DELAY_AFTER_LPM \},\n"), ""),
    ("drivers/ufs/host/ufs-qcom.c", re.compile(r"&hba->scsi_block_reqs_cnt\b"), "ufs_qcom_block_reqs_cnt(hba)"),
    # the core has UFS_DEVICE_QUIRK_PA_HIBER8TIME itself now (another bit) and adds the 100 us
    # itself: Qualcomm's own bit and its second +100 us go
    ("drivers/ufs/host/ufs-qcom.h",
     re.compile(r"/\*\n \* Some ufs devices may need more time to be in hibern8 before exiting\.\n"
                r" \* Enable this quirk to give it an additional 100us\.\n \*/\n"
                r"#define UFS_DEVICE_QUIRK_PA_HIBER8TIME +\(1 << 15\)\n\n"), ""),
    ("drivers/ufs/host/ufs-qcom.c",
     re.compile(r"\tif \(hba->dev_quirks & UFS_DEVICE_QUIRK_PA_HIBER8TIME\)\n\t\tufs_qcom_override_pa_h8time\(hba\);\n\n"), ""),
    # 6.18 negotiates the power mode in .negotiate_pwr_mode and only tells .pwr_change_notify the
    # result (UFS_PWR_618); .program_key is gone -- with CONFIG_SCSI_UFS_CRYPTO_QTI (ours) the
    # crypto profile, keys included, is ufshcd-crypto-qti's own
    ("drivers/ufs/host/ufs-qcom.c", re.compile(r"\t\.pwr_change_notify\t= ufs_qcom_pwr_change_notify,\n"),
     "\t.negotiate_pwr_mode\t= ufs_qcom_negotiate_pwr_mode_618,\n"
     "\t.pwr_change_notify\t= ufs_qcom_pwr_change_notify_618,\n"),
    ("drivers/ufs/host/ufs-qcom.c", re.compile(r"^\t\.program_key\t\t= ufs_qcom_ice_program_key,\n", re.M), ""),
    ("drivers/dma-buf/heaps/qcom_system_heap.c",
     re.compile(r"^\t*memalloc_boost_(?:save|restore)\(\);\n", re.M), ""),
    # the SCMI core header that comes in with memlat_vendor (k618_fuxi_mods.py imports both from
    # Xiaomi's 5.15 tree) is the 5.15 one: its struct scmi_protocol has six fields where this
    # kernel's (drivers/firmware/arm_scmi/protocols.h) has ten -- the same ten in 6.12 and 6.18.
    # The SCMI core is the kernel's own and built in, so a vendor protocol module built against the
    # short header hands scmi_protocol_register() a struct four fields too small and the core reads
    # vendor_id past its end: on 6.12 memlat_vendor was refused with -EINVAL ("missing vendor_id for
    # protocol 0x80") and memlat then deferred for ever. The four are added in the kernel's order;
    # k618_fuxi_mods.py fills in memlat_vendor's own vendor_id, as the vendor protocols beside it
    # (pmu, c1dcvs, plh, qcom_scmi_vendor) already do.
    ("drivers/firmware/arm_scmi/common.h",
     re.compile(r"(struct scmi_protocol \{\n(?:\t[^\n]*\n)+?\tconst struct scmi_protocol_events\t\*events;\n)\};"),
     "\\1\tunsigned int\t\t\t\tsupported_version;\n\tchar\t\t\t\t\t*vendor_id;\n"
     "\tchar\t\t\t\t\t*sub_vendor_id;\n\tu32\t\t\t\t\timpl_ver;\n};"),

    # ---- the second-stage modules' own interface changes (none of these files is in the first
    # ---- stage, so they first showed when the whole module set was built)
    # a connector's .mode_valid takes the mode as const since 6.15
    ("drivers/gpu/drm/bridge/lt9611uxc.c",
     re.compile(r"(static enum drm_mode_status lt9611uxc_connector_mode_valid\(\n"
                r"\tstruct drm_connector \*connector, )struct drm_display_mode \*drm_mode\)"),
     r"\1const struct drm_display_mode *drm_mode)"),
    # ...and drm_bridge_funcs.attach is told which encoder it is attached to (6.16)
    ("drivers/gpu/drm/bridge/lt9611uxc.c",
     re.compile(r"static int lt9611uxc_bridge_attach\(struct drm_bridge \*bridge, "
                r"enum drm_bridge_attach_flags flags\)"),
     "static int lt9611uxc_bridge_attach(struct drm_bridge *bridge, struct drm_encoder *encoder,\n"
     "\t\t\t\t   enum drm_bridge_attach_flags flags)"),
    # i3c_master_controller_ops.i2c_xfers lost the const on its messages
    ("drivers/i3c/master/i3c-master-msm-geni.c",
     re.compile(r"(geni_i3c_master_i2c_xfers\(struct i2c_dev_desc \*dev, )const (struct i2c_msg \*msgs, int num\))"),
     r"\1\2"),
    # __calc_vm_flag_bits() is calc_vm_flag_bits() since 6.17 (same arguments)
    ("drivers/input/misc/qcom-hv-haptics.c",
     re.compile(r"\b__calc_vm_flag_bits\("), "calc_vm_flag_bits("),


    ("drivers/slimbus/core.c",
     re.compile(r"static int (slim_match_dev|of_slim_match_dev)\(struct device \*dev, void \*data\)"),
     r"static int \1(struct device *dev, const void *data)"),
    ("drivers/slimbus/core.c",
     re.compile(r"\tstruct slim_eaddr \*e_addr = data;"), "\tconst struct slim_eaddr *e_addr = data;"),
    ("drivers/slimbus/core.c",
     re.compile(r"\tstruct device_node \*np = data;"), "\tconst struct device_node *np = data;"),
    ("drivers/slimbus/core.c",
     re.compile(r"return slim_eaddr_equal\(&sbdev->e_addr, e_addr\);"),
     "return slim_eaddr_equal(&sbdev->e_addr, (struct slim_eaddr *)e_addr);"),
    # Clamp boost_freq writes when DDR DCVS is capped so perf-hal requests above the cap
    # do not fail with -EINVAL.
    ("drivers/soc/qcom/dcvs/dcvs.c",
     re.compile(r"\tif \(val > hw->hw_max_freq\)\n\t\treturn -EINVAL;\n"),
     "\tif (val > hw->hw_max_freq)\n\t\tval = hw->hw_max_freq;\n"),
    # driver_override moved out of struct platform_device into struct device, where it is a small
    # struct with its own lock and may only be set through the helper -- which is what the kernel's
    # own copy of this driver now does (6.18 drivers/slimbus/qcom-ngd-ctrl.c:1542)
    ("drivers/slimbus/qcom-ngd-ctrl.c",
     re.compile(r"driver_set_override\(&ngd->pdev->dev,\n\s*&ngd->pdev->driver_override,\n"
                r"\s*QCOM_SLIM_NGD_DRV_NAME,\n\s*strlen\(QCOM_SLIM_NGD_DRV_NAME\)\)"),
     "device_set_driver_override(&ngd->pdev->dev, QCOM_SLIM_NGD_DRV_NAME)"),
    # a bin_attribute's read/write take it as const, and an attribute group's bin_attrs is a
    # const array of const pointers (6.15/6.16)
    ("drivers/soc/qcom/qti_battery_debug.c",
     re.compile(r"(static ssize_t qbg_blob_(?:read|write)\(struct file \*filp, struct kobject \*kobj,\n"
                r"\s*)struct bin_attribute \*attr"), r"\1const struct bin_attribute *attr"),
    ("drivers/soc/qcom/qti_battery_debug.c",
     re.compile(r"static struct bin_attribute \*battery_dbg_bin_attrs\[\] = \{"),
     "static const struct bin_attribute *const battery_dbg_bin_attrs[] = {"),
    # hdmi_codec_ops' no_capture_mute now sits in hdmi_codec_pdata, and get_dai_id takes the
    # driver's own data as a third argument
    ("sound/soc/codecs/hdmi-codec.c",
     re.compile(r"!hcp->hcd\.ops->no_capture_mute"), "!hcp->hcd.no_capture_mute"),
    ("sound/soc/codecs/hdmi-codec.c",
     re.compile(r"hcp->hcd\.ops->get_dai_id\(component, endpoint\)"),
     "hcp->hcd.ops->get_dai_id(component, endpoint, hcp->hcd.data)"),
    # iommu_domain_alloc(bus) is iommu_paging_domain_alloc(dev) since 6.12/6.13, and it returns
    # an error pointer instead of NULL
    ("sound/usb/usb_audio_qmi_svc.c",
     re.compile(r"(\t\w+->domain = )iommu_domain_alloc\(pdev->dev\.bus\);"),
     r"\1iommu_paging_domain_alloc(&pdev->dev);\n"
     r"\tif (IS_ERR(uaudio_qdev->domain))\n\t\tuaudio_qdev->domain = NULL;"),
    # pci-msm: of_pci_parse_bus_range() is private to the PCI core in 6.18 (drivers/pci/of.c), so
    # the bus-range property is read here instead (K618_BUS_RANGE), and struct pci_dev's aer_stats
    # is private too -- the driver only reads the core's AER counters for its own sysfs, so those
    # go through a NULL pointer, which every one of its users already checks for
    # Clamp small-DBI num_buses after reading bus-range so a bus-range DT property cannot
    # widen cfg1 iATU over the memory window.
    ("drivers/pci/controller/pci-msm.c",
     re.compile(r"\t/\* k618: kalama's layout has room for buses 0 and 1 only \(k618_ecam_res\) \*/\n"
                r"\tif \(k618_small_dbi\(dev\)\)\n"
                r"\t\tnum_buses = 2;\n\n"
                r"\t/\* Assign ECAM base and limits bus 1 \(cfg0\) and buses 2-255 \(cfg1\) \*/\n"
                r"\tcfg0_ecam_base = dbi->start \+ SZ_1M;\n"
                r"\tcfg0_ecam_limit = cfg0_ecam_base \+ SZ_1M - 1;\n\n"
                r"\tif \(!of_pci_parse_bus_range\(dev->pdev->dev\.of_node, &res\)\)\n"
                r"\t\tnum_buses = res\.end - res\.start \+ 1;\n"),
     "\t/* Assign ECAM base and limits bus 1 (cfg0) and buses 2-255 (cfg1) */\n"
     "\tcfg0_ecam_base = dbi->start + SZ_1M;\n"
     "\tcfg0_ecam_limit = cfg0_ecam_base + SZ_1M - 1;\n\n"
     "\tif (!k618_of_pci_bus_range(dev->pdev->dev.of_node, &res))\n"
     "\t\tnum_buses = res.end - res.start + 1;\n\n"
     "\t/* k618: kalama's layout has room for buses 0 and 1 only (k618_ecam_res) */\n"
     "\tif (k618_small_dbi(dev) && num_buses > 2)\n"
     "\t\tnum_buses = 2;\n"),
    ("drivers/pci/controller/pci-msm.c",
     re.compile(r"(\t\t\tpcie_dev->aer_stats = )pcidev->aer_stats;"),
     r"\1NULL;\t/* 6.18: the core keeps its AER counters to itself */"),
    ("drivers/pci/controller/pci-msm.c",
     re.compile(r"\tstruct aer_stats \*aer_stats = pdev->aer_stats;"),
     "\tstruct aer_stats *aer_stats = NULL;\t/* 6.18: private to the PCI core */"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"(out_free:\n)\tiommu_fwspec_free\(dev\);\n"), r"\1"),


    # Verify the matched platform device is bound to arm_smmu_driver before reading drvdata.
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"struct arm_smmu_device \*arm_smmu_get_by_fwnode\(struct fwnode_handle \*fwnode\)\n"
                r"\{\n"
                r"\tstruct device \*dev = (?:driver_find_device_by_fwnode\(&arm_smmu_driver\.driver,\s*fwnode\)|bus_find_device_by_fwnode\(&platform_bus_type,\s*fwnode\));\n"
                r"\tput_device\(dev\);\n"
                r"\treturn dev \? dev_get_drvdata\(dev\) : NULL;\n"
                r"\}"),
     "struct arm_smmu_device *arm_smmu_get_by_fwnode(struct fwnode_handle *fwnode)\n"
     "{\n"
     "\tstruct device *dev = bus_find_device_by_fwnode(&platform_bus_type, fwnode);\n"
     "\tstruct arm_smmu_device *smmu = NULL;\n\n"
     "\tif (dev) {\n"
     "\t\tif (dev->driver == &arm_smmu_driver.driver)\n"
     "\t\t\tsmmu = dev_get_drvdata(dev);\n"
     "\t\tput_device(dev);\n"
     "\t}\n"
     "\treturn smmu;\n"
     "}"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"(\terr = iommu_device_sysfs_add\(&smmu->iommu, smmu->dev, NULL,\n"
                r"(?:.*\n)*?\t\tdev_err\(dev, \"Failed to register iommu\\n\"\);\n"
                r"\t\tgoto remove_iommu_sysfs_node;\n\t\}\n\n)"
                r"(\tplatform_set_drvdata\(pdev, smmu\);\n\n"
                r"\t/\* Check for RMRs and install bypass SMRs if any \*/\n"
                r"\tarm_smmu_rmr_install_bypass_smr\(smmu\);\n\n"
                r"\tarm_smmu_device_reset\(smmu\);\n"
                r"\tarm_smmu_test_smr_masks\(smmu\);\n"
                r"\tarm_smmu_interrupt_selftest\(smmu\);\n\n)"),
     r"\t/* ready before iommu_device_register() probes the devices behind it (6.18) */\n\2\1"),
    # lazy_attach=1 (a module parameter, INSERTS): devices no driver has matched yet are left out
    # when the SMMU registers and attached when their driver probes, as on 6.12
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"(static struct iommu_device \*arm_smmu_probe_device\(struct device \*dev\)\n\{\n"
                r"(?:\t.*\n)*?\tint i, ret;\n\n)(\tif \(using_legacy_binding\) \{)"),
     r"\1\tif (lazy_attach && !dev->driver && !dev->can_match)\n\t\treturn ERR_PTR(-ENODEV);\n\n\2"),
    ("drivers/iommu/io-pgtable-fast.c",
     re.compile(r"__iommu_alloc_pages\(\(GFP_KERNEL \| __GFP_ZERO\), 0\)"), "__k618_iommu_alloc_page(GFP_KERNEL)"),
    ("drivers/iommu/io-pgtable-fast.c",
     re.compile(r"__iommu_free_pages\(([^,()]+), 0\)"), r"__k618_iommu_free_page(\1)"),
    ("drivers/iommu/qcom-io-pgtable-alloc.c",
     re.compile(r"__iommu_alloc_pages\(([^,()]+), 0\)"), r"__k618_iommu_alloc_page(\1)"),
    ("drivers/iommu/qcom-io-pgtable-alloc.c",
     re.compile(r"__iommu_free_pages\(([^,()]+), 0\)"), r"__k618_iommu_free_page(\1)"),
    ("drivers/ufs/host/ufs-qcom.h",
     re.compile(r"/\*\*\n \* ufshcd_dme_rmw - .*?\n}\n\n", re.S), ""),
    ("drivers/usb/typec/ucsi/ucsi_qti_glink.c",
     re.compile(r"\.sync_control = ucsi_qti_sync_control,"), ".sync_control = ucsi_qti_sync_control_618,"),
    # 6.18.32: dwc3_ep has no regs any more; DWC3_DEPCMDPAR0-2 and DWC3_DEPCMD take the endpoint
    # number and carry DWC3_DEP_BASE themselves. The same addresses: dep->regs was
    # dwc->regs + DWC3_DEP_BASE(dep->number)
    ("drivers/usb/dwc3/dwc3-msm-core.c",
     re.compile(r"dwc3_msm_ep_(writel|readl)\(dep->regs, (DWC3_DEPCMDPAR[0-2]|DWC3_DEPCMD)([,)])"),
     r"dwc3_msm_ep_\1(dep->dwc->regs, \2(dep->number)\3"),
    ("drivers/usb/dwc3/dwc3-msm-core.c",
     re.compile(r"DWC3_DEP_BASE\(dep->number\) \+ DWC3_DEPCMD\)"), "DWC3_DEPCMD(dep->number))"),
    # Extend XM_PROP_MAX from 230 to 233 to match fuxi HyperOS 4 stock qti_battery_charger.ko
    # (adds FAKE_RM=229, FAKE_FCC=230, LAST_NODE=232).
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tXM_PROP_PACK_VENDOR = 228,\t/\* v \*/\n"
                r"\tXM_PROP_LAST_NODE = 229,\t/\* v \*/\n"
                r"\tXM_PROP_MAX = 230,\n"),
     "\tXM_PROP_PACK_VENDOR = 228,\t/* v */\n"
     "\tXM_PROP_FAKE_RM = 229,\t/* v */\n"
     "\tXM_PROP_FAKE_FCC = 230,\t/* v */\n"
     "\tXM_PROP_LAST_NODE = 232,\t/* v */\n"
     "\tXM_PROP_MAX = 233,\n"),
    # Fix 5.15 ADSP firmware -> 6.18 power_supply enum ABI shifts (HEALTH +1 from index 5 due to
    # UNDERVOLTAGE; USB_TYPE APPLE_BRICK_ID shifted 9 -> 11 due to PD_SPR_AVS/PD_PPS_SPR_AVS).
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tswitch \(pst->prop\[USB_ADAP_TYPE\]\) \{"),
     "\tswitch (k618_map_usb_type(pst->prop[USB_ADAP_TYPE])) {"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tbatt_health = pst->prop\[BATT_HEALTH\];\n"
                r"\tpst = &bcdev->psy_list\[PSY_TYPE_USB\];\n"
                r"\trc = read_property_id\(bcdev, pst, USB_REAL_TYPE\);\n"
                r"\tif \(rc < 0\)\n"
                r"\t\treturn rc;\n"
                r"\treal_charger_type = pst->prop\[USB_REAL_TYPE\];"),
     "\tbatt_health = k618_map_batt_health(pst->prop[BATT_HEALTH]);\n"
     "\tpst = &bcdev->psy_list[PSY_TYPE_USB];\n"
     "\trc = read_property_id(bcdev, pst, USB_REAL_TYPE);\n"
     "\tif (rc < 0)\n"
     "\t\treturn rc;\n"
     "\treal_charger_type = k618_map_usb_type(pst->prop[USB_REAL_TYPE]);"),
    # Match stock 5.15 quick_charge_type_show health degradation set (COLD/WARM/OVERHEAT/HOT).
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tif \(\(batt_health == POWER_SUPPLY_HEALTH_COLD\) \|\| \(batt_health == POWER_SUPPLY_HEALTH_HOT\) \|\| \(batt_auth == 0\) \|\| \(bap_match == 0\)\)"),
     "\tif ((batt_health == POWER_SUPPLY_HEALTH_COLD) ||\n"
     "\t    (batt_health == POWER_SUPPLY_HEALTH_WARM) ||\n"
     "\t    (batt_health == POWER_SUPPLY_HEALTH_OVERHEAT) ||\n"
     "\t    (batt_health == POWER_SUPPLY_HEALTH_HOT) ||\n"
     "\t    (batt_auth == 0) || (bap_match == 0))"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"(\tpval->intval = pst->prop\[prop_id\];\n"
                r"\tif \(prop == POWER_SUPPLY_PROP_TEMP\)\n"
                r"\t\tpval->intval = DIV_ROUND_CLOSEST\(\(int\)pval->intval, 10\);\n)"
                r"(?!\tif \(prop == POWER_SUPPLY_PROP_USB_TYPE\))"),
     r"\1\tif (prop == POWER_SUPPLY_PROP_USB_TYPE)\n"
     r"\t\tpval->intval = k618_map_usb_type(pval->intval);\n"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"(\tcase POWER_SUPPLY_PROP_TEMP:\n"
                r"\t\tpval->intval = DIV_ROUND_CLOSEST\(\(int\)pst->prop\[prop_id\], 10\);\n"
                r"\t\tbreak;\n)"
                r"(?!\tcase POWER_SUPPLY_PROP_HEALTH:)"),
     r"\1\tcase POWER_SUPPLY_PROP_HEALTH:\n"
     r"\t\tpval->intval = k618_map_batt_health(pst->prop[prop_id]);\n"
     r"\t\tbreak;\n"),
    # Fix battery thermal cooling off-by-one (valid levels are 0..num_thermal_levels-1) and only
    # update curr_thermal_level after ADSP write succeeds.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tcase POWER_SUPPLY_PROP_CHARGE_CONTROL_LIMIT_MAX:\n"
                r"\t\tpval->intval = bcdev->num_thermal_levels;\n"),
     "\tcase POWER_SUPPLY_PROP_CHARGE_CONTROL_LIMIT_MAX:\n"
     "\t\tpval->intval = bcdev->num_thermal_levels > 0 ? bcdev->num_thermal_levels - 1 : 0;\n"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\t\*state = bcdev->num_thermal_levels;\n"),
     "\t*state = bcdev->num_thermal_levels > 0 ? bcdev->num_thermal_levels - 1 : 0;\n"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\trc = write_property_id\(bcdev, &bcdev->psy_list\[PSY_TYPE_BATTERY\],\n"
                r"\t\t\t\tBATT_CHG_CTRL_LIM, val\);\n"
                r"\tif \(rc < 0\)\n"
                r"\t\tpr_err\(\"Failed to set ccl:%d, rc=%d\\n\", val, rc\);\n\n"
                r"\tbcdev->curr_thermal_level = val;\n"),
     "\trc = write_property_id(bcdev, &bcdev->psy_list[PSY_TYPE_BATTERY],\n"
     "\t\t\t\tBATT_CHG_CTRL_LIM, val);\n"
     "\tif (rc < 0)\n"
     "\t\tpr_err(\"Failed to set ccl:%d, rc=%d\\\\n\", val, rc);\n"
     "\telse\n"
     "\t\tbcdev->curr_thermal_level = val;\n"),
    # Fix wls_bin_store out-of-bounds read, binary %s printk, and unsynchronized static state.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"static int write_wls_bin_prop_id\(struct battery_chg_dev \*bcdev, struct psy_state \*pst,\n"
                r"\t\t\tu32 prop_id, u16 total_length, u8 serial_number, u8 fw_area, u8\* buff\)\n"
                r"\{\n"
                r"\tstruct xm_set_wls_bin_req_msg req_msg = \{ \{ 0 \} \};\n\n"
                r"\treq_msg\.property_id = prop_id;\n"
                r"\treq_msg\.hdr\.owner = MSG_OWNER_BC;\n"
                r"\treq_msg\.hdr\.type = MSG_TYPE_REQ_RESP;\n"
                r"\treq_msg\.hdr\.opcode = pst->opcode_set;\n"
                r"\treq_msg\.total_length = total_length;\n"
                r"\treq_msg\.serial_number = serial_number;\n"
                r"\treq_msg\.fw_area = fw_area;\n"
                r"\tif\(serial_number < total_length/MAX_STR_LEN\)\n"
                r"\t\tmemcpy\(req_msg\.wls_fw_bin, buff, MAX_STR_LEN\);\n"
                r"\telse if\(serial_number == total_length/MAX_STR_LEN\)\n"
                r"\t\tmemcpy\(req_msg\.wls_fw_bin, buff, total_length - serial_number\*MAX_STR_LEN\);\n\n"
                r"\tpr_debug\(\"psy: prop_id:%d size:%d\\n\", req_msg\.property_id, sizeof\(req_msg\)\);\n\n"
                r"\treturn battery_chg_write\(bcdev, &req_msg, sizeof\(req_msg\)\);\n"
                r"\}\n\n"
                r"static ssize_t wls_bin_store\(const struct class \*c,\n"
                r"\t\t\tconst struct class_attribute \*attr,\n"
                r"\t\t\tconst char \*buf, size_t count\)\n"
                r"\{\n\n"
                r"\tstruct battery_chg_dev \*bcdev = container_of\(c, struct battery_chg_dev,\n"
                r"\t\t\t\tbattery_class\);\n"
                r"\tint rc, retry, tmp_serial;\n"
                r"\tstatic u16 total_length = 0;\n"
                r"\tstatic u8 serial_number = 0;\n"
                r"\tstatic u8 fw_area = 0;\n\n"
                r"\tpr_err\(\"buf:%s, count:%zu\\n\", buf, count\);\n"
                r"\tif\( strncmp\(\"length:\", buf, 7 \) == 0 \) \{\n"
                r"\t\tif \(kstrtou16\( buf\+7, 10, &total_length\)\)\n"
                r"\t\t      return -EINVAL;\n"
                r"\t\tserial_number = 0;\n"
                r"\t\tpr_err\(\"total_length:%d, serial_number:%d\\n\", total_length, serial_number\);\n"
                r"\t\} else if\( strncmp\(\"area:\", buf, 5 \) == 0 \) \{\n"
                r"\t\tif \(kstrtou8\( buf\+5, 10, &fw_area\)\)\n"
                r"\t\t      return -EINVAL;\n"
                r"\t\tpr_err\(\"area:%d\\n\", fw_area\);\n"
                r"\t\}else \{\n"
                r"\t\t/\* k618: no line per firmware byte, as the stock module \*/\n"
                r"\t\tfor\( tmp_serial=0;\n"
                r"\t\t\t\(tmp_serial<\(count\+MAX_STR_LEN-1\)/MAX_STR_LEN\) && \(serial_number<\(total_length\+MAX_STR_LEN-1\)/MAX_STR_LEN\);\n"
                r"\t\t\t\+\+tmp_serial,\+\+serial_number\)\n"
                r"\t\t\{\n"
                r"\t\t\tfor\(retry = 0; retry < 3; \+\+retry \)\n"
                r"\t\t\t\{\n"
                r"\t\t\t\trc = write_wls_bin_prop_id\(bcdev, &bcdev->psy_list\[PSY_TYPE_XM\],\n"
                r"\t\t\t\t\t\t\tXM_PROP_WLS_BIN,\n"
                r"\t\t\t\t\t\t\ttotal_length,\n"
                r"\t\t\t\t\t\t\tserial_number,\n"
                r"\t\t\t\t\t\t\tfw_area,\n"
                r"\t\t\t\t\t\t\t\(u8 \*\)buf\+tmp_serial\*MAX_STR_LEN\);\n"
                r"\t\t\t\tpr_err\(\"total_length:%d, serial_number:%d, retry:%d\\n\", total_length, serial_number, retry\);\n"
                r"\t\t\t\tif \(rc == 0\)\n"
                r"\t\t\t\t      break;\n"
                r"\t\t\t\}\n"
                r"\t\t\}\n"
                r"\t\}\n"
                r"\treturn count;\n"
                r"\}"),
     "static int write_wls_bin_prop_id(struct battery_chg_dev *bcdev, struct psy_state *pst,\n"
     "\t\t\tu32 prop_id, u16 total_length, u8 serial_number, u8 fw_area,\n"
     "\t\t\tconst u8 *buff, size_t chunk_len)\n"
     "{\n"
     "\tstruct xm_set_wls_bin_req_msg req_msg = { { 0 } };\n"
     "\tsize_t copy_len = min_t(size_t, chunk_len, MAX_STR_LEN);\n\n"
     "\treq_msg.property_id = prop_id;\n"
     "\treq_msg.hdr.owner = MSG_OWNER_BC;\n"
     "\treq_msg.hdr.type = MSG_TYPE_REQ_RESP;\n"
     "\treq_msg.hdr.opcode = pst->opcode_set;\n"
     "\treq_msg.total_length = total_length;\n"
     "\treq_msg.serial_number = serial_number;\n"
     "\treq_msg.fw_area = fw_area;\n"
     "\tif (copy_len)\n"
     "\t\tmemcpy(req_msg.wls_fw_bin, buff, copy_len);\n\n"
     "\tpr_debug(\"psy: prop_id:%d size:%zu\\\\n\", req_msg.property_id, sizeof(req_msg));\n\n"
     "\treturn battery_chg_write(bcdev, &req_msg, sizeof(req_msg));\n"
     "}\n\n"
     "static DEFINE_MUTEX(k618_wls_bin_lock);\n\n"
     "static ssize_t wls_bin_store(const struct class *c,\n"
     "\t\t\tconst struct class_attribute *attr,\n"
     "\t\t\tconst char *buf, size_t count)\n"
     "{\n"
     "\tstruct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,\n"
     "\t\t\t\tbattery_class);\n"
     "\tint rc = 0, retry, tmp_serial;\n"
     "\tstatic u16 total_length;\n"
     "\tstatic u16 serial_number;\n"
     "\tstatic u8 fw_area;\n\n"
     "\tmutex_lock(&k618_wls_bin_lock);\n"
     "\tpr_debug(\"wls_bin: count=%zu\\\\n\", count);\n"
     "\tif (count >= 7 && strncmp(\"length:\", buf, 7) == 0) {\n"
     "\t\tu16 new_len;\n"
     "\t\tif (kstrtou16(buf + 7, 10, &new_len) || new_len > 256U * MAX_STR_LEN) {\n"
     "\t\t\tmutex_unlock(&k618_wls_bin_lock);\n"
     "\t\t\treturn -EINVAL;\n"
     "\t\t}\n"
     "\t\ttotal_length = new_len;\n"
     "\t\tserial_number = 0;\n"
     "\t\tpr_info(\"wls_bin: total_length=%u, serial_number=%u\\\\n\", total_length, serial_number);\n"
     "\t} else if (count >= 5 && strncmp(\"area:\", buf, 5) == 0) {\n"
     "\t\tif (kstrtou8(buf + 5, 10, &fw_area)) {\n"
     "\t\t\tmutex_unlock(&k618_wls_bin_lock);\n"
     "\t\t\treturn -EINVAL;\n"
     "\t\t}\n"
     "\t\tpr_info(\"wls_bin: area=%u\\\\n\", fw_area);\n"
     "\t} else {\n"
     "\t\tfor (tmp_serial = 0;\n"
     "\t\t     (size_t)tmp_serial * MAX_STR_LEN < count &&\n"
     "\t\t     (size_t)serial_number * MAX_STR_LEN < total_length &&\n"
     "\t\t     serial_number <= U8_MAX;\n"
     "\t\t     ++tmp_serial, ++serial_number) {\n"
     "\t\t\tsize_t off = (size_t)tmp_serial * MAX_STR_LEN;\n"
     "\t\t\tsize_t rem_buf = count - off;\n"
     "\t\t\tsize_t rem_tot = total_length - (size_t)serial_number * MAX_STR_LEN;\n"
     "\t\t\tsize_t chunk = min_t(size_t, MAX_STR_LEN, min(rem_buf, rem_tot));\n"
     "\t\t\tfor (retry = 0; retry < 3; ++retry) {\n"
     "\t\t\t\trc = write_wls_bin_prop_id(bcdev, &bcdev->psy_list[PSY_TYPE_XM],\n"
     "\t\t\t\t\t\t\tXM_PROP_WLS_BIN,\n"
     "\t\t\t\t\t\t\ttotal_length,\n"
     "\t\t\t\t\t\t\t(u8)serial_number,\n"
     "\t\t\t\t\t\t\tfw_area,\n"
     "\t\t\t\t\t\t\t(const u8 *)buf + off,\n"
     "\t\t\t\t\t\t\tchunk);\n"
     "\t\t\t\tif (rc == 0)\n"
     "\t\t\t\t\tbreak;\n"
     "\t\t\t}\n"
     "\t\t\tif (rc < 0) {\n"
     "\t\t\t\tmutex_unlock(&k618_wls_bin_lock);\n"
     "\t\t\t\treturn rc;\n"
     "\t\t\t}\n"
     "\t\t}\n"
     "\t}\n"
     "\tmutex_unlock(&k618_wls_bin_lock);\n"
     "\treturn count;\n"
     "}"),
    # Keep thermal_board_temp cache in sync on store and emit newline on show.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\trc = write_property_id\(bcdev, &bcdev->psy_list\[PSY_TYPE_XM\],\n"
                r"\t\t\t       XM_PROP_THERMAL_BOARD_TEMP, val\);\n"
                r"\tif \(rc < 0\)\n"
                r"\t\treturn rc;\n\n"
                r"\treturn count;\n"),
     "\trc = write_property_id(bcdev, &bcdev->psy_list[PSY_TYPE_XM],\n"
     "\t\t\t       XM_PROP_THERMAL_BOARD_TEMP, val);\n"
     "\tif (rc < 0)\n"
     "\t\treturn rc;\n"
     "\tbcdev->thermal_board_temp = val;\n\n"
     "\treturn count;\n"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\treturn scnprintf\(buf, PAGE_SIZE, \"%d\", bcdev->thermal_board_temp\);"),
     "\treturn scnprintf(buf, PAGE_SIZE, \"%d\\\\n\", bcdev->thermal_board_temp);"),
    # Move ishtar (13 Ultra) NVT fuel gauge & has_dp attributes into a separate group registered
    # only on ishtar so fuxi/nuwa do not expose 8 unrelated writable fuel-gauge endpoints.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\t/\* k618: the 13 Ultra's \*/\n"
                r"(?:\t&class_attr_[a-z0-9_]+\.attr,\n)+"
                r"\tNULL,\n"
                r"\};\n"
                r"ATTRIBUTE_GROUPS\(battery_class\);\n"),
     "\tNULL,\n"
     "};\n"
     "ATTRIBUTE_GROUPS(battery_class);\n\n"
     "static struct attribute *k618_ultra_attrs[] = {\n"
     "\t&class_attr_over_peak_flag.attr,\n"
     "\t&class_attr_current_deviation.attr,\n"
     "\t&class_attr_power_deviation.attr,\n"
     "\t&class_attr_average_current.attr,\n"
     "\t&class_attr_average_temp.attr,\n"
     "\t&class_attr_start_learn.attr,\n"
     "\t&class_attr_stop_learn.attr,\n"
     "\t&class_attr_set_learn_power.attr,\n"
     "\t&class_attr_get_learn_power.attr,\n"
     "\t&class_attr_get_learn_power_dev.attr,\n"
     "\t&class_attr_get_learn_time_dev.attr,\n"
     "\t&class_attr_constant_power.attr,\n"
     "\t&class_attr_remaining_time.attr,\n"
     "\t&class_attr_referance_power.attr,\n"
     "\t&class_attr_nvt_referance_current.attr,\n"
     "\t&class_attr_nvt_referance_power.attr,\n"
     "\t&class_attr_start_learn_b.attr,\n"
     "\t&class_attr_stop_learn_b.attr,\n"
     "\t&class_attr_set_learn_power_b.attr,\n"
     "\t&class_attr_get_learn_power_b.attr,\n"
     "\t&class_attr_get_learn_power_dev_b.attr,\n"
     "\t&class_attr_has_dp.attr,\n"
     "\tNULL,\n"
     "};\n\n"
     "static const struct attribute_group k618_ultra_group = {\n"
     "\t.attrs = k618_ultra_attrs,\n"
     "};\n\n"
     "static const struct attribute_group *k618_battery_class_ultra_groups[] = {\n"
     "\t&battery_class_group,\n"
     "\t&k618_ultra_group,\n"
     "\tNULL,\n"
     "};\n"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tbcdev->battery_class\.class_groups = battery_class_groups;\n"),
     "\tbcdev->battery_class.class_groups = k618_charger_is_ishtar() ?\n"
     "\t\tk618_battery_class_ultra_groups : battery_class_groups;\n"),
    # Unregister sysfs/notifiers/GLINK client before canceling work items on remove to avoid teardown UAF.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\tcancel_work_sync\(&bcdev->subsys_up_work\);\n"
                r"\tclass_unregister\(&bcdev->battery_class\);\n"
                r"\tunregister_reboot_notifier\(&bcdev->reboot_notifier\);\n"
                r"\tunregister_reboot_notifier\(&bcdev->shutdown_notifier\);\n"
                r"\trc = pmic_glink_unregister_client\(bcdev->client\);\n"
                r"\tif \(rc < 0\)\n"
                r"\t\tpr_err\(\"Error unregistering from pmic_glink, rc=%d\\n\", rc\);\n"),
     "\tclass_unregister(&bcdev->battery_class);\n"
     "\tunregister_reboot_notifier(&bcdev->reboot_notifier);\n"
     "\tunregister_reboot_notifier(&bcdev->shutdown_notifier);\n"
     "\trc = pmic_glink_unregister_client(bcdev->client);\n"
     "\tif (rc < 0)\n"
     "\t\tpr_err(\"Error unregistering from pmic_glink, rc=%d\\\\n\", rc);\n"
     "\tcancel_work_sync(&bcdev->subsys_up_work);\n"
     "\tcancel_work_sync(&bcdev->battery_check_work);\n"
     "\tcancel_work_sync(&bcdev->usb_type_work);\n"
     "\tcancel_delayed_work_sync(&bcdev->charger_debug_info_print_work);\n"
     "\tcancel_delayed_work_sync(&bcdev->batt_update_work);\n"
     "\tcancel_delayed_work_sync(&bcdev->xm_prop_change_work);\n"),
    # Filter unsolicited firmware "battery_report" push before length-based BC_XM_STATUS_GET branches,
    # and protect wireless_chip_fw_version copies under k618_str_lock.
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"(\tcase BC_XM_STATUS_GET:\n\t\tpst = &bcdev->psy_list\[PSY_TYPE_XM\];\n\n)"
                r"(\t\t/\* Handle digest response uniquely as it's a string \*/\n)"),
     r"\1"
     "\t\tif (len >= sizeof(struct pmic_glink_hdr) + 14 &&\n"
     "\t\t    !strncmp((const char *)data + sizeof(struct pmic_glink_hdr),\n"
     "\t\t\t     \"battery_report\", 14)) {\n"
     "\t\t\tpr_debug(\"battery_report from the firmware (%zu bytes) dropped\\\\n\", len);\n"
     "\t\t\tbreak;\n"
     "\t\t}\n"
     r"\2"),
    ("drivers/power/supply/qti_battery_charger.c",
     re.compile(r"\t\tif \(len == sizeof\(\*wireless_chip_fw_resp_msg\)\) \{\n"
                r"\t\t\tmemcpy\(bcdev->wireless_chip_fw_version, wireless_chip_fw_resp_msg->version, WIRELESS_CHIP_FW_VERSION_LEN\);\n"
                r"\t\t\tack_set = true;\n"
                r"\t\t\tbreak;\n"
                r"\t\t\}\n"),
     "\t\tif (len == sizeof(*wireless_chip_fw_resp_msg)) {\n"
     "\t\t\tunsigned long flags;\n\n"
     "\t\t\tspin_lock_irqsave(&k618_str_lock, flags);\n"
     "\t\t\tmemcpy(bcdev->wireless_chip_fw_version, wireless_chip_fw_resp_msg->version, WIRELESS_CHIP_FW_VERSION_LEN);\n"
     "\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);\n"
     "\t\t\tack_set = true;\n"
     "\t\t\tbreak;\n"
     "\t\t}\n"),
    # Fix duplicate ref_clk lookup in phy-msm-snps-eusb2.c (leaving ref_clk_src NULL and
    # causing "unsupported ref_clk_freq:0" on non-fw-managed Kalama).
    ("drivers/usb/phy/phy-msm-snps-eusb2.c",
     re.compile(r"(\t\tphy->ref_clk = devm_clk_get\(dev, \"ref_clk\"\);\n"
                r"\t\tif \(IS_ERR\(phy->ref_clk\)\) \{\n"
                r"\t\t\tdev_err\(dev, \"clk get failed for ref_clk\\n\"\);\n"
                r"\t\t\tret = PTR_ERR\(phy->ref_clk\);\n"
                r"\t\t\tgoto err_ret;\n"
                r"\t\t\}\n\n)"
                r"\t\tphy->ref_clk = devm_clk_get_optional\(dev, \"ref_clk\"\);\n"
                r"\t\tif \(IS_ERR\(phy->ref_clk\)\) \{\n"
                r"\t\t\tdev_err\(dev, \"clk get failed for ref_clk\\n\"\);\n"
                r"\t\t\tret = PTR_ERR\(phy->ref_clk\);\n"
                r"\t\t\tgoto err_ret;\n"
                r"\t\t\}\n"),
     r"\1"
     "\t\tphy->ref_clk_src = devm_clk_get_optional(dev, \"ref_clk_src\");\n"
     "\t\tif (IS_ERR(phy->ref_clk_src)) {\n"
     "\t\t\tdev_err(dev, \"clk get failed for ref_clk_src\\\\n\");\n"
     "\t\t\tret = PTR_ERR(phy->ref_clk_src);\n"
     "\t\t\tgoto err_ret;\n"
     "\t\t}\n"),
    # Restore qcom,qmp-phy-override-seq board tuning append in phy-msm-ssusb-qmp.c (for nuwa/ishtar).
    ("drivers/usb/phy/phy-msm-ssusb-qmp.c",
     re.compile(r"\tof_get_property\(dev->of_node, \"qcom,qmp-phy-init-seq\", &size\);\n"
                r"\tif \(size\) \{\n"
                r"\t\tif \(size % sizeof\(\*phy->qmp_phy_init_seq\)\) \{\n"
                r"\t\t\tdev_err\(dev, \"invalid init_seq_len\\n\"\);\n"
                r"\t\t\treturn -EINVAL;\n"
                r"\t\t\}\n\n"
                r"\t\tphy->qmp_phy_init_seq = devm_kzalloc\(dev, size, GFP_KERNEL\);\n"
                r"\t\tif \(!phy->qmp_phy_init_seq\)\n"
                r"\t\t\treturn -ENOMEM;\n\n"
                r"\t\tphy->init_seq_len = \(size / sizeof\(\*phy->qmp_phy_init_seq\)\);\n"
                r"\t\tof_property_read_u32_array\(dev->of_node,\n"
                r"\t\t\t\t\"qcom,qmp-phy-init-seq\",\n"
                r"\t\t\t\tphy->qmp_phy_init_seq,\n"
                r"\t\t\t\tphy->init_seq_len\);\n"
                r"\t\} else \{"),
     "\tof_get_property(dev->of_node, \"qcom,qmp-phy-init-seq\", &size);\n"
     "\tif (size) {\n"
     "\t\tint ovr_size = 0;\n\n"
     "\t\tif (size % sizeof(*phy->qmp_phy_init_seq)) {\n"
     "\t\t\tdev_err(dev, \"invalid init_seq_len\\\\n\");\n"
     "\t\t\treturn -EINVAL;\n"
     "\t\t}\n"
     "\t\tof_get_property(dev->of_node, \"qcom,qmp-phy-override-seq\", &ovr_size);\n"
     "\t\tif (ovr_size && (ovr_size % sizeof(*phy->qmp_phy_init_seq))) {\n"
     "\t\t\tdev_err(dev, \"invalid override_seq_len\\\\n\");\n"
     "\t\t\treturn -EINVAL;\n"
     "\t\t}\n\n"
     "\t\tphy->qmp_phy_init_seq = devm_kzalloc(dev, size + ovr_size, GFP_KERNEL);\n"
     "\t\tif (!phy->qmp_phy_init_seq)\n"
     "\t\t\treturn -ENOMEM;\n\n"
     "\t\tphy->init_seq_len = (size + ovr_size) / sizeof(*phy->qmp_phy_init_seq);\n"
     "\t\tof_property_read_u32_array(dev->of_node,\n"
     "\t\t\t\t\"qcom,qmp-phy-init-seq\",\n"
     "\t\t\t\tphy->qmp_phy_init_seq,\n"
     "\t\t\t\tsize / sizeof(*phy->qmp_phy_init_seq));\n"
     "\t\tif (ovr_size)\n"
     "\t\t\tof_property_read_u32_array(dev->of_node,\n"
     "\t\t\t\t\t\"qcom,qmp-phy-override-seq\",\n"
     "\t\t\t\t\tphy->qmp_phy_init_seq + (size / sizeof(*phy->qmp_phy_init_seq)),\n"
     "\t\t\t\t\tovr_size / sizeof(*phy->qmp_phy_init_seq));\n"
     "\t} else {"),
    # Restore Xiaomi 5.15 eUSB2 repeater host / host-ms DT tables and hwid-based selection
    # (stock mask 0x86 = nuwa/fuxi/vermeer: CN uses host-ms directly; Global exposes proc switch).
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"#ifdef OPLUS_FEATURE_CHG_BASIC\n#include <linux/proc_fs\.h>\n#endif\n"),
     "#include <linux/proc_fs.h>\n#include <linux/seq_file.h>\n"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"(\tu32\t\t\t\*host_param_override_seq;\n"
                r"\tu8\t\t\tparam_override_seq_cnt;\n"
                r"\tu8\t\t\thost_param_override_seq_cnt;\n)"
                r"(?!\tu32\t\t\t\*host_ms_param_override_seq;)"),
     r"\1"
     "\tu32\t\t\t*host_ms_param_override_seq;\n"
     "\tu8\t\t\thost_ms_param_override_seq_cnt;\n"
     "\tbool\t\t\ten_msflag;\n"
     "\tbool\t\t\tusb_msflag;\n"
     "\tstruct proc_dir_entry\t*proc_usb_msflag;\n"
     "\tstruct proc_dir_entry\t*proc_enable_msflag;\n"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"\tif \(ur->flags & PHY_HOST_MODE\)\n"
                r"\t\teusb2_repeater_update_seq\(er, er->host_param_override_seq,\n"
                r"\t\t\t\ter->host_param_override_seq_cnt\);\n"),
     "\tif (ur->flags & PHY_HOST_MODE) {\n"
     "\t\tif (er->en_msflag && er->usb_msflag && er->host_ms_param_override_seq_cnt)\n"
     "\t\t\teusb2_repeater_update_seq(er, er->host_ms_param_override_seq,\n"
     "\t\t\t\t\ter->host_ms_param_override_seq_cnt);\n"
     "\t\telse\n"
     "\t\t\teusb2_repeater_update_seq(er, er->host_param_override_seq,\n"
     "\t\t\t\t\ter->host_param_override_seq_cnt);\n"
     "\t}\n"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"\tret = eusb2_repeater_read_overrides\(dev, \"qcom,host-param-override-seq\",\n"
                r"\t\t\t&er->host_param_override_seq, &er->host_param_override_seq_cnt\);\n"
                r"\tif \(ret < 0\)\n"
                r"\t\tgoto err_probe;\n"),
     "\tret = k618_eusb2_read_host_overrides(dev, er);\n"
     "\tif (ret < 0)\n"
     "\t\tgoto err_probe;\n"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"(?<!k618_eusb2_ms_create_procfs\(er\);\n)(\teusb2_repeater_create_debugfs\(er\);\n\treturn 0;\n)"),
     "\tif (er->en_msflag)\n"
     "\t\tk618_eusb2_ms_create_procfs(er);\n"
     r"\1"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c",
     re.compile(r"(?<!proc_remove\(er->proc_enable_msflag\);\n)(\tdebugfs_remove_recursive\(er->root\);\n)"),
     "\tproc_remove(er->proc_usb_msflag);\n"
     "\tproc_remove(er->proc_enable_msflag);\n"
     r"\1"),
    # Remove stray OPLUS vendor define in bcl_pmic5.c that unconditionally creates /proc/bcl_stat
    # on every PMIC BCL probe and triggers a duplicate proc_register() WARN on dual-PMIC SM8550.
    ("drivers/thermal/qcom/bcl_pmic5.c",
     re.compile(r"#ifndef OPLUS_FEATURE_CHG_BASIC\n#define OPLUS_FEATURE_CHG_BASIC\n#endif\n"),
     "/* k618: disable stray OPLUS_FEATURE_CHG_BASIC vendor code */\n"),
    # SM8550 (Kalama) uses sde_rsc_hw_v3 + gdsc-regulator for disp_cc_mdss_core_gdsc:
    # sde_rsc_mode2_entry_v3() switches the GDSC to REGULATOR_MODE_FAST (HW_CONTROL_MASK),
    # triggers RSCC mode-2 collapse, and then calls regulator_disable() to release the SW vote
    # and parent MMCX/CX supplies. The newer kernel-platform -EBUSY guard rejects that disable
    # and permanently pins mmcx.lvl / cx.lvl (MIN_SVS), blocking CXSD and AOSD deep sleep.
    ("drivers/clk/qcom/gdsc-regulator.c",
     re.compile(r"\tregmap_read\(sc->regmap, REG_OFFSET, &regval\);\n"
                r"\tif \(regval & HW_CONTROL_MASK\) \{\n"
                r"\t\tdev_warn\(&rdev->dev, \"Invalid Disable while %s is under HW control\\n\",\n"
                r"\t\t\t\tsc->rdesc\.name\);\n"
                r"\t\treturn -EBUSY;\n"
                r"\t\}\n"),
     "\t/* k618: allow gdsc_disable under HW_CONTROL_MASK for Kalama sde_rsc mode-2 handoff */\n"
     "\tregmap_read(sc->regmap, REG_OFFSET, &regval);\n"
     "\tif ((regval & HW_CONTROL_MASK) &&\n"
     "\t    strcmp(sc->rdesc.name, \"disp_cc_mdss_core_gdsc\")) {\n"
     "\t\tdev_warn(&rdev->dev, \"Invalid Disable while %s is under HW control\\\\n\",\n"
     "\t\t\t\tsc->rdesc.name);\n"
     "\t\tret = -EBUSY;\n"
     "\t\tgoto done;\n"
     "\t}\n"),
    # Avoid 6.18 OF warning on legacy /soc/qcom,ipa@3e00000 nodes lacking #address-cells/#size-cells.
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     re.compile(r"\tnaddr = of_n_addr_cells\(np\);\n\tnsize = of_n_size_cells\(np\);\n"),
     "\tnaddr = k618_of_cells(np, \"#address-cells\", 1);\n"
     "\tnsize = k618_of_cells(np, \"#size-cells\", 1);\n"),
    ("drivers/iommu/qcom-iommu-util.c",
     re.compile(r"\tnaddr = of_n_addr_cells\(np\);\n\tnsize = of_n_size_cells\(np\);\n"),
     "\tnaddr = k618_of_cells(np, \"#address-cells\", 1);\n"
     "\tnsize = k618_of_cells(np, \"#size-cells\", 1);\n"),
    # Sync qbt_handler.c fd_active_low fix into active SoC build: of_get_named_gpio() drops
    # GPIO_ACTIVE_LOW, so parse the DT phandle flags directly.
    ("drivers/soc/qcom/qbt_handler.c",
     re.compile(r"\tgpio = of_get_named_gpio\(pdev->dev\.of_node, \"qcom,finger-detect-gpio\", 0\);\n"
                r"\tfd_desc = gpio_is_valid\(gpio\) \? gpio_to_desc\(gpio\) : NULL;\n"
                r"\tif \(gpio < 0\) \{\n"
                r"\t\tpr_err\(\"failed to get gpio flags\\n\"\);\n"
                r"\t\tdrvdata->is_wuhb_connected = 0;\n"
                r"\t\tgoto end;\n"
                r"\t\}\n\n"
                r"\tdrvdata->is_wuhb_connected = 1;\n"
                r"\tdrvdata->fd_gpio\.gpio = gpio;\n"
                r"\tdrvdata->fd_gpio\.active_low = fd_desc && gpiod_is_active_low\(fd_desc\);\n"),
     "\t{\n"
     "\t\tstruct of_phandle_args k618_args;\n"
     "\t\tbool fd_active_low = false;\n\n"
     "\t\tgpio = of_get_named_gpio(pdev->dev.of_node, \"qcom,finger-detect-gpio\", 0);\n"
     "\t\tif (gpio < 0) {\n"
     "\t\t\tpr_err(\"failed to get gpio flags\\\\n\");\n"
     "\t\t\tdrvdata->is_wuhb_connected = 0;\n"
     "\t\t\tgoto end;\n"
     "\t\t}\n"
     "\t\tif (!of_parse_phandle_with_args(pdev->dev.of_node, \"qcom,finger-detect-gpio\",\n"
     "\t\t\t\t\t\t\"#gpio-cells\", 0, &k618_args)) {\n"
     "\t\t\tif (k618_args.args_count >= 2)\n"
     "\t\t\t\tfd_active_low = !!(k618_args.args[1] & 1U); /* GPIO_ACTIVE_LOW */\n"
     "\t\t\tof_node_put(k618_args.np);\n"
     "\t\t}\n"
     "\t\t(void)fd_desc;\n"
     "\t\tdrvdata->is_wuhb_connected = 1;\n"
     "\t\tdrvdata->fd_gpio.gpio = gpio;\n"
     "\t\tdrvdata->fd_gpio.active_low = fd_active_low;\n"
     "\t}\n"),
    # memory_dump_v2: prevent unsigned underflow on free_size and release CMA/memremap on error paths.
    ("drivers/soc/qcom/memory_dump_v2.c",
     re.compile(r"\tstruct page \*pages;\n"
                r"\tsize_t need;\n"),
     "\tstruct page *pages = NULL;\n"
     "\tsize_t need = 0;\n"),
    ("drivers/soc/qcom/memory_dump_v2.c",
     re.compile(r"\tphys_addr = rmem->base;\n"
                r"\tmemdump_vaddr = memremap\(phys_addr, used_size, MEMREMAP_WB\);\n"
                r"\tif \(!memdump_vaddr\)\n"
                r"\t\treturn -ENOMEM;\n\n"
                r"\tmemset\(memdump_vaddr, 0x0, used_size\);\n\n"
                r"\tret = init_memory_dump\(memdump_vaddr, phys_addr\);\n"
                r"\tif \(ret\) \{\n"
                r"\t\tdev_err\(&pdev->dev, \"Memory Dump table set up is failed\\n\"\);\n"
                r"\t\treturn ret;\n"
                r"\t\}\n"),
     "\tphys_addr = rmem->base;\n"
     "\tmemdump_vaddr = memremap(phys_addr, used_size, MEMREMAP_WB);\n"
     "\tif (!memdump_vaddr) {\n"
     "\t\tif (cma && pages)\n"
     "\t\t\tcma_release(cma, pages, need >> PAGE_SHIFT);\n"
     "\t\treturn -ENOMEM;\n"
     "\t}\n\n"
     "\tmemset(memdump_vaddr, 0x0, used_size);\n\n"
     "\tret = init_memory_dump(memdump_vaddr, phys_addr);\n"
     "\tif (ret) {\n"
     "\t\tdev_err(&pdev->dev, \"Memory Dump table set up is failed\\\\n\");\n"
     "\t\tmemunmap(memdump_vaddr);\n"
     "\t\tif (cma && pages)\n"
     "\t\t\tcma_release(cma, pages, need >> PAGE_SHIFT);\n"
     "\t\treturn ret;\n"
     "\t}\n"),
    ("drivers/soc/qcom/memory_dump_v2.c",
     re.compile(r"\tfree_size = rmem->size - used_size;\n"
                r"\tif \(free_size > 0 && cma\)\n"
                r"\t\t/\* k618: a part the layout did not use goes back to the CMA area \*/\n"
                r"\t\tcma_release\(cma, phys_to_page\(rmem->base \+ used_size\), free_size >> PAGE_SHIFT\);\n"
                r"\telse if \(free_size > 0\)\n"
                r"\t\tdynamic_mem_dump_free_rmem\(rmem->base \+ used_size, free_size\);\n\n"
                r"\tret = qtee_shmbridge_register\(phys_addr, used_size, ns_vmids,\n"
                r"\t\t\tns_vm_perms, 1, PERM_READ\|PERM_WRITE, &shm_bridge_handle\);\n"
                r"\tif \(ret\) \{\n"
                r"\t\tdev_err\(&pdev->dev, \"Failed to create shm bridge\.ret=%d\\n\", ret\);\n"
                r"\t\treturn ret;\n"
                r"\t\}\n\n"
                r"\tret = qcom_scm_assign_dump_table_region\(1, phys_addr, used_size\);\n"
                r"\tif \(ret\) \{\n"
                r"\t\tret = init_memdump_imem_area\(used_size\);\n"
                r"\t\tif \(ret\) \{\n"
                r"\t\t\tqtee_shmbridge_deregister\(shm_bridge_handle\);\n"
                r"\t\t\treturn ret;\n"
                r"\t\t\}\n"
                r"\t\}\n"),
     "\tfree_size = rmem->size > used_size ? rmem->size - used_size : 0;\n"
     "\tif (free_size > 0 && cma)\n"
     "\t\t/* k618: a part the layout did not use goes back to the CMA area */\n"
     "\t\tcma_release(cma, phys_to_page(rmem->base + used_size), free_size >> PAGE_SHIFT);\n"
     "\telse if (free_size > 0)\n"
     "\t\tdynamic_mem_dump_free_rmem(rmem->base + used_size, free_size);\n\n"
     "\tret = qtee_shmbridge_register(phys_addr, used_size, ns_vmids,\n"
     "\t\t\tns_vm_perms, 1, PERM_READ|PERM_WRITE, &shm_bridge_handle);\n"
     "\tif (ret) {\n"
     "\t\tdev_err(&pdev->dev, \"Failed to create shm bridge.ret=%d\\\\n\", ret);\n"
     "\t\tmemunmap(memdump_vaddr);\n"
     "\t\tif (cma && pages && used_size)\n"
     "\t\t\tcma_release(cma, pages, min(need, used_size) >> PAGE_SHIFT);\n"
     "\t\treturn ret;\n"
     "\t}\n\n"
     "\tret = qcom_scm_assign_dump_table_region(1, phys_addr, used_size);\n"
     "\tif (ret) {\n"
     "\t\tret = init_memdump_imem_area(used_size);\n"
     "\t\tif (ret) {\n"
     "\t\t\tqtee_shmbridge_deregister(shm_bridge_handle);\n"
     "\t\t\tmemunmap(memdump_vaddr);\n"
     "\t\t\tif (cma && pages && used_size)\n"
     "\t\t\t\tcma_release(cma, pages, min(need, used_size) >> PAGE_SHIFT);\n"
     "\t\t\treturn ret;\n"
     "\t\t}\n"
     "\t}\n"),
    # Preserve raw qcom_scm_io_readl() error code in qcom_cpuss_sleep_stats instead of masking it as -EINVAL.
    ("drivers/soc/qcom/qcom_cpuss_sleep_stats.c",
     re.compile(r"(\t+ret = qcom_scm_io_readl\(addr, &val\);\n)"
                r"(\t+)if \(ret\)\n"
                r"\t+return -EINVAL;\n"),
     r"\1\2if (ret) {\n"
     r'\2\tdev_info(&t_info->pdev->dev, "scm io_readl %pa failed: %d\\n", &addr, ret);\n'
     r"\2\treturn ret;\n"
     r"\2}\n"),
]

# Missing HyperOS 4 /sys/class/qcom-battery integer nodes (verified against stock fuxi
# qti_battery_charger.ko): smart_chg (80% smart charging), screen_cctog (init.qcom.usb.rc
# audio/screen CC toggle), blank_status, cc_toggle, fg_raw_soc, wireless telemetry, etc.
# Tuple: (attr_name, xm_prop_id, fmt, store_kind: None | "int" | "uint" | "bool")
K618_FUXI_BATT_NODES = [
    ("ntc_alarm", "XM_PROP_NTC_ALARM", "%u\\n", "int"),
    ("charger_user_value_map", "XM_PROP_CHARGER_USER_VALUE_MAP", "%u\\n", "int"),
    ("cloud_control_cid_mode", "XM_PROP_CLOUD_CONTROL_CID_MODE", "%u\\n", "int"),
    ("blank_status", "XM_PROP_BLANK_STATUS", "%u\\n", "bool"),
    ("screen_cctog", "XM_PROP_SCREEN_CCTOG", "%u\\n", "bool"),
    ("fg_raw_soc", "XM_PROP_FG_RAW_SOC", "%u\\n", None),
    ("rx_ss", "XM_PROP_RX_SS", "%u\\n", None),
    ("rx_offset", "XM_PROP_RX_OFFSET", "%u\\n", "int"),
    ("tx_q", "XM_PROP_TX_Q", "%u\\n", None),
    ("afp_temp", "XM_PROP_AFP_TEMP", "%d\\n", None),
    ("plate_shock", "XM_PROP_PLATE_SHOCK", "%d\\n", "int"),
    ("cc_short_vbus", "XM_PROP_CC_SHORT_VBUS", "%u\\n", "int"),
    ("otg_ui_support", "XM_PROP_OTG_UI_SUPPORT", "%u\\n", None),
    ("cid_status", "XM_PROP_CID_STATUS", "%u\\n", None),
    ("cc_toggle", "XM_PROP_CC_TOGGLE", "%u\\n", "int"),
    ("smart_chg", "XM_PROP_SMART_CHG", "%u\\n", "int"),
    ("battery_param_reset", "XM_PROP_BATTERY_PARAM_RESET", "%d\\n", "uint"),
    ("battmoni_isc", "XM_PROP_NVTFG_MONITOR_ISC", "%d\\n", "int"),
    ("battmoni_soa", "XM_PROP_NVTFG_MONITOR_SOA", "%d\\n", None),
    ("max_life_vol", "XM_PROP_MAX_LIFE_VOL", "%d\\n", None),
    ("max_life_temp", "XM_PROP_MAX_LIFE_TEMP", "%d\\n", None),
    ("over_vol_duration", "XM_PROP_OVER_VOL_DURATION", "%d\\n", None),
    ("dam_ovpgate", "XM_PROP_DAM_OVPGATE", "%u\\n", "bool"),
    ("charging_suspend_battery", "XM_PROP_CHARGING_SUSPEND_BATTERY", "%u\\n", "bool"),
    ("pps_ptf", "XM_PROP_PPS_PTF", "%u\\n", "int"),
    ("dod_count", "XM_PROP_DOD_COUNT", "%d\\n", "int"),
    ("batt_capacity_increase", "XM_PROP_BATT_CAPACITY_INCREASE", "%d\\n", None),
    ("batt_spec_enable", "XM_PROP_BATT_SPEC_ENABLE", "%d\\n", None),
    ("fake_rm", "XM_PROP_FAKE_RM", "%d\\n", "int"),
    ("fake_fcc", "XM_PROP_FAKE_FCC", "%d\\n", "int"),
    ("last_node", "XM_PROP_LAST_NODE", "%u\\n", None),
]


def _fuxi_batt_node_code(name, pid, fmt, store_kind):
    code = (
        f"static ssize_t {name}_show(const struct class *c,\n"
        "\t\t\tconst struct class_attribute *attr, char *buf)\n"
        "{\n"
        "\tstruct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,\n"
        "\t\t\t\t\t\tbattery_class);\n"
        "\tstruct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];\n"
        "\tint rc;\n\n"
        f"\trc = read_property_id(bcdev, pst, {pid});\n"
        "\tif (rc < 0)\n\t\treturn rc;\n\n"
        f"\treturn scnprintf(buf, PAGE_SIZE, \"{fmt}\", pst->prop[{pid}]);\n"
        "}\n"
    )
    if store_kind == "bool":
        parse = "\tbool val;\n\tint rc;\n\n\tif (kstrtobool(buf, &val))\n\t\treturn -EINVAL;\n"
    elif store_kind == "uint":
        parse = "\tunsigned int val;\n\tint rc;\n\n\tif (kstrtouint(buf, 10, &val))\n\t\treturn -EINVAL;\n"
    elif store_kind == "int":
        parse = "\tint val, rc;\n\n\tif (kstrtoint(buf, 10, &val))\n\t\treturn -EINVAL;\n"
    else:
        parse = None
    if parse:
        code += (
            f"\nstatic ssize_t {name}_store(const struct class *c,\n"
            "\t\t\tconst struct class_attribute *attr, const char *buf, size_t count)\n"
            "{\n"
            "\tstruct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,\n"
            "\t\t\t\t\t\tbattery_class);\n"
            f"{parse}"
            f"\trc = write_property_id(bcdev, &bcdev->psy_list[PSY_TYPE_XM], {pid}, val);\n"
            "\tif (rc < 0)\n\t\treturn rc;\n\n"
            "\treturn count;\n"
            "}\n"
        )
    return code + f"static CLASS_ATTR_{'RW' if parse else 'RO'}({name});\n\n"


K618_BATT_STR_STRUCTS = """
/* k618: stock HyperOS 4 string-message payloads for qcom-battery sysfs nodes */
#define K618_WLS_TX_UUID_LEN		24
#define K618_BATT_DEVICE_NAME_LEN	32
#define K618_BATT_SN_LEN		48
#define K618_BATT_SPEC_LEN		450

struct k618_wls_tx_uuid_msg {
	struct pmic_glink_hdr	hdr;
	u32			property_id;
	u32			ret_code;
	char			uuid[K618_WLS_TX_UUID_LEN];
};
static_assert(sizeof(struct k618_wls_tx_uuid_msg) == 44);

struct k618_batt_device_name_msg {
	struct pmic_glink_hdr	hdr;
	u32			property_id;
	char			name[K618_BATT_DEVICE_NAME_LEN];
};
static_assert(sizeof(struct k618_batt_device_name_msg) == 48);

struct k618_batt_sn_msg {
	struct pmic_glink_hdr	hdr;
	u32			property_id;
	char			data[K618_BATT_SN_LEN];
};
static_assert(sizeof(struct k618_batt_sn_msg) == 64);

struct k618_batt_spec_msg {
	struct pmic_glink_hdr	hdr;
	u32			property_id;
	char			data[K618_BATT_SPEC_LEN];
	u8			pad[2];
};
static_assert(sizeof(struct k618_batt_spec_msg) == 468);

static DEFINE_SPINLOCK(k618_str_lock);
"""

K618_BATT_STR_FIELDS = """\tchar\t\t\tk618_wls_tx_uuid[K618_WLS_TX_UUID_LEN + 1];
\tchar\t\t\tk618_batt_sn[K618_BATT_SN_LEN + 1];
\tchar\t\t\tk618_batt_spec[K618_BATT_SPEC_LEN + 1];
\tchar\t\t\tk618_batt_device_name[K618_BATT_DEVICE_NAME_LEN + 1];
"""

K618_BATT_STR_HANDLE = """\t\tif (len == sizeof(struct k618_wls_tx_uuid_msg)) {
\t\t\tstruct k618_wls_tx_uuid_msg *msg = data;
\t\t\tunsigned long flags;

\t\t\tif (msg->property_id == XM_PROP_WIRELESS_TX_UUID) {
\t\t\t\tif (msg->ret_code) {
\t\t\t\t\tpr_err("Error in response for prop_id %u, rc=%d\\n",
\t\t\t\t\t       msg->property_id, (int)msg->ret_code);
\t\t\t\t\tbreak;
\t\t\t\t}
\t\t\t\tspin_lock_irqsave(&k618_str_lock, flags);
\t\t\t\tmemcpy(bcdev->k618_wls_tx_uuid, msg->uuid, K618_WLS_TX_UUID_LEN);
\t\t\t\tbcdev->k618_wls_tx_uuid[K618_WLS_TX_UUID_LEN] = '\\0';
\t\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);
\t\t\t\tack_set = true;
\t\t\t\tbreak;
\t\t\t}
\t\t}
\t\tif (len == sizeof(struct k618_batt_device_name_msg)) {
\t\t\tstruct k618_batt_device_name_msg *msg = data;
\t\t\tunsigned long flags;

\t\t\tif (msg->property_id == XM_PROP_BATT_DEVICE_NAME) {
\t\t\t\tspin_lock_irqsave(&k618_str_lock, flags);
\t\t\t\tmemcpy(bcdev->k618_batt_device_name, msg->name, K618_BATT_DEVICE_NAME_LEN);
\t\t\t\tbcdev->k618_batt_device_name[K618_BATT_DEVICE_NAME_LEN] = '\\0';
\t\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);
\t\t\t\tack_set = true;
\t\t\t\tbreak;
\t\t\t}
\t\t}
\t\tif (len == sizeof(struct k618_batt_sn_msg)) {
\t\t\tstruct k618_batt_sn_msg *msg = data;
\t\t\tunsigned long flags;

\t\t\tif (msg->property_id == XM_PROP_BATT_SN) {
\t\t\t\tspin_lock_irqsave(&k618_str_lock, flags);
\t\t\t\tmemcpy(bcdev->k618_batt_sn, msg->data, K618_BATT_SN_LEN);
\t\t\t\tbcdev->k618_batt_sn[K618_BATT_SN_LEN] = '\\0';
\t\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);
\t\t\t\tack_set = true;
\t\t\t\tbreak;
\t\t\t}
\t\t}
\t\tif (len == sizeof(struct k618_batt_spec_msg)) {
\t\t\tstruct k618_batt_spec_msg *msg = data;
\t\t\tunsigned long flags;

\t\t\tif (msg->property_id == XM_PROP_BATT_SPEC) {
\t\t\t\tspin_lock_irqsave(&k618_str_lock, flags);
\t\t\t\tmemcpy(bcdev->k618_batt_spec, msg->data, K618_BATT_SPEC_LEN);
\t\t\t\tbcdev->k618_batt_spec[K618_BATT_SPEC_LEN] = '\\0';
\t\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);
\t\t\t\tack_set = true;
\t\t\t\tbreak;
\t\t\t}
\t\t}
"""

K618_BATT_STR_FUNCS = r'''
/* k618: runtime ishtar (13 Ultra) check to gate NVT fuel-gauge & has_dp sysfs nodes */
static bool k618_charger_is_ishtar(void)
{
	struct device_node *np;
	const char *str = NULL;
	bool ishtar = false;

	np = of_find_node_by_path("/");
	if (np) {
		if (!of_property_read_string(np, "model", &str) &&
		    strstr(str, "ishtar"))
			ishtar = true;
		of_node_put(np);
	}
	if (!ishtar) {
		np = of_find_node_by_path("/chosen");
		if (np) {
			if (!of_property_read_string(np, "bootargs", &str)) {
				const char *p = strstr(str, "hwid.project=");

				if (p && simple_strtoul(p + 13, NULL, 0) == 5)
					ishtar = true;
			}
			of_node_put(np);
		}
	}
	return ishtar;
}

static ssize_t wireless_tx_uuid_show(const struct class *c,
				     const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_wls_tx_uuid_msg req_msg = { { 0 } };
	char tmp[K618_WLS_TX_UUID_LEN + 1];
	unsigned long flags;
	int rc;

	req_msg.hdr.owner = MSG_OWNER_BC;
	req_msg.hdr.type = MSG_TYPE_REQ_RESP;
	req_msg.hdr.opcode = pst->opcode_get;
	req_msg.property_id = XM_PROP_WIRELESS_TX_UUID;

	rc = battery_chg_write(bcdev, &req_msg, sizeof(req_msg));
	if (rc < 0)
		return rc;

	spin_lock_irqsave(&k618_str_lock, flags);
	strscpy(tmp, bcdev->k618_wls_tx_uuid, sizeof(tmp));
	spin_unlock_irqrestore(&k618_str_lock, flags);
	return scnprintf(buf, PAGE_SIZE, "%s\n", tmp);
}
static CLASS_ATTR_RO(wireless_tx_uuid);

static ssize_t wireless_version_forcit_show(const struct class *c,
					    const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct wireless_chip_fw_msg req_msg = { { 0 } };
	char ver[WIRELESS_CHIP_FW_VERSION_LEN + 2] = { 0 };
	unsigned long flags;
	int rc = 0, tries = 0;

	do {
		if (tries > 0) {
			if (msleep_interruptible(200))
				return -ERESTARTSYS;
		}
		memset(&req_msg, 0, sizeof(req_msg));
		req_msg.hdr.owner = MSG_OWNER_BC;
		req_msg.hdr.type = MSG_TYPE_REQ_RESP;
		req_msg.hdr.opcode = pst->opcode_get;
		req_msg.property_id = XM_PROP_FW_VER;

		rc = battery_chg_write(bcdev, &req_msg, sizeof(req_msg));
		if (rc < 0)
			break;
		spin_lock_irqsave(&k618_str_lock, flags);
		scnprintf(ver, sizeof(ver), "%.*s\n",
			  WIRELESS_CHIP_FW_VERSION_LEN, bcdev->wireless_chip_fw_version);
		spin_unlock_irqrestore(&k618_str_lock, flags);
	} while (!strncmp(ver, "updating", 8) && ++tries < 150);

	if (rc < 0 || !ver[0] || !strncmp(ver, "updating", 8) ||
	    !strncmp(ver, "00.00.00.00", 11) || strstr(ver, "fe"))
		return scnprintf(buf, PAGE_SIZE, "fail\n");
	return scnprintf(buf, PAGE_SIZE, "pass\n");
}
static CLASS_ATTR_RO(wireless_version_forcit);

static ssize_t batt_sn_show(const struct class *c,
			    const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_batt_sn_msg req_msg = { { 0 } };
	char tmp[K618_BATT_SN_LEN + 1];
	unsigned long flags;
	int rc;

	req_msg.hdr.owner = MSG_OWNER_BC;
	req_msg.hdr.type = MSG_TYPE_REQ_RESP;
	req_msg.hdr.opcode = pst->opcode_get;
	req_msg.property_id = XM_PROP_BATT_SN;

	rc = battery_chg_write(bcdev, &req_msg, sizeof(req_msg));
	if (rc < 0)
		return rc;

	spin_lock_irqsave(&k618_str_lock, flags);
	strscpy(tmp, bcdev->k618_batt_sn, sizeof(tmp));
	spin_unlock_irqrestore(&k618_str_lock, flags);
	return scnprintf(buf, PAGE_SIZE, "%s\n", tmp);
}
static CLASS_ATTR_RO(batt_sn);

static ssize_t batt_emerg_show(const struct class *c,
			       const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	int rc;

	rc = read_property_id(bcdev, pst, XM_PROP_BATT_EMERG);
	if (rc < 0)
		return rc;

	return scnprintf(buf, PAGE_SIZE, "%d\n", pst->prop[XM_PROP_BATT_EMERG]);
}

static ssize_t batt_emerg_store(const struct class *c,
				const struct class_attribute *attr,
				const char *buf, size_t count)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_batt_sn_msg req_msg = { { 0 } };
	int rc;

	/* Stock requires exactly 32-byte string payload in a 64-byte message. */
	if (strnlen(buf, count) != 32)
		return -EINVAL;

	req_msg.hdr.owner = MSG_OWNER_BC;
	req_msg.hdr.type = MSG_TYPE_REQ_RESP;
	req_msg.hdr.opcode = pst->opcode_set;
	req_msg.property_id = XM_PROP_BATT_EMERG;
	memcpy(req_msg.data, buf, 32);

	rc = battery_chg_write(bcdev, &req_msg, sizeof(req_msg));
	return rc < 0 ? rc : count;
}
static CLASS_ATTR_RW(batt_emerg);

static ssize_t batt_spec_show(const struct class *c,
			      const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_batt_spec_msg *req_msg;
	char *tmp;
	unsigned long flags;
	ssize_t len;
	int rc;

	req_msg = kzalloc(sizeof(*req_msg), GFP_KERNEL);
	if (!req_msg)
		return -ENOMEM;

	req_msg->hdr.owner = MSG_OWNER_BC;
	req_msg->hdr.type = MSG_TYPE_REQ_RESP;
	req_msg->hdr.opcode = pst->opcode_get;
	req_msg->property_id = XM_PROP_BATT_SPEC;

	rc = battery_chg_write(bcdev, req_msg, sizeof(*req_msg));
	kfree(req_msg);
	if (rc < 0)
		return rc;

	tmp = kmalloc(K618_BATT_SPEC_LEN + 1, GFP_KERNEL);
	if (!tmp)
		return -ENOMEM;
	spin_lock_irqsave(&k618_str_lock, flags);
	strscpy(tmp, bcdev->k618_batt_spec, K618_BATT_SPEC_LEN + 1);
	spin_unlock_irqrestore(&k618_str_lock, flags);
	len = scnprintf(buf, PAGE_SIZE, "%s\n", tmp);
	kfree(tmp);
	return len;
}

static ssize_t batt_spec_store(const struct class *c,
			       const struct class_attribute *attr,
			       const char *buf, size_t count)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_batt_spec_msg *req_msg;
	int rc;

	if (count > K618_BATT_SPEC_LEN)
		return -EINVAL;

	req_msg = kzalloc(sizeof(*req_msg), GFP_KERNEL);
	if (!req_msg)
		return -ENOMEM;

	req_msg->hdr.owner = MSG_OWNER_BC;
	req_msg->hdr.type = MSG_TYPE_REQ_RESP;
	req_msg->hdr.opcode = pst->opcode_set;
	req_msg->property_id = XM_PROP_BATT_SPEC;
	memcpy(req_msg->data, buf, count);

	rc = battery_chg_write(bcdev, req_msg, sizeof(*req_msg));
	kfree(req_msg);
	return rc < 0 ? rc : count;
}
static CLASS_ATTR_RW(batt_spec);

static ssize_t batt_device_name_show(const struct class *c,
				     const struct class_attribute *attr, char *buf)
{
	struct battery_chg_dev *bcdev = container_of(c, struct battery_chg_dev,
						battery_class);
	struct psy_state *pst = &bcdev->psy_list[PSY_TYPE_XM];
	struct k618_batt_device_name_msg req_msg = { { 0 } };
	char tmp[K618_BATT_DEVICE_NAME_LEN + 1];
	unsigned long flags;
	int rc;

	req_msg.hdr.owner = MSG_OWNER_BC;
	req_msg.hdr.type = MSG_TYPE_REQ_RESP;
	req_msg.hdr.opcode = pst->opcode_get;
	req_msg.property_id = XM_PROP_BATT_DEVICE_NAME;

	rc = battery_chg_write(bcdev, &req_msg, sizeof(req_msg));
	if (rc < 0)
		return rc;

	spin_lock_irqsave(&k618_str_lock, flags);
	strscpy(tmp, bcdev->k618_batt_device_name, sizeof(tmp));
	spin_unlock_irqrestore(&k618_str_lock, flags);
	return scnprintf(buf, PAGE_SIZE, "%s\n", tmp);
}
static CLASS_ATTR_RO(batt_device_name);
'''

FUXI_BATT_FUNCS = (
    "\n/* k618: HyperOS 4 qcom-battery integer nodes (matched to stock fuxi module) */\n"
    + "".join(_fuxi_batt_node_code(*n) for n in K618_FUXI_BATT_NODES)
    + K618_BATT_STR_FUNCS
)
FUXI_BATT_ATTRS = (
    "\t/* k618: HyperOS 4 qcom-battery integer and string nodes */\n"
    + "".join(f"\t&class_attr_{n[0]}.attr,\n" for n in K618_FUXI_BATT_NODES)
    + "\t&class_attr_wireless_tx_uuid.attr,\n"
    + "\t&class_attr_wireless_version_forcit.attr,\n"
    + "\t&class_attr_batt_sn.attr,\n"
    + "\t&class_attr_batt_emerg.attr,\n"
    + "\t&class_attr_batt_spec.attr,\n"
    + "\t&class_attr_batt_device_name.attr,\n"
)

K618_OF_CELLS = """static int k618_of_cells(struct device_node *np, const char *prop, int def)
{
	struct device_node *parent;
	u32 cells;

	/* Walk ancestors directly to avoid 6.18's OF warning when ipa@3e00000 omits cells. */
	for (parent = of_get_parent(np); parent; parent = of_get_next_parent(parent)) {
		if (!of_property_read_u32(parent, prop, &cells)) {
			of_node_put(parent);
			return cells;
		}
	}
	return def;
}

"""

IOMMU_PAGE = """/* 6.18's iommu-pages: zeroed memory by its address, the size in bytes */
static struct page *__k618_iommu_alloc_page(gfp_t gfp)
{
	void *virt = iommu_alloc_pages_sz(gfp, PAGE_SIZE);

	return virt ? virt_to_page(virt) : NULL;
}

static void __k618_iommu_free_page(struct page *page)
{
	if (page)
		iommu_free_pages(page_address(page));
}
"""

UCSI_SYNC = """/*
 * 6.18's UCSI core leaves reading CCI and MESSAGE_IN after a blocking command to .sync_control
 * (as ucsi_sync_control_common() does for the drivers that wait on the core's completion; this
 * one waits for the PMIC's acknowledgement of the write)
 */
static int ucsi_qti_sync_control_618(struct ucsi *ucsi, u64 command, u32 *cci,
				     void *data, size_t size)
{
	int ret = ucsi_qti_sync_control(ucsi, command);

	if (!ret && cci)
		ret = ucsi_qti_read_cci(ucsi, cci);
	if (!ret && data && cci && (*cci & UCSI_CCI_COMMAND_COMPLETE))
		ret = ucsi_qti_read_message_in(ucsi, data, size);
	return ret;
}

"""

DMABUF_ITER = """/* 6.18 walks all dma-bufs with dma_buf_iter_begin() / _next() (6.12's Android kernel had this) */
static int __k618_get_dmabuf_debugfs_data(int (*fn)(const struct dma_buf *, void *), void *priv)
{
	struct dma_buf *dmabuf;
	int ret = 0;

	for (dmabuf = dma_buf_iter_begin(); dmabuf; dmabuf = dma_buf_iter_next(dmabuf)) {
		ret = fn(dmabuf, priv);
		if (ret) {
			dma_buf_put(dmabuf);
			break;
		}
	}
	return ret;
}
"""

SMMU_PGSIZE = """/*
 * 6.18's iommu_ops has no pgsize_bitmap: the page sizes of all SMMUs, which 6.12's core gave a
 * new domain (attaching it restricts them to its own SMMU's)
 */
static unsigned long k618_arm_smmu_pgsize_bitmap = -1UL;

"""

SMMU_LAZY = """
/*
 * 6.18's iommu_device_register() probes and attaches every device behind the SMMU at once, drivers
 * or not; lazy_attach=1 leaves out those no driver has matched yet, which are attached when their
 * driver probes instead, as 6.12 did
 */
static bool lazy_attach;
module_param(lazy_attach, bool, 0444);
"""

UFS_RES = """/*
 * 6.18's struct ufs_hba has no res[] (Qualcomm's driver was its only user): the register regions
 * are kept in struct ufs_qcom_host instead, as 6.12's core defined them
 */
enum ufshcd_res {
	RES_UFS,
	RES_MCQ,
	RES_MCQ_SQD,
	RES_MCQ_SQIS,
	RES_MCQ_CQD,
	RES_MCQ_CQIS,
	RES_MCQ_VS,
	RES_MAX,
};

struct ufshcd_res_info {
	const char *name;
	struct resource *resource;
	void __iomem *base;
};

#define ufs_qcom_res(hba) (((struct ufs_qcom_host *)ufshcd_get_variant(hba))->res)
/* nor the count of scsi_block_requests() made: only this driver still makes them */
#define ufs_qcom_block_reqs_cnt(hba) (&((struct ufs_qcom_host *)ufshcd_get_variant(hba))->scsi_block_reqs_cnt)

"""
UFS_RES_MEMBER = ("\t/* 6.18: what struct ufs_hba no longer has, see enum ufshcd_res */\n"
                  "\tstruct ufshcd_res_info res[RES_MAX];\n\tatomic_t scsi_block_reqs_cnt;\n")

UFS_PWR_618 = """/*
 * 6.18 asks for the power mode in .negotiate_pwr_mode and tells .pwr_change_notify the result:
 * the negotiation of Qualcomm's PRE_CHANGE, which (done again there on the agreed values) leaves
 * them as they are
 */
static int ufs_qcom_negotiate_pwr_mode_618(struct ufs_hba *hba,
					   const struct ufs_pa_layer_attr *desired,
					   struct ufs_pa_layer_attr *final)
{
	struct ufs_qcom_host *host = ufshcd_get_variant(hba);
	struct ufs_pa_layer_attr dev_max = *desired;

	return ufs_qcom_get_pwr_dev_param(&host->host_pwr_cap, &dev_max, final);
}

static int ufs_qcom_pwr_change_notify_618(struct ufs_hba *hba,
					  enum ufs_notify_change_status status,
					  struct ufs_pa_layer_attr *final)
{
	struct ufs_pa_layer_attr dev_max = *final;

	return ufs_qcom_pwr_change_notify(hba, status, &dev_max, final);
}

"""

# (path ending, anchor, text, where): text put after (or before) the anchor, once; anchor None:
# after the first block of #include lines; a pattern: at the end of its match
K618_BUS_RANGE = """/*
 * 6.18 keeps of_pci_parse_bus_range() inside the PCI core (drivers/pci/of.c), so the one property
 * this driver wants of it is read here: "bus-range" is two cells, first and last bus number.
 */
static int k618_of_pci_bus_range(struct device_node *node, struct resource *res)
{
	u32 bus_range[2];

	if (of_property_read_u32_array(node, "bus-range", bus_range, 2))
		return -EINVAL;
	res->flags = IORESOURCE_BUS;
	res->start = bus_range[0];
	res->end = bus_range[1];
	return 0;
}

"""

K618_DDR_MAX_PARAM = """static unsigned int ddr_max_khz = 3187000;
module_param(ddr_max_khz, uint, 0444);
MODULE_PARM_DESC(ddr_max_khz, "Cap DDR DCVS max frequency in kHz (0 = stock)");
"""

K618_DDR_MAX_CAP = """\tif (hw_type == DCVS_DDR && ddr_max_khz) {
\t\tu32 capped_len = 1;

\t\twhile (capped_len < hw->table_len &&
\t\t       hw->freq_table[capped_len] <= ddr_max_khz)
\t\t\tcapped_len++;
\t\tif (capped_len < hw->table_len) {
\t\t\thw->table_len = capped_len;
\t\t\tdev_info(dev, "DDR DCVS capped at %u kHz (param=%u)\\n",
\t\t\t\t hw->freq_table[hw->table_len - 1], ddr_max_khz);
\t\t}
\t}
"""

K618_BATT_ENUM_MAP = """/*
 * k618: map 5.15 ADSP power_supply enum values to 6.18 UAPI values:
 * - POWER_SUPPLY_HEALTH_UNDERVOLTAGE was inserted at index 5 in 6.x, shifting 5..13 to 6..14.
 * - POWER_SUPPLY_USB_TYPE_PD_SPR_AVS/PD_PPS_SPR_AVS shifted APPLE_BRICK_ID from 9 to 11.
 */
static inline int k618_map_batt_health(u32 fw_val)
{
	if (fw_val >= 5 && fw_val <= 13)
		return (int)fw_val + 1;
	return (int)fw_val;
}

static inline u32 k618_map_usb_type(u32 fw_val)
{
	if (fw_val == 9)
		return POWER_SUPPLY_USB_TYPE_APPLE_BRICK_ID;
	return fw_val;
}

"""

K618_EUSB2_MS_HELPERS = """/*
 * k618: restore Xiaomi SM8550 eUSB2 repeater host tuning selection (matching stock 5.15
 * eusb2_repeater_probe): reads legacy qcom,param-override-seq-host / -host-ms and applies
 * host-ms directly for CN nuwa/fuxi/vermeer (mask 0x86) or via /proc/usb_msflag for Global.
 */
static u32 k618_eusb2_hwid(const char *key)
{
	struct device_node *chosen;
	const char *args, *p;
	unsigned long val = 0;

	chosen = of_find_node_by_path("/chosen");
	if (!chosen)
		return 0;
	if (!of_property_read_string(chosen, "bootargs", &args)) {
		p = strstr(args, key);
		if (p)
			val = simple_strtoul(p + strlen(key), NULL, 0);
	}
	of_node_put(chosen);
	return (u32)val;
}

static int k618_usb_msflag_show(struct seq_file *m, void *v)
{
	struct eusb2_repeater *er = m->private;

	seq_printf(m, "%d\\n", er->usb_msflag ? 1 : 0);
	return 0;
}

static int k618_usb_msflag_open(struct inode *inode, struct file *file)
{
	return single_open(file, k618_usb_msflag_show, pde_data(inode));
}

static ssize_t k618_usb_msflag_write(struct file *file, const char __user *buf,
				     size_t count, loff_t *ppos)
{
	struct eusb2_repeater *er = pde_data(file_inode(file));
	char kbuf[8];
	size_t n = min(count, sizeof(kbuf) - 1);
	bool val;

	if (copy_from_user(kbuf, buf, n))
		return -EFAULT;
	kbuf[n] = '\\0';
	if (kstrtobool(kbuf, &val))
		return -EINVAL;
	er->usb_msflag = val;
	return count;
}

static const struct proc_ops k618_usb_msflag_ops = {
	.proc_open	= k618_usb_msflag_open,
	.proc_read	= seq_read,
	.proc_write	= k618_usb_msflag_write,
	.proc_lseek	= seq_lseek,
	.proc_release	= single_release,
};

static int k618_enable_msflag_show(struct seq_file *m, void *v)
{
	struct eusb2_repeater *er = m->private;

	seq_printf(m, "%d\\n", er->en_msflag ? 1 : 0);
	return 0;
}

static int k618_enable_msflag_open(struct inode *inode, struct file *file)
{
	return single_open(file, k618_enable_msflag_show, pde_data(inode));
}

static const struct proc_ops k618_enable_msflag_ops = {
	.proc_open	= k618_enable_msflag_open,
	.proc_read	= seq_read,
	.proc_lseek	= seq_lseek,
	.proc_release	= single_release,
};

static void k618_eusb2_ms_create_procfs(struct eusb2_repeater *er)
{
	er->proc_usb_msflag = proc_create_data("usb_msflag", 0644, NULL,
					       &k618_usb_msflag_ops, er);
	er->proc_enable_msflag = proc_create_data("enable_msflag", 0444, NULL,
						  &k618_enable_msflag_ops, er);
}

static int k618_eusb2_read_host_overrides(struct device *dev, struct eusb2_repeater *er)
{
	u32 platform = k618_eusb2_hwid("hwid.project=");
	u32 country = (k618_eusb2_hwid("hwid.hwid_value=") >> 20) & 0xf;
	bool is_ms_platform = platform <= 7 && ((1U << platform) & 0x86U);
	int ret;

	if (is_ms_platform && country == 0 &&
	    of_find_property(dev->of_node, "qcom,param-override-seq-host-ms", NULL)) {
		ret = eusb2_repeater_read_overrides(dev, "qcom,param-override-seq-host-ms",
				&er->host_param_override_seq, &er->host_param_override_seq_cnt);
		if (!ret)
			dev_info(dev, "k618: eusb2 repeater using CN host-ms tuning (project=%u)\\n",
				 platform);
		return ret;
	}

	if (of_find_property(dev->of_node, "qcom,param-override-seq-host", NULL))
		ret = eusb2_repeater_read_overrides(dev, "qcom,param-override-seq-host",
				&er->host_param_override_seq, &er->host_param_override_seq_cnt);
	else
		ret = eusb2_repeater_read_overrides(dev, "qcom,host-param-override-seq",
				&er->host_param_override_seq, &er->host_param_override_seq_cnt);
	if (ret < 0)
		return ret;

	if (is_ms_platform && country != 0 &&
	    of_find_property(dev->of_node, "qcom,param-override-seq-host-ms", NULL)) {
		ret = eusb2_repeater_read_overrides(dev, "qcom,param-override-seq-host-ms",
				&er->host_ms_param_override_seq,
				&er->host_ms_param_override_seq_cnt);
		if (ret < 0)
			return ret;
		er->en_msflag = true;
		dev_info(dev, "k618: eusb2 repeater Global host-ms switch enabled (project=%u)\\n",
			 platform);
	}
	return 0;
}

"""

INSERTS = [
    ("drivers/power/supply/qti_battery_charger.c", "static const int battery_prop_map[BATT_PROP_MAX] = {\n",
     K618_BATT_ENUM_MAP, "before"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c", "static int eusb2_repeater_probe(struct platform_device *pdev)\n",
     K618_EUSB2_MS_HELPERS, "before"),
    ("drivers/soc/qcom/dcvs/dcvs.c", "static struct qcom_dcvs_data\t*dcvs_data;\n",
     K618_DDR_MAX_PARAM, "after"),
    ("drivers/soc/qcom/dcvs/dcvs.c", "\thw->table_len = ret;\n",
     K618_DDR_MAX_CAP, "after"),
    ("drivers/pci/controller/pci-msm.c", True, K618_BUS_RANGE, "after"),
    ("drivers/ufs/host/ufs-qcom.h", "struct ufs_qcom_host {\n", UFS_RES, "before"),
    ("drivers/ufs/host/ufs-qcom.h", re.compile(r"^struct ufs_qcom_host \{\n(?:.*\n)*?(?=^\};\n)", re.M),
     UFS_RES_MEMBER, "after"),
    ("drivers/ufs/host/ufs-qcom.c", re.compile(r"^static int ufs_qcom_pwr_change_notify\(struct ufs_hba \*hba,\n"
                                               r"(?:.*\n)*?^\}\n\n", re.M), UFS_PWR_618, "after"),
    ("drivers/ufs/host/ufs-qcom-trace.h", "#include <linux/tracepoint.h>\n",
     "/* 6.18 keeps enum ufs_trace_str_t in the UFS core's own header */\n"
     "#include \"drivers/ufs/core/ufs_trace_types.h\"\n", "after"),
    ("drivers/iommu/io-pgtable-fast.c", None, IOMMU_PAGE, "after"),
    ("drivers/iommu/qcom-io-pgtable-alloc.c", None, IOMMU_PAGE, "after"),
    ("drivers/usb/typec/ucsi/ucsi_qti_glink.c", "static const struct ucsi_operations ucsi_qti_ops = {\n",
     UCSI_SYNC, "before"),
    ("drivers/soc/qcom/minidump_memory.c", None, DMABUF_ITER, "after"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     "static struct iommu_domain *arm_smmu_domain_alloc_paging(struct device *dev)\n", SMMU_PGSIZE, "before"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c", "static struct platform_driver arm_smmu_driver;\n", SMMU_LAZY, "after"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c",
     "static void k618_addr_pool_resv_regions(struct device *dev, struct device_node *np,\n",
     K618_OF_CELLS, "before"),
    ("drivers/iommu/qcom-iommu-util.c",
     "static int of_property_walk_each_entry(struct device *dev, const char *propname,\n",
     K618_OF_CELLS, "before"),
    # 6.18 exports dma_heap_add() and its kin in a namespace of their own
    ("drivers/dma-buf/heaps/qcom_dma_heap.c", "MODULE_LICENSE(\"GPL\");\n",
     "MODULE_IMPORT_NS(\"DMA_BUF_HEAP\");\n", "after"),
    # HyperOS 4 qcom-battery string structs, callback handlers, and sysfs nodes
    ("drivers/power/supply/qti_battery_charger.c",
     "\tchar\t\t\tversion[WIRELESS_CHIP_FW_VERSION_LEN];\n};\n",
     K618_BATT_STR_STRUCTS, "after"),
    ("drivers/power/supply/qti_battery_charger.c", "\tint\t\t\tk618_panel_tries;\n",
     K618_BATT_STR_FIELDS, "after"),
    ("drivers/power/supply/qti_battery_charger.c",
     "\t\tif (len == sizeof(*wireless_chip_fw_resp_msg)) {\n"
     "\t\t\tunsigned long flags;\n\n"
     "\t\t\tspin_lock_irqsave(&k618_str_lock, flags);\n"
     "\t\t\tmemcpy(bcdev->wireless_chip_fw_version, wireless_chip_fw_resp_msg->version, WIRELESS_CHIP_FW_VERSION_LEN);\n"
     "\t\t\tspin_unlock_irqrestore(&k618_str_lock, flags);\n"
     "\t\t\tack_set = true;\n"
     "\t\t\tbreak;\n"
     "\t\t}\n",
     K618_BATT_STR_HANDLE, "after"),
    ("drivers/power/supply/qti_battery_charger.c", "static struct attribute *battery_class_attrs[] = {\n",
     FUXI_BATT_FUNCS, "before"),
    ("drivers/power/supply/qti_battery_charger.c", "\t&class_attr_pack_vendor_str.attr,\n",
     FUXI_BATT_ATTRS, "after"),
]

# OnePlus marks its changes with commented-out guards (//#ifdef OPLUS_FEATURE_X ... //#endif) that
# its build ignores. Where they only wrap OnePlus' additions they are made real again (the option
# is off, so the code is Qualcomm's); not everywhere: some wrap lines that replaced Qualcomm's
# (left commented out), others code moved into a header
RESTORE_GUARDS = [
    ("drivers/ufs/host/ufs-qcom.c", "CONFIG_OPLUS_UFS_DRIVER"),
    # the modem log buffer size comes from a OnePlus module that was not published (md_buffersize)
    ("drivers/soc/qcom/memshare/msm_memshare.c", "OPLUS_FEATURE_MDLOG_BUFFERSIZE"),
]
CMT_IF = re.compile(r"^(\s*)//\s*(#\s*if(?:n?def)?\b.*)$")
CMT_ELSE = re.compile(r"^\s*//\s*#\s*(?:else|elif)\b")
CMT_ENDIF = re.compile(r"^(\s*)//\s*(#\s*endif\b.*)$")


def restore_guards(text, rel, opt):
    out, depth = [], 0
    for line in text.split("\n"):
        m = CMT_IF.match(line)
        if m and (depth or opt in m.group(2)):
            out.append(m.group(1) + m.group(2))
            depth += 1
            continue
        if depth:
            if CMT_ELSE.match(line):
                print(f"k618_fix618: {rel}: a commented #else in OnePlus' guard, left alone", file=sys.stderr)
                return text
            m = CMT_ENDIF.match(line)
            if m:
                out.append(m.group(1) + m.group(2))
                depth -= 1
                continue
        out.append(line)
    if depth:
        print(f"k618_fix618: {rel}: OnePlus' guard not closed, left alone", file=sys.stderr)
        return text
    return "\n".join(out)


def after_last_include(text, add):
    incs = list(re.finditer(r"^#include [<\"][^\n]+\n", text, re.M))
    at = incs[-1].end() if incs else 0
    return text[:at] + add + text[at:]


def after_first_includes(text, add):
    """after the first run of #include lines (blank lines and comments between them allowed):
    a late #include may sit inside an #if, or after the code that needs what is added"""
    first = re.search(r"^#include [<\"]", text, re.M)
    if not first:
        return add + text
    at = pos = first.start()
    for line in text[first.start():].split("\n"):
        s = line.strip()
        if s.startswith("#include"):
            at = pos + len(line) + 1
        elif s and not s.startswith(("//", "/*", "*")):
            break
        pos += len(line) + 1
    return text[:at] + add + text[at:]


def fix_file(path, rel):
    text = open(path, encoding="utf-8", errors="surrogateescape").read()
    new = text
    for pat, rep in EDITS:
        new = pat.sub(rep, new)
    if "IRQCHIP_MATCH(" in new:
        new = irqchip_probe(new)
    if "hrtimer_init(" in new:
        new = hrtimer_setup_conv(new, rel)
    if "struct gpio_chip" in new or "gpio_chip." in new or "->chip.set" in new:
        new = gpio_set_int(new)
    if "struct power_supply_config" in new:
        new = psy_cfg_fwnode(new)
    if "ida_simple_get(" in new or "ida_simple_remove(" in new:
        new = re.sub(r"\bida_simple_remove\(", "ida_free(", new)
        new = re.sub(r"\bida_simple_get\(", "__k618_ida_simple_get(", new)
        if "__k618_ida_simple_get(" in new and IDA_SIMPLE not in new:
            new = after_first_includes(new, IDA_SIMPLE)
    if "__k618_nth_page(" in new:
        # after the FIRST run of #include lines, not the last one: a file whose later #include sits
        # below the code (drivers/scsi/sg.c has one at line 1648) would get the helper after its
        # own first use, and clang then reads it as an implicit function call. A copy left in the
        # wrong place by an earlier run of this script is moved (the kernel files soc-repo copies in
        # are not restored by git, so they keep what the last run wrote).
        if NTH in new and new.index(NTH) > new.index("__k618_nth_page("):
            new = new.replace("/* 6.18 has no nth_page(): the memmap is contiguous */\n" + NTH, "")
            new = new.replace(NTH, "")
        if NTH not in new:
            new = after_first_includes(new, "/* 6.18 has no nth_page(): the memmap is contiguous */\n" + NTH)
    for end, opt in RESTORE_GUARDS:
        if rel.endswith(end):
            new = restore_guards(new, rel, opt)
    for end, pat, rep in FILE_EDITS:
        if rel.endswith(end):
            new = pat.sub(rep, new)
    for end, anchor, add, where in INSERTS:
        if not rel.endswith(end) or add in new:
            continue
        if anchor is None:
            new = after_first_includes(new, add)
        elif anchor is True:
            # after every #include of the file: for an addition that uses what a late include
            # declares (pci-msm.c includes linux/of.h well below the first run)
            new = after_last_include(new, add)
        elif isinstance(anchor, re.Pattern):
            m = anchor.search(new)
            if m:
                new = new[:m.end()] + add + new[m.end():]
            else:
                print(f"k618_fix618: {rel}: pattern not found: {anchor.pattern[:40]!r}", file=sys.stderr)
        elif anchor in new:
            i = new.index(anchor)
            at = i + len(anchor) if where == "after" else i
            new = new[:at] + add + new[at:]
        else:
            print(f"k618_fix618: {rel}: anchor not found: {anchor.strip()!r}", file=sys.stderr)
    if new != text:
        open(path, "w", encoding="utf-8", errors="surrogateescape", newline="").write(new)
        return True
    return False


K618_HAPTICS_HWID = """/*
 * k618: Xiaomi SM8550 haptics driver ported from fuxi-t-oss with runtime hwid.project dispatch
 * (1=nuwa, 2=fuxi, 4=socrates) and boot-time XBL f0 sanity protection (QCOM_HAPTIC_F0_PROTECT).
 */
#ifndef QCOM_HAPTIC_F0_PROTECT
#define QCOM_HAPTIC_F0_PROTECT 1
#endif

static u32 k618_haptics_project(void)
{
	static u32 cached = U32_MAX;
	struct device_node *chosen;
	const char *args, *p;

	if (cached != U32_MAX)
		return cached;
	cached = 0;
	chosen = of_find_node_by_path("/chosen");
	if (!chosen)
		return 0;
	if (!of_property_read_string(chosen, "bootargs", &args)) {
		p = strstr(args, "hwid.project=");
		if (p)
			cached = (u32)simple_strtoul(p + 13, NULL, 0);
	}
	of_node_put(chosen);
	return cached;
}

static inline bool k618_haptics_has_wls_backcharge(void)
{
	u32 p = k618_haptics_project();

	return p == 1 || p == 2 || p == 5;
}

static inline bool k618_haptics_is_nuwa(void)
{
	return k618_haptics_project() == 1;
}

static inline bool k618_haptics_is_fuxi_or_socrates(void)
{
	u32 p = k618_haptics_project();

	return p == 2 || p == 4;
}

static inline bool k618_haptics_needs_stop_delay(void)
{
	u32 p = k618_haptics_project();

	return p == 1 || p == 2 || p == 4;
}

"""


def port_mi_haptics(soc):
    """Replace OnePlus SM8850 qcom-hv-haptics.c with Xiaomi SM8550 (fuxi-t-oss) ported to 6.18."""
    dst = os.path.join(soc, "drivers/input/misc/qcom-hv-haptics.c")
    src = os.path.normpath(os.path.join(soc, "..", "src/fuxi/drivers/input/misc/qcom-hv-haptics.c"))
    if not (os.path.isfile(dst) and os.path.isfile(src)):
        return False
    cur = open(dst, encoding="utf-8", errors="surrogateescape").read()
    if "k618_haptics_project" in cur:
        return False
    text = open(src, encoding="utf-8", errors="surrogateescape").read()
    text = text.replace(
        "#include <linux/uaccess.h>\n",
        "#include <linux/uaccess.h>\n#include <linux/vmalloc.h>\n",
        1,
    )
    text = text.replace("#define CREATE_TRACE_POINTS\n", K618_HAPTICS_HWID + "#define CREATE_TRACE_POINTS\n", 1)
    # 6.4+ const class/class_attribute signatures
    text = re.sub(r"(?<!const )\bstruct class \*c,", "const struct class *c,", text)
    text = re.sub(r"(?<!const )\bstruct class_attribute \*attr", "const struct class_attribute *attr", text)
    # Convert parenthesized hrtimer_init that generic sweep cannot match
    text = text.replace(
        "\thrtimer_init(&(g_mhaptic.delay_off_timer), CLOCK_MONOTONIC, HRTIMER_MODE_REL);\n"
        "\tg_mhaptic.delay_off_timer.function = haptics_disable_fifo_delay_timer;\n",
        "\thrtimer_setup(&g_mhaptic.delay_off_timer, haptics_disable_fifo_delay_timer,\n"
        "\t\t\tCLOCK_MONOTONIC, HRTIMER_MODE_REL);\n",
        1,
    )
    # Runtime hwid.project dispatch replacing compile-time CONFIG_TARGET_PRODUCT_* macros
    text = text.replace(
        "#if defined(CONFIG_TARGET_PRODUCT_NUWA) || defined(CONFIG_TARGET_PRODUCT_FUXI)\n"
        "\tstruct power_supply\t\t*wls_psy;\n"
        "#endif\n",
        "\tstruct power_supply\t\t*wls_psy;\n",
        1,
    )
    text = text.replace(
        "#if defined(CONFIG_TARGET_PRODUCT_NUWA) || defined(CONFIG_TARGET_PRODUCT_FUXI)\n"
        "static bool get_wls_backcharge_enable(struct haptics_chip *chip) {\n"
        "\tint rc;\n"
        "\tunion power_supply_propval val;\n",
        "static bool get_wls_backcharge_enable(struct haptics_chip *chip) {\n"
        "\tint rc;\n"
        "\tunion power_supply_propval val;\n\n"
        "\tif (!k618_haptics_has_wls_backcharge())\n"
        "\t\treturn false;\n",
        1,
    )
    text = text.replace(
        "\tdev_err(chip->dev, \"Couldn't get wls_backcharge_enable, wsl_psy is null!\");\n"
        "\treturn false;\n}\n#endif\n",
        "\tdev_err(chip->dev, \"Couldn't get wls_backcharge_enable, wsl_psy is null!\");\n"
        "\treturn false;\n}\n",
        1,
    )
    text = re.sub(
        r"#if defined\(CONFIG_TARGET_PRODUCT_NUWA\) \|\| defined\(CONFIG_TARGET_PRODUCT_FUXI\)\n"
        r"(\tif \(get_wls_backcharge_enable\(chip\)\) \{\n(?:.*\n){1,4}\t\}\n)"
        r"#endif\n",
        r"\1",
        text,
    )
    text = text.replace(
        "#ifdef CONFIG_TARGET_PRODUCT_FUXI\n"
        "\tchip->custom_effect->vmax_mv = 7200;\n"
        "#elif defined(CONFIG_TARGET_PRODUCT_NUWA)\n"
        "\tchip->custom_effect->vmax_mv = 8000;\n"
        "#elif defined(CONFIG_TARGET_PRODUCT_SOCRATES)\n"
        "\tchip->custom_effect->vmax_mv = 7800;\n"
        "#else\n"
        "\tchip->custom_effect->vmax_mv = chip->config.vmax_mv;\n"
        "#endif\n",
        "\tswitch (k618_haptics_project()) {\n"
        "\tcase 2: /* fuxi */\n"
        "\t\tchip->custom_effect->vmax_mv = 7200;\n"
        "\t\tbreak;\n"
        "\tcase 1: /* nuwa */\n"
        "\t\tchip->custom_effect->vmax_mv = 8000;\n"
        "\t\tbreak;\n"
        "\tcase 4: /* socrates */\n"
        "\t\tchip->custom_effect->vmax_mv = 7800;\n"
        "\t\tbreak;\n"
        "\tdefault:\n"
        "\t\tchip->custom_effect->vmax_mv = chip->config.vmax_mv;\n"
        "\t\tbreak;\n"
        "\t}\n",
        1,
    )
    text = text.replace(
        "#if (defined CONFIG_TARGET_PRODUCT_FUXI) || (defined CONFIG_TARGET_PRODUCT_NUWA) || (defined CONFIG_TARGET_PRODUCT_SOCRATES)\n"
        "#define FIFO_PLAY_STOP_DELAY 9\n"
        "\t\tmsleep(FIFO_PLAY_STOP_DELAY);\n"
        "\t\tdev_info(chip->dev, \"fifo play stop delay %d ms\\n\", FIFO_PLAY_STOP_DELAY);\n"
        "#endif\n",
        "\t\tif (k618_haptics_needs_stop_delay()) {\n"
        "\t\t\tmsleep(9);\n"
        "\t\t\tdev_dbg(chip->dev, \"fifo play stop delay 9 ms\\n\");\n"
        "\t\t}\n",
        1,
    )
    text = text.replace(
        "#ifdef CONFIG_TARGET_PRODUCT_NUWA\n"
        "#define LRA_CALIBRATION_VMAX_HDRM_MV\t1000\n"
        "#else\n"
        "#define LRA_CALIBRATION_VMAX_HDRM_MV\t500\n"
        "#endif\n",
        "#define LRA_CALIBRATION_VMAX_HDRM_MV (k618_haptics_is_nuwa() ? 1000 : 500)\n",
        1,
    )
    text = text.replace(
        "#if (defined CONFIG_TARGET_PRODUCT_SOCRATES) || (defined CONFIG_TARGET_PRODUCT_FUXI)\n"
        "\trc = haptics_config_openloop_lra_period(chip,5714);\n"
        "#else\n"
        "\trc = haptics_config_openloop_lra_period(chip, chip->config.t_lra_us);\n"
        "#endif\n",
        "\trc = haptics_config_openloop_lra_period(chip,\n"
        "\t\t\tk618_haptics_is_fuxi_or_socrates() ? 5714 : chip->config.t_lra_us);\n",
        1,
    )
    text = text.replace(
        "\t\tif (rc < 0) {\n"
        "\t\t\tdev_err(chip->dev, \"stop FIFO playing failed, rc=%d\\n\");\n",
        "\t\tif (rc < 0) {\n"
        "\t\t\tdev_err(chip->dev, \"stop FIFO playing failed, rc=%d\\n\", rc);\n",
        1,
    )
    text = text.replace(
        "\tif (chip->pbs_node)\n"
        "\t\tof_node_put(chip->pbs_node);\n\n"
        "\tunregister_hboost_event_notifier(&chip->hboost_nb);\n",
        "\thrtimer_cancel(&g_mhaptic.delay_off_timer);\n"
        "\thrtimer_cancel(&chip->hbst_off_timer);\n"
        "\tif (chip->wls_psy) {\n"
        "\t\tpower_supply_put(chip->wls_psy);\n"
        "\t\tchip->wls_psy = NULL;\n"
        "\t}\n"
        "\tif (chip->pbs_node)\n"
        "\t\tof_node_put(chip->pbs_node);\n\n"
        "\tunregister_hboost_event_notifier(&chip->hboost_nb);\n",
        1,
    )
    text = text.replace(
        "#if (defined CONFIG_TARGET_PRODUCT_SOCRATES) || (defined CONFIG_TARGET_PRODUCT_FUXI)\n"
        "\trc = haptics_set_vmax_mv(chip, 1400);\n"
        "#else\n"
        "\trc = haptics_set_vmax_mv(chip, vmax_mv);\n"
        "#endif\n",
        "\trc = haptics_set_vmax_mv(chip,\n"
        "\t\t\tk618_haptics_is_fuxi_or_socrates() ? 1400 : vmax_mv);\n",
        1,
    )
    text = text.replace(
        "#ifdef CONFIG_TARGET_PRODUCT_NUWA\n"
        "\trc = haptics_set_vmax_headroom_mv(chip, LRA_CALIBRATION_VMAX_HDRM_MV);\n"
        "\tif (rc < 0)\n"
        "\t\tdev_err(chip->dev, \"config VMAX_HDRM failed, rc=%d\\n\", rc);\n"
        "#endif\n",
        "\tif (k618_haptics_is_nuwa()) {\n"
        "\t\trc = haptics_set_vmax_headroom_mv(chip, LRA_CALIBRATION_VMAX_HDRM_MV);\n"
        "\t\tif (rc < 0)\n"
        "\t\t\tdev_err(chip->dev, \"config VMAX_HDRM failed, rc=%d\\n\", rc);\n"
        "\t}\n",
        1,
    )
    # Remove stale duplicate qcom,effect-id read in haptics_parse_per_effect_dt() (both callers
    # already read effect-id / primitive-id, so keeping it breaks every primitive_* DT child).
    text = text.replace(
        "\trc = of_property_read_u32(node, \"qcom,effect-id\", &effect->id);\n"
        "\tif (rc < 0) {\n"
        "\t\tdev_err(chip->dev, \"read qcom,effect-id failed, rc=%d\\n\",\n"
        "\t\t\t\trc);\n"
        "\t\treturn rc;\n"
        "\t}\n\n",
        "",
        1,
    )
    # Fix missing format argument in probe/parse error logs and 6.10+ void platform_driver.remove
    text = text.replace(
        "dev_err(chip->dev, \"parse primitive %d failed, rc=%d\\n\",\n\t\t\t\t\ti);",
        "dev_err(chip->dev, \"parse primitive %d failed, rc=%d\\n\",\n\t\t\t\t\ti, rc);",
        1,
    )
    text = text.replace(
        "dev_err(chip->dev, \"parse effect %d failed, rc=%d\\n\",\n\t\t\t\t\ti);",
        "dev_err(chip->dev, \"parse effect %d failed, rc=%d\\n\",\n\t\t\t\t\ti, rc);",
        1,
    )
    text = text.replace(
        "dev_err(chip->dev, \"register hap_class failed, rc=%d\\n\");",
        "dev_err(chip->dev, \"register hap_class failed, rc=%d\\n\", rc);",
        1,
    )
    text = text.replace(
        "static int haptics_remove(struct platform_device *pdev)\n",
        "static void haptics_remove(struct platform_device *pdev)\n",
        1,
    )
    text = text.replace(
        "\tdev_set_drvdata(chip->dev, NULL);\n\n\treturn 0;\n}\n",
        "\tdev_set_drvdata(chip->dev, NULL);\n}\n",
        1,
    )
    open(dst, "w", encoding="utf-8", errors="surrogateescape", newline="").write(text)
    return True


def sync_ufs_mi(soc):
    """Keep soc/drivers/ufs/host/ufs-qcom-mi.c synced with kernel-6.18/k618_ufs_mi.c."""
    dst = os.path.join(soc, "drivers/ufs/host/ufs-qcom-mi.c")
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "k618_ufs_mi.c")
    if not (os.path.isfile(dst) and os.path.isfile(src)):
        return False
    want = open(src, encoding="utf-8", errors="surrogateescape").read()
    cur = open(dst, encoding="utf-8", errors="surrogateescape").read()
    if cur == want:
        return False
    open(dst, "w", encoding="utf-8", errors="surrogateescape", newline="").write(want)
    return True


SOC_REQUIRED_STATE = [
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c", "dev->driver == &arm_smmu_driver.driver"),
    ("drivers/iommu/arm/arm-smmu/arm-smmu.c", "k618_of_cells(np, \"#address-cells\", 1)"),
    ("drivers/iommu/qcom-iommu-util.c", "k618_of_cells(np, \"#address-cells\", 1)"),
    ("drivers/power/supply/qti_battery_charger.c", "static DEFINE_SPINLOCK(k618_str_lock);"),
    ("drivers/power/supply/qti_battery_charger.c", "k618_battery_class_ultra_groups"),
    ("drivers/power/supply/qti_battery_charger.c", "msleep_interruptible(200)"),
    ("drivers/power/supply/qti_battery_charger.c", "new_len > 256U * MAX_STR_LEN"),
    ("drivers/clk/qcom/gdsc-regulator.c", "strcmp(sc->rdesc.name, \"disp_cc_mdss_core_gdsc\")"),
    ("drivers/soc/qcom/qbt_handler.c", "of_parse_phandle_with_args"),
    ("drivers/soc/qcom/memory_dump_v2.c", "rmem->size > used_size ? rmem->size - used_size : 0"),
    ("drivers/pci/controller/pci-msm.c", "if (k618_small_dbi(dev) && num_buses > 2)"),
    ("drivers/input/misc/qcom-hv-haptics.c", "hrtimer_cancel(&g_mhaptic.delay_off_timer);"),
    ("drivers/soc/qcom/qcom_cpuss_sleep_stats.c", "scm io_readl %pa failed: %d"),
    ("drivers/usb/repeater/repeater-qti-pmic-eusb2.c", "k618_eusb2_read_host_overrides"),
]


def main(argv):
    soc = argv[1].rstrip("/")
    changed = []
    if port_mi_haptics(soc):
        changed.append("drivers/input/misc/qcom-hv-haptics.c (ported from fuxi)")
    if sync_ufs_mi(soc):
        changed.append("drivers/ufs/host/ufs-qcom-mi.c (synced from k618_ufs_mi.c)")
    for dp, _dn, fns in os.walk(soc):
        if "/.git" in dp or dp.endswith("/gen"):
            continue
        for fn in fns:
            p = os.path.join(dp, fn)
            # (soc-repo has links into trees that are not part of it: left alone)
            if fn.endswith((".c", ".h")) and os.path.isfile(p) and not os.path.islink(p):
                rel = os.path.relpath(p, soc)
                if fix_file(p, rel):
                    changed.append(rel)
    print(f"k618_fix618: {len(changed)} files changed")
    for c in changed[:40]:
        print("  ", c)
    # Assert final state when running on the SoC tree so silent regex misses fail the build.
    if os.path.isfile(os.path.join(soc, "drivers/power/supply/qti_battery_charger.c")):
        bad = 0
        for rel, needle in SOC_REQUIRED_STATE:
            p = os.path.join(soc, rel)
            if not os.path.isfile(p):
                print(f"k618_fix618: ASSERT FAIL missing {rel}", file=sys.stderr)
                bad += 1
                continue
            text = open(p, encoding="utf-8", errors="surrogateescape").read()
            if needle not in text:
                print(f"k618_fix618: ASSERT FAIL {rel} missing {needle!r}", file=sys.stderr)
                bad += 1
        if bad:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
