/* PC export converter for xsystem4 RSM (< v14) resume saves.
 *
 * Included by savedata.c. Must stay pure data-only (libsys4 + zlib + libc)
 * so standalone builds (Switch Hub, iOS/Android SaveManager, native unit tests)
 * compile without GL, SDL, VM, or parts runtime dependencies.
 *
 * Performs five idempotent transformations when exporting System 4.0-4.3 RSM saves
 * (Rance 03, Evenicle, Rance 09 / Blade Briders, Rance 01, Rance Quest):
 *   1. Unpacked AnteaterADVEngine "ADL\0" v2 -> native packed binary "ADL\0" v1,
 *      and legacy 2-byte-packed "ADL\0" v0 strings -> native 1-signed-byte-per-int
 *      (+ trailing m_nCurrentWindow when required by the game's .ain).
 *   2. Unpacked PartsEngine "XPE\0" / "XPP2\0" arrays -> native zlib binary
 *      PartsEngine v7 (Rance 03 / Evenicle) or unversioned v0 (Rance 09),
 *      falling back cleanly to leaving the array untouched if it uses any
 *      non-native feature (active 3DLayer, pixel snapshot, unsupported CP ops,
 *      Flash, Panel, MessageWindow, Slider, or Sys43 user components).
 *   3. Missing native Windows Sys42/Sys43 DG_CALL VM stack cursor slots ->
 *      inserted idempotently after each active DG_CALL delegate handle slot.
 *   4. Legacy xsystem4 RSAVE_METHOD_CALL frames with negative struct_ptr ->
 *      converted to RSAVE_ENTRY_POINT / RSAVE_FUNCTION_CALL.
 *   5. Untyped empty RSAVE_ARRAY (data_type == 0) / AIN_REF_ARRAY_* / empty
 *      AIN_DELEGATE mis-tagged as RSAVE_ARRAY -> repaired via .ain heap graph
 *      inference (rsm_heap_repair.inc) so Windows Sys42/Sys43 A_PUSHBACK /
 *      GrowArray / DG_* never fail on restored arrays or delegates.
 */

#include "system4/instructions.h"
#include "system4/little_endian.h"
#include "ain_stack_analysis.inc"
#include "rsm_heap_repair.inc"

#define RSM_PC_MAX_COUNT 1000000
#define RSM_PC_MAX_UNCOMP (64u * 1024u * 1024u)
#define RSM_CP_PIXELS_MAGIC 0x43505031

enum rsm_pc_pe_profile {
	RSM_PE_PROF_NONE = 0,
	RSM_PE_PROF_V7_RANCE03,
	RSM_PE_PROF_V7_EVENICLE,
	RSM_PE_PROF_V0_RANCE09,
};

struct rsm_pc_profile {
	enum rsm_pc_pe_profile pe;
	bool pe_verified;
	bool adl_has_window;
	bool adl_str_voices;
};

static inline int32_t rsm_roundf_i32(float f)
{
	if (!(f == f) || f < -2147483000.0f || f > 2147483000.0f)
		return 0;
	return (int32_t)(f >= 0.0f ? (f + 0.5f) : (f - 0.5f));
}

static inline int32_t rsm_clamp_u8(int32_t v)
{
	if (v < 0) return 0;
	if (v > 255) return 255;
	return v;
}

/* ============================================================================
 * Little-endian byte buffer writer & iarray reader
 * ============================================================================ */

struct rsm_bw {
	uint8_t *data;
	size_t size;
	size_t cap;
	bool error;
};

static void rsm_bw_init(struct rsm_bw *w, size_t init_cap)
{
	w->cap = init_cap > 64 ? init_cap : 1024;
	w->data = malloc(w->cap);
	w->size = 0;
	w->error = (w->data == NULL);
}

static void rsm_bw_free(struct rsm_bw *w)
{
	free(w->data);
	w->data = NULL;
	w->size = 0;
	w->cap = 0;
}

static void rsm_bw_reserve(struct rsm_bw *w, size_t extra)
{
	if (w->error)
		return;
	if (w->size > RSM_PC_MAX_UNCOMP || extra > RSM_PC_MAX_UNCOMP - w->size) {
		w->error = true;
		return;
	}
	if (w->size + extra <= w->cap)
		return;
	size_t ncap = w->cap ? w->cap * 2 : 1024;
	while (ncap < w->size + extra)
		ncap *= 2;
	uint8_t *nd = realloc(w->data, ncap);
	if (!nd) {
		w->error = true;
		return;
	}
	w->data = nd;
	w->cap = ncap;
}

static void rsm_bw_u8(struct rsm_bw *w, uint8_t v)
{
	rsm_bw_reserve(w, 1);
	if (!w->error)
		w->data[w->size++] = v;
}

static void rsm_bw_bool(struct rsm_bw *w, bool v)
{
	rsm_bw_u8(w, v ? 1 : 0);
}

static void rsm_bw_i32(struct rsm_bw *w, int32_t v)
{
	rsm_bw_reserve(w, 4);
	if (!w->error) {
		LittleEndian_putDW(w->data, w->size, (uint32_t)v);
		w->size += 4;
	}
}

static void rsm_bw_f32(struct rsm_bw *w, float f)
{
	union { float f; int32_t i; } u = { .f = (f == f) ? f : 0.0f };
	rsm_bw_i32(w, u.i);
}

static void rsm_bw_cstr(struct rsm_bw *w, const char *s)
{
	if (!s) s = "";
	size_t len = strlen(s);
	rsm_bw_reserve(w, len + 1);
	if (!w->error) {
		if (len > 0)
			memcpy(w->data + w->size, s, len);
		w->data[w->size + len] = 0;
		w->size += len + 1;
	}
}

struct rsm_ir {
	const int32_t *slots;
	int32_t n;
	int32_t pos;
	bool err;
};

static int32_t rsm_ir_i32(struct rsm_ir *r)
{
	if (r->err || r->pos < 0 || r->pos >= r->n) {
		r->err = true;
		return 0;
	}
	return r->slots[r->pos++];
}

static float rsm_ir_f32(struct rsm_ir *r)
{
	union { int32_t i; float f; } u = { .i = rsm_ir_i32(r) };
	return u.f;
}

/* Decode an iarray NUL-terminated string (handles both legacy 2-byte-packed
 * SJIS/GBK chars and native Windows 1-signed-byte-per-int32 chars). */
static char *rsm_ir_str(struct rsm_ir *r, bool *saw_packed_out)
{
	if (r->err)
		return NULL;
	size_t cap = 64, len = 0;
	char *buf = malloc(cap);
	if (!buf) {
		r->err = true;
		return NULL;
	}
	for (;;) {
		int32_t c = rsm_ir_i32(r);
		if (r->err) {
			free(buf);
			return NULL;
		}
		if (c == 0)
			break;
		if (len + 3 > cap) {
			cap *= 2;
			char *nb = realloc(buf, cap);
			if (!nb) {
				free(buf);
				r->err = true;
				return NULL;
			}
			buf = nb;
		}
		if (c > 0xff && c <= 0xffff) {
			if (saw_packed_out)
				*saw_packed_out = true;
			buf[len++] = (char)(uint8_t)(c & 0xff);
			buf[len++] = (char)(uint8_t)((c >> 8) & 0xff);
		} else {
			buf[len++] = (char)(uint8_t)(c & 0xff);
		}
	}
	buf[len] = '\0';
	return buf;
}

static void rsm_ir_skip_str(struct rsm_ir *r, bool *saw_packed_out)
{
	while (!r->err) {
		int32_t c = rsm_ir_i32(r);
		if (c == 0)
			break;
		if (c > 0xff && c <= 0xffff && saw_packed_out)
			*saw_packed_out = true;
	}
}

/* Replace rs->heap[heap_idx] (an RSAVE_ARRAY) with a new int32[] payload,
 * preserving ref/seq/type metadata. */
static bool rsm_replace_heap_iarray(struct rsave *rs, int32_t heap_idx,
		const int32_t *new_slots, int32_t new_nr_slots)
{
	struct rsave_heap_array *old = rs->heap[heap_idx];
	size_t alloc_slots = new_nr_slots > 0 ? (size_t)new_nr_slots : 0;
	struct rsave_heap_array *na = calloc(1, sizeof(*na) + alloc_slots * sizeof(int32_t));
	if (!na)
		return false;
	na->tag = RSAVE_ARRAY;
	na->ref = old->ref;
	na->seq = old->seq;
	na->rank_minus_1 = old->rank_minus_1;
	na->data_type = old->data_type;
	na->struct_type = old->struct_type;
	if (old->struct_type.name)
		na->struct_type.name = xstrdup(old->struct_type.name);
	na->root_rank = old->root_rank;
	na->is_not_empty = new_nr_slots > 0 ? 1 : 0;
	na->nr_slots = new_nr_slots;
	if (new_nr_slots > 0)
		memcpy(na->slots, new_slots, (size_t)new_nr_slots * sizeof(int32_t));
	free(old->struct_type.name);
	free(old);
	rs->heap[heap_idx] = na;
	return true;
}

/* ============================================================================
 * Target game profile detection from ext_ain (or unambiguous RSM heuristics)
 * ============================================================================ */

static const struct ain_library *rsm_ain_find_lib(const struct ain *a, const char *name)
{
	if (!a || !a->libraries || a->nr_libraries <= 0)
		return NULL;
	for (int i = 0; i < a->nr_libraries; i++) {
		if (a->libraries[i].name && strcmp(a->libraries[i].name, name) == 0)
			return &a->libraries[i];
	}
	return NULL;
}

static const struct ain_hll_function *rsm_lib_find_func(const struct ain_library *lib, const char *fname)
{
	if (!lib || !lib->functions || lib->nr_functions <= 0)
		return NULL;
	for (int i = 0; i < lib->nr_functions; i++) {
		if (lib->functions[i].name && strcmp(lib->functions[i].name, fname) == 0)
			return &lib->functions[i];
	}
	return NULL;
}

static struct rsm_pc_profile rsm_detect_pc_profile(const struct rsave *rs, const struct ain *ext_ain)
{
	struct rsm_pc_profile prof = {0};
	if (!rs || rs->version >= 14 || rs->comments_only)
		return prof;

	if (ext_ain) {
		if (ext_ain->version < 6 || ext_ain->version >= 11)
			return prof;
		const struct ain_library *pe = rsm_ain_find_lib(ext_ain, "PartsEngine");
		const struct ain_library *gui = rsm_ain_find_lib(ext_ain, "GUIEngine");
		const struct ain_library *ant = rsm_ain_find_lib(ext_ain, "AnteaterADVEngine");
		if (pe) {
			if (rsm_lib_find_func(pe, "SaveBackScene")) {
				if (rsm_lib_find_func(pe, "SetWantSaveBackScene"))
					prof.pe = RSM_PE_PROF_V7_RANCE03;
				else
					prof.pe = RSM_PE_PROF_V7_EVENICLE;
				prof.pe_verified = true;
			} else if (rsm_lib_find_func(pe, "SaveWithoutHideParts") && !gui) {
				prof.pe = RSM_PE_PROF_V0_RANCE09;
				prof.pe_verified = true;
			}
		}
		if (ant) {
			const struct ain_hll_function *f_add = rsm_lib_find_func(ant, "ADVLogList_AddText");
			if (f_add && f_add->nr_arguments == 2 && f_add->arguments[1].type.data == AIN_INT)
				prof.adl_has_window = true;
			const struct ain_hll_function *f_voice = rsm_lib_find_func(ant, "ADVLogList_AddVoice");
			if (f_voice && f_voice->nr_arguments == 1 && f_voice->arguments[0].type.data == AIN_STRING)
				prof.adl_str_voices = true;
		}
		return prof;
	}

	/* Without .ain, infer Rance 03 / Evenicle v7 ONLY if rsm v9 contains unpacked ADL v2 */
	if (rs->version == 9) {
		for (int32_t i = 0; i < rs->nr_heap_objs; i++) {
			enum rsave_heap_tag *tag = rs->heap[i];
			if (!tag || *tag != RSAVE_ARRAY)
				continue;
			const struct rsave_heap_array *a = rs->heap[i];
			if (a->nr_slots >= 5
					&& a->slots[0] == 'A' && a->slots[1] == 'D'
					&& a->slots[2] == 'L' && a->slots[3] == 0 && a->slots[4] == 2) {
				prof.pe = RSM_PE_PROF_V7_RANCE03;
				prof.adl_has_window = true;
				prof.adl_str_voices = true;
				break;
			}
		}
	}
	return prof;
}

/* ============================================================================
 * 1. AnteaterADVEngine "ADL\0" v2 -> packed v1, and v0 signed-byte fixup
 * ============================================================================ */

static bool rsm_validate_unpacked_adl(const struct rsave_heap_array *a, int ver, bool single_voice,
		bool *saw_packed_out, bool *had_window_out)
{
	struct rsm_ir r = { .slots = a->slots, .n = a->nr_slots, .pos = 5, .err = false };
	bool saw_packed = false;
	int32_t nr_pages = rsm_ir_i32(&r);
	if (r.err || nr_pages < 0 || nr_pages > 10000)
		return false;
	for (int32_t i = 0; i < nr_pages; i++) {
		int32_t nr_lines = rsm_ir_i32(&r);
		if (r.err || nr_lines < 0 || nr_lines > 10000)
			return false;
		for (int32_t j = 0; j < nr_lines; j++) {
			rsm_ir_skip_str(&r, &saw_packed);
			if (r.err) return false;
		}
		if (single_voice) {
			(void)rsm_ir_i32(&r);
			if (r.err) return false;
		} else {
			int32_t nr_voices = rsm_ir_i32(&r);
			if (r.err || nr_voices < 0 || nr_voices > 10000)
				return false;
			if (ver == 2) {
				for (int32_t j = 0; j < nr_voices; j++) {
					rsm_ir_skip_str(&r, &saw_packed);
					if (r.err) return false;
				}
			} else {
				if (nr_voices > r.n - r.pos)
					return false;
				r.pos += nr_voices;
			}
		}
	}
	int32_t en = rsm_ir_i32(&r);
	if (r.err || (en != 0 && en != 1))
		return false;
	bool had_win = false;
	if (r.pos < r.n) {
		(void)rsm_ir_i32(&r);
		if (r.err || r.pos != r.n)
			return false;
		had_win = true;
	}
	if (saw_packed_out) *saw_packed_out = saw_packed;
	if (had_window_out) *had_window_out = had_win;
	return true;
}

