// SPDX-License-Identifier: GPL-2.0
/*
 * perfmgr: in-kernel Frame Energy Aware Scheduling (FEAS) for Xiaomi 13 (fuxi / SM8550) on ACK 6.18.
 *
 * Receives per-frame game notifications directly from mi_game.ko's /dev/migt ioctl(cmd=1) path
 * via k618_mi_shim's trigger_mist_load_tracking() hook (native for all Vulkan/OpenGL games on
 * HyperOS 4 without any SELinux or system property changes) and game-mode switches from
 * k618_mi_thermal (sconfig), then drives smooth OPP-stepped FREQ_QOS_MAX ceilings across the
 * three SM8550 CPU clusters without requiring any userspace daemon.
 */
#define pr_fmt(fmt) "perfmgr: " fmt

#include <linux/cpufreq.h>
#include <linux/cpumask.h>
#include <linux/ktime.h>
#include <linux/limits.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/moduleparam.h>
#include <linux/mutex.h>
#include <linux/notifier.h>
#include <linux/pm_qos.h>
#include <linux/sched.h>
#include <linux/sort.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>

#include "k618_mi_shim.h"
#include "k618_mi_thermal.h"

#define NUM_CLUSTERS		3
#define MAX_TRACKED_PIDS	8
#define FPS_WIN_LEN		16
#define CADENCE_TOLERANCE_PCT	8
#define LOWER_FPS_WINDOWS	3
#define LOWER_FPS_HOLD_NS	(4ULL * NSEC_PER_SEC)
#define AVG_WIN_LEN		12	/* <= FPS_WIN_LEN; absorbs 120Hz 1-vsync jitter */
#define AVG_MIN_SAMPLES		4
#define UP_COOLDOWN_FRAMES	4
#define PROBE_REBOUND_FRAMES	60
#define MAX_DOWN_BACKOFF	4
#define IDLE_TIMEOUT_MS		500
#define MIN_FRAME_DT_NS		2000000ULL	/* 2 ms */
#define MAX_FRAME_DT_NS		250000000ULL	/* 250 ms */
#define START_LEVEL		6

enum feas_game_mode {
	FEAS_MODE_NONE = 0,
	FEAS_MODE_BAL,
	FEAS_MODE_PERF,
};

struct feas_level {
	u32 freq_khz[NUM_CLUSTERS];
};

/*
 * Efficiency-ordered SM8550 frequency ladder (C0 / C3 / C7, exact OPP table entries).
 * Keeps C7 (X3) strictly below C3 (A715/A710) across gaming tiers: empirically on SM8550,
 * raising C7 above C3 pulls Unity threads onto X3 at +0.85 W with worse frame pacing, whereas
 * letting C3 carry 1785..2323 MHz with C7 capped at 1248..1708 MHz delivers peak FPS/W.
 */
static const struct feas_level sm8550_levels[] = {
	{ {  902400, 1056000,  864000 } }, /*  0: 30 FPS / menu */
	{ {  902400, 1171200,  864000 } }, /*  1 */
	{ { 1017600, 1286400,  998400 } }, /*  2 */
	{ { 1017600, 1401600, 1132800 } }, /*  3 */
	{ { 1113600, 1536000, 1132800 } }, /*  4 */
	{ { 1113600, 1651200, 1248000 } }, /*  5 */
	{ { 1228800, 1785600, 1248000 } }, /*  6: start level (stock mi_game sweet spot) */
	{ { 1228800, 1920000, 1363200 } }, /*  7 */
	{ { 1228800, 2054400, 1478400 } }, /*  8: default MGAME ceiling */
	{ { 1344000, 2188800, 1593600 } }, /*  9 */
	{ { 1344000, 2323200, 1708800 } }, /* 10: default TGAME ceiling */
	{ { 1459200, 2457600, 1843200 } }, /* 11 */
	{ { 1555200, 2592000, 2092800 } }, /* 12 */
	{ { 1670400, 2707200, 2342400 } }, /* 13 */
	{ { 1785600, 2707200, 2592000 } }, /* 14 */
	{ { 2016000, 2803200, 2956800 } }, /* 15: full stock ceiling */
};
#define NUM_LEVELS ((int)ARRAY_SIZE(sm8550_levels))

