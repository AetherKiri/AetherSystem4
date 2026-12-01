#!/usr/bin/env python3
"""Regression tests for Rance 02 overheating fix and cross-platform encounter modifier."""

from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from test_modifier_injected_key_regressions import extract_function

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent


class Rance02OverheatingAndEncountTests(unittest.TestCase):
    def _compile_and_run(self, c_source: str, extra_sources=(), extra_flags=()):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "test.c"
            exe = Path(tmp) / "test"
            src.write_text(c_source, encoding="utf-8")
            cmd = [
                "cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                "-I", str(ROOT / "include"),
                str(src), *[str(s) for s in extra_sources],
                *extra_flags, "-o", str(exe),
            ]
            subprocess.run(cmd, check=True)
            subprocess.run([str(exe)], check=True)

    def test_sact_update_idle_pacing_and_update_view_detection(self):
        fn_has_uv = extract_function("src/hll/SACT2.c", "sact_ain_has_update_view")
        fn_update = extract_function("src/hll/SACT2.c", "sact_Update")
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum { VK_CONTROL = 0x11 };
struct ain { bool has_sys_service; bool has_update_view; };
static struct ain ain_r02 = { false, false };
static struct ain ain_r08 = { true, false };
static struct ain ain_r10 = { true, true };
static struct ain *ain = &ain_r02;

static const struct ain *s_update_view_ain = NULL;
static bool s_update_view_present = false;
static uint32_t s_last_update_ms = 0;
static bool s_has_last_update = false;

static bool scene_is_dirty = false;
static bool g_over_fps_sleep = true;
static bool g_msg_skipping = false;
static bool g_ctrl_down = false;
static bool g_dirty_on_mod_frame = false;
static uint32_t g_ticks = 1000;
static int g_swaps = 0;
static int g_mod_frames = 0;
static int g_sleep_calls = 0;
static uint32_t g_last_sleep_ms = 0;
static int g_lib_lookups = 0;

static int ain_get_library(struct ain *a, const char *name) {
    ++g_lib_lookups;
    return (a && a->has_sys_service && !strcmp(name, "SystemService")) ? 1 : -1;
}
static int ain_get_library_function(struct ain *a, int lib, const char *name) {
    return (a && lib == 1 && a->has_update_view && !strcmp(name, "UpdateView")) ? 2 : -1;
}
static bool StoatSpriteEngine_SYSTEM_GetConfigOverFrameRateSleep(void) { return g_over_fps_sleep; }
static bool StoatSpriteEngine_SYSTEM_GetReadMessageSkipping(void) { return g_msg_skipping; }
static bool key_is_down(int code) { return code == VK_CONTROL && g_ctrl_down; }
static void gfx_idle_frame_sleep(uint32_t ms) { ++g_sleep_calls; g_last_sleep_ms = ms; g_ticks += ms; }
static void handle_events(void) {}
static void sprite_call_plugins(void) {}
static void scene_render(void) {}
static void gfx_swap(void) { ++g_swaps; }
static void gfx_mark_frame_presented(void) {}
static void gfx_clear_frame_presented(void) {}
static void modifier_on_frame(void) {
    ++g_mod_frames;
    if (g_dirty_on_mod_frame)
        scene_is_dirty = true;
}
static uint32_t SDL_GetTicks(void) { return g_ticks; }

""" + fn_has_uv + "\n" + fn_update + r"""

int main(void) {
    /* 1. Rance 02 (no SystemService.UpdateView): dirty frame updates timestamp without idle sleep. */
    scene_is_dirty = true;
    sact_Update();
    assert(g_swaps == 1 && !scene_is_dirty && g_sleep_calls == 0);

    /* Clean frame 4ms later must sleep 12ms to maintain 16ms (~60fps) cadence. */
    g_ticks += 4;
    sact_Update();
    assert(g_sleep_calls == 1 && g_last_sleep_ms == 12 && g_ticks == 1016);
    assert(g_lib_lookups == 1);

    /* Immediate next clean frame (0ms elapsed) must sleep full 16ms and reuse cached AIN lookup. */
    sact_Update();
    assert(g_sleep_calls == 2 && g_last_sleep_ms == 16 && g_ticks == 1032);
    assert(g_lib_lookups == 1);
    assert(g_mod_frames == 0); /* checked before sleep when ticks==1016 (16ms < 30ms) */

    /* Third clean frame enters at 1032 (32ms >= 30ms) -> runs modifier_on_frame and paces 16ms. */
    sact_Update();
    assert(g_mod_frames == 1);
    assert(g_sleep_calls == 3 && g_last_sleep_ms == 16 && g_ticks == 1048);

    /* If script already spent >=16ms since last wake, do not add extra sleep. */
    g_ticks += 20;
    sact_Update();
    assert(g_sleep_calls == 3 && g_ticks == 1068);

    /* Over-framerate sleep disabled -> no sleep. */
    g_over_fps_sleep = false;
    g_ticks += 2;
    sact_Update();
    assert(g_sleep_calls == 3);
    g_over_fps_sleep = true;

    /* Fast message skipping (StoatSpriteEngine flag or Ctrl key) -> no sleep. */
    g_msg_skipping = true;
    g_ticks += 2;
    sact_Update();
    assert(g_sleep_calls == 3);
    g_msg_skipping = false;

    g_ctrl_down = true;
    g_ticks += 2;
    sact_Update();
    assert(g_sleep_calls == 3);
    g_ctrl_down = false;

    /* If modifier_on_frame dirties scene_is_dirty, skip idle sleep so next update renders immediately. */
    g_ticks += 40;
    g_dirty_on_mod_frame = true;
    sact_Update();
    assert(scene_is_dirty && g_sleep_calls == 3);
    g_dirty_on_mod_frame = false;
    sact_Update(); /* renders dirty frame */
    assert(!scene_is_dirty && g_swaps == 2);

    /* 2. Switch AIN to one WITH SystemService but WITHOUT UpdateView (e.g. Rance 08): still paces! */
    ain = &ain_r08;
    g_ticks += 5;
    sact_Update();
    assert(g_lib_lookups == 2);
    assert(g_sleep_calls == 4 && g_last_sleep_ms == 11);

    /* 3. Switch AIN to one WITH SystemService.UpdateView (Rance 01/03/09/10, Evenicle, Dohna): MUST NOT sleep! */
    ain = &ain_r10;
    g_ticks += 1;
    sact_Update();
    assert(g_lib_lookups == 3);
    assert(g_sleep_calls == 4);
    g_ticks += 1;
    sact_Update();
    assert(g_sleep_calls == 4);
    return 0;
}
"""
        self._compile_and_run(source)

    def test_gfx_idle_frame_sleep_refreshes_android_adpf_window(self):
        fn_idle = extract_function("src/video.c", "gfx_idle_frame_sleep")
        source = r"""
