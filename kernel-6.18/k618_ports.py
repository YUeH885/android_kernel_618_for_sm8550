#!/usr/bin/env python3
"""Apply required ACK 6.18 boot-adaptation edits to <common> (idempotent)."""

import os
import sys

CHANGES = []


def change(name, edits):
    CHANGES.append((name, edits))


# Unpack the built-in module-layer initramfs after the bootloader-provided ramdisks
# (vendor_boot, init_boot, or recovery) so our 6.18 modules and load lists override stock 5.15 ones
# without replacing device-specific init or fstab.
change("initramfs_last", [
    ("init/initramfs.c", """static void __init do_populate_rootfs(void *unused, async_cookie_t cookie)
{
\t/* Load the built in initramfs */
\tchar *err = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\tif (err)
\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */

\tif (!initrd_start || IS_ENABLED(CONFIG_INITRAMFS_FORCE))
\t\tgoto done;
""",
     """static void __init do_populate_rootfs(void *unused, async_cookie_t cookie)
{
\tchar *err;

\t/*
\t * k618 initramfs_last: the built-in initramfs goes on after the ramdisk the bootloader passes
\t * (the device's own vendor_boot and init_boot: its fstab, its init, its recovery), so that
\t * what it carries -- our modules and their lists -- wins where both have a file. With no
\t * ramdisk passed, or with INITRAMFS_FORCE, it is the only one.
\t */
\tif (!initrd_start || IS_ENABLED(CONFIG_INITRAMFS_FORCE)) {
\t\terr = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\t\tif (err)
\t\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */
\t\tgoto done;
\t}
""", 1),
    ("init/initramfs.c", """\t\tprintk(KERN_EMERG "Initramfs unpacking failed: %s\\n", err);
#endif
\t}

done:
""",
     """\t\tprintk(KERN_EMERG "Initramfs unpacking failed: %s\\n", err);
#endif
\t}

\t/* k618 initramfs_last: and the built-in one over it */
\terr = unpack_to_rootfs(__initramfs_start, __initramfs_size);
\tif (err)
\t\tpanic_show_mem("%s", err); /* Failed to decompress INTERNAL initramfs */

done:
""", 1),
])