/* Standard FEAS / perfmgr sysfs parameters under /sys/module/perfmgr/parameters/. */
static bool perfmgr_enable = true;
static unsigned int fixed_target_fps;		/* 0 = auto detect */
static bool auto_game_only = true;
static unsigned int max_level_perf = 10;
static unsigned int max_level_bal = 8;
static unsigned int min_level;
static unsigned int up_margin_pct = 8;
static unsigned int down_margin_pct = 3;
static unsigned int down_frames = 45;

static void perfmgr_schedule_apply(void);
static void perfmgr_release_now(void);
static int param_get_status(char *buf, const struct kernel_param *kp);

static int param_set_enable(const char *val, const struct kernel_param *kp)
{
	int ret = param_set_bool(val, kp);

	if (!ret) {
		if (!perfmgr_enable)
			perfmgr_release_now();
		else
			perfmgr_schedule_apply();
	}
	return ret;
}

static int param_set_auto_game_only(const char *val, const struct kernel_param *kp)
{
	int ret = param_set_bool(val, kp);

	if (!ret)
		perfmgr_schedule_apply();
	return ret;
}

static const struct kernel_param_ops enable_ops = {
	.set = param_set_enable,
	.get = param_get_bool,
};

static const struct kernel_param_ops auto_game_only_ops = {
	.set = param_set_auto_game_only,
	.get = param_get_bool,
};

static const struct kernel_param_ops status_ops = {
	.get = param_get_status,
};

module_param_cb(perfmgr_enable, &enable_ops, &perfmgr_enable, 0664);
module_param(fixed_target_fps, uint, 0664);
module_param_cb(auto_game_only, &auto_game_only_ops, &auto_game_only, 0664);
module_param(max_level_perf, uint, 0664);
module_param(max_level_bal, uint, 0664);
module_param(min_level, uint, 0664);
module_param(up_margin_pct, uint, 0664);
module_param(down_margin_pct, uint, 0664);
module_param(down_frames, uint, 0664);
module_param_cb(status, &status_ops, NULL, 0444);

/* Per-cluster freq_qos state. */
struct perfmgr_cluster {
	unsigned int cpu;
	struct cpufreq_policy *policy;
	struct freq_qos_request max_req;
	bool req_added;
	s32 applied_khz;
};

static struct perfmgr_cluster clusters[NUM_CLUSTERS];
static int num_clusters;
static DEFINE_MUTEX(qos_lock);

/* Per-PID producer tracker so low-Hz overlays do not pollute game frame times. */
struct pid_stream {
	pid_t pid;
	u64 last_ts_ns;
	u64 win_start_ns;
	u32 win_frames;
	u32 recent_fps;
};

static DEFINE_SPINLOCK(feas_lock);
static struct pid_stream streams[MAX_TRACKED_PIDS];
static pid_t active_pid;
static u64 active_last_ts_ns;
static u64 dt_ring[FPS_WIN_LEN];
static u32 dt_ring_idx;
static u32 dt_ring_count;
static u64 ewma_dt_ns;
static u64 last_dt_ns;
static u64 last_avg_dt_ns;
static u32 cur_target_fps = 60;
static u32 lower_fps_streak;
static u32 lower_candidate;
static u64 lower_elapsed_ns;
static bool target_confirmed;
static u32 applied_fixed_fps;
static u32 heavy_miss_streak;
static u32 good_streak;
static u32 up_cooldown;
static u32 down_backoff = 1;
static u32 frames_since_down = U32_MAX;

static enum feas_game_mode game_mode = FEAS_MODE_NONE;
static int cur_sconfig = -1;
static bool feas_clamping;
static int cur_level = START_LEVEL;
static u64 total_frames;
static u64 step_ups;
static u64 step_downs;

