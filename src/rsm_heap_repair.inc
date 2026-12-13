/* Shared RSM (< v14) empty array & empty delegate heap repair.
 *
 * Pure data-only (libsys4 + libc; zero GL, SDL, VM, or parts runtime deps) so
 * both runtime save (resume.c: vm_image_to_rsave) and offline PC export of
 * legacy saves (savedata_pc_rsm.inc: rsm_convert_for_pc_export) share the exact
 * same implementation.
 *
 * Why this is needed for native Windows System 4.0-4.3 (Rance 03, Evenicle,
 * Rance 09, Rance 01, Rance Quest, etc.):
 *   1. xsystem4 stores both empty arrays and empty delegates as heap[slot].page = NULL,
 *      which resume.c initially serializes as tag-3 RSAVE_ARRAY with data_type = 0
 *      (AIN_VOID) and struct_type = "".
 *   2. Native Sys42/Sys43 VM (e.g. Rance03.exe InitVars @ 0x5d37d7) always stamps
 *      data_type (canonical AIN_ARRAY_*) and struct_type on every empty CArrayPage,
 *      and allocates empty delegates as tag-5 CDelegatePage (RSAVE_DELEGATE).
 *   3. On Windows, calling A_PUSHBACK / GrowArray (Rance03.exe @ 0x5d4c50) on an
 *      array whose data_type is 0 (AIN_VOID) or an unsupported AIN_REF_ARRAY_*
 *      immediately fails with "配列ページの確保に失敗 : 命令コード【 A_PUSHBACK 】",
 *      and A_ALLOC / A_PUSHBACK on AIN_ARRAY_STRUCT with an empty struct_type fails
 *      struct instantiation.
 */

#ifndef RSM_HEAP_REPAIR_INC
#define RSM_HEAP_REPAIR_INC

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/savefile.h"
#include "system4/utfsjis.h"

enum rsm_hr_kind {
	RSM_HR_NONE = 0,
	RSM_HR_ARRAY = 1,
	RSM_HR_DELEGATE = 2,
	RSM_HR_CONFLICT = 3,
};

struct rsm_hr_infer {
	uint8_t kind;
	int32_t data_type;
	int32_t struct_type;
};

struct rsm_hr_ht {
	int32_t *slots;
	size_t mask;
};

static uint32_t rsm_hr_hash_str(const char *s)
{
	uint32_t h = 2166136261u;
	for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
		h ^= (uint32_t)*p;
		h *= 16777619u;
	}
	return h;
}

static bool rsm_hr_has_non_ascii(const char *s)
{
	if (!s)
		return false;
	for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
		if (*p >= 0x80)
			return true;
	}
	return false;
}

/* Encoding-aware symbol comparison (handles raw UTF-8 .ain vs GBK/SJIS saved symbols). */
static bool rsm_hr_symbols_equal(const char *a, const char *b)
{
	if (!a || !b)
		return false;
	if (strcmp(a, b) == 0)
		return true;
	bool a_na = rsm_hr_has_non_ascii(a);
	bool b_na = rsm_hr_has_non_ascii(b);
	if (!a_na || !b_na)
		return false;

	size_t alen = strlen(a);
	size_t blen = strlen(b);

	char as_buf[256], ag_buf[256], bs_buf[256], bg_buf[256];
	bool as_ok = false, ag_ok = false, bs_ok = false, bg_ok = false;
	char *as = cjk2utf_strict_buf(a, alen, false, as_buf, sizeof(as_buf), &as_ok);
	char *ag = cjk2utf_strict_buf(a, alen, true,  ag_buf, sizeof(ag_buf), &ag_ok);
	char *bs = cjk2utf_strict_buf(b, blen, false, bs_buf, sizeof(bs_buf), &bs_ok);
	char *bg = cjk2utf_strict_buf(b, blen, true,  bg_buf, sizeof(bg_buf), &bg_ok);

	const char *a_forms[3];
	const char *b_forms[3];
	int na = 0, nb = 0;
	if (sys4_bytes_look_utf8((const uint8_t *)a, alen))
		a_forms[na++] = a;
	if (as_ok && as)
		a_forms[na++] = as;
	if (ag_ok && ag)
		a_forms[na++] = ag;
	if (sys4_bytes_look_utf8((const uint8_t *)b, blen))
		b_forms[nb++] = b;
	if (bs_ok && bs)
		b_forms[nb++] = bs;
	if (bg_ok && bg)
		b_forms[nb++] = bg;

	bool match = false;
	for (int i = 0; i < na && !match; i++) {
		for (int j = 0; j < nb; j++) {
			if (strcmp(a_forms[i], b_forms[j]) == 0) {
				match = true;
				break;
			}
		}
	}

	if (as && as != as_buf) free(as);
	if (ag && ag != ag_buf) free(ag);
	if (bs && bs != bs_buf) free(bs);
	if (bg && bg != bg_buf) free(bg);
	return match;
}

