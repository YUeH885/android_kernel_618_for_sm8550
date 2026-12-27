// SPDX-License-Identifier: GPL-2.0
/*
 * k618_mi_shim: what the 18 Pro Max's (madrid's) own 6.18 builds of Xiaomi's modules import from a
 * madrid module this phone does not load, plus SM8550 (kalama) vendor sysctl aliases for madrid's
 * 6.18 WALT:
 *
 * 1. madrid's WALT (sched-walt.ko) and game scheduler (mi_game.ko) call hooks exported by mist.ko,
 *    Xiaomi's "soc performance tuner". mist is not loaded here -- it tunes madrid's own
 *    Xiaomi-modified memlat and bwmon -- so returning disabled (0) from the enable predicates and
 *    no-op stubs for the remaining hooks matches mist's disabled behavior.
 * 2. SM8550's vendor init.kernel.post_boot-kalama.sh writes the 5.15 input_boost sysctl names
 *    (input_boost_{freq,ms}, powerkey_input_boost_{freq,ms}), whereas madrid's 6.18 WALT exposes
 *    touch_boost_{freq,ms} and powerkey_boost_{freq,ms}. Forward reads and writes transparently.
 * 3. SM8550's vendor Perf HAL (libqti-perfd.so) writes /proc/sys/walt/sched_roottg_control, which
 *    was removed in 6.18 WALT. Provide a writable stub to eliminate open-fail errors.
 */
#include <linux/cpufreq.h>
#include <linux/export.h>
#include <linux/export-internal.h>
#include <linux/fs.h>
#include <linux/module.h>
#include <linux/rcupdate.h>
#include <linux/sched.h>
#include <linux/sysctl.h>
#include <linux/workqueue.h>

#include "k618_mi_shim.h"

/* mist's own declarations; madrid publishes no headers for it */
void mi_dflt_schedule_hook(void);
int mi_dflt_get_latency_enable(void);
int mist_perf_api_enable(void);
void trigger_mist_load_tracking(struct workqueue_struct *wq);
void notify_gflt_frame_period_thresh(unsigned int thresh);
int mist_update_ddr_freq(int cid, unsigned int freq);
void mist_set_next_freq_hook(unsigned long util, unsigned int cur,
			     unsigned long max, unsigned long *freq,
			     struct cpufreq_policy *policy, bool *need_update);

void mi_dflt_schedule_hook(void)
{
}
EXPORT_SYMBOL(mi_dflt_schedule_hook);

int mi_dflt_get_latency_enable(void)
{
	return 0;
}
EXPORT_SYMBOL(mi_dflt_get_latency_enable);

int mist_perf_api_enable(void)
{
	return 0;
}
EXPORT_SYMBOL(mist_perf_api_enable);

/*
 * gendwarfksyms hashes DWARF parameter names, which stripped prebuilt mist.ko does not carry.
 * Emit the exact __ksymtab / __kcrctab / __kflagstab entries matching madrid's mist.ko CRCs so
 * mi_game.ko passes MODVERSIONS without external binary patching.
 */
#define EXPORT_MIST_STUB_CRC(sym, crc)	\
	KSYMTAB_FUNC(sym, "");		\
	SYMBOL_FLAGS(sym, 0x00);	\
	SYMBOL_CRC(sym, crc)

static k618_frame_cb_t __rcu k618_frame_cb;

void k618_shim_set_frame_cb(k618_frame_cb_t cb)
{
	rcu_assign_pointer(k618_frame_cb, cb);
	if (!cb)
		synchronize_rcu();
}
EXPORT_SYMBOL_GPL(k618_shim_set_frame_cb);

void trigger_mist_load_tracking(struct workqueue_struct *wq)
{
	k618_frame_cb_t cb;

	rcu_read_lock();
	cb = rcu_dereference(k618_frame_cb);
	if (cb)
		cb(task_tgid_nr(current));
	rcu_read_unlock();
}
EXPORT_MIST_STUB_CRC(trigger_mist_load_tracking, 0xfd55ab20);

void notify_gflt_frame_period_thresh(unsigned int thresh)
{
}
EXPORT_MIST_STUB_CRC(notify_gflt_frame_period_thresh, 0x185a4a39);

int mist_update_ddr_freq(int cid, unsigned int freq)
{
	return 0;
}
EXPORT_MIST_STUB_CRC(mist_update_ddr_freq, 0x04ae2fb2);

void mist_set_next_freq_hook(unsigned long util, unsigned int cur,
			     unsigned long max, unsigned long *freq,
			     struct cpufreq_policy *policy, bool *need_update)
{
}
EXPORT_MIST_STUB_CRC(mist_set_next_freq_hook, 0xf53dcdc2);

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