static DEFINE_SPINLOCK(wq_lock);
static struct workqueue_struct *perfmgr_wq;
static struct work_struct apply_work;
static struct delayed_work idle_work;

static enum feas_game_mode classify_sconfig(int sc)
{
	switch (sc) {
	case 18:
	case 118:
	case 218:
	case 318:
	case 918:
		return FEAS_MODE_PERF;
	case 19:
	case 119:
	case 219:
	case 319:
	case 700:
	case 750:
	case 919:
	case 1602:
	case 1603:
		return FEAS_MODE_BAL;
	default:
		return FEAS_MODE_NONE;
	}
}

static int effective_max_level(enum feas_game_mode mode)
{
	unsigned int cap = (mode == FEAS_MODE_BAL) ?
		READ_ONCE(max_level_bal) : READ_ONCE(max_level_perf);

	if (cap >= NUM_LEVELS)
		cap = NUM_LEVELS - 1;
	return (int)cap;
}

static int effective_min_level(int max_lvl)
{
	unsigned int low_p = READ_ONCE(min_level);
	int low = (low_p >= NUM_LEVELS) ? NUM_LEVELS - 1 : (int)low_p;

	return min(low, max_lvl);
}

static int perfmgr_cluster_slot(unsigned int cpu)
{
	switch (cpu) {
	case 0:
		return 0;
	case 3:
		return 1;
	case 7:
		return 2;
	default:
		return -1;
	}
}

static void perfmgr_init_clusters_locked(void)
{
	struct cpufreq_policy *policy;
	int cpu, slot, ret;

	if (num_clusters == NUM_CLUSTERS)
		return;

	for_each_possible_cpu(cpu) {
		if (num_clusters >= NUM_CLUSTERS)
			break;
		policy = cpufreq_cpu_get(cpu);
		if (!policy)
			continue;

		slot = perfmgr_cluster_slot(policy->cpu);
		if (slot < 0 || clusters[slot].req_added) {
			cpufreq_cpu_put(policy);
			continue;
		}

		clusters[slot].cpu = policy->cpu;
		clusters[slot].policy = policy;
		clusters[slot].applied_khz = FREQ_QOS_MAX_DEFAULT_VALUE;
		ret = freq_qos_add_request(&policy->constraints,
					   &clusters[slot].max_req,
					   FREQ_QOS_MAX,
					   FREQ_QOS_MAX_DEFAULT_VALUE);
		if (ret < 0) {
			pr_warn("cpu%u: freq_qos_add_request failed (%d)\n", policy->cpu, ret);
			cpufreq_cpu_put(policy);
			continue;
		}
		clusters[slot].req_added = true;
		pr_info("cluster %d -> cpu%u (%u..%u kHz)\n",
			slot, policy->cpu,
			policy->cpuinfo.min_freq, policy->cpuinfo.max_freq);
		num_clusters++;
	}
}

static void perfmgr_cleanup_clusters(void)
{
	int i;

	mutex_lock(&qos_lock);
	for (i = 0; i < NUM_CLUSTERS; i++) {
		if (clusters[i].req_added) {
			freq_qos_remove_request(&clusters[i].max_req);
			clusters[i].req_added = false;
		}
		if (clusters[i].policy) {
			cpufreq_cpu_put(clusters[i].policy);
			clusters[i].policy = NULL;
		}
	}
	num_clusters = 0;
	mutex_unlock(&qos_lock);
}