# SM8550 (kalama) exposes EPSS registers under /soc/qcom,cpufreq-hw without a /soc/walt child
# node. The 6.18 sched-walt module blocks in walt_init_cycle_counter() until /soc/walt populates
# a qcom,epss device, so synthesize /soc/walt/qcom,walt-epss from /soc/qcom,cpufreq-hw before
# sysfs and platform population while keeping struct device_node and KMI CRCs unchanged.
change("walt_epss_dt", [
    ("drivers/of/base.c", """void __init of_core_init(void)
{
\tstruct device_node *np;

\tof_platform_register_reconfig_notifier();
""",
     """static void __init k618_add_walt_epss_node(void)
{
\tstatic const __be32 one_cell = cpu_to_be32(1);
\tstatic const char compat_str[] = "qcom,epss";
\tstatic const char status_str[] = "okay";
\tstatic const char walt_name[] = "walt";
\tstatic const char epss_name[] = "qcom,walt-epss";
\tstatic const char empty_val[] = "";
\tstruct device_node *soc, *cpufreq, *walt, *epss;
\tstruct property *reg_src, *addr_src, *size_src;
\tstruct property *p_wname, *p_ac, *p_sc, *p_ranges;
\tstruct property *p_ename, *p_compat, *p_reg, *p_status;
\tunsigned long flags;
\tvoid *reg_val;

\tif (!of_root)
\t\treturn;
\twalt = of_find_node_by_path("/soc/walt");
\tif (walt) {
\t\tof_node_put(walt);
\t\treturn;
\t}
\tsoc = of_find_node_by_path("/soc");
\tif (!soc)
\t\treturn;
\tcpufreq = of_get_compatible_child(soc, "qcom,cpufreq-epss");
\tif (!cpufreq) {
\t\tof_node_put(soc);
\t\treturn;
\t}
\treg_src = of_find_property(cpufreq, "reg", NULL);
\tif (!reg_src || !reg_src->value || !reg_src->length) {
\t\tof_node_put(cpufreq);
\t\tof_node_put(soc);
\t\treturn;
\t}
\taddr_src = of_find_property(soc, "#address-cells", NULL);
\tsize_src = of_find_property(soc, "#size-cells", NULL);

\twalt = kzalloc(sizeof(*walt), GFP_KERNEL);
\tepss = kzalloc(sizeof(*epss), GFP_KERNEL);
\tp_wname = kzalloc(sizeof(*p_wname), GFP_KERNEL);
\tp_ac = kzalloc(sizeof(*p_ac), GFP_KERNEL);
\tp_sc = kzalloc(sizeof(*p_sc), GFP_KERNEL);
\tp_ranges = kzalloc(sizeof(*p_ranges), GFP_KERNEL);
\tp_ename = kzalloc(sizeof(*p_ename), GFP_KERNEL);
\tp_compat = kzalloc(sizeof(*p_compat), GFP_KERNEL);
\tp_reg = kzalloc(sizeof(*p_reg), GFP_KERNEL);
\tp_status = kzalloc(sizeof(*p_status), GFP_KERNEL);
\treg_val = kmemdup(reg_src->value, reg_src->length, GFP_KERNEL);
\tif (!walt || !epss || !p_wname || !p_ac || !p_sc || !p_ranges ||
\t    !p_ename || !p_compat || !p_reg || !p_status || !reg_val) {
\t\tkfree(reg_val);
\t\tkfree(p_status);
\t\tkfree(p_reg);
\t\tkfree(p_compat);
\t\tkfree(p_ename);
\t\tkfree(p_ranges);
\t\tkfree(p_sc);
\t\tkfree(p_ac);
\t\tkfree(p_wname);
\t\tkfree(epss);
\t\tkfree(walt);
\t\tof_node_put(cpufreq);
\t\tof_node_put(soc);
\t\treturn;
\t}

\t/* /soc/walt has no compatible so default platform populate leaves it for sched-walt */
\tof_node_init(walt);
\twalt->name = walt_name;
\twalt->full_name = walt_name;
\twalt->parent = soc;

\tp_wname->name = "name";
\tp_wname->length = sizeof(walt_name);
\tp_wname->value = (void *)walt_name;

\tp_ac->name = "#address-cells";
\tp_ac->length = addr_src ? addr_src->length : sizeof(one_cell);
\tp_ac->value = addr_src ? addr_src->value : (void *)&one_cell;

\tp_sc->name = "#size-cells";
\tp_sc->length = size_src ? size_src->length : sizeof(one_cell);
\tp_sc->value = size_src ? size_src->value : (void *)&one_cell;

\tp_ranges->name = "ranges";
\tp_ranges->length = 0;
\tp_ranges->value = (void *)empty_val;

\tp_wname->next = p_ac;
\tp_ac->next = p_sc;
\tp_sc->next = p_ranges;
\twalt->properties = p_wname;

\tof_node_init(epss);
\tepss->name = epss_name;
\tepss->full_name = epss_name;
\tepss->parent = walt;

\tp_ename->name = "name";
\tp_ename->length = sizeof(epss_name);
\tp_ename->value = (void *)epss_name;

\tp_compat->name = "compatible";
\tp_compat->length = sizeof(compat_str);
\tp_compat->value = (void *)compat_str;

\tp_reg->name = "reg";
\tp_reg->length = reg_src->length;
\tp_reg->value = reg_val;

\tp_status->name = "status";
\tp_status->length = sizeof(status_str);
\tp_status->value = (void *)status_str;

\tp_ename->next = p_compat;
\tp_compat->next = p_reg;
\tp_reg->next = p_status;
\tepss->properties = p_ename;

\twalt->child = epss;
\traw_spin_lock_irqsave(&devtree_lock, flags);
\twalt->sibling = soc->child;
\tsoc->child = walt;
\traw_spin_unlock_irqrestore(&devtree_lock, flags);

\tpr_info("k618 walt_epss_dt: added /soc/walt/qcom,walt-epss (%d bytes reg)\\n",
\t\treg_src->length);
\tof_node_put(cpufreq);
\tof_node_put(soc);
}

void __init of_core_init(void)
{
\tstruct device_node *np;

\tk618_add_walt_epss_node();
\tof_platform_register_reconfig_notifier();
""", 1),
])


