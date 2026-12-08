#!/usr/bin/env python3
"""Host C regression tests for trailing-dot EX tree path resolution.

Blade Briders (burebura.ain) builds EX tree paths with a trailing '.' in
CReinforcementDataParser@LoadData ("<stage>＿増援管理."),
CUnitEventDataParser@LoadData ("<stage>＿ユニットイベント管理."), and
CEventDataParser@LoadData ("<stage>＿イベントマス管理.") before passing them
to EX_GetNodeNameList -> MainEXFile.GetNodeNameCount / GetNodeName.
Previously ex_get() descended past the trailing '.' with an empty subpath "",
causing all stage reinforcements, unit events, and map events to return 0
(soft-locking the Stage 1 prologue battle in an infinite enemy-turn loop).
"""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE_TEST_DIR = Path(__file__).resolve().parent
if str(NATIVE_TEST_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_TEST_DIR))

from test_evenicle2_regressions import (
    LIBSYS4_CORE,
    _ex_block,
    _ex_leaf,
    _ex_pstr,
    _ex_tree,
    build_extf,
    compile_and_run,
)


def _i32(v: int) -> bytes:
    return struct.pack("<i", v)


class TestBladeBridersExTrailingDotRegressions(unittest.TestCase):
    def test_ex_get_and_mainexfile_trailing_dot_paths(self):
        # Exact Shift-JIS names from Blade Briders Stage 1 prologue reinforcement EX tree.
        sjis_stage_reinf = "１話中間戦闘０１＿増援管理".encode("cp932")
        sjis_turn1_node = "１話プロローグ／１ターン目増援".encode("cp932")
        sjis_leaf_turn = "発生ターン".encode("cp932")
        sjis_leaf_before = "前シナリオ関数".encode("cp932")
        sjis_leaf_after = "後シナリオ関数".encode("cp932")
        sjis_fn_before = "ＥＶ１話プロローグＭＡＰ／１ターン目増援前".encode("cp932")
        sjis_fn_after = "ＥＶ１話プロローグＭＡＰ／１ターン目増援後".encode("cp932")

        # CJK GBK/SJIS mixed lookup pair for GBK fallback testing (SJIS '０１番' vs GBK '０１' + SJIS '番').
        sjis_cjk_tree = b"\x82\x4f\x82\x50\x94\xd4"
        sjis_cjk_sub = b"\x82\x4f\x82\x51\x94\xd4"

        turn1_subtree = _ex_tree(
            sjis_turn1_node,
            [
                _ex_leaf(sjis_leaf_turn, 1, _i32(0)),
                _ex_leaf(sjis_leaf_before, 3, _ex_pstr(sjis_fn_before)),
                _ex_leaf(sjis_leaf_after, 3, _ex_pstr(sjis_fn_after)),
            ],
        )
        reinf_tree = _ex_tree(sjis_stage_reinf, [turn1_subtree])

        # Nested hashed tree (>= 8 children) with both sub-trees and leaves.
        big_children = [
            _ex_leaf(f"leaf_{i:02d}".encode(), 1, _i32(100 + i)) for i in range(10)
        ]
        big_children.append(
            _ex_tree(
                b"SubNode",
                [
                    _ex_leaf(b"val", 1, _i32(777)),
                    _ex_tree(b"DeepNode", [_ex_leaf(b"deep_val", 1, _i32(888))]),
                ],
            )
        )
        big_children.append(
            _ex_tree(sjis_cjk_sub, [_ex_leaf(b"cjk_leaf", 1, _i32(555))])
        )
        big_tree = _ex_tree(b"BigRoot", big_children)

        cjk_tree = _ex_tree(
            sjis_cjk_tree,
            [_ex_tree(sjis_cjk_sub, [_ex_leaf(b"ok", 1, _i32(42))])],
        )

        # >= 10 top-level blocks so root EX uses the lazy hash table path as well.
        blocks = [
            _ex_block(sjis_stage_reinf, 6, reinf_tree),
            _ex_block(b"BigRoot", 6, big_tree),
            _ex_block(sjis_cjk_tree, 6, cjk_tree),
            _ex_block(b"scalar_int", 1, _i32(123)),
        ]
        for i in range(8):
            blocks.append(_ex_block(f"pad_{i:02d}".encode(), 1, _i32(i)))

        main_ex = build_extf(blocks)

        # Small EX (< 8 blocks, linear scan path).
        small_ex = build_extf([
            _ex_block(sjis_stage_reinf, 6, reinf_tree),
            _ex_block(b"only_scalar", 1, _i32(9)),
        ])

        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "xsystem4.h"
