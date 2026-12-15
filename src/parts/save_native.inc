/* Native PC AliceSoft PartsEngine binary save format loader (Rance 03 / System 4.2-4.3).
 *
 * Included by save.c. Supports zlib-compressed binary PartsScene (Load / LoadBackScene)
 * and single-part (LoadParts) buffers written by Windows PartsEngine.dll / Rance03.exe
 * (versions 1..7), converting them into xsystem4's live parts_current context.
 */

#include <limits.h>
#include <math.h>
#include <stdint.h>
#include "system4/cg.h"
#include "system4/little_endian.h"
#include "vm.h"
#include "xsystem4.h"

#define NATIVE_PE_MAX_UNCOMP_SIZE (64u * 1024u * 1024u)
#define NATIVE_PE_MAX_VERSION 7
#define NATIVE_PE_MAX_COUNT 1000000

struct native_pe_reader {
	const uint8_t *data;
	size_t size;
	size_t pos;
	int version;          /* 0 = Rance 09 unversioned; 1..7 = Evenicle / Rance 03 */
	bool movie_legacy_21b; /* true = CMovieSprite is 21 bytes (bool + 5*i32, no fname) */
	bool error;
};

static uint8_t npe_read_u8(struct native_pe_reader *r)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return 0;
	}
	return r->data[r->pos++];
}

static bool npe_read_bool(struct native_pe_reader *r)
{
	return npe_read_u8(r) == 1;
}

static int32_t npe_read_i32(struct native_pe_reader *r)
{
	if (r->error || r->size - r->pos < 4) {
		r->error = true;
		return 0;
	}
	int32_t v = (int32_t)LittleEndian_getDW(r->data, r->pos);
	r->pos += 4;
	return v;
}

static float npe_read_f32(struct native_pe_reader *r)
{
	union { int32_t i; float f; } u = { .i = npe_read_i32(r) };
	return u.f;
}

static struct string *npe_read_cstr(struct native_pe_reader *r)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return string_ref(&EMPTY_STRING);
	}
	const uint8_t *start = r->data + r->pos;
	const uint8_t *end = memchr(start, 0, r->size - r->pos);
	if (!end) {
		r->error = true;
		return string_ref(&EMPTY_STRING);
	}
	size_t len = (size_t)(end - start);
	r->pos += len + 1;
	if (!len)
		return string_ref(&EMPTY_STRING);
	return make_string((const char *)start, len);
}

static struct string *npe_read_sound_name(struct native_pe_reader *r)
{
	if (r->version >= 3)
		return npe_read_cstr(r);
	int32_t no = npe_read_i32(r);
	if (r->error || no <= 0)
		return string_ref(&EMPTY_STRING);
	char buf[32];
	int len = snprintf(buf, sizeof(buf), "%05d", no);
	return make_string(buf, len > 0 ? (size_t)len : 0);
}

static bool npe_skip_i32_vec(struct native_pe_reader *r)
{
	int32_t count = npe_read_i32(r);
	if (r->error || count < 0 || count > NATIVE_PE_MAX_COUNT
			|| (size_t)count > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	r->pos += (size_t)count * 4;
	return true;
}

enum npe_motion_val_kind {
	NPE_MVAL_INT,
	NPE_MVAL_FLOAT,
	NPE_MVAL_SOUND,
};

struct npe_motion_item {
	struct string *extra;
	struct string *curve;
	struct string *bs;
	int32_t bi, ei;
	float bf, ef;
	int32_t begin_time;
	int32_t end_time;
};

struct npe_motion_vec {
	struct npe_motion_item *items;
	int count;
	int cap;
};

static void npe_motion_vec_free(struct npe_motion_vec *v)
{
	if (!v || !v->items)
		return;
	for (int i = 0; i < v->count; i++) {
		if (v->items[i].extra)
			free_string(v->items[i].extra);
		if (v->items[i].curve)
			free_string(v->items[i].curve);
		if (v->items[i].bs)
			free_string(v->items[i].bs);
	}
	free(v->items);
	v->items = NULL;
	v->count = 0;
	v->cap = 0;
}

static void npe_motion_vec_push(struct npe_motion_vec *v, struct npe_motion_item item)
{
	if (v->count >= v->cap) {
		int ncap = v->cap ? v->cap * 2 : 8;
		v->items = xrealloc(v->items, (size_t)ncap * sizeof(*v->items));
		v->cap = ncap;
	}
	v->items[v->count++] = item;
}

static bool npe_read_motion_list(struct native_pe_reader *r, enum npe_motion_val_kind kind,
		struct npe_motion_vec *out_cur)
{
	if (out_cur) {
		out_cur->items = NULL;
		out_cur->count = 0;
		out_cur->cap = 0;
	}
	int32_t cur_cnt = npe_read_i32(r);
	if (r->error || cur_cnt < 0 || cur_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)cur_cnt > (r->size - r->pos) / 12) {
		r->error = true;
		return false;
	}
	if (out_cur && cur_cnt > 0) {
		out_cur->items = xcalloc((size_t)cur_cnt, sizeof(*out_cur->items));
		out_cur->count = cur_cnt;
		out_cur->cap = cur_cnt;
	}
	for (int32_t i = 0; i < cur_cnt; i++) {
		struct string *extra = npe_read_cstr(r);
		struct string *curve = npe_read_cstr(r);
		struct string *bs = NULL;
		int32_t bi = 0, ei = 0;
		float bf = 0.0f, ef = 0.0f;
		if (kind == NPE_MVAL_INT) {
			bi = npe_read_i32(r);
			ei = npe_read_i32(r);
		} else if (kind == NPE_MVAL_FLOAT) {
			bf = npe_read_f32(r);
			ef = npe_read_f32(r);
		} else {
			struct string *s_beg = npe_read_sound_name(r);
			struct string *s_end = npe_read_sound_name(r);
			if (out_cur) {
				if (s_beg->size > 0) {
					bs = s_beg;
					free_string(s_end);
				} else {
					bs = s_end;
					free_string(s_beg);
				}
			} else {
				free_string(s_beg);
				free_string(s_end);
			}
		}
		int32_t bt = npe_read_i32(r);
		int32_t et = npe_read_i32(r);
		if (r->error) {
			free_string(extra);
			free_string(curve);
			if (bs)
				free_string(bs);
			npe_motion_vec_free(out_cur);
			return false;
		}
		if (out_cur) {
			out_cur->items[i] = (struct npe_motion_item) {
				.extra = extra,
				.curve = curve,
				.bs = bs,
				.bi = bi, .ei = ei,
				.bf = bf, .ef = ef,
				.begin_time = bt,
				.end_time = et,
			};
		} else {
			free_string(extra);
			free_string(curve);
		}
	}

	int32_t paused_depth = npe_read_i32(r);
	if (r->error || paused_depth < 0 || paused_depth > 10000) {
		r->error = true;
		npe_motion_vec_free(out_cur);
		return false;
	}
	for (int32_t d = 0; d < paused_depth; d++) {
		int32_t cnt = npe_read_i32(r);
		if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			npe_motion_vec_free(out_cur);
			return false;
		}
		for (int32_t i = 0; i < cnt; i++) {
			struct string *extra = npe_read_cstr(r);
			struct string *curve = npe_read_cstr(r);
			free_string(extra);
			free_string(curve);
			if (kind == NPE_MVAL_INT) {
				(void)npe_read_i32(r);
				(void)npe_read_i32(r);
			} else if (kind == NPE_MVAL_FLOAT) {
				(void)npe_read_f32(r);
				(void)npe_read_f32(r);
			} else {
				struct string *bs = npe_read_sound_name(r);
				struct string *es = npe_read_sound_name(r);
				free_string(bs);
				free_string(es);
			}
			(void)npe_read_i32(r);
			(void)npe_read_i32(r);
			if (r->error) {
				npe_motion_vec_free(out_cur);
				return false;
			}
		}
	}
	return true;
}

static uint8_t npe_clamp_u8(int32_t v)
{
	if (v < 0) return 0;
	if (v > 255) return 255;
	return (uint8_t)v;
}

static int npe_float_to_int(float f)
{
	if (!isfinite(f))
		return 0;
	if (f < -1000000.0f)
		return -1000000;
	if (f > 1000000.0f)
		return 1000000;
	return (int)f;
}

/* Native CCharSpriteProperty writes B, G, R and puts edge_weight BEFORE edge_B, edge_G, edge_R. */
static bool npe_read_char_prop_bgr(struct native_pe_reader *r, struct text_style *ts)
{
	int32_t face = npe_read_i32(r);
	int32_t size = npe_read_i32(r);
	int32_t b = npe_read_i32(r);
	int32_t g = npe_read_i32(r);
	int32_t red = npe_read_i32(r);
	float bold = npe_read_f32(r);
	float edge = npe_read_f32(r);
	int32_t eb = npe_read_i32(r);
	int32_t eg = npe_read_i32(r);
	int32_t er = npe_read_i32(r);
	if (r->error)
		return false;
	if (ts) {
		memset(ts, 0, sizeof(*ts));
		ts->face = (unsigned)max(0, face);
		ts->size = (float)size;
		ts->bold_width = isfinite(bold) ? bold : 0.0f;
		ts->weight = (isfinite(bold) && bold > 0.0f)
			? (unsigned)(min(bold, 1000.0f) * 1000.0f) : 0u;
		ts->color = (SDL_Color) { npe_clamp_u8(red), npe_clamp_u8(g), npe_clamp_u8(b), 255 };
		ts->edge_color = (SDL_Color) { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 };
		text_style_set_edge_width(ts, edge);
		ts->scale_x = 1.0f;
		ts->space_scale_x = 1.0f;
	}
	return true;
}

static bool npe_read_text_deco_bgr(struct native_pe_reader *r, struct text_style *ts,
		int *char_space_out, int *line_space_out)
{
	if (!npe_read_char_prop_bgr(r, ts))
		return false;
	int32_t char_space = npe_read_i32(r);
	int32_t line_space = npe_read_i32(r);
	if (r->error)
		return false;
	if (ts)
		ts->font_spacing = (float)char_space;
	if (char_space_out)
		*char_space_out = char_space;
	if (line_space_out)
		*line_space_out = line_space;
	return true;
}

static bool npe_read_surface_area(struct native_pe_reader *r, Rectangle *out)
{
	int32_t x = npe_read_i32(r);
	int32_t y = npe_read_i32(r);
	int32_t w = npe_read_i32(r);
	int32_t h = npe_read_i32(r);
	if (r->error)
		return false;
	if (out)
		*out = (Rectangle) { x, y, w, h };
	return true;
}

static void npe_apply_surface_area(struct parts *parts, struct parts_common *common, Rectangle area)
{
	if (area.x || area.y || area.w || area.h)
		parts_set_surface_area(parts, common, area.x, area.y, area.w, area.h);
}

static void npe_cp_op_free(struct parts_cp_op *op)
{
	if (!op)
		return;
	switch (op->type) {
	case PARTS_CP_CG:
	case PARTS_CP_BLEND_CG:
		if (op->cg.name)
			free_string(op->cg.name);
		break;
	case PARTS_CP_DRAW_CUT_CG:
	case PARTS_CP_COPY_CUT_CG:
	case PARTS_CP_ALPHA_BLEND_CUT_CG:
	case PARTS_CP_ONLY_ALPHA_CUT_CG:
		if (op->cut_cg.cg_name)
			free_string(op->cut_cg.cg_name);
		break;
	case PARTS_CP_DRAW_TEXT:
	case PARTS_CP_COPY_TEXT:
	case PARTS_CP_ALPHA_BLEND_TEXT:
	case PARTS_CP_ONLY_ALPHA_TEXT:
		if (op->text.text)
			free_string(op->text.text);
		break;
	default:
		break;
	}
}

static bool npe_read_cproc(struct native_pe_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t op_cnt = npe_read_i32(r);
	if (r->error || op_cnt < 0 || op_cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	struct parts_construction_process *cproc = NULL;
	if (apply) {
		parts_state_reset(state, PARTS_CONSTRUCTION_PROCESS);
		cproc = &state->cproc;
	}
	for (int32_t i = 0; i < op_cnt; i++) {
		int32_t op_id = npe_read_i32(r);
		if (r->error)
			return false;
		/* Rance 01 CConstructionSprite: ops 0..16 with 11=CopyCutCG, 12=DrawCutCG,
		 * 13=GrayFilter, 14=AddFilter, 15=MulFilter, 16=DrawLine. */
		if (r->version == -1 && (op_id < 0 || op_id > 16)) {
			r->error = true;
			return false;
		}
		if (r->version == 0 && (op_id < 0 || op_id > 18)) {
			r->error = true;
			return false;
		}
		int mapped_op = op_id;
		if (r->version == -1) {
			if (op_id == 11)
				mapped_op = 12; /* CopyCutCG */
			else if (op_id == 12)
				mapped_op = 11; /* DrawCutCG */
			else if (op_id >= 13 && op_id <= 16)
				mapped_op = op_id + 2; /* 13->15 Gray, 14->16 Add, 15->17 Mul, 16->18 Line */
		}
		struct parts_cp_op *op = apply ? xcalloc(1, sizeof(*op)) : NULL;
		switch (mapped_op) {
		case 0: /* Create */
		case 1: /* CreatePixelOnly */ {
			int32_t w = npe_read_i32(r);
			int32_t h = npe_read_i32(r);
			if (op) {
				op->type = op_id == 0 ? PARTS_CP_CREATE : PARTS_CP_CREATE_PIXEL_ONLY;
				op->create = (struct parts_cp_create) { .w = w, .h = h };
			}
			break;
		}
		case 2: /* CreateCG */ {
			struct string *cg = npe_read_cstr(r);
			if (op) {
				op->type = PARTS_CP_CG;
				op->cg = (struct parts_cp_cg) { .name = cg, .x = 0, .y = 0 };
			} else {
				free_string(cg);
			}
			break;
		}
		case 3:  /* Fill */
		case 10: /* DrawRect */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			if (op) {
				op->type = op_id == 3 ? PARTS_CP_FILL : PARTS_CP_DRAW_RECT;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .a = 255
				};
			}
			break;
		}
		case 4: /* FillAlphaColor */
		case 6: /* FillWithAlpha */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = op_id == 4 ? PARTS_CP_FILL_ALPHA_COLOR : PARTS_CP_FILL_WITH_ALPHA;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .a = ca
				};
			}
			break;
		}
		case 5: /* FillAMap */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_FILL_AMAP;
				op->fill = (struct parts_cp_fill) { .x = x, .y = y, .w = w, .h = h, .a = ca };
			}
			break;
		}
		case 7: /* DrawText */
		case 8: /* CopyText */ {
			/* ConstructionProcess text ops store RGB and edge_weight AFTER edge_RGB. */
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			struct string *txt = npe_read_cstr(r);
			int32_t face = npe_read_i32(r), size = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			float bold = npe_read_f32(r);
			int32_t er = npe_read_i32(r), eg = npe_read_i32(r), eb = npe_read_i32(r);
			float edge = npe_read_f32(r);
			int32_t char_sp = npe_read_i32(r), line_sp = npe_read_i32(r);
			if (op) {
				op->type = op_id == 7 ? PARTS_CP_DRAW_TEXT : PARTS_CP_COPY_TEXT;
				op->text = (struct parts_cp_text) {
					.text = txt,
					.x = x,
					.y = y,
					.line_space = line_sp,
					.style = {
						.face = (unsigned)max(0, face),
						.size = (float)size,
						.bold_width = bold,
						.weight = 0,
						.edge_left = edge,
						.edge_up = edge,
						.edge_right = edge,
						.edge_down = edge,
						.color = { npe_clamp_u8(cr), npe_clamp_u8(cg), npe_clamp_u8(cb), 255 },
						.edge_color = { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 },
						.scale_x = 1.0f,
						.space_scale_x = 1.0f,
						.font_spacing = (float)char_sp,
					}
				};
			} else {
				free_string(txt);
			}
			break;
		}
		case 9: /* FillGradationHorizon */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t tr = npe_read_i32(r), tg = npe_read_i32(r), tb = npe_read_i32(r);
			int32_t br = npe_read_i32(r), bg = npe_read_i32(r), bb = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_FILL_GRADATION_HORIZON;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = tr, .g = tg, .b = tb, .a = 255,
					.r2 = br, .g2 = bg, .b2 = bb, .a2 = 255,
				};
			}
			break;
		}
		case 11: /* DrawCutCG */
		case 12: /* CopyCutCG */
		case 13: /* StretchDrawCutCG */
		case 14: /* StretchCopyCutCG */
		case 19: /* AlphaBlendCutCG */
		case 20: /* StretchAlphaBlendCutCG */
		case 21: /* OnlyAlphaCutCG */
		case 22: /* StretchOnlyAlphaCutCG */ {
			/* Wire order has SRC rect before DEST rect (opposite of HLL args). */
			struct string *cg = npe_read_cstr(r);
			int32_t sx = npe_read_i32(r), sy = npe_read_i32(r);
			int32_t sw = npe_read_i32(r), sh = npe_read_i32(r);
			int32_t dx = npe_read_i32(r), dy = npe_read_i32(r);
			int32_t dw = npe_read_i32(r), dh = npe_read_i32(r);
			int32_t interp = npe_read_i32(r);
			if (op) {
				bool scale = (mapped_op == 13 || mapped_op == 14 || mapped_op == 20 || mapped_op == 22);
				enum parts_cp_op_type t = PARTS_CP_DRAW_CUT_CG;
				if (mapped_op == 12 || mapped_op == 14) t = PARTS_CP_COPY_CUT_CG;
				else if (mapped_op == 19 || mapped_op == 20) t = PARTS_CP_ALPHA_BLEND_CUT_CG;
				else if (mapped_op == 21 || mapped_op == 22) t = PARTS_CP_ONLY_ALPHA_CUT_CG;
				op->type = t;
				op->cut_cg = (struct parts_cp_cut_cg) {
					.cg_name = cg,
					.dx = dx, .dy = dy, .dw = dw, .dh = dh,
					.sx = sx, .sy = sy, .sw = sw, .sh = sh,
					.interp_type = interp,
					.scale = scale,
				};
			} else {
				free_string(cg);
			}
			break;
		}
		case 15: /* GrayFilter */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			bool full = npe_read_bool(r);
			if (op) {
				op->type = PARTS_CP_GRAY_FILTER;
				op->filter = (struct parts_cp_filter) { .x = x, .y = y, .w = w, .h = h, .full_size = full };
			}
			break;
		}
		case 16: /* AddFilter */
		case 17: /* MulFilter */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			bool full = npe_read_bool(r);
			if (op) {
				op->type = mapped_op == 16 ? PARTS_CP_ADD_FILTER : PARTS_CP_MUL_FILTER;
				op->filter = (struct parts_cp_filter) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .full_size = full
				};
			}
			break;
		}
		case 18: /* DrawLine */ {
			int32_t x0 = npe_read_i32(r), y0 = npe_read_i32(r);
			int32_t x1 = npe_read_i32(r), y1 = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_DRAW_LINE;
				op->line = (struct parts_cp_line) {
					.x0 = x0, .y0 = y0, .x1 = x1, .y1 = y1,
					.r = cr, .g = cg, .b = cb, .a = ca
				};
			}
			break;
		}
		default:
			free(op);
			r->error = true;
			return false;
		}
		if (r->error) {
			if (op) {
				npe_cp_op_free(op);
				free(op);
			}
			return false;
		}
		if (op)
			parts_add_cp_op(cproc, op);
	}

	Rectangle area;
	if (!npe_read_surface_area(r, &area))
		return false;
	if (apply && cproc) {
		parts_build_construction_process(parts, cproc);
		npe_apply_surface_area(parts, &cproc->common, area);
	}
	return true;
}