# SM8550's bootloader passes qcom_geni_serial.con_enabled=0 and relies on qcom_geni_serial
# still binding a9c000.qcom,qup_uart (qcom,geni-debug-uart) with sleep pinctrl so fw_devlink
# triggers sync_state() on GCC and all five NOC interconnect providers (releasing boot-time
# INT_MAX DDR/NOC votes and unused bi_tcxo clocks for DDR LPM and CXSD/AOSD deep sleep).
change("qcom_geni_con_enabled", [
    ("drivers/tty/serial/qcom_geni_serial.c", """#include <linux/pm_runtime.h>
#include <linux/pm_wakeirq.h>
""",
     """#include <linux/pinctrl/consumer.h>
#include <linux/pm_runtime.h>
#include <linux/pm_wakeirq.h>

/* k618 qcom_geni_con_enabled: honor bootloader qcom_geni_serial.con_enabled=0 */
static bool con_enabled;
module_param(con_enabled, bool, 0644);
""", 1),
    ("drivers/tty/serial/qcom_geni_serial.c", """\tuport = &port->uport;
\t/* Don't allow 2 drivers to access the same port */
\tif (uport->private_data)
\t\treturn -ENODEV;
""",
     """\tuport = &port->uport;
\t/* Don't allow 2 drivers to access the same port */
\tif (uport->private_data)
\t\treturn -ENODEV;

\tif (data->console && !con_enabled) {
\t\tdev_info(&pdev->dev, "console disabled; binding for sync_state\\n");
\t\tret = pinctrl_pm_select_sleep_state(&pdev->dev);
\t\tif (ret)
\t\t\tdev_warn(&pdev->dev, "failed to select sleep pinctrl: %d\\n", ret);
\t\tport->dev_data = data;
\t\tplatform_set_drvdata(pdev, port);
\t\treturn 0;
\t}
""", 1),
    ("drivers/tty/serial/qcom_geni_serial.c", """static void qcom_geni_serial_remove(struct platform_device *pdev)
{
\tstruct qcom_geni_serial_port *port = platform_get_drvdata(pdev);
\tstruct uart_port *uport = &port->uport;
\tstruct uart_driver *drv = port->private_data.drv;

\tdev_pm_clear_wake_irq(&pdev->dev);
""",
     """static void qcom_geni_serial_remove(struct platform_device *pdev)
{
\tstruct qcom_geni_serial_port *port = platform_get_drvdata(pdev);
\tstruct uart_port *uport = &port->uport;
\tstruct uart_driver *drv = port->private_data.drv;

\tif (!uport->private_data)
\t\treturn;

\tdev_pm_clear_wake_irq(&pdev->dev);
""", 1),
    ("drivers/tty/serial/qcom_geni_serial.c", """static int qcom_geni_serial_suspend(struct device *dev)
{
\tstruct qcom_geni_serial_port *port = dev_get_drvdata(dev);
\tstruct uart_port *uport = &port->uport;
\tstruct qcom_geni_private_data *private_data = uport->private_data;

\t/*
""",
     """static int qcom_geni_serial_suspend(struct device *dev)
{
\tstruct qcom_geni_serial_port *port = dev_get_drvdata(dev);
\tstruct uart_port *uport = &port->uport;
\tstruct qcom_geni_private_data *private_data = uport->private_data;

\tif (!private_data)
\t\treturn 0;

\t/*
""", 1),
    ("drivers/tty/serial/qcom_geni_serial.c", """static int qcom_geni_serial_resume(struct device *dev)
{
\tint ret;
\tstruct qcom_geni_serial_port *port = dev_get_drvdata(dev);
\tstruct uart_port *uport = &port->uport;
\tstruct qcom_geni_private_data *private_data = uport->private_data;

\tret = uart_resume_port(private_data->drv, uport);
""",
     """static int qcom_geni_serial_resume(struct device *dev)
{
\tint ret;
\tstruct qcom_geni_serial_port *port = dev_get_drvdata(dev);
\tstruct uart_port *uport = &port->uport;
\tstruct qcom_geni_private_data *private_data = uport->private_data;

\tif (!private_data)
\t\treturn 0;

\tret = uart_resume_port(private_data->drv, uport);
""", 1),
])