static bool rsm_hr_ht_init(struct rsm_hr_ht *ht, int count)
{
	ht->slots = NULL;
	ht->mask = 0;
	if (count <= 0)
		return true;
	size_t cap = 16;
	size_t target = (size_t)count * 2;
	while (cap < target && cap <= ((size_t)1 << 24))
		cap <<= 1;
	ht->slots = malloc(cap * sizeof(int32_t));
	if (!ht->slots)
		return false;
	for (size_t i = 0; i < cap; i++)
		ht->slots[i] = -1;
	ht->mask = cap - 1;
	return true;
}

static void rsm_hr_ht_free(struct rsm_hr_ht *ht)
{
	free(ht->slots);
	ht->slots = NULL;
	ht->mask = 0;
}

static void rsm_hr_ht_insert(struct rsm_hr_ht *ht, const char *name, int32_t idx)
{
	if (!ht->slots || !name || !name[0])
		return;
	size_t pos = (size_t)rsm_hr_hash_str(name) & ht->mask;
	for (size_t step = 0; step <= ht->mask; step++) {
		size_t i = (pos + step) & ht->mask;
		if (ht->slots[i] < 0) {
			ht->slots[i] = idx;
			return;
		}
	}
}

static enum ain_data_type rsm_hr_canonical_array_type(enum ain_data_type dt)
{
	switch (dt) {
	case AIN_ARRAY_INT:
	case AIN_REF_ARRAY_INT:       return AIN_ARRAY_INT;
	case AIN_ARRAY_FLOAT:
	case AIN_REF_ARRAY_FLOAT:     return AIN_ARRAY_FLOAT;
	case AIN_ARRAY_STRING:
	case AIN_REF_ARRAY_STRING:    return AIN_ARRAY_STRING;
	case AIN_ARRAY_STRUCT:
	case AIN_REF_ARRAY_STRUCT:    return AIN_ARRAY_STRUCT;
	case AIN_ARRAY_FUNC_TYPE:
	case AIN_REF_ARRAY_FUNC_TYPE: return AIN_ARRAY_FUNC_TYPE;
	case AIN_ARRAY_BOOL:
	case AIN_REF_ARRAY_BOOL:      return AIN_ARRAY_BOOL;
	case AIN_ARRAY_LONG_INT:
	case AIN_REF_ARRAY_LONG_INT:  return AIN_ARRAY_LONG_INT;
	case AIN_ARRAY_DELEGATE:
	case AIN_REF_ARRAY_DELEGATE:  return AIN_ARRAY_DELEGATE;
	default:                      return AIN_VOID;
	}
}

static bool rsm_hr_is_delegate_type(enum ain_data_type dt)
{
	return dt == AIN_DELEGATE || dt == AIN_REF_DELEGATE;
}

static bool rsm_hr_vars_match(const struct ain_variable *vars, int nr_vars,
		const int32_t *types, int32_t nr_types)
{
	if (!types || nr_types <= 0)
		return true;
	if (!vars || nr_types > nr_vars)
		return false;
	for (int32_t k = 0; k < nr_types; k++) {
		if (types[k] != (int32_t)vars[k].type.data)
			return false;
	}
	return true;
}

