#!/usr/bin/env python3
"""Native ASan/UBSan regression tests for the 3-platform audit fixes:

1. xsystem35 mkdir_p skips devoptab/drive prefix (e.g. "sdmc:/") without calling mkdir("sdmc:").
2. xsystem4 gfx_refresh_viewport_if_needed resets cached dimensions across sessions and
   snapshot_texture_pixels respects byte budget cleanly without aborting.
3. xsystem4 movie_on_background shifts active APEG/MPEG wall clocks forward across sleep/background.
4. Switch hub_save_recover promotes orphaned <file>.switch-old when target is missing.
5. Switch runtime_menu switch_menu_present_sdl clears and letterboxes 640x360 on 4:3 renderers.
6. Cross-platform wiring invariants across Android, iOS, System 3, and Switch Hub.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
XSYS4 = ROOT / "xsystem4"
XSYS35 = ROOT / "xsystem35"
SWITCH_HUB = ROOT / "cmake" / "switch" / "hub"


def extract_function(path: Path, signature_prefix: str) -> str:
    src = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^{re.escape(signature_prefix)}[^;{{}}]*\{{", re.MULTILINE)
    m = pattern.search(src)
    if not m:
        raise AssertionError(f"Function not found: {signature_prefix} in {path}")
    start = m.start()
    brace = src.index("{", start)
    depth = 0
    i = brace
    in_str = None
    in_line_comment = False
    in_block_comment = False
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
            elif ch == in_str:
                in_str = None
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch in ('"', "'"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start : i + 1]
        i += 1
    raise AssertionError(f"Unbalanced braces for {signature_prefix}")


def compile_and_run(c_source: str, extra_flags=(), extra_sources=()) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "harness.c"
        exe = Path(tmp) / "harness"
        src.write_text(c_source, encoding="utf-8")
        cmd = [
            "cc",
            "-std=gnu11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O1",
            "-g",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            *extra_flags,
            str(src),
            *[str(p) for p in extra_sources],
            "-o",
            str(exe),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"Compile failed:\n{res.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        if run.returncode != 0:
            raise AssertionError(f"Run failed ({run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}")
        return run.stdout.strip()


class ThreePlatformAuditRegressionTests(unittest.TestCase):
    def test_xsystem35_mkdir_p_skips_sdmc_prefix_real_c(self):
        fn_mkdir_p = extract_function(XSYS35 / "src" / "filecheck.c", "int mkdir_p(")
        code = (
            r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>

static char calls[16][PATH_MAX];
static int nr_calls = 0;

static int make_dir(const char *path)
{
	assert(strcmp(path, "sdmc:") != 0);
	assert(nr_calls < 16);
	snprintf(calls[nr_calls++], sizeof(calls[0]), "%s", path);
	return 0;
}
"""
            + fn_mkdir_p
            + r"""
int main(void)
{
	assert(mkdir_p("sdmc:/switch/alicehub/saves/game1") == 0);
	assert(nr_calls == 4);
	assert(strcmp(calls[0], "sdmc:/switch") == 0);
	assert(strcmp(calls[1], "sdmc:/switch/alicehub") == 0);
	assert(strcmp(calls[2], "sdmc:/switch/alicehub/saves") == 0);
	assert(strcmp(calls[3], "sdmc:/switch/alicehub/saves/game1") == 0);

	nr_calls = 0;
	assert(mkdir_p("/tmp/a/b") == 0);
	assert(nr_calls == 3);
	assert(strcmp(calls[0], "/tmp") == 0);
	assert(strcmp(calls[1], "/tmp/a") == 0);
	assert(strcmp(calls[2], "/tmp/a/b") == 0);

	puts("OK");
	return 0;
}
"""
        )
        self.assertEqual(compile_and_run(code), "OK")

    def test_xsystem4_viewport_session_reset_and_backup_budget_real_c(self):
        video_c = XSYS4 / "src" / "video.c"
        fn_scale = extract_function(video_c, "void gfx_update_screen_scale(")
        fn_refresh = extract_function(video_c, "static void gfx_refresh_viewport_if_needed(")
        fn_bytes = extract_function(video_c, "static size_t snapshot_texture_bytes(")
        fn_snap = extract_function(video_c, "static bool snapshot_texture_pixels(")
        code = (
            r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ALICEHUB_IOS 1
typedef unsigned int GLuint;
typedef unsigned int GLenum;
typedef int GLint;
enum {
	GL_TEXTURE_2D = 1, GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER,
	GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T, GL_LINEAR, GL_CLAMP_TO_EDGE,
	GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_COMPLETE,
	GL_RGBA, GL_RGB, GL_UNSIGNED_BYTE, GL_NO_ERROR
};
typedef struct { int x, y, w, h; } SDL_Rect;
typedef void SDL_Window;
struct backup_tex_entry {
	GLuint old_handle;
	int w, h;
	GLenum internal_format;
	GLint min_filter, mag_filter, wrap_s, wrap_t;
	bool rgb_only;
	uint8_t *pixels;
};
static struct { SDL_Window *window; int w, h; SDL_Rect viewport; } sdl;
static int mock_win_w = 0, mock_win_h = 0;
static int viewport_last_display_w = 0, viewport_last_display_h = 0;
static int viewport_last_logical_w = 0, viewport_last_logical_h = 0;
static void SDL_GetWindowSize(SDL_Window *win, int *w, int *h) { (void)win; *w = mock_win_w; *h = mock_win_h; }
static bool glIsTexture(GLuint h) { return h != 0; }
static void glBindTexture(GLenum t, GLuint h) { (void)t; (void)h; }
static void glGetTexParameteriv(GLenum t, GLenum p, GLint *v) { (void)t; (void)p; *v = GL_LINEAR; }
static void glFramebufferTexture2D(GLenum f, GLenum a, GLenum t, GLuint h, GLint l) { (void)f; (void)a; (void)t; (void)h; (void)l; }
static GLenum glCheckFramebufferStatus(GLenum f) { (void)f; return GL_FRAMEBUFFER_COMPLETE; }
static GLenum glGetError(void) { return GL_NO_ERROR; }
static void glReadPixels(int x, int y, int w, int h, GLenum fmt, GLenum type, void *buf) {
	(void)x; (void)y; (void)fmt; (void)type;
	memset(buf, 0x5A, (size_t)w * (size_t)h * 4u);
}
"""
            + fn_scale
            + "\n"
            + fn_refresh
            + "\n"
            + fn_bytes
            + "\n"
            + fn_snap
            + r"""
int main(void)
{
	/* Session 1: landscape 844x390 on 1280x720 game */
	int dummy_win = 1;
	sdl.window = &dummy_win;
	sdl.w = 1280; sdl.h = 720;
	mock_win_w = 844; mock_win_h = 390;
	gfx_refresh_viewport_if_needed();
	assert(sdl.viewport.x == 75 && sdl.viewport.y == 0 && sdl.viewport.w == 693 && sdl.viewport.h == 390);

	/* Simulate gfx_fini() reset on session end */
	viewport_last_display_w = viewport_last_display_h = 0;
	viewport_last_logical_w = viewport_last_logical_h = 0;

	/* Session 2: starts briefly portrait (390x844), then rotates to 844x390 */
	mock_win_w = 390; mock_win_h = 844;
	gfx_update_screen_scale();
	assert(sdl.viewport.x == 0 && sdl.viewport.y == 312 && sdl.viewport.w == 390 && sdl.viewport.h == 219);
	mock_win_w = 844; mock_win_h = 390;
	gfx_refresh_viewport_if_needed();
	assert(sdl.viewport.x == 75 && sdl.viewport.y == 0 && sdl.viewport.w == 693 && sdl.viewport.h == 390);

	/* Backup budget cap: 512x512 RGB (768 KiB) fits in 1 MiB budget; second 512x512 RGBA (1 MiB) skipped cleanly */
	size_t budget = 1024u * 1024u;
	struct backup_tex_entry e1 = {0}, e2 = {0};
	assert(snapshot_texture_pixels(1, 512, 512, GL_RGB, true, &budget, &e1));
	assert(e1.pixels != NULL);
	assert(budget == 1024u * 1024u - 512u * 512u * 3u);
	assert(!snapshot_texture_pixels(2, 512, 512, GL_RGBA, false, &budget, &e2));
	assert(e2.pixels == NULL);
	free(e1.pixels);

	puts("OK");
	return 0;
}
"""
        )
        self.assertEqual(compile_and_run(code), "OK")

    def test_switch_hub_save_recover_promotes_switch_old_real_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "saves"
            save_dir.mkdir()
            (save_dir / "SaveData01.asd.switch-old").write_bytes(b"GOODSAVE")
            (save_dir / "SaveData02.asd").write_bytes(b"NEWERSAVE")
            (save_dir / "SaveData02.asd.switch-old").write_bytes(b"OLDERSAVE")

            code = f"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "fs_util.h"

int main(void)
{{
	assert(hub_save_recover("{save_dir}"));
	FILE *f1 = fopen("{save_dir}/SaveData01.asd", "rb");
	assert(f1 != NULL);
	char buf[32] = {{0}};
	assert(fread(buf, 1, 8, f1) == 8 && strcmp(buf, "GOODSAVE") == 0);
	fclose(f1);
	assert(fopen("{save_dir}/SaveData01.asd.switch-old", "rb") == NULL);

	/* Existing target must NOT be overwritten by .switch-old */
	FILE *f2 = fopen("{save_dir}/SaveData02.asd", "rb");
	assert(f2 != NULL);
	memset(buf, 0, sizeof(buf));
	assert(fread(buf, 1, 9, f2) == 9 && strcmp(buf, "NEWERSAVE") == 0);
	fclose(f2);
	puts("OK");
	return 0;
}}
"""
            out = compile_and_run(
                code,
                extra_flags=["-I", str(SWITCH_HUB), "-Wno-unused-function"],
                extra_sources=[SWITCH_HUB / "fs_util.c"],
            )
            self.assertEqual(out, "OK")

    def test_switch_menu_present_sdl_letterboxes_4_3_real_c(self):
        fn_present = extract_function(SWITCH_HUB / "runtime_menu.c", "bool switch_menu_present_sdl(")
        code = (
            r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>

typedef struct { int w, h; } SDL_Surface;
typedef struct { int x, y, w, h; } SDL_Rect;
typedef void SDL_Renderer;
typedef void SDL_Texture;
static int cleared = 0, presented = 0, logical_w = 640, logical_h = 480;
static SDL_Rect last_dst;
static SDL_Texture *SDL_CreateTextureFromSurface(SDL_Renderer *r, SDL_Surface *s) { (void)r; (void)s; static int t; return &t; }
static void SDL_SetRenderDrawColor(SDL_Renderer *r, int a, int b, int c, int d) { (void)r; (void)a; (void)b; (void)c; (void)d; }
static int SDL_RenderClear(SDL_Renderer *r) { (void)r; cleared++; return 0; }
static void SDL_RenderGetLogicalSize(SDL_Renderer *r, int *w, int *h) { (void)r; *w = logical_w; *h = logical_h; }
static int SDL_GetRendererOutputSize(SDL_Renderer *r, int *w, int *h) { (void)r; *w = 1280; *h = 720; return 0; }
static int SDL_RenderCopy(SDL_Renderer *r, SDL_Texture *t, const SDL_Rect *src, const SDL_Rect *dst) {
	(void)r; (void)t; (void)src;
	assert(dst != NULL);
	last_dst = *dst;
	return 0;
}
static void SDL_RenderPresent(SDL_Renderer *r) { (void)r; presented++; }
static void SDL_DestroyTexture(SDL_Texture *t) { (void)t; }
"""
            + fn_present
            + r"""
int main(void)
{
	SDL_Surface panel = { .w = 640, .h = 360 };
	assert(switch_menu_present_sdl(NULL, &panel));
	assert(cleared == 1 && presented == 1);
	assert(last_dst.x == 0 && last_dst.y == 60 && last_dst.w == 640 && last_dst.h == 360);

	/* Output-size fallback when logical size is 0 (16:9 1280x720) */
	logical_w = logical_h = 0;
	assert(switch_menu_present_sdl(NULL, &panel));
	assert(last_dst.x == 0 && last_dst.y == 0 && last_dst.w == 1280 && last_dst.h == 720);
	puts("OK");
	return 0;
}
"""
        )
        self.assertEqual(compile_and_run(code), "OK")

    def test_movie_on_background_clamps_underflow_real_c(self):
        plmpeg = XSYS4 / "src" / "movie_plmpeg.c"
        fn_clamp = extract_function(plmpeg, "static uint32_t shift_movie_tick_clamped(")
        fn_bg = extract_function(plmpeg, "void movie_on_background(")
        code = (
            r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef void SDL_mutex;
static uint32_t fake_ticks = 1000;
static uint32_t SDL_GetTicks(void) { return fake_ticks; }
static int SDL_LockMutex(SDL_mutex *m) { (void)m; return 0; }
static int SDL_UnlockMutex(SDL_mutex *m) { (void)m; return 0; }

struct apeg_context { bool playing; uint32_t start_ticks_ms; };
struct movie_context {
	void *plm;
	struct apeg_context *apeg;
	bool plm_playing;
	bool skipped;
	uint32_t wall_time_ms;
	SDL_mutex *timer_mutex;
};

static struct movie_context *active_movies[4];
static int nr_active_movies = 0;
static bool movie_bg_paused = false;
static uint32_t movie_bg_pause_tick = 0;
"""
            + fn_clamp
            + "\n"
            + fn_bg
            + r"""
int main(void)
{
	int dummy_plm = 1;
	struct apeg_context apeg = { .playing = true, .start_ticks_ms = 900 };
	struct movie_context m_apeg = { .apeg = &apeg };
	struct movie_context m_plm = { .plm = &dummy_plm, .plm_playing = true, .wall_time_ms = 1200 };
	struct movie_context m_zero = { .plm = &dummy_plm, .plm_playing = true, .wall_time_ms = 0 };
	active_movies[0] = &m_apeg;
	active_movies[1] = &m_plm;
	active_movies[2] = &m_zero;
	nr_active_movies = 3;

	/* Background at t=1000, resume at t=2000 (delta=1000).
	 * m_plm had wall_time_ms=1200 (> pause_tick), so 1200+1000=2200 MUST clamp to 2000! */
	fake_ticks = 1000;
	movie_on_background(true);
	fake_ticks = 2000;
	movie_on_background(false);

	assert(apeg.start_ticks_ms == 1900);
	assert(m_plm.wall_time_ms == 2000);
	assert((uint32_t)(fake_ticks - m_plm.wall_time_ms) == 0);
	/* Unstarted movie (wall_time_ms == 0) must stay 0 */
	assert(m_zero.wall_time_ms == 0);

	puts("OK");
	return 0;
}
"""
        )
        self.assertEqual(compile_and_run(code), "OK")

    def test_xsystem35_mixer_reopen_preserves_rate_and_bgm_real_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "sdl_compat.h").write_text(
                r"""
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
typedef uint8_t Uint8;
typedef uint16_t Uint16;
typedef uint32_t Uint32;
#define AUDIO_S16LSB 0x8010
#define SDL_AUDIO_ALLOW_FREQUENCY_CHANGE 1
#define SDL_TRUE 1
static inline void *SDL_IOFromConstMem(const void *m, size_t s) { (void)m; (void)s; return NULL; }
""",
                encoding="utf-8",
            )
            (t / "SDL_mixer.h").write_text(
                r"""
#pragma once
#include <stdbool.h>
#include <stdint.h>
#define SDL_MIXER_MAJOR_VERSION 2
#define SDL_MIXER_MINOR_VERSION 8
#define SDL_MIXER_PATCHLEVEL 0
#define SDL_MIXER_VERSION_ATLEAST(a,b,c) 1
#define MIX_INIT_MP3 1
#define MIX_INIT_OGG 2
#define MIX_INIT_MID 4
#define MIX_MAX_VOLUME 128
#define MUS_MID 1
typedef struct { uint8_t *abuf; uint32_t alen; } Mix_Chunk;
typedef struct { int id; } Mix_Music;

int Mix_Init(int flags);
void Mix_Quit(void);
int Mix_OpenAudioDevice(int freq, uint16_t fmt, int ch, int chunk, const char *dev, int changes);
void Mix_CloseAudio(void);
int Mix_QuerySpec(int *freq, uint16_t *fmt, int *ch);
int Mix_AllocateChannels(int numchans);
Mix_Chunk *Mix_LoadWAV_RW(void *rw, int f);
Mix_Chunk *Mix_QuickLoad_RAW(uint8_t *mem, uint32_t len);
void Mix_FreeChunk(Mix_Chunk *c);
int Mix_PlayChannel(int ch, Mix_Chunk *c, int loops);
int Mix_HaltChannel(int ch);
int Mix_FadeOutChannel(int ch, int ms);
void Mix_Pause(int ch);
void Mix_Resume(int ch);
int Mix_Playing(int ch);
int Mix_Volume(int ch, int vol);
Mix_Music *Mix_LoadMUS_RW(void *rw, int f);
Mix_Music *Mix_LoadMUSType_RW(void *rw, int t, int f);
Mix_Music *Mix_LoadMUS(const char *p);
void Mix_FreeMusic(Mix_Music *m);
int Mix_FadeInMusic(Mix_Music *m, int loops, int ms);
int Mix_PlayMusic(Mix_Music *m, int loops);
int Mix_FadeOutMusic(int ms);
void Mix_PauseMusic(void);
void Mix_ResumeMusic(void);
int Mix_PlayingMusic(void);
int Mix_VolumeMusic(int vol);
void Mix_PauseAudio(int pause_on);
""",
                encoding="utf-8",
            )
            harness = r"""
#include <assert.h>
#include <stdio.h>
#include "mixer.h"
#include "SDL_mixer.h"

static int g_open_calls = 0, g_close_calls = 0;
static int g_last_open_freq = 0, g_last_open_changes = -1;
static int g_fail_next_open = 0;
static int g_music_playing = 0, g_music_paused = 0, g_music_loops = 0, g_music_vol = -1;
static int g_play_music_calls = 0;
static int g_audio_paused = 0;
static Mix_Music g_mus = { .id = 42 };

int Mix_Init(int flags) { return flags; }
void Mix_Quit(void) {}
int Mix_OpenAudioDevice(int freq, uint16_t fmt, int ch, int chunk, const char *dev, int changes) {
	(void)fmt; (void)ch; (void)chunk; (void)dev;
	g_open_calls++;
	g_last_open_freq = freq;
	g_last_open_changes = changes;
	if (g_fail_next_open) { g_fail_next_open = 0; return -1; }
	return 0;
}
void Mix_CloseAudio(void) { g_close_calls++; g_music_playing = 0; }
int Mix_QuerySpec(int *freq, uint16_t *fmt, int *ch) {
	(void)fmt; (void)ch;
	if (freq) *freq = 48000;
	return 1;
}
int Mix_AllocateChannels(int numchans) { return numchans; }
Mix_Chunk *Mix_LoadWAV_RW(void *rw, int f) { (void)rw; (void)f; return NULL; }
Mix_Chunk *Mix_QuickLoad_RAW(uint8_t *m, uint32_t l) { (void)m; (void)l; return NULL; }
void Mix_FreeChunk(Mix_Chunk *c) { (void)c; }
int Mix_PlayChannel(int ch, Mix_Chunk *c, int loops) { (void)ch; (void)c; (void)loops; return 0; }
int Mix_HaltChannel(int ch) { (void)ch; return 0; }
int Mix_FadeOutChannel(int ch, int ms) { (void)ch; (void)ms; return 0; }
void Mix_Pause(int ch) { (void)ch; }
void Mix_Resume(int ch) { (void)ch; }
int Mix_Playing(int ch) { (void)ch; return 0; }
int Mix_Volume(int ch, int vol) { (void)ch; (void)vol; return 0; }
Mix_Music *Mix_LoadMUS_RW(void *rw, int f) { (void)rw; (void)f; return &g_mus; }
Mix_Music *Mix_LoadMUSType_RW(void *rw, int ty, int f) { (void)rw; (void)ty; (void)f; return &g_mus; }
Mix_Music *Mix_LoadMUS(const char *p) { (void)p; return &g_mus; }
void Mix_FreeMusic(Mix_Music *m) { (void)m; }
int Mix_FadeInMusic(Mix_Music *m, int loops, int ms) {
	(void)m; (void)ms; g_music_playing = 1; g_music_paused = 0; g_music_loops = loops; return 0;
}
int Mix_PlayMusic(Mix_Music *m, int loops) {
	(void)m; g_play_music_calls++; g_music_playing = 1; g_music_paused = 0; g_music_loops = loops; return 0;
}
int Mix_FadeOutMusic(int ms) { (void)ms; g_music_playing = 0; return 1; }
void Mix_PauseMusic(void) { g_music_paused = 1; }
void Mix_ResumeMusic(void) { g_music_paused = 0; }
int Mix_PlayingMusic(void) { return g_music_playing; }
int Mix_VolumeMusic(int vol) { g_music_vol = vol; return vol; }
void Mix_PauseAudio(int pause_on) { g_audio_paused = pause_on; }

int main(void) {
	/* Failed startup mixer_init must NOT allow retry/foreground to open an orphaned device */
	g_fail_next_open = 1;
	assert(!mixer_init(16, 1024));
	assert(g_open_calls == 1);
	mixer_retry_audio_device();
	mixer_pause_all(false);
	assert(g_open_calls == 1);
	g_open_calls = 0;

	assert(mixer_init(16, 1024));
	assert(g_open_calls == 1);
	mixer_music *bgm = mixer_music_load_file("bgm.ogg");
	assert(bgm != NULL);
	mixer_music_set_gain(bgm, 0.5f);
	assert(mixer_music_play(bgm, -1, 0));
	assert(g_music_playing == 1 && g_music_vol == 64);

	/* Device removal while open fails immediate reopen, then retry succeeds at locked 48000 Hz */
	g_fail_next_open = 1;
	mixer_handle_device_removed();
	assert(g_close_calls == 1 && g_open_calls == 2);
	assert(g_last_open_freq == 48000 && g_last_open_changes == 0);
	assert(g_music_playing == 0);
	assert(mixer_music_playing(bgm));

	mixer_retry_audio_device();
	assert(g_open_calls == 3 && g_last_open_freq == 48000 && g_last_open_changes == 0);
	assert(g_play_music_calls == 1 && g_music_playing == 1 && g_music_loops == -1 && g_music_vol == 64);

	/* Removal while backgrounded defers reopen until foreground resume */
	mixer_pause_all(true);
	assert(g_audio_paused == 1);
	mixer_handle_device_removed();
	assert(g_close_calls == 2 && g_open_calls == 3);
	mixer_pause_all(false);
	assert(g_open_calls == 4 && g_play_music_calls == 2 && g_music_playing == 1 && g_audio_paused == 0);

	mixer_music_free(bgm);
	mixer_quit();
	puts("OK");
	return 0;
}
"""
            mixer_copy = t / "mixer.sdl2mixer.c"
            mixer_copy.write_text((XSYS35 / "src" / "mixer.sdl2mixer.c").read_text(encoding="utf-8"), encoding="utf-8")
            out = compile_and_run(
                harness,
                extra_flags=["-I", str(t), "-I", str(XSYS35 / "src")],
                extra_sources=[mixer_copy],
            )
            self.assertEqual(out, "OK")

    def test_cross_platform_audit_invariants(self):
        act = (ROOT / "project/app/src/main/java/io/github/kichikuou/xsystem4/XSystem4Activity.kt").read_text(encoding="utf-8")
        self.assertIn("activeInputWaitCanceller", act)
        self.assertIn("activeInputWaitCanceller?.invoke()", act)
        self.assertIn("isDestroying = true", act)
        self.assertIn("isDestroying || isFinishing || isDestroyed", act)

        s3_ios = (ROOT / "cmake/system3/window.ios.m").read_text(encoding="utf-8")
        self.assertIn("UISceneWillDeactivateNotification", s3_ios)
        self.assertIn("UISceneDidActivateNotification", s3_ios)
        self.assertIn("alicehub_system3_on_background(true)", s3_ios)
        self.assertIn("alicehub_system3_destroy_renderer", s3_ios)
        self.assertIn("system3_session_active", s3_ios)

        s3_cmake = (ROOT / "cmake/system3/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("SDL_DestroyRenderer=alicehub_system3_destroy_renderer", s3_cmake)
        self.assertIn("system3_handle_audio_device_removed", s3_cmake)
        self.assertIn("!defined(__ANDROID__) && !defined(ALICEHUB_IOS) && !defined(__SWITCH__)", s3_cmake)

        savedata_c = (XSYS35 / "src" / "savedata.c").read_text(encoding="utf-8")
        self.assertIn("if (backed_up && bak)\n\t\tremove(bak);", savedata_c)
        self.assertIn('snprintf(bak, n, "%s.bak", canonical);\n\t\tremove(bak);', savedata_c)

        ios_app = (ROOT / "ios/App/AliceHubApp.swift").read_text(encoding="utf-8")
        self.assertIn("final class LandscapeHostingController", ios_app)

        online_c = (SWITCH_HUB / "online.c").read_text(encoding="utf-8")
        self.assertIn("hub_exit_lock()", online_c)
        self.assertIn("hub_exit_unlock()", online_c)

        input_c = (XSYS4 / "src" / "input.c").read_text(encoding="utf-8")
        self.assertIn(
            "if (!gfx_android_consume_lifecycle_event(SDL_APP_WILLENTERBACKGROUND)) {\n"
            "\t\tgfx_android_on_background();\n"
            "\t\tsavedata_flush_on_background();\n"
            "\t}",
            input_c,
        )

        xs35_c = (XSYS35 / "src" / "xsystem35.c").read_text(encoding="utf-8")
        self.assertIn("alicehub_bridge_reset();\n\tevent_reset_input_state();", xs35_c)


if __name__ == "__main__":
    unittest.main()
