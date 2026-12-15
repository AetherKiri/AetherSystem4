/* Copyright (C) 2026 AliceHub contributors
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

/* Deterministic AIN (< v11) bytecode CFG operand-stack depth analyzer for
 * distinguishing native Windows Sys42/Sys43 DG_CALL iteration cursors from
 * callee expression temporaries and frame page slots without heuristics.
 */

#ifndef XSYSTEM4_AIN_STACK_ANALYSIS_INC
#define XSYSTEM4_AIN_STACK_ANALYSIS_INC

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>

#include "system4/ain.h"
#include "system4/instructions.h"
#include "system4/little_endian.h"

struct ain_sa_frame {
	int fno;
	uint32_t pause_ip;
	int32_t callee_obj;
};

struct ain_sa_dg_result {
	int32_t frame_idx;
	uint32_t dg_ip;
	int32_t dg_sp;
	int32_t cursor;
	bool has_native_cursor;
};

/* Callback to validate a delegate slot on the operand stack.
 * Returns -2 if dg_slot is not a valid DELEGATE_PAGE.
 * When dg_slot IS a valid DELEGATE_PAGE, writes *out_numof = entry count (>= 0) and:
 * - check_idx < 0: returns first matching index >= 0 for (callee_obj, callee_fno), or -1 if absent.
 * - check_idx >= 0: returns check_idx if 0 <= check_idx < numof and entry check_idx matches, else -1.
 */
typedef int (*ain_sa_dg_match_fn)(void *ctx, int32_t dg_slot,
		int32_t callee_obj, int32_t callee_fno,
		int32_t *out_numof, int32_t check_idx);

static inline int32_t ain_sa_instr_width(const struct ain *a, enum opcode op)
{
	if (!a || a->version >= 11)
		return 0;
	switch (op) {
	case NEW:
	case S_MOD:
	case OBJSWAP:
	case DG_STR_TO_METHOD:
		return 2;
	case CALLHLL:
		return 10;
	default:
		if ((int)op < 0 || (int)op >= NR_OPCODES || !instructions[op].implemented)
			return 0;
		return 2 + instructions[op].nr_args * 4;
	}
}

static inline int32_t ain_sa_type_ret_width(const struct ain_type *t)
{
	if (!t || t->data == AIN_VOID)
		return 0;
	switch (t->data) {
	case AIN_REF_INT:
	case AIN_REF_FLOAT:
	case AIN_REF_BOOL:
	case AIN_REF_LONG_INT:
	case AIN_REF_FUNC_TYPE:
	case AIN_REF_ENUM:
		return 2;
	default:
		return 1;
	}
}

static inline int32_t ain_sa_hll_arg_width(enum ain_data_type dt)
{
	if (dt == AIN_VOID)
		return 0;
	switch (dt) {
	case AIN_REF_INT:
	case AIN_REF_FLOAT:
	case AIN_REF_BOOL:
	case AIN_REF_LONG_INT:
	case AIN_REF_FUNC_TYPE:
	case AIN_REF_ENUM:
		return 2;
	default:
		return 1;
	}
}

struct ain_sa_ins {
	uint32_t ip;
	uint16_t op;
	uint8_t width;
};

static int32_t ain_sa_find_ins(const struct ain_sa_ins *ins, int32_t nr_ins, uint32_t ip)
{
	int32_t lo = 0, hi = nr_ins - 1;
	while (lo <= hi) {
		int32_t mid = lo + (hi - lo) / 2;
		if (ins[mid].ip == ip)
			return mid;
		if (ins[mid].ip < ip)
			lo = mid + 1;
		else
			hi = mid - 1;
	}
	return -1;
}

