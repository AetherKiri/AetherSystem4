#!/usr/bin/env python3
"""Host C regression tests for Rance 03 delegate page 0 crash and hardening.

Compiles the real production C implementations extracted from:
- xsystem4/src/vm.c (vm_call_method_1, vm_call, vm_discard_return_value,
  delegate_slot_valid, delegate_call, DG_* opcodes, legacy_array_elem_type,
  lookup_expected_var_type, prepare_dummy_var)
- xsystem4/src/vm_v12.c (delegate_call_hll)
- xsystem4/src/savedata.c (json_to_vm_value)
- xsystem4/src/heap.c (heap_index_valid, page_index_valid, heap_get_page,
  heap_get_delegate_page)

Verifies:
1. Exact Rance 03 crash reproduction: vm_call_method_1() invoking a non-void
   method (Player@setHp returning AIN_INT 0) from inside an active DG_CALL
   loop pops and cleans up its return value (for AIN_VOID, AIN_INT, AIN_STRING,
   AIN_STRUCT, AIN_OPTION<AIN_STRING>), strictly preserves stack_ptr, and
   saves/restores dg_callbegin_pending (for both vm_call_method_1 and vm_call).
2. All DG_* opcodes (DG_SET, DG_ADD, DG_CALL, DG_CALLBEGIN, DG_NUMOF, DG_EXIST,
   DG_ERASE, DG_CLEAR, DG_COPY, DG_ASSIGN, DG_PLUSA, DG_MINUSA, DG_POP) guard
   slot <= 0 (GLOBAL_PAGE / -1) in both v<14 and v>=14 modes without crashing
   or corrupting heap[0] (GLOBAL_PAGE), while preserving exact stack balance
   and still asserting via heap_get_delegate_page() on corrupted positive
   non-delegate slots.
3. vm_v12.c delegate_call_hll() rejects slot <= 0 and other_slot == 0 cleanly.
4. lookup_expected_var_type() / prepare_dummy_var() handles legacy
   AIN_ARRAY_DELEGATE (and sibling AIN_ARRAY_*) returning null handle -1, and
   savedata.c json_to_vm_value(AIN_DELEGATE) returns a valid delegate slot > 0.

Run: python3 xsystem4/test/native/test_rance03_delegate_regressions.py
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def extract_function(rel_path: str, name: str) -> str:
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^(?:static\s+)?(?:inline\s+)?(?:const\s+)?[A-Za-z_][A-Za-z0-9_\s\*]*\b{re.escape(name)}\([^;{{}}]*\)\s*\r?\n?\{{",
        re.MULTILINE,
    )
    match = pattern.search(source)
    if not match:
        raise ValueError(f"Function definition not found: {name} in {rel_path}")
    start = match.start()
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def extract_case_block(rel_path: str, case_label: str) -> str:
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    idx = source.index(f"case {case_label}:")
    brace = source.index("{", idx)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[idx:end]


def compile_and_run(c_source: str, extra_sources: list[Path] | None = None, extra_flags: list[str] | None = None) -> str:
    cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "test.c"
        exe = Path(tmp) / "test_bin"
        src.write_text(c_source, encoding="utf-8")
        cmd = [
            cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-D_DEFAULT_SOURCE",
            *(extra_flags or []),
            str(src),
            *[str(p) for p in (extra_sources or [])],
            "-lm", "-o", str(exe),
        ]
        subprocess.run(cmd, check=True)
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
        return res.stdout


COMMON_VM_PREFIX = r"""
#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define unlikely(x) (x)
#define MAYBE_UNUSED __attribute__((unused))
#define VM_RETURN 0xFFFFFFFFu

enum ain_data_type {
    AIN_VOID = 0,
    AIN_INT = 10,
    AIN_FLOAT = 11,
    AIN_STRING = 12,
    AIN_STRUCT = 13,
    AIN_ARRAY_INT = 14,
    AIN_ARRAY_FLOAT = 15,
    AIN_ARRAY_STRING = 16,
    AIN_ARRAY_STRUCT = 17,
    AIN_REF_INT = 18,
    AIN_REF_FLOAT = 19,
    AIN_REF_STRING = 20,
    AIN_REF_STRUCT = 21,
    AIN_REF_ARRAY_INT = 22,
    AIN_REF_ARRAY_FLOAT = 23,
    AIN_REF_ARRAY_STRING = 24,
    AIN_REF_ARRAY_STRUCT = 25,
    AIN_FUNC_TYPE = 27,
    AIN_ARRAY_FUNC_TYPE = 30,
    AIN_REF_FUNC_TYPE = 31,
    AIN_REF_ARRAY_FUNC_TYPE = 32,
    AIN_BOOL = 47,
    AIN_ARRAY_BOOL = 50,
    AIN_REF_BOOL = 51,
    AIN_REF_ARRAY_BOOL = 52,
    AIN_LONG_INT = 55,
    AIN_ARRAY_LONG_INT = 58,
    AIN_REF_LONG_INT = 59,
    AIN_REF_ARRAY_LONG_INT = 60,
    AIN_DELEGATE = 63,
    AIN_ARRAY_DELEGATE = 66,
    AIN_REF_DELEGATE = 67,
    AIN_REF_ARRAY_DELEGATE = 69,
    AIN_ARRAY = 79,
    AIN_REF_ARRAY = 80,
    AIN_WRAP = 82,
    AIN_OPTION = 86,
    AIN_REF_OPTION = 87,
    AIN_IFACE = 89,
    AIN_ENUM2 = 91,
    AIN_ENUM = 92,
    AIN_REF_ENUM = 93,
    AIN_IFACE_WRAP = 100,
};

#define AIN_ARRAY_TYPE \
    AIN_ARRAY_INT: case AIN_ARRAY_FLOAT: case AIN_ARRAY_STRING: case AIN_ARRAY_STRUCT: \
    case AIN_ARRAY_FUNC_TYPE: case AIN_ARRAY_BOOL: case AIN_ARRAY_LONG_INT: case AIN_ARRAY_DELEGATE

#define AIN_REF_TYPE \
    AIN_REF_INT: case AIN_REF_FLOAT: case AIN_REF_STRING: case AIN_REF_STRUCT: \
    case AIN_REF_ENUM: case AIN_REF_ARRAY_INT: case AIN_REF_ARRAY_FLOAT: \
    case AIN_REF_ARRAY_STRING: case AIN_REF_ARRAY_STRUCT: case AIN_REF_FUNC_TYPE: \
    case AIN_REF_ARRAY_FUNC_TYPE: case AIN_REF_BOOL: case AIN_REF_ARRAY_BOOL: \
    case AIN_REF_LONG_INT: case AIN_REF_ARRAY_LONG_INT: case AIN_REF_DELEGATE: \
    case AIN_REF_ARRAY_DELEGATE: case AIN_REF_ARRAY

struct ain_type {
    enum ain_data_type data;
    int32_t struc;
    int32_t rank;
    struct ain_type *array_type;
};

struct ain_variable {
    const char *name;
    struct ain_type type;
};

struct ain_function {
    uint32_t address;
    const char *name;
    struct ain_type return_type;
    int32_t nr_args;
    int32_t nr_vars;
    struct ain_variable *vars;
    int32_t struct_type;
};

struct ain_struct {
    const char *name;
    int32_t nr_members;
    struct ain_variable *members;
};

struct ain_function_type {
    const char *name;
    struct ain_type return_type;
    int32_t nr_arguments;
    int32_t nr_variables;
    struct ain_variable *variables;
};

