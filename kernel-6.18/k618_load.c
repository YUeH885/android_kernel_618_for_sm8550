// SPDX-License-Identifier: GPL-2.0
/*
 * Batch loader for second-stage modules inside first-stage ramdisk.
 * Runs each module in an isolated /k618_umh child process so an init() fault
 * does not kill PID 1, while scheduling independent modules in parallel using
 * the dependency graph from modules.dep and modules.softdep.
 */
#include <linux/atomic.h>
#include <linux/completion.h>
#include <linux/cpumask.h>
#include <linux/delay.h>
#include <linux/fs.h>
#include <linux/kernel.h>
#include <linux/kmod.h>
#include <linux/kthread.h>
#include <linux/minmax.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/sched/clock.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/wait.h>

static char list_path[128] = "/lib/modules/k618_batch.load";
module_param_string(list, list_path, sizeof(list_path), 0444);
static char mod_dir[128] = "/lib/modules";
module_param_string(dir, mod_dir, sizeof(mod_dir), 0444);
static char helper[128] = "/k618_umh";
module_param_string(helper, helper, sizeof(helper), 0444);
static unsigned int delay_ms;
module_param(delay_ms, uint, 0444);
static unsigned int stop_after;
module_param(stop_after, uint, 0444);
/* 0 = auto (up to 8 online CPUs); 1 = strict serial order */
static unsigned int jobs;
module_param(jobs, uint, 0444);
static unsigned int flush_ms = 300;
module_param(flush_ms, uint, 0444);
extern unsigned int k618_probe_flush(unsigned int spin_ms);
static unsigned int (*flush)(unsigned int);

static atomic_t n_loaded, n_refused, n_died, n_noloader, load_seq;

static unsigned long long now_ms(void)
{
	return div_u64(local_clock(), NSEC_PER_MSEC);
}

/*
 * Read a whole small file (up to 1 MiB) into a NUL-terminated buffer.
 * Pseudo-files such as /proc/cmdline report i_size == 0 and fall back to a
 * 64 KiB buffer.
 */
static char *read_all(const char *path, size_t *len)
{
	struct file *f = filp_open(path, O_RDONLY, 0);
	loff_t isize;
	size_t cap, got = 0;
	char *buf;
	loff_t pos = 0;

	if (IS_ERR(f))
		return ERR_CAST(f);
	isize = i_size_read(file_inode(f));
	if (isize >= SZ_1M) {
		filp_close(f, NULL);
		return ERR_PTR(-EFBIG);
	}
	if (isize > 0)
		cap = (size_t)isize + 1;
	else
		cap = SZ_64K;
	buf = kvmalloc(cap, GFP_KERNEL);
	if (!buf) {
		filp_close(f, NULL);
		return ERR_PTR(-ENOMEM);
	}
	while (got + 1 < cap) {
		ssize_t r = kernel_read(f, buf + got, cap - 1 - got, &pos);

		if (r < 0) {
			kvfree(buf);
			filp_close(f, NULL);
			return ERR_PTR(r);
		}
		if (r == 0)
			break;
		got += (size_t)r;
	}
	filp_close(f, NULL);
	buf[got] = '\0';
	*len = got;
	return buf;
}

/*
 * A module's parameters, the two ways init's own loader finds them: the "options <name> ..." line
 * of modules.options, and <name>.<param>=<value> on the kernel command line (that is how the phone's
 * bootloader hands msm_drm the panel it is to use -- without it the display driver binds no panel).
 * Both files are read once before workers start; params_for() is read-only and thread-safe.
 */
static char *opts_text, *cmdline_text;

static void norm(char *dst, size_t size, const char *name)
{
	size_t i;

	for (i = 0; i + 1 < size && name[i] && name[i] != ' ' &&
	     name[i] != '\t' && name[i] != '\n' && name[i] != ':'; i++)
		dst[i] = name[i] == '-' ? '_' : name[i];
	dst[i] = '\0';
	if (i > 3 && !strcmp(dst + i - 3, ".ko"))
		dst[i - 3] = '\0';
}