#include "hll/hll.h"
#include "mainex_v12.h"
#include "reign.h"
#include "system4/ain.h"
#include "system4/archive.h"
#include "system4/ex.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "vm/heap.h"
#include "vm/page.h"
#include "vm/v12.h"

struct config config;
struct ain *ain = NULL;
struct vm_pointer *heap = NULL;
size_t heap_size = 0;
bool game_evenicle2 = false;
bool game_okusama = false;
bool game_haharanman = false;

extern struct static_library lib_MainEXFile;
void mainex_v12_prelink(struct static_library *library);

static void *find_exported(struct static_library *lib, const char *name) {
    for (int i = 0; lib->functions[i].name; i++) {
        if (!strcmp(lib->functions[i].name, name))
            return lib->functions[i].fun;
    }
    return NULL;
}

void static_library_replace(struct static_library *lib, const char *name, void *fun) {
    for (int i = 0; lib->functions[i].name; i++) {
        if (!strcmp(lib->functions[i].name, name)) {
            lib->functions[i].fun = fun;
            return;
        }
    }
}

/* Minimal string-array heap stub for MainEXFile_v12.GetNodeNameList / GetEXNameList */
static int next_slot = 0;
static void reset_test_heap(void) {
    if (heap) {
        for (int i = 0; i < next_slot; i++) {
            if (heap[i].s)
                free_string(heap[i].s);
        }
        free(heap);
    }
    heap_size = 128;
    heap = xcalloc(heap_size, sizeof(*heap));
    next_slot = 0;
}

struct page *alloc_array(int rank, union vm_value *dimensions, enum ain_data_type type, int struc, bool init) {
    (void)rank; (void)struc; (void)init;
    int n = dimensions ? dimensions[0].i : 0;
    struct page *p = xcalloc(1, sizeof(*p) + (size_t)n * sizeof(union vm_value));
    p->type = ARRAY_PAGE;
    p->a_type = type;
    p->array.rank = 1;
    p->nr_vars = n;
    for (int i = 0; i < n; i++) {
        int slot = next_slot++;
        assert((size_t)slot < heap_size);
        heap[slot].s = string_ref(&EMPTY_STRING);
        p->values[i].i = slot;
    }
    return p;
}

struct page *v12_array_new(const struct ain_type *type, int size, bool init) {
    union vm_value dim = { .i = size };
    return alloc_array(1, &dim, type ? type->data : AIN_STRING, -1, init);
}

void delete_page_vars(struct page *p) { (void)p; }
void free_page(struct page *p) { free(p); }
char *gamedir_path(const char *p) { return strdup(p); }
char *gamedir_path_icase(const char *p) { return strdup(p); }
struct archive *RE_open_3d_archive(void) { return NULL; }
struct archive_data *RE_archive_find_txtex(struct archive *ar, const char *model_dir) {
    (void)ar; (void)model_dir; return NULL;
}
const char *display_utf0(const char *s) { return s ? s : ""; }

static void add_hll_fun(struct ain_library *lib, const char *name, enum ain_data_type ret,
        int nargs, const enum ain_data_type *args) {
    lib->functions = xrealloc_array(lib->functions, lib->nr_functions,
            lib->nr_functions + 1, sizeof(struct ain_hll_function));
    struct ain_hll_function *f = &lib->functions[lib->nr_functions++];
    memset(f, 0, sizeof(*f));
    f->name = strdup(name);
    f->return_type.data = ret;
    f->nr_arguments = nargs;
    if (nargs > 0) {
        f->arguments = xcalloc(nargs, sizeof(struct ain_hll_argument));
        for (int i = 0; i < nargs; i++)
            f->arguments[i].type.data = args[i];
    }
}

static struct string *mk(const char *s) { return make_string(s, (unsigned)strlen(s)); }

