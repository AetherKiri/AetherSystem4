/* Copyright (C) 2019 Nunuhara Cabbage <nunuhara@haniwa.technology>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://gnu.org/licenses/>.
 */

#include <stdlib.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#ifdef _WIN32
#include <malloc.h>
#endif

#ifdef __ANDROID__
#include <android/log.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#endif

#include "system4.h"
#include "system4/utfsjis.h"

bool sys_silent;

void (*sys_error_handler)(const char *msg) = NULL;
void (*sys_warning_handler)(const char *msg) = NULL;
void (*sys_exit_handler)(int code) = NULL;

#ifdef __ANDROID__
#define ALICEHUB_FULL_LOG_MAX_BYTES (6 * 1024 * 1024)
static pthread_mutex_t sys_full_log_mutex = PTHREAD_MUTEX_INITIALIZER;

void sys_full_log_write(const char *tag, const char *level, const char *msg)
{
	const char *path = getenv("ALICEHUB_FULL_LOG_PATH");
	if (!path || !*path || !msg)
		return;

	size_t msg_len = strlen(msg);
	while (msg_len > 0 && (msg[msg_len - 1] == '\n' || msg[msg_len - 1] == '\r'))
		msg_len--;
	if (msg_len == 0)
		return;

	struct timeval tv;
	gettimeofday(&tv, NULL);
	struct tm tm_buf;
	localtime_r(&tv.tv_sec, &tm_buf);

	char line[2048];
	int n = snprintf(line, sizeof(line), "%04d-%02d-%02d %02d:%02d:%02d.%03d [%s/%s] %.*s\n",
		tm_buf.tm_year + 1900, tm_buf.tm_mon + 1, tm_buf.tm_mday,
		tm_buf.tm_hour, tm_buf.tm_min, tm_buf.tm_sec, (int)(tv.tv_usec / 1000),
		level ? level : "INFO", tag ? tag : "libsys4",
		(int)(msg_len > 1900 ? 1900 : msg_len), msg);
	if (n <= 0)
		return;
	size_t write_len = (size_t)n < sizeof(line) ? (size_t)n : sizeof(line) - 1;
	if (line[write_len - 1] != '\n')
		line[write_len - 1] = '\n';

	bool is_fatal = (level && level[0] == 'F');
	if (is_fatal) {
		if (pthread_mutex_trylock(&sys_full_log_mutex) != 0)
			return;
	} else {
		pthread_mutex_lock(&sys_full_log_mutex);
	}

	/* Re-open with O_APPEND per write so clears or rotations from the UI process
	 * never strand native logs in an unlinked inode or rotated .1 backup. */
	int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
	if (fd >= 0) {
		struct stat st;
		if (fstat(fd, &st) == 0 && st.st_size >= ALICEHUB_FULL_LOG_MAX_BYTES) {
			close(fd);
			char backup[PATH_MAX + 4];
			snprintf(backup, sizeof(backup), "%s.1", path);
			rename(path, backup);
			fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
		}
		if (fd >= 0) {
			ssize_t unused_r = write(fd, line, write_len);
			(void)unused_r;
			close(fd);
		}
	}

	pthread_mutex_unlock(&sys_full_log_mutex);
}

static void sys_full_log_vwrite(const char *tag, const char *level, const char *fmt, va_list ap)
{
	const char *path = getenv("ALICEHUB_FULL_LOG_PATH");
	if (!path || !*path)
		return;
	char buf[1536];
	va_list copy;
	va_copy(copy, ap);
	vsnprintf(buf, sizeof(buf), fmt, copy);
	va_end(copy);
	sys_full_log_write(tag, level, buf);
}
#endif

mem_alloc void *_xmalloc(size_t size, const char *func)
{
	void *ptr = malloc(size ? size : 1);
	if (!ptr) {
		sys_error("*ERROR*(%s): Out of memory\n", func);
	}
	return ptr;
}

mem_alloc void *_xcalloc(size_t nmemb, size_t size, const char *func)
{
	void *ptr = calloc(nmemb ? nmemb : 1, size ? size : 1);
	if (!ptr) {
		sys_error("*ERROR*(%s): Out of memory\n", func);
	}
	return ptr;
}

mem_alloc void *_xrealloc(void *ptr, size_t size, const char *func)
{
	ptr = realloc(ptr, size ? size : 1);
	if (!ptr) {
		sys_error("*ERROR*(%s): Out of memory\n", func);
	}
	return ptr;
}

