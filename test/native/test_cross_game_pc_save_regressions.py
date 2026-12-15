#!/usr/bin/env python3
"""Host C regression tests for cross-game native Windows PC save compatibility.

Covers real production C code across AliceSoft System 4.0-4.3 titles:
1. PartsEngine / GUIEngine / GoatGUIEngine (motion.c P2 isolation, Rance 09 v0,
   Evenicle v7 21-byte movie retry, Rance 01 GUIEngine, Rance Quest GoatGUIEngine)
2. iarray.c + AnteaterADVEngine.c (sign-extended SJIS/GBK + legacy packed strings,
   unpacked ADVLogList Rance 09/01/02, native "ADS\\0" v0/v3 ADVSceneKeeper)
3. System 4.3 HLLs: AnteaterADVLogList, MsgSkip.msk (+ adv_flags), HashMap (0-based + zlib),
   SystemService (backup_save_files without clobbering game_variables)
4. Legacy HLLs: StoatSpriteEngine "MST\\0", CharSpriteManager "CSM\\0", MsgLogManager,
   File.c zlib level detection, PassRegister.c
5. VM libsys4 + savedata.c: gsave v9, rsave v5/v8/uk4, rsave v14 native Windows CType +
   legacy xsystem4 fallback, and gd_ss_parse (rank <= 0 and rank > 1 multi-dim arrays)

Run: python3 xsystem4/test/native/test_cross_game_pc_save_regressions.py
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


def pack_cstr(s: bytes) -> bytes:
    return s + b"\x00"


def pack_i32_cstr(s: bytes) -> list[int]:
    # Native Windows PC iarray string: signed char sign-extended to int32, null-terminated
    return [struct.unpack("<b", bytes([b]))[0] for b in s] + [0]


def wrap_zlib_iarray(raw: bytes) -> bytes:
    comp = zlib.compress(raw, 6)
    out = struct.pack("<I", len(raw)) + comp
    while len(out) % 4 != 0:
        out += b"\x00"
    return out


def bytes_to_c_i32_array(name: str, data: bytes) -> str:
    assert len(data) % 4 == 0
    words = struct.unpack(f"<{len(data) // 4}i", data)
    return f"static const int32_t {name}[] = {{ {', '.join(str(w) for w in words)} }};\n"


def ints_to_c_i32_array(name: str, words: list[int]) -> str:
    return f"static const int32_t {name}[] = {{ {', '.join(str(w) for w in words)} }};\n"


def bytes_to_c_u8_array(name: str, data: bytes) -> str:
    vals = ", ".join(str(b) for b in data)
    return f"static const uint8_t {name}[] = {{ {vals} }};\n"


def pack_char_prop_bgr(face, size, r, g, b, bold, edge, er, eg, eb) -> bytes:
    return struct.pack("<iiiiiffiii", face, size, b, g, r, bold, edge, eb, eg, er)


def pack_motion_list_v7(items=()) -> bytes:
    # items: list of (kind, bi_or_bf_or_bs, ei_or_ef_or_es, bt, et)
    out = bytearray(struct.pack("<i", len(items)))
    for kind, b, e, bt, et in items:
        out += b"\x00\x00"  # extra, curve
        if kind == "f":
            out += struct.pack("<ffii", b, e, bt, et)
        elif kind == "s":
            out += pack_cstr(b) + pack_cstr(e) + struct.pack("<ii", bt, et)
        else:
            out += struct.pack("<iiii", b, e, bt, et)
    out += struct.pack("<i", 0)  # paused_depth
    return bytes(out)


def pack_r9_gui_model(pos_x=10.0, pos_y=20.0, pos_z=5, parent_no=0, children=(), pos_x_motion=()):
    out = bytearray()
    out += struct.pack("<iBBffiBiB", -1, 1, 0, pos_x, pos_y, pos_z, 1, 1, 0)
    out += struct.pack("<i", 255)
    out += struct.pack("<iii", 0, 0, 0)
    out += struct.pack("<iii", 255, 255, 255)
    out += struct.pack("<i", 0)
    out += struct.pack("<ff", 1.0, 1.0)
    out += struct.pack("<fff", 0.0, 0.0, 0.0)
    out += struct.pack("<iiii", 0, 0, 0, 0)
    out += struct.pack("<ii", 0, 0)
    out += struct.pack("<iii", 0, 0, 0)
    out += struct.pack("<iiBi", 0, 1, 0, 1)
    out += struct.pack("<ii", parent_no, len(children))
    for ch in children:
        out += struct.pack("<i", ch)
    out += struct.pack("<ii", 0, 0)  # motion_time, motion_end_time
    # Rance 09 has 16 motion lists (no 6 add/mul color motion lists!):
    # pos_x, pos_y, alpha, vib_w, vib_h, [vib_off_x, vib_off_y], mag_x, mag_y, rot_x, rot_y, rot_z, cg, hg_n, hg_d, vg_n, vg_d, num
    out += pack_motion_list_v7(pos_x_motion)
    out += pack_motion_list_v7()
    out += pack_motion_list_v7()
    out += pack_motion_list_v7()
    out += pack_motion_list_v7()
    out += struct.pack("<ii", 0, 0)  # vib_off
    for _ in range(11):
        out += pack_motion_list_v7()
    out += struct.pack("<ii", 0, 0)  # paused stacks
    return bytes(out)


def pack_r9_text_sprite(segs, def_rgb=(255, 255, 255), area=(0, 0, 0, 0)):
    out = bytearray()
    out += struct.pack("<i", 13)
    out += pack_char_prop_bgr(0, 20, *def_rgb, 0.0, 1.0, 0, 0, 0)
    out += struct.pack("<iiB", 1, 2, 1)  # char_sp, line_sp, count_return
    out += struct.pack("<i", len(segs))
    for rgb, text in segs:
        out += pack_char_prop_bgr(0, 20, *rgb, 0.0, 1.0, 0, 0, 0)
        out += struct.pack("<ii", 1, 2)
        out += pack_cstr(text)
    out += struct.pack("<iiii", *area)
    out += struct.pack("<i", 0)  # hl_cnt
    return bytes(out)


def pack_r9_parts_component(sprites_4, clickable=1, pass_cursor=0, draggable=1, pixel_decide=1, sounds=(0, 0, 11, 22)):
    out = bytearray()
    out += struct.pack("<iBi", 10, 1, 4)
    for sp in sprites_4:
        out += sp
    out += struct.pack("<BBBBB", clickable, 1, pass_cursor, draggable, pixel_decide)
    out += struct.pack("<iiii", *sounds)
    out += struct.pack("<iiii", 0, 0, 0, 0)  # reset timers
    return bytes(out)


def pack_r9_scene():
    empty_cg = struct.pack("<i", 11) + b"\x00" + struct.pack("<iiiii", 0, 0, 0, 0, 0)
    movie_21b = struct.pack("<iB5i", 22, 1, 1, 2, 3, 4, 5)
    txt_sp = pack_r9_text_sprite([((10, 20, 30), b"R9_seg1"), ((40, 50, 60), b"_seg2")])
    p201 = pack_r9_gui_model(pos_x=123.0, pos_y=45.0, pos_z=7) + pack_r9_parts_component(
        [empty_cg, txt_sp, movie_21b, empty_cg], clickable=1, draggable=1, sounds=(0, 0, 33, 44)
    )
    raw = bytearray()
    # NO 4-byte version header! Starts directly with is_motion (bool)
    raw += struct.pack("<Bii", 1, 100, 500)
    raw += pack_motion_list_v7()
    raw += pack_motion_list_v7()
    raw += pack_motion_list_v7([("i", 55, 55, 50, 50), ("i", 77, 77, 300, 300)])  # past(50<=100) + future(300>100) int sounds
    raw += struct.pack("<ii", 0, 0)  # paused stacks (v0 has 2)
    raw += struct.pack("<i", 77)     # click_miss sound_no (int32 -> "00077")
    raw += struct.pack("<i", 0)      # clipper_cnt
    raw += struct.pack("<i", 500)    # active_ctrl_id
    # System overlay controller: overlay_id, is_active, prev_in_win, mx, my, slot_cnt=0
    raw += struct.pack("<iBBiii", 499, 1, 0, 0, 0, 0)
    raw += struct.pack("<i", 1)      # ctrl_cnt
    # Controller 0: ctrl_id, is_active, prev_in_win, mx, my, slot_cnt=1
    raw += struct.pack("<iBBiii", 500, 1, 0, 0, 0, 1)
    raw += struct.pack("<ii", 1, 201)
    raw += p201
    raw += struct.pack("<ii", 0, 0)  # q1, activities
    return wrap_zlib_iarray(bytes(raw)), wrap_zlib_iarray(p201)


def pack_v7_scene_with_motion_and_movie(movie_21b=False, part_motion_end=9000,
                                        is_motion=1, motion_time=100, motion_end_time=500,
                                        sound_items=()):
    empty_cg = struct.pack("<i", 11) + b"\x00" + struct.pack("<iiiii", 0, 0, 0, 0, 0)
    if movie_21b:
        mv = struct.pack("<iB5i", 22, 0, 1, 2, 3, 4, 5)
    else:
        mv = struct.pack("<iB", 22, 0) + pack_cstr(b"op.mpg") + struct.pack("<6i", 1, 2, 3, 4, 5, 6)
    out = bytearray()
    out += struct.pack("<iBBffiBiB", -1, 1, 0, 50.0, 60.0, 3, 1, 1, 0)
    out += struct.pack("<i", 255)
    out += struct.pack("<iii", 0, 0, 0)
    out += struct.pack("<iii", 255, 255, 255)
    out += struct.pack("<i", 0)
    out += struct.pack("<ff", 1.0, 1.0)
    out += struct.pack("<fff", 0.0, 0.0, 0.0)
    out += struct.pack("<iiii", 0, 0, 0, 0)
    out += struct.pack("<ii", 0, 0)
    out += struct.pack("<iii", 0, 0, 0)
    out += struct.pack("<iiBi", 0, 1, 0, 1)
    out += struct.pack("<ii", 0, 0)
    out += struct.pack("<ii", 0, 0)
    # 11 motion lists before vib_off: put a long motion in pos_x and pos_y!
    out += pack_motion_list_v7([("f", 0.0, 100.0, 0, part_motion_end)])
    out += pack_motion_list_v7([("f", 0.0, 200.0, 0, part_motion_end)])
    for _ in range(9):
        out += pack_motion_list_v7()
    out += struct.pack("<ii", 0, 0)
    for _ in range(11):
        out += pack_motion_list_v7()
    out += struct.pack("<ii", 0, 0)
    out += struct.pack("<BBBBB", 0, 0, 0, 0, 0)
    out += b"\x00\x00\x00\x00"  # 4 sound names
    out += struct.pack("<iiii", 0, 0, 0, 0)
    out += struct.pack("<iBi", 10, 1, 4)
    out += empty_cg + mv + empty_cg + empty_cg

    raw = bytearray()
    raw += struct.pack("<iBii", 7, is_motion, motion_time, motion_end_time)
    raw += pack_motion_list_v7()
    raw += pack_motion_list_v7()
    raw += pack_motion_list_v7(sound_items)
    raw += struct.pack("<iii", 0, 0, 0)
    raw += b"\x00"
    raw += struct.pack("<i", 0)
    raw += struct.pack("<i", 1)
    raw += struct.pack("<ii", 1, 301)
    raw += out
    raw += struct.pack("<i", 1000)
    raw += struct.pack("<iiBBii", 1001, 1000, 1, 0, 0, 0)
    raw += struct.pack("<i", 1)
    raw += struct.pack("<iiBBii", 1002, 1000, 1, 0, 0, 0)
    raw += struct.pack("<iii", 0, 0, 0)
    return wrap_zlib_iarray(bytes(raw))


def pack_r1_scene():
    # Rance 01 GUIEngine unversioned zlib format
    raw = bytearray()
    raw += struct.pack("<iii", 3, 120, 800)  # motion_state=3(active), time, end_time
    raw += struct.pack("<iii", 0, 0, 0)      # 3 global motion lists (no paused_depth)
    raw += struct.pack("<i", 88)             # click_miss sound_no -> "00088"
    raw += struct.pack("<i", 0)              # slot table
    raw += struct.pack("<i", 1)              # ctrl_cnt
    # Controller 0: cid, is_begin_input, has_prev, px, py, slot_cnt
    raw += struct.pack("<iBBiii", 1, 1, 0, 0, 0, 1)
    raw += struct.pack("<ii", 1, 401)        # present=1, comp_no=401
    # CGUIComponent: has_model=1, model_comp_no=401, ctype=11 (CGUIPartsModel)
    raw += struct.pack("<Bii", 1, 401, 11)
    raw += struct.pack("<iii", 0, 0, 0)      # parent, link, alpha_clipper
    # CPartsModel::Load
    raw += struct.pack("<iiiBi", 15, 25, 9, 1, 200)
    raw += struct.pack("<iiiiii", 1, 2, 3, 250, 240, 230)
    raw += struct.pack("<iiBBB", 0, 1, 1, 0, 1)  # filter, origin, click, pass, drag
    # 16 motion lists: non-empty mx and my to exercise npe_motion_vec_free with NULL extra/curve!
    raw += struct.pack("<i", 1) + b"\x00\x00" + struct.pack("<iiii", 15, 115, 0, 400)
    raw += struct.pack("<i", 1) + b"\x00\x00" + struct.pack("<iiii", 25, 125, 0, 400)
    for _ in range(14):
        raw += struct.pack("<i", 0)          # remaining 14 empty motion lists
    raw += struct.pack("<iiiiii", 0, 0, 0, 0, 55, 66)  # vib, cur/tot, hover_snd, click_snd
    raw += struct.pack("<fffff", 1.5, 2.0, 0.0, 0.0, 30.0)
    raw += struct.pack("<BBi", 0, 1, 4)      # msg_win, pixel_decide, num_states=4
    for _ in range(6):
        raw += struct.pack("<i", 0)          # 6 sprite motion lists
    raw += struct.pack("<iii", 0, 0, 4)      # sprite_cur, sprite_tot, sprite_cnt=4
    # state 0 (sentinel): empty CCGSprite (stype=1)
    raw += struct.pack("<i", 1) + b"\x00" + struct.pack("<5i", 0, 0, 0, 0, 0)
    # state 1 -> x4 state[0]: CConstructionSprite (stype=8) testing swapped 11=CopyCutCG, 12=DrawCutCG, shifted 13=Gray, 16=Line
    raw += struct.pack("<ii", 8, 5)
    raw += struct.pack("<iii", 0, 100, 50)                                      # op 0 Create
    raw += struct.pack("<i", 11) + pack_cstr(b"cgA") + struct.pack("<9i", 1, 2, 3, 4, 5, 6, 7, 8, 0)  # CopyCutCG
    raw += struct.pack("<i", 12) + pack_cstr(b"cgB") + struct.pack("<9i", 9, 8, 7, 6, 5, 4, 3, 2, 1)  # DrawCutCG
    raw += struct.pack("<iiiiiB", 13, 0, 0, 10, 10, 1)                          # GrayFilter
    raw += struct.pack("<iiiiiiiii", 16, 1, 2, 3, 4, 255, 128, 64, 255)         # DrawLine
    raw += struct.pack("<4i", 0, 0, 0, 0)                                       # surface_area
    # state 2 -> x4 state[1]: CNumeralSprite (stype=6, NO show_padding bool!)
    raw += struct.pack("<i", 6) + pack_cstr(b"num_cg") + struct.pack("<ii", 1, 2)
    raw += struct.pack("<ii", 12, 14)                                           # widths
    raw += struct.pack("<iBi", 4321, 1, 3)                                      # number, comma, space
    raw += pack_char_prop_bgr(0, 16, 255, 255, 255, 0.0, 0.0, 0, 0, 0)
    raw += struct.pack("<Bi", 1, 5)                                             # full_pitch, length (NO show_padding!)
    raw += struct.pack("<4i", 0, 0, 0, 0)                                       # area
    # state 3 -> x4 state[2]: CRectangleDetectionSprite (stype=7: w, h, area[4])
    raw += struct.pack("<iiiiiii", 7, 80, 40, 0, 0, 0, 0)
    # CGUIMessageQueue: 1 message with 2 vars (int + cstr)
    raw += struct.pack("<iiii", 1, 401, 5, 2)
    raw += struct.pack("<ii", 1, 999)
    raw += struct.pack("<i", 4) + pack_cstr(b"msg_arg")
    return wrap_zlib_iarray(bytes(raw))


def pack_goat_scene() -> list[int]:
    # Rance Quest GoatGUIEngine uncompressed "GES\0" v0 int32 stream
    def f2i(f: float) -> int:
        return struct.unpack("<i", struct.pack("<f", f))[0]

    w = [ord("G"), ord("E"), ord("S"), 0, 0]  # magic + version=0
    w += [50, 400]                            # motion_time, motion_end_time
    w += [0, 0]                               # 2 global motion lists
    w += [0]                                  # mw_cnt=0
    w += [1, 1]                               # has_parts_list=1, parts_cnt=1
    # Part 501: 18 header fields
    w += [501, 33, 44, 12, 1, 240, 1, 2, 3, 255, 255, 255, 0, 1, 1, 0, 0, 0, 0]
    # 16 motion lists: non-empty mx and my to exercise npe_motion_vec_free with NULL extra/curve!
    w += [1, 0, 33, 133, 0, 400]             # mx: 1 item (name="", b=33, e=133, t=0..400)
    w += [1, 0, 44, 144, 0, 400]             # my: 1 item (name="", b=44, e=144, t=0..400)
    w += [0] * 14                            # remaining 14 empty motion lists
    # 15 transform/sound/proj/decide fields
    w += [0, 0, 15, 25, f2i(1.25), f2i(0.75), f2i(0.0), f2i(0.0), f2i(45.0),
          800, 600, f2i(0.1), f2i(1000.0), f2i(45.0), 1]
    w += [4]                                  # sprite_cnt=4 (1-based: 0 sentinel, 1..3 -> states[0..2])
    w += [0]                                  # state 0: has_sprite=0
    # state 1 -> states[0]: CTextSprite (stype=3)
    w += [1, 3]
    w += [0, 18, 30, 20, 10, f2i(0.0), f2i(1.0), 0, 0, 0, 1, 2]  # default text_deco_bgr (B,G,R)
    w += [1]                                  # nseg=1
    w += [0, 18, 60, 50, 40, f2i(0.0), f2i(1.0), 0, 0, 0, 1, 2]
    w += pack_i32_cstr(b"GoatText")
    # state 2 -> states[1]: CHGaugeSprite (stype=4, F32 num/den!)
    w += [1, 4] + pack_i32_cstr(b"hg_cg") + [f2i(75.0), f2i(100.0)]
    # state 3 -> states[2]: CConstructionSprite (stype=9, ops 0..8)
    w += [1, 9, 2]
    w += [0, 64, 32]                          # op 0 Create
    w += [2, 0, 0, 10, 10, 255, 0, 128]       # op 2 Fill
    w += [777]                                # trailing alpha_clipper_parts_no
    return w


class CrossGamePcSaveRegressionTests(unittest.TestCase):
    def test_backscene_motion_isolation_and_multi_engine_parts(self):
        r9_scene, r9_single = pack_r9_scene()
        ev_scene = pack_v7_scene_with_motion_and_movie(movie_21b=True, part_motion_end=9000)
        fg_scene = pack_v7_scene_with_motion_and_movie(
            movie_21b=False, part_motion_end=500,
            is_motion=1, motion_time=250, motion_end_time=500,
            sound_items=[("s", b"past_se", b"past_se", 100, 100), ("s", b"future_se", b"future_se", 400, 400)],
        )
        queued_inactive_scene = pack_v7_scene_with_motion_and_movie(
            movie_21b=False, part_motion_end=600,
            is_motion=0, motion_time=0, motion_end_time=0,
            sound_items=[("s", b"queued_se", b"queued_se", 300, 300)],
        )
        r1_scene = pack_r1_scene()
        goat_scene = pack_goat_scene()

        # Reuse the exact proven Parts stub header from test_rance03_pc_save_regressions.py
        r03_src = (ROOT / "test/native/test_rance03_pc_save_regressions.py").read_text(encoding="utf-8")
        parts_test_pos = r03_src.index("def test_parts_native_scene_backscene_single_part_and_rollback")
        m_hdr = re.search(
            r'(#include <assert\.h>\n#include <stdbool\.h>\n.*?void parts_scrollbar_rebuild\(struct parts \*p\) \{ \(void\)p; \}\nbool parts_scrollbar_update\(struct parts \*p, int ms\) \{ \(void\)p;\(void\)ms; return false; \})',
            r03_src[parts_test_pos:],
            re.DOTALL,
        )
        assert m_hdr, "Could not extract parts stub header"
        parts_stubs = m_hdr.group(1)
        # Drop the motion stubs so we compile and test the REAL production parts/motion.c!
        parts_stubs = re.sub(r"void parts_motion_end_session\(void\) \{\}\n", "", parts_stubs)
        parts_stubs = re.sub(r"void parts_motion_restore_state\(.*?\n\}\n", "", parts_stubs, flags=re.DOTALL)
        parts_stubs = re.sub(r"void parts_clear_motion\(struct parts \*p\) \{ \(void\)p; \}\n", "", parts_stubs)
        parts_stubs = re.sub(r"void parts_add_motion\(struct parts \*p, struct parts_motion \*m\) \{ \(void\)p; free\(m\); \}\n", "", parts_stubs)
        parts_stubs = re.sub(r"void PE_AddMotionSound\(int no, int bt\) \{ \(void\)no;\(void\)bt; \}\n", "", parts_stubs)
        parts_stubs = re.sub(r"void PE_AddMotionSound_name\(struct string \*name, int bt\) \{ \(void\)name;\(void\)bt; \}\n", "", parts_stubs)
        # Also make captured_text_str append rather than overwrite so multi-segment Rance 09 text can be asserted
        parts_stubs = parts_stubs.replace(
            'snprintf(captured_text_str, sizeof(captured_text_str), "%s", txt->text);',
            'strncat(captured_text_str, txt->text, sizeof(captured_text_str) - strlen(captured_text_str) - 1);',
        )
        # Add audio_play_sound / kiwi_play_system_sound recorders needed by motion.c
        parts_stubs += """