static void perfmgr_apply_worker(struct work_struct *work)
{
	unsigned long flags;
	bool want_clamp;
	int lvl, i;
	s32 target_khz;

	mutex_lock(&qos_lock);
	perfmgr_init_clusters_locked();

	spin_lock_irqsave(&feas_lock, flags);
	want_clamp = READ_ONCE(perfmgr_enable) && feas_clamping &&
		     (!READ_ONCE(auto_game_only) || game_mode != FEAS_MODE_NONE);
	lvl = clamp(cur_level, 0, NUM_LEVELS - 1);
	spin_unlock_irqrestore(&feas_lock, flags);

	for (i = 0; i < NUM_CLUSTERS; i++) {
		if (!clusters[i].req_added)
			continue;
		target_khz = want_clamp ? (s32)sm8550_levels[lvl].freq_khz[i]
					: FREQ_QOS_MAX_DEFAULT_VALUE;
		if (clusters[i].applied_khz != target_khz) {
			freq_qos_update_request(&clusters[i].max_req, target_khz);
			clusters[i].applied_khz = target_khz;
		}
	}
	mutex_unlock(&qos_lock);
}

static void perfmgr_schedule_apply(void)
{
	unsigned long flags;

	spin_lock_irqsave(&wq_lock, flags);
	if (perfmgr_wq)
		queue_work(perfmgr_wq, &apply_work);
	spin_unlock_irqrestore(&wq_lock, flags);
}

static void reset_frame_history_locked(void)
{
	target_confirmed = false;
	lower_candidate = 0;
	lower_elapsed_ns = 0;
	dt_ring_idx = 0;
	dt_ring_count = 0;
	ewma_dt_ns = 0;
	last_dt_ns = 0;
	last_avg_dt_ns = 0;
	lower_fps_streak = 0;
	heavy_miss_streak = 0;
	good_streak = 0;
	up_cooldown = 0;
	down_backoff = 1;
	frames_since_down = U32_MAX;
}

static void perfmgr_reset_stream_locked(void)
{
	feas_clamping = false;
	active_pid = 0;
	active_last_ts_ns = 0;
	applied_fixed_fps = 0;
	reset_frame_history_locked();
}

static void perfmgr_release_now(void)
{
	unsigned long flags;

	spin_lock_irqsave(&feas_lock, flags);
	perfmgr_reset_stream_locked();
	spin_unlock_irqrestore(&feas_lock, flags);
	perfmgr_schedule_apply();
}

static void perfmgr_idle_worker(struct work_struct *work)
{
	unsigned long flags;
	u64 now;
	bool timed_out = false;

	spin_lock_irqsave(&feas_lock, flags);
	now = ktime_get_ns();
	if (feas_clamping &&
	    (!active_last_ts_ns ||
	     (now > active_last_ts_ns &&
	      now - active_last_ts_ns >= (u64)IDLE_TIMEOUT_MS * NSEC_PER_MSEC))) {
		perfmgr_reset_stream_locked();
		timed_out = true;
	}
	spin_unlock_irqrestore(&feas_lock, flags);

	if (timed_out)
		perfmgr_schedule_apply();
}

static int cmp_u64(const void *a, const void *b)
{
	u64 va = *(const u64 *)a;
	u64 vb = *(const u64 *)b;

	if (va < vb)
		return -1;
	if (va > vb)
		return 1;
	return 0;
}

static u32 snap_fps_tier(u32 fps_est)
{
	if (fps_est >= 102)
		return 120;
	if (fps_est >= 72)
		return 90;
	if (fps_est >= 49)
		return 60;
	if (fps_est >= 36)
		return 45;
	return 30;
}

