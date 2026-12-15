#!/usr/bin/env python3
"""Comprehensive native regression tests for all confirmed xsystem4 deep-audit P0/P1 fixes.

Covers fixes #1 through #17 by compiling and executing real production C code
extracted or directly included from xsystem4/src and subprojects/libsys4/src.

Run: python3 xsystem4/test/native/test_deep_audit_sys4_regressions.py
"""

import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
LIBSYS4_INC = ROOT / "subprojects" / "libsys4" / "include"


def extract_function(rel_path: str, name: str) -> str:
    source = (ROOT / rel_path).read_text(encoding="utf-8").replace("\r\n", "\n")
    pattern = re.compile(
        rf"^(?:static\s+)?(?:inline\s+)?(?:const\s+)?[A-Za-z_][A-Za-z0-9_\s\*]*\b{re.escape(name)}\([^;{{}}]*\)\s*\n?\{{",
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
    source = (ROOT / rel_path).read_text(encoding="utf-8").replace("\r\n", "\n")
    idx = source.index(f"case {case_label}:")
    brace = source.index("{", idx)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[idx:end]


def compile_and_run(
    c_source: str,
    extra_sources: list[Path] | None = None,
    extra_flags: list[str] | None = None,
    timeout: float = 20.0,
) -> str:
    cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "test.c"
        exe = Path(tmp) / "test_bin"
        src.write_text(c_source, encoding="utf-8")
        cflags = [f for f in (extra_flags or []) if not f.startswith("-l")]
        lflags = [f for f in (extra_flags or []) if f.startswith("-l")]
        cmd = [
            cc,
            "-std=c11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-D_DEFAULT_SOURCE",
            *cflags,
            str(src),
            *[str(p) for p in (extra_sources or [])],
            *lflags,
            "-lm",
            "-o",
            str(exe),
        ]
        res_c = subprocess.run(cmd, capture_output=True, text=True)
        if res_c.returncode != 0:
            raise AssertionError(f"Compile failed:\n{res_c.stderr}\nCMD: {' '.join(cmd)}")
        res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0:
            raise AssertionError(
                f"Test binary failed (rc={res.returncode}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        return res.stdout


class DeepAuditSys4RegressionsTest(unittest.TestCase):
    def test_p0_1_savedata_ragged_2d_3d_arrays_v11_v14(self) -> None:
        """P0 #1: Ragged / 1-indexed 2D & 3D AIN v11-v14 arrays must preserve max dims, never wipe."""
        rank_fn = extract_function("src/savedata.c", "page_array_rank")
        leaf_t_fn = extract_function("src/savedata.c", "page_array_leaf_type")
        leaf_st_fn = extract_function("src/savedata.c", "page_array_leaf_struct_type")
        is_heap_fn = extract_function("src/savedata.c", "is_gsave_heap_type")
        measure_fn = extract_function("src/savedata.c", "measure_array_dimensions")
        collect_fn = extract_function("src/savedata.c", "collect_flat_arrays")
        add_val_fn = extract_function("src/savedata.c", "add_value_to_gsave")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum ain_data_type {{
    AIN_VOID = 0, AIN_INT = 10, AIN_FLOAT = 11, AIN_STRING = 12, AIN_STRUCT = 13,
    AIN_ARRAY_INT = 14, AIN_ARRAY_FLOAT = 15, AIN_ARRAY_STRING = 16, AIN_ARRAY_STRUCT = 17,
    AIN_REF_INT = 18, AIN_FUNC_TYPE = 27, AIN_BOOL = 47, AIN_LONG_INT = 55,
    AIN_DELEGATE = 63, AIN_ARRAY = 79, AIN_ENUM2 = 91, AIN_ENUM = 92,
}};
#define AIN_ARRAY_TYPE AIN_ARRAY_INT: case AIN_ARRAY_FLOAT: case AIN_ARRAY_STRING: case AIN_ARRAY_STRUCT
#define AIN_REF_TYPE AIN_REF_INT

struct ain_type {{ enum ain_data_type data; int32_t struc; int32_t rank; struct ain_type *array_type; }};
struct ain_variable {{ const char *name; const char *name2; struct ain_type type; }};
struct ain_struct {{ const char *name; int32_t nr_members; struct ain_variable *members; }};
struct ain {{ int version; int nr_structures; struct ain_struct *structures; }};
union vm_value {{ int32_t i; float f; }};
enum page_type {{ GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE, DELEGATE_PAGE }};
struct page {{
    enum page_type type;
    union {{ int index; enum ain_data_type a_type; }};
    struct {{ int struct_type; int rank; struct ain_type element_type; }} array;
    int nr_vars;
    union vm_value values[];
}};
struct string {{ int ref; int size; char text[64]; }};
enum vm_pointer_type {{ VM_PAGE, VM_STRING }};
struct vm_pointer {{ int ref; enum vm_pointer_type type; union {{ struct page *page; struct string *s; }}; }};

struct gsave_array_value {{ enum ain_data_type type; int32_t value; }};
struct gsave_flat_array {{ int32_t nr_values; enum ain_data_type type; struct gsave_array_value *values; }};
struct gsave_array {{ int32_t rank; int32_t *dimensions; int32_t nr_flat_arrays; struct gsave_flat_array *flat_arrays; }};
enum gsave_record_type {{ GSAVE_RECORD_STRUCT = 1 }};
struct gsave_record {{ enum gsave_record_type type; char *struct_name; int32_t struct_index; int32_t nr_indices; int32_t *indices; }};
struct gsave_keyval {{ char *name; enum ain_data_type type; int32_t value; }};
struct gsave {{
    int version;
    struct gsave_array arrays[32];
    int nr_arrays;
    char strings[64][64];
    int nr_strings;
}};

static struct ain g_ain = {{ .version = 12 }};
static struct ain *ain = &g_ain;
static struct vm_pointer heap[256];
static struct string EMPTY_STRING = {{ .ref = 100, .size = 0, .text = "" }};

static void *xcalloc(size_t n, size_t s) {{ void *p = calloc(n ? n : 1, s); assert(p); return p; }}
static char *xstrdup(const char *s) {{ return strdup(s); }}
#define WARNING(...) do {{}} while (0)
static const char *ain_strtype(struct ain *a, enum ain_data_type t, int s) __attribute__((unused));
static const char *ain_strtype(struct ain *a, enum ain_data_type t, int s) {{ (void)a; (void)t; (void)s; return "t"; }}

static bool page_index_valid(int i) {{ return i > 0 && i < 256 && heap[i].ref > 0 && heap[i].type == VM_PAGE; }}
static bool string_index_valid(int i) {{ return i > 0 && i < 256 && heap[i].ref > 0 && heap[i].type == VM_STRING; }}
static struct page *heap_get_page(int i) {{ return page_index_valid(i) ? heap[i].page : NULL; }}
static enum ain_data_type array_type(enum ain_data_type t) {{
    switch (t) {{
    case AIN_ARRAY_INT: return AIN_INT;
    case AIN_ARRAY_STRING: return AIN_STRING;
    default: return AIN_INT;
    }}
}}
static enum ain_data_type variable_type(struct page *p, int varno, int *st, int *rk) {{
    (void)varno;
    if (st) *st = p->a_type == AIN_ARRAY ? p->array.element_type.struc : p->array.struct_type;
    if (rk) *rk = p->array.rank;
    return p->a_type == AIN_ARRAY ? p->array.element_type.data : array_type(p->a_type);
}}
static int32_t gsave_add_string(struct gsave *save, struct string *s) {{
    int idx = save->nr_strings++;
    snprintf(save->strings[idx], sizeof(save->strings[idx]), "%s", s ? s->text : "");
    return idx;
}}
static int32_t gsave_add_array(struct gsave *save, struct gsave_array *arr) {{
    int idx = save->nr_arrays++;
    save->arrays[idx] = *arr;
    return idx;
}}
static int32_t gsave_resolve_struct_def(struct gsave *s, int st, struct ain_struct *as, const char *n, int32_t *m) {{ (void)s;(void)st;(void)as;(void)n;(void)m; return 0; }}
static int32_t add_empty_struct_to_gsave(struct gsave *s, int st, int32_t *m) {{ (void)s;(void)st;(void)m; return 0; }}
static int32_t gsave_add_keyval(struct gsave *s, struct gsave_keyval *kv) {{ (void)s;(void)kv; return 0; }}
static int32_t gsave_add_record(struct gsave *s, struct gsave_record *r) {{ (void)s;(void)r; return 0; }}
static int32_t add_value_to_gsave(enum ain_data_type type, int struct_type, union vm_value val, struct gsave *save, int32_t *struct_def_map);

{rank_fn}
{leaf_t_fn}
{leaf_st_fn}
{is_heap_fn}
{measure_fn}
{collect_fn}
{add_val_fn}

static int alloc_slot(enum vm_pointer_type t) {{
    for (int i = 1; i < 256; i++) if (heap[i].ref == 0) {{ heap[i].ref = 1; heap[i].type = t; return i; }}
    abort();
}}
static int make_str(const char *txt) {{
    int s = alloc_slot(VM_STRING);
    struct string *st = calloc(1, sizeof(*st));
    st->ref = 1; st->size = (int)strlen(txt);
    snprintf(st->text, sizeof(st->text), "%s", txt);
    heap[s].s = st;
    return s;
}}
static int make_arr(enum ain_data_type a_type, struct ain_type elem, int rank, int n) {{
    int s = alloc_slot(VM_PAGE);
    struct page *p = calloc(1, sizeof(*p) + sizeof(union vm_value) * (size_t)(n ? n : 1));
    p->type = ARRAY_PAGE; p->a_type = a_type; p->nr_vars = n;
    p->array.rank = rank; p->array.struct_type = -1; p->array.element_type = elem;
    heap[s].page = p;
    return s;
}}

int main(void) {{
    struct gsave save = {{ .version = 8 }};

    /* 1. Ragged 2D v12 AIN_ARRAY<AIN_ARRAY<int>>: row[0] empty, row[1] len 4, row[2] len 2 */
    static struct ain_type t_int = {{ .data = AIN_INT, .struc = -1 }};
    static struct ain_type t_arr_int = {{ .data = AIN_ARRAY, .struc = -1, .array_type = &t_int }};
    int r0 = make_arr(AIN_ARRAY, t_int, 1, 0);
    int r1 = make_arr(AIN_ARRAY, t_int, 1, 4);
    heap[r1].page->values[0].i = 10; heap[r1].page->values[1].i = 20;
    heap[r1].page->values[2].i = 30; heap[r1].page->values[3].i = 40;
    int r2 = make_arr(AIN_ARRAY, t_int, 1, 2);
    heap[r2].page->values[0].i = 99; heap[r2].page->values[1].i = 100;
    int a2d = make_arr(AIN_ARRAY, t_arr_int, 1, 3);
    heap[a2d].page->values[0].i = r0;
    heap[a2d].page->values[1].i = r1;
    heap[a2d].page->values[2].i = r2;

    int32_t idx = add_value_to_gsave(AIN_ARRAY, -1, (union vm_value){{ .i = a2d }}, &save, NULL);
    struct gsave_array *ga = &save.arrays[idx];
    assert(ga->rank == 2);
    assert(ga->dimensions[1] == 3);
    assert(ga->dimensions[0] == 4);
    assert(ga->nr_flat_arrays == 3);
    /* row 0 zero-filled */
    for (int i = 0; i < 4; i++) assert(ga->flat_arrays[0].values[i].value == 0);
    /* row 1 preserved */
    assert(ga->flat_arrays[1].values[0].value == 10);
    assert(ga->flat_arrays[1].values[3].value == 40);
    /* row 2 preserved + zero-padded */
    assert(ga->flat_arrays[2].values[0].value == 99);
    assert(ga->flat_arrays[2].values[1].value == 100);
    assert(ga->flat_arrays[2].values[2].value == 0);
    assert(ga->flat_arrays[2].values[3].value == 0);

    /* 2. Ragged 3D v12 AIN_ARRAY<AIN_ARRAY<AIN_ARRAY<string>>>: plane[0] empty, plane[1][0] empty, plane[1][1] has 3 strings */
    static struct ain_type t_str = {{ .data = AIN_STRING, .struc = -1 }};
    static struct ain_type t_arr_str = {{ .data = AIN_ARRAY, .struc = -1, .array_type = &t_str }};
    static struct ain_type t_arr2_str = {{ .data = AIN_ARRAY, .struc = -1, .array_type = &t_arr_str }};
    int p0 = make_arr(AIN_ARRAY, t_arr_str, 1, 0);
    int p1_r0 = make_arr(AIN_ARRAY, t_str, 1, 0);
    int p1_r1 = make_arr(AIN_ARRAY, t_str, 1, 3);
    heap[p1_r1].page->values[0].i = make_str("alpha");
    heap[p1_r1].page->values[1].i = make_str("beta");
    heap[p1_r1].page->values[2].i = make_str("gamma");
    int p1 = make_arr(AIN_ARRAY, t_arr_str, 1, 2);
    heap[p1].page->values[0].i = p1_r0;
    heap[p1].page->values[1].i = p1_r1;
    int a3d = make_arr(AIN_ARRAY, t_arr2_str, 1, 2);
    heap[a3d].page->values[0].i = p0;
    heap[a3d].page->values[1].i = p1;

    int32_t idx3 = add_value_to_gsave(AIN_ARRAY, -1, (union vm_value){{ .i = a3d }}, &save, NULL);
    struct gsave_array *ga3 = &save.arrays[idx3];
    assert(ga3->rank == 3);
    assert(ga3->dimensions[2] == 2);
    assert(ga3->dimensions[1] == 2);
    assert(ga3->dimensions[0] == 3);
    assert(ga3->nr_flat_arrays == 4);
    /* flat_arrays[3] == plane[1][1] */
    assert(strcmp(save.strings[ga3->flat_arrays[3].values[0].value], "alpha") == 0);
    assert(strcmp(save.strings[ga3->flat_arrays[3].values[1].value], "beta") == 0);
    assert(strcmp(save.strings[ga3->flat_arrays[3].values[2].value], "gamma") == 0);
    /* flat_arrays[0] == plane[0][0] default empty strings */
    assert(strcmp(save.strings[ga3->flat_arrays[0].values[0].value], "") == 0);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p0_2_iarray_ain_v11_and_advscenekeeper_load(self) -> None:
        """P0 #2: iarray AIN_ARRAY + AIN_VOID + nr_vars bounds + ADVSceneKeeper_Load preserves scenes on bad input."""
        c_src = r"""
#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "vm.h"
#include "vm/heap.h"
#include "vm/page.h"
#include "hll/iarray.h"
#include "hll/AnteaterADVEngine.h"

struct ain *ain;
struct vm_pointer *heap;
size_t heap_size = 256;

static struct vm_pointer heap_storage[256];

_Noreturn void _vm_error(const char *fmt, ...) { (void)fmt; abort(); }
void static_library_replace(struct static_library *l, const char *n, void *f) { (void)l; (void)n; (void)f; }
int ain_get_struct(struct ain *a, char *name) {
    for (int i = 0; i < a->nr_structures; i++)
        if (a->structures[i].name && !strcmp(a->structures[i].name, name)) return i;
    return -1;
}
int ain_get_library(struct ain *a, const char *name) { (void)a; (void)name; return -1; }
int ain_get_library_function(struct ain *a, int libno, const char *name) { (void)a; (void)libno; (void)name; return -1; }

int heap_alloc_slot(enum vm_pointer_type type) {
    for (size_t i = 1; i < heap_size; i++) {
        if (heap[i].ref == 0) {
            heap[i].ref = 1;
            heap[i].type = type;
            heap[i].page = NULL;
            return (int)i;
        }
    }
    abort();
}
int heap_alloc_string(struct string *s) { int sl = heap_alloc_slot(VM_STRING); heap[sl].s = s; return sl; }
int heap_alloc_page(struct page *p) { int sl = heap_alloc_slot(VM_PAGE); heap[sl].page = p; return sl; }
struct page *heap_get_page(int slot) { return (slot > 0 && (size_t)slot < heap_size && heap[slot].ref > 0 && heap[slot].type == VM_PAGE) ? heap[slot].page : NULL; }
struct string *heap_get_string(int slot) { return (slot > 0 && (size_t)slot < heap_size && heap[slot].ref > 0 && heap[slot].type == VM_STRING && heap[slot].s) ? heap[slot].s : &EMPTY_STRING; }

struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type;
    p->index = type_index;
    p->nr_vars = nr_vars;
    return p;
}
void free_page(struct page *p) { free(p); }
enum ain_data_type array_type(enum ain_data_type t) {
    switch (t) {
    case AIN_ARRAY_INT: return AIN_INT;
    case AIN_ARRAY_FLOAT: return AIN_FLOAT;
    case AIN_ARRAY_STRING: return AIN_STRING;
    case AIN_ARRAY_STRUCT: return AIN_STRUCT;
    case AIN_ARRAY_BOOL: return AIN_BOOL;
    default: abort();
    }
}
void delete_page_vars(struct page *page) {
    if (!page) return;
    if (page->type == ARRAY_PAGE) {
        enum ain_data_type et = page->a_type == AIN_ARRAY ? page->array.element_type.data : array_type(page->a_type);
        if (et == AIN_STRING || et == AIN_STRUCT || et == AIN_ARRAY) {
            for (int i = 0; i < page->nr_vars; i++) {
                int sl = page->values[i].i;
                if (sl > 0 && (size_t)sl < heap_size && heap[sl].ref > 0) {
                    if (heap[sl].type == VM_STRING && heap[sl].s) free_string(heap[sl].s);
                    else if (heap[sl].type == VM_PAGE && heap[sl].page) { delete_page_vars(heap[sl].page); free_page(heap[sl].page); }
                    heap[sl].ref = 0; heap[sl].page = NULL;
                }
            }
        }
    }
}
/* Simulate AIN v11+ alloc_array producing AIN_ARRAY pages! */
struct page *alloc_array(int rank, union vm_value *dimensions, enum ain_data_type data_type, int struct_type, bool init_structs) {
    (void)init_structs;
    assert(rank == 1);
    int n = dimensions->i > 0 ? dimensions->i : 0;
    if (ain && ain->version >= 11) {
        struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY, n);
        p->array.rank = 1;
        p->array.struct_type = struct_type;
        p->array.element_type = (struct ain_type){ .data = array_type(data_type), .struc = struct_type };
        return p;
    }
    struct page *p = alloc_page(ARRAY_PAGE, data_type, n);
    p->array.rank = rank;
    p->array.struct_type = struct_type;
    return p;
}

#include "hll/iarray.c"
#include "hll/AnteaterADVEngine.c"

int main(void) {
    heap = heap_storage;
    memset(heap, 0, sizeof(heap_storage));

    char *scene_name_sjis = utf2sjis("画面保管_t", 0);
    static struct ain_type t_int = { .data = AIN_INT, .struc = -1 };
    static struct ain_type t_arr_int = { .data = AIN_ARRAY, .struc = -1, .array_type = &t_int };
    static struct ain_variable members[4] = {
        { .name = "id",   .type = { .data = AIN_INT, .struc = -1 } },
        { .name = "pad",  .type = { .data = AIN_VOID, .struc = -1 } },
        { .name = "tag",  .type = { .data = AIN_STRING, .struc = -1 } },
        { .name = "nums", .type = { .data = AIN_ARRAY, .struc = -1, .array_type = &t_int } },
    };
    (void)t_arr_int;
    static struct ain_struct structs[1];
    structs[0] = (struct ain_struct){ .name = scene_name_sjis, .nr_members = 4, .members = members };
    static struct ain test_ain = { .version = 12, .nr_structures = 1, .structures = structs };
    ain = &test_ain;

    /* 1. Build a v12 scene struct containing INT, VOID, STRING, and AIN_ARRAY<INT> */
    struct page *sc = alloc_page(STRUCT_PAGE, 0, 4);
    sc->values[0].i = 1234;
    sc->values[1].i = 0;
    sc->values[2].i = heap_alloc_string(make_string("sceneA", 6));
    union vm_value dim3 = { .i = 3 };
    struct page *nums = alloc_array(1, &dim3, AIN_ARRAY_INT, -1, false);
    assert(nums->a_type == AIN_ARRAY);
    nums->values[0].i = 7; nums->values[1].i = 8; nums->values[2].i = 9;
    sc->values[3].i = heap_alloc_page(nums);

    assert(ADVSceneKeeper_AddADVScene(&sc));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);

    /* 2. ADVSceneKeeper_Save on AIN v12 must NOT crash on AIN_ARRAY page */
    struct page *saved = NULL;
    assert(ADVSceneKeeper_Save(&saved));
    assert(saved != NULL && saved->a_type == AIN_ARRAY);

    /* 3. Bad inputs to ADVSceneKeeper_Load must return false AND NOT wipe existing scenes! */
    union vm_value d2 = { .i = 4 };
    struct page *bad_hdr = alloc_array(1, &d2, AIN_ARRAY_INT, -1, false);
    bad_hdr->values[0].i = 'B'; bad_hdr->values[1].i = 'A'; bad_hdr->values[2].i = 'D'; bad_hdr->values[3].i = 0;
    assert(!ADVSceneKeeper_Load(&bad_hdr));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);
    free_page(bad_hdr);

    /* Truncated right after version 0 (nr_scenes missing -> r.error == 1; previously returned true & wiped!) */
    union vm_value d5 = { .i = 5 };
    struct page *trunc_scs = alloc_array(1, &d5, AIN_ARRAY_INT, -1, false);
    trunc_scs->values[0].i = 'S'; trunc_scs->values[1].i = 'C'; trunc_scs->values[2].i = 'S'; trunc_scs->values[3].i = 0;
    trunc_scs->values[4].i = 0; /* version 0, but nr_scenes omitted! */
    assert(!ADVSceneKeeper_Load(&trunc_scs));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);
    free_page(trunc_scs);

    /* Corrupted huge nr_vars inside iarray_read_array must fail cleanly with r.error = 1 */
    union vm_value d7 = { .i = 7 };
    struct page *huge_arr = alloc_array(1, &d7, AIN_ARRAY_INT, -1, false);
    huge_arr->values[0].i = 'S'; huge_arr->values[1].i = 'C'; huge_arr->values[2].i = 'S'; huge_arr->values[3].i = 0;
    huge_arr->values[4].i = 0; /* version */
    huge_arr->values[5].i = 1; /* nr_scenes = 1 */
    huge_arr->values[6].i = 0x7FFFFFFF; /* bogus huge nr_vars */
    assert(!ADVSceneKeeper_Load(&huge_arr));
    free_page(huge_arr);

    /* 4. Valid Load + GetADVScene round-trip including AIN_VOID and AIN_ARRAY */
    assert(ADVSceneKeeper_Load(&saved));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);
    struct page *out_sc = NULL;
    assert(ADVSceneKeeper_GetADVScene(0, &out_sc));
    assert(out_sc && out_sc->values[0].i == 1234);
    assert(strcmp(heap_get_string(out_sc->values[2].i)->text, "sceneA") == 0);
    struct page *out_nums = heap_get_page(out_sc->values[3].i);
    assert(out_nums && out_nums->a_type == AIN_ARRAY && out_nums->nr_vars == 3);
    assert(out_nums->values[0].i == 7 && out_nums->values[1].i == 8 && out_nums->values[2].i == 9);

    ADVSceneKeeper_Clear();
    free_page(saved);
    free_page(sc);
    free_page(out_sc);
    free(scene_name_sjis);
    puts("OK");
    return 0;
}
"""
        out = compile_and_run(
            c_src,
            extra_sources=[
                ROOT / "subprojects/libsys4/src/file.c",
                ROOT / "subprojects/libsys4/src/string.c",
                ROOT / "subprojects/libsys4/src/utfsjis.c",
                ROOT / "subprojects/libsys4/src/system.c",
            ],
            extra_flags=[f"-I{ROOT / 'include'}", f"-I{ROOT / 'src'}", f"-I{LIBSYS4_INC}", "-I/usr/include/SDL2", "-Wno-sign-compare", "-lz"],
        )
        self.assertEqual(out.strip(), "OK")

    def test_p0_3_vmdrawmsg_tag_parser_no_hang_and_6arg_color(self) -> None:
        """P0 #3: vmDrawMsg tag parser must never infinite-loop on partial/malformed tags and must parse 6-arg <C...>."""
        draw_fn = extract_function("src/hll/vmDrawMsg.c", "vmDrawMsg_Draw")
        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {{ uint8_t r, g, b, a; }} SDL_Color;
#define COLOR(R,G,B,A) ((SDL_Color){{ (uint8_t)(R), (uint8_t)(G), (uint8_t)(B), (uint8_t)(A) }})
typedef struct {{ int x, y; }} Point;
#define POINT(X,Y) ((Point){{ (X), (Y) }})
enum {{ FW_BOLD = 700, FW_HEAVY = 900, FONT_GOTHIC = 0, FONT_MINCHO = 1 }};
enum {{ SURFACE_TEXT = 0, SURFACE_BOLD = 1, SURFACE_DROP_SHADOW = 2, NR_SURFACES = 3 }};

struct string {{ int size; char text[256]; }};
struct text_style {{ SDL_Color color; int weight; int face; void *font_size; int size; int bold_width; }};
struct msg_style {{ struct text_style ts; int bold; SDL_Color bold_color; int drop_shadow; SDL_Color drop_shadow_color; }};
struct vm_drawmsg {{
    int w, h;
    Point pos, initial_pos;
    struct msg_style style, initial_style;
    int surfaces[NR_SURFACES];
    struct string *text;
}};
struct vm_surface {{ int texture; }};

static struct vm_drawmsg g_dm;
static struct vm_surface g_sf[NR_SURFACES];
static int pool;
static char rendered[256];
static int warnings = 0;
#define WARNING(...) do {{ warnings++; }} while (0)
static struct vm_drawmsg *id_pool_get(int *p, int h) {{ (void)p; return h == 1 ? &g_dm : NULL; }}
static struct vm_surface *vm_surface_get(int id) {{ return &g_sf[id % NR_SURFACES]; }}
static void gfx_fill_amap(int *t, int x, int y, int w, int h, int v) {{ (void)t;(void)x;(void)y;(void)w;(void)h;(void)v; }}
static int gfx_render_text(int *t, int x, int y, const char *s, struct text_style *ts, bool b) {{
    (void)t;(void)x;(void)y;(void)ts;(void)b;
    strncat(rendered, s, sizeof(rendered) - strlen(rendered) - 1);
    return (int)strlen(s) * 8;
}}
static void string_clear_ref(struct string **s) {{ *s = NULL; }}

{draw_fn}

static void run_case(const char *msg) {{
    static struct string s;
    memset(&g_dm, 0, sizeof(g_dm));
    g_dm.initial_style.ts.color = COLOR(255, 255, 255, 255);
    g_dm.style = g_dm.initial_style;
    snprintf(s.text, sizeof(s.text), "%s", msg);
    s.size = (int)strlen(s.text);
    g_dm.text = &s;
    rendered[0] = '\\0';
    warnings = 0;
    vmDrawMsg_Draw(1);
}}

int main(void) {{
    /* 1. 6-arg non-@ gradient color tag (previously 100% CPU hang!) */
    run_case("<C10,20,30,50,60,70>hello</C>world");
    assert(strcmp(rendered, "helloworld") == 0);
    assert(warnings == 0);
    assert(g_dm.initial_style.ts.color.r == 255);

    /* Verify non-@ 6-arg color actually sets style.ts.color to average without altering initial_style */
    run_case("<C10,20,30,50,60,70>hi");
    assert(strcmp(rendered, "hi") == 0);
    assert(g_dm.style.ts.color.r == 30 && g_dm.style.ts.color.g == 40 && g_dm.style.ts.color.b == 50);
    assert(g_dm.initial_style.ts.color.r == 255);

    /* 2. Malformed partial-match tags that previously caused sscanf(...) == N with skiplen == 0 */
    run_case("<C1,2,3x>A<B1,2>B<P10,20,30>C<S16bad>D");
    assert(strcmp(rendered, "ABCD") == 0);
    assert(warnings == 4);

    /* 3. Unfinished tag without '>' */
    run_case("ok<B1");
    assert(strcmp(rendered, "ok") == 0);
    assert(warnings == 1);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src, timeout=5.0).strip(), "OK")

    def test_p1_4_5_6_hll_exports_drawmovie3_and_hacks_oyakorankan(self) -> None:
        """P1 #4/#5/#6: PartsEngine/GoatGUIEngine/GUIEngine/Kiwi/Stoat exports, DrawMovie3.UpdateVolume 0-arg, oyakorankan vs haniwapetit."""
        # Source-level checks for exports
        pe_src = (ROOT / "src/hll/PartsEngine.c").read_text(encoding="utf-8")
        self.assertIn("HLL_EXPORT(AddMotionCG, PE_AddMotionCG_curve)", pe_src)
        self.assertNotIn("HLL_TODO_EXPORT(AddMotionCG", pe_src)

        goat_src = (ROOT / "src/hll/GoatGUIEngine.c").read_text(encoding="utf-8")
        self.assertIn("HLL_EXPORT(AddMotionCG, GoatGUIEngine_AddMotionCG)", goat_src)
        self.assertIn("fun->nr_arguments >= 2 && fun->arguments[1].type.data == AIN_INT", goat_src)

        gui_src = (ROOT / "src/hll/GUIEngine.c").read_text(encoding="utf-8")
        self.assertIn("HLL_EXPORT(StopSoundWithoutSystemSound, audio_stop_non_system_channels)", gui_src)

        kiwi_src = (ROOT / "src/hll/KiwiSoundEngine.c").read_text(encoding="utf-8")
        self.assertIn("HLL_EXPORT(Sound_GetGroupNum, wav_get_group_num)", kiwi_src)
        self.assertIn("HLL_EXPORT(Sound_PrepareFromFile, KiwiSoundEngine_Sound_PrepareFromFile)", kiwi_src)

        stoat_src = (ROOT / "src/hll/StoatSpriteEngine.c").read_text(encoding="utf-8")
        self.assertIn("HLL_EXPORT(Sound_GetGroupNum, wav_get_group_num)", stoat_src)
        self.assertIn("HLL_EXPORT(Sound_PrepareFromFile, StoatSpriteEngine_Sound_PrepareFromFile)", stoat_src)

        # Runtime C test for DrawMovie3_ResolveUpdateVolume AND hacks.c game_oyakorankan vs game_haniwapetit
        resolve_fn = extract_function("src/hll/DrawMovie.c", "DrawMovie3_ResolveUpdateVolume")
        hacks_src = (ROOT / "src/hacks.c").read_text(encoding="utf-8")
        oy_idx = hacks_src.index("game_oyakorankan = ain->version")
        oy_stmt = hacks_src[oy_idx : hacks_src.index(";", oy_idx) + 1]
        hp_idx = hacks_src.index("game_haniwapetit = ain->version")
        hp_stmt = hacks_src[hp_idx : hacks_src.index(";", hp_idx) + 1]

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

enum ain_data_type {{ AIN_FLOAT = 11, AIN_BOOL = 47 }};
struct ain_type {{ enum ain_data_type data; }};
struct ain_hll_argument {{ struct ain_type type; }};
struct ain_hll_function {{ int nr_arguments; struct ain_hll_argument *arguments; }};

static void DrawMovie2_UpdateVolume(void) {{}}
static void DrawMovie3_UpdateVolume_float(float v) {{ (void)v; }}
static void DrawMovie3_UpdateVolume(bool b) {{ (void)b; }}

{resolve_fn}

struct ain {{ int version; const char *structs[4]; const char *globals[4]; }};
static int ain_get_struct(struct ain *a, const char *n) {{
    for (int i = 0; i < 4; i++) if (a->structs[i] && !strcmp(a->structs[i], n)) return i;
    return -1;
}}
static int ain_get_global(struct ain *a, const char *n) {{
    for (int i = 0; i < 4; i++) if (a->globals[i] && !strcmp(a->globals[i], n)) return i;
    return -1;
}}

int main(void) {{
    struct ain_hll_argument a_float = {{ .type = {{ .data = AIN_FLOAT }} }};
    struct ain_hll_argument a_bool  = {{ .type = {{ .data = AIN_BOOL }} }};
    struct ain_hll_function f0 = {{ .nr_arguments = 0, .arguments = NULL }};
    struct ain_hll_function f1f = {{ .nr_arguments = 1, .arguments = &a_float }};
    struct ain_hll_function f1b = {{ .nr_arguments = 1, .arguments = &a_bool }};

    assert(DrawMovie3_ResolveUpdateVolume(&f0)  == (void*)DrawMovie2_UpdateVolume);
    assert(DrawMovie3_ResolveUpdateVolume(&f1f) == (void*)DrawMovie3_UpdateVolume_float);
    assert(DrawMovie3_ResolveUpdateVolume(&f1b) == (void*)DrawMovie3_UpdateVolume);

    /* oyakorankan has BOTH oyakorankan structs and haniwapetit globals */
    struct ain oy = {{
        .version = 6,
        .structs = {{ "StatusHeroineInfomation", "HeroineMapIcon", NULL, NULL }},
        .globals = {{ "g_cScenarioDebug", "g_nMSG_Mode", "g_nMSG_W", NULL }},
    }};
    struct ain *ain = &oy;
    bool game_oyakorankan = false, game_haniwapetit = false;
    {oy_stmt}
    {hp_stmt}
    assert(game_oyakorankan == true);
    assert(game_haniwapetit == false);

    /* haniwapetit does NOT have oyakorankan structs */
    struct ain hp = {{
        .version = 6,
        .structs = {{ "CASBackSceneView", NULL, NULL, NULL }},
        .globals = {{ "g_cScenarioDebug", "g_nMSG_Mode", "g_nMSG_W", NULL }},
    }};
    ain = &hp;
    {oy_stmt}
    {hp_stmt}
    assert(game_oyakorankan == false);
    assert(game_haniwapetit == true);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_7_drawgraph_font_name_roundtrip(self) -> None:
        """P1 #7: DrawGraph.GetFontName returns non-empty font name that round-trips cleanly."""
        set_face_fn = extract_function("src/text.c", "gfx_set_font_face")
        set_name_fn = extract_function("src/text.c", "gfx_set_font_name")
        get_name_fn = extract_function("src/text.c", "gfx_get_font_name")
        dg_set_fn = extract_function("src/hll/DrawGraph.c", "DrawGraph_SetFontName")
        dg_get_fn = extract_function("src/hll/DrawGraph.c", "DrawGraph_GetFontName")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

enum font_face {{ FONT_GOTHIC = 0, FONT_MINCHO = 1 }};
struct string {{ int size; char text[128]; }};
static struct {{ enum font_face face; char name[128]; }} font_metrics = {{ .face = FONT_GOTHIC }};
static bool sys4_text_is_gbk = false;
static int warnings = 0;
#define WARNING(...) do {{ warnings++; }} while (0)
static const char *display_sjis0(const char *s) __attribute__((unused));
static const char *display_sjis0(const char *s) {{ return s ? s : ""; }}
static struct string *cstr_to_string(const char *s) {{
    struct string *st = calloc(1, sizeof(*st));
    snprintf(st->text, sizeof(st->text), "%s", s);
    st->size = (int)strlen(st->text);
    return st;
}}

{set_face_fn}
{set_name_fn}
{get_name_fn}
{dg_set_fn}
{dg_get_fn}

int main(void) {{
    /* Default returns SJIS MS Gothic and round-trips with 0 warnings */
    struct string *s0 = DrawGraph_GetFontName();
    assert(s0->size > 0);
    DrawGraph_SetFontName(s0);
    assert(warnings == 0 && font_metrics.face == FONT_GOTHIC);
    free(s0);

    /* Switching via gfx_set_font_face updates default returned name to MS Mincho */
    gfx_set_font_face(FONT_MINCHO);
    struct string *s1 = DrawGraph_GetFontName();
    assert(s1->size > 0);
    DrawGraph_SetFontName(s1);
    assert(warnings == 0 && font_metrics.face == FONT_MINCHO);
    free(s1);

    /* Explicit ASCII name round-trip */
    struct string *ms_gothic = cstr_to_string("MS Gothic");
    DrawGraph_SetFontName(ms_gothic);
    struct string *s2 = DrawGraph_GetFontName();
    assert(strcmp(s2->text, "MS Gothic") == 0 && font_metrics.face == FONT_GOTHIC && warnings == 0);
    free(ms_gothic);
    free(s2);

    /* Unhandled font warns and preserves previous valid name */
    struct string *bogus = cstr_to_string("NonExistentFont123");
    DrawGraph_SetFontName(bogus);
    assert(warnings == 1);
    struct string *s3 = DrawGraph_GetFontName();
    assert(strcmp(s3->text, "MS Gothic") == 0);
    free(bogus);
    free(s3);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_8_stoat_view_offset_and_multisprite_rebuild(self) -> None:
        """P1 #8: StoatSpriteEngine.VIEW_SetOffsetPos & MultiSprite_Rebuild work cleanly."""
        view_fn = extract_function("src/hll/StoatSpriteEngine.c", "StoatSpriteEngine_VIEW_SetOffsetPos")
        update_pos_fn = extract_function("src/hll/StoatSpriteEngine.c", "multisprite_update_pos")
        update_fn = extract_function("src/hll/StoatSpriteEngine.c", "multisprite_update")
        rebuild_fn = extract_function("src/hll/StoatSpriteEngine.c", "StoatSpriteEngine_MultiSprite_Rebuild")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct {{ int x, y; }} Point;
struct sact_sprite {{ int z, alpha, cg_loaded, dirty, x, y, w, h, cleared; }};
struct multisprite {{
    int type, no, z;
    Point pos;
    int origin_mode, alpha, cg;
    bool cg_dirty;
    struct sact_sprite sp;
}};
struct sp_table {{ struct multisprite **sprites; int nr_sprites; }};
#define NR_SP_TYPES 8
static struct sp_table sp_types[NR_SP_TYPES];

static int last_off_x = 0, last_off_y = 0, scene_dirty_calls = 0;
static void gfx_set_view_offset(int x, int y) {{ last_off_x = x; last_off_y = y; }}
static void scene_dirty(void) {{ scene_dirty_calls++; }}
static int sprite_get_width(struct sact_sprite *s) {{ return s->w; }}
static int sprite_get_height(struct sact_sprite *s) {{ return s->h; }}
static void sprite_set_pos(struct sact_sprite *s, int x, int y) {{ s->x = x; s->y = y; }}
static void sprite_set_z(struct sact_sprite *s, int z) {{ s->z = z; }}
static void sprite_set_blend_rate(struct sact_sprite *s, int a) {{ s->alpha = a; }}
static void sprite_set_cg_from_asset(struct sact_sprite *s, int cg) {{ s->cg_loaded = cg; s->w = 100; s->h = 80; }}
static void sprite_init_color(struct sact_sprite *s, int w, int h, int r, int g, int b, int a) {{ (void)w;(void)h;(void)r;(void)g;(void)b;(void)a; s->cleared++; }}
static void sprite_dirty(struct sact_sprite *s) {{ s->dirty++; }}

{view_fn}
{update_pos_fn}
{update_fn}
{rebuild_fn}

int main(void) {{
    StoatSpriteEngine_VIEW_SetOffsetPos(15, -20);
    assert(last_off_x == 15 && last_off_y == -20 && scene_dirty_calls == 1);

    struct multisprite ms0 = {{ .type = 0, .no = 0, .z = 50, .pos = {{ 100, 200 }}, .origin_mode = 5, .alpha = 180, .cg = 42, .cg_dirty = false }};
    struct multisprite ms5 = {{ .type = 5, .no = 0, .z = 60, .pos = {{ 10, 20 }}, .origin_mode = 1, .alpha = 255, .cg = 1, .cg_dirty = false, .sp = {{ .w = 40, .h = 16 }} }};
    struct multisprite *arr0[1] = {{ &ms0 }};
    struct multisprite *arr5[1] = {{ &ms5 }};
    sp_types[0].sprites = arr0; sp_types[0].nr_sprites = 1;
    sp_types[5].sprites = arr5; sp_types[5].nr_sprites = 1;

    StoatSpriteEngine_MultiSprite_Rebuild();
    assert(ms0.sp.cg_loaded == 42);
    assert(ms0.sp.z == 50 && ms0.sp.alpha == 180);
    assert(ms0.sp.x == 50 && ms0.sp.y == 160); /* origin_mode 5: center */
    assert(ms0.sp.dirty >= 1);
    /* type 5 text sprite must NOT be cleared or overwritten by CG load */
    assert(ms5.sp.cg_loaded == 0 && ms5.sp.cleared == 0);
    assert(ms5.sp.z == 60 && ms5.sp.x == 10 && ms5.sp.y == 20 && ms5.sp.dirty >= 1);
    assert(scene_dirty_calls == 2);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_9_10_11_reign_effect_range_flat_getters_and_render_suspend(self) -> None:
        """P1 #9/#10/#11: RE_effect_get_frame_range s3de support, non-destructive FLAT getters, TextBox render suspend."""
        re_fn = extract_function("src/3d/reign.c", "RE_effect_get_frame_range")
        is_end_fn = extract_function("src/parts/flat.c", "PE_IsPartsFlatEnd")
        cur_fn = extract_function("src/parts/flat.c", "PE_GetPartsFlatCurrentFrameNumber")
        end_fn = extract_function("src/parts/flat.c", "PE_GetPartsFlatEndFrame")
        rate_fn = extract_function("src/parts/flat.c", "PE_GetFlatFPSRate")
        fps_fn = extract_function("src/parts/flat.c", "PE_GetFlatFPS")

        # #11: verify parts/render.c wraps lazy text box build with suspend/resume
        render_src = (ROOT / "src/parts/render.c").read_text(encoding="utf-8").replace("\r\n", "\n")
        tb_idx = render_src.index("parts_text_box_set_display(parts, NULL)")
        tb_window = render_src[tb_idx - 120 : tb_idx + 120]
        self.assertIn("parts_render_pass_suspend()", tb_window)
        self.assertIn("parts_render_pass_resume(", tb_window)

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>

struct motion {{ int frame_begin, frame_end; }};
struct RE_instance {{ void *effect; void *s3de_effect; struct motion *motion; }};
{re_fn}

enum parts_type {{ PARTS_UNINITIALIZED = 0, PARTS_CG = 1, PARTS_FLAT = 7 }};
struct flat_hdr {{ int fps; }};
struct flat {{ struct flat_hdr hdr; }};
struct flat_layer_state {{ int current_frame; bool has_looped; }};
struct parts_flat {{
    struct flat *flat;
    struct flat_layer_state *root_state;
    int end_frame;
    int pending_seek_delta;
    float fps_rate;
}};
struct parts_state {{ enum parts_type type; struct parts_flat flat; }};
struct parts {{ struct parts_state states[3]; }};

static bool game_ixseal = false;
static struct parts p_cg = {{ .states = {{ [0] = {{ .type = PARTS_CG }} }} }};
static struct flat g_flat = {{ .hdr = {{ .fps = 30 }} }};
static struct flat_layer_state g_root = {{ .current_frame = 12, .has_looped = false }};
static struct parts p_flat = {{ .states = {{ [0] = {{
    .type = PARTS_FLAT,
    .flat = {{ .flat = &g_flat, .root_state = &g_root, .end_frame = 60, .pending_seek_delta = 3, .fps_rate = 1.5f }}
}} }} }};

static bool parts_state_valid(int s) {{ return s >= 0 && s < 3; }}
static struct parts *parts_try_get(int no) {{
    if (no == 1) return &p_cg;
    if (no == 2) return &p_flat;
    return NULL;
}}

{is_end_fn}
{cur_fn}
{end_fn}
{rate_fn}
{fps_fn}

int main(void) {{
    /* #9: s3de_effect without legacy effect */
    struct motion m = {{ .frame_begin = 5, .frame_end = 90 }};
    int dummy_s3de = 1;
    struct RE_instance inst = {{ .effect = NULL, .s3de_effect = &dummy_s3de, .motion = &m }};
    int b = -1, e = -1;
    assert(RE_effect_get_frame_range(&inst, &b, &e) == true);
    assert(b == 5 && e == 90);
    /* NULL out-pointers guarded */
    assert(RE_effect_get_frame_range(&inst, NULL, NULL) == true);
    inst.s3de_effect = NULL;
    assert(RE_effect_get_frame_range(&inst, &b, &e) == false);

    /* #10: Non-FLAT part (PARTS_CG) and nonexistent part must NOT be wiped or created */
    assert(PE_IsPartsFlatEnd(1, 1) == true);
    assert(PE_GetPartsFlatCurrentFrameNumber(1, 1) == 0);
    assert(PE_GetPartsFlatEndFrame(1, 1) == -1);
    assert(PE_GetFlatFPSRate(1, 1) == 1.0f);
    assert(PE_GetFlatFPS(1, 1) == 0);
    assert(p_cg.states[0].type == PARTS_CG);

    assert(PE_IsPartsFlatEnd(999, 1) == true);
    assert(PE_GetPartsFlatCurrentFrameNumber(999, 1) == 0);
    assert(PE_GetPartsFlatEndFrame(999, 1) == -1);
    assert(PE_GetFlatFPSRate(999, 1) == 1.0f);
    assert(PE_GetFlatFPS(999, 1) == 0);

    /* Real FLAT part returns actual values */
    assert(PE_IsPartsFlatEnd(2, 1) == false);
    assert(PE_GetPartsFlatCurrentFrameNumber(2, 1) == 15);
    assert(PE_GetPartsFlatEndFrame(2, 1) == 60);
    assert(PE_GetFlatFPSRate(2, 1) == 1.5f);
    assert(PE_GetFlatFPS(2, 1) == 30);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_12_mainex_v12_pre_v11_array_types(self) -> None:
        """P1 #12: MainEXFile_v12 mainex_save & mainex_format_names use alloc_array so pre-v11 gets legacy array pages."""
        save_fn = extract_function("src/hll/MainEXFile_v12.c", "mainex_save")
        fmt_fn = extract_function("src/hll/MainEXFile_v12.c", "mainex_format_names")
        self.assertIn("alloc_array(1, &dim, AIN_ARRAY_INT, -1, false)", save_fn)
        self.assertIn("alloc_array(1, &dim, AIN_ARRAY_STRING, -1, false)", fmt_fn)
        self.assertNotIn("v12_array_new", save_fn)
        self.assertNotIn("v12_array_new", fmt_fn)

    def test_p1_13_vm_delegate_empty_string_reentrant_multicast_and_string_guards(self) -> None:
        """P1 #13: Empty AIN_STRING delegate return, re-entrant multicast cursor stack, and VM string opcode guards."""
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
        vm_source = (ROOT / "src/vm.c").read_text(encoding="utf-8")
        resumed_frame = vm_source[vm_source.index("struct resumed_dg_frame {"):]
        resumed_frame = resumed_frame[:resumed_frame.index("};") + 2]
        dg_on_remove_fn = extract_function("src/vm.c", "vm_delegate_on_remove")
        dg_push_fn = extract_function("src/vm.c", "dg_call_stack_push")
        dg_sync_fn = extract_function("src/vm.c", "dg_call_sync_page")
        dg_call_fn = extract_function("src/vm.c", "delegate_call")

        dg_callbegin_case = extract_case_block("src/vm.c", "DG_CALLBEGIN")
        s_plusa_case = extract_case_block("src/vm.c", "S_PLUSA2")
        s_pushback2_case = extract_case_block("src/vm.c", "S_PUSHBACK2")
        s_popback2_case = extract_case_block("src/vm.c", "S_POPBACK2")
        s_erase2_case = extract_case_block("src/vm.c", "S_ERASE2")
        s_mod_case = extract_case_block("src/vm.c", "S_MOD")
        stoi_case = extract_case_block("src/vm.c", "STOI")
        c_assign_case = extract_case_block("src/vm.c", "C_ASSIGN")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define unlikely(x) (x)
enum ain_data_type {{
    AIN_VOID = 0, AIN_INT = 10, AIN_FLOAT = 11, AIN_STRING = 12, AIN_STRUCT = 13,
    AIN_ARRAY_INT = 14, AIN_REF_INT = 18, AIN_REF_FLOAT = 19, AIN_FUNC_TYPE = 27,
    AIN_REF_FUNC_TYPE = 31, AIN_BOOL = 47, AIN_REF_BOOL = 51,
    AIN_LONG_INT = 55, AIN_REF_LONG_INT = 59, AIN_DELEGATE = 63, AIN_ARRAY = 79, AIN_WRAP = 82,
    AIN_OPTION = 86, AIN_REF_OPTION = 87, AIN_IFACE = 89, AIN_ENUM2 = 91,
    AIN_ENUM = 92, AIN_REF_ENUM = 93, AIN_IFACE_WRAP = 100,
}};
#define AIN_ARRAY_TYPE AIN_ARRAY_INT
#define AIN_REF_TYPE AIN_REF_INT

struct ain_type {{ enum ain_data_type data; int32_t struc; int32_t rank; struct ain_type *array_type; }};
struct ain_variable {{ const char *name; struct ain_type type; }};
struct ain_function {{ uint32_t address; const char *name; struct ain_type return_type; int32_t nr_args; int32_t nr_vars; struct ain_variable *vars; }};
struct ain_function_type {{ const char *name; struct ain_type return_type; int32_t nr_arguments; int32_t nr_variables; struct ain_variable *variables; }};
struct ain {{ int version; int nr_functions; struct ain_function *functions; int nr_delegates; struct ain_function_type *delegates; }};
union vm_value {{ int32_t i; float f; }};
static inline union vm_value _vm_id(union vm_value v) {{ return v; }}
static inline union vm_value vm_int(int32_t v) {{ return (union vm_value){{ .i = v }}; }}
static inline union vm_value vm_bool(bool b) {{ return (union vm_value){{ .i = !!b }}; }}
#define vm_value_cast(v) _Generic((v), union vm_value: _vm_id, int32_t: vm_int, bool: vm_bool)(v)

enum page_type {{ GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE, DELEGATE_PAGE }};
struct page {{
    enum page_type type;
    union {{ int index; enum ain_data_type a_type; }};
    union {{
        struct {{ int struct_ptr; int parent_page; }} local;
        struct {{ int cursor; int end; }} delegate;
    }};
    int nr_vars;
    union vm_value values[];
}};
struct string {{ int ref; int size; char text[64]; }};
enum vm_pointer_type {{ VM_PAGE, VM_STRING }};
struct vm_pointer {{ int ref; uint32_t seq; enum vm_pointer_type type; union {{ struct page *page; struct string *s; }}; }};
struct function_call {{ int32_t fno; uint32_t return_address; int32_t page_slot; int32_t struct_page; }};
struct dg_call_frame {{ int dg_slot; int cursor; int end; int32_t call_depth; int32_t dg_sp; }};

static struct ain *ain;
static struct vm_pointer heap[256];
static size_t heap_size = 256;
static uint32_t next_seq = 1;
static union vm_value stack[512];
static int32_t stack_ptr = 0;
static struct function_call call_stack[64];
static int32_t call_stack_ptr = 0;
static size_t instr_ptr = 0;
static bool dg_callbegin_pending = false;
static struct dg_call_frame *dg_call_stack = NULL;
static int dg_call_stack_ptr = 0, dg_call_stack_cap = 0;
{resumed_frame}
static struct resumed_dg_frame *resumed_dg_stack = NULL;
static int resumed_dg_stack_ptr = 0;
static unsigned int invalid_var_warn_count = 0;
#define INVALID_VAR_WARN_LIMIT 64
#define WARNING(...) do {{}} while (0)
#define VM_ERROR(...) do {{ abort(); }} while (0)
static void *xrealloc(void *p, size_t n) {{ void *r = realloc(p, n); assert(r); return r; }}

static struct string EMPTY_STRING = {{ .ref = 1000, .size = 0, .text = "" }};
static struct string *string_ref(struct string *s) {{ s->ref++; return s; }}
static struct string *string_dup(struct string *s) {{
    struct string *c = calloc(1, sizeof(*c)); *c = *s; c->ref = 1; return c;
}}
static void free_string(struct string *s) {{ if (s && s != &EMPTY_STRING && --s->ref <= 0) free(s); }}
static void string_append(struct string **dst, struct string *src) {{
    size_t dlen = strlen((*dst)->text), slen = strlen(src->text);
    if (dlen + slen < sizeof((*dst)->text)) {{
        memcpy((*dst)->text + dlen, src->text, slen + 1);
        (*dst)->size = (int)(dlen + slen);
    }}
}}
static void string_push_back(struct string **dst, int c) {{ (void)dst;(void)c; }}
static void string_pop_back(struct string **dst) {{ (void)dst; }}
static void string_erase(struct string **dst, int i) {{ (void)dst;(void)i; }}
static struct string *string_format(struct string *fmt, union vm_value v, int t) {{ (void)v;(void)t; return string_dup(fmt); }}
static int string_to_integer(struct string *s) {{ return atoi(s->text); }}
static void string_set_char(struct string **dst, int i, int c) {{ (void)dst;(void)i;(void)c; }}

static inline void stack_push_value(union vm_value v) {{ stack[stack_ptr++] = v; }}
#define stack_push(v) stack_push_value(vm_value_cast(v))
static union vm_value stack_pop(void) {{ assert(stack_ptr > 0); return stack[--stack_ptr]; }}
static union vm_value stack_peek(int n) {{ return stack[stack_ptr - (1 + n)]; }}
static int heap_alloc_slot(enum vm_pointer_type t) {{
    for (size_t i = 1; i < heap_size; i++) if (heap[i].ref == 0) {{ heap[i].ref = 1; heap[i].seq = next_seq++; heap[i].type = t; return (int)i; }}
    abort();
}}
static int heap_alloc_string(struct string *s) {{ int sl = heap_alloc_slot(VM_STRING); heap[sl].s = s; return sl; }}
static int heap_alloc_page(struct page *p) {{ int sl = heap_alloc_slot(VM_PAGE); heap[sl].page = p; return sl; }}
static void stack_push_string(struct string *s) {{ stack_push((int32_t)heap_alloc_string(s)); }}
static bool string_index_valid(int i) {{ return i >= 0 && (size_t)i < heap_size && heap[i].ref > 0 && heap[i].type == VM_STRING && heap[i].s != NULL; }}
static struct string *heap_get_string(int i) {{ return string_index_valid(i) ? heap[i].s : &EMPTY_STRING; }}
static int32_t heap_get_seq(int i) {{ return (i >= 0 && (size_t)i < heap_size && heap[i].ref > 0) ? (int32_t)heap[i].seq : 0; }}
static void heap_unref(int i) {{ if (i >= 0 && (size_t)i < heap_size && heap[i].ref > 0) heap[i].ref--; }}
static void exit_unref(int i) {{ heap_unref(i); }}
static struct page *alloc_page(enum page_type t, int idx, int n) {{
    struct page *p = calloc(1, sizeof(*p) + sizeof(union vm_value) * (size_t)(n ? n : 1));
    p->type = t; p->index = idx; p->nr_vars = n; return p;
}}
static int elem_value_copy(union vm_value *d, const union vm_value *s, const struct ain_type *t) {{ (void)t; d[0] = s[0]; return 1; }}
static void set_struct_page(int sl) {{ call_stack[call_stack_ptr - 1].struct_page = sl; }}
static int _function_call(int fno, int ret_addr, int env) {{
    (void)env;
    int sl = heap_alloc_page(alloc_page(LOCAL_PAGE, fno, 2));
    call_stack[call_stack_ptr++] = (struct function_call){{ .fno = fno, .return_address = (uint32_t)ret_addr, .page_slot = sl, .struct_page = -1 }};
    instr_ptr = (size_t)fno * 100;
    return sl;
}}
static int instruction_width(int op) {{ (void)op; return 10; }}
static int32_t cur_arg0 = 0;
static int32_t get_argument(int n) {{ (void)n; return cur_arg0; }}
enum {{ DG_CALL = 1, DG_CALLBEGIN, S_PLUSA2, S_PUSHBACK2, S_POPBACK2, S_ERASE2, S_MOD, STOI, C_ASSIGN }};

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
{dg_on_remove_fn}
{dg_remove_fn}
{dg_numof_fn}
{dg_get_fn}
{null_handle_fn}
{dg_ret_width_fn}
{dg_slot_valid_fn}
{dg_push_fn}
{dg_sync_fn}
{dg_call_fn}

static void run_op(int op, int32_t a0) {{
    cur_arg0 = a0;
    switch (op) {{
    {dg_callbegin_case}
    {s_plusa_case}
    {s_pushback2_case}
    {s_popback2_case}
    {s_erase2_case}
    {s_mod_case}
    {stoi_case}
    {c_assign_case}
    default: abort();
    }}
}}

int main(void) {{
    static struct ain_variable arg_int[1] = {{ {{ .name = "x", .type = {{ .data = AIN_INT, .struc = -1 }} }} }};
    static struct ain_function_type delegates[2] = {{
        [0] = {{ .name = "DG_Str",  .return_type = {{ .data = AIN_STRING, .struc = -1 }}, .nr_arguments = 0, .nr_variables = 0 }},
        [1] = {{ .name = "DG_Void", .return_type = {{ .data = AIN_VOID,   .struc = -1 }}, .nr_arguments = 1, .nr_variables = 1, .variables = arg_int }},
    }};
    static struct ain test_ain = {{ .version = 6, .nr_delegates = 2, .delegates = delegates }};
    ain = &test_ain;

    /* 1. Empty delegate returning AIN_STRING must return valid empty string slot (> 0), NOT -1 */
    int empty_dg = heap_alloc_page(alloc_page(DELEGATE_PAGE, 0, 0));
    stack_push((int32_t)empty_dg);
    run_op(DG_CALLBEGIN, 0);
    delegate_call(0, 999);
    assert(instr_ptr == 999);
    int ret_str = stack_pop().i;
    assert(string_index_valid(ret_str) && heap[ret_str].s->size == 0);
    assert(stack_ptr == 0);

    /* 2. Re-entrant multicast delegate: D = [fn1, fn2], fn1 invokes D recursively once -> must run [outer1, inner1, inner2, outer2]! */
    int obj = heap_alloc_page(alloc_page(STRUCT_PAGE, 0, 1));
    struct page *dg = alloc_page(DELEGATE_PAGE, 0, 6);
    dg->values[0].i = obj; dg->values[1].i = 1; dg->values[2].i = heap_get_seq(obj);
    dg->values[3].i = obj; dg->values[4].i = 2; dg->values[5].i = heap_get_seq(obj);
    int dslot = heap_alloc_page(dg);

    int log[8], log_n = 0;
    /* Outer call */
    stack_push((int32_t)dslot); stack_push((int32_t)10);
    run_op(DG_CALLBEGIN, 1);
    delegate_call(1, 777);
    assert(call_stack_ptr == 1 && call_stack[0].fno == 1);
    log[log_n++] = 101; /* outer fn1 */

    /* Inside outer fn1, invoke SAME delegate dslot recursively! */
    stack_push((int32_t)dslot); stack_push((int32_t)20);
    run_op(DG_CALLBEGIN, 1);
    delegate_call(1, 888);
    assert(call_stack_ptr == 2 && call_stack[1].fno == 1);
    log[log_n++] = 201; /* inner fn1 */
    call_stack_ptr--; /* inner fn1 returns */
    delegate_call(1, 888);
    assert(call_stack_ptr == 2 && call_stack[1].fno == 2);
    log[log_n++] = 202; /* inner fn2 */
    call_stack_ptr--; /* inner fn2 returns */
    delegate_call(1, 888);
    assert(instr_ptr == 888 && call_stack_ptr == 1); /* inner finished cleanly */

    /* Outer fn1 returns -> outer MUST STILL invoke fn2! */
    call_stack_ptr--;
    delegate_call(1, 777);
    assert(call_stack_ptr == 1 && call_stack[0].fno == 2);
    log[log_n++] = 102; /* outer fn2 */
    call_stack_ptr--;
    delegate_call(1, 777);
    assert(instr_ptr == 777 && call_stack_ptr == 0 && dg_call_stack_ptr == 0 && stack_ptr == 0);
    assert(log_n == 4 && log[0] == 101 && log[1] == 201 && log[2] == 202 && log[3] == 102);

    /* 3. Invalid string slot (-1) guards across all 7 string opcodes */
    stack_push((int32_t)-1); stack_push((int32_t)-1);
    run_op(S_PLUSA2, 0);
    int r_sp = stack_pop().i;
    assert(string_index_valid(r_sp) && stack_ptr == 0);

    stack_push((int32_t)-1); stack_push((int32_t)'A');
    run_op(S_PUSHBACK2, 0);
    assert(stack_ptr == 0);

    stack_push((int32_t)-1);
    run_op(S_POPBACK2, 0);
    assert(stack_ptr == 0);

    stack_push((int32_t)-1); stack_push((int32_t)0); stack_push((int32_t)0);
    run_op(S_ERASE2, 0);
    assert(stack_ptr == 0);

    stack_push((int32_t)-1); stack_push((int32_t)42); stack_push((int32_t)AIN_INT);
    run_op(S_MOD, 0);
    assert(string_index_valid(stack_pop().i) && stack_ptr == 0);

    stack_push((int32_t)-1);
    run_op(STOI, 0);
    assert(stack_pop().i == 0 && stack_ptr == 0);

    stack_push((int32_t)-1); stack_push((int32_t)0); stack_push((int32_t)'X');
    run_op(C_ASSIGN, 0);
    assert(stack_pop().i == 'X' && stack_ptr == 0);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_14_reentrant_destructor_array_erase_popback_realloc(self) -> None:
        """P1 #14: Legacy array_erase/array_popback/realloc_array commit shrunk page BEFORE destructors run."""
        realloc_impl = extract_function("src/page.c", "realloc_array_impl")
        realloc_fn = extract_function("src/page.c", "realloc_array")
        realloc_slot = extract_function("src/page.c", "realloc_array_in_slot")
        pop_fn = extract_function("src/page.c", "array_popback")
        pop_slot = extract_function("src/page.c", "array_popback_in_slot")
        erase_impl = extract_function("src/page.c", "array_erase_impl")
        erase_fn = extract_function("src/page.c", "array_erase")
        erase_slot = extract_function("src/page.c", "array_erase_in_slot")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
enum ain_data_type {{ AIN_VOID = 0, AIN_INT = 10, AIN_STRUCT = 13, AIN_ARRAY_STRUCT = 17, AIN_ARRAY = 79 }};
struct ain_type {{ enum ain_data_type data; int32_t struc; int32_t rank; struct ain_type *array_type; }};
struct ain {{ int version; }};
union vm_value {{ int32_t i; float f; }};
enum page_type {{ ARRAY_PAGE = 3, STRUCT_PAGE = 2 }};
struct page {{
    enum page_type type;
    union {{ int index; enum ain_data_type a_type; }};
    struct {{ int struct_type; int rank; struct ain_type element_type; }} array;
    int nr_vars;
    int capacity;
    union vm_value values[];
}};
struct vm_pointer {{ int ref; struct page *page; }};
enum vm_pointer_type {{ VM_PAGE }};

static struct ain g_ain = {{ .version = 6 }};
static struct ain *ain = &g_ain;
static struct vm_pointer heap[64];
static void *xmalloc(size_t n) {{ void *p = malloc(n ? n : 1); assert(p); return p; }}
static void *xrealloc(void *p, size_t n) {{ void *r = realloc(p, n ? n : 1); assert(r); return r; }}
#define VM_ERROR(...) do {{ abort(); }} while (0)
static bool page_index_valid(int s) {{ return s > 0 && s < 64 && heap[s].ref > 0; }}
static void heap_set_page(int s, struct page *p) {{ heap[s].page = p; }}
static void heap_ref(int s) {{ assert(page_index_valid(s)); heap[s].ref++; }}
static void heap_unref(int s) {{ assert(page_index_valid(s)); heap[s].ref--; if (heap[s].ref == 0 && heap[s].page) {{ free(heap[s].page); heap[s].page = NULL; }} }}
static int heap_alloc_slot(enum vm_pointer_type t) {{ (void)t; for (int i = 1; i < 64; i++) if (!heap[i].ref) {{ heap[i].ref = 1; return i; }} abort(); }}
static struct page *alloc_page(enum page_type t, int idx, int n) {{
    struct page *p = calloc(1, sizeof(*p) + sizeof(union vm_value) * (size_t)(n ? n : 1));
    p->type = t; p->index = idx; p->nr_vars = p->capacity = n; return p;
}}
static void free_page(struct page *p) {{ free(p); }}
static void delete_page_vars(struct page *p) {{ (void)p; }}
static int ain_type_slot_width(const struct ain_type *t) {{ (void)t; return 1; }}
static enum ain_data_type array_type(enum ain_data_type t) {{ return t == AIN_ARRAY_STRUCT ? AIN_STRUCT : AIN_INT; }}
static enum ain_data_type variable_type(struct page *p, int i, int *st, int *rk) {{ (void)i;(void)st;(void)rk; return array_type(p->a_type); }}
static bool array_index_ok(struct page *p, int i) {{ return i >= 0 && i < p->nr_vars; }}
static union vm_value variable_initval(enum ain_data_type t) {{ (void)t; return (union vm_value){{ .i = -1 }}; }}
static int ctor_calls = 0;
static int ctor_slots[16];
static int active_array_slot = -1;
static int dtor_mode = 0;
static int dtor_observed_len = -1;
static int dtor_calls = 0;
static int alloc_struct(int st) {{
    int s = heap_alloc_slot(VM_PAGE);
    heap_set_page(s, alloc_page(STRUCT_PAGE, st, 1));
    return s;
}}
static void init_struct(int st, int sl) {{
    assert(page_index_valid(sl));
    assert(heap[sl].page && heap[sl].page->type == STRUCT_PAGE && heap[sl].page->index == st);
    if (ctor_calls < 16) ctor_slots[ctor_calls] = sl;
    ctor_calls++;
}}
static void variable_init_typed(union vm_value *v, const struct ain_type *t, bool alloc_s, bool init_s) {{
    if (t->data == AIN_STRUCT) {{
        if (alloc_s) {{
            v->i = alloc_struct(t->struc);
            if (init_s) init_struct(t->struc, v->i);
        }} else {{
            v->i = -1;
        }}
    }} else {{
        v->i = 0;
    }}
}}
extern void realloc_array_in_slot(int slot, int rank, union vm_value *dims, enum ain_data_type dt, int st, bool init);
static void page_var_fini(struct page *p, int i, bool d) {{
    if (!d) return;
    if (dtor_mode == 4 && p->a_type == AIN_ARRAY && p->values[i].i == 502) {{
        /* Re-entrantly shrink the SAME typed AIN_ARRAY from 2 -> 1 inside removed element's dtor! */
        dtor_calls++;
        union vm_value d1 = {{ .i = 1 }};
        realloc_array_in_slot(active_array_slot, 1, &d1, AIN_ARRAY, 0, true);
    }}
}}
static struct page *alloc_array(int r, union vm_value *d, enum ain_data_type dt, int st, bool init) {{
    (void)r;(void)init;
    struct page *p = alloc_page(ARRAY_PAGE, dt, d->i);
    p->array.rank = 1; p->array.struct_type = st;
    return p;
}}

/* Re-entrant destructor simulation */

static void array_erase_in_slot(int slot, int i, bool *success);
static void variable_fini(union vm_value v, enum ain_data_type type, bool call_dtor) {{
    (void)type;
    if (!call_dtor) return;
    dtor_calls++;
    struct page *cur = heap[active_array_slot].page;
    dtor_observed_len = cur ? cur->nr_vars : 0;
    if (dtor_mode == 1 && v.i == 200) {{
        /* Re-entrantly erase element 0 from the SAME array while erasing element 1! */
        bool ok2 = false;
        array_erase_in_slot(active_array_slot, 0, &ok2);
        assert(ok2);
    }} else if (dtor_mode == 2 && v.i == 300) {{
        /* While erasing the last element (slot became NULL), re-entrantly assign a fresh 1-elem array! */
        assert(heap[active_array_slot].page == NULL);
        struct page *fresh = alloc_page(ARRAY_PAGE, AIN_ARRAY_STRUCT, 1);
        fresh->array.rank = 1;
        fresh->values[0].i = 999;
        heap_set_page(active_array_slot, fresh);
    }} else if (dtor_mode == 3 && v.i == 403) {{
        /* While popping back from 4 -> 3, re-entrantly pop back again (3 -> 2)! */
        assert(dtor_observed_len == 3);
        union vm_value d2 = {{ .i = 2 }};
        extern void realloc_array_in_slot(int slot, int rank, union vm_value *dims, enum ain_data_type dt, int st, bool init);
        realloc_array_in_slot(active_array_slot, 1, &d2, AIN_ARRAY_STRUCT, 0, false);
    }}
}}

{realloc_impl}
{realloc_fn}
{realloc_slot}
{pop_fn}
{pop_slot}
{erase_impl}
{erase_fn}
{erase_slot}

int main(void) {{
    /* 1. Re-entrant erase during erase: [100, 200, 300], erase idx 1 (200) -> dtor erases idx 0 (100) -> leaves [300] */
    int sl = heap_alloc_slot(VM_PAGE);
    struct page *a = alloc_page(ARRAY_PAGE, AIN_ARRAY_STRUCT, 3);
    a->array.rank = 1;
    a->values[0].i = 100; a->values[1].i = 200; a->values[2].i = 300;
    heap_set_page(sl, a);
    active_array_slot = sl;
    dtor_mode = 1;
    bool ok = false;
    array_erase_in_slot(sl, 1, &ok);
    assert(ok);
    assert(heap[sl].page != NULL && heap[sl].page->nr_vars == 1 && heap[sl].page->values[0].i == 300);

    /* 2. Erase last element (300) -> dtor repopulates slot with [999] -> must NOT be clobbered to NULL! */
    dtor_mode = 2;
    ok = false;
    array_erase_in_slot(sl, 0, &ok);
    assert(ok);
    assert(heap[sl].page != NULL && heap[sl].page->nr_vars == 1 && heap[sl].page->values[0].i == 999);
    free_page(heap[sl].page);
    heap_set_page(sl, NULL);

    /* 3. Re-entrant shrink during popback: [400, 401, 402, 403] -> popback -> dtor sees len 3 and shrinks to 2 -> leaves [400, 401] */
    a = alloc_page(ARRAY_PAGE, AIN_ARRAY_STRUCT, 4);
    a->array.rank = 1;
    a->values[0].i = 400; a->values[1].i = 401; a->values[2].i = 402; a->values[3].i = 403;
    heap_set_page(sl, a);
    dtor_mode = 3;
    array_popback_in_slot(sl);
    assert(heap[sl].page != NULL && heap[sl].page->nr_vars == 2);
    assert(heap[sl].page->values[0].i == 400 && heap[sl].page->values[1].i == 401);
    free_page(heap[sl].page);
    heap_set_page(sl, NULL);

    /* 4. AIN v11+ typed AIN_ARRAY struct growth allocates & constructs every newly grown struct element */
    g_ain.version = 12;
    struct page *v12a = alloc_page(ARRAY_PAGE, AIN_ARRAY, 1);
    v12a->array.rank = 1;
    v12a->array.element_type.data = AIN_STRUCT;
    v12a->array.element_type.struc = 7;
    int existing_s = alloc_struct(7);
    v12a->values[0].i = existing_s;
    heap_set_page(sl, v12a);
    ctor_calls = 0;
    dtor_mode = 0;
    union vm_value d3 = {{ .i = 3 }};
    realloc_array_in_slot(sl, 1, &d3, AIN_ARRAY, 7, true);
    assert(heap[sl].page != NULL && heap[sl].page->nr_vars == 3);
    assert(heap[sl].page->values[0].i == existing_s);
    assert(page_index_valid(heap[sl].page->values[1].i));
    assert(page_index_valid(heap[sl].page->values[2].i));
    assert(heap[heap[sl].page->values[1].i].ref == 1);
    assert(heap[heap[sl].page->values[2].i].ref == 1);
    assert(ctor_calls == 2);
    assert(ctor_slots[0] == heap[sl].page->values[1].i && ctor_slots[1] == heap[sl].page->values[2].i);
    heap_unref(heap[sl].page->values[0].i);
    heap_unref(heap[sl].page->values[1].i);
    heap_unref(heap[sl].page->values[2].i);
    free_page(heap[sl].page);
    heap_set_page(sl, NULL);

    /* 5. AIN v11+ typed AIN_ARRAY shrink where removed element's dtor shrinks the same array again (no UAF on freed 2-elem page) */
    v12a = alloc_page(ARRAY_PAGE, AIN_ARRAY, 3);
    v12a->array.rank = 1;
    v12a->array.element_type.data = AIN_STRUCT;
    v12a->array.element_type.struc = 7;
    v12a->values[0].i = 500; v12a->values[1].i = 501; v12a->values[2].i = 502;
    heap_set_page(sl, v12a);
    dtor_mode = 4;
    dtor_calls = 0;
    union vm_value d2 = {{ .i = 2 }};
    realloc_array_in_slot(sl, 1, &d2, AIN_ARRAY, 7, true);
    assert(dtor_calls == 1);
    assert(heap[sl].page != NULL && heap[sl].page->nr_vars == 1 && heap[sl].page->values[0].i == 500);
    free_page(heap[sl].page);
    heap_set_page(sl, NULL);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_15_ffi_ref_functype_functype_and_long_int(self) -> None:
        """P1 #15: ffi.c handles AIN_REF_FUNC_TYPE, maps AIN_FUNC_TYPE to sint32, sign-extends AIN_LONG_INT, preserves AIN_BOOL."""
        ain_to_ffi_fn = extract_function("src/ffi.c", "ain_to_ffi_type")
        hll_call_fn = extract_function("src/ffi.c", "hll_call")
        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ffi.h>

#define unlikely(x) (x)
#define HLL_MAX_ARGS 64
enum ain_data_type {{
    AIN_VOID = 0, AIN_INT = 10, AIN_FLOAT = 11, AIN_STRING = 12, AIN_STRUCT = 13,
    AIN_ARRAY_INT = 14, AIN_REF_INT = 18, AIN_REF_FLOAT = 19, AIN_REF_STRING = 20,
    AIN_REF_STRUCT = 21, AIN_REF_ARRAY_INT = 22, AIN_IMAIN_SYSTEM = 26,
    AIN_FUNC_TYPE = 27, AIN_REF_FUNC_TYPE = 31, AIN_BOOL = 47, AIN_REF_BOOL = 51,
    AIN_LONG_INT = 55, AIN_REF_LONG_INT = 59, AIN_DELEGATE = 63, AIN_REF_DELEGATE = 67,
    AIN_ARRAY = 79, AIN_REF_ARRAY = 80, AIN_WRAP = 82, AIN_ENUM2 = 91, AIN_ENUM = 92, AIN_REF_ENUM = 93,
}};
#define AIN_ARRAY_TYPE AIN_ARRAY_INT
#define AIN_REF_ARRAY_TYPE AIN_REF_ARRAY_INT
#define AIN_REF_TYPE AIN_REF_INT: case AIN_REF_FLOAT: case AIN_REF_STRING: case AIN_REF_STRUCT: case AIN_REF_ARRAY_INT: case AIN_REF_FUNC_TYPE: case AIN_REF_BOOL: case AIN_REF_LONG_INT: case AIN_REF_DELEGATE: case AIN_REF_ARRAY: case AIN_REF_ENUM

struct ain_type {{ enum ain_data_type data; int32_t struc; struct ain_type *array_type; }};
struct ain_hll_argument {{ const char *name; struct ain_type type; }};
struct ain_hll_function {{ const char *name; struct ain_type return_type; int nr_arguments; struct ain_hll_argument *arguments; }};
struct ain_library {{ const char *name; int nr_functions; struct ain_hll_function *functions; }};
struct ain {{ int version; int nr_libraries; struct ain_library *libraries; }};
struct hll_function {{ void *fun; ffi_cif cif; unsigned int nr_args; ffi_type **args; ffi_type *return_type; bool warned_unimplemented; }};

union vm_value {{ int32_t i; float f; void *ref; }};
static inline union vm_value _vm_id(union vm_value v) {{ return v; }}
static inline union vm_value vm_int(int32_t v) {{ return (union vm_value){{ .i = v }}; }}
static inline union vm_value vm_bool(bool b) {{ return (union vm_value){{ .i = !!b }}; }}
#define vm_value_cast(v) _Generic((v), union vm_value: _vm_id, int32_t: vm_int, bool: vm_bool)(v)

struct page {{ int nr_vars; union vm_value values[]; }};
struct string {{ int ref; int size; char text[8]; }};
struct vm_pointer {{ int ref; union {{ struct page *page; struct string *s; }}; }};

static struct ain *ain;
static struct hll_function **libraries;
static int current_hll_libno = -1, current_hll_fno = -1;
static int last_hll_libno = -1, last_hll_fno = -1;
static struct vm_pointer heap[32];
static union vm_value stack[64];
static int32_t stack_ptr = 0;
static struct string EMPTY_STRING = {{ .ref = 100, .size = 0, .text = "" }};
#define WARNING(...) do {{}} while (0)
#define ERROR(...) do {{ abort(); }} while (0)
#define VM_ERROR(...) do {{ abort(); }} while (0)
static inline void stack_push_value(union vm_value v) {{ stack[stack_ptr++] = v; }}
#define stack_push(v) stack_push_value(vm_value_cast(v))
static bool page_index_valid(int i) {{ return i > 0 && i < 32 && heap[i].ref > 0 && heap[i].page != NULL; }}
static bool string_index_valid(int i) {{ return i > 0 && i < 32 && heap[i].ref > 0 && heap[i].s != NULL; }}
static int heap_alloc_slot(int t) {{ (void)t; for (int i = 1; i < 32; i++) if (!heap[i].ref) {{ heap[i].ref = 1; return i; }} abort(); }}
static int heap_alloc_page(struct page *p) {{ int sl = heap_alloc_slot(0); heap[sl].page = p; return sl; }}
static void heap_set_page(int sl, struct page *p) {{ heap[sl].page = p; }}
static struct string *string_ref(struct string *s) {{ s->ref++; return s; }}
static void free_string(struct string *s) {{ (void)s; }}
static void delete_page_vars(struct page *p) {{ (void)p; }}
static void free_page(struct page *p) {{ free(p); }}
static void variable_fini(union vm_value v, enum ain_data_type t, bool d) {{ (void)v;(void)t;(void)d; }}
static int alloc_struct(int st) {{ (void)st; return -1; }}
static struct page *v12_array_new(const struct ain_type *t, int n, bool c) {{ (void)t;(void)n;(void)c; return NULL; }}
enum {{ VM_STRING = 1 }};

{ain_to_ffi_fn}
{hll_call_fn}

static int32_t target_ft_and_ref_ft(int32_t ft_val, int32_t *ref_ft) {{
    assert(ft_val == 777);
    assert(*ref_ft == 111);
    *ref_ft = 222;
    return ft_val + 1;
}}

static int64_t target_long_int(int64_t x) {{
    assert(x == -42LL);
    return -12345LL;
}}

static bool target_bool_true(void) {{ return true; }}
static bool target_bool_false(void) {{ return false; }}

int main(void) {{
    assert(ain_to_ffi_type(AIN_FUNC_TYPE) == &ffi_type_sint32);
    assert(ain_to_ffi_type(AIN_REF_FUNC_TYPE) == &ffi_type_pointer);
    assert(ain_to_ffi_type(AIN_LONG_INT) == &ffi_type_sint64);

    static struct ain_hll_argument args0[2] = {{
        {{ "ft", {{ .data = AIN_FUNC_TYPE }} }},
        {{ "rft", {{ .data = AIN_REF_FUNC_TYPE }} }},
    }};
    static struct ain_hll_argument args1[1] = {{
        {{ "li", {{ .data = AIN_LONG_INT }} }},
    }};
    static struct ain_hll_function fns[4] = {{
        {{ "TestFT",   {{ .data = AIN_INT }},      2, args0 }},
        {{ "TestLong", {{ .data = AIN_LONG_INT }}, 1, args1 }},
        {{ "TestTrue", {{ .data = AIN_BOOL }},     0, NULL  }},
        {{ "TestFalse",{{ .data = AIN_BOOL }},     0, NULL  }},
    }};
    static struct ain_library libs[1] = {{ {{ "TestLib", 4, fns }} }};
    static struct ain test_ain = {{ .version = 6, .nr_libraries = 1, .libraries = libs }};
    ain = &test_ain;

    static struct hll_function hfns[4];
    static struct hll_function *lib_ptrs[1] = {{ hfns }};
    libraries = lib_ptrs;

    void *ptrs[4] = {{ (void*)target_ft_and_ref_ft, (void*)target_long_int, (void*)target_bool_true, (void*)target_bool_false }};
    for (int f = 0; f < 4; f++) {{
        hfns[f].fun = ptrs[f];
        hfns[f].nr_args = fns[f].nr_arguments;
        hfns[f].args = calloc(hfns[f].nr_args ? hfns[f].nr_args : 1, sizeof(ffi_type*));
        for (unsigned i = 0; i < hfns[f].nr_args; i++)
            hfns[f].args[i] = ain_to_ffi_type(fns[f].arguments[i].type.data);
        hfns[f].return_type = ain_to_ffi_type(fns[f].return_type.data);
        assert(ffi_prep_cif(&hfns[f].cif, FFI_DEFAULT_ABI, hfns[f].nr_args, hfns[f].return_type, hfns[f].args) == FFI_OK);
    }}

    /* 1. AIN_FUNC_TYPE (with dirty upper bytes) + AIN_REF_FUNC_TYPE (2-slot ref) */
    struct page *p = calloc(1, sizeof(*p) + sizeof(union vm_value) * 2);
    p->nr_vars = 2;
    p->values[1].i = 111;
    int pslot = heap_alloc_page(p);

    memset(&stack[0], 0xDE, sizeof(stack[0])); /* poison upper bytes! */
    stack[0].i = 777;
    stack[1].i = pslot;
    stack[2].i = 1;
    stack_ptr = 3;
    hll_call(0, 0);
    assert(stack_ptr == 1 && stack[0].i == 778);
    assert(p->values[1].i == 222);

    /* 2. AIN_LONG_INT sign-extension with dirty upper bytes */
    stack_ptr = 0;
    memset(&stack[0], 0xCA, sizeof(stack[0])); /* poison upper bytes! */
    stack[0].i = -42;
    stack_ptr = 1;
    hll_call(0, 1);
    assert(stack_ptr == 1 && stack[0].i == -12345);

    /* 3. AIN_BOOL returns */
    stack_ptr = 0;
    hll_call(0, 2);
    assert(stack_ptr == 1 && stack[0].i == 1);
    stack_ptr = 0;
    hll_call(0, 3);
    assert(stack_ptr == 1 && stack[0].i == 0);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src, extra_flags=["-lffi"]).strip(), "OK")

    def test_p1_16_sact2_main_surface_sp_no_and_delete_guard(self) -> None:
        """P1 #16: SACT2 main-surface sprite has sp->no == -1, avoids throwaway color texture, and SP_Delete(-1) is rejected."""
        alloc_fn = extract_function("src/hll/SACT2.c", "sact_alloc_sprite")
        free_fn = extract_function("src/hll/SACT2.c", "sact_free_sprite")
        try_get_fn = extract_function("src/hll/SACT2.c", "sact_try_get_sprite")
        init_fn = extract_function("src/hll/SACT2.c", "sact_init")
        del_fn = extract_function("src/hll/SACT2.c", "sact_SP_Delete")

        c_src = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define possibly_unused __attribute__((unused))
enum sprite_engine_type {{ UNINITIALIZED_SPRITE_ENGINE = 0, SACT2_SPRITE_ENGINE = 1, CHIPMUNK_SPRITE_ENGINE = 2 }};
typedef struct {{ int w, h, handle; }} Texture;
struct sact_sprite {{
    int no;
    struct {{ int w, h; }} rect;
    Texture texture;
    struct {{ int z2; bool has_pixel, has_alpha, show; }} sp;
}};

static enum sprite_engine_type engine_type = UNINITIALIZED_SPRITE_ENGINE;
static struct sact_sprite **sprites = NULL;
static int nr_sprites = 0;
static int next_z2 = 0;
static Texture g_main = {{ .w = 800, .h = 600, .handle = 42 }};
static int color_init_calls = 0;
static int sprite_freed_count = 0;

static void *xcalloc(size_t n, size_t s) {{ void *p = calloc(n, s); assert(p); return p; }}
static void *xmalloc(size_t n) {{ void *p = malloc(n); assert(p); return p; }}
#define VM_ERROR(...) do {{ abort(); }} while (0)
static void gfx_init(void) {{}}
static void gfx_font_init(void) {{}}
static void audio_init(void) {{}}
static Texture *gfx_main_surface(void) {{ return &g_main; }}
static void sprite_init(struct sact_sprite *s) {{ (void)s; }}
static void sprite_dirty(struct sact_sprite *s) {{ (void)s; }}
static void sprite_free(struct sact_sprite *s) {{ (void)s; sprite_freed_count++; }}
static void sprite_set_show(struct sact_sprite *s, bool sh) {{ s->sp.show = sh; }}
static void sprite_init_sact(void) {{}}
static void sprite_init_chipmunk(void) {{}}
static void sact_on_gl_reset(void *u) {{ (void)u; }}
static void gfx_register_reset_callback(void (*cb)(void*), void *u) {{ (void)cb;(void)u; }}

{alloc_fn}
{free_fn}
{try_get_fn}
{init_fn}
{del_fn}

int main(void) {{
    assert(sact_init(0, SACT2_SPRITE_ENGINE) == 1);
    assert(color_init_calls == 0);
    assert(sprites[-1] != NULL);
    assert(sprites[-1]->no == -1);
    assert(sprites[-1]->texture.handle == 42);
    assert(sprites[-1]->rect.w == 800 && sprites[-1]->rect.h == 600);
    assert(sprites[0] == NULL);

    /* Allocate sprite 0, then attempt SP_Delete(-1): must be rejected and leave BOTH -1 and 0 intact! */
    struct sact_sprite *sp0 = sact_alloc_sprite(0);
    assert(sp0->no == 0);
    assert(sact_SP_Delete(-1) == 0);
    assert(sact_SP_Delete(-99) == 0);
    assert(sprites[-1] != NULL && sprites[-1]->no == -1);
    assert(sprites[0] == sp0);
    assert(sprite_freed_count == 0);

    /* SP_Delete(0) deletes sprite 0 cleanly without touching sprites[-1] */
    assert(sact_SP_Delete(0) == 1);
    assert(sprites[0] == NULL);
    assert(sprites[-1] != NULL && sprites[-1]->no == -1);
    assert(sprite_freed_count == 1);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_17a_vmarray_vmmaploader_math_passregister_chipmunk_parts(self) -> None:
        """P1 #17a: Bounds & safety fixes in vmArray, vmMapLoader, Math, PassRegister, ChipmunkSpriteEngine, parts.c."""
        # Extract vmArray functions
        vm_arr_check = extract_function("src/hll/vmArray.c", "check_array")
        vm_arr_even = extract_function("src/hll/vmArray.c", "is_even")
        vm_arr_odd = extract_function("src/hll/vmArray.c", "is_odd")
        vm_arr_low = extract_function("src/hll/vmArray.c", "vmArray_GrepLowOrder")
        vm_arr_high = extract_function("src/hll/vmArray.c", "vmArray_GrepHighOrder")
        vm_arr_map = extract_function("src/hll/vmArray.c", "map_predicate")
        vm_arr_setif = extract_function("src/hll/vmArray.c", "set_if")
        vm_arr_prect = extract_function("src/hll/vmArray.c", "vmArray_PaintRect")
        vm_arr_phexa = extract_function("src/hll/vmArray.c", "vmArray_PaintHexa")

        # Extract vmMapLoader functions
        map_new = extract_function("src/hll/vmMapLoader.c", "vmMapLoader_New")
        map_rel = extract_function("src/hll/vmMapLoader.c", "vmMapLoader_Release")
        map_ismove = extract_function("src/hll/vmMapLoader.c", "vmMapLoader_IsMove")

        # Extract Math_BezierCurve, PassRegister compare_int, Chipmunk set_cg_metrics, parts PE_SetPartsCG_by_string_index
        bezier_fn = extract_function("src/hll/Math.c", "Math_BezierCurve")
        cmp_int_fn = extract_function("src/hll/PassRegister.c", "compare_int")
        cgm_fn = extract_function("src/hll/ChipmunkSpriteEngine.c", "set_cg_metrics")
        set_cg_str_fn = extract_function("src/parts/parts.c", "PE_SetPartsCG_by_string_index")

        c_src = f"""
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define min(a,b) ((a)<(b)?(a):(b))
#define WARNING(...) do {{}} while (0)
#define VM_ERROR(...) do {{ abort(); }} while (0)
static void *xmalloc(size_t n) {{ void *p = malloc(n ? n : 1); assert(p); return p; }}
static const char *display_sjis0(const char *s) __attribute__((unused));
static const char *display_sjis0(const char *s) {{ return s ? s : ""; }}

enum page_type {{ ARRAY_PAGE = 3 }};
enum ain_data_type {{ AIN_ARRAY_INT = 14 }};
union vm_value {{ int32_t i; float f; }};
struct page {{
    enum page_type type;
    enum ain_data_type a_type;
    struct {{ int rank; }} array;
    int nr_vars;
    union vm_value values[];
}};

{vm_arr_even}
{vm_arr_odd}
{vm_arr_check}
{vm_arr_low}
{vm_arr_high}
{vm_arr_map}
{vm_arr_setif}
{vm_arr_prect}
{vm_arr_phexa}

static bool pred_pos(int x, void *d) {{ (void)d; return x > 0; }}

/* vmMapLoader stubs */
static uint8_t *map_data = NULL;
static size_t map_size = 0;
static uint8_t fake_file_buf[64];
static size_t fake_file_len = 0;
static int xor_calls = 0;
static char *mapfile_path(int no) {{ (void)no; return strdup("test.map"); }}
static uint8_t *file_read(const char *p, size_t *sz) {{
    (void)p; *sz = fake_file_len;
    uint8_t *b = malloc(fake_file_len ? fake_file_len : 1);
    memcpy(b, fake_file_buf, fake_file_len);
    return b;
}}
static void mt19937_xorcode(uint8_t *b, size_t n, uint32_t seed) {{ (void)b;(void)n;(void)seed; xor_calls++; }}
static uint32_t LittleEndian_getDW(const uint8_t *b, int o) {{
    return (uint32_t)b[o] | ((uint32_t)b[o+1]<<8) | ((uint32_t)b[o+2]<<16) | ((uint32_t)b[o+3]<<24);
}}
{map_new}
{map_rel}
{map_ismove}

/* Math_BezierCurve stubs */
typedef float vec2[2];
static void glm_vec2_lerp(vec2 a, vec2 b, float t, vec2 d) {{
    d[0] = a[0] + (b[0] - a[0]) * t;
    d[1] = a[1] + (b[1] - a[1]) * t;
}}
{bezier_fn}

/* PassRegister compare_int */
{cmp_int_fn}

/* Chipmunk set_cg_metrics */
struct cg_metrics {{ int w, h, bpp, has_pixel, has_alpha, pixel_pitch, alpha_pitch; }};
{cgm_fn}

/* parts.c PE_SetPartsCG_by_string_index */
enum {{ PARTS_CG = 1 }};
struct string {{ int size; char text[32]; }};
struct parts_cg {{ struct string *name; }};
struct parts_state {{ int reset_count; }};
struct parts {{ int sprite_deform; struct parts_state states[3]; struct parts_cg cg; }};
static struct parts g_part;
static bool parts_state_valid(int s) {{ return s >= 0 && s < 3; }}
static struct parts *parts_get(int no) {{ (void)no; return &g_part; }}
static void parts_state_reset(struct parts_state *s, int t) {{ (void)t; s->reset_count++; }}
static void parts_dirty(struct parts *p) {{ (void)p; }}
static struct parts_cg *parts_get_cg(struct parts *p, int s) {{ (void)s; return &p->cg; }}
static bool parts_cg_set_by_index(struct parts *p, struct parts_cg *c, int n) {{ (void)p;(void)c;(void)n; return true; }}
static struct string *string_ref(struct string *s) {{ return s; }}
static char *savedir_path(const char *p) {{ return strdup(p); }}
static void *cg_load_file(const char *p) {{ (void)p; return NULL; }}
static bool _parts_cg_set(struct parts *p, struct parts_cg *c, void *cg, int n, struct string *s) {{ (void)p;(void)c;(void)cg;(void)n;(void)s; return true; }}
{set_cg_str_fn}

static struct page *mk_iarr(int n) {{
    struct page *p = calloc(1, sizeof(*p) + sizeof(union vm_value) * (size_t)(n ? n : 1));
    p->type = ARRAY_PAGE; p->a_type = AIN_ARRAY_INT; p->array.rank = 1; p->nr_vars = n;
    return p;
}}

int main(void) {{
    /* 1. vmArray: shorter d_array + INT_MIN negative index + PaintRect/PaintHexa negative coords & undersized array */
    struct page *s = mk_iarr(5), *d = mk_iarr(2);
    for (int i = 0; i < 5; i++) s->values[i].i = 10 - i;
    int oi = -1;
    assert(vmArray_GrepLowOrder(s, 0, &d, &oi) == 1 && oi == 1);
    assert(vmArray_GrepHighOrder(s, 0, &d, &oi) == 1 && oi == 0);
    assert(vmArray_GrepLowOrder(s, 0, &d, &oi) == 0);
    d->values[0].i = d->values[1].i = 0;
    map_predicate(s, INT_MIN, pred_pos, NULL, d);
    assert(d->values[0].i == 1 && d->values[1].i == 1);
    d->values[0].i = d->values[1].i = 0;
    set_if(s, INT_MIN, pred_pos, NULL, d);
    assert(d->values[0].i == 1 && d->values[1].i == 1);
    assert(vmArray_PaintRect(&d, 2, 2, 0, 0, 2) == 0); /* nr_vars=2 < 4 */
    assert(vmArray_PaintRect(&s, 2, 2, -1, 0, 2) == 0); /* negative x */
    assert(vmArray_PaintHexa(&d, 2, 2, 0, 0, 2) == 0); /* nr_vars=2 < 4 */
    assert(vmArray_PaintHexa(&s, 2, 2, 0, -1, 2) == 0); /* negative cy */
    free(s); free(d);

    /* 2. vmMapLoader: 2-byte file rejected safely; y == h rejected in IsMove */
    fake_file_buf[0] = 'M'; fake_file_buf[1] = 'a'; fake_file_len = 2;
    assert(vmMapLoader_New(1) == 0 && xor_calls == 0);
    memset(fake_file_buf, 0, sizeof(fake_file_buf));
    memcpy(fake_file_buf, "Map\\0", 4);
    fake_file_buf[4] = 2; /* w=2 */
    fake_file_buf[8] = 2; /* h=2 */
    fake_file_buf[16] = 32; /* move_table_offset=32 */
    fake_file_buf[32] = 1; fake_file_buf[33] = 1; fake_file_buf[34] = 1; fake_file_buf[35] = 1;
    fake_file_len = 36;
    assert(vmMapLoader_New(2) == 1);
    assert(vmMapLoader_IsMove(1, 1) == 1);
    assert(vmMapLoader_IsMove(0, 2) == 0); /* y == h must return 0, not OOB! */
    vmMapLoader_Release();

    /* 3. Math_BezierCurve guards */
    struct page *xs = mk_iarr(2), *ys = mk_iarr(2);
    xs->values[0].i = 0; xs->values[1].i = 100;
    ys->values[0].i = 10; ys->values[1].i = 50;
    int rx = 0, ry = 0;
    assert(Math_BezierCurve(&xs, &ys, 0, 0.5f, &rx, &ry) == false);
    assert(Math_BezierCurve(&xs, &ys, 3, 0.5f, &rx, &ry) == false);
    assert(Math_BezierCurve(NULL, &ys, 2, 0.5f, &rx, &ry) == false);
    assert(Math_BezierCurve(&xs, &ys, 2, 0.5f, &rx, &ry) == true && rx == 50 && ry == 30);
    free(xs); free(ys);

    /* 4. PassRegister compare_int overflow-free */
    int vals[5] = {{ INT_MAX, INT_MIN, 0, -1, 1 }};
    qsort(vals, 5, sizeof(int), compare_int);
    assert(vals[0] == INT_MIN && vals[1] == -1 && vals[2] == 0 && vals[3] == 1 && vals[4] == INT_MAX);

    /* 5. Chipmunk set_cg_metrics guards */
    struct cg_metrics cm = {{ 10, 20, 32, 1, 1, 40, 10 }};
    struct page *small_p = mk_iarr(3), *ok_p = mk_iarr(7), *null_p = NULL;
    assert(set_cg_metrics(&cm, NULL) == false);
    assert(set_cg_metrics(&cm, &null_p) == false);
    assert(set_cg_metrics(&cm, &small_p) == false);
    assert(set_cg_metrics(&cm, &ok_p) == true && ok_p->values[0].i == 10 && ok_p->values[6].i == 10);
    free(small_p); free(ok_p);

    /* 6. PE_SetPartsCG_by_string_index empty string resets CG cleanly */
    struct string empty_cg = {{ .size = 0, .text = "" }};
    g_part.states[0].reset_count = 0;
    assert(PE_SetPartsCG_by_string_index(1, &empty_cg, 0, 1) == true);
    assert(g_part.states[0].reset_count == 1);

    puts("OK");
    return 0;
}}
"""
        self.assertEqual(compile_and_run(c_src).strip(), "OK")

    def test_p1_17b_ald_chrloader_vmfile_and_regex_dollar(self) -> None:
        """P1 #17b: ald.c (conv/mmap OOB/0-byte/exit_err), ChrLoader (enemy idx 3 + string free), vmFile (LONG_INT/Encode/Open), vm_v12 regex $$."""
        # 1. Check vm_v12.c replace_regex_string $$ growth + modifier.c mutex check
        v12_src = (ROOT / "src/vm_v12.c").read_text(encoding="utf-8").replace("\r\n", "\n")
        dollar_idx = v12_src.index("if (nc == '$')")
        self.assertIn("out_len + 4 > out_cap", v12_src[dollar_idx : dollar_idx + 220])

        mod_src = (ROOT / "src/modifier.c").read_text(encoding="utf-8")
        cur_fn = mod_src[mod_src.index("const char *modifier_api_current_game(void)") : mod_src.index("char *modifier_api_get_live_state_json")]
        self.assertIn("pthread_mutex_lock(&g_mod_mutex);", cur_fn)
        self.assertIn("g_vm_ready_cached", cur_fn)

        # 2. Build a real synthetic ALD file on disk and test real subprojects/libsys4/src/ald.c!
        # Sector 0 (0x000..0x0FF): ptrmap (ptrsize=1 -> 256 bytes, mapsize=1 -> 256 bytes, fileptr[0] = 0x200, fileptr[1] = 0x300, fileptr[2] = 0x400)
        # Sector 1 (0x100..0x1FF): filemap: file 0 -> (disk=1, ptr=1), file 1 -> (disk=1, ptr=2)
        # Sector 2 (0x200..0x2FF): entry 0 (0-byte file named "zero.dat")
        # Sector 3 (0x300..0x3FF): entry 1 (OOB declared size 999999 named "oob.dat")
        ald_buf = bytearray(0x400)
        # ptrmap: header[0..2] = ptrsize (1), header[3..5] = ptrsize + mapsize (2)
        # Wait: get_ptrmap stores fileptr[i] = LittleEndian_get3B(b, i*3 + 3) * 256
        # Entry 0 at i=0 reads offset 3..5 -> 2 (0x200); entry 1 at i=1 reads offset 6..8 -> 3 (0x300); end at i=2 reads offset 9..11 -> 4 (0x400)
        # Wait: get_table_sizes reads header[0..2]=ptrsize=1, header[3..5]=link_table_end_sectors=2!
        # Notice header[3..5] IS ALSO i=0's pointer (sector 2 == 0x200)! That's why ALD fileptr[0] always starts right after filemap!
        ald_buf[0:3] = (1).to_bytes(3, "little")  # ptrsize = 1 sector
        ald_buf[3:6] = (2).to_bytes(3, "little")  # link_table_end = 2 sectors AND fileptr[0] = 0x200
        ald_buf[6:9] = (3).to_bytes(3, "little")  # fileptr[1] = 0x300
        ald_buf[9:12] = (4).to_bytes(3, "little") # fileptr[2] = 0x400
        # filemap at 0x100: entry 0 -> disk=1, ptr=1; entry 1 -> disk=1, ptr=2
        ald_buf[0x100] = 1
        struct.pack_into("<H", ald_buf, 0x101, 1)
        ald_buf[0x103] = 1
        struct.pack_into("<H", ald_buf, 0x104, 2)
        # entry 0 at 0x200: hdr_size=32, size=0, name="zero.dat"
        struct.pack_into("<II", ald_buf, 0x200, 32, 0)
        ald_buf[0x210:0x218] = b"zero.dat"
        # entry 1 at 0x300: hdr_size=32, size=999999 (OOB!), name="oob.dat"
        struct.pack_into("<II", ald_buf, 0x300, 32, 999999)
        ald_buf[0x310:0x317] = b"oob.dat"

        with tempfile.TemporaryDirectory() as tmp:
            ald_path = Path(tmp) / "test.ald"
            bad_path = Path(tmp) / "missing.ald"
            ald_path.write_bytes(ald_buf)

            # Test ald.c + ChrLoader.c + vmFile.c in a compiled C binary!
            chr_get_blob = extract_function("src/hll/ChrLoader.c", "chr_loader_get_blob")
            chr_load_sent = extract_function("src/hll/ChrLoader.c", "ChrLoader_LoadSentence")
            chr_get_name = extract_function("src/hll/ChrLoader.c", "ChrLoader_GetName")
            vmf_write_val = extract_function("src/hll/vmFile.c", "write_value")
            vmf_open = extract_function("src/hll/vmFile.c", "vmFile_Open")
            vmf_encode = extract_function("src/hll/vmFile.c", "vmFile_Encode")

            c_src = f"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ald.h"
#include "system4/archive.h"
#include "system4/buffer.h"
#include "system4/little_endian.h"
#include "system4/string.h"

/* 1. Test real ald.c via ald_open_conv */
static char *prefix_conv(const char *s) {{
    size_t n = strlen(s);
    char *r = malloc(n + 6);
    memcpy(r, "CONV:", 5);
    memcpy(r + 5, s, n + 1);
    return r;
}}

/* 2. Test real ChrLoader helpers */
struct chr_file {{ uint8_t *data; size_t size; bool full; }};
static uint8_t fake_enmy[64];
static struct chr_file fake_enmy_file = {{ .data = fake_enmy, .size = sizeof(fake_enmy), .full = true }};
static struct chr_file *chr_get(int id) {{ return id == 1 ? &fake_enmy_file : NULL; }}
static bool is_enemy(const uint8_t *d) {{ return !memcmp(d + 4, "Enmy", 4); }}
static struct string *chr_loader_get_string(int id, int type) {{ (void)id;(void)type; return make_string("new_msg", 7); }}
static struct string *chr_loader_get_name(int id) {{ (void)id; return make_string("new_name", 8); }}
{chr_get_blob}
{chr_load_sent}
{chr_get_name}

/* 3. Test real vmFile helpers */
enum vm_file_mode {{ VM_FILE_READ = 1, VM_FILE_WRITE = 2, VM_FILE_READWRITE = 3 }};
enum ain_data_type {{ AIN_INT = 10, AIN_FLOAT = 11, AIN_STRING = 12, AIN_STRUCT = 13, AIN_ARRAY_INT = 14, AIN_BOOL = 47, AIN_LONG_INT = 55 }};
#define AIN_ARRAY_TYPE AIN_ARRAY_INT
union vm_value {{ int32_t i; float f; }};
struct vm_file {{ char *path; FILE *fp; struct buffer buf; }};
static int pool;
static struct vm_file *g_vf = NULL;
#define VM_ERROR(...) do {{ abort(); }} while (0)
static const char *display_utf0(const char *s) {{ return s ? s : ""; }}
static char *savedir_path(const char *s) {{ return strdup(s); }}
static uint8_t *file_read(const char *p, size_t *l) {{ (void)p;(void)l; return NULL; }}
static FILE *file_open_utf8(const char *p, const char *m) {{ (void)p;(void)m; return NULL; }}
static int id_pool_get_unused(int *p) {{ (void)p; return 1; }}
static void id_pool_set(int *p, int h, void *v) {{ (void)p;(void)h; g_vf = v; }}
static void *id_pool_get(int *p, int h) {{ (void)p; return h == 1 ? g_vf : NULL; }}
static struct string *heap_get_string(int i) {{ (void)i; return &EMPTY_STRING; }}
static void *heap_get_page(int i) {{ (void)i; return NULL; }}
static void write_page(struct vm_file *vf, void *p) {{ (void)vf;(void)p; }}

{vmf_write_val}
{vmf_open}
{vmf_encode}

int main(void) {{
    /* --- ALD tests --- */
    char *files_ok[1] = {{ "{ald_path}" }};
    int err = 0;

    /* Non-mmapped: ar->conv applied + 0-byte file succeeds! */
    struct archive *ar_nommap = ald_open_conv(files_ok, 1, 0, &err, prefix_conv);
    assert(ar_nommap != NULL);
    struct archive_data *d0 = archive_get(ar_nommap, 0);
    assert(d0 != NULL);
    assert(strcmp(d0->name, "CONV:zero.dat") == 0);
    assert(d0->size == 0 && d0->data != NULL);
    archive_free_data(d0);
    archive_free(ar_nommap);

    /* Mmapped: OOB entry rejected cleanly instead of dangling pointer! */
    struct archive *ar_mmap = ald_open_conv(files_ok, 1, ARCHIVE_MMAP, &err, prefix_conv);
    assert(ar_mmap != NULL);
    assert(archive_get(ar_mmap, 1) == NULL);
    struct archive_data *d0m = archive_get(ar_mmap, 0);
    assert(d0m != NULL && strcmp(d0m->name, "CONV:zero.dat") == 0);
    archive_free_data(d0m);
    archive_free(ar_mmap);

    /* Failed multi-volume open cleans up via ald_free without crashing */
    char *files_fail[2] = {{ "{ald_path}", "{bad_path}" }};
    assert(ald_open_conv(files_fail, 2, ARCHIVE_MMAP, &err, prefix_conv) == NULL);

    /* --- ChrLoader tests --- */
    memcpy(fake_enmy, "CHR\\0Enmy", 8);
    size_t bsz = 123;
    /* Enemy index 3 must be rejected (returns NULL), NOT read cg_size[0] as offset */
    assert(chr_loader_get_blob((1 << 3) + 3 + 1, &bsz) == NULL && bsz == 0);

    /* LoadSentence and GetName free previous string (ref drops from 2 -> 1) */
    struct string *old_msg = make_string("old", 3);
    old_msg->ref = 2;
    struct string *msg_var = old_msg;
    assert(ChrLoader_LoadSentence(1, 0, &msg_var));
    assert(old_msg->ref == 1 && strcmp(msg_var->text, "new_msg") == 0);
    free_string(old_msg); free_string(msg_var);

    struct string *old_name = make_string("oldn", 4);
    old_name->ref = 2;
    struct string *name_var = old_name;
    assert(ChrLoader_GetName(1, &name_var));
    assert(old_name->ref == 1 && strcmp(name_var->text, "new_name") == 0);
    free_string(old_name); free_string(name_var);

    /* --- vmFile tests --- */
    struct string *fname = make_string("foo.dat", 7);
    assert(vmFile_Open(fname, 999) == 0); /* unknown mode cleans up & returns 0 */
    free_string(fname);

    struct vm_file vf = {{0}};
    buffer_init(&vf.buf, NULL, 0);
    g_vf = &vf;
    write_value(&vf, (union vm_value){{ .i = 0x12345678 }}, AIN_LONG_INT);
    assert(vf.buf.index == 4);
    assert(vmFile_Encode(1, 123, 456) == 1);
    assert(vf.buf.size == 12 && vf.buf.index == 12);
    /* Subsequent write after Encode must reallocate safely instead of overflowing! */
    buffer_write_int32(&vf.buf, 0x77777777);
    assert(vf.buf.index == 16 && vf.buf.size >= 16);
    free(vf.buf.buf);

    puts("OK");
    return 0;
}}
"""
            out = compile_and_run(
                c_src,
                extra_sources=[
                    ROOT / "subprojects/libsys4/src/ald.c",
                    ROOT / "subprojects/libsys4/src/archive.c",
                    ROOT / "subprojects/libsys4/src/buffer.c",
                    ROOT / "subprojects/libsys4/src/file.c",
                    ROOT / "subprojects/libsys4/src/string.c",
                    ROOT / "subprojects/libsys4/src/system.c",
                    ROOT / "subprojects/libsys4/src/utfsjis.c",
                ],
                extra_flags=[f"-I{LIBSYS4_INC}", "-Wno-sign-compare"],
            )
            self.assertEqual(out.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