#include <math.h>
static int played_sound_nos[16];
static int nr_played_sound_nos = 0;
static char played_sound_names[16][64];
static int nr_played_sound_names = 0;
bool audio_play_sound(int no) {
    if (nr_played_sound_nos < 16) played_sound_nos[nr_played_sound_nos++] = no;
    return true;
}
void audio_play_sound_name(const char *n) { (void)n; }
bool kiwi_play_system_sound(struct string *name) {
    if (name && nr_played_sound_names < 16) {
        snprintf(played_sound_names[nr_played_sound_names++], 64, "%s", name->text);
    }
    return true;
}
"""

        harness = (
            parts_stubs
            + """
#include "hll/iarray.c"
#include "parts/parts.c"
#include "parts/texture.c"
#include "parts/motion.c"
#include "parts/save.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT;
    p->array.rank = 1;
    for (int i = 0; i < count; i++) p->values[i].i = words[i];
    return p;
}
"""
            + bytes_to_c_i32_array("r9_scene_buf", r9_scene)
            + bytes_to_c_i32_array("r9_single_buf", r9_single)
            + bytes_to_c_i32_array("fg_scene_buf", fg_scene)
            + bytes_to_c_i32_array("ev_scene_buf", ev_scene)
            + bytes_to_c_i32_array("queued_scene_buf", queued_inactive_scene)
            + bytes_to_c_i32_array("r1_scene_buf", r1_scene)
            + ints_to_c_i32_array("goat_scene_buf", goat_scene)
            + """