static char *params_for(const char *name)
{
	char base[80], want[88], *out = NULL, *p, *tok;
	size_t n;

	norm(base, sizeof(base), name);
	/* modules.options: "options <base> a=1 b=2" */
	if (opts_text) {
		snprintf(want, sizeof(want), "options %s ", base);
		n = strlen(want);
		for (p = opts_text; p; p = strchr(p, '\n'), p = p ? p + 1 : NULL) {
			char line[256];
			size_t l = strcspn(p, "\n");

			if (l < 8 || l >= sizeof(line) || strncmp(p, "options ", 8))
				continue;
			memcpy(line, p, l);
			line[l] = '\0';
			/* the name in the file may be spelled with '-' */
			for (char *c = line + 8; *c && *c != ' '; c++)
				if (*c == '-')
					*c = '_';
			if (!strncmp(line, want, n))
				out = kasprintf(GFP_KERNEL, "%s", line + n);
			if (out)
				break;
		}
	}
	/* the command line: "<base>.<param>=<value>", in the order they appear */
	if (cmdline_text) {
		n = strlen(base);
		for (tok = cmdline_text; *tok; ) {
			size_t l = strcspn(tok, " \n");
			size_t dot = strcspn(tok, ". \n");
			char one[256];

			if (dot == n && l > n + 1 && tok[dot] == '.' && l - (n + 1) < sizeof(one)) {
				char mod[80];
				size_t k;

				for (k = 0; k < n; k++)
					mod[k] = tok[k] == '-' ? '_' : tok[k];
				mod[n] = '\0';
				if (!strcmp(mod, base)) {
					char *add;

					memcpy(one, tok + n + 1, l - (n + 1));
					one[l - (n + 1)] = '\0';
					add = out ? kasprintf(GFP_KERNEL, "%s %s", out, one) :
						    kasprintf(GFP_KERNEL, "%s", one);
					if (add) {
						kfree(out);
						out = add;
					}
				}
			}
			tok += l;
			while (*tok == ' ' || *tok == '\n')
				tok++;
		}
	}
	return out;
}

static void load_one(const char *name, unsigned int n, unsigned int total, bool verbose)
{
	char *path = kasprintf(GFP_KERNEL, "%s/%s", mod_dir, name);
	char *args = params_for(name);
	char *argv[] = { helper, path, args, NULL };
	static char * const envp[] = { "PATH=/", NULL };
	unsigned long long t0, dt;
	int ret;

	if (!path) {
		pr_emerg("k618_load: %u/%u %s: no memory\n", n, total, name);
		return;
	}
	if (verbose) {
		pr_emerg("k618_load: %u/%u %s: trying%s%s\n", n, total, name,
			 args ? " with " : "", args ?: "");
		if (flush && flush_ms)
			flush(flush_ms);
	}
	t0 = now_ms();
	/*
	 * UMH_WAIT_PROC: each module runs in its own child process, so an init() fault kills only
	 * the child while parallel workers continue loading unrelated modules.
	 */
	ret = call_usermodehelper(helper, argv, (char **)envp, UMH_WAIT_PROC);
	dt = now_ms() - t0;
	if (ret == 0) {
		atomic_inc(&n_loaded);
		pr_info("k618_load: %u/%u %s: loaded (%llu ms)%s%s\n", n, total, name, dt,
			args ? " with " : "", args ?: "");
	} else if (ret > 0 && (ret & 0x7f)) {
		atomic_inc(&n_died);
		pr_emerg("k618_load: %u/%u %s: FAULTED in its init() (signal %d, %llu ms)%s%s\n",
			 n, total, name, ret & 0x7f, dt, args ? " with " : "", args ?: "");
	} else if (ret > 0 && ((ret >> 8) & 0xff) >= 128) {
		int err = ((ret >> 8) & 0xff) - 128;

		atomic_inc(&n_refused);
		pr_emerg("k618_load: %u/%u %s: refused (errno %d, %llu ms)%s%s\n", n, total, name,
			 err, dt, args ? " with " : "", args ?: "");
	} else if (ret == (1 << 8)) {
		atomic_inc(&n_refused);
		pr_emerg("k618_load: %u/%u %s: refused (%llu ms)%s%s\n", n, total, name,
			 dt, args ? " with " : "", args ?: "");
	} else if (ret > 0) {
		atomic_inc(&n_noloader);
		pr_emerg("k618_load: %u/%u %s: no loader (status %#x, %llu ms)\n", n, total, name,
			 ret, dt);
	} else {
		atomic_inc(&n_noloader);
		pr_emerg("k618_load: %u/%u %s: could not run %s (%d, %llu ms)\n", n, total, name,
			 helper, ret, dt);
	}
	kfree(args);
	kfree(path);
}

enum mod_state {
	MOD_PENDING = 0,
	MOD_READY = 1,
	MOD_RUNNING = 2,
	MOD_DONE = 3,
};

struct batch_node {
	const char *name;
	char norm_name[80];
	int indeg;
	int height;
	int head;
	enum mod_state state;
};