# Reuse persistent per-CPU zstd cctx/dctx workspaces instead of reinitializing twice per request
# (avoiding per-page hash/chain table zeroing), and use level -1 (ZSTD_fast, uncompressed literals)
# on single-page (<= PAGE_SIZE) requests for ~1.8x faster compression and ~1.6x faster decompression
# with ~3.3x ratio on real 4 KiB anonymous pages.
change("zstd_page_fast", [
    ("crypto/zstd.c", """#define ZSTD_DEF_LEVEL\t\t3
#define ZSTD_MAX_WINDOWLOG\t18
#define ZSTD_MAX_SIZE\t\tBIT(ZSTD_MAX_WINDOWLOG)

struct zstd_ctx {
\tzstd_cctx *cctx;
\tzstd_dctx *dctx;
\tsize_t wksp_size;
\tzstd_parameters params;
\tu8 wksp[] __aligned(8);
};

static DEFINE_MUTEX(zstd_stream_lock);

static void *zstd_alloc_stream(void)
{
\tzstd_parameters params;
\tstruct zstd_ctx *ctx;
\tsize_t wksp_size;

\tparams = zstd_get_params(ZSTD_DEF_LEVEL, ZSTD_MAX_SIZE);

\twksp_size = max_t(size_t,
\t\t\t  zstd_cstream_workspace_bound(&params.cParams),
\t\t\t  zstd_dstream_workspace_bound(ZSTD_MAX_SIZE));
\tif (!wksp_size)
\t\treturn ERR_PTR(-EINVAL);

\tctx = kvmalloc(sizeof(*ctx) + wksp_size, GFP_KERNEL);
\tif (!ctx)
\t\treturn ERR_PTR(-ENOMEM);

\tctx->params = params;
\tctx->wksp_size = wksp_size;

\treturn ctx;
}

static void zstd_free_stream(void *ctx)
{
\tkvfree(ctx);
}""",
     """#define ZSTD_DEF_LEVEL\t\t3
#define ZSTD_PAGE_LEVEL\t\t-1
#define ZSTD_MAX_WINDOWLOG\t18
#define ZSTD_MAX_SIZE\t\tBIT(ZSTD_MAX_WINDOWLOG)

struct zstd_ctx {
\tzstd_cctx *cctx;
\tzstd_dctx *dctx;
\tvoid *cwksp;
\tvoid *dwksp;
\tsize_t cwksp_size;
\tsize_t dwksp_size;
\tzstd_parameters params;
\tzstd_parameters page_params;
};

static DEFINE_MUTEX(zstd_stream_lock);

static void *zstd_alloc_stream(void)
{
\tzstd_parameters params, page_params;
\tsize_t cwksp_size, dwksp_size;
\tstruct zstd_ctx *ctx;

\tparams = zstd_get_params(ZSTD_DEF_LEVEL, ZSTD_MAX_SIZE);
\tpage_params = zstd_get_params(ZSTD_PAGE_LEVEL, PAGE_SIZE);

\tcwksp_size = max_t(size_t,
\t\t\t   zstd_cstream_workspace_bound(&params.cParams),
\t\t\t   zstd_cctx_workspace_bound(&page_params.cParams));
\tdwksp_size = zstd_dstream_workspace_bound(ZSTD_MAX_SIZE);
\tif (!cwksp_size || !dwksp_size)
\t\treturn ERR_PTR(-EINVAL);

\tctx = kzalloc(sizeof(*ctx), GFP_KERNEL);
\tif (!ctx)
\t\treturn ERR_PTR(-ENOMEM);

\t/* Separate cctx/dctx workspaces let compress and decompress stay persistent across calls. */
\tctx->cwksp = kvmalloc(cwksp_size, GFP_KERNEL);
\tctx->dwksp = kvmalloc(dwksp_size, GFP_KERNEL);
\tif (!ctx->cwksp || !ctx->dwksp) {
\t\tkvfree(ctx->dwksp);
\t\tkvfree(ctx->cwksp);
\t\tkfree(ctx);
\t\treturn ERR_PTR(-ENOMEM);
\t}

\tctx->cctx = zstd_init_cctx(ctx->cwksp, cwksp_size);
\tctx->dctx = zstd_init_dctx(ctx->dwksp, dwksp_size);
\tif (!ctx->cctx || !ctx->dctx) {
\t\tkvfree(ctx->dwksp);
\t\tkvfree(ctx->cwksp);
\t\tkfree(ctx);
\t\treturn ERR_PTR(-EINVAL);
\t}

\tctx->params = params;
\tctx->page_params = page_params;
\tctx->cwksp_size = cwksp_size;
\tctx->dwksp_size = dwksp_size;

\treturn ctx;
}

static void zstd_free_stream(void *p)
{
\tstruct zstd_ctx *ctx = p;

\tkvfree(ctx->dwksp);
\tkvfree(ctx->cwksp);
\tkfree(ctx);
}""", 1),
    ("crypto/zstd.c", """static int zstd_compress_one(struct acomp_req *req, struct zstd_ctx *ctx,
\t\t\t     const void *src, void *dst, unsigned int *dlen)
{
\tsize_t out_len;

\tctx->cctx = zstd_init_cctx(ctx->wksp, ctx->wksp_size);
\tif (!ctx->cctx)
\t\treturn -EINVAL;

\tout_len = zstd_compress_cctx(ctx->cctx, dst, req->dlen, src, req->slen,
\t\t\t\t     &ctx->params);
\tif (zstd_is_error(out_len))
\t\treturn -EINVAL;

\t*dlen = out_len;

\treturn 0;
}

static int zstd_compress(struct acomp_req *req)
{
\tstruct crypto_acomp_stream *s;
\tunsigned int pos, scur, dcur;
\tunsigned int total_out = 0;
\tbool data_available = true;
\tzstd_out_buffer outbuf;
\tstruct acomp_walk walk;
\tzstd_in_buffer inbuf;
\tstruct zstd_ctx *ctx;
\tsize_t pending_bytes;
\tsize_t num_bytes;
\tint ret;

\ts = crypto_acomp_lock_stream_bh(&zstd_streams);
\tctx = s->ctx;

\tret = acomp_walk_virt(&walk, req, true);
\tif (ret)
\t\tgoto out;

\tctx->cctx = zstd_init_cstream(&ctx->params, 0, ctx->wksp, ctx->wksp_size);
\tif (!ctx->cctx) {
\t\tret = -EINVAL;
\t\tgoto out;
\t}

\tdo {
\t\tdcur = acomp_walk_next_dst(&walk);
\t\tif (!dcur) {
\t\t\tret = -ENOSPC;
\t\t\tgoto out;
\t\t}

\t\toutbuf.pos = 0;
\t\toutbuf.dst = (u8 *)walk.dst.virt.addr;
\t\toutbuf.size = dcur;

\t\tdo {
\t\t\tscur = acomp_walk_next_src(&walk);
\t\t\tif (dcur == req->dlen && scur == req->slen) {
\t\t\t\tret = zstd_compress_one(req, ctx, walk.src.virt.addr,
\t\t\t\t\t\t\twalk.dst.virt.addr, &total_out);
\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\tgoto out;
\t\t\t}

\t\t\tif (scur) {""",
     """static int zstd_compress_one(struct acomp_req *req, struct zstd_ctx *ctx,
\t\t\t     const void *src, void *dst, unsigned int *dlen)
{
\tconst zstd_parameters *params;
\tsize_t out_len;

\tparams = (req->slen <= PAGE_SIZE) ? &ctx->page_params : &ctx->params;
\tout_len = zstd_compress_cctx(ctx->cctx, dst, req->dlen, src, req->slen,
\t\t\t\t     params);
\tif (zstd_is_error(out_len))
\t\treturn -EINVAL;

\t*dlen = out_len;

\treturn 0;
}

static int zstd_compress(struct acomp_req *req)
{
\tstruct crypto_acomp_stream *s;
\tunsigned int pos, scur, dcur;
\tunsigned int total_out = 0;
\tbool data_available = true;
\tbool stream_init = false;
\tzstd_out_buffer outbuf;
\tstruct acomp_walk walk;
\tzstd_in_buffer inbuf;
\tstruct zstd_ctx *ctx;
\tsize_t pending_bytes;
\tsize_t num_bytes;
\tint ret;

\ts = crypto_acomp_lock_stream_bh(&zstd_streams);
\tctx = s->ctx;

\tret = acomp_walk_virt(&walk, req, true);
\tif (ret)
\t\tgoto out;

\tdo {
\t\tdcur = acomp_walk_next_dst(&walk);
\t\tif (!dcur) {
\t\t\tret = -ENOSPC;
\t\t\tgoto out;
\t\t}

\t\toutbuf.pos = 0;
\t\toutbuf.dst = (u8 *)walk.dst.virt.addr;
\t\toutbuf.size = dcur;

\t\tdo {
\t\t\tscur = acomp_walk_next_src(&walk);
\t\t\tif (!stream_init && dcur == req->dlen && scur == req->slen) {
\t\t\t\tret = zstd_compress_one(req, ctx, walk.src.virt.addr,
\t\t\t\t\t\t\twalk.dst.virt.addr, &total_out);
\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\tgoto out;
\t\t\t}

\t\t\tif (!stream_init) {
\t\t\t\tzstd_cstream *cstream;

\t\t\t\tcstream = zstd_init_cstream(&ctx->params, 0,
\t\t\t\t\t\t\t    ctx->cwksp,
\t\t\t\t\t\t\t    ctx->cwksp_size);
\t\t\t\tif (!cstream) {
\t\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\t\tret = -EINVAL;
\t\t\t\t\tgoto out;
\t\t\t\t}
\t\t\t\tctx->cctx = cstream;
\t\t\t\tstream_init = true;
\t\t\t}

\t\t\tif (scur) {""", 1),
    ("crypto/zstd.c", """static int zstd_decompress_one(struct acomp_req *req, struct zstd_ctx *ctx,
\t\t\t       const void *src, void *dst, unsigned int *dlen)
{
\tsize_t out_len;

\tctx->dctx = zstd_init_dctx(ctx->wksp, ctx->wksp_size);
\tif (!ctx->dctx)
\t\treturn -EINVAL;

\tout_len = zstd_decompress_dctx(ctx->dctx, dst, req->dlen, src, req->slen);
\tif (zstd_is_error(out_len))
\t\treturn -EINVAL;

\t*dlen = out_len;

\treturn 0;
}

static int zstd_decompress(struct acomp_req *req)
{
\tstruct crypto_acomp_stream *s;
\tunsigned int total_out = 0;
\tunsigned int scur, dcur;
\tzstd_out_buffer outbuf;
\tstruct acomp_walk walk;
\tzstd_in_buffer inbuf;
\tstruct zstd_ctx *ctx;
\tsize_t pending_bytes;
\tint ret;

\ts = crypto_acomp_lock_stream_bh(&zstd_streams);
\tctx = s->ctx;

\tret = acomp_walk_virt(&walk, req, true);
\tif (ret)
\t\tgoto out;

\tctx->dctx = zstd_init_dstream(ZSTD_MAX_SIZE, ctx->wksp, ctx->wksp_size);
\tif (!ctx->dctx) {
\t\tret = -EINVAL;
\t\tgoto out;
\t}

\tdo {
\t\tscur = acomp_walk_next_src(&walk);
\t\tif (scur) {
\t\t\tinbuf.pos = 0;
\t\t\tinbuf.size = scur;
\t\t\tinbuf.src = walk.src.virt.addr;
\t\t} else {
\t\t\tbreak;
\t\t}

\t\tdo {
\t\t\tdcur = acomp_walk_next_dst(&walk);
\t\t\tif (dcur == req->dlen && scur == req->slen) {
\t\t\t\tret = zstd_decompress_one(req, ctx, walk.src.virt.addr,
\t\t\t\t\t\t\t  walk.dst.virt.addr, &total_out);
\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\tgoto out;
\t\t\t}

\t\t\tif (!dcur) {
\t\t\t\tret = -ENOSPC;
\t\t\t\tgoto out;
\t\t\t}""",
     """static int zstd_decompress_one(struct acomp_req *req, struct zstd_ctx *ctx,
\t\t\t       const void *src, void *dst, unsigned int *dlen)
{
\tsize_t out_len;

\tout_len = zstd_decompress_dctx(ctx->dctx, dst, req->dlen, src, req->slen);
\tif (zstd_is_error(out_len))
\t\treturn -EINVAL;

\t*dlen = out_len;

\treturn 0;
}

static int zstd_decompress(struct acomp_req *req)
{
\tstruct crypto_acomp_stream *s;
\tunsigned int total_out = 0;
\tunsigned int scur, dcur;
\tbool stream_init = false;
\tzstd_out_buffer outbuf;
\tstruct acomp_walk walk;
\tzstd_in_buffer inbuf;
\tstruct zstd_ctx *ctx;
\tsize_t pending_bytes;
\tint ret;

\ts = crypto_acomp_lock_stream_bh(&zstd_streams);
\tctx = s->ctx;

\tret = acomp_walk_virt(&walk, req, true);
\tif (ret)
\t\tgoto out;

\tdo {
\t\tscur = acomp_walk_next_src(&walk);
\t\tif (scur) {
\t\t\tinbuf.pos = 0;
\t\t\tinbuf.size = scur;
\t\t\tinbuf.src = walk.src.virt.addr;
\t\t} else {
\t\t\tbreak;
\t\t}

\t\tdo {
\t\t\tdcur = acomp_walk_next_dst(&walk);
\t\t\tif (!stream_init && dcur == req->dlen && scur == req->slen) {
\t\t\t\tret = zstd_decompress_one(req, ctx, walk.src.virt.addr,
\t\t\t\t\t\t\t  walk.dst.virt.addr, &total_out);
\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\tgoto out;
\t\t\t}

\t\t\tif (!dcur) {
\t\t\t\tret = -ENOSPC;
\t\t\t\tgoto out;
\t\t\t}

\t\t\tif (!stream_init) {
\t\t\t\tif (zstd_is_error(zstd_reset_dstream(ctx->dctx))) {
\t\t\t\t\tacomp_walk_done_dst(&walk, dcur);
\t\t\t\t\tacomp_walk_done_src(&walk, scur);
\t\t\t\t\tret = -EINVAL;
\t\t\t\t\tgoto out;
\t\t\t\t}
\t\t\t\tstream_init = true;
\t\t\t}""", 1),
])