int main(void) {
    ain = &mock_ain;
    parts_v2 = true;
    PE_Init();

    /* 1. PR #206 Codex P2 regression: PE_LoadBackScene with part motion end_time=9000
     *    must NOT overwrite foreground motion_end_t (500)! Also exercises Evenicle v7 21-byte movie retry! */
    struct page *p_fg = make_int_array(fg_scene_buf, (int)(sizeof(fg_scene_buf)/4));
    struct page *p_ev = make_int_array(ev_scene_buf, (int)(sizeof(ev_scene_buf)/4));
    assert(PE_Load(&p_fg));
    assert(PE_IsMotion() == true);
    assert(motion_end_t == 500);
    assert(PE_LoadBackScene(&p_ev)); /* Evenicle v7 21B movie + per-part motion end_time=9000 */
    assert(motion_end_t == 500);     /* MUST remain 500, NOT 9000! */
    assert(PE_IsMotion() == true);
    PE_ClearBackScene();
    /* Codex P2: advancing active fg_scene (restored at t=250) fires future_se (t=400), NOT past_se (t=100) */
    nr_played_sound_names = 0;
    PE_UpdateMotionTime(200, false); /* 250 -> 450 */
    assert(nr_played_sound_names == 1 && strcmp(played_sound_names[0], "future_se") == 0);

    /* 1b. Codex P2: queued-but-inactive scene preserves motion_end_t=600 & queued_se across PE_BeginMotion() */
    struct page *p_q = make_int_array(queued_scene_buf, (int)(sizeof(queued_scene_buf)/4));
    assert(PE_Load(&p_q));
    assert(PE_IsMotion() == false && PE_GetMotionEndTime() == 600);
    nr_played_sound_names = 0;
    PE_BeginMotion();
    assert(PE_IsMotion() == true && PE_GetMotionEndTime() == 600);
    PE_SetMotionTime(350);
    assert(PE_IsMotion() == true);
    assert(nr_played_sound_names == 1 && strcmp(played_sound_names[0], "queued_se") == 0);
    PE_SetMotionTime(600);
    assert(PE_IsMotion() == false);
    free_page(p_q);

    /* 2. Rance 09 unversioned PartsEngine scene + LoadParts + integer motion sound */
    captured_text_str[0] = '\\0';
    nr_played_sound_nos = 0;
    struct page *p_r9 = make_int_array(r9_scene_buf, (int)(sizeof(r9_scene_buf)/4));
    assert(PE_Load(&p_r9));
    assert(captured_click_miss && strcmp(captured_click_miss->text, "00077") == 0);
    assert(strcmp(captured_text_str, "R9_seg1_seg2") == 0);
    PE_UpdateMotionTime(250, false); /* 100 -> 350: fires sound 77 (t=300), NOT past sound 55 (t=50) */
    assert(nr_played_sound_nos == 1 && played_sound_nos[0] == 77);
    struct parts *p201 = parts_try_get(201);
    assert(p201 != NULL);
    assert(p201->clickable && p201->draggable && p201->pixel_decide);
    assert(p201->on_cursor_sound == 33 && p201->on_click_sound == 44);
    assert(p201->states[0].type == PARTS_TEXT);
    assert(p201->states[1].type == PARTS_MOVIE);

    struct page *p_r9_one = make_int_array(r9_single_buf, (int)(sizeof(r9_single_buf)/4));
    assert(PE_LoadPartsNative(299, &p_r9_one));
    struct parts *p299 = parts_try_get(299);
    assert(p299 != NULL && p299->on_click_sound == 44);

    /* 3. Rance 01 GUIEngine unversioned zlib scene */
    captured_op_count = 0;
    struct page *p_r1 = make_int_array(r1_scene_buf, (int)(sizeof(r1_scene_buf)/4));
    assert(PE_Load(&p_r1));
    assert(captured_click_miss && strcmp(captured_click_miss->text, "00088") == 0);
    assert(PE_IsMotion() == true && motion_end_t == 800);
    struct parts *p401 = parts_try_get(401);
    assert(p401 != NULL && p401->clickable && p401->draggable && p401->pixel_decide);
    assert(p401->on_cursor_sound == 55 && p401->on_click_sound == 66);
    assert(p401->states[0].type == PARTS_CONSTRUCTION_PROCESS);
    assert(captured_op_count == 5);
    assert(captured_ops[0].type == PARTS_CP_CREATE);
    assert(captured_ops[1].type == PARTS_CP_COPY_CUT_CG); /* R1 op 11 -> CopyCutCG! */
    assert(captured_ops[2].type == PARTS_CP_DRAW_CUT_CG); /* R1 op 12 -> DrawCutCG! */
    assert(captured_ops[3].type == PARTS_CP_GRAY_FILTER); /* R1 op 13 -> GrayFilter! */
    assert(captured_ops[4].type == PARTS_CP_DRAW_LINE);   /* R1 op 16 -> DrawLine! */
    assert(p401->states[1].type == PARTS_NUMERAL && p401->states[1].num.num == 4321);
    assert(p401->states[1].num.show_comma == true && p401->states[1].num.length == 5);
    assert(p401->states[2].type == PARTS_RECT_DETECTION && p401->states[2].rect.common.w == 80 && p401->states[2].rect.common.h == 40);
    struct parts_motion *r1m = TAILQ_FIRST(&p401->motion);
    assert(r1m && r1m->type == PARTS_MOTION_POS && r1m->begin.x == 15 && r1m->end.x == 115 && r1m->begin.y == 25 && r1m->end.y == 125);

    /* 4. Rance Quest GoatGUIEngine uncompressed "GES\\0" v0 scene */
    captured_text_str[0] = '\\0';
    captured_op_count = 0;
    struct page *p_goat = make_int_array(goat_scene_buf, (int)(sizeof(goat_scene_buf)/4));
    assert(PE_Load(&p_goat));
    assert(strcmp(captured_text_str, "GoatText") == 0);
    struct parts *p501 = parts_try_get(501);
    assert(p501 != NULL && p501->alpha_clipper_parts_no == 777);
    assert(p501->on_cursor_sound == 15 && p501->on_click_sound == 25);
    assert(p501->states[0].type == PARTS_TEXT);
    assert(p501->states[1].type == PARTS_HGAUGE && fabsf(p501->states[1].gauge.numerator - 75.0f) < 0.01f);
    assert(p501->states[2].type == PARTS_CONSTRUCTION_PROCESS && captured_op_count == 2);
    assert(captured_ops[1].type == PARTS_CP_FILL && captured_ops[1].fill.r == 255 && captured_ops[1].fill.b == 128);
    struct parts_motion *gm = TAILQ_FIRST(&p501->motion);
    assert(gm && gm->type == PARTS_MOTION_POS && gm->begin.x == 33 && gm->end.x == 133 && gm->begin.y == 44 && gm->end.y == 144);

    free_page(p_fg); free_page(p_ev); free_page(p_r9); free_page(p_r9_one); free_page(p_r1); free_page(p_goat);
    if (captured_click_miss) free_string(captured_click_miss);
    parts_release_all();
    printf("MULTI_PARTS_OK\\n");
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
        self.assertIn("MULTI_PARTS_OK", out)

    def test_iarray_string_anteater_unpacked_adl_and_ads(self):
        # 1. Rance 09 unpacked ADL v0 with sign-extended SJIS bytes + m_nCurrentWindow + enabled=0
        sjis_hi = bytes([0x82, 0xA0, 0x82, 0xA2])  # あい
        r9_adl = (
            [ord("A"), ord("D"), ord("L"), 0, 0, 2]
            + [1] + pack_i32_cstr(sjis_hi) + [1, 1001]
            + [0, 0]  # 0-line entry
            + [0, 3]  # enabled=0, m_nCurrentWindow=3
        )
        # 2. Rance 02 unpacked ADL v0 with single i32 voice_no per entry
        r2_adl = (
            [ord("A"), ord("D"), ord("L"), 0, 0, 1]
            + [1] + pack_i32_cstr(b"R2Line") + [555]  # single i32 voice_no (not array!)
            + [1]
        )
        # 3. Native PC unpacked "ADS\0" v0 (2 scenes matching mock 画面保管_t = { int id, string label, array<int> nums })
        ads_v0 = (
            [ord("A"), ord("D"), ord("S"), 0, 0, 2]
            + [10] + pack_i32_cstr(sjis_hi) + [2, 7, 8]
            + [20] + pack_i32_cstr(b"scn2") + [0]
        )
        ads_v3 = [ord("A"), ord("D"), ord("S"), 0, 3, 1, 99] + pack_i32_cstr(b"v3") + [1, 42]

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
static struct ain_struct mock_structs[1];
static struct ain_variable mock_members[3];

void *file_read(const char *path, size_t *len) { (void)path; if (len) *len = 0; return NULL; }
void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
void static_library_replace(struct static_library *lib, const char *name, void *fun) { (void)lib;(void)name;(void)fun; }
int ain_get_library(struct ain *a, const char *n) { (void)a;(void)n; return -1; }
int ain_get_library_function(struct ain *a, int l, const char *n) { (void)a;(void)l;(void)n; return -1; }
int ain_get_struct(struct ain *a, char *n) { (void)a;(void)n; return 0; }
enum ain_data_type array_type(enum ain_data_type t) {
    if (t == AIN_ARRAY_INT) return AIN_INT;
    return t;
}

static struct vm_pointer mock_heap[256];
static int mock_heap_next = 1;
struct vm_pointer *heap = mock_heap;

struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type; p->index = type_index; p->nr_vars = nr_vars;
    return p;
}
void free_page(struct page *page) { free(page); }
void delete_page_vars(struct page *page) { (void)page; }
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type data_type, int struct_type, bool init_structs) {
    (void)struct_type;(void)init_structs;
    struct page *p = alloc_page(ARRAY_PAGE, data_type, dims[0].i);
    p->a_type = data_type; p->array.rank = rank;
    return p;
}
int heap_alloc_page(struct page *p) { int s = mock_heap_next++; heap[s].type = VM_PAGE; heap[s].page = p; heap[s].ref = 1; return s; }
struct page *heap_get_page(int slot) { return heap[slot].page; }
int heap_alloc_string(struct string *s) { int sl = mock_heap_next++; heap[sl].type = VM_STRING; heap[sl].s = s; heap[sl].ref = 1; return sl; }
struct string *heap_get_string(int slot) { return heap[slot].s; }
int heap_alloc_slot(enum vm_pointer_type t) { int s = mock_heap_next++; heap[s].type = t; heap[s].ref = 1; return s; }

#include "hll/iarray.c"
#include "hll/AnteaterADVEngine.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT; p->array.rank = 1;
    for (int i = 0; i < count; i++) p->values[i].i = words[i];
    return p;
}
"""
            + ints_to_c_i32_array("r9_adl_buf", r9_adl)
            + ints_to_c_i32_array("r2_adl_buf", r2_adl)
            + ints_to_c_i32_array("ads_v0_buf", ads_v0)
            + ints_to_c_i32_array("ads_v3_buf", ads_v3)
            + """