static bool ain_sa_ins_effect(const struct ain *a, const struct ain_sa_ins *ins,
		int32_t idx, int32_t *out_pop, int32_t *out_push)
{
	enum opcode op = (enum opcode)ins[idx].op;
	uint32_t ip = ins[idx].ip;
	switch (op) {
	case CALLFUNC: {
		int32_t fno = (int32_t)LittleEndian_getDW(a->code, ip + 2);
		if (fno < 0 || fno >= a->nr_functions)
			return false;
		*out_pop = a->functions[fno].nr_args;
		*out_push = ain_sa_type_ret_width(&a->functions[fno].return_type);
		return true;
	}
	case CALLMETHOD: {
		int32_t fno = (int32_t)LittleEndian_getDW(a->code, ip + 2);
		if (fno < 0 || fno >= a->nr_functions)
			return false;
		*out_pop = 1 + a->functions[fno].nr_args;
		*out_push = ain_sa_type_ret_width(&a->functions[fno].return_type);
		return true;
	}
	case CALLFUNC2: {
		if (idx <= 0 || ins[idx - 1].op != PUSH)
			return false;
		int32_t ft_no = (int32_t)LittleEndian_getDW(a->code, ins[idx - 1].ip + 2);
		if (ft_no < 0 || ft_no >= a->nr_function_types)
			return false;
		*out_pop = 2 + a->function_types[ft_no].nr_arguments;
		*out_push = ain_sa_type_ret_width(&a->function_types[ft_no].return_type);
		return true;
	}
	case CALLHLL: {
		int32_t lib = (int32_t)LittleEndian_getDW(a->code, ip + 2);
		int32_t fn = (int32_t)LittleEndian_getDW(a->code, ip + 6);
		if (lib < 0 || lib >= a->nr_libraries)
			return false;
		if (fn < 0 || fn >= a->libraries[lib].nr_functions)
			return false;
		const struct ain_hll_function *hf = &a->libraries[lib].functions[fn];
		int32_t pop = 0;
		for (int i = 0; i < hf->nr_arguments; i++)
			pop += ain_sa_hll_arg_width(hf->arguments[i].type.data);
		*out_pop = pop;
		*out_push = ain_sa_type_ret_width(&hf->return_type);
		return true;
	}
	case CALLSYS: {
		int32_t sys = (int32_t)LittleEndian_getDW(a->code, ip + 2);
		if (sys >= 0 && sys < NR_SYSCALLS && syscalls[sys].implemented) {
			int32_t pop = 0;
			for (unsigned i = 0; i < syscalls[sys].nr_args; i++)
				pop += ain_sa_hll_arg_width(syscalls[sys].argtypes[i]);
			*out_pop = pop;
			*out_push = ain_sa_hll_arg_width(syscalls[sys].return_type.data);
			return true;
		}
		/* xsystem4 extra syscalls */
		if (sys == 0x1000) { *out_pop = 1; *out_push = 1; return true; }
		if (sys == 0x1001) { *out_pop = 1; *out_push = 0; return true; }
		return false;
	}
	case DG_CALL: {
		int32_t dg_no = (int32_t)LittleEndian_getDW(a->code, ip + 2);
		if (dg_no < 0 || dg_no >= a->nr_delegates)
			return false;
		const struct ain_function_type *dg = &a->delegates[dg_no];
		*out_pop = (dg->nr_arguments > 0 ? dg->nr_arguments : 0) + 1;
		*out_push = ain_sa_type_ret_width(&dg->return_type);
		return true;
	}
	case A_ALLOC:
	case A_REALLOC: {
		if (idx <= 0 || ins[idx - 1].op != PUSH)
			return false;
		int32_t rank = (int32_t)LittleEndian_getDW(a->code, ins[idx - 1].ip + 2);
		if (rank < 0 || rank > 16)
			return false;
		*out_pop = rank + 3;
		*out_push = 0;
		return true;
	}
	case CHECKUDO:
		*out_pop = 1; *out_push = 0; return true;
	case A_NUMOF:
		*out_pop = 3; *out_push = 1; return true;
	case A_COPY:
		*out_pop = 6; *out_push = 1; return true;
	case A_FILL:
		*out_pop = 5; *out_push = 1; return true;
	case A_REF:
		*out_pop = 1; *out_push = 1; return true;
	case FTOS:
		*out_pop = 2; *out_push = 1; return true;
	case SH_STRUCTREF_GT_IMM:
		*out_pop = 0; *out_push = 1; return true;
	case SH_SASSIGN_STRUCTSREF:
	case SH_SASSIGN_GLOBALSREF:
		*out_pop = 1; *out_push = 0; return true;
	case SR_ASSIGN:
		*out_pop = a->version > 1 ? 3 : 2; *out_push = 1; return true;
	case NEW:
		*out_pop = 1; *out_push = 1; return true;
	case DG_CALLBEGIN:
		*out_pop = 0; *out_push = 0; return true;
	case A_SORT:
		*out_pop = a->version >= 8 ? 4 : 3; *out_push = 0; return true;
	case A_FIND:
		*out_pop = a->version >= 8 ? 7 : 6; *out_push = 1; return true;
	case ASSERT:
		*out_pop = 4; *out_push = 0; return true;
	case _MSG:
		*out_pop = 0; *out_push = 0; return true;
	case S_ERASE:
		return false;
	default:
		if ((int)op < 0 || (int)op >= NR_OPCODES || !instructions[op].implemented)
			return false;
		*out_pop = instructions[op].nr_stack_args;
		*out_push = instructions[op].nr_stack_out;
		return true;
	}
}