static void update_target_fps_locked(void)
{
	u64 sorted[FPS_WIN_LEN];
	u64 p25_dt, span = 0, paced_span;
	const u64 window = FPS_WIN_LEN * NSEC_PER_SEC;
	u32 fps_fast, candidate, i;
	bool on_pace;

	if (dt_ring_count < FPS_WIN_LEN)
		return;

	/*
	 * Use the 25th-percentile (faster) frame interval to infer target FPS: during heavy
	 * combat drops to ~48 FPS avg, fast frames still pace at 16.7 ms so target stays 60 FPS,
	 * whereas a genuine 30 FPS menu paces every frame near 33.3 ms.
	 */
	memcpy(sorted, dt_ring, sizeof(sorted));
	sort(sorted, FPS_WIN_LEN, sizeof(u64), cmp_u64, NULL);
	p25_dt = sorted[FPS_WIN_LEN / 4];
	if (p25_dt < MIN_FRAME_DT_NS)
		return;

	fps_fast = (u32)div64_u64(NSEC_PER_SEC, p25_dt);
	candidate = snap_fps_tier(fps_fast);

	for (i = 0; i < FPS_WIN_LEN; i++)
		span += sorted[i];

	/* Normalize the window duration to the candidate frame budget. */
	paced_span = span * candidate;
	on_pace = paced_span >= window * (100 - CADENCE_TOLERANCE_PCT) / 100 &&
		  paced_span <= window * (100 + CADENCE_TOLERANCE_PCT) / 100;
	if (candidate >= cur_target_fps) {
		if (candidate > cur_target_fps)
			target_confirmed = false;
		cur_target_fps = candidate;
		if (on_pace)
			target_confirmed = true;
		lower_fps_streak = 0;
		return;
	}

	/*
	 * A saturated game and a new frame limiter can produce identical
	 * intervals. Protect a demonstrated cadence through short drops, but
	 * still learn a sustained cap. Keep startup and 30 FPS menus quick.
	 */
	if (!on_pace) {
		lower_fps_streak = 0;
		return;
	}
	if (!lower_fps_streak || candidate != lower_candidate) {
		lower_candidate = candidate;
		lower_fps_streak = 0;
		lower_elapsed_ns = 0;
	}
	lower_elapsed_ns += span;
	if (++lower_fps_streak < LOWER_FPS_WINDOWS)
		return;
	if (target_confirmed && candidate > 30 && lower_elapsed_ns < LOWER_FPS_HOLD_NS)
		return;

	cur_target_fps = candidate;
	target_confirmed = true;
	lower_fps_streak = 0;
}

static pid_t select_dominant_pid_locked(pid_t pid, u64 now)
{
	struct pid_stream *slot = NULL, *oldest = &streams[0];
	pid_t best_pid = active_pid;
	u32 best_fps = 0;
	int i;

	for (i = 0; i < MAX_TRACKED_PIDS; i++) {
		if (streams[i].pid == pid) {
			slot = &streams[i];
			break;
		}
		if (streams[i].last_ts_ns < oldest->last_ts_ns)
			oldest = &streams[i];
	}
	if (!slot) {
		slot = oldest;
		memset(slot, 0, sizeof(*slot));
		slot->pid = pid;
		slot->win_start_ns = now;
	}

	slot->last_ts_ns = now;
	slot->win_frames++;
	if (now > slot->win_start_ns && now - slot->win_start_ns >= 500000000ULL) {
		u64 span_ms = div64_u64(now - slot->win_start_ns, NSEC_PER_MSEC);

		slot->recent_fps = span_ms ? (u32)((u64)slot->win_frames * 1000ULL / span_ms) : 0;
		slot->win_frames = 0;
		slot->win_start_ns = now;
	} else if (!slot->recent_fps && slot->win_frames >= 6 && now > slot->win_start_ns) {
		u64 span_ms = div64_u64(now - slot->win_start_ns, NSEC_PER_MSEC);

		if (span_ms >= 100)
			slot->recent_fps = (u32)((u64)slot->win_frames * 1000ULL / span_ms);
	}

	for (i = 0; i < MAX_TRACKED_PIDS; i++) {
		if (!streams[i].pid)
			continue;
		if (now > streams[i].last_ts_ns &&
		    now - streams[i].last_ts_ns > (u64)IDLE_TIMEOUT_MS * NSEC_PER_MSEC) {
			streams[i].recent_fps = 0;
			continue;
		}
		if (streams[i].recent_fps > best_fps) {
			best_fps = streams[i].recent_fps;
			best_pid = streams[i].pid;
		}
	}

	if (best_fps >= 12)
		return best_pid;
	return active_pid ? active_pid : pid;
}

