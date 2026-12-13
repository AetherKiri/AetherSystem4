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

#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/file.h"
#include "system4/fnl.h"
#include "system4/hashtable.h"
#include "system4/string.h"
#include "system4/utfsjis.h"

#include "gfx/gfx.h"
#include "gfx/font.h"
#ifdef __ANDROID__
#include <SDL.h>
#include <jni.h>
#include <pthread.h>
#include "input.h"
#endif
#if defined(ALICEHUB_IOS) || defined(XSYSTEM4_EMBEDDED)
#include "sact.h"
#endif
#include "vm.h"
#include "xsystem4.h"
#ifdef _WIN32
#include <SDL.h>
#include "input.h"
#include "windows/game_translation.h"
#endif

/*
 * NOTE: There are two different text rendering APIs: SACT2 and DrawGraph.
 *
 *       SACT2 is a stateless API which uses the text_metrics structure.
 *       It is implemented via the single function gfx_render_text and
 *       supports bold and outlined font styles.
 *
 *       DrawGraph is a stateful API that uses the font_metrics structure.
 *       The various gfx_setfont_* and gfx_draw_text* functions implement
 *       this API. It supports bold, underline and strikethrough font
 *       styles and two different rendering modes (pixel map and alpha map)
 */

#define DEFAULT_FONT_GOTHIC "fonts/VL-Gothic-Regular.ttf"
#define DEFAULT_FONT_MINCHO "fonts/HanaMinA.ttf"

#define MAX_FNL_FONTS 32
struct font *font_ttf[2] = {0};
struct font *font_fnl[MAX_FNL_FONTS] = {0};

// Controls whether edge widths are taken into account during text layout.
bool gfx_text_advance_edges = false;

// Set when a font picked by the user (--font-gothic/--font-mincho) loaded or
// failed to load. Queried by the Android UI (cross-thread) so it can tell the
// player whether the chosen font is actually in use, and checked before
// substituting .fnl bitmap fonts.
static bool user_font_loaded[2] = { false, false };
static bool user_font_failed = false;

#ifdef __SWITCH__
extern struct font *ft_font_load_switch_shared(bool prefer_sc);
#endif

static struct font *load_bundled_font(const char *rel_path)
{
	const char *data_dir = getenv("XSYS4_DATA_DIR");
	char path[PATH_MAX];
	if (data_dir && *data_dir) {
		int n = snprintf(path, sizeof(path), "%s/%s", data_dir, rel_path);
		if (n > 0 && (size_t)n < sizeof(path)) {
			struct font *font = ft_font_load(path);
			if (font)
				return font;
		}
		n = snprintf(path, sizeof(path), "%s/xsystem4/%s", data_dir, rel_path);
		if (n > 0 && (size_t)n < sizeof(path)) {
			struct font *font = ft_font_load(path);
			if (font)
				return font;
		}
	}
	int n = snprintf(path, sizeof(path), XSYS4_DATA_DIR "/%s", rel_path);
	if (n > 0 && (size_t)n < sizeof(path)) {
		struct font *font = ft_font_load(path);
		if (font)
			return font;
	}
#ifdef __SWITCH__
	n = snprintf(path, sizeof(path), "sdmc:/switch/alicehub/assets/%s", rel_path);
	if (n > 0 && (size_t)n < sizeof(path)) {
		struct font *font = ft_font_load(path);
		if (font)
			return font;
	}
#endif
	return ft_font_load(rel_path);
}

static struct font *load_font(enum font_face type)
{
	static const char *local_font_paths[] = {
		[FONT_GOTHIC] = DEFAULT_FONT_GOTHIC,
		[FONT_MINCHO] = DEFAULT_FONT_MINCHO
	};
	static const char *gbk_gothic_paths[] = {
#ifdef __ANDROID__
		"/system/fonts/NotoSansCJK-Regular.ttc",
		"/system/fonts/NotoSansSC-Regular.otf",
		"/system/fonts/NotoSansSC-VF.ttf",
		"/system/fonts/NotoSansHans-Regular.otf",
		"/system/fonts/SourceHanSansCN-Regular.otf",
		"/system/fonts/MiSans-Regular.ttf",
		"/system/fonts/HarmonyOS_Sans_SC_Regular.ttf",
		"/system/fonts/DroidSansFallback.ttf",
#else
		"/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
		"/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
		"/usr/share/fonts/truetype/NotoSansCJK-Regular.ttc",
		"/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
		"/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
#endif
	};
	static const char *gbk_mincho_paths[] = {
#ifdef __ANDROID__
		"/system/fonts/NotoSerifCJK-Regular.ttc",
#else
		"/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
		"/usr/share/fonts/truetype/noto/NotoSerifCJK-Regular.ttc",
#endif
	};

#if defined(ALICEHUB_IOS) || defined(XSYSTEM4_EMBEDDED) || defined(ALICEHUB_LINUX)
	static const char *const default_font_env[2][2] = {
		{ [FONT_GOTHIC] = "XSYSTEM4_FONT_GOTHIC", [FONT_MINCHO] = "XSYSTEM4_FONT_MINCHO" },
		{ [FONT_GOTHIC] = "XSYSTEM4_FONT_GOTHIC_SC", [FONT_MINCHO] = "XSYSTEM4_FONT_MINCHO_SC" },
	};
#endif

	struct font *font;
	bool use_sc_fonts = sys4_text_is_gbk || sys4_has_mai_word_table();
#ifdef __ANDROID__
	const char *ai_inject_env = getenv("XSYSTEM4_AI_INJECT_FONTS");
	if (ai_inject_env && strcmp(ai_inject_env, "1") == 0)
		use_sc_fonts = true;
#endif
	user_font_loaded[type] = false;
	// user specified font
	if (config.font_paths[type] && (font = ft_font_load(config.font_paths[type]))) {
		user_font_loaded[type] = true;
#ifdef __ANDROID__
		// The picked font may not cover every glyph the game uses (kana, CJK
		// punctuation, symbols); fall back to a system CJK or bundled face for
		// missing codepoints instead of rendering blanks.
		struct font *fallback = NULL;
		if (type == FONT_MINCHO) {
			for (size_t i = 0; i < sizeof(gbk_mincho_paths) / sizeof(gbk_mincho_paths[0]); i++) {
				if (!strcmp(gbk_mincho_paths[i], config.font_paths[type]))
					continue;
				if ((fallback = ft_font_load(gbk_mincho_paths[i])))
					break;
			}
		}
		if (!fallback) {
			for (size_t i = 0; i < sizeof(gbk_gothic_paths) / sizeof(gbk_gothic_paths[0]); i++) {
				if (!strcmp(gbk_gothic_paths[i], config.font_paths[type]))
					continue;
				if ((fallback = ft_font_load(gbk_gothic_paths[i])))
					break;
			}
		}
		if (!fallback)
			fallback = load_bundled_font(local_font_paths[type]);
		if (fallback)
			ft_font_set_fallback(font, fallback);
#elif defined(ALICEHUB_WINDOWS)
		const char *env_fallback = getenv("XSYSTEM4_FONT_FALLBACK");
		if (env_fallback && *env_fallback && strcmp(env_fallback, config.font_paths[type]) != 0)
			ft_font_set_fallback(font, ft_font_load(env_fallback));
#endif
		return font;
	}
	if (config.font_paths[type]) {
		// The user picked this font but FreeType could not open it; the engine keeps
		// going with its built-in font instead of showing no text at all.
		__atomic_store_n(&user_font_failed, true, __ATOMIC_RELEASE);
	}
#if defined(XSYSTEM4_EMBEDDED) || defined(ALICEHUB_IOS) || defined(ALICEHUB_LINUX)
	// platform default set by the launcher
	const char *env_font = getenv(default_font_env[use_sc_fonts][type]);
	if (env_font && *env_font && (font = ft_font_load(env_font))) {
		struct font *fallback = NULL;
#ifdef ALICEHUB_LINUX
		const char *env_fallback = getenv("XSYSTEM4_FONT_FALLBACK");
		if (env_fallback && *env_fallback && strcmp(env_fallback, env_font) != 0)
			fallback = ft_font_load(env_fallback);
#endif
		if (!fallback)
			fallback = load_bundled_font(local_font_paths[FONT_MINCHO]);
		ft_font_set_fallback(font, fallback);
		return font;
	}
#endif
	if (use_sc_fonts) {
		const char *const *paths = type == FONT_GOTHIC ? gbk_gothic_paths : gbk_mincho_paths;
		size_t nr_paths = type == FONT_GOTHIC
			? sizeof(gbk_gothic_paths) / sizeof(gbk_gothic_paths[0])
			: sizeof(gbk_mincho_paths) / sizeof(gbk_mincho_paths[0]);
		for (size_t i = 0; i < nr_paths; i++) {
			if ((font = ft_font_load(paths[i]))) {
#ifdef ALICEHUB_LINUX
				const char *env_fallback = getenv("XSYSTEM4_FONT_FALLBACK");
				if (env_fallback && *env_fallback && strcmp(env_fallback, paths[i]) != 0)
					ft_font_set_fallback(font, ft_font_load(env_fallback));
#endif
				return font;
			}
		}
		if ((font = load_bundled_font(local_font_paths[FONT_MINCHO])))
			return font;
#ifdef __SWITCH__
		if ((font = ft_font_load_switch_shared(true)))
			return font;
#endif
	}
	// installed / relocatable / local default font
	if ((font = load_bundled_font(local_font_paths[type]))) {
#ifdef __ANDROID__
		struct font *fallback = NULL;
		if (type == FONT_MINCHO) {
			for (size_t i = 0; i < sizeof(gbk_mincho_paths) / sizeof(gbk_mincho_paths[0]); i++) {
				if ((fallback = ft_font_load(gbk_mincho_paths[i])))
					break;
			}
		}
		if (!fallback) {
			for (size_t i = 0; i < sizeof(gbk_gothic_paths) / sizeof(gbk_gothic_paths[0]); i++) {
				if ((fallback = ft_font_load(gbk_gothic_paths[i])))
					break;
			}
		}
		if (fallback)
			ft_font_set_fallback(font, fallback);
#endif
#ifdef ALICEHUB_LINUX
		const char *env_fallback = getenv("XSYSTEM4_FONT_FALLBACK");
		if (env_fallback && *env_fallback)
			ft_font_set_fallback(font, ft_font_load(env_fallback));
#endif
		return font;
	}
#ifdef __SWITCH__
	if ((font = ft_font_load_switch_shared(use_sc_fonts)))
		return font;
#endif
	ERROR("Failed to load %s font", type == FONT_GOTHIC ? "gothic" : "mincho");
}