int main(void) {
    mock_members[0].type = (struct ain_type){ .data = AIN_INT };
    mock_members[1].type = (struct ain_type){ .data = AIN_STRING };
    mock_members[2].type = (struct ain_type){ .data = AIN_ARRAY_INT, .rank = 1 };
    mock_structs[0].name = "scene";
    mock_structs[0].nr_members = 3;
    mock_structs[0].members = mock_members;
    mock_ain.nr_structures = 1;
    mock_ain.structures = mock_structs;
    ain = &mock_ain;

    /* 1. iarray_read_string: native sign-extended SJIS AND legacy 2-byte packed */
    int32_t str_test[] = { -126, -96, -126, -94, 0, 0xA082, 0xA282, 0 };
    struct page *ps = make_int_array(str_test, 8);
    struct iarray_reader rr = { .data = ps->values, .size = ps->nr_vars, .pos = 0, .error = false };
    struct string *s1 = iarray_read_string(&rr);
    struct string *s2 = iarray_read_string(&rr);
    assert(s1->size == 4 && (uint8_t)s1->text[0] == 0x82 && (uint8_t)s1->text[1] == 0xA0 &&
           (uint8_t)s1->text[2] == 0x82 && (uint8_t)s1->text[3] == 0xA2);
    assert(s2->size == 4 && memcmp(s1->text, s2->text, 4) == 0);
    free_string(s1); free_string(s2); free_page(ps);

    /* 2. Rance 09 unpacked ADL (m_nCurrentWindow + enabled=0 + SJIS + 0-line) */
    adv_string_voices = false;
    struct page *p_r9 = make_int_array(r9_adl_buf, (int)(sizeof(r9_adl_buf)/4));
    assert(ADVLogList_Load(&p_r9));
    assert(ADVLogList_IsEnable() == false);
    assert(ADVLogList_GetNumofADVLog() == 2);
    struct string *t0 = ADVLogList_GetADVLogText_value(0, 0);
    assert(t0->size == 4 && (uint8_t)t0->text[0] == 0x82 && (uint8_t)t0->text[1] == 0xA0);
    free_string(t0);
    assert(ADVLogList_GetADVLogVoice(0, 0) == 1001);
    assert(ADVLogList_GetNumofADVLogText(1) == 1); /* 0-line guarded */

    /* 3. Rance 02 single-i32 voice fallback */
    struct page *p_r2 = make_int_array(r2_adl_buf, (int)(sizeof(r2_adl_buf)/4));
    assert(ADVLogList_Load(&p_r2));
    assert(ADVLogList_IsEnable() == true);
    assert(ADVLogList_GetNumofADVLog() == 1);
    assert(ADVLogList_GetADVLogVoice(0, 0) == 555);

    /* 4. Native PC unpacked "ADS\\0" v0 and v3 ADVSceneKeeper */
    struct page *p_ads0 = make_int_array(ads_v0_buf, (int)(sizeof(ads_v0_buf)/4));
    assert(ADVSceneKeeper_Load(&p_ads0));
    assert(ADVSceneKeeper_GetNumofADVScene() == 2);
    struct page *got = NULL;
    assert(ADVSceneKeeper_GetADVScene(0, &got));
    assert(got && got->nr_vars == 3 && got->values[0].i == 10);
    struct string *gs = heap_get_string(got->values[1].i);
    assert(gs->size == 4 && (uint8_t)gs->text[0] == 0x82 && (uint8_t)gs->text[1] == 0xA0);
    struct page *ga = heap_get_page(got->values[2].i);
    assert(ga && ga->nr_vars == 2 && ga->values[0].i == 7 && ga->values[1].i == 8);

    struct page *p_ads3 = make_int_array(ads_v3_buf, (int)(sizeof(ads_v3_buf)/4));
    assert(ADVSceneKeeper_Load(&p_ads3));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);

    /* Corrupt ADS preserves live scenes */
    int32_t bad_ads[] = { 'A', 'D', 'S', 0, 0, 5, 1 };
    struct page *p_bad = make_int_array(bad_ads, 7);
    assert(!ADVSceneKeeper_Load(&p_bad));
    assert(ADVSceneKeeper_GetNumofADVScene() == 1);

    free_page(p_r9); free_page(p_r2); free_page(p_ads0); free_page(p_ads3); free_page(p_bad);
    ADVLogList_Clear(); ADVSceneKeeper_Clear();
    printf("ANTEATER_OK\\n");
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
        self.assertIn("ANTEATER_OK", out)

    def test_sys43_hlls_advlog_msgskip_hashmap_systemservice(self):
        # 1. AnteaterADVLogList native Sys 4.3 "ADL\0" v1 + legacy xsystem4 v1
        adl43 = bytearray(b"ADL\x00" + struct.pack("<ii", 1, 1))
        adl43 += struct.pack("<i", 2) + pack_cstr(b"L1") + pack_cstr(b"L2")
        adl43 += struct.pack("<i", 1) + pack_cstr(b"V1") + pack_cstr(b"F1")
        adl43 += struct.pack("<B", 0) + pack_cstr(b"win_main")
        while len(adl43) % 4 != 0:
            adl43 += b"\x00"

        adl_legacy = bytearray(b"ADL\x00" + struct.pack("<ii", 1, 1))
        adl_legacy += struct.pack("<i", 1) + pack_cstr(b"OldLine")
        adl_legacy += struct.pack("<i", 0)
        adl_legacy += struct.pack("<B", 1) + pack_cstr(b"old_win")
        while len(adl_legacy) % 4 != 0:
            adl_legacy += b"\x00"

        # 2. HashMap native Sys 4.3 (zlib + raw) with 0-based handle 0 & released slot 1
        hm_raw = bytearray(struct.pack("<ii", 1, 3))
        hm_raw += struct.pack("<i", 2) + pack_cstr(b"hp") + struct.pack("<i", 999) + pack_cstr(b"mp") + struct.pack("<i", 50)
        hm_raw += struct.pack("<i", -1)  # released slot 1
        hm_raw += struct.pack("<i", 1) + pack_cstr(b"k2") + struct.pack("<i", -7)
        hm_zlib = wrap_zlib_iarray(bytes(hm_raw))
        hm_uncomp = bytearray(struct.pack("<I", 0) + hm_raw)
        while len(hm_uncomp) % 4 != 0:
            hm_uncomp += b"\x00"

        # 3. SystemService native Sys 4.3 backup file list
        ss_nat = bytearray(struct.pack("<iBi", 1, 1, 2) + pack_cstr(b"bak1.asd") + pack_cstr(b"bak2.asd"))
        while len(ss_nat) % 4 != 0:
            ss_nat += b"\x00"

        harness = (
            """
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/file.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "vm/heap.h"
#include "vm/page.h"
#include "savedata.h"

struct ain *ain = NULL;
static struct ain mock_ain;
static char g_tmpdir[256];

char *savedir_path(const char *rel) {
    char *p = xmalloc(512);
    snprintf(p, 512, "%s/%s", g_tmpdir, rel);
    return p;
}
FILE *atomic_save_open(const char *path, const char *mode, char **tmp_out) {
    *tmp_out = xstrdup(path);
    return fopen(path, mode);
}
void atomic_save_abort(FILE *f, char *tmp) { if (f) fclose(f); free(tmp); }
bool atomic_save_commit(FILE *f, const char *path, char *tmp, bool backup) {
    (void)path;(void)backup;
    if (f) fclose(f);
    free(tmp);
    return true;
}
void vm_register_save_hook(void (*fn)(void)) { (void)fn; }
void savedata_set_background_flush_hook(void (*fn)(void)) { (void)fn; }
const char *display_utf0(const char *s) { return s ? s : ""; }
void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
int ain_get_library(struct ain *a, const char *n) { (void)a;(void)n; return 0; }
int ain_get_library_function(struct ain *a, int l, const char *n) { (void)a;(void)l; return strcmp(n, "SetAdvFlag") == 0 ? 0 : -1; }

struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type; p->index = type_index; p->nr_vars = nr_vars;
    return p;
}
void free_page(struct page *page) { free(page); }
void delete_page_vars(struct page *page) { (void)page; }
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type data_type, int struct_type, bool init_structs) {
    (void)struct_type;(void)init_structs;
    struct page *p = alloc_page(ARRAY_PAGE, data_type, dims[0].i);
    p->a_type = data_type; p->array.rank = rank;
    return p;
}
struct vm_pointer *heap = NULL;
int heap_alloc_string(struct string *s) { (void)s; return 0; }
struct string *heap_get_string(int slot) { (void)slot; return &EMPTY_STRING; }
void heap_unref(int slot) { (void)slot; }
struct page *v12_array_new(const struct ain_type *et, int len, bool init) {
    (void)et;(void)init;
    return alloc_page(ARRAY_PAGE, AIN_ARRAY, len);
}

#define enabled adl_list_enabled
#include "hll/AnteaterADVLogList.c"
#undef enabled
#include "hll/MsgSkip.c"
#include "hll/HashMap.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT; p->array.rank = 1;
    for (int i = 0; i < count; i++) p->values[i].i = words[i];
    return p;
}
"""
            + bytes_to_c_i32_array("adl43_buf", bytes(adl43))
            + bytes_to_c_i32_array("adl_leg_buf", bytes(adl_legacy))
            + bytes_to_c_i32_array("hm_zlib_buf", hm_zlib)
            + bytes_to_c_i32_array("hm_raw_buf", bytes(hm_uncomp))
            + """
int main(int argc, char **argv) {
    assert(argc >= 2);
    snprintf(g_tmpdir, sizeof(g_tmpdir), "%s", argv[1]);
    mock_ain.version = 14;
    mock_ain.nr_messages = 64;
    ain = &mock_ain;

    /* 1. AnteaterADVLogList native Sys 4.3 + round-trip + legacy fallback */
    struct page *p_adl43 = make_int_array(adl43_buf, (int)(sizeof(adl43_buf)/4));
    assert(Load(&p_adl43));
    assert(IsEnable() == false);
    assert(current_window && strcmp(current_window->text, "win_main") == 0);
    assert(GetNumofADVLog() == 1);
    assert(GetNumofADVLogText(0) == 2);
    struct string *s = GetADVLogText(0, 1);
    assert(strcmp(s->text, "L2") == 0); free_string(s);
    s = GetADVLogVoice(0, 0);
    assert(strcmp(s->text, "V1") == 0); free_string(s);
    s = GetADVLogVoiceFilter(0, 0);
    assert(strcmp(s->text, "F1") == 0); free_string(s);
    struct page *saved_adl = NULL;
    assert(Save(&saved_adl));
    Clear();
    assert(Load(&saved_adl));
    assert(IsEnable() == false && current_window && strcmp(current_window->text, "win_main") == 0);
    /* Codex P2 regression: restored current entry window splits page on window change! */
    SetEnable(true);
    struct string *w1 = cstr_to_string("win_main");
    struct string *w2 = cstr_to_string("win_other");
    struct string *tsame = cstr_to_string("_same");
    struct string *tdiff = cstr_to_string("new_page_txt");
    AddText(tsame, w1);
    assert(GetNumofADVLog() == 1);
    AddText(tdiff, w2);
    assert(GetNumofADVLog() == 2);
    s = GetADVLogText(1, 0);
    assert(strcmp(s->text, "new_page_txt") == 0); free_string(s);
    free_string(w1); free_string(w2); free_string(tsame); free_string(tdiff);

    struct page *p_leg = make_int_array(adl_leg_buf, (int)(sizeof(adl_leg_buf)/4));
    assert(Load(&p_leg));
    assert(GetNumofADVLog() == 1);
    s = GetADVLogText(0, 0);
    assert(strcmp(s->text, "OldLine") == 0); free_string(s);

    /* Codex P2 regression: exact 24-byte legacy empty page (have_window=0 + pad) must NOT disable logging */
    {
        uint8_t leg_empty_24[24] = {
            'A','D','L',0,  1,0,0,0,  1,0,0,0,  1,0,0,0,  0,  0,0,0,0,  0,  0,0
        };
        int32_t leg_words[6];
        memcpy(leg_words, leg_empty_24, sizeof(leg_empty_24));
        struct page *p_le = make_int_array(leg_words, 6);
        assert(Load(&p_le));
        assert(IsEnable() == true);
        assert(GetNumofADVLog() == 0);
        struct string *tw = cstr_to_string("win_after");
        struct string *tt = cstr_to_string("recorded_ok");
        AddText(tt, tw);
        assert(GetNumofADVLog() == 1);
        s = GetADVLogText(0, 0);
        assert(strcmp(s->text, "recorded_ok") == 0); free_string(s);
        free_string(tw); free_string(tt);
        free_page(p_le);
    }
    /* New Save() on empty disabled history writes count=0 -> unambiguous disabled round-trip */
    {
        Clear();
        SetEnable(false);
        struct page *p_dis = NULL;
        assert(Save(&p_dis));
        Clear();
        assert(IsEnable() == true);
        assert(Load(&p_dis));
        assert(IsEnable() == false);
        free_page(p_dis);
    }
    /* Native disabled 1-entry history with non-empty text and empty current_window stays disabled */
    {
        Clear();
        struct string *ew = cstr_to_string("");
        struct string *et = cstr_to_string("kept");
        AddText(et, ew);
        SetEnable(false);
        struct page *p_nt = NULL;
        assert(Save(&p_nt));
        Clear();
        assert(Load(&p_nt));
        assert(IsEnable() == false && GetNumofADVLog() == 1);
        free_string(ew); free_string(et);
        free_page(p_nt);
    }

    /* 2. MsgSkip.msk native format + System 4.3 adv_flags round-trip */
    {
        char mpath[512];
        snprintf(mpath, sizeof(mpath), "%s/MsgSkip.msk", g_tmpdir);
        FILE *f = fopen(mpath, "wb");
        assert(f);
        uint8_t msk[] = {
            'M','S','K',0, 0,0,0,0,
            'D','o','h','n','a',0,
            64,0,0,0, 8,0,0,0,
            0xA0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, /* MSB-first: bits 0, 2, 63 set */
            1,0,0,0,
            's','c','n','A',0, 2,0,0,0, 9,0,0,0
        };
        assert(fwrite(msk, sizeof(msk), 1, f) == 1);
        fclose(f);
        struct string *fname = cstr_to_string("MsgSkip.msk");
        assert(MsgSkip_Init(fname) == 1);
        assert(MsgSkip_GetFlag(0) == 1 && MsgSkip_GetFlag(1) == 0 && MsgSkip_GetFlag(2) == 1 && MsgSkip_GetFlag(63) == 1);
        struct string *advn = cstr_to_string("scnA");
        assert(MsgSkip_GetAdvFlag(advn, 2, 9) == 1);
        assert(MsgSkip_GetAdvFlag(advn, 2, 10) == 0);
        /* Mutate, save, reload */
        MsgSkip_SetFlag(10);
        struct string *advb = cstr_to_string("scnB");
        MsgSkip_SetAdvFlag(advb, 3, 12);
        msgskip_save();
        assert(MsgSkip_Init(fname) == 1);
        assert(MsgSkip_GetFlag(0) == 1 && MsgSkip_GetFlag(10) == 1 && MsgSkip_GetFlag(63) == 1);
        assert(MsgSkip_GetAdvFlag(advb, 3, 12) == 1);
        free_string(fname); free_string(advn); free_string(advb);
        MsgSkip_ModuleFini();
    }

    /* 3. HashMap native PC (zlib + raw) with 0-based handle 0 & legacy HMAP round-trip */
    struct page *p_hz = make_int_array(hm_zlib_buf, (int)(sizeof(hm_zlib_buf)/4));
    assert(HashMap_Load(&p_hz));
    struct string *khp = cstr_to_string("hp");
    struct string *kmp = cstr_to_string("mp");
    struct string *kk2 = cstr_to_string("k2");
    int val = 0;
    assert(HashMap_At(0, khp, &val) && val == 999);
    assert(HashMap_At(0, kmp, &val) && val == 50);
    assert(!HashMap_Any2(1, khp)); /* released slot 1 */
    assert(HashMap_At(2, kk2, &val) && val == -7);
    /* Raw uncompressed native format */
    struct page *p_hr = make_int_array(hm_raw_buf, (int)(sizeof(hm_raw_buf)/4));
    assert(HashMap_Load(&p_hr));
    assert(HashMap_At(0, khp, &val) && val == 999);
    assert(HashMap_At(2, kk2, &val) && val == -7);
    /* Legacy HMAP round-trip preserves handle 0! */
    struct page *hm_saved = NULL;
    assert(HashMap_Save(&hm_saved));
    HashMap_Release(0); HashMap_Release(2);
    assert(HashMap_Load(&hm_saved));
    assert(HashMap_At(0, khp, &val) && val == 999);
    assert(HashMap_At(2, kk2, &val) && val == -7);
    free_string(khp); free_string(kmp); free_string(kk2);
    HashMap_ModuleFini();

    free_page(p_adl43); free_page(saved_adl); free_page(p_leg);
    free_page(p_hz); free_page(p_hr); free_page(hm_saved);
    printf("SYS43_HLLS_OK\\n");
    return 0;
}
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out = compile_and_run(
                harness,
                extra_sources=[
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "hashtable.c",
                    LIBSYS4_SRC / "utfsjis.c",
                ],
                extra_flags=[
                    f"-I{ROOT / 'include'}",
                    f"-I{ROOT / 'src'}",
                    f"-I{LIBSYS4_INC}",
                    "-I/usr/include/SDL2",
                ],
                extra_libs=["-lSDL2"],
                args=[tmpdir],
            )
            self.assertIn("SYS43_HLLS_OK", out)

        # Separate lean test for SystemService_Save / SystemService_Load round-trip (native PC backups,
        # legacy game_variables, and combined variables + backups)
        ss_src = (ROOT / "src/hll/SystemService.c").read_text(encoding="utf-8")
        i_ss = ss_src.index("static void system_service_clear_backup_files(void)")
        j_ss = ss_src.index("static void SystemService_ModuleFini(void)", i_ss)
        ss_blk = ss_src[i_ss:j_ss]
        ss_harness = (
            """
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "vm/page.h"

struct service_variable {
    struct string *key;
    struct string *value;
    struct service_variable *next;
};
static struct service_variable *game_variables = NULL;
static char **backup_save_files = NULL;
static int nr_backup_save_files = 0;

static void service_variable_clear(struct service_variable **head) {
    struct service_variable *v = *head;
    while (v) {
        struct service_variable *next = v->next;
        free_string(v->key); free_string(v->value); free(v);
        v = next;
    }
    *head = NULL;
}
static void service_variable_set(struct service_variable **head, struct string *k, struct string *val) {
    struct service_variable *n = xcalloc(1, sizeof(*n));
    n->key = string_dup(k); n->value = string_dup(val); n->next = *head; *head = n;
}
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type dt, int st, bool init) {
    (void)st;(void)init;
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(dims[0].i > 0 ? dims[0].i : 1));
    p->type = ARRAY_PAGE; p->a_type = dt; p->array.rank = rank; p->nr_vars = dims[0].i;
    return p;
}
void delete_page_vars(struct page *p) { (void)p; }
void free_page(struct page *p) { free(p); }
"""
            + ss_blk
            + bytes_to_c_i32_array("ss_nat_words", bytes(ss_nat))
            + """
static struct page *make_i32_page(const int32_t *w, int n) {
    union vm_value d = { .i = n };
    struct page *p = alloc_array(1, &d, AIN_ARRAY_INT, 0, false);
    for (int i = 0; i < n; i++) p->values[i].i = w[i];
    return p;
}