static bool npe_read_ll_sprite(struct native_pe_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t stype = npe_read_i32(r);
	if (r->error)
		return false;

	switch (stype) {
	case 12: /* CLoopCGSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		int32_t start_no = npe_read_i32(r);
		int32_t nr_frames = npe_read_i32(r);
		int32_t frame_time = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_ANIMATION);
			if (cg_name->size > 0)
				parts_animation_set_cg(parts, &state->anim, cg_name, start_no, nr_frames, frame_time);
			npe_apply_surface_area(parts, &state->anim.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 13: /* CTextSprite */ {
		if (r->version == 0) {
			/* Rance 09 CTextSprite: default text_deco_bgr, count_return,
			 * nseg * (text_deco_bgr, cstr), surface_area[4], hl_cnt * 5*i32. */
			struct text_style def_ts;
			int def_cs = 0, def_ls = 0;
			if (!npe_read_text_deco_bgr(r, &def_ts, &def_cs, &def_ls))
				return false;
			bool count_return = npe_read_bool(r);
			int32_t nseg = npe_read_i32(r);
			if (r->error || nseg < 0 || nseg > NATIVE_PE_MAX_COUNT
					|| (size_t)nseg > (r->size - r->pos) / 49) {
				r->error = true;
				return false;
			}
			if (apply) {
				parts_state_reset(state, PARTS_TEXT);
				state->text.count_return = count_return;
			}
			for (int32_t i = 0; i < nseg; i++) {
				struct text_style seg_ts;
				int seg_cs = 0, seg_ls = 0;
				if (!npe_read_text_deco_bgr(r, &seg_ts, &seg_cs, &seg_ls))
					return false;
				struct string *seg_txt = npe_read_cstr(r);
				if (r->error) {
					free_string(seg_txt);
					return false;
				}
				if (apply && seg_txt->size > 0) {
					seg_ts.font_spacing = (float)seg_cs;
					state->text.ts = seg_ts;
					state->text.line_space = seg_ls;
					parts_text_append(parts, &state->text, seg_txt);
				}
				free_string(seg_txt);
			}
			Rectangle area;
			if (!npe_read_surface_area(r, &area))
				return false;
			int32_t hl_cnt = npe_read_i32(r);
			if (r->error || hl_cnt < 0 || hl_cnt > NATIVE_PE_MAX_COUNT
					|| (size_t)hl_cnt > (r->size - r->pos) / 20) {
				r->error = true;
				return false;
			}
			r->pos += (size_t)hl_cnt * 20;
			if (apply) {
				def_ts.font_spacing = (float)def_cs;
				state->text.ts = def_ts;
				state->text.line_space = def_ls;
				npe_apply_surface_area(parts, &state->text.common, area);
			}
			return true;
		}
		struct text_style ts, ruby_ts;
		int char_space = 0, line_space = 0, ruby_char_space = 0, ruby_line_space = 0;
		if (!npe_read_text_deco_bgr(r, &ts, &char_space, &line_space)
				|| !npe_read_text_deco_bgr(r, &ruby_ts, &ruby_char_space, &ruby_line_space))
			return false;
		(void)char_space;
		(void)ruby_line_space;
		bool count_return = npe_read_bool(r);
		(void)npe_read_i32(r); /* elapsed_time */
		int32_t show_time = npe_read_i32(r);
		int32_t text_pos = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area))
			return false;
		int32_t hl_cnt = npe_read_i32(r);
		if (r->error || hl_cnt < 0 || hl_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)hl_cnt > (r->size - r->pos) / 20) {
			r->error = true;
			return false;
		}
		r->pos += (size_t)hl_cnt * 20;
		struct string *txt = npe_read_cstr(r);
		bool enable_tag = npe_read_bool(r);
		(void)npe_read_bool(r); /* enable_dash_join */
		if (r->error) {
			free_string(txt);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_TEXT);
			state->text.ts = ts;
			state->text.ruby_ts = ruby_ts;
			state->text.line_space = line_space;
			state->text.ruby_char_space = ruby_char_space;
			state->text.count_return = count_return;
			state->text.show_time = show_time;
			state->text.text_pos = text_pos;
			state->text.enable_tag = enable_tag;
			if (txt->size > 0)
				parts_text_append(parts, &state->text, txt);
			npe_apply_surface_area(parts, &state->text.common, area);
		}
		free_string(txt);
		return true;
	}
	case 14: /* CHGaugeSprite */
	case 15: /* CVGaugeSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		float num = npe_read_f32(r);
		float den = npe_read_f32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, stype == 14 ? PARTS_HGAUGE : PARTS_VGAUGE);
			if (cg_name->size > 0)
				parts_gauge_set_cg(parts, &state->gauge, cg_name);
			state->gauge.numerator = num;
			state->gauge.denominator = den;
			float rate = den != 0.0f ? num / den : 0.0f;
			if (stype == 14)
				parts_hgauge_set_rate(parts, &state->gauge, rate);
			else
				parts_vgauge_set_rate(parts, &state->gauge, rate);
			npe_apply_surface_area(parts, &state->gauge.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 16: /* CNumeralSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		int32_t show_type = npe_read_i32(r);
		if (r->error || show_type < 0 || show_type > 2) {
			free_string(cg_name);
			r->error = true;
			return false;
		}
		int32_t wcnt = npe_read_i32(r);
		if (r->error || wcnt < 0 || wcnt > 1024 || (size_t)wcnt > (r->size - r->pos) / 4) {
			free_string(cg_name);
			r->error = true;
			return false;
		}
		int widths[12] = {0};
		for (int32_t i = 0; i < wcnt; i++) {
			int32_t w = npe_read_i32(r);
			if (i < 12)
				widths[i] = w;
		}
		int32_t number = npe_read_i32(r);
		bool show_comma = npe_read_bool(r);
		int32_t space = npe_read_i32(r);
		struct text_style ts;
		if (!npe_read_char_prop_bgr(r, &ts)) {
			free_string(cg_name);
			return false;
		}
		bool full_pitch = npe_read_bool(r);
		int32_t length = npe_read_i32(r);
		bool show_padding = npe_read_bool(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_NUMERAL);
			struct parts_numeral *n = &state->num;
			n->show_type = show_type;
			n->show_comma = show_comma;
			n->space = space;
			n->ts = ts;
			n->full_pitch = full_pitch;
			n->length = max(0, length);
			n->show_padding = show_padding;
			if (n->cg_name)
				free_string(n->cg_name);
			n->cg_name = string_dup(cg_name);
			if (show_type == 1 && cg_name->size > 0) {
				n->font_no = parts_load_numeral_font_combined_by_name(cg_name, widths);
			} else if (show_type == 0 && cg_name->size > 0) {
				n->font_no = parts_load_numeral_font_separate_string(cg_name);
			} else {
				n->font_no = -1;
			}
			parts_numeral_set_number(parts, n, number);
			npe_apply_surface_area(parts, &n->common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 17: /* CRectangleDetectionSprite */ {
		bool custom = npe_read_bool(r);
		float pts[8];
		for (int i = 0; i < 8; i++)
			pts[i] = npe_read_f32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area))
			return false;
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = custom;
			state->rect.is_cg_detection = false;
			int min_x = 0, max_x = 0, min_y = 0, max_y = 0;
			for (int i = 0; i < 4; i++) {
				int px = npe_float_to_int(pts[i * 2 + 0]);
				int py = npe_float_to_int(pts[i * 2 + 1]);
				state->rect.points[i] = (Point) { px, py };
				if (i == 0) {
					min_x = max_x = px;
					min_y = max_y = py;
				} else {
					if (px < min_x) min_x = px;
					if (px > max_x) max_x = px;
					if (py < min_y) min_y = py;
					if (py > max_y) max_y = py;
				}
			}
			parts_set_dims(parts, &state->rect.common, max_x - min_x, max_y - min_y);
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		return true;
	}
	case 18: /* CConstructionSprite */
		return npe_read_cproc(r, parts, state, apply);
	case 19: /* CCGDetectionSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = false;
			state->rect.is_cg_detection = true;
			if (state->rect.cg_name)
				free_string(state->rect.cg_name);
			state->rect.cg_name = string_dup(cg_name);
			if (cg_name->size > 0) {
				int cg_no = 0;
				struct cg *cg = asset_cg_load_by_name(cg_name->text, &cg_no);
				if (cg) {
					parts_common_set_alpha_from_cg(&state->rect.common, cg);
					parts_set_dims(parts, &state->rect.common, cg->metrics.w, cg->metrics.h);
					cg_free(cg);
				}
			}
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 20: /* CFlatSprite */ {
		struct string *flat_name = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(flat_name);
			return false;
		}
		int32_t cg_rep_cnt = npe_read_i32(r);
		if (r->error || cg_rep_cnt < 0 || cg_rep_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)cg_rep_cnt > (r->size - r->pos) / 2) {
			free_string(flat_name);
			r->error = true;
			return false;
		}
		struct string **old_cgs = NULL;
		struct string **new_cgs = NULL;
		if (apply && cg_rep_cnt > 0) {
			old_cgs = xcalloc((size_t)cg_rep_cnt, sizeof(*old_cgs));
			new_cgs = xcalloc((size_t)cg_rep_cnt, sizeof(*new_cgs));
		}
		for (int32_t i = 0; i < cg_rep_cnt; i++) {
			struct string *oc = npe_read_cstr(r);
			struct string *nc = npe_read_cstr(r);
			if (r->error) {
				free_string(oc);
				free_string(nc);
				if (old_cgs) {
					for (int32_t j = 0; j < i; j++) {
						free_string(old_cgs[j]);
						free_string(new_cgs[j]);
					}
					free(old_cgs);
					free(new_cgs);
				}
				free_string(flat_name);
				return false;
			}
			if (old_cgs) {
				old_cgs[i] = oc;
				new_cgs[i] = nc;
			} else {
				free_string(oc);
				free_string(nc);
			}
		}
		int32_t snd_rep_cnt = npe_read_i32(r);
		if (r->error || snd_rep_cnt < 0 || snd_rep_cnt > NATIVE_PE_MAX_COUNT) {
			if (old_cgs) {
				for (int32_t j = 0; j < cg_rep_cnt; j++) {
					free_string(old_cgs[j]);
					free_string(new_cgs[j]);
				}
				free(old_cgs);
				free(new_cgs);
			}
			free_string(flat_name);
			r->error = true;
			return false;
		}
		for (int32_t i = 0; i < snd_rep_cnt; i++) {
			struct string *os = npe_read_cstr(r);
			struct string *ns = npe_read_sound_name(r);
			free_string(os);
			free_string(ns);
			if (r->error) {
				if (old_cgs) {
					for (int32_t j = 0; j < cg_rep_cnt; j++) {
						free_string(old_cgs[j]);
						free_string(new_cgs[j]);
					}
					free(old_cgs);
					free(new_cgs);
				}
				free_string(flat_name);
				return false;
			}
		}
		float fps_rate = npe_read_f32(r);
		if (r->error) {
			if (old_cgs) {
				for (int32_t j = 0; j < cg_rep_cnt; j++) {
					free_string(old_cgs[j]);
					free_string(new_cgs[j]);
				}
				free(old_cgs);
				free(new_cgs);
			}
			free_string(flat_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_FLAT);
			if (flat_name->size > 0)
				parts_flat_load(parts, &state->flat, flat_name);
			state->flat.fps_rate = fps_rate > 0.0f ? fps_rate : 1.0f;
			state->flat.needs_advance = true;
			if (old_cgs && state->flat.flat && state->flat.textures) {
				for (int32_t i = 0; i < cg_rep_cnt; i++) {
					if (old_cgs[i]->size == 0 || new_cgs[i]->size == 0)
						continue;
					int lib_idx = parts_flat_find_library(state->flat.flat, old_cgs[i]->text);
					if (lib_idx >= 0 && (size_t)lib_idx < state->flat.nr_libraries) {
						int cg_no = 0;
						struct cg *cg = asset_cg_load_by_name(new_cgs[i]->text, &cg_no);
						if (cg) {
							if (state->flat.owns_texture && state->flat.owns_texture[lib_idx])
								gfx_delete_texture(&state->flat.textures[lib_idx]);
							gfx_init_texture_with_cg(&state->flat.textures[lib_idx], cg);
							if (state->flat.owns_texture)
								state->flat.owns_texture[lib_idx] = true;
							cg_free(cg);
						}
					}
				}
			}
			npe_apply_surface_area(parts, &state->flat.common, area);
		}
		if (old_cgs) {
			for (int32_t j = 0; j < cg_rep_cnt; j++) {
				free_string(old_cgs[j]);
				free_string(new_cgs[j]);
			}
			free(old_cgs);
			free(new_cgs);
		}
		free_string(flat_name);
		return true;
	}
	case 21: /* C3DLayerSprite */ {
		bool has_3d = npe_read_bool(r);
		if (r->error)
			return false;
		if (has_3d) {
			/* Embedded SealEngine 3D scene blob is not yet parsed. */
			r->error = true;
			return false;
		}
		if (apply)
			parts_state_reset(state, PARTS_3DLAYER);
		return true;
	}
	case 22: /* CMovieSprite */ {
		(void)npe_read_bool(r); /* is_playing */
		if (r->version == 0 || r->movie_legacy_21b) {
			/* Rance 09 and Evenicle v7: bool is_playing + 5 * i32 (no cstr fname) */
			for (int i = 0; i < 5; i++)
				(void)npe_read_i32(r);
		} else {
			struct string *fname = npe_read_cstr(r);
			free_string(fname);
			(void)npe_read_i32(r); /* sound_id */
			(void)npe_read_i32(r); /* sound_group */
			(void)npe_read_i32(r); /* r */
			(void)npe_read_i32(r); /* g */
			(void)npe_read_i32(r); /* b */
			(void)npe_read_i32(r); /* play_pos */
		}
		if (r->error)
			return false;
		if (apply)
			parts_state_reset(state, PARTS_MOVIE);
		return true;
	}
	case 11: /* CCGSprite */
	default: {
		struct string *cg_name = npe_read_cstr(r);
		int32_t sprite_deform = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			if (cg_name->size > 0) {
				parts_state_reset(state, PARTS_CG);
				parts->sprite_deform = sprite_deform;
				parts_cg_set(parts, &state->cg, cg_name);
				npe_apply_surface_area(parts, &state->cg.common, area);
			} else {
				parts_state_reset(state, PARTS_UNINITIALIZED);
				npe_apply_surface_area(parts, &state->common, area);
			}
		}
		free_string(cg_name);
		return true;
	}
	}
}

struct npe_child_list {
	int parent_no;
	int *children;
	int count;
};

static bool npe_read_single_part(struct native_pe_reader *r, int parts_no, bool apply,
		struct npe_child_list *child_list_out)
{
	if (child_list_out)
		memset(child_list_out, 0, sizeof(*child_list_out));

	/* 1. CGUIModel::Load */
	int32_t delegate_index = npe_read_i32(r);
	bool want_save = npe_read_bool(r);
	bool lock_input_state = npe_read_bool(r);
	float pos_x = npe_read_f32(r);
	float pos_y = npe_read_f32(r);
	int32_t pos_z = npe_read_i32(r);
	int32_t origin_mode = npe_read_i32(r);
	bool show = npe_read_bool(r);
	bool message_window = npe_read_bool(r);
	int32_t alpha = npe_read_i32(r);
	int32_t add_r = npe_read_i32(r), add_g = npe_read_i32(r), add_b = npe_read_i32(r);
	int32_t mul_r = npe_read_i32(r), mul_g = npe_read_i32(r), mul_b = npe_read_i32(r);
	int32_t draw_filter = npe_read_i32(r);
	float mag_x = npe_read_f32(r), mag_y = npe_read_f32(r);
	float rot_x = npe_read_f32(r), rot_y = npe_read_f32(r), rot_z = npe_read_f32(r);
	int32_t margin_top = npe_read_i32(r), margin_bottom = npe_read_i32(r);
	int32_t margin_left = npe_read_i32(r), margin_right = npe_read_i32(r);
	int32_t alpha_clipper = npe_read_i32(r);
	int32_t on_cursor_link = npe_read_i32(r);
	int32_t scroll_x = npe_read_i32(r), scroll_y = npe_read_i32(r), scroll_a = npe_read_i32(r);
	int32_t checkbox_link = npe_read_i32(r);
	int32_t tex_filter = npe_read_i32(r);
	bool mipmap = npe_read_bool(r);
	int32_t speedup_rate = npe_read_i32(r);
	int32_t parent_no = npe_read_i32(r);
	if (r->error)
		return false;