int main(int argc, char **argv) {
    assert(argc == 3);
    const char *main_path = argv[1];
    const char *small_path = argv[2];

    const char *sjis_reinf = "\x82\x50\x98\x62\x92\x86\x8a\xd4\x90\xed\x93\xac\x82\x4f\x82\x50\x81\x51\x91\x9d\x89\x87\x8a\xc7\x97\x9d";
    const char *sjis_reinf_dot = "\x82\x50\x98\x62\x92\x86\x8a\xd4\x90\xed\x93\xac\x82\x4f\x82\x50\x81\x51\x91\x9d\x89\x87\x8a\xc7\x97\x9d.";
    const char *sjis_reinf_dot2 = "\x82\x50\x98\x62\x92\x86\x8a\xd4\x90\xed\x93\xac\x82\x4f\x82\x50\x81\x51\x91\x9d\x89\x87\x8a\xc7\x97\x9d..";
    const char *sjis_turn1 = "\x82\x50\x98\x62\x83\x76\x83\x8d\x83\x8d\x81\x5b\x83\x4f\x81\x5e\x82\x50\x83\x5e\x81\x5b\x83\x93\x96\xda\x91\x9d\x89\x87";
    const char *sjis_leaf_before = "\x91\x4f\x83\x56\x83\x69\x83\x8a\x83\x49\x8a\xd6\x90\x94";
    const char *sjis_fn_before = "\x82\x64\x82\x75\x82\x50\x98\x62\x83\x76\x83\x8d\x83\x8d\x81\x5b\x83\x4f\x82\x6c\x82\x60\x82\x6f\x81\x5e\x82\x50\x83\x5e\x81\x5b\x83\x93\x96\xda\x91\x9d\x89\x87\x91\x4f";

    char sjis_turn1_path[256], sjis_turn1_dot[256], sjis_before_path[256], sjis_before_dot[256];
    snprintf(sjis_turn1_path, sizeof(sjis_turn1_path), "%s.%s", sjis_reinf, sjis_turn1);
    snprintf(sjis_turn1_dot, sizeof(sjis_turn1_dot), "%s.%s.", sjis_reinf, sjis_turn1);
    snprintf(sjis_before_path, sizeof(sjis_before_path), "%s.%s.%s", sjis_reinf, sjis_turn1, sjis_leaf_before);
    snprintf(sjis_before_dot, sizeof(sjis_before_dot), "%s.%s.%s.", sjis_reinf, sjis_turn1, sjis_leaf_before);

    /* 1. Direct ex_get() tests on linear (<8) and hashed (>=8) EX files */
    sys4_set_text_gbk(false);
    struct ex *small = ex_read_file(small_path);
    assert(small != NULL);
    struct ex_value *sv0 = ex_get(small, sjis_reinf);
    struct ex_value *sv1 = ex_get(small, sjis_reinf_dot);
    assert(sv0 && sv0->type == EX_TREE && sv1 == sv0);
    assert(ex_get(small, sjis_turn1_dot) == ex_get(small, sjis_turn1_path));
    assert(ex_get(small, sjis_reinf_dot2) == NULL);
    assert(ex_get(small, "only_scalar.") == NULL);
    assert(ex_get(small, sjis_before_dot) == NULL);
    assert(ex_get(small, "") == NULL);
    assert(ex_get(small, ".") == NULL);
    ex_free(small);

    struct ex *ex = ex_read_file(main_path);
    assert(ex != NULL);
    struct ex_value *v0 = ex_get(ex, sjis_reinf);
    struct ex_value *v1 = ex_get(ex, sjis_reinf_dot);
    assert(v0 && v0->type == EX_TREE && v1 == v0);
    assert(ex_get(ex, sjis_turn1_dot) == ex_get(ex, sjis_turn1_path));
    struct ex_value *bf = ex_get(ex, sjis_before_path);
    assert(bf && bf->type == EX_STRING && !strcmp(bf->s->text, sjis_fn_before));
    assert(ex_get(ex, sjis_before_dot) == NULL);

    /* Hashed nested trees with trailing dot */
    struct ex_value *br0 = ex_get(ex, "BigRoot");
    struct ex_value *br1 = ex_get(ex, "BigRoot.");
    assert(br0 && br0->type == EX_TREE && br1 == br0);
    struct ex_value *sub0 = ex_get(ex, "BigRoot.SubNode");
    struct ex_value *sub1 = ex_get(ex, "BigRoot.SubNode.");
    assert(sub0 && sub0->type == EX_TREE && sub1 == sub0);
    struct ex_value *deep0 = ex_get(ex, "BigRoot.SubNode.DeepNode");
    struct ex_value *deep1 = ex_get(ex, "BigRoot.SubNode.DeepNode.");
    assert(deep0 && deep0->type == EX_TREE && deep1 == deep0);
    assert(ex_get(ex, "BigRoot.leaf_00.") == NULL);
    assert(ex_get(ex, "BigRoot..SubNode") == NULL);
    assert(ex_get(ex, "BigRoot.SubNode..") == NULL);
    assert(ex_get(ex, "scalar_int.") == NULL);
    assert(ex_get(ex, ".") == NULL);

    /* GBK fallback with trailing dot on root and nested tree */
    const char *gbk_tree_dot = "\xa3\xb0\xa3\xb1\x94\xd4.";
    const char *gbk_nested_dot = "\xa3\xb0\xa3\xb1\x94\xd4.\xa3\xb0\xa3\xb2\x94\xd4.";
    const char *gbk_big_sub_dot = "BigRoot.\xa3\xb0\xa3\xb2\x94\xd4.";
    assert(ex_get(ex, gbk_tree_dot) == NULL);
    assert(ex_get(ex, gbk_nested_dot) == NULL);
    sys4_set_text_gbk(true);
    struct ex_value *gt = ex_get(ex, gbk_tree_dot);
    struct ex_value *gn = ex_get(ex, gbk_nested_dot);
    struct ex_value *gb = ex_get(ex, gbk_big_sub_dot);
    assert(gt && gt->type == EX_TREE);
    assert(gn && gn->type == EX_TREE);
    assert(gb && gb->type == EX_TREE);
    sys4_set_text_gbk(false);
    ex_free(ex);

    /* 2. Legacy handle-based MainEXFile.c (Blade Briders AIN v6.1 path) */
    config.ex_path = (char *)main_path;
    {
        void (*init_fn)(void) = find_exported(&lib_MainEXFile, "_ModuleInit");
        void (*fini_fn)(void) = find_exported(&lib_MainEXFile, "_ModuleFini");
        int (*handle_fn)(struct string *) = find_exported(&lib_MainEXFile, "Handle");
        int (*node_cnt)(struct string *) = find_exported(&lib_MainEXFile, "GetNodeNameCount");
        int (*ex_cnt)(struct string *) = find_exported(&lib_MainEXFile, "GetEXNameCount");
        bool (*get_node)(struct string *, int, struct string **) = find_exported(&lib_MainEXFile, "GetNodeName");
        bool (*get_ex)(struct string *, int, struct string **) = find_exported(&lib_MainEXFile, "GetEXName");
        assert(init_fn && fini_fn && handle_fn && node_cnt && ex_cnt && get_node && get_ex);

        init_fn();

        struct string *s_reinf = mk(sjis_reinf);
        struct string *s_reinf_dot = mk(sjis_reinf_dot);
        struct string *s_turn1_dot = mk(sjis_turn1_dot);
        struct string *s_empty = mk("");
        struct string *s_dot = mk(".");
        struct string *s_scalar_dot = mk("scalar_int.");
        struct string *s_reinf_dot2 = mk(sjis_reinf_dot2);

        assert(handle_fn(s_reinf) > 0);
        assert(handle_fn(s_reinf_dot) == handle_fn(s_reinf));
        assert(handle_fn(s_scalar_dot) == 0);

        /* Exact Blade Briders EX_GetNodeNameList("<stage>＿増援管理.") sequence */
        assert(node_cnt(s_reinf_dot) == 1);
        struct string *out = NULL;
        assert(get_node(s_reinf_dot, 0, &out) && out && !strcmp(out->text, sjis_turn1));
        assert(!get_node(s_reinf_dot, 1, &out));

        /* Leaves under trailing-dot nested tree */
        assert(ex_cnt(s_turn1_dot) == 3);
        assert(get_ex(s_turn1_dot, 1, &out) && out && !strcmp(out->text, sjis_leaf_before));

        /* Root enumeration via "" and "." */
        assert(node_cnt(s_empty) == 3);
        assert(node_cnt(s_dot) == 3);
        assert(ex_cnt(s_empty) == 9);
        assert(ex_cnt(s_dot) == 9);

        /* Invalid paths return 0 */
        assert(node_cnt(s_scalar_dot) == 0);
        assert(node_cnt(s_reinf_dot2) == 0);

        if (out) free_string(out);
        free_string(s_reinf);
        free_string(s_reinf_dot);
        free_string(s_turn1_dot);
        free_string(s_empty);
        free_string(s_dot);
        free_string(s_scalar_dot);
        free_string(s_reinf_dot2);
        fini_fn();
    }

    /* 3. MainEXFile_v12.c (AIN v12+ name-based API) */
    {
        reset_test_heap();
        ain = ain_new(12, 0);
        ain->libraries = xcalloc(1, sizeof(struct ain_library));
        ain->nr_libraries = 1;
        ain->libraries[0].name = strdup("MainEXFile");
        enum ain_data_type int_args[] = { AIN_STRING, AIN_INT, AIN_INT };
        add_hll_fun(&ain->libraries[0], "Int", AIN_INT, 3, int_args);

        mainex_v12_prelink(&lib_MainEXFile);
        void (*init_fn)(void) = find_exported(&lib_MainEXFile, "_ModuleInit");
        void (*fini_fn)(void) = find_exported(&lib_MainEXFile, "_ModuleFini");
        int (*node_cnt)(struct string *, int) = find_exported(&lib_MainEXFile, "GetNodeNameCount");
        int (*ex_cnt)(struct string *, int) = find_exported(&lib_MainEXFile, "GetEXNameCount");
        bool (*get_node)(struct string *, int, struct string **, int) = find_exported(&lib_MainEXFile, "GetNodeName");
        bool (*node_list)(struct string *, struct page **, int) = find_exported(&lib_MainEXFile, "GetNodeNameList");
        bool (*ex_list)(struct string *, struct page **, int) = find_exported(&lib_MainEXFile, "GetEXNameList");
        assert(init_fn && fini_fn && node_cnt && ex_cnt && get_node && node_list && ex_list);

        init_fn();

        struct string *s_reinf_dot = mk(sjis_reinf_dot);
        struct string *s_turn1_dot = mk(sjis_turn1_dot);
        struct string *s_dot = mk(".");

        assert(node_cnt(s_reinf_dot, 0) == 1);
        struct string *out = NULL;
        assert(get_node(s_reinf_dot, 0, &out, 0) && out && !strcmp(out->text, sjis_turn1));
        assert(ex_cnt(s_turn1_dot, 0) == 3);
        assert(node_cnt(s_dot, 0) == 3);
        assert(ex_cnt(s_dot, 0) == 9);

        struct page *nodes = NULL;
        assert(node_list(s_reinf_dot, &nodes, 0) && nodes && nodes->nr_vars == 1);
        assert(!strcmp(heap[nodes->values[0].i].s->text, sjis_turn1));
        free_page(nodes);

        struct page *root_nodes = NULL;
        assert(node_list(s_dot, &root_nodes, 0) && root_nodes && root_nodes->nr_vars == 3);
        free_page(root_nodes);

        struct page *leaves = NULL;
        assert(ex_list(s_turn1_dot, &leaves, 0) && leaves && leaves->nr_vars == 3);
        assert(!strcmp(heap[leaves->values[1].i].s->text, sjis_leaf_before));
        free_page(leaves);

        if (out) free_string(out);
        free_string(s_reinf_dot);
        free_string(s_turn1_dot);
        free_string(s_dot);
        fini_fn();
        ain_free(ain);
        ain = NULL;
        reset_test_heap();
        free(heap);
        heap = NULL;
    }

    puts("OK_BLADEBRIDERS_EX_TRAILING_DOT");
    return 0;
}
"""

        with tempfile.TemporaryDirectory() as tmpdir:
            td = Path(tmpdir)
            main_path = td / "main.ex"
            small_path = td / "small.ex"
            main_path.write_bytes(main_ex)
            small_path.write_bytes(small_ex)

            extra_srcs = [
                *LIBSYS4_CORE,
                ROOT / "src/hll/MainEXFile.c",
                ROOT / "src/hll/MainEXFile_v12.c",
            ]
            out = compile_and_run(
                harness,
                extra_srcs,
                ["-lz", "-lm"],
                args=[str(main_path), str(small_path)],
            )
            self.assertEqual(out.strip(), "OK_BLADEBRIDERS_EX_TRAILING_DOT")


if __name__ == "__main__":
    unittest.main()
