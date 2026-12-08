import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
XSYS4 = ROOT / "xsystem4"


def extract_c_function(rel_path: str, signature_prefix: str) -> str:
    src = (XSYS4 / rel_path).read_text(encoding="utf-8").replace("\r\n", "\n")
    pattern = re.compile(r"^" + re.escape(signature_prefix) + r"\b", re.MULTILINE)
    m = pattern.search(src)
    if not m:
        raise AssertionError(f"Could not find {signature_prefix!r} in {rel_path}")
    start = m.start()
    brace = src.find("{", m.end())
    if brace < 0:
        raise AssertionError(f"No body for {signature_prefix!r} in {rel_path}")
    depth = 0
    in_str = False
    in_chr = False
    in_line_comment = False
    in_block_comment = False
    i = brace
    while i < len(src):
        ch = src[i]
        nxt = src[i + 1] if i + 1 < len(src) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 1
        elif in_str:
            if ch == "\\":
                i += 1
            elif ch == '"':
                in_str = False
        elif in_chr:
            if ch == "\\":
                i += 1
            elif ch == "'":
                in_chr = False
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch == '"':
                in_str = True
            elif ch == "'":
                in_chr = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start : i + 1]
        i += 1
    raise AssertionError(f"Unclosed brace for {signature_prefix!r} in {rel_path}")


def run_c_program(source: str, extra_flags=None):
    flags = list(extra_flags or [])
    with tempfile.TemporaryDirectory() as tmp:
        c_file = Path(tmp) / "test.c"
        exe = Path(tmp) / "test"
        c_file.write_text(source, encoding="utf-8")
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", *flags, str(c_file), "-o", str(exe)],
            check=True,
        )
        subprocess.run([str(exe)], check=True)


class AndroidBackgroundBlackScreenRegressionTests(unittest.TestCase):
    def test_did_enter_background_immediately_drives_sdl_blocking_pause_real_c(self):
        fn_did_bg = extract_c_function("src/input.c", "static void on_app_did_enter_background")
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

typedef uint32_t Uint32;
enum {
    SDL_PEEKEVENT = 1,
    SDL_GETEVENT = 2,
    SDL_APP_WILLENTERBACKGROUND = 0x103,
    SDL_APP_DIDENTERBACKGROUND = 0x104,
    SDL_APP_WILLENTERFOREGROUND = 0x105,
    SDL_APP_DIDENTERFOREGROUND = 0x106,
};
typedef struct { Uint32 type; } SDL_Event;

/* Faithful model of SDL2 2.30.9 Android_PumpEvents_Blocking() */
static SDL_Event queue[32];
static int queue_len = 0;
static int pause_sem = 0;
static int resume_sem = 0;
static int is_pausing = 0;
static int is_paused = 0;
static int backup_done = 0;
static int sdl_audio_paused = 0;
static int egl_restores = 0;

static void push_ev(Uint32 type) {
    queue[queue_len++] = (SDL_Event){ .type = type };
}

static int SDL_PeepEvents(SDL_Event *events, int numevents, int action, Uint32 minType, Uint32 maxType) {
    int out = 0, kept = 0;
    for (int i = 0; i < queue_len; i++) {
        if (queue[i].type >= minType && queue[i].type <= maxType && (action == SDL_PEEKEVENT || out < numevents)) {
            if (events && out < numevents)
                events[out] = queue[i];
            out++;
            if (action == SDL_GETEVENT)
                continue;
        }
        if (action == SDL_GETEVENT)
            queue[kept++] = queue[i];
    }
    if (action == SDL_GETEVENT)
        queue_len = kept;
    return out;
}

static int num_events(Uint32 type) {
    return SDL_PeepEvents(NULL, 0, SDL_PEEKEVENT, type, type);
}