static int rsm_hr_find_struct_by_name(const struct ain *a, const struct rsm_hr_ht *st_ht, const char *name)
{
	if (!a || !a->structures || a->nr_structures <= 0 || !name || !name[0])
		return -1;
	if (st_ht && st_ht->slots) {
		size_t pos = (size_t)rsm_hr_hash_str(name) & st_ht->mask;
		for (size_t step = 0; step <= st_ht->mask; step++) {
			int32_t idx = st_ht->slots[(pos + step) & st_ht->mask];
			if (idx < 0)
				break;
			if (a->structures[idx].name && strcmp(a->structures[idx].name, name) == 0)
				return idx;
		}
	}
	if (!rsm_hr_has_non_ascii(name))
		return -1;
	int matched = -1;
	for (int i = 0; i < a->nr_structures; i++) {
		if (a->structures[i].name && rsm_hr_symbols_equal(a->structures[i].name, name)) {
			if (matched >= 0)
				return -1;
			matched = i;
		}
	}
	return matched;
}

static bool rsm_hr_struct_candidates_compatible(const struct ain_struct *prev,
		const struct ain_struct *cand, int32_t nr_slots)
{
	int cmp_n = nr_slots;
	if (cand->nr_members < cmp_n) cmp_n = cand->nr_members;
	if (prev->nr_members < cmp_n) cmp_n = prev->nr_members;
	for (int k = 0; k < cmp_n; k++) {
		if (prev->members[k].type.data != cand->members[k].type.data
				|| prev->members[k].type.struc != cand->members[k].type.struc)
			return false;
	}
	return true;
}

static int rsm_hr_find_struct(const struct ain *a, const struct rsm_hr_ht *st_ht,
		const struct rsave_heap_struct *s, int32_t version)
{
	if (!a || !a->structures || a->nr_structures <= 0 || !s)
		return -1;
	if (version <= 4 && !s->struct_type.name) {
		int id = s->struct_type.id;
		if (id >= 0 && id < a->nr_structures
				&& rsm_hr_vars_match(a->structures[id].members, a->structures[id].nr_members,
					s->types, s->nr_types))
			return id;
		return -1;
	}
	const char *name = s->struct_type.name;
	if (!name || !name[0])
		return -1;

	/* Fast path: exact raw-byte hash lookup */
	int matched = -1;
	if (st_ht && st_ht->slots) {
		size_t pos = (size_t)rsm_hr_hash_str(name) & st_ht->mask;
		for (size_t step = 0; step <= st_ht->mask; step++) {
			int32_t idx = st_ht->slots[(pos + step) & st_ht->mask];
			if (idx < 0)
				break;
			const struct ain_struct *cand = &a->structures[idx];
			if (!cand->name || strcmp(cand->name, name) != 0)
				continue;
			if (!rsm_hr_vars_match(cand->members, cand->nr_members, s->types, s->nr_types))
				continue;
			if (matched < 0) {
				matched = idx;
			} else if (!rsm_hr_struct_candidates_compatible(&a->structures[matched], cand, s->nr_slots)) {
				return -1;
			}
		}
	}
	if (matched >= 0 || !rsm_hr_has_non_ascii(name))
		return matched;

	/* Encoding-aware fallback for UTF-8 .ain vs GBK/SJIS saved symbols */
	for (int idx = 0; idx < a->nr_structures; idx++) {
		const struct ain_struct *cand = &a->structures[idx];
		if (!cand->name || !rsm_hr_symbols_equal(cand->name, name))
			continue;
		if (!rsm_hr_vars_match(cand->members, cand->nr_members, s->types, s->nr_types))
			continue;
		if (matched < 0) {
			matched = idx;
		} else if (!rsm_hr_struct_candidates_compatible(&a->structures[matched], cand, s->nr_slots)) {
			return -1;
		}
	}
	return matched;
}

static bool rsm_hr_func_candidates_compatible(const struct ain_function *prev,
		const struct ain_function *cand, int32_t nr_slots)
{
	int cmp_n = nr_slots;
	if (cand->nr_vars < cmp_n) cmp_n = cand->nr_vars;
	if (prev->nr_vars < cmp_n) cmp_n = prev->nr_vars;
	for (int k = 0; k < cmp_n; k++) {
		if (prev->vars[k].type.data != cand->vars[k].type.data
				|| prev->vars[k].type.struc != cand->vars[k].type.struc)
			return false;
	}
	return true;
}