	int32_t nr_children = npe_read_i32(r);
	if (r->error || nr_children < 0 || nr_children > NATIVE_PE_MAX_COUNT
			|| (size_t)nr_children > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	int *children_arr = NULL;
	if (apply && child_list_out && nr_children > 0) {
		children_arr = xmalloc((size_t)nr_children * sizeof(int));
		for (int32_t i = 0; i < nr_children; i++)
			children_arr[i] = npe_read_i32(r);
		child_list_out->parent_no = parts_no;
		child_list_out->children = children_arr;
		child_list_out->count = nr_children;
	} else {
		r->pos += (size_t)nr_children * 4;
	}

	(void)npe_read_i32(r); /* motion_time */
	(void)npe_read_i32(r); /* motion_end_time */

	struct npe_motion_vec m_pos_x = {0}, m_pos_y = {0}, m_alpha = {0};
	struct npe_motion_vec m_add_r = {0}, m_add_g = {0}, m_add_b = {0};
	struct npe_motion_vec m_mul_r = {0}, m_mul_g = {0}, m_mul_b = {0};
	struct npe_motion_vec m_vib_w = {0}, m_vib_h = {0};
	struct npe_motion_vec m_mag_x = {0}, m_mag_y = {0};
	struct npe_motion_vec m_rot_x = {0}, m_rot_y = {0}, m_rot_z = {0};
	struct npe_motion_vec m_cg = {0};
	struct npe_motion_vec m_hg_n = {0}, m_hg_d = {0}, m_vg_n = {0}, m_vg_d = {0};
	struct npe_motion_vec m_num = {0};
	int32_t vib_off_x = 0, vib_off_y = 0;

	bool mok = npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_pos_x : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_pos_y : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_alpha : NULL);
	if (mok && r->version >= 1) {
		mok = npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_r : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_g : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_b : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_r : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_g : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_b : NULL);
	}
	if (mok) {
		mok = npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_vib_w : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_vib_h : NULL);
	}
	if (mok) {
		vib_off_x = npe_read_i32(r);
		vib_off_y = npe_read_i32(r);
		mok = !r->error
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_mag_x : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_mag_y : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_x : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_y : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_z : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_cg : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_hg_n : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_hg_d : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_vg_n : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_vg_d : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_num : NULL)
			&& npe_skip_i32_vec(r)
			&& npe_skip_i32_vec(r);
	}

	bool clickable = false, pass_cursor = false, draggable = false, pixel_decide = false;
	bool pos_for_rate = false;
	struct string *sound_names[4] = {0};
	if (mok && r->version >= 1) {
		clickable = npe_read_bool(r);
		pass_cursor = npe_read_bool(r);
		draggable = npe_read_bool(r);
		pixel_decide = npe_read_bool(r);
		if (r->version >= 4)
			pos_for_rate = npe_read_bool(r);
		for (int i = 0; i < 4; i++)
			sound_names[i] = npe_read_sound_name(r);
		for (int i = 0; i < 4; i++)
			(void)npe_read_i32(r); /* reset_timer_by_change_input_status */
		if (r->error)
			mok = false;
	}

	if (!mok) {
		for (int i = 0; i < 4; i++)
			if (sound_names[i]) free_string(sound_names[i]);
		npe_motion_vec_free(&m_pos_x); npe_motion_vec_free(&m_pos_y);
		npe_motion_vec_free(&m_alpha);
		npe_motion_vec_free(&m_add_r); npe_motion_vec_free(&m_add_g); npe_motion_vec_free(&m_add_b);
		npe_motion_vec_free(&m_mul_r); npe_motion_vec_free(&m_mul_g); npe_motion_vec_free(&m_mul_b);
		npe_motion_vec_free(&m_vib_w); npe_motion_vec_free(&m_vib_h);
		npe_motion_vec_free(&m_mag_x); npe_motion_vec_free(&m_mag_y);
		npe_motion_vec_free(&m_rot_x); npe_motion_vec_free(&m_rot_y); npe_motion_vec_free(&m_rot_z);
		npe_motion_vec_free(&m_cg);
		npe_motion_vec_free(&m_hg_n); npe_motion_vec_free(&m_hg_d);
		npe_motion_vec_free(&m_vg_n); npe_motion_vec_free(&m_vg_d);
		npe_motion_vec_free(&m_num);
		return false;
	}

	struct parts *parts = NULL;
	if (apply) {
		parts = parts_get(parts_no);
		parts_widget_free(parts);
		parts_scrollbar_free(parts);
		if (parts->parent) {
			TAILQ_REMOVE(&parts->parent->children, parts, child_list_entry);
			parts->parent = NULL;
		}
		parts->state = PARTS_STATE_DEFAULT;
		parts->delegate_index = delegate_index;
		parts->want_save = want_save;
		parts->lock_input_state = lock_input_state;
		parts->local.pos = (SDL_FPoint) { pos_x + (float)vib_off_x, pos_y + (float)vib_off_y };
		parts->local.z = pos_z;
		parts->origin_mode = origin_mode;
		parts->local.show = show;
		parts->message_window = message_window;
		parts->local.alpha = npe_clamp_u8(alpha);
		parts->local.add_color = (SDL_Color) {
			npe_clamp_u8(add_r), npe_clamp_u8(add_g), npe_clamp_u8(add_b), 0
		};
		parts->local.multiply_color = (SDL_Color) {
			npe_clamp_u8(mul_r), npe_clamp_u8(mul_g), npe_clamp_u8(mul_b), 255
		};
		parts->draw_filter = draw_filter;
		parts->local.scale.x = mag_x;
		parts->local.scale.y = mag_y;
		parts->local.rotation.x = rot_x;
		parts->local.rotation.y = rot_y;
		parts->local.rotation.z = rot_z;
		parts->global = parts->local;
		parts->margin_top = margin_top;
		parts->margin_bottom = margin_bottom;
		parts->margin_left = margin_left;
		parts->margin_right = margin_right;
		parts->alpha_clipper_parts_no = alpha_clipper > 0 ? alpha_clipper : 0;
		parts->linked_to = on_cursor_link > 0 ? on_cursor_link : -1;
		parts->scroll_links[0] = scroll_x > 0 ? scroll_x : 0;
		parts->scroll_links[1] = scroll_y > 0 ? scroll_y : 0;
		parts->scroll_links[2] = scroll_a > 0 ? scroll_a : 0;
		parts->checkbox_show_link = checkbox_link > 0 ? checkbox_link : 0;
		parts->texture_filter_type = tex_filter;
		parts->mipmap = mipmap;
		parts->enable_speed_up = speedup_rate != 0;
		parts->pending_parent = parent_no > 0 ? parent_no : -1;
		parts->clickable = clickable;
		parts->pass_cursor = pass_cursor;
		parts->draggable = draggable;
		parts->pixel_decide = pixel_decide;
		parts->position_is_ratio = pos_for_rate;
		/* 1-based sound_names[1..3] -> xsystem4 sound_names[0..2] */
		for (int i = 0; i < PARTS_NR_STATES; i++) {
			if (parts->sound_names[i])
				free_string(parts->sound_names[i]);
			parts->sound_names[i] = sound_names[i + 1] ? sound_names[i + 1] : string_ref(&EMPTY_STRING);
			sound_names[i + 1] = NULL;
		}
		parts->on_cursor_sound = -1;
		parts->on_click_sound = -1;

		/* Attach active motions if any were present */
		int npos = min(m_pos_x.count, m_pos_y.count);
		for (int i = 0; i < npos; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_POS;
			m->begin.x = npe_float_to_int(m_pos_x.items[i].bf);
			m->begin.y = npe_float_to_int(m_pos_y.items[i].bf);
			m->end.x = npe_float_to_int(m_pos_x.items[i].ef);
			m->end.y = npe_float_to_int(m_pos_y.items[i].ef);
			m->begin_time = m_pos_x.items[i].begin_time;
			m->end_time = m_pos_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_alpha.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ALPHA;
			m->begin.i = m_alpha.items[i].bi;
			m->end.i = m_alpha.items[i].ei;
			m->begin_time = m_alpha.items[i].begin_time;
			m->end_time = m_alpha.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nadd = min(m_add_r.count, min(m_add_g.count, m_add_b.count));
		for (int i = 0; i < nadd; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ADD_COLOR;
			m->begin.color = (SDL_Color) { npe_clamp_u8(m_add_r.items[i].bi), npe_clamp_u8(m_add_g.items[i].bi), npe_clamp_u8(m_add_b.items[i].bi), 0 };
			m->end.color = (SDL_Color) { npe_clamp_u8(m_add_r.items[i].ei), npe_clamp_u8(m_add_g.items[i].ei), npe_clamp_u8(m_add_b.items[i].ei), 0 };
			m->begin_time = m_add_r.items[i].begin_time;
			m->end_time = m_add_r.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nmul = min(m_mul_r.count, min(m_mul_g.count, m_mul_b.count));
		for (int i = 0; i < nmul; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MUL_COLOR;
			m->begin.color = (SDL_Color) { npe_clamp_u8(m_mul_r.items[i].bi), npe_clamp_u8(m_mul_g.items[i].bi), npe_clamp_u8(m_mul_b.items[i].bi), 255 };
			m->end.color = (SDL_Color) { npe_clamp_u8(m_mul_r.items[i].ei), npe_clamp_u8(m_mul_g.items[i].ei), npe_clamp_u8(m_mul_b.items[i].ei), 255 };
			m->begin_time = m_mul_r.items[i].begin_time;
			m->end_time = m_mul_r.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nvib = min(m_vib_w.count, m_vib_h.count);
		for (int i = 0; i < nvib; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_VIBRATION_SIZE;
			m->begin.x = m_vib_w.items[i].bi;
			m->begin.y = m_vib_h.items[i].bi;
			m->end.x = m_vib_w.items[i].ei;
			m->end.y = m_vib_h.items[i].ei;
			m->begin_time = m_vib_w.items[i].begin_time;
			m->end_time = m_vib_w.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_mag_x.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MAG_X;
			m->begin.f = m_mag_x.items[i].bf;
			m->end.f = m_mag_x.items[i].ef;
			m->begin_time = m_mag_x.items[i].begin_time;
			m->end_time = m_mag_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_mag_y.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MAG_Y;
			m->begin.f = m_mag_y.items[i].bf;
			m->end.f = m_mag_y.items[i].ef;
			m->begin_time = m_mag_y.items[i].begin_time;
			m->end_time = m_mag_y.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_x.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_X;
			m->begin.f = m_rot_x.items[i].bf;
			m->end.f = m_rot_x.items[i].ef;
			m->begin_time = m_rot_x.items[i].begin_time;
			m->end_time = m_rot_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_y.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_Y;
			m->begin.f = m_rot_y.items[i].bf;
			m->end.f = m_rot_y.items[i].ef;
			m->begin_time = m_rot_y.items[i].begin_time;
			m->end_time = m_rot_y.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_z.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_Z;
			m->begin.f = m_rot_z.items[i].bf;
			m->end.f = m_rot_z.items[i].ef;
			m->begin_time = m_rot_z.items[i].begin_time;
			m->end_time = m_rot_z.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_cg.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_CG_NAME;
			m->cg_name = string_dup(m_cg.items[i].extra);
			m->begin.i = m_cg.items[i].bi;
			m->end.i = m_cg.items[i].ei;
			m->begin_time = m_cg.items[i].begin_time;
			m->end_time = m_cg.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nhg = min(m_hg_n.count, m_hg_d.count);
		for (int i = 0; i < nhg; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_HGAUGE_RATE;
			m->begin.f = m_hg_d.items[i].bf != 0.0f ? m_hg_n.items[i].bf / m_hg_d.items[i].bf : 0.0f;
			m->end.f = m_hg_d.items[i].ef != 0.0f ? m_hg_n.items[i].ef / m_hg_d.items[i].ef : 0.0f;
			m->begin_time = m_hg_n.items[i].begin_time;
			m->end_time = m_hg_n.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nvg = min(m_vg_n.count, m_vg_d.count);
		for (int i = 0; i < nvg; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_VGAUGE_RATE;
			m->begin.f = m_vg_d.items[i].bf != 0.0f ? m_vg_n.items[i].bf / m_vg_d.items[i].bf : 0.0f;
			m->end.f = m_vg_d.items[i].ef != 0.0f ? m_vg_n.items[i].ef / m_vg_d.items[i].ef : 0.0f;
			m->begin_time = m_vg_n.items[i].begin_time;
			m->end_time = m_vg_n.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_num.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_NUMERAL_NUMBER;
			m->begin.i = m_num.items[i].bi;
			m->end.i = m_num.items[i].ei;
			m->begin_time = m_num.items[i].begin_time;
			m->end_time = m_num.items[i].end_time;
			parts_add_motion(parts, m);
		}
	}

	for (int i = 0; i < 4; i++)
		if (sound_names[i]) free_string(sound_names[i]);
	npe_motion_vec_free(&m_pos_x); npe_motion_vec_free(&m_pos_y);
	npe_motion_vec_free(&m_alpha);
	npe_motion_vec_free(&m_add_r); npe_motion_vec_free(&m_add_g); npe_motion_vec_free(&m_add_b);
	npe_motion_vec_free(&m_mul_r); npe_motion_vec_free(&m_mul_g); npe_motion_vec_free(&m_mul_b);
	npe_motion_vec_free(&m_vib_w); npe_motion_vec_free(&m_vib_h);
	npe_motion_vec_free(&m_mag_x); npe_motion_vec_free(&m_mag_y);
	npe_motion_vec_free(&m_rot_x); npe_motion_vec_free(&m_rot_y); npe_motion_vec_free(&m_rot_z);
	npe_motion_vec_free(&m_cg);
	npe_motion_vec_free(&m_hg_n); npe_motion_vec_free(&m_hg_d);
	npe_motion_vec_free(&m_vg_n); npe_motion_vec_free(&m_vg_d);
	npe_motion_vec_free(&m_num);

	/* 2. Component type (0..10) */
	int32_t ctype = npe_read_i32(r);
	if (r->error)
		return false;
	if (apply)
		parts->component_type = (ctype == 8 || ctype == 10) ? 0 : ctype;

	switch (ctype) {
	case 0: /* CGUIButtonView */
	case 1: /* CGUICheckBoxView */ {
		int32_t w = npe_read_i32(r), h = npe_read_i32(r);
		bool r9_drag = false, r9_pix = false;
		if (r->version == 0)
			r9_drag = npe_read_bool(r);
		bool flag = npe_read_bool(r); /* enable (0) or checked (1) */
		if (r->version == 0 && ctype == 0)
			r9_pix = npe_read_bool(r);
		int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
		struct text_style ts;
		if (!npe_read_char_prop_bgr(r, &ts))
			return false;
		int32_t r9_hover_snd = -1, r9_click_snd = -1;
		if (r->version == 0) {
			r9_hover_snd = npe_read_i32(r);
			r9_click_snd = npe_read_i32(r);
		}
		struct string *cg_name = npe_read_cstr(r);
		struct string *flat_name = r->version >= 2 ? npe_read_cstr(r) : string_ref(&EMPTY_STRING);
		struct string *text = npe_read_cstr(r);
		int32_t text_origin = npe_read_i32(r);
		bool button_mode = ctype == 1 ? npe_read_bool(r) : false;
		int32_t char_space = npe_read_i32(r), line_space = npe_read_i32(r);
		if (r->error) {
			free_string(cg_name); free_string(flat_name); free_string(text);
			return false;
		}
		if (apply) {
			if (r->version == 0) {
				parts->draggable = r9_drag;
				parts->pixel_decide = r9_pix;
				parts->on_cursor_sound = r9_hover_snd > 0 ? r9_hover_snd : -1;
				parts->on_click_sound = r9_click_snd > 0 ? r9_click_snd : -1;
			}
			struct parts_widget *wg = parts->widget = xcalloc(1, sizeof(*wg));
			wg->enabled = ctype == 0 ? flag : true;
			wg->checked = ctype == 1 ? flag : false;
			wg->button_mode = button_mode;
			wg->width = w; wg->height = h;
			wg->color[0] = cr; wg->color[1] = cg; wg->color[2] = cb;
			wg->text_origin = text_origin;
			wg->cg_name = cg_name;
			wg->flat_name = flat_name;
			wg->text = text;
			parts_state_reset(&wg->label, PARTS_TEXT);
			ts.font_spacing = (float)char_space;
			wg->label.text.ts = ts;
			wg->label.text.line_space = line_space;
			for (int i = 0; i < 2; i++) {
				wg->override_cg[i] = string_ref(&EMPTY_STRING);
				wg->override_flat[i] = string_ref(&EMPTY_STRING);
			}
			parts_widget_rebuild(parts);
		} else {
			free_string(cg_name); free_string(flat_name); free_string(text);
		}
		break;
	}
	case 2: /* VScrollbar */
	case 3: /* HScrollbar */ {
		int32_t r9_hover_snd = -1, r9_click_snd = -1;
		if (r->version == 0) {
			r9_hover_snd = npe_read_i32(r);
			r9_click_snd = npe_read_i32(r);
		}
		int32_t w = npe_read_i32(r), h = npe_read_i32(r);
		int32_t before = npe_read_i32(r), after = npe_read_i32(r);
		int32_t total = npe_read_i32(r), view = npe_read_i32(r);
		int32_t scroll_pos = npe_read_i32(r);
		float scroll_rate = npe_read_f32(r);
		int32_t move_step = npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		struct string *flat_name = r->version >= 2 ? npe_read_cstr(r) : string_ref(&EMPTY_STRING);
		if (r->error) {
			free_string(cg_name); free_string(flat_name);
			return false;
		}
		if (apply) {
			if (r->version == 0) {
				parts->on_cursor_sound = r9_hover_snd > 0 ? r9_hover_snd : -1;
				parts->on_click_sound = r9_click_snd > 0 ? r9_click_snd : -1;
			}
			struct parts_scrollbar *s = parts->scrollbar = xcalloc(1, sizeof(*s));
			s->horizontal = (ctype == 3);
			s->width = w; s->height = h;
			s->before = before; s->after = after;
			s->total = total; s->view = view;
			s->pos = scroll_pos; s->rate = scroll_rate;
			s->step = move_step;
			s->hovered = s->pressed = -1;
			s->names[0][0] = cg_name;
			s->names[1][0] = flat_name;
			for (int res = 0; res < 2; res++)
				for (int p = 1; p < 5; p++)
					s->names[res][p] = string_ref(&EMPTY_STRING);
			parts_scrollbar_rebuild(parts);
		} else {
			free_string(cg_name); free_string(flat_name);
		}
		break;
	}
	case 4: /* CGUITextBoxView */
	case 7: /* CGUIMultiTextBoxView */ {
		(void)npe_read_i32(r); /* w */
		(void)npe_read_i32(r); /* h */
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		bool read_only = (r->version == 0 && ctype == 7) ? false : npe_read_bool(r);
		struct string *text = npe_read_cstr(r);
		int32_t max_len = npe_read_i32(r);
		int color_ints = (r->version == 0) ? 3 : 12;
		for (int i = 0; i < color_ints; i++) (void)npe_read_i32(r);
		if (ctype == 7) {
			(void)npe_read_i32(r); /* scroll_pos_x */
			(void)npe_read_i32(r); /* scroll_pos_y */
		}
		struct string *cg_name = npe_read_cstr(r);
		free_string(cg_name);
		(void)npe_read_i32(r); /* char_space */
		if (ctype == 7)
			(void)npe_read_i32(r); /* line_space */
		else if (r->version >= 5)
			(void)npe_read_bool(r); /* open_ime */
		if (r->error) {
			free_string(text);
			return false;
		}
		if (apply) {
			if (parts->text_box_text)
				free_string(parts->text_box_text);
			parts->text_box_text = text;
			parts->text_box_read_only = read_only;
			parts->text_box_max_length = max_len;
		} else {
			free_string(text);
		}
		break;
	}
	case 5: /* CGUIListBoxView */ {
		for (int i = 0; i < 5; i++) (void)npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		free_string(cg_name);
		(void)npe_read_i32(r); /* scroll_pos */
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		int32_t nitems = npe_read_i32(r);
		if (r->error || nitems < 0 || nitems > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			return false;
		}
		for (int32_t i = 0; i < nitems; i++) {
			struct string *it = npe_read_cstr(r);
			free_string(it);
			if (r->error) return false;
		}
		(void)npe_read_i32(r); /* select_index */
		(void)npe_read_i32(r); /* char_space */
		if (r->error) return false;
		break;
	}
	case 6: /* CGUIComboBoxView */ {
		for (int i = 0; i < 4; i++) (void)npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		struct string *text = npe_read_cstr(r);
		free_string(cg_name);
		free_string(text);
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		(void)npe_read_i32(r); /* char_space */
		if (r->error) return false;
		break;
	}
	case 8: /* CGUILayoutBoxView */ {
		int32_t layout_type = npe_read_i32(r);
		bool is_return = npe_read_bool(r);
		float return_size = 0.0f;
		bool return_for_rate = false;
		if (r->version >= 4) {
			return_size = npe_read_f32(r);
			return_for_rate = npe_read_bool(r);
		} else {
			return_size = (float)npe_read_i32(r);
		}
		int32_t align = npe_read_i32(r);
		int32_t pt = npe_read_i32(r), pb = npe_read_i32(r);
		int32_t pl = npe_read_i32(r), pr = npe_read_i32(r);
		if (r->error) return false;
		if (apply) {
			parts_state_reset(&parts->states[0], PARTS_LAYOUT_BOX);
			parts->states[0].layout_box.layout_type = layout_type;
			parts->states[0].layout_box.wrap = is_return;
			parts->states[0].layout_box.wrap_size = return_size;
			parts->states[0].layout_box.wrap_size_is_rate = return_for_rate;
			parts->states[0].layout_box.align = align;
			parts->states[0].layout_box.padding_top = pt;
			parts->states[0].layout_box.padding_bottom = pb;
			parts->states[0].layout_box.padding_left = pl;
			parts->states[0].layout_box.padding_right = pr;
		}
		break;
	}
	case 9: /* CGUIRadioButtonBoxView */ {
		int32_t nch = npe_read_i32(r);
		if (r->error || nch < 0 || nch > NATIVE_PE_MAX_COUNT
				|| (size_t)nch > (r->size - r->pos) / 4) {
			r->error = true;
			return false;
		}
		if (apply) {
			free(parts->radio_children);
			parts->nr_radio_children = nch;
			parts->radio_children = nch > 0 ? xmalloc((size_t)nch * sizeof(int)) : NULL;
			for (int32_t i = 0; i < nch; i++)
				parts->radio_children[i] = npe_read_i32(r);
		} else {
			r->pos += (size_t)nch * 4;
		}
		break;
	}
	case 10: /* CGUIPartsView (CLLParts) */ {
		(void)npe_read_bool(r); /* fallback_to_default_state */
		int32_t state_count = npe_read_i32(r);
		if (r->error || state_count < 0 || state_count > 16) {
			r->error = true;
			return false;
		}
		/* Native CLLParts uses 1-based state indexing: states[0] is an unused sentinel,
		 * states[1..3] map to xsystem4 parts->states[0..2] (DEFAULT / HOVERED / CLICKED). */
		for (int32_t i = 0; i < state_count; i++) {
			bool map_state = apply && i >= 1 && i <= PARTS_NR_STATES;
			struct parts_state *dst = map_state ? &parts->states[i - 1] : NULL;
			if (!npe_read_ll_sprite(r, parts, dst, map_state))
				return false;
		}
		if (r->version == 0) {
			/* Rance 09 CGUIPartsModel trailing fields:
			 *   5 bools (clickable, b6, pass_cursor, draggable, pixel_decide),
			 *   4 * i32 sound_numbers (1-based: [2]=on_cursor, [3]=on_click),
			 *   4 * i32 reset_timer. */
			bool r9_click = npe_read_bool(r);
			(void)npe_read_bool(r); /* b6 (always 1) */
			bool r9_pass = npe_read_bool(r);
			bool r9_drag = npe_read_bool(r);
			bool r9_pix = npe_read_bool(r);
			int32_t snd_no[4];
			for (int i = 0; i < 4; i++)
				snd_no[i] = npe_read_i32(r);
			for (int i = 0; i < 4; i++)
				(void)npe_read_i32(r); /* reset_timer */
			if (r->error)
				return false;
			if (apply) {
				parts->clickable = r9_click;
				parts->pass_cursor = r9_pass;
				parts->draggable = r9_drag;
				parts->pixel_decide = r9_pix;
				parts->on_cursor_sound = snd_no[2] > 0 ? snd_no[2] : -1;
				parts->on_click_sound = snd_no[3] > 0 ? snd_no[3] : -1;
			}
		}
		break;
	}
	default:
		r->error = true;
		return false;
	}

	if (apply && !r->error)
		parts_list_resort(parts);

	return !r->error;
}

static bool npe_skip_message_queue(struct native_pe_reader *r)
{
	int32_t cnt = npe_read_i32(r);
	if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < cnt; i++) {
		(void)npe_read_i32(r); /* parts_no */
		(void)npe_read_i32(r); /* delegate_index */
		(void)npe_read_i32(r); /* msg_type */
		int32_t nvars = npe_read_i32(r);
		if (r->error || nvars < 0 || nvars > 1024) {
			r->error = true;
			return false;
		}
		for (int32_t j = 0; j < nvars; j++) {
			int32_t vtype = npe_read_i32(r);
			if (r->error) return false;
			if (vtype == 1) (void)npe_read_i32(r);
			else if (vtype == 2) (void)npe_read_f32(r);
			else if (vtype == 3) (void)npe_read_bool(r);
			else if (vtype == 4) {
				struct string *s = npe_read_cstr(r);
				free_string(s);
			}
			if (r->error) return false;
		}
	}
	return true;
}

static bool npe_read_controller(struct native_pe_reader *r, int32_t *input_root_out, int32_t *ctrl_id_out)
{
	int32_t input_root = npe_read_i32(r);
	int32_t ctrl_id = npe_read_i32(r);
	(void)npe_read_bool(r); /* is_input_active */
	(void)npe_read_bool(r); /* prev_cursor_in_window */
	(void)npe_read_i32(r);  /* prev_mouse_x */
	(void)npe_read_i32(r);  /* prev_mouse_y */
	if (r->error)
		return false;
	if (input_root_out) *input_root_out = input_root;
	if (ctrl_id_out) *ctrl_id_out = ctrl_id;
	return true;
}

static uint8_t *npe_decompress_buffer(struct page *buf_page, size_t *uncomp_len_out)
{
	if (!buf_page || buf_page->type != ARRAY_PAGE || buf_page->array.rank != 1)
		return NULL;
	if (buf_page->a_type != AIN_ARRAY_INT
			&& (buf_page->a_type != AIN_ARRAY || buf_page->array.element_type.data != AIN_INT))
		return NULL;
	if (buf_page->nr_vars < 3 || buf_page->nr_vars > INT_MAX / 4)
		return NULL;

	uint32_t expected_len = (uint32_t)buf_page->values[0].i;
	if (expected_len < 16 || expected_len > NATIVE_PE_MAX_UNCOMP_SIZE)
		return NULL;
	/* Check zlib header magic byte (0x78) in second int32 */
	uint32_t w1 = (uint32_t)buf_page->values[1].i;
	if ((w1 & 0xffu) != 0x78u)
		return NULL;

	size_t comp_len = (size_t)(buf_page->nr_vars - 1) * 4;
	uint8_t *comp = malloc(comp_len);
	uint8_t *raw = malloc(expected_len);
	if (!comp || !raw) {
		free(comp);
		free(raw);
		return NULL;
	}
	for (int i = 1; i < buf_page->nr_vars; i++)
		LittleEndian_putDW(comp, (size_t)(i - 1) * 4, (uint32_t)buf_page->values[i].i);

	uLongf dest_len = (uLongf)expected_len;
	int zrc = uncompress(raw, &dest_len, comp, (uLong)comp_len);
	free(comp);
	if (zrc != Z_OK || dest_len != (uLongf)expected_len) {
		free(raw);
		return NULL;
	}

	*uncomp_len_out = expected_len;
	return raw;
}

static void npe_propagate_controller(struct parts *parts, int controller_no)
{
	if (!parts)
		return;
	parts->controller_no = controller_no;
	struct parts *child;
	PARTS_FOREACH_CHILD(child, parts)
		npe_propagate_controller(child, controller_no);
}

static bool npe_would_create_cycle(struct parts *parent, struct parts *child)
{
	for (struct parts *anc = parent; anc; anc = anc->parent) {
		if (anc == child)
			return true;
	}
	return false;
}

static bool npe_read_r9_controller_components(struct native_pe_reader *r, int ctrl_slot,
		bool apply, struct npe_child_list **child_lists, int *nr_child_lists, int *cap_child_lists)
{
	(void)npe_read_bool(r); /* is_input_active */
	(void)npe_read_bool(r); /* prev_cursor_in_window */
	(void)npe_read_i32(r);  /* prev_mouse_x */
	(void)npe_read_i32(r);  /* prev_mouse_y */
	int32_t slot_cnt = npe_read_i32(r);
	if (r->error || slot_cnt < 0 || slot_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)slot_cnt > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < slot_cnt; i++) {
		int32_t exists = npe_read_i32(r);
		if (r->error)
			return false;
		if (!exists)
			continue;
		int32_t pno = npe_read_i32(r);
		if (r->error)
			return false;
		struct npe_child_list cl = {0};
		if (!npe_read_single_part(r, pno, apply, apply ? &cl : NULL)) {
			free(cl.children);
			return false;
		}
		if (apply) {
			struct parts *p = parts_try_get(pno);
			if (p)
				p->controller_no = ctrl_slot;
			if (cl.count > 0) {
				if (*nr_child_lists >= *cap_child_lists) {
					int ncap = *cap_child_lists ? (*cap_child_lists * 2) : 64;
					*child_lists = xrealloc(*child_lists, (size_t)ncap * sizeof(**child_lists));
					*cap_child_lists = ncap;
				}
				(*child_lists)[(*nr_child_lists)++] = cl;
			} else {
				free(cl.children);
			}
		}
	}
	return !r->error;
}

static void npe_restore_sound_motions(const struct npe_motion_vec *m_sound, bool is_named,
		bool is_active, int32_t motion_time)
{
	if (!m_sound)
		return;
	for (int i = 0; i < m_sound->count; i++) {
		const struct npe_motion_item *it = &m_sound->items[i];
		/* Sounds at or before an active restored playback timestamp already fired before save. */
		if (is_active && motion_time > 0 && it->begin_time <= motion_time)
			continue;
		if (is_named) {
			if (it->bs && it->bs->size > 0)
				PE_AddMotionSound_name(it->bs, it->begin_time);
		} else {
			int32_t sno = it->bi > 0 ? it->bi : it->ei;
			if (sno > 0)
				PE_AddMotionSound(sno, it->begin_time);
		}
	}
}

static bool npe_parse_scene_pass(const uint8_t *raw, size_t raw_len, int version,
		bool movie_legacy_21b, bool apply)
{
	struct native_pe_reader r = {
		.data = raw,
		.size = raw_len,
		.pos = version == 0 ? 0 : 4, /* Rance 09 has no 4-byte version prefix */
		.version = version,
		.movie_legacy_21b = movie_legacy_21b,
		.error = false,
	};

	/* PartsScene::Load header */
	bool is_motion = npe_read_bool(&r);
	int32_t motion_time = npe_read_i32(&r);
	int32_t motion_end_time = npe_read_i32(&r);
	struct npe_motion_vec m_sound = {0};
	if (!npe_read_motion_list(&r, NPE_MVAL_INT, NULL)
			|| !npe_read_motion_list(&r, NPE_MVAL_INT, NULL)
			|| !npe_read_motion_list(&r, version >= 3 ? NPE_MVAL_SOUND : NPE_MVAL_INT,
					(apply && !parts_current->background) ? &m_sound : NULL)) {
		npe_motion_vec_free(&m_sound);
		return false;
	}
	if (version >= 7 && !npe_skip_i32_vec(&r)) {
		npe_motion_vec_free(&m_sound);
		return false;
	}
	if (!npe_skip_i32_vec(&r) || !npe_skip_i32_vec(&r)) {
		npe_motion_vec_free(&m_sound);
		return false;
	}

	/* CGUIControllerStack */
	struct string *click_miss = npe_read_sound_name(&r);
	if (r.error) {
		free_string(click_miss);
		npe_motion_vec_free(&m_sound);
		return false;
	}
	if (apply) {
		if (!parts_current->background) {
			PE_ReleaseMessage();
			parts_motion_restore_state(false, 0, -1);
		}
		parts_release_all();
		ctrl_stack.active = 0;
		if (!parts_current->background)
			PE_SetClickMissSoundName(click_miss);
	}
	free_string(click_miss);

	/* CAlphaClipperManager: count * (clipper_parts_no, refcount) */
	int32_t clipper_cnt = npe_read_i32(&r);
	if (r.error || clipper_cnt < 0 || clipper_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)clipper_cnt > (r.size - r.pos) / 8) {
		npe_motion_vec_free(&m_sound);
		return false;
	}
	r.pos += (size_t)clipper_cnt * 8;

	struct npe_child_list *child_lists = NULL;
	int nr_child_lists = 0;
	int cap_child_lists = 0;
	int32_t active_ctrl_id = 0;
	int32_t overlay_input_root = 0, overlay_id = 0;
	int32_t ctrl_cnt = 0;
	int32_t *ctrl_ids = NULL;
	int32_t *ctrl_input_roots = NULL;
	bool ok = true;

	if (version == 0) {
		/* Rance 09: each controller owns its own CGUIComponentList inline */
		active_ctrl_id = npe_read_i32(&r);
		overlay_id = npe_read_i32(&r);
		if (r.error)
			ok = false;
		if (ok) {
			ok = npe_read_r9_controller_components(&r, PARTS_CONTROLLER_SYSTEM_OVERLAY,
					apply, &child_lists, &nr_child_lists, &cap_child_lists);
		}
		if (ok) {
			ctrl_cnt = npe_read_i32(&r);
			if (r.error || ctrl_cnt <= 0 || ctrl_cnt > PARTS_CONTROLLER_STACK_MAX
					|| (size_t)ctrl_cnt > (r.size - r.pos) / 18)
				ok = false;
		}
		if (ok) {
			if (apply) {
				ctrl_ids = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
				ctrl_input_roots = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
			}
			for (int32_t i = 0; i < ctrl_cnt; i++) {
				int32_t cid = npe_read_i32(&r);
				if (r.error) { ok = false; break; }
				if (apply)
					ctrl_ids[i] = cid;
				if (!npe_read_r9_controller_components(&r, i,
						apply, &child_lists, &nr_child_lists, &cap_child_lists)) {
					ok = false;
					break;
				}
			}
		}
	} else {
		/* v1..v7: single scene-level CGUIComponentList followed by controller headers */
		int32_t slot_cnt = npe_read_i32(&r);
		if (r.error || slot_cnt < 0 || slot_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)slot_cnt > (r.size - r.pos) / 4)
			return false;

		if (apply && slot_cnt > 0) {
			cap_child_lists = slot_cnt;
			child_lists = xcalloc((size_t)cap_child_lists, sizeof(*child_lists));
		}

		for (int32_t i = 0; i < slot_cnt; i++) {
			int32_t exists = npe_read_i32(&r);
			if (r.error) { ok = false; break; }
			if (!exists)
				continue;
			int32_t pno = npe_read_i32(&r);
			if (r.error) { ok = false; break; }
			struct npe_child_list cl = {0};
			if (!npe_read_single_part(&r, pno, apply, apply ? &cl : NULL)) {
				free(cl.children);
				ok = false;
				break;
			}
			if (apply && cl.count > 0)
				child_lists[nr_child_lists++] = cl;
			else
				free(cl.children);
		}

		if (ok) {
			active_ctrl_id = npe_read_i32(&r);
			ok = !r.error && npe_read_controller(&r, &overlay_input_root, &overlay_id);
		}
		if (ok) {
			ctrl_cnt = npe_read_i32(&r);
			if (r.error || ctrl_cnt <= 0 || ctrl_cnt > PARTS_CONTROLLER_STACK_MAX
					|| (size_t)ctrl_cnt > (r.size - r.pos) / 18)
				ok = false;
		}
		if (ok) {
			if (apply) {
				ctrl_ids = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
				ctrl_input_roots = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
			}
			for (int32_t i = 0; i < ctrl_cnt; i++) {
				int32_t ir = 0, cid = 0;
				if (!npe_read_controller(&r, &ir, &cid)) {
					ok = false;
					break;
				}
				if (apply) {
					ctrl_input_roots[i] = ir;
					ctrl_ids[i] = cid;
				}
			}
		}
	}

	/* CGUIMessageList */
	if (ok)
		ok = npe_skip_message_queue(&r);
	if (ok && version >= 6)
		ok = npe_skip_message_queue(&r);

	/* CActivityDataList */
	struct string **act_names = NULL;
	int32_t nr_act_names = 0;
	if (ok) {
		int32_t act_cnt = npe_read_i32(&r);
		if (r.error || act_cnt < 0 || act_cnt > NATIVE_PE_MAX_COUNT) {
			ok = false;
		} else {
			if (apply && !parts_current->background && act_cnt > 0)
				act_names = xcalloc((size_t)act_cnt, sizeof(*act_names));
			for (int32_t i = 0; i < act_cnt; i++) {
				struct string *aname = npe_read_cstr(&r);
				if (r.error) {
					free_string(aname);
					ok = false;
					break;
				}
				if (act_names)
					act_names[nr_act_names++] = aname;
				else
					free_string(aname);
			}
		}
	}

	if (ok && r.pos != r.size)
		ok = false;

	if (ok && apply) {
		/* Configure controller stack */
		ctrl_stack.nr_controllers = ctrl_cnt;
		ctrl_stack.overlay_id = overlay_id;
		ctrl_stack.overlay_input_root = overlay_input_root;
		ctrl_stack.active = ctrl_cnt - 1;
		for (int32_t i = 0; i < ctrl_cnt; i++) {
			ctrl_stack.ids[i] = ctrl_ids[i];
			ctrl_stack.input_roots[i] = ctrl_input_roots ? ctrl_input_roots[i] : 0;
			if (ctrl_ids[i] == active_ctrl_id)
				ctrl_stack.active = i;
		}
		if (active_ctrl_id == overlay_id)
			ctrl_stack.active = PARTS_CONTROLLER_SYSTEM_OVERLAY;

		/* Build ordered parent->child hierarchy */
		for (int i = 0; i < nr_child_lists; i++) {
			struct parts *parent = parts_try_get(child_lists[i].parent_no);
			if (!parent)
				continue;
			for (int j = 0; j < child_lists[i].count; j++) {
				struct parts *child = parts_try_get(child_lists[i].children[j]);
				if (!child || child->parent || npe_would_create_cycle(parent, child))
					continue;
				child->parent = parent;
				TAILQ_INSERT_TAIL(&parent->children, child, child_list_entry);
				child->pending_parent = -1;
			}
		}
		struct parts *parts;
		PARTS_LIST_FOREACH(parts) {
			if (!parts->parent && parts->pending_parent > 0) {
				struct parts *parent = parts_try_get(parts->pending_parent);
				if (parent && !npe_would_create_cycle(parent, parts)) {
					parts->parent = parent;
					TAILQ_INSERT_TAIL(&parent->children, parts, child_list_entry);
				}
			}
			parts->pending_parent = -1;
			if (parts->linked_to > 0) {
				struct parts *target = parts_try_get(parts->linked_to);
				if (target)
					target->linked_from = parts->no;
			}
		}

		/* Propagate controller ownership from controller roots and input roots (v1..v7) */
		if (version >= 1) {
			npe_propagate_controller(parts_try_get(overlay_id), PARTS_CONTROLLER_SYSTEM_OVERLAY);
			npe_propagate_controller(parts_try_get(overlay_input_root), PARTS_CONTROLLER_SYSTEM_OVERLAY);
			for (int32_t i = 0; i < ctrl_cnt; i++) {
				npe_propagate_controller(parts_try_get(ctrl_ids[i]), i);
				npe_propagate_controller(parts_try_get(ctrl_input_roots[i]), i);
			}
		}

		/* Mark dirty & recalculate hitboxes; PE_UpdateComponent updates global transforms & Z-order */
		PARTS_LIST_FOREACH(parts) {
			parts_component_dirty(parts);
			parts_recalculate_hitbox(parts);
		}
		PE_UpdateComponent(0);
		if (parts_v2) {
			parts_render_gen++;
			PARTS_LIST_FOREACH(parts) {
				parts_world_matrix(parts, parts->committed_matrix);
			}
		}
		if (!parts_current->background) {
			parts_motion_restore_state(is_motion, motion_time, motion_end_time);
			npe_restore_sound_motions(&m_sound, version >= 3, is_motion, motion_time);
			parts_activities_reconcile_legacy();
			for (int32_t i = 0; i < nr_act_names; i++) {
				if (act_names[i] && act_names[i]->size > 0)
					parts_activity_recover_legacy_named(act_names[i]);
			}
			parts_input_load_legacy_state();
		}
		parts_engine_clean();
	}

	if (act_names) {
		for (int32_t i = 0; i < nr_act_names; i++)
			free_string(act_names[i]);
		free(act_names);
	}
	npe_motion_vec_free(&m_sound);
	if (child_lists) {
		for (int i = 0; i < nr_child_lists; i++)
			free(child_lists[i].children);
		free(child_lists);
	}
	free(ctrl_ids);
	free(ctrl_input_roots);
	return ok;
}

