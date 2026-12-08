#!/usr/bin/env python3
"""Host C regression tests for native PC Rance 03 (System 4.2/4.3) save compatibility.

Compiles and exercises the real production C implementations in:
1. xsystem4/src/hll/AnteaterADVEngine.c (ADVLogList_Load / load_native_adv_log)
2. xsystem4/src/parts/save.c + save_native.inc (PE_Load / PE_LoadBackScene / PE_LoadPartsNative)
3. xsystem4/src/resume.c + vm.c (record_resumed_dg_call_frames / vm_delegate_prepare_native_resumed_call)

Run: python3 xsystem4/test/native/test_rance03_pc_save_regressions.py
"""

from pathlib import Path
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
LIBSYS4_INC = ROOT / "subprojects/libsys4/include"
LIBSYS4_SRC = ROOT / "subprojects/libsys4/src"


def extract_function(rel_path: str, name: str) -> str:
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^(?:static\s+)?(?:inline\s+)?(?:const\s+)?[A-Za-z_][A-Za-z0-9_\s\*]*\b{re.escape(name)}\([^;{{}}]*\)\s*\r?\n?\{{",
        re.MULTILINE,
    )
    match = pattern.search(source)
    if not match:
        raise ValueError(f"Function not found: {name} in {rel_path}")
    start = match.start()
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def extract_struct(rel_path: str, name: str) -> str:
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    m = re.search(rf"^struct\s+{re.escape(name)}\s*\{{.*?^\}};", source, re.MULTILINE | re.DOTALL)
    if not m:
        raise ValueError(f"Struct not found: {name} in {rel_path}")
    return m.group(0)


def compile_and_run(c_source: str, extra_sources=None, extra_flags=None, extra_libs=None, args=None) -> str:
    cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "test.c"
        exe = Path(tmp) / "test_bin"
        src.write_text(c_source, encoding="utf-8")
        cmd = [
            cc, "-std=c11", "-O2", "-Wall", "-Wextra",
            "-Wno-unused-parameter", "-Wno-unused-function",
            "-D_DEFAULT_SOURCE",
            *(extra_flags or []),
            str(src),
            *[str(p) for p in (extra_sources or [])],
            *(extra_libs or []),
            "-lz", "-lm", "-o", str(exe),
        ]
        res_c = subprocess.run(cmd, capture_output=True, text=True)
        if res_c.returncode != 0:
            raise AssertionError(f"Compile failed ({res_c.returncode}):\n{res_c.stderr}")
        res = subprocess.run([str(exe), *(args or [])], capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"Run failed ({res.returncode}):\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        return res.stdout


# ---------------------------------------------------------------------------
# Helpers to build authentic native PC Rance 03 binary payloads
# ---------------------------------------------------------------------------

def pack_cstr(s: bytes) -> bytes:
    return s + b"\x00"


def pack_native_adl(version: int, entries, enabled: int = 1, extra: int | None = 0) -> bytes:
    out = bytearray()
    out += b"ADL\x00"
    out += struct.pack("<ii", version, len(entries))
    for lines, voices in entries:
        out += struct.pack("<i", len(lines))
        for ln in lines:
            out += pack_cstr(ln)
        out += struct.pack("<i", len(voices))
        if version == 1:
            for v in voices:
                out += pack_cstr(v)
        else:
            for v in voices:
                out += struct.pack("<i", v)
    out += struct.pack("<B", enabled)
    if extra is not None:
        out += struct.pack("<i", extra)
    while len(out) % 4 != 0:
        out += b"\x00"
    return bytes(out)


def pack_motion_list_empty() -> bytes:
    # cur_count = 0, paused_stack_depth = 0
    return struct.pack("<ii", 0, 0)


def pack_char_prop_bgr(face, size, r, g, b, bold, edge, er, eg, eb) -> bytes:
    # Native CCharSpriteProperty: face, size, B, G, R, bold, edge, eB, eG, eR
    return struct.pack("<iiiiiffiii", face, size, b, g, r, bold, edge, eb, eg, er)


def pack_gui_model(
    pos_x=0.0, pos_y=0.0, pos_z=0, origin=1, show=1, alpha=255,
    parent_no=0, children=(), alpha_clipper=0, link_no=0,
    scroll=(0, 0, 0), checkbox_link=0, sounds=(b"", b"", b"", b""),
    clickable=0, pass_cursor=0, draggable=0, pixel_decide=0, pos_for_rate=0,
) -> bytes:
    out = bytearray()
    out += struct.pack("<iBBffiBiB", -1, 1, 0, pos_x, pos_y, pos_z, origin, show, 0)
    out += struct.pack("<i", alpha)
    out += struct.pack("<iii", 0, 0, 0)         # add_color RGB
    out += struct.pack("<iii", 255, 255, 255)   # mul_color RGB
    out += struct.pack("<i", 0)                 # draw_filter
    out += struct.pack("<ff", 1.0, 1.0)         # mag
    out += struct.pack("<fff", 0.0, 0.0, 0.0)   # rot
    out += struct.pack("<iiii", 0, 0, 0, 0)     # margins
    out += struct.pack("<ii", alpha_clipper, link_no)
    out += struct.pack("<iii", *scroll)
    out += struct.pack("<iiBi", checkbox_link, 1, 0, 1)  # checkbox, tex_filter, mipmap, speedup
    out += struct.pack("<ii", parent_no, len(children))
    for ch in children:
        out += struct.pack("<i", ch)
    out += struct.pack("<ii", 0, 0)             # motion_time, motion_end_time
    for _ in range(11):
        out += pack_motion_list_empty()
    out += struct.pack("<ii", 0, 0)             # vib_off_x, vib_off_y
    for _ in range(11):
        out += pack_motion_list_empty()
    out += struct.pack("<ii", 0, 0)             # paused_motion_time_stack, paused_motion_end_time_stack
    out += struct.pack("<BBBBB", clickable, pass_cursor, draggable, pixel_decide, pos_for_rate)
    for s in sounds:
        out += pack_cstr(s)
    out += struct.pack("<iiii", 0, 0, 0, 0)     # reset_timer_by_change_input_status
    return bytes(out)


def pack_cg_sprite(cg_name: bytes = b"", deform: int = 0, area=(0, 0, 0, 0)) -> bytes:
    return struct.pack("<i", 11) + pack_cstr(cg_name) + struct.pack("<iiiii", deform, *area)


def pack_text_sprite(text: bytes, r, g, b, bold, edge, er, eg, eb, char_sp=2, line_sp=4, area=(0, 0, 0, 0)) -> bytes:
    out = bytearray()
    out += struct.pack("<i", 13)
    out += pack_char_prop_bgr(0, 24, r, g, b, bold, edge, er, eg, eb)
    out += struct.pack("<ii", char_sp, line_sp)
    out += pack_char_prop_bgr(0, 12, 255, 255, 255, 0.0, 0.0, 0, 0, 0)
    out += struct.pack("<ii", 0, 0)
    out += struct.pack("<Biii", 0, 0, 0, 0)     # count_return, elapsed, show_time, text_pos
    out += struct.pack("<iiii", *area)
    out += struct.pack("<i", 0)                 # highlight_count
    out += pack_cstr(text)
    out += struct.pack("<BB", 0, 1)             # enable_tag, enable_dash_join
    return bytes(out)


def pack_cproc_sprite(ops: list[bytes], area=(0, 0, 0, 0)) -> bytes:
    out = bytearray()
    out += struct.pack("<ii", 18, len(ops))
    for op in ops:
        out += op
    out += struct.pack("<iiii", *area)
    return bytes(out)


def pack_rect_sprite(pts, custom=1, area=(0, 0, 0, 0)) -> bytes:
    return struct.pack("<iB8f4i", 17, custom, *pts, *area)


def pack_ll_parts_component(states_4) -> bytes:
    assert len(states_4) == 4
    out = bytearray()
    out += struct.pack("<iBi", 10, 1, 4)
    for st in states_4:
        out += st
    return bytes(out)


def pack_controller(input_root: int, ctrl_id: int) -> bytes:
    return struct.pack("<iiBBii", input_root, ctrl_id, 1, 0, 0, 0)


def pack_native_parts_scene(parts_entries, overlay=(1000010001, 1000010000),
                            ctrls=((1000010004, 1000010003),), active_ctrl=1000010003,
                            click_miss=b"click_miss_se",
                            is_motion=0, motion_time=0, motion_end_time=0) -> bytes:
    raw = bytearray()
    raw += struct.pack("<i", 7)                 # version 7
    raw += struct.pack("<Bii", is_motion, motion_time, motion_end_time)
    raw += pack_motion_list_empty()
    raw += pack_motion_list_empty()
    raw += pack_motion_list_empty()
    raw += struct.pack("<iii", 0, 0, 0)         # paused stacks (v7 has 3)
    raw += pack_cstr(click_miss)
    raw += struct.pack("<i", 0)                 # clipper_cnt
    raw += struct.pack("<i", len(parts_entries))
    for pno, payload in parts_entries:
        raw += struct.pack("<ii", 1, pno)
        raw += payload
    raw += struct.pack("<i", active_ctrl)
    raw += pack_controller(*overlay)
    raw += struct.pack("<i", len(ctrls))
    for c in ctrls:
        raw += pack_controller(*c)
    raw += struct.pack("<iii", 0, 0, 0)         # q1, q2 (v6+), activities
    comp = zlib.compress(bytes(raw), 6)
    out = struct.pack("<I", len(raw)) + comp
    while len(out) % 4 != 0:
        out += b"\x00"
    return out


def pack_native_single_part(payload: bytes) -> bytes:
    raw = struct.pack("<i", 7) + payload
    comp = zlib.compress(raw, 6)
    out = struct.pack("<I", len(raw)) + comp
    while len(out) % 4 != 0:
        out += b"\x00"
    return out


def bytes_to_c_int32_array(name: str, data: bytes) -> str:
    assert len(data) % 4 == 0
    words = struct.unpack(f"<{len(data) // 4}i", data)
    vals = ", ".join(str(w) for w in words)
    return f"static const int32_t {name}[] = {{ {vals} }};\n"


class Rance03PcSaveRegressionTests(unittest.TestCase):
    def test_anteater_native_packed_adl_v0_v1_and_rollback(self):
        # Native PC v1 (string voices) including 0-line entry & >1000 entries truncation
        v1_small = pack_native_adl(
            1,
            [
                ([b"line0_a", b"line0_b"], [b"10094"]),
                ([], []),  # 0-line guard -> must allocate 1 empty line
                ([b"last_line"], [b"10829", b"10830"]),
            ],
            enabled=1,
            extra=0,
        )
        v1_big_entries = [([f"msg_{i}".encode("ascii")], [f"v_{i}".encode("ascii")]) for i in range(1005)]
        v1_big = pack_native_adl(1, v1_big_entries, enabled=0, extra=0)
        v0_int = pack_native_adl(0, [([b"v0_text"], [42, 99])], enabled=1, extra=None)
        v1_corrupt = v1_small[:-4]  # truncated tail

        harness = (
            """
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "vm/heap.h"
#include "vm/page.h"

struct ain *ain = NULL;
static struct ain mock_ain;

void *file_read(const char *path, size_t *len) { (void)path; if (len) *len = 0; return NULL; }
void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
void static_library_replace(struct static_library *lib, const char *name, void *fun) { (void)lib; (void)name; (void)fun; }
int ain_get_library(struct ain *a, const char *n) { (void)a;(void)n; return -1; }
int ain_get_library_function(struct ain *a, int l, const char *n) { (void)a;(void)l;(void)n; return -1; }
int ain_get_struct(struct ain *a, char *n) { (void)a;(void)n; return -1; }
enum ain_data_type array_type(enum ain_data_type t) { return t; }

struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type;
    p->index = type_index;
    p->nr_vars = nr_vars;
    return p;
}
void free_page(struct page *page) { free(page); }
void delete_page_vars(struct page *page) { (void)page; }
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type data_type, int struct_type, bool init_structs) {
    (void)struct_type; (void)init_structs;
    struct page *p = alloc_page(ARRAY_PAGE, data_type, dims[0].i);
    p->a_type = data_type;
    p->array.rank = rank;
    return p;
}
int heap_alloc_page(struct page *p) { (void)p; return 0; }
struct page *heap_get_page(int slot) { (void)slot; return NULL; }
int heap_alloc_string(struct string *s) { (void)s; return 0; }
struct string *heap_get_string(int slot) { (void)slot; return &EMPTY_STRING; }
int heap_alloc_slot(enum vm_pointer_type t) { (void)t; return 0; }
struct vm_pointer *heap = NULL;

#include "hll/iarray.c"
#include "hll/AnteaterADVEngine.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT;
    p->array.rank = 1;
    for (int i = 0; i < count; i++)
        p->values[i].i = words[i];
    return p;
}
"""
            + bytes_to_c_int32_array("adl_v1_small", v1_small)
            + bytes_to_c_int32_array("adl_v1_big", v1_big)
            + bytes_to_c_int32_array("adl_v0_int", v0_int)
            + bytes_to_c_int32_array("adl_v1_corrupt", v1_corrupt)
            + """
int main(void) {
    ain = &mock_ain;

    /* 1. Native PC v1 with string voices + empty-line safety */
    adv_string_voices = true;
    struct page *p1 = make_int_array(adl_v1_small, (int)(sizeof(adl_v1_small) / sizeof(adl_v1_small[0])));
    assert(ADVLogList_Load(&p1));
    assert(ADVLogList_IsEnable() == true);
    assert(ADVLogList_GetNumofADVLog() == 3);
    assert(ADVLogList_GetNumofADVLogText(0) == 2);
    struct string *s = ADVLogList_GetADVLogText_value(0, 0);
    assert(strcmp(s->text, "line0_a") == 0); free_string(s);
    s = ADVLogList_GetADVLogText_value(0, 1);
    assert(strcmp(s->text, "line0_b") == 0); free_string(s);
    assert(ADVLogList_GetNumofADVLogVoice(0) == 1);
    s = ADVLogList_GetADVLogVoice_value(0, 0);
    assert(strcmp(s->text, "10094") == 0); free_string(s);
    /* Entry 1 had 0 lines on disk -> guarded to 1 empty line */
    assert(ADVLogList_GetNumofADVLogText(1) == 1);
    s = ADVLogList_GetADVLogText_value(1, 0);
    assert(strcmp(s->text, "") == 0); free_string(s);
    assert(ADVLogList_GetNumofADVLogVoice(2) == 2);
    s = ADVLogList_GetADVLogVoice_value(2, 1);
    assert(strcmp(s->text, "10830") == 0); free_string(s);

    /* 2. Corrupt buffer must FAIL and preserve live log state untouched */
    struct page *p_bad = make_int_array(adl_v1_corrupt, (int)(sizeof(adl_v1_corrupt) / sizeof(adl_v1_corrupt[0])));
    assert(!ADVLogList_Load(&p_bad));
    assert(ADVLogList_IsEnable() == true);
    assert(ADVLogList_GetNumofADVLog() == 3);
    s = ADVLogList_GetADVLogText_value(0, 0);
    assert(strcmp(s->text, "line0_a") == 0); free_string(s);

    /* 3. >1000 entries truncates oldest 5, keeps most recent 1000, restores enabled=0 */
    struct page *p_big = make_int_array(adl_v1_big, (int)(sizeof(adl_v1_big) / sizeof(adl_v1_big[0])));
    assert(ADVLogList_Load(&p_big));
    assert(ADVLogList_IsEnable() == false);
    assert(ADVLogList_GetNumofADVLog() == 1000);
    s = ADVLogList_GetADVLogText_value(0, 0);
    assert(strcmp(s->text, "msg_5") == 0); free_string(s);
    s = ADVLogList_GetADVLogText_value(999, 0);
    assert(strcmp(s->text, "msg_1004") == 0); free_string(s);
    s = ADVLogList_GetADVLogVoice_value(999, 0);
    assert(strcmp(s->text, "v_1004") == 0); free_string(s);

    /* 4. Native PC v0 (int voices) */
    adv_string_voices = false;
    struct page *p_v0 = make_int_array(adl_v0_int, (int)(sizeof(adl_v0_int) / sizeof(adl_v0_int[0])));
    assert(ADVLogList_Load(&p_v0));
    assert(ADVLogList_IsEnable() == true);
    assert(ADVLogList_GetNumofADVLog() == 1);
    assert(ADVLogList_GetNumofADVLogVoice(0) == 2);
    assert(ADVLogList_GetADVLogVoice(0, 0) == 42);
    assert(ADVLogList_GetADVLogVoice(0, 1) == 99);

    /* 5. Native PC packed ADL v1 save/load round-trip (Rance 03 / Evenicle) */
    adv_string_voices = true;
    adv_has_window = true;
    ADVLogList_Clear();
    struct string *hello = make_string("xsys4_ok", 8);
    AnteaterADVEngine_ADVLogList_AddText_val_with_window(hello, 7);
    free_string(hello);
    struct string *vstr = make_string("vo_77", 5);
    ADVLogList_AddVoice_str(vstr);
    free_string(vstr);
    struct page *saved = NULL;
    assert(ADVLogList_Save(&saved));
    /* Must emit native packed "ADL\0" v1 (NOT unpacked v2)! */
    assert(saved && saved->nr_vars >= 4);
    assert((uint32_t)saved->values[0].i == 0x004c4441u);
    assert(saved->values[1].i == 1);
    assert(saved->values[2].i == 1);
    ADVLogList_Clear();
    assert(ADVLogList_Load(&saved));
    assert(ADVLogList_GetNumofADVLog() == 1); /* no bogus blank page 0 prepended */
    assert(current_window == 7);
    s = ADVLogList_GetADVLogText_value(0, 0);
    assert(strcmp(s->text, "xsys4_ok") == 0); free_string(s);
    s = ADVLogList_GetADVLogVoice_value(0, 0);
    assert(strcmp(s->text, "vo_77") == 0); free_string(s);

    /* 6. Native PC unpacked ADL v0 save uses 1 sign-extended byte per int32 + trailing m_nCurrentWindow */
    adv_string_voices = false;
    adv_has_window = true;
    ADVLogList_Clear();
    const char sjis_hi[4] = { (char)0x82, (char)0xa0, 'Z', 0 };
    struct string *s_cjk = make_string(sjis_hi, 3);
    AnteaterADVEngine_ADVLogList_AddText_with_window(&s_cjk, 3);
    free_string(s_cjk);
    ADVLogList_AddVoice(555);
    struct page *saved_v0 = NULL;
    assert(ADVLogList_Save(&saved_v0));
    assert(saved_v0 && saved_v0->nr_vars >= 14);
    assert(saved_v0->values[0].i == 'A' && saved_v0->values[1].i == 'D' && saved_v0->values[2].i == 'L' && saved_v0->values[3].i == 0);
    assert(saved_v0->values[4].i == 0); /* version 0 */
    assert(saved_v0->values[7].i == (int32_t)(int8_t)0x82);
    assert(saved_v0->values[8].i == (int32_t)(int8_t)0xa0);
    assert(saved_v0->values[9].i == 'Z' && saved_v0->values[10].i == 0);
    assert(saved_v0->values[saved_v0->nr_vars - 1].i == 3); /* m_nCurrentWindow */
    ADVLogList_Clear();
    assert(ADVLogList_Load(&saved_v0));
    assert(current_window == 3);
    s = ADVLogList_GetADVLogText_value(0, 0);
    assert(s->size == 3 && memcmp(s->text, sjis_hi, 3) == 0); free_string(s);
    assert(ADVLogList_GetADVLogVoice(0, 0) == 555);

    free_page(p1); free_page(p_bad); free_page(p_big); free_page(p_v0); free_page(saved); free_page(saved_v0);
    ADVLogList_Clear();
    printf("ADL_OK\\n");
    return 0;
}
"""
        )

        out = compile_and_run(
            harness,
            extra_sources=[
                LIBSYS4_SRC / "string.c",
                LIBSYS4_SRC / "system.c",
                LIBSYS4_SRC / "hashtable.c",
                LIBSYS4_SRC / "utfsjis.c",
            ],
            extra_flags=[
                "-DUSE_GLES",
                f"-I{ROOT / 'include'}",
                f"-I{ROOT / 'src'}",
                f"-I{LIBSYS4_INC}",
                "-I/usr/include/SDL2",
            ],
            extra_libs=["-lSDL2"],
        )
        self.assertIn("ADL_OK", out)

    def test_parts_native_scene_backscene_single_part_and_rollback(self):
        # Build a rich native PC PartsEngine v7 scene exercising:
        # - Controller roots (overlay 1000010000/1000010001, main 1000010003/1000010004)
        # - 1-based CLLParts states[0..3] & sound_names[0..3]
        # - BGR CCharSpriteProperty vs RGB CConstructionProcess DrawText
        # - Src-before-Dest CutCG wire order (op 12 CopyCutCG, op 13 StretchDrawCutCG)
        # - 0 -> -1 (pending_parent, linked_to) vs 0 -> 0 (alpha_clipper, scroll_links, checkbox)
        # - linked_from back-pointer & ordered children + controller_no propagation
        empty_cg = pack_cg_sprite(b"")
        overlay_root = pack_gui_model(pos_x=0.0, pos_y=0.0, show=1, parent_no=0) + pack_ll_parts_component([empty_cg]*4)
        overlay_in = pack_gui_model(pos_x=0.0, pos_y=0.0, show=1, parent_no=1000010000) + pack_ll_parts_component([
            empty_cg, pack_rect_sprite((0, 0, 1024, 0, 0, 768, 1024, 768)), empty_cg, empty_cg
        ])
        ctrl_root = pack_gui_model(pos_x=10.0, pos_y=20.0, show=1, parent_no=0, children=(101, 102)) + pack_ll_parts_component([empty_cg]*4)
        ctrl_in = pack_gui_model(pos_x=0.0, pos_y=0.0, show=1, parent_no=1000010003) + pack_ll_parts_component([
            empty_cg, pack_rect_sprite((0, 0, 1024, 0, 0, 768, 1024, 768)), empty_cg, empty_cg
        ])

        # Part 101: CTextSprite in state[1] (sentinel state[0] must be ignored!), BGR color (R=12, G=34, B=56), edge (eR=78, eG=90, eB=123), linked_to=102, alpha_clipper=0
        p101 = pack_gui_model(
            pos_x=50.0, pos_y=60.0, pos_z=5, origin=5, show=1, alpha=200,
            parent_no=1000010003, alpha_clipper=0, link_no=102,
            sounds=(b"ignored_s0", b"s_def", b"s_hov", b"s_clk"),
        ) + pack_ll_parts_component([
            pack_cg_sprite(b"SHOULD_BE_IGNORED"),
            pack_text_sprite(b"hello_bgr", r=12, g=34, b=56, bold=0.5, edge=2.0, er=78, eg=90, eb=123, char_sp=3, line_sp=7),
            empty_cg,
            empty_cg,
        ])

        # Part 102: CConstructionSprite with Create(64,32), CopyText (RGB R=11,G=22,B=33, eR=44,eG=55,eB=66), CopyCutCG (SRC before DEST!), StretchDrawCutCG
        op_create = struct.pack("<iii", 0, 64, 32)
        op_copy_text = (
            struct.pack("<iii", 8, 5, 6)
            + pack_cstr(b"cp_rgb")
            + struct.pack("<iiiiifiiifii", 1, 18, 11, 22, 33, 0.25, 44, 55, 66, 1.5, 2, 4)
        )
        op_copy_cut = struct.pack("<i", 12) + pack_cstr(b"atlas_cg") + struct.pack("<iiiiiiiii", 1, 2, 16, 17, 100, 200, 16, 17, 0)
        op_stretch_cut = struct.pack("<i", 13) + pack_cstr(b"atlas_cg") + struct.pack("<iiiiiiiii", 3, 4, 10, 12, 50, 60, 20, 24, 1)
        p102 = pack_gui_model(
            pos_x=100.0, pos_y=120.0, pos_z=10, origin=1, show=1, alpha=255,
            parent_no=1000010003, alpha_clipper=101, link_no=0,
        ) + pack_ll_parts_component([
            empty_cg,
            pack_cproc_sprite([op_create, op_copy_text, op_copy_cut, op_stretch_cut], area=(2, 3, 40, 20)),
            empty_cg,
            empty_cg,
        ])

        scene_buf = pack_native_parts_scene([
            (1000010000, overlay_root),
            (1000010001, overlay_in),
            (1000010003, ctrl_root),
            (1000010004, ctrl_in),
            (102, p102),  # intentionally out of order before 101 to verify children_parts_no ordering!
            (101, p101),
        ], is_motion=1, motion_time=250, motion_end_time=1000)
        corrupt_scene_buf = scene_buf[:-8]
        single_part_buf = pack_native_single_part(p101)

        # Reuse minimal mock environment compatible with parts.c + texture.c + save.c
        harness = (
            """
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/string.h"
#include "asset_manager.h"
#include "gfx/gfx.h"
#include "gfx/font.h"
#include "movie.h"
#include "parts.h"
#include "parts/parts_internal.h"
#include "reign.h"
#include "sact.h"
#include "scene.h"
#include "vm/heap.h"
#include "vm/page.h"
#include "xsystem4.h"

struct ain *ain = NULL;
static struct ain mock_ain = { .version = 6 };
struct config config = { .view_width = 1024, .view_height = 768 };
bool game_rance10 = false;
bool game_okusama = false;
bool parts_began_click = false;
float parts_message_window_mul_color_rate = 1.0f;
float parts_message_window_alpha_rate = 1.0f;

void glBindTexture(GLenum target, GLuint tex) { (void)target;(void)tex; }
void glGetTexParameteriv(GLenum target, GLenum pname, GLint *params) { (void)target;(void)pname; *params = GL_LINEAR; }
void glTexParameteri(GLenum target, GLenum pname, GLint param) { (void)target;(void)pname;(void)param; }
void glGetIntegerv(GLenum pname, GLint *params) { (void)pname; *params = 0; }
void glGenerateMipmap(GLenum target) { (void)target; }
bool gfx_texture_is_alive(Texture *t) { return t && t->handle != 0; }
void *gfx_get_pixels(Texture *t) { (void)t; return NULL; }
bool parts_input_is_busy(void) { return false; }
void PE_UpdateInputState(int t) { (void)t; }
void PE_ReleaseActivities(void) {}
void parts_text_rerender_all(struct parts *p, struct parts_text *t) { (void)p;(void)t; }
void parts_text_flush_idle_glyphs(void) {}
void parts_widget_rebuild_label(struct parts *p) { (void)p; }
void parts_scrollbar_hitbox(struct parts *p, int st, Rectangle *r) { (void)p;(void)st; memset(r, 0, sizeof(*r)); }
bool parts_message_window_update(struct parts *p, int ms) { (void)p;(void)ms; return false; }
void parts_message_window_rebuild_text(struct parts *p) { (void)p; }
void parts_message_window_free(struct parts *p) { (void)p; }
void parts_message_window_create(struct parts *p) { (void)p; }
void parts_widget_create(struct parts *p) { (void)p; }
void parts_checkbox_create(struct parts *p) { (void)p; }
void parts_panel_create(struct parts *p) { (void)p; }
void parts_scrollbar_create(struct parts *p, bool h) { (void)p;(void)h; }
void parts_sliderbar_create(struct parts *p, bool h) { (void)p;(void)h; }
bool parts_flat_hittest(struct parts_flat *f, float x, float y) { (void)f;(void)x;(void)y; return false; }
void parts_flat_recover_widget_skin(struct parts_flat *f, bool s) { (void)f;(void)s; }
void parts_update_layout_tree(struct parts *p) { (void)p; }
void parts_get_layout_size(struct parts *p, int *w, int *h) { (void)p; *w = 0; *h = 0; }
void parts_scrollbar_update_links(void) {}
void parts_scrollbar_notify_changes(void) {}
bool parts_cg_async_is_enabled(void) { return false; }
void parts_text_set_cache_limit(int n) { (void)n; }
void parts_cproc_set_cache_budget(size_t b, int n) { (void)b;(void)n; }
void parts_flat_set_idle_limit(int n) { (void)n; }
void parts_flat_set_idle_vram_budget(size_t b) { (void)b; }

void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
bool scene_is_dirty = false;
uint64_t parts_render_gen = 1;
enum ain_data_type array_type(enum ain_data_type t) { return t; }
void *file_read(const char *path, size_t *len) { (void)path; if (len) *len = 0; return NULL; }
char *savedir_path(const char *filename) { return strdup(filename ? filename : ""); }
struct cg *cg_load_file(const char *path) { (void)path; return NULL; }
const char *display_sjis0(const char *s) { return s ? s : ""; }
void audio_update(void) {}
bool gfx_remap_texture(struct texture *t) { return t && t->handle != 0; }
struct parts_state *parts_display_state(struct parts *p) { return &p->states[p->state]; }
struct sact_sprite *sact_try_get_sprite(int sp) { (void)sp; return NULL; }
struct RE_plugin *RE_get_plugin(int p) { (void)p; return NULL; }
void RE_plugin_save(struct RE_plugin *p, struct iarray_writer *w) { (void)p;(void)w; }
bool RE_plugin_load(struct RE_plugin *p, struct iarray_reader *r) { (void)p;(void)r; return false; }
struct RE_plugin *RE_plugin_new(enum RE_plugin_version v) { (void)v; return NULL; }
bool RE_plugin_bind(struct RE_plugin *p, int sp) { (void)p;(void)sp; return false; }
void parts_text_set_cache_limit(int n);
void scene_register_sprite(struct sprite *sp) { (void)sp; }
void scene_unregister_sprite(struct sprite *sp) { (void)sp; }
bool scene_sprite_check_z_order(struct sprite *sp, int z, int z2) { (void)sp;(void)z;(void)z2; return true; }
void scene_set_sprite_z(struct sprite *sp, int z) { sp->z = z; }
void scene_set_sprite_z2(struct sprite *sp, int z, int z2) { sp->z = z; sp->z2 = z2; }
void gfx_init_texture_blank(Texture *dst, int w, int h) { dst->handle = 1; dst->w = w; dst->h = h; }
void gfx_init_texture_with_cg(Texture *dst, struct cg *cg) { dst->handle = 1; dst->w = cg->metrics.w; dst->h = cg->metrics.h; }
void gfx_init_texture_with_pixels(Texture *dst, int w, int h, void *px) { (void)px; dst->handle = 1; dst->w = w; dst->h = h; }
void gfx_delete_texture(Texture *t) { memset(t, 0, sizeof(*t)); }
void gfx_copy_main_surface(Texture *dst) { (void)dst; }
bool gfx_set_antialias(bool on) { (void)on; return false; }
void gfx_copy_with_alpha_map(Texture *dst, int dx, int dy, Texture *src, int sx, int sy, int w, int h) { (void)dst;(void)dx;(void)dy;(void)src;(void)sx;(void)sy;(void)w;(void)h; }
void gfx_render_texture(Texture *t, Rectangle *r) { (void)t;(void)r; }
void gfx_fill(Texture *dst, int x, int y, int w, int h, int r, int g, int b) { (void)dst;(void)x;(void)y;(void)w;(void)h;(void)r;(void)g;(void)b; }
void gfx_fill_amap(Texture *dst, int x, int y, int w, int h, int a) { (void)dst;(void)x;(void)y;(void)w;(void)h;(void)a; }
void gfx_fill_with_alpha(Texture *dst, int x, int y, int w, int h, int r, int g, int b, int a) { (void)dst;(void)x;(void)y;(void)w;(void)h;(void)r;(void)g;(void)b;(void)a; }
float gfx_size_text(struct text_style *ts, const char *str) { (void)ts; return (float)strlen(str) * 8.0f; }
int gfx_render_text(Texture *dst, float x, int y, char *msg, struct text_style *ts, bool blend) { (void)dst;(void)x;(void)y;(void)msg;(void)ts;(void)blend; return 16; }
bool gfx_set_font_size(unsigned size) { (void)size; return true; }
bool gfx_set_font_face(enum font_face face) { (void)face; return true; }
bool gfx_set_font_weight(int weight) { (void)weight; return true; }
bool gfx_set_font_underline(bool on) { (void)on; return true; }
bool gfx_set_font_strikeout(bool on) { (void)on; return true; }
bool gfx_set_font_space(int space) { (void)space; return true; }
bool gfx_set_font_color(SDL_Color color) { (void)color; return true; }
void gfx_set_font_name(const char *name) { (void)name; }
void gfx_set_font_scale_x(float s) { (void)s; }
void gfx_set_font_space_scale_x(float s) { (void)s; }
struct cg *asset_cg_load(int no) { (void)no; return NULL; }
struct cg *asset_cg_load_by_name(const char *name, int *id_out) { (void)name;(void)id_out; return NULL; }
struct archive_data *asset_get(enum asset_type t, int no) { (void)t;(void)no; return NULL; }
struct archive_data *asset_get_by_name(enum asset_type t, const char *name, int *id_out) { (void)t;(void)name;(void)id_out; return NULL; }
bool asset_exists(enum asset_type t, int no) { (void)t;(void)no; return false; }
bool asset_exists_by_name(enum asset_type t, const char *name, int *id_out) { (void)t;(void)name;(void)id_out; return false; }
void cg_free(struct cg *cg) { free(cg); }
void audio_se_play(int ch, int no, int vol) { (void)ch;(void)no;(void)vol; }
bool audio_se_is_playing(int ch) { (void)ch; return false; }
void audio_se_stop(int ch) { (void)ch; }
bool sact_is_sprite_valid(int sp) { (void)sp; return false; }
Texture *sact_get_sprite_texture(int sp) { (void)sp; return NULL; }
int sact_SP_Delete(int sp) { (void)sp; return 1; }
int sact_SP_GetUnuseNum(int min) { return min; }
void movie_free(struct movie_context *mc) { (void)mc; }
struct movie_context *movie_load(const char *fn) { (void)fn; return NULL; }
bool movie_play(struct movie_context *mc) { (void)mc; return false; }
bool movie_is_end(struct movie_context *mc) { (void)mc; return true; }
bool movie_draw(struct movie_context *mc, struct sact_sprite *sp) { (void)mc;(void)sp; return false; }
int movie_get_position(struct movie_context *mc) { (void)mc; return 0; }
bool movie_set_volume(struct movie_context *mc, int v) { (void)mc;(void)v; return false; }
void reign_delete_plugin(int p) { (void)p; }
bool reign_render_plugin(int p, int sp) { (void)p;(void)sp; return false; }
struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type; p->index = type_index; p->nr_vars = nr_vars; return p;
}
void free_page(struct page *p) { free(p); }
void delete_page_vars(struct page *p) { (void)p; }
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type dt, int st, bool init) {
    (void)st;(void)init;
    struct page *p = alloc_page(ARRAY_PAGE, dt, dims[0].i);
    p->a_type = dt; p->array.rank = rank; return p;
}
int heap_alloc_page(struct page *p) { (void)p; return 0; }
struct page *heap_get_page(int s) { (void)s; return NULL; }
int heap_alloc_string(struct string *s) { (void)s; return 0; }
struct string *heap_get_string(int s) { (void)s; return &EMPTY_STRING; }
int heap_alloc_slot(enum vm_pointer_type t) { (void)t; return 0; }
struct vm_pointer *heap = NULL;
void vm_time_sleep(int ms) { (void)ms; }
bool modifier_is_ui_scale_active(void) { return false; }
int modifier_get_ui_scale_pct(void) { return 100; }
int modifier_get_game_font_scale_pct(void) { return 100; }
struct string *string_format(struct string *fmt, union vm_value arg, enum string_format_type type) { (void)arg;(void)type; return string_dup(fmt); }
void parts_widget_restore_plain_skin(struct parts *p, struct parts_state *s, int i, bool c) { (void)p;(void)s;(void)i;(void)c; }
struct text_style parts_get_effective_text_style(const struct text_style *src) { return *src; }
float gfx_size_char(struct text_style *ts, const char *ch) { (void)ts;(void)ch; return 8.0f; }
void gfx_init_texture_rgba(Texture *dst, int w, int h, SDL_Color color) { (void)color; dst->handle = 1; dst->w = w; dst->h = h; }
void gfx_begin_draw_target(Texture *dst) { (void)dst; }
void gfx_end_draw_target(void) {}
float gfx_render_textf(Texture *dst, float x, int y, char *msg, struct text_style *ts, bool blend) { (void)dst;(void)x;(void)y;(void)msg;(void)ts;(void)blend; return 16.0f; }
static Texture mock_main_surface = { .handle = 1, .w = 1024, .h = 768 };
Texture *gfx_main_surface(void) { return &mock_main_surface; }
void gfx_copy_stretch_with_alpha_map(Texture *d, int dx, int dy, int dw, int dh, Texture *s, int sx, int sy, int sw, int sh) { (void)d;(void)dx;(void)dy;(void)dw;(void)dh;(void)s;(void)sx;(void)sy;(void)sw;(void)sh; }
int gfx_save_texture(Texture *t, const char *path, enum cg_type fmt) { (void)t;(void)path;(void)fmt; return 1; }
void gfx_register_reset_callback(void (*cb)(void *), void *u) { (void)cb;(void)u; }
uint64_t asset_cg_archive_gen(void) { return 0; }
void asset_cg_set_base_cache_budget(size_t b) { (void)b; }
bool asset_cg_supports_name(void) { return true; }
void asset_cg_clear_base_cache(void) {}
struct page *array_pushback(struct page *dst, union vm_value v, enum ain_data_type dt, int st) { (void)v;(void)dt;(void)st; return dst; }
int sact_init(int n, enum sprite_engine_type e) { (void)n;(void)e; return 1; }
void sact_ModuleFini(void) {}
struct sact_sprite *sact_create_sprite(int sp, int w, int h, int r, int g, int b, int a) { (void)sp;(void)w;(void)h;(void)r;(void)g;(void)b;(void)a; return NULL; }
Texture *sprite_get_texture(struct sact_sprite *sp) { (void)sp; return NULL; }
int ReignEngine_create_plugin(enum RE_plugin_version v) { (void)v; return -1; }
int ReignEngine_create_plugin_at(int h, enum RE_plugin_version v) { (void)h;(void)v; return -1; }
bool ReignEngine_BindPlugin(int h, int sp) { (void)h;(void)sp; return false; }
bool ReignEngine_ReleasePlugin(int h) { (void)h; return true; }

/* Parts module stubs (recording construction ops for inspection!) */
static struct parts_cp_op captured_ops[16];
static int captured_op_count = 0;
static struct string *captured_click_miss = NULL;
static int captured_text_calls = 0;
static struct text_style captured_text_style;
static char captured_text_str[64];
static bool captured_motion_active = false;
static int captured_motion_t = -1;
static int captured_motion_end_t = -1;
static int captured_motion_restore_calls = 0;

void parts_render_init(void) {}
void parts_render_update(void) {}
bool parts_is_dirty(void) { return false; }
void parts_engine_dirty(void) {}
void parts_engine_clean(void) {}
void parts_dirty(struct parts *p) { (void)p; }
void parts_sprite_render(struct sprite *sp) { (void)sp; }
void parts_render_pass_begin(void) {}
void parts_render_pass_end(void) {}
bool parts_render_pass_suspend(void) { return false; }
void parts_render_pass_resume(bool w) { (void)w; }
bool parts_sprite_is_fullscreen_opaque(struct sprite *sp) { (void)sp; return false; }
bool parts_cg_on_screen(struct parts *p, struct parts_common *c) { (void)p;(void)c; return true; }
void parts_render(struct parts *p) { (void)p; }
void parts_render_family(struct parts *p) { (void)p; }
void parts_debug_init(void) {}
cJSON *parts_engine_to_json(struct sprite *sp, bool v) { (void)sp;(void)v; return NULL; }
cJSON *parts_sprite_to_json(struct sprite *sp, bool v) { (void)sp;(void)v; return NULL; }
static bool stub_enable_input = true;
bool PE_IsEnableInput(void) { return stub_enable_input; }
void PE_SetEnableInput(bool e) { stub_enable_input = e; }
void parts_input_reset_part(struct parts *p) { (void)p; }
void parts_input_reset(void) {}
void parts_input_save_state(struct iarray_writer *w) { (void)w; }
void parts_input_load_state(struct iarray_reader *r, int v) { (void)r;(void)v; }
void parts_input_load_legacy_state(void) { PE_SetEnableInput(true); }
void parts_activities_save(struct iarray_writer *w) { (void)w; }
void parts_activities_load(struct iarray_reader *r) { (void)r; }
void parts_activities_reconcile_legacy(void) {}
int PE_GetSpecialComponentType(int no) { struct parts *p = parts_try_get(no); return p && (p->widget || p->component_type) ? p->component_type : -1; }
void PE_SetSpecialComponentType(int no, int t) { (void)no;(void)t; }
void parts_activity_end_session(void) {}
void parts_scrollbar_end_session(void) {}
void parts_motion_end_session(void) {}
void parts_motion_restore_state(bool active, int t, int end_t) {
    captured_motion_active = active;
    captured_motion_t = t;
    captured_motion_end_t = end_t;
    captured_motion_restore_calls++;
}
void parts_text_end_session(void) {}
void parts_clear_motion(struct parts *p) { (void)p; }
void parts_add_motion(struct parts *p, struct parts_motion *m) { (void)p; free(m); }
void PE_AddMotionSound(int no, int bt) { (void)no;(void)bt; }
void PE_AddMotionSound_name(struct string *name, int bt) { (void)name;(void)bt; }
void PE_ReleaseMessage(void) {}
void PE_SetClickMissSoundName(struct string *name) { if (captured_click_miss) free_string(captured_click_miss); captured_click_miss = string_dup(name); }
struct string *PE_GetClickMissSoundName(void) { return captured_click_miss ? string_ref(captured_click_miss) : string_ref(&EMPTY_STRING); }
void parts_msg_push(struct parts *p, int t, const char *fmt, ...) { (void)p;(void)t;(void)fmt; }
void parts_text_free(struct parts_text *t) { (void)t; }
void parts_text_append(struct parts *p, struct parts_text *t, struct string *txt) {
    (void)p;
    captured_text_calls++;
    captured_text_style = t->ts;
    snprintf(captured_text_str, sizeof(captured_text_str), "%s", txt->text);
}
struct string *parts_text_line_get(struct parts_text_line *l) { (void)l; return string_ref(&EMPTY_STRING); }
void parts_add_cp_op(struct parts_construction_process *c, struct parts_cp_op *op) {
    (void)c;
    if (captured_op_count < 16) captured_ops[captured_op_count++] = *op;
    free(op);
}
bool parts_build_construction_process(struct parts *p, struct parts_construction_process *c) {
    (void)p;
    c->common.w = 64; c->common.h = 32;
    return true;
}
bool parts_clear_construction_process(struct parts_construction_process *c) { (void)c; return true; }
void parts_cproc_cache_clear(void) {}
void parts_flash_free(struct parts_flash *f) { (void)f; }
bool parts_flash_load(struct parts *p, struct parts_flash *f, struct string *n) { (void)p;(void)f;(void)n; return false; }
bool parts_flash_update(struct parts_flash *f, int ms) { (void)f;(void)ms; return false; }
bool parts_flash_seek(struct parts_flash *f, int fr) { (void)f;(void)fr; return false; }
void parts_flat_free(struct parts_flat *f) { (void)f; }
void parts_flat_cache_clear(void) {}
bool parts_flat_load(struct parts *p, struct parts_flat *f, struct string *n) { (void)p;(void)f;(void)n; return false; }
bool parts_flat_is_origin_centered(const struct parts_flat *f) { (void)f; return false; }
bool parts_flat_update(struct parts_flat *f, int ms) { (void)f;(void)ms; return false; }
struct flat_layer_state *parts_flat_layer_state_new(size_t n) { (void)n; return NULL; }
void parts_flat_layer_state_free(struct flat_layer_state *s) { (void)s; }
void parts_flat_clear_emitter_births(struct flat_layer_state *s) { (void)s; }
int parts_flat_find_library(struct flat *fl, const char *n) { (void)fl;(void)n; return -1; }
void parts_do_layout(struct parts *p) { (void)p; }
void parts_widget_free(struct parts *p) { (void)p; }
void parts_widget_rebuild(struct parts *p) { (void)p; }
void parts_widget_get_size(struct parts *p, int *w, int *h) { (void)p; *w = 0; *h = 0; }
void parts_panel_free(struct parts *p) { (void)p; }
void parts_panel_rebuild(struct parts *p) { (void)p; }
void parts_scrollbar_free(struct parts *p) { (void)p; }
void parts_scrollbar_rebuild(struct parts *p) { (void)p; }
bool parts_scrollbar_update(struct parts *p, int ms) { (void)p;(void)ms; return false; }

#include "hll/iarray.c"
#include "parts/parts.c"
#include "parts/texture.c"
#include "parts/save.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT;
    p->array.rank = 1;
    for (int i = 0; i < count; i++)
        p->values[i].i = words[i];
    return p;
}
"""
            + bytes_to_c_int32_array("native_scene_buf", scene_buf)
            + bytes_to_c_int32_array("corrupt_scene_buf", corrupt_scene_buf)
            + bytes_to_c_int32_array("single_part_buf", single_part_buf)
            + """
int main(void) {
    ain = &mock_ain;
    parts_v2 = true;
    PE_Init();

    /* 1. Load native PC v7 PartsScene */
    struct page *p_scene = make_int_array(native_scene_buf, (int)(sizeof(native_scene_buf) / sizeof(native_scene_buf[0])));
    assert(PE_Load(&p_scene));
    assert(captured_click_miss && strcmp(captured_click_miss->text, "click_miss_se") == 0);
    assert(captured_motion_active == true && captured_motion_t == 250 && captured_motion_end_t == 1000);
    int motion_calls_after_fg = captured_motion_restore_calls;

    /* Controller stack */
    assert(ctrl_stack.nr_controllers == 1);
    assert(ctrl_stack.overlay_id == 1000010000);
    assert(ctrl_stack.ids[0] == 1000010003);
    assert(ctrl_stack.active == 0);

    /* Ordered children on controller root 1000010003: 101 BEFORE 102 even though 102 appeared first in slot table */
    struct parts *root = parts_try_get(1000010003);
    assert(root != NULL);
    struct parts *first_ch = TAILQ_FIRST(&root->children);
    assert(first_ch && first_ch->no == 101);
    struct parts *second_ch = TAILQ_NEXT(first_ch, child_list_entry);
    assert(second_ch && second_ch->no == 102);

    /* Part 101 checks: 1-based state/sound mapping, component_type==0 -> GetComponentType==13 (TEXT), BGR->RGB, linked_to */
    struct parts *p101 = parts_try_get(101);
    assert(p101 != NULL);
    assert(p101->component_type == 0);
    assert(PE_GetComponentType(101, 1) == 13); /* CTextSprite, NOT 10! */
    assert(p101->controller_no == 0);
    assert(p101->alpha_clipper_parts_no == 0);
    assert(p101->scroll_links[0] == 0 && p101->checkbox_show_link == 0);
    assert(p101->linked_to == 102);
    assert(strcmp(p101->sound_names[0]->text, "s_def") == 0);
    assert(strcmp(p101->sound_names[1]->text, "s_hov") == 0);
    assert(strcmp(p101->sound_names[2]->text, "s_clk") == 0);
    assert(captured_text_calls == 1);
    assert(strcmp(captured_text_str, "hello_bgr") == 0);
    assert(captured_text_style.color.r == 12 && captured_text_style.color.g == 34 && captured_text_style.color.b == 56);
    assert(captured_text_style.edge_color.r == 78 && captured_text_style.edge_color.g == 90 && captured_text_style.edge_color.b == 123);
    assert(captured_text_style.edge_left == 2.0f);
    assert(captured_text_style.bold_width == 0.5f);

    /* Part 102 checks: linked_from reconstructed, alpha_clipper=101, CConstructionSprite RGB + Src-before-Dest CutCG */
    struct parts *p102 = parts_try_get(102);
    assert(p102 != NULL);
    assert(PE_GetComponentType(102, 1) == 18); /* CConstructionSprite */
    assert(p102->linked_from == 101);
    assert(p102->alpha_clipper_parts_no == 101);
    assert(p102->states[0].cproc.common.surface_area.x == 2 && p102->states[0].cproc.common.surface_area.w == 40);
    assert(captured_op_count == 4);
    assert(captured_ops[0].type == PARTS_CP_CREATE && captured_ops[0].create.w == 64 && captured_ops[0].create.h == 32);
    /* Op 8 CopyText is RGB (NOT BGR!) */
    assert(captured_ops[1].type == PARTS_CP_COPY_TEXT);
    assert(captured_ops[1].text.style.color.r == 11 && captured_ops[1].text.style.color.g == 22 && captured_ops[1].text.style.color.b == 33);
    assert(captured_ops[1].text.style.edge_color.r == 44 && captured_ops[1].text.style.edge_color.g == 55 && captured_ops[1].text.style.edge_color.b == 66);
    assert(captured_ops[1].text.style.edge_left == 1.5f);
    /* Op 12 CopyCutCG & Op 13 StretchDrawCutCG: wire had SRC first, DEST second -> struct has dx/dy/dw/dh and sx/sy/sw/sh swapped correctly! */
    assert(captured_ops[2].type == PARTS_CP_COPY_CUT_CG && captured_ops[2].cut_cg.scale == false);
    assert(captured_ops[2].cut_cg.sx == 1 && captured_ops[2].cut_cg.sy == 2 && captured_ops[2].cut_cg.sw == 16 && captured_ops[2].cut_cg.sh == 17);
    assert(captured_ops[2].cut_cg.dx == 100 && captured_ops[2].cut_cg.dy == 200 && captured_ops[2].cut_cg.dw == 16 && captured_ops[2].cut_cg.dh == 17);
    assert(captured_ops[3].type == PARTS_CP_DRAW_CUT_CG && captured_ops[3].cut_cg.scale == true);
    assert(captured_ops[3].cut_cg.sx == 3 && captured_ops[3].cut_cg.sy == 4 && captured_ops[3].cut_cg.dx == 50 && captured_ops[3].cut_cg.dy == 60);

    /* 2. Corrupt native scene buffer fails WITHOUT destroying live parts */
    struct page *p_bad = make_int_array(corrupt_scene_buf, (int)(sizeof(corrupt_scene_buf) / sizeof(corrupt_scene_buf[0])));
    assert(!PE_Load(&p_bad));
    assert(parts_try_get(101) != NULL);
    assert(parts_try_get(102) != NULL);

    /* 3. PE_LoadBackScene works on native PC buffer without mutating live scene or foreground motion state */
    assert(PE_LoadBackScene(&p_scene));
    assert(parts_get_back_scene() != NULL);
    assert(parts_try_get(101) != NULL);
    assert(captured_motion_restore_calls == motion_calls_after_fg);
    PE_ClearBackScene();

    /* 4. PE_LoadPartsNative works on native PC single-part buffer & rolls back on corrupt */
    struct page *p_one = make_int_array(single_part_buf, (int)(sizeof(single_part_buf) / sizeof(single_part_buf[0])));
    assert(PE_LoadPartsNative(555, &p_one));
    struct parts *p555 = parts_try_get(555);
    assert(p555 != NULL && PE_GetComponentType(555, 1) == 13);
    assert(!PE_LoadPartsNative(555, &p_bad));
    assert(parts_try_get(555) != NULL); /* preserved! */

    /* 5. Existing xsystem4 XPE save/load round-trip unaffected when ain has no PartsEngine HLL */
    struct page *xpe = NULL;
    assert(PE_Save(&xpe));
    assert(xpe->values[0].i == 'X' && xpe->values[1].i == 'P' && xpe->values[2].i == 'E' && xpe->values[3].i == 0);
    parts_release_all();
    assert(parts_try_get(101) == NULL);
    assert(PE_Load(&xpe));
    assert(parts_try_get(101) != NULL && parts_try_get(102) != NULL);

    /* 6. Native PC v7 (Rance 03 / Evenicle) & v0 (Rance 09) runtime PE_Save + PE_SavePartsNative round-trip */
    struct ain_hll_function pe_r03_fns[2] = { { .name = "SaveBackScene" }, { .name = "SetWantSaveBackScene" } };
    struct ain_library pe_r03_lib = { .name = "PartsEngine", .nr_functions = 2, .functions = pe_r03_fns };
    struct ain r03_ain = { .version = 6, .nr_libraries = 1, .libraries = &pe_r03_lib };
    ain = &r03_ain;
    assert(npe_detect_write_profile() == NPE_WRITE_V7_RANCE03);

    /* Reload native scene first so input_roots are populated, then verify zero part growth across Save->Load->Save */
    assert(PE_Load(&p_scene));
    int ir0 = ctrl_stack.input_roots[0];
    int ov_ir0 = ctrl_stack.overlay_input_root;
    assert(ir0 == 1000010004 && ov_ir0 == 1000010001);
    int nparts_before = 0;
    struct parts *pit;
    PARTS_LIST_FOREACH(pit) nparts_before++;

    struct page *nat_v7 = NULL;
    assert(PE_Save(&nat_v7));
    assert(nat_v7 && nat_v7->nr_vars >= 3);
    assert(((uint32_t)nat_v7->values[1].i & 0xffu) == 0x78u); /* native zlib, NOT XPE! */
    parts_release_all();
    assert(PE_Load(&nat_v7));
    assert(ctrl_stack.input_roots[0] == ir0 && ctrl_stack.overlay_input_root == ov_ir0);
    int nparts_after = 0;
    PARTS_LIST_FOREACH(pit) nparts_after++;
    assert(nparts_after == nparts_before);
    assert(parts_try_get(101) != NULL && parts_try_get(102) != NULL);

    /* Single-part native save/load round-trip */
    struct page *nat_one = NULL;
    assert(PE_SavePartsNative(101, &nat_one));
    assert(nat_one && ((uint32_t)nat_one->values[1].i & 0xffu) == 0x78u);
    assert(PE_LoadPartsNative(556, &nat_one));
    assert(parts_try_get(556) != NULL);

    /* Fallback to XPE when a part has an active 3DLayer (plugin >= 0) */
    struct parts *p3d = parts_get(777);
    parts_state_reset(&p3d->states[0], PARTS_3DLAYER);
    p3d->states[0].layer3d.plugin = 3;
    struct page *fallback_xpe = NULL;
    assert(PE_Save(&fallback_xpe));
    assert(fallback_xpe->values[0].i == 'X' && fallback_xpe->values[1].i == 'P' && fallback_xpe->values[2].i == 'E');
    parts_release(777);

    /* PR #218 review regressions:
     * (a) Global input disabled -> PE_Save falls back to XPE; loading a native scene re-enables global input */
    PE_SetEnableInput(false);
    struct page *fb_in = NULL;
    assert(PE_Save(&fb_in));
    assert(fb_in->values[0].i == 'X' && fb_in->values[1].i == 'P' && fb_in->values[2].i == 'E');
    free_page(fb_in);
    assert(PE_Load(&nat_v7));
    assert(PE_IsEnableInput() == true);

    /* (b) Per-part enable_input == false -> PE_Save falls back to XPE */
    struct parts *p101_chk = parts_try_get(101);
    assert(p101_chk != NULL);
    p101_chk->enable_input = false;
    struct page *fb_part_in = NULL;
    assert(PE_Save(&fb_part_in));
    assert(fb_part_in->values[0].i == 'X' && fb_part_in->values[1].i == 'P' && fb_part_in->values[2].i == 'E');
    free_page(fb_part_in);
    p101_chk->enable_input = true;

    /* (c) Stopped or seeked FLAT timeline -> PE_Save falls back to XPE */
    struct parts *pflat = parts_get(778);
    parts_state_reset(&pflat->states[0], PARTS_FLAT);
    pflat->states[0].flat.stopped = true;
    struct page *fb_flat = NULL;
    assert(PE_Save(&fb_flat));
    assert(fb_flat->values[0].i == 'X' && fb_flat->values[1].i == 'P' && fb_flat->values[2].i == 'E');
    free_page(fb_flat);
    pflat->states[0].flat.stopped = false;
    pflat->states[0].flat.begin_seek_frame = 12;
    struct page *fb_seek = NULL;
    assert(PE_Save(&fb_seek));
    assert(fb_seek->values[0].i == 'X' && fb_seek->values[1].i == 'P' && fb_seek->values[2].i == 'E');
    free_page(fb_seek);
    parts_release(778);

    /* (d) Detached part in pre-v2 / multi-controller v7 scene -> PE_Save falls back to XPE */
    bool saved_v2 = parts_v2;
    parts_v2 = false;
    struct parts *pdet = parts_get(779);
    pdet->parent = NULL;
    pdet->controller_no = 1;
    struct page *fb_det = NULL;
    assert(PE_Save(&fb_det));
    assert(fb_det->values[0].i == 'X' && fb_det->values[1].i == 'P' && fb_det->values[2].i == 'E');
    free_page(fb_det);
    parts_release(779);
    parts_v2 = saved_v2;

    /* Rance 09 v0 native save/load round-trip */
    struct ain_hll_function pe_r09_fns[1] = { { .name = "SaveWithoutHideParts" } };
    struct ain_library pe_r09_lib = { .name = "PartsEngine", .nr_functions = 1, .functions = pe_r09_fns };
    struct ain r09_ain = { .version = 6, .nr_libraries = 1, .libraries = &pe_r09_lib };
    ain = &r09_ain;
    assert(npe_detect_write_profile() == NPE_WRITE_V0_RANCE09);
    struct page *nat_v0 = NULL;
    assert(PE_Save(&nat_v0));
    assert(nat_v0 && ((uint32_t)nat_v0->values[1].i & 0xffu) == 0x78u);
    parts_release_all();
    assert(PE_Load(&nat_v0));
    assert(parts_try_get(101) != NULL && parts_try_get(102) != NULL);

    ain = &mock_ain;
    free_page(p_scene); free_page(p_bad); free_page(p_one); free_page(xpe);
    free_page(nat_v7); free_page(nat_one); free_page(fallback_xpe); free_page(nat_v0);
    if (captured_click_miss) free_string(captured_click_miss);
    parts_release_all();
    printf("PARTS_NATIVE_OK\\n");
    return 0;
}
"""
        )

        out = compile_and_run(
            harness,
            extra_sources=[
                LIBSYS4_SRC / "string.c",
                LIBSYS4_SRC / "system.c",
                LIBSYS4_SRC / "hashtable.c",
                LIBSYS4_SRC / "utfsjis.c",
            ],
            extra_flags=[
                "-DUSE_GLES",
                f"-I{ROOT / 'include'}",
                f"-I{ROOT / 'src'}",
                f"-I{LIBSYS4_INC}",
                "-I/usr/include/SDL2",
            ],
            extra_libs=["-lSDL2"],
        )
        self.assertIn("PARTS_NATIVE_OK", out)

    def test_resume_lazy_native_dg_call_cursor_handling(self):
        fn_rec_struct = extract_struct("src/vm.c", "resumed_dg_frame")
        fn_dg_struct = extract_struct("src/vm.c", "dg_call_frame")
        fn_push_vm = extract_function("src/vm.c", "vm_delegate_push_resumed_frame")
        fn_on_remove = extract_function("src/vm.c", "vm_delegate_on_remove")
        fn_entry_match = extract_function("src/vm.c", "dg_page_entry_matches")
        fn_contains = extract_function("src/vm.c", "dg_page_contains_target")
        fn_find_target = extract_function("src/vm.c", "dg_page_find_target")
        fn_sa_cb = extract_function("src/vm.c", "vm_sa_dg_match_cb")
        fn_analyze = extract_function("src/vm.c", "vm_delegate_analyze_resumed_frames")
        fn_collect = extract_function("src/vm.c", "vm_delegate_collect_native_cursors")
        fn_prepare = extract_function("src/vm.c", "vm_delegate_prepare_native_resumed_call")
        fn_record_rsave = extract_function("src/resume.c", "record_resumed_dg_call_frames")

        harness = (
            """
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4/ain.h"
#include "system4/instructions.h"
#include "system4/little_endian.h"
#include "ain_stack_analysis.inc"

struct rsave_return_record { int32_t local_addr; };
struct rsave { int version; struct rsave_return_record ip; };
union vm_value { int32_t i; };
enum page_type { GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE, DELEGATE_PAGE };
struct page {
    enum page_type type;
    struct { int cursor; int end; } delegate;
    int nr_vars;
    union vm_value values[];
};
enum vm_pointer_type { VM_PAGE, VM_STRING };
struct vm_pointer { int ref; uint32_t seq; enum vm_pointer_type type; struct page *page; };
struct function_call {
    int32_t fno;
    uint32_t return_address;
    int32_t page_slot;
    int32_t struct_page;
    bool has_struct_page;
};
struct vm_native_dg_cursor { int32_t dg_sp; int32_t cursor; };

static struct ain *ain;
static struct vm_pointer heap[64];
static size_t heap_size = 64;
static union vm_value stack[64];
static int32_t stack_ptr = 0;
static struct function_call call_stack[32];
static int32_t call_stack_ptr = 0;
static size_t instr_ptr = 0;
static bool dg_callbegin_pending = false;

void *_xcalloc(size_t n, size_t sz, const char *fn) { (void)fn; void *p = calloc(n, sz); assert(p); return p; }
void *_xrealloc(void *ptr, size_t sz, const char *fn) { (void)fn; void *p = realloc(ptr, sz); assert(p); return p; }
static uint16_t get_opcode(size_t ip) { return LittleEndian_getW(ain->code, ip); }
static int delegate_stride(void) { return ain->version >= 11 ? 4 : 3; }
static int delegate_return_width(const struct ain_function_type *dt) { return dt->return_type.data == AIN_VOID ? 0 : 1; }
static uint32_t heap_get_seq(int slot) { return (slot >= 0 && (size_t)slot < heap_size && heap[slot].ref > 0) ? heap[slot].seq : 0; }
static bool page_index_valid(int slot) { return slot >= 0 && (size_t)slot < heap_size && heap[slot].ref > 0 && heap[slot].type == VM_PAGE; }
static bool delegate_slot_valid(int slot) { return slot > 0 && (size_t)slot < heap_size && heap[slot].ref > 0 && heap[slot].type == VM_PAGE; }

struct restored_rec { int slot, cursor, end, depth, sp; };
static struct restored_rec pushed_dg[16];
static int nr_pushed_dg = 0;
static void dg_call_stack_push(int dg_slot, int cursor, int end, int32_t call_depth, int32_t dg_sp) {
    pushed_dg[nr_pushed_dg++] = (struct restored_rec){ dg_slot, cursor, end, call_depth, dg_sp };
}

static void make_dg(int slot, const int *triples, int count) {
    free(heap[slot].page);
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(count > 0 ? count * 3 : 1));
    p->type = DELEGATE_PAGE;
    p->nr_vars = count * 3;
    for (int i = 0; i < count * 3; i++) p->values[i].i = triples[i];
    heap[slot].ref = 1; heap[slot].seq = (uint32_t)(100 + slot); heap[slot].type = VM_PAGE; heap[slot].page = p;
}
"""
            + fn_rec_struct + "\n"
            + fn_dg_struct + "\n"
            + "static struct resumed_dg_frame *resumed_dg_stack = NULL;\n"
            + "static int resumed_dg_stack_ptr = 0;\n"
            + "static int resumed_dg_stack_cap = 0;\n"
            + "static struct dg_call_frame dg_call_stack[16];\n"
            + "static int dg_call_stack_ptr = 0;\n"
            + fn_push_vm + "\n"
            + fn_on_remove + "\n"
            + fn_entry_match + "\n"
            + fn_contains + "\n"
            + fn_prepare + "\n"
            + fn_find_target + "\n"
            + fn_sa_cb + "\n"
            + fn_analyze + "\n"
            + fn_collect + "\n"
            + fn_record_rsave + "\n"
            + """
static uint32_t emit_op0(uint8_t *c, uint32_t ip, uint16_t op) {
    LittleEndian_putW(c, ip, op); return ip + 2;
}
static uint32_t emit_op1(uint8_t *c, uint32_t ip, uint16_t op, uint32_t a0) {
    LittleEndian_putW(c, ip, op); LittleEndian_putDW(c, ip + 2, a0); return ip + 6;
}
static uint32_t emit_op2(uint8_t *c, uint32_t ip, uint16_t op, uint32_t a0, uint32_t a1) {
    LittleEndian_putW(c, ip, op); LittleEndian_putDW(c, ip + 2, a0); LittleEndian_putDW(c, ip + 6, a1); return ip + 10;
}

int main(void) {
    initialize_instructions(6);
    uint8_t code[512];
    memset(code, 0, sizeof(code));
    /* func 0 @ 0x00: PUSH 10; DG_CALLBEGIN 0; DG_CALL 0, end; JUMP dg; RETURN; ENDFUNC */
    uint32_t p = 0x00;
    p = emit_op1(code, p, PUSH, 10);
    p = emit_op1(code, p, DG_CALLBEGIN, 0);
    uint32_t f0_dg = p;
    uint32_t f0_end = f0_dg + 16;
    p = emit_op2(code, p, DG_CALL, 0, f0_end);
    uint32_t f0_ret = p;
    p = emit_op1(code, p, JUMP, f0_dg);
    p = emit_op0(code, p, RETURN);
    p = emit_op1(code, p, ENDFUNC, 0);

    /* func 1 @ 0x40: PUSH 5; PUSH 11; DG_CALLBEGIN 1; DG_CALL 1, end; JUMP dg; POP; RETURN; ENDFUNC */
    p = 0x40;
    p = emit_op1(code, p, PUSH, 5);
    p = emit_op1(code, p, PUSH, 11);
    p = emit_op1(code, p, DG_CALLBEGIN, 1);
    uint32_t f1_dg = p;
    uint32_t f1_end = f1_dg + 16;
    p = emit_op2(code, p, DG_CALL, 1, f1_end);
    uint32_t f1_ret = p;
    p = emit_op1(code, p, JUMP, f1_dg);
    p = emit_op0(code, p, POP);
    p = emit_op0(code, p, RETURN);
    p = emit_op1(code, p, ENDFUNC, 1);

    /* func 2 @ 0x80: PUSH 7; PUSH 12; DG_CALLBEGIN 2; DG_CALL 2, end; JUMP dg; RETURN; ENDFUNC */
    p = 0x80;
    p = emit_op1(code, p, PUSH, 7);
    p = emit_op1(code, p, PUSH, 12);
    p = emit_op1(code, p, DG_CALLBEGIN, 2);
    uint32_t f2_dg = p;
    uint32_t f2_end = f2_dg + 16;
    p = emit_op2(code, p, DG_CALL, 2, f2_end);
    uint32_t f2_ret = p;
    p = emit_op1(code, p, JUMP, f2_dg);
    p = emit_op0(code, p, RETURN);
    p = emit_op1(code, p, ENDFUNC, 2);

    /* func 3 @ 0xc0: PUSH 1(temp); PUSH 0 x4; CALLSYS SYS_RESUME_SAVE; POP; POP; RETURN; ENDFUNC */
    p = 0xc0;
    p = emit_op1(code, p, PUSH, 1);
    for (int i = 0; i < 4; i++) p = emit_op1(code, p, PUSH, 0);
    p = emit_op1(code, p, CALLSYS, SYS_RESUME_SAVE);
    uint32_t f3_pause = p;
    p = emit_op0(code, p, POP);
    p = emit_op0(code, p, POP);
    p = emit_op0(code, p, RETURN);
    p = emit_op1(code, p, ENDFUNC, 3);

    /* func 4 @ 0x120: 0 temporaries before SYS_RESUME_SAVE! */
    p = 0x120;
    for (int i = 0; i < 4; i++) p = emit_op1(code, p, PUSH, 0);
    p = emit_op1(code, p, CALLSYS, SYS_RESUME_SAVE);
    uint32_t f4_pause = p;
    p = emit_op0(code, p, POP);
    p = emit_op0(code, p, RETURN);
    p = emit_op1(code, p, ENDFUNC, 4);

    struct ain_function funcs[5] = {
        { .address = 0x00, .return_type = {AIN_VOID} },
        { .address = 0x40, .return_type = {AIN_VOID} },
        { .address = 0x80, .return_type = {AIN_INT}  },
        { .address = 0xc0, .return_type = {AIN_VOID} },
        { .address = 0x120, .return_type = {AIN_VOID} },
    };
    struct ain_function_type dgs[3] = {
        { .return_type = {AIN_VOID}, .nr_arguments = 0 },
        { .return_type = {AIN_INT},  .nr_arguments = 1 },
        { .return_type = {AIN_VOID}, .nr_arguments = 1 },
    };
    struct ain a = {
        .version = 6, .nr_functions = 5, .functions = funcs,
        .nr_delegates = 3, .delegates = dgs,
        .code = code, .code_size = sizeof(code),
    };
    ain = &a;

    heap[20].ref = 1; heap[20].seq = 500; heap[20].type = VM_PAGE;
    heap[21].ref = 1; heap[21].seq = 600; heap[21].type = VM_PAGE;

    int t10_f3[] = { -1, 3, 0 };
    int t10_f4[] = { -1, 4, 0 };
    int t10[] = { -1, 1, 0 };
    int t11[] = { 20, 2, 500, 21, 3, 600 }; /* multicast: 2 entries */
    int t12[] = { 21, 3, 600 };
    make_dg(10, t10_f3, 1);
    make_dg(11, t11, 2);
    make_dg(12, t12, 1);

    /* Case 1 (Devin/Codex counterexample #1): legacy xsystem4 v9 save with stack=[dg(10), 1(expr temp)]
     * where temp value 1 equals cursor 1! Bytecode CFG proves temp 1 is NOT a cursor:
     * - load-time stack untouched
     * - vm_delegate_collect_native_cursors() MUST collect cursor 1 for dg_sp=0!
     * - on callback return (after popping temp 1 -> stack=[10]), DG_CALL leaves [10] untouched! */
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0; dg_call_stack_ptr = 0;
    call_stack_ptr = 2;
    call_stack[0] = (struct function_call){ .fno = 0, .return_address = 0xffffffffu, .page_slot = 50, .struct_page = -1, .has_struct_page = false };
    call_stack[1] = (struct function_call){ .fno = 3, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    stack[0].i = 10; stack[1].i = 1; stack_ptr = 2;
    struct rsave rs9 = { .version = 9, .ip = { .local_addr = (int32_t)(f3_pause - 0xc0) } };
    record_resumed_dg_call_frames(&rs9);
    assert(stack_ptr == 2 && stack[0].i == 10 && stack[1].i == 1);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && !resumed_dg_stack[0].has_native_cursor);
    struct vm_native_dg_cursor cols[16];
    int ncols = vm_delegate_collect_native_cursors(cols, 16);
    assert(ncols == 1 && cols[0].dg_sp == 0 && cols[0].cursor == 1);
    /* Callee pops its expression temporary 1 and executes RETURN -> call_stack_ptr becomes 1, stack=[10] */
    stack_ptr = 1; call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10 && nr_pushed_dg == 0 && resumed_dg_stack_ptr == 0);

    /* Case 1b (Devin counterexample #2): native save with stack=[dg(10), 1(cursor)] where 0 temps exist
     * AND cursor value 1 happens to equal call_stack[1].page_slot == 1!
     * Bytecode CFG proves slot 1 IS a native cursor -> vm_delegate_collect_native_cursors MUST NOT duplicate! */
    make_dg(10, t10_f4, 1);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0; dg_call_stack_ptr = 0;
    call_stack_ptr = 2;
    call_stack[0] = (struct function_call){ .fno = 0, .return_address = 0xffffffffu, .page_slot = 50, .struct_page = -1, .has_struct_page = false };
    call_stack[1] = (struct function_call){ .fno = 4, .return_address = f0_ret, .page_slot = 1, .struct_page = -1, .has_struct_page = false };
    stack[0].i = 10; stack[1].i = 1; stack_ptr = 2;
    rs9.ip.local_addr = (int32_t)(f4_pause - 0x120);
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    ncols = vm_delegate_collect_native_cursors(cols, 16);
    assert(ncols == 0);

    /* Case 2: Mixed stack (2 native outer frames + 1 legacy inner frame) + non-void return + multicast */
    make_dg(10, t10, 1);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0; dg_call_stack_ptr = 0;
    call_stack_ptr = 4;
    call_stack[0] = (struct function_call){ .fno = 0, .return_address = 0xffffffffu, .page_slot = 50, .struct_page = -1, .has_struct_page = false };
    call_stack[1] = (struct function_call){ .fno = 1, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    call_stack[2] = (struct function_call){ .fno = 2, .return_address = f1_ret, .page_slot = 52, .struct_page = 20, .has_struct_page = true };
    call_stack[3] = (struct function_call){ .fno = 3, .return_address = f2_ret, .page_slot = 53, .struct_page = 21, .has_struct_page = true };
    int mixed[] = { 10, 1,  5, 11, 1,  7, 12, 53 };
    stack_ptr = 8;
    for (int i = 0; i < stack_ptr; i++) stack[i].i = mixed[i];
    rs9.ip.local_addr = (int32_t)(f3_pause - 0xc0);
    record_resumed_dg_call_frames(&rs9);
    assert(stack_ptr == 8 && resumed_dg_stack_ptr == 3);
    assert(resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    assert(resumed_dg_stack[1].verified && resumed_dg_stack[1].has_native_cursor);
    assert(resumed_dg_stack[2].verified && !resumed_dg_stack[2].has_native_cursor);
    /* Only the legacy inner frame at dg_sp=6 needs a cursor inserted on re-save! */
    ncols = vm_delegate_collect_native_cursors(cols, 16);
    assert(ncols == 1 && cols[0].dg_sp == 6 && cols[0].cursor == 1);

    /* Unwind frame 2 (xsystem4, no cursor): callee popped temp 53 -> stack=[..., 7, 12] -> must NOT strip! */
    stack_ptr = 7; call_stack_ptr = 3; instr_ptr = f2_dg;
    vm_delegate_prepare_native_resumed_call(2);
    assert(stack_ptr == 7 && stack[6].i == 12 && nr_pushed_dg == 0);
    /* Frame 2 finishes (pops 12 and arg 7), then returns int 777 to frame 1 */
    stack_ptr = 5; stack[stack_ptr++].i = 777; /* stack: [10, 1, 5, 11, 1, 777] */
    call_stack_ptr = 2; instr_ptr = f1_dg;
    vm_delegate_prepare_native_resumed_call(1);
    assert(stack_ptr == 5);
    assert(stack[2].i == 5 && stack[3].i == 11 && stack[4].i == 777); /* cursor 1 stripped, return val 777 preserved! */
    assert(nr_pushed_dg == 1);
    assert(pushed_dg[0].slot == 11 && pushed_dg[0].cursor == 1 && pushed_dg[0].end == 2 && pushed_dg[0].depth == 2 && pushed_dg[0].sp == 3);

    /* Frame 1 finishes (pops 777, 11, 5), returns void to frame 0: stack=[10, 1] */
    stack_ptr = 2; call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10);
    assert(nr_pushed_dg == 2 && pushed_dg[1].slot == 10 && pushed_dg[1].cursor == 1 && pushed_dg[1].end == 1 && pushed_dg[1].sp == 0);

    /* Case 3: Native PC callback with already-empty delegate ([10, 1]) is verified and stripped cleanly */
    make_dg(10, NULL, 0);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0;
    call_stack_ptr = 2;
    call_stack[1] = (struct function_call){ .fno = 4, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    stack[0].i = 10; stack[1].i = 1; stack_ptr = 2;
    rs9.ip.local_addr = (int32_t)(f4_pause - 0x120);
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    assert(vm_delegate_collect_native_cursors(cols, 16) == 0); /* already native: no duplicate */
    call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10 && nr_pushed_dg == 1 && pushed_dg[0].cursor == 1 && pushed_dg[0].end == 0);

    /* Case 3b: Self-removing callback leaves cursor == 0 ([10, 0] with empty dg 10) */
    make_dg(10, NULL, 0);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0;
    call_stack_ptr = 2;
    stack[0].i = 10; stack[1].i = 0; stack_ptr = 2;
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    assert(vm_delegate_collect_native_cursors(cols, 16) == 0);
    call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10 && nr_pushed_dg == 1 && pushed_dg[0].cursor == 0);

    /* Case 3c (Devin Finding #1): Load verified native [10, 1] with non-empty dg 10, THEN clear dg 10 before returning! */
    make_dg(10, t10_f4, 1);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0;
    call_stack_ptr = 2;
    call_stack[1] = (struct function_call){ .fno = 4, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    stack[0].i = 10; stack[1].i = 1; stack_ptr = 2;
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    make_dg(10, NULL, 0); /* callback clears its delegate before returning */
    call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10 && nr_pushed_dg == 1 && pushed_dg[0].cursor == 1 && pushed_dg[0].end == 0);

    /* Case 3d: Multicast delegate removes entry 0 after load-time verification -> cursor decrements 1 -> 0 */
    int t10_multi[] = { -1, 4, 0, -1, 3, 0 };
    make_dg(10, t10_multi, 2);
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0;
    call_stack_ptr = 2;
    stack[0].i = 10; stack[1].i = 1; stack_ptr = 2;
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 1 && resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor);
    vm_delegate_on_remove(heap[10].page, 0);
    assert(stack[1].i == 0);
    call_stack_ptr = 1; instr_ptr = f0_dg;
    vm_delegate_prepare_native_resumed_call(0);
    assert(stack_ptr == 1 && stack[0].i == 10 && nr_pushed_dg == 1 && pushed_dg[0].cursor == 0);

    /* Case 3e: Mixed save where nested legacy delegate (11) takes an unrelated delegate (12) as arg:
     * stack = [10, 1, 12(arg), 11] -> exact layout has=[1,0] must NOT be vetoed by relaxed candidate [0,1]! */
    make_dg(10, t10, 1); /* (-1, f1) */
    int t11_f4[] = { -1, 4, 0 };
    make_dg(11, t11_f4, 1); /* (-1, f4) */
    make_dg(12, NULL, 0);   /* unrelated empty delegate passed as arg0 to dg 11 */
    resumed_dg_stack_ptr = 0; nr_pushed_dg = 0; dg_call_stack_ptr = 0;
    call_stack_ptr = 3;
    call_stack[0] = (struct function_call){ .fno = 0, .return_address = 0xffffffffu, .page_slot = 50, .struct_page = -1, .has_struct_page = false };
    call_stack[1] = (struct function_call){ .fno = 1, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    call_stack[2] = (struct function_call){ .fno = 4, .return_address = f1_ret, .page_slot = 52, .struct_page = -1, .has_struct_page = false };
    int mix_dg_arg[] = { 10, 1, 12, 11 };
    stack_ptr = 4;
    for (int i = 0; i < stack_ptr; i++) stack[i].i = mix_dg_arg[i];
    rs9.ip.local_addr = (int32_t)(f4_pause - 0x120);
    record_resumed_dg_call_frames(&rs9);
    assert(resumed_dg_stack_ptr == 2);
    assert(resumed_dg_stack[0].verified && resumed_dg_stack[0].has_native_cursor && resumed_dg_stack[0].dg_sp == 0);
    assert(resumed_dg_stack[1].verified && !resumed_dg_stack[1].has_native_cursor && resumed_dg_stack[1].dg_sp == 3);
    ncols = vm_delegate_collect_native_cursors(cols, 16);
    assert(ncols == 1 && cols[0].dg_sp == 3 && cols[0].cursor == 1);

    /* Case 5: Legacy xsystem4 resumed frames (all 3 missing cursors) get all 3 cursors collected */
    make_dg(10, t10, 1);
    make_dg(11, t11, 2);
    make_dg(12, t12, 1);
    call_stack_ptr = 4;
    call_stack[0] = (struct function_call){ .fno = 0, .return_address = 0xffffffffu, .page_slot = 50, .struct_page = -1, .has_struct_page = false };
    call_stack[1] = (struct function_call){ .fno = 1, .return_address = f0_ret, .page_slot = 51, .struct_page = -1, .has_struct_page = false };
    call_stack[2] = (struct function_call){ .fno = 2, .return_address = f1_ret, .page_slot = 52, .struct_page = 20, .has_struct_page = true };
    call_stack[3] = (struct function_call){ .fno = 3, .return_address = f2_ret, .page_slot = 53, .struct_page = 21, .has_struct_page = true };
    int leg_stack[] = { 10, 5, 11, 7, 12, 53 };
    stack_ptr = 6;
    for (int i = 0; i < stack_ptr; i++) stack[i].i = leg_stack[i];
    dg_call_stack_ptr = 0;
    resumed_dg_stack_ptr = 0;
    rs9.ip.local_addr = (int32_t)(f3_pause - 0xc0);
    record_resumed_dg_call_frames(&rs9);
    ncols = vm_delegate_collect_native_cursors(cols, 16);
    assert(ncols == 3);
    assert(cols[0].dg_sp == 0 && cols[0].cursor == 1);
    assert(cols[1].dg_sp == 2 && cols[1].cursor == 1);
    assert(cols[2].dg_sp == 4 && cols[2].cursor == 1);

    /* Case 4: rsave v14 records 0 frames */
    resumed_dg_stack_ptr = 0;
    call_stack_ptr = 2;
    struct rsave rs14 = { .version = 14 };
    record_resumed_dg_call_frames(&rs14);
    assert(resumed_dg_stack_ptr == 0);

    free(heap[10].page); free(heap[11].page); free(heap[12].page);
    free(resumed_dg_stack);
    printf("DG_LAZY_OK\\n");
    return 0;
}
"""
        )

        out = compile_and_run(
            harness,
            extra_sources=[LIBSYS4_SRC / "instructions.c"],
            extra_flags=[f"-I{ROOT / 'src'}", f"-I{LIBSYS4_INC}"],
        )
        self.assertIn("DG_LAZY_OK", out)


if __name__ == "__main__":
    unittest.main()
