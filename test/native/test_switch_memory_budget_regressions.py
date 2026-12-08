#!/usr/bin/env python3
"""Native ASan/LSan/UBSan regression tests for Switch Dohna Dohna OOM & memory fixes:

1. cproc_cg_cache VRAM byte budget & LRU eviction (xsystem4/src/parts/construction.c):
   - Enforces VRAM byte budget so loading 30+ 1481x1935 (10.93 MB) Dohna Dohna portraits
     never accumulates 317 MB - 2.8 GB of pinned VRAM.
   - Evicts LRU textures before allocating the replacement texture.
   - Handles single textures larger than the byte budget (keeps slot 0 alive for caller).
   - Shrinks immediately on parts_cproc_set_cache_budget() and accurately recounts bytes
     on cproc_cg_cache_on_gl_reset() / remap failure / parts_cproc_cache_clear().
2. EX string interning and single-block scan (libsys4/src/ex.c):
   - Deduplicates repeated tree/leaf/table strings via COW refcounted struct string.
   - Safely handles EX_STRING -> EX_INT cell coercion without UAF or leaks.
   - ex_read_block_file() skips non-matching blocks and returns only the requested block
     (or NULL if absent), avoiding parsing the full 97 MB dohnadohnaEx.ex for audio mixers.
3. Switch Applet Mode wiring and tightened Switch cache budgets across parts/flat/text/hub.
"""
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[3]
XSYS4 = ROOT / "xsystem4"
SYS4 = XSYS4 / "subprojects" / "libsys4"