/* ============================================================================
 * Native PC Rance Quest (GoatGUIEngine) uncompressed "GES\0" v0 loader
 * ============================================================================ */

static bool goat_read_motion_list(struct iarray_reader *r, bool is_float, struct npe_motion_vec *out)
{
	int32_t cnt = iarray_read(r);
	if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < cnt; i++) {
		struct string *name = iarray_read_string(r);
		free_string(name);
		struct npe_motion_item item = {0};
		if (is_float) {
			item.bf = iarray_read_float(r);
			item.ef = iarray_read_float(r);
		} else {
			item.bi = iarray_read(r);
			item.ei = iarray_read(r);
		}
		item.begin_time = iarray_read(r);
		item.end_time = iarray_read(r);
		if (r->error)
			return false;
		if (out)
			npe_motion_vec_push(out, item);
	}
	return true;
}

static bool goat_read_text_deco_bgr(struct iarray_reader *r, struct text_style *ts,
		int *char_space_out, int *line_space_out)
{
	int32_t face = iarray_read(r);
	int32_t size = iarray_read(r);
	int32_t b = iarray_read(r);
	int32_t g = iarray_read(r);
	int32_t red = iarray_read(r);
	float bold = iarray_read_float(r);
	float edge = iarray_read_float(r);
	int32_t eb = iarray_read(r);
	int32_t eg = iarray_read(r);
	int32_t er = iarray_read(r);
	int32_t cs = iarray_read(r);
	int32_t ls = iarray_read(r);
	if (r->error)
		return false;
	if (ts) {
		memset(ts, 0, sizeof(*ts));
		ts->face = (unsigned)max(0, face);
		ts->size = (float)size;
		ts->bold_width = isfinite(bold) ? bold : 0.0f;
		ts->weight = (isfinite(bold) && bold > 0.0f)
			? (unsigned)(min(bold, 1000.0f) * 1000.0f) : 0u;
		ts->color = (SDL_Color) { npe_clamp_u8(red), npe_clamp_u8(g), npe_clamp_u8(b), 255 };
		ts->edge_color = (SDL_Color) { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 };
		text_style_set_edge_width(ts, edge);
		ts->scale_x = 1.0f;
		ts->space_scale_x = 1.0f;
		ts->font_spacing = (float)cs;
	}
	if (char_space_out) *char_space_out = cs;
	if (line_space_out) *line_space_out = ls;
	return true;
}

static bool goat_read_sprite(struct iarray_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t stype = iarray_read(r);
	if (r->error)
		return false;
	switch (stype) {
	case 1: /* CCGSprite */ {
		struct string *cg = iarray_read_string(r);
		int32_t deform = iarray_read(r);
		if (r->error) { free_string(cg); return false; }
		if (apply) {
			if (cg->size > 0) {
				parts_state_reset(state, PARTS_CG);
				parts->sprite_deform = deform;
				parts_cg_set(parts, &state->cg, cg);
			} else {
				parts_state_reset(state, PARTS_UNINITIALIZED);
			}
		}
		free_string(cg);
		return true;
	}
	case 2: /* CLoopCGSprite */ {
		struct string *cg = iarray_read_string(r);
		int32_t start_no = iarray_read(r);
		int32_t nr_frames = iarray_read(r);
		int32_t frame_time = iarray_read(r);
		if (r->error) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_ANIMATION);
			if (cg->size > 0)
				parts_animation_set_cg(parts, &state->anim, cg, start_no, nr_frames, frame_time);
		}
		free_string(cg);
		return true;
	}
	case 3: /* CTextSprite */ {
		struct text_style def_ts;
		int def_cs = 0, def_ls = 0;
		if (!goat_read_text_deco_bgr(r, &def_ts, &def_cs, &def_ls))
			return false;
		int32_t nseg = iarray_read(r);
		if (r->error || nseg < 0 || nseg > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			return false;
		}
		if (apply)
			parts_state_reset(state, PARTS_TEXT);
		for (int32_t i = 0; i < nseg; i++) {
			struct text_style seg_ts;
			int seg_cs = 0, seg_ls = 0;
			if (!goat_read_text_deco_bgr(r, &seg_ts, &seg_cs, &seg_ls))
				return false;
			struct string *txt = iarray_read_string(r);
			if (r->error) { free_string(txt); return false; }
			if (apply && txt->size > 0) {
				state->text.ts = seg_ts;
				state->text.line_space = seg_ls;
				parts_text_append(parts, &state->text, txt);
			}
			free_string(txt);
		}
		if (apply) {
			state->text.ts = def_ts;
			state->text.line_space = def_ls;
		}
		return true;
	}
	case 4: /* CHGaugeSprite */
	case 5: /* CVGaugeSprite */ {
		struct string *cg = iarray_read_string(r);
		float num = iarray_read_float(r);
		float den = iarray_read_float(r);
		if (r->error) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, stype == 4 ? PARTS_HGAUGE : PARTS_VGAUGE);
			if (cg->size > 0)
				parts_gauge_set_cg(parts, &state->gauge, cg);
			state->gauge.numerator = num;
			state->gauge.denominator = den;
			float rate = den != 0.0f ? num / den : 0.0f;
			if (stype == 4)
				parts_hgauge_set_rate(parts, &state->gauge, rate);
			else
				parts_vgauge_set_rate(parts, &state->gauge, rate);
		}
		free_string(cg);
		return true;
	}
	case 6: /* CNumeralSprite */ {
		struct string *cg = iarray_read_string(r);
		int32_t mode = iarray_read(r);
		int32_t wcnt = iarray_read(r);
		if (r->error || mode < 0 || mode > 2 || wcnt < 0 || wcnt > 1024) {
			free_string(cg);
			r->error = true;
			return false;
		}
		int widths[12] = {0};
		for (int32_t i = 0; i < wcnt; i++) {
			int32_t w = iarray_read(r);
			if (i < 12) widths[i] = w;
		}
		int32_t number = iarray_read(r);
		bool show_comma = iarray_read(r) != 0;
		int32_t space = iarray_read(r);
		if (r->error) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_NUMERAL);
			struct parts_numeral *n = &state->num;
			n->show_type = mode;
			n->show_comma = show_comma;
			n->space = space;
			if (n->cg_name)
				free_string(n->cg_name);
			n->cg_name = string_dup(cg);
			if (mode == 1 && cg->size > 0) {
				n->font_no = parts_load_numeral_font_combined_by_name(cg, widths);
			} else if (mode == 0 && cg->size > 0) {
				n->font_no = parts_load_numeral_font_separate_string(cg);
			} else {
				n->font_no = -1;
			}
			parts_numeral_set_number(parts, n, number);
		}
		free_string(cg);
		return true;
	}
	case 7: /* CRectangleDetectionSprite */ {
		int32_t w = iarray_read(r);
		int32_t h = iarray_read(r);
		if (r->error) return false;
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = false;
			state->rect.is_cg_detection = false;
			parts_set_dims(parts, &state->rect.common, w, h);
		}
		return true;
	}
	case 8: /* CFlashSprite */ {
		struct string *fname = iarray_read_string(r);
		if (r->error) { free_string(fname); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_FLASH);
			if (fname->size > 0)
				parts_flash_load(parts, &state->flash, fname);
		}
		free_string(fname);
		return true;
	}
	case 9: /* CConstructionSprite (ops 0..8) */ {
		int32_t op_cnt = iarray_read(r);
		if (r->error || op_cnt < 0 || op_cnt > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			return false;
		}
		struct parts_construction_process *cproc = NULL;
		if (apply) {
			parts_state_reset(state, PARTS_CONSTRUCTION_PROCESS);
			cproc = &state->cproc;
		}
		for (int32_t i = 0; i < op_cnt; i++) {
			int32_t op_id = iarray_read(r);
			if (r->error) return false;
			struct parts_cp_op *op = apply ? xcalloc(1, sizeof(*op)) : NULL;
			switch (op_id) {
			case 0: /* Create */
			case 1: /* CreatePixelOnly */ {
				int32_t w = iarray_read(r), h = iarray_read(r);
				if (op) {
					op->type = op_id == 0 ? PARTS_CP_CREATE : PARTS_CP_CREATE_PIXEL_ONLY;
					op->create.w = w; op->create.h = h;
				}
				break;
			}
			case 2: /* Fill */
			case 8: /* DrawRect */ {
				int32_t x = iarray_read(r), y = iarray_read(r), w = iarray_read(r), h = iarray_read(r);
				int32_t cr = iarray_read(r), cg_c = iarray_read(r), cb = iarray_read(r);
				if (op) {
					op->type = op_id == 2 ? PARTS_CP_FILL : PARTS_CP_DRAW_RECT;
					op->fill = (struct parts_cp_fill){ .x = x, .y = y, .w = w, .h = h, .r = cr, .g = cg_c, .b = cb, .a = 255 };
				}
				break;
			}
			case 3: /* FillAlphaColor */
			case 5: /* FillWithAlpha */ {
				int32_t x = iarray_read(r), y = iarray_read(r), w = iarray_read(r), h = iarray_read(r);
				int32_t cr = iarray_read(r), cg_c = iarray_read(r), cb = iarray_read(r), ca = iarray_read(r);
				if (op) {
					op->type = op_id == 3 ? PARTS_CP_FILL_ALPHA_COLOR : PARTS_CP_FILL_WITH_ALPHA;
					op->fill = (struct parts_cp_fill){ .x = x, .y = y, .w = w, .h = h, .r = cr, .g = cg_c, .b = cb, .a = ca };
				}
				break;
			}
			case 4: /* FillAMap */ {
				int32_t x = iarray_read(r), y = iarray_read(r), w = iarray_read(r), h = iarray_read(r), ca = iarray_read(r);
				if (op) {
					op->type = PARTS_CP_FILL_AMAP;
					op->fill = (struct parts_cp_fill){ .x = x, .y = y, .w = w, .h = h, .a = ca };
				}
				break;
			}
			case 6: /* DrawText */ {
				int32_t x = iarray_read(r), y = iarray_read(r);
				struct string *txt = iarray_read_string(r);
				int32_t face = iarray_read(r), size = iarray_read(r);
				int32_t cr = iarray_read(r), cg_c = iarray_read(r), cb = iarray_read(r);
				float bold = iarray_read_float(r);
				int32_t er = iarray_read(r), eg = iarray_read(r), eb = iarray_read(r);
				float edge = iarray_read_float(r);
				int32_t cs = iarray_read(r), ls = iarray_read(r);
				if (op) {
					op->type = PARTS_CP_DRAW_TEXT;
					op->text = (struct parts_cp_text){
						.text = txt, .x = x, .y = y, .line_space = ls,
						.style = {
							.face = (unsigned)max(0, face), .size = (float)size,
							.bold_width = isfinite(bold) ? bold : 0.0f,
							.edge_left = edge, .edge_up = edge, .edge_right = edge, .edge_down = edge,
							.color = { npe_clamp_u8(cr), npe_clamp_u8(cg_c), npe_clamp_u8(cb), 255 },
							.edge_color = { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 },
							.scale_x = 1.0f, .space_scale_x = 1.0f, .font_spacing = (float)cs,
						}
					};
				} else {
					free_string(txt);
				}
				break;
			}
			case 7: /* FillGradationHorizon */ {
				int32_t x = iarray_read(r), y = iarray_read(r), w = iarray_read(r), h = iarray_read(r);
				int32_t r1 = iarray_read(r), g1 = iarray_read(r), b1 = iarray_read(r);
				int32_t r2 = iarray_read(r), g2 = iarray_read(r), b2 = iarray_read(r);
				if (op) {
					op->type = PARTS_CP_FILL_GRADATION_HORIZON;
					op->fill = (struct parts_cp_fill){ .x = x, .y = y, .w = w, .h = h, .r = r1, .g = g1, .b = b1, .a = 255, .r2 = r2, .g2 = g2, .b2 = b2, .a2 = 255 };
				}
				break;
			}
			default:
				free(op);
				r->error = true;
				return false;
			}
			if (r->error) {
				if (op) { npe_cp_op_free(op); free(op); }
				return false;
			}
			if (op)
				parts_add_cp_op(cproc, op);
		}
		if (apply && cproc)
			parts_build_construction_process(parts, cproc);
		return true;
	}
	default:
		r->error = true;
		return false;
	}
}

static bool goat_parse_scene_pass(struct page *buffer, bool apply)
{
	struct iarray_reader r;
	if (!iarray_init_reader(&r, buffer, "GES"))
		return false;
	if (iarray_read(&r) != 0 || r.error)
		return false;
	int32_t motion_time = iarray_read(&r);
	int32_t motion_end_time = iarray_read(&r);
	if (!goat_read_motion_list(&r, false, NULL) || !goat_read_motion_list(&r, false, NULL))
		return false;

	int32_t mw_cnt = iarray_read(&r);
	if (r.error || mw_cnt < 0 || mw_cnt > NATIVE_PE_MAX_COUNT)
		return false;
	for (int32_t i = 0; i < mw_cnt; i++) {
		(void)iarray_read(&r); (void)iarray_read(&r); (void)iarray_read(&r);
		if (r.error) return false;
	}

	if (apply) {
		if (!parts_current->background) {
			PE_ReleaseMessage();
			parts_motion_restore_state(false, 0, -1);
		}
		parts_release_all();
	}

	int32_t has_parts_list = iarray_read(&r);
	if (r.error)
		return false;
	if (has_parts_list) {
		int32_t parts_cnt = iarray_read(&r);
		if (r.error || parts_cnt < 0 || parts_cnt > NATIVE_PE_MAX_COUNT)
			return false;
		for (int32_t pi = 0; pi < parts_cnt; pi++) {
			int32_t parts_no = iarray_read(&r);
			int32_t px = iarray_read(&r), py = iarray_read(&r), pz = iarray_read(&r);
			bool show = iarray_read(&r) != 0;
			int32_t alpha = iarray_read(&r);
			int32_t ar = iarray_read(&r), ag = iarray_read(&r), ab = iarray_read(&r);
			int32_t mr = iarray_read(&r), mg = iarray_read(&r), mb = iarray_read(&r);
			int32_t draw_filter = iarray_read(&r);
			int32_t origin_mode = iarray_read(&r);
			bool clickable = iarray_read(&r) != 0;
			int32_t parent_no = iarray_read(&r);
			(void)iarray_read(&r); /* group_no */
			int32_t on_cursor_link = iarray_read(&r);
			bool msg_win = iarray_read(&r) != 0;
			if (r.error) return false;

			/* 16 motion lists: 9 Int, 5 Float, 2 Int */
			struct npe_motion_vec mx = {0}, my = {0}, ma = {0}, mcg = {0};
			struct npe_motion_vec mhgn = {0}, mhgd = {0}, mvgn = {0}, mvgd = {0}, mnum = {0};
			struct npe_motion_vec mmx = {0}, mmy = {0}, mrx = {0}, mry = {0}, mrz = {0};
			struct npe_motion_vec mvw = {0}, mvh = {0};
			bool mok = goat_read_motion_list(&r, false, apply ? &mx : NULL)
				&& goat_read_motion_list(&r, false, apply ? &my : NULL)
				&& goat_read_motion_list(&r, false, apply ? &ma : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mcg : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mhgn : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mhgd : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mvgn : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mvgd : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mnum : NULL)
				&& goat_read_motion_list(&r, true, apply ? &mmx : NULL)
				&& goat_read_motion_list(&r, true, apply ? &mmy : NULL)
				&& goat_read_motion_list(&r, true, apply ? &mrx : NULL)
				&& goat_read_motion_list(&r, true, apply ? &mry : NULL)
				&& goat_read_motion_list(&r, true, apply ? &mrz : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mvw : NULL)
				&& goat_read_motion_list(&r, false, apply ? &mvh : NULL);

			int32_t vib_x = iarray_read(&r), vib_y = iarray_read(&r);
			int32_t hover_snd = iarray_read(&r), click_snd = iarray_read(&r);
			float mag_x = iarray_read_float(&r), mag_y = iarray_read_float(&r);
			float rot_x = iarray_read_float(&r), rot_y = iarray_read_float(&r), rot_z = iarray_read_float(&r);
			(void)iarray_read(&r); (void)iarray_read(&r); /* proj w, h */
			(void)iarray_read_float(&r); (void)iarray_read_float(&r); (void)iarray_read_float(&r); /* near, far, fov */
			bool pixel_decide = iarray_read(&r) != 0;
			int32_t sprite_cnt = iarray_read(&r);

			if (!mok || r.error || sprite_cnt < 0 || sprite_cnt > 16) {
				npe_motion_vec_free(&mx); npe_motion_vec_free(&my); npe_motion_vec_free(&ma);
				npe_motion_vec_free(&mcg); npe_motion_vec_free(&mhgn); npe_motion_vec_free(&mhgd);
				npe_motion_vec_free(&mvgn); npe_motion_vec_free(&mvgd); npe_motion_vec_free(&mnum);
				npe_motion_vec_free(&mmx); npe_motion_vec_free(&mmy); npe_motion_vec_free(&mrx);
				npe_motion_vec_free(&mry); npe_motion_vec_free(&mrz); npe_motion_vec_free(&mvw);
				npe_motion_vec_free(&mvh);
				return false;
			}

			struct parts *parts = NULL;
			if (apply) {
				parts = parts_get(parts_no);
				parts->state = PARTS_STATE_DEFAULT;
				parts->local.pos = (SDL_FPoint){ (float)(px + vib_x), (float)(py + vib_y) };
				parts->local.z = pz;
				parts->local.show = show;
				parts->local.alpha = npe_clamp_u8(alpha);
				parts->local.add_color = (SDL_Color){ npe_clamp_u8(ar), npe_clamp_u8(ag), npe_clamp_u8(ab), 0 };
				parts->local.multiply_color = (SDL_Color){ npe_clamp_u8(mr), npe_clamp_u8(mg), npe_clamp_u8(mb), 255 };
				parts->draw_filter = draw_filter;
				parts->origin_mode = origin_mode;
				parts->clickable = clickable;
				parts->pending_parent = parent_no > 0 ? parent_no : -1;
				parts->linked_to = on_cursor_link > 0 ? on_cursor_link : -1;
				parts->message_window = msg_win;
				parts->on_cursor_sound = hover_snd > 0 ? hover_snd : -1;
				parts->on_click_sound = click_snd > 0 ? click_snd : -1;
				parts->local.scale.x = isfinite(mag_x) ? mag_x : 1.0f;
				parts->local.scale.y = isfinite(mag_y) ? mag_y : 1.0f;
				parts->local.rotation.x = isfinite(rot_x) ? rot_x : 0.0f;
				parts->local.rotation.y = isfinite(rot_y) ? rot_y : 0.0f;
				parts->local.rotation.z = isfinite(rot_z) ? rot_z : 0.0f;
				parts->global = parts->local;
				parts->pixel_decide = pixel_decide;
				int npos = min(mx.count, my.count);
				for (int i = 0; i < npos; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_POS;
					m->begin.x = mx.items[i].bi; m->begin.y = my.items[i].bi;
					m->end.x = mx.items[i].ei; m->end.y = my.items[i].ei;
					m->begin_time = mx.items[i].begin_time; m->end_time = mx.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < ma.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_ALPHA;
					m->begin.i = ma.items[i].bi; m->end.i = ma.items[i].ei;
					m->begin_time = ma.items[i].begin_time; m->end_time = ma.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < mmx.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_MAG_X;
					m->begin.f = mmx.items[i].bf; m->end.f = mmx.items[i].ef;
					m->begin_time = mmx.items[i].begin_time; m->end_time = mmx.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < mmy.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_MAG_Y;
					m->begin.f = mmy.items[i].bf; m->end.f = mmy.items[i].ef;
					m->begin_time = mmy.items[i].begin_time; m->end_time = mmy.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < mrx.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_ROTATE_X;
					m->begin.f = mrx.items[i].bf; m->end.f = mrx.items[i].ef;
					m->begin_time = mrx.items[i].begin_time; m->end_time = mrx.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < mry.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_ROTATE_Y;
					m->begin.f = mry.items[i].bf; m->end.f = mry.items[i].ef;
					m->begin_time = mry.items[i].begin_time; m->end_time = mry.items[i].end_time;
					parts_add_motion(parts, m);
				}
				for (int i = 0; i < mrz.count; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_ROTATE_Z;
					m->begin.f = mrz.items[i].bf; m->end.f = mrz.items[i].ef;
					m->begin_time = mrz.items[i].begin_time; m->end_time = mrz.items[i].end_time;
					parts_add_motion(parts, m);
				}
				int nvib = min(mvw.count, mvh.count);
				for (int i = 0; i < nvib; i++) {
					struct parts_motion *m = xcalloc(1, sizeof(*m));
					m->type = PARTS_MOTION_VIBRATION_SIZE;
					m->begin.x = mvw.items[i].bi; m->begin.y = mvh.items[i].bi;
					m->end.x = mvw.items[i].ei; m->end.y = mvh.items[i].ei;
					m->begin_time = mvw.items[i].begin_time; m->end_time = mvw.items[i].end_time;
					parts_add_motion(parts, m);
				}
			}
			npe_motion_vec_free(&mx); npe_motion_vec_free(&my); npe_motion_vec_free(&ma);
			npe_motion_vec_free(&mcg); npe_motion_vec_free(&mhgn); npe_motion_vec_free(&mhgd);
			npe_motion_vec_free(&mvgn); npe_motion_vec_free(&mvgd); npe_motion_vec_free(&mnum);
			npe_motion_vec_free(&mmx); npe_motion_vec_free(&mmy); npe_motion_vec_free(&mrx);
			npe_motion_vec_free(&mry); npe_motion_vec_free(&mrz); npe_motion_vec_free(&mvw);
			npe_motion_vec_free(&mvh);

			for (int32_t si = 0; si < sprite_cnt; si++) {
				bool has_sp = iarray_read(&r) != 0;
				if (r.error) return false;
				if (!has_sp) continue;
				int dst_idx = (sprite_cnt >= 4) ? (si - 1) : si;
				bool map_state = apply && dst_idx >= 0 && dst_idx < PARTS_NR_STATES;
				struct parts_state *dst = map_state ? &parts->states[dst_idx] : NULL;
				if (!goat_read_sprite(&r, parts, dst, map_state))
					return false;
			}
			int32_t alpha_clipper = iarray_read(&r);
			if (r.error) return false;
			if (apply) {
				parts->alpha_clipper_parts_no = alpha_clipper > 0 ? alpha_clipper : 0;
				parts_list_resort(parts);
			}
		}
	}

	if (!iarray_end(&r) || r.error)
		return false;

	if (apply) {
		struct parts *parts;
		PARTS_LIST_FOREACH(parts) {
			if (!parts->parent && parts->pending_parent > 0) {
				struct parts *parent = parts_try_get(parts->pending_parent);
				if (parent && !npe_would_create_cycle(parent, parts)) {
					parts->parent = parent;
					TAILQ_INSERT_TAIL(&parent->children, parts, child_list_entry);
				}
			}
			parts->pending_parent = -1;
			if (parts->linked_to > 0) {
				struct parts *target = parts_try_get(parts->linked_to);
				if (target) target->linked_from = parts->no;
			}
			parts_component_dirty(parts);
			parts_recalculate_hitbox(parts);
		}
		PE_UpdateComponent(0);
		if (!parts_current->background) {
			bool active = motion_end_time > 0 && motion_time < motion_end_time;
			parts_motion_restore_state(active, motion_time, motion_end_time);
			parts_activities_reconcile_legacy();
			parts_input_load_legacy_state();
		}
		parts_engine_clean();
	}
	return true;
}