struct batch_dag {
	struct batch_node *nodes;
	int *edge_to;
	int *edge_next;
	unsigned int total;
	unsigned int n_edges;
	unsigned int max_edges;
	unsigned int done;
	unsigned int inflight;
	bool edge_overflow;
	spinlock_t lock;
	wait_queue_head_t wq;
};

struct worker_ctx {
	struct batch_dag *dag;
	struct completion finished;
};

static int find_node(const struct batch_dag *dag, const char *tok)
{
	char want[80];
	const char *slash = strrchr(tok, '/');
	unsigned int i;

	if (slash)
		tok = slash + 1;
	norm(want, sizeof(want), tok);
	if (!want[0])
		return -1;
	for (i = 0; i < dag->total; i++)
		if (!strcmp(dag->nodes[i].norm_name, want))
			return (int)i;
	return -1;
}

/* Add directed edge u -> v (u must finish before v starts), deduplicating. */
static void add_edge(struct batch_dag *dag, int u, int v)
{
	int e;

	if (u < 0 || v < 0 || u == v)
		return;
	for (e = dag->nodes[u].head; e >= 0; e = dag->edge_next[e])
		if (dag->edge_to[e] == v)
			return;
	if (dag->n_edges >= dag->max_edges) {
		dag->edge_overflow = true;
		return;
	}
	e = (int)dag->n_edges++;
	dag->edge_to[e] = v;
	dag->edge_next[e] = dag->nodes[u].head;
	dag->nodes[u].head = e;
	dag->nodes[v].indeg++;
}

static void parse_modules_dep(struct batch_dag *dag)
{
	char *path, *buf, *p, *line;
	size_t len = 0;

	path = kasprintf(GFP_KERNEL, "%s/modules.dep", mod_dir);
	if (!path)
		return;
	buf = read_all(path, &len);
	kfree(path);
	if (IS_ERR(buf))
		return;
	p = buf;
	while ((line = strsep(&p, "\n"))) {
		char *colon = strchr(line, ':');
		char *deps, *tok;
		int target;

		if (!colon)
			continue;
		*colon = '\0';
		target = find_node(dag, line);
		if (target < 0)
			continue;
		deps = colon + 1;
		while ((tok = strsep(&deps, " \t"))) {
			int dep;

			if (!*tok)
				continue;
			dep = find_node(dag, tok);
			if (dep >= 0)
				add_edge(dag, dep, target);
		}
	}
	kvfree(buf);
}

static void parse_modules_softdep(struct batch_dag *dag)
{
	char *path, *buf, *p, *line;
	size_t len = 0;

	path = kasprintf(GFP_KERNEL, "%s/modules.softdep", mod_dir);
	if (!path)
		return;
	buf = read_all(path, &len);
	kfree(path);
	if (IS_ERR(buf))
		return;
	p = buf;
	while ((line = strsep(&p, "\n"))) {
		char *tok, *rest = line;
		int target;
		bool in_pre = false;

		if (strncmp(line, "softdep ", 8))
			continue;
		strsep(&rest, " \t");	/* "softdep" */
		while (rest && (*rest == ' ' || *rest == '\t'))
			rest++;
		tok = strsep(&rest, " \t");
		if (!tok || !*tok)
			continue;
		target = find_node(dag, tok);
		if (target < 0)
			continue;
		while (rest && (tok = strsep(&rest, " \t"))) {
			int dep;

			if (!*tok)
				continue;
			if (!strcmp(tok, "pre:")) {
				in_pre = true;
				continue;
			}
			if (!strcmp(tok, "post:")) {
				in_pre = false;
				continue;
			}
			if (!in_pre)
				continue;
			dep = find_node(dag, tok);
			if (dep >= 0)
				add_edge(dag, dep, target);
		}
	}
	kvfree(buf);
}

static bool has_ready_or_finished(struct batch_dag *dag)
{
	unsigned int i;

	if (dag->done >= dag->total)
		return true;
	for (i = 0; i < dag->total; i++)
		if (dag->nodes[i].state == MOD_READY)
			return true;
	return dag->inflight == 0;
}

static int pick_next_locked(struct batch_dag *dag)
{
	int best = -1;
	unsigned int i;

	for (i = 0; i < dag->total; i++) {
		if (dag->nodes[i].state != MOD_READY)
			continue;
		if (best < 0 || dag->nodes[i].height > dag->nodes[best].height)
			best = (int)i;
	}
	if (best >= 0) {
		dag->nodes[best].state = MOD_RUNNING;
		dag->inflight++;
	}
	return best;
}