# Memcomp pages often end in a long zero run. Offset one repeats the
# previous byte, so the decoder need not load from each preceding store.
change("zstd_repeat_tail", [
    ("lib/zstd/decompress/zstd_decompress_block.c",
     """    if (ovtype == ZSTD_overlap_src_before_dst) {
        /* Copy 8 bytes and ensure the offset >= 8 when there can be overlap. */""",
     """    if (ovtype == ZSTD_overlap_src_before_dst) {
        /* A distance-one match repeats a single byte, including nonzero runs. */
        if (diff == 1) {
            ZSTD_memset(op, *ip, length);
            return;
        }
        /* Copy 8 bytes and ensure the offset >= 8 when there can be overlap. */""", 1),
])


def apply_change(root, name, edits):
    files = {}
    for rel, _, _, _ in edits:
        if rel not in files:
            p = os.path.join(root, rel)
            if not os.path.exists(p):
                sys.exit(f"k618_ports: {name}: missing {p}")
            files[rel] = open(p, encoding="utf-8").read()
    have = [new in files[rel] for rel, _, new, _ in edits]
    if all(have):
        return "already applied"
    if any(have):
        sys.exit(f"k618_ports: {name}: half-applied ({sum(have)}/{len(have)})")
    for rel, old, new, n in edits:
        found = files[rel].count(old)
        if found != n:
            sys.exit(f"k618_ports: {name}: {rel}: anchor found {found} times, expected {n}")
        files[rel] = files[rel].replace(old, new)
    for rel, text in files.items():
        open(os.path.join(root, rel), "w", encoding="utf-8", newline="").write(text)
    return f"applied ({len(edits)} edits)"


def main(argv):
    if len(argv) != 2:
        sys.exit("usage: k618_ports.py <common-dir>")
    root = argv[1].rstrip("/")
    for name, edits in CHANGES:
        print(f"k618_ports: {name}: {apply_change(root, name, edits)}")


if __name__ == "__main__":
    main(sys.argv)