static int rsm_hr_find_function(const struct ain *a, const struct rsm_hr_ht *fn_ht,
		const struct rsave_heap_frame *f, int32_t version)
{
	if (!a || !a->functions || a->nr_functions <= 0 || !f)
		return -1;
	if (version <= 4 && !f->func.name) {
		int id = f->func.id;
		if (id >= 0 && id < a->nr_functions
				&& rsm_hr_vars_match(a->functions[id].vars, a->functions[id].nr_vars,
					f->types, f->nr_types))
			return id;
		return -1;
	}
	const char *name = f->func.name;
	if (!name || !name[0])
		return -1;

	/* Fast path: exact raw-byte hash lookup */
	int matched = -1;
	if (fn_ht && fn_ht->slots) {
		size_t pos = (size_t)rsm_hr_hash_str(name) & fn_ht->mask;
		for (size_t step = 0; step <= fn_ht->mask; step++) {
			int32_t idx = fn_ht->slots[(pos + step) & fn_ht->mask];
			if (idx < 0)
				break;
			const struct ain_function *cand = &a->functions[idx];
			if (!cand->name || strcmp(cand->name, name) != 0)
				continue;
			if (!rsm_hr_vars_match(cand->vars, cand->nr_vars, f->types, f->nr_types))
				continue;
			if (matched < 0) {
				matched = idx;
			} else {
				const struct ain_function *prev = &a->functions[matched];
				bool prev_exact = (prev->nr_vars == f->nr_slots);
				bool cand_exact = (cand->nr_vars == f->nr_slots);
				if (!prev_exact && cand_exact) {
					matched = idx;
				} else if (prev_exact == cand_exact
						&& !rsm_hr_func_candidates_compatible(prev, cand, f->nr_slots)) {
					return -1;
				}
			}
		}
	}
	if (matched >= 0 || !rsm_hr_has_non_ascii(name))
		return matched;

	/* Encoding-aware fallback for UTF-8 .ain vs GBK/SJIS saved symbols */
	for (int idx = 0; idx < a->nr_functions; idx++) {
		const struct ain_function *cand = &a->functions[idx];
		if (!cand->name || !rsm_hr_symbols_equal(cand->name, name))
			continue;
		if (!rsm_hr_vars_match(cand->vars, cand->nr_vars, f->types, f->nr_types))
			continue;
		if (matched < 0) {
			matched = idx;
		} else {
			const struct ain_function *prev = &a->functions[matched];
			bool prev_exact = (prev->nr_vars == f->nr_slots);
			bool cand_exact = (cand->nr_vars == f->nr_slots);
			if (!prev_exact && cand_exact) {
				matched = idx;
			} else if (prev_exact == cand_exact
					&& !rsm_hr_func_candidates_compatible(prev, cand, f->nr_slots)) {
				return -1;
			}
		}
	}
	return matched;
}

/* Verify a single return record (ip or call-stack frame) matches a function in `a`
 * by name (exact or encoding-aware) and exact CRC.
 * Returns: 1 = verified match, 0 = record absent/sentinel, -1 = mismatch. */
static int rsm_hr_check_return_record(const struct ain *a, const struct rsm_hr_ht *fn_ht,
		const struct rsave_return_record *rec)
{
	if (!rec || rec->return_addr < 0 || !rec->caller_func || !rec->caller_func[0])
		return 0;
	if (!a || !a->functions || a->nr_functions <= 0)
		return -1;

	const char *name = rec->caller_func;
	if (fn_ht && fn_ht->slots) {
		size_t pos = (size_t)rsm_hr_hash_str(name) & fn_ht->mask;
		for (size_t step = 0; step <= fn_ht->mask; step++) {
			int32_t idx = fn_ht->slots[(pos + step) & fn_ht->mask];
			if (idx < 0)
				break;
			const struct ain_function *fn = &a->functions[idx];
			if (!fn->name || strcmp(fn->name, name) != 0)
				continue;
			if (fn->crc != rec->crc)
				continue;
			if (a->code_size > 0 && rec->local_addr >= 0
					&& ((uint32_t)rec->local_addr > a->code_size
						|| fn->address > a->code_size - (uint32_t)rec->local_addr))
				continue;
			return 1;
		}
	}
	if (!rsm_hr_has_non_ascii(name))
		return -1;

	for (int idx = 0; idx < a->nr_functions; idx++) {
		const struct ain_function *fn = &a->functions[idx];
		if (!fn->name || !rsm_hr_symbols_equal(fn->name, name))
			continue;
		if (fn->crc != rec->crc)
			continue;
		if (a->code_size > 0 && rec->local_addr >= 0
				&& ((uint32_t)rec->local_addr > a->code_size
					|| fn->address > a->code_size - (uint32_t)rec->local_addr))
			continue;
		return 1;
	}
	return -1;
}