static bool rsm_convert_adl_array(struct rsave *rs, int32_t heap_idx,
		const struct rsm_pc_profile *prof)
{
	const struct rsave_heap_array *a = rs->heap[heap_idx];
	if (a->nr_slots < 6 || a->slots[0] != 'A' || a->slots[1] != 'D'
			|| a->slots[2] != 'L' || a->slots[3] != 0)
		return false;
	int32_t ver = a->slots[4];

	if (ver == 2) {
		bool had_win = false;
		if (!rsm_validate_unpacked_adl(a, 2, false, NULL, &had_win))
			return false;
		struct rsm_ir r = { .slots = a->slots, .n = a->nr_slots, .pos = 5, .err = false };
		struct rsm_bw w;
		rsm_bw_init(&w, 4096);
		rsm_bw_u8(&w, 'A'); rsm_bw_u8(&w, 'D'); rsm_bw_u8(&w, 'L'); rsm_bw_u8(&w, 0);
		rsm_bw_i32(&w, 1); /* native PC packed v1 */
		int32_t nr_pages = rsm_ir_i32(&r);
		rsm_bw_i32(&w, nr_pages);
		for (int32_t i = 0; i < nr_pages && !r.err && !w.error; i++) {
			int32_t nr_lines = rsm_ir_i32(&r);
			rsm_bw_i32(&w, nr_lines);
			for (int32_t j = 0; j < nr_lines; j++) {
				char *s = rsm_ir_str(&r, NULL);
				if (!s) break;
				rsm_bw_cstr(&w, s);
				free(s);
			}
			int32_t nr_voices = rsm_ir_i32(&r);
			rsm_bw_i32(&w, nr_voices);
			for (int32_t j = 0; j < nr_voices; j++) {
				char *s = rsm_ir_str(&r, NULL);
				if (!s) break;
				rsm_bw_cstr(&w, s);
				free(s);
			}
		}
		int32_t en = rsm_ir_i32(&r);
		int32_t win = had_win ? rsm_ir_i32(&r) : 0;
		rsm_bw_u8(&w, en ? 1 : 0);
		rsm_bw_i32(&w, win);
		while (!w.error && (w.size & 3))
			rsm_bw_u8(&w, 0);

		if (r.err || w.error || r.pos != r.n) {
			rsm_bw_free(&w);
			return false;
		}
		int32_t nr_words = (int32_t)(w.size / 4);
		int32_t *words = malloc((size_t)nr_words * sizeof(int32_t));
		if (!words) {
			rsm_bw_free(&w);
			return false;
		}
		for (int32_t i = 0; i < nr_words; i++)
			words[i] = (int32_t)LittleEndian_getDW(w.data, (size_t)i * 4);
		rsm_bw_free(&w);
		bool ok = rsm_replace_heap_iarray(rs, heap_idx, words, nr_words);
		free(words);
		return ok;
	}

	if (ver == 0) {
		bool saw_packed = false, had_win = false, single_voice = false;
		if (!rsm_validate_unpacked_adl(a, 0, false, &saw_packed, &had_win)) {
			if (rsm_validate_unpacked_adl(a, 0, true, &saw_packed, &had_win))
				single_voice = true;
			else
				return false;
		}
		bool need_win = (!single_voice && prof->adl_has_window && !had_win);
		if (!saw_packed && !need_win)
			return false;

		struct rsm_ir r = { .slots = a->slots, .n = a->nr_slots, .pos = 5, .err = false };
		int32_t cap = a->nr_slots * 2 + 16;
		int32_t *out = malloc((size_t)cap * sizeof(int32_t));
		if (!out)
			return false;
		int32_t len = 0;
		#define ADL_PUSH(val) do { \
			if (len >= cap) { \
				cap *= 2; \
				int32_t *no = realloc(out, (size_t)cap * sizeof(int32_t)); \
				if (!no) { free(out); return false; } \
				out = no; \
			} \
			out[len++] = (val); \
		} while (0)

		ADL_PUSH('A'); ADL_PUSH('D'); ADL_PUSH('L'); ADL_PUSH(0); ADL_PUSH(0);
		int32_t nr_pages = rsm_ir_i32(&r);
		ADL_PUSH(nr_pages);
		for (int32_t i = 0; i < nr_pages; i++) {
			int32_t nr_lines = rsm_ir_i32(&r);
			ADL_PUSH(nr_lines);
			for (int32_t j = 0; j < nr_lines; j++) {
				char *s = rsm_ir_str(&r, NULL);
				if (!s) { free(out); return false; }
				for (const char *p = s; *p; p++)
					ADL_PUSH((int32_t)(int8_t)*p);
				ADL_PUSH(0);
				free(s);
			}
			if (single_voice) {
				ADL_PUSH(rsm_ir_i32(&r));
			} else {
				int32_t nr_voices = rsm_ir_i32(&r);
				ADL_PUSH(nr_voices);
				for (int32_t j = 0; j < nr_voices; j++)
					ADL_PUSH(rsm_ir_i32(&r));
			}
		}
		ADL_PUSH(rsm_ir_i32(&r)); /* enabled */
		if (had_win)
			ADL_PUSH(rsm_ir_i32(&r));
		else if (need_win)
			ADL_PUSH(0);
		#undef ADL_PUSH

		bool ok = (!r.err && r.pos == r.n) && rsm_replace_heap_iarray(rs, heap_idx, out, len);
		free(out);
		return ok;
	}

	return false;
}

/* ============================================================================
 * 2. PartsEngine "XPE\0" / "XPP2\0" -> Native PC v7 / v0 zlib binary converter
 * ============================================================================ */

struct rsm_ts {
	int32_t face;
	float size, bold_width;
	int32_t weight;
	float edge_left, edge_up, edge_right, edge_down;
	int32_t color[4];
	int32_t edge_color[4];
	float scale_x, space_scale_x, font_spacing;
};

struct rsm_xpe_font {
	int32_t src_idx; /* used by XPP2 font remapping */
	int32_t type;
	int32_t cg_no;
	int32_t width[12];
	char *cg_name;
};

struct rsm_xpe_cp_op {
	int32_t type;
	int32_t i[13];
	char *str;
	struct rsm_ts ts;
};

struct rsm_xpe_state {
	int32_t type;
	int32_t w, h;
	int32_t surface_area[4];
	/* CG / ANIM / GAUGE / FLAT / NUMERAL / RECT */
	int32_t i0, i1, i2, i3, i4, i5;
	float f0, f1, f2;
	char *str0;
	/* TEXT */
	struct rsm_ts ts;
	char *text_joined;
	/* RECT */
	int32_t rect_custom;
	int32_t rect_pts[8];
	int32_t rect_is_cg;
	/* LAYOUT_BOX */
	int32_t lb_type, lb_wrap, lb_align, lb_pad[4];
	float lb_wrap_size;
	/* CPROC */
	struct rsm_xpe_cp_op *cp_ops;
	int32_t nr_cp_ops;
};

struct rsm_xpe_motion {
	int32_t type;
	int32_t bi[4], ei[4];
	float bf, ef;
	char *cg_name;
	int32_t begin_time, end_time;
};

struct rsm_xpe_widget {
	bool present;
	int32_t enabled, width, height, color[3], text_origin;
	char *cg_name, *flat_name, *text;
	struct rsm_ts ts;
	int32_t line_space, checked, button_mode;
};

struct rsm_xpe_scrollbar {
	bool present;
	int32_t horizontal, width, height, before, after, total, view, pos, step;
	float rate;
	char *cg_name, *flat_name;
};

struct rsm_xpe_part {
	int32_t no;
	struct rsm_xpe_state states[3];
	/* local params */
	int32_t z, show, alpha;
	float pos_x, pos_y, scale_x, scale_y, rot_x, rot_y, rot_z;
	int32_t add_color[4], mul_color[4];
	/* attrs */
	int32_t parent_no, delegate_index, sprite_deform;
	int32_t clickable, on_cursor_sound, on_click_sound;
	char *sound_names[3];
	int32_t origin_mode, position_is_ratio, want_save;
	int32_t linked_to, draw_filter, message_window, alpha_clipper;
	int32_t controller_no, pass_cursor, lock_input_state;
	int32_t margin[4], draggable, component_type;
	struct rsm_xpe_widget widget;
	struct rsm_xpe_scrollbar scrollbar;
	int32_t scroll_links[3], checkbox_show_link;
	int32_t *radio_children, nr_radio_children;
	char *text_box_text;
	int32_t text_box_read_only, text_box_max_length;
	int32_t enable_speed_up;
	struct rsm_xpe_motion *motions;
	int32_t nr_motions;
	/* derived children list */
	int32_t *children;
	int32_t nr_children, cap_children;
};

static void rsm_read_ts(struct rsm_ir *r, struct rsm_ts *ts)
{
	ts->face = rsm_ir_i32(r);
	ts->size = rsm_ir_f32(r);
	ts->bold_width = rsm_ir_f32(r);
	ts->weight = rsm_ir_i32(r);
	ts->edge_left = rsm_ir_f32(r);
	ts->edge_up = rsm_ir_f32(r);
	ts->edge_right = rsm_ir_f32(r);
	ts->edge_down = rsm_ir_f32(r);
	for (int i = 0; i < 4; i++) ts->color[i] = rsm_ir_i32(r);
	for (int i = 0; i < 4; i++) ts->edge_color[i] = rsm_ir_i32(r);
	ts->scale_x = rsm_ir_f32(r);
	ts->space_scale_x = rsm_ir_f32(r);
	ts->font_spacing = rsm_ir_f32(r);
}

static void rsm_skip_flat_layer(struct rsm_ir *r, int depth)
{
	if (r->err || depth > 64) { r->err = true; return; }
	if (!rsm_ir_i32(r))
		return;
	for (int i = 0; i < 5; i++) (void)rsm_ir_i32(r);
	int32_t n_tl = rsm_ir_i32(r);
	if (r->err || n_tl < 0 || n_tl > 100000) { r->err = true; return; }
	for (int32_t i = 0; i < n_tl; i++) { (void)rsm_ir_i32(r); (void)rsm_ir_i32(r); }
	int32_t nb = rsm_ir_i32(r);
	if (r->err || nb < 0 || nb > 100000) { r->err = true; return; }
	for (int32_t i = 0; i < nb; i++) {
		for (int k = 0; k < 8; k++) (void)rsm_ir_i32(r);
		int32_t ac = rsm_ir_i32(r);
		if (r->err || ac < 0 || ac > 1024 || ac * 25 > r->n - r->pos) { r->err = true; return; }
		r->pos += ac * 25;
	}
	for (int32_t i = 0; i < n_tl; i++)
		rsm_skip_flat_layer(r, depth + 1);
}

static void rsm_xpe_part_free(struct rsm_xpe_part *p)
{
	if (!p) return;
	for (int s = 0; s < 3; s++) {
		free(p->states[s].str0);
		free(p->states[s].text_joined);
		if (p->states[s].cp_ops) {
			for (int32_t i = 0; i < p->states[s].nr_cp_ops; i++)
				free(p->states[s].cp_ops[i].str);
			free(p->states[s].cp_ops);
		}
	}
	for (int i = 0; i < 3; i++) free(p->sound_names[i]);
	free(p->widget.cg_name);
	free(p->widget.flat_name);
	free(p->widget.text);
	free(p->scrollbar.cg_name);
	free(p->scrollbar.flat_name);
	free(p->radio_children);
	free(p->text_box_text);
	if (p->motions) {
		for (int32_t i = 0; i < p->nr_motions; i++)
			free(p->motions[i].cg_name);
		free(p->motions);
	}
	free(p->children);
}