static void SDL_PumpEvents(void) {
    if (is_paused) {
        backup_done = 1;
        sdl_audio_paused = 1;
        /* Simulate Android_ResumeSem firing when returning to foreground */
        if (resume_sem > 0) {
            resume_sem--;
            is_paused = 0;
            push_ev(SDL_APP_WILLENTERFOREGROUND);
            push_ev(SDL_APP_DIDENTERFOREGROUND);
            sdl_audio_paused = 0;
            egl_restores++;
            backup_done = 0;
        }
        return;
    }
    if (is_pausing || pause_sem > 0) {
        if (!is_pausing) {
            pause_sem--;
            push_ev(SDL_APP_WILLENTERBACKGROUND);
            push_ev(SDL_APP_DIDENTERBACKGROUND);
        }
        if (num_events(SDL_APP_DIDENTERBACKGROUND) > pause_sem) {
            is_pausing = 1;
        } else {
            is_pausing = 0;
            is_paused = 1;
        }
    }
}
""" + fn_did_bg + r"""
int main(void) {
    /* 1. UI thread signals nativePause(). First pump enqueues WILL+DID and sets isPausing=1. */
    pause_sem = 1;
    SDL_PumpEvents();
    assert(is_pausing == 1 && is_paused == 0 && backup_done == 0 && sdl_audio_paused == 0);

    /* 2. handle_events pops WILLENTERBACKGROUND and DIDENTERBACKGROUND, then calls on_app_did_enter_background(). */
    SDL_Event popped[2];
    assert(SDL_PeepEvents(popped, 2, SDL_GETEVENT, SDL_APP_WILLENTERBACKGROUND, SDL_APP_DIDENTERBACKGROUND) == 2);
    on_app_did_enter_background();

    /* Must have ALREADY detached EGL (backup_done=1) and paused SDL audio without needing a 3rd frame! */
    assert(is_paused == 1);
    assert(backup_done == 1);
    assert(sdl_audio_paused == 1);

    /* 3. Now simulate resume_sem=1 already queued when pausing (quick switch): wakes and restores EGL immediately. */
    is_paused = 0;
    backup_done = 0;
    sdl_audio_paused = 0;
    pause_sem = 1;
    resume_sem = 1;
    SDL_PumpEvents();
    assert(SDL_PeepEvents(popped, 2, SDL_GETEVENT, SDL_APP_WILLENTERBACKGROUND, SDL_APP_DIDENTERBACKGROUND) == 2);
    on_app_did_enter_background();
    assert(is_paused == 0 && egl_restores == 1 && sdl_audio_paused == 0);
    assert(num_events(SDL_APP_DIDENTERFOREGROUND) == 1);
    return 0;
}
"""
        run_c_program(code, ["-D__ANDROID__"])

    def test_gfx_android_delay_pauses_bgm_and_detaches_egl_for_short_and_long_sleeps_real_c(self):
        fn_consume = extract_c_function("src/video.c", "bool gfx_android_consume_lifecycle_event")
        fn_pump = extract_c_function("src/video.c", "void gfx_android_pump_lifecycle")
        fn_delay = extract_c_function("src/video.c", "void gfx_android_delay")
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

typedef uint32_t Uint32;
enum {
    SDL_PEEKEVENT = 1,
    SDL_GETEVENT = 2,
    SDL_APP_WILLENTERBACKGROUND = 0x103,
    SDL_APP_DIDENTERBACKGROUND = 0x104,
    SDL_APP_WILLENTERFOREGROUND = 0x105,
    SDL_APP_DIDENTERFOREGROUND = 0x106,
};
typedef struct { Uint32 type; } SDL_Event;

static SDL_Event queue[32];
static int queue_len = 0;
static Uint32 fake_ticks = 0;
static int64_t s_frame_sleep_ns = 0;
static int s_delay_will_bg_handled = 0;
static int s_delay_did_fg_handled = 0;
static int pause_sem = 0;
static int is_pausing = 0;
static int is_paused = 0;
static int backup_done_count = 0;
static int bg_calls = 0, fg_calls = 0, restore_calls = 0, flush_calls = 0;
static bool mixer_bg = false;
static int mixer_bg_true_calls = 0, mixer_bg_false_calls = 0;

static bool sys_is_sdl_main_thread(void) { return true; }
static int64_t android_monotonic_ns(void) { return (int64_t)fake_ticks * 1000000LL; }
static Uint32 SDL_GetTicks(void) { return fake_ticks; }
static void SDL_Delay(Uint32 ms) { fake_ticks += ms; }

static void push_ev(Uint32 type) { queue[queue_len++] = (SDL_Event){ .type = type }; }

static int SDL_PeepEvents(SDL_Event *events, int numevents, int action, Uint32 minType, Uint32 maxType) {
    int out = 0, kept = 0;
    for (int i = 0; i < queue_len; i++) {
        if (queue[i].type >= minType && queue[i].type <= maxType && (action == SDL_PEEKEVENT || out < numevents)) {
            if (events && out < numevents)
                events[out] = queue[i];
            out++;
            if (action == SDL_GETEVENT)
                continue;
        }
        if (action == SDL_GETEVENT)
            queue[kept++] = queue[i];
    }
    if (action == SDL_GETEVENT)
        queue_len = kept;
    return out;
}

static void SDL_PumpEvents(void) {
    if (is_paused) {
        /* Entering blocking pause: EGL detached + audio paused, then simulated foreground return */
        assert(mixer_bg == true);
        backup_done_count++;
        fake_ticks += 500;
        is_paused = 0;
        push_ev(SDL_APP_WILLENTERFOREGROUND);
        push_ev(SDL_APP_DIDENTERFOREGROUND);
        return;
    }
    if (is_pausing || pause_sem > 0) {
        if (!is_pausing) {
            pause_sem--;
            push_ev(SDL_APP_WILLENTERBACKGROUND);
            push_ev(SDL_APP_DIDENTERBACKGROUND);
        }
        if (SDL_PeepEvents(NULL, 0, SDL_PEEKEVENT, SDL_APP_DIDENTERBACKGROUND, SDL_APP_DIDENTERBACKGROUND) > pause_sem) {
            is_pausing = 1;
        } else {
            is_pausing = 0;
            is_paused = 1;
        }
    }
}

void mixer_set_app_backgrounded(bool v) {
    mixer_bg = v;
    if (v) mixer_bg_true_calls++; else mixer_bg_false_calls++;
}
void savedata_flush_on_background(void) { flush_calls++; }
static void gfx_android_on_background(void) { bg_calls++; }
static void gfx_android_on_foreground(void) { fg_calls++; }
static void gfx_restore_window(void) { restore_calls++; }
""" + "\n".join([fn_consume, fn_pump, fn_delay]) + r"""
int main(void) {
    /* 1. Short sleep (ms <= 16, e.g. sact_Effect / sact_QuakeScreen): must still pause BGM and detach EGL! */
    pause_sem = 1;
    gfx_android_delay(16);
    assert(bg_calls == 1);
    assert(flush_calls == 1);
    assert(mixer_bg_true_calls == 1);
    assert(backup_done_count == 1);
    assert(fg_calls == 1);
    assert(restore_calls == 1);
    assert(mixer_bg_false_calls == 1);
    assert(mixer_bg == false);
    /* WILLENTERBACKGROUND & DIDENTERFOREGROUND stay queued for input.c, while DIDENTERBACKGROUND was drained */
    assert(SDL_PeepEvents(NULL, 0, SDL_PEEKEVENT, SDL_APP_DIDENTERBACKGROUND, SDL_APP_DIDENTERBACKGROUND) == 0);
    assert(gfx_android_consume_lifecycle_event(SDL_APP_WILLENTERBACKGROUND) == true);
    assert(gfx_android_consume_lifecycle_event(SDL_APP_DIDENTERFOREGROUND) == true);
    queue_len = 0;

    /* 2. Long sleep (ms == 128) handles another cycle cleanly too */
    pause_sem = 1;
    gfx_android_delay(128);
    assert(bg_calls == 2 && backup_done_count == 2 && fg_calls == 2 && restore_calls == 2);
    assert(mixer_bg == false);
    return 0;
}
"""
        run_c_program(code, ["-D__ANDROID__"])

    def test_ensure_current_gl_context_rebinds_surfaceless_and_recreates_dead_context_real_c(self):
        fn_get_surf = extract_c_function("src/video.c", "static void *android_get_window_egl_surface")
        fn_has_surf = extract_c_function("src/video.c", "static bool android_has_bound_draw_surface")
        fn_ensure = extract_c_function("src/video.c", "static SDL_GLContext ensure_current_gl_context")
        fn_release_ready = extract_c_function("src/video.c", "bool gfx_release_context_backup_if_ready")
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>