#define __ANDROID__ 1
#include <assert.h>
#include <stdint.h>

typedef uint32_t Uint32;
static int64_t s_work_start_ns = 100;
static int64_t s_work_cputime_start_ns = 200;
static int64_t s_frame_sleep_ns = 999999;
static int g_delay_calls = 0;
static Uint32 g_last_delay_ms = 0;
static int64_t g_mono = 50000000LL;
static int64_t g_cpu = 1234567LL;

static void gfx_android_delay(Uint32 ms) {
    ++g_delay_calls;
    g_last_delay_ms = ms;
    g_mono += (int64_t)ms * 1000000LL;
    g_cpu += 50000LL;
    s_frame_sleep_ns += (int64_t)ms * 1000000LL;
}
static int64_t android_monotonic_ns(void) { return g_mono; }
static int64_t android_thread_cputime_ns(void) { return g_cpu; }

""" + fn_idle + r"""

int main(void) {
    gfx_idle_frame_sleep(16);
    assert(g_delay_calls == 1 && g_last_delay_ms == 16);
    assert(s_work_start_ns == 66000000LL);
    assert(s_work_cputime_start_ns == 1284567LL);
    assert(s_frame_sleep_ns == 0);

    /* ms == 0 skips delay but still refreshes ADPF window cleanly. */
    s_frame_sleep_ns = 777;
    g_mono += 1000;
    gfx_idle_frame_sleep(0);
    assert(g_delay_calls == 1);
    assert(s_work_start_ns == 66001000LL);
    assert(s_frame_sleep_ns == 0);
    return 0;
}
"""
        self._compile_and_run(source)

    def test_sprite_is_point_in_opaque_fast_path_and_hit_cache(self):
        fn_rect = extract_function("src/sprite.c", "sprite_is_point_in_rect")
        fn_pt = extract_function("src/sprite.c", "sprite_is_point_in")
        sprite_h = (ROOT / "include/sprite.h").read_text(encoding="utf-8")
        dirty_m = re.search(r"static inline void sprite_dirty\(struct sact_sprite \*sp\)\s*\{.*?\}", sprite_h, re.S)
        self.assertIsNotNone(dirty_m)
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef unsigned int GLuint;
typedef struct { int x, y; } Point;
typedef struct { int x, y, w, h; } Rectangle;
typedef struct { uint8_t r, g, b, a; } SDL_Color;
#define POINT(x_, y_) ((Point){ (x_), (y_) })
static bool SDL_PointInRect(const Point *p, const Rectangle *r) {
    return p->x >= r->x && p->x < r->x + r->w && p->y >= r->y && p->y < r->y + r->h;
}

struct sprite { bool dirty; };
struct texture { GLuint handle; int w, h; bool opaque; uint32_t ctx_gen; };
struct sact_sprite {
    struct sprite sp;
    struct texture texture;
    Rectangle rect;
    struct {
        GLuint handle;
        uint32_t ctx_gen;
        int x;
        int y;
        uint8_t alpha;
        bool valid;
    } hit_cache;
};

static int g_get_pixel_calls = 0;
static uint8_t g_pixel_alpha = 255;

static void scene_sprite_dirty(struct sprite *sp) { if (sp) sp->dirty = true; }
static struct texture *sprite_get_texture(struct sact_sprite *sp) { return &sp->texture; }
static SDL_Color gfx_get_pixel(struct texture *t, int x, int y) {
    (void)t; (void)x; (void)y;
    ++g_get_pixel_calls;
    return (SDL_Color){ 0, 0, 0, g_pixel_alpha };
}

""" + dirty_m.group(0) + "\n" + fn_rect + "\n" + fn_pt + r"""

int main(void) {
    /* 1. Initially-opaque RGBA texture modified by FillAMap (dirty without clearing opaque flag):
     *    must still sample alpha (not blindly return true) while caching stationary lookups! */
    struct sact_sprite opaque_sp;
    memset(&opaque_sp, 0, sizeof(opaque_sp));
    opaque_sp.rect = (Rectangle){ 100, 200, 64, 32 };
    opaque_sp.texture = (struct texture){ .handle = 1, .w = 64, .h = 32, .opaque = true, .ctx_gen = 1 };
    g_pixel_alpha = 255;
    assert(!sprite_is_point_in(&opaque_sp, 99, 200));
    assert(sprite_is_point_in(&opaque_sp, 110, 210));
    assert(g_get_pixel_calls == 1);
    for (int i = 0; i < 50; i++)
        assert(sprite_is_point_in(&opaque_sp, 110, 210));
    assert(g_get_pixel_calls == 1); /* stationary hit stays cached */
    /* FillAMap clears alpha to 0 and marks sprite dirty while texture.opaque stays true! */
    g_pixel_alpha = 0;
    sprite_dirty(&opaque_sp);
    assert(!sprite_is_point_in(&opaque_sp, 110, 210));
    assert(g_get_pixel_calls == 2);
    assert(!sprite_is_point_in(&opaque_sp, 110, 210));
    assert(g_get_pixel_calls == 2);
    assert(!sprite_is_point_in(&opaque_sp, 164, 231));
    assert(g_get_pixel_calls == 2);

    /* 2. Transparent sprite: single gfx_get_pixel while stationary, invalidated on move/dirty/ctx_gen. */
    g_get_pixel_calls = 0;
    struct sact_sprite btn;
    memset(&btn, 0, sizeof(btn));
    btn.rect = (Rectangle){ 10, 20, 50, 40 };
    btn.texture = (struct texture){ .handle = 7, .w = 50, .h = 40, .opaque = false, .ctx_gen = 1 };

    g_pixel_alpha = 255;
    assert(sprite_is_point_in(&btn, 15, 25));
    assert(g_get_pixel_calls == 1);
    for (int i = 0; i < 100; i++)
        assert(sprite_is_point_in(&btn, 15, 25));
    assert(g_get_pixel_calls == 1);

    /* Cursor moves to transparent pixel -> 1 read, then cached as false. */
    g_pixel_alpha = 0;
    assert(!sprite_is_point_in(&btn, 16, 25));
    assert(g_get_pixel_calls == 2);
    for (int i = 0; i < 50; i++)
        assert(!sprite_is_point_in(&btn, 16, 25));
    assert(g_get_pixel_calls == 2);

    /* sprite_dirty() invalidates cache so updated pixel alpha is read! */
    g_pixel_alpha = 128;
    sprite_dirty(&btn);
    assert(sprite_is_point_in(&btn, 16, 25));
    assert(g_get_pixel_calls == 3);
    assert(sprite_is_point_in(&btn, 16, 25));
    assert(g_get_pixel_calls == 3);

    /* GL context generation change invalidates cache too. */
    btn.texture.ctx_gen = 2;
    g_pixel_alpha = 0;
    assert(!sprite_is_point_in(&btn, 16, 25));
    assert(g_get_pixel_calls == 4);
    return 0;
}
"""
        self._compile_and_run(source)

    def test_rance02_encounter_rate_modifier_and_fast_path(self):
        fn_on_enc = extract_function("src/modifier.c", "r02_on_rand_encount")
        fn_locks = extract_function("src/modifier.c", "vm_enforce_r02_locks")
        fn_action = extract_function("src/modifier.c", "vm_execute_r02_action")
        fn_live = extract_function("src/modifier.c", "vm_r02_populate_live_state_json")
        fn_before = extract_function("src/modifier.c", "modifier_before_method")
        fn_after = extract_function("src/modifier.c", "modifier_after_method_return")

        # Static check: modifier_before_method must check f->fno before locking g_mod_mutex in R02 block.
        r02_block = fn_before[fn_before.index("if (s_r02_compatible"):fn_before.index("if (s_r08_compatible")]
        self.assertLess(
            r02_block.index("s_r02_fn_rand_encount"),
            r02_block.index("r03_current_mask_ptr(&g_r02_lock_mask)"),
            "R02 modifier_before_method must filter fno before acquiring g_mod_mutex",
        )

        # Static check: r02_on_ain_init must include SJIS+GBK for ランダムエンカウント plus FRG/RND/Y4.
        fn_init = extract_function("src/modifier.c", "r02_on_ain_init")
        self.assertIn(r"\x83\x89\x83\x93\x83\x5f\x83\x80\x83\x47\x83\x93\x83\x4a\x83\x45\x83\x93\x83\x67", fn_init)
        self.assertIn(r"\xa5\xe9\xa5\xf3\xa5\xc0\xa5\xe0\xa5\xa8\xa5\xf3\xa5\xab\xa5\xa6\xa5\xf3\xa5\xc8", fn_init)
        self.assertIn('ain_get_global(ain, "FRG")', fn_init)
        self.assertIn('ain_get_global(ain, "RND")', fn_init)
        self.assertIn('ain_get_function(ain, "Y4")', fn_init)

        # Extract the exact R02 branch from modifier_after_method_return.
        r02_after_body = fn_after[fn_after.index("if (s_r02_compatible)"):fn_after.index("if (s_r09_compatible")]

        source = r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