struct ain {
    int version;
    int nr_functions;
    struct ain_function *functions;
    int nr_globals;
    struct ain_variable *globals;
    int nr_structures;
    struct ain_struct *structures;
    int nr_delegates;
    struct ain_function_type *delegates;
    uint8_t *code;
    size_t code_size;
};

union vm_value {
    int32_t i;
    float f;
};

static inline union vm_value _vm_id(union vm_value v) { return v; }
static inline union vm_value vm_int(int32_t v) { return (union vm_value){ .i = v }; }
static inline union vm_value vm_bool(bool b) { return (union vm_value){ .i = !!b }; }
static inline union vm_value vm_float(float v) { return (union vm_value){ .f = v }; }
#define vm_value_cast(v) _Generic((v), union vm_value: _vm_id, int32_t: vm_int, bool: vm_bool, float: vm_float)(v)

enum page_type {
    GLOBAL_PAGE,
    LOCAL_PAGE,
    STRUCT_PAGE,
    ARRAY_PAGE,
    DELEGATE_PAGE,
};

struct page {
    enum page_type type;
    union {
        int index;
        enum ain_data_type a_type;
    };
    union {
        struct {
            int struct_ptr;
            int parent_page;
        } local;
        struct {
            int struct_type;
            int rank;
            struct ain_type element_type;
        } array;
        struct {
            int cursor;
            int end;
        } delegate;
    };
    int nr_vars;
    union vm_value values[];
};

struct string {
    int ref;
    int size;
    char text[64];
};

enum vm_pointer_type { VM_PAGE, VM_STRING };
struct vm_pointer {
    int ref;
    uint32_t seq;
    enum vm_pointer_type type;
    union {
        struct page *page;
        struct string *s;
    };
};

struct function_call {
    int32_t fno;
    uint32_t call_address;
    uint32_t return_address;
    int32_t page_slot;
    int32_t struct_page;
    bool has_struct_page;
};

static struct ain *ain;
static struct vm_pointer heap[256];
static size_t heap_size = 256;
static uint32_t next_seq = 1;

static union vm_value stack_buf[512];
static union vm_value *stack = stack_buf;
static int32_t stack_ptr = 0;

static struct function_call call_stack[64] MAYBE_UNUSED;
static int32_t call_stack_ptr MAYBE_UNUSED = 0;
static size_t instr_ptr MAYBE_UNUSED = 0;
static bool dg_callbegin_pending MAYBE_UNUSED = false;

static int warn_count_test MAYBE_UNUSED = 0;
static unsigned int invalid_var_warn_count MAYBE_UNUSED = 0;
#define INVALID_VAR_WARN_LIMIT 64

static jmp_buf vm_err_jmp MAYBE_UNUSED;
static bool vm_err_armed MAYBE_UNUSED = false;
static char last_vm_error[256] MAYBE_UNUSED;

#define WARNING(fmt, ...) do { warn_count_test++; (void)(fmt); } while (0)
#define VM_ERROR(fmt, ...) do { \
    snprintf(last_vm_error, sizeof(last_vm_error), fmt, ##__VA_ARGS__); \
    if (vm_err_armed) longjmp(vm_err_jmp, 1); \
    fprintf(stderr, "Unexpected VM_ERROR: %s\n", last_vm_error); \
    abort(); \
} while (0)

MAYBE_UNUSED static const char *display_sjis0(const char *s) { return s ? s : ""; }

MAYBE_UNUSED static void vm_stack_ensure(size_t needed) { assert(needed < 512); }
static inline void stack_push_value(union vm_value v) { assert(stack_ptr < 512); stack[stack_ptr++] = v; }
#define stack_push(v) stack_push_value(vm_value_cast(v))
MAYBE_UNUSED static union vm_value stack_pop(void) { assert(stack_ptr > 0); return stack[--stack_ptr]; }
MAYBE_UNUSED static union vm_value stack_peek(int n) { assert(stack_ptr - (1 + n) >= 0); return stack[stack_ptr - (1 + n)]; }

static struct string EMPTY_STRING MAYBE_UNUSED = { .ref = 1000, .size = 0, .text = "" };
MAYBE_UNUSED static struct string *string_ref(struct string *s) { s->ref++; return s; }

static int unref_log[64];
static int unref_log_len = 0;
static int dtor_calls = 0;

struct dg_call_frame {
    int dg_slot;
    int cursor;
    int end;
    int32_t call_depth;
    int32_t dg_sp;
};
static struct dg_call_frame *dg_call_stack MAYBE_UNUSED = NULL;
static int dg_call_stack_ptr MAYBE_UNUSED = 0;
static int dg_call_stack_cap MAYBE_UNUSED = 0;

static void reset_heap(void)
{
    for (size_t i = 0; i < heap_size; i++) {
        if (heap[i].ref > 0 && heap[i].type == VM_PAGE && heap[i].page)
            free(heap[i].page);
        if (heap[i].ref > 0 && heap[i].type == VM_STRING && heap[i].s)
            free(heap[i].s);
    }
    memset(heap, 0, sizeof(heap));
    next_seq = 1;
    stack_ptr = 0;
    call_stack_ptr = 0;
    instr_ptr = 0;
    dg_callbegin_pending = false;
    dg_call_stack_ptr = 0;
    unref_log_len = 0;
    dtor_calls = 0;
    warn_count_test = 0;
}

static struct page *alloc_page(enum page_type type, int type_index, int nr_vars)
{
    struct page *p = calloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    assert(p != NULL);
    p->type = type;
    p->index = type_index;
    p->nr_vars = nr_vars;
    return p;
}

static void init_global_page(int nr_vars)
{
    heap[0].ref = 1;
    heap[0].seq = next_seq++;
    heap[0].type = VM_PAGE;
    heap[0].page = alloc_page(GLOBAL_PAGE, 0, nr_vars);
}

static int heap_alloc_slot(enum vm_pointer_type type)
{
    for (size_t i = 1; i < heap_size; i++) {
        if (heap[i].ref == 0) {
            heap[i].ref = 1;
            heap[i].seq = next_seq++;
            heap[i].type = type;
            heap[i].page = NULL;
            return (int)i;
        }
    }
    abort();
}

static int heap_alloc_page(struct page *page)
{
    int slot = heap_alloc_slot(VM_PAGE);
    heap[slot].page = page;
    return slot;
}

MAYBE_UNUSED static int heap_alloc_string(struct string *s)
{
    int slot = heap_alloc_slot(VM_STRING);
    struct string *copy = calloc(1, sizeof(*copy));
    *copy = *s;
    copy->ref = 1;
    heap[slot].s = copy;
    return slot;
}

MAYBE_UNUSED static int heap_alloc_string_cstr(const char *txt)
{
    int slot = heap_alloc_slot(VM_STRING);
    struct string *s = calloc(1, sizeof(*s));
    s->ref = 1;
    s->size = (int)strlen(txt);
    strncpy(s->text, txt, sizeof(s->text) - 1);
    heap[slot].s = s;
    return slot;
}

MAYBE_UNUSED static void heap_set_page(int slot, struct page *page)
{
    assert(slot >= 0 && (size_t)slot < heap_size);
    heap[slot].page = page;
}

MAYBE_UNUSED static int32_t heap_get_seq(int slot)
{
    if (slot < 0 || (size_t)slot >= heap_size || heap[slot].ref <= 0)
        return 0;
    return (int32_t)heap[slot].seq;
}

MAYBE_UNUSED static void heap_ref(int slot)
{
    if (slot >= 0 && (size_t)slot < heap_size && heap[slot].ref > 0)
        heap[slot].ref++;
}