static bool load_native_goat_scene(struct page *buffer)
{
	if (!buffer || buffer->type != ARRAY_PAGE || buffer->array.rank != 1 || buffer->nr_vars < 6)
		return false;
	if (buffer->values[0].i != 'G' || buffer->values[1].i != 'E' ||
	    buffer->values[2].i != 'S' || buffer->values[3].i != 0 || buffer->values[4].i != 0)
		return false;
	if (!goat_parse_scene_pass(buffer, false))
		return false;
	return goat_parse_scene_pass(buffer, true);
}

/* ============================================================================
 * Native PC Rance 01 (GUIEngine) unversioned zlib binary loader
 * ============================================================================ */

static bool r1_read_motion_list(struct native_pe_reader *r, bool is_float, struct npe_motion_vec *out)
{
	int32_t cnt = npe_read_i32(r);
	if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < cnt; i++) {
		struct string *s1 = npe_read_cstr(r);
		struct string *s2 = npe_read_cstr(r);
		free_string(s1);
		free_string(s2);
		struct npe_motion_item item = {0};
		if (is_float) {
			item.bf = npe_read_f32(r);
			item.ef = npe_read_f32(r);
		} else {
			item.bi = npe_read_i32(r);
			item.ei = npe_read_i32(r);
		}
		item.begin_time = npe_read_i32(r);
		item.end_time = npe_read_i32(r);
		if (r->error)
			return false;
		if (out)
			npe_motion_vec_push(out, item);
	}
	return true;
}

static bool r1_read_sprite(struct native_pe_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t stype = npe_read_i32(r);
	if (r->error)
		return false;
	switch (stype) {
	case 0:
	case 1: /* CCGSprite */ {
		struct string *cg = npe_read_cstr(r);
		int32_t deform = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(cg); return false; }
		if (apply) {
			if (cg->size > 0) {
				parts_state_reset(state, PARTS_CG);
				parts->sprite_deform = deform;
				parts_cg_set(parts, &state->cg, cg);
				npe_apply_surface_area(parts, &state->cg.common, area);
			} else {
				parts_state_reset(state, PARTS_UNINITIALIZED);
				npe_apply_surface_area(parts, &state->common, area);
			}
		}
		free_string(cg);
		return true;
	}
	case 2: /* CLoopCGSprite */ {
		struct string *cg = npe_read_cstr(r);
		int32_t start_no = npe_read_i32(r), nr_frames = npe_read_i32(r), frame_time = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_ANIMATION);
			if (cg->size > 0)
				parts_animation_set_cg(parts, &state->anim, cg, start_no, nr_frames, frame_time);
			npe_apply_surface_area(parts, &state->anim.common, area);
		}
		free_string(cg);
		return true;
	}
	case 3: /* CTextSprite (byte-identical to Rance 09 CTextSprite) */ {
		struct text_style def_ts;
		int def_cs = 0, def_ls = 0;
		if (!npe_read_text_deco_bgr(r, &def_ts, &def_cs, &def_ls))
			return false;
		bool count_return = npe_read_bool(r);
		int32_t nseg = npe_read_i32(r);
		if (r->error || nseg < 0 || nseg > NATIVE_PE_MAX_COUNT
				|| (size_t)nseg > (r->size - r->pos) / 49) {
			r->error = true;
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_TEXT);
			state->text.count_return = count_return;
		}
		for (int32_t i = 0; i < nseg; i++) {
			struct text_style seg_ts;
			int seg_cs = 0, seg_ls = 0;
			if (!npe_read_text_deco_bgr(r, &seg_ts, &seg_cs, &seg_ls))
				return false;
			struct string *txt = npe_read_cstr(r);
			if (r->error) { free_string(txt); return false; }
			if (apply && txt->size > 0) {
				seg_ts.font_spacing = (float)seg_cs;
				state->text.ts = seg_ts;
				state->text.line_space = seg_ls;
				parts_text_append(parts, &state->text, txt);
			}
			free_string(txt);
		}
		Rectangle area;
		if (!npe_read_surface_area(r, &area))
			return false;
		int32_t hl_cnt = npe_read_i32(r);
		if (r->error || hl_cnt < 0 || hl_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)hl_cnt > (r->size - r->pos) / 20) {
			r->error = true;
			return false;
		}
		r->pos += (size_t)hl_cnt * 20;
		if (apply) {
			def_ts.font_spacing = (float)def_cs;
			state->text.ts = def_ts;
			state->text.line_space = def_ls;
			npe_apply_surface_area(parts, &state->text.common, area);
		}
		return true;
	}
	case 4: /* CHGaugeSprite */
	case 5: /* CVGaugeSprite */ {
		struct string *cg = npe_read_cstr(r);
		float num = npe_read_f32(r), den = npe_read_f32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, stype == 4 ? PARTS_HGAUGE : PARTS_VGAUGE);
			if (cg->size > 0) parts_gauge_set_cg(parts, &state->gauge, cg);
			state->gauge.numerator = num; state->gauge.denominator = den;
			float rate = den != 0.0f ? num / den : 0.0f;
			if (stype == 4) parts_hgauge_set_rate(parts, &state->gauge, rate);
			else parts_vgauge_set_rate(parts, &state->gauge, rate);
			npe_apply_surface_area(parts, &state->gauge.common, area);
		}
		free_string(cg);
		return true;
	}
	case 6: /* CNumeralSprite (Rance 01: no show_padding bool before surface_area) */ {
		struct string *cg = npe_read_cstr(r);
		int32_t show_type = npe_read_i32(r);
		int32_t wcnt = npe_read_i32(r);
		if (r->error || show_type < 0 || show_type > 2 || wcnt < 0 || wcnt > 1024
				|| (size_t)wcnt > (r->size - r->pos) / 4) {
			free_string(cg); r->error = true; return false;
		}
		int widths[12] = {0};
		for (int32_t i = 0; i < wcnt; i++) {
			int32_t w = npe_read_i32(r);
			if (i < 12) widths[i] = w;
		}
		int32_t number = npe_read_i32(r);
		bool show_comma = npe_read_bool(r);
		int32_t space = npe_read_i32(r);
		struct text_style ts;
		if (!npe_read_char_prop_bgr(r, &ts)) { free_string(cg); return false; }
		bool full_pitch = npe_read_bool(r);
		int32_t length = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_NUMERAL);
			struct parts_numeral *n = &state->num;
			n->show_type = show_type;
			n->show_comma = show_comma;
			n->space = space;
			n->ts = ts;
			n->full_pitch = full_pitch;
			n->length = max(0, length);
			n->show_padding = false;
			if (n->cg_name)
				free_string(n->cg_name);
			n->cg_name = string_dup(cg);
			if (show_type == 1 && cg->size > 0) {
				n->font_no = parts_load_numeral_font_combined_by_name(cg, widths);
			} else if (show_type == 0 && cg->size > 0) {
				n->font_no = parts_load_numeral_font_separate_string(cg);
			} else {
				n->font_no = -1;
			}
			parts_numeral_set_number(parts, n, number);
			npe_apply_surface_area(parts, &n->common, area);
		}
		free_string(cg);
		return true;
	}
	case 7: /* CRectangleDetectionSprite: w, h, area[4] */ {
		int32_t w = npe_read_i32(r), h = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) return false;
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = false;
			state->rect.is_cg_detection = false;
			parts_set_dims(parts, &state->rect.common, w, h);
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		return true;
	}
	case 8: /* CConstructionSprite (ops 0..16, version == -1 handles swapped 11/12 & shifted 13..16) */
		return npe_read_cproc(r, parts, state, apply);
	case 9: /* CCGDetectionSprite */ {
		struct string *cg = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(cg); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = false;
			state->rect.is_cg_detection = true;
			if (state->rect.cg_name)
				free_string(state->rect.cg_name);
			state->rect.cg_name = string_dup(cg);
			if (cg->size > 0) {
				int cg_no = 0;
				struct cg *loaded = asset_cg_load_by_name(cg->text, &cg_no);
				if (loaded) {
					parts_common_set_alpha_from_cg(&state->rect.common, loaded);
					parts_set_dims(parts, &state->rect.common, loaded->metrics.w, loaded->metrics.h);
					cg_free(loaded);
				}
			}
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		free_string(cg);
		return true;
	}
	case 10: /* CFlatSprite: flat_name, area[4] */ {
		struct string *fname = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) { free_string(fname); return false; }
		if (apply) {
			parts_state_reset(state, PARTS_FLAT);
			if (fname->size > 0)
				parts_flat_load(parts, &state->flat, fname);
			state->flat.fps_rate = 1.0f;
			state->flat.needs_advance = true;
			npe_apply_surface_area(parts, &state->flat.common, area);
		}
		free_string(fname);
		return true;
	}
	case 11: /* C3DLayerSprite */ {
		bool has_3d = npe_read_bool(r);
		if (r->error || has_3d) { r->error = true; return false; }
		if (apply)
			parts_state_reset(state, PARTS_3DLAYER);
		return true;
	}
	default:
		r->error = true;
		return false;
	}
}

static bool r1_skip_n_i32(struct native_pe_reader *r, int n)
{
	if (r->error || n < 0 || (size_t)n > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	r->pos += (size_t)n * 4;
	return true;
}

static bool r1_skip_n_bool(struct native_pe_reader *r, int n)
{
	if (r->error || n < 0 || (size_t)n > r->size - r->pos) {
		r->error = true;
		return false;
	}
	r->pos += (size_t)n;
	return true;
}

static bool r1_skip_n_cstr(struct native_pe_reader *r, int n)
{
	for (int i = 0; i < n; i++) {
		struct string *s = npe_read_cstr(r);
		free_string(s);
		if (r->error) return false;
	}
	return true;
}

static bool r1_read_component(struct native_pe_reader *r, int comp_no, int ctrl_slot, bool apply)
{
	bool has_model = npe_read_bool(r);
	int32_t model_comp_no = npe_read_i32(r);
	if (r->error)
		return false;
	if (!has_model)
		return true;
	int32_t ctype = npe_read_i32(r);
	if (r->error)
		return false;
	int pno = model_comp_no > 0 ? model_comp_no : comp_no;

	switch (ctype) {
	case 0: /* CGUIButtonModel */
		return r1_skip_n_i32(r, 5) && r1_skip_n_bool(r, 4) && r1_skip_n_i32(r, 15) && r1_skip_n_cstr(r, 2);
	case 1: /* CGUICGBoxModel */
		return r1_skip_n_i32(r, 7) && r1_skip_n_bool(r, 2) && r1_skip_n_cstr(r, 1) && r1_skip_n_i32(r, 6);
	case 2: /* CGUICheckBoxModel */
		return r1_skip_n_i32(r, 5) && r1_skip_n_bool(r, 3) && r1_skip_n_i32(r, 15) && r1_skip_n_cstr(r, 2);
	case 3: /* CGUILabelModel */
		return r1_skip_n_i32(r, 6) && r1_skip_n_bool(r, 3) && r1_skip_n_cstr(r, 1) && r1_skip_n_i32(r, 10);
	case 4: /* CGUIVScrollbarModel */
	case 5: /* CGUIHScrollbarModel */
		return r1_skip_n_i32(r, 3) && r1_skip_n_bool(r, 1) && r1_skip_n_i32(r, 11) && r1_skip_n_cstr(r, 1);
	case 6: /* CGUITextBoxModel */
	case 9: /* CGUIMultiTextBoxModel */
		return r1_skip_n_i32(r, 5) && r1_skip_n_bool(r, 1) && r1_skip_n_i32(r, 10)
			&& r1_skip_n_cstr(r, 1) && r1_skip_n_i32(r, 4) && r1_skip_n_cstr(r, 1);
	case 7: /* CGUIListBoxModel */ {
		if (!r1_skip_n_i32(r, 8) || !r1_skip_n_bool(r, 1) || !r1_skip_n_cstr(r, 1) || !r1_skip_n_i32(r, 11))
			return false;
		int32_t nitems = npe_read_i32(r);
		if (r->error || nitems < 0 || nitems > NATIVE_PE_MAX_COUNT) { r->error = true; return false; }
		return r1_skip_n_cstr(r, nitems) && r1_skip_n_i32(r, 1);
	}
	case 8: /* CGUIComboBoxModel */
		return r1_skip_n_i32(r, 7) && r1_skip_n_bool(r, 1) && r1_skip_n_cstr(r, 2) && r1_skip_n_i32(r, 10);
	case 10: /* CGUILayoutBoxModel */
		return r1_skip_n_i32(r, 5) && r1_skip_n_bool(r, 1) && npe_skip_i32_vec(r);
	case 11: /* CGUIPartsModel */ {
		int32_t parent_no = npe_read_i32(r);
		int32_t on_cursor_link = npe_read_i32(r);
		int32_t alpha_clipper = npe_read_i32(r);
		/* CPartsModel::Load (0x434210) */
		int32_t px = npe_read_i32(r), py = npe_read_i32(r), pz = npe_read_i32(r);
		bool show = npe_read_bool(r);
		int32_t alpha = npe_read_i32(r);
		int32_t ar = npe_read_i32(r), ag = npe_read_i32(r), ab = npe_read_i32(r);
		int32_t mr = npe_read_i32(r), mg = npe_read_i32(r), mb = npe_read_i32(r);
		int32_t draw_filter = npe_read_i32(r);
		int32_t origin_mode = npe_read_i32(r);
		bool clickable = npe_read_bool(r), pass_cursor = npe_read_bool(r), draggable = npe_read_bool(r);
		if (r->error) return false;

		struct npe_motion_vec mx = {0}, my = {0}, ma = {0};
		struct npe_motion_vec mmx = {0}, mmy = {0}, mrx = {0}, mry = {0}, mrz = {0};
		struct npe_motion_vec mvw = {0}, mvh = {0};
		bool mok = r1_read_motion_list(r, false, apply ? &mx : NULL)
			&& r1_read_motion_list(r, false, apply ? &my : NULL)
			&& r1_read_motion_list(r, false, apply ? &ma : NULL)
			&& r1_read_motion_list(r, false, NULL) /* legacy cg */
			&& r1_read_motion_list(r, true, NULL)  /* legacy hgn */
			&& r1_read_motion_list(r, true, NULL)  /* legacy hgd */
			&& r1_read_motion_list(r, true, NULL)  /* legacy vgn */
			&& r1_read_motion_list(r, true, NULL)  /* legacy vgd */
			&& r1_read_motion_list(r, false, NULL) /* legacy num */
			&& r1_read_motion_list(r, true, apply ? &mmx : NULL)
			&& r1_read_motion_list(r, true, apply ? &mmy : NULL)
			&& r1_read_motion_list(r, true, apply ? &mrx : NULL)
			&& r1_read_motion_list(r, true, apply ? &mry : NULL)
			&& r1_read_motion_list(r, true, apply ? &mrz : NULL)
			&& r1_read_motion_list(r, false, apply ? &mvw : NULL)
			&& r1_read_motion_list(r, false, apply ? &mvh : NULL);

		int32_t vib_x = npe_read_i32(r), vib_y = npe_read_i32(r);
		(void)npe_read_i32(r); (void)npe_read_i32(r); /* motion_cur_t, motion_total_t */
		int32_t hover_snd = npe_read_i32(r), click_snd = npe_read_i32(r);
		float mag_x = npe_read_f32(r), mag_y = npe_read_f32(r);
		float rot_x = npe_read_f32(r), rot_y = npe_read_f32(r), rot_z = npe_read_f32(r);
		bool msg_win = npe_read_bool(r), pixel_decide = npe_read_bool(r);
		(void)npe_read_i32(r); /* num_states (4) */

		/* 6 sprite-level motion lists on CParts */
		if (mok && !r->error) {
			mok = r1_read_motion_list(r, false, NULL)
				&& r1_read_motion_list(r, true, NULL)
				&& r1_read_motion_list(r, true, NULL)
				&& r1_read_motion_list(r, true, NULL)
				&& r1_read_motion_list(r, true, NULL)
				&& r1_read_motion_list(r, false, NULL);
		}
		(void)npe_read_i32(r); (void)npe_read_i32(r); /* sprite_motion cur/total */
		int32_t sprite_cnt = npe_read_i32(r);
		if (!mok || r->error || sprite_cnt < 0 || sprite_cnt > 16) {
			npe_motion_vec_free(&mx); npe_motion_vec_free(&my); npe_motion_vec_free(&ma);
			npe_motion_vec_free(&mmx); npe_motion_vec_free(&mmy); npe_motion_vec_free(&mrx);
			npe_motion_vec_free(&mry); npe_motion_vec_free(&mrz); npe_motion_vec_free(&mvw);
			npe_motion_vec_free(&mvh);
			r->error = true;
			return false;
		}

		struct parts *parts = NULL;
		if (apply) {
			parts = parts_get(pno);
			parts->controller_no = ctrl_slot;
			parts->state = PARTS_STATE_DEFAULT;
			parts->local.pos = (SDL_FPoint){ (float)(px + vib_x), (float)(py + vib_y) };
			parts->local.z = pz;
			parts->local.show = show;
			parts->local.alpha = npe_clamp_u8(alpha);
			parts->local.add_color = (SDL_Color){ npe_clamp_u8(ar), npe_clamp_u8(ag), npe_clamp_u8(ab), 0 };
			parts->local.multiply_color = (SDL_Color){ npe_clamp_u8(mr), npe_clamp_u8(mg), npe_clamp_u8(mb), 255 };
			parts->draw_filter = draw_filter;
			parts->origin_mode = origin_mode;
			parts->clickable = clickable;
			parts->pass_cursor = pass_cursor;
			parts->draggable = draggable;
			parts->pixel_decide = pixel_decide;
			parts->message_window = msg_win;
			parts->pending_parent = parent_no > 0 ? parent_no : -1;
			parts->linked_to = on_cursor_link > 0 ? on_cursor_link : -1;
			parts->alpha_clipper_parts_no = alpha_clipper > 0 ? alpha_clipper : 0;
			parts->on_cursor_sound = hover_snd > 0 ? hover_snd : -1;
			parts->on_click_sound = click_snd > 0 ? click_snd : -1;
			parts->local.scale.x = isfinite(mag_x) ? mag_x : 1.0f;
			parts->local.scale.y = isfinite(mag_y) ? mag_y : 1.0f;
			parts->local.rotation.x = isfinite(rot_x) ? rot_x : 0.0f;
			parts->local.rotation.y = isfinite(rot_y) ? rot_y : 0.0f;
			parts->local.rotation.z = isfinite(rot_z) ? rot_z : 0.0f;
			parts->global = parts->local;
			int npos = min(mx.count, my.count);
			for (int i = 0; i < npos; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_POS;
				m->begin.x = mx.items[i].bi; m->begin.y = my.items[i].bi;
				m->end.x = mx.items[i].ei; m->end.y = my.items[i].ei;
				m->begin_time = mx.items[i].begin_time; m->end_time = mx.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < ma.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_ALPHA;
				m->begin.i = ma.items[i].bi; m->end.i = ma.items[i].ei;
				m->begin_time = ma.items[i].begin_time; m->end_time = ma.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < mmx.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_MAG_X;
				m->begin.f = mmx.items[i].bf; m->end.f = mmx.items[i].ef;
				m->begin_time = mmx.items[i].begin_time; m->end_time = mmx.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < mmy.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_MAG_Y;
				m->begin.f = mmy.items[i].bf; m->end.f = mmy.items[i].ef;
				m->begin_time = mmy.items[i].begin_time; m->end_time = mmy.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < mrx.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_ROTATE_X;
				m->begin.f = mrx.items[i].bf; m->end.f = mrx.items[i].ef;
				m->begin_time = mrx.items[i].begin_time; m->end_time = mrx.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < mry.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_ROTATE_Y;
				m->begin.f = mry.items[i].bf; m->end.f = mry.items[i].ef;
				m->begin_time = mry.items[i].begin_time; m->end_time = mry.items[i].end_time;
				parts_add_motion(parts, m);
			}
			for (int i = 0; i < mrz.count; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_ROTATE_Z;
				m->begin.f = mrz.items[i].bf; m->end.f = mrz.items[i].ef;
				m->begin_time = mrz.items[i].begin_time; m->end_time = mrz.items[i].end_time;
				parts_add_motion(parts, m);
			}
			int nvib = min(mvw.count, mvh.count);
			for (int i = 0; i < nvib; i++) {
				struct parts_motion *m = xcalloc(1, sizeof(*m));
				m->type = PARTS_MOTION_VIBRATION_SIZE;
				m->begin.x = mvw.items[i].bi; m->begin.y = mvh.items[i].bi;
				m->end.x = mvw.items[i].ei; m->end.y = mvh.items[i].ei;
				m->begin_time = mvw.items[i].begin_time; m->end_time = mvw.items[i].end_time;
				parts_add_motion(parts, m);
			}
		}
		npe_motion_vec_free(&mx); npe_motion_vec_free(&my); npe_motion_vec_free(&ma);
		npe_motion_vec_free(&mmx); npe_motion_vec_free(&mmy); npe_motion_vec_free(&mrx);
		npe_motion_vec_free(&mry); npe_motion_vec_free(&mrz); npe_motion_vec_free(&mvw);
		npe_motion_vec_free(&mvh);

		for (int32_t si = 0; si < sprite_cnt; si++) {
			int dst_idx = (sprite_cnt >= 4) ? (si - 1) : si;
			bool map_state = apply && dst_idx >= 0 && dst_idx < PARTS_NR_STATES;
			struct parts_state *dst = map_state ? &parts->states[dst_idx] : NULL;
			if (!r1_read_sprite(r, parts, dst, map_state))
				return false;
		}
		if (apply)
			parts_list_resort(parts);
		return !r->error;
	}
	default:
		r->error = true;
		return false;
	}
}

static bool r1_skip_message_queue(struct native_pe_reader *r)
{
	int32_t cnt = npe_read_i32(r);
	if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < cnt; i++) {
		(void)npe_read_i32(r); /* parts_no */
		(void)npe_read_i32(r); /* msg_type */
		int32_t nvars = npe_read_i32(r);
		if (r->error || nvars < 0 || nvars > 1024) { r->error = true; return false; }
		for (int32_t j = 0; j < nvars; j++) {
			int32_t vt = npe_read_i32(r);
			if (r->error) return false;
			if (vt == 1) (void)npe_read_i32(r);
			else if (vt == 2) (void)npe_read_f32(r);
			else if (vt == 3) (void)npe_read_bool(r);
			else if (vt == 4) { struct string *s = npe_read_cstr(r); free_string(s); }
			else { r->error = true; return false; }
			if (r->error) return false;
		}
	}
	return true;
}