#define EGL_DRAW_SURFACE_ENUM 0x3059
#define ANDROID_LOG_WARN 5
#define ANDROID_LOG_ERROR 6
#define SDL_SYSWM_ANDROID 5
#define SDL_VERSION(x) do { (x)->major = 2; } while (0)

typedef void *SDL_Window;
typedef void *SDL_GLContext;
typedef struct {
    struct { int major; } version;
    int subsystem;
    struct {
        struct { void *window; void *surface; } android;
    } info;
} SDL_SysWMinfo;

static struct {
    SDL_Window *window;
    struct { SDL_GLContext context; } gl;
} sdl;

static bool gfx_initialized = true;
static bool gfx_force_gl_reset = false;
static bool s_android_in_background = false;
static bool last_swap_succeeded = false;
static void *backup_tex_list = (void *)0x1;
static bool has_backup_main_surface = true;

static void *mock_win_surface = NULL;
static void *mock_native_window = (void *)0x100;
static SDL_GLContext mock_tls_ctx = NULL;
static void *mock_egl_ctx = NULL;
static void *mock_egl_draw = NULL;
static bool mock_make_current_fails = false;
static int make_current_null_calls = 0;
static int make_current_bind_calls = 0;
static int create_context_calls = 0;
static int delete_context_calls = 0;
static int release_backup_calls = 0;
static int recover_calls = 0;
static bool mock_needs_reset = false;
static void *next_rep_ctx = (void *)0xDEAD2;