static u64 recent_avg_dt_locked(void)
{
	u32 cnt = min_t(u32, dt_ring_count, AVG_WIN_LEN);
	u64 sum = 0;
	u32 i, pos;

	if (!cnt)
		return 0;

	for (i = 0; i < cnt; i++) {
		pos = (dt_ring_idx + FPS_WIN_LEN - 1 - i) % FPS_WIN_LEN;
		sum += dt_ring[pos];
	}
	return div64_u64(sum, cnt);
}

static u32 fixed_fps_request(void)
{
	u32 fps = READ_ONCE(fixed_target_fps);

	return fps >= 20 && fps <= 144 ? fps : 0;
}

static void perfmgr_on_frame(pid_t pid)
{
	unsigned long flags;
	u64 now, dt_ns, avg_dt_ns, budget_ns;
	u64 up_thresh, down_thresh, heavy_thresh, severe_avg_thresh;
	int max_lvl, min_lvl, new_lvl, step_up = 0;
	bool need_apply = false;
	u32 requested_fps;

	if (!perfmgr_enable)
		return;

	/* Ignore SurfaceFlinger's own calls; track the game render producer PID instead. */
	if (current->group_leader &&
	    !strncmp(current->group_leader->comm, "surfaceflinger", 14))
		return;

	spin_lock_irqsave(&feas_lock, flags);
	now = ktime_get_ns();

	if (auto_game_only && game_mode == FEAS_MODE_NONE) {
		spin_unlock_irqrestore(&feas_lock, flags);
		return;
	}

	if (select_dominant_pid_locked(pid, now) != pid) {
		spin_unlock_irqrestore(&feas_lock, flags);
		return;
	}

	max_lvl = effective_max_level(game_mode);
	min_lvl = effective_min_level(max_lvl);

	if (active_pid != pid) {
		active_pid = pid;
		active_last_ts_ns = now;
		reset_frame_history_locked();
		applied_fixed_fps = fixed_fps_request();
		cur_target_fps = applied_fixed_fps ?: 60;
		cur_level = clamp(START_LEVEL, min_lvl, max_lvl);
		feas_clamping = true;
		need_apply = true;
		goto out_unlock;
	}

	dt_ns = now > active_last_ts_ns ? now - active_last_ts_ns : 0;
	active_last_ts_ns = now;
	total_frames++;

	requested_fps = fixed_fps_request();
	if (requested_fps != applied_fixed_fps) {
		/* Discard samples collected under a different frame budget. */
		reset_frame_history_locked();
		applied_fixed_fps = requested_fps;
		cur_target_fps = requested_fps ?: 60;
	}

	if (dt_ns < MIN_FRAME_DT_NS || dt_ns > MAX_FRAME_DT_NS) {
		if (dt_ns > MAX_FRAME_DT_NS) {
			lower_fps_streak = 0;
			dt_ring_count = 0;
			dt_ring_idx = 0;
		}
		heavy_miss_streak = 0;
		good_streak = 0;
		goto out_unlock;
	}

	last_dt_ns = dt_ns;
	ewma_dt_ns = ewma_dt_ns ? ((ewma_dt_ns * 3 + dt_ns) >> 2) : dt_ns;
	dt_ring[dt_ring_idx] = dt_ns;
	dt_ring_idx = (dt_ring_idx + 1) % FPS_WIN_LEN;
	if (dt_ring_count < FPS_WIN_LEN)
		dt_ring_count++;
	if (!applied_fixed_fps && dt_ring_idx == 0)
		update_target_fps_locked();

	avg_dt_ns = recent_avg_dt_locked();
	last_avg_dt_ns = avg_dt_ns;

	if (up_cooldown > 0)
		up_cooldown--;
	if (frames_since_down < U32_MAX)
		frames_since_down++;

	budget_ns = div64_u64(NSEC_PER_SEC, cur_target_fps ? cur_target_fps : 60);
	up_thresh = div64_u64(budget_ns * (100ULL + clamp_t(u32, READ_ONCE(up_margin_pct), 0, 200)),
			      100);
	down_thresh = div64_u64(budget_ns * (100ULL + clamp_t(u32, READ_ONCE(down_margin_pct), 0, 200)),
				100);
	heavy_thresh = div64_u64(budget_ns * 120, 100);
	severe_avg_thresh = div64_u64(budget_ns * 125, 100);
	new_lvl = clamp(cur_level, min_lvl, max_lvl);

	if (dt_ns > heavy_thresh)
		heavy_miss_streak++;
	else
		heavy_miss_streak = 0;

	/*
	 * Gate step-ups on windowed average frame time (or consecutive heavy misses) instead of
	 * single-frame dt_ns: on a 120 Hz panel running 60 FPS, a single 1-vsync jitter frame
	 * (~25 ms) is routinely compensated by an ~8.3 ms next frame and should neither force a
	 * step-up nor reset good_streak.
	 */
	if (dt_ns > up_thresh && up_cooldown == 0) {
		if (dt_ring_count >= AVG_MIN_SAMPLES && avg_dt_ns > up_thresh) {
			if (avg_dt_ns > severe_avg_thresh || dt_ns > budget_ns * 2)
				step_up = 2;
			else
				step_up = 1;
		} else if (heavy_miss_streak >= 2) {
			if (dt_ns > div64_u64(budget_ns * 150, 100))
				step_up = 2;
			else
				step_up = 1;
		}
	}

	if (step_up > 0) {
		new_lvl = min(new_lvl + step_up, max_lvl);
		if (new_lvl > cur_level) {
			step_ups++;
			if (frames_since_down <= PROBE_REBOUND_FRAMES)
				down_backoff = min(down_backoff * 2, (u32)MAX_DOWN_BACKOFF);
			else
				down_backoff = 1;
		}
		good_streak = 0;
		heavy_miss_streak = 0;
		up_cooldown = UP_COOLDOWN_FRAMES;
	} else if (avg_dt_ns > up_thresh) {
		good_streak = 0;
	} else if (avg_dt_ns <= down_thresh && ewma_dt_ns <= up_thresh) {
		u64 need_good = (u64)clamp_t(u32, READ_ONCE(down_frames), 8, 10000) * down_backoff;

		good_streak++;
		if (good_streak >= need_good) {
			if (new_lvl > min_lvl) {
				new_lvl--;
				step_downs++;
				frames_since_down = 0;
				if (down_backoff > 1)
					down_backoff = max(1U, down_backoff >> 1);
			}
			good_streak = 0;
		}
	} else if (good_streak > 0) {
		good_streak--;
	}

	if (!feas_clamping || new_lvl != cur_level) {
		feas_clamping = true;
		cur_level = new_lvl;
		need_apply = true;
	}

out_unlock:
	spin_unlock_irqrestore(&feas_lock, flags);

	spin_lock_irqsave(&wq_lock, flags);
	if (perfmgr_wq) {
		if (need_apply)
			queue_work(perfmgr_wq, &apply_work);
		mod_delayed_work(perfmgr_wq, &idle_work, msecs_to_jiffies(IDLE_TIMEOUT_MS));
	}
	spin_unlock_irqrestore(&wq_lock, flags);
}