int main(void) {
    /* 1. Import native PC backup list, re-save, reset state, reload -> backups preserved! */
    struct page *p_nat = make_i32_page(ss_nat_words, (int)(sizeof(ss_nat_words)/4));
    assert(SystemService_Load(&p_nat));
    assert(nr_backup_save_files == 2);
    assert(strcmp(backup_save_files[0], "bak1.asd") == 0);
    assert(strcmp(backup_save_files[1], "bak2.asd") == 0);

    struct page *p_saved = NULL;
    assert(SystemService_Save(&p_saved));
    system_service_clear_backup_files();
    assert(nr_backup_save_files == 0);
    assert(SystemService_Load(&p_saved));
    assert(nr_backup_save_files == 2);
    assert(strcmp(backup_save_files[0], "bak1.asd") == 0);
    assert(strcmp(backup_save_files[1], "bak2.asd") == 0);
    free_page(p_saved); p_saved = NULL;

    /* 2. Combined game_variables + backup_save_files round-trip */
    struct string *k = cstr_to_string("foo");
    struct string *v = cstr_to_string("bar");
    service_variable_set(&game_variables, k, v);
    free_string(k); free_string(v);
    assert(SystemService_Save(&p_saved));
    service_variable_clear(&game_variables);
    system_service_clear_backup_files();
    assert(SystemService_Load(&p_saved));
    assert(game_variables && strcmp(game_variables->key->text, "foo") == 0 && strcmp(game_variables->value->text, "bar") == 0);
    assert(nr_backup_save_files == 2 && strcmp(backup_save_files[0], "bak1.asd") == 0 && strcmp(backup_save_files[1], "bak2.asd") == 0);
    free_page(p_saved); p_saved = NULL;

    /* 3. Legacy game_variables-only buffer still loads cleanly */
    uint8_t leg[] = { 1,0,0,0, 'a','b','c',0, 'x','y','z',0 };
    int32_t leg_w[3];
    memcpy(leg_w, leg, sizeof(leg));
    struct page *p_leg = make_i32_page(leg_w, 3);
    assert(!system_service_load_native_pc(leg, sizeof(leg)));
    assert(SystemService_Load(&p_leg));
    assert(game_variables && strcmp(game_variables->key->text, "abc") == 0 && strcmp(game_variables->value->text, "xyz") == 0);
    assert(nr_backup_save_files == 0);

    free_page(p_nat); free_page(p_leg);
    service_variable_clear(&game_variables);
    system_service_clear_backup_files();
    printf("SYSSVC_OK\\n");
    return 0;
}
"""
        )
        out2 = compile_and_run(
            ss_harness,
            extra_sources=[LIBSYS4_SRC / "system.c", LIBSYS4_SRC / "string.c", LIBSYS4_SRC / "utfsjis.c", LIBSYS4_SRC / "file.c"],
            extra_flags=[f"-I{ROOT / 'include'}", f"-I{LIBSYS4_INC}"],
        )
        self.assertIn("SYSSVC_OK", out2)

    def test_legacy_hlls_mst_csm_msglog_file_passregister(self):
        # 1. Native PC StoatSpriteEngine "MST\0" v0 (2 sprites: type 1 CG + type 5 text)
        mst = bytearray(b"MST\x00")
        mst += struct.pack("<ii", 0, 6)  # version=0, num_types=6
        for t in range(6):
            if t == 1:
                mst += struct.pack("<iiii", 1, 7, 1, 0)  # id=7 -> pool[0]
            elif t == 5:
                mst += struct.pack("<iiii", 1, 3, 1, 2)  # id=3 -> pool[2]
            else:
                mst += struct.pack("<ii", 0, 0)
        mst += struct.pack("<i", 3)  # pool_size=3 (slot 1 absent)
        # pool[0]: present=1, type=1, cg=105, x=10, y=20, z=30, alpha=200, def=1,2, show=1(4B), origin=1, text=""
        mst += struct.pack("<iiiiiiiiiii", 1, 1, 105, 10, 20, 30, 200, 1, 2, 1, 1)
        mst += pack_cstr(b"")
        mst += struct.pack("<iiBBBBBBBBffiiiiiiii", 0, 16, 255, 255, 255, 255, 0, 0, 0, 255, 0.0, 0.0, 0, 1, 0, -1, 1, 200, 0, 0)
        # pool[1]: absent
        mst += struct.pack("<i", 0)
        # pool[2]: present=1, type=5 text
        mst += struct.pack("<iiiiiiiiiii", 1, 5, 0, 50, 60, 70, 255, 0, 0, 1, 1)
        mst += pack_cstr(b"HelloMST")
        mst += struct.pack("<iiBBBBBBBBffiiiiiiii", 1, 24, 11, 22, 33, 255, 44, 55, 66, 255, 0.5, 1.5, 2, 1, 1, -1, 2, 150, 0, 0)
        while len(mst) % 4 != 0:
            mst += b"\x00"

        # 2. Native PC CharSpriteManager "CSM\0" with NULL slot 0, sprite_no=-1 on slot 1, SJIS char
        f2i = lambda f: struct.unpack("<i", struct.pack("<f", f))[0]
        csm_nat = (
            [ord("C"), ord("S"), ord("M"), 0, 0, 2]
            + [0]  # slot 0 NULL
            + [1] + pack_i32_cstr(bytes([0x82, 0xA0]))
            + [0, 24, 255, 200, 150, 255, f2i(0.0), f2i(1.0), 10, 20, 30, 255]
            + [100, 120, 50, 255, 1, -1]  # sprite_no == -1!
        )
        # Legacy xsystem4 CSM (skips NULL slot 0, puts slot 1 via handle 2001)
        csm_leg = (
            [ord("C"), ord("S"), ord("M"), 0, 0, 2]
            + [1] + pack_i32_cstr(b"A")
            + [0, 20, 255, 255, 255, 255, f2i(0.0), f2i(0.0), 0, 0, 0, 255]
            + [10, 20, 5, 255, 1, 2001]
        )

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
#include "system4/file.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "vm/heap.h"
#include "vm/page.h"
#include "savedata.h"
#include "hll/MsgLogManager.h"

struct ain *ain = NULL;
static char g_tmpdir[256];

char *savedir_path(const char *rel) {
    char *p = xmalloc(512);
    snprintf(p, 512, "%s/%s", g_tmpdir, rel);
    return p;
}
FILE *atomic_save_open(const char *path, const char *mode, char **tmp_out) {
    *tmp_out = xstrdup(path);
    return fopen(path, mode);
}
void atomic_save_abort(FILE *f, char *tmp) { if (f) fclose(f); free(tmp); }
bool atomic_save_commit(FILE *f, const char *path, char *tmp, bool backup) {
    (void)path;(void)backup; if (f) fclose(f); free(tmp); return true;
}
void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
struct page *alloc_page(enum page_type type, int type_index, int nr_vars) {
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(nr_vars > 0 ? nr_vars : 1));
    p->type = type; p->index = type_index; p->nr_vars = nr_vars; return p;
}
void free_page(struct page *page) { free(page); }
void delete_page_vars(struct page *page) { (void)page; }
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type data_type, int struct_type, bool init_structs) {
    (void)struct_type;(void)init_structs;
    struct page *p = alloc_page(ARRAY_PAGE, data_type, dims[0].i);
    p->a_type = data_type; p->array.rank = rank; return p;
}
struct vm_pointer *heap = NULL;
int heap_alloc_page(struct page *p) { (void)p; return 0; }
struct page *heap_get_page(int slot) { (void)slot; return NULL; }
int heap_alloc_string(struct string *s) { (void)s; return 0; }
struct string *heap_get_string(int slot) { (void)slot; return &EMPTY_STRING; }
int heap_alloc_slot(enum vm_pointer_type t) { (void)t; return 0; }
enum ain_data_type array_type(enum ain_data_type t) { return t; }

/* Real headers + minimal non-inline sprite stubs for CharSpriteManager & PassRegister */
#include "sprite.h"
bool scene_is_dirty = false;
bool game_rance02_mg = false;
const char *display_utf0(const char *s) { return s ? s : ""; }
bool save_symbols_equal(const char *a, const char *b) { return a && b && strcmp(a, b) == 0; }
void scene_register_sprite(struct sprite *sp) { (void)sp; }
void scene_unregister_sprite(struct sprite *sp) { (void)sp; }
void scene_set_sprite_z(struct sprite *sp, int z) { sp->z = z; }
struct sact_sprite *sact_get_sprite(int sp) { (void)sp; return NULL; }
Texture *sprite_get_texture(struct sact_sprite *sp) { return &sp->texture; }
void sprite_init(struct sact_sprite *sp) { memset(sp, 0, sizeof(*sp)); sp->blend_rate = 255; }
void sprite_free(struct sact_sprite *sp) { (void)sp; }
void sprite_set_pos(struct sact_sprite *sp, int x, int y) { sp->rect.x = x; sp->rect.y = y; }
void sprite_set_blend_rate(struct sact_sprite *sp, int r) { sp->blend_rate = r; }
int sprite_set_cg_from_asset(struct sact_sprite *sp, int no) { (void)sp;(void)no; return 1; }
void sprite_text_draw(struct sact_sprite *sp, struct string *s, struct text_style *ts) { (void)sp;(void)s;(void)ts; }
void sprite_init_color(struct sact_sprite *sp, int w, int h, int r, int g, int b, int a) { (void)sp;(void)w;(void)h;(void)r;(void)g;(void)b;(void)a; }
void gfx_delete_texture(Texture *t) { memset(t, 0, sizeof(*t)); }
void gfx_init_texture_blank(Texture *t, int w, int h) { memset(t, 0, sizeof(*t)); t->w = w; t->h = h; }
void gfx_fill_with_alpha(Texture *t, int x, int y, int w, int h, int r, int g, int b, int a) { (void)t;(void)x;(void)y;(void)w;(void)h;(void)r;(void)g;(void)b;(void)a; }
int gfx_render_text(Texture *t, float x, int y, char *s, struct text_style *ts, bool b) { (void)t;(void)x;(void)y;(void)s;(void)ts;(void)b; return 16; }
float gfx_size_text(struct text_style *ts, const char *s) { (void)ts;(void)s; return 16.0f; }
float gfx_size_char(struct text_style *ts, const char *ch) { (void)ts;(void)ch; return 8.0f; }
float gfx_size_char_extent(struct text_style *ts, const char *ch) { return gfx_size_char(ts, ch); }
bool save_is_strict_utf8(const char *s, size_t len) { (void)s;(void)len; return false; }
bool save_text_looks_like_utf8_cjk(const char *s, size_t len) { (void)s;(void)len; return false; }
char *save_transcode_utf8_to_cstr(const char *s, size_t len, bool dst_is_gbk, size_t *out_len) { (void)s;(void)len;(void)dst_is_gbk;(void)out_len; return NULL; }

#include "hll/iarray.c"
#include "hll/MsgLogManager.c"
#include "hll/PassRegister.c"
#include "hll/CharSpriteManager.c"

static struct page *make_int_array(const int32_t *words, int count) {
    struct page *p = alloc_page(ARRAY_PAGE, AIN_ARRAY_INT, count);
    p->a_type = AIN_ARRAY_INT; p->array.rank = 1;
    for (int i = 0; i < count; i++) p->values[i].i = words[i];
    return p;
}
"""
            + ints_to_c_i32_array("csm_nat_buf", csm_nat)
            + ints_to_c_i32_array("csm_leg_buf", csm_leg)
            + """
int main(int argc, char **argv) {
    assert(argc >= 2);
    snprintf(g_tmpdir, sizeof(g_tmpdir), "%s", argv[1]);

    /* 1. MsgLogManager Save/Load round-trip including small int with type < 1000 & 3-char string */
    MsgLogManager_AddInt(1102, 7777);
    MsgLogManager_AddInt(2, 42);
    struct string *s1 = cstr_to_string("Hello");
    struct string *s2 = cstr_to_string("abc");
    MsgLogManager_AddString(0, s1);
    MsgLogManager_AddString(0, s2);
    free_string(s1); free_string(s2);
    struct string *fn = cstr_to_string("msglog.dat");
    assert(MsgLogManager_Save(fn) == 1);
    MsgLogManager_ModuleFini();
    assert(MsgLogManager_Load(fn) == 1);
    assert(MsgLogManager_Numof() == 4);
    assert(MsgLogManager_GetType(0) == 1102 && MsgLogManager_GetInt(0) == 7777);
    assert(MsgLogManager_GetType(1) == 2 && MsgLogManager_GetInt(1) == 42);
    struct string *out = NULL;
    MsgLogManager_GetString(2, &out);
    assert(strcmp(out->text, "Hello") == 0);
    MsgLogManager_GetString(3, &out);
    assert(strcmp(out->text, "abc") == 0);
    free_string(out); free_string(fn);
    MsgLogManager_ModuleFini();

    /* 2. CharSpriteManager native PC "CSM\\0" (NULL slot 0, sprite_no=-1, SJIS char) + Save/Load + legacy */
    struct page *p_csm = make_int_array(csm_nat_buf, (int)(sizeof(csm_nat_buf)/4));
    assert(CharSpriteManager_Load(&p_csm));
    CharSpriteManager_Rebuild();
    assert(chars.size == 2 && chars.sprites[0] == NULL && chars.sprites[1] != NULL);
    assert(chars.sprites[1]->ch->size == 2 && (uint8_t)chars.sprites[1]->ch->text[0] == 0x82 && (uint8_t)chars.sprites[1]->ch->text[1] == 0xA0);
    struct page *csm_saved = NULL;
    assert(CharSpriteManager_Save(&csm_saved));
    assert(CharSpriteManager_Load(&csm_saved));
    CharSpriteManager_Rebuild();
    assert(chars.size == 2 && chars.sprites[0] == NULL && chars.sprites[1] != NULL);
    struct page *p_csm_leg = make_int_array(csm_leg_buf, (int)(sizeof(csm_leg_buf)/4));
    assert(CharSpriteManager_Load(&p_csm_leg));
    CharSpriteManager_Rebuild();
    assert(chars.size == 2 && chars.sprites[0] == NULL && chars.sprites[1] != NULL && strcmp(chars.sprites[1]->ch->text, "A") == 0);
    free_page(p_csm); free_page(csm_saved); free_page(p_csm_leg);

    /* 3. PassRegister raw_size==0 and trailing bytes accepted */
    uint8_t psr_empty[20] = { 'P','S','R',0, 0,0,0,0, 0,0,0,0, 0,0,0,0, 0,0,0,0 };
    struct passregister reg = {0};
    read_register_psr(&reg, psr_empty, sizeof(psr_empty));
    assert(reg.nr_strings == 0);

    /* 4. File.c generalized zlib header check matches all zlib levels (78 01, 78 5e, 78 9c, 78 da) */
    uint8_t zhdrs[][2] = { {0x78, 0x01}, {0x78, 0x5e}, {0x78, 0x9c}, {0x78, 0xda} };
    for (int i = 0; i < 4; i++) {
        uint8_t b0 = zhdrs[i][0], b1 = zhdrs[i][1];
        assert((b0 & 0x0f) == 8 && (b0 >> 4) <= 7 && (((unsigned)b0 << 8) | b1) % 31 == 0);
    }
    assert(!((((unsigned)0x78 << 8) | 0x00) % 31 == 0));

    printf("LEGACY_HLLS_OK\\n");
    return 0;
}
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out = compile_and_run(
                harness,
                extra_sources=[
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "zlib.c",
                    LIBSYS4_SRC / "hashtable.c",
                    LIBSYS4_SRC / "utfsjis.c",
                    ROOT / "src/cJSON.c",
                ],
                extra_flags=[
                    "-DUSE_GLES",
                    f"-I{ROOT / 'include'}",
                    f"-I{ROOT / 'src'}",
                    f"-I{LIBSYS4_INC}",
                    "-I/usr/include/SDL2",
                ],
                extra_libs=["-lSDL2"],
                args=[tmpdir],
            )
            self.assertIn("LEGACY_HLLS_OK", out)

        # Verify StoatSpriteEngine multisprite_decode_native_mst directly
        stoat_src = (ROOT / "src/hll/StoatSpriteEngine.c").read_text(encoding="utf-8")
        m_mst = re.search(r"struct mst_reader \{.*?static bool multisprite_decode_native_mst\(struct page \*data\)\r?\n\{.*?\r?\n\}", stoat_src, re.DOTALL)
        assert m_mst, "multisprite_decode_native_mst not found"
        mst_harness = (
            """
#include <assert.h>
#include <limits.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "system4.h"
#include "system4/little_endian.h"
#include "system4/string.h"
#include "gfx/font.h"
#include "vm/page.h"