/* Return true if non-empty `name` matches any function in `a->functions[0 .. prefix_len - 1]`. */
static bool rsm_hr_func_name_in_prefix(const struct ain *a, const struct rsm_hr_ht *fn_ht,
		int32_t prefix_len, const char *name)
{
	if (!a || !a->functions || prefix_len <= 0 || !name || !name[0])
		return false;
	if (prefix_len > a->nr_functions)
		prefix_len = a->nr_functions;

	if (fn_ht && fn_ht->slots) {
		size_t pos = (size_t)rsm_hr_hash_str(name) & fn_ht->mask;
		for (size_t step = 0; step <= fn_ht->mask; step++) {
			int32_t idx = fn_ht->slots[(pos + step) & fn_ht->mask];
			if (idx < 0)
				break;
			if (idx >= prefix_len)
				continue;
			const char *an = a->functions[idx].name;
			if (an && strcmp(an, name) == 0)
				return true;
		}
		if (!rsm_hr_has_non_ascii(name))
			return false;
	}

	for (int32_t idx = 0; idx < prefix_len; idx++) {
		const char *an = a->functions[idx].name;
		if (an && rsm_hr_symbols_equal(an, name))
			return true;
	}
	return false;
}

/* Verify that external `ext_ain` matches the build that created `rs` before using
 * its schema to stamp array element struct names or re-tag empty delegates. */
static bool rsm_hr_ain_matches_save(const struct rsave *rs, const struct ain *a,
		const struct rsm_hr_ht *fn_ht)
{
	if (!rs || !a)
		return false;

	int verified = 0;

	/* 1. Verify current IP return record (function name + CRC + code range) */
	int ip_st = rsm_hr_check_return_record(a, fn_ht, &rs->ip);
	if (ip_st < 0)
		return false;
	if (ip_st > 0)
		verified++;

	/* 2. Verify all saved call-stack return records */
	if (rs->return_records && rs->nr_return_records > 0) {
		for (int32_t i = 0; i < rs->nr_return_records; i++) {
			int st = rsm_hr_check_return_record(a, fn_ht, &rs->return_records[i]);
			if (st < 0)
				return false;
			if (st > 0)
				verified++;
		}
	}

	/* 3. Verify saved function-name table (RSM v6+) aligns 1-to-1 with `a->functions`.
	 *    Runtime hacks (e.g. apply_rance03_message_layout, set_msgskip_delay, and
	 *    bold-font wrappers in hacks.c) call ain_dup_function(), which appends copies
	 *    of existing function entries to the end of `ain->functions`. Allow trailing
	 *    entries on either side only when every trailing name duplicates an existing
	 *    function in the aligned prefix, while still rejecting unknown trailing names. */
	if (rs->nr_func_names > 0 && rs->func_names) {
		if (!a->functions || a->nr_functions <= 0)
			return false;
		int32_t min_n = rs->nr_func_names < a->nr_functions
				? rs->nr_func_names : a->nr_functions;
		for (int32_t i = 0; i < min_n; i++) {
			const char *sn = rs->func_names[i] ? rs->func_names[i] : "";
			const char *an = a->functions[i].name ? a->functions[i].name : "";
			if (!rsm_hr_symbols_equal(sn, an))
				return false;
		}
		for (int32_t i = min_n; i < rs->nr_func_names; i++) {
			if (!rsm_hr_func_name_in_prefix(a, fn_ht, min_n, rs->func_names[i]))
				return false;
		}
		for (int32_t i = min_n; i < a->nr_functions; i++) {
			if (!rsm_hr_func_name_in_prefix(a, fn_ht, min_n, a->functions[i].name))
				return false;
		}
		verified++;
	}

	/* 4. Verify RSAVE_GLOBALS type vector aligns with `a->globals` */
	for (int32_t i = 0; i < rs->nr_heap_objs; i++) {
		enum rsave_heap_tag *tag = rs->heap[i];
		if (!tag || *tag != RSAVE_GLOBALS)
			continue;
		const struct rsave_heap_frame *g = rs->heap[i];
		if (g->nr_types > 0 && g->types) {
			if (g->nr_types != a->nr_globals)
				return false;
			for (int32_t k = 0; k < g->nr_types; k++) {
				if (g->types[k] != (int32_t)a->globals[k].type.data)
					return false;
			}
		}
	}

	return verified > 0;
}