static bool rsm_read_xpe_state(struct rsm_ir *r, struct rsm_xpe_state *st,
		int version, int max_cproc_op, bool allow_movie)
{
	memset(st, 0, sizeof(*st));
	st->type = rsm_ir_i32(r);
	st->w = rsm_ir_i32(r);
	st->h = rsm_ir_i32(r);
	(void)rsm_ir_i32(r); (void)rsm_ir_i32(r); /* origin_offset */
	for (int i = 0; i < 4; i++) (void)rsm_ir_i32(r); /* hitbox */
	for (int i = 0; i < 4; i++) st->surface_area[i] = rsm_ir_i32(r);
	if (r->err) return false;

	switch (st->type) {
	case 0: /* UNINIT */
		return true;
	case 10: /* MOVIE */
		return allow_movie;
	case 1: /* CG */
		st->i0 = rsm_ir_i32(r); /* cg_no */
		st->str0 = rsm_ir_str(r, NULL);
		return !r->err;
	case 2: /* TEXT */ {
		st->i0 = rsm_ir_i32(r); /* line_space */
		rsm_read_ts(r, &st->ts);
		int32_t nl = rsm_ir_i32(r);
		if (r->err || nl < 0 || nl > 100000) { r->err = true; return false; }
		size_t cap = 64, len = 0;
		char *joined = malloc(cap);
		if (!joined) { r->err = true; return false; }
		joined[0] = '\0';
		for (int32_t i = 0; i < nl; i++) {
			char *line = rsm_ir_str(r, NULL);
			if (!line) { free(joined); return false; }
			size_t ll = strlen(line);
			size_t need = len + (i > 0 ? 1 : 0) + ll + 1;
			if (need > cap) {
				while (cap < need) cap *= 2;
				char *nj = realloc(joined, cap);
				if (!nj) { free(line); free(joined); r->err = true; return false; }
				joined = nj;
			}
			if (i > 0) joined[len++] = '\n';
			if (ll > 0) { memcpy(joined + len, line, ll); len += ll; }
			joined[len] = '\0';
			free(line);
		}
		st->text_joined = joined;
		return !r->err;
	}
	case 3: /* ANIMATION */
		st->str0 = rsm_ir_str(r, NULL);
		st->i0 = rsm_ir_i32(r); /* start_no */
		st->i1 = rsm_ir_i32(r); /* nr_frames */
		st->i2 = rsm_ir_i32(r); /* frame_time */
		(void)rsm_ir_i32(r);    /* elapsed */
		(void)rsm_ir_i32(r);    /* current_frame */
		return !r->err;
	case 4: /* NUMERAL */
		st->i0 = rsm_ir_i32(r); /* have_num */
		st->i1 = rsm_ir_i32(r); /* num */
		st->i2 = rsm_ir_i32(r); /* space */
		st->i3 = rsm_ir_i32(r); /* show_comma */
		st->i4 = rsm_ir_i32(r); /* length */
		st->i5 = rsm_ir_i32(r); /* font_no */
		if (version >= 16) {
			st->lb_type = rsm_ir_i32(r);  /* show_type */
			st->lb_wrap = rsm_ir_i32(r);  /* full_pitch */
			st->lb_align = rsm_ir_i32(r); /* show_padding */
			rsm_read_ts(r, &st->ts);
			st->str0 = rsm_ir_str(r, NULL);
		} else {
			st->lb_type = -1;
		}
		return !r->err;
	case 5: /* HGAUGE */
	case 6: /* VGAUGE */
		st->i0 = rsm_ir_i32(r); /* cg_no */
		st->f0 = rsm_ir_f32(r); /* rate */
		if (version >= 29) {
			st->f1 = rsm_ir_f32(r); /* numerator */
			st->f2 = rsm_ir_f32(r); /* denominator */
			(void)rsm_ir_i32(r);    /* reverse */
			st->str0 = rsm_ir_str(r, NULL);
		} else {
			st->f1 = st->f0 * 100.0f;
			st->f2 = 100.0f;
		}
		return !r->err;
	case 7: /* CONSTRUCTION_PROCESS */ {
		int32_t nop = rsm_ir_i32(r);
		if (r->err || nop < 0 || nop > 100000) { r->err = true; return false; }
		if (nop > 0) {
			st->cp_ops = calloc((size_t)nop, sizeof(*st->cp_ops));
			if (!st->cp_ops) { r->err = true; return false; }
			st->nr_cp_ops = nop;
		}
		for (int32_t k = 0; k < nop; k++) {
			struct rsm_xpe_cp_op *op = &st->cp_ops[k];
			op->type = rsm_ir_i32(r);
			if (r->err) return false;
			switch (op->type) {
			case 0: /* CREATE */
			case 1: /* CREATE_PIXEL_ONLY */
				op->i[0] = rsm_ir_i32(r);
				op->i[1] = rsm_ir_i32(r);
				break;
			case 2: /* CG */
				if (version < 5) return false;
				op->str = rsm_ir_str(r, NULL);
				break;
			case 3:  /* FILL */
			case 4:  /* FILL_ALPHA_COLOR */
			case 5:  /* FILL_AMAP */
			case 6:  /* DRAW_RECT */
			case 12: /* FILL_WITH_ALPHA */
				for (int j = 0; j < 8; j++) op->i[j] = rsm_ir_i32(r);
				op->i[8] = version >= 30 ? rsm_ir_i32(r) : 0;
				break;
			case 7:  /* DRAW_CUT_CG */
			case 8:  /* COPY_CUT_CG */
			case 17: /* ALPHA_BLEND_CUT_CG */
			case 18: /* ONLY_ALPHA_CUT_CG */
				if ((op->type == 17 || op->type == 18) && max_cproc_op < 22)
					return false;
				if (version < 5) return false;
				op->str = rsm_ir_str(r, NULL);
				for (int j = 0; j < 9; j++) op->i[j] = rsm_ir_i32(r);
				op->i[9] = version >= 25 ? rsm_ir_i32(r)
					: (op->i[6] != op->i[2] || op->i[7] != op->i[3]);
				break;
			case 9:  /* DRAW_TEXT */
			case 10: /* COPY_TEXT */
				op->str = rsm_ir_str(r, NULL);
				op->i[0] = rsm_ir_i32(r); /* x */
				op->i[1] = rsm_ir_i32(r); /* y */
				op->i[2] = rsm_ir_i32(r); /* line_space */
				rsm_read_ts(r, &op->ts);
				break;
			case 11: /* GRAY_FILTER */
				for (int j = 0; j < 5; j++) op->i[j] = rsm_ir_i32(r);
				break;
			case 13: /* DRAW_LINE */
				for (int j = 0; j < 8; j++) op->i[j] = rsm_ir_i32(r);
				break;
			case 16: /* FILL_GRADATION_HORIZON */
				for (int j = 0; j < 12; j++) op->i[j] = rsm_ir_i32(r);
				op->i[12] = version >= 30 ? rsm_ir_i32(r) : 0;
				break;
			case 22: /* ADD_FILTER */
			case 23: /* MUL_FILTER */
				for (int j = 0; j < 8; j++) op->i[j] = rsm_ir_i32(r);
				break;
			default:
				/* Unsupported non-native CP op (BLEND_CG, ALPHA_BLEND_TEXT,
				 * MUL_AMAP_GRADATION, HBLUR/VBLUR, V14, etc.) -> fallback to XPE! */
				return false;
			}
			if (r->err) return false;
		}
		if (version >= 28) {
			int32_t magic = rsm_ir_i32(r);
			int32_t pres = rsm_ir_i32(r);
			if (r->err || magic != RSM_CP_PIXELS_MAGIC)
				return false;
			if (pres == 1)
				return false; /* non-replayable pixel snapshot -> cannot convert */
			if (pres != 0 && pres != 2)
				return false;
		}
		return !r->err;
	}
	case 9: /* FLAT */
		st->str0 = rsm_ir_str(r, NULL);
		st->f0 = version >= 14 ? rsm_ir_f32(r) : 1.0f; /* fps_rate */
		if (version >= 26) {
			int32_t stopped = rsm_ir_i32(r);
			(void)rsm_ir_i32(r); /* needs_advance */
			(void)rsm_ir_f32(r); /* elapsed */
			int32_t begin_seek_frame = rsm_ir_i32(r);
			int32_t pending_seek_delta = rsm_ir_i32(r);
			rsm_skip_flat_layer(r, 0);
			if (stopped || begin_seek_frame != 0 || pending_seek_delta != 0)
				return false;
		}
		return !r->err;
	case 11: /* RECT_DETECTION */
		if (version >= 13) {
			st->rect_custom = rsm_ir_i32(r);
			for (int i = 0; i < 8; i++) st->rect_pts[i] = rsm_ir_i32(r);
		}
		if (version >= 30) {
			st->rect_is_cg = rsm_ir_i32(r);
			st->str0 = rsm_ir_str(r, NULL);
		}
		return !r->err;
	case 12: /* LAYOUT_BOX */
		st->lb_type = rsm_ir_i32(r);
		st->lb_wrap = rsm_ir_i32(r);
		st->lb_wrap_size = version >= 15 ? rsm_ir_f32(r) : (float)rsm_ir_i32(r);
		st->lb_align = rsm_ir_i32(r);
		for (int i = 0; i < 4; i++) st->lb_pad[i] = rsm_ir_i32(r);
		return !r->err;
	case 13: /* 3DLAYER */
		if (version >= 31 && rsm_ir_i32(r) != 0)
			return false; /* active 3DLayer -> cannot convert */
		return !r->err;
	case 8: /* FLASH (not supported in native v7/v0) */
	default:
		return false;
	}
}

static bool rsm_read_xpe_part(struct rsm_ir *r, struct rsm_xpe_part *p,
		int version, int max_cproc_op, bool allow_movie)
{
	memset(p, 0, sizeof(*p));
	p->parent_no = -1;
	p->on_cursor_sound = -1;
	p->on_click_sound = -1;
	p->want_save = 1;
	p->linked_to = -1;
	p->origin_mode = 1;

	p->no = rsm_ir_i32(r);
	(void)rsm_ir_i32(r); /* active state */
	for (int s = 0; s < 3; s++) {
		if (!rsm_read_xpe_state(r, &p->states[s], version, max_cproc_op, allow_movie))
			return false;
	}

	/* local params */
	p->z = rsm_ir_i32(r);
	p->pos_x = version >= 19 ? rsm_ir_f32(r) : (float)rsm_ir_i32(r);
	p->pos_y = version >= 19 ? rsm_ir_f32(r) : (float)rsm_ir_i32(r);
	p->show = rsm_ir_i32(r);
	p->alpha = rsm_ir_i32(r);
	p->scale_x = rsm_ir_f32(r);
	p->scale_y = rsm_ir_f32(r);
	p->rot_x = rsm_ir_f32(r);
	p->rot_y = rsm_ir_f32(r);
	p->rot_z = rsm_ir_f32(r);
	for (int i = 0; i < 4; i++) p->add_color[i] = rsm_ir_i32(r);
	for (int i = 0; i < 4; i++) p->mul_color[i] = rsm_ir_i32(r);
	/* skip global params (18 slots) */
	if (r->err || 18 > r->n - r->pos) { r->err = true; return false; }
	r->pos += 18;

	p->parent_no = rsm_ir_i32(r);
	p->delegate_index = rsm_ir_i32(r);
	p->sprite_deform = rsm_ir_i32(r);
	p->clickable = rsm_ir_i32(r);
	if (version >= 11) (void)rsm_ir_i32(r); /* wheelable */
	if (version >= 7) {
		if (!rsm_ir_i32(r)) /* enable_input == false cannot round-trip natively */
			return false;
	}
	p->on_cursor_sound = rsm_ir_i32(r);
	p->on_click_sound = rsm_ir_i32(r);
	if (version >= 8) {
		for (int i = 0; i < 3; i++)
			p->sound_names[i] = rsm_ir_str(r, NULL);
	}
	p->origin_mode = rsm_ir_i32(r);
	if (version >= 19) p->position_is_ratio = rsm_ir_i32(r);
	if (version >= 20) p->want_save = rsm_ir_i32(r);
	p->linked_to = rsm_ir_i32(r);
	(void)rsm_ir_i32(r); /* linked_from */
	p->draw_filter = rsm_ir_i32(r);
	if (version > 0) p->message_window = rsm_ir_i32(r);
	if (version > 2) p->alpha_clipper = rsm_ir_i32(r);
	if (version > 3) {
		p->controller_no = rsm_ir_i32(r);
		p->pass_cursor = rsm_ir_i32(r);
		p->lock_input_state = rsm_ir_i32(r);
		for (int i = 0; i < 4; i++) p->margin[i] = rsm_ir_i32(r);
		p->draggable = rsm_ir_i32(r);
	}
	if (version >= 9) {
		p->component_type = rsm_ir_i32(r);
		char *ucn = rsm_ir_str(r, NULL);
		bool has_ucn = (ucn && ucn[0] != '\0');
		free(ucn);
		if (r->err || has_ucn)
			return false;
		int32_t nuv = rsm_ir_i32(r);
		if (r->err || nuv != 0)
			return false;
	}
	if (version >= 12 && rsm_ir_i32(r)) {
		p->widget.present = true;
		p->widget.enabled = rsm_ir_i32(r);
		p->widget.width = rsm_ir_i32(r);
		p->widget.height = rsm_ir_i32(r);
		for (int i = 0; i < 3; i++) p->widget.color[i] = rsm_ir_i32(r);
		p->widget.text_origin = rsm_ir_i32(r);
		p->widget.cg_name = rsm_ir_str(r, NULL);
		p->widget.flat_name = rsm_ir_str(r, NULL);
		p->widget.text = rsm_ir_str(r, NULL);
		rsm_read_ts(r, &p->widget.ts);
		p->widget.line_space = rsm_ir_i32(r);
		if (version >= 22) {
			p->widget.checked = rsm_ir_i32(r);
			p->widget.button_mode = rsm_ir_i32(r);
			for (int i = 0; i < 4; i++) rsm_ir_skip_str(r, NULL); /* override_cg/flat */
		}
	}
	if (version >= 17) (void)rsm_ir_i32(r); /* textures_suspended */
	if (version >= 18 && rsm_ir_i32(r)) return false; /* message_box: Sys43 only */
	if (version >= 21 && rsm_ir_i32(r)) return false; /* panel: Sys43 only */
	if (version >= 23) {
		for (int i = 0; i < 3; i++) p->scroll_links[i] = rsm_ir_i32(r);
		if (rsm_ir_i32(r)) {
			p->scrollbar.present = true;
			p->scrollbar.horizontal = rsm_ir_i32(r);
			p->scrollbar.width = rsm_ir_i32(r);
			p->scrollbar.height = rsm_ir_i32(r);
			p->scrollbar.before = rsm_ir_i32(r);
			p->scrollbar.after = rsm_ir_i32(r);
			p->scrollbar.total = rsm_ir_i32(r);
			p->scrollbar.view = rsm_ir_i32(r);
			p->scrollbar.pos = rsm_ir_i32(r);
			p->scrollbar.step = rsm_ir_i32(r);
			(void)rsm_ir_i32(r); (void)rsm_ir_i32(r); /* total_link, view_link */
			p->scrollbar.rate = rsm_ir_f32(r);
			for (int res = 0; res < 2; res++) {
				for (int pc = 0; pc < 5; pc++) {
					char *nm = rsm_ir_str(r, NULL);
					if (res == 0 && pc == 0) p->scrollbar.cg_name = nm;
					else if (res == 1 && pc == 0) p->scrollbar.flat_name = nm;
					else free(nm);
				}
			}
			if (version >= 30 && rsm_ir_i32(r))
				return false; /* slider: Sys43 only */
		}
	}
	if (version >= 25) {
		p->checkbox_show_link = rsm_ir_i32(r);
		int32_t nrad = rsm_ir_i32(r);
		if (r->err || nrad < 0 || nrad > RSM_PC_MAX_COUNT || nrad > r->n - r->pos)
			return false;
		if (nrad > 0) {
			p->radio_children = malloc((size_t)nrad * sizeof(int32_t));
			if (!p->radio_children) return false;
			p->nr_radio_children = nrad;
			for (int32_t i = 0; i < nrad; i++)
				p->radio_children[i] = rsm_ir_i32(r);
		}
		p->text_box_text = rsm_ir_str(r, NULL);
		p->enable_speed_up = rsm_ir_i32(r);
	}
	if (version >= 27) (void)rsm_ir_i32(r); /* swipe_type */
	if (version >= 30) {
		(void)rsm_ir_i32(r); /* event_unique_id */
		(void)rsm_ir_i32(r); /* sub_color_mode */
		(void)rsm_ir_i32(r); /* multi_textbox_mode */
	}
	if (version >= 32) {
		(void)rsm_ir_i32(r); /* reverse_lr */
		(void)rsm_ir_i32(r); /* reverse_tb */
	}
	if (version >= 33) {
		p->text_box_read_only = rsm_ir_i32(r);
		p->text_box_max_length = rsm_ir_i32(r);
	}
	if (version >= 36) (void)rsm_ir_i32(r); /* message_window_effect_link */

	int32_t nmot = rsm_ir_i32(r);
	if (r->err || nmot < 0 || nmot > 100000)
		return false;
	if (nmot > 0) {
		p->motions = calloc((size_t)nmot, sizeof(*p->motions));
		if (!p->motions) return false;
		p->nr_motions = nmot;
		for (int32_t i = 0; i < nmot; i++) {
			struct rsm_xpe_motion *m = &p->motions[i];
			m->type = rsm_ir_i32(r);
			switch (m->type) {
			case 0: /* POS */
				m->bi[0] = rsm_ir_i32(r); m->bi[1] = rsm_ir_i32(r);
				m->ei[0] = rsm_ir_i32(r); m->ei[1] = rsm_ir_i32(r);
				break;
			case 1: /* ALPHA */
			case 2: /* CG */
			case 5: /* NUMERAL */
				m->bi[0] = rsm_ir_i32(r);
				m->ei[0] = rsm_ir_i32(r);
				break;
			case 3: case 4: case 6: case 7: case 8: case 9: case 10:
				m->bf = rsm_ir_f32(r);
				m->ef = rsm_ir_f32(r);
				break;
			case 11: /* VIBRATION_SIZE */
				m->bi[0] = rsm_ir_i32(r); m->bi[1] = rsm_ir_i32(r);
				if (version >= 37) {
					m->ei[0] = rsm_ir_i32(r); m->ei[1] = rsm_ir_i32(r);
				}
				break;
			case 12: /* ADD_COLOR */
			case 13: /* MUL_COLOR */
				for (int j = 0; j < 4; j++) m->bi[j] = rsm_ir_i32(r);
				for (int j = 0; j < 4; j++) m->ei[j] = rsm_ir_i32(r);
				break;
			case 14: /* CG_NAME */
				m->cg_name = rsm_ir_str(r, NULL);
				if (version >= 37) {
					m->bi[0] = rsm_ir_i32(r);
					m->ei[0] = rsm_ir_i32(r);
				}
				break;
			default:
				return false;
			}
			m->begin_time = rsm_ir_i32(r);
			m->end_time = rsm_ir_i32(r);
			if (r->err) return false;
		}
	}
	return !r->err;
}