#define NR_SP_TYPES 6
struct sact_sprite { bool show; };
struct multisprite {
    int type, z, origin_mode, alpha, cg;
    bool cg_dirty, moving, linked_message_frame;
    Point pos, default_pos;
    struct { int no, time; } trans;
    struct text_style ts;
    struct sact_sprite sp;
    char text_rendered[64];
};
static struct multisprite mock_ms[NR_SP_TYPES][16];
static void multisprite_clear(void) { memset(mock_ms, 0, sizeof(mock_ms)); }
static struct multisprite *multisprite_get(int t, int n) {
    if (t < 0 || t >= NR_SP_TYPES || n < 0 || n >= 16) return NULL;
    mock_ms[t][n].type = t;
    return &mock_ms[t][n];
}
static void sprite_set_show(struct sact_sprite *sp, bool s) { sp->show = s; }
static void StoatSpriteEngine_MultiSprite_SetText(int t, int n, struct string *s) {
    snprintf(mock_ms[t][n].text_rendered, sizeof(mock_ms[t][n].text_rendered), "%s", s->text);
}
"""
            + m_mst.group(0)
            + bytes_to_c_i32_array("mst_buf", bytes(mst))
            + """
int main(void) {
    int cnt = (int)(sizeof(mst_buf) / 4);
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)cnt);
    p->type = ARRAY_PAGE; p->a_type = AIN_ARRAY_INT; p->nr_vars = cnt;
    for (int i = 0; i < cnt; i++) p->values[i].i = mst_buf[i];
    assert(multisprite_decode_native_mst(p));
    assert(mock_ms[1][7].cg == 105 && mock_ms[1][7].pos.x == 10 && mock_ms[1][7].pos.y == 20 && mock_ms[1][7].alpha == 200 && mock_ms[1][7].sp.show);
    assert(strcmp(mock_ms[5][3].text_rendered, "HelloMST") == 0);
    assert(mock_ms[5][3].ts.color.r == 11 && mock_ms[5][3].ts.color.g == 22 && mock_ms[5][3].ts.color.b == 33);
    assert(mock_ms[5][3].ts.edge_color.r == 44 && mock_ms[5][3].ts.edge_color.g == 55 && mock_ms[5][3].ts.edge_color.b == 66);
    assert(mock_ms[5][3].ts.weight == 500 && mock_ms[5][3].linked_message_frame);
    /* Corrupt MST rejected cleanly */
    p->nr_vars = 5;
    assert(!multisprite_decode_native_mst(p));
    free(p);
    printf("MST_OK\\n");
    return 0;
}
"""
        )
        out_mst = compile_and_run(
            mst_harness,
            extra_sources=[LIBSYS4_SRC / "string.c", LIBSYS4_SRC / "system.c", LIBSYS4_SRC / "file.c", LIBSYS4_SRC / "utfsjis.c"],
            extra_flags=[f"-I{ROOT / 'include'}", f"-I{LIBSYS4_INC}", "-I/usr/include/SDL2"],
            extra_libs=["-lSDL2"],
        )
        self.assertIn("MST_OK", out_mst)

    def test_libsys4_vm_rsave_gsave_and_gd_ss_parse(self):
        # 1. Build a native System 4.3 rsave v14 buffer with:
        #    - RSAVE_GLOBALS, RSAVE_LOCALS, RSAVE_STRING(len=0), RSAVE_ARRAY(plain int),
        #      RSAVE_ARRAY(AIN_WRAP(AIN_STRUCT "Hero")), RSAVE_ARRAY(AIN_WRAP(AIN_ENUM "Job")),
        #      RSAVE_ARRAY(AIN_OPTION(AIN_INT)), RSAVE_STRUCT(trailing bool=1)
        def build_rsave_v14(native: bool) -> bytes:
            b = bytearray(b"RSM\x00" + struct.pack("<i", 14) + pack_cstr(b"K"))
            b += struct.pack("<i", 0)                 # nr_comments
            b += struct.pack("<i", -1)                # ip.return_addr = -1
            b += struct.pack("<iiiiii", 0, 0, 0, 0, 0, 0)  # stack=0, local_ptrs=0, frame_types=0, struct_ptrs=0, return_records=0, uk2=0
            b += struct.pack("<i", 7)                 # nr_heap_objs=7
            # [0] RSAVE_GLOBALS: ref=1, slots_size=4, slots=[42]
            b += struct.pack("<iiii", 0, 1, 4, 42)
            # [1] RSAVE_STRING: ref=1, len=0 (native allows len=0!)
            b += struct.pack("<iii", 2, 1, 0 if native else 1)
            if not native:
                b += b"\x00"
            # [2] RSAVE_ARRAY plain int
            if native:
                # ref=1, CType(data=10 INT, nr_sub=0), is_not_empty=1, slots_size=8, [100, 200]
                b += struct.pack("<iiiiiiii", 3, 1, 10, 0, 1, 8, 100, 200)
            else:
                b += struct.pack("<iiii", 3, 1, 0, 10) + b"\x00" + struct.pack("<iiii", 1, 8, 100, 200)
            # [3] RSAVE_ARRAY AIN_WRAP(82) -> AIN_STRUCT(13) "Hero"
            if native:
                b += struct.pack("<iiiiii", 3, 1, 82, 1, 13, 0) + pack_cstr(b"Hero") + pack_cstr(b"Hero") + struct.pack("<iii", 1, 4, 6)
            else:
                b += struct.pack("<iiii", 3, 1, 0, 82) + pack_cstr(b"@x4t:82:4:Hero:1:13:4:Hero:0") + struct.pack("<iii", 1, 4, 6)
            # [4] RSAVE_ARRAY AIN_WRAP(82) -> AIN_ENUM(92) "Job"
            if native:
                b += struct.pack("<iiiiii", 3, 1, 82, 1, 92, 0) + pack_cstr(b"Job") + pack_cstr(b"Job") + struct.pack("<iii", 1, 4, 3)
            else:
                b += struct.pack("<iiii", 3, 1, 0, 82) + pack_cstr(b"@x4t:82:3:Job:1:92:3:Job:0") + struct.pack("<iii", 1, 4, 3)
            # [5] RSAVE_ARRAY AIN_OPTION(86) -> AIN_INT(10)
            if native:
                b += struct.pack("<iiiiii", 3, 1, 86, 1, 10, 0) + struct.pack("<iiii", 1, 8, 5, 0)
            else:
                b += struct.pack("<iiii", 3, 1, 0, 86) + pack_cstr(b"@x4t:86:0::1:10:0::0") + struct.pack("<iiii", 1, 8, 5, 0)
            # [6] RSAVE_STRUCT: ref=1, ctor_flags=[1], name="Hero", slots=[77], [trailing bool=1 if native]
            b += struct.pack("<iiii", 4, 1, 1, 1) + pack_cstr(b"Hero") + struct.pack("<ii", 4, 77)
            if native:
                b += struct.pack("<i", 1)
            return bytes(b)

        # 2. Build rsave v8 with RSAVE_LOCALS.struct_ptr AND uk4=2 (two i32 pairs skipped)
        def build_rsave_v8() -> bytes:
            b = bytearray(b"RSM\x00" + struct.pack("<i", 8) + pack_cstr(b"RQ"))
            b += struct.pack("<i", 0)  # comments
            b += struct.pack("<i", -1) # ip
            b += struct.pack("<i", 0)  # uk1
            b += struct.pack("<iiiii", 0, 0, 0, 0, 0)  # stack, local_ptrs, frame_types, struct_ptrs, return_records
            b += struct.pack("<iii", 0, 0, 2)  # uk2=0, uk3=0, uk4=2
            b += struct.pack("<iiii", 11, 22, 33, 44)  # 2 uk4 pairs!
            b += struct.pack("<i", 1)  # nr_heap_objs=1
            # [0] RSAVE_LOCALS: ref=1, func="f", nr_types=1, types=[10], struct_ptr=555, slots_size=4, slots=[9]
            b += struct.pack("<ii", 1, 1) + pack_cstr(b"f") + struct.pack("<iiiii", 1, 10, 555, 4, 9)
            b += struct.pack("<i", 0)  # nr_func_names
            return bytes(b)

        # 3. Build a minimal GDSS ("serialize_struct") buffer for gd_ss_parse with rank=-1 and rank=2 (dims=[3,2])
        def build_gdss() -> bytes:
            # C0..C6 offsets
            # C1: 0 objs, C2: 0 globals, C3: 0 strings, C4: 2 arrays (rank=-1 empty, rank=2 3x2), C5: 0 vals + 0 structs, C6: empty
            c4 = bytearray()
            # arr[0]: rank=-1, nr_flat=0
            c4 += struct.pack("<ii", -1, 0)
            # arr[1]: rank=2, dims=[3, 2], nr_flat=2, row0=(3, INT, [1,2,3]), row1=(3, INT, [4,5,6])
            c4 += struct.pack("<iiii", 2, 3, 2, 2)
            c4 += struct.pack("<iiiii", 3, 10, 1, 2, 3)
            c4 += struct.pack("<iiiii", 3, 10, 4, 5, 6)
            c5 = struct.pack("<I", 0)  # nr_struct_defs=0
            hdr_len = 17 + 8 + 7 * 8  # magic(17) + uk(8) + 7*(off,cnt) = 81
            off = hdr_len
            secs = [
                (off, 0),            # C0
                (off, 0),            # C1
                (off, 0),            # C2
                (off, 0),            # C3
                (off, 2),            # C4
                (off + len(c4), 0),  # C5
                (off + len(c4) + len(c5), 0),  # C6
            ]
            raw = bytearray(b"serialize_struct\x00" + struct.pack("<II", 1000, 9))
            for o, c in secs:
                raw += struct.pack("<II", o, c)
            raw += c4 + c5
            return bytes(raw)

        rs14_nat = build_rsave_v14(True)
        rs14_leg = build_rsave_v14(False)
        rs8 = build_rsave_v8()
        gdss = build_gdss()

        # Extract gd_ss_parse + structs directly from savedata.c
        sd_src = (ROOT / "src/savedata.c").read_text(encoding="utf-8")
        m_gd = re.search(
            r"static const uint8_t GDSS_OUTER_MAGIC\[4\].*?static bool gd_ss_parse\(.*?\n\}\n",
            sd_src,
            re.DOTALL,
        )
        assert m_gd, "gd_ss_parse block not found"
        # Strip gd_ss_decompress_file (not needed for raw buffer test) to avoid file_open_utf8 dependency
        gd_block = re.sub(r"static bool gd_ss_decompress_file\(.*?\n\}\n", "", m_gd.group(0), flags=re.DOTALL)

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
#include "system4/savefile.h"
#include "system4/string.h"
"""
            + gd_block
            + bytes_to_c_u8_array("rs14_nat", rs14_nat)
            + bytes_to_c_u8_array("rs14_leg", rs14_leg)
            + bytes_to_c_u8_array("rs8_buf", rs8)
            + bytes_to_c_u8_array("gdss_buf", gdss)
            + """
int main(int argc, char **argv) {
    assert(argc >= 2);
    /* 1. rsave v14 native Windows PC */
    struct rsave *rs = xcalloc(1, sizeof(*rs));
    assert(rsave_parse((uint8_t *)rs14_nat, sizeof(rs14_nat), RSAVE_READ_ALL, rs) == SAVEFILE_SUCCESS);
    assert(rs->version == 14 && rs->nr_heap_objs == 7);
    struct rsave_heap_string *hs = rs->heap[1];
    assert(hs->tag == RSAVE_STRING && hs->len == 1 && hs->text[0] == '\\0');
    struct rsave_heap_array *a_int = rs->heap[2];
    assert(a_int->data_type == AIN_INT && a_int->nr_slots == 2 && a_int->slots[0] == 100 && a_int->slots[1] == 200);
    struct rsave_heap_array *a_wrap_s = rs->heap[3];
    assert(a_wrap_s->struct_type.name && strcmp(a_wrap_s->struct_type.name, "@x4t:82:4:Hero:1:13:4:Hero:0") == 0);
    struct rsave_heap_array *a_wrap_e = rs->heap[4];
    assert(a_wrap_e->struct_type.name && strcmp(a_wrap_e->struct_type.name, "@x4t:82:3:Job:1:92:3:Job:0") == 0);
    struct rsave_heap_array *a_opt = rs->heap[5];
    assert(a_opt->struct_type.name && strcmp(a_opt->struct_type.name, "@x4t:86:0::1:10:0::0") == 0);
    struct rsave_heap_struct *hst = rs->heap[6];
    assert(hst->tag == RSAVE_STRUCT && hst->nr_slots == 1 && hst->slots[0] == 77);
    rsave_free(rs);

    /* 2. rsave v14 legacy xsystem4 fallback */
    rs = xcalloc(1, sizeof(*rs));
    assert(rsave_parse((uint8_t *)rs14_leg, sizeof(rs14_leg), RSAVE_READ_ALL, rs) == SAVEFILE_SUCCESS);
    assert(rs->version == 14 && rs->nr_heap_objs == 7);
    rsave_free(rs);

    /* 3. rsave v8 with RSAVE_LOCALS.struct_ptr + uk4=2 pairs + full write/read round-trip */
    rs = xcalloc(1, sizeof(*rs));
    assert(rsave_parse((uint8_t *)rs8_buf, sizeof(rs8_buf), RSAVE_READ_ALL, rs) == SAVEFILE_SUCCESS);
    assert(rs->version == 8 && rs->uk4 == 2 && rs->uk4_pairs != NULL && rs->nr_heap_objs == 1);
    assert(rs->uk4_pairs[0] == 11 && rs->uk4_pairs[1] == 22 && rs->uk4_pairs[2] == 33 && rs->uk4_pairs[3] == 44);
    struct rsave_heap_frame *lf = rs->heap[0];
    assert(lf->tag == RSAVE_LOCALS && lf->struct_ptr == 555 && lf->slots[0] == 9);
    char rs8path[512];
    snprintf(rs8path, sizeof(rs8path), "%s/rs8_rt.asd", argv[1]);
    FILE *rsf = fopen(rs8path, "wb");
    assert(rsf && rsave_write(rs, rsf, false, 0) == SAVEFILE_SUCCESS);
    fclose(rsf);
    rsave_free(rs);
    enum savefile_error rs8err = SAVEFILE_SUCCESS;
    struct rsave *rs_rt = rsave_read(rs8path, RSAVE_READ_ALL, &rs8err);
    assert(rs_rt && rs8err == SAVEFILE_SUCCESS);
    assert(rs_rt->version == 8 && rs_rt->uk4 == 2 && rs_rt->uk4_pairs != NULL && rs_rt->nr_heap_objs == 1);
    assert(rs_rt->uk4_pairs[0] == 11 && rs_rt->uk4_pairs[1] == 22 && rs_rt->uk4_pairs[2] == 33 && rs_rt->uk4_pairs[3] == 44);
    struct rsave_heap_frame *lf2 = rs_rt->heap[0];
    assert(lf2->tag == RSAVE_LOCALS && lf2->struct_ptr == 555 && lf2->slots[0] == 9);
    rsave_free(rs_rt);

    /* 4. gsave v9 write + parse round-trip + v9 AIN_OPTION sub_type validation */
    struct gsave gs = {0};
    gs.key = xstrdup("DD");
    gs.version = 9;
    gs.group = xstrdup("GRP");
    gs.nr_strings = 1;
    gs.strings = xcalloc(1, sizeof(struct string *));
    gs.strings[0] = make_string("opt_str", 7);
    gs.nr_globals = 3;
    gs.globals = xcalloc(3, sizeof(struct gsave_global));
    gs.globals[0] = (struct gsave_global){ .type = AIN_INT, .sub_type = 0, .value = 123, .value2 = 456, .name = xstrdup("g0") };
    gs.globals[1] = (struct gsave_global){ .type = AIN_OPTION, .sub_type = AIN_INT, .value = -1, .value2 = 1, .name = xstrdup("g1") };
    gs.globals[2] = (struct gsave_global){ .type = AIN_OPTION, .sub_type = AIN_STRING, .value = 0, .value2 = 0, .name = xstrdup("g2") };
    gs.nr_struct_defs = 1;
    gs.struct_defs = xcalloc(1, sizeof(struct gsave_struct_def));
    gs.struct_defs[0].name = xstrdup("S");
    gs.struct_defs[0].nr_fields = 1;
    gs.struct_defs[0].fields = xcalloc(1, sizeof(struct gsave_field_def));
    gs.struct_defs[0].fields[0] = (struct gsave_field_def){ .type = AIN_WRAP, .sub_type = AIN_REF_STRUCT, .name = xstrdup("f0") };

    char gspath[512];
    snprintf(gspath, sizeof(gspath), "%s/gs9.asd", argv[1]);
    FILE *tmpf = fopen(gspath, "wb");
    assert(tmpf);
    assert(gsave_write(&gs, tmpf, false, 0) == SAVEFILE_SUCCESS);
    fclose(tmpf);
    struct gsave *gs2 = gsave_read(gspath, &(enum savefile_error){0});
    assert(gs2 && gs2->version == 9 && gs2->nr_globals == 3);
    assert(gs2->globals[0].value == 123 && gs2->globals[0].value2 == 456);
    assert(gs2->globals[1].type == AIN_OPTION && gs2->globals[1].sub_type == AIN_INT && gs2->globals[1].value == -1 && gs2->globals[1].value2 == 1);
    assert(gs2->globals[2].type == AIN_OPTION && gs2->globals[2].sub_type == AIN_STRING && gs2->globals[2].value == 0 && gs2->globals[2].value2 == 0);
    assert(gs2->nr_struct_defs == 1 && gs2->struct_defs[0].fields[0].sub_type == AIN_REF_STRUCT);
    gsave_free(gs2);

    /* Out-of-bounds AIN_OPTION<AIN_STRING> index when Some (value2==0) must fail validation */
    gs.globals[2].value = 99;
    tmpf = fopen(gspath, "wb");
    assert(tmpf && gsave_write(&gs, tmpf, false, 0) == SAVEFILE_SUCCESS);
    fclose(tmpf);
    enum savefile_error gserr = SAVEFILE_SUCCESS;
    assert(gsave_read(gspath, &gserr) == NULL && gserr == SAVEFILE_INVALID);
    /* Unsupported AIN_IFACE_WRAP must fail validation */
    gs.globals[2].type = AIN_IFACE_WRAP;
    gs.globals[2].sub_type = AIN_IFACE_WRAP;
    gs.globals[2].value = -1;
    tmpf = fopen(gspath, "wb");
    assert(tmpf && gsave_write(&gs, tmpf, false, 0) == SAVEFILE_SUCCESS);
    fclose(tmpf);
    gserr = SAVEFILE_SUCCESS;
    assert(gsave_read(gspath, &gserr) == NULL && gserr == SAVEFILE_INVALID);

    free(gs.key); free(gs.group);
    free_string(gs.strings[0]); free(gs.strings);
    free(gs.globals[0].name); free(gs.globals[1].name); free(gs.globals[2].name); free(gs.globals);
    free(gs.struct_defs[0].name); free(gs.struct_defs[0].fields[0].name); free(gs.struct_defs[0].fields); free(gs.struct_defs);

    /* 5. gd_ss_parse: rank=-1 empty array + rank=2 2D array (dims=[3,2], 2 rows) */
    uint8_t *raw_copy = xmalloc(sizeof(gdss_buf));
    memcpy(raw_copy, gdss_buf, sizeof(gdss_buf));
    struct gd_ss_parsed parsed;
    assert(gd_ss_parse(raw_copy, (uint32_t)sizeof(gdss_buf), &parsed));
    assert(parsed.nr_arrays == 2);
    assert(parsed.arrays[0].rank == -1 && parsed.arrays[0].count == 0);
    assert(parsed.arrays[1].rank == 2 && parsed.arrays[1].dims[0] == 3 && parsed.arrays[1].dims[1] == 2);
    assert(parsed.arrays[1].nr_flats == 2 && parsed.arrays[1].flats != NULL);
    assert(gd_read_i32_le(parsed.arrays[1].flats[0].elems_le + 8) == 3);
    assert(gd_read_i32_le(parsed.arrays[1].flats[1].elems_le + 8) == 6);
    gd_ss_free_parsed(&parsed);

    printf("LIBSYS4_VM_OK\\n");
    return 0;
}
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out = compile_and_run(
                harness,
                extra_sources=[
                    LIBSYS4_SRC / "savefile.c",
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "mt19937int.c",
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "zlib.c",
                    LIBSYS4_SRC / "utfsjis.c",
                ],
                extra_flags=[f"-I{LIBSYS4_INC}"],
                args=[tmpdir],
            )
            self.assertIn("LIBSYS4_VM_OK", out)

    def test_codex_gsave_v9_null_sentinels_and_gdss_multidim_export(self):
        # 1. Verify Codex P1: gd_ss_repair_raw_nulls preserves rank=-1 and rank=2 (all rows)
        #    through gd_ss_builder_write_file -> gd_ss_decompress_file -> gd_ss_parse.
        # 2. Verify Codex P2: gsave_to_vm_value / gsave_to_vm_value_typed decode v9 value==-1
        #    for AIN_STRING, AIN_STRUCT, AIN_ARRAY_TYPE, AIN_ARRAY, and AIN_WRAP without VM_ERROR.
        c4 = bytearray()
        c4 += struct.pack("<ii", -1, 0)                      # arr[0]: empty rank=-1
        c4 += struct.pack("<iiii", 2, 3, 2, 2)               # arr[1]: rank=2, dims=[3,2], nr_flats=2
        c4 += struct.pack("<iiiii", 3, 10, 1, 2, 3)          # row 0
        c4 += struct.pack("<iiiii", 3, 10, 4, 5, 6)          # row 1
        c5 = struct.pack("<I", 0)
        hdr_len = 17 + 8 + 7 * 8
        off = hdr_len
        secs = [
            (off, 0), (off, 0), (off, 0), (off, 0),
            (off, 2), (off + len(c4), 0), (off + len(c4) + len(c5), 0),
        ]
        gdss = bytearray(b"serialize_struct\x00" + struct.pack("<II", 1000, 9))
        for o, c in secs:
            gdss += struct.pack("<II", o, c)
        gdss += c4 + c5

        sd_src = (ROOT / "src/savedata.c").read_text(encoding="utf-8")

        def slice_between(start_marker: str, end_marker: str) -> str:
            i = sd_src.index(start_marker)
            j = sd_src.index(end_marker, i)
            return sd_src[i:j]

        gd_parse_blk = slice_between("static const uint8_t GDSS_OUTER_MAGIC[4]", "static bool gd_ss_detect_is_gbk(")
        x4ss_buf_blk = slice_between("struct x4ss_buf {", "static void x4ss_put_cstr(")
        builder_blk = slice_between("struct gd_ss_bschema_field {", "static int32_t gd_ss_wrap_to_ref(")
        is_struct_blk = slice_between("static bool gd_ss_type_is_struct_or_iface(", "static const char *gd_ss_member_save_name(")
        repair_blk = slice_between("static void gd_ss_barray_copy_from_parsed(", "static bool gd_ss_repair_raw_with_ain(")
        gsave_vm_blk = slice_between("static bool gsave_v9_type_is_unserialized(", "static int *resolve_gsave_globals(")
        load_globals_blk = slice_between("int load_globals_from_gsave(", "static char *make_comment_sidecar_path(")

        harness = (
            """
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#include "system4.h"
#include "system4/ain.h"
#include "system4/file.h"
#include "system4/savefile.h"
#include "system4/string.h"
#include "vm/heap.h"
#include "vm/page.h"

