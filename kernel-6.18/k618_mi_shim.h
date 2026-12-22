/* SPDX-License-Identifier: GPL-2.0 */
#ifndef _K618_MI_SHIM_H
#define _K618_MI_SHIM_H

#include <linux/types.h>

typedef void (*k618_frame_cb_t)(pid_t pid);

extern void k618_shim_set_frame_cb(k618_frame_cb_t cb);

#endif /* _K618_MI_SHIM_H */
