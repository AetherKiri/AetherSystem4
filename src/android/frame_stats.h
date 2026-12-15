#ifndef ALICEHUB_ANDROID_FRAME_STATS_H
#define ALICEHUB_ANDROID_FRAME_STATS_H

/* Include once per engine library, in the translation unit that presents frames. */
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { FRAME_STATS_WINDOW = 120 };
static int frame_stats_active;
static pthread_mutex_t frame_stats_lock = PTHREAD_MUTEX_INITIALIZER;
static int64_t frame_stats_previous_ns = -1;
static uint32_t frame_stats_samples_us[FRAME_STATS_WINDOW];
static unsigned frame_stats_count, frame_stats_next;

static inline int frame_stats_enabled(void)
{
	return __atomic_load_n(&frame_stats_active, __ATOMIC_RELAXED);
}

static inline void frame_stats_clear_locked(int64_t previous_ns)
{
	frame_stats_previous_ns = previous_ns;
	frame_stats_next = frame_stats_count = 0;
}

static inline void frame_stats_reset(void)
{
	pthread_mutex_lock(&frame_stats_lock);
	frame_stats_clear_locked(-1);
	pthread_mutex_unlock(&frame_stats_lock);
}

static inline void frame_stats_set_enabled(int enabled)
{
	pthread_mutex_lock(&frame_stats_lock);
	frame_stats_clear_locked(-1);
	__atomic_store_n(&frame_stats_active, !!enabled, __ATOMIC_RELAXED);
	pthread_mutex_unlock(&frame_stats_lock);
}

static inline void frame_stats_record(int64_t now_ns)
{
	if (!frame_stats_enabled())
		return;
	pthread_mutex_lock(&frame_stats_lock);
	if (frame_stats_enabled()) {
		/* Idle menus, pauses and clock resets start a new window. */
		if (frame_stats_previous_ns < 0 || now_ns <= frame_stats_previous_ns ||
		    now_ns - frame_stats_previous_ns > 500000000) {
			frame_stats_clear_locked(now_ns);
		} else {
			int64_t delta_ns = now_ns - frame_stats_previous_ns;
			frame_stats_previous_ns = now_ns;
			uint32_t us = (uint32_t)((delta_ns + 500) / 1000);
			frame_stats_samples_us[frame_stats_next] = us ? us : 1;
			frame_stats_next = (frame_stats_next + 1) % FRAME_STATS_WINDOW;
			if (frame_stats_count < FRAME_STATS_WINDOW)
				frame_stats_count++;
		}
	}
	pthread_mutex_unlock(&frame_stats_lock);
}

static inline int frame_stats_compare(const void *a, const void *b)
{
	uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;
	return (x > y) - (x < y);
}

/* Nearest ranks in microseconds. Sort only on a HUD read, outside the lock. */
static inline uint64_t frame_stats_percentiles(void)
{
	uint32_t snapshot[FRAME_STATS_WINDOW];
	pthread_mutex_lock(&frame_stats_lock);
	unsigned n = frame_stats_count;
	memcpy(snapshot, frame_stats_samples_us, n * sizeof(*snapshot));
	pthread_mutex_unlock(&frame_stats_lock);
	if (!n)
		return 0;
	qsort(snapshot, n, sizeof(*snapshot), frame_stats_compare);
	uint32_t p95 = snapshot[(95 * n - 1) / 100];
	uint32_t p99 = snapshot[(99 * n - 1) / 100];
	return ((uint64_t)p95 << 32) | p99;
}

#if defined(__ANDROID__) && !defined(XSYSTEM4_EMBEDDED)
#include <jni.h>
#ifdef __cplusplus
extern "C" {
#endif

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_DeveloperDebugHud_nativeSetFrameStatsEnabled(
		JNIEnv *env, jclass cls, jboolean enabled)
{
	(void)env;
	(void)cls;
	frame_stats_set_enabled(enabled);
}

JNIEXPORT jlong JNICALL
Java_io_github_kichikuou_xsystem4_DeveloperDebugHud_nativeGetFramePercentiles(
		JNIEnv *env, jclass cls)
{
	(void)env;
	(void)cls;
	return (jlong)frame_stats_percentiles();
}

#ifdef __cplusplus
}
#endif
#endif
#endif