struct ain *ain = NULL;
static struct ain mock_ain = { .version = 14 };
static struct vm_pointer mock_heap[64];
static int mock_next_slot = 1;
struct vm_pointer *heap = mock_heap;
static int mock_elem_fini_calls = 0;

void _vm_error(const char *fmt, ...) { fprintf(stderr, "VM_ERROR: %s\\n", fmt); abort(); }
const char *ain_strtype(struct ain *a, enum ain_data_type t, int s) { (void)a;(void)t;(void)s; return ""; }
const char *display_sjis0(const char *s) { return s ? s : ""; }
const char *display_sjis1(const char *s) { return s ? s : ""; }
FILE *atomic_save_open(const char *path, const char *mode, char **tmp_out) { *tmp_out = xstrdup(path); return fopen(path, mode); }
void atomic_save_abort(FILE *f, char *tmp) { if (f) fclose(f); free(tmp); }
bool atomic_save_commit(FILE *f, const char *path, char *tmp, bool backup) { (void)path;(void)backup; if (f) fclose(f); free(tmp); return true; }

struct gsave_str_ctx { bool src_is_gbk; bool src_is_utf8; bool dst_is_gbk; bool raw_lookup_keys; };
static struct string *save_decode_gsave_string(const char *s, size_t n, const struct gsave_str_ctx *c) { (void)c; return make_string(s, n); }
static bool gsave_struct_matches(struct ain_struct *st, const char *n, struct gsave_record *r, struct gsave *s, struct gsave_struct_def *sd) {
    (void)r;(void)s;(void)sd; return st && st->name && n && strcmp(st->name, n) == 0;
}
static int struct_member_index(struct ain_struct *st, const char *n) {
    for (int i = 0; i < st->nr_members; i++) {
        if (st->members[i].name && strcmp(st->members[i].name, n) == 0)
            return i;
    }
    return -1;
}
static union vm_value gsave_to_vm_value(struct gsave *save, enum ain_data_type type, int struct_type, int array_rank, int32_t value, const struct gsave_str_ctx *ctx);
static union vm_value gsave_to_vm_value_typed(struct gsave *save, const struct ain_type *type, int32_t value, const struct gsave_str_ctx *ctx);
static bool save_names_equal(const char *a, const char *b) { return a && b && strcmp(a, b) == 0; }
static bool should_preserve_static_global(int idx) { (void)idx; return false; }
static bool gsave_target_is_gbk(const char *k, const char *g) { (void)k;(void)g; return false; }
static bool gsave_detect_encoding(const struct gsave *s, const int *r, const char *k, const char *g, bool d, bool *u) { (void)s;(void)r;(void)k;(void)g; if (u) *u = false; return d; }
static bool gsave_is_raw_lookup_extra_group(const char *k, const char *g) { (void)k;(void)g; return false; }
static int *resolve_gsave_globals(struct gsave *save, const char *group_name) {
    (void)group_name;
    int *res = xmalloc(sizeof(int) * (size_t)(save->nr_globals > 0 ? save->nr_globals : 1));
    for (int i = 0; i < save->nr_globals; i++) {
        res[i] = -1;
        for (int g = 0; g < ain->nr_globals; g++) {
            if (ain->globals[g].name && save->globals[i].name && strcmp(ain->globals[g].name, save->globals[i].name) == 0) {
                res[i] = g;
                break;
            }
        }
    }
    return res;
}