static bool npe_parse_r1_scene_pass(const uint8_t *raw, size_t raw_len, bool apply)
{
	struct native_pe_reader r = {
		.data = raw, .size = raw_len, .pos = 0,
		.version = -1, .movie_legacy_21b = true, .error = false
	};
	int32_t motion_state = npe_read_i32(&r);
	int32_t motion_time = npe_read_i32(&r);
	int32_t motion_end_time = npe_read_i32(&r);
	if (r.error || motion_state < 0 || motion_state > 16)
		return false;
	struct npe_motion_vec m_sound = {0};
	if (!r1_read_motion_list(&r, false, NULL) ||
	    !r1_read_motion_list(&r, false, NULL) ||
	    !r1_read_motion_list(&r, false, (apply && !parts_current->background) ? &m_sound : NULL)) {
		npe_motion_vec_free(&m_sound);
		return false;
	}

	/* CGUIControllerStack */
	struct string *click_miss = npe_read_sound_name(&r);
	if (r.error) { free_string(click_miss); npe_motion_vec_free(&m_sound); return false; }
	if (apply) {
		if (!parts_current->background) {
			PE_ReleaseMessage();
			parts_motion_restore_state(false, 0, -1);
		}
		parts_release_all();
		ctrl_stack.active = 0;
		if (!parts_current->background)
			PE_SetClickMissSoundName(click_miss);
	}
	free_string(click_miss);

	if (!npe_skip_i32_vec(&r)) {
		npe_motion_vec_free(&m_sound);
		return false;
	}
	int32_t ctrl_cnt = npe_read_i32(&r);
	if (r.error || ctrl_cnt <= 0 || ctrl_cnt > PARTS_CONTROLLER_STACK_MAX) {
		npe_motion_vec_free(&m_sound);
		return false;
	}

	int32_t *ctrl_ids = apply ? xcalloc((size_t)ctrl_cnt, sizeof(int32_t)) : NULL;
	bool ok = true;
	for (int32_t c = 0; c < ctrl_cnt; c++) {
		int32_t cid = npe_read_i32(&r);
		if (r.error) { ok = false; break; }
		if (apply) ctrl_ids[c] = cid;
		(void)npe_read_bool(&r); /* is_begin_input */
		(void)npe_read_bool(&r); /* has_prev_mouse */
		(void)npe_read_i32(&r);  /* prev_x */
		(void)npe_read_i32(&r);  /* prev_y */
		int32_t slot_cnt = npe_read_i32(&r);
		if (r.error || slot_cnt < 0 || slot_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)slot_cnt > (r.size - r.pos) / 4) {
			ok = false;
			break;
		}
		for (int32_t s = 0; s < slot_cnt; s++) {
			int32_t present = npe_read_i32(&r);
			if (r.error) { ok = false; break; }
			if (!present) continue;
			int32_t comp_no = npe_read_i32(&r);
			if (r.error || !r1_read_component(&r, comp_no, c, apply)) {
				ok = false;
				break;
			}
		}
		if (!ok) break;
	}

	if (ok)
		ok = r1_skip_message_queue(&r);
	if (ok && r.pos != r.size)
		ok = false;

	if (ok && apply) {
		ctrl_stack.nr_controllers = ctrl_cnt;
		ctrl_stack.active = ctrl_cnt - 1;
		for (int32_t i = 0; i < ctrl_cnt; i++)
			ctrl_stack.ids[i] = ctrl_ids[i];

		struct parts *parts;
		PARTS_LIST_FOREACH(parts) {
			if (!parts->parent && parts->pending_parent > 0) {
				struct parts *parent = parts_try_get(parts->pending_parent);
				if (parent && !npe_would_create_cycle(parent, parts)) {
					parts->parent = parent;
					TAILQ_INSERT_TAIL(&parent->children, parts, child_list_entry);
				}
			}
			parts->pending_parent = -1;
			if (parts->linked_to > 0) {
				struct parts *target = parts_try_get(parts->linked_to);
				if (target) target->linked_from = parts->no;
			}
			parts_component_dirty(parts);
			parts_recalculate_hitbox(parts);
		}
		PE_UpdateComponent(0);
		if (!parts_current->background) {
			parts_motion_restore_state(motion_state == 3, motion_time, motion_end_time);
			npe_restore_sound_motions(&m_sound, false, motion_state == 3, motion_time);
			parts_activities_reconcile_legacy();
			parts_input_load_legacy_state();
		}
		parts_engine_clean();
	}
	npe_motion_vec_free(&m_sound);
	free(ctrl_ids);
	return ok;
}

static bool load_native_parts_scene(struct page *buffer)
{
	/* Check for native Rance Quest (GoatGUIEngine) uncompressed "GES\0" v0 int32 stream */
	if (load_native_goat_scene(buffer))
		return true;

	size_t raw_len = 0;
	uint8_t *raw = npe_decompress_buffer(buffer, &raw_len);
	if (!raw)
		return false;

	int matched_ver = -1;
	bool matched_movie_21b = false;

	/* Two-pass load: validate the full native stream BEFORE mutating live parts state! */
	int32_t ver = (int32_t)LittleEndian_getDW(raw, 0);
	if (ver >= 1 && ver <= NATIVE_PE_MAX_VERSION) {
		if (npe_parse_scene_pass(raw, raw_len, ver, false, false)) {
			matched_ver = ver;
			matched_movie_21b = false;
		} else if (ver == 7 && npe_parse_scene_pass(raw, raw_len, ver, true, false)) {
			/* Evenicle v7 shares version=7 with Rance 03 but uses 21-byte CMovieSprite */
			matched_ver = ver;
			matched_movie_21b = true;
		}
	}
	if (matched_ver < 0 && npe_parse_scene_pass(raw, raw_len, 0, true, false)) {
		/* Rance 09 unversioned PartsEngine binary format */
		matched_ver = 0;
		matched_movie_21b = true;
	}

	bool valid = false;
	if (matched_ver >= 0) {
		valid = npe_parse_scene_pass(raw, raw_len, matched_ver, matched_movie_21b, true);
	} else if (npe_parse_r1_scene_pass(raw, raw_len, false)) {
		/* Rance 01 unversioned GUIEngine binary format */
		valid = npe_parse_r1_scene_pass(raw, raw_len, true);
	}
	free(raw);
	return valid;
}

bool PE_LoadPartsNative(int parts_no, struct page **buffer)
{
	if (parts_no <= 0 || !buffer || !*buffer)
		return false;
	size_t raw_len = 0;
	uint8_t *raw = npe_decompress_buffer(*buffer, &raw_len);
	if (!raw)
		return false;

	/* Validate first before releasing existing part */
	int matched_ver = -1;
	bool matched_movie_21b = false;
	int32_t ver = (int32_t)LittleEndian_getDW(raw, 0);
	if (ver >= 1 && ver <= NATIVE_PE_MAX_VERSION) {
		struct native_pe_reader r_val = {
			.data = raw, .size = raw_len, .pos = 4, .version = ver,
			.movie_legacy_21b = false, .error = false
		};
		if (npe_read_single_part(&r_val, parts_no, false, NULL) && r_val.pos == r_val.size) {
			matched_ver = ver;
			matched_movie_21b = false;
		} else if (ver == 7) {
			struct native_pe_reader r_ev = {
				.data = raw, .size = raw_len, .pos = 4, .version = ver,
				.movie_legacy_21b = true, .error = false
			};
			if (npe_read_single_part(&r_ev, parts_no, false, NULL) && r_ev.pos == r_ev.size) {
				matched_ver = ver;
				matched_movie_21b = true;
			}
		}
	}
	if (matched_ver < 0) {
		struct native_pe_reader r_r9 = {
			.data = raw, .size = raw_len, .pos = 0, .version = 0,
			.movie_legacy_21b = true, .error = false
		};
		if (npe_read_single_part(&r_r9, parts_no, false, NULL) && r_r9.pos == r_r9.size) {
			matched_ver = 0;
			matched_movie_21b = true;
		}
	}
	if (matched_ver < 0) {
		free(raw);
		return false;
	}

	parts_release_keep_activity(parts_no);
	struct native_pe_reader r = {
		.data = raw, .size = raw_len, .pos = matched_ver == 0 ? 0 : 4,
		.version = matched_ver, .movie_legacy_21b = matched_movie_21b, .error = false
	};
	bool valid = npe_read_single_part(&r, parts_no, true, NULL) && r.pos == r.size;
	free(raw);
	if (!valid) {
		parts_release(parts_no);
		return false;
	}

	struct parts *parts = parts_get(parts_no);
	parts->pending_parent = -1;
	parts->global = parts->local;
	parts_set_posf(parts, parts->local.pos);
	PE_UpdateComponent(0);
	parts_list_resort(parts);
	parts_recalculate_hitbox(parts);
	return true;
}

/* ============================================================================
 * Native PC AliceSoft PartsEngine binary save writer (Rance 03 / Evenicle v7
 * and Rance 09 / Blade Briders unversioned v0).
 * ============================================================================ */

enum npe_write_profile {
	NPE_WRITE_NONE = 0,
	NPE_WRITE_V7_RANCE03,
	NPE_WRITE_V7_EVENICLE,
	NPE_WRITE_V0_RANCE09,
};

struct native_pe_writer {
	uint8_t *data;
	size_t size;
	size_t cap;
	int version;          /* 0 = Rance 09, 7 = Evenicle / Rance 03 */
	bool movie_legacy_21b;
	int max_cproc_op;     /* 18 for R09/Evenicle, 22 for R03 */
	bool error;
};

static bool npe_ain_has_lib(const char *name)
{
	if (!ain || !ain->libraries || ain->nr_libraries <= 0)
		return false;
	for (int i = 0; i < ain->nr_libraries; i++) {
		if (ain->libraries[i].name && strcmp(ain->libraries[i].name, name) == 0)
			return true;
	}
	return false;
}

static const struct ain_library *npe_ain_find_lib(const char *name)
{
	if (!ain || !ain->libraries || ain->nr_libraries <= 0)
		return NULL;
	for (int i = 0; i < ain->nr_libraries; i++) {
		if (ain->libraries[i].name && strcmp(ain->libraries[i].name, name) == 0)
			return &ain->libraries[i];
	}
	return NULL;
}

static bool npe_lib_has_func(const struct ain_library *lib, const char *fname)
{
	if (!lib || !lib->functions || lib->nr_functions <= 0)
		return false;
	for (int i = 0; i < lib->nr_functions; i++) {
		if (lib->functions[i].name && strcmp(lib->functions[i].name, fname) == 0)
			return true;
	}
	return false;
}

static enum npe_write_profile npe_detect_write_profile(void)
{
	if (!ain || ain->version < 6 || ain->version >= 11)
		return NPE_WRITE_NONE;
	const struct ain_library *pe = npe_ain_find_lib("PartsEngine");
	if (!pe)
		return NPE_WRITE_NONE;
	if (npe_lib_has_func(pe, "SaveBackScene")) {
		if (npe_lib_has_func(pe, "SetWantSaveBackScene"))
			return NPE_WRITE_V7_RANCE03;
		return NPE_WRITE_V7_EVENICLE;
	}
	if (npe_lib_has_func(pe, "SaveWithoutHideParts") && !npe_ain_has_lib("GUIEngine"))
		return NPE_WRITE_V0_RANCE09;
	return NPE_WRITE_NONE;
}

static void npe_writer_init(struct native_pe_writer *w, enum npe_write_profile prof)
{
	memset(w, 0, sizeof(*w));
	w->cap = 4096;
	w->data = xmalloc(w->cap);
	if (prof == NPE_WRITE_V0_RANCE09) {
		w->version = 0;
		w->movie_legacy_21b = true;
		w->max_cproc_op = 18;
	} else if (prof == NPE_WRITE_V7_EVENICLE) {
		w->version = 7;
		w->movie_legacy_21b = true;
		w->max_cproc_op = 18;
	} else {
		w->version = 7;
		w->movie_legacy_21b = false;
		w->max_cproc_op = 22;
	}
}

static void npe_writer_free(struct native_pe_writer *w)
{
	free(w->data);
	w->data = NULL;
	w->size = 0;
	w->cap = 0;
}

static void npe_writer_reserve(struct native_pe_writer *w, size_t extra)
{
	if (w->error)
		return;
	if (w->size > NATIVE_PE_MAX_UNCOMP_SIZE || extra > NATIVE_PE_MAX_UNCOMP_SIZE - w->size) {
		w->error = true;
		return;
	}
	if (w->size + extra <= w->cap)
		return;
	size_t ncap = w->cap ? w->cap * 2 : 4096;
	while (ncap < w->size + extra)
		ncap *= 2;
	w->data = xrealloc(w->data, ncap);
	w->cap = ncap;
}

static void npe_write_u8(struct native_pe_writer *w, uint8_t v)
{
	npe_writer_reserve(w, 1);
	if (!w->error)
		w->data[w->size++] = v;
}

static void npe_write_bool(struct native_pe_writer *w, bool v)
{
	npe_write_u8(w, v ? 1 : 0);
}

static void npe_write_i32(struct native_pe_writer *w, int32_t v)
{
	npe_writer_reserve(w, 4);
	if (!w->error) {
		LittleEndian_putDW(w->data, w->size, (uint32_t)v);
		w->size += 4;
	}
}

static void npe_write_f32(struct native_pe_writer *w, float f)
{
	union { float f; int32_t i; } u = { .f = isfinite(f) ? f : 0.0f };
	npe_write_i32(w, u.i);
}

static void npe_write_cstr_raw(struct native_pe_writer *w, const char *s)
{
	if (!s) s = "";
	size_t len = strlen(s);
	npe_writer_reserve(w, len + 1);
	if (!w->error) {
		if (len > 0)
			memcpy(w->data + w->size, s, len);
		w->data[w->size + len] = 0;
		w->size += len + 1;
	}
}

static void npe_write_cstr(struct native_pe_writer *w, const struct string *s)
{
	npe_write_cstr_raw(w, s ? s->text : "");
}

static void npe_write_sound_name(struct native_pe_writer *w, const struct string *s, int fallback_no)
{
	if (w->version >= 3) {
		if (s && s->size > 0) {
			npe_write_cstr(w, s);
		} else if (fallback_no > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%05d", fallback_no);
			npe_write_cstr_raw(w, buf);
		} else {
			npe_write_cstr_raw(w, "");
		}
	} else {
		int32_t no = fallback_no > 0 ? fallback_no : 0;
		if (no <= 0 && s && s->size > 0)
			no = atoi(s->text);
		npe_write_i32(w, no > 0 ? no : 0);
	}
}

static void npe_write_surface_area(struct native_pe_writer *w, Rectangle area)
{
	npe_write_i32(w, area.x);
	npe_write_i32(w, area.y);
	npe_write_i32(w, area.w);
	npe_write_i32(w, area.h);
}

static void npe_write_char_prop_bgr(struct native_pe_writer *w, const struct text_style *ts)
{
	int32_t size = (int32_t)lroundf(isfinite(ts->size) ? ts->size : 0.0f);
	float bold = isfinite(ts->bold_width) ? ts->bold_width : 0.0f;
	float edge = isfinite(ts->edge_left) ? ts->edge_left : 0.0f;
	npe_write_i32(w, (int32_t)ts->face);
	npe_write_i32(w, size);
	npe_write_i32(w, (int32_t)ts->color.b);
	npe_write_i32(w, (int32_t)ts->color.g);
	npe_write_i32(w, (int32_t)ts->color.r);
	npe_write_f32(w, bold);
	npe_write_f32(w, edge);
	npe_write_i32(w, (int32_t)ts->edge_color.b);
	npe_write_i32(w, (int32_t)ts->edge_color.g);
	npe_write_i32(w, (int32_t)ts->edge_color.r);
}

static void npe_write_text_deco_bgr(struct native_pe_writer *w, const struct text_style *ts,
		int char_space, int line_space)
{
	npe_write_char_prop_bgr(w, ts);
	npe_write_i32(w, char_space);
	npe_write_i32(w, line_space);
}

static void npe_write_empty_motion_list(struct native_pe_writer *w)
{
	npe_write_i32(w, 0); /* cur_cnt */
	npe_write_i32(w, 0); /* paused_depth */
}

static bool npe_cp_op_is_native_supported(const struct parts_cp_op *op, int max_cproc_op)
{
	switch (op->type) {
	case PARTS_CP_CREATE:
	case PARTS_CP_CREATE_PIXEL_ONLY:
	case PARTS_CP_CG:
	case PARTS_CP_FILL:
	case PARTS_CP_FILL_ALPHA_COLOR:
	case PARTS_CP_FILL_AMAP:
	case PARTS_CP_FILL_WITH_ALPHA:
	case PARTS_CP_DRAW_TEXT:
	case PARTS_CP_COPY_TEXT:
	case PARTS_CP_FILL_GRADATION_HORIZON:
	case PARTS_CP_DRAW_RECT:
	case PARTS_CP_DRAW_CUT_CG:
	case PARTS_CP_COPY_CUT_CG:
	case PARTS_CP_GRAY_FILTER:
	case PARTS_CP_ADD_FILTER:
	case PARTS_CP_MUL_FILTER:
	case PARTS_CP_DRAW_LINE:
		return true;
	case PARTS_CP_ALPHA_BLEND_CUT_CG:
	case PARTS_CP_ONLY_ALPHA_CUT_CG:
		return max_cproc_op >= 22;
	default:
		return false;
	}
}

static bool npe_state_is_native_supported(const struct parts_state *state, int max_cproc_op)
{
	switch (state->type) {
	case PARTS_UNINITIALIZED:
	case PARTS_CG:
	case PARTS_TEXT:
	case PARTS_ANIMATION:
	case PARTS_NUMERAL:
	case PARTS_HGAUGE:
	case PARTS_VGAUGE:
	case PARTS_MOVIE:
	case PARTS_RECT_DETECTION:
	case PARTS_LAYOUT_BOX:
		return true;
	case PARTS_FLAT:
		return !state->flat.stopped
			&& state->flat.begin_seek_frame == 0
			&& state->flat.pending_seek_delta == 0;
	case PARTS_3DLAYER:
		return state->layer3d.plugin < 0;
	case PARTS_CONSTRUCTION_PROCESS: {
		if (state->cproc.needs_pixel_snapshot)
			return false;
		const struct parts_cp_op *op;
		TAILQ_FOREACH(op, &state->cproc.ops, entry) {
			if (!npe_cp_op_is_native_supported(op, max_cproc_op))
				return false;
		}
		return true;
	}
	case PARTS_FLASH:
	default:
		return false;
	}
}

static bool npe_part_is_native_supported(const struct parts *p, int max_cproc_op)
{
	if (!p)
		return false;
	if (!p->enable_input)
		return false;
	if (p->panel || p->message_box)
		return false;
	if (p->scrollbar && p->scrollbar->is_slider)
		return false;
	if (p->user_component_name && p->user_component_name->size > 0)
		return false;
	if (p->user_values)
		return false;
	for (int i = 0; i < PARTS_NR_STATES; i++) {
		if (!npe_state_is_native_supported(&p->states[i], max_cproc_op))
			return false;
	}
	return true;
}

static void npe_write_empty_cg_sprite(struct native_pe_writer *w)
{
	npe_write_i32(w, 11);
	npe_write_cstr_raw(w, "");
	npe_write_i32(w, 0);
	npe_write_surface_area(w, (Rectangle){0, 0, 0, 0});
}

static struct string *npe_collect_parts_text(const struct parts_text *text)
{
	if (!text || text->nr_lines == 0)
		return string_ref(&EMPTY_STRING);
	struct string *out = make_string("", 0);
	for (unsigned i = 0; i < text->nr_lines; i++) {
		if (i > 0)
			string_append_cstr(&out, "\n", 1);
		struct string *line = parts_text_line_get((struct parts_text_line *)&text->lines[i]);
		if (line) {
			if (line->size > 0)
				string_append(&out, line);
			free_string(line);
		}
	}
	return out;
}

static void npe_write_cproc(struct native_pe_writer *w, const struct parts_construction_process *cproc)
{
	int32_t op_cnt = 0;
	const struct parts_cp_op *op;
	TAILQ_FOREACH(op, &cproc->ops, entry)
		op_cnt++;
	npe_write_i32(w, op_cnt);
	TAILQ_FOREACH(op, &cproc->ops, entry) {
		switch (op->type) {
		case PARTS_CP_CREATE:
		case PARTS_CP_CREATE_PIXEL_ONLY:
			npe_write_i32(w, op->type == PARTS_CP_CREATE ? 0 : 1);
			npe_write_i32(w, op->create.w);
			npe_write_i32(w, op->create.h);
			break;
		case PARTS_CP_CG:
			npe_write_i32(w, 2);
			npe_write_cstr(w, op->cg.name);
			break;
		case PARTS_CP_FILL:
		case PARTS_CP_DRAW_RECT:
			npe_write_i32(w, op->type == PARTS_CP_FILL ? 3 : 10);
			npe_write_i32(w, op->fill.x);
			npe_write_i32(w, op->fill.y);
			npe_write_i32(w, op->fill.w);
			npe_write_i32(w, op->fill.h);
			npe_write_i32(w, op->fill.r);
			npe_write_i32(w, op->fill.g);
			npe_write_i32(w, op->fill.b);
			break;
		case PARTS_CP_FILL_ALPHA_COLOR:
		case PARTS_CP_FILL_WITH_ALPHA:
			npe_write_i32(w, op->type == PARTS_CP_FILL_ALPHA_COLOR ? 4 : 6);
			npe_write_i32(w, op->fill.x);
			npe_write_i32(w, op->fill.y);
			npe_write_i32(w, op->fill.w);
			npe_write_i32(w, op->fill.h);
			npe_write_i32(w, op->fill.r);
			npe_write_i32(w, op->fill.g);
			npe_write_i32(w, op->fill.b);
			npe_write_i32(w, op->fill.a);
			break;
		case PARTS_CP_FILL_AMAP:
			npe_write_i32(w, 5);
			npe_write_i32(w, op->fill.x);
			npe_write_i32(w, op->fill.y);
			npe_write_i32(w, op->fill.w);
			npe_write_i32(w, op->fill.h);
			npe_write_i32(w, op->fill.a);
			break;
		case PARTS_CP_DRAW_TEXT:
		case PARTS_CP_COPY_TEXT: {
			const struct text_style *ts = &op->text.style;
			npe_write_i32(w, op->type == PARTS_CP_DRAW_TEXT ? 7 : 8);
			npe_write_i32(w, op->text.x);
			npe_write_i32(w, op->text.y);
			npe_write_cstr(w, op->text.text);
			npe_write_i32(w, (int32_t)ts->face);
			npe_write_i32(w, (int32_t)lroundf(isfinite(ts->size) ? ts->size : 0.0f));
			npe_write_i32(w, (int32_t)ts->color.r);
			npe_write_i32(w, (int32_t)ts->color.g);
			npe_write_i32(w, (int32_t)ts->color.b);
			npe_write_f32(w, ts->bold_width);
			npe_write_i32(w, (int32_t)ts->edge_color.r);
			npe_write_i32(w, (int32_t)ts->edge_color.g);
			npe_write_i32(w, (int32_t)ts->edge_color.b);
			npe_write_f32(w, ts->edge_left);
			npe_write_i32(w, (int32_t)lroundf(isfinite(ts->font_spacing) ? ts->font_spacing : 0.0f));
			npe_write_i32(w, op->text.line_space);
			break;
		}
		case PARTS_CP_FILL_GRADATION_HORIZON:
			npe_write_i32(w, 9);
			npe_write_i32(w, op->fill.x);
			npe_write_i32(w, op->fill.y);
			npe_write_i32(w, op->fill.w);
			npe_write_i32(w, op->fill.h);
			npe_write_i32(w, op->fill.r);
			npe_write_i32(w, op->fill.g);
			npe_write_i32(w, op->fill.b);
			npe_write_i32(w, op->fill.r2);
			npe_write_i32(w, op->fill.g2);
			npe_write_i32(w, op->fill.b2);
			break;
		case PARTS_CP_DRAW_CUT_CG:
		case PARTS_CP_COPY_CUT_CG:
		case PARTS_CP_ALPHA_BLEND_CUT_CG:
		case PARTS_CP_ONLY_ALPHA_CUT_CG: {
			int32_t op_id;
			if (op->type == PARTS_CP_DRAW_CUT_CG)
				op_id = op->cut_cg.scale ? 13 : 11;
			else if (op->type == PARTS_CP_COPY_CUT_CG)
				op_id = op->cut_cg.scale ? 14 : 12;
			else if (op->type == PARTS_CP_ALPHA_BLEND_CUT_CG)
				op_id = op->cut_cg.scale ? 20 : 19;
			else
				op_id = op->cut_cg.scale ? 22 : 21;
			npe_write_i32(w, op_id);
			npe_write_cstr(w, op->cut_cg.cg_name);
			/* Native wire order puts SRC rect BEFORE DEST rect. */
			npe_write_i32(w, op->cut_cg.sx);
			npe_write_i32(w, op->cut_cg.sy);
			npe_write_i32(w, op->cut_cg.sw);
			npe_write_i32(w, op->cut_cg.sh);
			npe_write_i32(w, op->cut_cg.dx);
			npe_write_i32(w, op->cut_cg.dy);
			npe_write_i32(w, op->cut_cg.dw);
			npe_write_i32(w, op->cut_cg.dh);
			npe_write_i32(w, op->cut_cg.interp_type);
			break;
		}
		case PARTS_CP_GRAY_FILTER:
			npe_write_i32(w, 15);
			npe_write_i32(w, op->filter.x);
			npe_write_i32(w, op->filter.y);
			npe_write_i32(w, op->filter.w);
			npe_write_i32(w, op->filter.h);
			npe_write_bool(w, op->filter.full_size);
			break;
		case PARTS_CP_ADD_FILTER:
		case PARTS_CP_MUL_FILTER:
			npe_write_i32(w, op->type == PARTS_CP_ADD_FILTER ? 16 : 17);
			npe_write_i32(w, op->filter.x);
			npe_write_i32(w, op->filter.y);
			npe_write_i32(w, op->filter.w);
			npe_write_i32(w, op->filter.h);
			npe_write_i32(w, op->filter.r);
			npe_write_i32(w, op->filter.g);
			npe_write_i32(w, op->filter.b);
			npe_write_bool(w, op->filter.full_size);
			break;
		case PARTS_CP_DRAW_LINE:
			npe_write_i32(w, 18);
			npe_write_i32(w, op->line.x0);
			npe_write_i32(w, op->line.y0);
			npe_write_i32(w, op->line.x1);
			npe_write_i32(w, op->line.y1);
			npe_write_i32(w, op->line.r);
			npe_write_i32(w, op->line.g);
			npe_write_i32(w, op->line.b);
			npe_write_i32(w, op->line.a);
			break;
		default:
			w->error = true;
			return;
		}
	}
	npe_write_surface_area(w, cproc->common.surface_area);
}

