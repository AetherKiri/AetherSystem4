#!/usr/bin/env python3
"""Regression tests for PartsEngine v2 origin-centered FLAT alignment (Rance 10 RankUpBase::CardEffect)."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from test_modifier_injected_key_regressions import extract_function

ROOT = Path(__file__).resolve().parents[2]


HARNESS_PREFIX = r"""
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { int x, y; } Point;
typedef struct { float x, y; } SDL_FPoint;
typedef struct { int x, y, w, h; } Rectangle;
typedef Rectangle SDL_Rect;

#define max(a, b) ((a) > (b) ? (a) : (b))
#define min(a, b) ((a) < (b) ? (a) : (b))

enum parts_type {
	PARTS_UNINITIALIZED = 0,
	PARTS_CG = 1,
	PARTS_RECT_DETECTION = 2,
	PARTS_FLAT = 3,
	PARTS_LAYOUT_BOX = 4,
};
#define PARTS_STATE_DEFAULT 0
#define PARTS_NR_STATES 3

enum flat_timeline_type {
	FLAT_TIMELINE_GRAPHIC = 2,
	FLAT_TIMELINE_SCRIPT = 3,
};

enum flat_library_type {
	FLAT_LIB_CG = 1,
	FLAT_LIB_TIMELINE = 2,
	FLAT_LIB_STOP_MOTION = 3,
	FLAT_LIB_EMITTER = 5,
};

struct flat_key_data_graphic {
	float pos_x, pos_y;
	int align;
};

struct flat_timeline {
	enum flat_timeline_type type;
	struct {
		size_t count;
		struct flat_key_data_graphic *keys;
	} graphic;
};

struct flat_library {
	enum flat_library_type type;
};

struct flat {
	struct {
		int width, height;
	} hdr;
	size_t nr_timelines;
	struct flat_timeline *timelines;
	size_t nr_libraries;
	struct flat_library *libraries;
};

struct parts_flat_asset {
	bool origin_centered;
};

struct parts_common {
	int w, h;
	Point origin_offset;
	Rectangle hitbox;
	Rectangle surface_area;
};

struct parts_rect {
	struct parts_common common;
	bool custom;
	Point points[4];
};

struct parts_flat {
	struct parts_common common;
	struct parts_flat_asset *asset;
};

struct parts_state {
	enum parts_type type;
	union {
		struct parts_common common;
		struct parts_rect rect;
		struct parts_flat flat;
	};
};

struct parts_params {
	SDL_FPoint pos;
};

struct parts_widget {
	struct parts_state label;
	int width, height;
};

struct parts {
	struct parts_state states[PARTS_NR_STATES];
	struct parts_params local;
	int origin_mode;
	int component_type;
	struct parts_widget *widget;
	void *panel;
	void *scrollbar;
	void *message_box;
};

struct fake_ain { int version; };
static struct fake_ain g_ain = { 12 };
static struct fake_ain *ain = &g_ain;
static bool parts_v2 = false;
static uint64_t parts_render_gen = 1;

static unsigned parts_flat_key_count(const struct flat_timeline *tl, int frame) {
	return (tl && frame >= 0 && (size_t)frame < tl->graphic.count) ? 1u : 0u;
}

static const struct flat_key_data_graphic *parts_flat_key(const struct flat_timeline *tl, int frame, unsigned instance) {
	if (!tl || instance != 0 || frame < 0 || (size_t)frame >= tl->graphic.count)
		return NULL;
	return &tl->graphic.keys[frame];
}

static void parts_widget_get_size(struct parts *parts, int *w, int *h) {
	*w = parts->widget ? parts->widget->width : 0;
	*h = parts->widget ? parts->widget->height : 0;
}