static int load_worker(void *data)
{
	struct worker_ctx *ctx = data;
	struct batch_dag *dag = ctx->dag;

	for (;;) {
		unsigned long flags;
		int idx, e;
		unsigned int seq;

		spin_lock_irqsave(&dag->lock, flags);
		while ((idx = pick_next_locked(dag)) < 0) {
			if (dag->done >= dag->total || dag->inflight == 0) {
				spin_unlock_irqrestore(&dag->lock, flags);
				complete(&ctx->finished);
				return 0;
			}
			spin_unlock_irqrestore(&dag->lock, flags);
			wait_event(dag->wq, ({
				bool awake;
				unsigned long f2;

				spin_lock_irqsave(&dag->lock, f2);
				awake = has_ready_or_finished(dag);
				spin_unlock_irqrestore(&dag->lock, f2);
				awake;
			}));
			spin_lock_irqsave(&dag->lock, flags);
		}
		spin_unlock_irqrestore(&dag->lock, flags);

		seq = (unsigned int)atomic_inc_return(&load_seq);
		load_one(dag->nodes[idx].name, seq, dag->total, false);

		spin_lock_irqsave(&dag->lock, flags);
		dag->nodes[idx].state = MOD_DONE;
		dag->inflight--;
		dag->done++;
		for (e = dag->nodes[idx].head; e >= 0; e = dag->edge_next[e]) {
			int dep_of = dag->edge_to[e];

			if (dag->nodes[dep_of].indeg > 0)
				dag->nodes[dep_of].indeg--;
			if (dag->nodes[dep_of].indeg == 0 &&
			    dag->nodes[dep_of].state == MOD_PENDING)
				dag->nodes[dep_of].state = MOD_READY;
		}
		wake_up_all(&dag->wq);
		spin_unlock_irqrestore(&dag->lock, flags);
	}
}

static void run_serial(char *buf, unsigned int total)
{
	char *p = buf, *line;
	unsigned int n = 0;

	while ((line = strsep(&p, "\n"))) {
		if (!*line)
			continue;
		load_one(line, ++n, total, true);
		if (stop_after && (unsigned int)atomic_read(&n_died) >= stop_after) {
			pr_emerg("k618_load: stopping: %d of them died\n", atomic_read(&n_died));
			break;
		}
	}
}

static bool run_parallel(char *buf, unsigned int total, unsigned int nworkers)
{
	struct batch_dag dag = {};
	struct worker_ctx *ctxs = NULL;
	char *p = buf, *line;
	unsigned int i, started = 0;
	int pass;

	dag.total = total;
	dag.max_edges = max(total * 32U, 4096U);
	dag.nodes = kvcalloc(total, sizeof(*dag.nodes), GFP_KERNEL);
	dag.edge_to = kvcalloc(dag.max_edges, sizeof(*dag.edge_to), GFP_KERNEL);
	dag.edge_next = kvcalloc(dag.max_edges, sizeof(*dag.edge_next), GFP_KERNEL);
	ctxs = kcalloc(nworkers, sizeof(*ctxs), GFP_KERNEL);
	if (!dag.nodes || !dag.edge_to || !dag.edge_next || !ctxs) {
		kfree(ctxs);
		kvfree(dag.edge_next);
		kvfree(dag.edge_to);
		kvfree(dag.nodes);
		return false;
	}

	i = 0;
	while ((line = strsep(&p, "\n")) && i < dag.total) {
		if (!*line)
			continue;
		dag.nodes[i].name = line;
		norm(dag.nodes[i].norm_name, sizeof(dag.nodes[i].norm_name), line);
		dag.nodes[i].head = -1;
		dag.nodes[i].height = 1;
		dag.nodes[i].state = MOD_PENDING;
		i++;
	}
	dag.total = i;

	parse_modules_dep(&dag);
	parse_modules_softdep(&dag);
	if (dag.edge_overflow) {
		pr_warn("k618_load: dependency edge table overflow; falling back to serial\n");
		kfree(ctxs);
		kvfree(dag.edge_next);
		kvfree(dag.edge_to);
		kvfree(dag.nodes);
		return false;
	}

	/* Compute critical-path height (reverse topological passes) so deep chains start first. */
	for (pass = 0; pass < 4; pass++) {
		bool changed = false;
		int u;

		for (u = (int)dag.total - 1; u >= 0; u--) {
			int e;

			for (e = dag.nodes[u].head; e >= 0; e = dag.edge_next[e]) {
				int v = dag.edge_to[e];

				if (dag.nodes[v].height + 1 > dag.nodes[u].height) {
					dag.nodes[u].height = dag.nodes[v].height + 1;
					changed = true;
				}
			}
		}
		if (!changed)
			break;
	}

	spin_lock_init(&dag.lock);
	init_waitqueue_head(&dag.wq);
	for (i = 0; i < dag.total; i++)
		if (dag.nodes[i].indeg == 0)
			dag.nodes[i].state = MOD_READY;

	pr_emerg("k618_load: parallel DAG (%u modules, %u edges, %u workers)\n",
		 dag.total, dag.n_edges, nworkers);

	for (i = 0; i < nworkers; i++) {
		struct task_struct *t;

		ctxs[i].dag = &dag;
		init_completion(&ctxs[i].finished);
		t = kthread_run(load_worker, &ctxs[i], "k618_load/%u", i);
		if (IS_ERR(t)) {
			complete(&ctxs[i].finished);
			continue;
		}
		started++;
	}
	if (started == 0) {
		/* All kthread_run() failed: fall back to serial load inside current thread. */
		for (i = 0; i < dag.total; i++)
			load_one(dag.nodes[i].name, i + 1, dag.total, true);
	} else {
		for (i = 0; i < nworkers; i++)
			wait_for_completion(&ctxs[i].finished);
		/* Safety net in case a softdep/dep cycle left any module pending. */
		if (dag.done < dag.total) {
			pr_warn("k618_load: %u modules remained after DAG pass; loading serially\n",
				dag.total - dag.done);
			for (i = 0; i < dag.total; i++) {
				if (dag.nodes[i].state != MOD_DONE) {
					unsigned int seq = (unsigned int)atomic_inc_return(&load_seq);

					load_one(dag.nodes[i].name, seq, dag.total, true);
				}
			}
		}
	}

	kfree(ctxs);
	kvfree(dag.edge_next);
	kvfree(dag.edge_to);
	kvfree(dag.nodes);
	return true;
}