MAYBE_UNUSED static void heap_unref_impl(int slot, bool call_dtor)
{
    if (slot < 0 || (size_t)slot >= heap_size || heap[slot].ref <= 0)
        return;
    if (unref_log_len < 64)
        unref_log[unref_log_len++] = slot;
    heap[slot].ref--;
    if (heap[slot].ref == 0) {
        if (heap[slot].type == VM_PAGE && heap[slot].page) {
            if (call_dtor && heap[slot].page->type == STRUCT_PAGE)
                dtor_calls++;
            free(heap[slot].page);
            heap[slot].page = NULL;
        } else if (heap[slot].type == VM_STRING && heap[slot].s) {
            free(heap[slot].s);
            heap[slot].s = NULL;
        }
    }
}

MAYBE_UNUSED static void heap_unref(int slot) { heap_unref_impl(slot, true); }
MAYBE_UNUSED static void exit_unref(int slot) { heap_unref_impl(slot, false); }

MAYBE_UNUSED static void vm_delegate_on_remove(struct page *page, int index)
{
    if (!page || dg_call_stack_ptr <= 0)
        return;
    for (int i = 0; i < dg_call_stack_ptr; i++) {
        struct dg_call_frame *f = &dg_call_stack[i];
        if (f->dg_slot < 0 || (size_t)f->dg_slot >= heap_size || heap[f->dg_slot].ref <= 0 || heap[f->dg_slot].page != page)
            continue;
        if (index < f->cursor)
            f->cursor--;
        if (index < f->end)
            f->end--;
    }
}

MAYBE_UNUSED static void dg_call_stack_push(int dg_slot, int cursor, int end, int32_t call_depth, int32_t dg_sp)
{
    if (dg_call_stack_ptr >= dg_call_stack_cap) {
        int new_cap = dg_call_stack_cap ? dg_call_stack_cap * 2 : 32;
        dg_call_stack = realloc(dg_call_stack, (size_t)new_cap * sizeof(*dg_call_stack));
        assert(dg_call_stack != NULL);
        dg_call_stack_cap = new_cap;
    }
    dg_call_stack[dg_call_stack_ptr++] = (struct dg_call_frame){
        .dg_slot = dg_slot,
        .cursor = cursor,
        .end = end,
        .call_depth = call_depth,
        .dg_sp = dg_sp,
    };
}

