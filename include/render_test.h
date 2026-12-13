// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef XSYSTEM4_RENDER_TEST_H
#define XSYSTEM4_RENDER_TEST_H

#include <stdint.h>

// Run once on a fresh SDL main thread. Discard all samples on a nonzero return.
int render_test_run(int height, int sprite_count, void (*on_sample)(int64_t interval_us));

#endif