int heap_alloc_slot(enum vm_pointer_type t) { int s = mock_next_slot++; heap[s].type = t; heap[s].ref = 1; return s; }
int heap_alloc_page(struct page *p) { int s = heap_alloc_slot(VM_PAGE); heap[s].page = p; return s; }
void heap_set_page(int slot, struct page *p) { heap[slot].page = p; }
struct page *heap_get_page(int slot) { return (slot >= 0 && slot < 64) ? heap[slot].page : NULL; }
void delete_page(int slot) { (void)slot; }
int ain_type_slot_width(const struct ain_type *t) {
    if (!t) return 1;
    if (t->data == AIN_OPTION) return (t->array_type ? ain_type_slot_width(t->array_type) : 1) + 1;
    if (t->data == AIN_IFACE || t->data == AIN_IFACE_WRAP || t->data == AIN_REF_OPTION) return 2;
    if (t->data == AIN_WRAP) return (t->array_type && (t->array_type->data == AIN_STRUCT || t->array_type->data == AIN_STRING || t->array_type->data == AIN_ARRAY)) ? 1 : 2;
    return 1;
}
int elem_value_fini(const union vm_value *vals, const struct ain_type *type, bool call_dtor) {
    (void)call_dtor;
    int w = ain_type_slot_width(type);
    if (type->data == AIN_OPTION && vals[w - 1].i == 0)
        mock_elem_fini_calls++;
    return w;
}
void global_set(int varno, union vm_value val, bool call_dtors) {
    (void)call_dtors;
    heap[0].page->values[varno] = val;
}
int alloc_struct(int no) {
    struct ain_struct *st = &ain->structures[no];
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)st->nr_members);
    p->type = STRUCT_PAGE;
    p->index = no;
    p->nr_vars = st->nr_members;
    for (int i = 0; i < st->nr_members; i++) {
        if (st->members[i].type.data == AIN_OPTION && i + 1 < st->nr_members) {
            p->values[i].i = -1;
            p->values[i + 1].i = 1;
        } else if (st->members[i].type.data == AIN_IFACE && i + 1 < st->nr_members) {
            p->values[i].i = -1;
            p->values[i + 1].i = 0;
        } else if (st->members[i].type.data == AIN_WRAP) {
            p->values[i].i = -1;
        }
    }
    return heap_alloc_page(p);
}
struct page *alloc_array(int rank, union vm_value *dims, enum ain_data_type dt, int st, bool init) { (void)rank;(void)dims;(void)dt;(void)st;(void)init; return NULL; }
struct page *v12_array_new(const struct ain_type *et, int len, bool init) {
    (void)init;
    int w = ain_type_slot_width(et);
    struct page *p = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * (size_t)(len * w));
    p->type = ARRAY_PAGE;
    p->a_type = AIN_ARRAY;
    p->array.rank = 1;
    p->array.element_type = *et;
    p->nr_vars = len * w;
    for (int i = 0; i < len; i++) {
        if (et->data == AIN_OPTION) {
            p->values[i * w].i = -1;
            p->values[i * w + w - 1].i = 1;
        }
    }
    return p;
}
bool nested_array(struct page *p) { return p && p->array.rank > 1; }
const struct ain_type *variable_full_type(struct page *p, int varno) {
    if (p->type == STRUCT_PAGE) return &ain->structures[p->index].members[varno].type;
    if (p->type == ARRAY_PAGE && p->a_type == AIN_ARRAY) return &p->array.element_type;
    return NULL;
}
enum ain_data_type variable_type(struct page *p, int varno, int *st, int *rank) {
    const struct ain_type *t = variable_full_type(p, varno);
    if (!t) return AIN_VOID;
    if (st) *st = t->struc;
    if (rank) *rank = t->rank;
    return t->data;
}
void variable_fini(union vm_value v, enum ain_data_type t, bool d) { (void)v;(void)t;(void)d; }
union vm_value variable_initval(enum ain_data_type t) { (void)t; return vm_int(-1); }
union vm_value variable_initval_typed(const struct ain_type *t) {
    (void)t;
    int s = heap_alloc_slot(VM_PAGE);
    heap[s].page = NULL;
    return vm_int(s);
}
"""
            + gsave_vm_blk
            + load_globals_blk
            + gd_parse_blk
            + x4ss_buf_blk
            + builder_blk
            + is_struct_blk
            + repair_blk
            + bytes_to_c_u8_array("gdss_buf", bytes(gdss))
            + """
int main(int argc, char **argv) {
    assert(argc >= 2);
    ain = &mock_ain;

    /* 1. Codex P1: gd_ss_repair_raw_nulls preserves rank=-1 empty & rank=2 (all rows!) through PC export */
    char exp_path[512];
    snprintf(exp_path, sizeof(exp_path), "%s/exported_2d.dat", argv[1]);
    uint8_t *raw_rep = xmalloc(sizeof(gdss_buf));
    memcpy(raw_rep, gdss_buf, sizeof(gdss_buf));
    assert(gd_ss_repair_raw_nulls(raw_rep, (uint32_t)sizeof(gdss_buf), exp_path));
    uint8_t *rt_raw = NULL;
    uint32_t rt_ulen = 0;
    assert(gd_ss_decompress_file(exp_path, &rt_raw, &rt_ulen));
    struct gd_ss_parsed rt;
    assert(gd_ss_parse(rt_raw, rt_ulen, &rt));
    assert(rt.nr_arrays == 2);
    assert(rt.arrays[0].rank == -1 && rt.arrays[0].count == 0);
    assert(rt.arrays[1].rank == 2 && rt.arrays[1].dims[0] == 3 && rt.arrays[1].dims[1] == 2);
    assert(rt.arrays[1].nr_flats == 2 && rt.arrays[1].flats != NULL);
    assert(gd_read_i32_le(rt.arrays[1].flats[0].elems_le + 0) == 1);
    assert(gd_read_i32_le(rt.arrays[1].flats[0].elems_le + 8) == 3);
    assert(gd_read_i32_le(rt.arrays[1].flats[1].elems_le + 0) == 4);
    assert(gd_read_i32_le(rt.arrays[1].flats[1].elems_le + 8) == 6);
    gd_ss_free_parsed(&rt);

    /* 2. gsave v9 -1 null sentinels decode cleanly without VM_ERROR */
    struct gsave gs = { .version = 9 };
    struct gsave_str_ctx sctx = {0};
    struct ain_type t_str = { .data = AIN_STRING };
    struct ain_type t_st = { .data = AIN_STRUCT, .struc = 0 };
    struct ain_type t_wrap_st = { .data = AIN_WRAP, .array_type = &t_st };
    struct ain_type t_arr_old = { .data = AIN_ARRAY_INT, .rank = 1 };
    struct ain_type t_int = { .data = AIN_INT };
    struct ain_type t_arr_v12 = { .data = AIN_ARRAY, .rank = 1, .array_type = &t_int };
    struct ain_type t_opt_int = { .data = AIN_OPTION, .array_type = &t_int };
    struct ain_type t_opt_str = { .data = AIN_OPTION, .array_type = &t_str };
    struct ain_type t_opt_wrap = { .data = AIN_OPTION, .array_type = &t_wrap_st };
    struct ain_type t_iface = { .data = AIN_IFACE, .struc = 0 };
    struct ain_type t_arr_opt = { .data = AIN_ARRAY, .rank = 1, .array_type = &t_opt_int };

    union vm_value vs = gsave_to_vm_value_typed(&gs, &t_str, -1, &sctx);
    assert(vs.i > 0 && heap[vs.i].s == &EMPTY_STRING);
    union vm_value vst = gsave_to_vm_value_typed(&gs, &t_st, -1, &sctx);
    assert(vst.i == -1);
    union vm_value va_old = gsave_to_vm_value_typed(&gs, &t_arr_old, -1, &sctx);
    assert(va_old.i > 0 && heap[va_old.i].page == NULL);
    union vm_value va_v12 = gsave_to_vm_value_typed(&gs, &t_arr_v12, -1, &sctx);
    assert(va_v12.i > 0 && heap[va_v12.i].page == NULL);

    /* 3. Codex P2: v9 composite globals (AIN_OPTION<int>, AIN_OPTION<string>, AIN_OPTION<wrap>,
     *    AIN_IFACE, AIN_WRAP, struct with AIN_OPTION member, array<option<int>>) */
    struct ain_variable st_members[4] = {
        { .name = "m_opt", .type = t_opt_int },
        { .name = "",      .type = { .data = AIN_VOID } },
        { .name = "m_if",  .type = t_iface },
        { .name = "",      .type = { .data = AIN_VOID } },
    };
    struct ain_struct mock_st = { .name = "TestOptStruct", .nr_members = 4, .members = st_members };
    mock_ain.nr_structures = 1;
    mock_ain.structures = &mock_st;

    struct ain_variable mock_globals[11] = {
        { .name = "opt_int",  .type = t_opt_int },
        { .name = "",         .type = { .data = AIN_VOID } },
        { .name = "opt_str",  .type = t_opt_str },
        { .name = "",         .type = { .data = AIN_VOID } },
        { .name = "opt_wrap", .type = t_opt_wrap },
        { .name = "",         .type = { .data = AIN_VOID } },
        { .name = "g_iface",  .type = t_iface },
        { .name = "",         .type = { .data = AIN_VOID } },
        { .name = "g_wrap",   .type = t_wrap_st },
        { .name = "g_st",     .type = t_st },
        { .name = "g_arr",    .type = t_arr_opt },
    };
    mock_ain.nr_globals = 11;
    mock_ain.globals = mock_globals;

    struct page *gpage = xcalloc(1, sizeof(struct page) + sizeof(union vm_value) * 11);
    gpage->type = GLOBAL_PAGE;
    gpage->nr_vars = 11;
    /* Initialize runtime state: opt_int=None, opt_str=Some(slot), opt_wrap=Some(99), g_iface=(42,7), g_wrap=55 */
    gpage->values[0].i = -1; gpage->values[1].i = 1;
    gpage->values[2].i = 12; gpage->values[3].i = 0;
    gpage->values[4].i = 99; gpage->values[5].i = 0;
    gpage->values[6].i = 42; gpage->values[7].i = 7;
    gpage->values[8].i = 55;
    gpage->values[9].i = -1;
    gpage->values[10].i = -1;
    heap[0].type = VM_PAGE;
    heap[0].page = gpage;

    struct string *s0 = make_string("hello_opt", 9);
    struct string *strs[1] = { s0 };
    struct gsave_keyval kvs[4] = {
        { .value = 88 }, { .value = 0 }, { .value = -1 }, { .value = 0 },
    };
    int32_t rec_idx[4] = { 0, 1, 2, 3 };
    struct gsave_record recs[1] = {
        { .struct_index = 0, .nr_indices = 4, .indices = rec_idx },
    };
    struct gsave_field_def fdefs[4] = {
        { .type = AIN_OPTION, .name = "m_opt", .sub_type = AIN_INT },
        { .type = AIN_VOID,   .name = "",      .sub_type = 0 },
        { .type = AIN_IFACE,  .name = "m_if",  .sub_type = AIN_IFACE },
        { .type = AIN_VOID,   .name = "",      .sub_type = 0 },
    };
    struct gsave_struct_def sdefs[1] = {
        { .name = "TestOptStruct", .nr_fields = 4, .fields = fdefs },
    };
    struct gsave_array_value avals[4] = {
        { .value = 99, .type = AIN_OPTION }, { .value = 0, .type = AIN_OPTION },
        { .value = -1, .type = AIN_OPTION }, { .value = 1, .type = AIN_OPTION },
    };
    struct gsave_flat_array fa = { .nr_values = 4, .type = AIN_OPTION, .values = avals };
    int32_t adims[1] = { 4 };
    struct gsave_array arrs[1] = { { .rank = 1, .dimensions = adims, .nr_flat_arrays = 1, .flat_arrays = &fa } };

    struct gsave_global gvals[7] = {
        { .type = AIN_OPTION, .value = 77, .name = "opt_int",  .sub_type = AIN_INT,        .value2 = 0 },
        { .type = AIN_OPTION, .value = 0,  .name = "opt_str",  .sub_type = AIN_STRING,     .value2 = 0 },
        { .type = AIN_OPTION, .value = -1, .name = "opt_wrap", .sub_type = AIN_REF_STRUCT, .value2 = 1 },
        { .type = AIN_IFACE,  .value = -1, .name = "g_iface",  .sub_type = AIN_IFACE,      .value2 = 0 },
        { .type = AIN_WRAP,   .value = -1, .name = "g_wrap",   .sub_type = AIN_REF_STRUCT, .value2 = 0 },
        { .type = AIN_STRUCT, .value = 0,  .name = "g_st",     .sub_type = AIN_STRUCT,     .value2 = 0 },
        { .type = AIN_ARRAY,  .value = 0,  .name = "g_arr",    .sub_type = AIN_ARRAY,      .value2 = 0 },
    };
    struct gsave gs9 = {
        .key = "DD", .version = 9, .group = "",
        .nr_globals = 7, .globals = gvals,
        .nr_strings = 1, .strings = strs,
        .nr_records = 1, .records = recs,
        .nr_keyvals = 4, .keyvals = kvs,
        .nr_struct_defs = 1, .struct_defs = sdefs,
        .nr_arrays = 1, .arrays = arrs,
    };
    int loaded_n = 0;
    assert(load_globals_from_gsave(&gs9, "DD", "", &loaded_n) == 1);
    assert(loaded_n == 7);
    /* opt_int: None -> Some(77) */
    assert(gpage->values[0].i == 77 && gpage->values[1].i == 0);
    /* opt_str: Some(old) -> Some("hello_opt"), old slot finalized */
    assert(mock_elem_fini_calls == 1);
    assert(gpage->values[2].i > 0 && gpage->values[3].i == 0);
    assert(strcmp(heap[gpage->values[2].i].s->text, "hello_opt") == 0);
    /* opt_wrap, g_iface, g_wrap: unserialized NOOP preserves live runtime slots untouched! */
    assert(gpage->values[4].i == 99 && gpage->values[5].i == 0);
    assert(gpage->values[6].i == 42 && gpage->values[7].i == 7);
    assert(gpage->values[8].i == 55);
    /* struct with AIN_OPTION<int> member restores both payload & discriminator, keeps m_if=(-1,0) */
    struct page *sp = heap[gpage->values[9].i].page;
    assert(sp && sp->values[0].i == 88 && sp->values[1].i == 0 && sp->values[2].i == -1 && sp->values[3].i == 0);
    /* array<option<int>> restores [Some(99), None] */
    struct page *ap = heap[gpage->values[10].i].page;
    assert(ap && ap->nr_vars == 4);
    assert(ap->values[0].i == 99 && ap->values[1].i == 0);
    assert(ap->values[2].i == -1 && ap->values[3].i == 1);

    /* Now transition opt_int Some(77)->None and opt_str Some("hello_opt")->None */
    gvals[0].value = -1; gvals[0].value2 = 1;
    gvals[1].value = -1; gvals[1].value2 = 1;
    assert(load_globals_from_gsave(&gs9, "DD", "", &loaded_n) == 1);
    assert(gpage->values[0].i == -1 && gpage->values[1].i == 1);
    assert(gpage->values[2].i == -1 && gpage->values[3].i == 1);
    assert(mock_elem_fini_calls == 3);

    /* Mismatched option sub_type must fail cleanly (return 0) instead of corrupting slots */
    gvals[0].sub_type = AIN_STRING;
    assert(load_globals_from_gsave(&gs9, "DD", "", &loaded_n) == 0);

    free_string(s0);
    free(gpage);
    printf("CODEX_FIXES_OK\\n");
    return 0;
}
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out = compile_and_run(
                harness,
                extra_sources=[
                    LIBSYS4_SRC / "buffer.c",
                    LIBSYS4_SRC / "file.c",
                    LIBSYS4_SRC / "string.c",
                    LIBSYS4_SRC / "system.c",
                    LIBSYS4_SRC / "utfsjis.c",
                    LIBSYS4_SRC / "zlib.c",
                ],
                extra_flags=[f"-I{ROOT / 'include'}", f"-I{LIBSYS4_INC}"],
                args=[tmpdir],
            )
            self.assertIn("CODEX_FIXES_OK", out)


if __name__ == "__main__":
    unittest.main()