static bool is_app_in_background(void) { return s_android_in_background; }
static int __android_log_print(int prio, const char *tag, const char *fmt, ...) {
    (void)prio; (void)tag; (void)fmt; return 0;
}
static const char *SDL_GetError(void) { return "mock_error"; }
static bool SDL_GetWindowWMInfo(SDL_Window *w, SDL_SysWMinfo *info) {
    if (!w) return false;
    info->subsystem = SDL_SYSWM_ANDROID;
    info->info.android.window = mock_native_window;
    info->info.android.surface = mock_win_surface;
    return true;
}
static SDL_GLContext SDL_GL_GetCurrentContext(void) { return mock_tls_ctx; }
static int SDL_GL_MakeCurrent(SDL_Window *w, SDL_GLContext ctx) {
    (void)w;
    if (!ctx) {
        make_current_null_calls++;
        mock_tls_ctx = NULL;
        mock_egl_ctx = NULL;
        mock_egl_draw = NULL;
        return 0;
    }
    make_current_bind_calls++;
    if (mock_make_current_fails)
        return -1;
    mock_tls_ctx = ctx;
    mock_egl_ctx = ctx;
    mock_egl_draw = mock_win_surface;
    return 0;
}
static SDL_GLContext SDL_GL_CreateContext(SDL_Window *w) {
    (void)w;
    create_context_calls++;
    mock_tls_ctx = next_rep_ctx;
    mock_egl_ctx = next_rep_ctx;
    mock_egl_draw = mock_win_surface;
    return next_rep_ctx;
}
static void SDL_GL_DeleteContext(SDL_GLContext ctx) { (void)ctx; delete_context_calls++; }
static void *mock_get_cur_ctx(void) { return mock_egl_ctx; }
static void *mock_get_cur_surf(int which) { assert(which == EGL_DRAW_SURFACE_ENUM); return mock_egl_draw; }
static void *(*s_pfn_egl_cur_ctx)(void) = mock_get_cur_ctx;
static void *(*s_pfn_egl_cur_surf)(int) = mock_get_cur_surf;