enum {
    LOCK_R02_ALLY_FULL_HP_SP = 1 << 0,
    LOCK_R02_ONE_HIT_KILL    = 1 << 1,
    LOCK_R02_INF_GOLD        = 1 << 2,
    LOCK_R02_INF_ITEMS       = 1 << 3,
    LOCK_R02_NO_ENCOUNT      = 1 << 4,
};
enum { STRUCT_PAGE = 1, ARRAY_PAGE = 2, AIN_ARRAY_INT = 3 };
struct page { int type; int nr_vars; struct { int rank; } array; union { int i; } values[16]; };
struct function_call { int fno; };
union vm_value { int i; };

static struct page g_globals = { ARRAY_PAGE, 16, {1}, {{0}} };
static struct page g_cd = { ARRAY_PAGE, 2, {1}, {{0}, {1}} };
static struct page g_c1 = { STRUCT_PAGE, 15, {0}, {{0}, {1}, {0}, {0}, {1}, {2}, {3}, {0}, {4}} };
static struct page g_hp = { ARRAY_PAGE, 3, {1}, {{0}, {50}, {50}} };
static struct page g_st = { ARRAY_PAGE, 3, {1}, {{0}, {20}, {20}} };
static struct page g_ab = { ARRAY_PAGE, 7, {1}, {{0}, {10}, {10}, {20}, {20}, {10}, {10}} };
static struct page g_frg = { ARRAY_PAGE, 100, {1}, {{0}, {2}} };
static struct { struct page *page; } heap[1] = { { &g_globals } };
static struct function_call call_stack[8];
static int call_stack_ptr = 0;
static union vm_value vm_stack[8];
static int stack_ptr = 0;
static union vm_value stack_peek(int n) { return vm_stack[stack_ptr - 1 - n]; }
static void stack_set(int n, int v) { vm_stack[stack_ptr - 1 - n].i = v; }