static int __init k618_load_init(void)
{
	unsigned int total = 0, nworkers;
	unsigned long long t_start;
	char *buf, *p;
	size_t len = 0;

	p = kasprintf(GFP_KERNEL, "%s/modules.options", mod_dir);
	if (p) {
		opts_text = read_all(p, &len);
		if (IS_ERR(opts_text))
			opts_text = NULL;
		kfree(p);
	}
	cmdline_text = read_all("/proc/cmdline", &len);
	if (IS_ERR(cmdline_text))
		cmdline_text = NULL;
	flush = symbol_get(k618_probe_flush);
	buf = read_all(list_path, &len);
	if (IS_ERR(buf)) {
		pr_emerg("k618_load: no list %s (%ld)\n", list_path, PTR_ERR(buf));
		if (flush)
			symbol_put(k618_probe_flush);
		kvfree(opts_text);
		kvfree(cmdline_text);
		opts_text = cmdline_text = NULL;
		return 0;
	}
	for (p = buf; *p; p++)
		if (*p == '\n')
			total++;
	if (len && buf[len - 1] != '\n')
		total++;
	t_start = now_ms();
	pr_emerg("k618_load: %u modules from %s, by %s, at %llu ms\n", total, list_path, helper,
		 t_start);
	if (delay_ms)
		msleep(delay_ms);

	if (stop_after || delay_ms || jobs == 1 || total <= 1) {
		nworkers = 1;
	} else {
		nworkers = jobs ? jobs : num_online_cpus();
		nworkers = clamp(nworkers, 1U, min(total, 8U));
	}

	if (nworkers > 1) {
		char *copy = kvmalloc(len + 1, GFP_KERNEL);

		if (copy) {
			memcpy(copy, buf, len + 1);
			if (!run_parallel(copy, total, nworkers))
				run_serial(buf, total);
			kvfree(copy);
		} else {
			run_serial(buf, total);
		}
	} else {
		run_serial(buf, total);
	}

	pr_emerg("k618_load: done: %d loaded, %d refused, %d died, %d not tried of %u (%llu ms), at %llu ms\n",
		 atomic_read(&n_loaded), atomic_read(&n_refused), atomic_read(&n_died),
		 atomic_read(&n_noloader), total, now_ms() - t_start, now_ms());
	kvfree(buf);
	kvfree(opts_text);
	kvfree(cmdline_text);
	opts_text = cmdline_text = NULL;
	if (flush) {
		flush(flush_ms);
		symbol_put(k618_probe_flush);
		flush = NULL;
	}
	return 0;
}
module_init(k618_load_init);

MODULE_DESCRIPTION("6.18 batch module loader with dependency-aware parallel scheduling");
/* 6.18 exports the VFS's own calls into a namespace a module has to name (filp_open here) */
MODULE_IMPORT_NS("ANDROID_GKI_VFS_internal_I_am_really_a_filesystem_and_am_NOT_a_driver");
MODULE_LICENSE("GPL");