static bool SDL_IntersectRect(const Rectangle *a, const Rectangle *b, Rectangle *res) {
	int x0 = max(a->x, b->x);
	int y0 = max(a->y, b->y);
	int x1 = min(a->x + a->w, b->x + b->w);
	int y1 = min(a->y + a->h, b->y + b->h);
	if (x1 <= x0 || y1 <= y0) {
		*res = (Rectangle){ 0, 0, 0, 0 };
		return false;
	}
	*res = (Rectangle){ x0, y0, x1 - x0, y1 - y0 };
	return true;
}
"""


TESTS_MAIN = r"""
int main(void) {
	/* --- Part A: flat_asset_detect_origin_centered() --- */
	/* 1. Rance 10 CardEffect (卡牌发光.flat): hdr=960x540, all root graphic timelines at
	 *    (0, 0) with align=5, mixing CG + nested timeline -> origin_centered == true! */
	struct flat_key_data_graphic k_center = { .pos_x = 0.0f, .pos_y = 0.0f, .align = 5 };
	struct flat_timeline card_tls[2] = {
		{ .type = FLAT_TIMELINE_GRAPHIC, .graphic = { 1, &k_center } },
		{ .type = FLAT_TIMELINE_GRAPHIC, .graphic = { 1, &k_center } },
	};
	struct flat_library card_libs[2] = { { FLAT_LIB_CG }, { FLAT_LIB_TIMELINE } };
	int card_lib_idx[2] = { 0, 1 };
	struct flat card_fl = {
		.hdr = { 960, 540 },
		.nr_timelines = 2, .timelines = card_tls,
		.nr_libraries = 2, .libraries = card_libs,
	};
	assert(flat_asset_detect_origin_centered(&card_fl, card_lib_idx));

	/* 2. Ordinary top-left [0..w, 0..h] FLAT (align == 1) -> NOT origin_centered! */
	struct flat_key_data_graphic k_tl = { .pos_x = 0.0f, .pos_y = 0.0f, .align = 1 };
	struct flat_timeline rect_tls[1] = {
		{ .type = FLAT_TIMELINE_GRAPHIC, .graphic = { 1, &k_tl } },
	};
	struct flat rect_fl = {
		.hdr = { 300, 120 },
		.nr_timelines = 1, .timelines = rect_tls,
		.nr_libraries = 1, .libraries = card_libs,
	};
	assert(!flat_asset_detect_origin_centered(&rect_fl, card_lib_idx));

	/* 3. Centered-in-stage FLAT (align == 5 at pos=(w/2, h/2)) -> NOT origin_centered! */
	struct flat_key_data_graphic k_mid = { .pos_x = 150.0f, .pos_y = 60.0f, .align = 5 };
	struct flat_timeline mid_tls[1] = {
		{ .type = FLAT_TIMELINE_GRAPHIC, .graphic = { 1, &k_mid } },
	};
	struct flat mid_fl = {
		.hdr = { 300, 120 },
		.nr_timelines = 1, .timelines = mid_tls,
		.nr_libraries = 1, .libraries = card_libs,
	};
	assert(!flat_asset_detect_origin_centered(&mid_fl, card_lib_idx));

	/* 4. Sub-timeline-only FLAT (e.g. button/icon wrapping FLAT_LIB_TIMELINE with align=5,
	 *    nr_cg == 0) -> NOT origin_centered! */
	int tl_only_idx[1] = { 1 };
	struct flat tl_only_fl = {
		.hdr = { 110, 110 },
		.nr_timelines = 1, .timelines = card_tls,
		.nr_libraries = 2, .libraries = card_libs,
	};
	assert(!flat_asset_detect_origin_centered(&tl_only_fl, tl_only_idx));

	/* --- Part B: parts_common_recalculate_hitbox() --- */
	struct parts_flat_asset centered_asset = { .origin_centered = true };
	struct parts_flat_asset normal_asset = { .origin_centered = false };

	/* 1. Rance 10 RankUpBase::CardEffect (AIN v12, parts_v2=true, origin_mode=5,
	 *    origin_centered FLAT, hdr=960x540) -> origin_offset MUST stay (0, 0). */
	g_ain.version = 12;
	parts_v2 = true;
	struct parts card_fx;
	memset(&card_fx, 0, sizeof(card_fx));
	card_fx.local.pos = (SDL_FPoint){ 960.0f, 490.0f };
	card_fx.origin_mode = 5;
	card_fx.states[PARTS_STATE_DEFAULT].type = PARTS_FLAT;
	card_fx.states[PARTS_STATE_DEFAULT].flat.asset = &centered_asset;
	card_fx.states[PARTS_STATE_DEFAULT].common.w = 960;
	card_fx.states[PARTS_STATE_DEFAULT].common.h = 540;
	parts_common_recalculate_hitbox(&card_fx, &card_fx.states[PARTS_STATE_DEFAULT].common);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.x == 0);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.y == 0);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.w == 960);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.h == 540);

	/* 2. Non-center origin_mode (e.g. 9 = bottom-right) STILL honors requested mode. */
	card_fx.origin_mode = 9;
	parts_recalculate_hitbox(&card_fx);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -960);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -540);

	/* 3. Ordinary [0..w, 0..h] v2 low-level FLAT with origin_mode = 5 STILL centers! */
	struct parts normal_v2_flat;
	memset(&normal_v2_flat, 0, sizeof(normal_v2_flat));
	normal_v2_flat.origin_mode = 5;
	normal_v2_flat.states[PARTS_STATE_DEFAULT].type = PARTS_FLAT;
	normal_v2_flat.states[PARTS_STATE_DEFAULT].flat.asset = &normal_asset;
	normal_v2_flat.states[PARTS_STATE_DEFAULT].common.w = 300;
	normal_v2_flat.states[PARTS_STATE_DEFAULT].common.h = 120;
	parts_recalculate_hitbox(&normal_v2_flat);
	assert(normal_v2_flat.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -150);
	assert(normal_v2_flat.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -60);

	/* 4. Pre-v12 game with parts_v2 ENABLED (e.g. AIN v11 with GetControllerID/PartsFunc):
	 *    MUST preserve existing (-w/2, -h/2) anchoring even on an origin_centered FLAT! */
	g_ain.version = 11;
	parts_v2 = true;
	card_fx.origin_mode = 5;
	parts_recalculate_hitbox(&card_fx);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -480);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -270);

	/* 5. Widget / scrollbar / panel / message-box FLAT skins in AIN v12 keep (-w/2, -h/2). */
	g_ain.version = 12;
	parts_v2 = true;
	struct parts_widget btn_widget;
	memset(&btn_widget, 0, sizeof(btn_widget));
	struct parts btn;
	memset(&btn, 0, sizeof(btn));
	btn.widget = &btn_widget;
	btn.origin_mode = 5;
	btn.states[PARTS_STATE_DEFAULT].type = PARTS_FLAT;
	btn.states[PARTS_STATE_DEFAULT].flat.asset = &centered_asset;
	btn.states[PARTS_STATE_DEFAULT].common.w = 274;
	btn.states[PARTS_STATE_DEFAULT].common.h = 274;
	parts_recalculate_hitbox(&btn);
	assert(btn.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -137);
	assert(btn.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -137);

	int dummy = 1;
	struct parts sb;
	memset(&sb, 0, sizeof(sb));
	sb.scrollbar = &dummy;
	sb.origin_mode = 5;
	sb.states[PARTS_STATE_DEFAULT].type = PARTS_FLAT;
	sb.states[PARTS_STATE_DEFAULT].flat.asset = &centered_asset;
	sb.states[PARTS_STATE_DEFAULT].common.w = 100;
	sb.states[PARTS_STATE_DEFAULT].common.h = 40;
	parts_recalculate_hitbox(&sb);
	assert(sb.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -50);
	assert(sb.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -20);

	/* 6. Low-level PARTS_CG & explicit surface_area keep existing origin_offset behavior. */
	struct parts cg_part;
	memset(&cg_part, 0, sizeof(cg_part));
	cg_part.origin_mode = 5;
	cg_part.states[PARTS_STATE_DEFAULT].type = PARTS_CG;
	cg_part.states[PARTS_STATE_DEFAULT].common.w = 640;
	cg_part.states[PARTS_STATE_DEFAULT].common.h = 60;
	parts_recalculate_hitbox(&cg_part);
	assert(cg_part.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -320);
	assert(cg_part.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -30);

	struct parts cropped_flat;
	memset(&cropped_flat, 0, sizeof(cropped_flat));
	cropped_flat.origin_mode = 5;
	cropped_flat.states[PARTS_STATE_DEFAULT].type = PARTS_FLAT;
	cropped_flat.states[PARTS_STATE_DEFAULT].flat.asset = &centered_asset;
	cropped_flat.states[PARTS_STATE_DEFAULT].common.w = 960;
	cropped_flat.states[PARTS_STATE_DEFAULT].common.h = 540;
	cropped_flat.states[PARTS_STATE_DEFAULT].common.surface_area = (Rectangle){ 10, 20, 200, 100 };
	parts_recalculate_hitbox(&cropped_flat);
	assert(cropped_flat.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -110);
	assert(cropped_flat.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -70);

	/* 7. Legacy parts_v2 = false preserves existing origin_offset behavior. */
	parts_v2 = false;
	card_fx.origin_mode = 5;
	parts_recalculate_hitbox(&card_fx);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.x == -480);
	assert(card_fx.states[PARTS_STATE_DEFAULT].common.origin_offset.y == -270);

	puts("rance10 flat origin regression tests passed");
	return 0;
}
"""


class Rance10FlatOriginRegressionTests(unittest.TestCase):
    def test_v2_origin_centered_flat_alignment_and_guards(self):
        source = "\n\n".join([
            HARNESS_PREFIX,
            extract_function("src/parts/flat.c", "flat_asset_detect_origin_centered"),
            extract_function("src/parts/flat.c", "parts_flat_is_origin_centered"),
            extract_function("src/parts/parts.c", "calculate_offset"),
            extract_function("src/parts/parts.c", "parts_common_recalculate_hitbox"),
            extract_function("src/parts/parts.c", "parts_recalculate_hitbox"),
            TESTS_MAIN,
        ])
        cc = os.environ.get("CC", "cc")
        with tempfile.TemporaryDirectory(prefix="r10_flat_origin_") as tmp:
            src_path = Path(tmp) / "test_r10_flat_origin.c"
            bin_path = Path(tmp) / "test_r10_flat_origin"
            src_path.write_text(source, encoding="utf-8")
            subprocess.run(
                [cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                 str(src_path), "-lm", "-o", str(bin_path)],
                check=True,
            )
            out = subprocess.run([str(bin_path)], check=True, capture_output=True, text=True)
            self.assertIn("rance10 flat origin regression tests passed", out.stdout)


if __name__ == "__main__":
    unittest.main()