static int param_get_status(char *buf, const struct kernel_param *kp)
{
	unsigned long flags;
	enum feas_game_mode mode;
	int sc, lvl;
	bool clamping;
	pid_t pid;
	u32 tfps;
	u64 ldt, edt, adt, frames, ups, downs;
	s32 ckhz[NUM_CLUSTERS] = { 0 };
	int i;

	spin_lock_irqsave(&feas_lock, flags);
	mode = game_mode;
	sc = cur_sconfig;
	clamping = feas_clamping;
	lvl = cur_level;
	pid = active_pid;
	tfps = cur_target_fps;
	ldt = last_dt_ns;
	edt = ewma_dt_ns;
	adt = last_avg_dt_ns;
	frames = total_frames;
	ups = step_ups;
	downs = step_downs;
	spin_unlock_irqrestore(&feas_lock, flags);

	mutex_lock(&qos_lock);
	for (i = 0; i < NUM_CLUSTERS; i++)
		if (clusters[i].req_added)
			ckhz[i] = clusters[i].applied_khz;
	mutex_unlock(&qos_lock);

	return sysfs_emit(buf,
		"enable=%d sconfig=%d mode=%s clamping=%d pid=%d target_fps=%u level=%d/%d cap_khz=%d,%d,%d dt_us=%llu avg_us=%llu ewma_us=%llu frames=%llu ups=%llu downs=%llu\n",
		READ_ONCE(perfmgr_enable) ? 1 : 0, sc,
		mode == FEAS_MODE_PERF ? "perf" :
		(mode == FEAS_MODE_BAL ? "bal" : "none"),
		clamping ? 1 : 0, pid, tfps, lvl, NUM_LEVELS - 1,
		ckhz[0], ckhz[1], ckhz[2],
		div64_u64(ldt, 1000), div64_u64(adt, 1000), div64_u64(edt, 1000),
		frames, ups, downs);
}

