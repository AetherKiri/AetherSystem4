#!/usr/bin/env python3
"""Native regression tests for Sengoku Rance & Dai Sengoku Rance NG+ / Gallery unlock.

Compiles the real functions from xsystem4/src/modifier.c and xsystem4/src/savedata.c
against a lightweight VM/AIN fixture covering vanilla Sengoku Rance and Dai Sengoku Rance
(Part 2 extra GM clear flags, score preservation, title-screen unlock, and _Sys.ASD safety).

Run: python3 -m unittest xsystem4/test/native/test_sengoku_rance_ngplus_regressions.py
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parent


def extract_function(rel_path: str, signature_prefix: str) -> str:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    idx = source.index(signature_prefix)
    start = source.rfind("\n", 0, idx) + 1
    brace = source.index("{", idx)
    depth = 1
    end = brace + 1
    while depth > 0:
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
        end += 1
    return source[start:end]


def compile_and_run_c(code: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        c_path = Path(tmp) / "test.c"
        exe_path = Path(tmp) / "test"
        c_path.write_text(code, encoding="utf-8")
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(exe_path)],
            check=True,
        )
        res = subprocess.run([str(exe_path)], check=True, capture_output=True, text=True)
        return res.stdout.strip()


class SengokuRanceNgPlusTests(unittest.TestCase):
    def test_ngplus_and_gallery_unlock_vanilla_and_daisengoku_dynamic_flags(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum page_type { GLOBAL_PAGE = 0, ARRAY_PAGE = 1, STRUCT_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    struct { int rank; } array;
    int nr_vars;
    union vm_value *values;
};
struct heap_slot { struct page *page; };

enum opcode {
    PUSH = 0x00,
    POP = 0x01,
    REF = 0x02,
    ASSIGN = 0x10,
    LI_ASSIGN = 0x11,
    ITOLI = 0x12,
    FUNC = 0x20,
    ENDFUNC = 0x21,
    CALLFUNC = 0x30,
    PUSHGLOBALPAGE = 0x40,
    SH_GLOBALREF = 0x50,
    NR_OPCODES = 0x60,
};
#define OPTYPE_MASK 0

struct instruction_desc { int nr_args; int width; };
static struct instruction_desc instructions[NR_OPCODES];

static int32_t instruction_width(enum opcode op) {
    return (op < NR_OPCODES && instructions[op].width > 0) ? instructions[op].width : 0;
}

static uint16_t mod_le16(const uint8_t *buf, size_t off) {
    return (uint16_t)buf[off] | ((uint16_t)buf[off + 1] << 8);
}
static int32_t mod_le32(const uint8_t *buf, size_t off) {
    return (int32_t)((uint32_t)buf[off] | ((uint32_t)buf[off + 1] << 8)
        | ((uint32_t)buf[off + 2] << 16) | ((uint32_t)buf[off + 3] << 24));
}

struct ain_function { uint32_t address; };
struct ain {
    uint8_t *code;
    size_t code_size;
    int nr_functions;
    struct ain_function *functions;
};

static struct ain g_ain;
static struct ain *ain = &g_ain;

static union vm_value g_global_vals[16];
static struct page g_global_page = { .type = GLOBAL_PAGE, .nr_vars = 16, .values = g_global_vals };
static union vm_value g_gm_vals[100];
static struct page g_gm_page = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 100, .values = g_gm_vals };
static union vm_value g_cg_vals[200];
static struct page g_cg_page = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 200, .values = g_cg_vals };
static union vm_value g_bgm_vals[100];
static struct page g_bgm_page = { .type = ARRAY_PAGE, .array = { .rank = 1 }, .nr_vars = 100, .values = g_bgm_vals };
static struct page g_gd_page = { .type = STRUCT_PAGE, .nr_vars = 1, .values = NULL };

static struct heap_slot heap[8] = {
    [0] = { .page = &g_global_page },
    [1] = { .page = &g_gm_page },
    [2] = { .page = &g_cg_page },
    [3] = { .page = &g_bgm_page },
    [4] = { .page = &g_gd_page },
};

static int s_sr_glob_gm = 1;
static int s_sr_glob_cg_mode = 2;
static int s_sr_glob_music_mode = 3;
static int s_sr_glob_prolog = 4;
static int s_sr_glob_end_flag = 5;
static int s_sr_glob_global_data = 6;
static int s_sr_fn_save_global = 10;
static int s_sr_fn_global_data_save = 11;
static int s_sr_fn_clear_flag = 806;
static bool s_sr_extra_gm_scanned = false;
static uint64_t s_sr_extra_gm_lo = 0, s_sr_extra_gm_hi = 0;
static bool s_sr_saving_global = false;

static bool dg_callbegin_pending = true;
static int32_t stack_ptr = 42;
static int vm_call_count = 0;
static int last_vm_call_fno = -1;
static int last_vm_call_slot = -2;

static bool vm_globals_ready(void) { return true; }
static union vm_value global_get(int idx) { return heap[0].page->values[idx]; }
static struct page *vm_safe_get_page(int slot) { return (slot >= 0 && slot < 8) ? heap[slot].page : NULL; }
static struct page *vm_get_global_page_idx(int idx) { return vm_safe_get_page(global_get(idx).i); }
static bool vm_callstack_has_fno(int fno) { (void)fno; return false; }
static void vm_call(int fno, int struct_page) {
    assert(!dg_callbegin_pending);
    vm_call_count++;
    last_vm_call_fno = fno;
    last_vm_call_slot = struct_page;
}
static void vm_mod_discard_return(int fno, int32_t saved_sp) { (void)fno; assert(saved_sp == stack_ptr); }
'''
            + extract_function("xsystem4/src/modifier.c", "static void sr_record_extra_gm_idx(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static void sr_scan_extra_gm_flags(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static bool sr_save_global_data(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static bool sr_unlock_ng_plus(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static bool sr_unlock_gallery(")
            + r'''
static void emit_u16(uint8_t *buf, size_t *p, uint16_t v) { buf[(*p)++] = v & 0xff; buf[(*p)++] = v >> 8; }
static void emit_u32(uint8_t *buf, size_t *p, uint32_t v) {
    buf[(*p)++] = v & 0xff; buf[(*p)++] = (v >> 8) & 0xff;
    buf[(*p)++] = (v >> 16) & 0xff; buf[(*p)++] = (v >> 24) & 0xff;
}

int main(void) {
    instructions[PUSH] = (struct instruction_desc){ 1, 6 };
    instructions[POP] = (struct instruction_desc){ 0, 2 };
    instructions[REF] = (struct instruction_desc){ 0, 2 };
    instructions[ASSIGN] = (struct instruction_desc){ 0, 2 };
    instructions[LI_ASSIGN] = (struct instruction_desc){ 0, 2 };
    instructions[ITOLI] = (struct instruction_desc){ 0, 2 };
    instructions[FUNC] = (struct instruction_desc){ 1, 6 };
    instructions[ENDFUNC] = (struct instruction_desc){ 1, 6 };
    instructions[CALLFUNC] = (struct instruction_desc){ 1, 6 };
    instructions[PUSHGLOBALPAGE] = (struct instruction_desc){ 0, 2 };
    instructions[SH_GLOBALREF] = (struct instruction_desc){ 1, 6 };

    // Build synthetic Dai Sengoku Rance bytecode with:
    //  - クリアフラグ(65, 1)  [DSR Part 2 clear flag via CALLFUNC + ITOLI]
    //  - ＧＭ[72] = 1         [DSR direct GM assignment via SH_GLOBALREF]
    //  - ＧＭ[88] = 1         [DSR direct GM assignment via PUSHGLOBALPAGE]
    //  - クリアフラグ(9, 1)   [index 9 is clear points, must NOT be overwritten to 1]
    //  - クリアフラグ(60, 0)  [read query with 0, must NOT be auto-set]
    uint8_t code[512];
    size_t pos = 0;
    struct ain_function fn = { .address = 0 };
    emit_u16(code, &pos, FUNC); emit_u32(code, &pos, 0);
    // PUSH 65; ITOLI; PUSH 1; ITOLI; CALLFUNC 806
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 65);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, CALLFUNC); emit_u32(code, &pos, 806);
    // SH_GLOBALREF 1 (GM); PUSH 72; PUSH 1; ITOLI; LI_ASSIGN
    emit_u16(code, &pos, SH_GLOBALREF); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 72);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, LI_ASSIGN);
    // PUSHGLOBALPAGE; PUSH 1; REF; PUSH 88; PUSH 1; LI_ASSIGN
    emit_u16(code, &pos, PUSHGLOBALPAGE);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, REF);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 88);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, LI_ASSIGN);
    // PUSH 60; ITOLI; PUSH 0; CALLFUNC 806 (read query -> must stay 0)
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 60);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 0);
    emit_u16(code, &pos, CALLFUNC); emit_u32(code, &pos, 806);
    // PUSH 9; ITOLI; PUSH 1; ITOLI; CALLFUNC 806 (idx 9 must remain >= 999)
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 9);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, PUSH); emit_u32(code, &pos, 1);
    emit_u16(code, &pos, ITOLI);
    emit_u16(code, &pos, CALLFUNC); emit_u32(code, &pos, 806);
    emit_u16(code, &pos, ENDFUNC); emit_u32(code, &pos, 0);

    g_ain.code = code;
    g_ain.code_size = pos;
    g_ain.nr_functions = 1;
    g_ain.functions = &fn;

    g_global_vals[1].i = 1; // GM page slot
    g_global_vals[2].i = 2; // CG page slot
    g_global_vals[3].i = 3; // BGM page slot
    g_global_vals[4].i = 0; // g_bPrologFlag
    g_global_vals[5].i = 0; // g_bEndFlag
    g_global_vals[6].i = 4; // g_sGlobalData slot

    // 1. Fresh global save -> NG+ unlock sets vanilla + dynamic DSR flags and saves via 共通変数_セーブ.
    assert(sr_unlock_ng_plus() == true);
    for (int i = 1; i <= 4; i++) assert(g_gm_vals[i].i == 1);
    assert(g_gm_vals[9].i == 999);
    for (int i = 11; i <= 16; i++) assert(g_gm_vals[i].i == 1);
    assert(g_gm_vals[20].i == 1 && g_gm_vals[21].i == 0);
    for (int i = 22; i <= 56; i++) assert(g_gm_vals[i].i == 1);
    assert(g_gm_vals[65].i == 1 && g_gm_vals[72].i == 1 && g_gm_vals[88].i == 1);
    assert(g_gm_vals[60].i == 0 && g_gm_vals[0].i == 0);
    assert(g_global_vals[4].i == 1 && g_global_vals[5].i == 1);
    assert(vm_call_count == 1 && last_vm_call_fno == 10 && last_vm_call_slot == -1);
    assert(dg_callbegin_pending == true); // restored

    // 2. Existing higher clear points (> 999) are preserved; fallback to tagGlobalData@save works if 共通変数_セーブ absent.
    g_gm_vals[9].i = 1500;
    s_sr_fn_save_global = -1;
    assert(sr_unlock_ng_plus() == true);
    assert(g_gm_vals[9].i == 1500);
    assert(vm_call_count == 2 && last_vm_call_fno == 11 && last_vm_call_slot == 4);

    // 3. Gallery unlock fills all CG & BGM slots and persists without touching GM.
    assert(sr_unlock_gallery() == true);
    for (int i = 0; i < 200; i++) assert(g_cg_vals[i].i == 1);
    for (int i = 0; i < 100; i++) assert(g_bgm_vals[i].i == 1);
    assert(vm_call_count == 3);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")

    def test_savedata_protects_sengoku_and_daisengoku_sys_asd(self):
        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
'''
            + extract_function("xsystem4/src/savedata.c", "static bool is_sys_asd_global_save(")
            + "\n"
            + extract_function("xsystem4/src/savedata.c", "static bool is_critical_global_save(")
            + "\n"
            + extract_function("xsystem4/src/savedata.c", "static const char *save_basename(")
            + "\n"
            + extract_function("xsystem4/src/savedata.c", "static bool is_background_flush_save(")
            + r'''
int main(void) {
    assert(is_critical_global_save("/saves/SaveData/Rance7_Sys.ASD"));
    assert(is_critical_global_save("/saves/SaveDataDSR/戦国ランス_Sys.ASD"));
    assert(is_critical_global_save("C:\\game\\SaveData\\rance7_sys.asd"));
    assert(is_background_flush_save("/saves/SaveDataDSR/戦国ランス_Sys.ASD"));
    assert(!is_critical_global_save("/saves/SaveData/Save01.asd"));
    assert(!is_critical_global_save("/saves/SaveData/_Sys.ASD"));
    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")


    def test_live_action_queue_preserves_multiple_actions_in_one_pause(self):
        harness = (
            r'''
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
#define MOD_PENDING_ACTION_CAP 16
static char *g_pending_actions[MOD_PENDING_ACTION_CAP];
static int g_pending_action_head = 0;
static int g_pending_action_count = 0;
'''
            + extract_function("xsystem4/src/modifier.c", "static void modifier_enqueue_action_locked(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static char *modifier_dequeue_action_locked(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "static void modifier_clear_actions_locked(")
            + "\n"
            + extract_function("xsystem4/src/modifier.c", "void modifier_api_apply_live_action(")
            + r'''
int main(void) {
    // Confirming both Sengoku unlocks in one pause menu must preserve and drain both in FIFO order.
    modifier_api_apply_live_action("{\"srUnlockNgPlus\":true}");
    modifier_api_apply_live_action("{\"srUnlockGallery\":true}");

    char *first = modifier_dequeue_action_locked();
    char *second = modifier_dequeue_action_locked();
    char *third = modifier_dequeue_action_locked();
    assert(first && !strcmp(first, "{\"srUnlockNgPlus\":true}"));
    assert(second && !strcmp(second, "{\"srUnlockGallery\":true}"));
    assert(third == NULL);
    free(first);
    free(second);

    // Overflow drops oldest without leaking and retains newest entries.
    for (int i = 0; i < 20; i++) {
        char buf[32];
        snprintf(buf, sizeof(buf), "{\"seq\":%d}", i);
        modifier_api_apply_live_action(buf);
    }
    assert(g_pending_action_count == MOD_PENDING_ACTION_CAP);
    char *oldest = modifier_dequeue_action_locked();
    assert(oldest && !strcmp(oldest, "{\"seq\":4}"));
    free(oldest);
    modifier_clear_actions_locked();
    assert(g_pending_action_count == 0);

    puts("OK");
    return 0;
}
'''
        )
        self.assertEqual(compile_and_run_c(harness), "OK")


if __name__ == "__main__":
    unittest.main()