static void rsm_pe_write_char_prop_bgr(struct rsm_bw *w, const struct rsm_ts *ts)
{
	rsm_bw_i32(w, ts->face);
	rsm_bw_i32(w, rsm_roundf_i32(ts->size));
	rsm_bw_i32(w, rsm_clamp_u8(ts->color[2])); /* B */
	rsm_bw_i32(w, rsm_clamp_u8(ts->color[1])); /* G */
	rsm_bw_i32(w, rsm_clamp_u8(ts->color[0])); /* R */
	rsm_bw_f32(w, ts->bold_width);
	rsm_bw_f32(w, ts->edge_left); /* edge_weight BEFORE edge_BGR */
	rsm_bw_i32(w, rsm_clamp_u8(ts->edge_color[2]));
	rsm_bw_i32(w, rsm_clamp_u8(ts->edge_color[1]));
	rsm_bw_i32(w, rsm_clamp_u8(ts->edge_color[0]));
}

static void rsm_pe_write_text_deco_bgr(struct rsm_bw *w, const struct rsm_ts *ts,
		int32_t char_space, int32_t line_space)
{
	rsm_pe_write_char_prop_bgr(w, ts);
	rsm_bw_i32(w, char_space);
	rsm_bw_i32(w, line_space);
}

static void rsm_pe_write_sound(struct rsm_bw *w, int pe_ver, const char *name, int32_t no)
{
	if (pe_ver >= 3) {
		if (name && name[0]) {
			rsm_bw_cstr(w, name);
		} else if (no > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%05d", (int)no);
			rsm_bw_cstr(w, buf);
		} else {
			rsm_bw_cstr(w, "");
		}
	} else {
		int32_t v = no > 0 ? no : ((name && name[0]) ? atoi(name) : 0);
		rsm_bw_i32(w, v > 0 ? v : 0);
	}
}

static void rsm_pe_write_empty_cg(struct rsm_bw *w)
{
	rsm_bw_i32(w, 11);
	rsm_bw_cstr(w, "");
	rsm_bw_i32(w, 0);
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);
}

static void rsm_pe_write_empty_ml(struct rsm_bw *w)
{
	rsm_bw_i32(w, 0);
	rsm_bw_i32(w, 0);
}

static void rsm_pe_write_part_ml(struct rsm_bw *w, const struct rsm_xpe_part *p,
		int32_t mtype, int sub, bool is_float)
{
	int32_t cnt = 0;
	for (int32_t i = 0; i < p->nr_motions; i++) {
		int32_t mt = p->motions[i].type;
		if (mt == mtype || (mtype == 14 && mt == 2))
			cnt++;
	}
	rsm_bw_i32(w, cnt);
	for (int32_t i = 0; i < p->nr_motions; i++) {
		const struct rsm_xpe_motion *m = &p->motions[i];
		if (m->type != mtype && !(mtype == 14 && m->type == 2))
			continue;
		rsm_bw_cstr(w, m->type == 14 ? m->cg_name : "");
		rsm_bw_cstr(w, "Linear");
		if (is_float) {
			float bf = 0.0f, ef = 0.0f;
			if (mtype == 0) {
				bf = (float)m->bi[sub];
				ef = (float)m->ei[sub];
			} else if (mtype == 3 || mtype == 4) {
				bf = sub == 0 ? m->bf : 1.0f;
				ef = sub == 0 ? m->ef : 1.0f;
			} else {
				bf = m->bf;
				ef = m->ef;
			}
			rsm_bw_f32(w, bf);
			rsm_bw_f32(w, ef);
		} else {
			int32_t bi = 0, ei = 0;
			if (mtype == 11) {
				bi = m->bi[sub];
				ei = m->ei[sub];
			} else if (mtype == 12 || mtype == 13) {
				bi = m->bi[sub];
				ei = m->ei[sub];
			} else {
				bi = m->bi[0];
				ei = m->ei[0];
			}
			rsm_bw_i32(w, bi);
			rsm_bw_i32(w, ei);
		}
		rsm_bw_i32(w, m->begin_time);
		rsm_bw_i32(w, m->end_time);
	}
	rsm_bw_i32(w, 0); /* paused_depth */
}

static const struct rsm_xpe_font *rsm_find_font(const struct rsm_xpe_font *fonts, int32_t nfonts,
		int32_t font_no, bool by_src_idx)
{
	if (!fonts || nfonts <= 0 || font_no < 0)
		return NULL;
	if (!by_src_idx)
		return font_no < nfonts ? &fonts[font_no] : NULL;
	for (int32_t i = 0; i < nfonts; i++) {
		if (fonts[i].src_idx == font_no)
			return &fonts[i];
	}
	return NULL;
}