static bool font_initialized = false;
#if defined(ALICEHUB_IOS) || defined(XSYSTEM4_EMBEDDED)
static struct fnl *session_fnl;
#endif

// Chinese releases (UTF-8, GBK, or CHS.TBL) substitute a TTF for .fnl bitmap
// fonts, whose glyphs fill only part of the cell (e.g. 0.56–0.81 of cell height).
// Scale each .fnl face index to match its original glyph width/height ratio and
// vertically center it within the cell so text matches the original layout.
static float fnl_substitute_scales[MAX_FNL_FONTS];
static unsigned fnl_substitute_count = 0;

static uint32_t read_le32(const uint8_t *p)
{
	return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static bool fnl_uses_ttf_substitute(void)
{
	// Only bypass a usable .fnl bitmap library when a user-picked Gothic TTF
	// actually loaded (get_font() routes .fnl face >= 256 to font_ttf[FONT_GOTHIC]).
#if defined(__ANDROID__) || defined(_WIN32)
	if (text_inject_is_enabled())
		return true;
#endif
#ifdef __ANDROID__
	const char *ai_inject_env = getenv("XSYSTEM4_AI_INJECT_FONTS");
	if (ai_inject_env && strcmp(ai_inject_env, "1") == 0)
		return true;
#endif
	return sys4_text_is_gbk || sys4_has_mai_word_table() || !config.fnl_path
		|| (user_font_loaded[FONT_GOTHIC] && !config.prefer_fnl_metrics);
}

static void set_fnl_substitute_scales(const float *scales, unsigned count)
{
	if (count > MAX_FNL_FONTS)
		count = MAX_FNL_FONTS;
	for (unsigned i = 0; i < count; i++)
		fnl_substitute_scales[i] = scales[i];
	fnl_substitute_count = count;
}

static void apply_fallback_fnl_substitute_scale(void)
{
	// Fallback ratios measured from each title's original *Font.fnl (full-width glyph
	// width / cell height) for packages that omit the .fnl (Evenicle 2 Rance, Evenicle
	// Gaiden) or repacks with stripped *Font.fnl files. Games whose face >= 256 uses
	// native 1.0x TTF sizing (Rance 10, Okusama, Dohna Dohna) stay unscaled.
	if (game_night_remaster) {
		static const float s[] = { 163.f / 288.f, 149.f / 192.f, 154.f / 192.f, 159.f / 192.f, 156.f / 192.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_evenicle2 || game_evenicle2_rance) {
		static const float s[] = { 159.f / 200.f, 118.f / 176.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_evenicle || game_evenicle_rance || game_evenicle_gaiden) {
		static const float s[] = { 190.f / 272.f, 87.f / 112.f, 77.f / 96.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_ixseal) {
		static const float s[] = { 293.f / 440.f, 154.f / 240.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_oyakorankan) {
		static const float s[] = { 43.f / 56.f, 84.f / 120.f, 61.f / 80.f, 107.f / 160.f, 89.f / 136.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_tsumamigui3 || game_tsumamigui3_jun || game_tsumamigui3_ntr) {
		static const float s[] = { 129.f / 192.f, 112.f / 160.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_haharanman) {
		static const float s[] = { 123.f / 160.f, 152.f / 200.f, 131.f / 160.f, 104.f / 160.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_rance01) {
		static const float s[] = { 309.f / 384.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_rance03) {
		static const float s[] = { 268.f / 384.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_rance8) {
		static const float s[] = { 134.f / 192.f, 149.f / 192.f, 90.f / 128.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	} else if (game_rance9) {
		static const float s[] = { 120.f / 160.f, 101.f / 144.f, 128.f / 168.f, 148.f / 224.f, 145.f / 224.f, 109.f / 200.f };
		set_fnl_substitute_scales(s, sizeof(s) / sizeof(s[0]));
	}
}

static float get_fnl_substitute_scale(unsigned face)
{
	if (face <= 255 || !fnl_uses_ttf_substitute() || !fnl_substitute_count)
		return 1.0f;
	unsigned idx = face - 256;
	return idx < fnl_substitute_count ? fnl_substitute_scales[idx] : fnl_substitute_scales[0];
}

int gfx_get_fnl_substitute_y_pad(unsigned face, float size)
{
	float scale = get_fnl_substitute_scale(face);
	if (scale >= 0.999f || size <= 0.0f)
		return 0;
	float scaled = roundf(max(1.0f, size * scale));
	int pad = (int)lroundf((size - scaled) * 0.5f);
	return pad > 0 ? pad : 0;
}

// Reads only the metrics it needs, with bounds checks: fnl_open() exits on a
// damaged index, and the .fnl is otherwise unused when TTF stands in for it.
static void init_fnl_substitute_scale(void)
{
	fnl_substitute_count = 0;
	for (unsigned i = 0; i < MAX_FNL_FONTS; i++)
		fnl_substitute_scales[i] = 1.0f;
	// The Rance 03 CN release draws its TTF at the full requested size; its
	// Japanese *Font.fnl ratio (0.70) shrinks the text and offsets its layout.
	if (!fnl_uses_ttf_substitute() || (game_rance03 && sys4_text_is_gbk))
		return;
	if (!config.fnl_path) {
		apply_fallback_fnl_substitute_scale();
		return;
	}
	FILE *f = file_open_utf8(config.fnl_path, "rb");
	if (!f) {
		apply_fallback_fnl_substitute_scale();
		return;
	}
	uint8_t header[16];
	uint8_t *index = NULL;
	if (fread(header, sizeof(header), 1, f) != 1 || memcmp(header, "FNA\0", 4))
		goto out;
	uint32_t index_size = read_le32(header + 12);
	if (index_size < 4 || index_size > (64u << 20))
		goto out;
	index = xmalloc(index_size);
	if (fread(index, index_size, 1, f) != 1)
		goto out;
	// nr_fonts, then per font: nr_faces, then per face: height, uk, nr_glyphs, glyphs[10 bytes]
	uint32_t nr_fonts = read_le32(index);
	size_t pos = 4;
	unsigned g_primary = fnl_char_to_index(0x8a6d); // 確 (full-width)
	unsigned g_fallback = fnl_char_to_index(0x889f); // 亜 (full-width)
	for (uint32_t fi = 0; fi < nr_fonts && fi < MAX_FNL_FONTS; fi++) {
		if (index_size - pos < 4)
			break;
		uint32_t nr_faces = read_le32(index + pos);
		pos += 4;
		uint32_t best_height = 0;
		unsigned best_width = 0;
		bool ok = true;
		for (uint32_t i = 0; i < nr_faces; i++) {
			if (index_size - pos < 12) {
				ok = false;
				break;
			}
			uint32_t height = read_le32(index + pos);
			uint32_t nr_glyphs = read_le32(index + pos + 8);
			size_t glyphs = pos + 12;
			if (nr_glyphs > (index_size - glyphs) / 10) {
				ok = false;
				break;
			}
			pos = glyphs + (size_t)nr_glyphs * 10;
			if (height > best_height) {
				unsigned width = 0;
				if (g_primary < nr_glyphs) {
					size_t off = glyphs + (size_t)g_primary * 10;
					if (read_le32(index + off + 2))
						width = index[off] | ((unsigned)index[off + 1] << 8);
				}
				if (!width && g_fallback < nr_glyphs) {
					size_t off = glyphs + (size_t)g_fallback * 10;
					if (read_le32(index + off + 2))
						width = index[off] | ((unsigned)index[off + 1] << 8);
				}
				if (width) {
					best_height = height;
					best_width = width;
				}
			}
		}
		if (!ok)
			break;
		if (best_height && best_width && best_width < best_height)
			fnl_substitute_scales[fi] = (float)best_width / (float)best_height;
		fnl_substitute_count = fi + 1;
	}
out:
	free(index);
	fclose(f);
	if (!fnl_substitute_count)
		apply_fallback_fnl_substitute_scale();
}

void gfx_font_init(void)
{
	if (__atomic_load_n(&font_initialized, __ATOMIC_ACQUIRE))
		return;
	__atomic_store_n(&user_font_failed, false, __ATOMIC_RELEASE);
	ft_font_init();
	font_ttf[FONT_GOTHIC] = load_font(FONT_GOTHIC);
	font_ttf[FONT_MINCHO] = load_font(FONT_MINCHO);
	init_fnl_substitute_scale();

	if (config.fnl_path && !fnl_uses_ttf_substitute()) {
		struct fnl *fnl = fnl_open(config.fnl_path);
#if defined(ALICEHUB_IOS) || defined(XSYSTEM4_EMBEDDED)
		session_fnl = fnl;
#endif
		if (!fnl)
			ERROR("Failed to load .fnl font library '%s'", config.fnl_path);
		if (!fnl->nr_fonts)
			ERROR("No fonts in .fnl font library '%s'", config.fnl_path);
		for (unsigned i = 0; i < fnl->nr_fonts && i < MAX_FNL_FONTS; i++) {
			font_fnl[i] = fnl_font_load(fnl, i);
		}
	}
	if ((config.fnl_path || fnl_substitute_count || (ain && ain->version >= 12)) && !game_rance7_mg)
		gfx_text_advance_edges = true;
	__atomic_store_n(&font_initialized, true, __ATOMIC_RELEASE);
}

static struct font *get_font(unsigned face)
{
	if (face > 255) {
		if (sys4_text_is_gbk || sys4_has_mai_word_table())
			return font_ttf[FONT_GOTHIC];
		face -= 256;
		if (face >= MAX_FNL_FONTS || !font_fnl[face]) {
			if (!fnl_uses_ttf_substitute())
				WARNING("Invalid fnl face: %u", face);
			return font_ttf[FONT_GOTHIC];
		}
		return font_fnl[face];
	}
	if (face > 1)
		return font_ttf[0];
	return font_ttf[face];
}

struct font_size *gfx_font_get_size(unsigned face, float size)
{
	struct font *font = get_font(face);
	float scale = get_fnl_substitute_scale(face);
	if (scale < 0.999f && size > 0.0f)
		size = max(1.0f, size * scale);
	return font->get_size(font, size);
}

static struct font_size *text_style_font_size(struct text_style *ts)
{
#if defined(__ANDROID__) || defined(_WIN32)
	if (ts->font_size && text_inject_is_enabled() &&
			ts->font_size->font && ts->font_size->font->charmap == CHARMAP_SJIS) {
		if (fnl_substitute_count == 0)
			init_fnl_substitute_scale();
		ts->font_size = NULL;
	}
#endif
	if (ts->font_size)
		return ts->font_size;
	return ts->font_size = gfx_font_get_size(ts->face, ts->size);
}

#ifndef MAX_CACHED_GLYPHS_PER_SIZE
#ifdef __SWITCH__
#define MAX_CACHED_GLYPHS_PER_SIZE 1024
#else
#define MAX_CACHED_GLYPHS_PER_SIZE 4096
#endif
#endif

static uint64_t glyph_lru_clock = 0;

struct glyph_cache_tracker {
	struct font_size *fs;
	unsigned count;
};

static struct glyph_cache_tracker *glyph_cache_trackers = NULL;
static size_t nr_glyph_cache_trackers = 0;
static size_t cap_glyph_cache_trackers = 0;

static unsigned *get_glyph_cache_count(struct font_size *fs)
{
	for (size_t i = 0; i < nr_glyph_cache_trackers; i++) {
		if (glyph_cache_trackers[i].fs == fs)
			return &glyph_cache_trackers[i].count;
	}
	if (nr_glyph_cache_trackers == cap_glyph_cache_trackers) {
		cap_glyph_cache_trackers = cap_glyph_cache_trackers ? cap_glyph_cache_trackers * 2 : 16;
		glyph_cache_trackers = xrealloc(glyph_cache_trackers,
			cap_glyph_cache_trackers * sizeof(*glyph_cache_trackers));
	}
	struct glyph_cache_tracker *t = &glyph_cache_trackers[nr_glyph_cache_trackers++];
	t->fs = fs;
	t->count = 0;
	return &t->count;
}

static void free_cached_glyph(void *val)
{
	struct glyph *g = val;
	if (!g)
		return;
	for (size_t i = 0; i < sizeof(g->t) / sizeof(g->t[0]); i++)
		gfx_delete_texture(&g->t[i]);
	free(g);
}

struct glyph_evict_entry {
	int key;
	struct glyph *g;
	uint64_t last_used;
};

struct glyph_evict_list {
	struct glyph_evict_entry *items;
	size_t count;
	size_t cap;
};

static void collect_glyph_slot(struct ht_slot *slot, void *data)
{
	if (!slot || !slot->value)
		return;
	struct glyph_evict_list *list = data;
	if (list->count == list->cap) {
		size_t ncap = list->cap ? list->cap * 2 : 256;
		list->items = xrealloc(list->items, ncap * sizeof(*list->items));
		list->cap = ncap;
	}
	struct glyph *g = slot->value;
	list->items[list->count++] = (struct glyph_evict_entry){
		.key = slot->ikey,
		.g = g,
		.last_used = g->last_used,
	};
}

static int compare_glyph_evict_entry(const void *a, const void *b)
{
	const struct glyph_evict_entry *ga = a;
	const struct glyph_evict_entry *gb = b;
	if (ga->last_used < gb->last_used)
		return -1;
	if (ga->last_used > gb->last_used)
		return 1;
	if (ga->key < gb->key)
		return -1;
	if (ga->key > gb->key)
		return 1;
	return 0;
}

static void evict_oldest_glyphs(struct font_size *size, unsigned *cached_count)
{
	struct glyph_evict_list list = {0};
	ht_foreach(size->glyph_table, collect_glyph_slot, &list);
	if (list.count == 0) {
		*cached_count = 0;
		free(list.items);
		return;
	}
	qsort(list.items, list.count, sizeof(*list.items), compare_glyph_evict_entry);
	size_t nr_evict = list.count / 4;
	if (nr_evict == 0)
		nr_evict = 1;
	for (size_t i = 0; i < nr_evict; i++)
		free_cached_glyph(list.items[i].g);

	struct hash_table *new_table = ht_create(MAX_CACHED_GLYPHS_PER_SIZE);
	for (size_t i = nr_evict; i < list.count; i++) {
		struct ht_slot *s = ht_put_int(new_table, list.items[i].key, NULL);
		s->value = list.items[i].g;
	}
	ht_free_int(size->glyph_table);
	size->glyph_table = new_table;
	*cached_count = (unsigned)(list.count - nr_evict);
	free(list.items);
}

static struct glyph *font_get_glyph(struct font_size *size, uint32_t code, enum font_weight weight)
{
	if (!size)
		return NULL;
	if (!size->glyph_table)
		size->glyph_table = ht_create(MAX_CACHED_GLYPHS_PER_SIZE);
	unsigned *cached_count = get_glyph_cache_count(size);
	// return cached glyph if available
	struct ht_slot *slot = ht_put_int(size->glyph_table, code, NULL);
	if (slot->value)
		gfx_remap_texture(&((struct glyph*)slot->value)->t[weight]);
	if (slot->value && ((struct glyph*)slot->value)->t[weight].handle) {
		((struct glyph*)slot->value)->last_used = ++glyph_lru_clock;
		return slot->value;
	}
	if (!slot->value && *cached_count >= MAX_CACHED_GLYPHS_PER_SIZE) {
		evict_oldest_glyphs(size, cached_count);
		slot = ht_put_int(size->glyph_table, code, NULL);
	}
	// alloc if necessary
	if (!slot->value) {
		slot->value = xcalloc(1, sizeof(struct glyph));
		(*cached_count)++;
	}
	// render glyph
	if (!size->font->get_glyph(size, slot->value, code, weight))
		return NULL;
	((struct glyph*)slot->value)->last_used = ++glyph_lru_clock;
	return slot->value;
}

static float font_size_char(struct font_size *size, uint32_t code)
{
	return size ? size->font->size_char(size, code) : 0.0f;
}

static uint32_t char_to_code(const char *ch, enum charmap charmap)
{
	if (SJIS_2BYTE(*ch) && ch[1] == '\0')
		return (uint8_t)*ch;
	if (charmap == CHARMAP_SJIS)
		return sjis_code(ch);
	int c;
	mai_sjis_char2unicode(ch, &c);
	if (c == '^' && game_rance02_mg)
		return 0xE9; // é
	// half-width katakana 'no' (ﾉ)
	if (c == 0xFF89 && game_rance6_mg)
		return 0xE9; // é
	return c;
}

float gfx_size_char_unstyled(struct text_style *ts, const char *ch)
{
	struct font_size *size = text_style_font_size(ts);
	if (!size)
		return 0.0f;
	return font_size_char(size, char_to_code(ch, size->font->charmap));
}

float gfx_size_char(struct text_style *ts, const char *ch)
{
	float w = gfx_size_char_unstyled(ts, ch);
	if (gfx_text_advance_edges)
		w += text_style_side_pad(ts->edge_left, ts->bold_width)
			+ text_style_side_pad(ts->edge_right, ts->bold_width);
	return w * ts->scale_x;
}

float gfx_size_char_extent(struct text_style *ts, const char *ch)
{
	float w = gfx_size_char(ts, ch);
	struct font_size *size = text_style_font_size(ts);
	uint32_t code = char_to_code(ch, size->font->charmap);
	struct glyph *glyph = font_get_glyph(size, code, gfx_int_to_font_weight(ts->weight));
	if (!glyph)
		return w;
	float glyph_w = glyph->rect.w * config.text_x_scale;
	if (gfx_text_advance_edges)
		glyph_w += ts->edge_left + ts->edge_right + ceilf(ts->bold_width)*2;
	return max(w, glyph_w * ts->scale_x);
}

float gfx_size_text(struct text_style *ts, const char *text)
{
	struct font_size *size = text_style_font_size(ts);
	if (!size)
		return 0.0f;
	float edge_advance = gfx_text_advance_edges
		? text_style_side_pad(ts->edge_left, ts->bold_width)
			+ text_style_side_pad(ts->edge_right, ts->bold_width)
		: 0.0f;
	float x = 0.0f;
	while (*text) {
		x += font_size_char(size, char_to_code(text, size->font->charmap));
		x += edge_advance;
		text += (SJIS_2BYTE(*text) && text[1] != '\0') ? 2 : 1;
	}
	return x * ts->scale_x;
}

float gfx_get_actual_font_size(unsigned face, float size)
{
	struct font *font = get_font(face);
	float scale = get_fnl_substitute_scale(face);
	if (scale < 0.999f && size > 0.0f)
		size = max(1.0f, size * scale);
	return font->get_actual_size(font, size);
}

float gfx_get_actual_font_size_round_down(unsigned face, float size)
{
	struct font *font = get_font(face);
	float scale = get_fnl_substitute_scale(face);
	if (scale < 0.999f && size > 0.0f)
		size = max(1.0f, size * scale);
	return font->get_actual_size_round_down(font, size);
}

float _gfx_render_text(Texture *dst, char *msg, struct text_render_metrics *tm)
{
	if (!tm || !tm->font_size || !msg)
		return 0.0f;
	float pos_x = tm->x;
	int pos_y = tm->y + tm->font_size->y_offset;
	bool pin = dst && dst->handle && dst != gfx_main_surface();
	if (pin)
		gfx_begin_draw_target(dst);

	while (*msg) {
		// get glyph for character
		float scale_x = *msg == ' ' ? tm->space_scale_x : tm->scale_x;
		float draw_scale_x = scale_x * config.text_x_scale;
		float edge_spacing = tm->edge_spacing * draw_scale_x;
		pos_x += edge_spacing;
		uint32_t code = char_to_code(msg, tm->font_size->font->charmap);
		msg += (SJIS_2BYTE(*msg) && msg[1] != '\0') ? 2 : 1;
		struct glyph *glyph = font_get_glyph(tm->font_size, code, tm->weight);
		if (!glyph)
			continue;

		// render glyph
		Texture *t = &glyph->t[tm->weight];
		if (tm->mode == RENDER_COPY) {
			float x = pos_x - glyph->rect.x * draw_scale_x;
			int y = pos_y - glyph->rect.y;
			gfx_draw_glyph(dst, x, y, t, tm->color, draw_scale_x, tm->edge_width, false);
		} else if (tm->mode == RENDER_BLENDED) {
			float x = pos_x - glyph->rect.x * draw_scale_x;
			int y = pos_y - glyph->rect.y;
			gfx_draw_glyph(dst, x, y, t, tm->color, draw_scale_x, tm->edge_width, true);
		} else if (tm->mode == RENDER_PMAP) {
			gfx_draw_glyph_to_pmap(dst, pos_x, pos_y, t, glyph->rect, tm->color, draw_scale_x);
		} else if (tm->mode == RENDER_AMAP) {
			gfx_draw_glyph_to_amap(dst, pos_x, pos_y, t, glyph->rect, draw_scale_x);
		} else if (tm->mode == RENDER_BLEND_ALPHA || tm->mode == RENDER_ALPHA_ONLY) {
			gfx_draw_glyph_mode(dst, pos_x - glyph->rect.x * draw_scale_x, pos_y - glyph->rect.y,
					t, tm->color, draw_scale_x, tm->edge_width,
					tm->mode == RENDER_BLEND_ALPHA ? GLYPH_BLEND_ALPHA : GLYPH_ALPHA_ONLY);
		}

		// advance
		pos_x += glyph->advance * draw_scale_x + tm->font_spacing;
		pos_x += edge_spacing;
	}
	if (pin)
		gfx_end_draw_target();
	return pos_x - tm->x;
}

enum font_weight gfx_int_to_font_weight(int weight)
{
	// 0 -> 550 = LIGHT
	if (weight <= 550)
		return FONT_WEIGHT_NORMAL;
	// 551 -> 999 = BOLD
	if (weight <= 999)
		return FONT_WEIGHT_BOLD;
	// 1000 = LIGHT
	if (weight == 1000)
		return FONT_WEIGHT_NORMAL;
	// x001 -> x550 = MEDIUM
	// x551 -> x999 = HEAVY-BOLD
	// NOTE: we don't distinguish between MEDIUM and BOLD (they are nearly identical)
	return (weight % 1000) < 551 ? FONT_WEIGHT_BOLD : FONT_WEIGHT_HEAVY;
}

float gfx_render_text_mode(Texture *dst, float x, int y, char *msg, struct text_style *ts, enum text_render_mode mode)
{
	enum font_weight weight = gfx_int_to_font_weight(ts->weight);
	struct font_size *font_size = text_style_font_size(ts);
	float edge_width = text_style_edge_width(ts);
	int fnl_y_pad = gfx_get_fnl_substitute_y_pad(ts->face, ts->size);

	float edge_advance = gfx_text_advance_edges
		? text_style_edge_pad(ts)
		: 0.f;
	int edge_y = (gfx_text_advance_edges
		? lroundf(text_style_side_pad(ts->edge_up, ts->bold_width))
		: 0) + fnl_y_pad;

	bool pin = dst && dst->handle && dst != gfx_main_surface();
	if (pin)
		gfx_begin_draw_target(dst);
	if (edge_width > 0.01f) {
		struct text_render_metrics metrics = {
			.x = x,
			.y = y + edge_y,
			.color = ts->edge_color,
			.weight = weight,
			.edge_width = edge_width,
			.scale_x = ts->scale_x,
			.space_scale_x = ts->space_scale_x,
			.font_spacing = ts->font_spacing,
			.edge_spacing = edge_advance,
			.mode = mode,
			.font_size = font_size,
		};
		_gfx_render_text(dst, msg, &metrics);
		if (mode == RENDER_COPY)
			mode = RENDER_BLENDED;  // core text is blended on top of the edge
	}
	struct text_render_metrics metrics = {
		.x = x,
		.y = y + edge_y,
		.color = ts->color,
		.weight = weight,
		.edge_width = ts->bold_width,
		.scale_x = ts->scale_x,
		.space_scale_x = ts->space_scale_x,
		.font_spacing = ts->font_spacing,
		.edge_spacing = edge_advance,
		.mode = mode,
		.font_size = font_size,
	};
	float adv = _gfx_render_text(dst, msg, &metrics);
	if (pin)
		gfx_end_draw_target();
	return adv;
}

float gfx_render_text_edge_only(Texture *dst, float x, int y, char *msg, struct text_style *ts)
{
	float edge_width = text_style_edge_width(ts);
	if (edge_width <= 0.01f)
		return 0.0f;
	enum font_weight weight = gfx_int_to_font_weight(ts->weight);
	struct font_size *font_size = text_style_font_size(ts);
	int fnl_y_pad = gfx_get_fnl_substitute_y_pad(ts->face, ts->size);
	float edge_advance = gfx_text_advance_edges
		? text_style_edge_pad(ts)
		: 0.f;
	int edge_y = (gfx_text_advance_edges
		? lroundf(text_style_side_pad(ts->edge_up, ts->bold_width))
		: 0) + fnl_y_pad;
	struct text_render_metrics metrics = {
		.x = x,
		.y = y + edge_y,
		.color = ts->edge_color,
		.weight = weight,
		.edge_width = edge_width,
		.scale_x = ts->scale_x,
		.space_scale_x = ts->space_scale_x,
		.font_spacing = ts->font_spacing,
		.edge_spacing = edge_advance,
		.mode = RENDER_COPY,
		.font_size = font_size,
	};
	return _gfx_render_text(dst, msg, &metrics);
}

float gfx_render_text_core_only(Texture *dst, float x, int y, char *msg, struct text_style *ts)
{
	enum font_weight weight = gfx_int_to_font_weight(ts->weight);
	struct font_size *font_size = text_style_font_size(ts);
	int fnl_y_pad = gfx_get_fnl_substitute_y_pad(ts->face, ts->size);
	float edge_advance = gfx_text_advance_edges
		? text_style_edge_pad(ts)
		: 0.f;
	int edge_y = (gfx_text_advance_edges
		? lroundf(text_style_side_pad(ts->edge_up, ts->bold_width))
		: 0) + fnl_y_pad;
	struct text_render_metrics metrics = {
		.x = x,
		.y = y + edge_y,
		.color = ts->color,
		.weight = weight,
		.edge_width = ts->bold_width,
		.scale_x = ts->scale_x,
		.space_scale_x = ts->space_scale_x,
		.font_spacing = ts->font_spacing,
		.edge_spacing = edge_advance,
		.mode = RENDER_COPY,
		.font_size = font_size,
	};
	return _gfx_render_text(dst, msg, &metrics);
}

float gfx_render_textf(Texture *dst, float x, int y, char *msg, struct text_style *ts, bool blend)
{
	return gfx_render_text_mode(dst, x, y, msg, ts, blend ? RENDER_BLENDED : RENDER_COPY);
}

int gfx_render_text(Texture *dst, float x, int y, char *msg, struct text_style *ts, bool blend)
{
	return lroundf(gfx_render_textf(dst, x, y, msg, ts, blend));
}

void gfx_render_dash_text(Texture *dst, struct text_style *ts)
{
	Texture glyph;
	gfx_init_texture_rgba(&glyph, dst->w, dst->h, COLOR(0, 0, 0, 0));

	// draw a horizontal line
	int x = lroundf(ts->size * 0.12f);
	int w = dst->w - x * 2;
	int h = max(1, lroundf(ts->size * 0.06f));
	int y = (ts->size - h) / 2;
	gfx_fill(&glyph, x, y, w, h, 255, 255, 255);

	float edge_width = text_style_edge_width(ts);
	if (edge_width > 0.01f) {
		gfx_draw_glyph(dst, 0, 0, &glyph, ts->edge_color, 1.f, edge_width, false);
	}
	gfx_draw_glyph(dst, 0, 0, &glyph, ts->color, 1.f, ts->bold_width, false);

	gfx_delete_texture(&glyph);
}

struct font_metrics {
	int size;
	enum font_face face;
	int weight;
	bool underline;
	bool strikeout;
	int space;
	SDL_Color color;
	char name[128];
};

// current font state
static struct font_metrics font_metrics = {
	.size = 16,
	.face = FONT_GOTHIC,
	.weight = FW_BOLD,
	.underline = false,
	.strikeout = false,
	.space = 0,
	.color = {
		.r = 255,
		.g = 255,
		.b = 255,
		.a = 255
	}
};

#if defined(ALICEHUB_IOS) || defined(XSYSTEM4_EMBEDDED)
void gfx_font_size_fini(struct font_size *size)
{
	if (!size->glyph_table)
		return;
	ht_foreach_value(size->glyph_table, free_cached_glyph);
	ht_free_int(size->glyph_table);
	size->glyph_table = NULL;
}

void gfx_font_fini(void)
{
	text_sprite_ts.font_size = NULL;
	for (unsigned i = 0; i < MAX_FNL_FONTS; i++) {
		fnl_font_free(font_fnl[i]);
		font_fnl[i] = NULL;
	}
	if (session_fnl)
		fnl_free(session_fnl);
	session_fnl = NULL;
	for (unsigned i = 0; i < sizeof(font_ttf) / sizeof(*font_ttf); i++) {
		ft_font_free(font_ttf[i]);
		font_ttf[i] = NULL;
	}
	ft_font_fini();
	free(glyph_cache_trackers);
	glyph_cache_trackers = NULL;
	nr_glyph_cache_trackers = cap_glyph_cache_trackers = 0;
	glyph_lru_clock = 0;
	memset(fnl_substitute_scales, 0, sizeof(fnl_substitute_scales));
	fnl_substitute_count = 0;
	gfx_text_advance_edges = false;
	font_metrics = (struct font_metrics){ .size = 16, .face = FONT_GOTHIC, .weight = FW_BOLD,
		.color = { 255, 255, 255, 255 } };
	user_font_loaded[FONT_GOTHIC] = false;
	user_font_loaded[FONT_MINCHO] = false;
	__atomic_store_n(&user_font_failed, false, __ATOMIC_RELEASE);
	__atomic_store_n(&font_initialized, false, __ATOMIC_RELEASE);
}
#endif

static void gfx_draw_text(Texture *dst, int x, int y, char *text, enum text_render_mode mode)
{
	struct font_size *font_size = gfx_font_get_size(font_metrics.face, font_metrics.size);
	struct text_render_metrics metrics = {
		.x = x,
		.y = y + gfx_get_fnl_substitute_y_pad(font_metrics.face, font_metrics.size),
		.color = font_metrics.color,
		.weight = gfx_int_to_font_weight(font_metrics.weight),
		.edge_width = 0.0f,
		.scale_x = 1.0f,
		.space_scale_x = 1.0f,
		.font_spacing = font_metrics.space,
		.mode = mode,
		.font_size = font_size,
	};
	// TODO: underline and strikethrough
	_gfx_render_text(dst, text, &metrics);
}

void gfx_draw_text_to_amap(Texture *dst, int x, int y, char *text)
{
	gfx_draw_text(dst, x, y, text, RENDER_AMAP);
}

void gfx_draw_text_to_pmap(Texture *dst, int x, int y, char *text)
{
	gfx_draw_text(dst, x, y, text, RENDER_PMAP);
}

bool gfx_set_font_size(unsigned int size)
{
	font_metrics.size = size;
	return true;
}

int gfx_get_font_size(void)
{
	return font_metrics.size;
}

bool gfx_set_font_face(enum font_face face)
{
	font_metrics.face = face;
	font_metrics.name[0] = '\0';
	return true;
}

enum font_face gfx_get_font_face(void)
{
	return font_metrics.face;
}

bool gfx_set_font_weight(int weight)
{
	font_metrics.weight = weight;
	return true;
}

int gfx_get_font_weight(void)
{
	return font_metrics.weight;
}

bool gfx_set_font_underline(bool on)
{
	font_metrics.underline = on;
	return true;
}

bool gfx_get_font_underline(void)
{
	return font_metrics.underline;
}

bool gfx_set_font_strikeout(bool on)
{
	font_metrics.strikeout = on;
	return true;
}

bool gfx_get_font_strikeout(void)
{
	return font_metrics.strikeout;
}

bool gfx_set_font_space(int space)
{
	font_metrics.space = space;
	return true;
}

int gfx_get_font_space(void)
{
	return font_metrics.space;
}

bool gfx_set_font_color(SDL_Color color)
{
	font_metrics.color = color;
	return true;
}

SDL_Color gfx_get_font_color(void)
{
	return font_metrics.color;
}

void gfx_set_font_name(const char *name)
{
	static const char mincho_name[] = { 0x82, 0x6c, 0x82, 0x72, 0x20, 0x96, 0xbe, 0x92, 0xa9, 0 };
	static const char gothic_name[] = { 0x82, 0x6c, 0x82, 0x72, 0x20, 0x83, 0x53, 0x83, 0x56, 0x83, 0x62, 0x83, 0x4e, 0 };
	static const char gbk_mincho_name[] = { 0xcb, 0xce, 0xcc, 0xe5, 0 };
	static const char gbk_gothic_name[] = { 0xba, 0xda, 0xcc, 0xe5, 0 };
	static const char gbk_ms_mincho_name[] = { 0xa3, 0xcd, 0xa3, 0xd3, 0x20, 0xc3, 0xf7, 0xb3, 0xaf, 0 };
	static const char gbk_ms_gothic_name[] = { 0xa3, 0xcd, 0xa3, 0xd3, 0x20, 0xa5, 0xb4, 0xa5, 0xb7, 0xa5, 0xc3, 0xa5, 0xaf, 0 };
	if (!name)
		return;
	if (!strcmp(name, mincho_name)
			|| !strcasecmp(name, "MS Mincho")
			|| !strcasecmp(name, "MS PMincho")
			|| (sys4_text_is_gbk && (!strcmp(name, gbk_mincho_name) || !strcmp(name, gbk_ms_mincho_name)))) {
		font_metrics.face = FONT_MINCHO;
		snprintf(font_metrics.name, sizeof(font_metrics.name), "%s", name);
	} else if (!strcmp(name, gothic_name)
			|| !strcasecmp(name, "MS Gothic")
			|| !strcasecmp(name, "MS PGothic")
			|| !strcasecmp(name, "MS UI Gothic")
			|| !strcasecmp(name, "Arial")
			|| !strcasecmp(name, "Meiryo")
			|| (sys4_text_is_gbk && (!strcmp(name, gbk_gothic_name) || !strcmp(name, gbk_ms_gothic_name)))) {
		font_metrics.face = FONT_GOTHIC;
		snprintf(font_metrics.name, sizeof(font_metrics.name), "%s", name);
	} else {
		WARNING("Unhandled font name: \"%s\"", display_sjis0(name));
	}
}

const char *gfx_get_font_name(void)
{
	static const char mincho_name[] = { 0x82, 0x6c, 0x82, 0x72, 0x20, 0x96, 0xbe, 0x92, 0xa9, 0 };
	static const char gothic_name[] = { 0x82, 0x6c, 0x82, 0x72, 0x20, 0x83, 0x53, 0x83, 0x56, 0x83, 0x62, 0x83, 0x4e, 0 };
	static const char gbk_ms_mincho_name[] = { 0xa3, 0xcd, 0xa3, 0xd3, 0x20, 0xc3, 0xf7, 0xb3, 0xaf, 0 };
	static const char gbk_ms_gothic_name[] = { 0xa3, 0xcd, 0xa3, 0xd3, 0x20, 0xa5, 0xb4, 0xa5, 0xb7, 0xa5, 0xc3, 0xa5, 0xaf, 0 };
	if (font_metrics.name[0])
		return font_metrics.name;
	if (font_metrics.face == FONT_MINCHO)
		return sys4_text_is_gbk ? gbk_ms_mincho_name : mincho_name;
	return sys4_text_is_gbk ? gbk_ms_gothic_name : gothic_name;
}

/*
 * Status of the font picked in the Android font settings. The UI polls this after the
 * game starts to tell the player whether their font is really in use.
 * 0 = no custom font requested, 1 = loading, 2 = custom font loaded,
 * 3 = custom font could not be loaded, built-in font is used instead.
 */
int gfx_user_font_status(void)
{
	if (!config.font_paths[FONT_GOTHIC] && !config.font_paths[FONT_MINCHO])
		return 0;
	if (!__atomic_load_n(&font_initialized, __ATOMIC_ACQUIRE))
		return 1;
	return __atomic_load_n(&user_font_failed, __ATOMIC_ACQUIRE) ? 3 : 2;
}

#ifdef _WIN32
bool text_capture_is_enabled(void)
{
	return alicehub_translation_mode() == 'S';
}

void text_capture_push_vm_string(const char *raw, size_t len)
{
	char *utf8 = mai_sjis2utf(raw, len);
	alicehub_translation_request('S', utf8, NULL);
	free(utf8);
}

bool text_inject_is_enabled(void)
{
	return alicehub_translation_mode() == 'I';
}

static bool pump_translation_events(void)
{
	SDL_PumpEvents();
	return !SDL_HasEvent(SDL_QUIT);
}

struct string *text_inject_translate_vm_string(const char *raw, size_t len)
{
	char *utf8 = mai_sjis2utf(raw, len);
	char *translated = alicehub_translation_request(
		key_is_down(VK_CONTROL) || msgskip_is_active() ? 'C' : 'I', utf8, pump_translation_events);
	free(utf8);
	if (!translated)
		return NULL;
	char *encoded = sys4_utf8_to_vm_inject(translated, strlen(translated));
	free(translated);
	struct string *result = encoded && *encoded ? make_string(encoded, strlen(encoded)) : NULL;
	free(encoded);
	return result;
}
#endif

#ifdef __ANDROID__
#define TEXT_CAPTURE_RING_CAP 64
#define TEXT_CAPTURE_ENTRY_MAX 4096

struct text_capture_entry {
	int64_t seq;
	char kind;
	char *text;
	size_t len;
};

static int text_capture_enabled = 0;
static int text_inject_enabled = 0;
static int text_prefetch_enabled = 0;
static JavaVM *text_inject_jvm = NULL;
static jclass text_inject_bridge_cls = NULL;
static jmethodID text_inject_mid = NULL;
static jmethodID text_inject_begin_mid = NULL;
static jmethodID text_inject_poll_mid = NULL;
static jmethodID text_inject_prefetch_mid = NULL;
static pthread_mutex_t text_inject_jni_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t text_capture_lock = PTHREAD_MUTEX_INITIALIZER;
static struct text_capture_entry text_capture_ring[TEXT_CAPTURE_RING_CAP];
static int text_capture_head = 0;
static int text_capture_count = 0;
static int64_t text_capture_seq = 0;

bool text_capture_is_enabled(void)
{
	return __atomic_load_n(&text_capture_enabled, __ATOMIC_RELAXED) != 0;
}

bool text_inject_is_enabled(void)
{
	return __atomic_load_n(&text_inject_enabled, __ATOMIC_RELAXED) != 0;
}

static struct string *text_inject_decode_jbytearray(JNIEnv *env, jbyteArray out_arr)
{
	if (!out_arr)
		return NULL;
	jsize out_len = (*env)->GetArrayLength(env, out_arr);
	if (out_len <= 0)
		return NULL;
	char *out_utf = (char *)malloc((size_t)out_len + 1);
	if (!out_utf)
		return NULL;
	(*env)->GetByteArrayRegion(env, out_arr, 0, out_len, (jbyte *)out_utf);
	out_utf[out_len] = '\0';
	struct string *result = NULL;
	char *encoded = sys4_utf8_to_vm_inject(out_utf, (size_t)out_len);
	if (encoded && encoded[0] != '\0') {
		result = make_string(encoded, strlen(encoded));
	}
	free(encoded);
	free(out_utf);
	return result;
}

struct string *text_inject_translate_vm_string(const char *raw, size_t len)
{
	if (!raw || len == 0 || !text_inject_is_enabled())
		return NULL;

	JavaVM *jvm = NULL;
	jclass cls = NULL;
	jmethodID begin_mid = NULL;
	jmethodID poll_mid = NULL;
	jmethodID sync_mid = NULL;
	pthread_mutex_lock(&text_inject_jni_lock);
	jvm = text_inject_jvm;
	cls = text_inject_bridge_cls;
	begin_mid = text_inject_begin_mid;
	poll_mid = text_inject_poll_mid;
	sync_mid = text_inject_mid;
	pthread_mutex_unlock(&text_inject_jni_lock);
	if (!jvm || !cls || (!begin_mid && !sync_mid))
		return NULL;

	char *utf = mai_sjis2utf(raw, len);
	if (!utf)
		return NULL;
	size_t utf_len = strlen(utf);
	if (utf_len == 0) {
		free(utf);
		return NULL;
	}

	JNIEnv *env = NULL;
	bool attached = false;
	jint env_rc = (*jvm)->GetEnv(jvm, (void **)&env, JNI_VERSION_1_6);
	if (env_rc == JNI_EDETACHED) {
		if ((*jvm)->AttachCurrentThread(jvm, &env, NULL) != JNI_OK || !env) {
			free(utf);
			return NULL;
		}
		attached = true;
	} else if (env_rc != JNI_OK || !env) {
		free(utf);
		return NULL;
	}

	struct string *result = NULL;
	jbyteArray in_arr = (*env)->NewByteArray(env, (jsize)utf_len);
	if (in_arr) {
		(*env)->SetByteArrayRegion(env, in_arr, 0, (jsize)utf_len, (const jbyte *)utf);
		jboolean cache_only = (input_get_touch_ctrl_skip() || key_is_down(VK_CONTROL) || msgskip_is_active()) ? JNI_TRUE : JNI_FALSE;
		if (begin_mid && poll_mid) {
			jbyteArray out_arr = (jbyteArray)(*env)->CallStaticObjectMethod(env, cls, begin_mid, in_arr, cache_only);
			bool pending = false;
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionClear(env);
			} else if (out_arr) {
				if ((*env)->GetArrayLength(env, out_arr) > 0) {
					result = text_inject_decode_jbytearray(env, out_arr);
				} else {
					pending = true;
				}
			}
			if (out_arr)
				(*env)->DeleteLocalRef(env, out_arr);

			if (pending && !cache_only) {
				Uint32 start_ticks = SDL_GetTicks();
				bool waited_significantly = false;
				while (text_inject_is_enabled() &&
				       !input_get_touch_ctrl_skip() &&
				       !key_is_down(VK_CONTROL) &&
				       !msgskip_is_active() &&
				       (Uint32)(SDL_GetTicks() - start_ticks) < 65000U) {
					SDL_PumpEvents();
					SDL_Delay(6);
					if ((Uint32)(SDL_GetTicks() - start_ticks) >= 20U)
						waited_significantly = true;
					jbyteArray poll_arr = (jbyteArray)(*env)->CallStaticObjectMethod(env, cls, poll_mid, in_arr);
					bool still_running = false;
					if ((*env)->ExceptionCheck(env)) {
						(*env)->ExceptionClear(env);
					} else if (poll_arr) {
						if ((*env)->GetArrayLength(env, poll_arr) > 0) {
							result = text_inject_decode_jbytearray(env, poll_arr);
						} else {
							still_running = true;
						}
					}
					if (poll_arr)
						(*env)->DeleteLocalRef(env, poll_arr);
					if (result || !still_running)
						break;
				}
				if (waited_significantly) {
					input_drain_stale_taps_after_wait();
				}
			}
		} else if (sync_mid) {
			jbyteArray out_arr = (jbyteArray)(*env)->CallStaticObjectMethod(env, cls, sync_mid, in_arr, cache_only);
			if ((*env)->ExceptionCheck(env)) {
				(*env)->ExceptionClear(env);
			} else if (out_arr) {
				result = text_inject_decode_jbytearray(env, out_arr);
			}
			if (out_arr)
				(*env)->DeleteLocalRef(env, out_arr);
		}
		(*env)->DeleteLocalRef(env, in_arr);
	}

	if (attached)
		(*jvm)->DetachCurrentThread(jvm);
	free(utf);
	return result;
}

static struct string **text_inject_last_prefetch_msgs = NULL;
static int text_inject_last_prefetch_start = -1;
static Uint32 text_inject_last_prefetch_ticks = 0;

void text_inject_prefetch_vm_strings(struct string **msgs, int start_idx, int nr_messages)
{
	if (!msgs || start_idx < 0 || start_idx >= nr_messages ||
	    !__atomic_load_n(&text_prefetch_enabled, __ATOMIC_RELAXED))
		return;
	if (input_get_touch_ctrl_skip() || key_is_down(VK_CONTROL) || msgskip_is_active())
		return;

	// Deduplicate only exact same start_idx within 3s; Kotlin manages sliding-window
	// watermarks and coalescing so no lookahead window is ever silently dropped.
	Uint32 now_ticks = SDL_GetTicks();
	if (msgs == text_inject_last_prefetch_msgs &&
	    start_idx == text_inject_last_prefetch_start &&
	    (Uint32)(now_ticks - text_inject_last_prefetch_ticks) < 3000U) {
		return;
	}

	JavaVM *jvm = NULL;
	jclass cls = NULL;
	jmethodID mid = NULL;
	pthread_mutex_lock(&text_inject_jni_lock);
	jvm = text_inject_jvm;
	cls = text_inject_bridge_cls;
	mid = text_inject_prefetch_mid;
	pthread_mutex_unlock(&text_inject_jni_lock);
	if (!jvm || !cls || !mid)
		return;

	enum { MAX_PREFETCH = 32 };
	char *utfs[MAX_PREFETCH];
	size_t lens[MAX_PREFETCH];
	int count = 0;
	size_t total = 0;
	for (int i = start_idx; i < nr_messages && i < start_idx + 64 && count < MAX_PREFETCH; i++) {
		struct string *s = msgs[i];
		if (!s || s->size <= 0)
			continue;
		char *u = mai_sjis2utf(s->text, (size_t)s->size);
		if (!u)
			continue;
		size_t ulen = strlen(u);
		if (ulen == 0 || ulen > 1500) {
			free(u);
			continue;
		}
		utfs[count] = u;
		lens[count] = ulen;
		total += ulen + (count > 0 ? 1 : 0);
		count++;
	}
	if (count == 0 || total == 0) {
		for (int i = 0; i < count; i++)
			free(utfs[i]);
		return;
	}

	text_inject_last_prefetch_msgs = msgs;
	text_inject_last_prefetch_start = start_idx;
	text_inject_last_prefetch_ticks = now_ticks;

	char *payload = (char *)malloc(total);
	if (!payload) {
		for (int i = 0; i < count; i++)
			free(utfs[i]);
		return;
	}
	size_t off = 0;
	for (int i = 0; i < count; i++) {
		if (i > 0)
			payload[off++] = (char)0x1e;
		memcpy(payload + off, utfs[i], lens[i]);
		off += lens[i];
		free(utfs[i]);
	}

	JNIEnv *env = NULL;
	bool attached = false;
	jint env_rc = (*jvm)->GetEnv(jvm, (void **)&env, JNI_VERSION_1_6);
	if (env_rc == JNI_EDETACHED) {
		if ((*jvm)->AttachCurrentThread(jvm, &env, NULL) != JNI_OK || !env) {
			free(payload);
			return;
		}
		attached = true;
	} else if (env_rc != JNI_OK || !env) {
		free(payload);
		return;
	}

	jbyteArray in_arr = (*env)->NewByteArray(env, (jsize)off);
	if (in_arr) {
		(*env)->SetByteArrayRegion(env, in_arr, 0, (jsize)off, (const jbyte *)payload);
		(*env)->CallStaticVoidMethod(env, cls, mid, in_arr, JNI_FALSE);
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionClear(env);
		}
		(*env)->DeleteLocalRef(env, in_arr);
	}

	if (attached)
		(*jvm)->DetachCurrentThread(jvm);
	free(payload);
}

static void text_capture_store_utf8(char kind, const char *utf, size_t utf_len)
{
	if (!utf || utf_len == 0)
		return;
	while (utf_len > 0 && ((unsigned char)utf[0] <= 0x20)) {
		utf++;
		utf_len--;
	}
	while (utf_len > 0 && ((unsigned char)utf[utf_len - 1] <= 0x20)) {
		utf_len--;
	}
	if (utf_len == 0)
		return;
	if (utf_len > TEXT_CAPTURE_ENTRY_MAX) {
		utf_len = TEXT_CAPTURE_ENTRY_MAX;
		while (utf_len > 0 && (((unsigned char)utf[utf_len] & 0xC0) == 0x80))
			utf_len--;
	}
	if (utf_len == 0)
		return;

	char *copy = (char *)malloc(utf_len + 1);
	if (!copy)
		return;
	for (size_t i = 0; i < utf_len; i++) {
		unsigned char ch = (unsigned char)utf[i];
		copy[i] = (ch == 0x1e || ch == 0x00) ? ' ' : (char)ch;
	}
	copy[utf_len] = '\0';

	pthread_mutex_lock(&text_capture_lock);
	int slot = (text_capture_head + text_capture_count) % TEXT_CAPTURE_RING_CAP;
	if (text_capture_count == TEXT_CAPTURE_RING_CAP) {
		free(text_capture_ring[text_capture_head].text);
		text_capture_ring[text_capture_head].text = NULL;
		text_capture_head = (text_capture_head + 1) % TEXT_CAPTURE_RING_CAP;
	} else {
		text_capture_count++;
	}
	text_capture_seq++;
	text_capture_ring[slot].seq = text_capture_seq;
	text_capture_ring[slot].kind = kind;
	text_capture_ring[slot].text = copy;
	text_capture_ring[slot].len = utf_len;
	pthread_mutex_unlock(&text_capture_lock);
}

void text_capture_push_vm_string(const char *raw, size_t len)
{
	if (!raw || len == 0 || !text_capture_is_enabled())
		return;
	char *utf = mai_sjis2utf(raw, len);
	if (!utf)
		return;
	text_capture_store_utf8('L', utf, strlen(utf));
	free(utf);
}

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_AiTranslateBridge_nativeSetTextCaptureEnabled(
		JNIEnv *env, jclass clazz, jboolean enabled)
{
	(void)env;
	(void)clazz;
	__atomic_store_n(&text_capture_enabled, enabled ? 1 : 0, __ATOMIC_RELEASE);
}

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_AiTranslateBridge_nativeSetInjectEnabled(
		JNIEnv *env, jclass clazz, jboolean enabled, jboolean prefetch_enabled)
{
	pthread_mutex_lock(&text_inject_jni_lock);
	if (!text_inject_jvm) {
		(*env)->GetJavaVM(env, &text_inject_jvm);
	}
	if (!text_inject_bridge_cls && clazz) {
		text_inject_bridge_cls = (jclass)(*env)->NewGlobalRef(env, clazz);
	}
	if (!text_inject_mid && text_inject_bridge_cls) {
		text_inject_mid = (*env)->GetStaticMethodID(env, text_inject_bridge_cls, "translateForInject", "([BZ)[B");
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionClear(env);
			text_inject_mid = NULL;
		}
	}
	if (!text_inject_begin_mid && text_inject_bridge_cls) {
		text_inject_begin_mid = (*env)->GetStaticMethodID(env, text_inject_bridge_cls, "beginTranslateForInject", "([BZ)[B");
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionClear(env);
			text_inject_begin_mid = NULL;
		}
	}
	if (!text_inject_poll_mid && text_inject_bridge_cls) {
		text_inject_poll_mid = (*env)->GetStaticMethodID(env, text_inject_bridge_cls, "pollTranslateForInject", "([B)[B");
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionClear(env);
			text_inject_poll_mid = NULL;
		}
	}
	if (!text_inject_prefetch_mid && text_inject_bridge_cls) {
		text_inject_prefetch_mid = (*env)->GetStaticMethodID(env, text_inject_bridge_cls, "prefetchBatchForInject", "([BZ)V");
		if ((*env)->ExceptionCheck(env)) {
			(*env)->ExceptionClear(env);
			text_inject_prefetch_mid = NULL;
		}
	}
	pthread_mutex_unlock(&text_inject_jni_lock);
	text_inject_last_prefetch_msgs = NULL;
	text_inject_last_prefetch_start = -1;
	__atomic_store_n(&text_prefetch_enabled, prefetch_enabled == JNI_TRUE, __ATOMIC_RELEASE);
	__atomic_store_n(&text_inject_enabled, enabled ? 1 : 0, __ATOMIC_RELEASE);
}

JNIEXPORT jbyteArray JNICALL
Java_io_github_kichikuou_xsystem4_AiTranslateBridge_nativePollCapturedText(
		JNIEnv *env, jclass clazz, jlong afterSeq)
{
	(void)clazz;
	pthread_mutex_lock(&text_capture_lock);
	if (text_capture_count == 0 || text_capture_seq <= (int64_t)afterSeq) {
		pthread_mutex_unlock(&text_capture_lock);
		return NULL;
	}

	char header[32];
	int hlen = snprintf(header, sizeof(header), "%lld\n", (long long)text_capture_seq);
	if (hlen < 0)
		hlen = 0;

	size_t total = (size_t)hlen;
	int matched = 0;
	for (int i = 0; i < text_capture_count; i++) {
		int idx = (text_capture_head + i) % TEXT_CAPTURE_RING_CAP;
		if (text_capture_ring[idx].seq > (int64_t)afterSeq && text_capture_ring[idx].text) {
			if (matched > 0)
				total += 1;
			total += 2 + text_capture_ring[idx].len;
			matched++;
		}
	}
	if (matched == 0) {
		pthread_mutex_unlock(&text_capture_lock);
		return NULL;
	}

	uint8_t *buf = (uint8_t *)malloc(total);
	if (!buf) {
		pthread_mutex_unlock(&text_capture_lock);
		return NULL;
	}
	size_t pos = 0;
	memcpy(buf + pos, header, (size_t)hlen);
	pos += (size_t)hlen;
	int emitted = 0;
	for (int i = 0; i < text_capture_count; i++) {
		int idx = (text_capture_head + i) % TEXT_CAPTURE_RING_CAP;
		if (text_capture_ring[idx].seq > (int64_t)afterSeq && text_capture_ring[idx].text) {
			if (emitted > 0)
				buf[pos++] = 0x1e;
			buf[pos++] = (uint8_t)text_capture_ring[idx].kind;
			buf[pos++] = '\t';
			memcpy(buf + pos, text_capture_ring[idx].text, text_capture_ring[idx].len);
			pos += text_capture_ring[idx].len;
			emitted++;
		}
	}
	pthread_mutex_unlock(&text_capture_lock);

	jbyteArray arr = (*env)->NewByteArray(env, (jsize)pos);
	if (arr) {
		(*env)->SetByteArrayRegion(env, arr, 0, (jsize)pos, (const jbyte *)buf);
	}
	free(buf);
	return arr;
}

JNIEXPORT jint JNICALL
Java_io_github_kichikuou_xsystem4_FontStatusBridge_nativeGetFontStatus(JNIEnv *env, jclass clazz)
{
	(void)env;
	(void)clazz;
	return (jint)gfx_user_font_status();
}
#endif
