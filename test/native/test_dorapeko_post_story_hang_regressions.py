#!/usr/bin/env python3
"""Native regression tests for Dorapeko post-story black-screen hangs and iOS xsystem35 view reset.

Compiles actual function bodies from xsystem4/src/parts/{flash,parts,motion}.c,
xsystem4/src/hll/SACT2.c, xsystem4/src/audio_mixer.c, and xsystem35/src/gfx_video.c
against minimal harnesses.

Run: python3 -m unittest xsystem4/test/native/test_dorapeko_post_story_hang_regressions.py
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parent


def extract_function(rel_path: str, signature_prefix: str) -> str:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    idx = source.index(signature_prefix)
    start = source.rfind("\n", 0, idx) + 1
    brace = source.index("{", idx)
    depth = 1
    end = brace + 1
    while depth > 0:
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
        end += 1
    return source[start:end]


def compile_and_run_c(code: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        c_path = Path(tmp) / "test.c"
        exe_path = Path(tmp) / "test"
        c_path.write_text(code, encoding="utf-8")
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(exe_path)],
            check=True,
        )
        res = subprocess.run([str(exe_path)], check=True, capture_output=True, text=True)
        return res.stdout.strip()


class DorapekoPostStoryHangTests(unittest.TestCase):
    def test_flash_end_missing_part_stop_action_and_seek_regressions(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define max(a, b) ((a) > (b) ? (a) : (b))
#define muldiv(x, y, denom) ((int64_t)(x) * (int64_t)(y) / (int64_t)(denom))
#define ERROR(...) abort()

enum {
    TAG_END = 0,
    TAG_SHOW_FRAME = 1,
    TAG_DEFINE_SHAPE = 2,
    TAG_DO_ACTION = 12,
    TAG_DEFINE_SOUND = 14,
    TAG_START_SOUND = 15,
    TAG_SET_BACKGROUND_COLOR = 9,
    TAG_DEFINE_BITS_LOSSLESS = 20,
    TAG_PLACE_OBJECT2 = 26,
    TAG_REMOVE_OBJECT2 = 28,
    TAG_DEFINE_BITS_LOSSLESS2 = 36,
    TAG_DEFINE_SPRITE = 39,
    TAG_SOUND_STREAM_HEAD2 = 45,
    TAG_FILE_ATTRIBUTES = 69,
    TAG_PLACE_OBJECT3 = 70,
};

enum { ACTION_END = 0, ACTION_PLAY = 0x06, ACTION_STOP = 0x07, ACTION_GOTO_FRAME = 0x81 };

struct swf_action { int code; struct swf_action *next; };
struct swf_action_goto_frame { struct swf_action base; int frame; };
struct swf_tag { int type; struct swf_tag *next; };
struct swf_tag_do_action { struct swf_tag t; struct swf_action *actions; };
struct swf_tag_define_bits_lossless { struct swf_tag t; };
struct swf_tag_define_shape { struct swf_tag t; };
struct swf_tag_define_sprite { struct swf_tag t; };
struct swf_tag_define_sound { struct swf_tag t; };
struct swf_tag_place_object { struct swf_tag t; };
struct swf_tag_remove_object2 { struct swf_tag t; };
struct swf_tag_start_sound { struct swf_tag t; };

struct swf {
    int frame_count;
    int frame_rate; // 8.8 fixed point
    struct swf_tag *tags;
};

enum parts_type { PARTS_UNINITIALIZED = 0, PARTS_CG = 1, PARTS_FLASH = 2 };
enum { PARTS_NR_STATES = 3 };

struct parts_flash {
    struct swf *swf;
    struct swf_tag *tag;
    int current_frame;
    int elapsed;
    bool has_ended;
    bool stopped;
};

struct parts_state {
    enum parts_type type;
    struct parts_flash flash;
};

struct parts {
    int no;
    struct parts_state states[PARTS_NR_STATES];
};

static bool parts_state_valid(int s) { return s >= 0 && s < PARTS_NR_STATES; }

static struct parts g_parts[4];
static bool g_exists[4];
static int g_parts_get_calls = 0;
static int g_dirty_calls = 0;
static int g_clear_calls = 0;

static struct parts *parts_try_get(int no) {
    for (int i = 0; i < 4; i++) {
        if (g_exists[i] && g_parts[i].no == no)
            return &g_parts[i];
    }
    return NULL;
}

__attribute__((unused)) static struct parts *parts_get(int no) {
    g_parts_get_calls++;
    return parts_try_get(no);
}

static void parts_dirty(struct parts *p) { (void)p; g_dirty_calls++; }
static void clear_display_list(struct parts_flash *f) { (void)f; g_clear_calls++; }
static void define_bits_lossless(struct parts_flash *f, struct swf_tag_define_bits_lossless *t) { (void)f; (void)t; }
static void define_shape(struct parts_flash *f, struct swf_tag_define_shape *t) { (void)f; (void)t; }
static void define_sprite(struct parts_flash *f, struct swf_tag_define_sprite *t) { (void)f; (void)t; }
static void define_sound(struct parts_flash *f, struct swf_tag_define_sound *t) { (void)f; (void)t; }
static void place_object(struct parts_flash *f, struct swf_tag_place_object *t) { (void)f; (void)t; }
static void remove_object(struct parts_flash *f, struct swf_tag_remove_object2 *t) { (void)f; (void)t; }
static void start_sound(struct parts_flash *f, struct swf_tag_start_sound *t) { (void)f; (void)t; }

static int do_action(struct parts_flash *f, struct swf_tag_do_action *tag) {
    int seek_frame = -1;
    for (struct swf_action *a = tag->actions; a && a->code != ACTION_END; a = a->next) {
        if (a->code == ACTION_PLAY) f->has_ended = false;
        else if (a->code == ACTION_STOP) f->has_ended = true;
        else if (a->code == ACTION_GOTO_FRAME) seek_frame = ((struct swf_action_goto_frame *)a)->frame;
    }
    return seek_frame;
}
'''
            + extract_function("xsystem4/src/parts/flash.c", "static bool parts_flash_seek_internal(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "bool parts_flash_seek(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "bool parts_flash_update(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "bool PE_IsPartsFlashEnd(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "int PE_GetPartsFlashCurrentFrameNumber(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "bool PE_StartPartsFlash(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "bool PE_GoFramePartsFlash(")
            + "\n"
            + extract_function("xsystem4/src/parts/flash.c", "int PE_GetPartsFlashEndFrame(")
            + r'''
int main(void) {
    // 1. Deleted Dorapeko AutoSave part (500001) must report Flash ended without creating a zombie part.
    assert(PE_IsPartsFlashEnd(500001, 1) == true);
    assert(g_parts_get_calls == 0);
    assert(PE_GetPartsFlashCurrentFrameNumber(500001, 1) == 0);
    assert(PE_GetPartsFlashEndFrame(500001, 1) == 0);
    assert(g_parts_get_calls == 0);

    // 2. Existing non-Flash or unloaded-SWF part must also report Flash ended.
    g_exists[0] = true;
    g_parts[0].no = 500001;
    g_parts[0].states[0].type = PARTS_CG;
    assert(PE_IsPartsFlashEnd(500001, 1) == true);
    g_parts[0].states[0].type = PARTS_FLASH;
    g_parts[0].states[0].flash.swf = NULL;
    assert(PE_IsPartsFlashEnd(500001, 1) == true);

    // 3. Early ACTION_STOP at frame 2 of a 5-frame SWF: stops at frame 2 even with delta_frame=3,
    //    and PE_IsPartsFlashEnd returns true instead of hanging because current_frame < frame_count.
    struct swf_action a_end = { .code = ACTION_END, .next = NULL };
    struct swf_action a_stop = { .code = ACTION_STOP, .next = &a_end };
    struct swf_tag t_end = { .type = TAG_END, .next = NULL };
    struct swf_tag t_s5 = { .type = TAG_SHOW_FRAME, .next = &t_end };
    struct swf_tag t_s4 = { .type = TAG_SHOW_FRAME, .next = &t_s5 };
    struct swf_tag t_s3 = { .type = TAG_SHOW_FRAME, .next = &t_s4 };
    struct swf_tag t_s2 = { .type = TAG_SHOW_FRAME, .next = &t_s3 };
    struct swf_tag_do_action t_stop = { .t = { .type = TAG_DO_ACTION, .next = &t_s2 }, .actions = &a_stop };
    struct swf_tag t_s1 = { .type = TAG_SHOW_FRAME, .next = &t_stop.t };
    struct swf swf1 = { .frame_count = 5, .frame_rate = 60 * 256, .tags = &t_s1 };

    struct parts_flash *f = &g_parts[0].states[0].flash;
    *f = (struct parts_flash){ .swf = &swf1, .tag = swf1.tags };
    assert(parts_flash_seek(f, 1) == true);
    assert(f->current_frame == 1 && !PE_IsPartsFlashEnd(500001, 1));
    // Playback update with overshoot (delta_frame=3 -> target frame 4) stops at frame 2 on ACTION_STOP.
    assert(parts_flash_update(f, 50) == true);
    assert(f->current_frame == 2 && f->has_ended);
    assert(PE_IsPartsFlashEnd(500001, 1) == true);
    assert(parts_flash_update(f, 50) == false);

    // 4. Explicit jump (PE_GoFramePartsFlash / PE_StepPartsFlashFinalFrame / save restore) reaches target past ACTION_STOP
    //    without leaving an earlier frame's ACTION_STOP stuck on the destination frame.
    assert(PE_GoFramePartsFlash(500001, 1, 1) == true);
    assert(f->current_frame == 1 && !f->has_ended && !PE_IsPartsFlashEnd(500001, 1));
    assert(parts_flash_seek(f, 4) == true);
    assert(f->current_frame == 4 && !f->has_ended && !PE_IsPartsFlashEnd(500001, 1));
    assert(parts_flash_seek(f, 2) == true);
    assert(f->current_frame == 2 && f->has_ended && PE_IsPartsFlashEnd(500001, 1));
    assert(PE_GoFramePartsFlash(500001, 1, 1) == true);
    assert(f->current_frame == 1 && !f->has_ended);

    // 5. Self-seeking ACTION_GOTO_FRAME(0 -> max(1,0)=1) on frame 1 advances past TAG_DO_ACTION without stalling.
    struct swf_action_goto_frame a_goto0 = { .base = { .code = ACTION_GOTO_FRAME, .next = &a_end }, .frame = 0 };
    struct swf_tag t2_end = { .type = TAG_END, .next = NULL };
    struct swf_tag t2_s2 = { .type = TAG_SHOW_FRAME, .next = &t2_end };
    struct swf_tag_do_action t2_goto = { .t = { .type = TAG_DO_ACTION, .next = &t2_s2 }, .actions = &a_goto0.base };
    struct swf_tag t2_s1 = { .type = TAG_SHOW_FRAME, .next = &t2_goto.t };
    struct swf swf2 = { .frame_count = 2, .frame_rate = 60 * 256, .tags = &t2_s1 };
    *f = (struct parts_flash){ .swf = &swf2, .tag = swf2.tags };
    assert(parts_flash_seek(f, 1) == true);
    assert(parts_flash_seek(f, 2) == true);
    assert(f->tag == &t2_s2);
    assert(parts_flash_seek(f, 2) == true);
    assert(f->current_frame == 2 && PE_IsPartsFlashEnd(500001, 1) == true);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_hovered_flash_advances_and_release_without_system_preserves_system_parts(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <sys/queue.h>

enum parts_type { PARTS_UNINITIALIZED = 0, PARTS_ANIMATION = 1, PARTS_FLASH = 2, PARTS_FLAT = 3 };
enum { PARTS_STATE_DEFAULT = 0, PARTS_STATE_HOVERED = 1, PARTS_STATE_CLICKED = 2, PARTS_NR_STATES = 3 };
#define PARTS_CONTROLLER_SYSTEM_OVERLAY 10000

struct parts_state {
    enum parts_type type;
    struct { bool needs_advance; } flat;
    int ticks;
};

struct parts {
    int no;
    int state;
    int controller_no;
    void *scrollbar;
    void *message_box;
    struct parts_state states[PARTS_NR_STATES];
    TAILQ_ENTRY(parts) parts_list_entry;
};

static TAILQ_HEAD(parts_list_head, parts) parts_list = TAILQ_HEAD_INITIALIZER(parts_list);
static bool parts_v2 = false;
static int dirty_calls = 0;

static bool parts_is_visible(struct parts *p) { (void)p; return true; }
static struct parts_state *parts_display_state(struct parts *p) { return &p->states[p->state]; }
static bool parts_scrollbar_update(struct parts *p, int dt) { (void)p; (void)dt; return false; }
static bool parts_message_window_update(struct parts *p, int dt) { (void)p; (void)dt; return false; }
static void parts_dirty(struct parts *p) { (void)p; dirty_calls++; }

static bool parts_state_update(struct parts_state *st, int passed_time) {
    if (st->type == PARTS_FLASH || st->type == PARTS_ANIMATION) {
        st->ticks += passed_time;
        return true;
    }
    if (st->type == PARTS_FLAT && st->flat.needs_advance) {
        st->ticks += 1;
        return true;
    }
    return false;
}

static int released_nos[8];
static int released_count = 0;

static void parts_release(int parts_no) {
    released_nos[released_count++] = parts_no;
    struct parts *p;
    TAILQ_FOREACH(p, &parts_list, parts_list_entry) {
        if (p->no == parts_no) {
            TAILQ_REMOVE(&parts_list, p, parts_list_entry);
            return;
        }
    }
}
'''
            + extract_function("xsystem4/src/parts/parts.c", "static void parts_update_loop(")
            + "\n#define PARTS_SYSTEM_NUMBER_MIN 1000000000\n"
            + extract_function("xsystem4/src/parts/parts.c", "void PE_ReleaseAllPartsWithoutSystem(")
            + r'''
int main(void) {
    // 1. Touch/hover over a Flash part whose HOVERED state is uninitialized must still advance DEFAULT Flash.
    struct parts p_flash = {
        .no = 500001,
        .state = PARTS_STATE_HOVERED,
        .states = {
            [PARTS_STATE_DEFAULT] = { .type = PARTS_FLASH },
            [PARTS_STATE_HOVERED] = { .type = PARTS_UNINITIALIZED },
        },
    };
    parts_update_loop(&p_flash, 16, false);
    assert(p_flash.states[PARTS_STATE_DEFAULT].ticks == 16);
    assert(dirty_calls == 1);

    // 2. PE_ReleaseAllPartsWithoutSystem releases user parts (< 1000000000) and keeps system parts (>= 1000000000).
    struct parts user1 = { .no = 100, .controller_no = 0 };
    struct parts autosave = { .no = 500001, .controller_no = 0 };
    struct parts sys_msg = { .no = 1000001000, .controller_no = 0 };
    struct parts sys_v2 = { .no = 1000010000, .controller_no = 0 };
    TAILQ_INSERT_TAIL(&parts_list, &user1, parts_list_entry);
    TAILQ_INSERT_TAIL(&parts_list, &autosave, parts_list_entry);
    TAILQ_INSERT_TAIL(&parts_list, &sys_msg, parts_list_entry);
    TAILQ_INSERT_TAIL(&parts_list, &sys_v2, parts_list_entry);

    PE_ReleaseAllPartsWithoutSystem();
    assert(released_count == 2);
    assert(released_nos[0] == 100 && released_nos[1] == 500001);
    assert(TAILQ_FIRST(&parts_list) == &sys_msg);
    assert(TAILQ_NEXT(&sys_msg, parts_list_entry) == &sys_v2);
    assert(TAILQ_NEXT(&sys_v2, parts_list_entry) == NULL);

    // 3. In parts_v2, system overlay controller parts are also preserved even if no < 1000000000.
    parts_v2 = true;
    struct parts overlay_part = { .no = 42, .controller_no = PARTS_CONTROLLER_SYSTEM_OVERLAY };
    struct parts normal_v2 = { .no = 43, .controller_no = 0 };
    TAILQ_INSERT_TAIL(&parts_list, &overlay_part, parts_list_entry);
    TAILQ_INSERT_TAIL(&parts_list, &normal_v2, parts_list_entry);
    released_count = 0;
    PE_ReleaseAllPartsWithoutSystem();
    assert(released_count == 1 && released_nos[0] == 43);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_motion_seek_end_zero_duration_and_overflow_regressions(self):
        harness = (
            r'''
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

static bool is_motion = false;
static bool is_motion_paused = false;
static bool parts_began_click = false;
static int motion_t = 0;
static int motion_end_t = 0;
static int last_updated_t = -1;
static int update_calls = 0;
static int fini_calls = 0;

static void parts_update_all_motion(void) {
    update_calls++;
    last_updated_t = motion_t;
}

static void parts_fini_all_motion(void) { fini_calls++; }
'''
            + extract_function("xsystem4/src/parts/motion.c", "static void parts_end_motion(")
            + "\n"
            + extract_function("xsystem4/src/parts/motion.c", "void PE_SetMotionTime(")
            + "\n"
            + extract_function("xsystem4/src/parts/motion.c", "void PE_SeekEndMotion(")
            + "\nstatic int msgskip_speedup_rate = 1;\n"
            + extract_function("xsystem4/src/parts/motion.c", "void PE_UpdateMotionTime(")
            + r'''
int main(void) {
    // 1. PE_SeekEndMotion seeks to exact motion_end_t and ends motion even when parts_began_click == true.
    is_motion = true;
    is_motion_paused = false;
    parts_began_click = true;
    motion_t = 10;
    motion_end_t = 250;
    PE_SeekEndMotion();
    assert(last_updated_t == 250);
    assert(!is_motion && fini_calls == 1);

    // 2. Zero-duration motion completes immediately on PE_UpdateMotionTime(0, false).
    is_motion = true;
    motion_t = 0;
    motion_end_t = 0;
    PE_UpdateMotionTime(0, false);
    assert(!is_motion && fini_calls == 2);

    // 3. Message-skip overflow guard: huge dt * msgskip_speedup_rate clamps to INT_MAX and ends motion.
    is_motion = true;
    motion_t = 100;
    motion_end_t = 500;
    msgskip_speedup_rate = 10000;
    PE_UpdateMotionTime(500000, true); // 5e9 > INT_MAX
    assert(!is_motion && fini_calls == 3 && last_updated_t == INT_MAX);

    // 4. Negative delta time clamps to 0 without rewinding motion_t.
    is_motion = true;
    motion_t = 50;
    motion_end_t = 500;
    msgskip_speedup_rate = 1;
    update_calls = 0;
    PE_UpdateMotionTime(-100, false);
    assert(is_motion && motion_t == 50 && update_calls == 0);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_sact_trans_end_and_effect_present_post_transition_frame(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define possibly_unused __attribute__((unused))

static bool scene_is_dirty = false;
static bool frame_presented = false;
static int render_calls = 0;
static int swap_calls = 0;
static int effect_fini_calls = 0;
static int effect_update_calls = 0;
static uint32_t fake_time = 0;

static int vm_time(void) { return (int)fake_time; }
static void vm_sleep(int ms) { fake_time += (uint32_t)ms; }
static bool vm_reset_requested(void) { return false; }
static void sprite_call_plugins(void) {}
static void scene_render(void) { render_calls++; }
static void gfx_swap(void) { swap_calls++; }
static void gfx_mark_frame_presented(void) { frame_presented = true; }
static void gfx_clear_frame_presented(void) { frame_presented = false; }
static int effect_init(int type) { (void)type; return 1; }
static int effect_update(float rate) { (void)rate; effect_update_calls++; gfx_swap(); gfx_mark_frame_presented(); return 1; }
static int effect_fini(void) { effect_fini_calls++; return 1; }
'''
            + extract_function("xsystem4/src/hll/SACT2.c", "int sact_Effect(")
            + "\n"
            + extract_function("xsystem4/src/hll/SACT2.c", "int sact_TRANS_Update(")
            + "\n"
            + extract_function("xsystem4/src/hll/SACT2.c", "int sact_TRANS_End(")
            + r'''
int main(void) {
    // 1. TRANS_Update renders once & clears dirty; TRANS_End swaps final main_surface even if scene wasn't dirty.
    scene_is_dirty = true;
    assert(sact_TRANS_Update(0.0f) == 1);
    assert(!scene_is_dirty && render_calls == 1 && swap_calls == 1 && frame_presented);
    assert(sact_TRANS_End() == 1);
    assert(effect_fini_calls == 1 && swap_calls == 2 && frame_presented);

    // 2. TRANS_End with zero prior TRANS_Update calls (instant skip) still renders dirty scene and swaps.
    scene_is_dirty = true;
    assert(sact_TRANS_End() == 1);
    assert(!scene_is_dirty && render_calls == 2 && swap_calls == 3 && frame_presented);

    // 3. sact_Effect with time=0 renders and swaps final post-transition frame.
    swap_calls = 0;
    render_calls = 0;
    assert(sact_Effect(1, 0, 0) == 1);
    assert(!scene_is_dirty && render_calls == 1 && swap_calls == 1 && frame_presented);

    // 4. sact_Effect with time>0 finishes with a final post-effect swap.
    swap_calls = 0;
    effect_update_calls = 0;
    assert(sact_Effect(1, 32, 0) == 1);
    assert(effect_update_calls >= 1 && swap_calls == effect_update_calls + 1 && frame_presented);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_channel_play_does_not_strand_voice_without_audio_clock(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#define CHUNK_SIZE 4
#define WARNING(...) do {} while (0)

struct mixer { int mixer; };
static struct mixer g_mixers[2];
static struct mixer *mixers = g_mixers;
static int nr_mixers = 2;
static int audio_device = 0;
static int play_stream_calls = 0;

struct channel {
    int mixer_no;
    int voice;
    bool paused;
    unsigned volume;
    unsigned frame;
    struct { bool fading, pending; unsigned start_pos; float end_volume; } fade;
    struct { struct { int length; } sample; } stream;
    float data[CHUNK_SIZE * 2];
};

static void audio_lock(void) {}
static void audio_unlock(void) {}
static bool audio_clock_available(void) { return audio_device != 0; }
static int sts_mixer_play_stream(int *m, void *s, float g) {
    (void)m; (void)s; (void)g;
    play_stream_calls++;
    return 0;
}
'''
            + extract_function("xsystem4/src/audio_mixer.c", "int channel_play(")
            + r'''
int main(void) {
    struct channel ch = { .mixer_no = 0, .voice = -1, .volume = 50 };
    ch.fade.pending = true;
    ch.fade.end_volume = 0.8f;

    // Without an audio device/clock, channel_play must not allocate a stranded voice.
    assert(channel_play(&ch) == 0);
    assert(ch.voice == -1 && play_stream_calls == 0);
    assert(!ch.fade.pending && !ch.fade.fading && ch.volume == 80);

    // With an audio device open, playback succeeds normally.
    audio_device = 1;
    assert(channel_play(&ch) == 1);
    assert(ch.voice == 0 && play_stream_calls == 1);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_ios_xsystem35_gfx_remove_resets_view_dimensions(self):
        src = extract_function("xsystem35/src/gfx_video.c", "void gfx_Remove(")
        self.assertIn("view_w = 0;", src)
        self.assertIn("view_h = 0;", src)


if __name__ == "__main__":
    unittest.main()