static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
static bool s_r02_compatible = true, s_r02_applying = false, g_has_r02_lock_mask_init = false;
static int g_r02_lock_mask = 0, g_live_lock_mask = 0, g_r02_encount_rate = 100;
static int s_r02_encount_accum = 0, s_r02_held_frg1 = 0;
static bool s_r02_encount_trigger_once = false, s_r02_encount_force_rnd = false;
static int s_r02_chara_type = 10;
static int s_r02_gold_glob = -1, s_r02_karma_glob = -1, s_r02_battle_glob = -1;
static int s_r02_rnd_glob = 5, s_r02_fn_rand_encount = 2543, s_r02_fn_y4 = 2673;
static int s_r02_item_world = -1, s_r02_item_tree = -1, s_r02_item_potion = -1;
static int s_r02_item_candy = -1, s_r02_item_light = -1, s_r02_item_rope = -1;

static bool vm_globals_ready(void) { return true; }
static struct page *r02_get_cd_array(void) { return &g_cd; }
static struct page *r02_get_frg_page(void) { return &g_frg; }
static bool r02_is_in_game(struct page *cd) { return cd == &g_cd; }
static void r02_unlock_all_gallery(void) { assert(false); }
static void persist_modifier_config_from_native(int mask) { (void)mask; }
static void vm_apply_ui_scale_from_json(cJSON *act, bool *persist, int *mask) { (void)act; (void)persist; (void)mask; }
static char *vm_dd_read_utf8(int slot) { (void)slot; return strdup("Rance"); }
static struct page *r03_checked_page(int slot, int type, int subtype, int vars) {
    (void)subtype; (void)vars;
    if (slot == 1 && type == STRUCT_PAGE) return &g_c1;
    if (slot == 2 && type == ARRAY_PAGE) return &g_hp;
    if (slot == 3 && type == ARRAY_PAGE) return &g_st;
    if (slot == 4 && type == ARRAY_PAGE) return &g_ab;
    return NULL;
}
static int vm_dd_clamp(double n, int low, int high) { return n < low ? low : n > high ? high : (int)n; }

""" + fn_on_enc + "\n" + fn_locks + "\n" + fn_action + "\n" + fn_live + r"""

static void r02_after_return_hook(void) {
""" + r02_after_body + r"""
}

/* Simulate one call to Rance 02's ランダムエンカウント -> Y4(FRG[1]) -> if (RND >= 5). */
static bool simulate_step(bool force_max_roll) {
    call_stack[0].fno = s_r02_fn_rand_encount;
    call_stack_ptr = 1;
    r02_on_rand_encount();
    assert(g_frg.values[1].i >= 1); /* FRG[1] must NEVER drop <= 0 (RAND() error)! */
    g_frg.values[1].i += 1;
    int max_rnd = g_frg.values[1].i;
    assert(max_rnd >= 2);
    int rnd = force_max_roll ? max_rnd : 1;
    /* Simulate Y4(FRG[1]): writes global RND and returns it on VM stack. */
    call_stack[1].fno = s_r02_fn_y4;
    call_stack_ptr = 2;
    g_globals.values[s_r02_rnd_glob].i = rnd;
    vm_stack[0].i = rnd;
    stack_ptr = 1;
    r02_after_return_hook();
    call_stack_ptr = 1;
    rnd = g_globals.values[s_r02_rnd_glob].i;
    bool triggered = false;
    if (rnd >= 5) {
        g_frg.values[1].i = 2;
        triggered = true;
    }
    r02_after_return_hook();
    call_stack_ptr = 0;
    stack_ptr = 0;
    return triggered;
}