def extract_function(path: Path, signature_prefix: str) -> str:
    src = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^{re.escape(signature_prefix)}[^;{{}}]*\{{", re.MULTILINE)
    m = pattern.search(src)
    if not m:
        raise AssertionError(f"Function not found: {signature_prefix} in {path}")
    start = m.start()
    brace = src.index("{", start)
    depth = 0
    i = brace
    in_str = None
    in_line_comment = False
    in_block_comment = False
    while i < len(src):
        ch = src[i]
        nxt = src[i + 1] if i + 1 < len(src) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 1
        elif in_str:
            if ch == "\\":
                i += 1
            elif ch == in_str:
                in_str = None
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch in ('"', "'"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start : i + 1]
        i += 1
    raise AssertionError(f"Unbalanced braces for {signature_prefix}")


def compile_and_run(c_source: str, extra_sources=(), extra_flags=(), libs=()) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "harness.c"
        exe = Path(tmp) / "harness"
        src.write_text(c_source, encoding="utf-8")
        cmd = [
            "cc",
            "-std=gnu11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O1",
            "-g",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            *extra_flags,
            str(src),
            *[str(p) for p in extra_sources],
            "-o",
            str(exe),
            *libs,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(f"Compile failed:\n{res.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        if run.returncode != 0:
            raise AssertionError(
                f"Run failed ({run.returncode}):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}"
            )
        return run.stdout.strip()


def _ex_pascal_str(b: bytes) -> bytes:
    raw = b + b"\x00"
    pad = (-len(raw)) & 3
    raw += b"\x00" * pad
    return struct.pack("<I", len(raw)) + raw


def _ex_encode_table() -> bytes:
    tbl = bytearray(256)
    inv = bytearray(256)
    for i in range(256):
        t = i
        cnt = bin(i).count("1")
        if (cnt & 1) == 0:
            v = ((t << (8 - cnt)) | (t >> cnt)) & 0xFF
        else:
            v = ((t >> (8 - cnt)) | (t << cnt)) & 0xFF
        tbl[i] = v
        inv[v] = i
    return bytes(inv)


def _build_synthetic_ex(sound_group_name: bytes) -> bytes:
    # Block 0: EX_TREE with 64 leaves repeating the same leaf name and string value
    repeated_name = _ex_pascal_str(b"MotionNode")
    repeated_val = _ex_pascal_str(b"SharedValue")
    tree_body = bytearray()
    tree_body += _ex_pascal_str(b"Root")
    tree_body += struct.pack("<II", 0, 64)  # is_leaf=0, nr_children=64
    for _ in range(64):
        leaf_payload = repeated_name + repeated_val
        tree_body += repeated_name
        tree_body += struct.pack("<III", 1, 3, len(leaf_payload))  # is_leaf=1, EX_STRING=3, size
        tree_body += leaf_payload
        tree_body += struct.pack("<I", 0)  # trailing zero
    blk0_data = _ex_pascal_str(b"BigTree") + bytes(tree_body)
    blk0 = struct.pack("<II", 6, len(blk0_data)) + blk0_data  # EX_TREE=6

    # Block 1: EX_TABLE with EX_INT column whose cell is stored as EX_STRING "42" (triggers coercion + free_string)
    tbl_body = bytearray()
    tbl_body += struct.pack("<I", 1)  # nr_fields=1
    tbl_body += struct.pack("<I", 1) + _ex_pascal_str(b"ColInt") + struct.pack("<II", 0, 0)
    tbl_body += struct.pack("<II", 1, 1)  # nr_columns=1, nr_rows=1
    tbl_body += struct.pack("<I", 3) + _ex_pascal_str(b"42")  # EX_STRING cell in EX_INT col
    blk1_data = _ex_pascal_str(b"CoerceTable") + bytes(tbl_body)
    blk1 = struct.pack("<II", 4, len(blk1_data)) + blk1_data  # EX_TABLE=4

    # Block 2: EX_TABLE matching sound_group_name (3 cols: int, string, float)
    sg_body = bytearray()
    sg_body += struct.pack("<I", 3)  # nr_fields=3
    sg_body += struct.pack("<I", 1) + _ex_pascal_str(b"Id") + struct.pack("<II", 0, 0)
    sg_body += struct.pack("<I", 3) + _ex_pascal_str(b"Name") + struct.pack("<II", 0, 0)
    sg_body += struct.pack("<I", 2) + _ex_pascal_str(b"Vol") + struct.pack("<II", 0, 0)
    sg_body += struct.pack("<II", 3, 1)  # nr_columns=3, nr_rows=1
    sg_body += struct.pack("<II", 1, 7)
    sg_body += struct.pack("<I", 3) + _ex_pascal_str(b"ExtraGroup")
    sg_body += struct.pack("<If", 2, 0.75)
    blk2_data = _ex_pascal_str(sound_group_name) + bytes(sg_body)
    blk2 = struct.pack("<II", 4, len(blk2_data)) + blk2_data

    uncompressed = blk0 + blk1 + blk2
    compressed = bytearray(zlib.compress(uncompressed))
    inv = _ex_encode_table()
    for i in range(len(compressed)):
        compressed[i] = inv[compressed[i]]

    header = (
        b"HEAD" + struct.pack("<I", 0)
        + b"EXTF" + struct.pack("<II", 0, 3)  # nr_blocks = 3
        + b"DATA" + struct.pack("<II", len(compressed), len(uncompressed))
    )
    return header + bytes(compressed)


class SwitchMemoryBudgetRegressionTests(unittest.TestCase):
    def test_cproc_cg_cache_vram_budget_and_lru_eviction_real_c(self):
        cproc_c = XSYS4 / "src" / "parts" / "construction.c"
        fn_vram = extract_function(cproc_c, "static size_t cproc_texture_vram_bytes(")
        fn_evict = extract_function(cproc_c, "static void cproc_cache_evict_tail(")
        fn_set_budget = extract_function(cproc_c, "void parts_cproc_set_cache_budget(")
        fn_clear = extract_function(cproc_c, "void parts_cproc_cache_clear(")
        fn_reset = extract_function(cproc_c, "static void cproc_cg_cache_on_gl_reset(")
        fn_find = extract_function(cproc_c, "static Texture *cproc_find_cached_texture(")
        fn_store = extract_function(cproc_c, "static Texture *cproc_store_cached_texture(")
        fn_get = extract_function(cproc_c, "static Texture *cproc_get_cached_texture(")

        harness = (
            r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct string {
	int size;
	char text[64];
};

typedef struct {
	unsigned handle;
	int w, h;
} Texture;

struct cg {
	struct { int w, h; } metrics;
};

static struct string *string_dup(const struct string *in)
{
	struct string *s = calloc(1, sizeof(*s));
	assert(s);
	s->size = in->size;
	memcpy(s->text, in->text, (size_t)in->size + 1);
	return s;
}

static void free_string(struct string *s) { free(s); }

static int mock_next_w = 1481;
static int mock_next_h = 1935;
static unsigned next_handle = 1;
static int active_textures = 0;
static int peak_active_textures = 0;
static int load_calls = 0;
static unsigned fail_remap_handle = 0;

static void gfx_register_reset_callback(void (*cb)(void *), void *user) { (void)cb; (void)user; }

static bool gfx_remap_texture(Texture *t)
{
	if (fail_remap_handle && t->handle == fail_remap_handle) {
		t->handle = 0;
		return false;
	}
	return t->handle != 0;
}

static void gfx_init_texture_with_cg(Texture *t, struct cg *cg)
{
	t->handle = next_handle++;
	t->w = cg->metrics.w;
	t->h = cg->metrics.h;
	active_textures++;
	if (active_textures > peak_active_textures)
		peak_active_textures = active_textures;
}

static void gfx_delete_texture(Texture *t)
{
	if (t->handle) {
		active_textures--;
		t->handle = 0;
	}
	t->w = t->h = 0;
}

static struct cg *cproc_load_cg_with_fallback(const char *name)
{
	(void)name;
	load_calls++;
	struct cg *cg = calloc(1, sizeof(*cg));
	assert(cg);
	cg->metrics.w = mock_next_w;
	cg->metrics.h = mock_next_h;
	return cg;
}

static void cg_free(struct cg *cg) { free(cg); }

#define PARTS_CPROC_CACHE_SIZE 128
#define PARTS_CPROC_DEFAULT_VRAM_BUDGET (16u * 1024u * 1024u)
#define PARTS_CPROC_DEFAULT_MAX_COUNT 32

struct cproc_cg_cache_entry {
	struct string *name;
	Texture texture;
	size_t vram_bytes;
};

static struct cproc_cg_cache_entry cproc_cg_cache[PARTS_CPROC_CACHE_SIZE];
static int nr_cproc_cg_cache = 0;
static size_t cproc_cg_cache_bytes = 0;
static size_t cproc_cg_cache_vram_budget = PARTS_CPROC_DEFAULT_VRAM_BUDGET;
static int cproc_cg_cache_max_count = PARTS_CPROC_DEFAULT_MAX_COUNT;
"""
            + fn_vram
            + "\n"
            + fn_evict
            + "\n"
            + fn_set_budget
            + "\n"
            + fn_clear
            + "\n"
            + fn_reset
            + "\n"
            + fn_find
            + "\n"
            + fn_store
            + "\n"
            + fn_get
            + r"""

static struct string make_s(const char *txt)
{
	struct string s = {0};
	s.size = (int)strlen(txt);
	memcpy(s.text, txt, (size_t)s.size + 1);
	return s;
}

int main(void)
{
	/* 1. Dohna Dohna scenario on Switch Full RAM (16 MB budget):
	 * Load 30 distinct 1481x1935 (10.93 MB) portraits. Only 1 fits in 16 MB;
	 * eviction must happen BEFORE uploading the next texture so peak_active_textures == 1! */
	parts_cproc_set_cache_budget(16u * 1024u * 1024u, 32);
	mock_next_w = 1481;
	mock_next_h = 1935;
	size_t portrait_bytes = (size_t)1481u * 1935u * 4u;
	for (int i = 0; i < 30; i++) {
		char buf[32];
		snprintf(buf, sizeof(buf), "stand_%02d", i);
		struct string name = make_s(buf);
		Texture *t = cproc_get_cached_texture(&name);
		assert(t && t->handle && t->w == 1481 && t->h == 1935);
		assert(nr_cproc_cg_cache == 1);
		assert(cproc_cg_cache_bytes == portrait_bytes);
	}
	assert(peak_active_textures == 1);
	assert(active_textures == 1);
	assert(load_calls == 30);

	/* Repeated lookup of current portrait hits cache with 0 reloads */
	{
		struct string same = make_s("stand_29");
		Texture *t = cproc_get_cached_texture(&same);
		assert(t && t->handle);
		assert(load_calls == 30);
	}

	/* 2. Switch Applet Mode (8 MB budget) with oversized 10.93 MB portrait:
	 * Slot 0 stays valid for caller; switching to another portrait evicts the old one first. */
	parts_cproc_set_cache_budget(8u * 1024u * 1024u, 16);
	assert(nr_cproc_cg_cache == 1);
	{
		struct string next_p = make_s("stand_applet");
		Texture *t = cproc_get_cached_texture(&next_p);
		assert(t && t->handle);
		assert(nr_cproc_cg_cache == 1);
		assert(active_textures == 1);
		assert(cproc_cg_cache_bytes == portrait_bytes);
	}
	parts_cproc_cache_clear();
	assert(nr_cproc_cg_cache == 0 && cproc_cg_cache_bytes == 0 && active_textures == 0);

	/* 3. Multiple small 512x512 (1 MB) CGs under 3 MB budget -> keeps MRU 3 entries */
	parts_cproc_set_cache_budget(3u * 1024u * 1024u, 10);
	mock_next_w = 512;
	mock_next_h = 512;
	size_t one_mb = 512u * 512u * 4u;
	struct string s0 = make_s("ui_0"), s1 = make_s("ui_1"), s2 = make_s("ui_2"), s3 = make_s("ui_3");
	assert(cproc_get_cached_texture(&s0));
	assert(cproc_get_cached_texture(&s1));
	assert(cproc_get_cached_texture(&s2));
	assert(nr_cproc_cg_cache == 3 && cproc_cg_cache_bytes == 3u * one_mb);
	/* Touch ui_0 to make it MRU so ui_1 is evicted when ui_3 arrives */
	int loads_before = load_calls;
	assert(cproc_get_cached_texture(&s0));
	assert(load_calls == loads_before);
	assert(cproc_get_cached_texture(&s3));
	assert(nr_cproc_cg_cache == 3 && cproc_cg_cache_bytes == 3u * one_mb);
	assert(strcmp(cproc_cg_cache[0].name->text, "ui_3") == 0);
	assert(strcmp(cproc_cg_cache[1].name->text, "ui_0") == 0);
	assert(strcmp(cproc_cg_cache[2].name->text, "ui_2") == 0);

	/* 4. Dynamic budget shrink evicts LRU tail immediately */
	parts_cproc_set_cache_budget(2u * 1024u * 1024u, 10);
	assert(nr_cproc_cg_cache == 2 && cproc_cg_cache_bytes == 2u * one_mb);

	/* 5. GL reset dropping one texture recalculates cproc_cg_cache_bytes accurately */
	fail_remap_handle = cproc_cg_cache[1].texture.handle;
	active_textures--; /* simulate GL context loss freeing that handle */
	cproc_cg_cache_on_gl_reset(NULL);
	fail_remap_handle = 0;
	assert(nr_cproc_cg_cache == 1 && cproc_cg_cache_bytes == one_mb);

	parts_cproc_cache_clear();
	assert(nr_cproc_cg_cache == 0 && cproc_cg_cache_bytes == 0 && active_textures == 0);
	puts("OK");
	return 0;
}
"""
        )
        out = compile_and_run(harness)
        self.assertEqual(out, "OK")

    def test_ex_string_interning_and_single_block_read_real_c(self):
        sg_name = b"\x82\x64\x81\x51\x83\x54\x83\x45\x83\x93\x83\x68\x83\x4f\x83\x8b\x81\x5b\x83\x76\x90\xdd\x92\xe8"
        sg_name_gbk = "Ｅ＿サウンドグループ設定".encode("gbk")
        ex_bytes = _build_synthetic_ex(sg_name)
        ex_bytes_gbk = _build_synthetic_ex(sg_name_gbk)

        with tempfile.TemporaryDirectory() as tmp:
            ex_path = Path(tmp) / "test.ex"
            ex_path.write_bytes(ex_bytes)
            ex_path_gbk = Path(tmp) / "test_gbk.ex"
            ex_path_gbk.write_bytes(ex_bytes_gbk)

            harness = f"""
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "system4/ex.h"
#include "system4/string.h"
#include "system4/utfsjis.h"

int main(void)
{{
	const char *path = "{ex_path}";
	const char *path_gbk = "{ex_path_gbk}";
	const char *sg_name = "\\x82\\x64\\x81\\x51\\x83\\x54\\x83\\x45\\x83\\x93\\x83\\x68\\x83\\x4f\\x83\\x8b\\x81\\x5b\\x83\\x76\\x90\\xdd\\x92\\xe8";

	/* Full read: verify string interning deduplicates repeated leaf names & values,
	 * and EX_STRING -> EX_INT coercion completes cleanly with zero UAF/leaks. */
	struct ex *full = ex_read_file(path);
	assert(full != NULL && full->nr_blocks == 3);

	struct ex_tree *tree = ex_get_tree(full, "BigTree");
	assert(tree != NULL && !tree->is_leaf && tree->nr_children == 64);
	struct string *first_name = tree->children[0].name;
	struct string *first_val = tree->children[0].leaf.value.s;
	assert(first_name && strcmp(first_name->text, "MotionNode") == 0);
	assert(first_val && strcmp(first_val->text, "SharedValue") == 0);
	assert(first_name->cow == 1);
	assert(first_val->cow == 1);
	for (unsigned i = 0; i < 64; i++) {{
		assert(tree->children[i].name == first_name);
		assert(tree->children[i].leaf.name == first_name);
		assert(tree->children[i].leaf.value.s == first_val);
	}}
	/* 64 tree->name + 64 leaf.name = 128 refs; intern table ref already released */
	assert(first_name->ref == 128);
	assert(first_val->ref == 64);

	struct ex_table *coerced = ex_get_table(full, "CoerceTable");
	assert(coerced != NULL && coerced->nr_rows == 1 && coerced->nr_columns == 1);
	assert(coerced->rows[0][0].type == EX_INT && coerced->rows[0][0].i == 42);
	ex_free(full);

	/* Single-block scan: matches sound group block while skipping BigTree & CoerceTable */
	struct ex *sg = ex_read_block_file(path, sg_name);
	assert(sg != NULL && sg->nr_blocks == 1);
	struct ex_table *sg_tbl = ex_get_table(sg, sg_name);
	assert(sg_tbl != NULL && sg_tbl->nr_rows == 1 && sg_tbl->nr_columns == 3);
	assert(sg_tbl->rows[0][0].type == EX_INT && sg_tbl->rows[0][0].i == 7);
	assert(sg_tbl->rows[0][1].type == EX_STRING && strcmp(sg_tbl->rows[0][1].s->text, "ExtraGroup") == 0);
	assert(sg_tbl->rows[0][2].type == EX_FLOAT && fabsf(sg_tbl->rows[0][2].f - 0.75f) < 1e-5f);
	ex_free(sg);

	/* GBK CN-patched .ex: Shift-JIS lookup must match GBK block via ex_cjk_equals_n */
	sys4_text_is_gbk = true;
	struct ex *sg_gbk = ex_read_block_file(path_gbk, sg_name);
	assert(sg_gbk != NULL && sg_gbk->nr_blocks == 1);
	struct ex_table *sg_gbk_tbl = ex_get_table(sg_gbk, sg_name);
	assert(sg_gbk_tbl != NULL && sg_gbk_tbl->nr_rows == 1 && sg_gbk_tbl->nr_columns == 3);
	assert(sg_gbk_tbl->rows[0][0].type == EX_INT && sg_gbk_tbl->rows[0][0].i == 7);
	ex_free(sg_gbk);
	sys4_text_is_gbk = false;

	/* Missing block returns NULL cleanly */
	assert(ex_read_block_file(path, "DoesNotExist") == NULL);

	puts("OK");
	return 0;
}}
"""
            out = compile_and_run(
                harness,
                extra_sources=[
                    SYS4 / "src" / "ex.c",
                    SYS4 / "src" / "buffer.c",
                    SYS4 / "src" / "file.c",
                    SYS4 / "src" / "string.c",
                    SYS4 / "src" / "system.c",
                    SYS4 / "src" / "utfsjis.c",
                    SYS4 / "src" / "zlib.c",
                ],
                extra_flags=[
                    "-Wno-unused-parameter",
                    "-Wno-sign-compare",
                    "-I", str(SYS4 / "include"),
                    "-I", str(SYS4 / "src"),
                ],
                libs=["-lz", "-lm"],
            )
            self.assertEqual(out, "OK")

    def test_switch_applet_mode_and_budget_wiring(self):
        sys4_c = (XSYS4 / "src" / "system4.c").read_text(encoding="utf-8")
        self.assertIn("switch_is_applet_mode", sys4_c)
        self.assertIn("parts_configure_switch_memory_budgets(switch_is_applet_mode())", sys4_c)

        kiwi_c = (XSYS4 / "src" / "hll" / "KiwiSoundEngine_v12.c").read_text(encoding="utf-8")
        self.assertIn("ex_read_block_file(config.ex_path", kiwi_c)

        hub_app_c = (ROOT / "cmake" / "switch" / "hub" / "app.c").read_text(encoding="utf-8")
        self.assertIn("appletGetAppletType()", hub_app_c)
        self.assertIn("Applet Mode (Low RAM)", hub_app_c)

    def test_switch_lite_stock_clock_stability_guards(self):
        launcher_c = (ROOT / "cmake" / "switch" / "launcher.c").read_text(encoding="utf-8")
        self.assertIn("__nx_nv_transfermem_size = 0x1000000", launcher_c)
        self.assertIn("__libnx_exception_handler", launcher_c)
        self.assertIn("sdmc:/switch/alicehub/crash.log", launcher_c)

        video_c = (XSYS4 / "src" / "video.c").read_text(encoding="utf-8")
        self.assertIn("SWITCH_FRAME_FENCE_SLOTS", video_c)
        self.assertIn("glClientWaitSync", video_c)
        self.assertIn("glFenceSync", video_c)
        self.assertIn("glBufferSubData(GL_ARRAY_BUFFER, 0, sizeof(buf), buf)", video_c)
        self.assertIn("glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0)", video_c)
        self.assertIn("glFramebufferTexture2D(GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0)", video_c)

        renderer_c = (XSYS4 / "src" / "3d" / "renderer.c").read_text(encoding="utf-8")
        self.assertIn("glBufferSubData(GL_ARRAY_BUFFER, 0, sizeof(vertices), vertices)", renderer_c)
        self.assertIn("if (elapsed > 250u)", renderer_c)

        parts_c = (XSYS4 / "src" / "parts" / "parts.c").read_text(encoding="utf-8")
        self.assertIn("SDL_CreateThreadWithStackSize(", parts_c)
        self.assertIn("512 * 1024", parts_c)
        self.assertIn("parts_flat_set_idle_vram_budget(", parts_c)
        self.assertIn("asset_cg_set_base_cache_budget(", parts_c)
        self.assertIn("asset_cg_clear_base_cache()", parts_c)

        flat_c = (XSYS4 / "src" / "parts" / "flat.c").read_text(encoding="utf-8")
        self.assertIn("flat_asset_idle_vram_bytes > max_vram_bytes", flat_c)
        self.assertIn("const double max_catchup = 12.0;", flat_c)

        movie_c = (XSYS4 / "src" / "movie_plmpeg.c").read_text(encoding="utf-8")
        self.assertIn("skipped < 8", movie_c)

        audio_c = (XSYS4 / "src" / "audio_mixer.c").read_text(encoding="utf-8")
        self.assertIn("SDL_SetThreadPriority(SDL_THREAD_PRIORITY_HIGH)", audio_c)

        sys4_c = (XSYS4 / "src" / "system4.c").read_text(encoding="utf-8")
        self.assertIn("atomic_fetch_add_explicit(&recent_warning_count", sys4_c)


if __name__ == "__main__":
    unittest.main()
