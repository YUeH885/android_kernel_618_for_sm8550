// SPDX-License-Identifier: GPL-2.0
/*
 * k618_mi_shim: what the 18 Pro Max's (madrid's) own 6.18 builds of Xiaomi's modules import from a
 * madrid module this phone does not load, plus SM8550 (kalama) vendor sysctl aliases for madrid's
 * 6.18 WALT:
 *
 * 1. madrid's WALT (sched-walt.ko) ends its schedule hook with a call to mi_dflt_schedule_hook(),
 *    exported by mist.ko, Xiaomi's "soc performance tuner". mist is not loaded here -- it tunes
 *    madrid's own Xiaomi-modified memlat and bwmon -- so with no request ever pending, a no-op
 *    stub matches its idle behavior.
 * 2. SM8550's vendor init.kernel.post_boot-kalama.sh writes the 5.15 input_boost sysctl names
 *    (input_boost_{freq,ms}, powerkey_input_boost_{freq,ms}), whereas madrid's 6.18 WALT exposes
 *    touch_boost_{freq,ms} and powerkey_boost_{freq,ms}. Forward reads and writes transparently.
 * 3. SM8550's vendor Perf HAL (libqti-perfd.so) writes /proc/sys/walt/sched_roottg_control, which
 *    was removed in 6.18 WALT. Provide a writable stub to eliminate open-fail errors.
 */
#include <linux/export.h>
#include <linux/fs.h>
#include <linux/module.h>
#include <linux/sysctl.h>

/* mist's own declaration; madrid publishes no header for it */
void mi_dflt_schedule_hook(void);

void mi_dflt_schedule_hook(void)
{
}
EXPORT_SYMBOL(mi_dflt_schedule_hook);

static char walt_roottg_buf[64] = "0 0";

static int k618_walt_forward_sysctl(const struct ctl_table *ctl, int write,
				    void *buffer, size_t *lenp, loff_t *ppos)
{
	const char *target = ctl->extra1;
	struct file *f;
	loff_t pos = 0;
	ssize_t ret;

	if (!target || !lenp || !ppos)
		return -EINVAL;
	if (*ppos) {
		*lenp = 0;
		return 0;
	}

	f = filp_open(target, write ? O_WRONLY : O_RDONLY, 0);
	if (IS_ERR(f))
		return PTR_ERR(f);

	if (write) {
		ret = kernel_write(f, buffer, *lenp, &pos);
		filp_close(f, NULL);
		if (ret < 0)
			return (int)ret;
		*ppos += *lenp;
		return 0;
	}

	ret = kernel_read(f, buffer, *lenp, &pos);
	filp_close(f, NULL);
	if (ret < 0)
		return (int)ret;
	*lenp = (size_t)ret;
	*ppos += ret;
	return 0;
}

static const struct ctl_table k618_walt_compat_table[] = {
	{
		.procname	= "sched_roottg_control",
		.data		= walt_roottg_buf,
		.maxlen		= sizeof(walt_roottg_buf),
		.mode		= 0644,
		.proc_handler	= proc_dostring,
	},
};

static const struct ctl_table k618_walt_ib_alias_table[] = {
	{
		.procname	= "input_boost_freq",
		.mode		= 0644,
		.proc_handler	= k618_walt_forward_sysctl,
		.extra1		= "/proc/sys/walt/input_boost/touch_boost_freq",
	},
	{
		.procname	= "input_boost_ms",
		.mode		= 0644,
		.proc_handler	= k618_walt_forward_sysctl,
		.extra1		= "/proc/sys/walt/input_boost/touch_boost_ms",
	},
	{
		.procname	= "powerkey_input_boost_freq",
		.mode		= 0644,
		.proc_handler	= k618_walt_forward_sysctl,
		.extra1		= "/proc/sys/walt/input_boost/powerkey_boost_freq",
	},
	{
		.procname	= "powerkey_input_boost_ms",
		.mode		= 0644,
		.proc_handler	= k618_walt_forward_sysctl,
		.extra1		= "/proc/sys/walt/input_boost/powerkey_boost_ms",
	},
};

static struct ctl_table_header *walt_compat_hdr;
static struct ctl_table_header *walt_ib_alias_hdr;

static int __init k618_mi_shim_init(void)
{
	walt_compat_hdr = register_sysctl("walt", k618_walt_compat_table);
	walt_ib_alias_hdr = register_sysctl("walt/input_boost", k618_walt_ib_alias_table);
	pr_info("k618_mi_shim: walt sysctl aliases %s, roottg stub %s\n",
		walt_ib_alias_hdr ? "ready" : "failed",
		walt_compat_hdr ? "ready" : "failed");
	return 0;
}

static void __exit k618_mi_shim_exit(void)
{
	if (walt_ib_alias_hdr)
		unregister_sysctl_table(walt_ib_alias_hdr);
	if (walt_compat_hdr)
		unregister_sysctl_table(walt_compat_hdr);
}

module_init(k618_mi_shim_init);
module_exit(k618_mi_shim_exit);

MODULE_DESCRIPTION("k618: madrid WALT symbol shim and SM8550 vendor sysctl aliases");
MODULE_IMPORT_NS("ANDROID_GKI_VFS_internal_I_am_really_a_filesystem_and_am_NOT_a_driver");
MODULE_LICENSE("GPL");