static void npe_write_ll_sprite(struct native_pe_writer *w, const struct parts *parts,
		const struct parts_state *state)
{
	switch (state->type) {
	case PARTS_UNINITIALIZED:
		npe_write_i32(w, 11);
		npe_write_cstr_raw(w, "");
		npe_write_i32(w, 0);
		npe_write_surface_area(w, state->common.surface_area);
		break;
	case PARTS_CG: {
		npe_write_i32(w, 11);
		if (state->cg.name && state->cg.name->size > 0) {
			npe_write_cstr(w, state->cg.name);
		} else if (state->cg.no > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%d", state->cg.no);
			npe_write_cstr_raw(w, buf);
		} else {
			npe_write_cstr_raw(w, "");
		}
		npe_write_i32(w, parts->sprite_deform);
		npe_write_surface_area(w, state->cg.common.surface_area);
		break;
	}
	case PARTS_ANIMATION:
		npe_write_i32(w, 12);
		npe_write_cstr(w, state->anim.cg_name);
		npe_write_i32(w, (int32_t)state->anim.start_no);
		npe_write_i32(w, (int32_t)state->anim.nr_frames);
		npe_write_i32(w, (int32_t)state->anim.frame_time);
		npe_write_surface_area(w, state->anim.common.surface_area);
		break;
	case PARTS_TEXT: {
		npe_write_i32(w, 13);
		int cs = (int)lroundf(isfinite(state->text.ts.font_spacing) ? state->text.ts.font_spacing : 0.0f);
		struct string *txt = npe_collect_parts_text(&state->text);
		if (w->version == 0) {
			npe_write_text_deco_bgr(w, &state->text.ts, cs, state->text.line_space);
			npe_write_bool(w, state->text.count_return);
			if (txt->size > 0) {
				npe_write_i32(w, 1);
				npe_write_text_deco_bgr(w, &state->text.ts, cs, state->text.line_space);
				npe_write_cstr(w, txt);
			} else {
				npe_write_i32(w, 0);
			}
			npe_write_surface_area(w, state->text.common.surface_area);
			npe_write_i32(w, 0); /* hl_cnt */
		} else {
			npe_write_text_deco_bgr(w, &state->text.ts, cs, state->text.line_space);
			npe_write_text_deco_bgr(w, &state->text.ruby_ts, state->text.ruby_char_space, 0);
			npe_write_bool(w, state->text.count_return);
			npe_write_i32(w, 0); /* elapsed_time */
			npe_write_i32(w, state->text.show_time);
			npe_write_i32(w, state->text.text_pos);
			npe_write_surface_area(w, state->text.common.surface_area);
			npe_write_i32(w, 0); /* highlight_count */
			npe_write_cstr(w, txt);
			npe_write_bool(w, state->text.enable_tag);
			npe_write_bool(w, true); /* enable_dash_join */
		}
		free_string(txt);
		break;
	}
	case PARTS_HGAUGE:
	case PARTS_VGAUGE: {
		npe_write_i32(w, state->type == PARTS_HGAUGE ? 14 : 15);
		npe_write_cstr(w, state->gauge.cg_name);
		float num = state->gauge.numerator;
		float den = state->gauge.denominator;
		if (den == 0.0f && num == 0.0f && state->gauge.rate != 0.0f) {
			num = state->gauge.rate * 100.0f;
			den = 100.0f;
		}
		npe_write_f32(w, num);
		npe_write_f32(w, den);
		npe_write_surface_area(w, state->gauge.common.surface_area);
		break;
	}
	case PARTS_NUMERAL: {
		npe_write_i32(w, 16);
		const struct parts_numeral *n = &state->num;
		const struct parts_numeral_font *font = (n->font_no >= 0 && n->font_no < parts_nr_numeral_fonts)
			? &parts_numeral_fonts[n->font_no] : NULL;
		const struct string *cg_name = (n->cg_name && n->cg_name->size > 0)
			? n->cg_name : (font ? font->cg_name : NULL);
		if (cg_name && cg_name->size > 0) {
			npe_write_cstr(w, cg_name);
		} else if (font && font->cg_no > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%d", font->cg_no);
			npe_write_cstr_raw(w, buf);
		} else {
			npe_write_cstr_raw(w, "");
		}
		int32_t show_type = n->show_type;
		if (show_type < 0 || show_type > 2)
			show_type = (font && font->type == PARTS_NUMERAL_FONT_COMBINED) ? 1 : 0;
		npe_write_i32(w, show_type);
		if (show_type == 1) {
			npe_write_i32(w, 12);
			for (int i = 0; i < 12; i++)
				npe_write_i32(w, font ? font->width[i] : 0);
		} else {
			npe_write_i32(w, 0);
		}
		npe_write_i32(w, n->num);
		npe_write_bool(w, n->show_comma != 0);
		npe_write_i32(w, n->space);
		npe_write_char_prop_bgr(w, &n->ts);
		npe_write_bool(w, n->full_pitch);
		npe_write_i32(w, n->length);
		npe_write_bool(w, n->show_padding);
		npe_write_surface_area(w, n->common.surface_area);
		break;
	}
	case PARTS_RECT_DETECTION:
		if (state->rect.is_cg_detection) {
			npe_write_i32(w, 19);
			npe_write_cstr(w, state->rect.cg_name);
			npe_write_surface_area(w, state->rect.common.surface_area);
		} else {
			npe_write_i32(w, 17);
			npe_write_bool(w, state->rect.custom);
			bool has_pts = state->rect.custom;
			for (int i = 0; i < 4 && !has_pts; i++) {
				if (state->rect.points[i].x || state->rect.points[i].y)
					has_pts = true;
			}
			if (has_pts) {
				for (int i = 0; i < 4; i++) {
					npe_write_f32(w, (float)state->rect.points[i].x);
					npe_write_f32(w, (float)state->rect.points[i].y);
				}
			} else {
				float rw = (float)state->rect.common.w;
				float rh = (float)state->rect.common.h;
				npe_write_f32(w, 0.0f); npe_write_f32(w, 0.0f);
				npe_write_f32(w, rw);   npe_write_f32(w, 0.0f);
				npe_write_f32(w, 0.0f); npe_write_f32(w, rh);
				npe_write_f32(w, rw);   npe_write_f32(w, rh);
			}
			npe_write_surface_area(w, state->rect.common.surface_area);
		}
		break;
	case PARTS_CONSTRUCTION_PROCESS:
		npe_write_i32(w, 18);
		npe_write_cproc(w, &state->cproc);
		break;
	case PARTS_FLAT: {
		npe_write_i32(w, 20);
		npe_write_cstr(w, state->flat.name);
		npe_write_surface_area(w, state->flat.common.surface_area);
		int32_t cg_rep_cnt = 0;
		if (state->flat.flat && state->flat.owns_texture && state->flat.proxy_cg_names) {
			for (size_t i = 0; i < state->flat.nr_libraries && i < state->flat.flat->nr_libraries; i++) {
				if (state->flat.owns_texture[i] && state->flat.proxy_cg_names[i]
						&& state->flat.proxy_cg_names[i]->size > 0
						&& state->flat.flat->libraries[i].name)
					cg_rep_cnt++;
			}
		}
		npe_write_i32(w, cg_rep_cnt);
		if (cg_rep_cnt > 0) {
			for (size_t i = 0; i < state->flat.nr_libraries && i < state->flat.flat->nr_libraries; i++) {
				if (state->flat.owns_texture[i] && state->flat.proxy_cg_names[i]
						&& state->flat.proxy_cg_names[i]->size > 0
						&& state->flat.flat->libraries[i].name) {
					npe_write_cstr(w, state->flat.flat->libraries[i].name);
					npe_write_cstr(w, state->flat.proxy_cg_names[i]);
				}
			}
		}
		npe_write_i32(w, 0); /* snd_rep_cnt */
		npe_write_f32(w, state->flat.fps_rate > 0.0f ? state->flat.fps_rate : 1.0f);
		break;
	}
	case PARTS_3DLAYER:
		npe_write_i32(w, 21);
		npe_write_bool(w, false);
		break;
	case PARTS_MOVIE:
		npe_write_i32(w, 22);
		npe_write_bool(w, false);
		if (w->version == 0 || w->movie_legacy_21b) {
			for (int i = 0; i < 5; i++)
				npe_write_i32(w, 0);
		} else {
			npe_write_cstr_raw(w, "");
			for (int i = 0; i < 6; i++)
				npe_write_i32(w, 0);
		}
		break;
	default:
		npe_write_empty_cg_sprite(w);
		break;
	}
}

static void npe_write_part_motion_list(struct native_pe_writer *w, const struct parts_motion_list *list,
		enum parts_motion_type mtype, int sub, enum npe_motion_val_kind kind)
{
	int32_t cnt = 0;
	const struct parts_motion *m;
	if (list) {
		TAILQ_FOREACH(m, list, entry) {
			if (m->type == mtype || (mtype == PARTS_MOTION_CG_NAME && m->type == PARTS_MOTION_CG))
				cnt++;
		}
	}
	npe_write_i32(w, cnt);
	if (list && cnt > 0) {
		TAILQ_FOREACH(m, list, entry) {
			if (m->type != mtype && !(mtype == PARTS_MOTION_CG_NAME && m->type == PARTS_MOTION_CG))
				continue;
			npe_write_cstr(w, m->type == PARTS_MOTION_CG_NAME ? m->cg_name : NULL);
			npe_write_cstr_raw(w, "Linear");
			if (kind == NPE_MVAL_FLOAT) {
				float bf = 0.0f, ef = 0.0f;
				if (mtype == PARTS_MOTION_POS) {
					bf = (float)(sub == 0 ? m->begin.x : m->begin.y);
					ef = (float)(sub == 0 ? m->end.x : m->end.y);
				} else if (mtype == PARTS_MOTION_HGAUGE_RATE || mtype == PARTS_MOTION_VGAUGE_RATE) {
					bf = sub == 0 ? m->begin.f : 1.0f;
					ef = sub == 0 ? m->end.f : 1.0f;
				} else {
					bf = m->begin.f;
					ef = m->end.f;
				}
				npe_write_f32(w, bf);
				npe_write_f32(w, ef);
			} else {
				int32_t bi = 0, ei = 0;
				if (mtype == PARTS_MOTION_VIBRATION_SIZE) {
					bi = sub == 0 ? m->begin.x : m->begin.y;
					ei = sub == 0 ? m->end.x : m->end.y;
				} else if (mtype == PARTS_MOTION_ADD_COLOR || mtype == PARTS_MOTION_MUL_COLOR) {
					bi = sub == 0 ? m->begin.color.r : (sub == 1 ? m->begin.color.g : m->begin.color.b);
					ei = sub == 0 ? m->end.color.r : (sub == 1 ? m->end.color.g : m->end.color.b);
				} else {
					bi = m->begin.i;
					ei = m->end.i;
				}
				npe_write_i32(w, bi);
				npe_write_i32(w, ei);
			}
			npe_write_i32(w, m->begin_time);
			npe_write_i32(w, m->end_time);
		}
	}
	npe_write_i32(w, 0); /* paused_depth */
}

static int npe_cmp_int(const void *a, const void *b)
{
	int ia = *(const int *)a;
	int ib = *(const int *)b;
	return (ia > ib) - (ia < ib);
}

static bool npe_int_set_contains(const int *sorted, int count, int key)
{
	if (!sorted || count <= 0)
		return false;
	return bsearch(&key, sorted, (size_t)count, sizeof(int), npe_cmp_int) != NULL;
}

static void npe_write_single_part(struct native_pe_writer *w, const struct parts *parts,
		const int *ser_nos, int nr_ser, bool is_ctrl_root,
		bool is_motion_active, int motion_t)
{
	int32_t parent_no = 0;
	if (parts->parent && (!ser_nos || npe_int_set_contains(ser_nos, nr_ser, parts->parent->no)))
		parent_no = parts->parent->no;

	/* 1. CGUIModel */
	npe_write_i32(w, parts->delegate_index);
	npe_write_bool(w, parts->want_save);
	npe_write_bool(w, parts->lock_input_state);
	npe_write_f32(w, parts->local.pos.x);
	npe_write_f32(w, parts->local.pos.y);
	npe_write_i32(w, parts->local.z);
	npe_write_i32(w, parts->origin_mode);
	npe_write_bool(w, parts->local.show);
	npe_write_bool(w, parts->message_window);
	npe_write_i32(w, (int32_t)parts->local.alpha);
	npe_write_i32(w, (int32_t)parts->local.add_color.r);
	npe_write_i32(w, (int32_t)parts->local.add_color.g);
	npe_write_i32(w, (int32_t)parts->local.add_color.b);
	npe_write_i32(w, (int32_t)parts->local.multiply_color.r);
	npe_write_i32(w, (int32_t)parts->local.multiply_color.g);
	npe_write_i32(w, (int32_t)parts->local.multiply_color.b);
	npe_write_i32(w, parts->draw_filter);
	npe_write_f32(w, parts->local.scale.x);
	npe_write_f32(w, parts->local.scale.y);
	npe_write_f32(w, parts->local.rotation.x);
	npe_write_f32(w, parts->local.rotation.y);
	npe_write_f32(w, parts->local.rotation.z);
	npe_write_i32(w, parts->margin_top);
	npe_write_i32(w, parts->margin_bottom);
	npe_write_i32(w, parts->margin_left);
	npe_write_i32(w, parts->margin_right);
	npe_write_i32(w, parts->alpha_clipper_parts_no > 0 ? parts->alpha_clipper_parts_no : 0);
	npe_write_i32(w, parts->linked_to > 0 ? parts->linked_to : 0);
	npe_write_i32(w, parts->scroll_links[0] > 0 ? parts->scroll_links[0] : 0);
	npe_write_i32(w, parts->scroll_links[1] > 0 ? parts->scroll_links[1] : 0);
	npe_write_i32(w, parts->scroll_links[2] > 0 ? parts->scroll_links[2] : 0);
	npe_write_i32(w, parts->checkbox_show_link > 0 ? parts->checkbox_show_link : 0);
	npe_write_i32(w, parts->texture_filter_type);
	npe_write_bool(w, parts->mipmap);
	npe_write_i32(w, parts->enable_speed_up ? 1 : 0);
	npe_write_i32(w, parent_no);

	int32_t nr_children = 0;
	const struct parts *ch;
	if (ser_nos) {
		PARTS_FOREACH_CHILD(ch, parts) {
			if (npe_int_set_contains(ser_nos, nr_ser, ch->no))
				nr_children++;
		}
	}
	npe_write_i32(w, nr_children);
	if (ser_nos && nr_children > 0) {
		PARTS_FOREACH_CHILD(ch, parts) {
			if (npe_int_set_contains(ser_nos, nr_ser, ch->no))
				npe_write_i32(w, ch->no);
		}
	}

	int32_t part_end_t = 0;
	const struct parts_motion *pm;
	TAILQ_FOREACH(pm, &parts->motion, entry) {
		if (pm->end_time > part_end_t)
			part_end_t = pm->end_time;
	}
	npe_write_i32(w, (is_motion_active && part_end_t > 0) ? motion_t : 0);
	npe_write_i32(w, part_end_t);

	/* Motion lists */
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_POS, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_POS, 1, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ALPHA, 0, NPE_MVAL_INT);
	if (w->version >= 1) {
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ADD_COLOR, 0, NPE_MVAL_INT);
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ADD_COLOR, 1, NPE_MVAL_INT);
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ADD_COLOR, 2, NPE_MVAL_INT);
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_MUL_COLOR, 0, NPE_MVAL_INT);
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_MUL_COLOR, 1, NPE_MVAL_INT);
		npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_MUL_COLOR, 2, NPE_MVAL_INT);
	}
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_VIBRATION_SIZE, 0, NPE_MVAL_INT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_VIBRATION_SIZE, 1, NPE_MVAL_INT);
	npe_write_i32(w, 0); /* vib_off_x */
	npe_write_i32(w, 0); /* vib_off_y */
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_MAG_X, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_MAG_Y, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ROTATE_X, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ROTATE_Y, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_ROTATE_Z, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_CG_NAME, 0, NPE_MVAL_INT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_HGAUGE_RATE, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_HGAUGE_RATE, 1, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_VGAUGE_RATE, 0, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_VGAUGE_RATE, 1, NPE_MVAL_FLOAT);
	npe_write_part_motion_list(w, &parts->motion, PARTS_MOTION_NUMERAL_NUMBER, 0, NPE_MVAL_INT);
	npe_write_i32(w, 0); /* paused_motion_time_stack */
	npe_write_i32(w, 0); /* paused_motion_end_time_stack */

	if (w->version >= 1) {
		npe_write_bool(w, parts->clickable);
		npe_write_bool(w, parts->pass_cursor);
		npe_write_bool(w, parts->draggable);
		npe_write_bool(w, parts->pixel_decide);
		if (w->version >= 4)
			npe_write_bool(w, parts->position_is_ratio);
		/* 1-based sound_names[0..3]: [0] unused sentinel, [1..3] = xsystem4 [0..2] */
		npe_write_sound_name(w, NULL, 0);
		npe_write_sound_name(w, parts->sound_names[0], 0);
		npe_write_sound_name(w, parts->sound_names[1], parts->on_cursor_sound);
		npe_write_sound_name(w, parts->sound_names[2], parts->on_click_sound);
		for (int i = 0; i < 4; i++)
			npe_write_i32(w, 0); /* reset_timer_by_change_input_status */
	}

	/* 2. Component type (0..10) + payload */
	int32_t ctype = 10;
	if (parts->widget) {
		ctype = (parts->component_type == 1) ? 1 : 0;
	} else if (parts->scrollbar) {
		ctype = parts->scrollbar->horizontal ? 3 : 2;
	} else if (parts->nr_radio_children > 0 || parts->component_type == 9) {
		ctype = 9;
	} else if (parts->component_type == 4 || parts->component_type == 7) {
		ctype = parts->component_type;
	} else if (parts->states[0].type == PARTS_LAYOUT_BOX
			&& !(is_ctrl_root && parts->states[0].layout_box.layout_type == PARTS_LAYOUT_FREE
				&& !parts->states[0].layout_box.wrap)) {
		ctype = 8;
	}
	npe_write_i32(w, ctype);

	switch (ctype) {
	case 0: /* CGUIButtonView */
	case 1: /* CGUICheckBoxView */ {
		const struct parts_widget *wg = parts->widget;
		npe_write_i32(w, wg->width);
		npe_write_i32(w, wg->height);
		if (w->version == 0)
			npe_write_bool(w, parts->draggable);
		npe_write_bool(w, ctype == 0 ? wg->enabled : wg->checked);
		if (w->version == 0 && ctype == 0)
			npe_write_bool(w, parts->pixel_decide);
		npe_write_i32(w, wg->color[0]);
		npe_write_i32(w, wg->color[1]);
		npe_write_i32(w, wg->color[2]);
		npe_write_char_prop_bgr(w, &wg->label.text.ts);
		if (w->version == 0) {
			npe_write_i32(w, parts->on_cursor_sound > 0 ? parts->on_cursor_sound : 0);
			npe_write_i32(w, parts->on_click_sound > 0 ? parts->on_click_sound : 0);
		}
		npe_write_cstr(w, wg->cg_name);
		if (w->version >= 2)
			npe_write_cstr(w, wg->flat_name);
		npe_write_cstr(w, wg->text);
		npe_write_i32(w, wg->text_origin);
		if (ctype == 1)
			npe_write_bool(w, wg->button_mode);
		npe_write_i32(w, (int32_t)lroundf(isfinite(wg->label.text.ts.font_spacing) ? wg->label.text.ts.font_spacing : 0.0f));
		npe_write_i32(w, wg->label.text.line_space);
		break;
	}
	case 2: /* VScrollbar */
	case 3: /* HScrollbar */ {
		const struct parts_scrollbar *s = parts->scrollbar;
		if (w->version == 0) {
			npe_write_i32(w, parts->on_cursor_sound > 0 ? parts->on_cursor_sound : 0);
			npe_write_i32(w, parts->on_click_sound > 0 ? parts->on_click_sound : 0);
		}
		npe_write_i32(w, s->width);
		npe_write_i32(w, s->height);
		npe_write_i32(w, s->before);
		npe_write_i32(w, s->after);
		npe_write_i32(w, s->total);
		npe_write_i32(w, s->view);
		npe_write_i32(w, s->pos);
		npe_write_f32(w, s->rate);
		npe_write_i32(w, s->step);
		npe_write_cstr(w, s->names[0][0]);
		if (w->version >= 2)
			npe_write_cstr(w, s->names[1][0]);
		break;
	}
	case 4: /* CGUITextBoxView */
	case 7: /* CGUIMultiTextBoxView */ {
		struct text_style zero_ts = {0};
		npe_write_i32(w, parts->states[0].common.w);
		npe_write_i32(w, parts->states[0].common.h);
		npe_write_char_prop_bgr(w, &zero_ts);
		if (!(w->version == 0 && ctype == 7))
			npe_write_bool(w, parts->text_box_read_only);
		npe_write_cstr(w, parts->text_box_text);
		npe_write_i32(w, parts->text_box_max_length);
		int color_ints = (w->version == 0) ? 3 : 12;
		for (int i = 0; i < color_ints; i++)
			npe_write_i32(w, 0);
		if (ctype == 7) {
			npe_write_i32(w, 0);
			npe_write_i32(w, 0);
		}
		npe_write_cstr_raw(w, "");
		npe_write_i32(w, 0); /* char_space */
		if (ctype == 7)
			npe_write_i32(w, 0); /* line_space */
		else if (w->version >= 5)
			npe_write_bool(w, false); /* open_ime */
		break;
	}
	case 8: /* CGUILayoutBoxView */ {
		const struct parts_layout_box *lb = &parts->states[0].layout_box;
		npe_write_i32(w, (int32_t)lb->layout_type);
		npe_write_bool(w, lb->wrap);
		if (w->version >= 4) {
			npe_write_f32(w, lb->wrap_size);
			npe_write_bool(w, lb->wrap_size_is_rate);
		} else {
			npe_write_i32(w, (int32_t)lroundf(isfinite(lb->wrap_size) ? lb->wrap_size : 0.0f));
		}
		npe_write_i32(w, lb->align);
		npe_write_i32(w, lb->padding_top);
		npe_write_i32(w, lb->padding_bottom);
		npe_write_i32(w, lb->padding_left);
		npe_write_i32(w, lb->padding_right);
		break;
	}
	case 9: /* CGUIRadioButtonBoxView */
		npe_write_i32(w, parts->nr_radio_children);
		for (int i = 0; i < parts->nr_radio_children; i++)
			npe_write_i32(w, parts->radio_children[i]);
		break;
	case 10: /* CGUIPartsView (CLLParts) */
	default:
		npe_write_bool(w, true); /* fallback_to_default_state */
		npe_write_i32(w, 4);     /* state_count = 4 (1-based) */
		npe_write_empty_cg_sprite(w); /* state[0]: unused sentinel */
		for (int i = 0; i < PARTS_NR_STATES; i++) {
			if (is_ctrl_root && i == 0 && parts->states[i].type == PARTS_LAYOUT_BOX)
				npe_write_empty_cg_sprite(w);
			else
				npe_write_ll_sprite(w, parts, &parts->states[i]);
		}
		if (w->version == 0) {
			npe_write_bool(w, parts->clickable);
			npe_write_bool(w, true); /* b6: always 1 in native Rance 09 */
			npe_write_bool(w, parts->pass_cursor);
			npe_write_bool(w, parts->draggable);
			npe_write_bool(w, parts->pixel_decide);
			npe_write_i32(w, 0);
			npe_write_i32(w, 0);
			npe_write_i32(w, parts->on_cursor_sound > 0 ? parts->on_cursor_sound : 0);
			npe_write_i32(w, parts->on_click_sound > 0 ? parts->on_click_sound : 0);
			for (int i = 0; i < 4; i++)
				npe_write_i32(w, 0); /* reset_timer */
		}
		break;
	}
}