int main(void) {
    /* 1. LOCK_R02_NO_ENCOUNT: vm_enforce_r02_locks + r02_on_rand_encount prevent all encounters. */
    g_frg.values[1].i = 12;
    vm_enforce_r02_locks(LOCK_R02_NO_ENCOUNT);
    assert(g_frg.values[1].i == 1);
    g_r02_lock_mask = LOCK_R02_NO_ENCOUNT;
    for (int i = 0; i < 50; i++) {
        assert(!simulate_step(true));
        assert(g_frg.values[1].i == 2);
    }
    g_r02_lock_mask = 0;

    /* 2. r02EncountRate = 0 (both raw number and {"value": 0}): 0% encounters. */
    g_frg.values[1].i = 9;
    vm_execute_r02_action("{\"r02EncountRate\":0}");
    assert(g_r02_encount_rate == 0 && g_frg.values[1].i == 1);
    for (int i = 0; i < 20; i++)
        assert(!simulate_step(true));
    vm_execute_r02_action("{\"r02EncountRate\":{\"value\":50}}");
    assert(g_r02_encount_rate == 50);

    /* 3. rate = 50%: starting at FRG[1]=2, only every 2nd step advances counter & can roll >= 5. */
    g_frg.values[1].i = 2;
    assert(!simulate_step(true) && g_frg.values[1].i == 2); /* step 1: suppressed -> 2 */
    assert(!simulate_step(true) && g_frg.values[1].i == 3); /* step 2: allowed -> 3 */
    assert(!simulate_step(true) && g_frg.values[1].i == 3); /* step 3: suppressed -> 3 */
    assert(!simulate_step(true) && g_frg.values[1].i == 4); /* step 4: allowed -> 4 */
    assert(!simulate_step(true) && g_frg.values[1].i == 4); /* step 5: suppressed (held=4) -> 4 */
    assert(!simulate_step(false) && g_frg.values[1].i == 5); /* step 6: allowed -> 5 (no battle roll) */
    assert(!simulate_step(true) && g_frg.values[1].i == 4 && s_r02_held_frg1 == 5); /* step 7: suppressed, holds 5! */
    assert(!simulate_step(false) && g_frg.values[1].i == 6 && s_r02_held_frg1 == 0); /* step 8: restores 5 -> ++6! */
    assert(!simulate_step(true) && g_frg.values[1].i == 4 && s_r02_held_frg1 == 6); /* step 9: suppressed, holds 6! */
    assert(simulate_step(true) && g_frg.values[1].i == 2); /* step 10: restores 6 -> ++7 -> battle resets FRG[1]=2! */

    /* 4. rate = 25%: starting at FRG[1]=5, 3 suppressed steps preserve held=5, 4th step advances to 6. */
    vm_execute_r02_action("{\"r02EncountRate\":25}");
    g_frg.values[1].i = 5;
    assert(!simulate_step(true) && g_frg.values[1].i == 4 && s_r02_held_frg1 == 5);
    assert(!simulate_step(true) && g_frg.values[1].i == 4 && s_r02_held_frg1 == 5);
    assert(!simulate_step(true) && g_frg.values[1].i == 4 && s_r02_held_frg1 == 5);
    assert(!simulate_step(false) && g_frg.values[1].i == 6 && s_r02_held_frg1 == 0);

    /* 5. r02EncountTrigger deterministically triggers on the VERY NEXT step even on a minimum
     *    roll (RND=1), even at 0% rate, AND even while LOCK_R02_NO_ENCOUNT is active! */
    vm_execute_r02_action("{\"r02EncountTrigger\":true}");
    assert(g_frg.values[1].i == 9999 && s_r02_encount_trigger_once);
    assert(simulate_step(false) && g_frg.values[1].i == 2); /* low roll RND=1 forced to 5! */
    assert(!s_r02_encount_trigger_once && !s_r02_encount_force_rnd);

    /* 5b. Trigger while rate == 0% (lock off) -> triggers once even on low roll, then resumes 0%. */
    vm_execute_r02_action("{\"r02EncountRate\":0}");
    vm_execute_r02_action("{\"r02EncountTrigger\":true}");
    assert(simulate_step(false) && g_frg.values[1].i == 2);
    assert(!simulate_step(true) && g_frg.values[1].i == 2);

    /* 5c. Trigger while LOCK_R02_NO_ENCOUNT is ON -> survives vm_enforce_r02_locks(), triggers once
     *     even on low roll, then resumes no-encounters lock on the following step! */
    g_r02_lock_mask = LOCK_R02_NO_ENCOUNT;
    vm_execute_r02_action("{\"r02EncountRate\":100}");
    vm_execute_r02_action("{\"r02EncountTrigger\":true}");
    vm_enforce_r02_locks(LOCK_R02_NO_ENCOUNT);
    assert(g_frg.values[1].i == 9999 && s_r02_encount_trigger_once);
    assert(simulate_step(false) && g_frg.values[1].i == 2);
    assert(!simulate_step(true) && g_frg.values[1].i == 2);
    g_r02_lock_mask = 0;

    /* 6. r02EncountClear resets FRG[1] = 2 and clears held state. */
    g_frg.values[1].i = 10;
    s_r02_held_frg1 = 10;
    vm_execute_r02_action("{\"r02EncountClear\":true}");
    assert(g_frg.values[1].i == 2 && s_r02_held_frg1 == 0);

    /* 7. rate = 200%: doubles step buildup and clamps at 9999. */
    vm_execute_r02_action("{\"r02EncountRate\":200}");
    g_frg.values[1].i = 2;
    assert(!simulate_step(true) && g_frg.values[1].i == 4);
    assert(!simulate_step(false) && g_frg.values[1].i == 6);
    g_frg.values[1].i = 9999;
    r02_on_rand_encount();
    assert(g_frg.values[1].i == 9999);

    /* 8. rate = 100%: vanilla progression + clamping out-of-range inputs. */
    vm_execute_r02_action("{\"r02EncountRate\":999}");
    assert(g_r02_encount_rate == 400);
    vm_execute_r02_action("{\"r02EncountRate\":-50}");
    assert(g_r02_encount_rate == 0 && g_frg.values[1].i == 1);
    vm_execute_r02_action("{\"r02EncountRate\":100}");
    g_frg.values[1].i = 2;
    assert(!simulate_step(true) && g_frg.values[1].i == 3);
    assert(!simulate_step(true) && g_frg.values[1].i == 4);
    assert(simulate_step(true) && g_frg.values[1].i == 2);

    /* 9. Live state JSON exports encountStep and encountRate. */
    g_frg.values[1].i = 7;
    vm_execute_r02_action("{\"r02EncountRate\":50}");
    cJSON *root = cJSON_CreateObject();
    vm_r02_populate_live_state_json(root);
    assert(cJSON_GetObjectItem(root, "encountRate")->valueint == 50);
    assert(cJSON_GetObjectItem(root, "encountStep")->valueint == 7);
    cJSON_Delete(root);
    return 0;
}
"""
        self._compile_and_run(
            source,
            extra_sources=[ROOT / "src/cJSON.c"],
            extra_flags=["-pthread", "-lm"],
        )

    def test_cross_platform_rance02_encounter_ui_wiring(self):
        bridge = (REPO / "project/app/src/main/java/io/github/kichikuou/xsystem4/GameModifierBridge.kt").read_text(encoding="utf-8")
        self.assertIn("const val LOCK_R02_NO_ENCOUNT = 1 shl 4", bridge)
        self.assertIn("const val LOCK_R02_ALL_MASK = 0x1F", bridge)

        overlay = (REPO / "project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt").read_text(encoding="utf-8")
        self.assertIn("GameModifierBridge.LOCK_R02_NO_ENCOUNT", overlay)
        self.assertIn("r02EncountRate", overlay)
        self.assertIn("r02EncountClear", overlay)
        self.assertIn("r02EncountTrigger", overlay)

        activity = (REPO / "project/app/src/main/java/io/github/kichikuou/xsystem4/GameModifierActivity.kt").read_text(encoding="utf-8")
        self.assertIn("GameModifierBridge.LOCK_R02_NO_ENCOUNT", activity)

        panels = (REPO / "ios/App/ModifierGamePanels.swift").read_text(encoding="utf-8")
        r02_panel = panels.split('ModifierGamePanel("rance02"', 1)[1].split('ModifierGamePanel("rance03"', 1)[0]
        self.assertIn('"禁止随机遇敌"', r02_panel)
        for key in ("r02EncountRate", "r02EncountClear", "r02EncountTrigger"):
            self.assertIn(key, r02_panel)

        sw_menu = (REPO / "cmake/switch/hub/runtime_menu_system4.c").read_text(encoding="utf-8")
        r02_sw = sw_menu.split('{"rance02",', 1)[1].split('{"rance03",', 1)[0]
        self.assertIn('"No encounters"', r02_sw)
        self.assertIn('"{\\"r02UnlockGallery\\":true}"', sw_menu)

    def test_r02_unlock_all_gallery_invokes_free_functions_and_2d_cgdoc(self):
        fn_call_free = extract_function("src/modifier.c", "vm_dd_call_free_void_1i")
        fn_row = extract_function("src/modifier.c", "r02_register_cgitem_row")
        fn_unlock = extract_function("src/modifier.c", "r02_unlock_all_gallery")
        source = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { STRUCT_PAGE = 1, ARRAY_PAGE = 2, AIN_ARRAY_INT = 10, AIN_ARRAY_STRUCT = 17 };

union vm_value { int32_t i; };
struct page {
    int type;
    struct { int rank; int struct_type; } array;
    int nr_vars;
    union vm_value values[32];
};
struct heap_slot { struct page *page; };
struct ain_function { int struct_type; int nr_args; };
struct ain { int nr_functions; struct ain_function functions[8]; };

static struct ain g_ain = {
    .nr_functions = 4,
    .functions = {
        { .struct_type = 0, .nr_args = 1 }, /* 0: reg_cg (runtime ain_open leaves struct_type == 0!) */
        { .struct_type = 0, .nr_args = 1 }, /* 1: reg_rem (runtime ain_open leaves struct_type == 0!) */
        { .struct_type = 0, .nr_args = 2 }, /* 2: 2-arg fn (must reject) */
        { .struct_type = 0, .nr_args = 0 }, /* 3: 0-arg fn (must reject) */
    }
};
static struct ain *ain = &g_ain;

static int s_r02_cgdoc_type = 94, s_r02_cgitem_type = 95;
static int s_r02_cgdoc_glob = 1;
static int s_r02_fn_reg_cg = 0, s_r02_fn_reg_rem = 1;
static bool dg_callbegin_pending = true;
static int32_t vm_stack[64];
static int32_t stack_ptr = 0;

static void stack_push(int32_t v) { vm_stack[stack_ptr++] = v; }
static int32_t stack_pop(void) { return vm_stack[--stack_ptr]; }

static int g_batch_depth = 0;
static int g_batch_enters = 0, g_batch_exits = 0;
static void passregister_set_batch(bool enabled) {
    if (enabled) { assert(g_batch_depth == 0); g_batch_depth = 1; g_batch_enters++; }
    else { assert(g_batch_depth == 1); g_batch_depth = 0; g_batch_exits++; }
}

static int g_cg_calls[512];
static int g_nr_cg_calls = 0;
static int g_rem_calls[16];
static int g_nr_rem_calls = 0;

static void vm_call(int fno, int struct_page) {
    assert(struct_page == -1);
    assert(g_batch_depth == 1);
    assert(!dg_callbegin_pending);
    int32_t arg = stack_pop();
    if (fno == s_r02_fn_reg_cg) {
        assert(g_nr_cg_calls < 512);
        g_cg_calls[g_nr_cg_calls++] = arg;
    } else if (fno == s_r02_fn_reg_rem) {
        assert(g_nr_rem_calls < 16);
        g_rem_calls[g_nr_rem_calls++] = arg;
    } else {
        assert(false);
    }
}
static void vm_mod_discard_return(int fno, int32_t saved_sp) {
    (void)fno;
    assert(stack_ptr == saved_sp);
}

static struct page g_globals = { .type = STRUCT_PAGE, .nr_vars = 8 };
static struct page g_doc = { .type = STRUCT_PAGE, .nr_vars = 21 };
static struct page g_items_2d = { .type = ARRAY_PAGE, .array = { .rank = 2, .struct_type = 95 }, .nr_vars = 2 };
static struct page g_row0 = { .type = ARRAY_PAGE, .array = { .rank = 1, .struct_type = 95 }, .nr_vars = 2 };
static struct page g_row1 = { .type = ARRAY_PAGE, .array = { .rank = 1, .struct_type = 95 }, .nr_vars = 2 };
static struct page g_item_p1 = { .type = STRUCT_PAGE, .nr_vars = 5 };
static struct page g_item_p6 = { .type = STRUCT_PAGE, .nr_vars = 5 };
static struct page g_item_p7_m1 = { .type = STRUCT_PAGE, .nr_vars = 5 };
static struct page g_item_p7_m2 = { .type = STRUCT_PAGE, .nr_vars = 5 };
static struct page g_list_p1 = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 2 };
static struct page g_list_p6 = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 1 };
static struct page g_list_p7_m1 = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 3 };
static struct page g_list_p7_m2 = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 2 };

static struct heap_slot heap[1] = { { .page = &g_globals } };
static bool vm_globals_ready(void) { return true; }

static struct page *r03_checked_page(int slot, int type, int subtype, int min_vars) {
    struct page *p = NULL;
    switch (slot) {
    case 10: p = &g_doc; break;
    case 11: p = &g_items_2d; break;
    case 12: p = &g_row0; break;
    case 13: p = &g_row1; break;
    case 20: p = &g_item_p1; break;
    case 21: p = &g_item_p6; break;
    case 22: p = &g_item_p7_m1; break;
    case 23: p = &g_item_p7_m2; break;
    case 30: p = &g_list_p1; break;
    case 31: p = &g_list_p6; break;
    case 32: p = &g_list_p7_m1; break;
    case 33: p = &g_list_p7_m2; break;
    default: return NULL;
    }
    if (p->type != type || p->nr_vars < min_vars)
        return NULL;
    if (type == STRUCT_PAGE && subtype == s_r02_cgdoc_type && slot != 10)
        return NULL;
    if (type == STRUCT_PAGE && subtype == s_r02_cgitem_type && (slot < 20 || slot > 23))
        return NULL;
    return p;
}

static bool has_cg(int cg) {
    for (int i = 0; i < g_nr_cg_calls; i++)
        if (g_cg_calls[i] == cg) return true;
    return false;
}

""" + fn_call_free + "\n" + fn_row + "\n" + fn_unlock + r"""

int main(void) {
    /* Guard: vm_dd_call_free_void_1i rejects non-1-arg and out-of-range functions. */
    g_batch_depth = 1;
    vm_dd_call_free_void_1i(2, 10001);
    vm_dd_call_free_void_1i(3, 10001);
    vm_dd_call_free_void_1i(99, 10001);
    assert(g_nr_cg_calls == 0 && g_nr_rem_calls == 0 && stack_ptr == 0);
    g_batch_depth = 0;

    /* Case 1: 2D (rank == 2) _g_CgModeDocument._m_item[page][slot].m_CGList traversal. */
    g_globals.values[1].i = 10;
    g_doc.values[9].i = 11;
    g_items_2d.values[0].i = 12;
    g_items_2d.values[1].i = 13;
    g_row0.values[0].i = 20;
    g_row0.values[1].i = 21;
    g_row1.values[0].i = 22;
    g_row1.values[1].i = 23;
    g_item_p1.values[4].i = 30;
    g_item_p6.values[4].i = 31;
    g_item_p7_m1.values[4].i = 32;
    g_item_p7_m2.values[4].i = 33;
    g_list_p1.values[0].i = 10001; g_list_p1.values[1].i = 10182;
    g_list_p6.values[0].i = 10831;
    g_list_p7_m1.values[0].i = 1; g_list_p7_m1.values[1].i = 410; g_list_p7_m1.values[2].i = 0;
    g_list_p7_m2.values[0].i = 121; g_list_p7_m2.values[1].i = 125;

    r02_unlock_all_gallery();
    assert(g_batch_enters == 1 && g_batch_exits == 1 && g_batch_depth == 0);
    assert(dg_callbegin_pending == true);
    assert(g_nr_cg_calls == 7);
    assert(has_cg(10001) && has_cg(10182) && has_cg(10831) && has_cg(1) && has_cg(410) && has_cg(121) && has_cg(125));
    assert(g_nr_rem_calls == 2 && g_rem_calls[0] == 1 && g_rem_calls[1] == 2);

    /* Case 2: Fallback when _g_CgModeDocument is not yet initialized. */
    g_nr_cg_calls = 0;
    g_nr_rem_calls = 0;
    g_globals.values[1].i = 0;
    r02_unlock_all_gallery();
    assert(g_batch_enters == 2 && g_batch_exits == 2 && g_batch_depth == 0);
    assert(has_cg(10001) && has_cg(10821) && has_cg(10831) && has_cg(10182));
    assert(has_cg(1) && has_cg(121) && has_cg(125) && has_cg(410));
    assert(g_nr_cg_calls == 84 + 53);
    assert(g_nr_rem_calls == 2 && g_rem_calls[0] == 1 && g_rem_calls[1] == 2);
    return 0;
}
"""
        self._compile_and_run(source)

    def test_passregister_batch_defers_disk_writes_until_flush(self):
        pr_src = (ROOT / "src/hll/PassRegister.c").read_text(encoding="utf-8")
        self.assertIn("void passregister_set_batch(bool enabled)", pr_src)
        with tempfile.TemporaryDirectory() as tmp:
            harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4/string.h"