mem_alloc void *_xcalloc_aligned(size_t alignment, size_t size, const char *func)
{
	void *ptr;
	if (alignment == 0 || (alignment & (alignment - 1)) != 0)
		sys_error("*ERROR*(%s): Invalid alignment %zu\n", func, alignment);
	if (size > SIZE_MAX - (alignment - 1))
		sys_error("*ERROR*(%s): Out of memory\n", func);
	size = size ? ((size + alignment - 1) & ~(alignment - 1)) : alignment;
#ifdef _WIN32
	// aligned_alloc is C11, but not supported by MSVC's C runtime library.
	ptr = _aligned_malloc(size, alignment);
#elif defined(__ANDROID__)
	// aligned_alloc requires Android 9.0 or later.
	size_t posix_align = alignment < sizeof(void *) ? sizeof(void *) : alignment;
	if (posix_memalign(&ptr, posix_align, size) != 0)
		ptr = NULL;
#else
	ptr = aligned_alloc(alignment, size);
#endif
	if (!ptr) {
		sys_error("*ERROR*(%s): Out of memory\n", func);
	}
	memset(ptr, 0, size);
	return ptr;
}

void xfree_aligned(void *ptr)
{
#ifdef _WIN32
	_aligned_free(ptr);
#else
	free(ptr);
#endif
}

mem_alloc char *_xstrdup(const char *in, const char *func)
{
	char *out = strdup(in);
	if (!out) {
		sys_error("*ERROR*(%s): Out of memory\n", func);
	}
	return out;
}

mem_alloc void *xrealloc_array(void *dst, size_t old_nmemb, size_t new_nmemb, size_t size)
{
	size_t new_bytes, old_bytes;
	if (__builtin_mul_overflow(new_nmemb, size, &new_bytes) ||
	    __builtin_mul_overflow(old_nmemb, size, &old_bytes)) {
		sys_error("*ERROR*(%s): Out of memory\n", __func__);
	}
	dst = xrealloc(dst, new_bytes);
	if (new_bytes > old_bytes)
		memset((char*)dst + old_bytes, 0, new_bytes - old_bytes);
	return dst;
}

_Noreturn void sys_verror(const char *fmt, va_list ap)
{
	if (sys_error_handler) {
		char msg[4096];
		va_list copy;
		va_copy(copy, ap);
		vsnprintf(msg, 4096, fmt, copy);
		va_end(copy);
		sys_error_handler(msg);
	}
#ifdef __ANDROID__
	sys_full_log_vwrite("libsys4", "FATAL", fmt, ap);
	__android_log_vprint(ANDROID_LOG_FATAL, "libsys4", fmt, ap);
#else
	vfprintf(stderr, fmt, ap);
#endif
	sys_exit(1);
}

_Noreturn void sys_error(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	sys_verror(fmt, ap);
}

static int sys_engine_log_level(void)
{
#ifdef __ANDROID__
	const char *env = getenv("ALICEHUB_ENGINE_LOG_LEVEL");
	if (env && *env) {
		int lv = atoi(env);
		if (lv >= 1 && lv <= 5)
			return lv;
	}
#endif
	return 3;
}

void sys_vwarning(const char *fmt, va_list ap)
{
	if (sys_engine_log_level() < 2)
		return;
	if (sys_warning_handler) {
		char msg[1024];
		va_list copy;
		va_copy(copy, ap);
		vsnprintf(msg, sizeof(msg), fmt, copy);
		va_end(copy);
		sys_warning_handler(msg);
	}
#ifdef __ANDROID__
	sys_full_log_vwrite("libsys4", "WARN", fmt, ap);
	__android_log_vprint(ANDROID_LOG_WARN, "libsys4", fmt, ap);
#else
	vfprintf(stderr, fmt, ap);
#endif
}

void sys_warning(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	sys_vwarning(fmt, ap);
	va_end(ap);
}

void sys_vmessage(const char *fmt, va_list ap)
{
	if (sys_silent || sys_engine_log_level() < 3)
		return;
#ifdef __ANDROID__
	sys_full_log_vwrite("libsys4", "INFO", fmt, ap);
	__android_log_vprint(ANDROID_LOG_INFO, "libsys4", fmt, ap);
#else
	vprintf(fmt, ap);
#endif
	fflush(stdout);
}

void sys_message(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	sys_vmessage(fmt, ap);
	va_end(ap);
}

_Noreturn void sys_exit(int code)
{
	if (sys_exit_handler)
		sys_exit_handler(code);
	// TODO: cleanup
	exit(code);
}