static void npe_write_synth_part(struct native_pe_writer *w, bool is_input_root,
		int view_w, int view_h, const int *children, int nr_children)
{
	/* CGUIModel defaults matching Rance03.exe CGUIController root / input_root parts */
	npe_write_i32(w, 0);     /* delegate_index */
	npe_write_bool(w, true); /* want_save */
	npe_write_bool(w, false);/* lock_input_state */
	npe_write_f32(w, 0.0f);  /* pos_x */
	npe_write_f32(w, 0.0f);  /* pos_y */
	npe_write_i32(w, 0);     /* pos_z */
	npe_write_i32(w, 1);     /* origin_mode */
	npe_write_bool(w, true); /* show */
	npe_write_bool(w, false);/* message_window */
	npe_write_i32(w, 255);   /* alpha */
	npe_write_i32(w, 0); npe_write_i32(w, 0); npe_write_i32(w, 0);       /* add_color */
	npe_write_i32(w, 255); npe_write_i32(w, 255); npe_write_i32(w, 255); /* mul_color */
	npe_write_i32(w, 0);     /* draw_filter */
	npe_write_f32(w, 1.0f); npe_write_f32(w, 1.0f);                      /* scale */
	npe_write_f32(w, 0.0f); npe_write_f32(w, 0.0f); npe_write_f32(w, 0.0f); /* rot */
	npe_write_i32(w, 0); npe_write_i32(w, 0); npe_write_i32(w, 0); npe_write_i32(w, 0); /* margin */
	npe_write_i32(w, 0);     /* alpha_clipper */
	npe_write_i32(w, 0);     /* on_cursor_link */
	npe_write_i32(w, 0); npe_write_i32(w, 0); npe_write_i32(w, 0);       /* scroll_links */
	npe_write_i32(w, 0);     /* checkbox_link */
	npe_write_i32(w, 1);     /* texture_filter_type */
	npe_write_bool(w, false);/* mipmap */
	npe_write_i32(w, 1);     /* speedup_rate */
	npe_write_i32(w, 0);     /* parent_no */
	npe_write_i32(w, nr_children);
	for (int i = 0; i < nr_children; i++)
		npe_write_i32(w, children[i]);
	npe_write_i32(w, 0); npe_write_i32(w, 0); /* motion_time, end_time */
	int nr_ml_pre = w->version >= 1 ? 11 : 5;
	for (int i = 0; i < nr_ml_pre; i++)
		npe_write_empty_motion_list(w);
	npe_write_i32(w, 0); npe_write_i32(w, 0); /* vib_off */
	for (int i = 0; i < 11; i++)
		npe_write_empty_motion_list(w);
	npe_write_i32(w, 0); npe_write_i32(w, 0); /* paused stacks */
	if (w->version >= 1) {
		npe_write_bool(w, false);
		npe_write_bool(w, false);
		npe_write_bool(w, false);
		npe_write_bool(w, false);
		if (w->version >= 4)
			npe_write_bool(w, false);
		for (int i = 0; i < 4; i++)
			npe_write_sound_name(w, NULL, 0);
		for (int i = 0; i < 4; i++)
			npe_write_i32(w, 0);
	}
	npe_write_i32(w, 10);    /* CGUIPartsView */
	npe_write_bool(w, true); /* fallback */
	npe_write_i32(w, 4);     /* 4 states */
	npe_write_empty_cg_sprite(w);
	if (is_input_root) {
		float fw = (float)(view_w > 0 ? view_w : 1024);
		float fh = (float)(view_h > 0 ? view_h : 768);
		npe_write_i32(w, 17); /* CRectangleDetectionSprite */
		npe_write_bool(w, true);
		npe_write_f32(w, 0.0f); npe_write_f32(w, 0.0f);
		npe_write_f32(w, fw);   npe_write_f32(w, 0.0f);
		npe_write_f32(w, 0.0f); npe_write_f32(w, fh);
		npe_write_f32(w, fw);   npe_write_f32(w, fh);
		npe_write_surface_area(w, (Rectangle){0, 0, 0, 0});
	} else {
		npe_write_empty_cg_sprite(w);
	}
	npe_write_empty_cg_sprite(w);
	npe_write_empty_cg_sprite(w);
	if (w->version == 0) {
		npe_write_bool(w, false);
		npe_write_bool(w, true);
		npe_write_bool(w, false);
		npe_write_bool(w, false);
		npe_write_bool(w, false);
		for (int i = 0; i < 8; i++)
			npe_write_i32(w, 0);
	}
}

static struct page *npe_compress_to_page(const uint8_t *raw, size_t raw_len)
{
	if (!raw || raw_len == 0 || raw_len > NATIVE_PE_MAX_UNCOMP_SIZE)
		return NULL;
	uLongf comp_cap = compressBound((uLong)raw_len);
	uint8_t *comp = malloc((size_t)comp_cap + 4);
	if (!comp)
		return NULL;
	uLongf comp_len = comp_cap;
	int zrc = compress2(comp, &comp_len, raw, (uLong)raw_len, Z_BEST_SPEED);
	if (zrc != Z_OK || comp_len == 0) {
		free(comp);
		return NULL;
	}
	size_t padded = ((size_t)comp_len + 3u) & ~3u;
	if (padded > (size_t)comp_len)
		memset(comp + comp_len, 0, padded - (size_t)comp_len);
	struct iarray_writer iw = {0};
	iarray_write(&iw, (int32_t)(uint32_t)raw_len);
	for (size_t i = 0; i < padded / 4; i++)
		iarray_write(&iw, (int32_t)LittleEndian_getDW(comp, i * 4));
	free(comp);
	struct page *page = iarray_to_page(&iw);
	iarray_free_writer(&iw);
	return page;
}

static void npe_write_scene_sound_motion_list(struct native_pe_writer *w,
		const struct sound_motion_list *sounds)
{
	int32_t cnt = 0;
	const struct sound_motion *s;
	if (sounds) {
		TAILQ_FOREACH(s, sounds, entry)
			cnt++;
	}
	npe_write_i32(w, cnt);
	if (sounds && cnt > 0) {
		TAILQ_FOREACH(s, sounds, entry) {
			npe_write_cstr_raw(w, "");
			npe_write_cstr_raw(w, "Linear");
			if (w->version >= 3) {
				npe_write_sound_name(w, s->sound_name, s->sound_no);
				npe_write_sound_name(w, s->sound_name, s->sound_no);
			} else {
				int32_t sno = s->sound_no;
				if (sno <= 0 && s->sound_name && s->sound_name->size > 0)
					sno = atoi(s->sound_name->text);
				npe_write_i32(w, sno);
				npe_write_i32(w, sno);
			}
			npe_write_i32(w, s->begin_time);
			npe_write_i32(w, s->begin_time);
		}
	}
	npe_write_i32(w, 0); /* paused_depth */
}

static bool save_native_parts_scene(struct page **buffer, bool save_hidden, bool backscene)
{
	if (!buffer)
		return false;
	enum npe_write_profile prof = npe_detect_write_profile();
	if (prof == NPE_WRITE_NONE)
		return false;
	/* Native foreground scenes do not store global PE_SetEnableInput(false)
	 * or PACT activity ownership (CActivityDataList is written empty);
	 * fall back to XPE so they round-trip losslessly. */
	if (!backscene && !parts_current->background && (!PE_IsEnableInput() || parts_has_activities()))
		return false;

	struct native_pe_writer w;
	npe_writer_init(&w, prof);

	/* Collect serialized live parts and check native representability */
	int cap_ser = 256;
	int nr_ser = 0;
	struct parts **ser_parts = xmalloc((size_t)cap_ser * sizeof(*ser_parts));
	int max_pno = 1000010000;

	struct parts *parts;
	PARTS_LIST_FOREACH(parts) {
		if (parts->no > max_pno)
			max_pno = parts->no;
		if (!save_hidden && !parts->global.show)
			continue;
		if (backscene && !parts_wants_backscene(parts))
			continue;
		if (!parts_v2 && !parts->want_save && !parts_has_3dlayer(parts))
			continue;
		if (!npe_part_is_native_supported(parts, w.max_cproc_op)) {
			free(ser_parts);
			npe_writer_free(&w);
			return false;
		}
		if (nr_ser >= cap_ser) {
			cap_ser *= 2;
			ser_parts = xrealloc(ser_parts, (size_t)cap_ser * sizeof(*ser_parts));
		}
		ser_parts[nr_ser++] = parts;
	}

	/* Determine controller IDs & input roots */
	int ctrl_cnt = ctrl_stack.nr_controllers > 0 ? ctrl_stack.nr_controllers : 1;
	int *ctrl_ids = xcalloc((size_t)ctrl_cnt, sizeof(int));
	int *ctrl_input_roots = xcalloc((size_t)ctrl_cnt, sizeof(int));
	int next_synth = max_pno + 1;
	if (next_synth < 1000010000)
		next_synth = 1000010000;

	int overlay_id = ctrl_stack.overlay_id > 0 ? ctrl_stack.overlay_id : next_synth++;
	if (overlay_id >= next_synth)
		next_synth = overlay_id + 1;
	for (int i = 0; i < ctrl_cnt; i++) {
		int cid = (i < ctrl_stack.nr_controllers && ctrl_stack.ids[i] > 0)
			? ctrl_stack.ids[i] : next_synth++;
		ctrl_ids[i] = cid;
		if (cid >= next_synth)
			next_synth = cid + 1;
	}

	/* Force-include live controller root / input_root parts in v7 so CGUIController refs stay valid */
	if (w.version >= 1) {
		int wanted[2 + 2 * PARTS_CONTROLLER_STACK_MAX];
		int nr_wanted = 0;
		wanted[nr_wanted++] = overlay_id;
		if (ctrl_stack.overlay_input_root > 0)
			wanted[nr_wanted++] = ctrl_stack.overlay_input_root;
		for (int i = 0; i < ctrl_cnt && nr_wanted <= (int)(sizeof(wanted) / sizeof(wanted[0])) - 2; i++) {
			wanted[nr_wanted++] = ctrl_ids[i];
			if (i < ctrl_stack.nr_controllers && ctrl_stack.input_roots[i] > 0)
				wanted[nr_wanted++] = ctrl_stack.input_roots[i];
		}
		for (int k = 0; k < nr_wanted; k++) {
			int wno = wanted[k];
			bool present = false;
			for (int j = 0; j < nr_ser; j++) {
				if (ser_parts[j]->no == wno) { present = true; break; }
			}
			if (!present) {
				struct parts *wp = parts_try_get(wno);
				if (wp && npe_part_is_native_supported(wp, w.max_cproc_op)) {
					if (nr_ser >= cap_ser) {
						cap_ser *= 2;
						ser_parts = xrealloc(ser_parts, (size_t)cap_ser * sizeof(*ser_parts));
					}
					ser_parts[nr_ser++] = wp;
				}
			}
		}
	}

	int *ser_nos = xmalloc((size_t)(nr_ser > 0 ? nr_ser : 1) * sizeof(int));
	for (int i = 0; i < nr_ser; i++)
		ser_nos[i] = ser_parts[i]->no;
	if (nr_ser > 1)
		qsort(ser_nos, (size_t)nr_ser, sizeof(int), npe_cmp_int);

	int overlay_input_root = 0;
	bool synth_overlay_root = false;
	bool synth_overlay_input = false;
	bool *synth_ctrl_root = xcalloc((size_t)ctrl_cnt, sizeof(bool));
	bool *synth_ctrl_input = xcalloc((size_t)ctrl_cnt, sizeof(bool));

	if (w.version >= 1) {
		if (!npe_int_set_contains(ser_nos, nr_ser, overlay_id))
			synth_overlay_root = true;
		if (ctrl_stack.overlay_input_root > 0
				&& npe_int_set_contains(ser_nos, nr_ser, ctrl_stack.overlay_input_root)) {
			overlay_input_root = ctrl_stack.overlay_input_root;
		} else {
			overlay_input_root = next_synth++;
			synth_overlay_input = true;
		}
		for (int i = 0; i < ctrl_cnt; i++) {
			if (!npe_int_set_contains(ser_nos, nr_ser, ctrl_ids[i]))
				synth_ctrl_root[i] = true;
			if (i < ctrl_stack.nr_controllers && ctrl_stack.input_roots[i] > 0
					&& npe_int_set_contains(ser_nos, nr_ser, ctrl_stack.input_roots[i])) {
				ctrl_input_roots[i] = ctrl_stack.input_roots[i];
			} else {
				ctrl_input_roots[i] = next_synth++;
				synth_ctrl_input[i] = true;
			}
		}

		/* In v7, controller ownership is restored solely via root-descendant
		 * traversal on reload. If a non-root part has no serialized parent
		 * (e.g. pre-v2 detached parts or detached multi-controller parts),
		 * fall back to XPE rather than dropping ownership or injecting
		 * synthetic roots into pre-v2 parts_list. */
		for (int i = 0; i < nr_ser; i++) {
			const struct parts *p = ser_parts[i];
			bool is_root = (p->no == overlay_id || p->no == overlay_input_root);
			for (int c = 0; c < ctrl_cnt && !is_root; c++) {
				if (p->no == ctrl_ids[c] || p->no == ctrl_input_roots[c])
					is_root = true;
			}
			if (is_root)
				continue;
			bool has_ser_parent = p->parent && npe_int_set_contains(ser_nos, nr_ser, p->parent->no);
			if (!has_ser_parent && (!parts_v2 || ctrl_cnt > 1 || p->controller_no != 0)) {
				free(ser_parts);
				free(ser_nos);
				free(ctrl_ids);
				free(ctrl_input_roots);
				free(synth_ctrl_root);
				free(synth_ctrl_input);
				npe_writer_free(&w);
				return false;
			}
		}
	}

	/* Snapshot foreground motion state if not a BackScene */
	bool is_motion = false;
	int motion_t = 0, motion_end_t = 0;
	const struct parts_motion_list *global_motions = NULL;
	const struct sound_motion_list *sound_motions = NULL;
	if (!backscene && !parts_current->background && parts_motion_save_snapshot_fn) {
		parts_motion_save_snapshot_fn(&is_motion, &motion_t, &motion_end_t,
				&global_motions, &sound_motions);
	}

	/* 1. Version prefix (v1..v7 only; Rance 09 v0 has NO version prefix) */
	if (w.version >= 1)
		npe_write_i32(&w, w.version);

	/* 2. PartsScene header */
	npe_write_bool(&w, is_motion);
	npe_write_i32(&w, is_motion ? motion_t : 0);
	npe_write_i32(&w, motion_end_t);
	npe_write_part_motion_list(&w, global_motions, PARTS_MOTION_VIBRATION_SIZE, 0, NPE_MVAL_INT);
	npe_write_part_motion_list(&w, global_motions, PARTS_MOTION_VIBRATION_SIZE, 1, NPE_MVAL_INT);
	npe_write_scene_sound_motion_list(&w, sound_motions);
	if (w.version >= 7)
		npe_write_i32(&w, 0); /* paused_is_motion_stack */
	npe_write_i32(&w, 0); /* paused_motion_time_stack */
	npe_write_i32(&w, 0); /* paused_motion_end_time_stack */

	/* 3. CGUIControllerStack */
	struct string *click_miss = PE_GetClickMissSoundName();
	npe_write_sound_name(&w, click_miss, 0);
	free_string(click_miss);

	/* CAlphaClipperManager: unique (clipper_pno, refcount) pairs */
	struct { int pno; int ref; } *clippers = NULL;
	int nr_clippers = 0, cap_clippers = 0;
	for (int i = 0; i < nr_ser; i++) {
		int cno = ser_parts[i]->alpha_clipper_parts_no;
		if (cno <= 0)
			continue;
		int found = -1;
		for (int j = 0; j < nr_clippers; j++) {
			if (clippers[j].pno == cno) { found = j; break; }
		}
		if (found >= 0) {
			clippers[found].ref++;
		} else {
			if (nr_clippers >= cap_clippers) {
				cap_clippers = cap_clippers ? cap_clippers * 2 : 16;
				clippers = xrealloc(clippers, (size_t)cap_clippers * sizeof(*clippers));
			}
			clippers[nr_clippers].pno = cno;
			clippers[nr_clippers].ref = 1;
			nr_clippers++;
		}
	}
	npe_write_i32(&w, nr_clippers);
	for (int i = 0; i < nr_clippers; i++) {
		npe_write_i32(&w, clippers[i].pno);
		npe_write_i32(&w, clippers[i].ref);
	}
	free(clippers);

	int active_ctrl_id = ctrl_ids[ctrl_cnt - 1];
	if (ctrl_stack.active == PARTS_CONTROLLER_SYSTEM_OVERLAY)
		active_ctrl_id = overlay_id;
	else if (ctrl_stack.active >= 0 && ctrl_stack.active < ctrl_cnt)
		active_ctrl_id = ctrl_ids[ctrl_stack.active];

	if (w.version == 0) {
		/* Rance 09: per-controller inline component lists */
		npe_write_i32(&w, active_ctrl_id);
		npe_write_i32(&w, overlay_id);
		/* Overlay controller */
		npe_write_bool(&w, true);
		npe_write_bool(&w, false);
		npe_write_i32(&w, 0);
		npe_write_i32(&w, 0);
		int ov_cnt = 0;
		for (int i = 0; i < nr_ser; i++)
			if (ser_parts[i]->controller_no == PARTS_CONTROLLER_SYSTEM_OVERLAY)
				ov_cnt++;
		npe_write_i32(&w, ov_cnt);
		for (int i = 0; i < nr_ser; i++) {
			if (ser_parts[i]->controller_no != PARTS_CONTROLLER_SYSTEM_OVERLAY)
				continue;
			npe_write_i32(&w, 1);
			npe_write_i32(&w, ser_parts[i]->no);
			npe_write_single_part(&w, ser_parts[i], ser_nos, nr_ser,
					ser_parts[i]->no == overlay_id, is_motion, motion_t);
		}
		/* Stack controllers */
		npe_write_i32(&w, ctrl_cnt);
		for (int c = 0; c < ctrl_cnt; c++) {
			npe_write_i32(&w, ctrl_ids[c]);
			npe_write_bool(&w, true);
			npe_write_bool(&w, false);
			npe_write_i32(&w, 0);
			npe_write_i32(&w, 0);
			int c_cnt = 0;
			for (int i = 0; i < nr_ser; i++) {
				int pc = ser_parts[i]->controller_no;
				if (pc == c || (c == 0 && pc != PARTS_CONTROLLER_SYSTEM_OVERLAY && (pc < 0 || pc >= ctrl_cnt)))
					c_cnt++;
			}
			npe_write_i32(&w, c_cnt);
			for (int i = 0; i < nr_ser; i++) {
				int pc = ser_parts[i]->controller_no;
				if (!(pc == c || (c == 0 && pc != PARTS_CONTROLLER_SYSTEM_OVERLAY && (pc < 0 || pc >= ctrl_cnt))))
					continue;
				npe_write_i32(&w, 1);
				npe_write_i32(&w, ser_parts[i]->no);
				npe_write_single_part(&w, ser_parts[i], ser_nos, nr_ser,
						ser_parts[i]->no == ctrl_ids[c], is_motion, motion_t);
			}
		}
	} else {
		/* v7 (Rance 03 / Evenicle): single scene-level component list */
		int extra_synth = (synth_overlay_root ? 1 : 0) + (synth_overlay_input ? 1 : 0);
		for (int i = 0; i < ctrl_cnt; i++) {
			if (synth_ctrl_root[i]) extra_synth++;
			if (synth_ctrl_input[i]) extra_synth++;
		}
		npe_write_i32(&w, nr_ser + extra_synth);
		for (int i = 0; i < nr_ser; i++) {
			const struct parts *p = ser_parts[i];
			bool is_root = (p->no == overlay_id);
			for (int c = 0; c < ctrl_cnt && !is_root; c++) {
				if (p->no == ctrl_ids[c])
					is_root = true;
			}
			npe_write_i32(&w, 1);
			npe_write_i32(&w, p->no);
			npe_write_single_part(&w, p, ser_nos, nr_ser, is_root, is_motion, motion_t);
		}
		if (synth_overlay_root) {
			npe_write_i32(&w, 1);
			npe_write_i32(&w, overlay_id);
			npe_write_synth_part(&w, false, config.view_width, config.view_height, NULL, 0);
		}
		if (synth_overlay_input) {
			npe_write_i32(&w, 1);
			npe_write_i32(&w, overlay_input_root);
			npe_write_synth_part(&w, true, config.view_width, config.view_height, NULL, 0);
		}
		for (int c = 0; c < ctrl_cnt; c++) {
			if (synth_ctrl_root[c]) {
				npe_write_i32(&w, 1);
				npe_write_i32(&w, ctrl_ids[c]);
				npe_write_synth_part(&w, false, config.view_width, config.view_height, NULL, 0);
			}
			if (synth_ctrl_input[c]) {
				npe_write_i32(&w, 1);
				npe_write_i32(&w, ctrl_input_roots[c]);
				npe_write_synth_part(&w, true, config.view_width, config.view_height, NULL, 0);
			}
		}

		/* Controller stack headers */
		npe_write_i32(&w, active_ctrl_id);
		npe_write_i32(&w, overlay_input_root);
		npe_write_i32(&w, overlay_id);
		npe_write_bool(&w, true);
		npe_write_bool(&w, false);
		npe_write_i32(&w, 0);
		npe_write_i32(&w, 0);
		npe_write_i32(&w, ctrl_cnt);
		for (int c = 0; c < ctrl_cnt; c++) {
			npe_write_i32(&w, ctrl_input_roots[c]);
			npe_write_i32(&w, ctrl_ids[c]);
			npe_write_bool(&w, true);
			npe_write_bool(&w, false);
			npe_write_i32(&w, 0);
			npe_write_i32(&w, 0);
		}
	}

	/* 4. CGUIMessageList (empty queues) */
	npe_write_i32(&w, 0);
	if (w.version >= 6)
		npe_write_i32(&w, 0);

	/* 5. CActivityDataList (empty) */
	npe_write_i32(&w, 0);

	free(ser_parts);
	free(ser_nos);
	free(ctrl_ids);
	free(ctrl_input_roots);
	free(synth_ctrl_root);
	free(synth_ctrl_input);

	if (w.error) {
		npe_writer_free(&w);
		return false;
	}

	struct page *saved = npe_compress_to_page(w.data, w.size);
	npe_writer_free(&w);
	if (!saved)
		return false;
	if (*buffer) {
		delete_page_vars(*buffer);
		free_page(*buffer);
	}
	*buffer = saved;
	return true;
}

bool PE_SavePartsNative(int parts_no, struct page **buffer)
{
	if (parts_no <= 0 || !buffer)
		return false;
	enum npe_write_profile prof = npe_detect_write_profile();
	if (prof == NPE_WRITE_NONE)
		return false;
	struct parts *parts = parts_try_get(parts_no);
	if (!parts)
		return false;
	parts_cg_async_flush_part(parts_no);
	PE_UpdateComponent(0);

	struct native_pe_writer w;
	npe_writer_init(&w, prof);
	if (!npe_part_is_native_supported(parts, w.max_cproc_op)) {
		npe_writer_free(&w);
		return false;
	}
	if (w.version >= 1)
		npe_write_i32(&w, w.version);
	npe_write_single_part(&w, parts, NULL, 0, false, false, 0);
	if (w.error) {
		npe_writer_free(&w);
		return false;
	}
	struct page *saved = npe_compress_to_page(w.data, w.size);
	npe_writer_free(&w);
	if (!saved)
		return false;
	if (*buffer) {
		delete_page_vars(*buffer);
		free_page(*buffer);
	}
	*buffer = saved;
	return true;
}