static void rsm_pe_write_ll_sprite(struct rsm_bw *w, const struct rsm_xpe_part *p,
		const struct rsm_xpe_state *st, const struct rsm_xpe_font *fonts, int32_t nfonts,
		bool fonts_by_src, int pe_ver, bool movie_21b)
{
	switch (st->type) {
	case 0: /* UNINIT */
		rsm_bw_i32(w, 11);
		rsm_bw_cstr(w, "");
		rsm_bw_i32(w, 0);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	case 1: /* CG */
		rsm_bw_i32(w, 11);
		if (st->str0 && st->str0[0]) {
			rsm_bw_cstr(w, st->str0);
		} else if (st->i0 > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%d", (int)st->i0);
			rsm_bw_cstr(w, buf);
		} else {
			rsm_bw_cstr(w, "");
		}
		rsm_bw_i32(w, p->sprite_deform);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	case 2: /* TEXT */ {
		rsm_bw_i32(w, 13);
		int32_t cs = rsm_roundf_i32(st->ts.font_spacing);
		const char *txt = st->text_joined ? st->text_joined : "";
		if (pe_ver == 0) {
			rsm_pe_write_text_deco_bgr(w, &st->ts, cs, st->i0);
			rsm_bw_bool(w, false); /* count_return */
			if (txt[0]) {
				rsm_bw_i32(w, 1);
				rsm_pe_write_text_deco_bgr(w, &st->ts, cs, st->i0);
				rsm_bw_cstr(w, txt);
			} else {
				rsm_bw_i32(w, 0);
			}
			for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
			rsm_bw_i32(w, 0); /* hl_cnt */
		} else {
			struct rsm_ts ruby_ts = {0};
			rsm_pe_write_text_deco_bgr(w, &st->ts, cs, st->i0);
			rsm_pe_write_text_deco_bgr(w, &ruby_ts, 0, 0);
			rsm_bw_bool(w, false); /* count_return */
			rsm_bw_i32(w, 0);      /* elapsed_time */
			rsm_bw_i32(w, 0);      /* show_time */
			rsm_bw_i32(w, 0);      /* text_pos */
			for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
			rsm_bw_i32(w, 0);      /* highlight_count */
			rsm_bw_cstr(w, txt);
			rsm_bw_bool(w, false); /* enable_tag */
			rsm_bw_bool(w, true);  /* enable_dash_join */
		}
		break;
	}
	case 3: /* ANIMATION */
		rsm_bw_i32(w, 12);
		rsm_bw_cstr(w, st->str0);
		rsm_bw_i32(w, st->i0);
		rsm_bw_i32(w, st->i1);
		rsm_bw_i32(w, st->i2);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	case 4: /* NUMERAL */ {
		rsm_bw_i32(w, 16);
		const struct rsm_xpe_font *font = rsm_find_font(fonts, nfonts, st->i5, fonts_by_src);
		const char *cg = (st->str0 && st->str0[0]) ? st->str0 : (font ? font->cg_name : NULL);
		if (cg && cg[0]) {
			rsm_bw_cstr(w, cg);
		} else if (font && font->cg_no > 0) {
			char buf[32];
			snprintf(buf, sizeof(buf), "%d", (int)font->cg_no);
			rsm_bw_cstr(w, buf);
		} else {
			rsm_bw_cstr(w, "");
		}
		int32_t show_type = st->lb_type;
		if (show_type < 0 || show_type > 2)
			show_type = (font && font->type == 1) ? 1 : 0;
		rsm_bw_i32(w, show_type);
		if (show_type == 1) {
			rsm_bw_i32(w, 12);
			for (int i = 0; i < 12; i++)
				rsm_bw_i32(w, font ? font->width[i] : 0);
		} else {
			rsm_bw_i32(w, 0);
		}
		rsm_bw_i32(w, st->i1);        /* number */
		rsm_bw_bool(w, st->i3 != 0);  /* show_comma */
		rsm_bw_i32(w, st->i2);        /* space */
		rsm_pe_write_char_prop_bgr(w, &st->ts);
		rsm_bw_bool(w, st->lb_wrap != 0);  /* full_pitch */
		rsm_bw_i32(w, st->i4);             /* length */
		rsm_bw_bool(w, st->lb_align != 0); /* show_padding */
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	}
	case 5: /* HGAUGE */
	case 6: /* VGAUGE */ {
		rsm_bw_i32(w, st->type == 5 ? 14 : 15);
		rsm_bw_cstr(w, st->str0);
		float num = st->f1, den = st->f2;
		if (den == 0.0f && num == 0.0f && st->f0 != 0.0f) {
			num = st->f0 * 100.0f;
			den = 100.0f;
		}
		rsm_bw_f32(w, num);
		rsm_bw_f32(w, den);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	}
	case 7: /* CPROC */ {
		rsm_bw_i32(w, 18);
		rsm_bw_i32(w, st->nr_cp_ops);
		for (int32_t k = 0; k < st->nr_cp_ops; k++) {
			const struct rsm_xpe_cp_op *op = &st->cp_ops[k];
			switch (op->type) {
			case 0: case 1:
				rsm_bw_i32(w, op->type);
				rsm_bw_i32(w, op->i[0]); rsm_bw_i32(w, op->i[1]);
				break;
			case 2:
				rsm_bw_i32(w, 2);
				rsm_bw_cstr(w, op->str);
				break;
			case 3: case 6:
				rsm_bw_i32(w, op->type == 3 ? 3 : 10);
				for (int j = 0; j < 7; j++) rsm_bw_i32(w, op->i[j]);
				break;
			case 4: case 12:
				rsm_bw_i32(w, op->type == 4 ? 4 : 6);
				for (int j = 0; j < 8; j++) rsm_bw_i32(w, op->i[j]);
				break;
			case 5:
				rsm_bw_i32(w, 5);
				for (int j = 0; j < 4; j++) rsm_bw_i32(w, op->i[j]);
				rsm_bw_i32(w, op->i[7]); /* alpha */
				break;
			case 9: case 10: /* DRAW_TEXT / COPY_TEXT: RGB + edge_weight AFTER edge_RGB */
				rsm_bw_i32(w, op->type == 9 ? 7 : 8);
				rsm_bw_i32(w, op->i[0]); rsm_bw_i32(w, op->i[1]);
				rsm_bw_cstr(w, op->str);
				rsm_bw_i32(w, op->ts.face);
				rsm_bw_i32(w, rsm_roundf_i32(op->ts.size));
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.color[0]));
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.color[1]));
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.color[2]));
				rsm_bw_f32(w, op->ts.bold_width);
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.edge_color[0]));
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.edge_color[1]));
				rsm_bw_i32(w, rsm_clamp_u8(op->ts.edge_color[2]));
				rsm_bw_f32(w, op->ts.edge_left);
				rsm_bw_i32(w, rsm_roundf_i32(op->ts.font_spacing));
				rsm_bw_i32(w, op->i[2]); /* line_space */
				break;
			case 16: /* FILL_GRADATION_HORIZON */
				rsm_bw_i32(w, 9);
				for (int j = 0; j < 7; j++) rsm_bw_i32(w, op->i[j]);
				rsm_bw_i32(w, op->i[8]); rsm_bw_i32(w, op->i[9]); rsm_bw_i32(w, op->i[10]);
				break;
			case 7: case 8: case 17: case 18: { /* CutCG: SRC before DEST! */
				bool sc = op->i[9] != 0;
				int32_t op_id;
				if (op->type == 7) op_id = sc ? 13 : 11;
				else if (op->type == 8) op_id = sc ? 14 : 12;
				else if (op->type == 17) op_id = sc ? 20 : 19;
				else op_id = sc ? 22 : 21;
				rsm_bw_i32(w, op_id);
				rsm_bw_cstr(w, op->str);
				/* op->i[0..3]=dx,dy,dw,dh; op->i[4..7]=sx,sy,sw,sh; op->i[8]=interp */
				rsm_bw_i32(w, op->i[4]); rsm_bw_i32(w, op->i[5]);
				rsm_bw_i32(w, op->i[6]); rsm_bw_i32(w, op->i[7]);
				rsm_bw_i32(w, op->i[0]); rsm_bw_i32(w, op->i[1]);
				rsm_bw_i32(w, op->i[2]); rsm_bw_i32(w, op->i[3]);
				rsm_bw_i32(w, op->i[8]);
				break;
			}
			case 11: /* GRAY_FILTER */
				rsm_bw_i32(w, 15);
				for (int j = 0; j < 4; j++) rsm_bw_i32(w, op->i[j]);
				rsm_bw_bool(w, op->i[4] != 0);
				break;
			case 22: case 23: /* ADD / MUL FILTER */
				rsm_bw_i32(w, op->type == 22 ? 16 : 17);
				for (int j = 0; j < 7; j++) rsm_bw_i32(w, op->i[j]);
				rsm_bw_bool(w, op->i[7] != 0);
				break;
			case 13: /* DRAW_LINE */
				rsm_bw_i32(w, 18);
				for (int j = 0; j < 8; j++) rsm_bw_i32(w, op->i[j]);
				break;
			default:
				w->error = true;
				return;
			}
		}
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		break;
	}
	case 9: /* FLAT */
		rsm_bw_i32(w, 20);
		rsm_bw_cstr(w, st->str0);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		rsm_bw_i32(w, 0); /* cg_rep_cnt */
		rsm_bw_i32(w, 0); /* snd_rep_cnt */
		rsm_bw_f32(w, st->f0 > 0.0f ? st->f0 : 1.0f);
		break;
	case 10: /* MOVIE */
		rsm_bw_i32(w, 22);
		rsm_bw_bool(w, false);
		if (pe_ver == 0 || movie_21b) {
			for (int i = 0; i < 5; i++) rsm_bw_i32(w, 0);
		} else {
			rsm_bw_cstr(w, "");
			for (int i = 0; i < 6; i++) rsm_bw_i32(w, 0);
		}
		break;
	case 11: /* RECT_DETECTION */
		if (st->rect_is_cg) {
			rsm_bw_i32(w, 19);
			rsm_bw_cstr(w, st->str0);
			for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		} else {
			rsm_bw_i32(w, 17);
			rsm_bw_bool(w, st->rect_custom != 0);
			bool has_pts = (st->rect_custom != 0);
			for (int i = 0; i < 8 && !has_pts; i++)
				if (st->rect_pts[i] != 0) has_pts = true;
			if (has_pts) {
				for (int i = 0; i < 8; i++)
					rsm_bw_f32(w, (float)st->rect_pts[i]);
			} else {
				float fw = (float)st->w, fh = (float)st->h;
				rsm_bw_f32(w, 0.0f); rsm_bw_f32(w, 0.0f);
				rsm_bw_f32(w, fw);   rsm_bw_f32(w, 0.0f);
				rsm_bw_f32(w, 0.0f); rsm_bw_f32(w, fh);
				rsm_bw_f32(w, fw);   rsm_bw_f32(w, fh);
			}
			for (int i = 0; i < 4; i++) rsm_bw_i32(w, st->surface_area[i]);
		}
		break;
	case 13: /* 3DLAYER (inactive) */
		rsm_bw_i32(w, 21);
		rsm_bw_bool(w, false);
		break;
	default:
		rsm_pe_write_empty_cg(w);
		break;
	}
}

static void rsm_pe_write_single_part(struct rsm_bw *w, const struct rsm_xpe_part *p,
		const struct rsm_xpe_font *fonts, int32_t nfonts, bool fonts_by_src,
		bool is_ctrl_root, int pe_ver, bool movie_21b)
{
	/* 1. CGUIModel */
	rsm_bw_i32(w, p->delegate_index);
	rsm_bw_bool(w, p->want_save != 0);
	rsm_bw_bool(w, p->lock_input_state != 0);
	rsm_bw_f32(w, p->pos_x);
	rsm_bw_f32(w, p->pos_y);
	rsm_bw_i32(w, p->z);
	rsm_bw_i32(w, p->origin_mode);
	rsm_bw_bool(w, p->show != 0);
	rsm_bw_bool(w, p->message_window != 0);
	rsm_bw_i32(w, rsm_clamp_u8(p->alpha));
	rsm_bw_i32(w, rsm_clamp_u8(p->add_color[0]));
	rsm_bw_i32(w, rsm_clamp_u8(p->add_color[1]));
	rsm_bw_i32(w, rsm_clamp_u8(p->add_color[2]));
	rsm_bw_i32(w, rsm_clamp_u8(p->mul_color[0]));
	rsm_bw_i32(w, rsm_clamp_u8(p->mul_color[1]));
	rsm_bw_i32(w, rsm_clamp_u8(p->mul_color[2]));
	rsm_bw_i32(w, p->draw_filter);
	rsm_bw_f32(w, p->scale_x);
	rsm_bw_f32(w, p->scale_y);
	rsm_bw_f32(w, p->rot_x);
	rsm_bw_f32(w, p->rot_y);
	rsm_bw_f32(w, p->rot_z);
	for (int i = 0; i < 4; i++) rsm_bw_i32(w, p->margin[i]);
	rsm_bw_i32(w, p->alpha_clipper > 0 ? p->alpha_clipper : 0);
	rsm_bw_i32(w, p->linked_to > 0 ? p->linked_to : 0);
	for (int i = 0; i < 3; i++) rsm_bw_i32(w, p->scroll_links[i] > 0 ? p->scroll_links[i] : 0);
	rsm_bw_i32(w, p->checkbox_show_link > 0 ? p->checkbox_show_link : 0);
	rsm_bw_i32(w, 1);      /* texture_filter_type (1 = linear in native Rance 03) */
	rsm_bw_bool(w, false); /* mipmap */
	rsm_bw_i32(w, p->enable_speed_up ? 1 : 0);
	rsm_bw_i32(w, p->parent_no > 0 ? p->parent_no : 0);
	rsm_bw_i32(w, p->nr_children);
	for (int32_t i = 0; i < p->nr_children; i++)
		rsm_bw_i32(w, p->children[i]);

	int32_t end_t = 0;
	for (int32_t i = 0; i < p->nr_motions; i++) {
		if (p->motions[i].end_time > end_t)
			end_t = p->motions[i].end_time;
	}
	rsm_bw_i32(w, 0);
	rsm_bw_i32(w, end_t);

	/* Motion lists */
	rsm_pe_write_part_ml(w, p, 0, 0, true);  /* pos_x */
	rsm_pe_write_part_ml(w, p, 0, 1, true);  /* pos_y */
	rsm_pe_write_part_ml(w, p, 1, 0, false); /* alpha */
	if (pe_ver >= 1) {
		rsm_pe_write_part_ml(w, p, 12, 0, false);
		rsm_pe_write_part_ml(w, p, 12, 1, false);
		rsm_pe_write_part_ml(w, p, 12, 2, false);
		rsm_pe_write_part_ml(w, p, 13, 0, false);
		rsm_pe_write_part_ml(w, p, 13, 1, false);
		rsm_pe_write_part_ml(w, p, 13, 2, false);
	}
	rsm_pe_write_part_ml(w, p, 11, 0, false); /* vib_w */
	rsm_pe_write_part_ml(w, p, 11, 1, false); /* vib_h */
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);       /* vib_off */
	rsm_pe_write_part_ml(w, p, 6, 0, true);   /* mag_x */
	rsm_pe_write_part_ml(w, p, 7, 0, true);   /* mag_y */
	rsm_pe_write_part_ml(w, p, 8, 0, true);   /* rot_x */
	rsm_pe_write_part_ml(w, p, 9, 0, true);   /* rot_y */
	rsm_pe_write_part_ml(w, p, 10, 0, true);  /* rot_z */
	rsm_pe_write_part_ml(w, p, 14, 0, false); /* cg */
	rsm_pe_write_part_ml(w, p, 3, 0, true);   /* hg_n */
	rsm_pe_write_part_ml(w, p, 3, 1, true);   /* hg_d */
	rsm_pe_write_part_ml(w, p, 4, 0, true);   /* vg_n */
	rsm_pe_write_part_ml(w, p, 4, 1, true);   /* vg_d */
	rsm_pe_write_part_ml(w, p, 5, 0, false);  /* num */
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);       /* paused stacks */

	if (pe_ver >= 1) {
		rsm_bw_bool(w, p->clickable != 0);
		rsm_bw_bool(w, p->pass_cursor != 0);
		rsm_bw_bool(w, p->draggable != 0);
		rsm_bw_bool(w, false); /* pixel_decide */
		if (pe_ver >= 4)
			rsm_bw_bool(w, p->position_is_ratio != 0);
		rsm_pe_write_sound(w, pe_ver, NULL, 0);
		rsm_pe_write_sound(w, pe_ver, p->sound_names[0], 0);
		rsm_pe_write_sound(w, pe_ver, p->sound_names[1], p->on_cursor_sound);
		rsm_pe_write_sound(w, pe_ver, p->sound_names[2], p->on_click_sound);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, 0);
	}

	/* 2. Component type (0..10) + view */
	int32_t ctype = 10;
	if (p->widget.present) {
		ctype = (p->component_type == 1) ? 1 : 0;
	} else if (p->scrollbar.present) {
		ctype = p->scrollbar.horizontal ? 3 : 2;
	} else if (p->nr_radio_children > 0 || p->component_type == 9) {
		ctype = 9;
	} else if (p->component_type == 4 || p->component_type == 7) {
		ctype = p->component_type;
	} else if (p->states[0].type == 12
			&& !(is_ctrl_root && p->states[0].lb_type == 0 && !p->states[0].lb_wrap)) {
		ctype = 8;
	}
	rsm_bw_i32(w, ctype);

	switch (ctype) {
	case 0: case 1:
		rsm_bw_i32(w, p->widget.width);
		rsm_bw_i32(w, p->widget.height);
		if (pe_ver == 0) rsm_bw_bool(w, p->draggable != 0);
		rsm_bw_bool(w, ctype == 0 ? (p->widget.enabled != 0) : (p->widget.checked != 0));
		if (pe_ver == 0 && ctype == 0) rsm_bw_bool(w, false);
		for (int i = 0; i < 3; i++) rsm_bw_i32(w, p->widget.color[i]);
		rsm_pe_write_char_prop_bgr(w, &p->widget.ts);
		if (pe_ver == 0) {
			rsm_bw_i32(w, p->on_cursor_sound > 0 ? p->on_cursor_sound : 0);
			rsm_bw_i32(w, p->on_click_sound > 0 ? p->on_click_sound : 0);
		}
		rsm_bw_cstr(w, p->widget.cg_name);
		if (pe_ver >= 2) rsm_bw_cstr(w, p->widget.flat_name);
		rsm_bw_cstr(w, p->widget.text);
		rsm_bw_i32(w, p->widget.text_origin);
		if (ctype == 1) rsm_bw_bool(w, p->widget.button_mode != 0);
		rsm_bw_i32(w, rsm_roundf_i32(p->widget.ts.font_spacing));
		rsm_bw_i32(w, p->widget.line_space);
		break;
	case 2: case 3:
		if (pe_ver == 0) {
			rsm_bw_i32(w, p->on_cursor_sound > 0 ? p->on_cursor_sound : 0);
			rsm_bw_i32(w, p->on_click_sound > 0 ? p->on_click_sound : 0);
		}
		rsm_bw_i32(w, p->scrollbar.width);
		rsm_bw_i32(w, p->scrollbar.height);
		rsm_bw_i32(w, p->scrollbar.before);
		rsm_bw_i32(w, p->scrollbar.after);
		rsm_bw_i32(w, p->scrollbar.total);
		rsm_bw_i32(w, p->scrollbar.view);
		rsm_bw_i32(w, p->scrollbar.pos);
		rsm_bw_f32(w, p->scrollbar.rate);
		rsm_bw_i32(w, p->scrollbar.step);
		rsm_bw_cstr(w, p->scrollbar.cg_name);
		if (pe_ver >= 2) rsm_bw_cstr(w, p->scrollbar.flat_name);
		break;
	case 4: case 7: {
		struct rsm_ts zts = {0};
		rsm_bw_i32(w, p->states[0].w);
		rsm_bw_i32(w, p->states[0].h);
		rsm_pe_write_char_prop_bgr(w, &zts);
		if (!(pe_ver == 0 && ctype == 7))
			rsm_bw_bool(w, p->text_box_read_only != 0);
		rsm_bw_cstr(w, p->text_box_text);
		rsm_bw_i32(w, p->text_box_max_length);
		int nc = (pe_ver == 0) ? 3 : 12;
		for (int i = 0; i < nc; i++) rsm_bw_i32(w, 0);
		if (ctype == 7) { rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); }
		rsm_bw_cstr(w, "");
		rsm_bw_i32(w, 0);
		if (ctype == 7) rsm_bw_i32(w, 0);
		else if (pe_ver >= 5) rsm_bw_bool(w, false);
		break;
	}
	case 8:
		rsm_bw_i32(w, p->states[0].lb_type);
		rsm_bw_bool(w, p->states[0].lb_wrap != 0);
		if (pe_ver >= 4) {
			rsm_bw_f32(w, p->states[0].lb_wrap_size);
			rsm_bw_bool(w, false);
		} else {
			rsm_bw_i32(w, rsm_roundf_i32(p->states[0].lb_wrap_size));
		}
		rsm_bw_i32(w, p->states[0].lb_align);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, p->states[0].lb_pad[i]);
		break;
	case 9:
		rsm_bw_i32(w, p->nr_radio_children);
		for (int32_t i = 0; i < p->nr_radio_children; i++)
			rsm_bw_i32(w, p->radio_children[i]);
		break;
	case 10:
	default:
		rsm_bw_bool(w, true);
		rsm_bw_i32(w, 4);
		rsm_pe_write_empty_cg(w); /* state[0]: unused sentinel */
		for (int s = 0; s < 3; s++) {
			if (is_ctrl_root && s == 0 && p->states[s].type == 12)
				rsm_pe_write_empty_cg(w);
			else
				rsm_pe_write_ll_sprite(w, p, &p->states[s], fonts, nfonts,
						fonts_by_src, pe_ver, movie_21b);
		}
		if (pe_ver == 0) {
			rsm_bw_bool(w, p->clickable != 0);
			rsm_bw_bool(w, true);
			rsm_bw_bool(w, p->pass_cursor != 0);
			rsm_bw_bool(w, p->draggable != 0);
			rsm_bw_bool(w, false);
			rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);
			rsm_bw_i32(w, p->on_cursor_sound > 0 ? p->on_cursor_sound : 0);
			rsm_bw_i32(w, p->on_click_sound > 0 ? p->on_click_sound : 0);
			for (int i = 0; i < 4; i++) rsm_bw_i32(w, 0);
		}
		break;
	}
}