static int perfmgr_sconfig_notify(struct notifier_block *nb, unsigned long val, void *v)
{
	unsigned long flags;
	enum feas_game_mode new_mode = classify_sconfig((int)val);
	bool changed;

	spin_lock_irqsave(&feas_lock, flags);
	cur_sconfig = (int)val;
	changed = (new_mode != game_mode);
	game_mode = new_mode;
	if (new_mode == FEAS_MODE_NONE) {
		perfmgr_reset_stream_locked();
		changed = true;
	} else if (changed) {
		int max_lvl = effective_max_level(new_mode);
		int min_lvl = effective_min_level(max_lvl);

		cur_level = clamp(cur_level, min_lvl, max_lvl);
		down_backoff = 1;
	}
	spin_unlock_irqrestore(&feas_lock, flags);

	if (changed)
		perfmgr_schedule_apply();
	return NOTIFY_OK;
}

static struct notifier_block perfmgr_sconfig_nb = {
	.notifier_call = perfmgr_sconfig_notify,
};

static int __init perfmgr_init(void)
{
	int sc;

	perfmgr_wq = alloc_workqueue("perfmgr_wq", WQ_HIGHPRI | WQ_UNBOUND, 1);
	if (!perfmgr_wq)
		return -ENOMEM;

	INIT_WORK(&apply_work, perfmgr_apply_worker);
	INIT_DELAYED_WORK(&idle_work, perfmgr_idle_worker);

	mutex_lock(&qos_lock);
	perfmgr_init_clusters_locked();
	mutex_unlock(&qos_lock);

	k618_thermal_register_sconfig_notifier(&perfmgr_sconfig_nb);
	sc = k618_thermal_get_sconfig();
	{
		unsigned long flags;

		spin_lock_irqsave(&feas_lock, flags);
		if (cur_sconfig < 0) {
			cur_sconfig = sc;
			game_mode = classify_sconfig(sc);
		}
		spin_unlock_irqrestore(&feas_lock, flags);
	}
	k618_shim_set_frame_cb(perfmgr_on_frame);

	pr_info("FEAS ready (migt hook, %d clusters, sconfig=%d)\n",
		num_clusters, sc);
	return 0;
}

static void __exit perfmgr_exit(void)
{
	struct workqueue_struct *wq;
	unsigned long flags;

	k618_shim_set_frame_cb(NULL);
	k618_thermal_unregister_sconfig_notifier(&perfmgr_sconfig_nb);
	spin_lock_irqsave(&wq_lock, flags);
	wq = perfmgr_wq;
	perfmgr_wq = NULL;
	spin_unlock_irqrestore(&wq_lock, flags);
	cancel_delayed_work_sync(&idle_work);
	cancel_work_sync(&apply_work);
	if (wq)
		destroy_workqueue(wq);
	perfmgr_cleanup_clusters();
}

module_init(perfmgr_init);
module_exit(perfmgr_exit);

MODULE_DESCRIPTION("k618: in-kernel FEAS frame-aware CPU frequency governor");
MODULE_LICENSE("GPL");