static bool rsm_hr_record(struct rsm_hr_infer *infer, int32_t nr_heap, int32_t slot,
		enum rsm_hr_kind kind, int32_t data_type, int32_t struct_type)
{
	if (slot < 0 || slot >= nr_heap || kind == RSM_HR_NONE)
		return false;
	struct rsm_hr_infer *dst = &infer[slot];
	if (dst->kind == RSM_HR_CONFLICT)
		return false;
	if (dst->kind == RSM_HR_NONE) {
		dst->kind = (uint8_t)kind;
		dst->data_type = data_type;
		dst->struct_type = struct_type;
		return true;
	}
	if (dst->kind != (uint8_t)kind) {
		dst->kind = RSM_HR_CONFLICT;
		return true;
	}
	if (kind == RSM_HR_ARRAY) {
		if (dst->data_type != data_type) {
			dst->kind = RSM_HR_CONFLICT;
			return true;
		}
		if (data_type == AIN_ARRAY_STRUCT) {
			if (dst->struct_type < 0 && struct_type >= 0) {
				dst->struct_type = struct_type;
				return true;
			}
			if (dst->struct_type >= 0 && struct_type >= 0 && dst->struct_type != struct_type) {
				dst->kind = RSM_HR_CONFLICT;
				return true;
			}
		}
	}
	return false;
}

static void rsm_hr_scan_vars(struct rsm_hr_infer *infer, int32_t nr_heap,
		const struct ain_variable *vars, int nr_vars,
		const int32_t *types, int32_t nr_types,
		const int32_t *slots, int32_t nr_slots)
{
	if (!vars || !slots || nr_vars <= 0 || nr_slots <= 0)
		return;
	int32_t n = nr_slots < nr_vars ? nr_slots : nr_vars;
	for (int32_t k = 0; k < n; k++) {
		enum ain_data_type dt = vars[k].type.data;
		if (types && nr_types > 0) {
			if (k >= nr_types || types[k] != (int32_t)dt)
				continue;
		}
		int32_t target = slots[k];
		if (target < 0 || target >= nr_heap)
			continue;
		enum ain_data_type canon = rsm_hr_canonical_array_type(dt);
		if (canon != AIN_VOID) {
			int32_t st = (canon == AIN_ARRAY_STRUCT) ? vars[k].type.struc : -1;
			rsm_hr_record(infer, nr_heap, target, RSM_HR_ARRAY, (int32_t)canon, st);
		} else if (rsm_hr_is_delegate_type(dt)) {
			rsm_hr_record(infer, nr_heap, target, RSM_HR_DELEGATE, AIN_VOID, -1);
		}
	}
}

