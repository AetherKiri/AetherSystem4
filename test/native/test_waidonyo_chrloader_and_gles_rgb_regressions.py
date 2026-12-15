#!/usr/bin/env python3
"""Host C regression tests for:
1. Waidonyo ChrLoader single-pass directory indexing, lazy header-only reads,
   automatic full-file promotion, case-insensitive .chr precedence, and cached
   MT19937 keystream decryption.
2. util.c gamedir_path / gamedir_path_icase avoiding duplicate leaf directory
   scans on missing nested paths while preserving nested case-insensitive lookup.
3. video.c GL_RGB FBO probe (draw, readback, glCopyTexImage2D) and GL_RGBA
   fallback with rgb_only alpha write masking, GLES3 swizzle, opaque gfx_swap
   presentation, and context backup/restore preservation.

Run:
    python3 -m unittest xsystem4/test/native/test_waidonyo_chrloader_and_gles_rgb_regressions.py -v
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBSYS4_INC = ROOT / "subprojects/libsys4/include"
LIBSYS4_SRC = ROOT / "subprojects/libsys4/src"

LIBSYS4_CORE = [
    LIBSYS4_SRC / "buffer.c",
    LIBSYS4_SRC / "file.c",
    LIBSYS4_SRC / "hashtable.c",
    LIBSYS4_SRC / "mt19937int.c",
    LIBSYS4_SRC / "string.c",
    LIBSYS4_SRC / "system.c",
    LIBSYS4_SRC / "utfsjis.c",
    LIBSYS4_SRC / "zlib.c",
]


def pkg_flags(*pkgs: str, mode: str = "--cflags") -> list[str]:
    return subprocess.check_output(["pkg-config", mode, *pkgs], text=True).split()


def compile_and_run(
    c_src: str,
    extra_sources: list[Path] | None = None,
    extra_flags: list[str] | None = None,
    extra_includes: list[Path] | None = None,
    run_args: list[str] | None = None,
    pkgs: tuple[str, ...] = ("sdl2",),
) -> str:
    cc = shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        src_path = tmp / "harness.c"
        bin_path = tmp / "harness"
        src_path.write_text(c_src, encoding="utf-8")
        cflags = pkg_flags(*pkgs, mode="--cflags") if pkgs else []
        inc_flags = [f"-I{p}" for p in (extra_includes or [])]
        cmd = [
            cc,
            "-std=gnu11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Wno-unused-parameter",
            "-Wno-unused-function",
            "-Wno-sign-compare",
            "-Wno-type-limits",
            "-D_DEFAULT_SOURCE",
            *inc_flags,
            f"-I{ROOT / 'include'}",
            f"-I{ROOT / 'src'}",
            f"-I{ROOT / 'src/hll'}",
            f"-I{LIBSYS4_INC}",
            *cflags,
            str(src_path),
            *[str(p) for p in (extra_sources or [])],
            *(extra_flags or []),
            "-o",
            str(bin_path),
        ]
        res_c = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res_c.returncode != 0:
            raise AssertionError(f"Compile failed ({res_c.returncode}):\n{res_c.stderr}")
        env = dict(os.environ)
        env["SDL_VIDEODRIVER"] = "offscreen"
        env["SDL_AUDIODRIVER"] = "dummy"
        res_r = subprocess.run(
            [str(bin_path), *(run_args or [])],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        if res_r.returncode != 0:
            raise AssertionError(
                f"Harness failed (rc={res_r.returncode}):\nSTDOUT:\n{res_r.stdout}\nSTDERR:\n{res_r.stderr}"
            )
        return res_r.stdout


class WaidonyoChrLoaderAndGlesRgbRegressionsTest(unittest.TestCase):
    def test_chr_loader_dir_index_lazy_header_promotion_and_keystream(self):
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "system4.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/little_endian.h"
#include "system4/mt19937int.h"
#include "system4/string.h"
#include "audio.h"
#include "sact.h"
#include "xsystem4.h"

static const char *g_gamedir = NULL;
static int g_opendir_calls = 0;
static int g_file_open_calls = 0;
static int g_file_read_calls = 0;
static size_t g_fread_bytes = 0;

char *gamedir_path(const char *path) { return path_join(g_gamedir, path); }
struct sact_sprite *sact_get_sprite(int sp) { (void)sp; return NULL; }
void sprite_set_cg(struct sact_sprite *sp, struct cg *cg) { (void)sp; (void)cg; }
struct cg *cg_load_buffer(uint8_t *data, size_t size) { (void)data; (void)size; return NULL; }
void cg_free(struct cg *cg) { (void)cg; }
int wav_prepare_from_archive_data(int id, int metadata_no, struct archive_data *dfile) {
	(void)id; (void)metadata_no;
	if (dfile)
		archive_free_data(dfile);
	return dfile != NULL;
}

static UDIR *test_opendir_utf8(const char *path) {
	g_opendir_calls++;
	return opendir_utf8(path);
}

static FILE *test_file_open_utf8(const char *path, const char *mode) {
	g_file_open_calls++;
	return file_open_utf8(path, mode);
}

static void *test_file_read(const char *path, size_t *len) {
	g_file_read_calls++;
	return file_read(path, len);
}

static size_t test_fread(void *ptr, size_t size, size_t nmemb, FILE *stream) {
	size_t n = fread(ptr, size, nmemb, stream);
	g_fread_bytes += n * size;
	return n;
}

#define opendir_utf8 test_opendir_utf8
#define file_open_utf8 test_file_open_utf8
#define file_read test_file_read
#define fread test_fread
#include "hll/ChrLoader.c"
#undef opendir_utf8
#undef file_open_utf8
#undef file_read
#undef fread

static void write_chr_file(const char *dir, const char *filename, const char *tag,
		uint32_t info_off, uint32_t char_id, uint32_t stat_val,
		const char *name, const char *msg0, size_t total_size,
		const uint8_t *blob4, size_t blob4_size)
{
	assert(total_size >= info_off + 160);
	uint8_t *raw = xcalloc(1, total_size);
	memcpy(raw, "CHR\0", 4);
	memcpy(raw + 4, tag, 4);
	LittleEndian_putDW(raw, 8, info_off);

	bool enemy = !memcmp(tag, "Enmy", 4);
	LittleEndian_putDW(raw, info_off, char_id);
	if (enemy) {
		// type 0 -> enmy_indices[0] = 5 (offset info_off + 20)
		LittleEndian_putDW(raw, info_off + 5 * 4, stat_val);
		strcpy((char *)(raw + info_off + 88), name);
	} else {
		// type 13 -> mine_indices[13] = 19 (offset info_off + 76)
		LittleEndian_putDW(raw, info_off + 19 * 4, stat_val);
		strcpy((char *)(raw + info_off + 120), name);
	}

	if (msg0 && !enemy) {
		uint32_t msg_off = total_size - 64;
		LittleEndian_putDW(raw, 52, msg_off);
		strcpy((char *)(raw + msg_off), msg0);
	}

	if (blob4 && blob4_size > 0) {
		uint32_t b_off = info_off + 200;
		assert(b_off + blob4_size <= total_size - 64);
		LittleEndian_putDW(raw, enemy ? 36 : 44, b_off);
		LittleEndian_putDW(raw, enemy ? 40 : 48, (uint32_t)blob4_size);
		memcpy(raw + b_off, blob4, blob4_size);
	}

	mt19937_xorcode(raw + 4, total_size - 4, 12753);

	char *path = path_join(dir, filename);
	FILE *fp = fopen(path, "wb");
	assert(fp);
	assert(fwrite(raw, 1, total_size, fp) == total_size);
	fclose(fp);
	free(path);
	free(raw);
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	g_gamedir = argv[1];

	char *chr_dir = path_join(g_gamedir, "CHR");
	assert(mkdir(chr_dir, 0755) == 0);

	uint8_t blob1[128];
	for (size_t i = 0; i < sizeof(blob1); i++)
		blob1[i] = (uint8_t)(0xA5u ^ i);

	// 1.chr: Large 16 KiB Enmy file (normal info_off=44, well inside 512B header)
	write_chr_file(chr_dir, "1.chr", "Enmy", 44, 1001, 777, "EnemyOne", NULL, 16384, blob1, sizeof(blob1));
	// 2.CHR: Uppercase extension Mine file (real Mine info_off=244, end=396 <= 512B header)
	write_chr_file(chr_dir, "2.CHR", "Mine", 244, 2002, 888, "HeroTwo", "HelloHero", 8192, blob1, 32);
	// 3.CHR + 3.chr: Lowercase .chr must take precedence over .CHR
	write_chr_file(chr_dir, "3.CHR", "Enmy", 44, 3099, 999, "UpperWrong", NULL, 1024, NULL, 0);
	write_chr_file(chr_dir, "3.chr", "Enmy", 44, 3003, 333, "LowerRight", NULL, 1024, NULL, 0);
	// 4.chr: Large info_off=700 (> CHR_HEADER_READ_SIZE=512) forces header -> full promotion
	write_chr_file(chr_dir, "4.chr", "Mine", 700, 4004, 444, "FarHeaderHero", NULL, 2048, NULL, 0);
	// 5.chr: Small file (< 512 bytes) marked full on first header read
	write_chr_file(chr_dir, "5.chr", "Enmy", 44, 5005, 555, "TinyEnemy", NULL, 300, NULL, 0);
	// 6.chr: Empty 0-byte file -> must be rejected by chr_loader_exists
	{
		char *p6 = path_join(chr_dir, "6.chr");
		FILE *f6 = fopen(p6, "wb");
		assert(f6);
		fclose(f6);
		free(p6);
	}
	// 7.chr: Invalid magic bytes -> must be rejected by chr_loader_exists
	{
		char *p7 = path_join(chr_dir, "7.chr");
		FILE *f7 = fopen(p7, "wb");
		assert(f7);
		const char bad[16] = "BAD\0Enmy12345678";
		assert(fwrite(bad, 1, sizeof(bad), f7) == sizeof(bad));
		fclose(f7);
		free(p7);
	}

	chr_loader_init("CHR");
	assert(g_opendir_calls == 1);
	assert(g_file_open_calls == 0);
	assert(g_file_read_calls == 0);

	// 1,000 IsExist probes must perform ZERO additional opendir and ZERO full file_read calls,
	// open only indexed candidates (5 valid + 2 corrupt = 7 header reads) to reject corrupt
	// files, and cache the 5 valid headers for subsequent metadata queries.
	int found_count = 0;
	for (int id = 0; id < 1000; id++) {
		bool ex = chr_loader_exists(id);
		if (id >= 1 && id <= 5) {
			assert(ex);
			found_count++;
		} else {
			assert(!ex);
		}
	}
	assert(found_count == 5);
	assert(g_opendir_calls == 1);
	assert(g_file_open_calls == 7);
	assert(g_file_read_calls == 0);
	assert(!chr_loader_exists(-1));
	assert(!chr_loader_exists(6));
	assert(!chr_loader_exists(7));

	// Header-only reads on 1.chr hit the header cached during IsExist with ZERO extra opens
	// and ZERO full file_read calls.
	int opens_before_meta = g_file_open_calls;
	assert(chr_loader_get_id(1) == 1001);
	assert(chr_loader_get_status(1, 0) == 777);
	struct string *n1 = chr_loader_get_name(1);
	assert(n1 && !strcmp(n1->text, "EnemyOne"));
	free_string(n1);
	int h1 = chr_loader_get_blob_handle(1, 4);
	assert(h1 != 0);
	assert(g_file_open_calls == opens_before_meta);
	assert(g_file_read_calls == 0);
	// Total header bytes read across the 5 valid files (4x513 + 300) + 0 + 16 = 2368 bytes
	assert(g_fread_bytes < 4096);

	// Requesting blob data promotes 1.chr to full load once and matches unencrypted bytes.
	size_t b1_sz = 0;
	uint8_t *b1 = chr_loader_get_blob(h1, &b1_sz);
	assert(b1 && b1_sz == sizeof(blob1));
	assert(memcmp(b1, blob1, sizeof(blob1)) == 0);
	assert(g_file_read_calls == 1);
	// Subsequent full accesses hit cache with zero extra reads.
	size_t b1_sz2 = 0;
	assert(chr_loader_get_blob(h1, &b1_sz2) == b1);
	assert(g_file_read_calls == 1);

	// 2.CHR resolves case-insensitively and reads Mine status type 13 without full read.
	assert(chr_loader_get_id(2) == 2002);
	assert(chr_loader_get_status(2, 13) == 888);
	struct string *n2 = chr_loader_get_name(2);
	assert(n2 && !strcmp(n2->text, "HeroTwo"));
	free_string(n2);
	assert(g_file_read_calls == 1);
	// Requesting Mine string promotes 2.CHR to full load and returns exact string.
	struct string *s2 = chr_loader_get_string(2, 0);
	assert(s2 && !strcmp(s2->text, "HelloHero"));
	free_string(s2);
	assert(g_file_read_calls == 2);

	// 3.chr takes precedence over 3.CHR.
	assert(chr_loader_get_id(3) == 3003);
	struct string *n3 = chr_loader_get_name(3);
	assert(n3 && !strcmp(n3->text, "LowerRight"));
	free_string(n3);

	// 4.chr has info_off=700 > 512: get_id / get_status / get_name auto-promote seamlessly.
	assert(chr_loader_get_id(4) == 4004);
	assert(g_file_read_calls == 3);
	assert(chr_loader_get_status(4, 13) == 444);
	struct string *n4 = chr_loader_get_name(4);
	assert(n4 && !strcmp(n4->text, "FarHeaderHero"));
	free_string(n4);
	assert(g_file_read_calls == 3);

	// 5.chr is < 512 bytes: header read loads the entire file so full flag is already true.
	assert(chr_loader_get_id(5) == 5005);
	struct chr_file *f5 = ht_get_int(chr_table, 5, NULL);
	assert(f5 && f5->full && f5->size == 300);
	assert(g_file_read_calls == 3);

	// Cached MT19937 keystream matches mt19937_xorcode byte-for-byte across odd/large sizes.
	const size_t test_lens[] = { 0, 1, 7, 8, 9, 15, 16, 17, 508, 4097, 65536 };
	for (size_t t = 0; t < sizeof(test_lens) / sizeof(test_lens[0]); t++) {
		size_t len = test_lens[t];
		uint8_t *a = xmalloc(len ? len : 1);
		uint8_t *b = xmalloc(len ? len : 1);
		for (size_t i = 0; i < len; i++) {
			a[i] = (uint8_t)((i * 37u + 13u) & 0xFFu);
			b[i] = a[i];
		}
		chr_xor_decrypt(a, len);
		if (len > 0)
			mt19937_xorcode(b, len, 12753);
		assert(memcmp(a, b, len) == 0);
		free(a);
		free(b);
	}

	// Teardown resets keystream and path tables cleanly, and re-init works identically.
	ChrLoader_ModuleFini();
	assert(chr_keystream == NULL && chr_keystream_len == 0 && !chr_mt_init);
	assert(chr_path_table == NULL && !chr_dir_indexed);

	chr_loader_init("CHR");
	assert(chr_loader_exists(1));
	assert(chr_loader_get_id(1) == 1001);
	ChrLoader_ModuleFini();

	free(chr_dir);
	puts("OK");
	return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            gd = Path(td) / "game"
            gd.mkdir()
            out = compile_and_run(
                harness,
                extra_sources=[*LIBSYS4_CORE],
                extra_flags=["-lz", "-lm"],
                run_args=[str(gd)],
                pkgs=("sdl2", "cglm"),
            )
            self.assertEqual(out.strip(), "OK")

    def test_util_gamedir_path_no_duplicate_leaf_dir_scan(self):
        harness = r"""
