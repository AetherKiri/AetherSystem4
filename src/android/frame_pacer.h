#ifndef ALICEHUB_ANDROID_FRAME_PACER_H
#define ALICEHUB_ANDROID_FRAME_PACER_H

#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <time.h>

// Render thread only. The frame cap and the driver's swap interval are independent.
struct android_frame_pacer {
	int fps;
	int64_t period_ns;
	int64_t last_end_ns;
};

static inline void frame_pacer_init(struct android_frame_pacer *p, const char *rate)
{
	int fps = 60;
	if (rate && !strcmp(rate, "30"))
		fps = 30;
	else if (rate && !strcmp(rate, "90"))
		fps = 90;
	else if (rate && !strcmp(rate, "120"))
		fps = 120;
	p->fps = fps;
	p->period_ns = (1000000000LL + fps / 2) / fps;
	p->last_end_ns = 0;
}

static inline bool frame_pacer_vsync(const char *value, bool requested)
{
	if (value && (!strcmp(value, "off") || !strcmp(value, "0")))
		return false;
	if (value && (!strcmp(value, "on") || !strcmp(value, "1")))
		return true;
	return requested;
}

static inline int64_t android_monotonic_ns(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0;
	return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

// Hint only when exactly skipping intermediate refreshes. Leave the compositor
// half a refresh of headroom. A hint on a slower panel can cost a whole frame.
static inline int64_t frame_pacer_presentation(const struct android_frame_pacer *p,
		int hz, int64_t now_ns)
{
	if (p->last_end_ns <= 0 || now_ns < p->last_end_ns || hz <= 0 ||
	    p->fps <= 0 || hz < 2 * p->fps || hz % p->fps != 0)
		return 0;
	int64_t hint = p->last_end_ns + p->period_ns - 500000000LL / hz;
	return hint > now_ns ? hint : 0;
}

// Anchor to the previous deadline to absorb wake-up jitter. Work, swap blocking
// and explicit game sleeps already count towards the period. Rebase on a stall.
static inline int64_t frame_pacer_wait(struct android_frame_pacer *p, int64_t now_ns)
{
	if (p->last_end_ns > 0 && now_ns >= p->last_end_ns && p->period_ns > 0) {
		int64_t target = p->last_end_ns + p->period_ns;
		if (now_ns < target) {
			struct timespec ts;
			ts.tv_sec = (time_t)(target / 1000000000LL);
			ts.tv_nsec = (long)(target % 1000000000LL);
			while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL) == EINTR) {}
			now_ns = android_monotonic_ns();
		}
		if (now_ns >= target && now_ns - target <= 1500000LL) {
			p->last_end_ns = target;
			return now_ns;
		}
	}
	p->last_end_ns = now_ns;
	return now_ns;
}

// Without VSync, space actual submissions so variable render costs do not
// produce alternating short and long frames. With VSync, give the driver the
// frame first and wait only for any budget left after the blocking swap.
static inline void frame_pacer_before_swap(struct android_frame_pacer *p, bool vsync)
{
	if (!vsync)
		frame_pacer_wait(p, android_monotonic_ns());
}

static inline int64_t frame_pacer_after_swap(struct android_frame_pacer *p, bool vsync,
		int64_t after_swap_ns)
{
	return vsync ? frame_pacer_wait(p, after_swap_ns) : after_swap_ns;
}

#endif