static bool ain_sa_enqueue(int32_t *depth_in, int32_t *queue, int32_t *qtail,
		int32_t nr_ins, int32_t target, int32_t depth)
{
	if (target < 0 || target >= nr_ins || depth < 0)
		return false;
	if (depth_in[target] < 0) {
		depth_in[target] = depth;
		queue[(*qtail)++] = target;
		return true;
	}
	return depth_in[target] == depth;
}

static bool ain_sa_analyze_frame(const struct ain *a, int fno, uint32_t pause_ip,
		int32_t *out_live_depth, bool *out_is_dg_call, uint32_t *out_dg_ip)
{
	if (!a || !a->code || a->version >= 11 || fno < 0 || fno >= a->nr_functions)
		return false;
	uint32_t func_start = a->functions[fno].address;
	if (func_start >= a->code_size || pause_ip < func_start || pause_ip > a->code_size)
		return false;
	if (pause_ip == func_start) {
		*out_live_depth = 0;
		*out_is_dg_call = false;
		*out_dg_ip = 0;
		return true;
	}

	int32_t cap = 256;
	int32_t nr_ins = 0;
	struct ain_sa_ins *ins = malloc((size_t)cap * sizeof(*ins));
	if (!ins)
		return false;

	uint32_t ip = func_start;
	int32_t pause_pred = -1;
	bool decode_ok = true;
	while (ip + 2 <= a->code_size) {
		uint16_t op = LittleEndian_getW(a->code, ip);
		if (ip > func_start && (op == FUNC || op == _EOF))
			break;
		int32_t w = ain_sa_instr_width(a, (enum opcode)op);
		if (w <= 0 || ip + (uint32_t)w > a->code_size) {
			decode_ok = false;
			break;
		}
		if (nr_ins >= cap) {
			/* Giant generated ADV dispatchers (e.g. Rance 03 / Evenicle
			 * CADVCallFunction@SYS_ADV_CallFunction) exceed 262,144 instructions. */
			if (cap >= 4194304) {
				decode_ok = false;
				break;
			}
			cap *= 2;
			struct ain_sa_ins *ni = realloc(ins, (size_t)cap * sizeof(*ins));
			if (!ni) {
				decode_ok = false;
				break;
			}
			ins = ni;
		}
		ins[nr_ins].ip = ip;
		ins[nr_ins].op = op;
		ins[nr_ins].width = (uint8_t)w;
		if (ip + (uint32_t)w == pause_ip)
			pause_pred = nr_ins;
		nr_ins++;
		ip += (uint32_t)w;
		if (op == ENDFUNC)
			break;
	}
	if (!decode_ok || pause_pred < 0 || nr_ins <= 0) {
		free(ins);
		return false;
	}

	int32_t *depth_in = malloc((size_t)nr_ins * sizeof(int32_t));
	int32_t *queue = malloc((size_t)nr_ins * sizeof(int32_t));
	if (!depth_in || !queue) {
		free(depth_in);
		free(queue);
		free(ins);
		return false;
	}
	for (int32_t i = 0; i < nr_ins; i++)
		depth_in[i] = -1;

	int32_t qhead = 0, qtail = 0;
	depth_in[0] = 0;
	queue[qtail++] = 0;

	bool ok = true;
	while (qhead < qtail && ok) {
		int32_t idx = queue[qhead++];
		int32_t d = depth_in[idx];
		enum opcode op = (enum opcode)ins[idx].op;
		uint32_t cur_ip = ins[idx].ip;

		if (op == RETURN || op == ENDFUNC)
			continue;
		if (op == JUMP) {
			uint32_t dst = LittleEndian_getDW(a->code, cur_ip + 2);
			int32_t tidx = ain_sa_find_ins(ins, nr_ins, dst);
			if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d))
				ok = false;
			continue;
		}
		if (op == IFZ || op == IFNZ) {
			if (d < 1) { ok = false; break; }
			uint32_t dst = LittleEndian_getDW(a->code, cur_ip + 2);
			int32_t tidx = ain_sa_find_ins(ins, nr_ins, dst);
			if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d - 1))
				ok = false;
			if (ok && idx + 1 < nr_ins) {
				if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, idx + 1, d - 1))
					ok = false;
			}
			continue;
		}
		if (op == SWITCH || op == STRSWITCH) {
			if (d < 1) { ok = false; break; }
			int32_t swno = (int32_t)LittleEndian_getDW(a->code, cur_ip + 2);
			if (swno < 0 || swno >= a->nr_switches) { ok = false; break; }
			const struct ain_switch *sw = &a->switches[swno];
			for (int c = 0; c < sw->nr_cases && ok; c++) {
				int32_t tidx = ain_sa_find_ins(ins, nr_ins, sw->cases[c].address);
				if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d - 1))
					ok = false;
			}
			if (ok) {
				if (sw->default_address > 0) {
					int32_t tidx = ain_sa_find_ins(ins, nr_ins, sw->default_address);
					if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d - 1))
						ok = false;
				} else if (idx + 1 < nr_ins) {
					if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, idx + 1, d - 1))
						ok = false;
				}
			}
			continue;
		}

		int32_t pop = 0, push = 0;
		if (!ain_sa_ins_effect(a, ins, idx, &pop, &push)) {
			ok = false;
			break;
		}
		if (d < pop) {
			ok = false;
			break;
		}
		int32_t d_after = d - pop + push;
		if (op == DG_CALL) {
			/* Do not follow the fallthrough JUMP back to DG_CALL (non-void
			 * callbacks return values on the back-edge); only follow end_addr. */
			uint32_t end_addr = LittleEndian_getDW(a->code, cur_ip + 6);
			int32_t tidx = ain_sa_find_ins(ins, nr_ins, end_addr);
			if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d_after))
				ok = false;
			continue;
		}
		/* Conditional jump shorthands (SH_IF_*) encode their branch target in a
		 * T_ADDR immediate operand and fall through to idx + 1 otherwise. */
		if ((int)op >= 0 && (int)op < NR_OPCODES) {
			for (int ai = 0; ai < instructions[op].nr_args; ai++) {
				if (instructions[op].args[ai] == T_ADDR) {
					uint32_t dst = LittleEndian_getDW(a->code, cur_ip + 2 + (uint32_t)ai * 4u);
					int32_t tidx = ain_sa_find_ins(ins, nr_ins, dst);
					if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, tidx, d_after))
						ok = false;
					break;
				}
			}
		}
		if (ok && idx + 1 < nr_ins) {
			if (!ain_sa_enqueue(depth_in, queue, &qtail, nr_ins, idx + 1, d_after))
				ok = false;
		}
	}

	if (ok && depth_in[pause_pred] >= 0) {
		enum opcode pop_op = (enum opcode)ins[pause_pred].op;
		int32_t d_before = depth_in[pause_pred];
		if (pop_op == DG_CALL) {
			/* DG_CALL keeps [arg0..argN-1, dg_handle] on the operand stack. */
			*out_live_depth = d_before;
			*out_is_dg_call = true;
			*out_dg_ip = ins[pause_pred].ip;
		} else {
			int32_t pop = 0, push = 0;
			if (!ain_sa_ins_effect(a, ins, pause_pred, &pop, &push) || d_before < pop) {
				ok = false;
			} else {
				*out_live_depth = d_before - pop;
				*out_is_dg_call = false;
				*out_dg_ip = 0;
			}
		}
	} else {
		ok = false;
	}

	free(depth_in);
	free(queue);
	free(ins);
	return ok;
}