#include "savedata.h"

static int g_commit_calls = 0;
static bool g_fail_commit = false;
static char g_dir[512];

char *savedir_path(const char *filename) {
    char *out = malloc(1024);
    snprintf(out, 1024, "%s/%s", g_dir, filename);
    return out;
}
const char *display_utf0(const char *s) { return s ? s : ""; }
bool save_symbols_equal(const char *a, const char *b) { return strcmp(a, b) == 0; }
FILE *atomic_save_open(const char *path, const char *mode, char **tmp_path_out) {
    char *tmp = malloc(strlen(path) + 8);
    sprintf(tmp, "%s.tmp", path);
    *tmp_path_out = tmp;
    return fopen(tmp, mode);
}
bool atomic_save_commit(FILE *fp, const char *path, char *tmp_path, bool keep_backup) {
    (void)keep_backup;
    g_commit_calls++;
    fclose(fp);
    if (g_fail_commit) {
        remove(tmp_path);
        free(tmp_path);
        return false;
    }
    bool ok = rename(tmp_path, path) == 0;
    free(tmp_path);
    return ok;
}
void atomic_save_abort(FILE *fp, char *tmp_path) {
    fclose(fp);
    remove(tmp_path);
    free(tmp_path);
}

#include "hll/PassRegister.c"

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_dir, sizeof(g_dir), "%s", argv[1]);
    struct string *fn0 = make_string("cg.asd", 6);
    struct string *fn1 = make_string("rem.asd", 7);
    assert(PassRegister_SetFileName(0, fn0));
    assert(PassRegister_SetFileName(1, fn1));

    /* First flush fails -> registers stay dirty so retry persists existing in-memory entries. */
    g_fail_commit = true;
    passregister_set_batch(true);
    for (int i = 1; i <= 133; i++)
        assert(PassRegister_RegistNumber(0, 10000 + i));
    assert(PassRegister_RegistNumber(1, 1));
    assert(PassRegister_RegistNumber(1, 2));
    assert(g_commit_calls == 0);
    passregister_set_batch(false);
    assert(g_commit_calls == 2);
    assert(registers[0].dirty && registers[1].dirty);

    /* Storage recovers -> retrying batch with same already-registered entries flushes cleanly. */
    g_fail_commit = false;
    passregister_set_batch(true);
    for (int i = 1; i <= 133; i++)
        assert(PassRegister_RegistNumber(0, 10000 + i));
    assert(PassRegister_RegistNumber(1, 1));
    assert(PassRegister_RegistNumber(1, 2));
    assert(g_commit_calls == 2);
    passregister_set_batch(false);
    assert(g_commit_calls == 4);
    assert(!registers[0].dirty && !registers[1].dirty);

    /* Reload from disk and verify all 133 + 2 entries persisted cleanly. */
    PassRegister_fini();
    assert(PassRegister_SetFileName(0, fn0));
    assert(PassRegister_SetFileName(1, fn1));
    for (int i = 1; i <= 133; i++)
        assert(PassRegister_ExistNumber(0, 10000 + i));
    assert(PassRegister_ExistNumber(1, 1) && PassRegister_ExistNumber(1, 2));
    PassRegister_fini();
    free_string(fn0);
    free_string(fn1);
    return 0;
}
"""
            src = Path(tmp) / "test.c"
            exe = Path(tmp) / "test"
            src.write_text(harness, encoding="utf-8")
            libsys4 = ROOT / "subprojects/libsys4"
            subprocess.run(
                [
                    "cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                    "-Wno-unused-function",
                    "-I", str(ROOT / "include"),
                    "-I", str(ROOT / "src"),
                    "-I", str(libsys4 / "include"),
                    str(src),
                    str(ROOT / "src/cJSON.c"),
                    str(libsys4 / "src/buffer.c"),
                    str(libsys4 / "src/file.c"),
                    str(libsys4 / "src/string.c"),
                    str(libsys4 / "src/system.c"),
                    str(libsys4 / "src/utfsjis.c"),
                    str(libsys4 / "src/zlib.c"),
                    "-lz", "-o", str(exe),
                ],
                check=True,
            )
            subprocess.run([str(exe), tmp], check=True)


if __name__ == "__main__":
    unittest.main()