static void rsm_pe_write_synth_part(struct rsm_bw *w, bool is_input_root, int pe_ver)
{
	rsm_bw_i32(w, 0); rsm_bw_bool(w, true); rsm_bw_bool(w, false);
	rsm_bw_f32(w, 0.0f); rsm_bw_f32(w, 0.0f); rsm_bw_i32(w, 0); rsm_bw_i32(w, 1);
	rsm_bw_bool(w, true); rsm_bw_bool(w, false); rsm_bw_i32(w, 255);
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);
	rsm_bw_i32(w, 255); rsm_bw_i32(w, 255); rsm_bw_i32(w, 255);
	rsm_bw_i32(w, 0);
	rsm_bw_f32(w, 1.0f); rsm_bw_f32(w, 1.0f);
	rsm_bw_f32(w, 0.0f); rsm_bw_f32(w, 0.0f); rsm_bw_f32(w, 0.0f);
	for (int i = 0; i < 4; i++) rsm_bw_i32(w, 0);
	for (int i = 0; i < 6; i++) rsm_bw_i32(w, 0);
	rsm_bw_i32(w, 1); rsm_bw_bool(w, false); rsm_bw_i32(w, 1);
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); /* parent=0, nr_children=0 */
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0); /* motion_time, end_time */
	int pre = pe_ver >= 1 ? 11 : 5;
	for (int i = 0; i < pre; i++) rsm_pe_write_empty_ml(w);
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);
	for (int i = 0; i < 11; i++) rsm_pe_write_empty_ml(w);
	rsm_bw_i32(w, 0); rsm_bw_i32(w, 0);
	if (pe_ver >= 1) {
		for (int i = 0; i < 4; i++) rsm_bw_bool(w, false);
		if (pe_ver >= 4) rsm_bw_bool(w, false);
		for (int i = 0; i < 4; i++) rsm_pe_write_sound(w, pe_ver, NULL, 0);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, 0);
	}
	rsm_bw_i32(w, 10);
	rsm_bw_bool(w, true);
	rsm_bw_i32(w, 4);
	rsm_pe_write_empty_cg(w);
	if (is_input_root) {
		rsm_bw_i32(w, 17);
		rsm_bw_bool(w, true);
		rsm_bw_f32(w, 0.0f);    rsm_bw_f32(w, 0.0f);
		rsm_bw_f32(w, 1024.0f); rsm_bw_f32(w, 0.0f);
		rsm_bw_f32(w, 0.0f);    rsm_bw_f32(w, 768.0f);
		rsm_bw_f32(w, 1024.0f); rsm_bw_f32(w, 768.0f);
		for (int i = 0; i < 4; i++) rsm_bw_i32(w, 0);
	} else {
		rsm_pe_write_empty_cg(w);
	}
	rsm_pe_write_empty_cg(w);
	rsm_pe_write_empty_cg(w);
	if (pe_ver == 0) {
		rsm_bw_bool(w, false); rsm_bw_bool(w, true);
		rsm_bw_bool(w, false); rsm_bw_bool(w, false); rsm_bw_bool(w, false);
		for (int i = 0; i < 8; i++) rsm_bw_i32(w, 0);
	}
}

static bool rsm_compress_and_replace_iarray(struct rsave *rs, int32_t heap_idx,
		const uint8_t *raw, size_t raw_len)
{
	if (!raw || raw_len == 0 || raw_len > RSM_PC_MAX_UNCOMP)
		return false;
	uLongf comp_cap = compressBound((uLong)raw_len);
	uint8_t *comp = malloc((size_t)comp_cap + 4);
	if (!comp)
		return false;
	uLongf comp_len = comp_cap;
	int zrc = compress2(comp, &comp_len, raw, (uLong)raw_len, Z_BEST_SPEED);
	if (zrc != Z_OK || comp_len == 0) {
		free(comp);
		return false;
	}
	size_t padded = ((size_t)comp_len + 3u) & ~3u;
	if (padded > (size_t)comp_len)
		memset(comp + comp_len, 0, padded - (size_t)comp_len);
	int32_t nr_words = 1 + (int32_t)(padded / 4);
	int32_t *words = malloc((size_t)nr_words * sizeof(int32_t));
	if (!words) {
		free(comp);
		return false;
	}
	words[0] = (int32_t)(uint32_t)raw_len;
	for (size_t i = 0; i < padded / 4; i++)
		words[1 + i] = (int32_t)LittleEndian_getDW(comp, i * 4);
	free(comp);
	bool ok = rsm_replace_heap_iarray(rs, heap_idx, words, nr_words);
	free(words);
	return ok;
}

struct rsm_pno_idx { int32_t pno; int32_t idx; };
static int rsm_cmp_pno_idx(const void *a, const void *b)
{
	int32_t pa = ((const struct rsm_pno_idx *)a)->pno;
	int32_t pb = ((const struct rsm_pno_idx *)b)->pno;
	return (pa > pb) - (pa < pb);
}

static int32_t rsm_lookup_part(const struct rsm_pno_idx *tab, int32_t n, int32_t pno)
{
	if (!tab || n <= 0)
		return -1;
	struct rsm_pno_idx key = { .pno = pno };
	struct rsm_pno_idx *hit = bsearch(&key, tab, (size_t)n, sizeof(*tab), rsm_cmp_pno_idx);
	return hit ? hit->idx : -1;
}