/* Resolve all active DG_CALL frames deterministically against stack[0..stack_size).
 * Returns true iff bytecode analysis succeeded for every frame AND yielded a
 * unique valid native-cursor assignment matching the exact operand stack size.
 * Sets *out_nr_dg = number of active DG_CALL frames (may be 0).
 */
static bool ain_sa_resolve_dg_cursors(const struct ain *a,
		const struct ain_sa_frame *frames, int nr_frames,
		const int32_t *stack_vals, int32_t stack_size,
		ain_sa_dg_match_fn match_fn, void *match_ctx,
		struct ain_sa_dg_result *out_dg, int max_dg, int *out_nr_dg)
{
	if (!out_nr_dg)
		return false;
	*out_nr_dg = 0;
	if (!a || a->version >= 11 || !frames || nr_frames <= 0 || stack_size < 0)
		return false;

	struct {
		int32_t frame_idx;
		uint32_t dg_ip;
		int32_t base_dg_sp;
		int32_t callee_obj;
		int32_t callee_fno;
	} dg[128];
	int nr_dg = 0;
	int32_t expected_total = 0;

	for (int k = 0; k < nr_frames; k++) {
		int32_t live_depth = 0;
		bool is_dg = false;
		uint32_t dg_ip = 0;
		if (!ain_sa_analyze_frame(a, frames[k].fno, frames[k].pause_ip,
				&live_depth, &is_dg, &dg_ip)) {
			return false;
		}
		expected_total += live_depth;
		if (is_dg) {
			if (k + 1 >= nr_frames || live_depth < 1 || nr_dg >= 128 || nr_dg >= max_dg)
				return false;
			dg[nr_dg].frame_idx = k + 1;
			dg[nr_dg].dg_ip = dg_ip;
			dg[nr_dg].base_dg_sp = expected_total - 1;
			dg[nr_dg].callee_obj = frames[k + 1].callee_obj;
			dg[nr_dg].callee_fno = frames[k + 1].fno;
			nr_dg++;
		}
	}