static bool gfx_needs_gl_reset(void) { return mock_needs_reset || gfx_force_gl_reset; }
static bool gfx_recover_gl_if_needed(void) { recover_calls++; gfx_force_gl_reset = false; mock_needs_reset = false; return true; }
static void gfx_release_context_backup(void) { release_backup_calls++; backup_tex_list = NULL; has_backup_main_surface = false; }
""" + "\n".join([fn_get_surf, fn_has_surf, fn_ensure, fn_release_ready]) + r"""
int main(void) {
    int dummy_win = 1;
    sdl.window = (SDL_Window *)&dummy_win;
    sdl.gl.context = (SDL_GLContext)0xC001;

    /* Case 1: Surfaceless context trap (TLS ctx non-NULL, EGL bound to EGL_NO_SURFACE, new win_surf S2 exists). */
    mock_win_surface = (void *)0x5002;
    mock_tls_ctx = sdl.gl.context;
    mock_egl_ctx = sdl.gl.context;
    mock_egl_draw = NULL; /* EGL_NO_SURFACE */
    assert(!android_has_bound_draw_surface());
    SDL_GLContext cur = ensure_current_gl_context(true);
    assert(cur == sdl.gl.context);
    assert(make_current_null_calls == 1 && make_current_bind_calls == 1);
    assert(mock_egl_draw == mock_win_surface);
    assert(android_has_bound_draw_surface());

    /* Case 2: Backup must NOT be released before last_swap_succeeded is true on Android. */
    last_swap_succeeded = false;
    assert(!gfx_release_context_backup_if_ready());
    assert(release_backup_calls == 0);
    last_swap_succeeded = true;
    assert(gfx_release_context_backup_if_ready());
    assert(release_backup_calls == 1);

    /* Case 3: Stale/dead EGLContext against valid win_surf -> recreate context & flag forced GL reset. */
    mock_make_current_fails = true;
    mock_tls_ctx = NULL;
    mock_egl_ctx = NULL;
    mock_egl_draw = NULL;
    /* When allow_recreate == false (background backup), must NOT create a new context */
    assert(ensure_current_gl_context(false) == NULL);
    assert(create_context_calls == 0);
    /* When allow_recreate == true (foreground recovery), must recreate & update sdl.gl.context */
    cur = ensure_current_gl_context(true);
    assert(cur == next_rep_ctx);
    assert(sdl.gl.context == next_rep_ctx);
    assert(create_context_calls == 1 && delete_context_calls == 1);
    assert(gfx_force_gl_reset == true);

    /* Case 4: Window has EGL_NO_SURFACE -> backup must stay retained even if last_swap_succeeded was true. */
    backup_tex_list = (void *)0x1;
    has_backup_main_surface = true;
    mock_win_surface = NULL;
    assert(!android_has_bound_draw_surface());
    assert(!gfx_release_context_backup_if_ready());
    assert(backup_tex_list != NULL);
    return 0;
}
"""
        run_c_program(code, ["-D__ANDROID__"])

    def test_gfx_swap_recovers_from_egl_context_lost_and_bad_surface_real_c(self):
        fn_get_surf = extract_c_function("src/video.c", "static void *android_get_window_egl_surface")
        fn_has_surf = extract_c_function("src/video.c", "static bool android_has_bound_draw_surface")
        fn_swap = extract_c_function("src/video.c", "void gfx_swap")
        code = r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdarg.h>
#include <time.h>

#define EGL_DRAW_SURFACE_ENUM 0x3059
#define ANDROID_LOG_WARN 5
#define ANDROID_FRAME_PERIOD_NS 16666667LL
#define SDL_SYSWM_ANDROID 5
#define SDL_VERSION(x) do { (x)->major = 2; } while (0)

typedef unsigned int GLuint;
typedef int GLint;
typedef unsigned char GLboolean;
typedef float mat4[4][4];
#define MAT4(a0,a1,a2,a3,b0,b1,b2,b3,c0,c1,c2,c3,d0,d1,d2,d3) \
    {{a0,b0,c0,d0},{a1,b1,c1,d1},{a2,b2,c2,d2},{a3,b3,c3,d3}}
#define GL_TRUE 1
#define GL_FALSE 0
#define GL_FRAMEBUFFER 1
#define GL_BLEND 2
#define GL_SCISSOR_TEST 3
#define GL_DEPTH_TEST 4
#define GL_CULL_FACE 5
#define GFX_RECTANGLE 1

typedef void *SDL_Window;
typedef void *SDL_GLContext;
typedef struct {
    struct { int major; } version;
    int subsystem;
    struct { struct { void *window; void *surface; } android; } info;
} SDL_SysWMinfo;
typedef struct { int refresh_rate; } SDL_DisplayMode;
typedef struct { GLuint handle; int w, h; } Texture;
struct shader { GLuint program; };
struct gfx_render_job {
    struct shader *shader;
    int shape;
    GLuint texture;
    float *world_transform;
    float *view_transform;
    void *data;
};

static struct {
    SDL_Window *window;
    int w, h;
    struct { int x, y, w, h; } viewport;
    struct { SDL_GLContext context; } gl;
} sdl = { .w = 800, .h = 600, .viewport = { 0, 0, 800, 600 } };

static struct shader default_shader = { .program = 1 };
static GLuint main_surface_fb = 2;
static Texture main_surface = { .handle = 3, .w = 800, .h = 600 };
static Texture *view = &main_surface;
static mat4 mw_transform = MAT4(1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1);
static bool gfx_initialized = true;
static bool gfx_force_gl_reset = false;
static bool in_gfx_swap = false;
static bool last_swap_succeeded = false;
static bool frame_presented_for_update_view = false;
static bool wait_vsync = false;
static bool s_android_in_background = false;
static unsigned resume_trace_swaps = 0;
static GLuint pinned_draw_tex = 0;
static bool pinned_draw_bound = false;
static int pinned_draw_depth = 0;
static void *backup_tex_list = NULL;
static bool has_backup_main_surface = false;

static void *s_adpf_session = NULL;
static int (*s_pfn_adpf_report)(void *, int64_t) = NULL;
static unsigned int (*s_pfn_egl_pres_time)(void *, void *, int64_t) = NULL;
static void *(*s_pfn_egl_cur_dpy)(void) = NULL;
static int64_t s_adpf_min_interval_ns = 16000000LL;
static int64_t s_last_adpf_report_ns = 0;
static int64_t s_last_frame_end_ns = 0;
static int64_t s_work_start_ns = 0;
static int64_t s_frame_sleep_ns = 0;
static int64_t s_work_cputime_start_ns = 0;

/* Mock EGL / GL / SDL state */
static void *mock_win_surface = (void *)0x5001;
static SDL_GLContext mock_tls_ctx = (SDL_GLContext)0xC001;
static void *mock_egl_ctx = (void *)0xC001;
static void *mock_egl_draw = (void *)0x5001;
static const char *mock_sdl_error = "";
static const char *next_swap_errors[4] = { NULL, NULL, NULL, NULL };
static int swap_call_idx = 0;
static int recover_calls = 0;
static int recover_saw_backup_alive = 0;
static int release_backup_calls = 0;
static int create_ctx_calls = 0;
static int make_current_null_calls = 0;
static int make_current_bind_calls = 0;
static bool gl_scissor = true, gl_depth = true, gl_cull = true, gl_blend = true;
static bool render_saw_clean_state = false;

static void *mock_get_cur_ctx(void) { return mock_egl_ctx; }
static void *mock_get_cur_surf(int which) { (void)which; return mock_egl_draw; }
static void *(*s_pfn_egl_cur_ctx)(void) = mock_get_cur_ctx;
static void *(*s_pfn_egl_cur_surf)(int) = mock_get_cur_surf;

static bool is_app_in_background(void) { return s_android_in_background; }
static int __android_log_print(int prio, const char *tag, const char *fmt, ...) { (void)prio; (void)tag; (void)fmt; return 0; }
static void trace_resume_gl_state(const char *p) { (void)p; }
static int64_t android_monotonic_ns(void) { return 1000000LL; }
static int64_t android_thread_cputime_ns(void) { return 1000000LL; }
static void android_reset_pacer_timestamps(void) { s_last_frame_end_ns = 0; }
static int SDL_GetWindowDisplayIndex(SDL_Window *w) { (void)w; return 0; }
static int SDL_GetCurrentDisplayMode(int idx, SDL_DisplayMode *dm) { (void)idx; dm->refresh_rate = 60; return 0; }
static bool SDL_GetWindowWMInfo(SDL_Window *w, SDL_SysWMinfo *info) {
    if (!w) return false;
    info->subsystem = SDL_SYSWM_ANDROID;
    info->info.android.window = (void *)0x100;
    info->info.android.surface = mock_win_surface;
    return true;
}
static SDL_GLContext SDL_GL_GetCurrentContext(void) { return mock_tls_ctx; }
static void SDL_ClearError(void) { mock_sdl_error = ""; }
static const char *SDL_GetError(void) { return mock_sdl_error; }
static int SDL_GL_MakeCurrent(SDL_Window *w, SDL_GLContext ctx) {
    (void)w;
    if (!ctx) {
        make_current_null_calls++;
        mock_tls_ctx = NULL; mock_egl_ctx = NULL; mock_egl_draw = NULL;
        return 0;
    }
    make_current_bind_calls++;
    mock_tls_ctx = ctx; mock_egl_ctx = ctx; mock_egl_draw = mock_win_surface;
    return 0;
}
static SDL_GLContext SDL_GL_CreateContext(SDL_Window *w) {
    (void)w;
    create_ctx_calls++;
    SDL_GLContext rep = (SDL_GLContext)(uintptr_t)(0xD000 + create_ctx_calls);
    mock_tls_ctx = rep; mock_egl_ctx = rep; mock_egl_draw = mock_win_surface;
    return rep;
}
static void SDL_GL_DeleteContext(SDL_GLContext ctx) { (void)ctx; }
static void SDL_GL_SwapWindow(SDL_Window *w) {
    (void)w;
    const char *err = (swap_call_idx < 4) ? next_swap_errors[swap_call_idx] : NULL;
    swap_call_idx++;
    if (err)
        mock_sdl_error = err;
}

static GLboolean glIsEnabled(int cap) {
    if (cap == GL_SCISSOR_TEST) return gl_scissor;
    if (cap == GL_DEPTH_TEST) return gl_depth;
    if (cap == GL_CULL_FACE) return gl_cull;
    if (cap == GL_BLEND) return gl_blend;
    return GL_FALSE;
}
static void glDisable(int cap) {
    if (cap == GL_SCISSOR_TEST) gl_scissor = false;
    if (cap == GL_DEPTH_TEST) gl_depth = false;
    if (cap == GL_CULL_FACE) gl_cull = false;
    if (cap == GL_BLEND) gl_blend = false;
}
static void glEnable(int cap) {
    if (cap == GL_SCISSOR_TEST) gl_scissor = true;
    if (cap == GL_DEPTH_TEST) gl_depth = true;
    if (cap == GL_CULL_FACE) gl_cull = true;
    if (cap == GL_BLEND) gl_blend = true;
}
static void glBindFramebuffer(int t, GLuint fb) { (void)t; (void)fb; }
static void glViewport(int x, int y, int w, int h) { (void)x; (void)y; (void)w; (void)h; }
static void glColorMask(GLboolean r, GLboolean g, GLboolean b, GLboolean a) { (void)r; (void)g; (void)b; (void)a; }
static void apply_draw_target_color_mask(GLuint h) { (void)h; }
static void gfx_clear(void) {}
static void gfx_render(struct gfx_render_job *job) {
    (void)job;
    render_saw_clean_state = (!gl_scissor && !gl_depth && !gl_cull && !gl_blend);
}
static bool gfx_remap_texture(Texture *t) { (void)t; return true; }
static void gfx_refresh_viewport_if_needed(void) {}
static void gfx_update_frame_rate_counter(void) {}
static void modifier_on_frame(void) {}
static void gfx_release_context_backup(void) {
    release_backup_calls++;
    backup_tex_list = NULL;
    has_backup_main_surface = false;
}
static bool gfx_recover_gl_if_needed(void) {
    if (!gfx_force_gl_reset)
        return false;
    recover_calls++;
    if (has_backup_main_surface)
        recover_saw_backup_alive++;
    gfx_force_gl_reset = false;
    gfx_release_context_backup();
    return true;
}
""" + "\n".join([fn_get_surf, fn_has_surf, fn_swap]) + r"""
int main(void) {
    int dummy_win = 1;
    sdl.window = (SDL_Window *)&dummy_win;
    sdl.gl.context = mock_tls_ctx;

    /* 1. Backgrounded gfx_swap() must bail out early without touching swap or releasing backup. */
    s_android_in_background = true;
    has_backup_main_surface = true;
    gfx_swap();
    assert(swap_call_idx == 0 && !last_swap_succeeded && has_backup_main_surface);
    s_android_in_background = false;

    /* 2. EGL_CONTEXT_LOST reported on eglSwapBuffers(): backup MUST still be alive for recovery! */
    next_swap_errors[0] = "unable to show color buffer in an OS-native window: EGL_CONTEXT_LOST";
    next_swap_errors[1] = NULL;
    gfx_swap();
    assert(create_ctx_calls == 1);
    assert(recover_calls == 1);
    assert(recover_saw_backup_alive == 1);
    assert(swap_call_idx == 2);
    assert(last_swap_succeeded == true);
    assert(!has_backup_main_surface);
    assert(render_saw_clean_state == true);
    /* GL capabilities restored after FBO 0 blit */
    assert(gl_scissor && gl_depth && gl_cull && gl_blend);

    /* 3. EGL_BAD_SURFACE reported on eglSwapBuffers(): force MakeCurrent(NULL) + rebind & retry once. */
    swap_call_idx = 0;
    next_swap_errors[0] = "unable to show color buffer in an OS-native window: EGL_BAD_SURFACE";
    next_swap_errors[1] = NULL;
    has_backup_main_surface = true;
    gfx_swap();
    assert(make_current_null_calls == 2 && make_current_bind_calls == 1);
    assert(swap_call_idx == 2 && last_swap_succeeded && !has_backup_main_surface);

    /* 4. Persistent EGL_BAD_SURFACE on both attempt and retry: bounded retry, backup retained, last_swap_succeeded=false. */
    swap_call_idx = 0;
    next_swap_errors[0] = "EGL_BAD_SURFACE";
    next_swap_errors[1] = "EGL_BAD_SURFACE";
    has_backup_main_surface = true;
    gfx_swap();
    assert(swap_call_idx == 2);
    assert(last_swap_succeeded == false);
    assert(has_backup_main_surface == true);
    return 0;
}
"""
        run_c_program(code, ["-D__ANDROID__"])

    def test_android_lifecycle_and_effect_invariants(self):
        sdl_act = (ROOT / "project/app/src/main/java/org/libsdl/app/SDLActivity.java").read_text(encoding="utf-8")
        self.assertIn("if (!isActivityInMultiWindowMode())", sdl_act)
        self.assertIn("if (!isActivityInMultiWindowMode() || !mIsResumedCalled)", sdl_act)
        self.assertIn("public void onMultiWindowModeChanged(boolean isInMultiWindowMode)", sdl_act)

        sdl_surf = (ROOT / "project/app/src/main/java/org/libsdl/app/SDLSurface.java").read_text(encoding="utf-8")
        self.assertIn("public void ensureNativeSurfaceAttached()", sdl_surf)

        sact2 = (XSYS4 / "src/hll/SACT2.c").read_text(encoding="utf-8")
        self.assertEqual(sact2.count("gfx_android_pump_lifecycle();"), 2)

        x35_ev = (ROOT / "xsystem35/src/event.c").read_text(encoding="utf-8")
        self.assertIn("case SDL_APP_DIDENTERBACKGROUND:", x35_ev)


if __name__ == "__main__":
    unittest.main()