static bool rsm_repair_empty_arrays_and_delegates(struct rsave *rs, const struct ain *a,
		bool verify_alignment)
{
	if (!rs || rs->version >= 14 || rs->comments_only)
		return false;
	if (rs->nr_heap_objs <= 0 || !rs->heap)
		return false;

	bool modified = false;
	int32_t nr_heap = rs->nr_heap_objs;

	/* Schema-independent pass: normalize AIN_REF_ARRAY_* -> canonical AIN_ARRAY_*
	 * (Rance03.exe GrowArray @ 0x5d4c50 rejects AIN_REF_ARRAY_INT/FLOAT/BOOL/etc.). */
	for (int32_t i = 0; i < nr_heap; i++) {
		enum rsave_heap_tag *tag = rs->heap[i];
		if (!tag || *tag != RSAVE_ARRAY)
			continue;
		struct rsave_heap_array *arr = rs->heap[i];
		enum ain_data_type cur_canon = rsm_hr_canonical_array_type(arr->data_type);
		if (cur_canon != AIN_VOID && arr->data_type != cur_canon) {
			arr->data_type = cur_canon;
			modified = true;
		}
	}

	if (!a || a->version >= 11)
		return modified;

	struct rsm_hr_ht st_ht = {0};
	struct rsm_hr_ht fn_ht = {0};
	if (!rsm_hr_ht_init(&st_ht, a->nr_structures) || !rsm_hr_ht_init(&fn_ht, a->nr_functions)) {
		rsm_hr_ht_free(&st_ht);
		rsm_hr_ht_free(&fn_ht);
		return modified;
	}
	for (int i = 0; i < a->nr_structures; i++)
		rsm_hr_ht_insert(&st_ht, a->structures[i].name, i);
	for (int i = 0; i < a->nr_functions; i++)
		rsm_hr_ht_insert(&fn_ht, a->functions[i].name, i);

	if (verify_alignment && !rsm_hr_ain_matches_save(rs, a, &fn_ht)) {
		rsm_hr_ht_free(&st_ht);
		rsm_hr_ht_free(&fn_ht);
		return modified;
	}

	struct rsm_hr_infer *infer = calloc((size_t)nr_heap, sizeof(*infer));
	if (!infer) {
		rsm_hr_ht_free(&st_ht);
		rsm_hr_ht_free(&fn_ht);
		return modified;
	}

	/* Pass 1: seed types from RSAVE_GLOBALS, RSAVE_LOCALS, RSAVE_STRUCT,
	 * and already-typed RSAVE_ARRAY objects. */
	for (int32_t i = 0; i < nr_heap; i++) {
		enum rsave_heap_tag *tag = rs->heap[i];
		if (!tag)
			continue;
		switch (*tag) {
		case RSAVE_GLOBALS: {
			const struct rsave_heap_frame *f = rs->heap[i];
			rsm_hr_scan_vars(infer, nr_heap, a->globals, a->nr_globals,
					f->types, f->nr_types, f->slots, f->nr_slots);
			break;
		}
		case RSAVE_LOCALS: {
			const struct rsave_heap_frame *f = rs->heap[i];
			int fno = rsm_hr_find_function(a, &fn_ht, f, rs->version);
			if (fno >= 0) {
				rsm_hr_scan_vars(infer, nr_heap, a->functions[fno].vars, a->functions[fno].nr_vars,
						f->types, f->nr_types, f->slots, f->nr_slots);
			}
			break;
		}
		case RSAVE_STRUCT: {
			const struct rsave_heap_struct *s = rs->heap[i];
			int sno = rsm_hr_find_struct(a, &st_ht, s, rs->version);
			if (sno >= 0) {
				rsm_hr_scan_vars(infer, nr_heap, a->structures[sno].members, a->structures[sno].nr_members,
						s->types, s->nr_types, s->slots, s->nr_slots);
			}
			break;
		}
		case RSAVE_ARRAY: {
			const struct rsave_heap_array *arr = rs->heap[i];
			enum ain_data_type canon = rsm_hr_canonical_array_type(arr->data_type);
			if (canon != AIN_VOID) {
				int32_t st_idx = -1;
				if (canon == AIN_ARRAY_STRUCT) {
					if (arr->struct_type.name && arr->struct_type.name[0]) {
						st_idx = rsm_hr_find_struct_by_name(a, &st_ht, arr->struct_type.name);
					} else if (!arr->struct_type.name && rs->version <= 4
							&& arr->struct_type.id >= 0 && arr->struct_type.id < a->nr_structures) {
						st_idx = arr->struct_type.id;
					}
				}
				rsm_hr_record(infer, nr_heap, i, RSM_HR_ARRAY, (int32_t)canon, st_idx);
			}
			break;
		}
		default:
			break;
		}
	}

	/* Pass 2: fixed-point propagation through multi-dimensional arrays and 1D array@delegate. */
	for (int iter = 0; iter < 32; iter++) {
		bool changed = false;
		for (int32_t i = 0; i < nr_heap; i++) {
			enum rsave_heap_tag *tag = rs->heap[i];
			if (!tag || *tag != RSAVE_ARRAY || infer[i].kind != RSM_HR_ARRAY)
				continue;
			const struct rsave_heap_array *arr = rs->heap[i];
			if (arr->nr_slots <= 0)
				continue;
			if (arr->rank_minus_1 >= 1) {
				for (int32_t k = 0; k < arr->nr_slots; k++) {
					if (rsm_hr_record(infer, nr_heap, arr->slots[k],
							RSM_HR_ARRAY, infer[i].data_type, infer[i].struct_type))
						changed = true;
				}
			} else if (arr->rank_minus_1 == 0 && infer[i].data_type == AIN_ARRAY_DELEGATE) {
				for (int32_t k = 0; k < arr->nr_slots; k++) {
					if (rsm_hr_record(infer, nr_heap, arr->slots[k],
							RSM_HR_DELEGATE, AIN_VOID, -1))
						changed = true;
				}
			}
		}
		if (!changed)
			break;
	}

	/* Pass 3: apply repairs to RSAVE_ARRAY heap objects. */
	for (int32_t i = 0; i < nr_heap; i++) {
		enum rsave_heap_tag *tag = rs->heap[i];
		if (!tag || *tag != RSAVE_ARRAY)
			continue;
		struct rsave_heap_array *arr = rs->heap[i];

		/* (a) Empty untyped RSAVE_ARRAY inferred as AIN_DELEGATE -> tag-5 RSAVE_DELEGATE (v9+). */
		if (rs->version >= 9 && arr->nr_slots == 0 && arr->is_not_empty == 0
				&& arr->rank_minus_1 < 0 && arr->data_type == AIN_VOID
				&& infer[i].kind == RSM_HR_DELEGATE) {
			struct rsave_heap_delegate *dg = calloc(1, sizeof(*dg));
			if (!dg)
				continue;
			dg->tag = RSAVE_DELEGATE;
			dg->ref = arr->ref;
			dg->seq = arr->seq;
			dg->nr_slots = 0;
			free(arr->struct_type.name);
			free(arr);
			rs->heap[i] = dg;
			modified = true;
			continue;
		}

		/* (b) Populate missing data_type and/or missing struct_type from graph inference. */
		if (infer[i].kind == RSM_HR_ARRAY && infer[i].data_type != AIN_VOID) {
			bool filled_data_type = false;
			if (arr->data_type == AIN_VOID) {
				arr->data_type = (enum ain_data_type)infer[i].data_type;
				filled_data_type = true;
				modified = true;
			}
			if (arr->data_type == AIN_ARRAY_STRUCT
					&& infer[i].struct_type >= 0 && infer[i].struct_type < a->nr_structures) {
				if (rs->version <= 4) {
					if (arr->struct_type.name || arr->struct_type.id != infer[i].struct_type) {
						free(arr->struct_type.name);
						arr->struct_type.name = NULL;
						arr->struct_type.id = infer[i].struct_type;
						modified = true;
					}
				} else {
					const char *sname = a->structures[infer[i].struct_type].name;
					if (sname && sname[0]
							&& (!arr->struct_type.name || arr->struct_type.name[0] == '\0')) {
						free(arr->struct_type.name);
						arr->struct_type.name = xstrdup(sname);
						arr->struct_type.id = infer[i].struct_type;
						modified = true;
					}
				}
			} else if (arr->data_type != AIN_ARRAY_STRUCT) {
				if (rs->version <= 4) {
					if (arr->struct_type.name) {
						free(arr->struct_type.name);
						arr->struct_type.name = NULL;
						arr->struct_type.id = -1;
						modified = true;
					} else if (filled_data_type) {
						arr->struct_type.id = -1;
					}
				} else if (!arr->struct_type.name) {
					arr->struct_type.name = xstrdup("");
					arr->struct_type.id = -1;
					modified = true;
				}
			}
		}
	}

	rsm_hr_ht_free(&st_ht);
	rsm_hr_ht_free(&fn_ht);
	free(infer);
	return modified;
}

#endif /* RSM_HEAP_REPAIR_INC */