static bool rsm_convert_xpe_array(struct rsave *rs, int32_t heap_idx,
		const struct rsm_pc_profile *prof)
{
	if (!prof || prof->pe == RSM_PE_PROF_NONE)
		return false;
	const struct rsave_heap_array *a = rs->heap[heap_idx];
	if (a->nr_slots < 10 || a->slots[0] != 'X' || a->slots[1] != 'P'
			|| a->slots[2] != 'E' || a->slots[3] != 0)
		return false;

	int pe_ver = (prof->pe == RSM_PE_PROF_V0_RANCE09) ? 0 : 7;
	bool movie_21b = (prof->pe != RSM_PE_PROF_V7_RANCE03);
	bool allow_movie = prof->pe_verified;
	int max_cproc_op = (prof->pe_verified && prof->pe == RSM_PE_PROF_V7_RANCE03) ? 22 : 18;

	struct rsm_ir r = { .slots = a->slots, .n = a->nr_slots, .pos = 4, .err = false };
	int32_t version = rsm_ir_i32(&r);
	if (r.err || version < 12 || version > 38)
		return false;

	/* Numeral fonts */
	int32_t nfonts = rsm_ir_i32(&r);
	if (r.err || nfonts < 0 || nfonts > 100000)
		return false;
	struct rsm_xpe_font *fonts = nfonts > 0 ? calloc((size_t)nfonts, sizeof(*fonts)) : NULL;
	if (nfonts > 0 && !fonts)
		return false;
	for (int32_t i = 0; i < nfonts; i++) {
		fonts[i].type = rsm_ir_i32(&r);
		fonts[i].cg_no = rsm_ir_i32(&r);
		for (int j = 0; j < 12; j++) fonts[i].width[j] = rsm_ir_i32(&r);
		fonts[i].cg_name = version >= 35 ? rsm_ir_str(&r, NULL) : NULL;
		if (r.err) goto fail_fonts;
	}

	/* Controller stack */
	int32_t ctrl_active = rsm_ir_i32(&r);
	int32_t ctrl_nr = rsm_ir_i32(&r);
	int32_t overlay_id = rsm_ir_i32(&r);
	if (r.err || ctrl_nr < 0 || ctrl_nr > 10000 || ctrl_nr > r.n - r.pos)
		goto fail_fonts;
	int32_t *ctrl_ids = calloc((size_t)(ctrl_nr > 0 ? ctrl_nr : 1), sizeof(int32_t));
	if (!ctrl_ids)
		goto fail_fonts;
	for (int32_t i = 0; i < ctrl_nr; i++)
		ctrl_ids[i] = rsm_ir_i32(&r);
	char *click_miss = rsm_ir_str(&r, NULL);

	int32_t nr_parts = rsm_ir_i32(&r);
	if (r.err || nr_parts < 0 || nr_parts > RSM_PC_MAX_COUNT) {
		free(click_miss);
		free(ctrl_ids);
		goto fail_fonts;
	}

	struct rsm_xpe_part *parts = nr_parts > 0 ? calloc((size_t)nr_parts, sizeof(*parts)) : NULL;
	if (nr_parts > 0 && !parts) {
		free(click_miss);
		free(ctrl_ids);
		goto fail_fonts;
	}

	int32_t parsed_parts = 0;
	int32_t max_pno = 1000010000;
	for (int32_t i = 0; i < nr_parts; i++) {
		if (!rsm_read_xpe_part(&r, &parts[i], version, max_cproc_op, allow_movie)) {
			parsed_parts = i + 1;
			goto fail_parts;
		}
		if (parts[i].no > max_pno)
			max_pno = parts[i].no;
		parsed_parts = i + 1;
	}

	/* Tail: live activities + input state (v27+) */
	if (version >= 27) {
		int32_t has_live = rsm_ir_i32(&r);
		if (r.err) goto fail_parts;
		if (has_live) {
			int32_t na = rsm_ir_i32(&r);
			if (r.err || na != 0) goto fail_parts;
			(void)rsm_ir_i32(&r); /* input_depth */
			(void)rsm_ir_i32(&r); /* began_click */
			if (version >= 34) {
				if (!rsm_ir_i32(&r)) /* disabled global input cannot round-trip natively */
					goto fail_parts;
			}
			if (version >= 38) {
				int32_t is_motion = rsm_ir_i32(&r);
				int32_t motion_t = rsm_ir_i32(&r);
				int32_t motion_end_t = rsm_ir_i32(&r);
				int32_t g_count = rsm_ir_i32(&r);
				if (r.err || is_motion != 0 || motion_t != 0 || motion_end_t != 0 || g_count != 0)
					goto fail_parts;
				int32_t s_count = rsm_ir_i32(&r);
				if (r.err || s_count != 0)
					goto fail_parts;
			}
		}
	}
	if (r.err || r.pos != r.n)
		goto fail_parts;

	/* Build fast pno->index lookup and parent->children lists */
	struct rsm_pno_idx *ptab = nr_parts > 0 ? malloc((size_t)nr_parts * sizeof(*ptab)) : NULL;
	if (nr_parts > 0 && !ptab)
		goto fail_parts;
	for (int32_t i = 0; i < nr_parts; i++) {
		ptab[i].pno = parts[i].no;
		ptab[i].idx = i;
	}
	if (nr_parts > 1)
		qsort(ptab, (size_t)nr_parts, sizeof(*ptab), rsm_cmp_pno_idx);

	for (int32_t i = 0; i < nr_parts; i++) {
		if (parts[i].parent_no <= 0)
			continue;
		int32_t pidx = rsm_lookup_part(ptab, nr_parts, parts[i].parent_no);
		if (pidx < 0 || pidx == i) {
			parts[i].parent_no = 0;
			continue;
		}
		struct rsm_xpe_part *par = &parts[pidx];
		if (par->nr_children >= par->cap_children) {
			int32_t nc = par->cap_children ? par->cap_children * 2 : 8;
			int32_t *arr = realloc(par->children, (size_t)nc * sizeof(int32_t));
			if (!arr) { free(ptab); goto fail_parts; }
			par->children = arr;
			par->cap_children = nc;
		}
		par->children[par->nr_children++] = parts[i].no;
	}

	/* Controller IDs & synthetic input_root IDs for v7 */
	int32_t eff_ctrl_nr = ctrl_nr > 0 ? ctrl_nr : 1;
	int32_t next_synth = max_pno + 1;
	if (next_synth < 1000010000)
		next_synth = 1000010000;
	if (overlay_id <= 0)
		overlay_id = next_synth++;
	if (overlay_id >= next_synth)
		next_synth = overlay_id + 1;
	for (int32_t i = 0; i < eff_ctrl_nr; i++) {
		if (ctrl_ids[i] <= 0)
			ctrl_ids[i] = next_synth++;
		if (ctrl_ids[i] >= next_synth)
			next_synth = ctrl_ids[i] + 1;
	}

	int32_t overlay_input_root = 0;
	int32_t *ctrl_input_roots = calloc((size_t)eff_ctrl_nr, sizeof(int32_t));
	bool synth_ov_root = false;
	bool *synth_ctrl_root = calloc((size_t)eff_ctrl_nr, sizeof(bool));
	if (!ctrl_input_roots || !synth_ctrl_root) {
		free(ctrl_input_roots); free(synth_ctrl_root); free(ptab);
		goto fail_parts;
	}
	if (pe_ver >= 1) {
		synth_ov_root = (rsm_lookup_part(ptab, nr_parts, overlay_id) < 0);
		overlay_input_root = next_synth++;
		for (int32_t i = 0; i < eff_ctrl_nr; i++) {
			synth_ctrl_root[i] = (rsm_lookup_part(ptab, nr_parts, ctrl_ids[i]) < 0);
			ctrl_input_roots[i] = next_synth++;
		}
		/* In v7, controller ownership is restored only via root descendants.
		 * Retain XPE when detached non-root parts would lose controller ownership. */
		for (int32_t i = 0; i < nr_parts; i++) {
			bool is_root = (parts[i].no == overlay_id);
			for (int32_t c = 0; c < eff_ctrl_nr && !is_root; c++) {
				if (parts[i].no == ctrl_ids[c])
					is_root = true;
			}
			if (is_root)
				continue;
			if (parts[i].parent_no <= 0
					&& (synth_ctrl_root[0] || eff_ctrl_nr > 1 || parts[i].controller_no != 0)) {
				free(ctrl_input_roots); free(synth_ctrl_root); free(ptab);
				goto fail_parts;
			}
		}
	}

	/* Serialize native PartsEngine stream */
	struct rsm_bw w;
	rsm_bw_init(&w, (size_t)nr_parts * 256u + 4096u);
	if (pe_ver >= 1)
		rsm_bw_i32(&w, pe_ver);
	/* Scene motion header (idle) */
	rsm_bw_bool(&w, false);
	rsm_bw_i32(&w, 0);
	rsm_bw_i32(&w, 0);
	rsm_pe_write_empty_ml(&w);
	rsm_pe_write_empty_ml(&w);
	rsm_pe_write_empty_ml(&w);
	if (pe_ver >= 7) rsm_bw_i32(&w, 0);
	rsm_bw_i32(&w, 0);
	rsm_bw_i32(&w, 0);

	/* CGUIControllerStack */
	rsm_pe_write_sound(&w, pe_ver, click_miss, 0);

	/* CAlphaClipperManager */
	struct { int32_t pno; int32_t ref; } *clippers = NULL;
	int32_t nclip = 0, cap_clip = 0;
	for (int32_t i = 0; i < nr_parts; i++) {
		int32_t cno = parts[i].alpha_clipper;
		if (cno <= 0) continue;
		int32_t f = -1;
		for (int32_t j = 0; j < nclip; j++)
			if (clippers[j].pno == cno) { f = j; break; }
		if (f >= 0) {
			clippers[f].ref++;
		} else {
			if (nclip >= cap_clip) {
				cap_clip = cap_clip ? cap_clip * 2 : 16;
				void *nc = realloc(clippers, (size_t)cap_clip * sizeof(*clippers));
				if (!nc) { w.error = true; break; }
				clippers = nc;
			}
			clippers[nclip].pno = cno;
			clippers[nclip].ref = 1;
			nclip++;
		}
	}
	rsm_bw_i32(&w, nclip);
	for (int32_t i = 0; i < nclip; i++) {
		rsm_bw_i32(&w, clippers[i].pno);
		rsm_bw_i32(&w, clippers[i].ref);
	}
	free(clippers);

	int32_t active_ctrl_id = ctrl_ids[eff_ctrl_nr - 1];
	if (ctrl_active == 10000) /* PARTS_CONTROLLER_SYSTEM_OVERLAY */
		active_ctrl_id = overlay_id;
	else if (ctrl_active >= 0 && ctrl_active < eff_ctrl_nr)
		active_ctrl_id = ctrl_ids[ctrl_active];

	if (pe_ver == 0) {
		rsm_bw_i32(&w, active_ctrl_id);
		rsm_bw_i32(&w, overlay_id);
		rsm_bw_bool(&w, true); rsm_bw_bool(&w, false); rsm_bw_i32(&w, 0); rsm_bw_i32(&w, 0);
		int32_t ov_cnt = 0;
		for (int32_t i = 0; i < nr_parts; i++)
			if (parts[i].controller_no == 10000) ov_cnt++;
		rsm_bw_i32(&w, ov_cnt);
		for (int32_t i = 0; i < nr_parts; i++) {
			if (parts[i].controller_no != 10000) continue;
			rsm_bw_i32(&w, 1); rsm_bw_i32(&w, parts[i].no);
			rsm_pe_write_single_part(&w, &parts[i], fonts, nfonts, false,
					parts[i].no == overlay_id, pe_ver, movie_21b);
		}
		rsm_bw_i32(&w, eff_ctrl_nr);
		for (int32_t c = 0; c < eff_ctrl_nr; c++) {
			rsm_bw_i32(&w, ctrl_ids[c]);
			rsm_bw_bool(&w, true); rsm_bw_bool(&w, false); rsm_bw_i32(&w, 0); rsm_bw_i32(&w, 0);
			int32_t cc = 0;
			for (int32_t i = 0; i < nr_parts; i++) {
				int32_t pc = parts[i].controller_no;
				if (pc == c || (c == 0 && pc != 10000 && (pc < 0 || pc >= eff_ctrl_nr))) cc++;
			}
			rsm_bw_i32(&w, cc);
			for (int32_t i = 0; i < nr_parts; i++) {
				int32_t pc = parts[i].controller_no;
				if (!(pc == c || (c == 0 && pc != 10000 && (pc < 0 || pc >= eff_ctrl_nr)))) continue;
				rsm_bw_i32(&w, 1); rsm_bw_i32(&w, parts[i].no);
				rsm_pe_write_single_part(&w, &parts[i], fonts, nfonts, false,
						parts[i].no == ctrl_ids[c], pe_ver, movie_21b);
			}
		}
	} else {
		int32_t extra = (synth_ov_root ? 1 : 0) + 1 + eff_ctrl_nr;
		for (int32_t c = 0; c < eff_ctrl_nr; c++)
			if (synth_ctrl_root[c]) extra++;
		rsm_bw_i32(&w, nr_parts + extra);
		for (int32_t i = 0; i < nr_parts; i++) {
			bool is_root = (parts[i].no == overlay_id);
			for (int32_t c = 0; c < eff_ctrl_nr && !is_root; c++)
				if (parts[i].no == ctrl_ids[c]) is_root = true;
			rsm_bw_i32(&w, 1);
			rsm_bw_i32(&w, parts[i].no);
			rsm_pe_write_single_part(&w, &parts[i], fonts, nfonts, false,
					is_root, pe_ver, movie_21b);
		}
		if (synth_ov_root) {
			rsm_bw_i32(&w, 1); rsm_bw_i32(&w, overlay_id);
			rsm_pe_write_synth_part(&w, false, pe_ver);
		}
		rsm_bw_i32(&w, 1); rsm_bw_i32(&w, overlay_input_root);
		rsm_pe_write_synth_part(&w, true, pe_ver);
		for (int32_t c = 0; c < eff_ctrl_nr; c++) {
			if (synth_ctrl_root[c]) {
				rsm_bw_i32(&w, 1); rsm_bw_i32(&w, ctrl_ids[c]);
				rsm_pe_write_synth_part(&w, false, pe_ver);
			}
			rsm_bw_i32(&w, 1); rsm_bw_i32(&w, ctrl_input_roots[c]);
			rsm_pe_write_synth_part(&w, true, pe_ver);
		}

		rsm_bw_i32(&w, active_ctrl_id);
		rsm_bw_i32(&w, overlay_input_root);
		rsm_bw_i32(&w, overlay_id);
		rsm_bw_bool(&w, true); rsm_bw_bool(&w, false); rsm_bw_i32(&w, 0); rsm_bw_i32(&w, 0);
		rsm_bw_i32(&w, eff_ctrl_nr);
		for (int32_t c = 0; c < eff_ctrl_nr; c++) {
			rsm_bw_i32(&w, ctrl_input_roots[c]);
			rsm_bw_i32(&w, ctrl_ids[c]);
			rsm_bw_bool(&w, true); rsm_bw_bool(&w, false); rsm_bw_i32(&w, 0); rsm_bw_i32(&w, 0);
		}
	}

	/* Message queues + Activity list */
	rsm_bw_i32(&w, 0);
	if (pe_ver >= 6) rsm_bw_i32(&w, 0);
	rsm_bw_i32(&w, 0);

	bool ok = !w.error && rsm_compress_and_replace_iarray(rs, heap_idx, w.data, w.size);
	rsm_bw_free(&w);
	free(ctrl_input_roots);
	free(synth_ctrl_root);
	free(ptab);
	for (int32_t i = 0; i < parsed_parts; i++) rsm_xpe_part_free(&parts[i]);
	free(parts);
	free(click_miss);
	free(ctrl_ids);
	for (int32_t i = 0; i < nfonts; i++) free(fonts[i].cg_name);
	free(fonts);
	return ok;

fail_parts:
	for (int32_t i = 0; i < parsed_parts; i++) rsm_xpe_part_free(&parts[i]);
	free(parts);
	free(click_miss);
	free(ctrl_ids);
fail_fonts:
	for (int32_t i = 0; i < nfonts; i++) free(fonts[i].cg_name);
	free(fonts);
	return false;
}

static bool rsm_convert_xpp2_array(struct rsave *rs, int32_t heap_idx,
		const struct rsm_pc_profile *prof)
{
	if (!prof || prof->pe == RSM_PE_PROF_NONE)
		return false;
	const struct rsave_heap_array *a = rs->heap[heap_idx];
	if (a->nr_slots < 8 || a->slots[0] != 'X' || a->slots[1] != 'P'
			|| a->slots[2] != 'P' || a->slots[3] != '2' || a->slots[4] != 0)
		return false;

	int pe_ver = (prof->pe == RSM_PE_PROF_V0_RANCE09) ? 0 : 7;
	bool movie_21b = (prof->pe != RSM_PE_PROF_V7_RANCE03);
	bool allow_movie = prof->pe_verified;
	int max_cproc_op = (prof->pe_verified && prof->pe == RSM_PE_PROF_V7_RANCE03) ? 22 : 18;

	struct rsm_ir r = { .slots = a->slots, .n = a->nr_slots, .pos = 5, .err = false };
	int32_t version = rsm_ir_i32(&r);
	int32_t total_size = rsm_ir_i32(&r);
	if (r.err || version < 32 || version > 38 || total_size != a->nr_slots)
		return false;

	int32_t nfonts = rsm_ir_i32(&r);
	if (r.err || nfonts < 0 || nfonts > 16)
		return false;
	struct rsm_xpe_font fonts[16];
	memset(fonts, 0, sizeof(fonts));
	for (int32_t i = 0; i < nfonts; i++) {
		fonts[i].src_idx = rsm_ir_i32(&r);
		fonts[i].type = rsm_ir_i32(&r);
		fonts[i].cg_no = rsm_ir_i32(&r);
		for (int j = 0; j < 12; j++) fonts[i].width[j] = rsm_ir_i32(&r);
		fonts[i].cg_name = version >= 35 ? rsm_ir_str(&r, NULL) : NULL;
		if (r.err) goto fail_xpp2_fonts;
	}

	struct rsm_xpe_part part;
	if (!rsm_read_xpe_part(&r, &part, version, max_cproc_op, allow_movie)) {
		rsm_xpe_part_free(&part);
		goto fail_xpp2_fonts;
	}
	rsm_ir_skip_str(&r, NULL); /* trailing comment */
	if (r.err || r.pos != r.n) {
		rsm_xpe_part_free(&part);
		goto fail_xpp2_fonts;
	}
	part.parent_no = 0;

	struct rsm_bw w;
	rsm_bw_init(&w, 1024);
	if (pe_ver >= 1)
		rsm_bw_i32(&w, pe_ver);
	rsm_pe_write_single_part(&w, &part, fonts, nfonts, true, false, pe_ver, movie_21b);
	bool ok = !w.error && rsm_compress_and_replace_iarray(rs, heap_idx, w.data, w.size);
	rsm_bw_free(&w);
	rsm_xpe_part_free(&part);
	for (int32_t i = 0; i < nfonts; i++) free(fonts[i].cg_name);
	return ok;

fail_xpp2_fonts:
	for (int32_t i = 0; i < nfonts; i++) free(fonts[i].cg_name);
	return false;
}