#include <assert.h>
#include <dirent.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "system4.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"

struct config config = {0};

static int g_chr_opendir_count = 0;

static DIR *counted_opendir(const char *path) {
	if (path && strstr(path, "/CHR") != NULL)
		g_chr_opendir_count++;
	return opendir(path);
}

#define opendir counted_opendir
#include "file.c"
#undef opendir
#include "util.c"

int main(int argc, char **argv)
{
	assert(argc == 2);
	char *gd = argv[1];
	char *chr_dir = path_join(gd, "CHR");
	assert(mkdir(chr_dir, 0755) == 0);

	char *f1 = path_join(chr_dir, "1.chr");
	FILE *fp = fopen(f1, "wb");
	assert(fp);
	fputs("CHR", fp);
	fclose(fp);

	// 1. Test without trailing slash on config.game_dir
	config.game_dir = gd;

	g_chr_opendir_count = 0;
	char *miss1 = gamedir_path("CHR/9999.chr");
	assert(miss1 != NULL);
	assert(!file_exists(miss1));
	assert(g_chr_opendir_count == 1);
	free(miss1);

	g_chr_opendir_count = 0;
	char *miss2 = gamedir_path_icase("CHR/9999.chr");
	assert(miss2 == NULL);
	assert(g_chr_opendir_count == 0);

	// Nested mixed-case directory + filename still resolves cleanly
	char *case_variant = path_join(gd, "chr/1.CHR");
	bool case_sensitive = !file_exists(case_variant);
	free(case_variant);
	struct stat expected, actual;
	assert(stat(f1, &expected) == 0);
	g_chr_opendir_count = 0;
	char *hit1 = gamedir_path("chr/1.CHR");
	assert(hit1 != NULL && file_exists(hit1));
	assert(!case_sensitive || !strcmp(hit1, f1));
	assert(stat(hit1, &actual) == 0 && actual.st_dev == expected.st_dev && actual.st_ino == expected.st_ino);
	assert(g_chr_opendir_count == 0);
	free(hit1);

	char *hit2 = gamedir_path_icase("chr/1.CHR");
	assert(hit2 != NULL && file_exists(hit2));
	assert(!case_sensitive || !strcmp(hit2, f1));
	assert(stat(hit2, &actual) == 0 && actual.st_dev == expected.st_dev && actual.st_ino == expected.st_ino);
	assert(g_chr_opendir_count == 0);
	free(hit2);

	// 2. Test WITH trailing slash on config.game_dir (normalized dir hits cache; after invalidation scans once, never twice)
	char gd_slash[1024];
	snprintf(gd_slash, sizeof(gd_slash), "%s/", gd);
	config.game_dir = gd_slash;

	g_chr_opendir_count = 0;
	char *miss3 = gamedir_path("CHR/8888.chr");
	assert(miss3 != NULL && !file_exists(miss3));
	assert(g_chr_opendir_count == 0);
	free(miss3);

	gamedir_cache_invalidate();
	g_chr_opendir_count = 0;
	char *miss4 = gamedir_path_icase("CHR/8888.chr");
	assert(miss4 == NULL);
	assert(g_chr_opendir_count == 1);

	free(f1);
	free(chr_dir);
	puts("OK");
	return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            gd = Path(td) / "game"
            gd.mkdir()
            out = compile_and_run(
                harness,
                extra_sources=[p for p in LIBSYS4_CORE if p.name != "file.c"],
                extra_includes=[LIBSYS4_SRC],
                extra_flags=["-lz", "-lm"],
                run_args=[str(gd)],
                pkgs=("sdl2", "cglm"),
            )
            self.assertEqual(out.strip(), "OK")

    def test_video_rgb_fbo_probe_and_rgba_fallback_semantics(self):
        mock_gl_h = r"""
#ifndef MOCK_GFX_GL_H
#define MOCK_GFX_GL_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

typedef unsigned int GLenum;
typedef unsigned char GLboolean;
typedef unsigned int GLbitfield;
typedef int GLint;
typedef int GLsizei;
typedef unsigned int GLuint;
typedef float GLfloat;
typedef char GLchar;
typedef unsigned char GLubyte;

#define GL_FALSE 0
#define GL_TRUE 1
#define GL_NONE 0
#define GL_NO_ERROR 0
#define GL_INVALID_ENUM 0x0500
#define GL_INVALID_OPERATION 0x0502

#define GL_COLOR_BUFFER_BIT 0x00004000
#define GL_LINES 0x0001
#define GL_TRIANGLE_FAN 0x0006
#define GL_BLEND 0x0BE2
#define GL_DEPTH_TEST 0x0B71
#define GL_CULL_FACE 0x0B44
#define GL_SCISSOR_TEST 0x0C11
#define GL_DEPTH_TEST 0x0B71
#define GL_CULL_FACE 0x0B44
#define GL_SRC_ALPHA 0x0302
#define GL_ONE_MINUS_SRC_ALPHA 0x0303
#define GL_UNSIGNED_BYTE 0x1401
#define GL_UNSIGNED_INT 0x1405
#define GL_FLOAT 0x1406
#define GL_ALPHA 0x1906
#define GL_RED 0x1903
#define GL_RGB 0x1907
#define GL_RGBA 0x1908
#define GL_R8 0x8229
#define GL_ONE 1

#define GL_TEXTURE_2D 0x0DE1
#define GL_TEXTURE0 0x84C0
#define GL_TEXTURE_MIN_FILTER 0x2801
#define GL_TEXTURE_MAG_FILTER 0x2800
#define GL_TEXTURE_WRAP_S 0x2802
#define GL_TEXTURE_WRAP_T 0x2803
#define GL_TEXTURE_SWIZZLE_A 0x8E45
#define GL_NEAREST 0x2600
#define GL_LINEAR 0x2601
#define GL_NEAREST_MIPMAP_NEAREST 0x2700
#define GL_LINEAR_MIPMAP_NEAREST 0x2701
#define GL_NEAREST_MIPMAP_LINEAR 0x2702
#define GL_LINEAR_MIPMAP_LINEAR 0x2703
#define GL_CLAMP_TO_EDGE 0x812F

#define GL_ARRAY_BUFFER 0x8892
#define GL_ELEMENT_ARRAY_BUFFER 0x8893
#define GL_STATIC_DRAW 0x88E4
#define GL_DYNAMIC_DRAW 0x88E8

#define GL_VERTEX_SHADER 0x8B31
#define GL_FRAGMENT_SHADER 0x8B30
#define GL_COMPILE_STATUS 0x8B81
#define GL_LINK_STATUS 0x8B82
#define GL_INFO_LOG_LENGTH 0x8B84

#define GL_FRAMEBUFFER 0x8D40
#define GL_READ_FRAMEBUFFER 0x8CA8
#define GL_DRAW_FRAMEBUFFER 0x8CA9
#define GL_FRAMEBUFFER_BINDING 0x8CA6
#define GL_READ_FRAMEBUFFER_BINDING 0x8CAA
#define GL_DRAW_FRAMEBUFFER_BINDING 0x8CA6
#define GL_COLOR_ATTACHMENT0 0x8CE0
#define GL_FRAMEBUFFER_COMPLETE 0x8CD5
#define GL_FRAMEBUFFER_UNSUPPORTED 0x8CDD

#define GL_ACTIVE_TEXTURE 0x84E0
#define GL_TEXTURE_BINDING_2D 0x8069
#define GL_PACK_ALIGNMENT 0x0D05
#define GL_UNPACK_ALIGNMENT 0x0CF5
#define GL_VIEWPORT 0x0BA2
#define GL_COLOR_CLEAR_VALUE 0x0C22
#define GL_COLOR_WRITEMASK 0x0C23
#define GL_SCISSOR_BOX 0x0C10
#define GL_MAX_TEXTURE_SIZE 0x0D33
#define GL_VENDOR 0x1F00
#define GL_RENDERER 0x1F01
#define GL_VERSION 0x1F02

#define GL_APIENTRY
#define GL_DEBUG_TYPE_ERROR_KHR 0x824C
#define GL_DEBUG_TYPE_UNDEFINED_BEHAVIOR_KHR 0x824E
#define GL_DEBUG_OUTPUT_KHR 0x92E0
#define GL_DEBUG_OUTPUT_SYNCHRONOUS_KHR 0x8242
typedef void (GL_APIENTRY *GLDEBUGPROCKHR)(GLenum, GLenum, GLuint, GLenum, GLsizei, const GLchar *, const void *);
typedef void (GL_APIENTRY *PFNGLDEBUGMESSAGECALLBACKKHRPROC)(GLDEBUGPROCKHR, const void *);

#ifdef __cplusplus
extern "C" {
#endif

GLenum glGetError(void);
const GLubyte *glGetString(GLenum name);
void glGetIntegerv(GLenum pname, GLint *params);
void glGetFloatv(GLenum pname, GLfloat *params);
void glGetBooleanv(GLenum pname, GLboolean *params);
GLboolean glIsEnabled(GLenum cap);
void glEnable(GLenum cap);
void glDisable(GLenum cap);
void glBlendFunc(GLenum sfactor, GLenum dfactor);
void glColorMask(GLboolean r, GLboolean g, GLboolean b, GLboolean a);
void glClearColor(GLfloat r, GLfloat g, GLfloat b, GLfloat a);
void glClear(GLbitfield mask);
void glFlush(void);
void glViewport(GLint x, GLint y, GLsizei w, GLsizei h);
void glScissor(GLint x, GLint y, GLsizei w, GLsizei h);
void glPixelStorei(GLenum pname, GLint param);
void glReadPixels(GLint x, GLint y, GLsizei w, GLsizei h, GLenum format, GLenum type, void *data);

void glGenTextures(GLsizei n, GLuint *textures);
void glDeleteTextures(GLsizei n, const GLuint *textures);
GLboolean glIsTexture(GLuint tex);
void glBindTexture(GLenum target, GLuint tex);
void glActiveTexture(GLenum tex);
void glTexImage2D(GLenum target, GLint level, GLint internalformat, GLsizei w, GLsizei h, GLint border, GLenum format, GLenum type, const void *data);
void glTexSubImage2D(GLenum target, GLint level, GLint xoffset, GLint yoffset, GLsizei w, GLsizei h, GLenum format, GLenum type, const void *data);
void glCopyTexImage2D(GLenum target, GLint level, GLenum internalformat, GLint x, GLint y, GLsizei w, GLsizei h, GLint border);
void glTexParameteri(GLenum target, GLenum pname, GLint param);
void glGetTexParameteriv(GLenum target, GLenum pname, GLint *params);
void glGenerateMipmap(GLenum target);

void glGenFramebuffers(GLsizei n, GLuint *fbs);
void glDeleteFramebuffers(GLsizei n, const GLuint *fbs);
GLboolean glIsFramebuffer(GLuint fb);
void glBindFramebuffer(GLenum target, GLuint fb);
void glFramebufferTexture2D(GLenum target, GLenum attachment, GLenum textarget, GLuint texture, GLint level);
GLenum glCheckFramebufferStatus(GLenum target);

void glGenVertexArrays(GLsizei n, GLuint *arrays);
void glDeleteVertexArrays(GLsizei n, const GLuint *arrays);
GLboolean glIsVertexArray(GLuint array);
void glBindVertexArray(GLuint array);
void glGenBuffers(GLsizei n, GLuint *buffers);
void glBindBuffer(GLenum target, GLuint buffer);
void glBufferData(GLenum target, ptrdiff_t size, const void *data, GLenum usage);
void glBufferSubData(GLenum target, ptrdiff_t offset, ptrdiff_t size, const void *data);
void glEnableVertexAttribArray(GLuint index);
void glDisableVertexAttribArray(GLuint index);
void glVertexAttribPointer(GLuint index, GLint size, GLenum type, GLboolean normalized, GLsizei stride, const void *pointer);
void glDrawElements(GLenum mode, GLsizei count, GLenum type, const void *indices);

GLuint glCreateShader(GLenum type);
void glDeleteShader(GLuint shader);
void glShaderSource(GLuint shader, GLsizei count, const GLchar *const *string, const GLint *length);
void glCompileShader(GLuint shader);
void glGetShaderiv(GLuint shader, GLenum pname, GLint *params);
void glGetShaderInfoLog(GLuint shader, GLsizei maxLength, GLsizei *length, GLchar *infoLog);
GLuint glCreateProgram(void);
void glDeleteProgram(GLuint program);
GLboolean glIsProgram(GLuint program);
void glAttachShader(GLuint program, GLuint shader);
void glDetachShader(GLuint program, GLuint shader);
void glBindAttribLocation(GLuint program, GLuint index, const GLchar *name);
void glLinkProgram(GLuint program);
void glGetProgramiv(GLuint program, GLenum pname, GLint *params);
void glGetProgramInfoLog(GLuint program, GLsizei maxLength, GLsizei *length, GLchar *infoLog);
void glUseProgram(GLuint program);
GLint glGetUniformLocation(GLuint program, const GLchar *name);
GLint glGetAttribLocation(GLuint program, const GLchar *name);
void glUniformMatrix4fv(GLint loc, GLsizei count, GLboolean transpose, const GLfloat *value);
void glUniform1i(GLint loc, GLint v0);

#ifdef __cplusplus
}
#endif
#endif
"""

        harness = r"""
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define USE_GLES 1
#define XSYS4_DATA_DIR "/nonexistent"

#include "gfx/gl.h"
#include <SDL.h>

// Mock GL driver state
enum mock_rgb_mode {
	MOCK_RGB_OK = 0,
	MOCK_RGB_DRAW_UNSUPPORTED = 1,
	MOCK_RGB_READBACK_BLACK = 2,
	MOCK_RGB_COPY_FAIL = 3,
};

struct mock_tex {
	bool alive;
	GLenum internal_format;
	int w, h;
	GLint swizzle_a;
	uint8_t clear_rgba[4];
};

static enum mock_rgb_mode g_mode = MOCK_RGB_OK;
static struct mock_tex g_tex[256];
static GLuint g_next_tex = 1;
static bool g_fbo_alive[64];
static GLuint g_fbo_att[64];
static GLuint g_next_fbo = 1;
static GLuint g_bound_tex = 0;
static GLuint g_draw_fbo = 0;
static GLuint g_read_fbo = 0;
static GLenum g_last_error = GL_NO_ERROR;
static GLboolean g_blend = GL_TRUE;
static GLboolean g_scissor = GL_FALSE;
static GLboolean g_color_mask[4] = { GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE };
static GLfloat g_clear_color[4] = { 0.f, 0.f, 0.f, 0.f };
static GLint g_viewport[4] = { 0, 0, 800, 600 };
static GLint g_pack_align = 4;
static int g_color_mask_calls = 0;
static GLboolean g_blend_at_draw_elements = GL_TRUE;
static GLfloat g_last_clear_alpha = -1.f;
static int g_draw_elements_calls = 0;

static void mock_gl_reset(enum mock_rgb_mode mode) {
	memset(g_tex, 0, sizeof(g_tex));
	memset(g_fbo_alive, 0, sizeof(g_fbo_alive));
	memset(g_fbo_att, 0, sizeof(g_fbo_att));
	g_mode = mode;
	g_next_tex = 1;
	g_next_fbo = 1;
	g_bound_tex = 0;
	g_draw_fbo = 0;
	g_read_fbo = 0;
	g_last_error = GL_NO_ERROR;
	g_blend = GL_TRUE;
	g_scissor = GL_FALSE;
	for (int i = 0; i < 4; i++) g_color_mask[i] = GL_TRUE;
	for (int i = 0; i < 4; i++) g_clear_color[i] = 0.f;
	g_viewport[0] = 0; g_viewport[1] = 0; g_viewport[2] = 800; g_viewport[3] = 600;
	g_pack_align = 4;
	g_color_mask_calls = 0;
	g_blend_at_draw_elements = GL_TRUE;
	g_last_clear_alpha = -1.f;
	g_draw_elements_calls = 0;
}

GLenum glGetError(void) { GLenum e = g_last_error; g_last_error = GL_NO_ERROR; return e; }
const GLubyte *glGetString(GLenum name) { (void)name; return (const GLubyte *)"MockGLES"; }
void glGetIntegerv(GLenum pname, GLint *params) {
	switch (pname) {
	case GL_DRAW_FRAMEBUFFER_BINDING: *params = (GLint)g_draw_fbo; break;
	case GL_READ_FRAMEBUFFER_BINDING: *params = (GLint)g_read_fbo; break;
	case GL_ACTIVE_TEXTURE: *params = GL_TEXTURE0; break;
	case GL_TEXTURE_BINDING_2D: *params = (GLint)g_bound_tex; break;
	case GL_PACK_ALIGNMENT: *params = g_pack_align; break;
	case GL_VIEWPORT: memcpy(params, g_viewport, sizeof(g_viewport)); break;
	case GL_MAX_TEXTURE_SIZE: *params = 4096; break;
	default: *params = 0; break;
	}
}
void glGetFloatv(GLenum pname, GLfloat *params) {
	if (pname == GL_COLOR_CLEAR_VALUE) memcpy(params, g_clear_color, sizeof(g_clear_color));
}
void glGetBooleanv(GLenum pname, GLboolean *params) {
	if (pname == GL_COLOR_WRITEMASK) memcpy(params, g_color_mask, sizeof(g_color_mask));
}
GLboolean glIsEnabled(GLenum cap) {
	if (cap == GL_BLEND) return g_blend;
	if (cap == GL_SCISSOR_TEST) return g_scissor;
	return GL_FALSE;
}
void glEnable(GLenum cap) { if (cap == GL_BLEND) g_blend = GL_TRUE; if (cap == GL_SCISSOR_TEST) g_scissor = GL_TRUE; }
void glDisable(GLenum cap) { if (cap == GL_BLEND) g_blend = GL_FALSE; if (cap == GL_SCISSOR_TEST) g_scissor = GL_FALSE; }
void glBlendFunc(GLenum s, GLenum d) { (void)s; (void)d; }
void glColorMask(GLboolean r, GLboolean g, GLboolean b, GLboolean a) {
	g_color_mask[0] = r; g_color_mask[1] = g; g_color_mask[2] = b; g_color_mask[3] = a;
	g_color_mask_calls++;
}
void glClearColor(GLfloat r, GLfloat g, GLfloat b, GLfloat a) {
	g_clear_color[0] = r; g_clear_color[1] = g; g_clear_color[2] = b; g_clear_color[3] = a;
	g_last_clear_alpha = a;
}
void glClear(GLbitfield mask) {
	(void)mask;
	if (g_draw_fbo > 0 && g_draw_fbo < 64) {
		GLuint t = g_fbo_att[g_draw_fbo];
		if (t > 0 && t < 256 && g_tex[t].alive) {
			for (int i = 0; i < 4; i++) {
				if (g_color_mask[i]) {
					float v = g_clear_color[i];
					if (v < 0.f) v = 0.f;
					if (v > 1.f) v = 1.f;
					g_tex[t].clear_rgba[i] = (uint8_t)lroundf(v * 255.f);
				}
			}
		}
	}
}
void glFlush(void) {}
void glViewport(GLint x, GLint y, GLsizei w, GLsizei h) {
	g_viewport[0] = x; g_viewport[1] = y; g_viewport[2] = w; g_viewport[3] = h;
}
void glScissor(GLint x, GLint y, GLsizei w, GLsizei h) { (void)x;(void)y;(void)w;(void)h; }
void glPixelStorei(GLenum pname, GLint param) { if (pname == GL_PACK_ALIGNMENT) g_pack_align = param; }
void glReadPixels(GLint x, GLint y, GLsizei w, GLsizei h, GLenum format, GLenum type, void *data) {
	(void)x; (void)y; (void)format; (void)type;
	uint8_t *out = (uint8_t *)data;
	GLuint t = (g_read_fbo < 64) ? g_fbo_att[g_read_fbo] : 0;
	for (int i = 0; i < w * h; i++) {
		if (t > 0 && t < 256 && g_tex[t].alive) {
			if (g_mode == MOCK_RGB_READBACK_BLACK && g_tex[t].internal_format == GL_RGB) {
				out[i * 4 + 0] = 0; out[i * 4 + 1] = 0; out[i * 4 + 2] = 0; out[i * 4 + 3] = 255;
			} else {
				out[i * 4 + 0] = g_tex[t].clear_rgba[0];
				out[i * 4 + 1] = g_tex[t].clear_rgba[1];
				out[i * 4 + 2] = g_tex[t].clear_rgba[2];
				out[i * 4 + 3] = g_tex[t].internal_format == GL_RGB ? 255 : g_tex[t].clear_rgba[3];
			}
		} else {
			out[i * 4 + 0] = 0; out[i * 4 + 1] = 0; out[i * 4 + 2] = 0; out[i * 4 + 3] = 0;
		}
	}
}
void glGenTextures(GLsizei n, GLuint *textures) {
	for (GLsizei i = 0; i < n; i++) {
		GLuint id = g_next_tex++;
		assert(id < 256);
		memset(&g_tex[id], 0, sizeof(g_tex[id]));
		g_tex[id].alive = true;
		g_tex[id].swizzle_a = GL_ALPHA;
		textures[i] = id;
	}
}
void glDeleteTextures(GLsizei n, const GLuint *textures) {
	for (GLsizei i = 0; i < n; i++) {
		if (textures[i] > 0 && textures[i] < 256)
			g_tex[textures[i]].alive = false;
	}
}
GLboolean glIsTexture(GLuint tex) { return (tex > 0 && tex < 256 && g_tex[tex].alive) ? GL_TRUE : GL_FALSE; }
void glBindTexture(GLenum target, GLuint tex) { (void)target; g_bound_tex = tex; }
void glActiveTexture(GLenum tex) { (void)tex; }
void glTexImage2D(GLenum target, GLint level, GLint internalformat, GLsizei w, GLsizei h, GLint border, GLenum format, GLenum type, const void *data) {
	(void)target; (void)level; (void)border; (void)format; (void)type;
	if (g_bound_tex > 0 && g_bound_tex < 256) {
		g_tex[g_bound_tex].internal_format = (GLenum)internalformat;
		g_tex[g_bound_tex].w = w;
		g_tex[g_bound_tex].h = h;
		if (data && w > 0 && h > 0) {
			const uint8_t *p = (const uint8_t *)data;
			g_tex[g_bound_tex].clear_rgba[0] = p[0];
			g_tex[g_bound_tex].clear_rgba[1] = p[1];
			g_tex[g_bound_tex].clear_rgba[2] = p[2];
			g_tex[g_bound_tex].clear_rgba[3] = (internalformat == GL_RGB) ? 255 : p[3];
		}
	}
}
void glTexSubImage2D(GLenum target, GLint level, GLint xoffset, GLint yoffset, GLsizei w, GLsizei h, GLenum format, GLenum type, const void *data) {
	(void)target; (void)level; (void)xoffset; (void)yoffset; (void)w; (void)h; (void)format; (void)type; (void)data;
}
void glCopyTexImage2D(GLenum target, GLint level, GLenum internalformat, GLint x, GLint y, GLsizei w, GLsizei h, GLint border) {
	(void)target; (void)level; (void)x; (void)y; (void)border;
	if (g_mode == MOCK_RGB_COPY_FAIL && internalformat == GL_RGB) {
		g_last_error = GL_INVALID_OPERATION;
		return;
	}
	if (g_bound_tex > 0 && g_bound_tex < 256) {
		g_tex[g_bound_tex].internal_format = internalformat;
		g_tex[g_bound_tex].w = w;
		g_tex[g_bound_tex].h = h;
		GLuint src = (g_read_fbo < 64) ? g_fbo_att[g_read_fbo] : 0;
		if (src > 0 && src < 256 && g_tex[src].alive)
			memcpy(g_tex[g_bound_tex].clear_rgba, g_tex[src].clear_rgba, 4);
	}
}
void glTexParameteri(GLenum target, GLenum pname, GLint param) {
	(void)target;
	if (pname == GL_TEXTURE_SWIZZLE_A && g_bound_tex > 0 && g_bound_tex < 256)
		g_tex[g_bound_tex].swizzle_a = param;
}
void glGetTexParameteriv(GLenum target, GLenum pname, GLint *params) {
	(void)target;
	if (pname == GL_TEXTURE_MIN_FILTER || pname == GL_TEXTURE_MAG_FILTER) *params = GL_LINEAR;
	else *params = GL_CLAMP_TO_EDGE;
}
void glGenerateMipmap(GLenum target) { (void)target; }

void glGenFramebuffers(GLsizei n, GLuint *fbs) {
	for (GLsizei i = 0; i < n; i++) {
		GLuint id = g_next_fbo++;
		assert(id < 64);
		g_fbo_alive[id] = true;
		g_fbo_att[id] = 0;
		fbs[i] = id;
	}
}
void glDeleteFramebuffers(GLsizei n, const GLuint *fbs) {
	for (GLsizei i = 0; i < n; i++) {
		if (fbs[i] > 0 && fbs[i] < 64) g_fbo_alive[fbs[i]] = false;
	}
}
GLboolean glIsFramebuffer(GLuint fb) { return (fb > 0 && fb < 64 && g_fbo_alive[fb]) ? GL_TRUE : GL_FALSE; }
void glBindFramebuffer(GLenum target, GLuint fb) {
	if (target == GL_FRAMEBUFFER || target == GL_DRAW_FRAMEBUFFER) g_draw_fbo = fb;
	if (target == GL_FRAMEBUFFER || target == GL_READ_FRAMEBUFFER) g_read_fbo = fb;
}
void glFramebufferTexture2D(GLenum target, GLenum attachment, GLenum textarget, GLuint texture, GLint level) {
	(void)attachment; (void)textarget; (void)level;
	GLuint fb = (target == GL_READ_FRAMEBUFFER) ? g_read_fbo : g_draw_fbo;
	if (fb > 0 && fb < 64) g_fbo_att[fb] = texture;
}
GLenum glCheckFramebufferStatus(GLenum target) {
	GLuint fb = (target == GL_READ_FRAMEBUFFER) ? g_read_fbo : g_draw_fbo;
	GLuint t = (fb < 64) ? g_fbo_att[fb] : 0;
	if (t > 0 && t < 256 && g_tex[t].alive && g_tex[t].internal_format == GL_RGB &&
	    g_mode == MOCK_RGB_DRAW_UNSUPPORTED)
		return GL_FRAMEBUFFER_UNSUPPORTED;
	return GL_FRAMEBUFFER_COMPLETE;
}
void glGenVertexArrays(GLsizei n, GLuint *a) { for (GLsizei i = 0; i < n; i++) a[i] = 1; }
void glDeleteVertexArrays(GLsizei n, const GLuint *a) { (void)n; (void)a; }
GLboolean glIsVertexArray(GLuint a) { return a ? GL_TRUE : GL_FALSE; }
void glBindVertexArray(GLuint a) { (void)a; }
void glGenBuffers(GLsizei n, GLuint *b) { for (GLsizei i = 0; i < n; i++) b[i] = 1; }
void glBindBuffer(GLenum t, GLuint b) { (void)t; (void)b; }
void glBufferData(GLenum t, ptrdiff_t s, const void *d, GLenum u) { (void)t;(void)s;(void)d;(void)u; }
void glBufferSubData(GLenum t, ptrdiff_t o, ptrdiff_t s, const void *d) { (void)t;(void)o;(void)s;(void)d; }
void glEnableVertexAttribArray(GLuint i) { (void)i; }
void glDisableVertexAttribArray(GLuint i) { (void)i; }
void glVertexAttribPointer(GLuint i, GLint s, GLenum t, GLboolean n, GLsizei st, const void *p) { (void)i;(void)s;(void)t;(void)n;(void)st;(void)p; }
void glDrawElements(GLenum m, GLsizei c, GLenum t, const void *idx) {
	(void)m;(void)c;(void)t;(void)idx;
	g_blend_at_draw_elements = g_blend;
	g_draw_elements_calls++;
}
GLuint glCreateShader(GLenum t) { (void)t; return 1; }
void glDeleteShader(GLuint s) { (void)s; }
void glShaderSource(GLuint s, GLsizei c, const GLchar *const *src, const GLint *l) { (void)s;(void)c;(void)src;(void)l; }
void glCompileShader(GLuint s) { (void)s; }
void glGetShaderiv(GLuint s, GLenum p, GLint *v) { (void)s; *v = (p == GL_COMPILE_STATUS) ? GL_TRUE : 0; }
void glGetShaderInfoLog(GLuint s, GLsizei m, GLsizei *l, GLchar *i) { (void)s;(void)m;(void)l; if (i) i[0] = 0; }
GLuint glCreateProgram(void) { return 1; }
void glDeleteProgram(GLuint p) { (void)p; }
GLboolean glIsProgram(GLuint p) { return p ? GL_TRUE : GL_FALSE; }
void glAttachShader(GLuint p, GLuint s) { (void)p;(void)s; }
void glDetachShader(GLuint p, GLuint s) { (void)p;(void)s; }
void glBindAttribLocation(GLuint p, GLuint i, const GLchar *n) { (void)p;(void)i;(void)n; }
void glLinkProgram(GLuint p) { (void)p; }
void glGetProgramiv(GLuint p, GLenum pname, GLint *v) { (void)p; *v = (pname == GL_LINK_STATUS) ? GL_TRUE : 0; }
void glGetProgramInfoLog(GLuint p, GLsizei m, GLsizei *l, GLchar *i) { (void)p;(void)m;(void)l; if (i) i[0] = 0; }
void glUseProgram(GLuint p) { (void)p; }
GLint glGetUniformLocation(GLuint p, const GLchar *n) { (void)p;(void)n; return 0; }
GLint glGetAttribLocation(GLuint p, const GLchar *n) { (void)p;(void)n; return 0; }
void glUniformMatrix4fv(GLint l, GLsizei c, GLboolean tr, const GLfloat *v) { (void)l;(void)c;(void)tr;(void)v; }
void glUniform1i(GLint l, GLint v) { (void)l;(void)v; }

// Minimal stubs for non-GL xsystem4 symbols referenced by video.c
#include "system4.h"
#include "system4/cg.h"
#include "xsystem4.h"

struct config config = { .view_width = 800, .view_height = 600 };
void icon_init(void) {}
void icon_fini(void) {}
void gfx_draw_init(void) {}
void modifier_on_frame(void) {}
const char *display_utf0(const char *s) { return s; }
int cg_write(struct cg *cg, enum cg_type type, FILE *f) { (void)cg;(void)type;(void)f; return 0; }

// Stub SDL GL context/window functions for unit harness
static int g_fake_ctx_storage = 1;
static int g_fake_win_storage = 1;
static SDL_GLContext mock_SDL_GL_GetCurrentContext(void) { return (SDL_GLContext)&g_fake_ctx_storage; }
static int mock_SDL_GL_MakeCurrent(SDL_Window *w, SDL_GLContext c) { (void)w;(void)c; return 0; }
static void mock_SDL_GL_GetDrawableSize(SDL_Window *w, int *dw, int *dh) { (void)w; *dw = 800; *dh = 600; }
static void mock_SDL_GL_SwapWindow(SDL_Window *w) { (void)w; }

#define SDL_GL_GetCurrentContext mock_SDL_GL_GetCurrentContext
#define SDL_GL_MakeCurrent mock_SDL_GL_MakeCurrent
#define SDL_GL_GetDrawableSize mock_SDL_GL_GetDrawableSize
#define SDL_GL_SwapWindow mock_SDL_GL_SwapWindow
#include "video.c"
#undef SDL_GL_GetCurrentContext
#undef SDL_GL_MakeCurrent
#undef SDL_GL_GetDrawableSize
#undef SDL_GL_SwapWindow

static void setup_mock_session(enum mock_rgb_mode mode) {
	mock_gl_reset(mode);
	clear_live_textures();
	gfx_release_context_backup();
	memset(&sdl, 0, sizeof(sdl));
	memset(&main_surface, 0, sizeof(main_surface));
	sdl.window = (SDL_Window *)&g_fake_win_storage;
	sdl.gl.context = (SDL_GLContext)&g_fake_ctx_storage;
	sdl.w = 800;
	sdl.h = 600;
	sdl.viewport = (SDL_Rect){ 0, 0, 800, 600 };
	default_shader.program = 1;
	sdl.gl.vao = 1;
	max_texture_size = 4096;
	offscreen_draw_tex = 0;
	offscreen_read_tex = 0;
	pinned_draw_tex = 0;
	pinned_draw_bound = false;
	main_surface_fb = 0;
	glGenFramebuffers(1, &offscreen_draw_fbo);
	glGenFramebuffers(1, &offscreen_read_fbo);
	rgb_fbo_supported = probe_rgb_fbo_support();
	gfx_initialized = true;
}

int main(void)
{
	// Case 1: Native GL_RGB FBO supported -> uses GL_RGB with zero extra color-mask churn.
	setup_mock_session(MOCK_RGB_OK);
	assert(rgb_fbo_supported == true);
	assert(gfx_rgb_texture_format() == GL_RGB);

	main_surface_init(800, 600);
	assert(g_tex[main_surface.handle].internal_format == GL_RGB);

	Texture bg = {0};
	g_color_mask_calls = 0;
	gfx_init_texture_rgb(&bg, 64, 64, (SDL_Color){ 10, 20, 30, 0 });
	assert(g_tex[bg.handle].internal_format == GL_RGB);
	assert(g_last_clear_alpha == 1.0f);
	assert(g_color_mask_calls == 0);

	Texture copy = {0};
	gfx_copy_main_surface(&copy);
	assert(g_tex[copy.handle].internal_format == GL_RGB);

	// Case 2: Strict GLES3 driver rejects GL_RGB FBO draw -> falls back cleanly to GL_RGBA!
	setup_mock_session(MOCK_RGB_DRAW_UNSUPPORTED);
	assert(rgb_fbo_supported == false);
	assert(gfx_rgb_texture_format() == GL_RGBA);

	main_surface_init(800, 600);
	assert(g_tex[main_surface.handle].internal_format == GL_RGBA);
	assert(g_tex[main_surface.handle].swizzle_a == GL_ONE);
	assert(g_tex[main_surface.handle].clear_rgba[3] == 255);
	// Drawing to main_surface keeps alpha write-masked in fallback mode.
	assert(g_color_mask[0] == GL_TRUE && g_color_mask[3] == GL_FALSE);

	// SP_CreatePixelOnly (gfx_init_texture_rgb) allocates GL_RGBA, swizzles A->1, clears A=255.
	Texture bg2 = {0};
	gfx_init_texture_rgb(&bg2, 64, 64, (SDL_Color){ 11, 22, 33, 0 });
	assert(g_tex[bg2.handle].internal_format == GL_RGBA);
	assert(g_tex[bg2.handle].swizzle_a == GL_ONE);
	assert(g_tex[bg2.handle].clear_rgba[0] == 11);
	assert(g_tex[bg2.handle].clear_rgba[1] == 22);
	assert(g_tex[bg2.handle].clear_rgba[2] == 33);
	assert(g_tex[bg2.handle].clear_rgba[3] == 255);
	assert(g_last_clear_alpha == 1.0f);

	// Subsequent draw target binding to rgb_only texture masks alpha writes (preserves A=255),
	// while binding an RGBA sprite texture unmasks alpha writes.
	GLuint fbo = gfx_set_framebuffer(GL_DRAW_FRAMEBUFFER, &bg2, 0, 0, 64, 64);
	assert(g_color_mask[3] == GL_FALSE);
	glClearColor(0.5f, 0.5f, 0.5f, 0.0f);
	glClear(GL_COLOR_BUFFER_BIT);
	assert(g_tex[bg2.handle].clear_rgba[3] == 255);
	gfx_reset_framebuffer(GL_DRAW_FRAMEBUFFER, fbo);

	Texture rgba_sp = {0};
	gfx_init_texture_blank(&rgba_sp, 32, 32);
	assert(g_tex[rgba_sp.handle].internal_format == GL_RGBA);
	assert(g_tex[rgba_sp.handle].swizzle_a == GL_ALPHA);
	fbo = gfx_set_framebuffer(GL_DRAW_FRAMEBUFFER, &rgba_sp, 0, 0, 32, 32);
	assert(g_color_mask[3] == GL_TRUE);
	gfx_reset_framebuffer(GL_DRAW_FRAMEBUFFER, fbo);
	assert(g_color_mask[3] == GL_FALSE); // Back on main_surface_fb

	// gfx_copy_main_surface uses GL_RGBA + swizzle A->1 in fallback mode.
	Texture copy2 = {0};
	gfx_copy_main_surface(&copy2);
	assert(g_tex[copy2.handle].internal_format == GL_RGBA);
	assert(g_tex[copy2.handle].swizzle_a == GL_ONE);

	// gfx_swap unmasks alpha for FBO 0, disables GL_BLEND for opaque present, restores GL_BLEND,
	// and re-applies main_surface color mask afterward.
	g_blend = GL_TRUE;
	g_draw_elements_calls = 0;
	gfx_swap();
	assert(g_draw_elements_calls == 1);
	assert(g_blend_at_draw_elements == GL_FALSE);
	assert(g_blend == GL_TRUE);
	assert(g_color_mask[3] == GL_FALSE);

	// Context backup & upload preserves rgb_only + GL_RGBA format + swizzle A->1.
	gfx_prepare_context_backup();
	assert(has_backup_main_surface && backup_main_surface.rgb_only);
	assert(backup_main_surface.internal_format == GL_RGBA);
	bool found_bg2_backup = false;
	for (size_t i = 0; i < backup_tex_count; i++) {
		if (backup_tex_list[i].old_handle == bg2.handle) {
			found_bg2_backup = true;
			assert(backup_tex_list[i].rgb_only == true);
			assert(backup_tex_list[i].internal_format == GL_RGBA);
			GLuint restored = 0;
			glGenTextures(1, &restored);
			GLenum rfmt = upload_backup_entry(&backup_tex_list[i], restored);
			assert(rfmt == GL_RGBA);
			assert(g_tex[restored].swizzle_a == GL_ONE);
		}
	}
	assert(found_bg2_backup);
	gfx_release_context_backup();

	// Case 3: GL_RGB FBO draw succeeds but readback returns black -> falls back to GL_RGBA.
	setup_mock_session(MOCK_RGB_READBACK_BLACK);
	assert(rgb_fbo_supported == false);

	// Case 4: GL_RGB FBO draw+read succeed but glCopyTexImage2D(GL_RGB) fails -> falls back to GL_RGBA.
	setup_mock_session(MOCK_RGB_COPY_FAIL);
	assert(rgb_fbo_supported == false);

	puts("OK");
	return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            mock_inc = Path(td) / "mock_inc"
            (mock_inc / "gfx").mkdir(parents=True)
            (mock_inc / "gfx" / "gl.h").write_text(mock_gl_h, encoding="utf-8")
            (mock_inc / "GLES2").mkdir(parents=True)
            (mock_inc / "GLES2" / "gl2ext.h").write_text("/* mock */\n", encoding="utf-8")
            out = compile_and_run(
                harness,
                extra_sources=[*LIBSYS4_CORE],
                extra_flags=[*pkg_flags("sdl2", mode="--libs"), "-lz", "-lm"],
                extra_includes=[mock_inc],
                pkgs=("sdl2", "cglm"),
            )
            self.assertEqual(out.strip(), "OK")

    def test_asset_manager_exact_prefix_beats_mojibake_duplicate_alds(self):
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ald.h"
#include "system4/afa.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/hashtable.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"
#include "asset_manager.h"
#include "savedata.h"
#include "gfx/font.h"

struct config config = { .view_width = 1280, .view_height = 720 };
const char *display_sjis0(const char *name) { return name; }

// Deterministic mock directory listing so we can test BOTH readdir orders!
static const char * const *g_mock_entries = NULL;
static size_t g_mock_count = 0;
static UDIR *mock_opendir_utf8(const char *path) {
	if (!path || strcmp(path, config.game_dir)) return NULL;
	return (UDIR *)calloc(1, sizeof(size_t));
}
static char *mock_readdir_utf8(UDIR *dir) {
	size_t *index = (size_t *)dir;
	return *index < g_mock_count ? xstrdup(g_mock_entries[(*index)++]) : NULL;
}
static void mock_closedir_utf8(UDIR *dir) { free(dir); }

static char *g_captured_cg[ALD_FILEMAX];
static int g_captured_cg_count = 0;
static char *g_captured_bgm[ALD_FILEMAX];
static int g_captured_bgm_count = 0;

static struct archive g_dummy_ald_ar = {0};

struct archive *ald_open(char **files, int count, int flags, int *error) {
	(void)flags;
	if (error) *error = ARCHIVE_SUCCESS;
	if (count > 0 && files[0] && strstr(files[0], "GA.ald")) {
		for (int i = 0; i < ALD_FILEMAX; i++) {
			free(g_captured_cg[i]);
			g_captured_cg[i] = (i < count && files[i]) ? xstrdup(files[i]) : NULL;
		}
		g_captured_cg_count = count;
	} else if (count > 0 && files[0] && strstr(files[0], "BA.ald")) {
		for (int i = 0; i < ALD_FILEMAX; i++) {
			free(g_captured_bgm[i]);
			g_captured_bgm[i] = (i < count && files[i]) ? xstrdup(files[i]) : NULL;
		}
		g_captured_bgm_count = count;
	}
	return &g_dummy_ald_ar;
}

struct afa_archive *afa_open(const char *file, int flags, int *error) {
	(void)file; (void)flags;
	if (error) *error = ARCHIVE_FILE_ERROR;
	return NULL;
}
void afa_free(struct afa_archive *ar) { (void)ar; }
struct afa_entry *afa_lookup_by_basename(struct afa_archive *ar, const char *name) { (void)ar;(void)name; return NULL; }
struct archive_data *afa_load_entry(struct afa_archive *ar, struct afa_entry *entry) { (void)ar;(void)entry; return NULL; }
const char *archive_strerror(int error) { (void)error; return ""; }
struct archive_data *_archive_copy_descriptor(struct archive_data *src) { (void)src; return NULL; }
char *archive_basename_buf(const char *name, char *buf, size_t cap) {
	(void)buf; (void)cap;
	return xstrdup(name ? name : "");
}
void save_cjk_canon_forms_buf(const char *s, char *sjis_buf, size_t sjis_cap, char **sjis_out,
		char *gbk_buf, size_t gbk_cap, char **gbk_out) {
	(void)s;(void)sjis_buf;(void)sjis_cap;(void)gbk_buf;(void)gbk_cap;
	if (sjis_out) *sjis_out = NULL;
	if (gbk_out) *gbk_out = NULL;
}
char *save_transcode_cstr_strict(const char *s, size_t len, bool src_is_gbk, bool dst_is_gbk, size_t *out_len) {
	(void)s;(void)len;(void)src_is_gbk;(void)dst_is_gbk;
	if (out_len) *out_len = 0;
	return NULL;
}
struct cg *cg_load_data(struct archive_data *data) { (void)data; return NULL; }
struct cg *cg_load_file(const char *path) { (void)path; return NULL; }
bool cg_get_metrics_data(struct archive_data *dfile, struct cg_metrics *dst) { (void)dfile;(void)dst; return false; }
bool cg_get_metrics_file(const char *path, struct cg_metrics *dst) { (void)path;(void)dst; return false; }
bool cg_get_metrics(struct archive *ar, int no, struct cg_metrics *dst) { (void)ar;(void)no;(void)dst; return false; }
void cg_free(struct cg *cg) { (void)cg; }
void cg_set_base_loader_by_name(struct cg *(*fn)(struct archive *, const char *)) { (void)fn; }
void cg_set_base_loader_by_id(struct cg *(*fn)(struct archive *, int)) { (void)fn; }
const char *display_utf0(const char *s) { return s; }
char *gamedir_path(const char *path) { return path_join(config.game_dir, path); }
char *gamedir_path_icase(const char *path) { (void)path; return NULL; }
char *savedir_path(const char *path) { return path_join("/mock/save", path); }

#define opendir_utf8 mock_opendir_utf8
#define readdir_utf8 mock_readdir_utf8
#define closedir_utf8 mock_closedir_utf8
#include "asset_manager.c"
#undef opendir_utf8
#undef readdir_utf8
#undef closedir_utf8

static void reset_captured(void) {
	for (int i = 0; i < ALD_FILEMAX; i++) {
		free(g_captured_cg[i]); g_captured_cg[i] = NULL;
		free(g_captured_bgm[i]); g_captured_bgm[i] = NULL;
	}
	g_captured_cg_count = 0;
	g_captured_bgm_count = 0;
	free(config.bgi_path); config.bgi_path = NULL;
	free(config.wai_path); config.wai_path = NULL;
	free(config.ex_path); config.ex_path = NULL;
	free(config.fnl_path); config.fnl_path = NULL;
	memset(assets, 0, sizeof(assets));
}

int main(void)
{
	config.game_dir = "/mock/SengokuRance";

	// Order 1: DSR repaired files come BEFORE vanilla mojibake files (this was the exact
	// readdir order that caused vanilla 愴崙儔儞僗GA.ald to overwrite DSR 戦国ランスGA.ald!)
	static const char * const entries_repaired_first[] = {
		"System40.ini",
		"AliceCN.ain",
		"戦国ランス.ain",
		"戦国ランスGA.ald",
		"戦国ランスGB.ald",
		"戦国ランスGM.ald",
		"戦国ランスGZ.ald",
		"戦国ランスBA.ald",
		"戦国ランスBM.ald",
		"戦国ランスBA.bgi",
		"戦国ランスWA.wai",
		"戦国ランス.fnl",
		"愴崙儔儞僗GA.ald",
		"愴崙儔儞僗GB.ald",
		"愴崙儔儞僗BA.ald",
		"愴崙儔儞僗BA.bgi",
		"愴崙儔儞僗WA.wai",
		"愴崙儔儞僗.fnl",
	};
	// Order 2: Vanilla mojibake files come BEFORE DSR repaired files.
	static const char * const entries_mojibake_first[] = {
		"System40.ini",
		"AliceCN.ain",
		"愴崙儔儞僗GA.ald",
		"愴崙儔儞僗GB.ald",
		"愴崙儔儞僗BA.ald",
		"愴崙儔儞僗BA.bgi",
		"愴崙儔儞僗WA.wai",
		"愴崙儔儞僗.fnl",
		"戦国ランス.ain",
		"戦国ランスGA.ald",
		"戦国ランスGB.ald",
		"戦国ランスGM.ald",
		"戦国ランスGZ.ald",
		"戦国ランスBA.ald",
		"戦国ランスBM.ald",
		"戦国ランスBA.bgi",
		"戦国ランスWA.wai",
		"戦国ランス.fnl",
	};

	const char * const *orders[2] = { entries_repaired_first, entries_mojibake_first };
	size_t counts[2] = {
		sizeof(entries_repaired_first) / sizeof(entries_repaired_first[0]),
		sizeof(entries_mojibake_first) / sizeof(entries_mojibake_first[0]),
	};

	// A) Booting 戦国ランス.ain: exact-prefix 戦国ランス* MUST win in BOTH readdir orders!
	config.ain_filename = "愴崙儔儞僗.ain";
	config.ain_basename_utf8 = "戦国ランス.ain";
	for (int o = 0; o < 2; o++) {
		reset_captured();
		g_mock_entries = orders[o];
		g_mock_count = counts[o];
		asset_manager_init();
		assert(g_captured_cg[0] && !strcmp(path_basename_const(g_captured_cg[0]), "戦国ランスGA.ald"));
		assert(g_captured_cg[1] && !strcmp(path_basename_const(g_captured_cg[1]), "戦国ランスGB.ald"));
		assert(g_captured_cg[12] && !strcmp(path_basename_const(g_captured_cg[12]), "戦国ランスGM.ald"));
		assert(g_captured_cg[25] && !strcmp(path_basename_const(g_captured_cg[25]), "戦国ランスGZ.ald"));
		assert(g_captured_bgm[0] && !strcmp(path_basename_const(g_captured_bgm[0]), "戦国ランスBA.ald"));
		assert(g_captured_bgm[12] && !strcmp(path_basename_const(g_captured_bgm[12]), "戦国ランスBM.ald"));
		assert(config.bgi_path && !strcmp(path_basename_const(config.bgi_path), "戦国ランスBA.bgi"));
		assert(config.wai_path && !strcmp(path_basename_const(config.wai_path), "戦国ランスWA.wai"));
		assert(config.fnl_path && !strcmp(path_basename_const(config.fnl_path), "戦国ランス.fnl"));
	}

	// A2) Explicit non-heap config.fnl_path (e.g. --font-fnl argv pointer) MUST NOT be freed or overwritten!
	{
		static char explicit_fnl[] = "/custom/user_font.fnl";
		reset_captured();
		config.fnl_path = explicit_fnl;
		g_mock_entries = entries_repaired_first;
		g_mock_count = counts[0];
		asset_manager_init();
		assert(config.fnl_path == explicit_fnl);
		config.fnl_path = NULL; // non-heap pointer; clear before reset_captured()
	}

	// B) Booting 愴崙儔儞僗.ain: exact-prefix 愴崙儔儞僗* MUST win in BOTH readdir orders!
	config.ain_basename_utf8 = "愴崙儔儞僗.ain";
	for (int o = 0; o < 2; o++) {
		reset_captured();
		g_mock_entries = orders[o];
		g_mock_count = counts[o];
		asset_manager_init();
		assert(g_captured_cg[0] && !strcmp(path_basename_const(g_captured_cg[0]), "愴崙儔儞僗GA.ald"));
		assert(g_captured_cg[1] && !strcmp(path_basename_const(g_captured_cg[1]), "愴崙儔儞僗GB.ald"));
		assert(g_captured_cg[12] && !strcmp(path_basename_const(g_captured_cg[12]), "戦国ランスGM.ald"));
		assert(g_captured_bgm[0] && !strcmp(path_basename_const(g_captured_bgm[0]), "愴崙儔儞僗BA.ald"));
		assert(config.bgi_path && !strcmp(path_basename_const(config.bgi_path), "愴崙儔儞僗BA.bgi"));
		assert(config.wai_path && !strcmp(path_basename_const(config.wai_path), "愴崙儔儞僗WA.wai"));
	}

	// C) Cleanly overwritten base dir (in-place mojibake GA/GB + repaired GM/GZ + 戦国ランス.ain):
	//    still mounts ALL four volumes together cleanly!
	static const char * const entries_clean_overlay[] = {
		"戦国ランス.ain",
		"愴崙儔儞僗GA.ald",
		"愴崙儔儞僗GB.ald",
		"戦国ランスGM.ald",
		"戦国ランスGZ.ald",
		"愴崙儔儞僗BA.ald",
		"戦国ランスBM.ald",
		"愴崙儔儞僗BA.bgi",
	};
	config.ain_basename_utf8 = "戦国ランス.ain";
	reset_captured();
	g_mock_entries = entries_clean_overlay;
	g_mock_count = sizeof(entries_clean_overlay) / sizeof(entries_clean_overlay[0]);
	asset_manager_init();
	assert(g_captured_cg[0] && !strcmp(path_basename_const(g_captured_cg[0]), "愴崙儔儞僗GA.ald"));
	assert(g_captured_cg[1] && !strcmp(path_basename_const(g_captured_cg[1]), "愴崙儔儞僗GB.ald"));
	assert(g_captured_cg[12] && !strcmp(path_basename_const(g_captured_cg[12]), "戦国ランスGM.ald"));
	assert(g_captured_cg[25] && !strcmp(path_basename_const(g_captured_cg[25]), "戦国ランスGZ.ald"));
	assert(config.bgi_path && !strcmp(path_basename_const(config.bgi_path), "愴崙儔儞僗BA.bgi"));

	reset_captured();
	puts("OK");
	return 0;
}
"""
        out = compile_and_run(
            harness,
            extra_sources=[
                *LIBSYS4_CORE,
            ],
            extra_flags=[*pkg_flags("sdl2", mode="--libs"), "-lz", "-lm"],
            pkgs=("sdl2", "cglm"),
        )
        self.assertEqual(out.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