MAYBE_UNUSED static void dg_call_sync_page(int dg_slot, struct page *page)
{
    if (!page)
        return;
    for (int i = dg_call_stack_ptr - 1; i >= 0; i--) {
        if (dg_call_stack[i].dg_slot == dg_slot) {
            page->delegate.cursor = dg_call_stack[i].cursor;
            page->delegate.end = dg_call_stack[i].end;
            return;
        }
    }
    page->delegate.cursor = 0;
    page->delegate.end = 0;
}
"""


class Rance03DelegateRegressionsTest(unittest.TestCase):
    def test_vm_call_method_1_reentrant_inside_dg_call_and_return_types(self) -> None:
        """Reproduce Rance 03's exact Player@setHp leak inside DG_CALL and verify all return types."""
        heap_idx_fn = extract_function("src/heap.c", "heap_index_valid")
        page_idx_fn = extract_function("src/heap.c", "page_index_valid")
        get_page_fn = extract_function("src/heap.c", "heap_get_page")
        get_dg_page_fn = extract_function("src/heap.c", "heap_get_delegate_page")

        slot_width_fn = extract_function("src/page.c", "ain_type_slot_width")
        ret_width_fn = extract_function("src/page.c", "ain_return_type_width")
        opt_ref_fn = extract_function("src/page.c", "ain_option_inner_is_ref_heap")
        var_fini_fn = extract_function("src/page.c", "variable_fini")
        elem_fini_fn = extract_function("src/page.c", "elem_value_fini")
        dg_stride_fn = extract_function("src/page.c", "delegate_stride")
        dg_remove_fn = extract_function("src/page.c", "delegate_remove_at")
        dg_numof_fn = extract_function("src/page.c", "delegate_numof")
        dg_get_fn = extract_function("src/page.c", "delegate_get")

        null_handle_fn = extract_function("src/vm.c", "ain_type_is_null_handle")
        dg_ret_width_fn = extract_function("src/vm.c", "delegate_return_width")
        dg_slot_valid_fn = extract_function("src/vm.c", "delegate_slot_valid")
        delegate_call_fn = extract_function("src/vm.c", "delegate_call")
        discard_ret_fn = extract_function("src/vm.c", "vm_discard_return_value")
        vm_call_fn = extract_function("src/vm.c", "vm_call")
        vm_call_m1_fn = extract_function("src/vm.c", "vm_call_method_1")
        dg_callbegin_case = extract_case_block("src/vm.c", "DG_CALLBEGIN")

        c_src = f"""
{COMMON_VM_PREFIX}

enum {{ DG_CALL = 1, DG_CALLBEGIN = 2 }};
static int instruction_width(int op) {{ (void)op; return 10; }}

static int current_arg0 = 0;
static int32_t get_argument(int n) {{ assert(n == 0); return current_arg0; }}

{heap_idx_fn}
{page_idx_fn}
{get_page_fn}
{get_dg_page_fn}

{slot_width_fn}
{ret_width_fn}
{opt_ref_fn}
{var_fini_fn}
{elem_fini_fn}
{dg_stride_fn}
{dg_remove_fn}
{dg_numof_fn}
{dg_get_fn}

{null_handle_fn}

static int elem_value_copy(union vm_value *dst, const union vm_value *src, const struct ain_type *type)
{{
    int w = ain_type_slot_width(type);
    for (int i = 0; i < w; i++) dst[i] = src[i];
    return w;
}}

static struct page *local_page(void)
{{
    return heap[call_stack[call_stack_ptr - 1].page_slot].page;
}}

static void set_struct_page(int slot)
{{
    call_stack[call_stack_ptr - 1].struct_page = slot;
    call_stack[call_stack_ptr - 1].has_struct_page = true;
}}

static int _function_call(int fno, int return_address, int environment)
{{
    (void)environment;
    struct ain_function *f = &ain->functions[fno];
    int slot = heap_alloc_page(alloc_page(LOCAL_PAGE, fno, f->nr_vars));
    call_stack[call_stack_ptr++] = (struct function_call){{
        .fno = fno,
        .call_address = (uint32_t)instr_ptr,
        .return_address = (uint32_t)return_address,
        .page_slot = slot,
        .struct_page = -1,
        .has_struct_page = false,
    }};
    instr_ptr = f->address;
    return slot;
}}

static void function_call(int fno, int return_address)
{{
    int slot = _function_call(fno, return_address, -1);
    struct ain_function *f = &ain->functions[fno];
    for (int i = f->nr_args - 1; i >= 0; i--)
        heap[slot].page->values[i] = stack_pop();
}}

static void method_call(int fno, int return_address)
{{
    function_call(fno, return_address);
    int sp = stack_pop().i;
    set_struct_page(sp);
    heap[call_stack[call_stack_ptr - 1].page_slot].page->local.struct_ptr = sp;
}}

static void sim_return(void)
{{
    struct function_call *f = &call_stack[--call_stack_ptr];
    heap_unref(f->page_slot);
    instr_ptr = f->return_address;
}}

/* Scripted function IDs */
enum {{
    FN_SCENE_UPDATE_1 = 1,
    FN_SCENE_UPDATE_2 = 2,
    FN_PLAYER_SET_HP = 3,       /* AIN_INT return (Rance 03 exact bug!) */
    FN_PLAYER_SET_VOID = 4,     /* AIN_VOID return */
    FN_PLAYER_SET_STR = 5,      /* AIN_STRING return */
    FN_PLAYER_SET_STRUCT = 6,   /* AIN_STRUCT return */
    FN_PLAYER_SET_OPT_SOME = 7, /* AIN_OPTION<AIN_STRING> Some */
    FN_PLAYER_SET_OPT_NONE = 8, /* AIN_OPTION<AIN_STRING> None */
    FN_CHECK_DG_PENDING = 9,    /* AIN_INT returning 42, checks !dg_callbegin_pending */
}};

static int scene1_runs = 0;
static int scene2_runs = 0;
static int set_hp_runs = 0;
static int set_hp_last_arg = -1;
static int set_hp_last_this = -1;
static int last_alloc_str_slot = -1;
static int last_alloc_struct_slot = -1;
static int player_slot_global = -1;

static void vm_execute(void);

{dg_ret_width_fn}
{dg_slot_valid_fn}
{delegate_call_fn}
{discard_ret_fn}
{vm_call_fn}
{vm_call_m1_fn}

static void vm_execute(void)
{{
    while (instr_ptr != VM_RETURN) {{
        int fno = call_stack[call_stack_ptr - 1].fno;
        int32_t this_slot = call_stack[call_stack_ptr - 1].struct_page;
        struct page *lp = local_page();
        switch (fno) {{
        case FN_PLAYER_SET_HP:
            assert(!dg_callbegin_pending);
            set_hp_runs++;
            set_hp_last_this = this_slot;
            set_hp_last_arg = lp->values[0].i;
            /* Rance 03 Player@setHp returns lost == 0 (AIN_INT) */
            stack_push((int32_t)0);
            sim_return();
            break;
        case FN_PLAYER_SET_VOID:
            assert(!dg_callbegin_pending);
            sim_return();
            break;
        case FN_PLAYER_SET_STR:
            assert(!dg_callbegin_pending);
            last_alloc_str_slot = heap_alloc_string_cstr("hp_updated");
            stack_push((int32_t)last_alloc_str_slot);
            sim_return();
            break;
        case FN_PLAYER_SET_STRUCT:
            assert(!dg_callbegin_pending);
            last_alloc_struct_slot = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 1));
            stack_push((int32_t)last_alloc_struct_slot);
            sim_return();
            break;
        case FN_PLAYER_SET_OPT_SOME:
            assert(!dg_callbegin_pending);
            last_alloc_str_slot = heap_alloc_string_cstr("opt_some");
            stack_push((int32_t)last_alloc_str_slot);
            stack_push((int32_t)0); /* tag 0 = Some */
            sim_return();
            break;
        case FN_PLAYER_SET_OPT_NONE:
            assert(!dg_callbegin_pending);
            stack_push((int32_t)-1);
            stack_push((int32_t)1); /* tag 1 = None */
            sim_return();
            break;
        case FN_CHECK_DG_PENDING:
            assert(!dg_callbegin_pending);
            stack_push((int32_t)42);
            sim_return();
            break;
        default:
            abort();
        }}
    }}
}}

static void run_dg_callbegin(int dg_no)
{{
    current_arg0 = dg_no;
    switch (DG_CALLBEGIN) {{
    {dg_callbegin_case}
    }}
}}

int main(void)
{{
    static struct ain_type t_str = {{ .data = AIN_STRING, .struc = -1 }};
    static struct ain_variable arg_int[1] = {{ {{ .name = "v", .type = {{ .data = AIN_INT, .struc = -1 }} }} }};
    static struct ain_function funcs[10] = {{
        [0] = {{ .name = "main", .address = 0, .return_type = {{ .data = AIN_VOID, .struc = -1 }} }},
        [FN_SCENE_UPDATE_1] = {{ .name = "Scene@update1", .address = 100, .return_type = {{ .data = AIN_VOID, .struc = -1 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_SCENE_UPDATE_2] = {{ .name = "Scene@update2", .address = 200, .return_type = {{ .data = AIN_VOID, .struc = -1 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_HP] = {{ .name = "Player@setHp", .address = 300, .return_type = {{ .data = AIN_INT, .struc = -1 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_VOID] = {{ .name = "Player@setVoid", .address = 400, .return_type = {{ .data = AIN_VOID, .struc = -1 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_STR] = {{ .name = "Player@setStr", .address = 500, .return_type = {{ .data = AIN_STRING, .struc = -1 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_STRUCT] = {{ .name = "Player@setStruct", .address = 600, .return_type = {{ .data = AIN_STRUCT, .struc = 0 }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_OPT_SOME] = {{ .name = "Player@setOptSome", .address = 700, .return_type = {{ .data = AIN_OPTION, .struc = -1, .array_type = &t_str }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_PLAYER_SET_OPT_NONE] = {{ .name = "Player@setOptNone", .address = 800, .return_type = {{ .data = AIN_OPTION, .struc = -1, .array_type = &t_str }}, .nr_args = 1, .nr_vars = 1, .vars = arg_int }},
        [FN_CHECK_DG_PENDING] = {{ .name = "CheckDg", .address = 900, .return_type = {{ .data = AIN_INT, .struc = -1 }}, .nr_args = 0, .nr_vars = 0 }},
    }};
    static struct ain_function_type delegates[1] = {{
        [0] = {{
            .name = "DG_SceneUpdateMethod",
            .return_type = {{ .data = AIN_VOID, .struc = -1 }},
            .nr_arguments = 1,
            .nr_variables = 1,
            .variables = arg_int,
        }},
    }};
    static struct ain test_ain = {{
        .version = 6,
        .nr_functions = 10,
        .functions = funcs,
        .nr_delegates = 1,
        .delegates = delegates,
    }};
    ain = &test_ain;

    /* === Subtest 1A: Exact Rance 03 crash reproduction === */
    reset_heap();
    init_global_page(4);
    heap[0].page->values[0].i = 0x5A5A5A5A;

    int scene_slot = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 1));
    player_slot_global = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 1));

    /* Build delegate with 2 entries: (scene_slot, FN_SCENE_UPDATE_1) and (scene_slot, FN_SCENE_UPDATE_2) */
    struct page *dg = alloc_page(DELEGATE_PAGE, 0, 6);
    dg->values[0].i = scene_slot;
    dg->values[1].i = FN_SCENE_UPDATE_1;
    dg->values[2].i = (int32_t)heap_get_seq(scene_slot);
    dg->values[3].i = scene_slot;
    dg->values[4].i = FN_SCENE_UPDATE_2;
    dg->values[5].i = (int32_t)heap_get_seq(scene_slot);
    int dg_slot = heap_alloc_page(dg);

    /* Stack before DG_CALLBEGIN: [sentinel, dg_slot, arg0=77] */
    stack_push((int32_t)0xCAFE);
    int32_t sp_before_call = stack_ptr;
    stack_push((int32_t)dg_slot);
    stack_push((int32_t)77);
    run_dg_callbegin(0);
    assert(dg_callbegin_pending == true);
    assert(stack_peek(0).i == dg_slot);
    assert(stack_peek(1).i == 77);

    /* First DG_CALL: dispatches FN_SCENE_UPDATE_1 */
    instr_ptr = 1000;
    delegate_call(0, 2000);
    assert(dg_callbegin_pending == false);
    assert(call_stack_ptr == 1 && call_stack[0].fno == FN_SCENE_UPDATE_1);
    assert(instr_ptr == 100);

    /* Inside FN_SCENE_UPDATE_1, modifier runs r03HealAllParty -> vm_call_method_1(Player@setHp, player, 999) */
    int32_t sp_inside_scene = stack_ptr;
    size_t ip_inside_scene = instr_ptr;
    vm_call_method_1(FN_PLAYER_SET_HP, player_slot_global, 999);
    assert(set_hp_runs == 1);
    assert(set_hp_last_this == player_slot_global);
    assert(set_hp_last_arg == 999);
    assert(stack_ptr == sp_inside_scene);
    assert(instr_ptr == ip_inside_scene);
    assert(stack_peek(0).i == dg_slot); /* NOT 0 (GLOBAL_PAGE)! */
    scene1_runs++;

    /* FN_SCENE_UPDATE_1 returns to DG_CALL */
    sim_return();
    assert(instr_ptr == 1010);

    /* Second DG_CALL: peeks dg_page (would crash with "Not a delegate page: 0" before fix!) */
    delegate_call(0, 2000);
    assert(call_stack_ptr == 1 && call_stack[0].fno == FN_SCENE_UPDATE_2);
    assert(instr_ptr == 200);
    scene2_runs++;

    /* FN_SCENE_UPDATE_2 returns to DG_CALL */
    sim_return();
    delegate_call(0, 2000);
    assert(call_stack_ptr == 0);
    assert(instr_ptr == 2000);
    assert(stack_ptr == sp_before_call);
    assert(stack_peek(0).i == 0xCAFE);
    assert(scene1_runs == 1 && scene2_runs == 1);
    assert(heap[0].ref == 1 && heap[0].page->type == GLOBAL_PAGE && heap[0].page->values[0].i == 0x5A5A5A5A);

    /* === Subtest 1B: All return types cleaned up cleanly === */
    int32_t sp0 = stack_ptr;
    vm_call_method_1(FN_PLAYER_SET_VOID, player_slot_global, 1);
    assert(stack_ptr == sp0);

    vm_call_method_1(FN_PLAYER_SET_STR, player_slot_global, 2);
    assert(stack_ptr == sp0);
    assert(last_alloc_str_slot > 0 && heap[last_alloc_str_slot].ref == 0);

    dtor_calls = 0;
    vm_call_method_1(FN_PLAYER_SET_STRUCT, player_slot_global, 3);
    assert(stack_ptr == sp0);
    assert(last_alloc_struct_slot > 0 && heap[last_alloc_struct_slot].ref == 0);
    assert(dtor_calls == 1);

    vm_call_method_1(FN_PLAYER_SET_OPT_SOME, player_slot_global, 4);
    assert(stack_ptr == sp0);
    assert(last_alloc_str_slot > 0 && heap[last_alloc_str_slot].ref == 0);

    int unrefs_before = unref_log_len;
    vm_call_method_1(FN_PLAYER_SET_OPT_NONE, player_slot_global, 5);
    assert(stack_ptr == sp0);
    /* Only the local page frame itself should be unref'd, not any option payload */
    assert(unref_log_len == unrefs_before + 1);

    /* === Subtest 1C: dg_callbegin_pending saved/restored across vm_call_method_1 AND vm_call === */
    dg_callbegin_pending = true;
    vm_call_method_1(FN_PLAYER_SET_HP, player_slot_global, 500);
    assert(dg_callbegin_pending == true);
    assert(stack_ptr == sp0);

    dg_callbegin_pending = true;
    vm_call(FN_CHECK_DG_PENDING, -1);
    assert(dg_callbegin_pending == true);
    /* vm_call intentionally leaves return value on stack for callers that pop it! */
    assert(stack_ptr == sp0 + 1);
    assert(stack_pop().i == 42);
    assert(stack_ptr == sp0);

    printf("OK: test_vm_call_method_1_reentrant_inside_dg_call_and_return_types\\n");
    return 0;
}}
"""
        out = compile_and_run(c_src)
        self.assertIn("OK:", out)

    def test_delegate_opcodes_guard_global_page_zero_and_null_slot(self) -> None:
        """All DG_* opcodes reject slot 0 (GLOBAL_PAGE) and -1 without crash or corruption."""
        heap_idx_fn = extract_function("src/heap.c", "heap_index_valid")
        page_idx_fn = extract_function("src/heap.c", "page_index_valid")
        get_page_fn = extract_function("src/heap.c", "heap_get_page")
        get_dg_page_fn = extract_function("src/heap.c", "heap_get_delegate_page")

        slot_width_fn = extract_function("src/page.c", "ain_type_slot_width")
        ret_width_fn = extract_function("src/page.c", "ain_return_type_width")
        opt_ref_fn = extract_function("src/page.c", "ain_option_inner_is_ref_heap")
        var_fini_fn = extract_function("src/page.c", "variable_fini")
        elem_fini_fn = extract_function("src/page.c", "elem_value_fini")
        dg_stride_fn = extract_function("src/page.c", "delegate_stride")
        dg_new_fn = extract_function("src/page.c", "delegate_new_from_method")
        dg_contains_fn = extract_function("src/page.c", "delegate_contains")
        dg_append_fn = extract_function("src/page.c", "delegate_append")
        dg_append_cap_fn = extract_function("src/page.c", "delegate_append_captured")
        dg_remove_fn = extract_function("src/page.c", "delegate_remove_at")
        dg_numof_fn = extract_function("src/page.c", "delegate_numof")
        dg_erase_fn = extract_function("src/page.c", "delegate_erase")
        dg_plusa_fn = extract_function("src/page.c", "delegate_plusa")
        dg_minusa_fn = extract_function("src/page.c", "delegate_minusa")
        dg_clear_fn = extract_function("src/page.c", "delegate_clear")
        dg_get_fn = extract_function("src/page.c", "delegate_get")

        null_handle_fn = extract_function("src/vm.c", "ain_type_is_null_handle")
        dg_ret_width_fn = extract_function("src/vm.c", "delegate_return_width")
        dg_slot_valid_fn = extract_function("src/vm.c", "delegate_slot_valid")
        delegate_call_fn = extract_function("src/vm.c", "delegate_call")

        dg_cases = "\n".join(
            extract_case_block("src/vm.c", op)
            for op in (
                "DG_SET", "DG_ADD", "DG_CALL", "DG_NUMOF", "DG_EXIST", "DG_ERASE",
                "DG_CLEAR", "DG_COPY", "DG_ASSIGN", "DG_PLUSA", "DG_MINUSA",
                "DG_POP", "DG_NEW_FROM_METHOD", "DG_CALLBEGIN", "DG_NEW",
            )
        )

        c_src = f"""
{COMMON_VM_PREFIX}

enum {{
    DG_SET = 1, DG_ADD, DG_CALL, DG_NUMOF, DG_EXIST, DG_ERASE,
    DG_CLEAR, DG_COPY, DG_ASSIGN, DG_PLUSA, DG_MINUSA,
    DG_POP, DG_NEW_FROM_METHOD, DG_CALLBEGIN, DG_NEW,
}};

static void *xrealloc(void *ptr, size_t size) {{ void *p = realloc(ptr, size); assert(p); return p; }}
static int instruction_width(int op) {{ (void)op; return 10; }}
static void vm_delegate_prepare_native_resumed_call(int dg_no) {{ (void)dg_no; }}
static int vm_capture_environment(int fun) {{ (void)fun; return -1; }}
static void heap_mark_delegate_target(int slot) {{ (void)slot; }}
static int elem_value_copy(union vm_value *dst, const union vm_value *src, const struct ain_type *type)
{{
    (void)type; dst[0] = src[0]; return 1;
}}
static int _function_call(int fno, int ret_addr, int env) {{ (void)fno; (void)ret_addr; (void)env; abort(); }}
static void set_struct_page(int slot) {{ (void)slot; }}

static int32_t cur_args[2];
static int32_t get_argument(int n) {{ return cur_args[n]; }}

{heap_idx_fn}
{page_idx_fn}
{get_page_fn}
{get_dg_page_fn}

static struct page *copy_page(struct page *src)
{{
    if (!src) return NULL;
    assert(src->type != GLOBAL_PAGE); /* Must NEVER deep-copy GLOBAL_PAGE! */
    struct page *dst = alloc_page(src->type, src->index, src->nr_vars);
    memcpy(dst->values, src->values, sizeof(union vm_value) * (size_t)src->nr_vars);
    return dst;
}}

static int vm_copy_page(int source)
{{
    if (!page_index_valid(source)) return -1;
    struct page *page = heap_get_page(source);
    return heap_alloc_page(copy_page(page));
}}

static void delete_page(int slot)
{{
    assert(slot != 0); /* Must NEVER delete GLOBAL_PAGE! */
    struct page *page = heap_get_page(slot);
    if (!page) return;
    heap_set_page(slot, NULL);
    free(page);
}}

{slot_width_fn}
{ret_width_fn}
{opt_ref_fn}
{var_fini_fn}
{elem_fini_fn}
{dg_stride_fn}
{dg_new_fn}
{dg_contains_fn}
{dg_append_cap_fn}
{dg_append_fn}
{dg_remove_fn}
{dg_numof_fn}
{dg_erase_fn}
{dg_plusa_fn}
{dg_minusa_fn}
{dg_clear_fn}
{dg_get_fn}
{null_handle_fn}
{dg_ret_width_fn}
{dg_slot_valid_fn}
{delegate_call_fn}

static void exec_op(int op, int32_t a0, int32_t a1)
{{
    cur_args[0] = a0;
    cur_args[1] = a1;
    switch (op) {{
    {dg_cases}
    default: abort();
    }}
}}

static void assert_global_intact(void)
{{
    assert(heap[0].ref == 1);
    assert(heap[0].type == VM_PAGE);
    assert(heap[0].page != NULL);
    assert(heap[0].page->type == GLOBAL_PAGE);
    assert(heap[0].page->values[0].i == 0x12345678);
}}

int main(void)
{{
    static struct ain_variable arg_int[1] = {{ {{ .name = "x", .type = {{ .data = AIN_INT, .struc = -1 }} }} }};
    static struct ain_function_type delegates[2] = {{
        [0] = {{ .name = "DG_Void", .return_type = {{ .data = AIN_VOID, .struc = -1 }}, .nr_arguments = 1, .nr_variables = 1, .variables = arg_int }},
        [1] = {{ .name = "DG_Int",  .return_type = {{ .data = AIN_INT,  .struc = -1 }}, .nr_arguments = 1, .nr_variables = 1, .variables = arg_int }},
    }};
    static struct ain test_ain = {{
        .version = 6,
        .nr_delegates = 2,
        .delegates = delegates,
    }};
    ain = &test_ain;

    reset_heap();
    init_global_page(4);
    heap[0].page->values[0].i = 0x12345678;
    heap[0].page->values[1].i = 0;  /* uninitialized global delegate slot == 0 */
    heap[0].page->values[2].i = -1; /* null global delegate slot == -1 */

    int obj = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 2));
    int dg_valid = heap_alloc_page(delegate_new_from_method(obj, 7));

    int bad_slots[2] = {{ 0, -1 }};
    for (int bi = 0; bi < 2; bi++) {{
        int bad = bad_slots[bi];
        int32_t sp = stack_ptr;

        /* DG_SET */
        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)7);
        exec_op(DG_SET, 0, 0);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_ADD */
        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)7);
        exec_op(DG_ADD, 0, 0);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_NUMOF */
        stack_push((int32_t)bad);
        exec_op(DG_NUMOF, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == 0);
        assert_global_intact();

        /* DG_EXIST */
        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)7);
        exec_op(DG_EXIST, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == 0);
        assert_global_intact();

        /* DG_ERASE */
        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)7);
        exec_op(DG_ERASE, 0, 0);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_CLEAR */
        stack_push((int32_t)bad);
        exec_op(DG_CLEAR, 0, 0);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_COPY */
        stack_push((int32_t)bad);
        exec_op(DG_COPY, 0, 0);
        assert(stack_ptr == sp + 1);
        int copied = stack_pop().i;
        assert(copied > 0 && page_index_valid(copied) && heap[copied].page->type == DELEGATE_PAGE);
        assert(delegate_numof(heap[copied].page) == 0);
        heap_unref(copied);
        assert_global_intact();

        /* DG_POP */
        stack_push((int32_t)bad);
        exec_op(DG_POP, 0, 0);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_CALLBEGIN + DG_CALL (void return) */
        stack_push((int32_t)bad); stack_push((int32_t)123);
        exec_op(DG_CALLBEGIN, 0, 0);
        exec_op(DG_CALL, 0, 9001);
        assert(instr_ptr == 9001);
        assert(stack_ptr == sp);
        assert_global_intact();

        /* DG_CALLBEGIN + DG_CALL (int return -> default 0) */
        stack_push((int32_t)bad); stack_push((int32_t)456);
        exec_op(DG_CALLBEGIN, 1, 0);
        exec_op(DG_CALL, 1, 9002);
        assert(instr_ptr == 9002);
        assert(stack_ptr == sp + 1 && stack_pop().i == 0);
        assert_global_intact();

        /* v<14 DG_ASSIGN, DG_PLUSA, DG_MINUSA */
        ain->version = 6;
        /* dst = bad, src = dg_valid */
        stack_push((int32_t)bad); stack_push((int32_t)dg_valid);
        exec_op(DG_ASSIGN, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == dg_valid);
        assert_global_intact();

        stack_push((int32_t)bad); stack_push((int32_t)dg_valid);
        exec_op(DG_PLUSA, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == dg_valid);
        assert_global_intact();

        stack_push((int32_t)bad); stack_push((int32_t)dg_valid);
        exec_op(DG_MINUSA, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == dg_valid);
        assert_global_intact();

        /* dst = dg_tmp (valid), src = bad */
        int dg_tmp = heap_alloc_page(delegate_new_from_method(obj, 7));
        stack_push((int32_t)dg_tmp); stack_push((int32_t)bad);
        exec_op(DG_PLUSA, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == bad);
        assert(delegate_numof(heap_get_delegate_page(dg_tmp)) == 1);

        stack_push((int32_t)dg_tmp); stack_push((int32_t)bad);
        exec_op(DG_MINUSA, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == bad);
        assert(delegate_numof(heap_get_delegate_page(dg_tmp)) == 1);

        stack_push((int32_t)dg_tmp); stack_push((int32_t)bad);
        exec_op(DG_ASSIGN, 0, 0);
        assert(stack_ptr == sp + 1 && stack_pop().i == bad);
        assert(delegate_numof(heap_get_delegate_page(dg_tmp)) == 0);
        heap_unref(dg_tmp);
        assert_global_intact();
    }}

    /* v14+ DG_ASSIGN, DG_PLUSA, DG_MINUSA with container pageno == 0 (GLOBAL_PAGE!)
     * and global delegate var initially holding 0 or -1 */
    ain->version = 14;
    int dg_v14 = heap_alloc_page(delegate_new_from_method(obj, 9));
    int32_t sp = stack_ptr;

    /* DG_ASSIGN into global[1] (which holds 0 -> must allocate new slot > 0, NOT delete_page(0)!) */
    heap[0].page->values[1].i = 0;
    stack_push((int32_t)0); stack_push((int32_t)1); stack_push((int32_t)dg_v14);
    exec_op(DG_ASSIGN, 0, 0);
    assert(stack_ptr == sp + 1 && stack_pop().i == dg_v14);
    assert(heap[0].page->values[1].i > 0);
    assert(delegate_numof(heap_get_delegate_page(heap[0].page->values[1].i)) == 1);
    assert_global_intact();

    /* DG_ASSIGN from src == 0 into global[1] */
    stack_push((int32_t)0); stack_push((int32_t)1); stack_push((int32_t)0);
    exec_op(DG_ASSIGN, 0, 0);
    assert(stack_ptr == sp + 1 && stack_pop().i == 0);
    assert(delegate_numof(heap_get_delegate_page(heap[0].page->values[1].i)) == 0);
    assert_global_intact();

    /* DG_PLUSA into global[2] (which holds 0 -> must allocate new slot > 0) */
    heap[0].page->values[2].i = 0;
    stack_push((int32_t)0); stack_push((int32_t)2); stack_push((int32_t)dg_v14);
    exec_op(DG_PLUSA, 0, 0);
    assert(stack_ptr == sp + 1 && stack_pop().i == dg_v14);
    assert(heap[0].page->values[2].i > 0);
    assert(delegate_numof(heap_get_delegate_page(heap[0].page->values[2].i)) == 1);
    assert_global_intact();

    /* DG_MINUSA with minus_i == 0 and with dst_i == 0 */
    stack_push((int32_t)0); stack_push((int32_t)2); stack_push((int32_t)0);
    exec_op(DG_MINUSA, 0, 0);
    assert(stack_ptr == sp + 1 && stack_pop().i == 0);
    assert(delegate_numof(heap_get_delegate_page(heap[0].page->values[2].i)) == 1);

    heap[0].page->values[3].i = 0;
    stack_push((int32_t)0); stack_push((int32_t)3); stack_push((int32_t)dg_v14);
    exec_op(DG_MINUSA, 0, 0);
    assert(stack_ptr == sp + 1 && stack_pop().i == dg_v14);
    assert_global_intact();

    /* Positive corrupted non-delegate slot (> 0, STRUCT_PAGE) MUST still trigger VM_ERROR */
    vm_err_armed = true;
    int caught = 0;
    if (setjmp(vm_err_jmp) == 0) {{
        stack_push((int32_t)obj);
        exec_op(DG_NUMOF, 0, 0);
    }} else {{
        caught = 1;
    }}
    vm_err_armed = false;
    assert(caught == 1);
    assert(strstr(last_vm_error, "Not a delegate page:") != NULL);

    printf("OK: test_delegate_opcodes_guard_global_page_zero_and_null_slot\\n");
    return 0;
}}
"""
        out = compile_and_run(c_src)
        self.assertIn("OK:", out)

    def test_vm_v12_delegate_call_hll_guards_slot_zero(self) -> None:
        """vm_v12.c delegate_call_hll() rejects slot <= 0 and other_slot <= 0 cleanly."""
        heap_idx_fn = extract_function("src/heap.c", "heap_index_valid")
        page_idx_fn = extract_function("src/heap.c", "page_index_valid")
        get_page_fn = extract_function("src/heap.c", "heap_get_page")
        get_dg_page_fn = extract_function("src/heap.c", "heap_get_delegate_page")
        dg_stride_fn = extract_function("src/page.c", "delegate_stride")
        dg_new_fn = extract_function("src/page.c", "delegate_new_from_method")
        dg_contains_fn = extract_function("src/page.c", "delegate_contains")
        dg_append_cap_fn = extract_function("src/page.c", "delegate_append_captured")
        dg_append_fn = extract_function("src/page.c", "delegate_append")
        dg_remove_fn = extract_function("src/page.c", "delegate_remove_at")
        dg_numof_fn = extract_function("src/page.c", "delegate_numof")
        dg_erase_fn = extract_function("src/page.c", "delegate_erase")
        dg_clear_fn = extract_function("src/page.c", "delegate_clear")
        dg_hll_fn = extract_function("src/vm_v12.c", "delegate_call_hll")

        c_src = f"""
{COMMON_VM_PREFIX}

struct ain_hll_argument {{ const char *name; struct ain_type type; }};
struct ain_hll_function {{
    const char *name;
    struct ain_type return_type;
    int nr_arguments;
    struct ain_hll_argument *arguments;
}};

static void string_append_cstr(struct string **s, const char *txt, size_t len) {{ (void)s; (void)txt; (void)len; }}
static bool is_hll_func_type(enum ain_data_type t) {{ return t == AIN_FUNC_TYPE; }}
static void *xrealloc(void *ptr, size_t size) {{ void *p = realloc(ptr, size); assert(p); return p; }}
static int vm_capture_environment(int fun) {{ (void)fun; return -1; }}
static void heap_mark_delegate_target(int slot) {{ (void)slot; }}

{heap_idx_fn}
{page_idx_fn}
{get_page_fn}
{get_dg_page_fn}
{dg_stride_fn}
{dg_new_fn}
{dg_contains_fn}
{dg_append_cap_fn}
{dg_append_fn}
{dg_remove_fn}
{dg_numof_fn}
{dg_erase_fn}
{dg_clear_fn}
{dg_hll_fn}

int main(void)
{{
    static struct ain test_ain = {{ .version = 14 }};
    ain = &test_ain;

    reset_heap();
    init_global_page(2);
    heap[0].page->values[0].i = 0x77777777;

    int obj = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 1));
    int dg_valid = heap_alloc_page(delegate_new_from_method(obj, 5));

    struct ain_hll_argument args1[1] = {{ {{ "this", {{ .data = AIN_DELEGATE }} }} }};
    struct ain_hll_argument args2_fn[2] = {{ {{ "this", {{ .data = AIN_DELEGATE }} }}, {{ "fn", {{ .data = AIN_FUNC_TYPE }} }} }};
    struct ain_hll_argument args2_dg[2] = {{ {{ "this", {{ .data = AIN_DELEGATE }} }}, {{ "other", {{ .data = AIN_DELEGATE }} }} }};

    struct ain_hll_function f_set     = {{ "Set",      {{ .data = AIN_VOID }},   2, args2_fn }};
    struct ain_hll_function f_add     = {{ "Add",      {{ .data = AIN_VOID }},   2, args2_fn }};
    struct ain_hll_function f_numof   = {{ "Numof",    {{ .data = AIN_INT }},    1, args1 }};
    struct ain_hll_function f_empty   = {{ "Empty",    {{ .data = AIN_BOOL }},   1, args1 }};
    struct ain_hll_function f_exist   = {{ "Exist",    {{ .data = AIN_BOOL }},   2, args2_fn }};
    struct ain_hll_function f_erase   = {{ "Erase",    {{ .data = AIN_VOID }},   2, args2_fn }};
    struct ain_hll_function f_clear   = {{ "Clear",    {{ .data = AIN_VOID }},   1, args1 }};
    struct ain_hll_function f_equals  = {{ "Equals",   {{ .data = AIN_BOOL }},   2, args2_dg }};
    struct ain_hll_function f_tostr   = {{ "ToString", {{ .data = AIN_STRING }}, 1, args1 }};

    int bad_slots[2] = {{ 0, -1 }};
    for (int i = 0; i < 2; i++) {{
        int bad = bad_slots[i];
        int32_t sp = stack_ptr;

        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)5);
        assert(delegate_call_hll(&f_set) && stack_ptr == sp);

        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)5);
        assert(delegate_call_hll(&f_add) && stack_ptr == sp);

        stack_push((int32_t)bad);
        assert(delegate_call_hll(&f_numof) && stack_ptr == sp + 1 && stack_pop().i == 0);

        stack_push((int32_t)bad);
        assert(delegate_call_hll(&f_empty) && stack_ptr == sp + 1 && stack_pop().i == 1);

        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)5);
        assert(delegate_call_hll(&f_exist) && stack_ptr == sp + 1 && stack_pop().i == 0);

        stack_push((int32_t)bad); stack_push((int32_t)obj); stack_push((int32_t)5);
        assert(delegate_call_hll(&f_erase) && stack_ptr == sp);

        stack_push((int32_t)bad);
        assert(delegate_call_hll(&f_clear) && stack_ptr == sp);

        stack_push((int32_t)bad); stack_push((int32_t)0);
        assert(delegate_call_hll(&f_equals) && stack_ptr == sp + 1 && stack_pop().i == 0);

        stack_push((int32_t)bad);
        assert(delegate_call_hll(&f_tostr) && stack_ptr == sp + 1);
        int ss = stack_pop().i;
        assert(ss > 0 && heap[ss].s->size == 0);
        heap_unref(ss);
    }}

    /* Valid delegate compared with other_slot == 0 (GLOBAL_PAGE): must NOT crash! */
    int32_t sp = stack_ptr;
    stack_push((int32_t)dg_valid); stack_push((int32_t)0);
    assert(delegate_call_hll(&f_equals) && stack_ptr == sp + 1 && stack_pop().i == 0);
    assert(heap[0].ref == 1 && heap[0].page->type == GLOBAL_PAGE && heap[0].page->values[0].i == 0x77777777);

    printf("OK: test_vm_v12_delegate_call_hll_guards_slot_zero\\n");
    return 0;
}}
"""
        out = compile_and_run(c_src)
        self.assertIn("OK:", out)

    def test_lookup_expected_var_type_legacy_array_delegate_and_savedata_json_delegate(self) -> None:
        """Verify legacy AIN_ARRAY_DELEGATE dummy var is -1 and json_to_vm_value(AIN_DELEGATE) > 0."""
        heap_idx_fn = extract_function("src/heap.c", "heap_index_valid")
        slot_width_fn = extract_function("src/page.c", "ain_type_slot_width")
        null_handle_fn = extract_function("src/vm.c", "ain_type_is_null_handle")
        legacy_arr_fn = extract_function("src/vm.c", "legacy_array_elem_type")
        lookup_fn = extract_function("src/vm.c", "lookup_expected_var_type")
        dummy_fn = extract_function("src/vm.c", "prepare_dummy_var")
        initval_fn = extract_function("src/page.c", "variable_initval")
        json_to_vm_fn = extract_function("src/savedata.c", "json_to_vm_value")

        c_src = f"""
{COMMON_VM_PREFIX}
#include "cJSON.h"

#define OPTYPE_MASK 0xF000
#define REFREF 0x99

static const struct ain_type *last_dummy_type = NULL;
static int32_t struct_page_slot(void) {{ return -1; }}
static int16_t get_opcode(size_t addr) {{ (void)addr; return 0; }}

static struct string *make_string(const char *s, size_t len)
{{
    struct string *r = calloc(1, sizeof(*r));
    r->ref = 1;
    r->size = (int)len;
    if (len < sizeof(r->text)) memcpy(r->text, s, len);
    return r;
}}
static void *xmalloc(size_t n) {{ void *p = malloc(n); assert(p); return p; }}
static void invalid_save_data(const char *msg, cJSON *json) {{ (void)msg; (void)json; }}
static int alloc_struct(int no) {{ return heap_alloc_page(alloc_page(STRUCT_PAGE, no, 0)); }}
static void get_array_dims(cJSON *j, int r, union vm_value *d) {{ (void)j; (void)r; (void)d; }}
static struct page *alloc_array(int r, union vm_value *d, enum ain_data_type t, int s, bool init)
{{
    (void)r; (void)d; (void)t; (void)s; (void)init; return NULL;
}}
static void json_load_page(struct page *p, cJSON *j, bool d) {{ (void)p; (void)j; (void)d; }}
MAYBE_UNUSED static const char *ain_strtype(struct ain *a, enum ain_data_type t, int s) {{ (void)a; (void)t; (void)s; return "type"; }}

{heap_idx_fn}
{slot_width_fn}
{null_handle_fn}
{legacy_arr_fn}
{lookup_fn}
{dummy_fn}
{initval_fn}
{json_to_vm_fn}

int main(void)
{{
    static struct ain test_ain = {{ .version = 6 }};
    ain = &test_ain;

    reset_heap();
    init_global_page(2);

    /* 1. Legacy 1D AIN_ARRAY_DELEGATE -> lookup returns AIN_DELEGATE, dummy[0].i == -1 */
    struct page *arr_dg = alloc_page(ARRAY_PAGE, AIN_ARRAY_DELEGATE, 0);
    arr_dg->array.rank = 1;
    int arr_dg_slot = heap_alloc_page(arr_dg);
    union vm_value dummy[4];
    union vm_value *dv = prepare_dummy_var(dummy, arr_dg_slot, 99);
    assert(last_dummy_type != NULL && last_dummy_type->data == AIN_DELEGATE);
    assert(dv->i == -1);

    /* 2. Legacy 2D AIN_ARRAY_DELEGATE -> lookup returns AIN_ARRAY_DELEGATE, dummy[0].i == -1 */
    struct page *arr_dg2 = alloc_page(ARRAY_PAGE, AIN_ARRAY_DELEGATE, 0);
    arr_dg2->array.rank = 2;
    int arr_dg2_slot = heap_alloc_page(arr_dg2);
    dv = prepare_dummy_var(dummy, arr_dg2_slot, 99);
    assert(last_dummy_type != NULL && last_dummy_type->data == AIN_ARRAY_DELEGATE);
    assert(dv->i == -1);

    /* 3. Legacy 1D AIN_ARRAY_STRING & AIN_ARRAY_STRUCT -> dummy[0].i == -1 */
    struct page *arr_str = alloc_page(ARRAY_PAGE, AIN_ARRAY_STRING, 0);
    arr_str->array.rank = 1;
    int arr_str_slot = heap_alloc_page(arr_str);
    assert(prepare_dummy_var(dummy, arr_str_slot, 5)->i == -1);

    struct page *arr_st = alloc_page(ARRAY_PAGE, AIN_ARRAY_STRUCT, 0);
    arr_st->array.rank = 1;
    int arr_st_slot = heap_alloc_page(arr_st);
    assert(prepare_dummy_var(dummy, arr_st_slot, 5)->i == -1);

    /* 4. Legacy 1D AIN_ARRAY_INT -> dummy[0].i == 0 */
    struct page *arr_int = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, 0);
    arr_int->array.rank = 1;
    int arr_int_slot = heap_alloc_page(arr_int);
    assert(prepare_dummy_var(dummy, arr_int_slot, 5)->i == 0);

    /* 5. json_to_vm_value(AIN_DELEGATE) returns a valid delegate slot > 0 with zero warnings */
    cJSON *jnull = cJSON_CreateNull();
    int wbefore = warn_count_test;
    union vm_value dg_val = json_to_vm_value(AIN_DELEGATE, (enum ain_data_type)-1, 0, jnull);
    cJSON_Delete(jnull);
    assert(warn_count_test == wbefore);
    assert(dg_val.i > 0);
    assert(heap[dg_val.i].ref == 1 && heap[dg_val.i].type == VM_PAGE && heap[dg_val.i].page == NULL);

    printf("OK: test_lookup_expected_var_type_legacy_array_delegate_and_savedata_json_delegate\\n");
    return 0;
}}
"""
        out = compile_and_run(
            c_src,
            extra_sources=[ROOT / "src/cJSON.c"],
            extra_flags=[f"-I{ROOT / 'include'}"],
        )
        self.assertIn("OK:", out)


if __name__ == "__main__":
    unittest.main()