	if (nr_dg == 0) {
		*out_nr_dg = 0;
		return stack_size == expected_total;
	}

	int32_t extra = stack_size - expected_total;
	if (extra < 0 || extra > nr_dg)
		return false;

	/* Enumerate bitmasks of length nr_dg with popcount == extra.
	 * For nr_dg > 16, only allow the unambiguous all-0 or all-1 cases.
	 * Track exact callback matches separately from removed-binding fallbacks so
	 * a uniquely exact layout is never vetoed by a relaxed candidate. */
	bool exact_has[128], relaxed_has[128];
	int32_t exact_sp[128], relaxed_sp[128];
	int32_t exact_cur[128], relaxed_cur[128];
	int exact_matches = 0, relaxed_matches = 0;

	uint32_t mask_count = 0;
	bool only_uniform = (nr_dg > 16);
	if (only_uniform) {
		if (extra != 0 && extra != nr_dg)
			return false;
		mask_count = 1;
	} else {
		mask_count = 1u << nr_dg;
	}

	for (uint32_t mi = 0; mi < mask_count; mi++) {
		if (!only_uniform) {
			int pc = 0;
			for (int b = 0; b < nr_dg; b++)
				if (mi & (1u << b)) pc++;
			if (pc != extra)
				continue;
		}
		int32_t shift = 0;
		bool valid = true;
		bool used_relaxed = false;
		int32_t cand_sp[128];
		int32_t cand_cur[128];
		bool cand_has[128];

		for (int m = 0; m < nr_dg; m++) {
			bool has = only_uniform ? (extra == nr_dg) : ((mi & (1u << m)) != 0);
			int32_t sp = dg[m].base_dg_sp + shift;
			if (sp < 0 || sp >= stack_size) {
				valid = false;
				break;
			}
			int32_t numof = 0;
			if (has) {
				if (sp + 1 >= stack_size) {
					valid = false;
					break;
				}
				int32_t cur_val = stack_vals[sp + 1];
				if (cur_val < 0) {
					valid = false;
					break;
				}
				int idx = cur_val >= 1
					? match_fn(match_ctx, stack_vals[sp],
						dg[m].callee_obj, dg[m].callee_fno, &numof, cur_val - 1)
					: match_fn(match_ctx, stack_vals[sp],
						dg[m].callee_obj, dg[m].callee_fno, &numof, -1);
				if (idx == -2) {
					valid = false;
					break;
				}
				if (cur_val == 0) {
					/* Valid native 0 cursor when the callback removed itself or cleared the delegate
					 * (or shifted a duplicate entry down to index 0). */
					if (idx > 0) {
						valid = false;
						break;
					}
					used_relaxed = true;
				} else if (idx < 0 || cur_val > numof) {
					/* Also accept a native >=1 cursor when the callback cleared/erased itself from the delegate. */
					int any = match_fn(match_ctx, stack_vals[sp],
						dg[m].callee_obj, dg[m].callee_fno, &numof, -1);
					if (any != -1) {
						valid = false;
						break;
					}
					used_relaxed = true;
				}
				cand_cur[m] = cur_val;
				shift++;
			} else {
				int idx = match_fn(match_ctx, stack_vals[sp],
					dg[m].callee_obj, dg[m].callee_fno, &numof, -1);
				if (idx < 0) {
					valid = false;
					break;
				}
				cand_cur[m] = idx + 1;
			}
			cand_sp[m] = sp;
			cand_has[m] = has;
		}

		if (valid) {
			if (!used_relaxed) {
				exact_matches++;
				if (exact_matches > 1)
					return false; /* Multiple exact layouts: genuinely ambiguous */
				for (int m = 0; m < nr_dg; m++) {
					exact_has[m] = cand_has[m];
					exact_sp[m] = cand_sp[m];
					exact_cur[m] = cand_cur[m];
				}
			} else if (exact_matches == 0) {
				relaxed_matches++;
				if (relaxed_matches == 1) {
					for (int m = 0; m < nr_dg; m++) {
						relaxed_has[m] = cand_has[m];
						relaxed_sp[m] = cand_sp[m];
						relaxed_cur[m] = cand_cur[m];
					}
				}
			}
		}
	}

	const bool *win_has = NULL;
	const int32_t *win_sp = NULL;
	const int32_t *win_cur = NULL;
	if (exact_matches == 1) {
		win_has = exact_has;
		win_sp = exact_sp;
		win_cur = exact_cur;
	} else if (exact_matches == 0 && relaxed_matches == 1) {
		win_has = relaxed_has;
		win_sp = relaxed_sp;
		win_cur = relaxed_cur;
	} else {
		return false;
	}

	for (int m = 0; m < nr_dg; m++) {
		out_dg[m].frame_idx = dg[m].frame_idx;
		out_dg[m].dg_ip = dg[m].dg_ip;
		out_dg[m].dg_sp = win_sp[m];
		out_dg[m].cursor = win_cur[m];
		out_dg[m].has_native_cursor = win_has[m];
	}
	*out_nr_dg = nr_dg;
	return true;
}

#endif /* XSYSTEM4_AIN_STACK_ANALYSIS_INC */