/* ============================================================================
 * 3. Native Windows Sys42/Sys43 DG_CALL VM stack cursor insertion (< v14)
 * ============================================================================ */

static int rsm_resolve_ain_func(const struct ain *ext_ain, const char *name, int32_t crc)
{
	if (!ext_ain || !name)
		return -1;
	int fallback = -1;
	for (int i = 0; i < ext_ain->nr_functions; i++) {
		if (!ext_ain->functions[i].name || strcmp(ext_ain->functions[i].name, name) != 0)
			continue;
		if (ext_ain->functions[i].crc == crc)
			return i;
		if (fallback < 0)
			fallback = i;
	}
	return fallback;
}

static uint32_t rsm_heap_obj_seq(const struct rsave *rs, int32_t slot)
{
	if (slot < 0 || slot >= rs->nr_heap_objs || !rs->heap[slot])
		return 0;
	enum rsave_heap_tag tag = *(enum rsave_heap_tag *)rs->heap[slot];
	switch (tag) {
	case RSAVE_GLOBALS:
	case RSAVE_LOCALS:   return (uint32_t)((struct rsave_heap_frame *)rs->heap[slot])->seq;
	case RSAVE_STRING:   return (uint32_t)((struct rsave_heap_string *)rs->heap[slot])->seq;
	case RSAVE_ARRAY:    return (uint32_t)((struct rsave_heap_array *)rs->heap[slot])->seq;
	case RSAVE_STRUCT:   return (uint32_t)((struct rsave_heap_struct *)rs->heap[slot])->seq;
	case RSAVE_DELEGATE: return (uint32_t)((struct rsave_heap_delegate *)rs->heap[slot])->seq;
	default: return 0;
	}
}

static int rsm_dg_match_cb(void *ctx, int32_t dg_slot,
		int32_t callee_obj, int32_t callee_fno,
		int32_t *out_numof, int32_t check_idx)
{
	const struct rsave *rs = (const struct rsave *)ctx;
	if (out_numof) *out_numof = 0;
	if (dg_slot <= 0 || dg_slot >= rs->nr_heap_objs || !rs->heap[dg_slot])
		return -2;
	if (*(enum rsave_heap_tag *)rs->heap[dg_slot] != RSAVE_DELEGATE)
		return -2;
	const struct rsave_heap_delegate *dg = rs->heap[dg_slot];
	uint32_t expected_seq = rsm_heap_obj_seq(rs, callee_obj);
	int n = dg->nr_slots / 3;
	if (out_numof) *out_numof = n;
	if (check_idx >= 0) {
		if (check_idx >= n)
			return -1;
		return (dg->slots[check_idx * 3 + 0] == callee_obj
				&& dg->slots[check_idx * 3 + 1] == callee_fno
				&& (uint32_t)dg->slots[check_idx * 3 + 2] == expected_seq)
			? check_idx : -1;
	}
	for (int i = 0; i < n; i++) {
		if (dg->slots[i * 3 + 0] == callee_obj
				&& dg->slots[i * 3 + 1] == callee_fno
				&& (uint32_t)dg->slots[i * 3 + 2] == expected_seq)
			return i;
	}
	return -1;
}

enum rsm_dg_fix_status {
	RSM_DG_NO_ACTIVE = 0,
	RSM_DG_OK_UNCHANGED,
	RSM_DG_OK_MODIFIED,
	RSM_DG_UNVERIFIED,
	RSM_DG_AMBIGUOUS,
};

static bool rsm_save_may_have_active_dg_call(const struct rsave *rs)
{
	if (!rs || rs->version < 9 || rs->version >= 14 || rs->comments_only)
		return false;
	if (!rs->call_frames || rs->nr_call_frames < 2 || !rs->stack || rs->stack_size <= 0)
		return false;
	int nr_frames = 0;
	for (int32_t i = 0; i < rs->nr_call_frames; i++) {
		if (rs->call_frames[i].type != RSAVE_CALL_STACK_BOTTOM)
			nr_frames++;
	}
	if (nr_frames < 2)
		return false;
	for (int32_t i = 0; i < rs->stack_size; i++) {
		int32_t slot = rs->stack[i];
		if (slot > 0 && slot < rs->nr_heap_objs && rs->heap && rs->heap[slot]
				&& *(enum rsave_heap_tag *)rs->heap[slot] == RSAVE_DELEGATE)
			return true;
	}
	return false;
}

static enum rsm_dg_fix_status rsm_fix_native_dg_call_stack(struct rsave *rs, const struct ain *ext_ain)
{
	if (!rs || rs->version >= 14 || rs->comments_only)
		return RSM_DG_NO_ACTIVE;
	if (!rsm_save_may_have_active_dg_call(rs))
		return RSM_DG_NO_ACTIVE;
	if (!ext_ain || ext_ain->version >= 11 || ext_ain->nr_delegates <= 0)
		return RSM_DG_UNVERIFIED;

	if (!rs->return_records)
		return RSM_DG_UNVERIFIED;
	const struct rsave_return_record *rr = rs->return_records;
	if (rs->nr_return_records == rs->nr_call_frames) {
		rr++;
		if (rr == rs->return_records + rs->nr_return_records)
			rr = &rs->ip;
	} else if (rs->nr_return_records != rs->nr_call_frames - 1) {
		return RSM_DG_UNVERIFIED;
	}

	struct ain_sa_frame *frames = calloc((size_t)rs->nr_call_frames, sizeof(*frames));
	if (!frames)
		return RSM_DG_AMBIGUOUS;
	int nr_f = 0;
	bool has_any_dg_call = false;
	const uint32_t dg_width = 10;
	for (int32_t i = 0; i < rs->nr_call_frames; i++) {
		if (rs->call_frames[i].type != RSAVE_CALL_STACK_BOTTOM) {
			int fno = rsm_resolve_ain_func(ext_ain, rr->caller_func, rr->crc);
			if (fno < 0 || (rr->crc != 0 && ext_ain->functions[fno].crc != rr->crc)) {
				free(frames);
				return RSM_DG_UNVERIFIED;
			}
			uint32_t caller_addr = ext_ain->functions[fno].address;
			int32_t pause_ip = (int32_t)caller_addr + rr->local_addr;
			if (pause_ip < 0 || (uint32_t)pause_ip > ext_ain->code_size) {
				free(frames);
				return RSM_DG_UNVERIFIED;
			}
			frames[nr_f].fno = fno;
			frames[nr_f].pause_ip = (uint32_t)pause_ip;
			frames[nr_f].callee_obj = (rs->call_frames[i].type == RSAVE_METHOD_CALL
					|| rs->call_frames[i].struct_ptr >= 0)
				? rs->call_frames[i].struct_ptr : -1;
			if (i + 1 < rs->nr_call_frames && (uint32_t)pause_ip >= dg_width
					&& (uint32_t)pause_ip - dg_width >= caller_addr
					&& LittleEndian_getW(ext_ain->code, (uint32_t)pause_ip - dg_width) == DG_CALL) {
				has_any_dg_call = true;
			}
			nr_f++;
		}
		if (rr != &rs->ip && ++rr == rs->return_records + rs->nr_return_records)
			rr = &rs->ip;
	}

	if (nr_f < 2 || !has_any_dg_call) {
		free(frames);
		return RSM_DG_NO_ACTIVE;
	}

	struct ain_sa_dg_result resolved[128];
	int nr_resolved = 0;
	bool verified = ain_sa_resolve_dg_cursors(ext_ain, frames, nr_f,
		rs->stack, rs->stack_size, rsm_dg_match_cb, rs,
		resolved, 128, &nr_resolved);
	free(frames);
	if (!verified)
		return RSM_DG_AMBIGUOUS;

	int32_t insert_sp[128];
	int32_t insert_cur[128];
	int nr_ins = 0;
	for (int m = 0; m < nr_resolved; m++) {
		if (!resolved[m].has_native_cursor) {
			insert_sp[nr_ins] = resolved[m].dg_sp;
			insert_cur[nr_ins] = resolved[m].cursor;
			nr_ins++;
		}
	}
	if (nr_ins == 0)
		return RSM_DG_OK_UNCHANGED;

	int32_t new_size = rs->stack_size + nr_ins;
	int32_t *new_stack = malloc((size_t)new_size * sizeof(int32_t));
	if (!new_stack)
		return RSM_DG_AMBIGUOUS;
	int32_t out_i = 0;
	int ins_i = 0;
	for (int32_t i = 0; i < rs->stack_size; i++) {
		new_stack[out_i++] = rs->stack[i];
		if (ins_i < nr_ins && insert_sp[ins_i] == i) {
			new_stack[out_i++] = insert_cur[ins_i];
			ins_i++;
		}
	}
	free(rs->stack);
	rs->stack = new_stack;
	rs->stack_size = out_i;
	return RSM_DG_OK_MODIFIED;
}

/* ============================================================================
 * 4. Repair legacy xsystem4 RSAVE_METHOD_CALL frames with negative struct_ptr
 * ============================================================================ */

static bool rsm_repair_invalid_method_frames(struct rsave *rs)
{
	if (!rs || rs->version >= 14 || rs->comments_only || rs->nr_call_frames <= 0 || !rs->call_frames)
		return false;

	const struct rsave_return_record *rr = NULL;
	const struct rsave_return_record *rr_end = NULL;
	if (rs->return_records && rs->nr_return_records > 0) {
		if (rs->nr_return_records == rs->nr_call_frames) {
			rr = rs->return_records + 1;
			rr_end = rs->return_records + rs->nr_return_records;
			if (rr == rr_end)
				rr = &rs->ip;
		} else if (rs->nr_return_records == rs->nr_call_frames - 1) {
			rr = rs->return_records;
			rr_end = rs->return_records + rs->nr_return_records;
		}
	}

	bool modified = false;
	for (int32_t i = 0; i < rs->nr_call_frames; i++) {
		if (rs->call_frames[i].type == RSAVE_METHOD_CALL && rs->call_frames[i].struct_ptr < 0) {
			const char *cfunc = rr ? rr->caller_func : NULL;
			if (cfunc && strcmp(cfunc, "main") == 0)
				rs->call_frames[i].type = RSAVE_ENTRY_POINT;
			else
				rs->call_frames[i].type = RSAVE_FUNCTION_CALL;
			rs->call_frames[i].struct_ptr = -1;
			modified = true;
		}
		if (rr && rr != &rs->ip) {
			if (++rr == rr_end)
				rr = &rs->ip;
		}
	}
	return modified;
}

/* ============================================================================
 * Top-level RSM PC conversion entry point
 * ============================================================================ */

static bool rsm_convert_for_pc_export(struct rsave *rs, const struct ain *ext_ain)
{
	if (!rs || rs->version >= 14 || rs->comments_only)
		return false;
	enum rsm_dg_fix_status dg_st = rsm_fix_native_dg_call_stack(rs, ext_ain);
	if (dg_st == RSM_DG_AMBIGUOUS || dg_st == RSM_DG_UNVERIFIED)
		return false;

	bool modified = (dg_st == RSM_DG_OK_MODIFIED);
	if (rsm_repair_invalid_method_frames(rs))
		modified = true;
	if (rsm_repair_empty_arrays_and_delegates(rs, ext_ain, true))
		modified = true;

	struct rsm_pc_profile prof = rsm_detect_pc_profile(rs, ext_ain);

	for (int32_t i = 0; i < rs->nr_heap_objs; i++) {
		enum rsave_heap_tag *tag = rs->heap[i];
		if (!tag || *tag != RSAVE_ARRAY)
			continue;
		const struct rsave_heap_array *a = rs->heap[i];
		if (a->data_type != AIN_INT && a->data_type != AIN_ARRAY_INT && a->data_type != AIN_ARRAY)
			continue;
		if (a->nr_slots >= 6 && a->slots[0] == 'A' && a->slots[1] == 'D'
				&& a->slots[2] == 'L' && a->slots[3] == 0) {
			if (rsm_convert_adl_array(rs, i, &prof))
				modified = true;
		} else if (prof.pe != RSM_PE_PROF_NONE && a->nr_slots >= 10
				&& a->slots[0] == 'X' && a->slots[1] == 'P'
				&& a->slots[2] == 'E' && a->slots[3] == 0) {
			if (rsm_convert_xpe_array(rs, i, &prof))
				modified = true;
		} else if (prof.pe != RSM_PE_PROF_NONE && a->nr_slots >= 8
				&& a->slots[0] == 'X' && a->slots[1] == 'P'
				&& a->slots[2] == 'P' && a->slots[3] == '2' && a->slots[4] == 0) {
			if (rsm_convert_xpp2_array(rs, i, &prof))
				modified = true;
		}
	}

	return modified;
}
